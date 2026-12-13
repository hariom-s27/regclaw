"""Offline tests for the S11b3 tree-lane wrapper: timeout (V2-02), concurrency limit (V2-03, R-01),
HTTP retry (V2-04a), rate-limit headers (V2-04b) and the CustomLogger cross-check per try (R-07).

Fakes only: a fake `litellm` module, openai exception classes built with their installed constructors
(openai/_exceptions.py:100, :108, :113), fake sleeps for retry waits. No network (netguard on)."""
import asyncio
import contextvars
import importlib
import json
from pathlib import Path
import sys
import threading
import time
from types import ModuleType, SimpleNamespace as NS

import httpx
import openai
import pytest

import _netguard
from eval.s11.ledger import CapExceededError, CostLedger, USAGE_FIELDS, UsageLogger

ROOT = Path(__file__).resolve().parents[1]
MODEL = "anthropic/claude-sonnet-5-5"
MSGS = [{"role": "user", "content": "Zorblat quenvik?"}]
REQ = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    _netguard.block_network(monkeypatch, "s11b3 tree lane tests forbid network")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "pageindex"))
    return importlib.import_module("pi_client")


@pytest.fixture
def logs(tmp_path):
    return NS(
        ledger=CostLedger(tmp_path / "ledger.jsonl"),
        usage=UsageLogger(tmp_path / "usage.jsonl"),
        ledger_path=tmp_path / "ledger.jsonl",
        usage_path=tmp_path / "usage.jsonl",
    )


def _rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.exists() else []


def _ok(model="claude-sonnet-5-5", headers=None):
    resp = NS(model=model, usage=NS(prompt_tokens=10, completion_tokens=5))
    if headers is not None:
        resp._hidden_params = {"additional_headers": headers}
    return resp


def _status_err(cls, code, headers=None):
    return cls(f"HTTP {code}", response=httpx.Response(code, headers=headers or {}, request=REQ), body=None)


class Script:
    """Sync fake litellm.completion returning/raising scripted outcomes; records kwargs."""

    def __init__(self, outcomes, fake=None):
        self.outcomes = list(outcomes)
        self.calls = []
        self.fake = fake

    def __call__(self, **kw):
        self.calls.append(kw)
        item = self.outcomes.pop(0)
        if self.fake is not None:
            for cb in list(self.fake.callbacks):
                if isinstance(item, BaseException):
                    cb.log_failure_event(kw, None, None, None)
                else:
                    cb.log_success_event(kw, item, None, None)
        if isinstance(item, BaseException):
            raise item
        return item


class AScript(Script):
    async def __call__(self, **kw):
        self.calls.append(kw)
        item = self.outcomes.pop(0)
        if self.fake is not None:
            for cb in list(self.fake.callbacks):
                if isinstance(item, BaseException):
                    await cb.async_log_failure_event(kw, None, None, None)
                else:
                    await cb.async_log_success_event(kw, item, None, None)
        if isinstance(item, BaseException):
            raise item
        return item


def _fake_litellm(completion=None, acompletion=None):
    fake = ModuleType("litellm")
    fake.callbacks = []
    fake.completion = completion if completion is not None else (lambda **kw: _ok())
    fake.acompletion = acompletion
    return fake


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


# --------------------------------------------------------------------------- V2-01 / V2-02

def test_reserve_uses_backend_max_tokens_32000(client, logs):
    fake = _fake_litellm()
    with client.litellm_usage_logger(logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake):
        fake.completion(model=MODEL, messages=MSGS, max_tokens=32000)
    reserve = [r for r in _rows(logs.ledger_path) if r["event"] == "reserve"]
    assert [(r["max_tokens"], r["max_tokens_source"], r["attempt"]) for r in reserve] == [(32000, "explicit", 1)]


