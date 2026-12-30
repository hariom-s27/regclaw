"""S11 Ragas input builder, empty-context & validity rules, and RecordingRagasLLM JSONL proxy."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import contextvars
from dataclasses import dataclass
import hashlib
from importlib import metadata
import json
import math
import os
from pathlib import Path
import re
import sys
import threading
from typing import Any, Callable, TypeVar

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "pageindex") not in sys.path:
    sys.path.insert(0, str(ROOT / "pageindex"))

# Ragas otherwise posts usage events to its own server outside our wrapper.
os.environ["RAGAS_DO_NOT_TRACK"] = "true"

from ragas.embeddings.base import BaseRagasEmbedding, embedding_factory  # noqa: E402
from ragas.llms import llm_factory  # noqa: E402
from ragas.llms.base import InstructorBaseRagasLLM, InstructorLLM, InstructorModelArgs  # noqa: E402
from ragas.metrics.collections import AnswerCorrectness, AnswerRelevancy, Faithfulness  # noqa: E402

import eval.eval_pageindex as eval_pageindex  # noqa: E402
from eval.s11.ledger import PaidLockHeld, WriteOnceError, now_utc_iso, write_once_json  # noqa: E402
from eval.s11.metrics import CITE_BRACKET_RE, METRICS_RULES_VERSION  # noqa: E402
from pi_agent import refusal_detected  # noqa: E402
from instructor.core import InstructorRetryException  # noqa: E402
import instructor  # noqa: E402
from openai import APIConnectionError  # noqa: E402
from pi_client import (  # noqa: E402
    ModelVersionChangedError,
    ModelVersionGuard,
    _extract_status_code,
    _is_connection_exception,
    _is_timeout_exception,
    build_guarded_async_openai,
)
from pi_common import (  # noqa: E402
    JUDGE_TIMEOUT_S,
    azure_v1_base_url,
    check_deployment_names,
    is_reasoning_model,
)

T = TypeVar("T")

RAGAS_METRICS = ("faithfulness", "answer_relevancy", "answer_correctness")
WD_FAITHFULNESS_LABEL = "not like-for-like (whole document as context)"
JUDGED_SYSTEMS = ("PI", "HY", "WD")
EMBEDDING_DEPLOYMENT = "text-embedding-3-small"
JUDGE_INSTRUCTOR_MODES: dict[str, str] = {
    "gpt-oss-120b": "MD_JSON",
}


def instructor_mode_for(deployment: str) -> str:
    """Return the Instructor mode name for a judge deployment ('MD_JSON' or 'JSON')."""
    return JUDGE_INSTRUCTOR_MODES.get(deployment, "JSON")


@dataclass(frozen=True)
class JudgeConfig:
    judge_id: str
    deployment: str
    expected_model: str
    temperature_note: str | None = None


JUDGE_CONFIGS = {
    "primary": JudgeConfig("primary", "gpt-4.1-mini", "gpt-4.1-mini-2025-04-14"),
    "sensitivity": JudgeConfig(
        "sensitivity", "gpt-5-mini", "gpt-5-mini-2025-08-07",
        temperature_note="temperature forced to 1.0 by Ragas",
    ),
}


class InputValidationError(ValueError):
    """The cached judge input or its provenance does not match the saved hashes."""

RAGAS_INPUT_KEYS = (
    "rules_version",
    "run_id",
    "system",
    "question_id",
    "user_input",
    "response",
    "retrieved_contexts",
    "kept_pages",
    "dropped_empty_pages",
    "reference",
    "input_sha256",
)

RECORDER_FIELDS = (
    "run_id",
    "system",
    "question_id",
    "repeat",
    "metric",
    "response_model",
    "output",
    "timestamp",
)

_SPACE_BEFORE_PUNCT_RE = re.compile(r"[ \t]+([.,;:])")
_HSPACE_RUN_RE = re.compile(r"[ \t]+")
_SCOPE_VAR: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar(
    "s11_ragas_recorder_scope", default={}
)


def _require_output_path(path: Path | str | None, param_name: str) -> Path:
    if path is None or not str(path).strip():
        raise ValueError(f"{param_name} is required and cannot be empty or None")
    return Path(path)


def strip_citations(text: str) -> str:
    """Remove valid/malformed citations, collapse horizontal spaces per line, keep non-empty lines."""
    lines: list[str] = []
    for raw_line in (text or "").splitlines():
        line = CITE_BRACKET_RE.sub(" ", raw_line)
        line = _HSPACE_RUN_RE.sub(" ", line).strip()
        line = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def compute_ragas_input_sha256(
    *,
    user_input: str,
    response: str,
    retrieved_contexts: list[str],
    reference: str,
) -> str:
    """Compute canonical SHA-256 over the exact judged Ragas input fields."""
    payload = {
        "user_input": user_input,
        "response": response,
        "retrieved_contexts": retrieved_contexts,
        "reference": reference,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_ragas_input_row(
    record: dict[str, Any],
    golden_item: dict[str, Any],
    page_texts: dict[int, str],
    *,
    run_id: str | int,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Assemble one Ragas input row or return an exclusion entry with its reason."""
    system = str(record["system"])
    qid = str(golden_item["id"])

    if system == "HY5":
        return None, {"question_id": qid, "system": system, "reason": "not_applicable_system"}
    if not bool(golden_item["answerable"]):
        return None, {"question_id": qid, "system": system, "reason": "unanswerable"}
    if str(record.get("status")) != "ok":
        return None, {"question_id": qid, "system": system, "reason": "failed_item"}

    answer = str(record.get("answer") or "")
    is_refusal = bool(record["refusal"]) if "refusal" in record else refusal_detected(answer)
    if is_refusal:
        return None, {"question_id": qid, "system": system, "reason": "refusal"}

    ordered_r = list(dict.fromkeys(int(p) for p in record.get("pages_given", [])))
    retrieved_contexts: list[str] = []
    kept_pages: list[int] = []
    dropped_empty_pages: list[int] = []

    for p in ordered_r:
        stripped = (page_texts.get(p) or "").strip()
        if stripped:
            retrieved_contexts.append(stripped)
            kept_pages.append(p)
        else:
            dropped_empty_pages.append(p)

    user_input = str(golden_item["question"])
    response = strip_citations(answer)
    reference = str(golden_item["reference"])
    sha = compute_ragas_input_sha256(
        user_input=user_input,
        response=response,
        retrieved_contexts=retrieved_contexts,
        reference=reference,
    )
    row = {
        "rules_version": METRICS_RULES_VERSION,
        "run_id": run_id,
        "system": system,
        "question_id": qid,
        "user_input": user_input,
        "response": response,
        "retrieved_contexts": retrieved_contexts,
        "kept_pages": kept_pages,
        "dropped_empty_pages": dropped_empty_pages,
        "reference": reference,
        "input_sha256": sha,
    }
    return row, None


