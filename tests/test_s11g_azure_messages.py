"""S11-G B2 (provisional GPT arm): AzureMessagesClient over a genuine openai.OpenAI on httpx.MockTransport.

Checks the JSON body sent (S11G1-06), the reply object returned (S11G1-07), retries, ledger and usage rows
(S11G1-08, B2-R3, B2-R4) and that the invented key never leaks (B2-R6). Invented words only; no network.
"""
from __future__ import annotations

import copy
from decimal import Decimal
import json
import logging
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
import openai
import pytest

from eval.s11 import answer as _answer  # noqa: F401  (inserts pageindex/ into sys.path, answer.py:15-16)
from eval.s11.ledger import USAGE_FIELDS, CapExceededError, CostLedger, UsageLogger, load_prices
from tests._netguard import block_network

import azure_messages as am
import pi_agent
import pi_client

REPO = Path(__file__).resolve().parents[1]
S11G_PRICES = REPO / "pageindex" / "pi_prices_s11g.yaml"
FAKE_ENDPOINT = "https://vexmor-res.openai.azure.com"
FAKE_KEY = "zq-invented-key-vexmor-7781"
MODEL_OK = "gpt-5-mini-2025-08-07"
RL_HEADERS = {
    "x-ratelimit-limit-tokens": "250000",
    "x-ratelimit-remaining-tokens": "249000",
    "x-ratelimit-limit-requests": "250",
    "x-ratelimit-remaining-requests": "249",
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", FAKE_ENDPOINT)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    block_network(monkeypatch, "s11g azure messages tests forbid network")


# --------------------------------------------------------------------------- scripted Azure server
class Server:
    """MockTransport handler: each outcome is an httpx.Response or a callable(request) that returns or raises."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        out = self.outcomes.pop(0)
        return out(request) if callable(out) else out

    @property
    def bodies(self) -> list[dict]:
        return [json.loads(r.content.decode("utf-8")) for r in self.requests]


def ok(content=None, calls=None, finish="stop", model=MODEL_OK, prompt=100, completion=20,
       cached=None, reasoning=None, refusal=None, headers=None, no_choices=False):
    msg = {"role": "assistant", "content": content, "refusal": refusal}
    if calls:
        msg["tool_calls"] = [
            {"id": cid, "type": "function", "function": {"name": name, "arguments": args}}
            for cid, name, args in calls
        ]
    usage = {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion}
    if cached is not None:
        usage["prompt_tokens_details"] = {"cached_tokens": cached}
    if reasoning is not None:
        usage["completion_tokens_details"] = {"reasoning_tokens": reasoning}
    data = {
        "id": "chatcmpl-vexmor", "object": "chat.completion", "created": 1, "model": model,
        "choices": [] if no_choices else [{"index": 0, "message": msg, "finish_reason": finish}],
        "usage": usage,
    }
    return httpx.Response(200, json=data, headers=headers or {})


def err(status, code="invented_code", headers=None):
    return httpx.Response(status, json={"error": {"code": code, "message": "invented failure vexmor"}},
                          headers=headers or {})


def raises(exc_cls):
    def handler(request):
        raise exc_cls("invented transport failure", request=request)  # httpx/_exceptions.py:112 RequestError(message, *, request)
    return handler


def make(tmp_path, server, *, lane="answer", cap=None, timeout=600.0, max_tokens=32000, sleep_fn=None):
    sleeps: list[float] = []
    sdk = am.make_azure_openai_sdk(timeout, http_client=httpx.Client(transport=httpx.MockTransport(server)))
    prices = load_prices(S11G_PRICES)
    ledger = CostLedger(tmp_path / "ledger.jsonl", prices=prices, cap_usd=cap)
    usage = UsageLogger(tmp_path / "usage.jsonl")
    client = am.azure_answer_client(sdk, ledger=ledger, usage_log=usage, lane=lane, timeout_s=timeout,
                                    default_max_tokens=max_tokens, sleep_fn=sleep_fn or sleeps.append)
    return NS(client=client, ledger=ledger, usage=usage, sleeps=sleeps, server=server, tmp=tmp_path)


def rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def usage_rows(env):
    return rows(env.tmp / "usage.jsonl")


def settles(env):
    return [r for r in rows(env.tmp / "ledger.jsonl") if r["event"] == "settle"]


def reserves(env):
    return [r for r in rows(env.tmp / "ledger.jsonl") if r["event"] == "reserve"]


def agent_kwargs(**over):
    kw = dict(
        model="gpt-5-mini", max_tokens=32000,
        system=[{"type": "text", "text": "Rules vexmor.", "cache_control": {"type": "ephemeral"}}],
        tools=pi_agent.TOOLS, tool_choice={"type": "auto"}, output_config={"effort": "medium"},
        messages=[{"role": "user", "content": "Question: vexmor?"}], timeout=600.0,
    )
    kw.update(over)
    return kw


def verifier_kwargs(**over):
    kw = dict(
        model="gpt-5-mini", max_tokens=16000, tools=[pi_agent.VERDICT_TOOL],
        tool_choice={"type": "tool", "name": "report_verdicts"}, output_config={"effort": "low"},
        messages=[{"role": "user", "content": "Check vexmor claims."}], timeout=180.0,
    )
    kw.update(over)
    return kw


VERDICT_ARGS = json.dumps({"verdicts": [{"claim_id": 1, "verdict": "supported", "evidence": "Vexmor", "reason": "ok"}]})


# =========================================================================== S11G1-06 request translation
def test_q1_q2_q3_q5_q6_q9_q10_agent_turn_body(tmp_path):
    tools_before = copy.deepcopy(pi_agent.TOOLS)
    env = make(tmp_path, Server(ok("Answer vexmor [p. 3].")))
    env.client.messages.create(**agent_kwargs(
        system=[{"type": "text", "text": "Rules vexmor."},
                {"type": "text", "text": "Doc zentha.", "cache_control": {"type": "ephemeral"}}]))
    req = env.server.requests[0]
    assert str(req.url) == f"{FAKE_ENDPOINT}/openai/v1/chat/completions"
    body = env.server.bodies[0]
    assert body == {
        "model": "gpt-5-mini",
        "max_completion_tokens": 32000,
        "reasoning_effort": "medium",
        "messages": [{"role": "system", "content": "Rules vexmor.\n\nDoc zentha."},
                     {"role": "user", "content": "Question: vexmor?"}],
        "tools": [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                    "parameters": t["input_schema"]}} for t in tools_before],
        "tool_choice": "auto",
    }
    raw = req.content.decode("utf-8")
    for absent in ("cache_control", "max_tokens\"", "output_config", "strict", "parallel_tool_calls",
                   "temperature", "top_p", "null"):
        assert absent not in raw
    assert pi_agent.TOOLS == tools_before


def test_q3b_no_effort_sends_no_reasoning_key(tmp_path):
    env = make(tmp_path, Server(ok("Answer vexmor.")))
    kw = agent_kwargs()
    kw.pop("output_config")
    env.client.messages.create(**kw)
    assert "reasoning_effort" not in env.server.bodies[0]


def test_q4_timeout_is_a_request_option_not_body(tmp_path):
    env = make(tmp_path, Server(ok("Answer vexmor.")), timeout=600.0)
    env.client.messages.create(**agent_kwargs(timeout=123.0))
    assert "timeout" not in env.server.bodies[0]
    assert env.server.requests[0].extensions["timeout"]["read"] == 123.0


def test_q7_q8_history_tool_results_and_assistant_blocks(tmp_path):
    env = make(tmp_path, Server(ok("Answer vexmor [p. 3].")))
    history = [
        {"role": "user", "content": "Question: vexmor?"},
        {"role": "assistant", "content": [
            am.TextBlock(text="Looking zentha."),
            am.ToolUseBlock(id="call_a", name="get_node", input={"node_id": "0007"}, raw_arguments='{"node_id": "0007"}'),
            am.ToolUseBlock(id="call_b", name="fetch_pages", input={"pages": "3"}, raw_arguments='{"pages":"3"}'),
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "call_a", "content": "node vexmor", "is_error": False},
            {"type": "tool_result", "tool_use_id": "call_b", "content": "Tool error: zentha", "is_error": True},
        ]},
    ]
    env.client.messages.create(**agent_kwargs(messages=history))
    msgs = env.server.bodies[0]["messages"]
    assert msgs[1:] == [
        {"role": "user", "content": "Question: vexmor?"},
        {"role": "assistant", "content": "Looking zentha.", "tool_calls": [
            {"id": "call_a", "type": "function", "function": {"name": "get_node", "arguments": '{"node_id": "0007"}'}},
            {"id": "call_b", "type": "function", "function": {"name": "fetch_pages", "arguments": '{"pages":"3"}'}},
        ]},
        {"role": "tool", "tool_call_id": "call_a", "content": "node vexmor"},
        {"role": "tool", "tool_call_id": "call_b", "content": "Tool error: zentha"},
    ]
    assert "is_error" not in env.server.requests[0].content.decode("utf-8")


def test_q8b_q8c_tool_only_assistant_gets_null_content_and_dict_blocks(tmp_path):
    env = make(tmp_path, Server(ok("Answer vexmor."), ok("Answer zentha.")))
    obj_history = [
        {"role": "user", "content": "Q vexmor?"},
        {"role": "assistant", "content": [
            am.ToolUseBlock(id="call_c", name="get_node", input={"node_id": "0001"}, raw_arguments='{"node_id":"0001"}')]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call_c", "content": "n"}]},
    ]
    dict_history = [
        {"role": "user", "content": "Q vexmor?"},
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": "call_c", "name": "get_node", "input": {"node_id": "0001"},
             "raw_arguments": '{"node_id":"0001"}'}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call_c", "content": "n"}]},
    ]
    env.client.messages.create(**agent_kwargs(messages=obj_history))
    env.client.messages.create(**agent_kwargs(messages=dict_history))
    a1, a2 = env.server.bodies[0]["messages"][2], env.server.bodies[1]["messages"][2]
    assert a1 == {"role": "assistant", "content": None, "tool_calls": [
        {"id": "call_c", "type": "function", "function": {"name": "get_node", "arguments": '{"node_id":"0001"}'}}]}
    assert a2 == a1


def test_q8d_dict_block_without_raw_arguments_uses_json_dumps(tmp_path):  # D5
    env = make(tmp_path, Server(ok("Answer vexmor.")))
    history = [
        {"role": "user", "content": "Q vexmor?"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "call_d", "name": "get_node", "input": {"node_id": "0002"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call_d", "content": "n"}]},
    ]
    env.client.messages.create(**agent_kwargs(messages=history))
    call = env.server.bodies[0]["messages"][2]["tool_calls"][0]
    assert call["function"]["arguments"] == json.dumps({"node_id": "0002"})


def test_q11_forced_verdict_body_is_strict_and_tool_constant_unchanged(tmp_path):
    verdict_before = copy.deepcopy(pi_agent.VERDICT_TOOL)
    env = make(tmp_path, Server(ok(calls=[("call_v", "report_verdicts", VERDICT_ARGS)], finish="stop")),
               lane="verifier", timeout=180.0, max_tokens=16000)
    env.client.messages.create(**verifier_kwargs())
    assert env.server.bodies[0] == {
        "model": "gpt-5-mini",
        "max_completion_tokens": 16000,
        "reasoning_effort": "low",
        "messages": [{"role": "user", "content": "Check vexmor claims."}],
        "tools": [{"type": "function", "function": {
            "name": "report_verdicts",
            "description": "Report one verdict per numbered claim.",
            "parameters": {
                "type": "object", "additionalProperties": False, "required": ["verdicts"],
                "properties": {"verdicts": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["claim_id", "verdict", "evidence", "reason"],
                    "properties": {
                        "claim_id": {"type": "integer"},
                        "verdict": {"type": "string", "enum": ["supported", "partially_supported", "unsupported",
                                                               "needs_citation", "no_factual_content"]},
                        "evidence": {"type": "string", "description": verdict_before["input_schema"]["properties"]
                                     ["verdicts"]["items"]["properties"]["evidence"]["description"]},
                        "reason": {"type": "string"}}}}}},
            "strict": True}}],
        "tool_choice": {"type": "function", "function": {"name": "report_verdicts"}},
        "parallel_tool_calls": False,
    }
    assert env.server.requests[0].extensions["timeout"]["read"] == 180.0
    assert pi_agent.VERDICT_TOOL == verdict_before
    assert "additionalProperties" not in json.dumps(pi_agent.VERDICT_TOOL)


def test_q12_forced_tool_that_cannot_be_strict_raises_before_any_call(tmp_path):
    env = make(tmp_path, Server())
    with pytest.raises(ValueError, match="max_depth"):
        env.client.messages.create(**agent_kwargs(tool_choice={"type": "tool", "name": "get_tree_overview"}))
    assert env.server.requests == []
    assert rows(tmp_path / "ledger.jsonl") == [] and usage_rows(env) == []


@pytest.mark.parametrize("bad", [{"temperature": 0.2}, {"top_p": 0.9}, {"metadata": {"k": "vexmor"}}])
def test_q13_q14_never_sent_and_unknown_kwargs_raise(tmp_path, bad):
    env = make(tmp_path, Server())
    name = next(iter(bad))
    with pytest.raises(ValueError, match=name):
        env.client.messages.create(**agent_kwargs(**bad))
    assert env.server.requests == [] and rows(tmp_path / "ledger.jsonl") == []


@pytest.mark.parametrize("messages,needle", [
    ([{"role": "user", "content": [{"type": "image", "source": {}}]}], "image"),
    ([{"role": "developer", "content": "zentha"}, {"role": "user", "content": "vexmor?"}], "developer"),
])
def test_q15_unknown_block_type_and_role_raise(tmp_path, messages, needle):
    env = make(tmp_path, Server())
    with pytest.raises(ValueError, match=needle):
        env.client.messages.create(**agent_kwargs(messages=messages))
    assert env.server.requests == []


def test_q16_messages_must_end_with_user(tmp_path):
    env = make(tmp_path, Server())
    with pytest.raises(ValueError, match="role='user'"):
        env.client.messages.create(**agent_kwargs(messages=[
            {"role": "user", "content": "vexmor?"}, {"role": "assistant", "content": "zentha"}]))
    assert env.server.requests == [] and rows(tmp_path / "ledger.jsonl") == []


# =========================================================================== S11G1-07 reply translation
def test_p1_text_reply_is_end_turn(tmp_path):
    env = make(tmp_path, Server(ok("Answer vexmor [p. 3].")))
    resp = env.client.messages.create(**agent_kwargs())
    assert [b.type for b in resp.content] == ["text"]
    assert resp.content[0].text == "Answer vexmor [p. 3]."
    assert resp.stop_reason == "end_turn" and resp.model == MODEL_OK


def test_p2_p3_tool_calls_become_tool_use_blocks_in_order(tmp_path):
    env = make(tmp_path, Server(
        ok(calls=[("call_1", "get_node", '{"node_id": "0003"}')], finish="tool_calls"),
        ok(calls=[("call_2", "get_node", '{"node_id":"0004"}'), ("call_3", "fetch_pages", '{"pages":"5-6"}')],
           finish="tool_calls"),
    ))
    one = env.client.messages.create(**agent_kwargs())
    assert one.stop_reason == "tool_use"
    b = one.content[0]
    assert (b.type, b.id, b.name, b.input, b.raw_arguments) == (
        "tool_use", "call_1", "get_node", {"node_id": "0003"}, '{"node_id": "0003"}')
    two = env.client.messages.create(**agent_kwargs())
    assert two.stop_reason == "tool_use"
    assert [(x.id, x.name, x.input) for x in two.content] == [
        ("call_2", "get_node", {"node_id": "0004"}), ("call_3", "fetch_pages", {"pages": "5-6"})]


def test_p4_invalid_or_non_object_arguments_give_input_none(tmp_path):
    env = make(tmp_path, Server(
        ok(calls=[("call_1", "get_node", "{node")], finish="tool_calls"),
        ok(calls=[("call_2", "get_node", "[1]")], finish="tool_calls"),
    ))
    r1 = env.client.messages.create(**agent_kwargs())
    assert r1.content[0].input is None and r1.content[0].raw_arguments == "{node"
    assert r1.stop_reason == "tool_use"
    assert env.client.stats["invalid_tool_json"] == 1
    r2 = env.client.messages.create(**agent_kwargs())
    assert r2.content[0].input is None
    assert env.client.stats["invalid_tool_json"] == 2


@pytest.mark.parametrize("kwargs,stop", [
    (dict(content="partial vexmor", calls=[("call_1", "get_node", '{"node_id":"0001"}')], finish="length"), "max_tokens"),
    (dict(content=None, finish="content_filter"), "refusal"),
    (dict(content="zentha", finish="stop", refusal="invented refusal"), "refusal"),
])
def test_p5_p6_length_before_tool_calls_and_refusals(tmp_path, kwargs, stop):
    env = make(tmp_path, Server(ok(**kwargs)))
    resp = env.client.messages.create(**agent_kwargs())
    assert resp.stop_reason == stop
    expected_status = "model_refusal" if stop == "refusal" else "ok"
    assert usage_rows(env)[-1]["status"] == expected_status


def test_p7_forced_verdict_with_finish_stop_is_tool_use(tmp_path):
    env = make(tmp_path, Server(ok(calls=[("call_v", "report_verdicts", VERDICT_ARGS)], finish="stop")),
               lane="verifier", max_tokens=16000)
    resp = env.client.messages.create(**verifier_kwargs())
    assert resp.stop_reason == "tool_use"
    assert resp.content[0].input["verdicts"][0]["verdict"] == "supported"
    assert env.client.stats["forced_calls"] == 1 and env.client.stats["forced_tool_missing"] == 0


def test_p8_forced_call_without_tool_call_counts_and_returns(tmp_path):
    env = make(tmp_path, Server(ok("no tool vexmor", finish="stop")), lane="verifier", max_tokens=16000)
    resp = env.client.messages.create(**verifier_kwargs())
    assert resp.stop_reason == "end_turn" and resp.content[0].text == "no tool vexmor"
    assert env.client.stats["forced_tool_missing"] == 1


@pytest.mark.parametrize("kwargs", [dict(content="vexmor", finish="function_call"), dict(no_choices=True)])
def test_p9_unmappable_reply_raises_after_settling_real_tokens(tmp_path, kwargs):
    env = make(tmp_path, Server(ok(prompt=100, completion=20, **kwargs)))
    with pytest.raises(am.AzureReplyError):
        env.client.messages.create(**agent_kwargs())
    assert len(env.server.requests) == 1 and env.sleeps == []
    (st,) = settles(env)
    assert st["status"] == "error" and st["retained"] is False
    assert st["actual_usd"] == pytest.approx(0.000065)   # 100*0.25/1M + 20*2.00/1M
    (row,) = usage_rows(env)
    assert row["status"] == "error" and row["error_type"] == "unexpected_finish_reason" and row["status_code"] == 200


def test_p10_usage_mapping_worked_example(tmp_path):
    env = make(tmp_path, Server(ok("vexmor", prompt=1000, cached=800, completion=300, reasoning=200)))
    resp = env.client.messages.create(**agent_kwargs())
    u = resp.usage
    assert (u.input_tokens, u.cache_read_input_tokens, u.cache_creation_input_tokens, u.output_tokens,
            u.output_tokens_details.thinking_tokens) == (200, 800, 0, 300, 200)
    assert pi_agent._extract_usage(resp)["thinking_tokens"] == 200
    (st,) = settles(env)
    assert st["actual_usd"] == pytest.approx(0.00067)
    (row,) = usage_rows(env)
    assert row["cost_usd"] == pytest.approx(0.00067)
    assert (row["provider"], row["lane"], row["effort"], row["thinking_tokens"]) == ("azure_openai", "answer", "medium", 200)
    assert (row["input_tokens"], row["cache_read_input_tokens"], row["output_tokens"]) == (200, 800, 300)


def test_p10b_usage_without_detail_objects(tmp_path):
    env = make(tmp_path, Server(ok("vexmor", prompt=100, completion=20)))
    u = env.client.messages.create(**agent_kwargs()).usage
    assert (u.input_tokens, u.cache_read_input_tokens, u.output_tokens_details.thinking_tokens) == (100, 0, None)


def test_p11_http_400_content_filter_is_an_empty_refusal(tmp_path):
    env = make(tmp_path, Server(err(400, code="content_filter")))
    resp = env.client.messages.create(**agent_kwargs())
    assert resp.content == [] and resp.stop_reason == "refusal" and resp.model is None
    u = resp.usage
    assert (u.input_tokens, u.output_tokens, u.cache_read_input_tokens, u.cache_creation_input_tokens) == (0, 0, 0, 0)
    assert len(env.server.requests) == 1 and env.sleeps == []
    (st,) = settles(env)
    assert st["actual_usd"] == 0.0 and st["retained"] is False
    (row,) = usage_rows(env)
    assert (row["status"], row["status_code"], row["error_type"]) == ("model_refusal", 400, "content_filter")


def test_p12_http_400_other_code_is_raised_unchanged(tmp_path):
    env = make(tmp_path, Server(err(400, code="invalid_value")))
    with pytest.raises(openai.BadRequestError) as info:
        env.client.messages.create(**agent_kwargs())
    assert info.value.code == "invalid_value" and info.value.status_code == 400
    assert len(env.server.requests) == 1 and env.sleeps == []
    (row,) = usage_rows(env)
    assert (row["status"], row["status_code"]) == ("error", 400)


@pytest.mark.parametrize("status,exc_cls", [(401, openai.AuthenticationError), (404, openai.NotFoundError)])
def test_p12b_other_4xx_raised_without_retry(tmp_path, status, exc_cls):
    env = make(tmp_path, Server(err(status)))
    with pytest.raises(exc_cls):
        env.client.messages.create(**agent_kwargs())
    assert len(env.server.requests) == 1 and env.sleeps == [] and env.client.retries == 0


def test_p13_p13b_model_guard(tmp_path):
    env = make(tmp_path, Server(ok("vexmor", model=MODEL_OK), ok("zentha", model="gpt-5-mini-2099-01-01")))
    assert env.client.messages.create(**agent_kwargs()).model == MODEL_OK
    with pytest.raises(pi_client.ExpectedModelMismatchError):
        env.client.messages.create(**agent_kwargs())
    assert len(env.server.requests) == 2 and env.sleeps == []
    st = settles(env)[-1]
    assert st["status"] == "model_version_changed" and st["actual_usd"] == pytest.approx(0.000065)
    row = usage_rows(env)[-1]
    assert (row["status"], row["model_returned"]) == ("model_version_changed", "gpt-5-mini-2099-01-01")
    assert row["cost_usd"] == pytest.approx(0.000065)


def test_p14_last_rate_limits_keeps_only_four_headers(tmp_path):
    env = make(tmp_path, Server(ok("vexmor", headers={**RL_HEADERS, "x-ms-region": "Vexmor East"}), ok("zentha")))
    env.client.messages.create(**agent_kwargs())
    assert env.client.last_rate_limits == {
        "x-ratelimit-limit-tokens": 250000, "x-ratelimit-remaining-tokens": 249000,
        "x-ratelimit-limit-requests": 250, "x-ratelimit-remaining-requests": 249,
    }
    env.client.messages.create(**agent_kwargs())
    assert env.client.last_rate_limits == {k: None for k in RL_HEADERS}
    for row in usage_rows(env):
        assert set(row) == set(USAGE_FIELDS)   # UsageLogger fields unchanged (B2 ruling 2)


# =========================================================================== S11G1-08 retries
@pytest.mark.parametrize("first,wait,after", [
    (err(408), 5.0, None),
    (err(429, headers={"retry-after": "7"}), 7.0, 7.0),
    (err(429, headers={"retry-after-ms": "1500"}), 1.5, 1.5),
    (err(429, headers={"retry-after": "120"}), 60.0, 120.0),
    (err(429), 5.0, None),
])
def test_r1_to_r5_status_retry_waits(tmp_path, first, wait, after):
    env = make(tmp_path, Server(first, ok("vexmor")))
    resp = env.client.messages.create(**agent_kwargs())
    assert resp.stop_reason == "end_turn"
    assert env.sleeps == [wait]
    assert len(reserves(env)) == 2 and len(settles(env)) == 2
    r1, r2 = usage_rows(env)
    assert (r1["status"], r1["retry_wait_s"], r1["retry_after_s"], r1["cost_usd"]) == ("error", wait, after, 0.0)
    assert (r2["status"], r2["attempt"]) == ("ok", 2)
    assert env.client.retries == 1 and env.client.stats["retries"] == 1


def test_r6_eight_failed_tries_then_raise(tmp_path):
    env = make(tmp_path, Server(*[err(503) for _ in range(8)]))
    with pytest.raises(openai.InternalServerError):
        env.client.messages.create(**agent_kwargs())
    assert env.sleeps == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0]
    assert len(env.server.requests) == 8 and len(reserves(env)) == 8
    assert [s["actual_usd"] for s in settles(env)] == [0.0] * 8
    rs = usage_rows(env)
    assert [r["status_code"] for r in rs] == [503] * 8
    assert [r["retry_wait_s"] for r in rs] == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0, None]
    assert env.client.retries == 7


def test_r7_four_5xx_then_success(tmp_path):
    env = make(tmp_path, Server(*[err(500) for _ in range(4)], ok("vexmor")))
    assert env.client.messages.create(**agent_kwargs()).stop_reason == "end_turn"
    assert env.sleeps == [5.0, 10.0, 20.0, 40.0] and len(usage_rows(env)) == 5


def test_r8_timeouts_keep_full_reservation_three_tries(tmp_path):
    env = make(tmp_path, Server(*[raises(httpx.ReadTimeout) for _ in range(3)]))
    with pytest.raises(openai.APITimeoutError):
        env.client.messages.create(**agent_kwargs())
    assert env.sleeps == [2.0, 4.0]
    sts = settles(env)
    assert len(sts) == 3
    for s in sts:
        assert s["retained"] is True and s["status"] == "timeout"
        assert s["actual_usd"] == s["reserved_usd"] > 0
    assert [r["status"] for r in usage_rows(env)] == ["timeout"] * 3


def test_r9_timeout_then_success(tmp_path):
    env = make(tmp_path, Server(raises(httpx.ReadTimeout), ok("vexmor")))
    assert env.client.messages.create(**agent_kwargs()).stop_reason == "end_turn"
    assert env.sleeps == [2.0]


def test_r10_connect_errors_settle_zero_ten_tries(tmp_path):
    env = make(tmp_path, Server(*[raises(httpx.ConnectError) for _ in range(10)]))
    with pytest.raises(openai.APIConnectionError) as info:
        env.client.messages.create(**agent_kwargs())
    assert not isinstance(info.value, openai.APITimeoutError)
    assert env.sleeps == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0, 60.0, 60.0]
    for s in settles(env):
        assert s["retained"] is False and s["actual_usd"] == 0.0
    assert [(r["status"], r["status_code"]) for r in usage_rows(env)] == [("error", None)] * 10


def test_r10b_read_error_keeps_reservation_then_success(tmp_path):
    env = make(tmp_path, Server(raises(httpx.ReadError), ok("vexmor")))
    assert env.client.messages.create(**agent_kwargs()).stop_reason == "end_turn"
    assert env.sleeps == [2.0]
    s1, s2 = settles(env)
    assert s1["retained"] is True and s1["status"] == "error" and s1["actual_usd"] == s1["reserved_usd"]
    assert s2["status"] == "ok"


def test_r11_cap_refusal_logs_row_and_sends_nothing(tmp_path):
    env = make(tmp_path, Server(ok("vexmor")), cap=Decimal("0.000001"))
    with pytest.raises(CapExceededError):
        env.client.messages.create(**agent_kwargs())
    assert env.server.requests == [] and reserves(env) == []
    (row,) = usage_rows(env)
    assert (row["status"], row["cost_usd"], row["provider"]) == ("cap_refused", 0.0, "azure_openai")


def test_r12_cap_refusal_on_second_try(tmp_path):
    holder = {}

    def sleep_and_fill(seconds):   # another call takes budget while this one waits
        holder["sleeps"].append(seconds)
        holder["ledger"].reserve(call_id="other-vexmor", lane="answer", model="gpt-5-mini", attempt=1,
                                 input_estimate=1, max_tokens=25000)

    holder["sleeps"] = []
    env = make(tmp_path, Server(err(429), ok("vexmor")), cap=Decimal("0.1"), sleep_fn=sleep_and_fill)
    holder["ledger"] = env.ledger
    with pytest.raises(CapExceededError):
        env.client.messages.create(**agent_kwargs())
    assert len(env.server.requests) == 1 and holder["sleeps"] == [5.0]
    assert [r["status"] for r in usage_rows(env)] == ["error", "cap_refused"]


def test_r13_separate_budgets_for_status_and_transport(tmp_path):  # D3
    env = make(tmp_path, Server(err(429), raises(httpx.ReadTimeout), ok("vexmor")))
    assert env.client.messages.create(**agent_kwargs()).stop_reason == "end_turn"
    assert env.sleeps == [5.0, 2.0]


def test_r14_http_200_with_invalid_json_keeps_reservation(tmp_path):  # B2-R3
    bad = httpx.Response(200, content=b"not json {vexmor", headers={"content-type": "application/json"})
    env = make(tmp_path, Server(bad))
    with pytest.raises(ValueError):
        env.client.messages.create(**agent_kwargs())
    assert len(env.server.requests) == 1 and env.sleeps == []
    (st,) = settles(env)
    assert st["retained"] is True and st["status"] == "error" and st["actual_usd"] == st["reserved_usd"]
    (row,) = usage_rows(env)
    assert (row["status"], row["status_code"]) == ("error", 200)
    assert env.ledger.open_reservation_ids() == []


def test_r15_http_200_without_usage_keeps_reservation(tmp_path):  # B2-R8
    data = json.loads(ok("Vexmor reply.").content)
    del data["usage"]
    env = make(tmp_path, Server(httpx.Response(200, json=data)))
    with pytest.raises(am.AzureReplyError, match="without usage"):
        env.client.messages.create(**agent_kwargs())
    assert len(env.server.requests) == 1 and env.sleeps == []
    (st,) = settles(env)
    assert st["retained"] is True and st["status"] == "error" and st["actual_usd"] == st["reserved_usd"]
    (row,) = usage_rows(env)
    assert (row["status"], row["status_code"], row["error_type"]) == ("error", 200, "AzureReplyError")
    assert env.ledger.open_reservation_ids() == []


def test_r16_cached_above_prompt_gives_input_zero_and_one_warning(tmp_path, caplog):  # B2-R10
    caplog.set_level(logging.WARNING, logger="pageindex.azure_messages")
    env = make(tmp_path, Server(ok("Vexmor reply.", prompt=100, completion=20, cached=150)))
    u = env.client.messages.create(**agent_kwargs()).usage
    assert (u.input_tokens, u.cache_read_input_tokens, u.output_tokens) == (0, 150, 20)
    warns = [r for r in caplog.records if r.name == "pageindex.azure_messages" and r.levelno == logging.WARNING]
    assert len(warns) == 1 and "clamped" in warns[0].getMessage()
    (st,) = settles(env)
    assert (st["input_tokens"], st["cache_read_input_tokens"], st["retained"]) == (0, 150, False)
    # (150 x 0.025 + 20 x 2.00) / 1e6
    assert Decimal(str(st["actual_usd"])) == Decimal("0.00004375")


# =========================================================================== B2-R6 key secrecy
def test_invented_key_never_in_logs_ledger_usage_or_errors(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    for name in ("openai", "httpx", "pageindex.azure_messages"):
        caplog.set_level(logging.DEBUG, logger=name)
    texts: list[str] = []
    cases = [
        [err(401)],
        [err(429) for _ in range(8)],
        [raises(httpx.ConnectError) for _ in range(10)],
    ]
    servers = []
    for i, outcomes in enumerate(cases):
        sub = tmp_path / f"case{i}"
        sub.mkdir()
        server = Server(*outcomes)
        servers.append(server)
        env = make(sub, server)
        with pytest.raises(openai.OpenAIError) as info:
            env.client.messages.create(**agent_kwargs())
        texts += [str(info.value), repr(info.value), str(info.value.__cause__)]
        texts += [(sub / "usage.jsonl").read_text(encoding="utf-8"), (sub / "ledger.jsonl").read_text(encoding="utf-8")]
    assert servers[0].requests[0].headers["authorization"] == f"Bearer {FAKE_KEY}"   # the key was really sent
    texts.append(caplog.text)
    for text in texts:
        assert FAKE_KEY not in text
