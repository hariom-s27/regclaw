"""S11-G canary (S11G1-12) and judge probe (S11G1-13) for the provisional (GPT) arm S11-G, on invented text only.

Usage (real, paid; never in tests):
  .venv\\Scripts\\python -m eval.s11.s11g_canary --real
  .venv\\Scripts\\python -m eval.s11.s11g_canary --judge-probe --real

Both refuse without --real or while REGCLAW_STUB is set (exit 2), take the shared S11 paid lock and create a
write-once folder <root>/<UTC %Y%m%dT%H%M%SZ>/ (exit 3 if the lock is held or the folder exists). The two modes
never run together. No prompt, page or answer text is printed or written; error messages are scrubbed of the
key and cut to 300 characters.

Main canary (data/runs/s11g/canary/): settings pageindex/pi_settings_s11g.yaml, prices pageindex/pi_prices_s11g.yaml,
this arm's ledger and usage log (pi_common.s11g_run_paths); ledger cap = min(30.0, spent before + 2.0) USD.
Items, in order (a failed item is recorded and the next one runs; a cap refusal anywhere, or a model mismatch in
pi_item or a wd item, ends the canary; a model mismatch in tree_call is recorded and only fails the exit code):
  tree_call   one LiteLLM completion for the S11-G index model through litellm_usage_logger with the kwargs of
              index_backend(settings), in PageIndex's own call shape.
  pi_item     the real eval.s11.answer.run_pi_answer on an invented 8-page PDF (PyMuPDF), a hand-written 4-section
              tree and a run-local store and manifest inside the canary folder.
  wd_item_1/2 the real run_wd_answer on 116 invented pages (200,000 characters) built with random.Random("s11g-canary").
The Azure answer clients are built inside answer_question / answer_from_pages; during the run only, the name
azure_messages.azure_answer_client is replaced by a wrapper that keeps a reference to each client (for .stats and
.last_rate_limits) and is restored afterwards, also on errors.

Exit codes (main canary):
  0  tree_call returned 200 with a non-empty reply and the expected model; pi_item and both wd items have status
     "ok" and check_status "checked"; pi_item made >= 2 agent calls and fetched >= 1 page; forced_tool_missing and
     invalid_tool_json are 0 everywhere; every returned model equals the expected string
  1  otherwise (right or wrong answers never decide the code)
  2  refused: REGCLAW_STUB set or --real missing
  3  refused: paid lock held, or the output folder already exists

Judge probe (data/runs/s11g/judge_probe/): two known-answer Ragas faithfulness rows (K1 supported, K2 unsupported)
on invented text with --probe-judge (gpt-oss-120b or gpt-4.1-mini) through ragas_inputs._make_judging_client and
build_s11_ragas_metrics. Exit 0 only if every HTTP status is 200, both scores are finite floats, every returned
model name contains the deployment name, every call uses < 8192 completion tokens, K1 >= 0.8 and K2 <= 0.2.
Cost is computed from the recorded tokens and the S11-G price table; it is not written to the ledger. Score
values are written to judge_probe.json (invented text) and never printed.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import random
import sys
import time
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "pageindex") not in sys.path:
    sys.path.insert(0, str(ROOT / "pageindex"))

from eval.s11 import answer as s11_answer  # noqa: E402  (imports pi_agent as a top-level module, answer.py:15-19)
from eval.s11.ledger import (  # noqa: E402
    CapExceededError,
    CostLedger,
    PaidLockHeld,
    UsageLogger,
    WriteOnceError,
    compute_actual_cost_usd,
    default_s11_paths,
    load_prices,
    now_utc_iso,
    paid_lock,
    write_once_json,
)
from eval.s11.tree_build import DEFAULT_MAX_CONCURRENCY, TREE_LITELLM_TIMEOUT_S  # noqa: E402
import azure_messages  # noqa: E402
import pi_agent  # noqa: E402
from pi_client import ModelVersionChangedError, ModelVersionGuard, litellm_usage_logger  # noqa: E402
from pi_common import (  # noqa: E402
    AZURE_ANSWER_MODEL,
    EXPECTED_AZURE_ANSWER_MODELS,
    DocRecord,
    Manifest,
    Settings,
    index_backend,
    is_reasoning_model,
    load_settings,
    s11g_run_paths,
    save_manifest,
    sha256_file,
)

CANARY_SCHEMA = "s11g-canary-v1"
PROBE_SCHEMA = "s11g-judge-probe-v2"
LABEL = "provisional (GPT)"
DEFAULT_CANARY_ROOT = ROOT / "data" / "runs" / "s11g" / "canary"
DEFAULT_PROBE_ROOT = ROOT / "data" / "runs" / "s11g" / "judge_probe"
S11G_SETTINGS_PATH = ROOT / "pageindex" / "pi_settings_s11g.yaml"
S11G_PRICES_PATH = ROOT / "pageindex" / "pi_prices_s11g.yaml"
FOLDER_TIME_FORMAT = "%Y%m%dT%H%M%SZ"
ERROR_MESSAGE_MAX_CHARS = 300
REDACTED = "[redacted]"
CAP_CEILING_USD = Decimal("30.0")
RUN_STOP_USD = Decimal("2.0")
EXPECTED_MODEL = EXPECTED_AZURE_ANSWER_MODELS[AZURE_ANSWER_MODEL]
PROBE_JUDGE = "gpt-oss-120b"
PROBE_JUDGES = ("gpt-oss-120b", "gpt-4.1-mini")
PROBE_PASS_K1_MIN = 0.8
PROBE_PASS_K2_MAX = 0.2
PROBE_MAX_COMPLETION_TOKENS = 8192
ITEM_NAMES = ("tree_call", "pi_item", "wd_item_1", "wd_item_2")
ANSWER_ITEMS = ("pi_item", "wd_item_1", "wd_item_2")

# ----------------------------------------------------------------------------- invented texts (no guideline text)
TREE_MESSAGES = (
    {
        "role": "user",
        "content": (
            "Return only a JSON object with the keys gate_colour and cart_limit for the invented Quindle yard, "
            "where the gate is brask and a cart carries nine bales."
        ),
    },
)

# Ordinary filler words; none of the invented fact words below appears here.
FILLER_WORDS = (
    "river", "stone", "table", "window", "garden", "morning", "paper", "letter", "basket", "bridge", "candle",
    "chair", "cloud", "corner", "door", "field", "finger", "forest", "friend", "glass", "hammer", "harbour",
    "hill", "house", "island", "kettle", "ladder", "lamp", "leaf", "market", "meadow", "mirror", "mountain",
    "needle", "orchard", "pencil", "pillow", "pocket", "road", "roof", "room", "rope", "salt", "shelf", "ship",
    "shoe", "shop", "sister", "street", "summer", "tower", "town", "train", "tree", "valley", "village", "wall",
    "water", "wheel", "winter", "quiet", "simple", "early", "late", "small", "large", "green", "warm", "cold",
    "slow", "quick", "bright", "soft", "open", "narrow", "near", "under", "over", "beside", "along",
)

PI_FAMILY = "vexmor-yard"
PI_VERSION = "canary"
PI_TITLE = "Vexmor Yard Handbook"
PI_DOC_DESCRIPTION = "An invented handbook used only by the S11-G canary."
PI_PAGES = 8
PI_PAGE_CHARS = 1200
PI_ANSWER_PAGE = 6
PI_FACT = "The brask lantern above the north shed is lit at the ninth bell."
PI_QUESTION = "At which bell is the brask lantern above the north shed lit?"
PI_SECTIONS = (
    ("0000", "Yard Layout", 1, 2, "Paths, walls and open ground of the yard."),
    ("0001", "Gate Care", 3, 4, "Cleaning and repair of the yard gates."),
    ("0002", "Cart Rules", 5, 6, "Loading and moving carts in the yard."),
    ("0003", "Winter Stores", 7, 8, "Keeping supplies through the cold months."),
)
PI_SEED = "s11g-canary-pi"

WD_SEED = "s11g-canary"
WD_PAGES = 116
WD_TOTAL_CHARS = 200_000
WD_FACTS = {
    37: "The Quindle yard gate is painted dravel blue every spring.",
    88: "A Vexmor cart may carry at most nine bales of tarlow straw.",
}
WD_ITEMS = (
    ("wd_item_1", "What colour is the Quindle yard gate painted every spring?", 37),
    ("wd_item_2", "How many bales of tarlow straw may a Vexmor cart carry at most?", 88),
)

PROBE_QUESTION = "What is the Vexmor plinth polished with?"
PROBE_ANSWER = "The Vexmor plinth is polished with dravel wax."
PROBE_CONTEXT = "The Vexmor plinth in the Quindle yard is polished with dravel wax every ninth morning."
PROBE_K2_QUESTION = "Who painted the gate of the Quindle yard?"
PROBE_K2_ANSWER = "The gate of the Quindle yard was painted green by Orrin Tasp in one afternoon."
PROBE_ROWS = (
    ("K1", PROBE_QUESTION, PROBE_ANSWER, [PROBE_CONTEXT]),
    ("K2", PROBE_K2_QUESTION, PROBE_K2_ANSWER, [PROBE_CONTEXT]),
)


class CanaryRefused(RuntimeError):
    """Raised when the preconditions (--real, REGCLAW_STUB unset) are not met."""


class CanarySafetyError(RuntimeError):
    """Raised when a safety check fails (C1-R5): settings, module identity, run-local store."""


# ----------------------------------------------------------------------------- small helpers
def _scrub_full(text: str, secrets: tuple[str, ...]) -> str:
    """Replace every secret value without truncating."""
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, REDACTED)
    return out


def scrub(text: str, secrets: tuple[str, ...]) -> str:
    """Replace every secret value, then cut to ERROR_MESSAGE_MAX_CHARS."""
    return _scrub_full(text, secrets)[:ERROR_MESSAGE_MAX_CHARS]


def _secrets() -> tuple[str, ...]:
    return (os.environ.get("AZURE_OPENAI_API_KEY", ""),)


def _usd(val: Any) -> str:
    d = Decimal(str(val))
    return "0" if d == 0 else format(d.normalize(), "f")


def _find_in_chain(exc: BaseException | None, cls: type) -> BaseException | None:
    pending: list[BaseException | None] = [exc]
    seen: set[int] = set()
    while pending:
        cur = pending.pop()
        if cur is None or id(cur) in seen:
            continue
        seen.add(id(cur))
        if isinstance(cur, cls):
            return cur
        for attempt in getattr(cur, "failed_attempts", None) or ():
            pending.append(getattr(attempt, "exception", None))
        pending.append(cur.__cause__)
        pending.append(cur.__context__)
    return None


def cap_for(spent_before: Decimal) -> Decimal:
    """S11G1-12: ledger cap = min(30.0, already spent + 2.0) USD (spent = settled amounts)."""
    return min(CAP_CEILING_USD, Decimal(spent_before) + RUN_STOP_USD)


def check_settings(s: Settings) -> None:
    """The canary runs only on the S11-G arm settings."""
    if s.answer_provider != "azure_openai":
        raise CanarySafetyError(f"S11-G canary needs answer_provider 'azure_openai', got {s.answer_provider!r}")
    if s.agent_model != AZURE_ANSWER_MODEL or s.verifier_model != AZURE_ANSWER_MODEL:
        raise CanarySafetyError("S11-G canary needs agent_model and verifier_model 'gpt-5-mini'")


def check_module_identity() -> None:
    """Every call site must look the adapter name up in the same top-level module (answer.py:203/254,
    pi_agent.py:700/729); otherwise the client capture would see nothing."""
    if sys.modules.get("azure_messages") is not azure_messages:
        raise CanarySafetyError("sys.modules['azure_messages'] is not the module the canary patches")
    if pi_agent.__package__:
        raise CanarySafetyError(f"pi_agent was imported as a package ({pi_agent.__package__!r}); "
                                "its relative import would bypass the client capture")


def check_store_dir(store_dir: Path, folder: Path) -> None:
    """The PI store must sit inside this canary folder and never be the normal store."""
    resolved = Path(store_dir).resolve()
    if not resolved.is_relative_to(Path(folder).resolve()):
        raise CanarySafetyError(f"PI store {resolved} is outside the canary folder")
    if resolved == Settings().store_dir.resolve() or resolved == load_settings(S11G_SETTINGS_PATH).store_dir.resolve():
        raise CanarySafetyError("PI store is the normal store")


class _RecordingUsageLogger(UsageLogger):
    """UsageLogger that also keeps the (text-free) rows it writes, so each item's tries can be read."""

    def __init__(self, log_path: Path | str) -> None:
        super().__init__(log_path)
        self.rows: list[dict[str, Any]] = []

    def log(self, **kwargs: Any) -> dict[str, Any]:
        row = super().log(**kwargs)
        self.rows.append(row)
        return row