def write_ragas_inputs_jsonl(rows: list[dict[str, Any]], out_jsonl: Path | str) -> Path:
    """Persist Ragas input rows to a required write-once JSONL file."""
    target = _require_output_path(out_jsonl, "out_jsonl")
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    try:
        with open(target, "x", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
    except FileExistsError as exc:
        raise WriteOnceError(f"Refusing to overwrite existing write-once JSONL: {target}") from exc
    return target


def build_ragas_inputs(
    records: list[dict[str, Any]],
    golden_by_id: dict[str, dict[str, Any]],
    page_texts: dict[int, str],
    *,
    run_id: str | int,
    out_jsonl: Path | str | None = None,
) -> dict[str, Any]:
    """Filter included/excluded items, assemble Ragas input rows, and optionally write JSONL."""
    included: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    excluded_by_reason: dict[str, int] = {
        "unanswerable": 0,
        "failed_item": 0,
        "refusal": 0,
    }

    for rec in records:
        qid = str(rec["question_id"])
        golden_item = golden_by_id[qid]
        row, exc = build_ragas_input_row(rec, golden_item, page_texts, run_id=run_id)
        if row is not None:
            included.append(row)
        elif exc is not None:
            excluded.append(exc)
            reason = exc["reason"]
            excluded_by_reason[reason] = excluded_by_reason.get(reason, 0) + 1

    written_path: Path | None = None
    if out_jsonl is not None:
        written_path = write_ragas_inputs_jsonl(included, out_jsonl)

    return {
        "included": included,
        "excluded": excluded,
        "excluded_by_reason": excluded_by_reason,
        "out_jsonl": str(written_path) if written_path is not None else None,
    }


class _JsonlWriteOnceSink:
    """Thread-safe write-once JSONL sink created exclusively at init."""

    def __init__(self, path: Path | str) -> None:
        target = _require_output_path(path, "record_path")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(target, "x", encoding="utf-8", newline="\n") as fh:
                fh.flush()
                os.fsync(fh.fileno())
        except FileExistsError as exc:
            raise WriteOnceError(f"Refusing to overwrite existing write-once recorder JSONL: {target}") from exc
        self.path = target
        self._lock = threading.Lock()
        self.rows: list[dict[str, Any]] = []

    def append(self, row: dict[str, Any]) -> None:
        line = json.dumps(row, ensure_ascii=False) + "\n"
        with self._lock:
            with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())
            self.rows.append(row)


