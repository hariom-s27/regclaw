"""S11-G C1 (provisional GPT arm): offline tests of eval.s11.s11g_canary (S11G1-12, C1-R2, C1-R5) and the judge
probe (S11G1-13). Fakes only: genuine openai.OpenAI / AsyncOpenAI clients on httpx.MockTransport, a fake litellm
module for tree_call, invented words only, files only in tmp_path, network blocked.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as NS

import httpx
import pytest

from eval.s11 import answer
from eval.s11 import s11g_canary as sc
from eval.s11.ledger import WriteOnceError, paid_lock
from tests._netguard import block_network
from tests.test_s11g_azure_messages import FAKE_ENDPOINT, FAKE_KEY, MODEL_OK, RL_HEADERS, Server, err, ok, rows

import azure_messages as am
import pi_agent
import pi_client
import pi_common

REPO = Path(__file__).resolve().parents[1]
S11G_SETTINGS = REPO / "pageindex" / "pi_settings_s11g.yaml"
RULES = "Rules zentha: cite pages as [p. N]."
FIXED_NOW = datetime(2026, 12, 26, 9, 0, 0, tzinfo=timezone.utc)
STAMP = "20261226T090000Z"
DRIFT_MODEL = "gpt-5-mini-2099-01-01"
PI_ANSWER = "The brask lantern above the north shed is lit at the ninth bell [p. 6]."
WD1_ANSWER = "The Quindle yard gate is painted dravel blue every spring [p. 37]."
WD2_ANSWER = "A Vexmor cart may carry at most nine bales of tarlow straw [p. 88]."
INVENTED_WORDS = ("Quindle", "brask", "lantern", "tarlow", "dravel", "Vexmor", "zentha")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", FAKE_ENDPOINT)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    block_network(monkeypatch, "s11g canary tests forbid network")
    # invented rules text: the frozen rules file is never read here
    monkeypatch.setattr(answer, "load_answer_rules", lambda *a, **k: RULES)
    monkeypatch.setattr(pi_agent, "load_answer_rules", lambda *a, **k: RULES)


# --------------------------------------------------------------------------- fakes
def fake_litellm(model=MODEL_OK, content='{"gate_colour": "brask", "cart_limit": 9}'):
    # Not named "litellm", so litellm_usage_logger does not flush the real LiteLLM worker (pi_client.py:1119).
    fake = ModuleType("fake_litellm_s11g")
    fake.callbacks = []
    fake.acompletion = None
    fake.calls = []

    def completion(**kw):
        fake.calls.append(dict(kw))
        resp = NS(
            model=model,
            usage=NS(prompt_tokens=60, completion_tokens=30, completion_tokens_details=NS(reasoning_tokens=12)),
            choices=[NS(finish_reason="stop", message=NS(content=content))],
        )
        resp._hidden_params = {}
        for cb in list(fake.callbacks):   # as LiteLLM does: the wrapper's CustomLogger cross-check sees the call
            cb.log_success_event(kw, resp, None, None)
        return resp

    fake.completion = completion
    return fake


def sdk_factory_for(server):
    built: list[float] = []

    def factory(timeout_s):
        built.append(timeout_s)
        return am.make_azure_openai_sdk(timeout_s, http_client=httpx.Client(transport=httpx.MockTransport(server)))

    factory.built = built
    return factory


def verdict(evidence, finish="tool_calls"):
    args = json.dumps({"verdicts": [{"claim_id": 1, "verdict": "supported", "evidence": evidence,
                                     "reason": "invented"}]})
    return ok(calls=[("call_v", "report_verdicts", args)], finish=finish, headers=RL_HEADERS)


def pi_replies(verdict_finish="tool_calls"):
    return [
        ok(calls=[("call_1", "fetch_pages", '{"pages": "6"}')], finish="tool_calls", headers=RL_HEADERS),
        ok(PI_ANSWER, headers=RL_HEADERS, reasoning=64),
        verdict(sc.PI_FACT, verdict_finish),
    ]


def wd_replies(text, fact, verdict_finish="tool_calls", cached=None):
    return [ok(text, headers=RL_HEADERS, cached=cached), verdict(fact, verdict_finish)]


def happy_replies(verdict_finish="tool_calls"):
    return [
        *pi_replies(verdict_finish),
        *wd_replies(WD1_ANSWER, sc.WD_FACTS[37], verdict_finish),
        *wd_replies(WD2_ANSWER, sc.WD_FACTS[88], verdict_finish, cached=50),
    ]


def hooks(tmp_path, server, *, litellm=None, sleeps=None):
    return dict(
        arm_root=tmp_path / "arm",
        azure_sdk_factory=sdk_factory_for(server),
        litellm_module=litellm if litellm is not None else fake_litellm(),
        sleep_fn=(sleeps if sleeps is not None else []).append,
        now_fn=lambda: FIXED_NOW,
        allow_stub_for_test=True,
    )


def run(tmp_path, server, *, litellm=None):
    sleeps: list[float] = []
    h = hooks(tmp_path, server, litellm=litellm, sleeps=sleeps)
    code, doc, folder = sc.run_s11g_canary(real=False, root=tmp_path / "canary", lock_path=tmp_path / "paid.lock", **h)
    return NS(code=code, doc=doc, folder=folder, fake=h["litellm_module"], sleeps=sleeps, server=server,
              built=h["azure_sdk_factory"].built, items={i["name"]: i for i in doc["items"]})


def arm_rows(tmp_path, name):
    return rows(tmp_path / "arm" / "data" / "runs" / "s11g" / name)


# --------------------------------------------------------------------------- refusals (exit 2 and 3)
def test_k1_refuses_without_real(tmp_path, monkeypatch):
    monkeypatch.delenv("REGCLAW_STUB", raising=False)
    rc = sc.main(["--root", str(tmp_path / "canary"), "--lock", str(tmp_path / "paid.lock")])
    assert rc == 2 and not (tmp_path / "canary").exists()


def test_k2_refuses_while_stub_set(tmp_path):
    rc = sc.main(["--real", "--root", str(tmp_path / "canary"), "--lock", str(tmp_path / "paid.lock")])
    assert rc == 2 and not (tmp_path / "canary").exists()


def test_k3_refuses_when_paid_lock_held(tmp_path, monkeypatch):
    monkeypatch.delenv("REGCLAW_STUB", raising=False)
    lock = tmp_path / "paid.lock"
    with paid_lock(lock_path=lock):
        rc = sc.main(["--real", "--root", str(tmp_path / "canary"), "--lock", str(lock)])
    assert rc == 3 and not (tmp_path / "canary").exists()


def test_k4_refuses_when_folder_exists(tmp_path, monkeypatch):
    (tmp_path / "canary" / STAMP).mkdir(parents=True)
    with pytest.raises(WriteOnceError):
        sc.run_s11g_canary(real=False, root=tmp_path / "canary", lock_path=tmp_path / "paid.lock",
                           **hooks(tmp_path, Server()))
    assert not (tmp_path / "arm").exists()   # nothing reserved or logged

    def raise_write_once(**kw):
        raise WriteOnceError("folder exists")

    monkeypatch.setattr(sc, "run_s11g_canary", raise_write_once)
    assert sc.main(["--real", "--root", str(tmp_path / "canary")]) == 3


def test_k5_judge_probe_refusals(tmp_path, monkeypatch):
    base = ["--root", str(tmp_path / "probe"), "--lock", str(tmp_path / "paid.lock")]
    args = ["--judge-probe", "--probe-judge", "gpt-oss-120b", *base]
    assert sc.main(["--real", *args]) == 2                          # REGCLAW_STUB set (fixture)
    monkeypatch.delenv("REGCLAW_STUB", raising=False)
    assert sc.main(args) == 2                                       # --real missing
    assert sc.main(["--real", "--judge-probe", *base]) == 2         # --probe-judge missing
    assert sc.main(["--real", "--probe-judge", "gpt-oss-120b", *base]) == 2   # --judge-probe missing
    with pytest.raises(SystemExit) as bad_choice:
        sc.main(["--real", "--judge-probe", "--probe-judge", "bogus", *base])
    assert bad_choice.value.code == 2
    assert not (tmp_path / "probe").exists()


# --------------------------------------------------------------------------- main canary paths
def test_k6_happy_path_exit_0(tmp_path):
    orig = am.azure_answer_client
    r = run(tmp_path, Server(*happy_replies()))
    assert r.code == 0 and r.doc["exit_code"] == 0
    assert [i["name"] for i in r.doc["items"]] == list(sc.ITEM_NAMES)
    tree, pi, wd1, wd2 = (r.items[n] for n in sc.ITEM_NAMES)
    assert (tree["status"], tree["model_returned"], tree["http_status_codes"], tree["thinking_tokens"]) == (
        "ok", MODEL_OK, [200], 12)
    assert tree["cost_usd"] == "0.000075"   # (60 x 0.25 + 30 x 2.00) / 1e6
    assert (pi["agent_calls"], pi["pages_fetched"], pi["http_status_codes"]) == (2, 1, [200, 200, 200])
    for it in (pi, wd1, wd2):
        assert (it["status"], it["check_status"]) == ("ok", "checked")
        assert it["model_returned"] == MODEL_OK and it["verifier_model_returned"] == MODEL_OK
        assert (it["forced_calls"], it["forced_tool_missing"], it["invalid_tool_json"]) == (1, 0, 0)
        assert it["last_rate_limits"]["verifier"]["x-ratelimit-limit-tokens"] == 250000
    assert pi["last_rate_limits"]["agent"]["x-ratelimit-remaining-requests"] == 249
    assert wd1["http_status_codes"] == [200, 200] and wd1["known_page"] == 37 and wd1["known_page_cited"] is True
    assert (wd2["cached_tokens"], wd2["known_page"], wd2["known_page_cited"]) == (50, 88, True)
    assert r.doc["ended_early"] == {"reason": None, "after_item": None}
    assert r.doc["budget"] == {"spent_before_usd": "0", "cap_usd": "2", "stop_usd": "2",
                               "cap_rule": "min(30.0, spent_before + 2.0)"}
    assert Decimal(r.doc["total_cost_usd"]) == sum(Decimal(i["cost_usd"]) for i in r.doc["items"])
    assert (r.doc["inputs"]["wd_pages"], r.doc["inputs"]["wd_chars"], r.doc["inputs"]["pi_pages"]) == (116, 200000, 8)
    assert r.doc["label"] == "provisional (GPT)" and r.doc["settings"]["answer_provider"] == "azure_openai"
    assert r.built == [600.0, 180.0, 600.0, 180.0, 600.0, 180.0]
    assert [x["lane"] for x in arm_rows(tmp_path, "usage.jsonl")] == [
        "tree", "agent", "agent", "verifier", "answer", "verifier", "answer", "verifier"]
    assert json.loads((r.folder / "canary.json").read_text(encoding="utf-8")) == r.doc
    assert r.folder == tmp_path / "canary" / STAMP
    assert am.azure_answer_client is orig   # K14: restored


def test_k7_forced_verdict_with_finish_stop_is_checked(tmp_path):
    r = run(tmp_path, Server(*happy_replies(verdict_finish="stop")))
    assert r.code == 0
    assert all(r.items[n]["check_status"] == "checked" for n in sc.ANSWER_ITEMS)


def test_k8_missing_verdict_tool_call_gives_exit_1(tmp_path):
    server = Server(
        *pi_replies(),
        ok(WD1_ANSWER), ok("no verdict zentha"), ok(WD1_ANSWER), verdict(sc.WD_FACTS[37]),
        *wd_replies(WD2_ANSWER, sc.WD_FACTS[88]),
    )
    r = run(tmp_path, server)
    wd1 = r.items["wd_item_1"]
    assert (wd1["forced_calls"], wd1["forced_tool_missing"], wd1["status"], wd1["check_status"]) == (2, 1, "ok", "checked")
    assert r.items["wd_item_2"]["status"] == "ok"   # the next item still ran
    assert r.code == 1


def test_k9_429_with_retry_after_then_success(tmp_path):
    server = Server(
        *pi_replies(),
        err(429, headers={"retry-after": "3"}), *wd_replies(WD1_ANSWER, sc.WD_FACTS[37]),
        *wd_replies(WD2_ANSWER, sc.WD_FACTS[88]),
    )
    r = run(tmp_path, server)
    wd1 = r.items["wd_item_1"]
    assert r.sleeps == [3.0]
    assert (wd1["http_status_codes"], wd1["tries"], wd1["status"]) == ([429, 200, 200], 3, "ok")
    assert r.code == 0


def test_k10_wd_model_mismatch_ends_canary(tmp_path):
    orig = am.azure_answer_client
    server = Server(*pi_replies(), ok(WD1_ANSWER, model=DRIFT_MODEL))
    r = run(tmp_path, server)
    wd1, wd2 = r.items["wd_item_1"], r.items["wd_item_2"]
    assert (wd1["status"], wd1["mismatch"], wd1["model_returned"]) == ("model_mismatch", True, DRIFT_MODEL)
    assert wd1["error_class"] == "ExpectedModelMismatchError"
    assert wd2["status"] == "not_run" and wd2["tries"] == 0
    assert r.doc["ended_early"] == {"reason": "model_mismatch", "after_item": "wd_item_1"}
    assert len(server.requests) == 4 and r.code == 1
    assert am.azure_answer_client is orig   # K14: restored after an item error


def test_k10b_tree_mismatch_is_recorded_and_next_items_run(tmp_path):  # C1-R2
    r = run(tmp_path, Server(*happy_replies()), litellm=fake_litellm(model=DRIFT_MODEL))
    tree = r.items["tree_call"]
    assert (tree["mismatch"], tree["model_returned"]) == (True, DRIFT_MODEL)
    assert all(r.items[n]["status"] == "ok" for n in sc.ANSWER_ITEMS)
    assert r.doc["ended_early"]["reason"] is None
    assert r.code == 1


def test_k11_usd2_stop_cap_refusal_ends_canary(tmp_path):
    ledger = tmp_path / "arm" / "data" / "runs" / "s11g" / "ledger.jsonl"
    ledger.parent.mkdir(parents=True)
    base = {"lane": "agent", "model": "gpt-5-mini", "attempt": 1, "input_estimate": 10, "max_tokens": 10}
    seeded = [
        {"event": "reserve", "reservation_id": "r1", "call_id": "c1", **base, "reserved_usd": 5.0},
        {"event": "settle", "reservation_id": "r1", "call_id": "c1", "status": "ok", "actual_usd": 5.0, "retained": False},
        {"event": "reserve", "reservation_id": "r2", "call_id": "c2", **base, "reserved_usd": 1.99},
    ]
    ledger.write_text("".join(json.dumps(x) + "\n" for x in seeded), encoding="utf-8")
    server = Server(*happy_replies())
    r = run(tmp_path, server)
    assert r.doc["budget"]["spent_before_usd"] == "5" and r.doc["budget"]["cap_usd"] == "7"
    # committed 5.00 + 1.99 open + tree reserve 0.064 > cap 7.00
    assert r.items["tree_call"]["status"] == "cap_refused"
    assert [r.items[n]["status"] for n in sc.ANSWER_ITEMS] == ["not_run"] * 3
    assert r.doc["ended_early"] == {"reason": "cap_refused", "after_item": "tree_call"}
    assert r.fake.calls == [] and server.requests == []
    assert arm_rows(tmp_path, "usage.jsonl")[-1]["status"] == "cap_refused"
    assert r.code == 1


@pytest.mark.parametrize("spent,cap", [("0", "2.0"), ("1.0", "3.0"), ("29.0", "30.0")])
def test_k11b_cap_rule(spent, cap):
    assert sc.cap_for(Decimal(spent)) == Decimal(cap)


def test_k12_no_key_or_invented_text_in_stdout_or_json(tmp_path, monkeypatch, capsys):
    real_run = sc.run_s11g_canary
    h = hooks(tmp_path, Server(*happy_replies()))
    monkeypatch.setattr(sc, "run_s11g_canary", lambda **kw: real_run(**{**kw, "real": False, **h}))
    rc = sc.main(["--real", "--root", str(tmp_path / "canary"), "--lock", str(tmp_path / "paid.lock")])
    out = capsys.readouterr().out
    assert rc == 0 and len(out.strip().splitlines()) == 5
    blob = (tmp_path / "canary" / STAMP / "canary.json").read_text(encoding="utf-8")
    assert h["litellm_module"].calls[0]["api_key"] == FAKE_KEY   # the key was really used
    for text in (out, blob):
        assert FAKE_KEY not in text
        for word in INVENTED_WORDS:
            assert word.lower() not in text.lower()
        for sentence in (sc.PI_QUESTION, sc.PI_FACT, PI_ANSWER, WD1_ANSWER, WD2_ANSWER, RULES):
            assert sentence not in text


def test_k13_filler_identical_and_shaped():
    a, b = sc.build_wd_pages(), sc.build_wd_pages()
    assert a == b and sorted(a) == list(range(1, 117))
    assert sum(len(t) for t in a.values()) == 200000
    assert all(len(a[p]) == (1725 if p <= 16 else 1724) for p in a)
    for page, fact in sc.WD_FACTS.items():
        assert [p for p, t in a.items() if fact in t] == [page]
    assert [p for p, t in a.items() if "Quindle" in t or "Vexmor" in t] == [37, 88]


def test_k14_capture_restored_on_error():
    orig = am.azure_answer_client
    capture = sc.ClientCapture()
    with pytest.raises(RuntimeError, match="zentha"):
        with capture.installed():
            assert am.azure_answer_client is not orig
            raise RuntimeError("zentha failure")
    assert am.azure_answer_client is orig


def test_k15_pi_store_is_run_local(tmp_path, monkeypatch):
    real_load = pi_agent.load_manifest
    seen: list[Path] = []
    monkeypatch.setattr(pi_agent, "load_manifest", lambda s: seen.append(Path(s.store_dir)) or real_load(s))
    r = run(tmp_path, Server(*happy_replies()))
    store = (r.folder / "pi_store").resolve()
    assert seen == [store]
    man = json.loads((store / "manifest.json").read_text(encoding="utf-8"))
    (rec,) = man["documents"].values()
    assert (rec["family"], rec["page_count"], rec["index_route"]) == ("vexmor-yard", 8, "none")
    assert Path(rec["pdf_path"]).resolve().is_relative_to(store)
    assert Path(rec["tree_path"]).resolve().is_relative_to(store)
    assert r.doc["inputs"]["pi_store"] == "pi_store"


def test_k15b_safety_checks_raise_explicit_errors(tmp_path, monkeypatch):  # C1-R5
    with pytest.raises(sc.CanarySafetyError, match="outside"):
        sc.check_store_dir(tmp_path / "elsewhere", tmp_path / "folder")
    normal = pi_common.Settings().store_dir
    with pytest.raises(sc.CanarySafetyError, match="normal store"):
        sc.check_store_dir(normal, normal.parent)
    with pytest.raises(sc.CanarySafetyError, match="answer_provider"):
        sc.check_settings(pi_common.Settings())
    monkeypatch.setattr(pi_agent, "__package__", "pageindex")
    with pytest.raises(sc.CanarySafetyError, match="package"):
        sc.check_module_identity()
    monkeypatch.setattr(pi_agent, "__package__", "")
    monkeypatch.setitem(sys.modules, "azure_messages", ModuleType("azure_messages"))
    with pytest.raises(sc.CanarySafetyError, match="sys.modules"):
        sc.check_module_identity()


def test_k16_invented_pdf_and_outline(tmp_path):
    s = pi_common.load_settings(S11G_SETTINGS)
    pi_s, inputs = sc.build_pi_store(tmp_path / "folder", s)
    pdf = Path(pi_s.store_dir) / "pdfs" / "vexmor_yard.pdf"
    assert pi_common.page_count(pdf) == 8 and inputs["pi_answer_page"] == 6
    texts = {p: " ".join(t.split()) for p, t in pi_common.fetch_pages(pdf, list(range(1, 9))).items()}
    assert [p for p, t in texts.items() if sc.PI_FACT in t] == [6]
    assert [p for p, t in texts.items() if "lantern" in t] == [6]
    outline = pi_common.outline(sc.build_pi_tree()["structure"]).lower()
    assert not any(w in outline for w in ("lantern", "shed", "bell", "brask"))
    assert pi_s.answer_provider == "azure_openai"


def test_k17_tree_call_kwargs(tmp_path):
    r = run(tmp_path, Server(*happy_replies()))
    (kw,) = r.fake.calls
    assert set(kw) == {"model", "messages", "drop_params", "max_retries", "api_base", "api_key",
                       "reasoning_effort", "timeout", "litellm_call_id"}
    assert (kw["model"], kw["drop_params"], kw["max_retries"]) == ("openai/gpt-5-mini", True, 0)
    assert kw["api_base"] == FAKE_ENDPOINT + "/openai/v1/" and kw["api_key"] == FAKE_KEY
    assert (kw["reasoning_effort"], kw["timeout"]) == ("medium", 1200)
    assert kw["messages"] == [dict(m) for m in sc.TREE_MESSAGES]
    assert FAKE_KEY not in (r.folder / "canary.json").read_text(encoding="utf-8")


def test_k18_summary_lines_exact():
    tree = sc._base_item("tree_call")
    tree.update(status="ok", stop_reason="stop", model_returned=MODEL_OK, thinking_tokens=12, tries=1,
                http_status_codes=[200], cost_usd="0.000075")
    tree["tokens"].update(input=60, output=30)
    pi = sc._base_item("pi_item")
    pi.update(status="ok", check_status="checked", stop_reason="end_turn", model_returned=MODEL_OK,
              verifier_model_returned=MODEL_OK, agent_calls=2, pages_fetched=1, tries=3,
              http_status_codes=[200, 200, 200], forced_calls=1, forced_tool_missing=0, invalid_tool_json=0,
              cost_usd="0.0002")
    pi["tokens"].update(input=300, output=60)
    wd = sc._base_item("wd_item_1")
    doc = {"items": [tree, pi, wd], "budget": {"spent_before_usd": "0", "cap_usd": "2"},
           "total_cost_usd": "0.000275", "ended_early": {"reason": "model_mismatch"}, "exit_code": 1}
    assert sc.summary_lines(doc) == [
        f"tree_call status=ok finish=stop model={MODEL_OK} in=60 out=30 cache_read=0 think=12 tries=1 http=200 "
        "cost_usd=0.000075",
        f"pi_item status=ok check=checked stop=end_turn model={MODEL_OK} vmodel={MODEL_OK} agent_calls=2 pages=1 "
        "in=300 out=60 cache_read=0 think=- tries=3 http=200,200,200 forced=1 missing=0 bad_json=0 cost_usd=0.0002",
        "wd_item_1 status=not_run check=- stop=- model=- vmodel=- in=0 out=0 cache_read=0 think=- tries=0 http=- "
        "forced=- missing=- bad_json=- cached=- known_page_cited=- cost_usd=0",
        "total_cost_usd=0.000275 spent_before_usd=0 cap_usd=2 ended_early=model_mismatch exit=1",
    ]


# --------------------------------------------------------------------------- exit rule
def passing_items():
    items = [sc._base_item(n) for n in sc.ITEM_NAMES]
    items[0].update(status="ok", model_returned=MODEL_OK, http_status_codes=[200])
    for it in items[1:]:
        it.update(status="ok", check_status="checked", model_returned=MODEL_OK, verifier_model_returned=MODEL_OK,
                  forced_calls=1, forced_tool_missing=0, invalid_tool_json=0)
    items[1].update(agent_calls=2, pages_fetched=1)
    return items


def test_k19_exit_code_passing_items_give_0():
    assert sc.s11g_canary_exit_code(passing_items()) == 0


@pytest.mark.parametrize("idx,key,value", [
    (0, "status", "empty_reply"),
    (0, "http_status_codes", [500]),
    (0, "mismatch", True),
    (0, "model_returned", DRIFT_MODEL),
    (1, "status", "failed:max_tokens"),
    (1, "check_status", "check_skipped_refusal"),
    (1, "agent_calls", 1),
    (1, "pages_fetched", 0),
    (2, "forced_tool_missing", 1),
    (2, "forced_tool_missing", None),          # capture unavailable
    (3, "invalid_tool_json", 1),
    (2, "verifier_model_returned", None),
    (3, "status", "not_run"),
    (3, "mismatch", True),
])
def test_k19_each_failed_criterion_gives_1(idx, key, value):
    items = passing_items()
    items[idx][key] = value
    assert sc.s11g_canary_exit_code(items) == 1


def test_k19b_missing_item_gives_1():
    assert sc.s11g_canary_exit_code(passing_items()[:3]) == 1


# --------------------------------------------------------------------------- judge probe (S11G1-13)
PROBE_MODEL = "gpt-oss-120b-invented"


def _judging_factory(server):
    # The judging client exactly as ragas_inputs._make_judging_client builds it (ragas_inputs.py:842-854),
    # with a mock inner transport instead of the network.
    def factory(usage, guard):
        return pi_client.build_guarded_async_openai(
            base_url=pi_common.azure_v1_base_url(FAKE_ENDPOINT), api_key=FAKE_KEY, timeout=180.0,
            usage_log=usage, guard=guard, inner_transport=httpx.MockTransport(server), judging_usage=True,
        )
    return factory


def _probe_replies():
    k1_stmt = "The Vexmor plinth is polished with dravel wax."
    k2_stmt = "The gate of the Quindle yard was painted green by Orrin Tasp in one afternoon."
    return [
        ok(json.dumps({"statements": [k1_stmt]}), model=PROBE_MODEL, prompt=300, completion=40),
        ok(json.dumps({"statements": [{"statement": k1_stmt, "reason": "invented", "verdict": 1}]}),
           model=PROBE_MODEL, prompt=300, completion=40),
        ok(json.dumps({"statements": [k2_stmt]}), model=PROBE_MODEL, prompt=300, completion=40),
        ok(json.dumps({"statements": [{"statement": k2_stmt, "reason": "invented", "verdict": 0}]}),
           model=PROBE_MODEL, prompt=300, completion=40),
    ]


def _run_probe(tmp_path, monkeypatch, server, *, probe_judge="gpt-oss-120b"):
    pytest.importorskip("ragas")
    pytest.importorskip("instructor")

    def no_ledger(*a, **k):
        raise AssertionError("the judge probe must not use the cost ledger")

    monkeypatch.setattr(sc, "CostLedger", no_ledger)
    return sc.run_judge_probe(real=False, probe_judge=probe_judge, root=tmp_path / "probe",
                              lock_path=tmp_path / "paid.lock", judging_client_factory=_judging_factory(server),
                              now_fn=lambda: FIXED_NOW, allow_stub_for_test=True)


def test_j1_judge_probe_happy_path(tmp_path, monkeypatch):
    server = Server(*_probe_replies())
    code, doc, folder = _run_probe(tmp_path, monkeypatch, server)
    assert code == 0 and doc["exit_code"] == 0
    assert doc["schema"] == "s11g-judge-probe-v2"
    assert doc["probe_judge"] == "gpt-oss-120b" and doc["instructor_mode"] == "MD_JSON"
    assert doc["http_status_codes"] == [200, 200, 200, 200] and doc["returned_models"] == [PROBE_MODEL]
    k1, k2 = doc["rows"]
    assert (k1["id"], k1["score"], k1["score_finite"], k1["pass"], k1["error_class"]) == ("K1", 1.0, True, True, None)
    assert (k2["id"], k2["score"], k2["score_finite"], k2["pass"], k2["error_class"]) == ("K2", 0.0, True, True, None)
    assert doc["tokens"] == {"prompt": 1200, "completion": 160, "total": 1360}
    assert doc["cost_usd"] == "0.000276"   # (1200 x 0.15 + 160 x 0.60) / 1e6
    assert json.loads((folder / "judge_probe.json").read_text(encoding="utf-8")) == doc
    assert (folder / "usage.jsonl").exists()
    (line,) = sc.probe_summary_lines(doc)
    parts = line.split()
    keys = {p.split("=", 1)[0] for p in parts if "=" in p}
    assert "score" not in keys and "value" not in keys
    k1_idx, k2_idx = parts.index("K1"), parts.index("K2")
    assert parts[k1_idx:k1_idx + 3] == ["K1", "pass=yes", "score_finite=yes"]
    assert parts[k2_idx:k2_idx + 3] == ["K2", "pass=yes", "score_finite=yes"]
    assert "K1 pass=yes score_finite=yes" in line and "K2 pass=yes score_finite=yes" in line
    assert "1.0" not in line and "score=" not in line and FAKE_KEY not in line


def test_j2_judge_probe_400_rejected_parameter(tmp_path, monkeypatch):
    server = Server(err(400, code="unsupported_parameter"), err(400, code="unsupported_parameter"))
    code, doc, folder = _run_probe(tmp_path, monkeypatch, server)
    assert code == 1 and doc["http_status_codes"] == [400, 400] and len(server.requests) == 2
    for row in doc["rows"]:
        assert row["score_finite"] is False and row["pass"] is False
        assert row["error_class"] == "BadRequestError" and row["metric_error_type"] is not None
        assert row["error_message"] is not None and len(row["error_message"]) <= 300
        assert row["failed_attempts"] == []
    assert FAKE_KEY not in json.dumps(doc)


def test_j3_judge_probe_parameters_sent(tmp_path, monkeypatch):
    server = Server(*_probe_replies())
    _, doc, _ = _run_probe(tmp_path, monkeypatch, server)
    assert doc["judge_parameters"] == {"deployment": "gpt-oss-120b", "max_tokens": 8192,
                                       "temperature": 0.01, "top_p": 0.1}
    for body in server.bodies:
        assert body["model"] == "gpt-oss-120b"
        assert "response_format" not in body
        assert (body["max_tokens"], body["temperature"], body["top_p"]) == (8192, 0.01, 0.1)
