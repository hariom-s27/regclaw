"""S11 Azure canary (HA-02): three calls on invented text through the judging path's guarded Azure client.

Usage (real; never in tests):
  .venv\\Scripts\\python -m eval.s11.azure_canary --real

Refuses while REGCLAW_STUB is set or without --real; takes the S11 paid lock; creates a write-once folder
<root>/<UTC %Y%m%dT%H%M%SZ>/. The client is the one judging builds (ragas_inputs._make_judging_client: a genuine
openai.AsyncOpenAI on the guarded httpx transport, its retry rule and its usage logger), with a ModelVersionGuard
holding the expected model strings from ragas_inputs.JUDGE_CONFIGS and EMBEDDING_DEPLOYMENT (never retyped here).
Calls, all on the invented constants below:
  (a) primary      gpt-4.1-mini deployment, one chat completion, max_tokens 16
  (b) sensitivity  gpt-5-mini deployment, one chat completion, reasoning_effort "low", max_completion_tokens 256
  (c) embedding    text-embedding-3-small deployment, one embedding of one invented sentence
Writes azure_canary.json (no prompt or answer text, no key or header values) and usage.jsonl (one text-free row
per HTTP attempt, written by the judging usage logger). Azure usage is not billed against the Anthropic cap.

Exit codes:
  0  all three calls returned HTTP 200 and the returned model matched the expected string
  1  otherwise (any error, mismatch or non-200)
  2  refused: REGCLAW_STUB set or --real missing
  3  refused: paid lock held, or the output folder already exists
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import time
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "pageindex") not in sys.path:
    sys.path.insert(0, str(ROOT / "pageindex"))

from eval.s11 import ragas_inputs  # noqa: E402
from eval.s11.ledger import (  # noqa: E402
    PaidLockHeld,
    WriteOnceError,
    default_s11_paths,
    now_utc_iso,
    paid_lock,
    write_once_json,
)
from pi_client import ModelVersionChangedError, ModelVersionGuard  # noqa: E402

AZURE_CANARY_SCHEMA = "s11-azure-canary-v1"
DEFAULT_AZURE_CANARY_ROOT = ROOT / "data" / "runs" / "s11" / "azure_canary"
FOLDER_TIME_FORMAT = "%Y%m%dT%H%M%SZ"
ERROR_MESSAGE_MAX_CHARS = 300
REDACTED = "[redacted]"

# ----------------------------------------------------------------------------- invented texts (no guideline text)
CANARY_CHAT_TEXT = "In one word, what colour is the Vexmor plinth in the Quindle yard?"
CANARY_EMBED_TEXT = "The Vexmor plinth is polished with dravel wax every ninth morning."

PRIMARY_MAX_TOKENS = 16
SENSITIVITY_REASONING_EFFORT = "low"
SENSITIVITY_MAX_COMPLETION_TOKENS = 256


class AzureCanaryRefused(RuntimeError):
    """Raised when the canary preconditions (--real, REGCLAW_STUB unset) are not met."""


def _call_specs() -> list[tuple[str, str, str, str, dict[str, Any]]]:
    """(name, deployment, expected model, kind, extra request kwargs), read from the judging config at call time."""
    primary = ragas_inputs.JUDGE_CONFIGS["primary"]
    sensitivity = ragas_inputs.JUDGE_CONFIGS["sensitivity"]
    embedding = ragas_inputs.EMBEDDING_DEPLOYMENT
    return [
        ("primary", primary.deployment, primary.expected_model, "chat", {"max_tokens": PRIMARY_MAX_TOKENS}),
        (
            "sensitivity", sensitivity.deployment, sensitivity.expected_model, "chat",
            {
                "reasoning_effort": SENSITIVITY_REASONING_EFFORT,
                "max_completion_tokens": SENSITIVITY_MAX_COMPLETION_TOKENS,
            },
        ),
        # The judging path expects the embedding deployment to return its own name (ragas_inputs.py:979).
        ("embedding", embedding, embedding, "embedding", {}),
    ]


def expected_models() -> dict[str, str]:
    """Deployment -> expected returned model string, from the judging config place (J-15)."""
    return {deployment: expected for _, deployment, expected, _, _ in _call_specs()}


def find_version_error(exc: BaseException) -> ModelVersionChangedError | None:
    """Return a ModelVersionChangedError (incl. ExpectedModelMismatchError) found in exc or what it wraps."""
    pending: list[BaseException | None] = [exc]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, ModelVersionChangedError):
            return current
        for attempt in getattr(current, "failed_attempts", None) or ():
            pending.append(getattr(attempt, "exception", None))
        pending.append(current.__cause__)
        pending.append(current.__context__)
    return None


def scrub(text: str, secrets: tuple[str, ...]) -> str:
    """Replace every secret value, then cut to ERROR_MESSAGE_MAX_CHARS."""
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, REDACTED)
    return out[:ERROR_MESSAGE_MAX_CHARS]


def _default_client_factory(usage_log: Any, guard: ModelVersionGuard) -> Any:
    # The judging path's own factory (D1); looked up at call time, never edited.
    return ragas_inputs._make_judging_client(usage_log, guard)


async def _one_call(
    client: Any,
    usage: Any,
    spec: tuple[str, str, str, str, dict[str, Any]],
    secrets: tuple[str, ...],
) -> dict[str, Any]:
    name, deployment, expected, kind, extra = spec
    start = len(usage.sink.rows)
    model_returned: Any = None
    finish_reason: Any = None
    mismatch = False
    error_class: str | None = None
    error_message: str | None = None
    t0 = time.perf_counter()
    try:
        if kind == "chat":
            resp = await client.chat.completions.create(
                model=deployment,
                messages=[{"role": "user", "content": CANARY_CHAT_TEXT}],
                **extra,
            )
            choices = getattr(resp, "choices", None) or []
            finish_reason = getattr(choices[0], "finish_reason", None) if choices else None
        else:
            resp = await client.embeddings.create(model=deployment, input=CANARY_EMBED_TEXT)
        model_returned = getattr(resp, "model", None)
    except Exception as exc:  # recorded; the next call still runs
        found = find_version_error(exc)
        err: BaseException = exc
        if found is not None:
            mismatch = True
            model_returned = found.observed_model
            err = found
        error_class = type(err).__name__
        error_message = scrub(str(err), secrets)
    latency = time.perf_counter() - t0
    rows = usage.sink.rows[start:]
    last = rows[-1] if rows else {}
    total = last.get("total_tokens")
    tokens = (
        None
        if total is None
        else {"prompt": last.get("prompt_tokens"), "completion": last.get("completion_tokens"), "total": total}
    )
    return {
        "name": name,
        "deployment": deployment,
        "model_expected": expected,
        "model_returned": None if model_returned is None else str(model_returned),
        "mismatch": mismatch,
        "http_status": last.get("status_code"),
        "finish_reason": finish_reason if kind == "chat" else None,
        "tokens": tokens,
        "latency_s": round(latency, 4),
        "attempts": len(rows),
        "error_class": error_class,
        "error_message": error_message,
    }


async def _run_calls(
    factory: Callable[[Any, ModelVersionGuard], Any],
    usage: Any,
    guard: ModelVersionGuard,
) -> list[dict[str, Any]]:
    secrets = (os.environ.get("AZURE_OPENAI_API_KEY", ""),)
    calls: list[dict[str, Any]] = []
    async with factory(usage, guard) as client:
        for spec in _call_specs():
            calls.append(await _one_call(client, usage, spec, secrets))
    return calls


def match_label(call: dict[str, Any]) -> str:
    """'no' on a recorded mismatch, 'yes' if the returned string equals the expected one, '-' otherwise."""
    if call["mismatch"]:
        return "no"
    if call["model_returned"] is not None and call["model_returned"] == call["model_expected"]:
        return "yes"
    return "-"


def azure_canary_exit_code(calls: list[dict[str, Any]]) -> int:
    """0 only if exactly three calls all returned HTTP 200, raised nothing, and matched."""
    if len(calls) != 3:
        return 1
    for call in calls:
        if call["http_status"] != 200 or call["error_class"] is not None or match_label(call) != "yes":
            return 1
    return 0


def run_azure_canary(
    *,
    real: bool,
    root: Path | str = DEFAULT_AZURE_CANARY_ROOT,
    lock_path: Path | str | None = None,
    client_factory: Callable[[Any, ModelVersionGuard], Any] | None = None,
    now_fn: Callable[[], datetime] | None = None,
    allow_stub_for_test: bool = False,
) -> tuple[int, dict[str, Any], Path]:
    """Run the three canary calls. client_factory, now_fn and allow_stub_for_test are keyword-only test hooks;
    no CLI option or environment variable sets them."""
    if not allow_stub_for_test:
        if not real:
            raise AzureCanaryRefused("Refusing Azure canary without --real")
        if "REGCLAW_STUB" in os.environ:
            raise AzureCanaryRefused("Refusing Azure canary while REGCLAW_STUB is set; unset REGCLAW_STUB first")

    _, _, default_lock = default_s11_paths(ROOT)
    lock_abs = Path(lock_path) if lock_path is not None else default_lock
    factory = client_factory if client_factory is not None else _default_client_factory
    stamp = (now_fn() if now_fn is not None else datetime.now(timezone.utc)).strftime(FOLDER_TIME_FORMAT)

    with paid_lock(lock_path=lock_abs):
        folder = Path(root) / stamp
        try:
            folder.mkdir(parents=True, exist_ok=False)
        except FileExistsError as exc:
            raise WriteOnceError(f"Refusing to overwrite existing Azure canary folder: {folder}") from exc
        usage = ragas_inputs._JudgingUsageLog(folder / "usage.jsonl")
        guard = ModelVersionGuard(expected_models=expected_models())
        calls = asyncio.run(_run_calls(factory, usage, guard))
        code = azure_canary_exit_code(calls)
        doc = {
            "schema": AZURE_CANARY_SCHEMA,
            "created_utc": now_utc_iso(),
            "calls": calls,
            "exit_code": code,
        }
        write_once_json(folder / "azure_canary.json", doc)
    return code, doc, folder


def _fmt(val: Any) -> str:
    return "-" if val is None else str(val)


def summary_lines(doc: dict[str, Any]) -> list[str]:
    """One printed line per call: name, status, expected, returned, match, total tokens."""
    return [
        f"{c['name']} status={_fmt(c['http_status'])} expected={c['model_expected']} "
        f"returned={_fmt(c['model_returned'])} match={match_label(c)} "
        f"tokens={_fmt(c['tokens']['total'] if c['tokens'] else None)}"
        for c in doc["calls"]
    ]


def main(argv: list[str] | None = None) -> int:
    _, _, default_lock = default_s11_paths(ROOT)
    ap = argparse.ArgumentParser(
        prog="python -m eval.s11.azure_canary", description="S11 Azure canary on invented text."
    )
    ap.add_argument("--real", action="store_true", help="Required flag confirming the real Azure canary run")
    ap.add_argument(
        "--root", default=str(DEFAULT_AZURE_CANARY_ROOT), help="Canary root (default: data/runs/s11/azure_canary)"
    )
    ap.add_argument("--lock", default=str(default_lock), help="Paid lock file path")
    args = ap.parse_args(argv)
    try:
        code, doc, folder = run_azure_canary(real=args.real, root=args.root, lock_path=args.lock)
    except AzureCanaryRefused as exc:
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
    print(f"written {folder / 'azure_canary.json'}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "AZURE_CANARY_SCHEMA",
    "AzureCanaryRefused",
    "CANARY_CHAT_TEXT",
    "CANARY_EMBED_TEXT",
    "DEFAULT_AZURE_CANARY_ROOT",
    "azure_canary_exit_code",
    "expected_models",
    "find_version_error",
    "main",
    "match_label",
    "run_azure_canary",
    "scrub",
    "summary_lines",
]