def test_timeout_1200_forced_on_every_tree_call_sync_and_async(client, logs):
    sync_s = Script([_ok(), _ok()])
    async_s = AScript([_ok(), _ok()])
    fake = _fake_litellm(sync_s, async_s)
    with client.litellm_usage_logger(
        logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake, call_timeout_s=1200
    ):
        fake.completion(model=MODEL, messages=MSGS)
        fake.completion(model=MODEL, messages=MSGS, timeout=5)

        async def both():
            await fake.acompletion(model=MODEL, messages=MSGS)
            await fake.acompletion(model=MODEL, messages=MSGS)

        asyncio.run(both())
    assert [c["timeout"] for c in sync_s.calls + async_s.calls] == [1200, 1200, 1200, 1200]
    assert [r["timeout_s"] for r in _rows(logs.usage_path)] == [1200.0] * 4


def test_no_timeout_injected_unless_requested(client, logs):
    s = Script([_ok()])
    fake = _fake_litellm(s)
    with client.litellm_usage_logger(logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake):
        fake.completion(model=MODEL, messages=MSGS)
    assert "timeout" not in s.calls[0]


# --------------------------------------------------------------------------- V2-03 concurrency (R-01)

class Tracker:
    def __init__(self, delay=0.01):
        self.cur = 0
        self.peak = 0
        self.lock = threading.Lock()
        self.delay = delay

    async def acall(self, **kw):
        with self.lock:
            self.cur += 1
            self.peak = max(self.peak, self.cur)
        try:
            await asyncio.sleep(self.delay)
        finally:
            with self.lock:
                self.cur -= 1
        return _ok()


def test_limiter_bounds_and_default_shape(client):
    for bad in (1, 0, 65, True, 2.5):
        with pytest.raises(ValueError):
            client.TreeCallLimiter(bad)
    lim = client.TreeCallLimiter(4)
    assert lim.max_concurrency == 4 and lim.in_use == 0


def test_concurrency_limit_two_sequential_event_loops(client, logs):
    tr = Tracker()
    fake = _fake_litellm(acompletion=tr.acall)
    with client.litellm_usage_logger(
        logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake, max_concurrency=3
    ) as state:

        async def six():
            await asyncio.gather(*(fake.acompletion(model=MODEL, messages=MSGS) for _ in range(6)))

        asyncio.run(six())  # loop 1
        asyncio.run(six())  # loop 2: a loop-bound semaphore would break here
    assert tr.peak == 2  # N=3 -> N-1 = 2 async slots
    assert state.limiter.peak_async_in_use == 2 and state.limiter.peak_in_use <= 3
    assert state.limiter.in_use == 0
    rows = _rows(logs.usage_path)
    assert len(rows) == 12 and all(r["status"] == "ok" for r in rows)


def test_concurrency_limit_two_threads_two_loops(client, logs):
    tr = Tracker(delay=0.02)
    fake = _fake_litellm(acompletion=tr.acall)
    errors = []
    with client.litellm_usage_logger(
        logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake, max_concurrency=3
    ) as state:

        def worker():
            async def five():
                await asyncio.gather(*(fake.acompletion(model=MODEL, messages=MSGS) for _ in range(5)))

            try:
                asyncio.run(five())
            except BaseException as exc:  # pragma: no cover - surfaced below
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
    assert errors == []
    assert 1 <= tr.peak <= 2
    assert state.limiter.peak_in_use <= 3
    assert len(_rows(logs.usage_path)) == 10


