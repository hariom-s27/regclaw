"""S11-G dev probe (S11G3): a diagnosis of wrong page citations in the provisional (GPT) arm S11-G.

Usage (real, paid; never in tests):
  .venv\\Scripts\\python -m eval.s11.s11g_dev_probe --real

It refuses without --real or while REGCLAW_STUB is set (exit 2) and takes the shared S11 paid lock (exit 3 if held).
Then it runs the input check (exit 4 if one check fails; only the check's name is printed): the frozen golden file
loads with its manifest (only the 3 dev items are kept; the test items are dropped at once), the dev ids and
answerable flags are as expected, the PDF exists with the golden sha256, it has 116 pages, and the two invented facts
can be placed in memory. After that it creates the write-once folder data/runs/s11g/dev_probe/<UTC %Y%m%dT%H%M%SZ>/
(exit 3 if it exists). Settings pageindex/pi_settings_s11g.yaml, prices pageindex/pi_prices_s11g.yaml, this arm's
ledger and usage log (pi_common.s11g_run_paths); ledger cap = min(30.0, spent before + 2.0) USD.

27 items, repeat 1..3 (outer), each through the real eval.s11.answer.run_wd_answer (out_dir=None, a fresh copy of
the page dict), with the unchanged S11-G settings (answer effort "medium", checker effort "low", one repair round):
  Block A  the 3 dev questions on the real pages; the 2 canary fact questions on the real pages with both facts
           placed (in memory only).
  Block B  the 2 canary fact questions on the invented canary pages with
           F1 "endlabel": each page text + "\\n" + END_LABEL, or
           F2 "pagehint": during the item, pi_agent.verify_with_usage is wrapped (outside the text capture) and the
           reason of a failed claim whose quote sits on 1 to 3 other pages becomes PAGEHINT_REASON.
Both fixes exist only inside this command. No setting, prompt, rule, checker, answer code, canary or earlier probe
is changed; every replaced name is restored, also on errors. No effort.json is written.

Saved (under data\\ only): dev questions, answerable flags, gold page sets, reference claims, model answers, claims,
verdicts, quotes, reasons and the computed page classes and outcomes. Never saved or printed: test items, page text,
the answer rules text, the checker prompt, keys, the endpoint, headers. Printed: ids, labels, yes/no, counts, cost.

Exit codes:
  0  all 27 items have status "ok" and every call returned the expected model (classes and outcomes never count)
  1  otherwise
  2  refused: REGCLAW_STUB set or --real missing
  3  refused: paid lock held, or the output folder already exists
  4  refused: an input check failed
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
import copy
from datetime import datetime
from pathlib import Path
import re
import string
import sys
import time
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "pageindex") not in sys.path:
    sys.path.insert(0, str(ROOT / "pageindex"))

from eval.s11 import answer as s11_answer  # noqa: E402  (imports pi_agent as a top-level module, answer.py:15-19)
from eval.s11.golden import EXPECTED_DEV_IDS, EXPECTED_PDF_SHA256, load_frozen_golden  # noqa: E402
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
    EXPECTED_MODEL,
    LABEL,
    RUN_STOP_USD,
    S11G_PRICES_PATH,
    S11G_SETTINGS_PATH,
    WD_FACTS,
    WD_ITEMS,
    CanaryRefused,
    CanarySafetyError,
    ClientCapture,
    _fill_from_rows,
    _find_in_chain,
    _fmt,
    _new_folder,
    _RecordingUsageLogger,
    _refuse_unless_real,
    _usd,
    build_wd_pages,
    cap_for,
    check_settings,
    scrub,
)
from eval.s11.s11g_check_probe import TextCapture, _probe_secrets, claim_entries  # noqa: E402
from eval.s11.whole_doc import extract_all_pages  # noqa: E402
import pi_agent  # noqa: E402
from pi_client import ModelVersionChangedError  # noqa: E402
from pi_common import load_settings, s11g_run_paths, sha256_file  # noqa: E402

PROBE_SCHEMA = "s11g-dev-probe-v1"
DEFAULT_PROBE_ROOT = ROOT / "data" / "runs" / "s11g" / "dev_probe"
GOLDEN_PATH = ROOT / "eval" / "s11" / "golden_v1.json"
GOLDEN_MANIFEST_PATH = ROOT / "eval" / "s11" / "manifests" / "golden_v1.json"
PDF_PATH = ROOT / "data" / "pdfs" / "guidelines_GTP.pdf"

REPEATS = 3
EXPECTED_PAGES = 116
MIN_FACT_CHARS = 400
PRINTED_OFFSET = 11
QUOTE_PREFIX = 80
MIN_SEARCH_CHARS = 20
MAX_HINT_PAGES = 3

END_LABEL = "=== End of PDF page {n} ==="
PAGEHINT_REASON = "The supporting text is on PDF page(s) {held}, not on the cited page(s) {cited}."
QUOTE_MARKS = "\"'\u201c\u201d\u2018\u2019\u00ab\u00bb"   # straight and curly single/double marks, angle quotes
ABSENT_WORDS = ("quindle", "tarlow")
FACT_WORD_RES = {1: re.compile(r"\bblue\b", re.IGNORECASE), 2: re.compile(r"\b(?:nine|9)\b", re.IGNORECASE)}
DEV_KEEP = ("id", "answerable", "question", "gold_page_sets", "reference_claims")
EXPECTED_ANSWERABLE = (True, True, False)

CELLS = ("dev-01", "dev-02", "dev-03", "fact_1", "fact_2", "endlabel_1", "endlabel_2", "pagehint_1", "pagehint_2")
GOLD_CELLS = ("dev-01", "dev-02")
PAGE_CLASSES = ("not_a_fact", "no_citation", "invalid_page", "no_quote", "right", "quote_marks", "page_break",
                "minus_11", "other_wrong", "not_found")
WRONG_PAGE = frozenset({"minus_11", "other_wrong"})
READ_BY_HAND_CLASSES = frozenset({"no_quote", "not_found", "page_break", "quote_marks", "invalid_page", "no_citation"})
OUTCOMES = ("failed", "lost", "refused", "wrong_page_not_lost", "read_by_hand", "clean")
INPUT_CHECKS = ("golden_load", "dev_ids", "dev_answerable", "golden_pdf_sha256", "pdf_exists", "pdf_sha256",
                "page_count", "facts_absent", "facts_placed")


class InputCheckFailed(RuntimeError):
    """An input check failed; carries only the check's name (never an item text or an error message)."""

    def __init__(self, check: str) -> None:
        self.check = check
        super().__init__(check)