class ClientCapture:
    """During the run only, azure_messages.azure_answer_client is replaced by a wrapper that calls the original
    and keeps (lane, client). sdk_factory and sleep_fn are test hooks (None in a real run)."""

    def __init__(self, *, sdk_factory: Callable[[float], Any] | None = None,
                 sleep_fn: Callable[[float], Any] | None = None) -> None:
        self.clients: list[tuple[str, Any]] = []
        self._sdk_factory = sdk_factory
        self._sleep_fn = sleep_fn

    @contextmanager
    def installed(self):
        check_module_identity()
        orig = azure_messages.azure_answer_client

        def wrapper(sdk_client: Any, **kw: Any) -> Any:
            if sdk_client is None and self._sdk_factory is not None:
                sdk_client = self._sdk_factory(kw["timeout_s"])
            if self._sleep_fn is not None:
                kw.setdefault("sleep_fn", self._sleep_fn)
            client = orig(sdk_client, **kw)
            self.clients.append((str(kw.get("lane")), client))
            return client

        azure_messages.azure_answer_client = wrapper
        try:
            yield self
        finally:
            azure_messages.azure_answer_client = orig


# ----------------------------------------------------------------------------- invented inputs
def _filler(rng: random.Random, n_chars: int) -> str:
    text = ""
    while len(text) < n_chars:
        words = [rng.choice(FILLER_WORDS) for _ in range(rng.randint(6, 14))]
        sentence = " ".join(words).capitalize() + "."
        text = sentence if not text else f"{text} {sentence}"
    return text[:n_chars]


