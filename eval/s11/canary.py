"""S11 canary (V2-09): a few paid calls on invented text through the real wrappers, before any tree build.

Usage (real, paid; never in tests):
  .venv\\Scripts\\python -m eval.s11.canary --real

Refuses while REGCLAW_STUB is set or without --real; takes the S11 paid lock; every call goes through the
existing wrappers and the cost ledger. Calls, all on the invented constants below (never guideline text,
never eval/s11/prompts/):
  (a) tree_continuation     one tree-lane LiteLLM call through litellm_usage_logger (the wrapper build_tree
                            installs): continuation shape user -> assistant text -> user, max_tokens 32000,
                            timeout 1200, the wrapper's default retries.
  (b) haiku_verifier        the real pi_agent.verify_with_usage (forced tool_choice report_verdicts).
  (c) navigator_first_turn  one Sonnet navigator first turn (tools, tool_choice auto, effort medium);
                            one response only, no tool execution.
  (d) count_tokens_wd/_pi   two free count_tokens calls: WD request shape and PI first-turn shape.
Writes a write-once folder <root>/<UTC %Y%m%dT%H%M%SZ>/canary.json (statuses, stop reasons, models, token
counts, cost, rate-limit header values, error class/message; no prompt or answer text).

Exit codes:
  0  (a)-(c) returned HTTP 200 and none stopped on max_tokens/length or refusal/content_filter
  1  otherwise (including any error on (a)-(c)); (d) failures are recorded but do not change the code
  2  refused: REGCLAW_STUB set or --real missing
  3  refused: paid lock held, or the output folder already exists
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
from decimal import Decimal
import importlib
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any, Callable

import anthropic

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "pageindex") not in sys.path:
    sys.path.insert(0, str(ROOT / "pageindex"))

from eval.s11.answer import build_wd_request  # noqa: E402
from eval.s11.ledger import (  # noqa: E402
    CostLedger,
    PaidLockHeld,
    UsageLogger,
    WriteOnceError,
    default_s11_paths,
    now_utc_iso,
    paid_lock,
    write_once_json,
)
from eval.s11.tree_build import (  # noqa: E402
    DEFAULT_MAX_CONCURRENCY,
    REGISTERED_INDEX_MODEL,
    REGISTERED_TREE_RESERVE_MAX_TOKENS,
    TREE_LITELLM_MAX_TOKENS,
    TREE_LITELLM_TIMEOUT_S,
)
import pi_agent  # noqa: E402
from pi_agent import TOOLS, build_pi_system_text  # noqa: E402
from pi_client import AnthropicRetryClient, litellm_usage_logger  # noqa: E402
from pi_common import Settings  # noqa: E402

CANARY_SCHEMA = "s11-canary-v1"
DEFAULT_CANARY_ROOT = ROOT / "data" / "runs" / "s11" / "canary"
FOLDER_TIME_FORMAT = "%Y%m%dT%H%M%SZ"
ERROR_MESSAGE_MAX_CHARS = 300
FAIL_STOP_REASONS = frozenset({"max_tokens", "refusal", "length", "content_filter"})

# ----------------------------------------------------------------------------- invented texts (no guideline text)
CANARY_RULES_TEXT = (
    "Answer only from the supplied pages of the Brastovian Quill Handbook. Cite every factual sentence as "
    "[p. N]. If the pages do not answer the question, reply: The guideline does not state this."
)
CANARY_TREE_MESSAGES = (
    {
        "role": "user",
        "content": (
            "List the section headings of the Brastovian Quill Handbook as a JSON list of objects with a title "
            "field: 1 Plimsoll Gears; 2 Tarnwick Valves; 3 Orrely Spindles."
        ),
    },
    {"role": "assistant", "content": '[{"title": "1 Plimsoll Gears"}'},
    {"role": "user", "content": "Please continue the JSON list from where it stopped and close it."},
)
CANARY_PAGES = {
    1: "Plimsoll gears are oiled every nine days with grevin paste.",
    2: "Tarnwick valves are tested at four quorns of pressure before each shift.",
}
CANARY_ANSWER = (
    "Plimsoll gears are oiled every nine days with grevin paste [p. 1]. "
    "Tarnwick valves are tested at four quorns of pressure before each shift [p. 2]."
)
CANARY_REC = SimpleNamespace(
    title="Brastovian Quill Handbook",
    version="v0",
    page_count=3,
    doc_description="An invented handbook used only by the S11 canary.",
)
CANARY_OUTLINE = (
    {"title": "Plimsoll Gears", "node_id": "0000", "start_index": 1, "end_index": 1,
     "summary": "Oiling interval for plimsoll gears.", "nodes": []},
    {"title": "Tarnwick Valves", "node_id": "0001", "start_index": 2, "end_index": 2,
     "summary": "Pressure test for tarnwick valves.", "nodes": []},
    {"title": "Orrely Spindles", "node_id": "0002", "start_index": 3, "end_index": 3,
     "summary": "Storage of orrely spindles.", "nodes": []},
)
CANARY_QUESTION = "How often are plimsoll gears oiled?"

_RATELIMIT_KEYS = (
    "ratelimit_requests_limit",
    "ratelimit_requests_remaining",
    "ratelimit_input_tokens_limit",
    "ratelimit_input_tokens_remaining",
    "ratelimit_output_tokens_limit",
    "ratelimit_output_tokens_remaining",
    "retry_after_s",
)


class CanaryRefused(RuntimeError):
    """Raised when the canary preconditions (--real, REGCLAW_STUB unset) are not met."""


def build_navigator_first_turn_request(
    rec: Any,
    structure: Any,
    question: str,
    s: Settings,
    *,
    rules_text: str | None = None,
) -> dict[str, Any]:
    """Copy of the navigator's first messages.create kwargs (pageindex/pi_agent.py:305-319; D12 option a).

    A test pins this against run_agent's captured first-turn kwargs and against precount's request.
    """
    system_text = build_pi_system_text(rec, list(structure), s, rules_text=rules_text)
    return {
        "model": s.agent_model,
        "max_tokens": s.agent_max_tokens,
        "system": [{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}],
        "tools": TOOLS,
        "tool_choice": {"type": "auto"},
        "output_config": {"effort": s.answer_effort},
        "messages": [{"role": "user", "content": question}],
        "timeout": s.agent_timeout_s,
    }


class _RecordingUsageLogger(UsageLogger):
    """UsageLogger that also keeps the (text-free) rows it writes, so each call's status/headers can be read."""

    def __init__(self, log_path: Path | str) -> None:
        super().__init__(log_path)
        self.rows: list[dict[str, Any]] = []

    def log(self, **kwargs: Any) -> dict[str, Any]:
        row = super().log(**kwargs)
        self.rows.append(row)
        return row