# ----------------------------------------------------------------------------- input check (S11G3-10, NEW i, P1)
def _check(name: str, fn: Callable[[], Any]) -> Any:
    """Run fn; any Exception (not BaseException) becomes InputCheckFailed(name), raised outside the except block so
    no original message is chained."""
    failed = False
    try:
        return fn()
    except InputCheckFailed:
        raise
    except Exception:
        failed = True
    if failed:
        raise InputCheckFailed(name)
    return None   # unreachable


def _require(name: str, fn: Callable[[], Any]) -> None:
    if not _check(name, fn):
        raise InputCheckFailed(name)


def _pdf_exists(path: Path | str) -> bool:
    return Path(path).is_file()


def _default_golden() -> dict:
    return load_frozen_golden(GOLDEN_PATH, GOLDEN_MANIFEST_PATH)


def _default_pdf_exists() -> bool:
    return _pdf_exists(PDF_PATH)


def _default_pdf_sha256() -> str:
    return sha256_file(PDF_PATH)


def _default_pages() -> tuple[dict[int, str], list[int]]:
    return extract_all_pages(PDF_PATH)


def place_facts(pages: dict[int, str]) -> tuple[dict[int, str], list[dict[str, int]]]:
    """NEW g + Q2 + Q4: place both WD_FACTS sentences in a copy of pages. Target = the WD_FACTS key; if its stripped
    text has fewer than MIN_FACT_CHARS characters or it already holds a fact, the next higher page (up to 116) that
    qualifies is used. The first whitespace at or after the middle of the stripped text is replaced by
    " " + fact + " "; no such whitespace -> InputCheckFailed("facts_placed"). The input dict is never changed."""
    out = dict(pages)
    holding: set[int] = set()
    info: list[dict[str, int]] = []
    for number, target in enumerate(sorted(WD_FACTS), start=1):
        fact = WD_FACTS[target]
        used = next((p for p in range(target, EXPECTED_PAGES + 1)
                     if p not in holding and len((out.get(p) or "").strip()) >= MIN_FACT_CHARS), None)
        if used is None:
            raise InputCheckFailed("facts_placed")
        stripped = (out[used] or "").strip()
        mid = len(stripped) // 2
        cut = next((k for k in range(mid, len(stripped)) if stripped[k].isspace()), None)
        if cut is None:
            raise InputCheckFailed("facts_placed")
        out[used] = f"{stripped[:cut]} {fact} {stripped[cut + 1:]}"
        holding.add(used)
        info.append({"fact": number, "target_page": target, "used_page": used, "page_length": len(stripped)})
    for f in info:
        nf = pi_agent._norm(WD_FACTS[f["target_page"]])
        hits = [p for p in sorted(out) if nf in pi_agent._norm(out[p] or "")]
        if hits != [f["used_page"]]:
            raise InputCheckFailed("facts_placed")
    return out, info