def _page_with_fact(rng: random.Random, n_chars: int, fact: str | None) -> str:
    if fact is None:
        return _filler(rng, n_chars)
    body = _filler(rng, n_chars - len(fact) - 2)
    mid = len(body) // 2
    return f"{body[:mid]} {fact} {body[mid:]}"


def build_wd_pages() -> dict[int, str]:
    """116 pages, exactly 200,000 characters, the same on every run (string seed: no PYTHONHASHSEED effect)."""
    rng = random.Random(WD_SEED)
    base, extra = divmod(WD_TOTAL_CHARS, WD_PAGES)
    return {p: _page_with_fact(rng, base + (1 if p <= extra else 0), WD_FACTS.get(p)) for p in range(1, WD_PAGES + 1)}


def build_pi_page_texts() -> dict[int, str]:
    rng = random.Random(PI_SEED)
    return {p: _page_with_fact(rng, PI_PAGE_CHARS, PI_FACT if p == PI_ANSWER_PAGE else None)
            for p in range(1, PI_PAGES + 1)}


def build_pi_tree() -> dict[str, Any]:
    return {
        "doc_name": "vexmor_yard.pdf",
        "doc_description": PI_DOC_DESCRIPTION,
        "structure": [
            {"title": title, "node_id": nid, "start_index": a, "end_index": b, "summary": summary, "nodes": []}
            for nid, title, a, b, summary in PI_SECTIONS
        ],
    }


def build_pi_store(folder: Path, s: Settings) -> tuple[Settings, dict[str, Any]]:
    """Write the invented PDF, tree and manifest under <folder>/pi_store and return run-local settings."""
    import fitz  # PyMuPDF

    store = Path(folder) / "pi_store"
    pi_s = Settings(**{**s.model_dump(), "store_dir": store.resolve()})
    check_store_dir(pi_s.store_dir, folder)
    pdf_abs = Path(pi_s.store_dir) / "pdfs" / "vexmor_yard.pdf"
    tree_abs = Path(pi_s.store_dir) / "trees" / "vexmor_yard.json"
    pdf_abs.parent.mkdir(parents=True, exist_ok=False)
    tree_abs.parent.mkdir(parents=True, exist_ok=False)

    texts = build_pi_page_texts()
    doc = fitz.open()
    try:
        for p in range(1, PI_PAGES + 1):
            page = doc.new_page(width=595, height=842)
            spare = page.insert_textbox(fitz.Rect(50, 50, 545, 792), texts[p], fontsize=9)
            if spare < 0:
                raise CanarySafetyError(f"invented text does not fit on PDF page {p}")
        doc.save(str(pdf_abs))
    finally:
        doc.close()
    tree_abs.write_text(json.dumps(build_pi_tree(), indent=2), encoding="utf-8")

    pdf_sha = sha256_file(pdf_abs)
    rec = DocRecord(
        doc_id=f"{PI_FAMILY}@{PI_VERSION}",
        family=PI_FAMILY,
        title=PI_TITLE,
        version=PI_VERSION,
        sha256=pdf_sha,
        pdf_path=str(pdf_abs),
        tree_path=str(tree_abs),
        page_count=PI_PAGES,
        doc_description=PI_DOC_DESCRIPTION,
        index_mode="standard",
        index_model="hand-written (canary)",
        pageindex_version="none (hand-written tree)",
        built_at=datetime.now(timezone.utc),
        summary_model="hand-written (canary)",
        index_route="none",
        pageindex_commit="none (hand-written tree)",
    )
    save_manifest(pi_s, Manifest(documents={rec.doc_id: rec}))
    return pi_s, {"pi_pdf_sha256": pdf_sha, "pi_pages": PI_PAGES, "pi_answer_page": PI_ANSWER_PAGE,
                  "pi_store": "pi_store"}


# ----------------------------------------------------------------------------- one item
def _base_item(name: str) -> dict[str, Any]:
    item: dict[str, Any] = {
        "name": name,
        "status": "not_run",
        "stop_reason": None,
        "check_status": None,
        "model_expected": EXPECTED_MODEL,
        "model_returned": None,
        "verifier_model_returned": None,
        "mismatch": False,
        "tokens": {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0},
        "thinking_tokens": None,
        "latency_s": None,
        "tries": 0,
        "http_status_codes": [],
        "forced_calls": None,
        "forced_tool_missing": None,
        "invalid_tool_json": None,
        "last_rate_limits": {},
        "cost_usd": "0",
        "error_class": None,
        "error_message": None,
    }
    if name == "pi_item":
        item.update(agent_calls=None, pages_fetched=None)
    if name.startswith("wd_item"):
        item.update(cached_tokens=None, known_page=None, known_page_cited=None)
    return item


