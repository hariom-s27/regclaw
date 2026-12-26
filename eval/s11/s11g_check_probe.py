"""S11-G check probe (S11G2): a diagnosis of the citation check of the provisional (GPT) arm S11-G, on invented text.

Usage (real, paid; never in tests):
  .venv\\Scripts\\python -m eval.s11.s11g_check_probe --real

One command runs Part 1 and then Part 2. It refuses without --real or while REGCLAW_STUB is set (exit 2), takes the
shared S11 paid lock and creates a write-once folder data/runs/s11g/check_probe/<UTC %Y%m%dT%H%M%SZ>/ (exit 3 if the
lock is held or the folder exists). Settings pageindex/pi_settings_s11g.yaml, prices pageindex/pi_prices_s11g.yaml,
this arm's ledger and usage log (pi_common.s11g_run_paths); ledger cap = min(30.0, spent before + 1.0) USD.

Part 1 (answers): repeat 1..3 x the two canary WD items, each through the real eval.s11.answer.run_wd_answer with
  the unchanged S11-G settings (checker effort "low").
Part 2 (checker only): repeat 1..3 x page sets {37}, 34-41, 1-116 x checker effort low, medium x a true and a false
  sentence: 36 calls to pi_agent.verify_with_usage with a client built as answer.py builds it (lane "verifier").

How the text is captured (during the run only, always restored, also on errors): azure_messages.azure_answer_client
is replaced by a wrapper that returns a thin recording proxy (lane, text, tool_use inputs, stop_reason, returned
model per call), and pi_agent.verify_with_usage by a wrapper that calls the original with the same arguments and keeps
a deep copy of the returned verdict list. No setting, prompt, rule, checker or answer code is changed.

Saved: questions, model answers, claims, verdicts, quotes and reasons. Never saved or printed: pages, the answer rules
text, the checker prompt, keys, the endpoint, headers. Nothing a model wrote is printed.

Exit codes:
  0  all 42 items ran with status "ok" and every call made returned the expected model (verdicts never count)
  1  otherwise
  2  refused: REGCLAW_STUB set or --real missing
  3  refused: paid lock held, or the output folder already exists
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
import copy
from datetime import datetime
from decimal import Decimal
import os
from pathlib import Path
import sys
import time
from typing import Any, Callable
from urllib.parse import urlparse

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
    WriteOnceError,
    default_s11_paths,
    load_prices,
    now_utc_iso,
    paid_lock,
    write_once_json,
)
from eval.s11.s11g_canary import (  # noqa: E402  (reused, never copied or edited)
    CAP_CEILING_USD,
    EXPECTED_MODEL,
    LABEL,
    S11G_PRICES_PATH,
    S11G_SETTINGS_PATH,
    WD_FACTS,
    WD_ITEMS,
    CanaryRefused,
    CanarySafetyError,
    ClientCapture,
    _find_in_chain,
    _fill_from_rows,
    _fmt,
    _new_folder,
    _RecordingUsageLogger,
    _refuse_unless_real,
    _secrets,
    _usd,
    build_wd_pages,
    check_module_identity,
    check_settings,
    scrub,
)
import azure_messages  # noqa: E402
import pi_agent  # noqa: E402
from pi_client import ModelVersionChangedError  # noqa: E402
from pi_common import load_settings, s11g_run_paths  # noqa: E402

PROBE_SCHEMA = "s11g-check-probe-v1"
DEFAULT_PROBE_ROOT = ROOT / "data" / "runs" / "s11g" / "check_probe"
RUN_STOP_USD = Decimal("1.0")
REPEATS = 3

TRUE_SENTENCE = "The Quindle yard gate is painted dravel blue every spring. [p. 37]"
FALSE_SENTENCE = "The Quindle yard gate is painted dravel red every spring. [p. 37]"
SENTENCES = (("true", TRUE_SENTENCE), ("false", FALSE_SENTENCE))
PAGE_SETS = (
    ("1", (37,)),
    ("8", tuple(range(34, 42))),
    ("116", tuple(range(1, 117))),
)
EFFORTS = ("low", "medium")
REJECTED_BY_VALUES = ("page_not_given", "no_verdict", "no_cited_pages", "missing_quote", "quote_not_found",
                      "model", "unexplained")


# ----------------------------------------------------------------------------- small helpers
def cap_for(spent_before: Decimal) -> Decimal:
    """S11G2-05: ledger cap = min(30.0, already spent + 1.0) USD (spent = settled amounts)."""
    return min(CAP_CEILING_USD, Decimal(spent_before) + RUN_STOP_USD)


def _probe_secrets() -> tuple[str, ...]:
    """The key (canary _secrets), the endpoint value and its host name; longest first."""
    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "") or ""
    host = (urlparse(endpoint).hostname or "") if endpoint else ""
    vals = [*_secrets(), endpoint, endpoint.rstrip("/"), host]
    return tuple(sorted({v for v in vals if v}, key=len, reverse=True))


def _cited(text: str | None, page: int) -> bool | None:
    if text is None:
        return None
    return page in {p for claim in pi_agent.split_claims(text) for p in claim["pages"]}


def item_plan() -> list[dict[str, Any]]:
    """The 42 items in run order: Part 1 (repeat outer, WD item inner), then Part 2
    (repeat, page set, effort, sentence; the last one innermost)."""
    plan: list[dict[str, Any]] = []
    for rep in range(1, REPEATS + 1):
        for name, question, page in WD_ITEMS:
            plan.append({"id": f"p1_r{rep}_{name}", "part": 1, "repeat": rep, "item": name,
                         "question": question, "known_page": page})
    for rep in range(1, REPEATS + 1):
        for label, pages in PAGE_SETS:
            for effort in EFFORTS:
                for s_label, sentence in SENTENCES:
                    plan.append({"id": f"p2_r{rep}_pages{label}_{effort}_{s_label}", "part": 2, "repeat": rep,
                                 "pages": label, "page_list": pages, "effort": effort,
                                 "sentence": s_label, "claim": sentence})
    for n, spec in enumerate(plan, start=1):
        spec["n"] = n
    return plan


# ----------------------------------------------------------------------------- rejected_by (S11G2-03, F2)
def rejected_by(final_verdict: Any, pages: list[int], raw_entry: dict | None, has_tool_input: bool,
                fetched: dict[int, str]) -> str | None:
    """Which rule made a claim fail, in the order pi_agent.verify_with_usage applies them (pi_agent.py:481-507)."""
    if final_verdict not in pi_agent.FAIL:
        return None
    if not has_tool_input:                       # :481-486 returns before the page check
        return "no_verdict"
    if any(p not in fetched for p in pages):     # :493
        return "page_not_given"
    if raw_entry is None:                        # :490-491
        return "no_verdict"
    raw_verdict = raw_entry.get("verdict")
    if raw_verdict == "supported":               # :495-507
        if not pages:
            return "no_cited_pages"
        ev_text = (raw_entry.get("evidence") or "").strip()
        if not ev_text:
            return "missing_quote"
        cited_text = pi_agent._norm(" ".join(fetched[p] for p in pages))
        if pi_agent._norm(ev_text)[:80] not in cited_text:
            return "quote_not_found"
        return "unexplained"                     # unreachable while pi_agent.py:495-507 is unchanged
    if raw_verdict in pi_agent.FAIL:
        return "model"
    return "unexplained"


def claim_entries(verdicts: list[dict], raw_call: dict | None, fetched: dict[int, str]) -> list[dict[str, Any]]:
    """Per claim: text, cited pages, raw verdict/quote/reason (tool input), final verdict/reason, rejected_by."""
    tool_uses = raw_call["tool_uses"] if raw_call else []
    first = tool_uses[0] if tool_uses else None             # pi_agent.py:481 takes the first tool_use block
    has_input = first is not None and isinstance(first["input"], dict)
    by_id: dict[Any, dict] = {}
    if has_input:
        raw_list = first["input"].get("verdicts", [])
        for v in raw_list if isinstance(raw_list, list) else []:
            if isinstance(v, dict) and "claim_id" in v:
                by_id[v["claim_id"]] = v                     # a repeated claim id: the last one wins (:487)
    out = []
    for c in verdicts:
        raw = by_id.get(c.get("id")) if has_input else None
        pages = [int(p) for p in c.get("pages", [])]
        out.append({
            "claim_id": c.get("id"),
            "text": c.get("text"),
            "pages": pages,
            "raw_verdict": raw.get("verdict") if raw else None,
            "raw_quote": raw.get("evidence") if raw else None,
            "raw_reason": raw.get("reason") if raw else None,
            "final_verdict": c.get("verdict"),
            "final_reason": c.get("reason"),
            "rejected_by": rejected_by(c.get("verdict"), pages, raw, has_input, fetched),
        })
    return out


# ----------------------------------------------------------------------------- text capture (S11G2-02)
class _RecordingMessages:
    def __init__(self, parent: "RecordingClient") -> None:
        self._parent = parent

    def create(self, **kwargs: Any) -> Any:
        resp = self._parent._client.messages.create(**kwargs)
        content = list(getattr(resp, "content", None) or [])
        self._parent._sink.append({
            "lane": self._parent._lane,
            "text": pi_agent._text_of(resp),
            "tool_uses": [{"name": getattr(b, "name", None), "input": copy.deepcopy(getattr(b, "input", None))}
                          for b in content if getattr(b, "type", None) == "tool_use"],
            "stop_reason": getattr(resp, "stop_reason", None),
            "model": getattr(resp, "model", None),
        })
        return resp


class RecordingClient:
    """Thin proxy: forwards every attribute (e.g. .retries) and messages.create unchanged; keeps per call the lane,
    text, tool_use inputs (deep copy), stop_reason and returned model."""

    def __init__(self, client: Any, lane: str, sink: list[dict[str, Any]]) -> None:
        self._client = client
        self._lane = lane
        self._sink = sink
        self.messages = _RecordingMessages(self)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


class TextCapture:
    """During the run only: azure_messages.azure_answer_client returns a RecordingClient and pi_agent.verify_with_usage
    keeps each check round. Both are restored in finally."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.checks: list[dict[str, Any]] = []

    @contextmanager
    def installed(self):
        check_module_identity()
        orig_client = azure_messages.azure_answer_client
        orig_verify = pi_agent.verify_with_usage

        def client_wrapper(sdk_client: Any, **kw: Any) -> Any:
            return RecordingClient(orig_client(sdk_client, **kw), str(kw.get("lane")), self.calls)

        def verify_wrapper(client: Any, s: Any, answer: str, fetched: dict[int, str]) -> Any:
            start = len(self.calls)
            try:
                result = orig_verify(client, s, answer, fetched)
            except BaseException as exc:
                status = exc.status if isinstance(exc, pi_agent._VerifierStopError) else "error"
                self.checks.append({"status": status, "claims": []})
                raise
            kept = copy.deepcopy(result[0])
            ver_calls = [c for c in self.calls[start:] if c["lane"] == "verifier"]
            raw_call = ver_calls[-1] if ver_calls else None
            self.checks.append({"status": "ok", "claims": claim_entries(kept, raw_call, fetched)})
            return result

        azure_messages.azure_answer_client = client_wrapper
        pi_agent.verify_with_usage = verify_wrapper
        try:
            yield self
        finally:
            azure_messages.azure_answer_client = orig_client
            pi_agent.verify_with_usage = orig_verify


