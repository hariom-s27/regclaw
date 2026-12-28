"""S11G5 (provisional GPT arm): retry rules for AzureMessagesClient (S11G5-02 to S11G5-06, NEW b).

Offline tests on fakes only: genuine openai.OpenAI on httpx.MockTransport (reusing helpers from
tests/test_s11g_azure_messages.py) plus a fake SDK object for missing/deeper/__context__ causes.
No network, no real waiting, no litellm/ragas/instructor/pageindex package, files only in tmp_path.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import httpx
import openai
import pytest

from eval.s11 import answer as _answer  # noqa: F401  (inserts pageindex/ into sys.path)
from eval.s11.driver import classify_exception
from eval.s11.ledger import USAGE_FIELDS, CostLedger, UsageLogger, load_prices
from tests._netguard import block_network
from tests.test_s11g_azure_messages import (
    FAKE_ENDPOINT,
    FAKE_KEY,
    S11G_PRICES,
    Server,
    agent_kwargs,
    err,
    make,
    ok,
    raises,
    reserves,
    settles,
    usage_rows,
)

import azure_messages as am

CONNECT_WAITS = [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0, 60.0, 60.0]
STATUS_WAITS = [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0]
TRANSPORT_WAITS = [2.0, 4.0]
CHAT_URL = f"{FAKE_ENDPOINT}/openai/v1/chat/completions"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", FAKE_ENDPOINT)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    block_network(monkeypatch, "s11g connection retry tests forbid network")


def _fake_sdk_env(tmp_path, raise_fn):
    calls: list[dict] = []
    sleeps: list[float] = []

    def create(**kw):
        calls.append(dict(kw))
        raise_fn()

    sdk = NS(chat=NS(completions=NS(with_raw_response=NS(create=create))))
    ledger = CostLedger(tmp_path / "ledger.jsonl", prices=load_prices(S11G_PRICES))
    usage = UsageLogger(tmp_path / "usage.jsonl")
    client = am.azure_answer_client(
        sdk,
        ledger=ledger,
        usage_log=usage,
        lane="answer",
        timeout_s=600.0,
        default_max_tokens=32000,
        sleep_fn=sleeps.append,
    )
    return NS(client=client, ledger=ledger, usage=usage, sleeps=sleeps, calls=calls, tmp=tmp_path)


def test_ten_connect_timeouts_raise_and_settle_zero(tmp_path):
    env = make(tmp_path, Server(*[raises(httpx.ConnectTimeout) for _ in range(10)]))
    with pytest.raises(openai.APITimeoutError) as info:
        env.client.messages.create(**agent_kwargs())
    assert isinstance(info.value.__cause__, httpx.ConnectTimeout)
    assert len(env.server.requests) == 10 and len(reserves(env)) == 10
    assert env.sleeps == CONNECT_WAITS
    assert env.client.retries == 9 and env.client.stats["retries"] == 9
    sts = settles(env)
    assert len(sts) == 10
    for s in sts:
        assert s["retained"] is False and s["actual_usd"] == 0.0 and s["status"] == "timeout"
    rs = usage_rows(env)
    assert len(rs) == 10
    for r, wait in zip(rs, [*CONNECT_WAITS, None]):
        assert set(r) == set(USAGE_FIELDS)
        assert (r["status"], r["status_code"], r["error_type"], r["cost_usd"], r["retry_wait_s"]) == (
            "timeout",
            None,
            "APITimeoutError:ConnectTimeout",
            0.0,
            wait,
        )
    assert env.ledger.open_reservation_ids() == []
    assert classify_exception(info.value)["kind"] == "infra_error"


def test_nine_connect_timeouts_then_ok(tmp_path):
    env = make(tmp_path, Server(*[raises(httpx.ConnectTimeout) for _ in range(9)], ok("vexmor")))
    resp = env.client.messages.create(**agent_kwargs())
    assert resp.stop_reason == "end_turn"
    rs = usage_rows(env)
    assert len(rs) == 10
    assert all(set(r) == set(USAGE_FIELDS) for r in rs)
    assert env.sleeps == CONNECT_WAITS and sum(env.sleeps) == 375.0
    assert env.ledger.open_reservation_ids() == []


def test_alternating_connect_error_and_timeout_share_counter(tmp_path):
    outcomes = [raises(httpx.ConnectError if i % 2 == 0 else httpx.ConnectTimeout) for i in range(10)]
    env = make(tmp_path, Server(*outcomes))
    with pytest.raises(openai.APITimeoutError) as info:
        env.client.messages.create(**agent_kwargs())
    assert isinstance(info.value.__cause__, httpx.ConnectTimeout)
    assert len(env.server.requests) == 10 and env.sleeps == CONNECT_WAITS
    sts = settles(env)
    assert len(sts) == 10
    for s in sts:
        assert s["retained"] is False and s["actual_usd"] == 0.0
    rs = usage_rows(env)
    assert len(rs) == 10
    for i, (r, wait) in enumerate(zip(rs, [*CONNECT_WAITS, None])):
        expected_status = "error" if i % 2 == 0 else "timeout"
        expected_type = "APIConnectionError:ConnectError" if i % 2 == 0 else "APITimeoutError:ConnectTimeout"
        assert set(r) == set(USAGE_FIELDS)
        assert (r["status"], r["status_code"], r["error_type"], r["cost_usd"], r["retry_wait_s"]) == (
            expected_status,
            None,
            expected_type,
            0.0,
            wait,
        )
    assert env.ledger.open_reservation_ids() == []
    assert classify_exception(info.value)["kind"] == "infra_error"


def test_three_separate_counters_in_one_call(tmp_path):
    outcomes = (
        [raises(httpx.ReadTimeout) for _ in range(2)]
        + [raises(httpx.ConnectError) for _ in range(9)]
        + [err(429) for _ in range(7)]
        + [ok("vexmor")]
    )
    env = make(tmp_path, Server(*outcomes))
    resp = env.client.messages.create(**agent_kwargs())
    assert resp.stop_reason == "end_turn"
    assert len(env.server.requests) == 19
    assert env.sleeps == [*TRANSPORT_WAITS, *CONNECT_WAITS, *STATUS_WAITS]
    assert sum(env.sleeps) == 636.0
    assert env.client.retries == 18 and env.client.stats["retries"] == 18
    assert env.ledger.open_reservation_ids() == []


@pytest.mark.parametrize(
    "httpx_exc,openai_exc,expected_status,expected_error_type",
    [
        (httpx.ReadTimeout, openai.APITimeoutError, "timeout", "APITimeoutError:ReadTimeout"),
        (httpx.WriteTimeout, openai.APITimeoutError, "timeout", "APITimeoutError:WriteTimeout"),
        (httpx.PoolTimeout, openai.APITimeoutError, "timeout", "APITimeoutError:PoolTimeout"),
        (httpx.ReadError, openai.APIConnectionError, "error", "APIConnectionError:ReadError"),
        (httpx.WriteError, openai.APIConnectionError, "error", "APIConnectionError:WriteError"),
        (httpx.RemoteProtocolError, openai.APIConnectionError, "error", "APIConnectionError:RemoteProtocolError"),
    ],
    ids=["ReadTimeout", "WriteTimeout", "PoolTimeout", "ReadError", "WriteError", "RemoteProtocolError"],
)
def test_broke_after_opening_keeps_reservation(tmp_path, httpx_exc, openai_exc, expected_status, expected_error_type):
    env = make(tmp_path, Server(*[raises(httpx_exc) for _ in range(3)]))
    with pytest.raises(openai_exc) as info:
        env.client.messages.create(**agent_kwargs())
    if openai_exc is openai.APIConnectionError:
        assert not isinstance(info.value, openai.APITimeoutError)
    assert isinstance(info.value.__cause__, httpx_exc)
    assert len(env.server.requests) == 3 and env.sleeps == TRANSPORT_WAITS
    sts = settles(env)
    assert len(sts) == 3
    rs = usage_rows(env)
    assert len(rs) == 3
    for s, r, wait in zip(sts, rs, [*TRANSPORT_WAITS, None]):
        assert s["retained"] is True and s["status"] == expected_status
        assert s["actual_usd"] == s["reserved_usd"] > 0
        assert set(r) == set(USAGE_FIELDS)
        assert (r["status"], r["status_code"], r["error_type"], r["retry_wait_s"]) == (
            expected_status,
            None,
            expected_error_type,
            wait,
        )
        assert r["cost_usd"] == pytest.approx(s["actual_usd"])
    assert env.ledger.open_reservation_ids() == []


def test_no_cause_treated_as_broke_after_opening(tmp_path):
    req = httpx.Request("POST", CHAT_URL)
    exc = openai.APIConnectionError(request=req)  # openai/_exceptions.py:108

    def fail():
        raise exc

    env = _fake_sdk_env(tmp_path, fail)
    with pytest.raises(openai.APIConnectionError) as info:
        env.client.messages.create(**agent_kwargs())
    assert info.value is exc and info.value.__cause__ is None
    assert len(env.calls) == 3 and env.sleeps == TRANSPORT_WAITS
    sts = settles(env)
    rs = usage_rows(env)
    assert len(sts) == 3 and len(rs) == 3
    for s, r, wait in zip(sts, rs, [*TRANSPORT_WAITS, None]):
        assert s["retained"] is True and s["actual_usd"] == s["reserved_usd"] > 0
        assert set(r) == set(USAGE_FIELDS)
        assert (r["status"], r["error_type"], r["retry_wait_s"]) == ("error", "APIConnectionError", wait)
    assert env.ledger.open_reservation_ids() == []


def test_context_only_connect_error_ignored(tmp_path):
    req = httpx.Request("POST", CHAT_URL)

    def fail():
        try:
            raise httpx.ConnectError("invented context error", request=req)  # httpx/_exceptions.py:112
        except httpx.ConnectError:
            raise openai.APIConnectionError(request=req)  # __cause__ is None; __context__ is ConnectError

    env = _fake_sdk_env(tmp_path, fail)
    with pytest.raises(openai.APIConnectionError) as info:
        env.client.messages.create(**agent_kwargs())
    assert info.value.__cause__ is None and isinstance(info.value.__context__, httpx.ConnectError)
    assert len(env.calls) == 3 and env.sleeps == TRANSPORT_WAITS
    sts = settles(env)
    rs = usage_rows(env)
    assert len(sts) == 3 and len(rs) == 3
    for s, r in zip(sts, rs):
        assert s["retained"] is True and s["actual_usd"] == s["reserved_usd"] > 0
        assert set(r) == set(USAGE_FIELDS)
        assert (r["status"], r["error_type"]) == ("error", "APIConnectionError")
    assert env.ledger.open_reservation_ids() == []


def test_deeper_connect_error_treated_as_broke_after_opening(tmp_path):
    req = httpx.Request("POST", CHAT_URL)
    deep = httpx.ConnectError("deep invented connect failure", request=req)
    middle = RuntimeError("middle invented wrapper")
    middle.__cause__ = deep
    outer = openai.APIConnectionError(request=req)
    outer.__cause__ = middle

    def fail():
        raise outer

    env = _fake_sdk_env(tmp_path, fail)
    with pytest.raises(openai.APIConnectionError) as info:
        env.client.messages.create(**agent_kwargs())
    assert info.value is outer
    assert isinstance(info.value.__cause__, RuntimeError)
    assert isinstance(info.value.__cause__.__cause__, httpx.ConnectError)
    assert len(env.calls) == 3 and env.sleeps == TRANSPORT_WAITS
    sts = settles(env)
    rs = usage_rows(env)
    assert len(sts) == 3 and len(rs) == 3
    for s, r, wait in zip(sts, rs, [*TRANSPORT_WAITS, None]):
        assert s["retained"] is True and s["actual_usd"] == s["reserved_usd"] > 0
        assert set(r) == set(USAGE_FIELDS)
        assert (r["status"], r["error_type"], r["retry_wait_s"]) == ("error", "APIConnectionError:RuntimeError", wait)
    assert env.ledger.open_reservation_ids() == []


@pytest.mark.parametrize(
    "headers,expected_wait,expected_raw",
    [
        ({"retry-after": "0"}, 1.0, 0.0),
        ({"retry-after-ms": "200"}, 1.0, 0.2),
        ({"retry-after-ms": "1500"}, 1.5, 1.5),
        ({"retry-after": "120"}, 60.0, 120.0),
    ],
    ids=["zero", "200ms", "1500ms", "120s"],
)
def test_retry_after_hints_clamped(tmp_path, headers, expected_wait, expected_raw):
    env = make(tmp_path, Server(err(429, headers=headers), ok("vexmor")))
    resp = env.client.messages.create(**agent_kwargs())
    assert resp.stop_reason == "end_turn"
    assert env.sleeps == [expected_wait]
    r1, r2 = usage_rows(env)
    assert set(r1) == set(USAGE_FIELDS) and set(r2) == set(USAGE_FIELDS)
    assert (r1["retry_wait_s"], r1["retry_after_s"], r1["cost_usd"]) == (expected_wait, expected_raw, 0.0)
    assert env.ledger.open_reservation_ids() == []


def test_seven_429_then_ok(tmp_path):
    env = make(tmp_path, Server(*[err(429) for _ in range(7)], ok("vexmor")))
    resp = env.client.messages.create(**agent_kwargs())
    assert resp.stop_reason == "end_turn"
    assert len(env.server.requests) == 8 and env.sleeps == STATUS_WAITS
    assert env.client.retries == 7
    assert env.ledger.open_reservation_ids() == []


def test_eight_429_raises_rate_limit_error(tmp_path):
    env = make(tmp_path, Server(*[err(429) for _ in range(8)]))
    with pytest.raises(openai.RateLimitError):
        env.client.messages.create(**agent_kwargs())
    assert len(env.server.requests) == 8 and env.sleeps == STATUS_WAITS
    rs = usage_rows(env)
    assert len(rs) == 8
    for r, wait in zip(rs, [*STATUS_WAITS, None]):
        assert set(r) == set(USAGE_FIELDS)
        assert (r["status_code"], r["error_type"], r["cost_usd"], r["retry_wait_s"]) == (
            429,
            "RateLimitError",
            0.0,
            wait,
        )
    assert env.ledger.open_reservation_ids() == []


@pytest.mark.parametrize(
    "status,tries,exc_cls,expected_error_type",
    [
        (400, 1, openai.BadRequestError, "BadRequestError"),
        (408, 8, openai.APIStatusError, "APIStatusError"),
        (503, 8, openai.InternalServerError, "InternalServerError"),
    ],
    ids=["400", "408", "503"],
)
def test_http_errors_keep_plain_error_type(tmp_path, status, tries, exc_cls, expected_error_type):
    env = make(tmp_path, Server(*[err(status, code="invalid_value") for _ in range(tries)]))
    with pytest.raises(exc_cls):
        env.client.messages.create(**agent_kwargs())
    rs = usage_rows(env)
    assert len(rs) == tries
    for r in rs:
        assert set(r) == set(USAGE_FIELDS)
        assert r["error_type"] == expected_error_type and ":" not in r["error_type"]


def test_request_body_identical_across_mixed_failures(tmp_path):
    outcomes = [
        err(429),
        raises(httpx.ConnectError),
        raises(httpx.ConnectTimeout),
        raises(httpx.ReadTimeout),
        ok("vexmor"),
    ]
    env = make(tmp_path, Server(*outcomes))
    resp = env.client.messages.create(**agent_kwargs())
    assert resp.stop_reason == "end_turn"
    assert len(env.server.requests) == 5
    assert env.sleeps == [5.0, 5.0, 10.0, 2.0]
    first_body = env.server.bodies[0]
    first_bytes = env.server.requests[0].content
    assert all(b == first_body for b in env.server.bodies)
    assert all(r.content == first_bytes for r in env.server.requests)


def test_backoff_schedule_lengths():
    assert am.STATUS_MAX_TRIES == 8
    assert am.STATUS_BACKOFF_S == (5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0)
    assert len(am.STATUS_BACKOFF_S) == am.STATUS_MAX_TRIES - 1 == 7
    assert sum(am.STATUS_BACKOFF_S) == 255.0
    assert am.RETRY_AFTER_MIN_S == 1.0 and am.RETRY_AFTER_CAP_S == 60.0
    assert am.CONNECT_MAX_TRIES == 10
    assert am.CONNECT_BACKOFF_S == (5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0, 60.0, 60.0)
    assert len(am.CONNECT_BACKOFF_S) == am.CONNECT_MAX_TRIES - 1 == 9
    assert sum(am.CONNECT_BACKOFF_S) == 375.0
    assert am.TRANSPORT_MAX_TRIES == 3
    assert am.TRANSPORT_BACKOFF_S == (2.0, 4.0)
    assert len(am.TRANSPORT_BACKOFF_S) == am.TRANSPORT_MAX_TRIES - 1 == 2
    assert sum(am.TRANSPORT_BACKOFF_S) == 6.0