def load_inputs(
    *,
    golden_loader: Callable[[], dict] | None = None,
    pdf_exists_fn: Callable[[], bool] | None = None,
    pdf_sha256_fn: Callable[[], str] | None = None,
    pages_loader: Callable[[], tuple[dict[int, str], list[int]]] | None = None,
) -> dict[str, Any]:
    """The input check, in order (INPUT_CHECKS). Only the dev items (DEV_KEEP fields) and the golden pdf_sha256 are
    taken from the golden file; the loaded document, with its test items, is dropped inside take_dev."""
    g_load = golden_loader if golden_loader is not None else _default_golden
    p_exists = pdf_exists_fn if pdf_exists_fn is not None else _default_pdf_exists
    p_sha = pdf_sha256_fn if pdf_sha256_fn is not None else _default_pdf_sha256
    p_pages = pages_loader if pages_loader is not None else _default_pages

    def take_dev() -> tuple[list[dict[str, Any]], str]:
        golden = g_load()
        dev = [{k: copy.deepcopy(it[k]) for k in DEV_KEEP} for it in golden["dev"]]
        return dev, golden["pdf_sha256"]

    dev, golden_sha = _check("golden_load", take_dev)
    _require("dev_ids", lambda: tuple(d["id"] for d in dev) == EXPECTED_DEV_IDS)
    _require("dev_answerable", lambda: all(type(d["answerable"]) is bool for d in dev)
             and tuple(d["answerable"] for d in dev) == EXPECTED_ANSWERABLE)
    _require("golden_pdf_sha256", lambda: golden_sha == EXPECTED_PDF_SHA256)
    _require("pdf_exists", lambda: p_exists() is True)
    _require("pdf_sha256", lambda: p_sha() == golden_sha)

    def take_pages() -> dict[int, str]:
        raw, _empty = p_pages()
        pages = {int(p): (t or "") for p, t in raw.items()}
        if set(pages) != set(range(1, EXPECTED_PAGES + 1)):
            raise InputCheckFailed("page_count")
        return pages

    pages = _check("page_count", take_pages)
    _require("facts_absent", lambda: not any(w in t.lower() for t in pages.values() for w in ABSENT_WORDS))
    placed, facts = _check("facts_placed", lambda: place_facts(pages))
    return {"dev": dev, "pages": pages, "placed": placed, "facts": facts}


# ----------------------------------------------------------------------------- fixes (S11G3-04)
def endlabel_pages(pages: dict[int, str]) -> dict[int, str]:
    """F1: every page text becomes the stripped text + "\\n" + the end label (empty pages too)."""
    return {int(p): f"{(t or '').strip()}\n{END_LABEL.format(n=int(p))}" for p, t in pages.items()}


def pagehint_reason(held: list[int], cited: list[int]) -> str:
    return PAGEHINT_REASON.format(held=", ".join(str(p) for p in sorted(held)),
                                  cited=", ".join(str(p) for p in sorted(cited)))


def _norm_pages(page_texts: dict[int, str]) -> dict[int, str]:
    return {p: pi_agent._norm(t or "") for p, t in page_texts.items()}