# ----------------------------------------------------------------------------- items
def _base_item(spec: dict[str, Any]) -> dict[str, Any]:
    item: dict[str, Any] = {"n": spec["n"], "id": spec["id"], "part": spec["part"], "repeat": spec["repeat"]}
    if spec["part"] == 1:
        item.update(item=spec["item"], question=spec["question"], known_page=spec["known_page"])
    else:
        item.update(pages=spec["pages"], page_count=len(spec["page_list"]), effort=spec["effort"],
                    sentence=spec["sentence"], claim=spec["claim"])
    item.update({
        "status": "not_run",
        "model_expected": EXPECTED_MODEL,
        "model_returned": None,
        "returned_models": [],
        "tokens": {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0},
        "thinking_tokens": None,
        "latency_s": None,
        "tries": 0,
        "http_status_codes": [],
        "cost_usd": "0",
        "error_class": None,
        "error_message": None,
    })
    if spec["part"] == 1:
        item.update(check_status=None, stop_reason=None, repaired=None, refusal=None, verifier_model_returned=None,
                    answer_1=None, answer_2=None, final_answer=None, dropped_sentences=[],
                    known_page_cited={"answer_1": None, "answer_2": None, "final_answer": None}, checks=[])
    else:
        item.update(raw_verdict=None, raw_quote=None, raw_reason=None, final_verdict=None, final_reason=None,
                    rejected_by=None)
    return item


