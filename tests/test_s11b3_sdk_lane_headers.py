"""Offline tests for S11b3 V2-04b on the SDK lane (AnthropicRetryClient): rate-limit headers on success
(R-02: real SDK through messages.with_raw_response, httpx2.MockTransport) and on errors; fakes without
with_raw_response keep the plain call and log null fields. No network (netguard on)."""
import importlib
import json
from pathlib import Path
from types import SimpleNamespace as NS

import anthropic
import httpx2
import pytest

import _netguard
from eval.s11.ledger import CostLedger, USAGE_FIELDS, UsageLogger

ROOT = Path(__file__).resolve().parents[1]

RL_HEADERS = {
    "anthropic-ratelimit-requests-limit": "50",
    "anthropic-ratelimit-requests-remaining": "49",
    "anthropic-ratelimit-input-tokens-limit": "30000",
    "anthropic-ratelimit-input-tokens-remaining": "29000",
    "anthropic-ratelimit-output-tokens-limit": "8000",
    "anthropic-ratelimit-output-tokens-remaining": "7999",
}
RL_FIELDS = {
    "ratelimit_requests_limit": 50,
    "ratelimit_requests_remaining": 49,
    "ratelimit_input_tokens_limit": 30000,
    "ratelimit_input_tokens_remaining": 29000,
    "ratelimit_output_tokens_limit": 8000,
    "ratelimit_output_tokens_remaining": 7999,
}
NULL_RL = {**{k: None for k in RL_FIELDS}, "retry_after_s": None}
MSG_JSON = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-sonnet-5-5",
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "content": [{"type": "text", "text": "Quolvex brindle."}],
    "usage": {"input_tokens": 12, "output_tokens": 8},
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    _netguard.block_network(monkeypatch, "s11b3 sdk lane tests forbid network")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "pageindex"))
    return importlib.import_module("pi_client")


def _rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _real_sdk(handler, timeout_s=600.0):
    """Build the SDK client exactly as our code does: anthropic.Anthropic(max_retries=0, timeout=<setting float>)
    (pageindex/pi_agent.py:697, :716; eval/s11/answer.py:202, :249; eval/s11/precount.py:119), plus a fake key
    and an offline MockTransport http_client (test only)."""
    return anthropic.Anthropic(
        api_key="test-key-not-real",
        max_retries=0,
        timeout=timeout_s,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
    )


def _wrap(client, sdk, tmp_path, sleeps, lane="agent"):
    return client.AnthropicRetryClient(
        sdk,
        ledger=CostLedger(tmp_path / "ledger.jsonl"),
        usage_log=UsageLogger(tmp_path / "usage.jsonl"),
        lane=lane,
        timeout_s=600.0,
        sleep_fn=sleeps.append,
    )


def test_success_headers_via_raw_response_real_sdk(client, tmp_path):
    calls = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls.append(request.url.path)
        return httpx2.Response(200, json=MSG_JSON, headers=RL_HEADERS)

    wrapped = _wrap(client, _real_sdk(handler), tmp_path, [])
    resp = wrapped.messages.create(
        model="claude-sonnet-5-5", max_tokens=32000, messages=[{"role": "user", "content": "Pexilorn?"}]
    )
    assert isinstance(resp, anthropic.types.Message)  # .parse() gives the same Message type
    assert resp.stop_reason == "end_turn" and resp.model == "claude-sonnet-5-5"
    assert calls == ["/v1/messages"]
    row = _rows(tmp_path / "usage.jsonl")[0]
    assert tuple(row.keys()) == USAGE_FIELDS
    assert {k: row[k] for k in RL_FIELDS} == RL_FIELDS
    assert row["retry_after_s"] is None and row["retry_wait_s"] is None
    assert row["status_code"] == 200 and row["input_tokens"] == 12