def _fill_from_rows(item: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    tok = item["tokens"]
    thinking: list[int] = []
    for r in rows:
        tok["input"] += int(r.get("input_tokens") or 0)
        tok["output"] += int(r.get("output_tokens") or 0)
        tok["cache_read"] += int(r.get("cache_read_input_tokens") or 0)
        tok["cache_write"] += int(r.get("cache_creation_input_tokens") or 0)
        if r.get("thinking_tokens") is not None:
            thinking.append(int(r["thinking_tokens"]))
    item["thinking_tokens"] = sum(thinking) if thinking else None
    item["tries"] = len(rows)
    item["http_status_codes"] = [r.get("status_code") for r in rows]


def _fill_from_clients(item: dict[str, Any], clients: list[tuple[str, Any]]) -> None:
    if not clients:
        if item["error_class"] is None:
            item["error_class"] = "capture_unavailable"
        return
    for key in ("forced_calls", "forced_tool_missing", "invalid_tool_json"):
        item[key] = sum(int(c.stats.get(key, 0)) for _, c in clients)
    item["last_rate_limits"] = {lane: dict(c.last_rate_limits) for lane, c in clients}
    if item["name"] == "pi_item":
        item["agent_calls"] = sum(int(c.stats.get("calls", 0)) for lane, c in clients if lane == "agent")


def _run_item(
    name: str,
    fn: Callable[[], Any],
    fill_result: Callable[[dict[str, Any], Any], None],
    *,
    ledger: CostLedger,
    usage: _RecordingUsageLogger,
    capture: ClientCapture,
) -> tuple[dict[str, Any], str | None]:
    """Run one item; return (record, end reason or None)."""
    item = _base_item(name)
    start_rows, start_clients, spent0 = len(usage.rows), len(capture.clients), ledger.spent_usd
    t0 = time.perf_counter()
    result: Any = None
    error: BaseException | None = None
    try:
        result = fn()
    except Exception as exc:  # recorded; the canary decides below whether to go on
        error = exc
    item["latency_s"] = round(time.perf_counter() - t0, 4)
    rows = usage.rows[start_rows:]
    _fill_from_rows(item, rows)
    if name in ANSWER_ITEMS:
        _fill_from_clients(item, capture.clients[start_clients:])
    item["cost_usd"] = _usd(ledger.spent_usd - spent0)

    cap = _find_in_chain(error, CapExceededError) is not None or any(r.get("status") == "cap_refused" for r in rows)
    drift = _find_in_chain(error, ModelVersionChangedError)
    if error is None:
        fill_result(item, result)
    else:
        err = drift if drift is not None else error
        item["status"] = "cap_refused" if cap else ("model_mismatch" if drift is not None else "error")
        item["error_class"] = type(err).__name__
        item["error_message"] = scrub(str(err), _secrets())
        if drift is not None:
            item["mismatch"] = True
            item["model_returned"] = getattr(drift, "observed_model", None)

    if cap:
        return item, "cap_refused"
    if item["mismatch"] and name != "tree_call":   # C1-R2: a tree_call mismatch only fails the exit code
        return item, "model_mismatch"
    return item, None


def _fill_tree(item: dict[str, Any], resp: Any) -> None:
    choices = getattr(resp, "choices", None) or []
    first = choices[0] if choices else None
    content = getattr(getattr(first, "message", None), "content", None) if first is not None else None
    item["stop_reason"] = getattr(first, "finish_reason", None) if first is not None else None
    model = getattr(resp, "model", None)
    item["model_returned"] = None if model is None else str(model)
    item["mismatch"] = item["model_returned"] != EXPECTED_MODEL
    details = getattr(getattr(resp, "usage", None), "completion_tokens_details", None)
    reasoning = getattr(details, "reasoning_tokens", None) if details is not None else None
    if reasoning is not None:
        item["thinking_tokens"] = int(reasoning)
    last_code = item["http_status_codes"][-1] if item["http_status_codes"] else None
    item["status"] = "ok" if last_code == 200 and isinstance(content, str) and content.strip() else "empty_reply"


def _fill_answer(item: dict[str, Any], rec: dict[str, Any]) -> None:
    item["status"] = rec["status"]
    item["stop_reason"] = rec["stop_reason"]
    item["check_status"] = rec["check_status"]
    item["model_returned"] = rec["model_returned"]
    item["verifier_model_returned"] = rec["verifier_model_returned"]
    if item["name"] == "pi_item":
        item["pages_fetched"] = len(rec["pages_given"])
    else:
        item["cached_tokens"] = int(rec["usage"]["total"]["cache_read"])
        cited = {p for claim in pi_agent.split_claims(rec["answer"] or "") for p in claim["pages"]}
        item["known_page_cited"] = item["known_page"] in cited   # information only


# ----------------------------------------------------------------------------- exit code and summary
def s11g_canary_exit_code(items: list[dict[str, Any]]) -> int:
    """S11G1-12 / C1-R2 exit rule (see the module docstring); right or wrong answers never count."""
    by = {i["name"]: i for i in items}
    if set(by) != set(ITEM_NAMES):
        return 1
    tree = by["tree_call"]
    if tree["status"] != "ok" or tree["mismatch"] or tree["model_returned"] != EXPECTED_MODEL:
        return 1
    if (tree["http_status_codes"] or [None])[-1] != 200:
        return 1
    for name in ANSWER_ITEMS:
        it = by[name]
        if it["status"] != "ok" or it["check_status"] != "checked" or it["mismatch"]:
            return 1
        if it["model_returned"] != EXPECTED_MODEL or it["verifier_model_returned"] != EXPECTED_MODEL:
            return 1
        if it["forced_tool_missing"] != 0 or it["invalid_tool_json"] != 0:
            return 1
    pi = by["pi_item"]
    if (pi["agent_calls"] or 0) < 2 or (pi["pages_fetched"] or 0) < 1:
        return 1
    return 0


def _fmt(val: Any) -> str:
    if val is None:
        return "-"
    if isinstance(val, bool):
        return "yes" if val else "no"
    return str(val)


def summary_lines(doc: dict[str, Any]) -> list[str]:
    """One line per item (numbers and statuses only), then the total cost."""
    lines = []
    for it in doc["items"]:
        tok = it["tokens"]
        http = ",".join(_fmt(c) for c in it["http_status_codes"]) or "-"
        common = (f"in={tok['input']} out={tok['output']} cache_read={tok['cache_read']} "
                  f"think={_fmt(it['thinking_tokens'])} tries={it['tries']} http={http}")
        if it["name"] == "tree_call":
            lines.append(f"{it['name']} status={it['status']} finish={_fmt(it['stop_reason'])} "
                         f"model={_fmt(it['model_returned'])} {common} cost_usd={it['cost_usd']}")
            continue
        line = (f"{it['name']} status={it['status']} check={_fmt(it['check_status'])} "
                f"stop={_fmt(it['stop_reason'])} model={_fmt(it['model_returned'])} "
                f"vmodel={_fmt(it['verifier_model_returned'])} ")
        if it["name"] == "pi_item":
            line += f"agent_calls={_fmt(it['agent_calls'])} pages={_fmt(it['pages_fetched'])} "
        line += (f"{common} forced={_fmt(it['forced_calls'])} missing={_fmt(it['forced_tool_missing'])} "
                 f"bad_json={_fmt(it['invalid_tool_json'])} ")
        if it["name"].startswith("wd_item"):
            line += f"cached={_fmt(it['cached_tokens'])} known_page_cited={_fmt(it['known_page_cited'])} "
        lines.append(line + f"cost_usd={it['cost_usd']}")
    budget = doc["budget"]
    lines.append(f"total_cost_usd={doc['total_cost_usd']} spent_before_usd={budget['spent_before_usd']} "
                 f"cap_usd={budget['cap_usd']} ended_early={_fmt(doc['ended_early']['reason'])} "
                 f"exit={doc['exit_code']}")
    return lines


# ----------------------------------------------------------------------------- main canary
def _refuse_unless_real(real: bool, allow_stub_for_test: bool, what: str) -> None:
    if allow_stub_for_test:
        return
    if not real:
        raise CanaryRefused(f"Refusing S11-G {what} without --real")
    if "REGCLAW_STUB" in os.environ:
        raise CanaryRefused(f"Refusing S11-G {what} while REGCLAW_STUB is set; unset REGCLAW_STUB first")


def _new_folder(root: Path | str, now_fn: Callable[[], datetime] | None) -> Path:
    stamp = (now_fn() if now_fn is not None else datetime.now(timezone.utc)).strftime(FOLDER_TIME_FORMAT)
    folder = Path(root) / stamp
    try:
        folder.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise WriteOnceError(f"Refusing to overwrite existing folder: {folder}") from exc
    return folder


def run_s11g_canary(
    *,
    real: bool,
    root: Path | str = DEFAULT_CANARY_ROOT,
    lock_path: Path | str | None = None,
    arm_root: Path | None = None,
    azure_sdk_factory: Callable[[float], Any] | None = None,
    litellm_module: Any = None,
    sleep_fn: Callable[[float], Any] | None = None,
    now_fn: Callable[[], datetime] | None = None,
    allow_stub_for_test: bool = False,
) -> tuple[int, dict[str, Any], Path]:
    """Run the S11-G canary. arm_root, azure_sdk_factory, litellm_module, sleep_fn, now_fn and allow_stub_for_test
    are keyword-only test hooks; no CLI option or environment variable sets them."""
    _refuse_unless_real(real, allow_stub_for_test, "canary")
    _, _, default_lock = default_s11_paths(ROOT)
    lock_abs = Path(lock_path) if lock_path is not None else default_lock
    ledger_path, usage_path = s11g_run_paths(arm_root)

    with paid_lock(lock_path=lock_abs):
        folder = _new_folder(root, now_fn)
        s = load_settings(S11G_SETTINGS_PATH)
        check_settings(s)
        prices = load_prices(S11G_PRICES_PATH)
        spent_before = CostLedger(ledger_path, prices=prices).spent_usd
        cap = cap_for(spent_before)
        ledger = CostLedger(ledger_path, prices=prices, cap_usd=cap)
        usage = _RecordingUsageLogger(usage_path)

        pi_s, pi_inputs = build_pi_store(folder, s)
        wd_pages = build_wd_pages()
        wd_blob = json.dumps(sorted(wd_pages.items()), ensure_ascii=False).encode("utf-8")
        inputs = {
            **pi_inputs,
            "wd_pages": len(wd_pages),
            "wd_chars": sum(len(t) for t in wd_pages.values()),
            "wd_filler_sha256": hashlib.sha256(wd_blob).hexdigest(),
            "wd_known_pages": sorted(WD_FACTS),
        }

        def tree_call() -> Any:
            backend = index_backend(s)   # may hold the key: never logged or written
            with litellm_usage_logger(
                ledger,
                usage,
                tree_reserve_max_tokens=s.tree_reserve_max_tokens,
                call_timeout_s=TREE_LITELLM_TIMEOUT_S,
                max_concurrency=DEFAULT_MAX_CONCURRENCY,
                litellm_module=litellm_module,
                **({"sleep_fn": sleep_fn} if sleep_fn is not None else {}),
            ):
                mod = litellm_module if litellm_module is not None else importlib.import_module("litellm")
                # PageIndex's own call shape (pageindex/utils.py:184-191)
                return mod.completion(**{
                    "model": s.index_model,
                    "messages": [dict(m) for m in TREE_MESSAGES],
                    "drop_params": True,
                    "max_retries": 0,
                    **backend,
                })

        def pi_call() -> Any:
            return s11_answer.run_pi_answer(
                "s11g-canary-pi", PI_QUESTION, family=PI_FAMILY, version=PI_VERSION,
                s=pi_s, ledger=ledger, usage_log=usage, out_dir=None,
            )

        def wd_call(question: str) -> Callable[[], Any]:
            return lambda: s11_answer.run_wd_answer(
                "s11g-canary-wd", question, dict(wd_pages), s=s, ledger=ledger, usage_log=usage, out_dir=None,
            )

        plan: list[tuple[str, Callable[[], Any], Callable[[dict[str, Any], Any], None], int | None]] = [
            ("tree_call", tree_call, _fill_tree, None),
            ("pi_item", pi_call, _fill_answer, None),
            *[(name, wd_call(q), _fill_answer, page) for name, q, page in WD_ITEMS],
        ]
        capture = ClientCapture(sdk_factory=azure_sdk_factory, sleep_fn=sleep_fn)
        items: list[dict[str, Any]] = []
        ended = {"reason": None, "after_item": None}
        with capture.installed():
            for name, fn, fill, known_page in plan:
                if ended["reason"] is not None:
                    item = _base_item(name)
                    if known_page is not None:
                        item["known_page"] = known_page
                    items.append(item)
                    continue

                def _fill(it: dict[str, Any], res: Any, _fill=fill, _page=known_page) -> None:
                    if _page is not None:
                        it["known_page"] = _page   # needed by _fill_answer for known_page_cited
                    _fill(it, res)

                item, reason = _run_item(name, fn, _fill, ledger=ledger, usage=usage, capture=capture)
                if known_page is not None:
                    item["known_page"] = known_page   # also when the item raised
                items.append(item)
                if reason is not None:
                    ended = {"reason": reason, "after_item": name}

        code = s11g_canary_exit_code(items)
        doc = {
            "schema": CANARY_SCHEMA,
            "label": LABEL,
            "created_utc": now_utc_iso(),
            "settings": {
                "settings_file": "pageindex/pi_settings_s11g.yaml",
                "prices_file": "pageindex/pi_prices_s11g.yaml",
                "answer_provider": s.answer_provider,
                "agent_model": s.agent_model,
                "verifier_model": s.verifier_model,
                "index_model": s.index_model,
                "index_reasoning_effort": s.index_reasoning_effort,
                "answer_effort": s.answer_effort,
                "verifier_effort": s.verifier_effort,
                "agent_max_tokens": s.agent_max_tokens,
                "verifier_max_tokens": s.verifier_max_tokens,
                "tree_reserve_max_tokens": s.tree_reserve_max_tokens,
                "agent_timeout_s": s.agent_timeout_s,
                "verifier_timeout_s": s.verifier_timeout_s,
                "tree_timeout_s": TREE_LITELLM_TIMEOUT_S,
                "expected_model": EXPECTED_MODEL,
            },
            "budget": {
                "spent_before_usd": _usd(spent_before),
                "cap_usd": _usd(cap),
                "stop_usd": _usd(RUN_STOP_USD),
                "cap_rule": "min(30.0, spent_before + 2.0)",
            },
            "inputs": inputs,
            "items": items,
            "ended_early": ended,
            "total_cost_usd": _usd(ledger.spent_usd - spent_before),
            "exit_code": code,
        }
        write_once_json(folder / "canary.json", doc)
    return code, doc, folder


# ----------------------------------------------------------------------------- judge probe (S11G1-13)
class _ExceptionKeeper:
    """Proxy for the Ragas metric: forwards ascore unchanged and keeps the exception, so its class and scrubbed
    message can be recorded (ragas_inputs._run_one_metric returns only the error type)."""

    def __init__(self, metric: Any) -> None:
        self._metric = metric
        self.exc: BaseException | None = None

    async def ascore(self, **kwargs: Any) -> Any:
        try:
            return await self._metric.ascore(**kwargs)
        except Exception as exc:
            self.exc = exc
            raise


def _probe_error(exc: BaseException | None) -> BaseException | None:
    """The most telling error in exc or what it wraps: a model drift, else the openai API error, else exc."""
    if exc is None:
        return None
    import openai

    for cls in (ModelVersionChangedError, openai.APIError):
        found = _find_in_chain(exc, cls)
        if found is not None:
            return found
    return exc


def _reasoning_field_chars(message: Any, secrets: tuple[str, ...]) -> dict[str, int] | None:
    """Character lengths of any string reasoning field on the message (text itself is never saved)."""
    if message is None:
        return None
    found: dict[str, int] = {}
    sources: list[dict[str, Any]] = []
    extra = getattr(message, "model_extra", None)
    if isinstance(extra, dict):
        sources.append(extra)
    if hasattr(message, "__dict__"):
        sources.append({k: v for k, v in vars(message).items() if not str(k).startswith("_")})
    for src in sources:
        for key, val in src.items():
            if "reasoning" in str(key).lower() and isinstance(val, str):
                found[_scrub_full(str(key), secrets)] = len(val)
    return found or None


def _completion_attempt_fields(completion: Any, secrets: tuple[str, ...]) -> dict[str, Any]:
    choices = getattr(completion, "choices", None) or []
    first = choices[0] if choices else None
    message = getattr(first, "message", None) if first is not None else None
    content = getattr(message, "content", None) if message is not None else None
    finish = getattr(first, "finish_reason", None) if first is not None else None
    return {
        "reply_text": _scrub_full(content, secrets) if isinstance(content, str) else None,
        "finish_reason": _scrub_full(finish, secrets) if isinstance(finish, str) else None,
        "reasoning_field_chars": _reasoning_field_chars(message, secrets),
    }


def _attach_usage_tokens(attempts: list[dict[str, Any]], usage_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fill per-try completion_tokens and reasoning_tokens from the last len(attempts) HTTP 200 usage rows."""
    if not attempts:
        return attempts
    ok_rows = [r for r in usage_rows if isinstance(r, dict) and r.get("status_code") == 200]
    if len(ok_rows) < len(attempts):
        for att in attempts:
            att["completion_tokens"] = None
            att["reasoning_tokens"] = None
        return attempts
    for att, urow in zip(attempts, ok_rows[-len(attempts):]):
        ct = urow.get("completion_tokens")
        rt = urow.get("reasoning_tokens")
        att["completion_tokens"] = ct if type(ct) is int else None
        att["reasoning_tokens"] = rt if type(rt) is int else None
    return attempts


def _extract_failed_attempts(
    exc: BaseException | None,
    secrets: tuple[str, ...],
    usage_rows: list[dict[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Per-try diagnostic fields from InstructorRetryException or IncompleteOutputException (probe only)."""
    if exc is None:
        return []
    try:
        from instructor.core import IncompleteOutputException, InstructorRetryException
    except ImportError:
        return []
    out: list[dict[str, Any]] = []
    retry_exc = _find_in_chain(exc, InstructorRetryException)
    if retry_exc is not None:
        attempts = getattr(retry_exc, "failed_attempts", None) or ()
        if attempts:
            for att in attempts:
                att_exc = getattr(att, "exception", None)
                out.append({
                    "try": int(getattr(att, "attempt_number", len(out) + 1)),
                    "error_class": type(att_exc).__name__ if att_exc is not None else type(retry_exc).__name__,
                    **_completion_attempt_fields(getattr(att, "completion", None), secrets),
                })
        else:
            last_comp = getattr(retry_exc, "last_completion", None)
            if last_comp is not None:
                out.append({
                    "try": int(getattr(retry_exc, "n_attempts", 1) or 1),
                    "error_class": type(retry_exc).__name__,
                    **_completion_attempt_fields(last_comp, secrets),
                })
    else:
        inc_exc = _find_in_chain(exc, IncompleteOutputException)
        if inc_exc is not None:
            last_comp = getattr(inc_exc, "last_completion", None)
            if last_comp is not None:
                out.append({
                    "try": 1,
                    "error_class": type(inc_exc).__name__,
                    **_completion_attempt_fields(last_comp, secrets),
                })
    return _attach_usage_tokens(out, list(usage_rows))


def probe_judge_parameters(ragas_inputs: Any, deployment: str = PROBE_JUDGE) -> dict[str, Any]:
    """What the judging path sends for the probe deployment (same rule as ragas_inputs.py:1009-1015)."""
    from ragas.llms.base import InstructorModelArgs

    params = {"deployment": deployment, **ragas_inputs.eval_pageindex.judge_kwargs(deployment)}
    if is_reasoning_model(deployment):
        params["max_completion_tokens"] = params.pop("max_tokens")
        params["temperature"] = 1.0
    else:
        defaults = InstructorModelArgs()
        params.update(temperature=defaults.temperature, top_p=defaults.top_p)
    return params


async def _probe_rows(
    factory: Callable[..., Any],
    usage: Any,
    guard: ModelVersionGuard,
    ragas_inputs: Any,
    probe_judge: str,
) -> list[dict[str, Any]]:
    outcomes: list[dict[str, Any]] = []
    try:
        async with factory(usage, guard) as client:
            metrics_map, _ = ragas_inputs.build_s11_ragas_metrics(
                probe_judge, embedding_model=ragas_inputs.EMBEDDING_DEPLOYMENT, client=client,
            )
            metric_obj, kw_fn = metrics_map["faithfulness"]
            for row_id, question, answer, contexts in PROBE_ROWS:
                row = {"user_input": question, "response": answer, "retrieved_contexts": list(contexts)}
                keeper = _ExceptionKeeper(metric_obj)
                start_idx = len(usage.sink.rows)
                t0 = time.perf_counter()
                result: dict[str, Any] | None = None
                error: BaseException | None = None
                try:
                    result, _infra = await ragas_inputs._run_one_metric(keeper, kw_fn(row))
                except Exception as exc:  # recorded; K2 still runs even if K1 failed
                    error = exc
                outcomes.append({
                    "id": row_id,
                    "result": result,
                    "error": error,
                    "metric_exc": keeper.exc,
                    "usage_rows": list(usage.sink.rows[start_idx:]),
                    "latency_s": round(time.perf_counter() - t0, 4),
                })
    except Exception as exc:  # client/metrics setup failure recorded on any row not yet run
        done = {o["id"] for o in outcomes}
        for row_id, _q, _a, _c in PROBE_ROWS:
            if row_id not in done:
                outcomes.append({
                    "id": row_id,
                    "result": None,
                    "error": exc,
                    "metric_exc": None,
                    "usage_rows": [],
                    "latency_s": 0.0,
                })
    return outcomes


def _row_passes_threshold(row_id: str, score: float) -> bool:
    if row_id == "K1":
        return score >= PROBE_PASS_K1_MIN
    if row_id == "K2":
        return score <= PROBE_PASS_K2_MAX
    return False


def judge_probe_exit_code(doc: dict[str, Any]) -> int:
    codes = doc["http_status_codes"]
    if not codes or any(c != 200 for c in codes):
        return 1
    deployment = doc["probe_judge"]
    rows = doc.get("rows") or []
    if [r.get("id") for r in rows] != ["K1", "K2"]:
        return 1
    for r in rows:
        score = r.get("score")
        if not r.get("score_finite") or r.get("error_class") is not None:
            return 1
        if not (isinstance(score, float) and math.isfinite(score) and _row_passes_threshold(r["id"], score)):
            return 1
    returned_global = doc["returned_models"]
    if not returned_global or any(not isinstance(m, str) or deployment not in m for m in returned_global):
        return 1
    for r in rows:
        row_models = r.get("returned_models") or []
        if not row_models or any(not isinstance(m, str) or deployment not in m for m in row_models):
            return 1
        row_comp = r.get("completion_tokens_per_call") or []
        if not row_comp or any(type(tok) is not int or tok >= PROBE_MAX_COMPLETION_TOKENS for tok in row_comp):
            return 1
    return 0


def run_judge_probe(
    *,
    real: bool,
    probe_judge: str | None = None,
    root: Path | str = DEFAULT_PROBE_ROOT,
    lock_path: Path | str | None = None,
    judging_client_factory: Callable[..., Any] | None = None,
    now_fn: Callable[[], datetime] | None = None,
    allow_stub_for_test: bool = False,
) -> tuple[int, dict[str, Any], Path]:
    """Run the judge probe. judging_client_factory, now_fn and allow_stub_for_test are keyword-only test hooks."""
    _refuse_unless_real(real, allow_stub_for_test, "judge probe")
    if probe_judge not in PROBE_JUDGES:
        raise CanaryRefused(f"Refusing judge probe: --probe-judge must be one of {PROBE_JUDGES}, got {probe_judge!r}")
    from eval.s11 import ragas_inputs  # needs ragas and instructor; imported only in probe mode

    _, _, default_lock = default_s11_paths(ROOT)
    lock_abs = Path(lock_path) if lock_path is not None else default_lock
    factory = judging_client_factory if judging_client_factory is not None else ragas_inputs._make_judging_client
    secrets = _secrets()

    with paid_lock(lock_path=lock_abs):
        folder = _new_folder(root, now_fn)
        usage = ragas_inputs._JudgingUsageLog(folder / "usage.jsonl")
        guard = ModelVersionGuard()   # no fixed expectation yet (learn mode)
        t0 = time.perf_counter()
        outcomes = asyncio.run(_probe_rows(factory, usage, guard, ragas_inputs, probe_judge))
        latency = round(time.perf_counter() - t0, 4)

        row_docs: list[dict[str, Any]] = []
        for out in outcomes:
            row_id = out["id"]
            result = out["result"]
            raw_exc = out["error"] if out["error"] is not None else out["metric_exc"]
            value = result.get("value") if result else None
            score_finite = isinstance(value, float) and math.isfinite(value)
            err_obj = _probe_error(raw_exc)
            metric_error_type = result.get("error_type") if result else None
            error_class = type(err_obj).__name__ if err_obj is not None else metric_error_type
            row_usage = out["usage_rows"]
            r_prompt = sum(int(r.get("prompt_tokens") or 0) for r in row_usage)
            r_completion = sum(int(r.get("completion_tokens") or 0) for r in row_usage)
            row_pass = bool(score_finite and error_class is None and _row_passes_threshold(row_id, float(value)))
            row_docs.append({
                "id": row_id,
                "score": float(value) if score_finite else None,
                "score_finite": bool(score_finite),
                "pass": row_pass,
                "error_class": error_class,
                "error_message": scrub(str(err_obj), secrets) if err_obj is not None else None,
                "metric_error_type": metric_error_type,
                "failed_attempts": _extract_failed_attempts(raw_exc, secrets, row_usage),
                "tokens": {"prompt": r_prompt, "completion": r_completion, "total": r_prompt + r_completion},
                "http_status_codes": [r.get("status_code") for r in row_usage],
                "returned_models": [r.get("returned_model") for r in row_usage],
                "completion_tokens_per_call": [r.get("completion_tokens") for r in row_usage],
                "reasoning_tokens_per_call": [r.get("reasoning_tokens") for r in row_usage],
                "attempts": len(row_usage),
                "latency_s": out["latency_s"],
            })

        rows = usage.sink.rows
        prompt = sum(int(r.get("prompt_tokens") or 0) for r in rows)
        completion = sum(int(r.get("completion_tokens") or 0) for r in rows)
        cost = compute_actual_cost_usd(load_prices(S11G_PRICES_PATH), probe_judge,
                                       input_tokens=prompt, output_tokens=completion)
        doc = {
            "schema": PROBE_SCHEMA,
            "label": LABEL,
            "created_utc": now_utc_iso(),
            "probe_judge": probe_judge,
            "instructor_mode": ragas_inputs.instructor_mode_for(probe_judge),
            "judge_parameters": probe_judge_parameters(ragas_inputs, probe_judge),
            "rows": row_docs,
            "http_status_codes": [r.get("status_code") for r in rows],
            "returned_models": sorted({r["returned_model"] for r in rows if r.get("returned_model")}),
            "tokens": {"prompt": prompt, "completion": completion, "total": prompt + completion},
            "attempts": len(rows),
            "latency_s": latency,
            "cost_usd": _usd(cost if cost is not None else 0),
            "cost_note": "computed from the recorded tokens and pageindex/pi_prices_s11g.yaml; not in the ledger",
        }
        doc["exit_code"] = judge_probe_exit_code(doc)
        write_once_json(folder / "judge_probe.json", doc)
    return doc["exit_code"], doc, folder


def probe_summary_lines(doc: dict[str, Any]) -> list[str]:
    """One printed line; shows per-row pass/score_finite only, never score values, error text, or reply text."""
    http = ",".join(_fmt(c) for c in doc["http_status_codes"]) or "-"
    models = ",".join(doc["returned_models"]) or "-"
    by_id = {r["id"]: r for r in doc["rows"]}
    k1, k2 = by_id["K1"], by_id["K2"]
    err_classes = sorted({r["error_class"] for r in doc["rows"] if r.get("error_class") is not None})
    err_text = ",".join(err_classes) if err_classes else None
    return [
        f"judge_probe deployment={doc['probe_judge']} mode={doc['instructor_mode']} "
        f"K1 pass={_fmt(k1['pass'])} score_finite={_fmt(k1['score_finite'])} "
        f"K2 pass={_fmt(k2['pass'])} score_finite={_fmt(k2['score_finite'])} "
        f"http={http} returned={models} prompt_tokens={doc['tokens']['prompt']} "
        f"completion_tokens={doc['tokens']['completion']} tries={doc['attempts']} "
        f"error={_fmt(err_text)} cost_usd={doc['cost_usd']} exit={doc['exit_code']}"
    ]


# ----------------------------------------------------------------------------- command line
def main(argv: list[str] | None = None) -> int:
    _, _, default_lock = default_s11_paths(ROOT)
    ap = argparse.ArgumentParser(prog="python -m eval.s11.s11g_canary",
                                 description="S11-G canary or judge probe on invented text (provisional GPT arm).")
    ap.add_argument("--real", action="store_true", help="Required flag confirming the paid run")
    ap.add_argument("--judge-probe", action="store_true", help="Run the judge probe instead of the main canary")
    ap.add_argument("--probe-judge", default=None, choices=PROBE_JUDGES,
                    help="Judge deployment for --judge-probe (required with --judge-probe)")
    ap.add_argument("--root", default=None,
                    help="Output root (default: data/runs/s11g/canary or data/runs/s11g/judge_probe)")
    ap.add_argument("--lock", default=str(default_lock), help="Paid lock file path")
    args = ap.parse_args(argv)
    try:
        if args.probe_judge is not None and not args.judge_probe:
            raise CanaryRefused("--probe-judge requires --judge-probe")
        if args.judge_probe:
            if args.probe_judge is None:
                raise CanaryRefused("--judge-probe requires --probe-judge")
            code, doc, folder = run_judge_probe(
                real=args.real, probe_judge=args.probe_judge,
                root=args.root or DEFAULT_PROBE_ROOT, lock_path=args.lock)
            lines, out_name = probe_summary_lines(doc), "judge_probe.json"
        else:
            code, doc, folder = run_s11g_canary(
                real=args.real, root=args.root or DEFAULT_CANARY_ROOT, lock_path=args.lock)
            lines, out_name = summary_lines(doc), "canary.json"
    except CanaryRefused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except (PaidLockHeld, WriteOnceError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3
    except CanarySafetyError as exc:
        print(f"FAILED: CanarySafetyError: {scrub(str(exc), _secrets())}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"FAILED: {type(exc).__name__}", file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    print(f"written {folder / out_name}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "CANARY_SCHEMA",
    "CanaryRefused",
    "CanarySafetyError",
    "ClientCapture",
    "PROBE_SCHEMA",
    "build_pi_store",
    "build_wd_pages",
    "cap_for",
    "check_module_identity",
    "check_settings",
    "check_store_dir",
    "judge_probe_exit_code",
    "main",
    "probe_summary_lines",
    "run_judge_probe",
    "run_s11g_canary",
    "s11g_canary_exit_code",
    "summary_lines",
]
