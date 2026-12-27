"""S11G4 Part C: offline tests of the saved checker results ("checks", S11G4-07 / NEW b) in verify_and_repair,
answer_question, the PI/HY/WD answer records, the driver's infra_twice record and the --json print (D2), and that a
marker word that exists only in "checks" never reaches a grading sheet, a judge input, a metric or a cost row.

Fakes only: a scripted Anthropic-shaped SDK client (NS responses), PI input/output patched on pi_agent, invented rules
text (the frozen rules file is never read), an invented golden dict (the frozen golden file is never read), invented
words only, files only in tmp_path, network blocked. Only T17a/T17b need ragas (importorskip inside the test).
"""
from __future__ import annotations

import copy
import hashlib
import inspect
import json
from types import SimpleNamespace as NS

import pytest

from eval.s11 import answer
from eval.s11 import cost
from eval.s11 import driver as s11_driver
from eval.s11 import metrics
from eval.s11.ledger import CostLedger, UsageLogger, load_prices
from tests._netguard import block_network

import pi_agent
import pi_common

RULES = "Rules zentha: cite pages as [p. N]."
P2 = "Brindle lanterns are trimmed daily."
S1 = "Brindle lanterns are trimmed daily [p. 2]."
S2 = "Quorvel carts are blue [p. 2]."
REFUSAL = pi_agent.EXPECTED_REFUSAL
NOT_ON_PAGE = "zentha words not here"
RULE_NOTE = "evidence quote not found verbatim on cited pages"
MARKER = "Vorplenix"
SONNET = "claude-sonnet-5-5-20261101"
HAIKU = "claude-haiku-5-5-20261101"
CLAIM_KEYS = ("claim_id", "text", "pages", "verdict", "evidence", "reason")
PRICES_YAML = """\
per_tokens: 1000000
cap_usd: 60.0
models:
  claude-sonnet-5-5: {provider: anthropic, bill_against_cap: true, input_per_1m: 2.00, output_per_1m: 10.00, cache_read_per_1m: 0.10, cache_write_5m_per_1m: 2.50}
  claude-haiku-5-5:
    provider: anthropic
    bill_against_cap: true
    prompt_tiers:
      - {max_prompt_tokens: 100000, input_per_1m: 0.10, output_per_1m: 0.50, cache_read_per_1m: 0.01, cache_write_5m_per_1m: 0.125}
      - {max_prompt_tokens: null, input_per_1m: 0.50, output_per_1m: 2.50, cache_read_per_1m: 0.05, cache_write_5m_per_1m: 0.625}
"""


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    block_network(monkeypatch, "s11g4 saved checks tests forbid network")
    # invented rules text: the frozen rules file is never read here
    monkeypatch.setattr(answer, "load_answer_rules", lambda *a, **k: RULES)
    monkeypatch.setattr(pi_agent, "load_answer_rules", lambda *a, **k: RULES)


# --------------------------------------------------------------------------- fakes
def _usage():
    return NS(input_tokens=20, output_tokens=10, cache_read_input_tokens=0, cache_creation_input_tokens=0,
              output_tokens_details=None)


def text(t, stop="end_turn", model=SONNET):
    return NS(content=[NS(type="text", text=t)] if t else [], stop_reason=stop, model=model, usage=_usage())


def tool(name, args, tid="t1", model=SONNET):
    return NS(content=[NS(type="tool_use", name=name, input=args, id=tid)], stop_reason="tool_use", model=model,
              usage=_usage())


def verdicts(*entries, stop="tool_use", model=HAIKU):
    return NS(content=[NS(type="tool_use", input={"verdicts": list(entries)})], stop_reason=stop, model=model,
              usage=_usage())


def entry(verdict, evidence, claim_id=1, reason="invented", **extra):
    return {"claim_id": claim_id, "verdict": verdict, "evidence": evidence, "reason": reason, **extra}


class Scripted:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.messages = NS(create=self.create)

    def create(self, **kw):
        self.requests.append(kw)
        return self.responses.pop(0)


def logs(tmp_path):
    return CostLedger(tmp_path / "ledger.jsonl"), UsageLogger(tmp_path / "usage.jsonl")