def test_sync_call_on_loop_thread_never_deadlocks(client, logs):
    """PageIndex runs sync llm_completion on the loop thread while gathered async calls hold slots."""
    holder = {}

    async def held_acall(**kw):
        holder["started"].set()
        await holder["release"].wait()
        return _ok()

    fake = _fake_litellm(completion=Script([_ok()]), acompletion=held_acall)
    result = {}

    with client.litellm_usage_logger(
        logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake, max_concurrency=2
    ) as state:

        async def scenario():
            holder["started"] = asyncio.Event()
            holder["release"] = asyncio.Event()
            task = asyncio.create_task(fake.acompletion(model=MODEL, messages=MSGS))
            await holder["started"].wait()  # the only async slot (N-1 = 1) is now held
            result["in_use_before"] = state.limiter.in_use
            result["sync"] = fake.completion(model=MODEL, messages=MSGS)  # on the loop thread
            holder["release"].set()
            await task

        runner = threading.Thread(target=lambda: asyncio.run(scenario()), daemon=True)
        runner.start()
        runner.join(timeout=10)
        assert not runner.is_alive(), "sync call deadlocked behind the async slot"
    assert result["in_use_before"] == 1
    assert result["sync"].model == "claude-sonnet-5-5"
    assert state.limiter.peak_in_use == 2 and state.limiter.in_use == 0


def test_slot_wait_not_counted_as_latency(client, logs):
    async def acall(**kw):
        if kw["model"] == MODEL:
            await asyncio.sleep(0.3)
        return _ok()

    fake = _fake_litellm(acompletion=acall)
    with client.litellm_usage_logger(
        logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake, max_concurrency=2
    ):

        async def two():
            first = asyncio.create_task(fake.acompletion(model=MODEL, messages=MSGS))
            await asyncio.sleep(0)  # let the slow call take the only async slot first
            await fake.acompletion(model="anthropic/claude-haiku-5-5", messages=MSGS)
            await first

        asyncio.run(two())
    rows = {r["model_requested"]: r for r in _rows(logs.usage_path)}
    assert rows[MODEL]["latency_s"] >= 0.25
    assert rows["anthropic/claude-haiku-5-5"]["latency_s"] < 0.2  # waited ~0.3 s for the slot, not counted


def test_cancelled_waiter_leaks_no_slot(client, logs):
    holder = {}

    async def acall(**kw):
        if kw["model"] == MODEL:
            holder["started"].set()
            await holder["release"].wait()
        return _ok()

    fake = _fake_litellm(acompletion=acall)
    with client.litellm_usage_logger(
        logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake, max_concurrency=2
    ) as state:

        async def scenario():
            holder["started"] = asyncio.Event()
            holder["release"] = asyncio.Event()
            a = asyncio.create_task(fake.acompletion(model=MODEL, messages=MSGS))
            await holder["started"].wait()
            b = asyncio.create_task(fake.acompletion(model="anthropic/claude-haiku-5-5", messages=MSGS))
            await asyncio.sleep(0.01)  # b is waiting for the slot
            b.cancel()
            with pytest.raises(asyncio.CancelledError):
                await b
            holder["release"].set()
            await a
            await asyncio.gather(*(fake.acompletion(model="anthropic/claude-haiku-5-5", messages=MSGS) for _ in range(3)))

        asyncio.run(scenario())
    assert state.limiter.in_use == 0
    assert state.limiter.peak_async_in_use == 1
    assert len(_rows(logs.usage_path)) == 4  # a + 3; cancelled b never reserved


# --------------------------------------------------------------------------- V2-04a retry

def _run_sync(client, logs, outcomes, *, sleeps, **kw):
    s = Script(outcomes)
    fake = _fake_litellm(s)
    with client.litellm_usage_logger(
        logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake, sleep_fn=sleeps.append, **kw
    ) as state:
        resp = fake.completion(model=MODEL, messages=MSGS, max_tokens=32000)
    return resp, s, state


def test_retry_after_seconds_used(client, logs):
    sleeps = []
    err = _status_err(openai.RateLimitError, 429, {"retry-after": "3"})
    resp, s, _ = _run_sync(client, logs, [err, _ok()], sleeps=sleeps)
    assert resp.model == "claude-sonnet-5-5"
    assert sleeps == [3.0]
    ledger = _rows(logs.ledger_path)
    assert [r["attempt"] for r in ledger if r["event"] == "reserve"] == [1, 2]
    assert [r["event"] for r in ledger] == ["reserve", "settle", "reserve", "settle"]
    usage = _rows(logs.usage_path)
    assert [r["attempt"] for r in usage] == [1, 2]
    assert [r["status"] for r in usage] == ["error", "ok"]
    assert [r["status_code"] for r in usage] == [429, 200]
    assert [r["retry_wait_s"] for r in usage] == [3.0, None]
    assert [r["retry_after_s"] for r in usage] == [3.0, None]
    assert len({r["call_id"] for r in usage}) == 1
    assert all(tuple(r.keys()) == USAGE_FIELDS for r in usage)
    # one LiteLLM call id per HTTP try (R-07)
    assert s.calls[0]["litellm_call_id"] != s.calls[1]["litellm_call_id"]


