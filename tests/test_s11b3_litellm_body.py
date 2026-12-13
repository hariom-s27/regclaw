"""S11b3 V2-08: offline check of the request body LiteLLM sends for PageIndex's tree calls.

PageIndex's kwargs exactly (pageindex/utils.py:184-191, 224-231): model "anthropic/claude-sonnet-5-5",
messages, drop_params True, max_retries 0, plus our backend values max_tokens 32000 and timeout 1200 (the
timeout is forced by our wrapper, V2-02). The client is injected (litellm/main.py:2898 -> handler.py:277
async / :498-501 sync) over httpx.MockTransport; `client` and a fake `api_key` are the only extra kwargs
(Difference D10). The mock reply carries rate-limit headers, so the wrapper's success-path header reading
(V2-04b) is checked on real LiteLLM too. No network (netguard on); skipped where litellm is absent (CI)."""
import asyncio
import importlib
import json
from pathlib import Path

import httpx
import pytest

import _netguard
from eval.s11.ledger import CostLedger, UsageLogger

ROOT = Path(__file__).resolve().parents[1]

SINGLE = [{"role": "user", "content": "Brindlequox tavern index?"}]
CONTINUATION = [
    {"role": "user", "content": "Brindlequox tavern index?"},
    {"role": "assistant", "content": "Partial Snorvelt list"},
    {"role": "user", "content": "Please continue the Snorvelt list."},
]
FORBIDDEN_BODY_KEYS = ("thinking", "output_config", "temperature", "top_p", "top_k", "tool_choice", "tools")
RL_HEADERS = {
    "anthropic-ratelimit-requests-limit": "50",
    "anthropic-ratelimit-requests-remaining": "49",
    "anthropic-ratelimit-input-tokens-limit": "30000",
    "anthropic-ratelimit-input-tokens-remaining": "29000",
    "anthropic-ratelimit-output-tokens-limit": "8000",
    "anthropic-ratelimit-output-tokens-remaining": "7999",
}
REPLY = {
    "id": "msg_body_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-sonnet-5-5",
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "content": [{"type": "text", "text": "Quarvel node list."}],
    "usage": {"input_tokens": 11, "output_tokens": 7},
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    for var in ("ANTHROPIC_API_BASE", "ANTHROPIC_BASE_URL", "LITELLM_ANTHROPIC_DISABLE_URL_SUFFIX"):
        monkeypatch.delenv(var, raising=False)
    _netguard.block_network(monkeypatch, "s11b3 litellm body tests forbid network")


class _OfflineEncoding:
    """Stand-in tokenizer so LiteLLM never loads tiktoken's cl100k_base (which downloads it; F-01)."""

    name = "offline-test-encoding"

    def encode(self, text, *args, **kwargs):
        return list(range(len(str(text).split())))

    def decode(self, tokens, *args, **kwargs):
        return " ".join("tok" for _ in tokens)


@pytest.fixture
def env(monkeypatch, tmp_path):
    litellm = pytest.importorskip("litellm")
    # F-01: completion() passes encoding=_get_encoding() (litellm/main.py:2942 in _complete_anthropic, used by
    # both completion and acompletion). _get_encoding (main.py:9419-9425) returns the module cache
    # `_encoding_cache` (main.py:9410) when it is set and only otherwise loads tiktoken via __getattr__
    # (main.py:9434-9443 -> _lazy_imports.py:94-97). Setting the cache to an offline stand-in therefore stops the
    # download on the sync and async paths; monkeypatch restores None afterwards. The netguard is unchanged.
    litellm_main = importlib.import_module("litellm.main")
    monkeypatch.setattr(litellm_main, "_encoding_cache", _OfflineEncoding())
    # W-02: LiteLLM's process-wide logging worker (litellm/litellm_core_utils/logging_worker.py:678; queue state at
    # :74-79, created at :173/:178) is reset here and restored after each test, so a queue created by these real
    # async calls does not leak into later tests (pi_client._flush_litellm_async_worker would then run there).
    from litellm.litellm_core_utils.logging_worker import GLOBAL_LOGGING_WORKER

    for attr in ("_queue", "_worker_task", "_sem", "_bound_loop"):
        monkeypatch.setattr(GLOBAL_LOGGING_WORKER, attr, None)
    monkeypatch.syspath_prepend(str(ROOT / "pageindex"))
    client = importlib.import_module("pi_client")
    from litellm.llms.custom_httpx.http_handler import AsyncHTTPHandler, HTTPHandler

    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            {
                "path": request.url.path,
                "headers": {k.lower(): v for k, v in request.headers.items()},
                "body": json.loads(request.content.decode("utf-8")),
            }
        )
        return httpx.Response(200, json=REPLY, headers=RL_HEADERS)

    return {
        "litellm": litellm,
        "client": client,
        "captured": captured,
        "sync_client": lambda: HTTPHandler(client=httpx.Client(transport=httpx.MockTransport(handler))),
        "async_client": lambda: AsyncHTTPHandler(transport=httpx.MockTransport(handler)),
        "ledger": CostLedger(tmp_path / "ledger.jsonl"),
        "usage": UsageLogger(tmp_path / "usage.jsonl"),
        "usage_path": tmp_path / "usage.jsonl",
    }


def _pageindex_kwargs(messages):
    return {
        "model": "anthropic/claude-sonnet-5-5",
        "messages": messages,
        "drop_params": True,
        "max_retries": 0,
        "max_tokens": 32000,  # backend value merged by PageIndex (pi_common.py:208 with tree_build 32000)
    }


def _assert_request(captured, messages):
    assert len(captured) == 1
    req = captured[0]
    assert req["path"] == "/v1/messages"
    body = req["body"]
    assert body["model"] == "claude-sonnet-5-5"
    assert body["max_tokens"] == 32000
    for key in FORBIDDEN_BODY_KEYS:
        assert key not in body, key
    assert body["messages"][-1]["role"] == "user"
    assert [m["role"] for m in body["messages"]] == [m["role"] for m in messages]
    assert "anthropic-version" in req["headers"]
    assert "anthropic-beta" not in req["headers"]


def _assert_usage_row(env):
    rows = [json.loads(x) for x in env["usage_path"].read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "ok" and row["timeout_s"] == 1200.0
    assert row["ratelimit_requests_limit"] == 50
    assert row["ratelimit_output_tokens_remaining"] == 7999


@pytest.mark.parametrize("messages", [SINGLE, CONTINUATION], ids=["single", "continuation"])
def test_pageindex_kwargs_body_sync(env, messages):
    litellm = env["litellm"]
    with env["client"].litellm_usage_logger(env["ledger"], env["usage"], settle_timeout_s=0.05, call_timeout_s=1200):
        resp = litellm.completion(
            **_pageindex_kwargs(messages), client=env["sync_client"](), api_key="test-key-not-real"
        )
    assert resp.choices[0].message.content == "Quarvel node list."
    _assert_request(env["captured"], messages)
    _assert_usage_row(env)


@pytest.mark.parametrize("messages", [SINGLE, CONTINUATION], ids=["single", "continuation"])
def test_pageindex_kwargs_body_async(env, messages):
    litellm = env["litellm"]
    with env["client"].litellm_usage_logger(env["ledger"], env["usage"], settle_timeout_s=0.05, call_timeout_s=1200):

        async def call():
            return await litellm.acompletion(
                **_pageindex_kwargs(messages), client=env["async_client"](), api_key="test-key-not-real"
            )

        resp = asyncio.run(call())
    assert resp.choices[0].message.content == "Quarvel node list."
    _assert_request(env["captured"], messages)
    _assert_usage_row(env)
