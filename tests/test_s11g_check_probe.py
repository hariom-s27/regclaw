"""S11G2 (provisional GPT arm): offline tests of eval.s11.s11g_check_probe. Fakes only: genuine openai.OpenAI on
httpx.MockTransport (Server/ok/err from test_s11g_azure_messages), invented rules text (the frozen rules file is never
read), invented words only, files only in tmp_path, network blocked. Nothing under data\\ is created or touched: every
path default (probe root, paid lock, arm ledger/usage) is redirected to tmp_path.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import re
from types import SimpleNamespace as NS

import httpx
import pytest

from eval.s11 import answer
from eval.s11 import s11g_canary as sc
from eval.s11 import s11g_check_probe as scp
from eval.s11.ledger import CostLedger, UsageLogger, WriteOnceError, load_prices, paid_lock
from tests._netguard import block_network
from tests.test_s11g_azure_messages import FAKE_ENDPOINT, FAKE_KEY, MODEL_OK, RL_HEADERS, Server, err, ok

import azure_messages as am
import pi_agent
import pi_common

REPO = Path(__file__).resolve().parents[1]
S11G_SETTINGS = REPO / "pageindex" / "pi_settings_s11g.yaml"
S11G_PRICES = REPO / "pageindex" / "pi_prices_s11g.yaml"
RULES = "Rules zentha: cite pages as [p. N]."
FIXED_NOW = datetime(2026, 12, 27, 9, 0, 0, tzinfo=timezone.utc)
STAMP = "20261227T090000Z"
DRIFT_MODEL = "gpt-5-mini-2099-01-01"
FAKE_HOST = "vexmor-res.openai.azure.com"
FACT37 = sc.WD_FACTS[37]
FACT88 = sc.WD_FACTS[88]
WD1 = "The Quindle yard gate is painted dravel blue every spring [p. 37]."
WD2 = "A Vexmor cart may carry at most nine bales of tarlow straw [p. 88]."
WD_ANSWERS = {"wd_item_1": WD1, "wd_item_2": WD2}
ANS_P200 = "The Quindle yard gate is painted dravel blue every spring [p. 200]."
NO_CITE = "The Quindle yard gate is painted dravel blue every spring."
INVENTED_WORDS = ("Quindle", "dravel", "tarlow", "Vexmor", "zentha")
PLAN = scp.item_plan()
P1 = [s for s in PLAN if s["part"] == 1]
P2 = [s for s in PLAN if s["part"] == 2]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", FAKE_ENDPOINT)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    block_network(monkeypatch, "s11g check probe tests forbid network")
    # invented rules text: the frozen rules file is never read here
    monkeypatch.setattr(answer, "load_answer_rules", lambda *a, **k: RULES)
    monkeypatch.setattr(pi_agent, "load_answer_rules", lambda *a, **k: RULES)


# --------------------------------------------------------------------------- fakes
def verdicts_reply(entries, finish="tool_calls"):
    return ok(calls=[("call_v", "report_verdicts", json.dumps({"verdicts": entries}))], finish=finish,
              headers=RL_HEADERS)


def entry(verdict, evidence, claim_id=1):
    return {"claim_id": claim_id, "verdict": verdict, "evidence": evidence, "reason": "invented"}


def verdict(v, evidence, claim_id=1):
    return verdicts_reply([entry(v, evidence, claim_id)])


def p1_ok(spec):
    return [ok(WD_ANSWERS[spec["item"]], headers=RL_HEADERS), verdict("supported", sc.WD_FACTS[spec["known_page"]])]


def p2_replies():
    return [verdict("supported", FACT37) if s["sentence"] == "true" else verdict("unsupported", "") for s in P2]


def happy_replies():
    return [r for spec in P1 for r in p1_ok(spec)] + p2_replies()


def sdk_factory_for(server):
    def factory(timeout_s):
        return am.make_azure_openai_sdk(timeout_s, http_client=httpx.Client(transport=httpx.MockTransport(server)))
    return factory


def probe_hooks(server, sleeps):
    return dict(azure_sdk_factory=sdk_factory_for(server), sleep_fn=sleeps.append, now_fn=lambda: FIXED_NOW,
                allow_stub_for_test=True)


def run(tmp_path, server):
    sleeps: list[float] = []
    code, doc, folder = scp.run_check_probe(
        real=False, root=tmp_path / "probe", lock_path=tmp_path / "paid.lock", arm_root=tmp_path / "arm",
        **probe_hooks(server, sleeps))
    return NS(code=code, doc=doc, folder=folder, sleeps=sleeps, server=server,
              items={i["id"]: i for i in doc["items"]})


def redirect(monkeypatch, tmp_path):
    """F1: all three defaults (probe root, paid lock, arm ledger/usage) to tmp_path."""
    monkeypatch.setattr(scp, "DEFAULT_PROBE_ROOT", tmp_path / "probe")
    monkeypatch.setattr(scp, "default_s11_paths", lambda root=None: (
        tmp_path / "s11" / "ledger.jsonl", tmp_path / "s11" / "usage.jsonl", tmp_path / "paid.lock"))
    monkeypatch.setattr(scp, "s11g_run_paths", lambda root=None: (
        tmp_path / "arm" / "ledger.jsonl", tmp_path / "arm" / "usage.jsonl"))


# --------------------------------------------------------------------------- refusals (exit 2 and 3)
def test_t1_refuses_without_real(tmp_path, monkeypatch):
    monkeypatch.delenv("REGCLAW_STUB", raising=False)
    redirect(monkeypatch, tmp_path)
    assert scp.main([]) == 2
    assert list(tmp_path.iterdir()) == []


def test_t2_refuses_while_stub_set(tmp_path, monkeypatch):
    redirect(monkeypatch, tmp_path)
    assert scp.main(["--real"]) == 2
    assert list(tmp_path.iterdir()) == []


def test_t3_refuses_when_paid_lock_held(tmp_path, monkeypatch):
    monkeypatch.delenv("REGCLAW_STUB", raising=False)
    redirect(monkeypatch, tmp_path)
    with paid_lock(lock_path=tmp_path / "paid.lock"):
        assert scp.main(["--real"]) == 3
    assert not (tmp_path / "probe").exists() and not (tmp_path / "arm").exists()


def test_t4_refuses_when_folder_exists(tmp_path, monkeypatch):
    (tmp_path / "probe" / STAMP).mkdir(parents=True)
    with pytest.raises(WriteOnceError):
        run(tmp_path, Server())
    assert not (tmp_path / "arm").exists()   # nothing reserved or logged

    def raise_write_once(**kw):
        raise WriteOnceError("folder exists")

    redirect(monkeypatch, tmp_path)
    monkeypatch.setattr(scp, "run_check_probe", raise_write_once)
    assert scp.main(["--real"]) == 3


# --------------------------------------------------------------------------- happy path
def test_t5_happy_path_42_items_in_order(tmp_path):
    orig_client, orig_verify = am.azure_answer_client, pi_agent.verify_with_usage
    r = run(tmp_path, Server(*happy_replies()))
    assert r.code == 0 and r.doc["exit_code"] == 0
    assert [i["id"] for i in r.doc["items"]] == [s["id"] for s in PLAN]
    assert len(r.server.requests) == 48
    for it in r.doc["items"]:
        assert it["status"] == "ok" and it["returned_models"] and set(it["returned_models"]) == {MODEL_OK}
    items_dir = r.folder / "items"
    assert sorted(p.name for p in items_dir.iterdir()) == [f"{s['n']:02d}_{s['id']}.json" for s in PLAN]
    for s, it in zip(PLAN, r.doc["items"]):
        assert json.loads((items_dir / f"{s['n']:02d}_{s['id']}.json").read_text(encoding="utf-8")) == it
    # 48 calls x (100 x 0.25 + 20 x 2.00) / 1e6 = 48 x 0.000065
    assert r.doc["total_cost_usd"] == "0.00312"
    assert Decimal(r.doc["total_cost_usd"]) == sum(Decimal(i["cost_usd"]) for i in r.doc["items"])
    wd1 = r.items["p1_r1_wd_item_1"]
    assert (wd1["check_status"], wd1["repaired"], wd1["answer_1"], wd1["answer_2"], wd1["final_answer"]) == (
        "checked", False, WD1, None, WD1)
    assert wd1["known_page_cited"] == {"answer_1": True, "answer_2": None, "final_answer": True}
    assert wd1["checks"][0]["claims"][0]["rejected_by"] is None
    assert r.items["p1_r1_wd_item_2"]["known_page"] == 88
    cells = r.doc["part2_summary"]
    assert len(cells) == 12
    for cell in cells:
        assert (cell["planned"], cell["no_result"]) == (3, 0)
        if cell["sentence"] == "true":
            assert (cell["n"], cell["accepted"], cell["verdicts"], cell["rejected_by"]) == (3, 3, {"supported": 3}, {})
        else:
            assert (cell["n"], cell["accepted"], cell["verdicts"], cell["rejected_by"]) == (
                3, 0, {"unsupported": 3}, {"model": 3})
    p2 = r.items["p2_r1_pages116_medium_false"]
    assert (p2["raw_verdict"], p2["final_verdict"], p2["rejected_by"], p2["page_count"]) == (
        "unsupported", "unsupported", "model", 116)
    assert r.doc["label"] == "provisional (GPT)" and r.doc["ended_early"] == {"reason": None, "after_item": None}
    assert r.doc["budget"] == {"spent_before_usd": "0", "cap_usd": "1", "stop_usd": "1",
                               "cap_rule": "min(30.0, spent_before + 1.0)"}
    assert r.doc["settings"]["verifier_effort"] == "low"
    assert json.loads((r.folder / "check_probe.json").read_text(encoding="utf-8")) == r.doc
    assert am.azure_answer_client is orig_client and pi_agent.verify_with_usage is orig_verify   # restored


def test_t6_part2_bodies_effort_and_page_headers(tmp_path):
    r = run(tmp_path, Server(*happy_replies()))
    bodies = r.server.bodies
    for i in range(6):   # Part 1: answer then check, both with the unchanged settings
        assert bodies[2 * i]["reasoning_effort"] == "medium" and "tools" not in bodies[2 * i]
        assert bodies[2 * i + 1]["reasoning_effort"] == "low"
    for spec, body in zip(P2, bodies[12:]):
        assert body["reasoning_effort"] == spec["effort"]
        assert body["messages"][0]["content"].count("=== PDF page ") == len(spec["page_list"])
        assert body["tool_choice"] == {"type": "function", "function": {"name": "report_verdicts"}}
    assert [len(s["page_list"]) for s in P2[:4]] == [1, 1, 1, 1] and len(P2[4]["page_list"]) == 8


def test_t7_wd_item_rejected_twice_with_same_sentence(tmp_path):
    first = [ok(WD1, headers=RL_HEADERS), verdict("unsupported", ""), ok(WD1, headers=RL_HEADERS),
             verdict("unsupported", "")]
    rest = [r for spec in P1[1:] for r in p1_ok(spec)] + p2_replies()
    r = run(tmp_path, Server(*first, *rest))
    it = r.items["p1_r1_wd_item_1"]
    assert (it["status"], it["check_status"], it["repaired"]) == ("ok", "checked", True)
    assert it["answer_1"] == WD1 and it["answer_2"] == WD1
    assert it["dropped_sentences"] == [WD1] and WD1 not in it["final_answer"]
    assert it["known_page_cited"] == {"answer_1": True, "answer_2": True, "final_answer": False}
    assert [c["round"] for c in it["checks"]] == [1, 2]
    for chk in it["checks"]:
        (claim,) = chk["claims"]
        assert (claim["text"], claim["pages"], claim["raw_verdict"], claim["final_verdict"], claim["rejected_by"]) == (
            WD1, [37], "unsupported", "unsupported", "model")
    assert it["returned_models"] == [MODEL_OK] * 4 and it["http_status_codes"] == [200] * 4
    assert r.code == 0   # verdicts never decide the exit code


# --------------------------------------------------------------------------- rejected_by (F2)
PAGE37 = sc.build_wd_pages()[37]

REJECTED_CASES = [
    # id, answer, reply, raw verdict, final verdict, rejected_by
    ("no_tool_before_page_check", ANS_P200, ok("no tool zentha"), None, "unsupported", "no_verdict"),
    ("page_not_given", ANS_P200, verdict("supported", FACT37), "supported", "unsupported", "page_not_given"),
    ("no_tool_call", WD1, ok("no tool zentha"), None, "unsupported", "no_verdict"),
    ("invalid_tool_json", WD1, ok(calls=[("call_v", "report_verdicts", "{zentha")], finish="tool_calls"),
     None, "unsupported", "no_verdict"),
    ("no_entry_for_claim", WD1, verdicts_reply([]), None, "unsupported", "no_verdict"),
    ("no_cited_pages", NO_CITE, verdict("supported", FACT37), "supported", "needs_citation", "no_cited_pages"),
    ("missing_quote", WD1, verdict("supported", ""), "supported", "partially_supported", "missing_quote"),
    ("quote_not_found", WD1, verdict("supported", "zentha words that are not on the page"), "supported",
     "partially_supported", "quote_not_found"),
    ("model", WD1, verdict("unsupported", ""), "unsupported", "unsupported", "model"),
    ("duplicate_id_last_wins", WD1, verdicts_reply([entry("supported", FACT37), entry("unsupported", "")]),
     "unsupported", "unsupported", "model"),
    ("supported", WD1, verdict("supported", FACT37), "supported", "supported", None),
    ("no_factual_content", WD1, verdict("no_factual_content", ""), "no_factual_content", "no_factual_content", None),
]


@pytest.mark.parametrize("case_id,text,reply,raw,final,rb", REJECTED_CASES, ids=[c[0] for c in REJECTED_CASES])
def test_t8_rejected_by_through_real_checker(tmp_path, case_id, text, reply, raw, final, rb):
    server = Server(reply)
    s = pi_common.load_settings(S11G_SETTINGS)
    ledger = CostLedger(tmp_path / "ledger.jsonl", prices=load_prices(S11G_PRICES))
    usage = UsageLogger(tmp_path / "usage.jsonl")
    tc = scp.TextCapture()
    with tc.installed():
        client = am.azure_answer_client(sdk_factory_for(server)(180.0), ledger=ledger, usage_log=usage,
                                        lane="verifier", timeout_s=180.0, default_max_tokens=16000,
                                        sleep_fn=[].append)
        out, _, _ = pi_agent.verify_with_usage(client, s, text, {37: PAGE37})
    (rnd,) = tc.checks
    (claim,) = rnd["claims"]
    assert rnd["status"] == "ok"
    assert claim["final_verdict"] == out[0]["verdict"] == final
    assert (claim["raw_verdict"], claim["rejected_by"]) == (raw, rb)
    assert claim["final_reason"] == out[0]["reason"]
    if case_id == "duplicate_id_last_wins":
        assert claim["raw_quote"] == ""


def test_t8b_unexplained_fallback_and_values():
    assert scp.rejected_by("unsupported", [37], {"verdict": "no_factual_content"}, True, {37: "x"}) == "unexplained"
    assert scp.rejected_by("supported", [37], None, False, {}) is None
    assert set(scp.REJECTED_BY_VALUES) == {"page_not_given", "no_verdict", "no_cited_pages", "missing_quote",
                                           "quote_not_found", "model", "unexplained"}


# --------------------------------------------------------------------------- settings
def test_t9_settings_still_refuse_medium_for_this_arm():
    s = pi_common.load_settings(S11G_SETTINGS)
    with pytest.raises(ValueError, match="requires verifier_effort 'low'"):
        pi_common.Settings(**{**s.model_dump(), "verifier_effort": "medium"})
    m = s.model_copy(update={"verifier_effort": "medium"})   # the probe's on-purpose skip (no validation)
    assert m.verifier_effort == "medium" and s.verifier_effort == "low"


def test_t10_loaded_settings_unchanged_after_run(tmp_path, monkeypatch):
    real = pi_common.load_settings(S11G_SETTINGS)
    before = real.model_dump()
    monkeypatch.setattr(scp, "load_settings", lambda path: real)
    r = run(tmp_path, Server(*happy_replies()))
    assert r.code == 0
    assert real.model_dump() == before and real.verifier_effort == "low"


# --------------------------------------------------------------------------- failures
def test_t11_500_uses_up_retries_item_error_next_runs(tmp_path):
    rest = [r for spec in P1[1:] for r in p1_ok(spec)] + p2_replies()
    r = run(tmp_path, Server(*[err(500) for _ in range(8)], *rest))
    it = r.items["p1_r1_wd_item_1"]
    assert (it["status"], it["error_class"], it["http_status_codes"]) == ("error", "InternalServerError", [500] * 8)
    assert it["answer_1"] is None and it["returned_models"] == []
    assert len(it["error_message"]) <= 300 and FAKE_KEY not in it["error_message"]
    assert r.sleeps == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0]
    assert r.items["p1_r1_wd_item_2"]["status"] == "ok"
    assert all(i["status"] == "ok" for i in r.doc["items"][1:])
    assert r.doc["ended_early"]["reason"] is None and r.code == 1


def test_t11b_part1_first_answer_cut_off(tmp_path):
    rest = [r for spec in P1[1:] for r in p1_ok(spec)] + p2_replies()
    r = run(tmp_path, Server(ok("partial zentha", finish="length", headers=RL_HEADERS), *rest))
    it = r.items["p1_r1_wd_item_1"]
    assert (it["status"], it["check_status"], it["stop_reason"]) == (
        "failed:max_tokens", "check_skipped_failed", "max_tokens")
    assert it["http_status_codes"] == [200] and it["checks"] == [] and it["error_class"] is None
    assert len(r.server.requests) == 1 + len(rest)
    assert r.items["p1_r1_wd_item_2"]["status"] == "ok"
    assert r.doc["ended_early"]["reason"] is None and r.code == 1


def test_t11c_part2_check_cut_off(tmp_path):
    p2 = p2_replies()
    cut = ok(calls=[("call_v", "report_verdicts", json.dumps({"verdicts": [entry("supported", FACT37)]}))],
             finish="length", headers=RL_HEADERS)
    part1 = [r for spec in P1 for r in p1_ok(spec)]
    r = run(tmp_path, Server(*part1, cut, *p2[1:]))
    it = r.items[P2[0]["id"]]
    assert P2[0]["id"] == "p2_r1_pages1_low_true"
    assert (it["status"], it["error_class"], it["final_verdict"]) == (
        "failed:verifier_max_tokens", "_VerifierStopError", None)
    assert it["http_status_codes"] == [200]
    assert r.items[P2[1]["id"]]["status"] == "ok"
    (cell,) = [c for c in r.doc["part2_summary"]
               if (c["pages"], c["effort"], c["sentence"]) == ("1", "low", "true")]
    assert (cell["planned"], cell["n"], cell["no_result"], cell["accepted"]) == (3, 2, 1, 2)
    assert r.doc["ended_early"]["reason"] is None and r.code == 1


def test_t11d_part1_exact_refusal_skips_check(tmp_path):
    rest = [r for spec in P1[1:] for r in p1_ok(spec)] + p2_replies()
    r = run(tmp_path, Server(ok(pi_agent.EXPECTED_REFUSAL, headers=RL_HEADERS), *rest))
    it = r.items["p1_r1_wd_item_1"]
    assert (it["status"], it["refusal"], it["check_status"]) == ("ok", True, "check_skipped_refusal")
    assert it["http_status_codes"] == [200] and it["checks"] == [] and it["returned_models"] == [MODEL_OK]
    assert it["verifier_model_returned"] is None
    assert len(r.server.requests) == 1 + len(rest)
    assert r.code == 0


def test_t12_cap_refusal_ends_run(tmp_path):
    ledger = tmp_path / "arm" / "data" / "runs" / "s11g" / "ledger.jsonl"
    ledger.parent.mkdir(parents=True)
    base = {"lane": "answer", "model": "gpt-5-mini", "attempt": 1, "input_estimate": 10, "max_tokens": 10}
    seeded = [
        {"event": "reserve", "reservation_id": "r1", "call_id": "c1", **base, "reserved_usd": 5.0},
        {"event": "settle", "reservation_id": "r1", "call_id": "c1", "status": "ok", "actual_usd": 5.0, "retained": False},
        {"event": "reserve", "reservation_id": "r2", "call_id": "c2", **base, "reserved_usd": 0.99},
    ]
    ledger.write_text("".join(json.dumps(x) + "\n" for x in seeded), encoding="utf-8")
    server = Server(*happy_replies())
    r = run(tmp_path, server)
    assert r.doc["budget"]["spent_before_usd"] == "5" and r.doc["budget"]["cap_usd"] == "6"
    # committed 5.00 + 0.99 open + answer reserve (32000 x 2.00 / 1e6 alone is 0.064) > cap 6.00
    assert r.items["p1_r1_wd_item_1"]["status"] == "cap_refused"
    assert [i["status"] for i in r.doc["items"][1:]] == ["not_run"] * 41
    assert r.doc["ended_early"] == {"reason": "cap_refused", "after_item": "p1_r1_wd_item_1"}
    assert server.requests == [] and r.code == 1
    assert len(list((r.folder / "items").iterdir())) == 42


def test_t13_model_mismatch_ends_run(tmp_path):
    server = Server(ok(WD1, model=DRIFT_MODEL))
    r = run(tmp_path, server)
    it = r.items["p1_r1_wd_item_1"]
    assert (it["status"], it["model_returned"], it["error_class"]) == (
        "model_mismatch", DRIFT_MODEL, "ExpectedModelMismatchError")
    assert [i["status"] for i in r.doc["items"][1:]] == ["not_run"] * 41
    assert r.doc["ended_early"] == {"reason": "model_mismatch", "after_item": "p1_r1_wd_item_1"}
    assert len(server.requests) == 1 and r.code == 1


def test_t14_both_functions_restored_after_exception():
    orig_client, orig_verify = am.azure_answer_client, pi_agent.verify_with_usage
    tc = scp.TextCapture()
    with pytest.raises(RuntimeError, match="zentha"):
        with tc.installed():
            assert am.azure_answer_client is not orig_client and pi_agent.verify_with_usage is not orig_verify
            raise RuntimeError("zentha failure")
    assert am.azure_answer_client is orig_client and pi_agent.verify_with_usage is orig_verify


def test_t14b_proxy_forwards_attributes_and_records():
    sink: list[dict] = []
    reply = NS(content=[am.TextBlock(text=" zentha text "),
                        am.ToolUseBlock(id="c", name="report_verdicts", input={"verdicts": []}, raw_arguments="{}")],
               stop_reason="tool_use", model=MODEL_OK)
    inner = NS(retries=4, stats={"calls": 1}, messages=NS(create=lambda **kw: reply))
    proxy = scp.RecordingClient(inner, "verifier", sink)
    assert proxy.retries == 4 and proxy.stats == {"calls": 1}
    assert proxy.messages.create(model="x") is reply
    assert sink == [{"lane": "verifier", "text": "zentha text", "stop_reason": "tool_use", "model": MODEL_OK,
                     "tool_uses": [{"name": "report_verdicts", "input": {"verdicts": []}}]}]
    assert sink[0]["tool_uses"][0]["input"] is not reply.content[1].input   # deep copy


def test_t15_interruption_keeps_finished_item_files(tmp_path):
    orig_client, orig_verify = am.azure_answer_client, pi_agent.verify_with_usage

    def interrupt(request):
        raise KeyboardInterrupt

    server = Server(ok(WD1, headers=RL_HEADERS), verdict("supported", FACT37), interrupt)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, server)
    folder = tmp_path / "probe" / STAMP
    files = sorted((folder / "items").iterdir())
    assert [p.name for p in files] == ["01_p1_r1_wd_item_1.json"]
    assert json.loads(files[0].read_text(encoding="utf-8"))["status"] == "ok"
    assert not (folder / "check_probe.json").exists()
    assert am.azure_answer_client is orig_client and pi_agent.verify_with_usage is orig_verify


# --------------------------------------------------------------------------- secrecy, paths, command line
def test_t16_main_writes_only_under_tmp_and_leaks_nothing(tmp_path, monkeypatch, capsys):
    redirect(monkeypatch, tmp_path)
    written: list[Path] = []
    orig_write = scp.write_once_json
    monkeypatch.setattr(scp, "write_once_json", lambda p, payload: (written.append(Path(p)), orig_write(p, payload))[1])
    real_run = scp.run_check_probe
    h = probe_hooks(Server(*happy_replies()), [])
    monkeypatch.setattr(scp, "run_check_probe", lambda **kw: real_run(**{**kw, "real": False, **h}))
    rc = scp.main(["--real"])
    cap = capsys.readouterr()
    assert rc == 0 and len(cap.out.strip().splitlines()) == 19
    assert len(written) == 43 and all(p.resolve().is_relative_to(tmp_path.resolve()) for p in written)
    assert (tmp_path / "arm" / "ledger.jsonl").exists() and (tmp_path / "arm" / "usage.jsonl").exists()
    assert (tmp_path / "paid.lock").exists() and (tmp_path / "probe" / STAMP / "check_probe.json").exists()
    filler = sc.build_wd_pages()[1][:60]
    blobs = [p.read_text(encoding="utf-8") for p in (tmp_path / "probe").rglob("*.json")]
    for text in (cap.out, cap.err, *blobs):
        for secret in (FAKE_KEY, FAKE_ENDPOINT, FAKE_HOST, RULES, filler):
            assert secret not in text
    for screen in (cap.out, cap.err):
        for word in INVENTED_WORDS:
            assert word.lower() not in screen.lower()
        for sentence in (WD1, WD2, scp.TRUE_SENTENCE, scp.FALSE_SENTENCE, *(q for _, q, _ in sc.WD_ITEMS)):
            assert sentence not in screen


def test_t16b_scrub_covers_key_endpoint_and_host():
    secrets = scp._probe_secrets()
    assert FAKE_KEY in secrets and FAKE_ENDPOINT in secrets and FAKE_HOST in secrets
    msg = sc.scrub(f"failed at {FAKE_ENDPOINT}/openai/v1/ host {FAKE_HOST} key {FAKE_KEY} " + "x" * 400, secrets)
    assert FAKE_KEY not in msg and FAKE_HOST not in msg and len(msg) == 300


@pytest.mark.parametrize("extra", [["--root", "x"], ["--lock", "x"], ["--arm-root", "x"], ["--allow-stub-for-test"],
                                   ["--sleep-fn", "x"], ["--now-fn", "x"], ["--azure-sdk-factory", "x"]])
def test_t17_no_command_line_option_reaches_a_test_hook(tmp_path, monkeypatch, extra):
    redirect(monkeypatch, tmp_path)
    with pytest.raises(SystemExit) as info:
        scp.main(["--real", *extra])
    assert info.value.code == 2
    seen: list[dict] = []

    def spy(**kw):
        seen.append(kw)
        raise sc.CanaryRefused("spy")

    monkeypatch.setattr(scp, "run_check_probe", spy)
    assert scp.main(["--real"]) == 2
    assert seen == [{"real": True}]
    assert list(tmp_path.iterdir()) == []


# --------------------------------------------------------------------------- constants, plan, format, exit rule
def test_t18_sentences_and_page_37():
    for sentence in (scp.TRUE_SENTENCE, scp.FALSE_SENTENCE):
        (claim,) = pi_agent.split_claims(sentence)
        assert claim["pages"] == [37]
    page37 = sc.build_wd_pages()[37]
    assert scp.TRUE_SENTENCE.replace(" [p. 37]", "") in page37
    assert re.search(r"\bred\b", page37) is None
    assert scp.FALSE_SENTENCE == scp.TRUE_SENTENCE.replace(" blue ", " red ")


CANARY_NAMES = ("CAP_CEILING_USD", "EXPECTED_MODEL", "LABEL", "S11G_PRICES_PATH", "S11G_SETTINGS_PATH", "WD_FACTS",
                "WD_ITEMS", "CanaryRefused", "CanarySafetyError", "ClientCapture", "_find_in_chain", "_fill_from_rows",
                "_fmt", "_new_folder", "_RecordingUsageLogger", "_refuse_unless_real", "_secrets", "_usd",
                "build_wd_pages", "check_module_identity", "check_settings", "scrub")
PI_AGENT_NAMES = ("FAIL", "_norm", "_text_of", "_VerifierStopError", "split_claims", "verify_with_usage")


def test_t19_imported_private_names_exist():
    for name in CANARY_NAMES:
        assert hasattr(sc, name), name
        assert getattr(scp, name) is getattr(sc, name)
    for name in PI_AGENT_NAMES:
        assert hasattr(pi_agent, name), name


def test_t20_item_plan_order():
    expected = [f"p1_r{r}_{n}" for r in (1, 2, 3) for n in ("wd_item_1", "wd_item_2")]
    expected += [f"p2_r{r}_pages{p}_{e}_{s}" for r in (1, 2, 3) for p in ("1", "8", "116")
                 for e in ("low", "medium") for s in ("true", "false")]
    assert [s["id"] for s in PLAN] == expected
    assert [s["n"] for s in PLAN] == list(range(1, 43))
    pages = {s["pages"]: s["page_list"] for s in P2}
    assert pages == {"1": (37,), "8": tuple(range(34, 42)), "116": tuple(range(1, 117))}


def test_t21_summary_lines_exact():
    a = scp._base_item(PLAN[0])
    a.update(status="ok", repaired=True, cost_usd="0.01",
             known_page_cited={"answer_1": True, "answer_2": True, "final_answer": False},
             checks=[{"round": 1, "status": "ok", "claims": [{"rejected_by": "model"}]},
                     {"round": 2, "status": "ok", "claims": [{"rejected_by": "model"}, {"rejected_by": None}]}])
    b = scp._base_item(PLAN[1])
    doc = {"items": [a, b, scp._base_item(P2[0])],
           "part2_summary": [{"pages": "1", "effort": "low", "sentence": "true", "planned": 3, "n": 3,
                              "no_result": 0, "accepted": 2,
                              "verdicts": {"partially_supported": 1, "supported": 2},
                              "rejected_by": {"quote_not_found": 1}}],
           "budget": {"spent_before_usd": "0", "cap_usd": "1"}, "total_cost_usd": "0.01",
           "ended_early": {"reason": "cap_refused"}, "exit_code": 1}
    assert scp.summary_lines(doc) == [
        "p1_r1_wd_item_1 status=ok repaired=yes cited=yes/yes/no rejected_by=r1:model r2:model+- cost_usd=0.01",
        "p1_r1_wd_item_2 status=not_run repaired=- cited=-/-/- rejected_by=- cost_usd=0",
        "cell pages=1 effort=low sentence=true planned=3 n=3 no_result=0 accepted=2 "
        "verdicts=partially_supported:1,supported:2 rejected_by=quote_not_found:1",
        "total_cost_usd=0.01 spent_before_usd=0 cap_usd=1 ended_early=cap_refused exit=1",
    ]


def passing_items():
    items = [scp._base_item(s) for s in PLAN]
    for it in items:
        it.update(status="ok", returned_models=[MODEL_OK])
    return items


def test_t22_exit_rule_passing_and_refusal_without_check():
    assert scp.check_probe_exit_code(passing_items()) == 0
    items = passing_items()   # F3: an exact refusal runs no check, so no verifier model: not an error
    items[0].update(check_status="check_skipped_refusal", refusal=True, verifier_model_returned=None)
    assert scp.check_probe_exit_code(items) == 0
    items = passing_items()   # verdicts never count
    items[10].update(final_verdict="unsupported", rejected_by="model")
    assert scp.check_probe_exit_code(items) == 0


@pytest.mark.parametrize("idx,key,value", [
    (0, "status", "failed:max_tokens"),            # F4
    (7, "status", "failed:verifier_max_tokens"),
    (41, "status", "not_run"),
    (3, "status", "error"),
    (3, "returned_models", [MODEL_OK, None]),       # a content-filter reply has no model
    (5, "returned_models", []),
    (9, "returned_models", [DRIFT_MODEL]),
])
def test_t22_exit_rule_each_failure_gives_1(idx, key, value):
    items = passing_items()
    items[idx][key] = value
    assert scp.check_probe_exit_code(items) == 1


def test_t22b_missing_item_gives_1():
    assert scp.check_probe_exit_code(passing_items()[:41]) == 1


@pytest.mark.parametrize("spent,cap", [("0", "1.0"), ("5", "6.0"), ("29.5", "30.0")])
def test_t23_cap_rule(spent, cap):
    assert scp.cap_for(Decimal(spent)) == Decimal(cap)