@pytest.mark.parametrize(
    "headers,expected",
    [({"retry-after": "120"}, [60.0]), ({"retry-after-ms": "1500"}, [1.5]), ({"retry-after": "soon"}, [5.0])],
)
def test_retry_after_cap_ms_and_unparseable(client, logs, headers, expected):
    sleeps = []
    _run_sync(client, logs, [_status_err(openai.RateLimitError, 429, headers), _ok()], sleeps=sleeps)
    assert sleeps == expected


def test_backoff_schedule_five_try_limit_reraises_original(client, logs):
    sleeps = []
    errs = [_status_err(openai.InternalServerError, 500) for _ in range(5)]
    s = Script(errs)
    fake = _fake_litellm(s)
    with client.litellm_usage_logger(
        logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake, sleep_fn=sleeps.append
    ) as state:
        with pytest.raises(openai.InternalServerError) as ei:
            fake.completion(model=MODEL, messages=MSGS, max_tokens=32000)
    assert ei.value is errs[-1]
    assert sleeps == [5.0, 10.0, 20.0, 40.0]
    assert len(s.calls) == 5
    ledger = _rows(logs.ledger_path)
    assert [r["attempt"] for r in ledger if r["event"] == "reserve"] == [1, 2, 3, 4, 5]
    assert sum(1 for r in ledger if r["event"] == "settle") == 5
    assert [r["retry_wait_s"] for r in _rows(logs.usage_path)] == [5.0, 10.0, 20.0, 40.0, None]
    assert state.open_reservations == []


def test_529_is_retried(client, logs):
    sleeps = []
    _run_sync(client, logs, [_status_err(openai.APIStatusError, 529), _ok()], sleeps=sleeps)
    assert sleeps == [5.0]


@pytest.mark.parametrize(
    "make_err",
    [
        lambda: _status_err(openai.BadRequestError, 400),
        lambda: _status_err(openai.NotFoundError, 404),
        lambda: openai.APITimeoutError(request=REQ),
        lambda: openai.APIConnectionError(request=REQ),
        lambda: httpx.ReadTimeout("slow"),
    ],
    ids=["400", "404", "timeout", "connection", "httpx-timeout"],
)
def test_not_retried(client, logs, make_err):
    sleeps = []
    err = make_err()
    s = Script([err, _ok()])
    fake = _fake_litellm(s)
    with client.litellm_usage_logger(
        logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake, sleep_fn=sleeps.append
    ):
        with pytest.raises(type(err)) as ei:
            fake.completion(model=MODEL, messages=MSGS, max_tokens=32000)
    assert ei.value is err
    assert sleeps == [] and len(s.calls) == 1
    assert sum(1 for r in _rows(logs.ledger_path) if r["event"] == "reserve") == 1
    assert _rows(logs.usage_path)[0]["retry_wait_s"] is None


def test_async_retry_uses_async_sleep(client, logs):
    sleeps = []

    async def fake_sleep(sec):
        sleeps.append(sec)

    a = AScript([_status_err(openai.RateLimitError, 429, {"retry-after": "3"}), _ok()])
    fake = _fake_litellm(acompletion=a)
    with client.litellm_usage_logger(
        logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake, async_sleep_fn=fake_sleep,
        sleep_fn=lambda s: pytest.fail("sync sleep used on async path"),
    ):
        resp = asyncio.run(fake.acompletion(model=MODEL, messages=MSGS, max_tokens=32000))
    assert resp.model == "claude-sonnet-5-5"
    assert sleeps == [3.0]
    assert [r["attempt"] for r in _rows(logs.usage_path)] == [1, 2]