class _CreateRecorder:
    """Thin proxy over a wrapped client's messages.create that keeps the responses (for stop_reason)."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self.responses: list[Any] = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs: Any) -> Any:
        resp = self._client.messages.create(**kwargs)
        self.responses.append(resp)
        return resp


def _default_sdk_factory(timeout_s: float) -> Any:
    # Same construction as pageindex/pi_agent.py:697, :716 and eval/s11/precount.py:119.
    return anthropic.Anthropic(max_retries=0, timeout=timeout_s)


def _run_call(
    name: str,
    lane: str,
    model_requested: str,
    fn: Callable[[], tuple[Any, Any]],
    *,
    ledger: CostLedger,
    usage: _RecordingUsageLogger,
) -> dict[str, Any]:
    start = len(usage.rows)
    spent_before = ledger.spent_usd
    stop_reason: Any = None
    model_returned: Any = None
    error_class: str | None = None
    error_message: str | None = None
    try:
        stop_reason, model_returned = fn()
    except Exception as exc:  # recorded; the next call still runs
        stop_reason = getattr(exc, "stop_reason", None)
        model_returned = getattr(exc, "model_returned", None)
        error_class = type(exc).__name__
        error_message = str(exc)[:ERROR_MESSAGE_MAX_CHARS]
    rows = usage.rows[start:]
    last = rows[-1] if rows else {}
    delta = ledger.spent_usd - spent_before
    return {
        "name": name,
        "lane": lane,
        "model_requested": model_requested,
        "model_returned": model_returned if model_returned is not None else last.get("model_returned"),
        "http_status": last.get("status_code"),
        "stop_reason": stop_reason,
        "input_tokens": int(last.get("input_tokens") or 0),
        "output_tokens": int(last.get("output_tokens") or 0),
        "cache_read_input_tokens": int(last.get("cache_read_input_tokens") or 0),
        "cache_creation_input_tokens": int(last.get("cache_creation_input_tokens") or 0),
        "thinking_tokens": last.get("thinking_tokens"),
        "cost_usd": "0" if delta == 0 else str(delta),  # avoid "0E-10" from quantized Decimals
        "attempts": len(rows),
        "ratelimit": {key: last.get(key) for key in _RATELIMIT_KEYS},
        "error_class": error_class,
        "error_message": error_message,
    }


def canary_exit_code(calls: list[dict[str, Any]]) -> int:
    """0 only if calls (a)-(c) returned HTTP 200, raised nothing, and stopped on no max_tokens/refusal."""
    for call in calls[:3]:
        if call["http_status"] != 200 or call["error_class"] is not None:
            return 1
        if call["stop_reason"] in FAIL_STOP_REASONS:
            return 1
    return 0


def run_canary(
    *,
    real: bool,
    root: Path | str = DEFAULT_CANARY_ROOT,
    ledger_path: Path | str | None = None,
    usage_log_path: Path | str | None = None,
    lock_path: Path | str | None = None,
    sdk_factory: Callable[[float], Any] | None = None,
    litellm_module: Any = None,
    now_fn: Callable[[], datetime] | None = None,
    allow_stub_for_test: bool = False,
) -> tuple[int, dict[str, Any], Path]:
    """Run the canary calls. sdk_factory, litellm_module, now_fn and allow_stub_for_test are keyword-only test
    hooks (P-04); no CLI option or environment variable sets them."""
    if not allow_stub_for_test:
        if not real:
            raise CanaryRefused("Refusing canary without --real")
        if "REGCLAW_STUB" in os.environ:
            raise CanaryRefused("Refusing canary while REGCLAW_STUB is set; unset REGCLAW_STUB first")

    default_ledger, default_usage, default_lock = default_s11_paths(ROOT)
    ledger_abs = Path(ledger_path) if ledger_path is not None else default_ledger
    usage_abs = Path(usage_log_path) if usage_log_path is not None else default_usage
    lock_abs = Path(lock_path) if lock_path is not None else default_lock
    make_sdk = sdk_factory if sdk_factory is not None else _default_sdk_factory
    stamp = (now_fn() if now_fn is not None else datetime.now(timezone.utc)).strftime(FOLDER_TIME_FORMAT)

    with paid_lock(lock_path=lock_abs):
        folder = Path(root) / stamp
        try:
            folder.mkdir(parents=True, exist_ok=False)
        except FileExistsError as exc:
            raise WriteOnceError(f"Refusing to overwrite existing canary folder: {folder}") from exc

        s = Settings(answer_effort="medium")
        ledger = CostLedger(ledger_abs)
        usage = _RecordingUsageLogger(usage_abs)

        def tree_call() -> tuple[Any, Any]:
            with litellm_usage_logger(
                ledger,
                usage,
                tree_reserve_max_tokens=REGISTERED_TREE_RESERVE_MAX_TOKENS,
                call_timeout_s=TREE_LITELLM_TIMEOUT_S,
                max_concurrency=DEFAULT_MAX_CONCURRENCY,
                litellm_module=litellm_module,
            ):
                mod = litellm_module if litellm_module is not None else importlib.import_module("litellm")
                resp = mod.completion(
                    model=REGISTERED_INDEX_MODEL,
                    messages=[dict(m) for m in CANARY_TREE_MESSAGES],
                    drop_params=True,
                    max_retries=0,
                    max_tokens=TREE_LITELLM_MAX_TOKENS,
                )
            choices = getattr(resp, "choices", None) or []
            finish = getattr(choices[0], "finish_reason", None) if choices else None
            return finish, getattr(resp, "model", None)

        def verifier_call() -> tuple[Any, Any]:
            client = _CreateRecorder(
                AnthropicRetryClient(
                    make_sdk(s.verifier_timeout_s),
                    ledger=ledger,
                    usage_log=usage,
                    lane="verifier",
                    timeout_s=s.verifier_timeout_s,
                    default_max_tokens=s.verifier_max_tokens,
                )
            )
            pi_agent.verify_with_usage(client, s, CANARY_ANSWER, dict(CANARY_PAGES))
            resp = client.responses[-1]
            return getattr(resp, "stop_reason", None), getattr(resp, "model", None)

        def navigator_call() -> tuple[Any, Any]:
            client = AnthropicRetryClient(
                make_sdk(s.agent_timeout_s),
                ledger=ledger,
                usage_log=usage,
                lane="agent",
                timeout_s=s.agent_timeout_s,
                default_max_tokens=s.agent_max_tokens,
            )
            req = build_navigator_first_turn_request(
                CANARY_REC, copy.deepcopy(CANARY_OUTLINE), CANARY_QUESTION, s, rules_text=CANARY_RULES_TEXT
            )
            resp = client.messages.create(**req)
            return getattr(resp, "stop_reason", None), getattr(resp, "model", None)

        count_client = AnthropicRetryClient(
            make_sdk(s.agent_timeout_s),
            ledger=ledger,
            usage_log=usage,
            lane="count_tokens",
            timeout_s=s.agent_timeout_s,
        )

        def count_wd_call() -> tuple[Any, Any]:
            wd = build_wd_request(CANARY_QUESTION, dict(CANARY_PAGES), s=s, rules_text=CANARY_RULES_TEXT)
            count_client.messages.count_tokens(
                model=wd["model"], system=wd["system"], messages=wd["messages"], output_config=wd["output_config"]
            )
            return None, None

        def count_pi_call() -> tuple[Any, Any]:
            req = build_navigator_first_turn_request(
                CANARY_REC, copy.deepcopy(CANARY_OUTLINE), CANARY_QUESTION, s, rules_text=CANARY_RULES_TEXT
            )
            req.pop("max_tokens")
            req.pop("timeout")
            count_client.messages.count_tokens(**req)
            return None, None

        calls = [
            _run_call("tree_continuation", "tree", REGISTERED_INDEX_MODEL, tree_call, ledger=ledger, usage=usage),
            _run_call("haiku_verifier", "verifier", s.verifier_model, verifier_call, ledger=ledger, usage=usage),
            _run_call("navigator_first_turn", "agent", s.agent_model, navigator_call, ledger=ledger, usage=usage),
            _run_call("count_tokens_wd", "count_tokens", s.agent_model, count_wd_call, ledger=ledger, usage=usage),
            _run_call("count_tokens_pi", "count_tokens", s.agent_model, count_pi_call, ledger=ledger, usage=usage),
        ]
        code = canary_exit_code(calls)
        doc = {
            "schema": CANARY_SCHEMA,
            "created_utc": now_utc_iso(),
            "settings": {
                "tree_model": REGISTERED_INDEX_MODEL,
                "agent_model": s.agent_model,
                "verifier_model": s.verifier_model,
                "tree_max_tokens": TREE_LITELLM_MAX_TOKENS,
                "verifier_max_tokens": s.verifier_max_tokens,
                "agent_max_tokens": s.agent_max_tokens,
                "tree_timeout_s": TREE_LITELLM_TIMEOUT_S,
                "verifier_timeout_s": s.verifier_timeout_s,
                "agent_timeout_s": s.agent_timeout_s,
                "effort": s.answer_effort,
                "max_concurrency": DEFAULT_MAX_CONCURRENCY,
            },
            "calls": calls,
            "total_cost_usd": str(sum((Decimal(c["cost_usd"]) for c in calls), Decimal("0"))),
            "exit_code": code,
        }
        write_once_json(folder / "canary.json", doc)
    return code, doc, folder


def _fmt(val: Any) -> str:
    return "-" if val is None else str(val)


def summary_lines(doc: dict[str, Any]) -> list[str]:
    """Printed summary: per call name/status/stop_reason/model/tokens/cost, then the rate-limit limits seen."""
    lines = [
        f"{c['name']} status={_fmt(c['http_status'])} stop_reason={_fmt(c['stop_reason'])} "
        f"model={_fmt(c['model_returned'])} input_tokens={c['input_tokens']} output_tokens={c['output_tokens']} "
        f"cost_usd={c['cost_usd']}"
        for c in doc["calls"]
    ]
    for c in doc["calls"]:
        rl = c["ratelimit"]
        limits = (rl["ratelimit_requests_limit"], rl["ratelimit_input_tokens_limit"], rl["ratelimit_output_tokens_limit"])
        if any(v is not None for v in limits):
            lines.append(
                f"ratelimit {c['name']} requests_limit={_fmt(limits[0])} "
                f"input_tokens_limit={_fmt(limits[1])} output_tokens_limit={_fmt(limits[2])}"
            )
    return lines


def main(argv: list[str] | None = None) -> int:
    default_ledger, default_usage, default_lock = default_s11_paths(ROOT)
    ap = argparse.ArgumentParser(prog="python -m eval.s11.canary", description="S11 paid canary on invented text.")
    ap.add_argument("--real", action="store_true", help="Required flag confirming the paid canary run")
    ap.add_argument("--root", default=str(DEFAULT_CANARY_ROOT), help="Canary root (default: data/runs/s11/canary)")
    ap.add_argument("--ledger", default=str(default_ledger), help="Cost ledger JSONL path")
    ap.add_argument("--usage-log", default=str(default_usage), help="Usage log JSONL path")
    ap.add_argument("--lock", default=str(default_lock), help="Paid lock file path")
    args = ap.parse_args(argv)
    try:
        code, doc, folder = run_canary(
            real=args.real,
            root=args.root,
            ledger_path=args.ledger,
            usage_log_path=args.usage_log,
            lock_path=args.lock,
        )
    except CanaryRefused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except (PaidLockHeld, WriteOnceError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3
    except Exception as exc:
        print(f"FAILED: {type(exc).__name__}", file=sys.stderr)
        return 1
    for line in summary_lines(doc):
        print(line)
    print(f"written {folder / 'canary.json'}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "CANARY_ANSWER",
    "CANARY_OUTLINE",
    "CANARY_PAGES",
    "CANARY_QUESTION",
    "CANARY_REC",
    "CANARY_RULES_TEXT",
    "CANARY_SCHEMA",
    "CANARY_TREE_MESSAGES",
    "CanaryRefused",
    "DEFAULT_CANARY_ROOT",
    "build_navigator_first_turn_request",
    "canary_exit_code",
    "main",
    "run_canary",
    "summary_lines",
]
