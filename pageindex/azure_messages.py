"""Provisional (GPT) arm S11-G: an Anthropic-Messages-shaped client over Azure OpenAI Chat Completions.

AzureMessagesClient offers the surface the answer callers use (.messages.create(**kwargs) and .retries)
for Azure OpenAI gpt-5-mini. It translates requests (S11G1-06) and replies (S11G1-07), retries
(S11G1-08), reserves and settles every try in the cost ledger, and writes one usage row per try.
Never logs or stores prompt, answer or key text.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import json
import logging
import time
from types import SimpleNamespace
from typing import Any, Callable
import uuid

import httpx
import openai

if __package__:
    from .pi_client import (TREE_RETRY_AFTER_CAP_S, ModelVersionChangedError, ModelVersionGuard,
                            _assert_ends_with_user, _extract_effort, _extract_status_code, _header_lookup,
                            _headers_from_exception, _parse_header_int, ratelimit_fields, retry_after_seconds)
    from .pi_common import EXPECTED_AZURE_ANSWER_MODELS, azure_credentials, azure_v1_base_url
else:
    from pi_client import (TREE_RETRY_AFTER_CAP_S, ModelVersionChangedError, ModelVersionGuard,
                           _assert_ends_with_user, _extract_effort, _extract_status_code, _header_lookup,
                           _headers_from_exception, _parse_header_int, ratelimit_fields, retry_after_seconds)
    from pi_common import EXPECTED_AZURE_ANSWER_MODELS, azure_credentials, azure_v1_base_url

from eval.s11.ledger import CapExceededError, count_chars_in_payload, estimate_input_tokens  # noqa: E402

log = logging.getLogger("pageindex.azure_messages")

PROVIDER = "azure_openai"
# S11G5-02/-03/-04: HTTP 408/429/5xx -> up to 8 tries; connection never opened -> up to 10 tries;
# any other timeout or connection error -> up to 3 tries.
STATUS_MAX_TRIES = 8
STATUS_BACKOFF_S: tuple[float, ...] = (5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0)
RETRY_AFTER_MIN_S = 1.0
RETRY_AFTER_CAP_S = TREE_RETRY_AFTER_CAP_S
CONNECT_MAX_TRIES = 10
CONNECT_BACKOFF_S: tuple[float, ...] = (5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0, 60.0, 60.0)
TRANSPORT_MAX_TRIES = 3
TRANSPORT_BACKOFF_S: tuple[float, ...] = (2.0, 4.0)
# S11G1-05: the only response headers kept (in last_rate_limits; never in the usage log).
RATE_LIMIT_HEADERS: tuple[str, ...] = (
    "x-ratelimit-limit-tokens",
    "x-ratelimit-remaining-tokens",
    "x-ratelimit-limit-requests",
    "x-ratelimit-remaining-requests",
)

_ALLOWED_KWARGS = frozenset(
    {"model", "max_tokens", "system", "messages", "tools", "tool_choice", "output_config", "timeout"}
)
_NEVER_SENT = ("temperature", "top_p")


class AzureReplyError(RuntimeError):
    """The Azure reply cannot be mapped to a Messages stop_reason (S11G1-07 rule 5)."""


# --------------------------------------------------------------------------- reply objects
@dataclass
class TextBlock:
    text: str
    type: str = "text"


@dataclass
class ToolUseBlock:
    id: str
    name: str
    input: dict[str, Any] | None
    raw_arguments: str
    type: str = "tool_use"


@dataclass
class AzureUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    output_tokens_details: Any = field(default_factory=lambda: SimpleNamespace(thinking_tokens=None))


@dataclass
class AzureReply:
    content: list[Any]
    stop_reason: str
    model: str | None
    usage: AzureUsage
    type: str = "message"
    role: str = "assistant"


# --------------------------------------------------------------------------- request translation (S11G1-06)
def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _reject_extra_keys(obj: Any, allowed: set[str], what: str) -> None:
    if isinstance(obj, dict):
        extra = sorted(set(obj) - allowed)
        if extra:
            raise ValueError(f"unsupported {what} key(s) {extra}")


def _system_message(system: Any) -> dict[str, Any] | None:
    if system is None:
        return None
    if not isinstance(system, (list, tuple)):
        raise ValueError("system must be a list of text blocks")
    texts: list[str] = []
    for blk in system:
        btype = _get(blk, "type")
        if btype != "text":
            raise ValueError(f"unsupported system block type {btype!r}")
        _reject_extra_keys(blk, {"type", "text", "cache_control"}, "system block")
        texts.append(str(_get(blk, "text") or ""))
    return {"role": "system", "content": "\n\n".join(texts)}


def _user_messages(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"role": "user", "content": content}]
    if not isinstance(content, (list, tuple)) or not content:
        raise ValueError("user content must be a string or a non-empty list of tool_result blocks")
    out: list[dict[str, Any]] = []
    for blk in content:
        btype = _get(blk, "type")
        if btype != "tool_result":
            raise ValueError(f"unsupported user block type {btype!r}")
        _reject_extra_keys(blk, {"type", "tool_use_id", "content", "is_error"}, "tool_result block")
        call_id = _get(blk, "tool_use_id")
        text = _get(blk, "content")
        if not call_id:
            raise ValueError("tool_result block needs tool_use_id")
        if not isinstance(text, str):
            raise ValueError("tool_result content must be a string")
        out.append({"role": "tool", "tool_call_id": str(call_id), "content": text})
    return out


def _assistant_message(content: Any) -> dict[str, Any]:
    if isinstance(content, str):
        return {"role": "assistant", "content": content}
    if not isinstance(content, (list, tuple)):
        raise ValueError("assistant content must be a string or a list of blocks")
    texts: list[str] = []
    calls: list[dict[str, Any]] = []
    for blk in content:
        btype = _get(blk, "type")
        if btype == "text":
            texts.append(str(_get(blk, "text") or ""))
        elif btype == "tool_use":
            raw = _get(blk, "raw_arguments")
            if raw is None:  # D5: a dict block without the raw string
                inp = _get(blk, "input")
                raw = json.dumps(inp if inp is not None else {}, ensure_ascii=False)
            calls.append({
                "id": str(_get(blk, "id")),
                "type": "function",
                "function": {"name": str(_get(blk, "name")), "arguments": str(raw)},
            })
        else:
            raise ValueError(f"unsupported assistant block type {btype!r}")
    msg: dict[str, Any] = {"role": "assistant", "content": "".join(texts) if texts else None}
    if calls:
        msg["tool_calls"] = calls
    return msg


def _make_strict(node: Any, tool_name: str) -> None:
    """Every object node gets additionalProperties false; every property must be in 'required'."""
    if isinstance(node, dict):
        ntype = node.get("type")
        is_object = ntype == "object" or (isinstance(ntype, list) and "object" in ntype)
        if is_object:
            props = node.get("properties") or {}
            required = node.get("required") or []
            missing = [k for k in props if k not in required]
            if missing:
                raise ValueError(
                    f"tool {tool_name!r} cannot be strict: object property(ies) {missing} missing from 'required'"
                )
            node["additionalProperties"] = False
        for val in list(node.values()):
            _make_strict(val, tool_name)
    elif isinstance(node, list):
        for val in node:
            _make_strict(val, tool_name)


def _function_tool(tool: Any, *, strict: bool) -> dict[str, Any]:
    if not isinstance(tool, dict):
        raise ValueError("each tool must be a dict with name, description and input_schema")
    _reject_extra_keys(tool, {"name", "description", "input_schema"}, "tool")
    name = tool.get("name")
    schema = tool.get("input_schema")
    if not name or not isinstance(schema, dict):
        raise ValueError("each tool needs a name and an input_schema object")
    params = copy.deepcopy(schema)  # the tool constant is never modified
    fn: dict[str, Any] = {"name": str(name)}
    if tool.get("description") is not None:
        fn["description"] = tool["description"]
    if strict:
        _make_strict(params, str(name))
    fn["parameters"] = params
    if strict:
        fn["strict"] = True
    return {"type": "function", "function": fn}


def translate_request(kwargs: dict[str, Any], *, default_max_tokens: int | None = None) -> tuple[dict[str, Any], str | None]:
    """Messages kwargs -> (Chat Completions body, forced tool name or None). Raises ValueError, sends nothing."""
    for key in kwargs:
        if key in _NEVER_SENT:
            raise ValueError(f"{key} is never sent on the Azure answer path (S11G1-06)")
        if key not in _ALLOWED_KWARGS:
            raise ValueError(f"unsupported Messages kwarg {key!r}")
    messages = kwargs.get("messages")
    _assert_ends_with_user(messages)
    model = kwargs.get("model")
    if not model:
        raise ValueError("model is required")
    max_tokens = kwargs.get("max_tokens") or default_max_tokens
    if max_tokens is None or int(max_tokens) <= 0:
        raise ValueError(f"Azure answer call requires positive max_tokens, got {max_tokens!r}")
    body: dict[str, Any] = {"model": str(model), "max_completion_tokens": int(max_tokens)}

    cfg = kwargs.get("output_config")
    if cfg is not None:
        if not isinstance(cfg, dict):
            raise ValueError("output_config must be a dict")
        _reject_extra_keys(cfg, {"effort"}, "output_config")
        if cfg.get("effort") is not None:
            body["reasoning_effort"] = str(cfg["effort"])

    out_msgs: list[dict[str, Any]] = []
    sys_msg = _system_message(kwargs.get("system"))
    if sys_msg is not None:
        out_msgs.append(sys_msg)
    for msg in messages:
        role = _get(msg, "role")
        content = _get(msg, "content")
        if role == "user":
            out_msgs.extend(_user_messages(content))
        elif role == "assistant":
            out_msgs.append(_assistant_message(content))
        else:
            raise ValueError(f"unsupported message role {role!r}")
    body["messages"] = out_msgs

    tools = kwargs.get("tools")
    tool_choice = kwargs.get("tool_choice")
    forced: str | None = None
    choice: Any = None
    if tool_choice is not None:
        tc_type = _get(tool_choice, "type")
        if tc_type == "auto":
            _reject_extra_keys(tool_choice, {"type"}, "tool_choice")
            choice = "auto"
        elif tc_type == "tool":
            _reject_extra_keys(tool_choice, {"type", "name"}, "tool_choice")
            forced = _get(tool_choice, "name")
            if not forced:
                raise ValueError("tool_choice type 'tool' needs a name")
            choice = {"type": "function", "function": {"name": str(forced)}}
        else:
            raise ValueError(f"unsupported tool_choice type {tc_type!r}")
        if not tools:
            raise ValueError("tool_choice given without tools")
    if tools is not None:
        names = [_get(t, "name") for t in tools]
        if forced is not None and forced not in names:
            raise ValueError(f"forced tool {forced!r} is not in tools")
        body["tools"] = [_function_tool(t, strict=(forced is not None and _get(t, "name") == forced)) for t in tools]
    if choice is not None:
        body["tool_choice"] = choice
        if forced is not None:
            body["parallel_tool_calls"] = False
    return body, forced


# --------------------------------------------------------------------------- reply translation (S11G1-07)
def usage_from_completion(completion: Any) -> AzureUsage:
    """prompt - cached -> input; cached -> cache_read; 0 -> cache_creation; completion -> output."""
    u = getattr(completion, "usage", None)
    prompt = int(getattr(u, "prompt_tokens", 0) or 0) if u is not None else 0
    out = int(getattr(u, "completion_tokens", 0) or 0) if u is not None else 0
    ptd = getattr(u, "prompt_tokens_details", None) if u is not None else None
    cached = int(getattr(ptd, "cached_tokens", 0) or 0) if ptd is not None else 0
    ctd = getattr(u, "completion_tokens_details", None) if u is not None else None
    reasoning = getattr(ctd, "reasoning_tokens", None) if ctd is not None else None
    inp = prompt - cached
    if inp < 0:
        log.warning("Azure usage: cached tokens %d > prompt tokens %d; input clamped to 0", cached, prompt)
        inp = 0
    return AzureUsage(
        input_tokens=inp,
        output_tokens=out,
        cache_read_input_tokens=cached,
        cache_creation_input_tokens=0,
        output_tokens_details=SimpleNamespace(thinking_tokens=None if reasoning is None else int(reasoning)),
    )


def translate_reply(completion: Any, *, forced_name: str | None, usage: AzureUsage, stats: dict[str, int]) -> AzureReply:
    choices = list(getattr(completion, "choices", None) or [])
    if not choices:
        raise AzureReplyError("Azure reply has no choices")
    choice = choices[0]
    msg = getattr(choice, "message", None)
    finish = getattr(choice, "finish_reason", None)
    calls = list(getattr(msg, "tool_calls", None) or []) if msg is not None else []
    refusal = getattr(msg, "refusal", None) if msg is not None else None

    if finish == "length":
        stop = "max_tokens"
    elif finish == "content_filter" or refusal:
        stop = "refusal"
    elif calls and finish in ("tool_calls", "stop"):
        stop = "tool_use"
    elif finish == "stop":
        stop = "end_turn"
    else:
        raise AzureReplyError(f"unexpected finish_reason {finish!r}")

    content: list[Any] = []
    text = getattr(msg, "content", None) if msg is not None else None
    if text:
        content.append(TextBlock(text=text))
    for tc in calls:
        fn = getattr(tc, "function", None)
        if fn is None:
            raise AzureReplyError(f"unsupported tool call type {getattr(tc, 'type', None)!r}")
        raw = getattr(fn, "arguments", None)
        raw_str = raw if isinstance(raw, str) else ""
        try:
            parsed = json.loads(raw_str)
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            parsed = None
            stats["invalid_tool_json"] += 1
        content.append(ToolUseBlock(id=str(tc.id), name=str(fn.name), input=parsed, raw_arguments=raw_str))
    if forced_name is not None and not calls:
        stats["forced_tool_missing"] += 1
    return AzureReply(content=content, stop_reason=stop, model=getattr(completion, "model", None), usage=usage)


def _content_filter_reply() -> AzureReply:
    return AzureReply(content=[], stop_reason="refusal", model=None, usage=AzureUsage())


# --------------------------------------------------------------------------- client
class _AzureMessages:
    def __init__(self, parent: "AzureMessagesClient") -> None:
        self._parent = parent

    def create(self, **kwargs: Any) -> AzureReply:
        return self._parent._create(**kwargs)


class AzureMessagesClient:
    """Messages-shaped wrapper over a synchronous openai.OpenAI client (Azure v1 base_url, max_retries=0)."""

    def __init__(
        self,
        sdk_client: Any,
        *,
        ledger: Any,
        usage_log: Any,
        lane: str,
        timeout_s: float | None,
        default_max_tokens: int | None,
        guard: ModelVersionGuard,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._sdk = sdk_client
        self.ledger = ledger
        self.usage_log = usage_log
        self.lane = lane
        self.timeout_s = timeout_s
        self.default_max_tokens = default_max_tokens
        self._guard = guard
        self._sleep = sleep_fn
        self.retries = 0
        self.stats: dict[str, int] = {
            "calls": 0, "forced_calls": 0, "forced_tool_missing": 0, "invalid_tool_json": 0, "retries": 0,
        }
        self.last_rate_limits: dict[str, int | None] = {h: None for h in RATE_LIMIT_HEADERS}
        self.messages = _AzureMessages(self)

    def _set_rate_limits(self, headers: Any) -> None:
        self.last_rate_limits = {h: _parse_header_int(_header_lookup(headers, h)) for h in RATE_LIMIT_HEADERS}

    def _row(
        self,
        *,
        model_req: str,
        attempt: int,
        status: str,
        status_code: int | None,
        error_type: str | None,
        cost: Any,
        latency: float,
        timeout: float | None,
        call_id: str,
        effort: str | None,
        model_returned: str | None = None,
        usage: AzureUsage | None = None,
        headers: Any = None,
        retry_wait_s: float | None = None,
    ) -> None:
        tokens: dict[str, Any] = {}
        thinking = None
        if usage is not None:
            tokens = {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cache_read_input_tokens": usage.cache_read_input_tokens,
                "cache_creation_input_tokens": usage.cache_creation_input_tokens,
            }
            thinking = getattr(usage.output_tokens_details, "thinking_tokens", None)
        self.usage_log.log(
            provider=PROVIDER,
            lane=self.lane,
            model_requested=model_req,
            model_returned=model_returned,
            attempt=attempt,
            status=status,
            status_code=status_code,
            error_type=error_type,
            **tokens,
            cost_usd=float(cost),
            latency_s=latency,
            timeout_s=timeout,
            call_id=call_id,
            effort=effort,
            thinking_tokens=thinking,
            **ratelimit_fields(headers),
            retry_wait_s=retry_wait_s,
        )

    def _wait(self, seconds: float, exc: BaseException, attempt: int) -> None:
        self.retries += 1
        self.stats["retries"] += 1
        log.warning("Azure %s call retrying after try %d (%s); sleep %.1fs",
                    self.lane, attempt, type(exc).__name__, seconds)
        self._sleep(seconds)

    def _create(self, **kwargs: Any) -> AzureReply:
        body, forced = translate_request(kwargs, default_max_tokens=self.default_max_tokens)
        timeout = kwargs.get("timeout")
        if timeout is None:
            timeout = self.timeout_s
        effort = _extract_effort(kwargs)
        model_req = body["model"]
        max_tokens = body["max_completion_tokens"]
        call_id = f"az-{uuid.uuid4().hex[:12]}"
        input_est = estimate_input_tokens(count_chars_in_payload({"messages": body["messages"], "tools": body.get("tools")}))
        call_kwargs = dict(body)
        if timeout is not None:
            call_kwargs["timeout"] = timeout
        self.stats["calls"] += 1
        if forced is not None:
            self.stats["forced_calls"] += 1
        common = {"model_req": model_req, "timeout": timeout, "call_id": call_id, "effort": effort}

        status_fails = 0
        connect_fails = 0
        transport_fails = 0
        attempt = 0
        while True:
            attempt += 1
            try:
                res = self.ledger.reserve(
                    call_id=call_id,
                    lane=self.lane,
                    model=model_req,
                    attempt=attempt,
                    input_estimate=input_est,
                    max_tokens=max_tokens,
                    max_tokens_source="explicit",
                    has_cache_control=False,
                )
            except CapExceededError as exc:
                self._row(**common, attempt=attempt, status="cap_refused", status_code=None,
                          error_type=type(exc).__name__, cost=0.0, latency=0.0)
                raise
            rid = res.reservation_id
            t0 = time.perf_counter()
            try:
                raw = self._sdk.chat.completions.with_raw_response.create(**call_kwargs)
            except openai.APIStatusError as exc:
                latency = time.perf_counter() - t0
                headers = _headers_from_exception(exc)
                self._set_rate_limits(headers)
                code = int(exc.status_code)
                if code == 400 and getattr(exc, "code", None) == "content_filter":
                    st = self.ledger.settle(rid, status="model_refusal")
                    self._row(**common, attempt=attempt, status="model_refusal", status_code=400,
                              error_type="content_filter", cost=st.actual_usd, latency=latency, headers=headers)
                    return _content_filter_reply()
                wait = None
                if code in (408, 429) or code >= 500:
                    status_fails += 1
                    if status_fails < STATUS_MAX_TRIES:
                        after = retry_after_seconds(headers)
                        wait = (
                            max(RETRY_AFTER_MIN_S, min(RETRY_AFTER_CAP_S, after))
                            if after is not None
                            else STATUS_BACKOFF_S[status_fails - 1]
                        )
                st = self.ledger.settle(rid, status="error")
                self._row(**common, attempt=attempt, status="error", status_code=code,
                          error_type=type(exc).__name__, cost=st.actual_usd, latency=latency,
                          headers=headers, retry_wait_s=wait)
                if wait is None:
                    raise
                self._wait(wait, exc, attempt)
                continue
            except openai.APIConnectionError as exc:  # APITimeoutError is a subclass: test it first
                latency = time.perf_counter() - t0
                self._set_rate_limits(None)
                is_timeout = isinstance(exc, openai.APITimeoutError)
                cause = exc.__cause__
                # S11G5-03/-04/-05: settle 0 and use the connect budget only when the direct cause shows
                # the connection never opened (never deeper in the chain, never __context__).
                never_opened = isinstance(cause, (httpx.ConnectError, httpx.ConnectTimeout))
                status = "timeout" if is_timeout else "error"
                if never_opened:
                    connect_fails += 1
                    wait = CONNECT_BACKOFF_S[connect_fails - 1] if connect_fails < CONNECT_MAX_TRIES else None
                else:
                    transport_fails += 1
                    wait = TRANSPORT_BACKOFF_S[transport_fails - 1] if transport_fails < TRANSPORT_MAX_TRIES else None
                error_type = f"{type(exc).__name__}:{type(cause).__name__}" if cause is not None else type(exc).__name__
                st = self.ledger.settle(rid, status=status, timeout_retained=not never_opened)
                self._row(**common, attempt=attempt, status=status, status_code=None,
                          error_type=error_type, cost=st.actual_usd, latency=latency, retry_wait_s=wait)
                if wait is None:
                    raise
                self._wait(wait, exc, attempt)
                continue
            except Exception as exc:  # B2-R3: never leave the reservation open
                latency = time.perf_counter() - t0
                headers = _headers_from_exception(exc)
                self._set_rate_limits(headers)
                st = self.ledger.settle(rid, status="error", timeout_retained=True)
                self._row(**common, attempt=attempt, status="error", status_code=_extract_status_code(exc),
                          error_type=type(exc).__name__, cost=st.actual_usd, latency=latency, headers=headers)
                raise

            latency = time.perf_counter() - t0
            headers = getattr(raw, "headers", None)
            self._set_rate_limits(headers)
            try:
                completion = raw.parse()
                if getattr(completion, "usage", None) is None:  # B2-R8: usage missing = usage unknown
                    raise AzureReplyError("HTTP 200 reply without usage")
                usage = usage_from_completion(completion)
                model_ret = getattr(completion, "model", None)
                model_ret = None if model_ret is None else str(model_ret)
            except Exception as exc:  # B2-R3: usage unknown -> keep the full reservation
                st = self.ledger.settle(rid, status="error", timeout_retained=True)
                self._row(**common, attempt=attempt, status="error", status_code=200,
                          error_type=type(exc).__name__, cost=st.actual_usd, latency=latency, headers=headers)
                raise
            tokens = {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cache_read_input_tokens": usage.cache_read_input_tokens,
                "cache_creation_input_tokens": usage.cache_creation_input_tokens,
            }
            try:
                self._guard.check(deployment=model_req, returned_model=model_ret, lane=self.lane)
            except ModelVersionChangedError as exc:
                st = self.ledger.settle(rid, **tokens, status="model_version_changed")
                self._row(**common, attempt=attempt, status="model_version_changed", status_code=200,
                          error_type=type(exc).__name__, cost=st.actual_usd, latency=latency,
                          model_returned=model_ret, usage=usage, headers=headers)
                raise
            try:
                reply = translate_reply(completion, forced_name=forced, usage=usage, stats=self.stats)
            except Exception as exc:  # D6 / B2-R3: usage known -> settle the real tokens
                err = "unexpected_finish_reason" if isinstance(exc, AzureReplyError) else type(exc).__name__
                st = self.ledger.settle(rid, **tokens, status="error")
                self._row(**common, attempt=attempt, status="error", status_code=200, error_type=err,
                          cost=st.actual_usd, latency=latency, model_returned=model_ret, usage=usage, headers=headers)
                raise
            refused = reply.stop_reason == "refusal"
            call_status = "model_refusal" if refused else "ok"
            st = self.ledger.settle(rid, **tokens, status=call_status)
            self._row(**common, attempt=attempt, status=call_status, status_code=200,
                      error_type="model_refusal" if refused else None, cost=st.actual_usd, latency=latency,
                      model_returned=model_ret, usage=usage, headers=headers)
            return reply


# --------------------------------------------------------------------------- factories
def make_azure_openai_sdk(timeout_s: float | None, *, http_client: Any = None) -> openai.OpenAI:
    """Synchronous openai.OpenAI on the Azure v1 base_url; endpoint and key from the environment at call time."""
    endpoint, key = azure_credentials()
    kwargs: dict[str, Any] = {
        "base_url": azure_v1_base_url(endpoint),
        "api_key": key,
        "max_retries": 0,
        "timeout": timeout_s,
    }
    if http_client is not None:  # tests only: an httpx.Client on MockTransport
        kwargs["http_client"] = http_client
    return openai.OpenAI(**kwargs)


def azure_answer_client(
    sdk_client: Any,
    *,
    ledger: Any,
    usage_log: Any,
    lane: str,
    timeout_s: float | None,
    default_max_tokens: int | None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> AzureMessagesClient:
    """S11G1-05 / D1: the given SDK client (else a new Azure one) plus one new ModelVersionGuard per client."""
    sdk = sdk_client if sdk_client is not None else make_azure_openai_sdk(timeout_s)
    return AzureMessagesClient(
        sdk,
        ledger=ledger,
        usage_log=usage_log,
        lane=lane,
        timeout_s=timeout_s,
        default_max_tokens=default_max_tokens,
        guard=ModelVersionGuard(expected_models=EXPECTED_AZURE_ANSWER_MODELS),
        sleep_fn=sleep_fn,
    )


__all__ = [
    "AzureMessagesClient",
    "AzureReply",
    "AzureReplyError",
    "AzureUsage",
    "RATE_LIMIT_HEADERS",
    "TextBlock",
    "ToolUseBlock",
    "azure_answer_client",
    "make_azure_openai_sdk",
    "translate_reply",
    "translate_request",
    "usage_from_completion",
]