class RecordingRagasLLM(InstructorBaseRagasLLM):
    """InstructorBaseRagasLLM proxy forwarding unchanged while logging structured judge outputs."""

    def __init__(
        self,
        inner: InstructorBaseRagasLLM,
        record_path: Path | str,
        *,
        run_id: str | int = "",
        system: str = "",
        question_id: str = "",
        repeat: int = 1,
        metric: str = "",
        _sink: _JsonlWriteOnceSink | None = None,
    ) -> None:
        if not isinstance(inner, InstructorBaseRagasLLM):
            raise TypeError(f"inner must be InstructorBaseRagasLLM, got {type(inner).__name__}")
        self._inner = inner
        self._sink = _sink if _sink is not None else _JsonlWriteOnceSink(record_path)
        self.record_path = self._sink.path
        self._meta: dict[str, Any] = {
            "run_id": run_id,
            "system": system,
            "question_id": question_id,
            "repeat": int(repeat),
            "metric": metric,
        }

    @property
    def recorded_rows(self) -> list[dict[str, Any]]:
        return list(self._sink.rows)

    def bound(
        self,
        *,
        run_id: str | int | None = None,
        system: str | None = None,
        question_id: str | None = None,
        repeat: int | None = None,
        metric: str | None = None,
    ) -> "RecordingRagasLLM":
        """Return a proxy view sharing the same write-once sink with updated context defaults."""
        return RecordingRagasLLM(
            self._inner,
            self.record_path,
            run_id=self._meta["run_id"] if run_id is None else run_id,
            system=self._meta["system"] if system is None else system,
            question_id=self._meta["question_id"] if question_id is None else question_id,
            repeat=self._meta["repeat"] if repeat is None else int(repeat),
            metric=self._meta["metric"] if metric is None else metric,
            _sink=self._sink,
        )

    @contextmanager
    def scope(
        self,
        *,
        run_id: str | int | None = None,
        system: str | None = None,
        question_id: str | None = None,
        repeat: int | None = None,
        metric: str | None = None,
    ):
        """Temporarily bind context metadata for sync/async calls inside the current task."""
        current = dict(_SCOPE_VAR.get({}))
        updates = {
            "run_id": run_id,
            "system": system,
            "question_id": question_id,
            "repeat": None if repeat is None else int(repeat),
            "metric": metric,
        }
        for key, val in updates.items():
            if val is not None:
                current[key] = val
        token = _SCOPE_VAR.set(current)
        try:
            yield self
        finally:
            _SCOPE_VAR.reset(token)

    def _effective_meta(self) -> dict[str, Any]:
        scoped = _SCOPE_VAR.get({})
        merged = dict(self._meta)
        for key in ("run_id", "system", "question_id", "repeat", "metric"):
            if scoped.get(key) is not None:
                merged[key] = scoped[key]
        return merged

    def _record_output(self, response_model: Any, result: Any) -> None:
        meta = self._effective_meta()
        model_name = getattr(response_model, "__name__", None) or type(result).__name__
        output_data = result.model_dump() if hasattr(result, "model_dump") else dict(result)
        row = {
            "run_id": meta["run_id"],
            "system": meta["system"],
            "question_id": meta["question_id"],
            "repeat": int(meta["repeat"]),
            "metric": meta["metric"],
            "response_model": str(model_name),
            "output": output_data,
            "timestamp": now_utc_iso(),
        }
        self._sink.append(row)

    def generate(self, prompt: str, response_model: type[T]) -> T:
        result = self._inner.generate(prompt, response_model)
        self._record_output(response_model, result)
        return result

    async def agenerate(self, prompt: str, response_model: type[T]) -> T:
        result = await self._inner.agenerate(prompt, response_model)
        self._record_output(response_model, result)
        return result


def derive_judge_flags(
    recorded_rows: list[dict[str, Any]],
    *,
    zero_no_context: bool = False,
) -> dict[str, bool]:
    """Derive per-item Ragas diagnostic flags from recorded judge outputs."""
    faith_no_statements = any(
        row.get("metric") == "faithfulness"
        and row.get("response_model") == "StatementGeneratorOutput"
        and len((row.get("output") or {}).get("statements") or []) == 0
        for row in recorded_rows
    )
    corr_no_statements = any(
        row.get("metric") == "answer_correctness"
        and row.get("response_model") == "StatementGeneratorOutput"
        and len((row.get("output") or {}).get("statements") or []) == 0
        for row in recorded_rows
    )

    rel_outputs = [
        row.get("output") or {}
        for row in recorded_rows
        if row.get("metric") == "answer_relevancy"
        and row.get("response_model") == "AnswerRelevanceOutput"
    ]
    non_empty_rel = [out for out in rel_outputs if out.get("question")]
    rel_no_questions = bool(rel_outputs) and len(non_empty_rel) == 0
    rel_all_noncommittal = bool(non_empty_rel) and all(bool(out.get("noncommittal")) for out in non_empty_rel)

    return {
        "faith_zero_no_context": bool(zero_no_context),
        "faith_no_statements": faith_no_statements,
        "corr_no_statements": corr_no_statements,
        "rel_no_questions": rel_no_questions,
        "rel_all_noncommittal": rel_all_noncommittal,
    }