def page_class(final_verdict: Any, cited: list[int] | None, quote: Any, page_texts: dict[int, str],
               norm_pages: dict[int, str] | None = None) -> tuple[str, list[int]]:
    """S11G3-07 + Q3: (page class, held pages) of one claim; first match wins. page_texts are the unlabelled pages."""
    norm = pi_agent._norm
    if final_verdict == "no_factual_content":
        return "not_a_fact", []
    pages = [int(p) for p in (cited or [])]
    if not pages:
        return "no_citation", []
    if any(p not in page_texts for p in pages):
        return "invalid_page", []
    q = quote if isinstance(quote, str) else ""
    if not q.strip():
        return "no_quote", []
    cited_norm = norm(" ".join(page_texts[p] or "" for p in pages))
    nq = norm(q)
    if nq[:QUOTE_PREFIX] in cited_norm:
        return "right", []
    q6 = nq.strip(QUOTE_MARKS + string.whitespace)
    if not q6:                                  # Q3: tested before the comparison ("" is in every page)
        return "not_found", []
    if q6[:QUOTE_PREFIX] in cited_norm:
        return "quote_marks", []
    key = q6[:QUOTE_PREFIX]
    if len(key) < MIN_SEARCH_CHARS:
        return "not_found", []
    npages = norm_pages if norm_pages is not None else _norm_pages(page_texts)
    order = sorted(page_texts)
    held = [p for p in order if key in npages[p]]
    from_pair = False
    if not held:
        for p in order:
            if p + 1 in page_texts and key in norm(f"{page_texts[p] or ''} {page_texts[p + 1] or ''}"):
                held, from_pair = [p, p + 1], True
                break
    if not held:
        return "not_found", []
    if from_pair and any(h in pages for h in held):
        return "page_break", held
    if any(h - PRINTED_OFFSET in pages for h in held):
        return "minus_11", held
    return "other_wrong", held


class PageHint:
    """F2: during one item only, pi_agent.verify_with_usage is wrapped once more (outside the text capture). The
    wrapper calls the inner function with the same arguments and replaces only the reason of a claim whose final
    verdict is in pi_agent.FAIL, whose page class is minus_11 or other_wrong and whose quote is on 1 to 3 pages."""

    def __init__(self, page_texts: dict[int, str]) -> None:
        self.page_texts = page_texts
        self.norm_pages = _norm_pages(page_texts)
        self.rounds: list[dict[str, Any]] = []
        self._calls = 0

    @contextmanager
    def installed(self):
        inner = pi_agent.verify_with_usage

        def wrapper(client: Any, s: Any, answer: str, fetched: dict[int, str]) -> Any:
            self._calls += 1
            rnd = self._calls
            verdicts, usage, model = inner(client, s, answer, fetched)
            out, changes = [], []
            for v in verdicts:
                new_v = v
                if v.get("verdict") in pi_agent.FAIL:
                    cls, held = page_class(v.get("verdict"), v.get("pages"), v.get("evidence"), self.page_texts,
                                           self.norm_pages)
                    if cls in WRONG_PAGE and 1 <= len(held) <= MAX_HINT_PAGES:
                        new_reason = pagehint_reason(held, v.get("pages") or [])
                        changes.append({"claim_id": v.get("id"), "old_reason": v.get("reason"),
                                        "new_reason": new_reason})
                        new_v = {**v, "reason": new_reason}
                out.append(new_v)
            self.rounds.append({"round": rnd, "changes": changes})
            return out, usage, model

        pi_agent.verify_with_usage = wrapper
        try:
            yield self
        finally:
            pi_agent.verify_with_usage = inner