def _fill_part1(item: dict[str, Any], result: Any, calls: list[dict], checks: list[dict]) -> None:
    answers = [c for c in calls if c["lane"] == "answer"]
    item["answer_1"] = answers[0]["text"] if len(answers) >= 1 else None
    item["answer_2"] = answers[1]["text"] if len(answers) >= 2 else None
    item["checks"] = [{"round": i, **chk} for i, chk in enumerate(checks, start=1)]
    if result is not None:   # F4: the record's own status, check_status and stop_reason, unchanged
        for key in ("status", "check_status", "stop_reason", "repaired", "refusal", "model_returned",
                    "verifier_model_returned"):
            item[key] = result[key]
        item["final_answer"] = result["answer"]
        item["dropped_sentences"] = list(result["dropped_sentences"])
    page = item["known_page"]
    item["known_page_cited"] = {"answer_1": _cited(item["answer_1"], page),
                                "answer_2": _cited(item["answer_2"], page),
                                "final_answer": _cited(item["final_answer"], page)}


def _fill_part2(item: dict[str, Any], result: Any, checks: list[dict]) -> None:
    claims = checks[-1]["claims"] if checks else []
    if claims:
        c = claims[0]
        for key in ("raw_verdict", "raw_quote", "raw_reason", "final_verdict", "final_reason", "rejected_by"):
            item[key] = c[key]
    if result is not None:
        item["status"] = "ok"
        item["model_returned"] = result[2]