def test_slot_released_during_retry_wait(client, logs):
    seen = []
    holder = {}
    s = Script([_status_err(openai.RateLimitError, 429, {"retry-after": "1"}), _ok()])
    fake = _fake_litellm(s)
    with client.litellm_usage_logger(
        logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake, max_concurrency=2,
        sleep_fn=lambda sec: seen.append((sec, holder["state"].limiter.in_use)),
    ) as state:
        holder["state"] = state
        fake.completion(model=MODEL, messages=MSGS, max_tokens=32000)
    assert seen == [(1.0, 0)]


def test_cap_refusal_not_retried_by_wrapper(client, tmp_path):
    ledger = CostLedger(tmp_path / "ledger.jsonl", cap_usd="0.01")
    usage = UsageLogger(tmp_path / "usage.jsonl")
    sleeps = []
    s = Script([_ok()])
    fake = _fake_litellm(s)
    with client.litellm_usage_logger(
        ledger, usage, settle_timeout_s=0.02, litellm_module=fake, sleep_fn=sleeps.append, max_concurrency=2
    ) as state:
        # 32000 * $10/1M = $0.32 > $0.01 cap -> refused before any HTTP try
        with pytest.raises(CapExceededError):
            fake.completion(model=MODEL, messages=MSGS, max_tokens=32000)
        assert state.limiter.in_use == 0
    assert sleeps == [] and s.calls == []
    assert _rows(tmp_path / "usage.jsonl")[0]["status"] == "cap_refused"


# --------------------------------------------------------------------------- V2-04b headers (tree lane)

def test_ratelimit_fields_on_success_and_null_when_absent(client, logs):
    prefixed = {f"llm_provider-{k}": v for k, v in RL_HEADERS.items()}
    fake = _fake_litellm(Script([_ok(headers=prefixed), _ok()]))
    with client.litellm_usage_logger(logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake):
        fake.completion(model=MODEL, messages=MSGS)
        fake.completion(model=MODEL, messages=MSGS)
    rows = _rows(logs.usage_path)
    assert {k: rows[0][k] for k in RL_FIELDS} == RL_FIELDS
    assert rows[0]["retry_after_s"] is None
    assert {k: rows[1][k] for k in NULL_RL} == NULL_RL


def test_ratelimit_fields_on_status_error(client, logs):
    sleeps = []
    err = _status_err(openai.RateLimitError, 429, {**RL_HEADERS, "retry-after": "4"})
    _run_sync(client, logs, [err, _ok()], sleeps=sleeps)
    row = _rows(logs.usage_path)[0]
    assert {k: row[k] for k in RL_FIELDS} == RL_FIELDS
    assert row["retry_after_s"] == 4.0 and row["retry_wait_s"] == 4.0


def test_ratelimit_fields_helper_parsing(client):
    out = client.ratelimit_fields(httpx.Headers({"Anthropic-RateLimit-Requests-Limit": "7", "retry-after": "x"}))
    assert out["ratelimit_requests_limit"] == 7 and out["retry_after_s"] is None
    assert client.ratelimit_fields(None) == NULL_RL