# ----------------------------------------------------------------------------- items (S11G3-02, NEW a)
def item_plan(dev: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The 27 items in run order: repeat outer; dev-01..03, fact 1..2, endlabel 1..2, pagehint 1..2."""
    by_id = {d["id"]: d for d in dev}
    plan: list[dict[str, Any]] = []
    for rep in range(1, REPEATS + 1):
        for did in EXPECTED_DEV_IDS:
            plan.append({"id": f"a_r{rep}_{did}", "block": "A", "repeat": rep, "fix": "none", "kind": "dev",
                         "cell": did, "question": by_id[did]["question"], "dev": by_id[did], "q_no": None})
        for q_no, (_, question, _page) in enumerate(WD_ITEMS, start=1):
            plan.append({"id": f"a_r{rep}_fact_{q_no}", "block": "A", "repeat": rep, "fix": "none", "kind": "fact",
                         "cell": f"fact_{q_no}", "question": question, "dev": None, "q_no": q_no})
        for fix in ("endlabel", "pagehint"):
            for q_no, (_, question, _page) in enumerate(WD_ITEMS, start=1):
                plan.append({"id": f"b_r{rep}_{fix}_{q_no}", "block": "B", "repeat": rep, "fix": fix,
                             "kind": "fact", "cell": f"{fix}_{q_no}", "question": question, "dev": None,
                             "q_no": q_no})
    for n, spec in enumerate(plan, start=1):
        spec["n"] = n
    return plan


def _base_item(spec: dict[str, Any]) -> dict[str, Any]:
    dev = spec.get("dev")
    return {
        "n": spec["n"], "id": spec["id"], "block": spec["block"], "repeat": spec["repeat"], "fix": spec["fix"],
        "kind": spec["kind"], "cell": spec["cell"], "question": spec["question"], "q_no": spec.get("q_no"),
        "answerable": dev["answerable"] if dev else None,
        "gold_page_sets": copy.deepcopy(dev["gold_page_sets"]) if dev else None,
        "reference_claims": copy.deepcopy(dev["reference_claims"]) if dev else None,
        "known_page": spec.get("known_page"),
        "status": "not_run", "check_status": None, "stop_reason": None, "repaired": None, "refusal": None,
        "model_expected": EXPECTED_MODEL, "model_returned": None, "verifier_model_returned": None,
        "returned_models": [],
        "tokens": {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0},
        "thinking_tokens": None, "latency_s": None, "tries": 0, "http_status_codes": [], "cost_usd": "0",
        "error_class": None, "error_message": None,
        "answer_1": None, "answer_2": None, "final_answer": None, "dropped_sentences": [],
        "checks": [],
        "pagehint_rounds": [] if spec["fix"] == "pagehint" else None,
        "gold_page_cited": None, "wrong_first": 0, "lost_deleted": 0, "lost_refused": 0, "lost": 0,
        "fact_kept": None, "outcome": None,
    }


def _cited_pages(text: str | None) -> set[int] | None:
    if text is None:
        return None
    return {p for claim in pi_agent.split_claims(text) for p in claim["pages"]}


def fact_kept(final_answer: str | None, known_page: int | None, q_no: int | None) -> bool | None:
    """NEW e: a final claim cites exactly [known_page] and its text without citations holds the fact word."""
    if final_answer is None or known_page is None or q_no not in FACT_WORD_RES:
        return None
    for claim in pi_agent.split_claims(final_answer):
        if claim["pages"] == [known_page] and FACT_WORD_RES[q_no].search(pi_agent.CITE_RE.sub("", claim["text"])):
            return True
    return False


def compute_fields(item: dict[str, Any]) -> None:
    """gold_page_cited, wrong_first, lost_deleted, lost_refused (NEW c), lost, fact_kept and outcome (NEW d, Q1)."""
    checks = item["checks"]
    if item["cell"] in GOLD_CELLS:
        gold = {p for ps in (item["gold_page_sets"] or []) for p in ps}
        item["gold_page_cited"] = {}
        for key in ("answer_1", "answer_2", "final_answer"):
            cited = _cited_pages(item[key])
            item["gold_page_cited"][key] = None if cited is None else bool(cited & gold)
    first = checks[0] if checks and checks[0].get("status") == "ok" else None
    last = checks[-1] if checks and checks[-1].get("status") == "ok" else None
    dropped = set(item["dropped_sentences"] or [])
    wrong_first = sum(1 for c in first["claims"] if c["page_class"] in WRONG_PAGE) if first else 0
    lost_deleted = (sum(1 for c in last["claims"] if c["page_class"] in WRONG_PAGE and c["text"] in dropped)
                    if last else 0)
    lost_refused = wrong_first if (item["repaired"] is True and item["refusal"] is True) else 0
    item.update(wrong_first=wrong_first, lost_deleted=lost_deleted, lost_refused=lost_refused,
                lost=lost_deleted + lost_refused)
    item["fact_kept"] = fact_kept(item["final_answer"], item["known_page"], item["q_no"]) \
        if item["kind"] == "fact" else None
    hand = any(c["page_class"] in READ_BY_HAND_CLASSES
               or (c["page_class"] == "right" and c["final_verdict"] in pi_agent.FAIL)
               for chk in checks for c in chk.get("claims", []))
    if item["status"] != "ok":
        outcome = "failed"
    elif item["lost"] > 0:
        outcome = "lost"
    elif item["refusal"] is True:
        outcome = "refused"
    elif wrong_first > 0:
        outcome = "wrong_page_not_lost"
    elif hand or dropped or item["fact_kept"] is False:
        outcome = "read_by_hand"
    else:
        outcome = "clean"
    item["outcome"] = outcome


def _run_item(spec: dict[str, Any], fn: Callable[[], Any], *, ledger: CostLedger, usage: _RecordingUsageLogger,
              tc: TextCapture, page_texts: dict[int, str]) -> tuple[dict[str, Any], str | None]:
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
    answers = [c for c in calls if c["lane"] == "answer"]
    item["answer_1"] = answers[0]["text"] if len(answers) >= 1 else None
    item["answer_2"] = answers[1]["text"] if len(answers) >= 2 else None
    npages = _norm_pages(page_texts)
    checks = []
    for rnd, chk in enumerate(tc.checks[k0:], start=1):
        claims = []
        for c in chk["claims"]:
            cls, held = page_class(c["final_verdict"], c["pages"], c["raw_quote"], page_texts, npages)
            claims.append({**c, "page_class": cls, "held_pages": held})
        checks.append({"round": rnd, "status": chk["status"], "claims": claims})
    item["checks"] = checks
    if result is not None:
        for key in ("status", "check_status", "stop_reason", "repaired", "refusal", "model_returned",
                    "verifier_model_returned"):
            item[key] = result[key]
        item["final_answer"] = result["answer"]
        item["dropped_sentences"] = list(result["dropped_sentences"])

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
    compute_fields(item)
    if cap:
        return item, "cap_refused"
    if drift is not None:
        return item, "model_mismatch"
    return item, None


# ----------------------------------------------------------------------------- exit code and summary (S11G3-11)
def dev_probe_exit_code(items: list[dict[str, Any]], plan: list[dict[str, Any]]) -> int:
    """0 only if all 27 planned items have status "ok" and every call made returned the expected model."""
    if len(plan) != len(CELLS) * REPEATS or [i["id"] for i in items] != [p["id"] for p in plan]:
        return 1
    for it in items:
        if it["status"] != "ok":
            return 1
        models = it["returned_models"]
        if not models or any(m != EXPECTED_MODEL for m in models):
            return 1
    return 0


def cell_summary(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One cell per question and fix: counts only, no rates, no statistics (Q5: outcomes over all planned items)."""
    cells = []
    for cell in CELLS:
        group = [i for i in items if i["cell"] == cell]
        n_ok = sum(1 for i in group if i["status"] == "ok")
        outcomes = Counter(i["outcome"] for i in group)
        classes = Counter(c["page_class"] for i in group for chk in i["checks"][:1] if chk["status"] == "ok"
                          for c in chk["claims"])
        cells.append({
            "cell": cell,
            "planned": REPEATS,
            "n": n_ok,
            "no_result": REPEATS - n_ok,
            "outcomes": {k: outcomes[k] for k in OUTCOMES if outcomes.get(k)},
            "wrong_first": sum(i["wrong_first"] for i in group),
            "lost_deleted": sum(i["lost_deleted"] for i in group),
            "lost_refused": sum(i["lost_refused"] for i in group),
            "page_classes_round1": {k: classes[k] for k in PAGE_CLASSES if classes.get(k)},
            "fact_kept": None if cell.startswith("dev-") else sum(1 for i in group if i["fact_kept"] is True),
        })
    return cells


def _counts(d: dict[str, int]) -> str:
    return ",".join(f"{k}:{v}" for k, v in d.items()) or "-"


def summary_lines(doc: dict[str, Any]) -> list[str]:
    """One line per item, one per cell, then the total. Ids, labels, yes/no, counts and cost only."""
    lines = []
    for it in doc["items"]:
        lines.append(f"{it['id']} status={it['status']} outcome={it['outcome']} repaired={_fmt(it['repaired'])} "
                     f"refusal={_fmt(it['refusal'])} wrong_first={it['wrong_first']} "
                     f"lost_deleted={it['lost_deleted']} lost_refused={it['lost_refused']} "
                     f"fact_kept={_fmt(it['fact_kept'])} cost_usd={it['cost_usd']}")
    for c in doc["summary"]:
        lines.append(f"cell {c['cell']} planned={c['planned']} n={c['n']} no_result={c['no_result']} "
                     f"outcomes={_counts(c['outcomes'])} wrong_first={c['wrong_first']} "
                     f"lost_deleted={c['lost_deleted']} lost_refused={c['lost_refused']} "
                     f"classes_r1={_counts(c['page_classes_round1'])} fact_kept={_fmt(c['fact_kept'])}")
    budget = doc["budget"]
    lines.append(f"total_cost_usd={doc['total_cost_usd']} spent_before_usd={budget['spent_before_usd']} "
                 f"cap_usd={budget['cap_usd']} ended_early={_fmt(doc['ended_early']['reason'])} "
                 f"exit={doc['exit_code']}")
    return lines


# ----------------------------------------------------------------------------- the run (S11G3-10, -11)
def run_dev_probe(
    *,
    real: bool,
    root: Path | str | None = None,
    lock_path: Path | str | None = None,
    arm_root: Path | str | None = None,
    golden_loader: Callable[[], dict] | None = None,
    pdf_exists_fn: Callable[[], bool] | None = None,
    pdf_sha256_fn: Callable[[], str] | None = None,
    pages_loader: Callable[[], tuple[dict[int, str], list[int]]] | None = None,
    azure_sdk_factory: Callable[[float], Any] | None = None,
    sleep_fn: Callable[[float], Any] | None = None,
    now_fn: Callable[[], datetime] | None = None,
    allow_stub_for_test: bool = False,
) -> tuple[int, dict[str, Any], Path]:
    """Run the dev probe. Every argument except real is a keyword-only test hook that no command-line option or
    environment variable sets; path defaults are resolved here at call time."""
    _refuse_unless_real(real, allow_stub_for_test, "dev probe")
    root_abs = Path(root) if root is not None else DEFAULT_PROBE_ROOT
    lock_abs = Path(lock_path) if lock_path is not None else default_s11_paths(ROOT)[2]
    ledger_path, usage_path = s11g_run_paths(Path(arm_root) if arm_root is not None else None)

    with paid_lock(lock_path=lock_abs):
        inputs = load_inputs(golden_loader=golden_loader, pdf_exists_fn=pdf_exists_fn,
                             pdf_sha256_fn=pdf_sha256_fn, pages_loader=pages_loader)
        folder = _new_folder(root_abs, now_fn)
        s = load_settings(S11G_SETTINGS_PATH)
        check_settings(s)
        prices = load_prices(S11G_PRICES_PATH)
        spent_before = CostLedger(ledger_path, prices=prices).spent_usd
        cap = cap_for(spent_before)
        ledger = CostLedger(ledger_path, prices=prices, cap_usd=cap)
        usage = _RecordingUsageLogger(usage_path)

        real_pages, placed = inputs["pages"], inputs["placed"]
        wd_pages = build_wd_pages()
        labelled = endlabel_pages(wd_pages)
        docs = {   # key -> (dict sent to run_wd_answer, unlabelled pages for the page class)
            "dev": (real_pages, real_pages),
            "fact": (placed, placed),
            "endlabel": (labelled, wd_pages),
            "pagehint": (wd_pages, wd_pages),
        }
        fact_pages = {f["fact"]: f["used_page"] for f in inputs["facts"]}
        plan = item_plan(inputs["dev"])
        for spec in plan:
            if spec["kind"] == "fact":
                spec["known_page"] = fact_pages[spec["q_no"]] if spec["block"] == "A" else WD_ITEMS[spec["q_no"] - 1][2]

        capture = ClientCapture(sdk_factory=azure_sdk_factory, sleep_fn=sleep_fn)
        tc = TextCapture()
        items: list[dict[str, Any]] = []
        ended: dict[str, Any] = {"reason": None, "after_item": None}
        items_dir = folder / "items"
        with capture.installed(), tc.installed():
            for spec in plan:
                if ended["reason"] is not None:
                    item = _base_item(spec)
                    compute_fields(item)
                else:
                    key = "dev" if spec["kind"] == "dev" else ("fact" if spec["block"] == "A" else spec["fix"])
                    sent, texts = docs[key]

                    def call(_spec: dict[str, Any] = spec, _sent: dict[int, str] = sent) -> Any:
                        return s11_answer.run_wd_answer(
                            f"s11g-dev-probe-{_spec['id']}", _spec["question"], dict(_sent),
                            s=s, ledger=ledger, usage_log=usage, out_dir=None,
                        )

                    if spec["fix"] == "pagehint":
                        hint = PageHint(texts)
                        with hint.installed():
                            item, reason = _run_item(spec, call, ledger=ledger, usage=usage, tc=tc, page_texts=texts)
                        item["pagehint_rounds"] = copy.deepcopy(hint.rounds)
                    else:
                        item, reason = _run_item(spec, call, ledger=ledger, usage=usage, tc=tc, page_texts=texts)
                    if reason is not None:
                        ended = {"reason": reason, "after_item": spec["id"]}
                items.append(item)
                write_once_json(items_dir / f"{spec['n']:02d}_{spec['id']}.json", item)

        code = dev_probe_exit_code(items, plan)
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
                "agent_max_tokens": s.agent_max_tokens,
                "verifier_max_tokens": s.verifier_max_tokens,
                "agent_timeout_s": s.agent_timeout_s,
                "verifier_timeout_s": s.verifier_timeout_s,
                "expected_model": EXPECTED_MODEL,
                "fixes": {"endlabel": END_LABEL, "pagehint": PAGEHINT_REASON},
            },
            "budget": {
                "spent_before_usd": _usd(spent_before),
                "cap_usd": _usd(cap),
                "stop_usd": _usd(RUN_STOP_USD),
                "cap_rule": "min(30.0, spent_before + 2.0)",
            },
            "inputs": {
                "page_count": len(real_pages),
                "facts": copy.deepcopy(inputs["facts"]),
                "repeats": REPEATS,
                "invented_pages": len(wd_pages),
                "items": len(plan),
            },
            "items": items,
            "summary": cell_summary(items),
            "ended_early": ended,
            "total_cost_usd": _usd(ledger.spent_usd - spent_before),
            "exit_code": code,
        }
        write_once_json(folder / "dev_probe.json", doc)
    return code, doc, folder