def run_hy(tmp_path, *responses, qid="q1", out_dir=None):
    ledger, usage = logs(tmp_path)
    sdk = Scripted(*responses)
    rec = answer.run_hy_answer(qid, "Invented question?", {2: P2}, s=pi_common.Settings(), ledger=ledger,
                               usage_log=usage, sdk_client=sdk, out_dir=out_dir)
    assert sdk.responses == []
    return rec


def run_wd(tmp_path, *responses, qid="q1"):
    ledger, usage = logs(tmp_path)
    sdk = Scripted(*responses)
    rec = answer.run_wd_answer(qid, "Invented question?", {1: "", 2: P2}, s=pi_common.Settings(), ledger=ledger,
                               usage_log=usage, sdk_client=sdk)
    assert sdk.responses == []
    return rec


def patch_pi(monkeypatch, sdk):
    rec = NS(title="Zentha Guide", version="v1", page_count=3, doc_description="Invented guide", doc_id="zentha@v1",
             pdf_path="zentha.pdf", tree_path="tree.json")
    monkeypatch.setattr(pi_agent, "resolve_edition", lambda *a: rec)
    monkeypatch.setattr(pi_agent, "load_manifest", lambda s: None)
    monkeypatch.setattr(pi_agent, "load_tree", lambda p: {
        "structure": [{"node_id": "0001", "title": "Scope", "start_index": 1, "end_index": 3}]})
    monkeypatch.setattr(pi_agent, "fetch_pages", lambda path, req: {p: {2: P2}[p] for p in req if p == 2})
    monkeypatch.setattr(pi_agent.anthropic, "Anthropic", lambda **kw: sdk)


def run_pi(tmp_path, monkeypatch, *responses):
    sdk = Scripted(*responses)
    patch_pi(monkeypatch, sdk)
    ledger, usage = logs(tmp_path)
    raw_holder = {}
    orig = answer.answer_question

    def spy(*a, **k):
        raw_holder["raw"] = orig(*a, **k)
        return raw_holder["raw"]

    monkeypatch.setattr(answer, "answer_question", spy)
    rec = answer.run_pi_answer("q1", "Invented question?", family="zentha", s=pi_common.Settings(), ledger=ledger,
                               usage_log=usage)
    assert sdk.responses == []
    return rec, raw_holder["raw"]


def claim(cid, sentence, verdict, evidence, reason, pages=(2,)):
    return {"claim_id": cid, "text": sentence, "pages": list(pages), "verdict": verdict, "evidence": evidence,
            "reason": reason}


ROUND1_OK = {"round": 1, "status": "ok", "claims": [claim(1, S1, "supported", P2, "invented")]}
ROUND1_RULE = {"round": 1, "status": "ok",
               "claims": [claim(1, S1, "partially_supported", NOT_ON_PAGE, f"invented | {RULE_NOTE}")]}
ROUND1_UNSUP = {"round": 1, "status": "ok", "claims": [claim(1, S1, "unsupported", "", "invented")]}
ROUND2_TWO = {"round": 2, "status": "ok", "claims": [claim(1, S1, "supported", P2, "invented"),
                                                     claim(2, S2, "unsupported", "", "invented")]}
TWO_ROUNDS = (text(S1), verdicts(entry("supported", NOT_ON_PAGE)), text(f"{S1} {S2}"),
              verdicts(entry("supported", P2), entry("unsupported", "", claim_id=2)))


def assert_record_shape(rec):
    assert tuple(rec.keys()) == answer.RESULT_KEYS
    assert len(answer.RESULT_KEYS) == 17 and answer.RESULT_KEYS[-1] == "checks"


# --------------------------------------------------------------------------- T12 HY and WD
def test_t12a_hy_one_round(tmp_path):
    rec = run_hy(tmp_path, text(S1), verdicts(entry("supported", P2)))
    assert_record_shape(rec)
    assert rec["checks"] == [ROUND1_OK]
    assert all(type(p) is int for p in rec["checks"][0]["claims"][0]["pages"])


def test_t12b_hy_two_rounds_first_round_rejection_visible(tmp_path):
    rec = run_hy(tmp_path, *TWO_ROUNDS)
    assert_record_shape(rec)
    assert rec["checks"] == [ROUND1_RULE, ROUND2_TWO]
    assert rec["repaired"] is True and rec["dropped_sentences"] == [S2]