def build_s11_ragas_metrics(
    judge: str | None = None,
    *,
    embedding_model: str = "text-embedding-3-small",
    client: Any = None,
    timeout: float | None = None,
    usage_log: Any = None,
    guard: ModelVersionGuard | None = None,
    llm_override: InstructorBaseRagasLLM | None = None,
    emb_override: BaseRagasEmbedding | None = None,
    recorder_path: Path | str | None = None,
    run_id: str | int = "",
    system: str = "",
) -> tuple[dict[str, tuple[Any, Callable[[dict[str, Any]], dict[str, Any]]]], RecordingRagasLLM | None]:
    """Build Ragas 0.4.3 collection metrics reusing eval_pageindex judge settings and optional proxy."""
    if llm_override is None or emb_override is None:
        if not judge:
            raise ValueError("judge deployment is required unless llm_override and emb_override are provided")
        check_deployment_names({"judge": judge, "embedding_model": embedding_model})

    effective_timeout = JUDGE_TIMEOUT_S if timeout is None else timeout
    if llm_override is None:
        if client is None:
            client = eval_pageindex.azure_async_client(
                timeout=effective_timeout,
                usage_log=usage_log,
                guard=guard,
            )
        judge_kw = eval_pageindex.judge_kwargs(judge)
        mode_name = JUDGE_INSTRUCTOR_MODES.get(judge)
        if mode_name is not None:
            patched = instructor.from_openai(client, mode=getattr(instructor.Mode, mode_name))
            llm = InstructorLLM(
                client=patched,
                model=judge,
                provider="openai",
                model_args=InstructorModelArgs(),
                cache=None,
                **judge_kw,
            )
        else:
            llm = llm_factory(judge, client=client, cache=None, **judge_kw)
    else:
        llm = llm_override

    if emb_override is None:
        if client is None:
            client = eval_pageindex.azure_async_client(
                timeout=effective_timeout,
                usage_log=usage_log,
                guard=guard,
            )
        emb = embedding_factory("openai", model=embedding_model, client=client, cache=None)
    else:
        emb = emb_override

    recorder: RecordingRagasLLM | None = None
    if recorder_path is not None:
        recorder = RecordingRagasLLM(llm, recorder_path, run_id=run_id, system=system)
        faith_llm: InstructorBaseRagasLLM = recorder.bound(metric="faithfulness")
        rel_llm: InstructorBaseRagasLLM = recorder.bound(metric="answer_relevancy")
        corr_llm: InstructorBaseRagasLLM = recorder.bound(metric="answer_correctness")
    else:
        faith_llm = llm
        rel_llm = llm
        corr_llm = llm

    metrics_map = {
        "faithfulness": (
            Faithfulness(llm=faith_llm),
            lambda row: {
                "user_input": row["user_input"],
                "response": row["response"],
                "retrieved_contexts": row["retrieved_contexts"],
            },
        ),
        "answer_relevancy": (
            AnswerRelevancy(llm=rel_llm, embeddings=emb),
            lambda row: {
                "user_input": row["user_input"],
                "response": row["response"],
            },
        ),
        "answer_correctness": (
            AnswerCorrectness(llm=corr_llm, embeddings=emb),
            lambda row: {
                "user_input": row["user_input"],
                "response": row["response"],
                "reference": row["reference"],
            },
        ),
    }
    return metrics_map, recorder


def _failed_attempt_errors(exc: BaseException) -> list[Exception]:
    if isinstance(exc, InstructorRetryException):
        return [attempt.exception for attempt in exc.failed_attempts or ()]
    return []


def _fatal_judging_error(exc: Exception) -> BaseException | None:
    pending: list[BaseException] = [exc]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, (ModelVersionChangedError, WriteOnceError, PaidLockHeld)):
            return current
        pending.extend(_failed_attempt_errors(current))
        if current.__context__ is not None:
            pending.append(current.__context__)
        if current.__cause__ is not None:
            pending.append(current.__cause__)
    return None


def _original_error(exc: BaseException) -> BaseException:
    seen = {id(exc)}
    while not _is_infra_error(exc):
        attempts = _failed_attempt_errors(exc)
        original = exc.__cause__ or (attempts[-1] if attempts else exc.__context__)
        if original is None or id(original) in seen:
            break
        seen.add(id(original))
        exc = original
    return exc


def _is_infra_error(exc: BaseException) -> bool:
    code = _extract_status_code(exc)
    return (
        code in (408, 429)
        or (code is not None and 500 <= code <= 599)
        or _is_timeout_exception(exc)
        or _is_connection_exception(exc)
        or isinstance(exc, APIConnectionError)
    )


async def _run_one_metric(
    metric_obj: Any,
    kwargs: dict[str, Any],
) -> tuple[dict[str, Any], bool]:
    try:
        raw_res = await metric_obj.ascore(**kwargs)
        raw_val = getattr(raw_res, "value", raw_res)
    except Exception as exc:
        fatal = _fatal_judging_error(exc)
        if fatal is not None:
            raise
        original = _original_error(exc)
        return {"value": None, "is_nan": False, "error_type": type(original).__name__}, _is_infra_error(original)

    if raw_val is None:
        return {"value": None, "is_nan": False, "error_type": "NoneValueError"}, False
    try:
        val = float(raw_val)
    except (TypeError, ValueError) as exc:
        return {"value": None, "is_nan": False, "error_type": type(exc).__name__}, False
    if math.isnan(val):
        return {"value": None, "is_nan": True, "error_type": None}, False
    if not math.isfinite(val):
        return {"value": None, "is_nan": False, "error_type": "OverflowError"}, False
    return {"value": val, "is_nan": False, "error_type": None}, False


