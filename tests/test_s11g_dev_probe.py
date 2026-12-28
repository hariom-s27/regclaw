"""S11G3 (provisional GPT arm): offline tests of eval.s11.s11g_dev_probe. Fakes only: genuine openai.OpenAI on
httpx.MockTransport (Server/ok/err from test_s11g_azure_messages), invented rules text (the frozen rules file is never
read), an invented golden dict and invented page texts given through keyword-only hooks (the frozen golden file, its
manifest and the PDF are never read), invented words only, files only in tmp_path, network blocked. Every path
default (probe root, paid lock, arm ledger/usage, golden, manifest, PDF) is redirected or replaced.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import random
import re
from types import SimpleNamespace as NS

import httpx
import pytest

from eval.s11 import answer
from eval.s11 import s11g_canary as sc
from eval.s11 import s11g_check_probe as scp
from eval.s11 import s11g_dev_probe as scd
from eval.s11.golden import EXPECTED_DEV_IDS, EXPECTED_PDF_SHA256, GoldenValidationError
from eval.s11.ledger import WriteOnceError, paid_lock
from tests._netguard import block_network
from tests.test_s11g_azure_messages import FAKE_ENDPOINT, FAKE_KEY, MODEL_OK, Server, err, ok

import azure_messages as am
import pi_agent
import pi_common

REPO = Path(__file__).resolve().parents[1]
S11G_SETTINGS = REPO / "pageindex" / "pi_settings_s11g.yaml"
RULES = "Rules zentha: cite pages as [p. N]."
FIXED_NOW = datetime(2026, 12, 27, 9, 0, 0, tzinfo=timezone.utc)
STAMP = "20261227T090000Z"
DRIFT_MODEL = "gpt-5-mini-2099-01-01"
FAKE_HOST = "vexmor-res.openai.azure.com"
MARKER = "zorbleck"
REFUSAL = pi_agent.EXPECTED_REFUSAL
OLD_REASON = "invented | evidence quote not found verbatim on cited pages"

WORDS = ("river", "stone", "table", "window", "garden", "morning", "paper", "letter", "basket", "bridge", "candle",
         "chair", "cloud", "corner", "field", "lamp")


def filler(seed: str, n_chars: int = 600) -> str:
    rng = random.Random(seed)
    text = ""
    while len(text) < n_chars:
        sentence = " ".join(rng.choice(WORDS) for _ in range(rng.randint(6, 12))).capitalize() + "."
        text = sentence if not text else f"{text} {sentence}"
    return text


REAL = {p: filler(f"s11g3-real-{p}") for p in range(1, 117)}       # stands in for the real pages
WD = sc.build_wd_pages()                                            # the canary's invented pages
FACT = {1: sc.WD_FACTS[37], 2: sc.WD_FACTS[88]}
SNIP = {40: REAL[40][:60], 60: REAL[60][:60]}
DEV_Q = ("Where are the plimsk rows kept?", "How often are the plimsk carts counted?",
         "What colour is the plimsk moon?")
DEV1 = "The plimsk rows are kept beside the old wall [p. 40]."
DEV2 = "The plimsk carts are counted twice [p. 60]."
DEV_REF = "Plimsk reference text."
INVENTED_WORDS = ("Quindle", "dravel", "tarlow", "Vexmor", "zentha", "plimsk", MARKER)


def fact_answer(q: int, cite: int | str) -> str:
    tag = f"p. {cite}" if isinstance(cite, int) else cite
    return f"{FACT[q][:-1]} [{tag}]."


def golden_doc(dev_ids=EXPECTED_DEV_IDS, answerable=(True, True, False), sha=EXPECTED_PDF_SHA256) -> dict:
    test = [{"id": f"gtp-{i:02d}", "type": "single_fact", "answerable": True,
             "question": f"{MARKER} question {i}?", "reference": f"{MARKER} reference.",
             "reference_claims": [f"{MARKER} claim."], "gold_page_sets": [[5]], "unanswerable_note": ""}
            for i in range(1, 17)]
    pages = ([[40]], [[60, 61]], [])
    dev = []
    for i, (did, ans) in enumerate(zip(dev_ids, answerable)):
        dev.append({"id": did, "type": "single_fact" if ans else "unanswerable_out_of_scope", "answerable": ans,
                    "question": DEV_Q[i], "reference": DEV_REF if i < 2 else REFUSAL,
                    "reference_claims": ["Plimsk claim."] if i < 2 else [], "gold_page_sets": pages[i],
                    "unanswerable_note": "" if i < 2 else "Invented plimsk note."})
    return {"schema": "s11-golden-v2", "pdf_sha256": sha,
            "page_convention": "all pages are physical PDF page index (1-based)", "test": test, "dev": dev}


DEV_LIST = golden_doc()["dev"]
PLAN = scd.item_plan(DEV_LIST)
IDS = [s["id"] for s in PLAN]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", FAKE_ENDPOINT)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    block_network(monkeypatch, "s11g dev probe tests forbid network")
    # invented rules text: the frozen rules file is never read here
    monkeypatch.setattr(answer, "load_answer_rules", lambda *a, **k: RULES)
    monkeypatch.setattr(pi_agent, "load_answer_rules", lambda *a, **k: RULES)


# --------------------------------------------------------------------------- fakes
def verdict(v, evidence, claim_id=1):
    entry = {"claim_id": claim_id, "verdict": v, "evidence": evidence, "reason": "invented"}
    return ok(calls=[("call_v", "report_verdicts", json.dumps({"verdicts": [entry]}))], finish="tool_calls")


def default_replies(item_id: str, fact_pages: dict[int, int]) -> list:
    if item_id.endswith("dev-01"):
        return [ok(DEV1), verdict("supported", SNIP[40])]
    if item_id.endswith("dev-02"):
        return [ok(DEV2), verdict("supported", SNIP[60])]
    if item_id.endswith("dev-03"):
        return [ok(REFUSAL)]
    q = int(item_id[-1])
    page = fact_pages[q] if item_id.startswith("a_") else (37 if q == 1 else 88)
    return [ok(fact_answer(q, page)), verdict("supported", FACT[q])]


def script(overrides: dict | None = None, fact_pages: dict | None = None) -> list:
    overrides = overrides or {}
    fp = fact_pages or {1: 37, 2: 88}
    return [r for i in IDS for r in (overrides[i] if i in overrides else default_replies(i, fp))]


def sdk_factory_for(server):
    def factory(timeout_s):
        return am.make_azure_openai_sdk(timeout_s, http_client=httpx.Client(transport=httpx.MockTransport(server)))
    return factory


def hooks(server, sleeps, **over):
    h = dict(azure_sdk_factory=sdk_factory_for(server), sleep_fn=sleeps.append, now_fn=lambda: FIXED_NOW,
             allow_stub_for_test=True, golden_loader=lambda: golden_doc(), pdf_exists_fn=lambda: True,
             pdf_sha256_fn=lambda: EXPECTED_PDF_SHA256, pages_loader=lambda: (dict(REAL), []))
    h.update(over)
    return h


def run(tmp_path, server, **over):
    sleeps: list[float] = []
    code, doc, folder = scd.run_dev_probe(
        real=False, root=tmp_path / "probe", lock_path=tmp_path / "paid.lock", arm_root=tmp_path / "arm",
        **hooks(server, sleeps, **over))
    return NS(code=code, doc=doc, folder=folder, sleeps=sleeps, server=server,
              items={i["id"]: i for i in doc["items"]})


def redirect(monkeypatch, tmp_path):
    """All path defaults (probe root, paid lock, arm ledger/usage) to tmp_path."""
    monkeypatch.setattr(scd, "DEFAULT_PROBE_ROOT", tmp_path / "probe")
    monkeypatch.setattr(scd, "default_s11_paths", lambda root=None: (
        tmp_path / "s11" / "ledger.jsonl", tmp_path / "s11" / "usage.jsonl", tmp_path / "paid.lock"))
    monkeypatch.setattr(scd, "s11g_run_paths", lambda root=None: (
        tmp_path / "arm" / "ledger.jsonl", tmp_path / "arm" / "usage.jsonl"))


def via_main(monkeypatch, tmp_path, server, **over):
    """main(["--real"]) with the real run, fake-mode hooks and redirected defaults."""
    redirect(monkeypatch, tmp_path)
    real_run = scd.run_dev_probe
    h = hooks(server, [], **over)
    monkeypatch.setattr(scd, "run_dev_probe", lambda **kw: real_run(**{**kw, "real": False, **h}))
    return scd.main(["--real"])


def body_text(body: dict) -> str:
    return "\n".join(m.get("content") or "" for m in body["messages"] if isinstance(m.get("content"), str))


def raiser(exc):
    def f():
        raise exc
    return f


# --------------------------------------------------------------------------- refusals (exit 2 and 3)
def test_d1_refuses_without_real(tmp_path, monkeypatch):
    monkeypatch.delenv("REGCLAW_STUB", raising=False)
    redirect(monkeypatch, tmp_path)
    assert scd.main([]) == 2
    assert list(tmp_path.iterdir()) == []


def test_d2_refuses_while_stub_set(tmp_path, monkeypatch):
    redirect(monkeypatch, tmp_path)
    assert scd.main(["--real"]) == 2
    assert list(tmp_path.iterdir()) == []


def test_d3_refuses_when_paid_lock_held(tmp_path, monkeypatch):
    monkeypatch.delenv("REGCLAW_STUB", raising=False)
    redirect(monkeypatch, tmp_path)
    with paid_lock(lock_path=tmp_path / "paid.lock"):
        assert scd.main(["--real"]) == 3
    assert not (tmp_path / "probe").exists() and not (tmp_path / "arm").exists()


def test_d4_refuses_when_folder_exists(tmp_path, monkeypatch):
    (tmp_path / "probe" / STAMP).mkdir(parents=True)
    server = Server(*script())
    with pytest.raises(WriteOnceError):
        run(tmp_path, server)
    assert not (tmp_path / "arm").exists() and server.requests == []
    def raise_write_once(**kw):
        raise WriteOnceError("folder exists")

    redirect(monkeypatch, tmp_path)
    monkeypatch.setattr(scd, "run_dev_probe", raise_write_once)
    assert scd.main(["--real"]) == 3


# --------------------------------------------------------------------------- input check (exit 4, NEW i, P1)
SHORT_FROM_37 = {**REAL, **{p: "short page" for p in range(37, 117)}}
NO_SPACE_37 = {**REAL, 37: "x" * 600}
PAGES_115 = {p: REAL[p] for p in range(1, 116)}
TARLOW_5 = {**REAL, 5: REAL[5] + " A Tarlow bale."}

CHECK_CASES = [
    ("golden_load", "validation", dict(golden_loader=raiser(GoldenValidationError(f"{MARKER} invalid item")))),
    ("golden_load", "oserror", dict(golden_loader=raiser(OSError(f"{MARKER} unreadable")))),
    ("golden_load", "keyerror", dict(golden_loader=lambda: {"pdf_sha256": EXPECTED_PDF_SHA256, "test": []})),
    ("dev_ids", "ids", dict(golden_loader=lambda: golden_doc(dev_ids=("dev-01", "dev-02", "dev-04")))),
    ("dev_answerable", "flags", dict(golden_loader=lambda: golden_doc(answerable=(True, True, True)))),
    ("golden_pdf_sha256", "golden_sha", dict(golden_loader=lambda: golden_doc(sha="0" * 64))),
    ("pdf_exists", "missing", dict(pdf_exists_fn=lambda: False)),
    ("pdf_sha256", "pdf_sha", dict(pdf_sha256_fn=lambda: "1" * 64)),
    ("page_count", "115", dict(pages_loader=lambda: (dict(PAGES_115), []))),
    ("page_count", "loader_raises", dict(pages_loader=raiser(RuntimeError(f"{MARKER} pymupdf failure")))),
    ("facts_absent", "tarlow", dict(pages_loader=lambda: (dict(TARLOW_5), []))),
    ("facts_placed", "all_short", dict(pages_loader=lambda: (dict(SHORT_FROM_37), []))),
    ("facts_placed", "no_whitespace", dict(pages_loader=lambda: (dict(NO_SPACE_37), []))),
]


@pytest.mark.parametrize("name,case_id,over", CHECK_CASES, ids=[f"{c[0]}-{c[1]}" for c in CHECK_CASES])
def test_d5_input_check_refuses_with_4(tmp_path, monkeypatch, capsys, name, case_id, over):
    server = Server(*script())
    rc = via_main(monkeypatch, tmp_path, server, **over)
    cap = capsys.readouterr()
    assert rc == 4
    assert cap.err.strip() == f"REFUSED: input check failed: {name}" and cap.out == ""
    for text in (MARKER, *DEV_Q, DEV_REF):
        assert text not in cap.err
    assert not (tmp_path / "probe").exists() and not (tmp_path / "arm").exists()
    assert server.requests == []


def test_d5b_input_check_error_carries_no_message():
    with pytest.raises(scd.InputCheckFailed) as info:
        scd.load_inputs(golden_loader=raiser(OSError(f"{MARKER} unreadable")), pdf_exists_fn=lambda: True,
                        pdf_sha256_fn=lambda: EXPECTED_PDF_SHA256, pages_loader=lambda: (dict(REAL), []))
    assert info.value.check == "golden_load" and str(info.value) == "golden_load"
    assert info.value.__context__ is None and info.value.__cause__ is None
    assert MARKER not in repr(info.value)
    assert set(scd.INPUT_CHECKS) == {c[0] for c in CHECK_CASES}


def test_d6_default_loader_uses_named_paths_and_drops_test_items(monkeypatch):
    calls: dict = {}

    def fake_golden(path, manifest):
        calls["golden"] = (Path(path), Path(manifest))
        return golden_doc()

    def fake_exists(path):
        calls["exists"] = Path(path)
        return True

    def fake_sha(path):
        calls["sha"] = Path(path)
        return EXPECTED_PDF_SHA256

    def fake_pages(path):
        calls["pages"] = Path(path)
        return dict(REAL), []

    monkeypatch.setattr(scd, "load_frozen_golden", fake_golden)
    monkeypatch.setattr(scd, "_pdf_exists", fake_exists)
    monkeypatch.setattr(scd, "sha256_file", fake_sha)
    monkeypatch.setattr(scd, "extract_all_pages", fake_pages)
    out = scd.load_inputs()
    pdf = REPO / "data" / "pdfs" / "guidelines_GTP.pdf"
    assert calls == {"golden": (REPO / "eval" / "s11" / "golden_v1.json",
                                REPO / "eval" / "s11" / "manifests" / "golden_v1.json"),
                     "exists": pdf, "sha": pdf, "pages": pdf}
    assert set(out) == {"dev", "pages", "placed", "facts"}
    assert [d["id"] for d in out["dev"]] == list(EXPECTED_DEV_IDS)
    assert all(set(d) == set(scd.DEV_KEEP) for d in out["dev"])
    assert MARKER not in repr(out) and DEV_REF not in json.dumps(out["dev"])


# --------------------------------------------------------------------------- happy path
def test_d7_happy_path_27_items_in_order(tmp_path):
    orig_client, orig_verify = am.azure_answer_client, pi_agent.verify_with_usage
    r = run(tmp_path, Server(*script()))
    assert r.code == 0 and r.doc["exit_code"] == 0
    assert [i["id"] for i in r.doc["items"]] == IDS and len(IDS) == 27
    assert IDS[:9] == ["a_r1_dev-01", "a_r1_dev-02", "a_r1_dev-03", "a_r1_fact_1", "a_r1_fact_2",
                       "b_r1_endlabel_1", "b_r1_endlabel_2", "b_r1_pagehint_1", "b_r1_pagehint_2"]
    assert len(r.server.requests) == 51
    for it in r.doc["items"]:
        assert it["status"] == "ok" and set(it["returned_models"]) == {MODEL_OK}
    items_dir = r.folder / "items"
    assert sorted(p.name for p in items_dir.iterdir()) == [f"{s['n']:02d}_{s['id']}.json" for s in PLAN]
    for s, it in zip(PLAN, r.doc["items"]):
        assert json.loads((items_dir / f"{s['n']:02d}_{s['id']}.json").read_text(encoding="utf-8")) == it
    # 51 calls x (100 x 0.25 + 20 x 2.00) / 1e6
    assert r.doc["total_cost_usd"] == "0.003315"
    assert Decimal(r.doc["total_cost_usd"]) == sum(Decimal(i["cost_usd"]) for i in r.doc["items"])
    cells = {c["cell"]: c for c in r.doc["summary"]}
    assert list(cells) == list(scd.CELLS)
    for c in cells.values():
        assert (c["planned"], c["n"], c["no_result"]) == (3, 3, 0)
    assert cells["dev-03"]["outcomes"] == {"refused": 3} and cells["dev-01"]["outcomes"] == {"clean": 3}
    assert cells["dev-01"]["page_classes_round1"] == {"right": 3} and cells["dev-01"]["fact_kept"] is None
    assert cells["pagehint_2"]["fact_kept"] == 3 and cells["fact_1"]["outcomes"] == {"clean": 3}
    d3 = r.items["a_r1_dev-03"]   # exact refusal: no check call
    assert (d3["status"], d3["refusal"], d3["check_status"], d3["outcome"], d3["checks"]) == (
        "ok", True, "check_skipped_refusal", "refused", [])
    assert d3["returned_models"] == [MODEL_OK] and d3["gold_page_cited"] is None
    d1 = r.items["a_r1_dev-01"]
    assert d1["gold_page_cited"] == {"answer_1": True, "answer_2": None, "final_answer": True}
    assert (d1["question"], d1["answerable"], d1["gold_page_sets"], d1["reference_claims"]) == (
        DEV_Q[0], True, [[40]], ["Plimsk claim."])
    assert r.items["a_r1_fact_2"]["known_page"] == 88 and r.items["a_r1_fact_2"]["fact_kept"] is True
    assert r.items["b_r1_pagehint_1"]["pagehint_rounds"] == [{"round": 1, "changes": []}]
    assert r.items["a_r1_fact_1"]["pagehint_rounds"] is None
    assert r.doc["label"] == "provisional (GPT)" and r.doc["ended_early"] == {"reason": None, "after_item": None}
    assert r.doc["budget"] == {"spent_before_usd": "0", "cap_usd": "2", "stop_usd": "2",
                               "cap_rule": "min(30.0, spent_before + 2.0)"}
    assert (r.doc["settings"]["answer_effort"], r.doc["settings"]["verifier_effort"]) == ("medium", "low")
    assert r.doc["inputs"]["facts"] == [
        {"fact": 1, "target_page": 37, "used_page": 37, "page_length": len(REAL[37].strip())},
        {"fact": 2, "target_page": 88, "used_page": 88, "page_length": len(REAL[88].strip())}]
    assert json.loads((r.folder / "dev_probe.json").read_text(encoding="utf-8")) == r.doc
    assert not list(r.folder.rglob("effort.json"))
    assert am.azure_answer_client is orig_client and pi_agent.verify_with_usage is orig_verify


def test_d8_main_test_item_guard_and_secrecy(tmp_path, monkeypatch, capsys):
    written: list[Path] = []
    orig_write = scd.write_once_json
    monkeypatch.setattr(scd, "write_once_json", lambda p, payload: (written.append(Path(p)), orig_write(p, payload))[1])
    server = Server(*script())
    rc = via_main(monkeypatch, tmp_path, server)
    cap = capsys.readouterr()
    assert rc == 0 and len(cap.out.strip().splitlines()) == 27 + 9 + 1
    assert len(written) == 28 and all(p.resolve().is_relative_to(tmp_path.resolve()) for p in written)
    assert (tmp_path / "probe" / STAMP / "dev_probe.json").exists()
    blobs = [p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file()]
    for body in server.bodies:
        assert MARKER not in json.dumps(body, ensure_ascii=False)
    for text in (cap.out, cap.err, *blobs):
        for secret in (MARKER, FAKE_KEY, FAKE_ENDPOINT, FAKE_HOST, RULES, REAL[1][:60], WD[1][:60]):
            assert secret not in text
    for screen in (cap.out, cap.err):
        for word in INVENTED_WORDS:
            assert word.lower() not in screen.lower()
        for text in (*DEV_Q, DEV1, DEV2, SNIP[40], SNIP[60], DEV_REF, "Plimsk claim", "invented",
                     *FACT.values(), *(q for _, q, _ in sc.WD_ITEMS)):
            assert text not in screen
        assert re.search(r"\[p", screen) is None


# --------------------------------------------------------------------------- F1 and F2 (S11G3-04)
def test_d9_f1_end_labels(tmp_path):
    r = run(tmp_path, Server(*script()))
    bodies = r.server.bodies
    endlabel_idx = {17 * rep + k for rep in range(3) for k in range(9, 13)}
    for i, body in enumerate(bodies):
        text = body_text(body)
        if i in endlabel_idx:
            assert [int(n) for n in re.findall(r"=== PDF page (\d+) ===", text)] == list(range(1, 117))
            assert [int(n) for n in re.findall(r"=== End of PDF page (\d+) ===", text)] == list(range(1, 117))
        else:
            assert "End of PDF page" not in text
            if "=== PDF page " in text:
                assert len(re.findall(r"=== PDF page (\d+) ===", text)) == 116
    for i in (0, 9):   # answer effort medium, checker effort low, unchanged
        assert bodies[i]["reasoning_effort"] == "medium" and bodies[i + 1]["reasoning_effort"] == "low"
    labelled = scd.endlabel_pages(WD)
    assert labelled[37] == WD[37].strip() + "\n=== End of PDF page 37 ===" and WD[37] != labelled[37]


def test_d9b_literals_bytes_and_sha256():
    assert len(scd.END_LABEL.encode("utf-8")) == 27
    assert hashlib.sha256(scd.END_LABEL.encode("utf-8")).hexdigest() == (
        "ce171f28bb9b698f9911baffc64f3b4860024d9980c8c3c6833a697d815c3067")
    assert len(scd.PAGEHINT_REASON.encode("utf-8")) == 79
    assert hashlib.sha256(scd.PAGEHINT_REASON.encode("utf-8")).hexdigest() == (
        "f0ae46d48d938499f3cbe5e88309d2d77fe1873ecdfbe956274a779871f7a3d0")


def test_d10_f2_changes_the_repair_message_and_capture_keeps_old_reason(tmp_path):
    wrong_then_fixed = [ok(fact_answer(1, 27)), verdict("supported", FACT[1]),
                        ok(fact_answer(1, 37)), verdict("supported", FACT[1])]
    r = run(tmp_path, Server(*script({"a_r1_fact_1": wrong_then_fixed, "b_r1_pagehint_1": wrong_then_fixed})))
    assert r.code == 0
    repairs = [b["messages"][-1]["content"] for b in r.server.bodies
               if isinstance(b["messages"][-1].get("content"), str)
               and b["messages"][-1]["content"].startswith("Citation check failed")]
    control, hinted = repairs   # a_r1_fact_1 runs before b_r1_pagehint_1
    new_reason = "The supporting text is on PDF page(s) 37, not on the cited page(s) 27."
    assert new_reason in hinted and "invented" not in hinted and "not found verbatim" not in hinted
    assert OLD_REASON in control and "The supporting text is on" not in control
    it = r.items["b_r1_pagehint_1"]
    claim = it["checks"][0]["claims"][0]
    assert (claim["final_verdict"], claim["final_reason"], claim["page_class"], claim["held_pages"]) == (
        "partially_supported", OLD_REASON, "other_wrong", [37])
    assert it["pagehint_rounds"] == [
        {"round": 1, "changes": [{"claim_id": 1, "old_reason": OLD_REASON, "new_reason": new_reason}]},
        {"round": 2, "changes": []}]
    assert (it["wrong_first"], it["lost"], it["fact_kept"], it["outcome"]) == (1, 0, True, "wrong_page_not_lost")
    assert r.items["a_r1_fact_1"]["outcome"] == "wrong_page_not_lost"


S_BRICK = "Zentha bricks are stacked in rows of seven near the gate."
S_CART_A, S_CART_B = "Vexmor carts are washed", "every ninth morning by hand."
S_CART = f"{S_CART_A} {S_CART_B}"
S_FOUR = "Plimsk lanterns hang from the third beam of the barn."
S_TWO = "Dravel ropes are coiled beside the cellar door at dusk."
NOT_THERE = "Nothing of this sort is written on any zentha page."


def pc_pages() -> dict[int, str]:
    pages = {p: filler(f"s11g3-pc-{p}", 300) for p in range(1, 117)}
    pages[40] = f"{pages[40]} {S_BRICK} {S_TWO}"
    pages[50] = f"{S_TWO} {pages[50]} {S_CART_A}"
    pages[51] = f"{S_CART_B} {pages[51]}"
    for p in (60, 70, 80, 90):
        pages[p] = f"{pages[p]} {S_FOUR}"
    return pages


PC = pc_pages()

F2_CASES = [
    ("more_than_3_pages", "partially_supported", [27], S_FOUR, None),
    ("quote_not_found", "partially_supported", [27], NOT_THERE, None),
    ("claim_passed", "supported", [27], S_BRICK, None),
    ("other_wrong_one_page", "unsupported", [27], S_BRICK,
     "The supporting text is on PDF page(s) 40, not on the cited page(s) 27."),
    ("minus_11_two_pages_ascending", "partially_supported", [29, 27], S_TWO,
     "The supporting text is on PDF page(s) 40, 50, not on the cited page(s) 27, 29."),
]


@pytest.mark.parametrize("case_id,v,pages,evidence,new_reason", F2_CASES, ids=[c[0] for c in F2_CASES])
def test_d11_f2_wrapper_rule(monkeypatch, case_id, v, pages, evidence, new_reason):
    original = {"id": 1, "text": "Invented zentha sentence [p. 27].", "pages": pages, "verdict": v,
                "evidence": evidence, "reason": OLD_REASON}
    returned = [dict(original)]

    def inner(client, s, ans, fetched):
        return returned, {"input_tokens": 0}, MODEL_OK

    monkeypatch.setattr(pi_agent, "verify_with_usage", inner)
    hint = scd.PageHint(PC)
    with hint.installed():
        assert pi_agent.verify_with_usage is not inner
        out, usage, model = pi_agent.verify_with_usage(None, None, "x", {})
    assert pi_agent.verify_with_usage is inner and model == MODEL_OK
    (claim,) = out
    assert {k: claim[k] for k in claim if k != "reason"} == {k: original[k] for k in original if k != "reason"}
    assert returned[0] == original   # the inner result is never changed in place
    if new_reason is None:
        assert claim["reason"] == OLD_REASON and hint.rounds == [{"round": 1, "changes": []}]
    else:
        assert claim["reason"] == new_reason
        assert hint.rounds == [{"round": 1, "changes": [
            {"claim_id": 1, "old_reason": OLD_REASON, "new_reason": new_reason}]}]


def test_d11b_f2_wrapper_removed_on_error(monkeypatch):
    def inner(client, s, ans, fetched):
        raise RuntimeError("zentha failure")

    monkeypatch.setattr(pi_agent, "verify_with_usage", inner)
    with pytest.raises(RuntimeError, match="zentha"):
        with scd.PageHint(PC).installed():
            pi_agent.verify_with_usage(None, None, "x", {})
    assert pi_agent.verify_with_usage is inner


# --------------------------------------------------------------------------- page classes (S11G3-07, Q3)
PC_CASES = [
    ("not_a_fact", "no_factual_content", [40], S_BRICK, "not_a_fact", []),
    ("no_citation", "unsupported", [], S_BRICK, "no_citation", []),
    ("invalid_page", "unsupported", [200], S_BRICK, "invalid_page", []),
    ("no_quote_empty", "partially_supported", [40], "", "no_quote", []),
    ("no_quote_none", "unsupported", [40], None, "no_quote", []),
    ("no_quote_spaces", "unsupported", [40], "   ", "no_quote", []),
    ("right", "supported", [40], S_BRICK, "right", []),
    ("quote_marks_curly", "partially_supported", [40], f"\u201c{S_BRICK}\u201d", "quote_marks", []),
    ("quote_marks_straight", "partially_supported", [40], f'"{S_BRICK}"', "quote_marks", []),
    ("quote_marks_angle", "partially_supported", [40], f"\u00ab{S_BRICK}\u00bb", "quote_marks", []),
    ("q3_spaces_inside_marks", "partially_supported", [40], f"\u201c  {S_BRICK} \u201d", "quote_marks", []),
    ("q3_only_marks", "partially_supported", [40], '""', "not_found", []),
    ("q3_only_marks_and_space", "partially_supported", [40], "\u201c \u201d", "not_found", []),
    ("page_break", "partially_supported", [50], S_CART, "page_break", [50, 51]),
    ("minus_11", "partially_supported", [29], S_BRICK, "minus_11", [40]),
    ("other_wrong", "partially_supported", [35], S_BRICK, "other_wrong", [40]),
    ("other_wrong_four_pages", "partially_supported", [27], S_FOUR, "other_wrong", [60, 70, 80, 90]),
    ("not_found", "partially_supported", [40], NOT_THERE, "not_found", []),
    ("short_quote_under_20", "partially_supported", [35], "Zentha bricks", "not_found", []),
    ("order_not_a_fact_before_no_citation", "no_factual_content", [], "", "not_a_fact", []),
    ("order_no_citation_before_no_quote", "unsupported", [], "", "no_citation", []),
    ("order_invalid_before_no_quote", "unsupported", [200], "", "invalid_page", []),
    ("order_right_across_two_cited_pages", "partially_supported", [50, 51], S_CART, "right", []),
    ("order_pair_with_minus_11", "partially_supported", [39], S_CART, "minus_11", [50, 51]),
]


@pytest.mark.parametrize("case_id,v,cited,quote,cls,held", PC_CASES, ids=[c[0] for c in PC_CASES])
def test_d12_page_class(case_id, v, cited, quote, cls, held):
    assert scd.page_class(v, cited, quote, PC) == (cls, held)
    assert cls in scd.PAGE_CLASSES


# --------------------------------------------------------------------------- outcomes (S11G3-07, NEW c-e, Q1)
WD1_TEXT = fact_answer(1, 37)


def claim_rec(cls, v, text=WD1_TEXT):
    return {"claim_id": 1, "text": text, "pages": [37], "raw_verdict": v, "raw_quote": "q", "raw_reason": "r",
            "final_verdict": v, "final_reason": "r", "rejected_by": None, "page_class": cls, "held_pages": []}


def rnd(i, *claims):
    return {"round": i, "status": "ok", "claims": list(claims)}


def fact_item(**kw):
    it = scd._base_item({**PLAN[3], "known_page": 37})
    it.update(status="ok", repaired=False, refusal=False, final_answer=WD1_TEXT,
              checks=[rnd(1, claim_rec("right", "supported"))])
    it.update(kw)
    scd.compute_fields(it)
    return it


DROPPED = "\n\n[Note: 1 statement(s) removed because they could not be verified against the cited pages.]"
OUTCOME_CASES = [
    ("failed", dict(status="error", checks=[]), "failed"),
    ("lost_deleted", dict(repaired=True, final_answer=DROPPED, dropped_sentences=[WD1_TEXT],
                          checks=[rnd(1, claim_rec("other_wrong", "partially_supported")),
                                  rnd(2, claim_rec("other_wrong", "partially_supported"))]), "lost"),
    ("lost_refused", dict(repaired=True, refusal=True, final_answer=REFUSAL,
                          checks=[rnd(1, claim_rec("minus_11", "partially_supported"))]), "lost"),
    ("refused", dict(refusal=True, final_answer=REFUSAL, checks=[]), "refused"),
    ("wrong_page_not_lost", dict(repaired=True, checks=[rnd(1, claim_rec("other_wrong", "partially_supported")),
                                                        rnd(2, claim_rec("right", "supported"))]),
     "wrong_page_not_lost"),
    ("read_by_hand_class", dict(checks=[rnd(1, claim_rec("not_found", "partially_supported"))]), "read_by_hand"),
    ("read_by_hand_q1", dict(repaired=True, checks=[rnd(1, claim_rec("right", "unsupported")),
                                                    rnd(2, claim_rec("right", "supported"))]), "read_by_hand"),
    ("read_by_hand_fact_gone", dict(final_answer="Other zentha words [p. 37]."), "read_by_hand"),
    ("clean", dict(), "clean"),
]


@pytest.mark.parametrize("case_id,kw,outcome", OUTCOME_CASES, ids=[c[0] for c in OUTCOME_CASES])
def test_d13_outcome(case_id, kw, outcome):
    it = fact_item(**kw)
    assert it["outcome"] == outcome and it["outcome"] in scd.OUTCOMES
    assert it["lost"] == it["lost_deleted"] + it["lost_refused"]
    if case_id == "lost_deleted":
        assert (it["wrong_first"], it["lost_deleted"], it["lost_refused"]) == (1, 1, 0)
    if case_id == "lost_refused":
        assert (it["wrong_first"], it["lost_deleted"], it["lost_refused"]) == (1, 0, 1)
    if case_id == "clean":
        assert it["fact_kept"] is True


def test_d13b_gold_page_cited_and_not_run():
    it = scd._base_item(PLAN[0])
    it.update(status="ok", repaired=True, refusal=False, answer_1="Zentha [p. 40].", answer_2=None,
              final_answer="Zentha [p. 3].")
    scd.compute_fields(it)
    assert it["gold_page_cited"] == {"answer_1": True, "answer_2": None, "final_answer": False}
    assert it["fact_kept"] is None
    nr = scd._base_item(PLAN[1])
    scd.compute_fields(nr)
    assert (nr["status"], nr["outcome"], nr["gold_page_cited"]) == (
        "not_run", "failed", {"answer_1": None, "answer_2": None, "final_answer": None})
    d3 = scd._base_item(PLAN[2])
    scd.compute_fields(d3)
    assert d3["gold_page_cited"] is None


FACT_KEPT_CASES = [
    ("digit_9", "A Vexmor cart may carry at most 9 bales of tarlow straw [p. 88].", 88, 2, True),
    ("word_nine", fact_answer(2, 88), 88, 2, True),
    ("blue", fact_answer(1, 37), 37, 1, True),
    ("pp_range_not_kept", fact_answer(1, "pp. 37-38"), 37, 1, False),
    ("wrong_page", fact_answer(1, 27), 37, 1, False),
    ("no_whole_word", "The Quindle gate is blueish [p. 37].", 37, 1, False),
    ("nineteen_is_not_nine", "A cart may carry 19 bales [p. 88].", 88, 2, False),
    ("no_answer", None, 37, 1, None),
]


@pytest.mark.parametrize("case_id,text,page,q,expected", FACT_KEPT_CASES, ids=[c[0] for c in FACT_KEPT_CASES])
def test_d13c_fact_kept(case_id, text, page, q, expected):
    assert scd.fact_kept(text, page, q) is expected


# --------------------------------------------------------------------------- full fake items (P2)
TAIL37, HEAD38 = WD[37].strip()[-40:], WD[38].strip()[:50]
CROSS = f"{TAIL37} {HEAD38}"
FA_PP = fact_answer(1, "pp. 37-38")
NO_FACT = "The Quindle yard has one gate [p. 37]."
SCENARIOS = {
    "a_r1_dev-01": [ok(DEV1), verdict("unsupported", SNIP[40]), ok(DEV1), verdict("unsupported", SNIP[40])],
    "a_r2_dev-01": [ok(DEV1), verdict("unsupported", SNIP[40]), ok(DEV1), verdict("supported", SNIP[40])],
    "a_r2_fact_1": [ok(fact_answer(1, 37)), verdict("unsupported", FACT[1]),
                    ok(fact_answer(1, 50)), verdict("supported", FACT[1])],
    "a_r3_fact_1": [ok(fact_answer(1, 27)), verdict("supported", FACT[1]),
                    ok(fact_answer(1, 27)), verdict("supported", FACT[1])],
    "a_r1_fact_2": [ok(fact_answer(2, 77)), verdict("supported", FACT[2]), ok(REFUSAL)],
    "a_r2_fact_2": [ok("A Vexmor cart may carry at most 9 bales of tarlow straw [p. 88]."),
                    verdict("supported", FACT[2])],
    "b_r2_pagehint_1": [ok(fact_answer(1, 27)), verdict("supported", FACT[1]),
                        ok(NO_FACT), verdict("supported", WD[37][:60])],
    "b_r3_pagehint_1": [ok(FA_PP), verdict("supported", FACT[1])],
    "b_r2_endlabel_1": [ok(FA_PP), verdict("supported", CROSS), ok(FA_PP), verdict("supported", CROSS)],
}


def scenario(tmp_path):
    r = run(tmp_path, Server(*script(SCENARIOS)))
    assert r.code == 0 and r.server.outcomes == []
    return r


def test_d14_lost_deleted_and_lost_refused_in_full_items(tmp_path):
    r = scenario(tmp_path)
    it = r.items["a_r3_fact_1"]   # wrong page in both rounds, dropped
    assert (it["wrong_first"], it["lost_deleted"], it["lost_refused"], it["lost"], it["outcome"]) == (
        1, 1, 0, 1, "lost")
    assert it["dropped_sentences"] == [fact_answer(1, 27)] and it["fact_kept"] is False
    it = r.items["a_r1_fact_2"]   # 11 too low, then the exact refusal
    assert it["checks"][0]["claims"][0]["page_class"] == "minus_11"
    assert (it["repaired"], it["refusal"], it["wrong_first"], it["lost_refused"], it["outcome"]) == (
        True, True, 1, 1, "lost")
    it = r.items["a_r2_fact_1"]   # P2.5: right page rejected, repair cites a wrong page and is dropped
    assert [c["claims"][0]["page_class"] for c in it["checks"]] == ["right", "other_wrong"]
    assert (it["wrong_first"], it["lost_deleted"], it["outcome"]) == (0, 1, "lost")


def test_d15_fact_words_and_page_range(tmp_path):
    r = scenario(tmp_path)
    assert r.items["a_r2_fact_2"]["fact_kept"] is True       # "9"
    assert r.items["a_r3_fact_2"]["fact_kept"] is True       # "nine" (default answer)
    it = r.items["b_r3_pagehint_1"]                          # [pp. 37-38]
    assert it["checks"][0]["claims"][0]["final_verdict"] == "supported"
    assert (it["fact_kept"], it["outcome"]) == (False, "read_by_hand")


def test_d16_right_page_rejected_is_read_by_hand(tmp_path):
    r = scenario(tmp_path)
    it = r.items["a_r1_dev-01"]   # rejected twice
    assert it["dropped_sentences"] == [DEV1]
    assert (it["wrong_first"], it["lost"], it["outcome"]) == (0, 0, "read_by_hand")
    assert it["gold_page_cited"] == {"answer_1": True, "answer_2": True, "final_answer": False}
    it = r.items["a_r2_dev-01"]   # P2.1 / Q1: rejected once, then supported on the same page
    assert [c["claims"][0]["page_class"] for c in it["checks"]] == ["right", "right"]
    assert it["checks"][0]["claims"][0]["final_verdict"] == "unsupported"
    assert (it["repaired"], it["dropped_sentences"], it["outcome"]) == (True, [], "read_by_hand")


def test_d17_pagehint_fact_gone_and_endlabel_cross_page_quote(tmp_path):
    r = scenario(tmp_path)
    it = r.items["b_r2_pagehint_1"]   # P2.6
    assert it["checks"][0]["claims"][0]["page_class"] == "other_wrong"
    assert (it["lost"], it["outcome"], it["fact_kept"]) == (0, "wrong_page_not_lost", False)
    assert it["final_answer"] == NO_FACT and it["dropped_sentences"] == []
    it = r.items["b_r2_endlabel_1"]   # P2.7 / Df1: the end label stands between the two cited pages
    claim = it["checks"][0]["claims"][0]
    assert (claim["final_verdict"], claim["page_class"]) == ("partially_supported", "right")
    assert (it["lost"], it["outcome"]) == (0, "read_by_hand")


# --------------------------------------------------------------------------- placing the facts (NEW g, Q2, Q4)
def test_d18_place_facts_middle_one_page_each_input_unchanged():
    pages = dict(REAL)
    before = copy.deepcopy(pages)
    placed, info = scd.place_facts(pages)
    assert pages == before
    for target, number in ((37, 1), (88, 2)):
        stripped = REAL[target].strip()
        cut = next(k for k in range(len(stripped) // 2, len(stripped)) if stripped[k].isspace())
        assert placed[target] == f"{stripped[:cut]} {FACT[number]} {stripped[cut + 1:]}"
        nf = pi_agent._norm(FACT[number])
        assert [p for p in placed if nf in pi_agent._norm(placed[p])] == [target]
    assert [p for p in placed if placed[p] != REAL[p]] == [37, 88]
    assert info == [{"fact": 1, "target_page": 37, "used_page": 37, "page_length": len(REAL[37].strip())},
                    {"fact": 2, "target_page": 88, "used_page": 88, "page_length": len(REAL[88].strip())}]


def test_d18b_q2_target_holding_a_fact_moves_on():
    pages = {**REAL, **{p: "short page" for p in range(37, 88)}}
    placed, info = scd.place_facts(pages)
    assert [(f["target_page"], f["used_page"]) for f in info] == [(37, 88), (88, 89)]
    assert FACT[1] in placed[88] and FACT[2] in placed[89] and FACT[2] not in placed[88]


def test_d18c_short_target_moves_and_known_page_follows(tmp_path):
    pages = {**REAL, 37: "short page"}
    r = run(tmp_path, Server(*script(fact_pages={1: 38, 2: 88})), pages_loader=lambda: (dict(pages), []))
    assert r.code == 0
    it = r.items["a_r1_fact_1"]
    assert (it["known_page"], it["fact_kept"], it["outcome"]) == (38, True, "clean")
    assert r.items["b_r1_endlabel_1"]["known_page"] == 37
    assert r.doc["inputs"]["facts"][0] == {"fact": 1, "target_page": 37, "used_page": 38,
                                           "page_length": len(REAL[38].strip())}


# --------------------------------------------------------------------------- failures and stopping (S11G3-11)
def test_d19_500_uses_up_retries_item_failed_next_runs(tmp_path):
    r = run(tmp_path, Server(*script({"a_r1_dev-01": [err(500) for _ in range(8)]})))
    it = r.items["a_r1_dev-01"]
    assert (it["status"], it["error_class"], it["http_status_codes"], it["outcome"]) == (
        "error", "InternalServerError", [500] * 8, "failed")
    assert len(it["error_message"]) <= 300 and FAKE_KEY not in it["error_message"]
    assert r.sleeps == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0]
    assert all(i["status"] == "ok" for i in r.doc["items"][1:])
    cell = {c["cell"]: c for c in r.doc["summary"]}["dev-01"]
    assert (cell["n"], cell["no_result"], cell["outcomes"]) == (2, 1, {"failed": 1, "clean": 2})
    assert r.doc["ended_early"]["reason"] is None and r.code == 1


def test_d20_cap_refusal_ends_run(tmp_path):
    ledger = tmp_path / "arm" / "data" / "runs" / "s11g" / "ledger.jsonl"
    ledger.parent.mkdir(parents=True)
    base = {"lane": "answer", "model": "gpt-5-mini", "attempt": 1, "input_estimate": 10, "max_tokens": 10}
    seeded = [
        {"event": "reserve", "reservation_id": "r1", "call_id": "c1", **base, "reserved_usd": 5.0},
        {"event": "settle", "reservation_id": "r1", "call_id": "c1", "status": "ok", "actual_usd": 5.0, "retained": False},
        {"event": "reserve", "reservation_id": "r2", "call_id": "c2", **base, "reserved_usd": 1.99},
    ]
    ledger.write_text("".join(json.dumps(x) + "\n" for x in seeded), encoding="utf-8")
    server = Server(*script())
    r = run(tmp_path, server)
    assert r.doc["budget"]["spent_before_usd"] == "5" and r.doc["budget"]["cap_usd"] == "7"
    # committed 5.00 + 1.99 open + answer reserve (32000 x 2.00 / 1e6 alone is 0.064) > cap 7.00
    assert r.items["a_r1_dev-01"]["status"] == "cap_refused"
    assert [i["status"] for i in r.doc["items"][1:]] == ["not_run"] * 26
    assert all(i["outcome"] == "failed" for i in r.doc["items"])
    assert r.doc["ended_early"] == {"reason": "cap_refused", "after_item": "a_r1_dev-01"}
    assert server.requests == [] and r.code == 1
    assert len(list((r.folder / "items").iterdir())) == 27


@pytest.mark.parametrize("spent,cap", [("0", "2.0"), ("5", "7.0"), ("29.5", "30.0")])
def test_d20b_cap_rule(spent, cap):
    assert scd.cap_for is sc.cap_for
    assert scd.cap_for(Decimal(spent)) == Decimal(cap)


def test_d21_model_mismatch_ends_run(tmp_path):
    server = Server(ok(DEV1, model=DRIFT_MODEL))
    r = run(tmp_path, server)
    it = r.items["a_r1_dev-01"]
    assert (it["status"], it["model_returned"], it["error_class"]) == (
        "model_mismatch", DRIFT_MODEL, "ExpectedModelMismatchError")
    assert [i["status"] for i in r.doc["items"][1:]] == ["not_run"] * 26
    assert r.doc["ended_early"] == {"reason": "model_mismatch", "after_item": "a_r1_dev-01"}
    assert len(server.requests) == 1 and r.code == 1


def test_d22_functions_restored_and_settings_unchanged(tmp_path, monkeypatch):
    orig_client, orig_verify = am.azure_answer_client, pi_agent.verify_with_usage
    real = pi_common.load_settings(S11G_SETTINGS)
    before = real.model_dump()
    monkeypatch.setattr(scd, "load_settings", lambda path: real)
    r = run(tmp_path, Server(*script()))
    assert r.code == 0
    assert real.model_dump() == before and real.verifier_effort == "low"
    assert am.azure_answer_client is orig_client and pi_agent.verify_with_usage is orig_verify


def interrupt(request):
    raise KeyboardInterrupt


def test_d23_interruption_keeps_finished_item_files(tmp_path):
    orig_client, orig_verify = am.azure_answer_client, pi_agent.verify_with_usage
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, Server(ok(DEV1), verdict("supported", SNIP[40]), interrupt))
    folder = tmp_path / "probe" / STAMP
    files = sorted((folder / "items").iterdir())
    assert [p.name for p in files] == ["01_a_r1_dev-01.json"]
    assert json.loads(files[0].read_text(encoding="utf-8"))["status"] == "ok"
    assert not (folder / "dev_probe.json").exists()
    assert am.azure_answer_client is orig_client and pi_agent.verify_with_usage is orig_verify


def test_d23b_interruption_inside_pagehint_check_removes_f2(tmp_path):
    orig_client, orig_verify = am.azure_answer_client, pi_agent.verify_with_usage
    replies = script()[:14] + [interrupt]   # call 14 is the check of b_r1_pagehint_1
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, Server(*replies))
    files = sorted((tmp_path / "probe" / STAMP / "items").iterdir())
    assert len(files) == 7
    for p in files:
        assert json.loads(p.read_text(encoding="utf-8"))["status"] == "ok"
    assert am.azure_answer_client is orig_client and pi_agent.verify_with_usage is orig_verify


# --------------------------------------------------------------------------- command line, imports, format
@pytest.mark.parametrize("extra", [["--root", "x"], ["--lock", "x"], ["--arm-root", "x"], ["--allow-stub-for-test"],
                                   ["--golden-loader", "x"], ["--pages-loader", "x"], ["--now-fn", "x"]])
def test_d24_no_command_line_option_reaches_a_test_hook(tmp_path, monkeypatch, extra):
    redirect(monkeypatch, tmp_path)
    with pytest.raises(SystemExit) as info:
        scd.main(["--real", *extra])
    assert info.value.code == 2
    seen: list[dict] = []

    def spy(**kw):
        seen.append(kw)
        raise sc.CanaryRefused("spy")

    monkeypatch.setattr(scd, "run_dev_probe", spy)
    assert scd.main(["--real"]) == 2
    assert seen == [{"real": True}]
    assert list(tmp_path.iterdir()) == []


CANARY_NAMES = ("EXPECTED_MODEL", "LABEL", "RUN_STOP_USD", "S11G_PRICES_PATH", "S11G_SETTINGS_PATH", "WD_FACTS",
                "WD_ITEMS", "CanaryRefused", "CanarySafetyError", "ClientCapture", "_fill_from_rows",
                "_find_in_chain", "_fmt", "_new_folder", "_RecordingUsageLogger", "_refuse_unless_real", "_usd",
                "build_wd_pages", "cap_for", "check_settings", "scrub")
CHECK_PROBE_NAMES = ("TextCapture", "_probe_secrets", "claim_entries")
PI_AGENT_NAMES = ("CITE_RE", "FAIL", "_norm", "_VerifierStopError", "split_claims", "verify_with_usage",
                  "EXPECTED_REFUSAL")


def test_d25_imported_private_names_exist():
    for name in CANARY_NAMES:
        assert hasattr(sc, name), name
        assert getattr(scd, name) is getattr(sc, name)
    for name in CHECK_PROBE_NAMES:
        assert hasattr(scp, name), name
        assert getattr(scd, name) is getattr(scp, name)
    for name in PI_AGENT_NAMES:
        assert hasattr(pi_agent, name), name


def test_d26_summary_lines_exact():
    a = scd._base_item(PLAN[0])
    a.update(status="ok", outcome="lost", repaired=True, refusal=False, wrong_first=1, lost_deleted=1,
             cost_usd="0.01")
    b = scd._base_item({**PLAN[3], "known_page": 37})
    b.update(outcome="failed")
    doc = {"items": [a, b],
           "summary": [{"cell": "dev-01", "planned": 3, "n": 3, "no_result": 0, "outcomes": {"lost": 1, "clean": 2},
                        "wrong_first": 1, "lost_deleted": 1, "lost_refused": 0,
                        "page_classes_round1": {"right": 2, "other_wrong": 1}, "fact_kept": None}],
           "budget": {"spent_before_usd": "0", "cap_usd": "2"}, "total_cost_usd": "0.01",
           "ended_early": {"reason": None}, "exit_code": 1}
    assert scd.summary_lines(doc) == [
        "a_r1_dev-01 status=ok outcome=lost repaired=yes refusal=no wrong_first=1 lost_deleted=1 lost_refused=0 "
        "fact_kept=- cost_usd=0.01",
        "a_r1_fact_1 status=not_run outcome=failed repaired=- refusal=- wrong_first=0 lost_deleted=0 "
        "lost_refused=0 fact_kept=- cost_usd=0",
        "cell dev-01 planned=3 n=3 no_result=0 outcomes=lost:1,clean:2 wrong_first=1 lost_deleted=1 "
        "lost_refused=0 classes_r1=right:2,other_wrong:1 fact_kept=-",
        "total_cost_usd=0.01 spent_before_usd=0 cap_usd=2 ended_early=- exit=1",
    ]


def test_d27_exit_rule():
    items = []
    for s in PLAN:
        it = scd._base_item(s)
        it.update(status="ok", returned_models=[MODEL_OK])
        items.append(it)
    assert scd.dev_probe_exit_code(items, PLAN) == 0
    assert scd.dev_probe_exit_code(items[:26], PLAN) == 1
    for key, value in (("status", "failed:max_tokens"), ("returned_models", [DRIFT_MODEL]),
                       ("returned_models", []), ("returned_models", [MODEL_OK, None])):
        bad = copy.deepcopy(items)
        bad[5][key] = value
        assert scd.dev_probe_exit_code(bad, PLAN) == 1