def test_t12c_wd_one_round(tmp_path):
    rec = run_wd(tmp_path, text(S1), verdicts(entry("supported", P2)))
    assert_record_shape(rec)
    assert rec["system"] == "WD" and rec["checks"] == [ROUND1_OK]


def test_t12d_wd_two_rounds(tmp_path):
    rec = run_wd(tmp_path, *TWO_ROUNDS)
    assert_record_shape(rec)
    assert rec["checks"] == [ROUND1_RULE, ROUND2_TWO]


# --------------------------------------------------------------------------- T13 PI
def test_t13a_pi_success_two_rounds(tmp_path, monkeypatch):
    rec, raw = run_pi(tmp_path, monkeypatch, tool("fetch_pages", {"pages": "2"}), *TWO_ROUNDS)
    assert_record_shape(rec)
    assert rec["system"] == "PI" and rec["status"] == "ok"
    assert raw["checks"] == rec["checks"] == [ROUND1_RULE, ROUND2_TWO]


def test_t13b_pi_navigation_failure_has_no_checks(tmp_path, monkeypatch):
    rec, raw = run_pi(tmp_path, monkeypatch, text("Refused", stop="refusal"))
    assert_record_shape(rec)
    assert rec["status"] == "model_refusal" and raw["checks"] == [] and rec["checks"] == []


def test_t13c_pi_verifier_stop_in_round_1(tmp_path, monkeypatch):
    rec, raw = run_pi(tmp_path, monkeypatch, tool("fetch_pages", {"pages": "2"}), text(S1),
                      verdicts(entry("supported", P2), stop="max_tokens"))
    assert_record_shape(rec)
    assert rec["status"] == "failed:verifier_max_tokens"
    assert rec["checks"] == raw["checks"] == [{"round": 1, "status": "failed:verifier_max_tokens", "claims": []}]


def test_t13d_pi_verifier_stop_in_round_2_keeps_round_1(tmp_path, monkeypatch):
    rec, raw = run_pi(tmp_path, monkeypatch, tool("fetch_pages", {"pages": "2"}), text(S1),
                      verdicts(entry("unsupported", "")), text(S1), verdicts(stop="refusal"))
    assert_record_shape(rec)
    assert rec["status"] == "model_refusal" and rec["repaired"] is True
    assert rec["checks"] == raw["checks"] == [ROUND1_UNSUP, {"round": 2, "status": "model_refusal", "claims": []}]


# --------------------------------------------------------------------------- T14 refusals and failed answers
def test_t14a_refusal_first_has_no_checks(tmp_path):
    rec = run_hy(tmp_path, text(REFUSAL))
    assert rec["refusal"] is True and rec["checks"] == []


def test_t14b_failed_first_answer_has_no_checks(tmp_path):
    rec = run_hy(tmp_path, text("Cut off", stop="max_tokens"))
    assert_record_shape(rec)
    assert rec["status"] == "failed:max_tokens" and rec["checks"] == []


def test_t14c_refusal_after_repair_keeps_one_round(tmp_path):
    rec = run_hy(tmp_path, text(S1), verdicts(entry("unsupported", "")), text(REFUSAL))
    assert (rec["repaired"], rec["refusal"]) == (True, True)
    assert rec["checks"] == [ROUND1_UNSUP]


def test_t14d_failed_repair_keeps_one_round(tmp_path):
    rec = run_hy(tmp_path, text(S1), verdicts(entry("unsupported", "")), text("Cut off", stop="max_tokens"))
    assert rec["status"] == "failed:max_tokens" and rec["checks"] == [ROUND1_UNSUP]


# --------------------------------------------------------------------------- T15 driver
def test_t15_driver_infra_twice_record_has_result_keys_and_empty_checks():
    rec = s11_driver._make_infra_twice_record(system="PI", question_id="q1", effort="medium")
    assert tuple(rec.keys()) == answer.RESULT_KEYS
    assert rec["checks"] == []