async def score_s11_item(
    input_row: dict[str, Any],
    metrics_map: dict[str, tuple[Any, Callable[[dict[str, Any]], dict[str, Any]]]],
    *,
    repeat: int,
    recorder: RecordingRagasLLM | None = None,
    attempt: int | None = None,
) -> dict[str, Any]:
    """Score one included Ragas input row across all three metrics for one repeat."""
    qid = str(input_row["question_id"])
    system = str(input_row["system"])
    run_id = input_row["run_id"]
    zero_no_context = len(input_row["retrieved_contexts"]) == 0

    start_idx = len(recorder._sink.rows) if recorder is not None else 0
    infra_errors: list[str] = []

    async def _score_all() -> dict[str, dict[str, Any]]:
        results: dict[str, dict[str, Any]] = {}
        for name in RAGAS_METRICS:
            metric_obj, kw_fn = metrics_map[name]
            if name == "faithfulness" and zero_no_context:
                results[name] = {"value": 0.0, "is_nan": False, "error_type": None}
                continue
            try:
                results[name], infra = await _run_one_metric(metric_obj, kw_fn(input_row))
            except Exception as exc:
                fatal = _fatal_judging_error(exc)
                if fatal is not None and attempt is not None:
                    exc.judging_stop = {  # type: ignore[attr-defined]
                        "reason": type(fatal).__name__,
                        "system": system,
                        "item_id": qid,
                        "metric": name,
                        "repeat": repeat,
                        "attempt": attempt,
                    }
                raise
            if infra:
                infra_errors.append(name)
        return results

    if recorder is not None:
        with recorder.scope(run_id=run_id, system=system, question_id=qid, repeat=repeat):
            scores = await _score_all()
        item_recorded = [
            row
            for row in recorder._sink.rows[start_idx:]
            if row.get("run_id") == run_id
            and row.get("system") == system
            and row.get("question_id") == qid
            and int(row.get("repeat", 0)) == int(repeat)
        ]
    else:
        scores = await _score_all()
        item_recorded = []

    flags = derive_judge_flags(item_recorded, zero_no_context=zero_no_context)
    scored = {
        "run_id": run_id,
        "system": system,
        "question_id": qid,
        "repeat": int(repeat),
        "input_sha256": input_row["input_sha256"],
        "metrics": scores,
        "flags": flags,
    }
    if attempt is not None:
        scored["infra_errors"] = infra_errors
    return scored


def _summarize_metric_runs(
    metric_name: str,
    item_rows: list[dict[str, Any]],
    *,
    included_count: int,
    excluded_count: int,
    excluded_by_reason: dict[str, int],
    system: str,
) -> dict[str, Any]:
    entries = [row["metrics"][metric_name] for row in item_rows]
    nan_count = sum(1 for e in entries if e["is_nan"])
    error_count = sum(1 for e in entries if e["error_type"] is not None)
    zero_no_ctx_count = (
        sum(1 for row in item_rows if row["flags"]["faith_zero_no_context"])
        if metric_name == "faithfulness"
        else 0
    )

    if included_count == 0:
        valid = False
        valid_reason: str | None = "no_included_items"
        mean_val: float | None = None
    elif nan_count > 0 or error_count > 0 or any(
        e["value"] is None or not math.isfinite(e["value"]) for e in entries
    ):
        valid = False
        valid_reason = "nan_or_error"
        mean_val = None
    else:
        valid = True
        valid_reason = None
        vals = [float(e["value"]) for e in entries]
        mean_val = sum(vals) / len(vals)

    summary: dict[str, Any] = {
        "valid": valid,
        "valid_reason": valid_reason,
        "mean": mean_val,
        "counts": {
            "included": included_count,
            "excluded": excluded_count,
            "excluded_by_reason": dict(excluded_by_reason),
            "nan": nan_count,
            "errors": error_count,
            "zero_no_context": zero_no_ctx_count,
        },
    }
    if system == "WD" and metric_name == "faithfulness":
        summary["label"] = WD_FAITHFULNESS_LABEL
    return summary