def test_error_headers_real_sdk_429_then_ok(client, tmp_path):
    replies = [
        httpx2.Response(
            429,
            json={"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}},
            headers={**RL_HEADERS, "retry-after": "7"},
        ),
        httpx2.Response(200, json=MSG_JSON),
    ]

    def handler(request: httpx2.Request) -> httpx2.Response:
        return replies.pop(0)

    sleeps = []
    wrapped = _wrap(client, _real_sdk(handler), tmp_path, sleeps)
    wrapped.messages.create(model="claude-sonnet-5-5", max_tokens=1000, messages=[{"role": "user", "content": "Q"}])
    assert sleeps == [2.0]  # SDK-lane retry schedule unchanged (V2-04a applies to the tree lane only)
    rows = _rows(tmp_path / "usage.jsonl")
    assert [r["status_code"] for r in rows] == [429, 200]
    assert {k: rows[0][k] for k in RL_FIELDS} == RL_FIELDS
    assert rows[0]["retry_after_s"] == 7.0
    assert {k: rows[1][k] for k in NULL_RL} == NULL_RL  # second reply had no rate-limit headers


class _ScriptedSDK:
    """Fake without with_raw_response: plain create path, headers unavailable on success."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.messages = NS(create=self.create)

    def create(self, **kw):
        item = self.outcomes.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def _ok_ns():
    return NS(
        model="claude-haiku-5-5",
        stop_reason="end_turn",
        content=[NS(type="text", text="Snorvik.")],
        usage=NS(input_tokens=5, output_tokens=3, cache_read_input_tokens=0, cache_creation_input_tokens=0),
    )


def test_status_error_headers_with_fake_sdk_and_null_on_plain_success(client, tmp_path):
    # anthropic/_exceptions.py:81 APIStatusError(message, *, response: httpx2.Response, body)
    err = anthropic.RateLimitError(
        "rate",
        response=httpx2.Response(
            429,
            headers={**RL_HEADERS, "retry-after": "7"},
            request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"),
        ),
        body=None,
    )
    sleeps = []
    wrapped = _wrap(client, _ScriptedSDK([err, _ok_ns()]), tmp_path, sleeps, lane="verifier")
    wrapped.messages.create(model="claude-haiku-5-5", max_tokens=500, messages=[{"role": "user", "content": "x"}])
    rows = _rows(tmp_path / "usage.jsonl")
    assert sleeps == [2.0]
    assert {k: rows[0][k] for k in RL_FIELDS} == RL_FIELDS and rows[0]["retry_after_s"] == 7.0
    assert {k: rows[1][k] for k in NULL_RL} == NULL_RL
    assert all(tuple(r.keys()) == USAGE_FIELDS for r in rows)


def test_connection_error_logs_null_headers(client, tmp_path):
    err = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    wrapped = _wrap(client, _ScriptedSDK([err, _ok_ns()]), tmp_path, [])
    wrapped.messages.create(model="claude-haiku-5-5", max_tokens=500, messages=[{"role": "user", "content": "x"}])
    row = _rows(tmp_path / "usage.jsonl")[0]
    assert row["status"] == "error" and {k: row[k] for k in NULL_RL} == NULL_RL


def test_real_construction_does_not_raise_for_32000_and_16000(client, tmp_path, monkeypatch):
    """F-02: anthropic 1.14.0 raises "Streaming is required ..." only when stream is off, no per-call timeout is
    given AND the client timeout is the SDK's DEFAULT_TIMEOUT object (resources/messages/messages.py:1017-1020 ->
    _base_client.py:854-863: 3600*max_tokens/128000 > 600). Our clients pass a float client timeout from the
    settings, so that condition is false for 32000 (Sonnet answer/agent) and 16000 (Haiku verifier), with or
    without the per-call timeout our callers also pass (pi_agent.py:319, :462; answer.py:140, :160)."""
    monkeypatch.syspath_prepend(str(ROOT / "pageindex"))
    s = importlib.import_module("pi_common").Settings()
    assert (s.agent_max_tokens, s.verifier_max_tokens) == (32000, 16000)
    assert (s.agent_timeout_s, s.verifier_timeout_s) == (600.0, 180.0)
    sent = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content.decode("utf-8"))["max_tokens"])
        return httpx2.Response(200, json=MSG_JSON)

    cases = [
        (s.agent_timeout_s, s.agent_model, s.agent_max_tokens, "agent"),
        (s.verifier_timeout_s, s.verifier_model, s.verifier_max_tokens, "verifier"),
    ]
    for timeout_s, model, max_tokens, lane in cases:
        wrapped = _wrap(client, _real_sdk(handler, timeout_s), tmp_path / lane, [], lane=lane)
        msgs = [{"role": "user", "content": "Pexilorn?"}]
        wrapped.messages.create(model=model, max_tokens=max_tokens, messages=msgs)  # client float timeout only
        wrapped.messages.create(model=model, max_tokens=max_tokens, messages=msgs, timeout=timeout_s)  # + per call
    assert sent == [32000, 32000, 16000, 16000]

    # Control: the SDK's default client timeout would raise for 32000 before any request is sent.
    default_sdk = anthropic.Anthropic(
        api_key="test-key-not-real",
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
    )
    with pytest.raises(ValueError, match="Streaming is required"):
        default_sdk.messages.create(model=s.agent_model, max_tokens=32000, messages=[{"role": "user", "content": "Q"}])
    assert len(sent) == 4


def test_count_tokens_headers_via_raw_response(client, tmp_path):
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/v1/messages/count_tokens"
        return httpx2.Response(200, json={"input_tokens": 1234}, headers=RL_HEADERS)

    wrapped = _wrap(client, _real_sdk(handler), tmp_path, [], lane="count_tokens")
    res = wrapped.messages.count_tokens(model="claude-sonnet-5-5", messages=[{"role": "user", "content": "Q"}])
    assert res.input_tokens == 1234
    row = _rows(tmp_path / "usage.jsonl")[0]
    assert row["lane"] == "count_tokens" and row["cost_usd"] == 0.0
    assert {k: row[k] for k in RL_FIELDS} == RL_FIELDS
    assert not (tmp_path / "ledger.jsonl").exists()