# --------------------------------------------------------------------------- T16 named fields, copies, JSON
def test_t16a_extra_checker_field_is_not_saved(tmp_path):
    rec = run_hy(tmp_path, text(S1), verdicts(entry("supported", P2, zentha_extra="Plovix")))
    (rnd,) = rec["checks"]
    assert tuple(rnd["claims"][0].keys()) == CLAIM_KEYS
    assert "Plovix" not in json.dumps(rec)


def test_t16b_changing_the_returned_verdicts_does_not_change_checks():
    sdk = Scripted(verdicts(entry("supported", P2)))
    vr = pi_agent.verify_and_repair(sdk, pi_common.Settings(), S1, lambda: {2: P2},
                                    lambda fb: (_ for _ in ()).throw(AssertionError("no repair")))
    before = copy.deepcopy(vr["checks"])
    v = vr["verdicts"][0]
    v["verdict"] = "mutated"
    v["reason"] += " mutated"
    v["pages"].append(99)
    v["text"] = "mutated"
    assert vr["checks"] == before == [ROUND1_OK]


def test_t16c_record_is_written_and_read_back_as_json(tmp_path):
    out_dir = tmp_path / "hy"
    rec = run_hy(tmp_path, *TWO_ROUNDS, out_dir=out_dir)
    saved = json.loads((out_dir / "q1.json").read_text(encoding="utf-8"))
    assert saved == rec and json.loads(json.dumps(rec)) == rec
    assert list(saved.keys()) == list(answer.RESULT_KEYS)


def test_t16d_a_supported_without_evidence_and_reason():
    sdk = Scripted(verdicts({"claim_id": 1, "verdict": "supported"}))
    vr = pi_agent.verify_and_repair(sdk, pi_common.Settings(), S1, lambda: {2: P2},
                                    lambda fb: (REFUSAL, None, "end_turn"))
    (rnd,) = vr["checks"]
    (c,) = rnd["claims"]
    assert {k: c[k] for k in ("verdict", "evidence", "reason")} == {
        "verdict": "partially_supported", "evidence": "", "reason": "missing verbatim evidence quote"}
    assert (c["claim_id"], c["text"], c["pages"]) == (1, S1, [2])


def test_t16d_b_unsupported_without_evidence_and_reason():
    # Through verify_with_usage and _check_round only: the repair message (pi_agent.py:680) reads v['reason']
    # directly, so this reply cannot go through verify_and_repair (older issue, reported, not fixed here).
    sdk = Scripted(verdicts({"claim_id": 1, "verdict": "unsupported"}))
    out, _, _ = pi_agent.verify_with_usage(sdk, pi_common.Settings(), S1, {2: P2})
    rnd = pi_agent._check_round(1, "ok", out)
    (c,) = rnd["claims"]
    assert (rnd["round"], rnd["status"]) == (1, "ok")
    assert {k: c[k] for k in ("verdict", "evidence", "reason")} == {
        "verdict": "unsupported", "evidence": "", "reason": ""}
    assert (c["claim_id"], c["text"], c["pages"]) == (1, S1, [2])


def test_t16e_check_round_keeps_odd_pages_and_never_raises():
    src = [{"id": 1, "text": "t", "pages": ["x"], "verdict": "supported"},
           {"id": 2, "text": "u", "verdict": "unsupported", "evidence": None, "reason": None}]
    out = pi_agent._check_round(1, "ok", src)
    assert out["claims"][0]["pages"] == ["x"] and out["claims"][1]["pages"] == []
    assert (out["claims"][1]["evidence"], out["claims"][1]["reason"]) == ("", "")
    src[0]["pages"].append("y")
    assert out["claims"][0]["pages"] == ["x"]
    assert pi_agent._check_round(2, "failed:verifier_max_tokens", None) == {
        "round": 2, "status": "failed:verifier_max_tokens", "claims": []}