def _run_one(spec: dict[str, Any], fn: Callable[[], Any], *, ledger: CostLedger, usage: _RecordingUsageLogger,
             tc: TextCapture) -> tuple[dict[str, Any], str | None]:
    """Run one item; return (record, end reason or None)."""
    item = _base_item(spec)
    r0, c0, k0, spent0 = len(usage.rows), len(tc.calls), len(tc.checks), ledger.spent_usd
    t0 = time.perf_counter()
    result: Any = None
    error: BaseException | None = None
    try:
        result = fn()
    except Exception as exc:   # recorded; the run decides below whether to go on
        error = exc
    item["latency_s"] = round(time.perf_counter() - t0, 4)
    rows = usage.rows[r0:]
    _fill_from_rows(item, rows)
    calls = tc.calls[c0:]
    item["returned_models"] = [c["model"] for c in calls]
    item["cost_usd"] = _usd(ledger.spent_usd - spent0)
    if spec["part"] == 1:
        _fill_part1(item, result, calls, tc.checks[k0:])
    else:
        _fill_part2(item, result, tc.checks[k0:])

    cap = _find_in_chain(error, CapExceededError) is not None or any(r.get("status") == "cap_refused" for r in rows)
    drift = _find_in_chain(error, ModelVersionChangedError)
    if error is not None:
        stop = _find_in_chain(error, pi_agent._VerifierStopError)
        err = drift if drift is not None else error
        if cap:
            item["status"] = "cap_refused"
        elif drift is not None:
            item["status"] = "model_mismatch"
            item["model_returned"] = getattr(drift, "observed_model", None)
        elif stop is not None:
            item["status"] = stop.status
        else:
            item["status"] = "error"
        item["error_class"] = type(err).__name__
        item["error_message"] = scrub(str(err), _probe_secrets())
    if cap:
        return item, "cap_refused"
    if drift is not None:
        return item, "model_mismatch"
    return item, None


# ----------------------------------------------------------------------------- exit code and summary
def check_probe_exit_code(items: list[dict[str, Any]]) -> int:
    """S11G2-05 / F3 / F4: 0 only if all 42 planned items have status "ok" and every call really made (proxy
    records) returned the expected model. Verdicts never count."""
    if [i["id"] for i in items] != [p["id"] for p in item_plan()]:
        return 1
    for it in items:
        if it["status"] != "ok":
            return 1
        models = it["returned_models"]
        if not models or any(m != EXPECTED_MODEL for m in models):
            return 1
    return 0