def test_litellm_mapped_error_headers_and_connection_500_not_retried(client, logs, monkeypatch):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    litellm = pytest.importorskip("litellm")
    # exceptions.py:455 RateLimitError(message, llm_provider, model, ...); exception_mapping_utils.py:2739
    # attaches litellm_response_headers to mapped errors.
    rl = litellm.RateLimitError("rate", "anthropic", "claude-sonnet-5-5")
    rl.litellm_response_headers = httpx.Headers({"retry-after": "2", "anthropic-ratelimit-requests-remaining": "0"})
    sleeps = []
    _run_sync(client, logs, [rl, _ok()], sleeps=sleeps)
    assert sleeps == [2.0]
    assert _rows(logs.usage_path)[0]["ratelimit_requests_remaining"] == 0

    # exceptions.py:902-915: APIConnectionError carries status_code 500 but is not an HTTP reply.
    conn = litellm.APIConnectionError("conn", "anthropic", "claude-sonnet-5-5")
    assert conn.status_code == 500
    sleeps2 = []
    s = Script([conn])
    fake = _fake_litellm(s)
    with client.litellm_usage_logger(
        logs.ledger, logs.usage, settle_timeout_s=0.02, litellm_module=fake, sleep_fn=sleeps2.append
    ):
        with pytest.raises(litellm.APIConnectionError):
            fake.completion(model=MODEL, messages=MSGS, max_tokens=32000)
    assert sleeps2 == [] and len(s.calls) == 1


# --------------------------------------------------------------------------- R-07 cross-check per HTTP try

def _install_fake_pageindex(monkeypatch, fake_litellm, run_fn):
    backend = contextvars.ContextVar("b", default=None)
    mods = {
        "litellm": fake_litellm,
        "pageindex": ModuleType("pageindex"),
        "pageindex.utils": ModuleType("pageindex.utils"),
        "pageindex.page_index_classic": ModuleType("pageindex.page_index_classic"),
    }
    mods["pageindex.utils"].ConfigLoader = lambda: NS(load=lambda x: NS(**x))
    mods["pageindex.utils"]._llm_backend = backend
    mods["pageindex.page_index_classic"].page_index_main = run_fn
    for name, m in mods.items():
        monkeypatch.setitem(sys.modules, name, m)


@pytest.mark.parametrize("mode", ["sync", "async"])
@pytest.mark.parametrize("scenario", ["429_then_ok", "five_failures"])
def test_retries_do_not_trip_bypass_cross_check(client, monkeypatch, tmp_path, capsys, mode, scenario):
    ingest = importlib.import_module("pi_ingest")
    common = importlib.import_module("pi_common")
    monkeypatch.setattr(ingest, "installed_pageindex_commit", lambda: common.PAGEINDEX_PIN_SHA)
    if scenario == "429_then_ok":
        outcomes = [_status_err(openai.RateLimitError, 429, {"retry-after": "0"}), _ok()]
    else:
        outcomes = [_status_err(openai.RateLimitError, 429, {"retry-after": "0"}) for _ in range(5)]
    fake = _fake_litellm()
    script = (Script if mode == "sync" else AScript)(outcomes, fake=fake)
    if mode == "sync":
        fake.completion = script
    else:
        fake.acompletion = script

    def page_index_main(pdf, opt):
        import litellm as lt

        try:
            if mode == "sync":
                lt.completion(model=opt.index_model, messages=MSGS)
            else:
                asyncio.run(lt.acompletion(model=opt.index_model, messages=MSGS))
        except openai.RateLimitError:
            pass  # PageIndex would retry; the build continues
        return {"doc_name": "x.pdf", "structure": [{"title": "Plimsoth"}]}

    _install_fake_pageindex(monkeypatch, fake, page_index_main)
    ledger = CostLedger(tmp_path / "ledger.jsonl")
    usage = UsageLogger(tmp_path / "usage.jsonl")
    res = ingest.build_tree(
        "doc.pdf", common.Settings(store_dir=tmp_path / "store"), ledger=ledger, usage_log=usage,
        settle_timeout_s=0.05, litellm_timeout_s=1200, max_concurrency=4,
    )
    tries = len(outcomes)
    assert len(script.calls) == tries
    assert res["wrapper_calls"] == res["custom_logger_calls"] == tries
    assert res["open_reservations"] == []
    assert all(c["timeout"] == 1200 for c in script.calls)
    assert "fewer calls" not in capsys.readouterr().err
    assert [r["attempt"] for r in _rows(tmp_path / "usage.jsonl")] == list(range(1, tries + 1))