def load_verified_inputs(
    inputs_path: Path,
    inputs_manifest: Path | dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any], str]:
    """Read and hash the precise bytes that will be scored before creating outputs."""
    try:
        if isinstance(inputs_manifest, Path):
            provenance = json.loads(inputs_manifest.read_text(encoding="utf-8"))
        else:
            provenance = inputs_manifest
        raw = inputs_path.read_bytes()
        lines = raw.decode("utf-8").removesuffix("\n").split("\n") if raw else []
    except (OSError, UnicodeError, ValueError) as exc:
        raise InputValidationError("Cannot read judging inputs or inputs manifest") from exc
    if not isinstance(provenance, dict):
        raise InputValidationError("Invalid judging inputs manifest")

    rows = []
    for number, line in enumerate(lines, start=1):
        try:
            row = json.loads(line)
            contexts = row["retrieved_contexts"]
            if (
                not all(isinstance(row[key], str) for key in ("user_input", "response", "reference", "system", "question_id"))
                or not isinstance(contexts, list)
                or not all(isinstance(context, str) for context in contexts)
                or not isinstance(row["run_id"], (str, int))
            ):
                raise InputValidationError(f"Invalid judging input fields at line {number}")
            sha = compute_ragas_input_sha256(
                user_input=row["user_input"],
                response=row["response"],
                retrieved_contexts=contexts,
                reference=row["reference"],
            )
            if row.get("input_sha256") != sha:
                raise InputValidationError(f"Missing or mismatched input_sha256 at line {number}")
        except (TypeError, KeyError, json.JSONDecodeError) as exc:
            raise InputValidationError(f"Invalid judging input at line {number}") from exc
        rows.append(row)

    file_sha = hashlib.sha256(raw).hexdigest()
    if isinstance(inputs_manifest, Path):
        if provenance.get("inputs_sha256") != file_sha:
            raise InputValidationError("Judging input file SHA does not match its manifest")
        if provenance.get("line_count") != len(rows):
            raise InputValidationError("Judging input line count does not match its manifest")
        for field in ("excluded_by_reason", "excluded_by_system"):
            if not isinstance(provenance.get(field), dict):
                raise InputValidationError("Invalid judging exclusion counts")
        exclusions = [provenance["excluded_by_reason"], *provenance["excluded_by_system"].values()]
        if any(not isinstance(counts, dict) or any(
            type(count) is not int or count < 0 for count in counts.values()
        ) for counts in exclusions):
            raise InputValidationError("Invalid judging exclusion counts")
        if any(row["system"] not in JUDGED_SYSTEMS for row in rows):
            raise InputValidationError("Unexpected system in judging inputs")
    return rows, provenance, file_sha


def create_judging_folder(folder: Path, *, smoke_root: Path | None = None) -> None:
    """Claim a write-once leaf folder and mark every smoke ancestor through its root."""
    if smoke_root is not None and not folder.is_relative_to(smoke_root):
        raise ValueError("Smoke folder must be inside the smoke root")
    try:
        folder.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise WriteOnceError("Judging output folder already exists") from exc
    if smoke_root is not None:
        for directory in (folder, *folder.parents):
            marker = directory / "SMOKE_NEVER_SCORED.txt"
            try:
                with marker.open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write("smoke: never scored\n")
            except FileExistsError:
                if not marker.is_file() or marker.is_symlink():
                    raise WriteOnceError("Smoke marker is not a regular file")
            if directory == smoke_root:
                break


class _JudgingUsageLog:
    def __init__(self, path: Path) -> None:
        self.sink = _JsonlWriteOnceSink(path)

    def log(
        self,
        *,
        model_requested: str,
        model_returned: str | None,
        status: str,
        latency_s: float,
        attempt: int,
        status_code: int | None,
        error_type: str | None,
        call_id: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int | None = None,
        reasoning_tokens: int | None = None,
        **_extra: Any,
    ) -> None:
        self.sink.append({
            "deployment": model_requested,
            "returned_model": model_returned if isinstance(model_returned, str) else None,
            "prompt_tokens": input_tokens if total_tokens is not None else None,
            "completion_tokens": output_tokens if total_tokens is not None else None,
            "total_tokens": total_tokens,
            "reasoning_tokens": reasoning_tokens if type(reasoning_tokens) is int else None,
            "status": status,
            "status_code": status_code,
            "error_type": error_type,
            "latency_s": latency_s,
            "attempt": attempt,
            "call_id": call_id,
        })


def _make_judging_client(usage_log: _JudgingUsageLog, guard: ModelVersionGuard) -> Any:
    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT")
    key = os.environ.get("AZURE_OPENAI_API_KEY")
    if not endpoint or not key:
        raise ValueError("Azure judging credentials are required")
    return build_guarded_async_openai(
        base_url=azure_v1_base_url(endpoint),
        api_key=key,
        timeout=JUDGE_TIMEOUT_S,
        usage_log=usage_log,
        guard=guard,
        judging_usage=True,
    )


async def _score_repeat(
    rows: list[dict[str, Any]],
    metrics_map: dict[str, tuple[Any, Callable[[dict[str, Any]], dict[str, Any]]]],
    recorder: RecordingRagasLLM | None,
    *,
    repeat: int,
    attempt: int | None,
    concurrency: int,
) -> list[dict[str, Any]]:
    scored: list[dict[str, Any]] = []
    remaining = iter(rows)

    async def worker() -> None:
        for row in remaining:
            scored.append(await score_s11_item(
                row, metrics_map, repeat=repeat, recorder=recorder, attempt=attempt,
            ))

    if concurrency == 1:
        await worker()
    else:
        tasks = [asyncio.create_task(worker()) for _ in range(min(concurrency, len(rows)))]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    if attempt is not None:
        scored.sort(key=lambda row: (row["system"], row["question_id"]))
    return scored