# --------------------------------------------------------------------------- T17 marker never reaches grading/judging
def marker_record(tmp_path, *, system="HY", qid="q1"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    rec = run_hy(tmp_path, text(S1), verdicts(entry("supported", P2, reason=f"{MARKER} invented")), qid=qid)
    rec = {**rec, "system": system, "question_id": qid}
    assert MARKER in json.dumps(rec["checks"])
    assert MARKER not in json.dumps({k: v for k, v in rec.items() if k != "checks"})
    return rec


def test_t17a_marker_never_reaches_the_grading_export(tmp_path, monkeypatch, capsys):
    pytest.importorskip("ragas")
    from eval.s11 import golden, grading, judging

    base = marker_record(tmp_path / "make")
    root = tmp_path / "s11"
    golden_path = tmp_path / "invented-golden.json"
    golden_path.write_text(json.dumps({"fixture": True}), encoding="utf-8")
    manifest = tmp_path / "invented-golden-manifest.json"
    manifest.write_text(json.dumps({"fixture": True}), encoding="utf-8")
    dev = [{"id": f"zentha-d-{n:02d}", "question": f"Invented question {n}?", "answerable": True,
            "reference_claims": ["Invented claim."], "gold_page_sets": [[2]]} for n in (1, 2, 3)]
    monkeypatch.setattr(golden, "load_frozen_golden", lambda *_: {"test": [], "dev": dev})
    part = root / "runs" / "dev_r1" / "part_1"
    systems = ("PI", "HY", "WD")
    for system in systems:
        for item in dev:
            path = part / system.lower() / f"{item['id']}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({**base, "system": system, "question_id": item["id"]}), encoding="utf-8")
    (part / "run_manifest.json").write_text(json.dumps({
        "schema": judging.RUN_MANIFEST_SCHEMA, "run_name": "dev_r1", "part_name": "part_1", "part_number": 1,
        "status": "completed", "golden_manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "order": {"systems": list(systems), "question_ids": [i["id"] for i in dev]},
    }), encoding="utf-8")
    result = grading.export_grading(root, golden_path, manifest, practice=True)
    assert result["rows"] == 9
    written = [p for p in (root / "grading").rglob("*") if p.is_file()]
    assert written
    for p in written:
        assert MARKER.encode() not in p.read_bytes(), p.name
    assert MARKER not in json.dumps(result) and MARKER not in capsys.readouterr().out


def test_t17b_marker_never_reaches_the_judge_inputs(tmp_path):
    pytest.importorskip("ragas")
    from eval.s11 import ragas_inputs

    rec = marker_record(tmp_path / "make")
    gold = {"q1": {"id": "q1", "answerable": True, "question": "Invented question?", "reference": "Invented ref."}}
    out = tmp_path / "inputs.jsonl"
    built = ragas_inputs.build_ragas_inputs([rec], gold, {2: P2}, run_id="main_r1", out_jsonl=out)
    (row,) = built["included"]
    assert tuple(row.keys()) == ragas_inputs.RAGAS_INPUT_KEYS
    assert MARKER not in json.dumps(built) and MARKER.encode() not in out.read_bytes()


# --------------------------------------------------------------------------- T18 D2: --json print
def test_t18_cli_json_view_leaves_out_contexts_and_checks():
    r = {"answer": "a", "verdicts": [{"verdict": "supported"}], "contexts": ["page"], "checks": [ROUND1_OK]}
    assert pi_agent.cli_json_view(r) == {"answer": "a", "verdicts": [{"verdict": "supported"}]}
    assert "checks" in r and "contexts" in r   # the input is not changed
    src = inspect.getsource(pi_agent)
    assert "print(json.dumps(cli_json_view(r), indent=2, default=str))" in src
    assert 'if k != "contexts"' not in src


# --------------------------------------------------------------------------- T19 marker never reaches metrics/cost
def test_t19_marker_never_reaches_a_metric_or_cost_row(tmp_path):
    rec = marker_record(tmp_path / "make")
    gold = {"id": "q1", "type": "single_fact", "answerable": True, "question": "Invented question?",
            "reference": "Invented ref.", "reference_claims": ["Invented claim."], "gold_page_sets": [[2]],
            "unanswerable_note": ""}
    scored = metrics.score_result_record(rec, gold, {1: "", 2: P2}, run_id=1)
    assert tuple(scored.keys()) == metrics.METRIC_RECORD_KEYS
    assert MARKER not in json.dumps(scored, default=str)
    prices_path = tmp_path / "prices.yaml"
    prices_path.write_text(PRICES_YAML, encoding="utf-8")
    rows = cost.per_question_cost([rec], load_prices(prices_path), run="main_r1")
    assert len(rows) == 1 and MARKER not in json.dumps(rows, default=str)