# ----------------------------------------------------------------------------- command line
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.s11.s11g_dev_probe",
                                 description="S11-G dev probe (provisional GPT arm).")
    ap.add_argument("--real", action="store_true", help="Required flag confirming the paid run")
    args = ap.parse_args(argv)
    try:
        code, doc, folder = run_dev_probe(real=args.real)
    except CanaryRefused as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    except (PaidLockHeld, WriteOnceError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3
    except InputCheckFailed as exc:
        print(f"REFUSED: input check failed: {exc.check}", file=sys.stderr)
        return 4
    except CanarySafetyError as exc:
        print(f"FAILED: CanarySafetyError: {scrub(str(exc), _probe_secrets())}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"FAILED: {type(exc).__name__}", file=sys.stderr)
        return 1
    for line in summary_lines(doc):
        print(line)
    print(f"written {folder / 'dev_probe.json'}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "END_LABEL",
    "INPUT_CHECKS",
    "InputCheckFailed",
    "PAGEHINT_REASON",
    "PROBE_SCHEMA",
    "PageHint",
    "cell_summary",
    "compute_fields",
    "dev_probe_exit_code",
    "endlabel_pages",
    "fact_kept",
    "item_plan",
    "load_inputs",
    "main",
    "page_class",
    "pagehint_reason",
    "place_facts",
    "run_dev_probe",
    "summary_lines",
]