def part2_summary(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per cell (pages x effort x sentence): planned (= REPEATS), n (items with a final verdict), no_result
    (= planned - n), final verdict counts, accepted (final "supported") and rejected_by counts. No rates, no
    statistics."""
    cells = []
    for label, _ in PAGE_SETS:
        for effort in EFFORTS:
            for s_label, _ in SENTENCES:
                group = [i for i in items if i["part"] == 2 and i["pages"] == label and i["effort"] == effort
                         and i["sentence"] == s_label and i["final_verdict"] is not None]
                verdicts = Counter(i["final_verdict"] for i in group)
                rejected = Counter(i["rejected_by"] for i in group if i["rejected_by"] is not None)
                cells.append({
                    "pages": label, "effort": effort, "sentence": s_label, "planned": REPEATS,
                    "n": len(group), "no_result": REPEATS - len(group),
                    "verdicts": dict(sorted(verdicts.items())),
                    "accepted": verdicts.get("supported", 0),
                    "rejected_by": dict(sorted(rejected.items())),
                })
    return cells


def _counts(d: dict[str, int]) -> str:
    return ",".join(f"{k}:{v}" for k, v in d.items()) or "-"


def _rounds(item: dict[str, Any]) -> str:
    parts = []
    for chk in item["checks"]:
        if chk["status"] != "ok":
            parts.append(f"r{chk['round']}:{chk['status']}")
        else:
            parts.append(f"r{chk['round']}:" + ("+".join(c["rejected_by"] or "-" for c in chk["claims"]) or "none"))
    return " ".join(parts) or "-"


def summary_lines(doc: dict[str, Any]) -> list[str]:
    """One line per Part 1 item, one per Part 2 cell, then the total. Numbers and labels only, no model text."""
    lines = []
    for it in doc["items"]:
        if it["part"] != 1:
            continue
        kc = it["known_page_cited"]
        lines.append(f"{it['id']} status={it['status']} repaired={_fmt(it['repaired'])} "
                     f"cited={_fmt(kc['answer_1'])}/{_fmt(kc['answer_2'])}/{_fmt(kc['final_answer'])} "
                     f"rejected_by={_rounds(it)} cost_usd={it['cost_usd']}")
    for cell in doc["part2_summary"]:
        lines.append(f"cell pages={cell['pages']} effort={cell['effort']} sentence={cell['sentence']} "
                     f"planned={cell['planned']} n={cell['n']} no_result={cell['no_result']} "
                     f"accepted={cell['accepted']} verdicts={_counts(cell['verdicts'])} "
                     f"rejected_by={_counts(cell['rejected_by'])}")
    budget = doc["budget"]
    lines.append(f"total_cost_usd={doc['total_cost_usd']} spent_before_usd={budget['spent_before_usd']} "
                 f"cap_usd={budget['cap_usd']} ended_early={_fmt(doc['ended_early']['reason'])} "
                 f"exit={doc['exit_code']}")
    return lines


# ----------------------------------------------------------------------------- the run
def run_check_probe(
    *,
    real: bool,
    root: Path | str | None = None,
    lock_path: Path | str | None = None,
    arm_root: Path | str | None = None,
    azure_sdk_factory: Callable[[float], Any] | None = None,
    sleep_fn: Callable[[float], Any] | None = None,
    now_fn: Callable[[], datetime] | None = None,
    allow_stub_for_test: bool = False,
) -> tuple[int, dict[str, Any], Path]:
    """Run the check probe. root, lock_path and arm_root are resolved here at call time (F1); they and
    azure_sdk_factory, sleep_fn, now_fn and allow_stub_for_test are keyword-only test hooks that no command-line
    option or environment variable sets."""
    _refuse_unless_real(real, allow_stub_for_test, "check probe")
    root_abs = Path(root) if root is not None else DEFAULT_PROBE_ROOT
    lock_abs = Path(lock_path) if lock_path is not None else default_s11_paths(ROOT)[2]
    ledger_path, usage_path = s11g_run_paths(Path(arm_root) if arm_root is not None else None)

    with paid_lock(lock_path=lock_abs):
        folder = _new_folder(root_abs, now_fn)
        s = load_settings(S11G_SETTINGS_PATH)
        check_settings(s)
        prices = load_prices(S11G_PRICES_PATH)
        spent_before = CostLedger(ledger_path, prices=prices).spent_usd
        cap = cap_for(spent_before)
        ledger = CostLedger(ledger_path, prices=prices, cap_usd=cap)
        usage = _RecordingUsageLogger(usage_path)
        wd_pages = build_wd_pages()
        plan = item_plan()

        def part1_call(spec: dict[str, Any]) -> Callable[[], Any]:
            return lambda: s11_answer.run_wd_answer(
                f"s11g-check-probe-{spec['id']}", spec["question"], dict(wd_pages),
                s=s, ledger=ledger, usage_log=usage, out_dir=None,
            )

        def part2_call(spec: dict[str, Any]) -> Callable[[], Any]:
            def call() -> Any:
                pages = {p: wd_pages[p] for p in spec["page_list"]}
                if spec["effort"] == "low":
                    s_eff = s   # the loaded S11-G settings, unchanged
                else:
                    # On purpose: model_copy(update=...) does not validate, so this skips the Settings rule that
                    # refuses verifier_effort "medium" for answer_provider "azure_openai" (pi_common.py:128-131).
                    # Used only inside this probe; the loaded settings object is never changed.
                    s_eff = s.model_copy(update={"verifier_effort": "medium"})
                client = azure_messages.azure_answer_client(   # as answer.py:254-258 builds the verifier client
                    None, ledger=ledger, usage_log=usage, lane="verifier",
                    timeout_s=s.verifier_timeout_s, default_max_tokens=s.verifier_max_tokens,
                )
                return pi_agent.verify_with_usage(client, s_eff, spec["claim"], pages)
            return call

        capture = ClientCapture(sdk_factory=azure_sdk_factory, sleep_fn=sleep_fn)
        tc = TextCapture()
        items: list[dict[str, Any]] = []
        ended: dict[str, Any] = {"reason": None, "after_item": None}
        items_dir = folder / "items"
        with capture.installed(), tc.installed():
            for spec in plan:
                if ended["reason"] is not None:
                    item = _base_item(spec)
                else:
                    fn = part1_call(spec) if spec["part"] == 1 else part2_call(spec)
                    item, reason = _run_one(spec, fn, ledger=ledger, usage=usage, tc=tc)
                    if reason is not None:
                        ended = {"reason": reason, "after_item": spec["id"]}
                items.append(item)
                write_once_json(items_dir / f"{spec['n']:02d}_{spec['id']}.json", item)

        code = check_probe_exit_code(items)
        doc = {
            "schema": PROBE_SCHEMA,
            "label": LABEL,
            "created_utc": now_utc_iso(),
            "settings": {
                "settings_file": "pageindex/pi_settings_s11g.yaml",
                "prices_file": "pageindex/pi_prices_s11g.yaml",
                "answer_provider": s.answer_provider,
                "agent_model": s.agent_model,
                "verifier_model": s.verifier_model,
                "answer_effort": s.answer_effort,
                "verifier_effort": s.verifier_effort,
                "probe_verifier_efforts": list(EFFORTS),
                "agent_max_tokens": s.agent_max_tokens,
                "verifier_max_tokens": s.verifier_max_tokens,
                "agent_timeout_s": s.agent_timeout_s,
                "verifier_timeout_s": s.verifier_timeout_s,
                "expected_model": EXPECTED_MODEL,
            },
            "budget": {
                "spent_before_usd": _usd(spent_before),
                "cap_usd": _usd(cap),
                "stop_usd": _usd(RUN_STOP_USD),
                "cap_rule": "min(30.0, spent_before + 1.0)",
            },
            "inputs": {
                "wd_pages": len(wd_pages),
                "wd_chars": sum(len(t) for t in wd_pages.values()),
                "wd_known_pages": sorted(WD_FACTS),
                "repeats": REPEATS,
                "page_sets": {label: (list(pages) if len(pages) <= 8 else f"{pages[0]}-{pages[-1]}")
                              for label, pages in PAGE_SETS},
                "sentences": [label for label, _ in SENTENCES],
                "part1_items": sum(1 for p in plan if p["part"] == 1),
                "part2_items": sum(1 for p in plan if p["part"] == 2),
            },
            "items": items,
            "part2_summary": part2_summary(items),
            "ended_early": ended,
            "total_cost_usd": _usd(ledger.spent_usd - spent_before),
            "exit_code": code,
        }
        write_once_json(folder / "check_probe.json", doc)
    return code, doc, folder


# ----------------------------------------------------------------------------- command line
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.s11.s11g_check_probe",
                                 description="S11-G check probe on invented text (provisional GPT arm).")
    ap.add_argument("--real", action="store_true", help="Required flag confirming the paid run")
    args = ap.parse_args(argv)
    try:
        code, doc, folder = run_check_probe(real=args.real)
    except CanaryRefused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except (PaidLockHeld, WriteOnceError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3
    except CanarySafetyError as exc:
        print(f"FAILED: CanarySafetyError: {scrub(str(exc), _probe_secrets())}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"FAILED: {type(exc).__name__}", file=sys.stderr)
        return 1
    for line in summary_lines(doc):
        print(line)
    print(f"written {folder / 'check_probe.json'}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "PROBE_SCHEMA",
    "RecordingClient",
    "TextCapture",
    "cap_for",
    "check_probe_exit_code",
    "claim_entries",
    "item_plan",
    "main",
    "part2_summary",
    "rejected_by",
    "run_check_probe",
    "summary_lines",
]