def _summarize_attempt(
    rows: list[dict[str, Any]],
    provenance: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, int]]:
    metrics_by_system = {}
    errors: dict[str, int] = {}
    for row in rows:
        for score in row["metrics"].values():
            if score["error_type"] is not None:
                key = score["error_type"]
                errors[key] = errors.get(key, 0) + 1
    for system in JUDGED_SYSTEMS:
        items = [row for row in rows if row["system"] == system]
        excluded_by_reason = provenance["excluded_by_system"].get(system, {})
        metrics_by_system[system] = {
            name: _summarize_metric_runs(
                name, items, included_count=len(items), excluded_count=sum(excluded_by_reason.values()),
                excluded_by_reason=excluded_by_reason, system=system,
            )
            for name in RAGAS_METRICS
        }
    return metrics_by_system, errors


async def judge_one_repeat(
    inputs_path: Path | str,
    inputs_manifest: Path | dict[str, Any],
    judge_config: JudgeConfig | None,
    *,
    repeat: int,
    attempt: int = 1,
    out_dir: Path | None = None,
    concurrency: int = 1,
    smoke_root: Path | None = None,
    prior_inputs_sha: str | None = None,
    client_factory: Callable[..., Any] = _make_judging_client,
    legacy_metrics: dict[str, tuple[Any, Callable[[dict[str, Any]], dict[str, Any]]]] | None = None,
    legacy_recorder: RecordingRagasLLM | None = None,
) -> dict[str, Any]:
    """Verify inputs and judge one repeat. The legacy wrapper brings its own recorder."""
    if concurrency not in range(1, 5):
        raise ValueError("Judging concurrency must be between 1 and 4")
    rows, provenance, inputs_sha = load_verified_inputs(Path(inputs_path), inputs_manifest)
    if prior_inputs_sha is not None and inputs_sha != prior_inputs_sha:
        raise InputValidationError("Judging inputs do not match attempt 1")
    if out_dir is None and legacy_metrics is not None:
        return {"items": await _score_repeat(
            rows, legacy_metrics, legacy_recorder, repeat=repeat, attempt=None, concurrency=concurrency,
        )}
    if out_dir is None or judge_config is None or not isinstance(inputs_manifest, Path):
        raise ValueError("A judging output directory, config and inputs manifest path are required")

    create_judging_folder(out_dir, smoke_root=smoke_root)
    try:
        return await _judge_attempt(
            rows, provenance, inputs_sha, judge_config,
            repeat=repeat, attempt=attempt, out_dir=out_dir, concurrency=concurrency,
            smoke=smoke_root is not None, client_factory=client_factory,
        )
    except Exception as exc:
        fatal = _fatal_judging_error(exc)
        if fatal is None:
            raise
        stop = getattr(exc, "judging_stop", {
            "reason": type(fatal).__name__, "system": None, "item_id": None, "metric": None,
            "repeat": repeat, "attempt": attempt,
        })
        write_once_json(out_dir / "STOPPED", stop)
        return {"status": "stopped", "stop_reason": stop["reason"]}


async def _judge_attempt(
    rows: list[dict[str, Any]],
    provenance: dict[str, Any],
    inputs_sha: str,
    judge_config: JudgeConfig,
    *,
    repeat: int,
    attempt: int,
    out_dir: Path,
    concurrency: int,
    smoke: bool,
    client_factory: Callable[..., Any],
) -> dict[str, Any]:
    start_utc = now_utc_iso()
    usage = _JudgingUsageLog(out_dir / "usage.jsonl")
    expected = {
        judge_config.deployment: judge_config.expected_model,
        EMBEDDING_DEPLOYMENT: EMBEDDING_DEPLOYMENT,
    }
    guard = ModelVersionGuard(expected_models=expected)
    async with client_factory(usage, guard) as client:
        metrics_map, recorder = build_s11_ragas_metrics(
            judge_config.deployment, embedding_model=EMBEDDING_DEPLOYMENT,
            client=client, recorder_path=out_dir / "recorder.jsonl",
        )
        items = await _score_repeat(
            rows, metrics_map, recorder, repeat=repeat, attempt=attempt, concurrency=concurrency,
        )

    metrics, errors = _summarize_attempt(items, provenance)
    infra_failed = any(row["infra_errors"] for row in items)
    status = "infra_failed" if infra_failed else "completed"
    counts = {
        "included": len(rows),
        "excluded_by_reason": provenance["excluded_by_reason"],
        "judged": len(items),
        "errors_by_class": errors,
    }
    request_counts = dict.fromkeys(expected, 0)
    observed: dict[str, set[str]] = {deployment: set() for deployment in expected}
    max_prompt = dict.fromkeys(expected, 0)
    for row in usage.sink.rows:
        deployment = row["deployment"]
        request_counts[deployment] = request_counts.get(deployment, 0) + 1
        if row["returned_model"] is not None:
            observed.setdefault(deployment, set()).add(row["returned_model"])
        max_prompt[deployment] = max(max_prompt.get(deployment, 0), row["prompt_tokens"] or 0)
    judge_parameters = eval_pageindex.judge_kwargs(judge_config.deployment)
    if is_reasoning_model(judge_config.deployment):
        judge_parameters["max_completion_tokens"] = judge_parameters.pop("max_tokens")
        judge_parameters["temperature"] = 1.0
    else:
        defaults = InstructorModelArgs()
        judge_parameters.update(temperature=defaults.temperature, top_p=defaults.top_p)
    if judge_config.temperature_note is not None:
        judge_parameters["temperature_note"] = judge_config.temperature_note
    manifest = {
        "status": status,
        "repeat_invalid": infra_failed and attempt == 2,
        "judge": {
            "id": judge_config.judge_id,
            "deployment": judge_config.deployment,
            "embedding_deployment": EMBEDDING_DEPLOYMENT,
            "instructor_mode": instructor_mode_for(judge_config.deployment),
            **judge_parameters,
        },
        "repeat": repeat,
        "attempt": attempt,
        "expected_models": expected,
        "returned_models": {deployment: sorted(models) for deployment, models in observed.items()},
        "versions": {package: metadata.version(package) for package in ("ragas", "instructor", "openai")},
        "concurrency": concurrency,
        "start_utc": start_utc,
        "end_utc": now_utc_iso(),
        "counts": counts,
        "request_counts": request_counts,
        "inputs_sha256": inputs_sha,
        "metric_validity": {
            system: {
                name: {"valid": summary["valid"], "reason": summary["valid_reason"], "counts": summary["counts"]}
                for name, summary in by_name.items()
            }
            for system, by_name in metrics.items()
        },
    }
    if smoke:
        manifest.update(smoke=True, max_prompt_tokens=max_prompt)
    write_once_json(out_dir / "results.json", {"status": status, "items": items, "metrics": metrics})
    write_once_json(out_dir / "manifest.json", manifest)
    return manifest


