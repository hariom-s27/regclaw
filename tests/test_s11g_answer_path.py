"""S11-G B2 (provisional GPT arm): run_agent, run_pi_answer, run_hy_answer and run_wd_answer with the S11-G
settings on scripted Azure Chat Completions replies (genuine openai.OpenAI on httpx.MockTransport), and proof
that default settings never build AzureMessagesClient. Invented words only; no network; files in tmp_path.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
import pytest

from eval.s11 import answer  # inserts pageindex/ into sys.path (answer.py:15-16)
from eval.s11.ledger import CostLedger, UsageLogger, load_prices
from tests._netguard import block_network
from tests.test_s11g_azure_messages import FAKE_ENDPOINT, FAKE_KEY, MODEL_OK, Server, err, ok, rows

import azure_messages as am
import pi_agent
import pi_common

REPO = Path(__file__).resolve().parents[1]
S11G_SETTINGS = REPO / "pageindex" / "pi_settings_s11g.yaml"
S11G_PRICES = REPO / "pageindex" / "pi_prices_s11g.yaml"
RULES = "Rules vexmor: cite pages as [p. N]."
PAGE2 = "Vexmor storage note."
PAGE3 = "Vexmor storage shall be at 4 C."
TREE = {"structure": [{"node_id": "0001", "title": "Vexmor scope", "start_index": 1, "end_index": 3}]}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", FAKE_ENDPOINT)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    block_network(monkeypatch, "s11g answer path tests forbid network")
    # invented rules text: the frozen rules file is never read here
    monkeypatch.setattr(answer, "load_answer_rules", lambda *a, **k: RULES)
    monkeypatch.setattr(pi_agent, "load_answer_rules", lambda *a, **k: RULES)


@pytest.fixture
def s11g():
    s = pi_common.load_settings(S11G_SETTINGS)
    assert s.answer_provider == "azure_openai"
    return s


def _books(tmp_path, prices=True):
    ledger = CostLedger(tmp_path / "ledger.jsonl", prices=load_prices(S11G_PRICES)) if prices \
        else CostLedger(tmp_path / "ledger.jsonl")
    return ledger, UsageLogger(tmp_path / "usage.jsonl")


def _sdk(server, timeout_s):
    return am.make_azure_openai_sdk(timeout_s, http_client=httpx.Client(transport=httpx.MockTransport(server)))


def _route_pi_sdk(monkeypatch, server):
    """answer_question builds its own SDK clients: route them to the scripted server; record their timeouts."""
    real = am.make_azure_openai_sdk
    built: list[float] = []

    def fake(timeout_s, **kw):
        built.append(timeout_s)
        return real(timeout_s, http_client=httpx.Client(transport=httpx.MockTransport(server)))

    monkeypatch.setattr(am, "make_azure_openai_sdk", fake)
    return built


def _patch_pi_io(monkeypatch, pages):
    rec = NS(title="Vexmor Guide", version="2031", page_count=9, doc_description="Invented guide",
             doc_id="vexmor@2031", pdf_path="vexmor.pdf", tree_path="tree.json")
    monkeypatch.setattr(pi_agent, "resolve_edition", lambda *a: rec)
    monkeypatch.setattr(pi_agent, "load_manifest", lambda s: None)
    monkeypatch.setattr(pi_agent, "load_tree", lambda p: TREE)
    monkeypatch.setattr(pi_agent, "fetch_pages", lambda path, req: {p: pages[p] for p in req if p in pages})
    return rec


def _verdicts(*items):
    return json.dumps({"verdicts": [{"claim_id": i, "verdict": v, "evidence": e, "reason": "invented"}
                                    for i, v, e in items]})


def _usage_rows(tmp_path):
    return rows(tmp_path / "usage.jsonl")


# --------------------------------------------------------------------------- run_agent
def test_ap1_run_agent_two_turn_tool_loop(tmp_path, monkeypatch, s11g):
    rec = _patch_pi_io(monkeypatch, {3: PAGE3})
    server = Server(
        ok(calls=[("call_1", "get_node", '{"node_id": "0001"}')], finish="tool_calls"),
        ok("Vexmor storage is at 4 C [p. 3]."),
    )
    ledger, usage = _books(tmp_path)
    client = am.azure_answer_client(_sdk(server, s11g.agent_timeout_s), ledger=ledger, usage_log=usage, lane="agent",
                                    timeout_s=s11g.agent_timeout_s, default_max_tokens=s11g.agent_max_tokens)
    sess = pi_agent.Session(rec=rec, tree=TREE, nodes=pi_agent.node_map(TREE["structure"]), s=s11g)
    text, history, use = pi_agent.run_agent(client, sess, "Vexmor question?")
    assert text == "Vexmor storage is at 4 C [p. 3]."
    assert sess.failure is None and use["turns"] == 2
    b1, b2 = server.bodies
    assert (b1["model"], b1["reasoning_effort"], b1["max_completion_tokens"]) == ("gpt-5-mini", "medium", s11g.agent_max_tokens)
    assert [m["role"] for m in b2["messages"]] == ["system", "user", "assistant", "tool"]
    assert b2["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"node_id": "0001"}'
    assert b2["messages"][3]["tool_call_id"] == "call_1"
    assert sess.agent_models == [MODEL_OK, MODEL_OK]


def test_ap2_two_parallel_tool_calls_in_one_reply(tmp_path, monkeypatch, s11g):
    rec = _patch_pi_io(monkeypatch, {3: PAGE3})
    server = Server(
        ok(calls=[("call_1", "get_node", '{"node_id":"0001"}'), ("call_2", "fetch_pages", '{"pages":"3"}')],
           finish="tool_calls"),
        ok("Vexmor storage is at 4 C [p. 3]."),
    )
    ledger, usage = _books(tmp_path)
    client = am.azure_answer_client(_sdk(server, s11g.agent_timeout_s), ledger=ledger, usage_log=usage, lane="agent",
                                    timeout_s=s11g.agent_timeout_s, default_max_tokens=s11g.agent_max_tokens)
    sess = pi_agent.Session(rec=rec, tree=TREE, nodes=pi_agent.node_map(TREE["structure"]), s=s11g)
    pi_agent.run_agent(client, sess, "Vexmor question?")
    msgs = server.bodies[1]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "tool", "tool"]
    assert [m["tool_call_id"] for m in msgs if m["role"] == "tool"] == ["call_1", "call_2"]
    assert sorted(sess.fetched) == [3]


# --------------------------------------------------------------------------- HY / WD
def test_ap3_hy_forced_verdict_with_finish_stop_is_checked(tmp_path, s11g):
    server = Server(
        ok("Vexmor storage is at 4 C [p. 3]."),
        ok(calls=[("call_v", "report_verdicts", _verdicts((1, "supported", PAGE3)))], finish="stop"),
    )
    ledger, usage = _books(tmp_path)
    r = answer.run_hy_answer("vx-3", "Vexmor storage?", {3: PAGE3}, s=s11g, ledger=ledger, usage_log=usage,
                             sdk_client=_sdk(server, s11g.agent_timeout_s))
    assert (r["status"], r["check_status"], r["repaired"]) == ("ok", "checked", False)
    assert r["model_returned"] == MODEL_OK and r["verifier_model_returned"] == MODEL_OK
    vb = server.bodies[1]
    assert vb["tool_choice"] == {"type": "function", "function": {"name": "report_verdicts"}}
    assert vb["parallel_tool_calls"] is False and vb["tools"][0]["function"]["strict"] is True
    assert (vb["reasoning_effort"], vb["max_completion_tokens"]) == ("low", s11g.verifier_max_tokens)
    assert server.requests[1].extensions["timeout"]["read"] == s11g.verifier_timeout_s
    urows = _usage_rows(tmp_path)
    assert [x["lane"] for x in urows] == ["answer", "verifier"]
    assert {x["provider"] for x in urows} == {"azure_openai"}


def test_ap4_wd_one_repair_round(tmp_path, s11g):
    all_pages = {1: "Vexmor intro.", 3: PAGE3}
    server = Server(
        ok("Vexmor storage is at 9 C [p. 3]."),
        ok(calls=[("call_v1", "report_verdicts", _verdicts((1, "unsupported", "")))], finish="stop"),
        ok("Vexmor storage is at 4 C [p. 3]."),
        ok(calls=[("call_v2", "report_verdicts", _verdicts((1, "supported", PAGE3)))], finish="stop"),
    )
    ledger, usage = _books(tmp_path)
    r = answer.run_wd_answer("vx-4", "Vexmor storage?", all_pages, s=s11g, ledger=ledger, usage_log=usage,
                             sdk_client=_sdk(server, s11g.agent_timeout_s))
    assert (r["status"], r["check_status"], r["repaired"]) == ("ok", "checked", True)
    assert r["answer"] == "Vexmor storage is at 4 C [p. 3]."
    assert r["answer_pre_repair"] == "Vexmor storage is at 9 C [p. 3]."
    repair = server.bodies[2]["messages"]
    assert [m["role"] for m in repair] == ["system", "user", "assistant", "user"]
    assert repair[0]["content"] == RULES + "\n\n" + answer.format_page_blocks(all_pages)
    assert repair[2] == {"role": "assistant", "content": "Vexmor storage is at 9 C [p. 3]."}
    assert repair[3]["content"].startswith("Citation check failed")


def test_ap6_hy_cut_off_reply_fails_without_verifier(tmp_path, s11g):
    server = Server(ok("partial vexmor", finish="length"))
    ledger, usage = _books(tmp_path)
    r = answer.run_hy_answer("vx-6", "Vexmor?", {3: PAGE3}, s=s11g, ledger=ledger, usage_log=usage,
                             sdk_client=_sdk(server, s11g.agent_timeout_s))
    assert (r["status"], r["stop_reason"], r["check_status"]) == ("failed:max_tokens", "max_tokens", "check_skipped_failed")
    assert len(server.requests) == 1 and r["verifier_model_returned"] is None


def test_ap9_verifier_content_filter_gives_normal_failed_record(tmp_path, s11g):  # B2-R5
    server = Server(ok("Vexmor storage is at 4 C [p. 3]."), err(400, code="content_filter"))
    ledger, usage = _books(tmp_path)
    r = answer.run_hy_answer("vx-9", "Vexmor storage?", {3: PAGE3}, s=s11g, ledger=ledger, usage_log=usage,
                             sdk_client=_sdk(server, s11g.agent_timeout_s))
    assert (r["status"], r["check_status"], r["stop_reason"]) == ("model_refusal", "verifier_refusal", "refusal")
    assert r["answer"] == "" and r["verifier_model_returned"] is None
    assert len(server.requests) == 2
    vrow = _usage_rows(tmp_path)[-1]
    assert (vrow["lane"], vrow["status"], vrow["status_code"]) == ("verifier", "model_refusal", 400)


# --------------------------------------------------------------------------- PI
def test_ap5_pi_refusal_answer_skips_verifier(tmp_path, monkeypatch, s11g):
    _patch_pi_io(monkeypatch, {3: PAGE3})
    server = Server(
        ok(calls=[("call_1", "fetch_pages", '{"pages":"3"}')], finish="tool_calls"),
        ok("The guideline does not state this."),
    )
    built = _route_pi_sdk(monkeypatch, server)
    ledger, usage = _books(tmp_path)
    r = answer.run_pi_answer("vx-5", "Vexmor?", family="vexmor", s=s11g, ledger=ledger, usage_log=usage)
    assert (r["status"], r["check_status"], r["refusal"]) == ("ok", "check_skipped_refusal", True)
    assert r["verifier_model_returned"] is None
    assert len(server.requests) == 2
    assert built == [s11g.agent_timeout_s]   # the verifier client is never built


def test_ap8_pi_tool_loop_repair_and_second_check(tmp_path, monkeypatch, s11g):  # B2-R5
    _patch_pi_io(monkeypatch, {2: PAGE2, 3: PAGE3})
    server = Server(
        ok(calls=[("call_1", "fetch_pages", '{"pages":"2"}')], finish="tool_calls"),
        ok("Vexmor storage is at 4 C [p. 2]."),
        ok(calls=[("call_v1", "report_verdicts", _verdicts((1, "unsupported", "")))], finish="stop"),
        ok(calls=[("call_2", "fetch_pages", '{"pages":"3"}')], finish="tool_calls"),
        ok("Vexmor storage is at 4 C [p. 3]."),
        ok(calls=[("call_v2", "report_verdicts", _verdicts((1, "supported", PAGE3)))], finish="stop"),
    )
    built = _route_pi_sdk(monkeypatch, server)
    ledger, usage = _books(tmp_path)
    r = answer.run_pi_answer("vx-8", "Vexmor storage?", family="vexmor", s=s11g, ledger=ledger, usage_log=usage)
    assert (r["status"], r["check_status"], r["repaired"]) == ("ok", "checked", True)
    assert r["answer"] == "Vexmor storage is at 4 C [p. 3]."
    assert r["pages_given"] == [2, 3]
    assert r["model_returned"] == MODEL_OK and r["verifier_model_returned"] == MODEL_OK
    assert built == [s11g.agent_timeout_s, s11g.verifier_timeout_s]
    assert len(server.requests) == 6
    last_agent = server.bodies[4]["messages"]
    assert [m["role"] for m in last_agent] == [
        "system", "user", "assistant", "tool", "assistant", "user", "assistant", "tool"]
    call_ids = [c["id"] for m in last_agent if m["role"] == "assistant" for c in m.get("tool_calls", [])]
    tool_ids = [m["tool_call_id"] for m in last_agent if m["role"] == "tool"]
    assert call_ids == tool_ids == ["call_1", "call_2"]
    assert last_agent[4] == {"role": "assistant", "content": "Vexmor storage is at 4 C [p. 2]."}
    assert last_agent[5]["content"].startswith("Citation check failed")
    urows = _usage_rows(tmp_path)
    assert [x["lane"] for x in urows] == ["agent", "agent", "verifier", "agent", "agent", "verifier"]
    assert {x["provider"] for x in urows} == {"azure_openai"}
    assert ledger.open_reservation_ids() == []


# --------------------------------------------------------------------------- B2-R9 tool argument types
@pytest.mark.parametrize("name,args", [("fetch_pages", {"pages": 5}), ("get_tree_overview", {"max_depth": None})])
def test_ap10_wrong_argument_type_is_a_tool_error_on_azure_arm(s11g, name, args):  # B2-R9
    rec = NS(title="Vexmor Guide", version="2031", page_count=9, doc_description="", pdf_path="vexmor.pdf")
    sess = pi_agent.Session(rec=rec, tree=TREE, nodes=pi_agent.node_map(TREE["structure"]), s=s11g)
    text, is_error = pi_agent._run_tool(sess, name, args)
    assert is_error is True and text.startswith("Tool error: ")
    assert sess.fetched == {}


@pytest.mark.parametrize("name,args", [("fetch_pages", {"pages": 5}), ("get_tree_overview", {"max_depth": None})])
def test_ap11_wrong_argument_type_still_raises_on_default_path(name, args):  # B2-R9 option (b)
    s = pi_common.Settings()
    rec = NS(title="Vexmor Guide", version="2031", page_count=9, doc_description="", pdf_path="vexmor.pdf")
    sess = pi_agent.Session(rec=rec, tree=TREE, nodes=pi_agent.node_map(TREE["structure"]), s=s)
    with pytest.raises(TypeError):
        pi_agent._run_tool(sess, name, args)


# --------------------------------------------------------------------------- default settings
class _ScriptedAnthropic:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.messages = NS(create=self.create)

    def create(self, **kw):
        return self.responses.pop(0)


def _a_usage():
    return NS(input_tokens=20, output_tokens=10, cache_read_input_tokens=0, cache_creation_input_tokens=0,
              output_tokens_details=None)


def _a_text(t):
    return NS(content=[NS(type="text", text=t)], stop_reason="end_turn", model="claude-sonnet-5-5", usage=_a_usage())


def _a_tool(name, args):
    return NS(content=[NS(type="tool_use", name=name, input=args, id="t1")], stop_reason="tool_use",
              model="claude-sonnet-5-5", usage=_a_usage())


def _a_verdicts(*items):
    return NS(content=[NS(type="tool_use", input={"verdicts": list(items)})], stop_reason="tool_use",
              model="claude-haiku-5-5", usage=_a_usage())


def test_ap7_default_settings_never_build_azure_client(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("Azure answer client built on the default path")

    monkeypatch.setattr(am.AzureMessagesClient, "__init__", boom)
    monkeypatch.setattr(am, "make_azure_openai_sdk", boom)
    monkeypatch.setattr(am, "azure_answer_client", boom)
    s = pi_common.Settings()
    assert s.answer_provider == "anthropic"
    ledger, usage = _books(tmp_path, prices=False)
    supported = {"claim_id": 1, "verdict": "supported", "evidence": PAGE3, "reason": "ok"}

    hy = _ScriptedAnthropic(_a_text("Vexmor storage is at 4 C [p. 3]."), _a_verdicts(supported))
    r_hy = answer.run_hy_answer("vx-7", "Vexmor?", {3: PAGE3}, s=s, ledger=ledger, usage_log=usage, sdk_client=hy)
    assert (r_hy["status"], r_hy["check_status"]) == ("ok", "checked")

    _patch_pi_io(monkeypatch, {3: PAGE3})
    pi = _ScriptedAnthropic(_a_tool("fetch_pages", {"pages": "3"}), _a_text("Vexmor storage is at 4 C [p. 3]."),
                            _a_verdicts(supported))
    inits = []
    monkeypatch.setattr(pi_agent.anthropic, "Anthropic", lambda **kw: inits.append(kw) or pi)
    r_pi = answer.run_pi_answer("vx-7", "Vexmor?", family="vexmor", s=s, ledger=ledger, usage_log=usage)
    assert (r_pi["status"], r_pi["check_status"]) == ("ok", "checked")
    assert inits == [{"max_retries": 0, "timeout": s.agent_timeout_s}, {"max_retries": 0, "timeout": s.verifier_timeout_s}]
    assert {x["provider"] for x in _usage_rows(tmp_path)} == {"anthropic"}