def evaluate_ragas_run(
    records: list[dict[str, Any]],
    golden_by_id: dict[str, dict[str, Any]],
    page_texts: dict[int, str],
    *,
    run_id: str | int,
    system: str,
    inputs_jsonl: Path | str,
    recorder_path: Path | str | None = None,
    use_proxy: bool = True,
    judge: str | None = None,
    embedding_model: str = "text-embedding-3-small",
    repeats: int = 3,
    client: Any = None,
    timeout: float | None = None,
    usage_log: Any = None,
    guard: ModelVersionGuard | None = None,
    llm_override: InstructorBaseRagasLLM | None = None,
    emb_override: BaseRagasEmbedding | None = None,
) -> dict[str, Any]:
    """Assemble write-once Ragas inputs and score all included items across repeats."""
    if int(repeats) < 1:
        raise ValueError(f"repeats must be >= 1, got {repeats!r}")
    _require_output_path(inputs_jsonl, "inputs_jsonl")
    if use_proxy:
        _require_output_path(recorder_path, "recorder_path")
    elif recorder_path is not None:
        raise ValueError("recorder_path must be None when use_proxy=False")

    assembled = build_ragas_inputs(
        records,
        golden_by_id,
        page_texts,
        run_id=run_id,
        out_jsonl=inputs_jsonl,
    )
    included = assembled["included"]
    excluded = assembled["excluded"]
    excluded_by_reason = assembled["excluded_by_reason"]

    metrics_map, recorder = build_s11_ragas_metrics(
        judge,
        embedding_model=embedding_model,
        client=client,
        timeout=timeout,
        usage_log=usage_log,
        guard=guard,
        llm_override=llm_override,
        emb_override=emb_override,
        recorder_path=recorder_path if use_proxy else None,
        run_id=run_id,
        system=system,
    )

    async def _run_all() -> list[dict[str, Any]]:
        rows_out: list[dict[str, Any]] = []
        for repeat in range(1, int(repeats) + 1):
            result = await judge_one_repeat(
                inputs_jsonl, assembled, None, repeat=repeat, legacy_metrics=metrics_map, legacy_recorder=recorder,
            )
            rows_out.extend(result["items"])
        return rows_out

    item_rows = asyncio.run(_run_all())
    metric_summaries = {
        name: _summarize_metric_runs(
            name,
            item_rows,
            included_count=len(included),
            excluded_count=len(excluded),
            excluded_by_reason=excluded_by_reason,
            system=system,
        )
        for name in RAGAS_METRICS
    }

    return {
        "rules_version": METRICS_RULES_VERSION,
        "run_id": run_id,
        "system": system,
        "repeats": int(repeats),
        "inputs_jsonl": assembled["out_jsonl"],
        "recorder_path": str(recorder.record_path) if recorder is not None else None,
        "included_count": len(included),
        "excluded": excluded,
        "excluded_by_reason": excluded_by_reason,
        "items": item_rows,
        "metrics": metric_summaries,
    }


__all__ = [
    "RAGAS_INPUT_KEYS",
    "RAGAS_METRICS",
    "RECORDER_FIELDS",
    "RecordingRagasLLM",
    "WD_FAITHFULNESS_LABEL",
    "build_ragas_input_row",
    "build_ragas_inputs",
    "build_s11_ragas_metrics",
    "compute_ragas_input_sha256",
    "derive_judge_flags",
    "evaluate_ragas_run",
    "judge_one_repeat",
    "score_s11_item",
    "strip_citations",
    "write_ragas_inputs_jsonl",
]
