"""Resilient, budgeted, logged API client wrappers for Part II (Anthropic, LiteLLM, Azure judge)."""
from __future__ import annotations

import asyncio
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import logging
import math
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable
import uuid

# Use LiteLLM's bundled model cost map instead of fetching raw.githubusercontent.com on import.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import anthropic
import httpx

try:
    from openai import APITimeoutError as _OpenAITimeoutError, OpenAIError as _OpenAIError
except ImportError:  # pragma: no cover
    class _OpenAIError(Exception):  # type: ignore[no-redef]
        pass

    class _OpenAITimeoutError(Exception):  # type: ignore[no-redef]
        pass

try:
    from openai import APIConnectionError as _OpenAIConnectionError
except ImportError:  # pragma: no cover
    class _OpenAIConnectionError(Exception):  # type: ignore[no-redef]
        pass

if __package__ in (None, ""):
    _repo_root = str(Path(__file__).resolve().parents[1])
    if _repo_root not in sys.path:
        sys.path.insert(0, _repo_root)

from eval.s11.ledger import (  # noqa: E402
    CapExceededError,
    CostLedger,
    Reservation,
    UsageLogger,
    count_chars_in_payload,
    estimate_input_tokens,
    normalize_model_name,
    now_utc_iso,
)

log = logging.getLogger("pageindex.client")

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_SCHEDULE: tuple[float, ...] = (2.0, 4.0, 8.0)

# S11b3 V2-04a: tree-lane wrapper retry on HTTP 429 / 5xx (incl. 529) before PageIndex sees the error.
TREE_RETRY_MAX_TRIES = 5
TREE_RETRY_BACKOFF_S: tuple[float, ...] = (5.0, 10.0, 20.0, 40.0, 60.0)
TREE_RETRY_AFTER_CAP_S = 60.0
# S11b3 V2-03 / R-01: bounds of the tree-lane concurrency limit N (N-1 async slots + 1 sync slot).
TREE_MAX_CONCURRENCY_MIN = 2
TREE_MAX_CONCURRENCY_MAX = 64

# S11b3 V2-04b: Anthropic rate-limit response headers -> usage-line fields.
_RATELIMIT_HEADER_FIELDS: tuple[tuple[str, str], ...] = (
    ("anthropic-ratelimit-requests-limit", "ratelimit_requests_limit"),
    ("anthropic-ratelimit-requests-remaining", "ratelimit_requests_remaining"),
    ("anthropic-ratelimit-input-tokens-limit", "ratelimit_input_tokens_limit"),
    ("anthropic-ratelimit-input-tokens-remaining", "ratelimit_input_tokens_remaining"),
    ("anthropic-ratelimit-output-tokens-limit", "ratelimit_output_tokens_limit"),
    ("anthropic-ratelimit-output-tokens-remaining", "ratelimit_output_tokens_remaining"),
)


class ModelVersionChangedError(_OpenAIError, RuntimeError):
    """Raised immediately when an Azure deployment returns a different model version."""

    def __init__(
        self,
        *,
        deployment: str,
        expected_model: str,
        observed_model: str | None,
        lane: str,
    ) -> None:
        self.deployment = deployment
        self.expected_model = expected_model
        self.observed_model = observed_model
        self.lane = lane
        super().__init__(
            f"Model version drift on {lane} deployment {deployment!r}: "
            f"expected {expected_model!r}, got {observed_model!r}"
        )


class ExpectedModelMismatchError(ModelVersionChangedError):
    """An Azure response failed the judging run's fixed model expectation."""


def _extract_status_code(exc: BaseException) -> int | None:
    code = getattr(exc, "status_code", None)
    if code is not None:
        try:
            return int(code)
        except (TypeError, ValueError):
            pass
    resp = getattr(exc, "response", None)
    if resp is not None:
        code = getattr(resp, "status_code", None)
        if code is not None:
            try:
                return int(code)
            except (TypeError, ValueError):
                pass
    return None


def _is_timeout_exception(exc: BaseException) -> bool:
    return isinstance(exc, (TimeoutError, httpx.TimeoutException, anthropic.APITimeoutError, _OpenAITimeoutError))


def _is_connection_exception(exc: BaseException) -> bool:
    if _is_timeout_exception(exc):
        return False
    return isinstance(exc, (anthropic.APIConnectionError, httpx.TransportError, ConnectionError))


def _classify_anthropic_exception(exc: BaseException) -> tuple[str, int | None, bool, bool]:
    """Return (status, status_code, is_timeout, retryable)."""
    if _is_timeout_exception(exc):
        return "timeout", _extract_status_code(exc), True, True
    code = _extract_status_code(exc)
    if code is not None:
        retryable = code in (408, 429) or code >= 500
        return "error", code, False, retryable
    if _is_connection_exception(exc):
        return "error", None, False, True
    return "error", None, False, False


def _has_cache_control(obj: Any) -> bool:
    if isinstance(obj, dict):
        if "cache_control" in obj:
            return True
        return any(_has_cache_control(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(_has_cache_control(x) for x in obj)
    return False


def _usage_ints(usage: Any) -> tuple[int, int, int, int]:
    """Extract (input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens)."""
    if usage is None:
        return 0, 0, 0, 0
    if isinstance(usage, dict):
        get = usage.get
    else:
        get = lambda k, d=0: getattr(usage, k, d)
    inp = int(get("input_tokens", None) or get("prompt_tokens", None) or 0)
    out = int(get("output_tokens", None) or get("completion_tokens", None) or 0)
    cr = int(get("cache_read_input_tokens", None) or 0)
    if cr == 0:
        details = get("prompt_tokens_details", None)
        if isinstance(details, dict):
            cr = int(details.get("cached_tokens", None) or 0)
        elif details is not None:
            cr = int(getattr(details, "cached_tokens", None) or 0)
    cw = int(get("cache_creation_input_tokens", None) or 0)
    return inp, out, cr, cw


def _extract_effort(kwargs: dict[str, Any]) -> str | None:
    cfg = kwargs.get("output_config")
    if cfg is None:
        return None
    val = cfg.get("effort") if isinstance(cfg, dict) else getattr(cfg, "effort", None)
    return None if val is None else str(val)


def _extract_thinking_tokens(usage: Any) -> int | None:
    if usage is None:
        return None
    details = (
        usage.get("output_tokens_details")
        if isinstance(usage, dict)
        else getattr(usage, "output_tokens_details", None)
    )
    if details is None:
        return None
    tt = (
        details.get("thinking_tokens")
        if isinstance(details, dict)
        else getattr(details, "thinking_tokens", None)
    )
    if tt is None or isinstance(tt, bool):
        return None
    return int(tt)


def _assert_ends_with_user(messages: Any) -> None:
    """Guard against assistant-ending messages (prefill 400 on Sonnet/Haiku 5.5)."""
    if messages is None:
        raise ValueError("Anthropic call requires a non-empty messages sequence ending with role='user'")
    seq = list(messages) if not isinstance(messages, (list, tuple)) else messages
    if not seq:
        raise ValueError("Anthropic call requires a non-empty messages sequence ending with role='user'")
    last = seq[-1]
    role = last.get("role") if isinstance(last, dict) else getattr(last, "role", None)
    if role != "user":
        raise ValueError(f"Anthropic messages must end with role='user' (assistant prefill rejected), got {role!r}")


# --------------------------------------------------------------------------- rate-limit headers (V2-04b)
def _header_lookup(headers: Any, name: str) -> Any:
    """Case-insensitive header value for `name` or LiteLLM's `llm_provider-<name>` copy; None when absent."""
    if headers is None:
        return None
    try:
        items = list(headers.items())
    except (AttributeError, TypeError):
        return None
    wanted = (name, f"llm_provider-{name}")
    for key, val in items:
        if isinstance(key, bytes):
            key = key.decode("latin-1")
        if str(key).lower() in wanted:
            return val
    return None


def _parse_header_int(val: Any) -> int | None:
    if val is None:
        return None
    try:
        return int(str(val).strip())
    except (TypeError, ValueError):
        return None


def _parse_header_seconds(val: Any) -> float | None:
    if val is None:
        return None
    try:
        out = float(str(val).strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out) or out < 0:
        return None
    return out


def retry_after_seconds(headers: Any) -> float | None:
    """retry-after in seconds (numeric form only); else retry-after-ms / 1000; else None."""
    secs = _parse_header_seconds(_header_lookup(headers, "retry-after"))
    if secs is not None:
        return secs
    ms = _parse_header_seconds(_header_lookup(headers, "retry-after-ms"))
    return None if ms is None else ms / 1000.0


def ratelimit_fields(headers: Any) -> dict[str, Any]:
    """Map response headers to the 7 optional rate-limit usage fields (None when absent or unparseable)."""
    out: dict[str, Any] = {
        field_name: _parse_header_int(_header_lookup(headers, header_name))
        for header_name, field_name in _RATELIMIT_HEADER_FIELDS
    }
    out["retry_after_s"] = retry_after_seconds(headers)
    return out


def _headers_from_litellm_response(resp: Any) -> Any:
    """LiteLLM success: Anthropic headers live in _hidden_params['additional_headers'] (llm_provider- prefix)."""
    hidden = getattr(resp, "_hidden_params", None)
    if isinstance(hidden, dict):
        return hidden.get("additional_headers") or None
    return None


def _headers_from_exception(exc: BaseException) -> Any:
    """Headers on an error: LiteLLM's litellm_response_headers, else response.headers, else .headers."""
    hdrs = getattr(exc, "litellm_response_headers", None)
    if hdrs:
        return hdrs
    resp = getattr(exc, "response", None)
    hdrs = getattr(resp, "headers", None) if resp is not None else None
    if hdrs:
        return hdrs
    hdrs = getattr(exc, "headers", None)
    return hdrs if hdrs else None


def tree_retry_wait_s(exc: BaseException, attempt: int, *, max_tries: int = TREE_RETRY_MAX_TRIES) -> float | None:
    """V2-04a: seconds to wait before retrying a tree-lane try, or None (no retry).

    Retried: HTTP 429 and any 5xx (529 included). Not retried: 400-404 and other 4xx, timeouts,
    connection errors (LiteLLM's APIConnectionError carries status_code 500 but is not an HTTP reply),
    errors without a status code (e.g. CapExceededError), and the last allowed try.
    """
    if attempt >= max_tries:
        return None
    if _is_timeout_exception(exc):
        return None
    if isinstance(exc, _OpenAIConnectionError) or _is_connection_exception(exc):
        return None
    code = _extract_status_code(exc)
    if code is None or not (code == 429 or 500 <= code <= 599):
        return None
    after = retry_after_seconds(_headers_from_exception(exc))
    if after is not None:
        return min(TREE_RETRY_AFTER_CAP_S, after)
    return TREE_RETRY_BACKOFF_S[min(attempt - 1, len(TREE_RETRY_BACKOFF_S) - 1)]


# --------------------------------------------------------------------------- tree-lane concurrency limit (V2-03)
def _resolve_waiter(fut: "asyncio.Future[None]") -> None:
    if not fut.done():
        fut.set_result(None)


class TreeCallLimiter:
    """Limit concurrent tree-lane calls across threads and across separate asyncio event loops.

    R-01: N-1 slots for async calls plus 1 slot reserved for sync calls, so the total never exceeds N.
    PageIndex runs its sync llm_completion on the event-loop thread; a sync call therefore never waits
    for an async slot (that wait could never end while it blocks the loop), only for the sync slot.
    State is guarded by a threading.Lock (not bound to any loop). Async waiters are (loop, future)
    pairs woken with loop.call_soon_threadsafe; sync waiters wait on a threading.Condition.
    """

    def __init__(self, max_concurrency: int) -> None:
        if (
            isinstance(max_concurrency, bool)
            or not isinstance(max_concurrency, int)
            or not TREE_MAX_CONCURRENCY_MIN <= max_concurrency <= TREE_MAX_CONCURRENCY_MAX
        ):
            raise ValueError(
                f"max_concurrency must be an integer in {TREE_MAX_CONCURRENCY_MIN}..{TREE_MAX_CONCURRENCY_MAX}, "
                f"got {max_concurrency!r}"
            )
        self.max_concurrency = max_concurrency
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._async_free = max_concurrency - 1
        self._sync_free = 1
        self._waiters: deque[list[Any]] = deque()
        self._in_use = 0
        self._async_in_use = 0
        self.peak_in_use = 0
        self.peak_async_in_use = 0

    @property
    def in_use(self) -> int:
        with self._lock:
            return self._in_use

    @property
    def async_in_use(self) -> int:
        with self._lock:
            return self._async_in_use

    def _take_unlocked(self, is_async: bool) -> None:
        self._in_use += 1
        self.peak_in_use = max(self.peak_in_use, self._in_use)
        if is_async:
            self._async_in_use += 1
            self.peak_async_in_use = max(self.peak_async_in_use, self._async_in_use)

    def acquire_sync(self) -> str:
        with self._cond:
            while self._sync_free == 0:
                self._cond.wait()
            self._sync_free -= 1
            self._take_unlocked(False)
        return "sync"

    async def acquire_async(self) -> str:
        loop = asyncio.get_running_loop()
        with self._lock:
            if self._async_free > 0 and not self._waiters:
                self._async_free -= 1
                self._take_unlocked(True)
                return "async"
            waiter: list[Any] = [loop, loop.create_future(), False]
            self._waiters.append(waiter)
        try:
            await waiter[1]
        except BaseException:
            with self._lock:
                granted = bool(waiter[2])
                if not granted:
                    try:
                        self._waiters.remove(waiter)
                    except ValueError:
                        pass
            if granted:
                self.release("async")
            raise
        return "async"

    def release(self, kind: str) -> None:
        with self._cond:
            if kind == "sync":
                self._sync_free += 1
                self._in_use -= 1
                self._cond.notify_all()
                return
            while self._waiters:
                waiter = self._waiters.popleft()
                waiter[2] = True
                try:
                    waiter[0].call_soon_threadsafe(_resolve_waiter, waiter[1])
                except RuntimeError:  # waiter's loop already closed
                    waiter[2] = False
                    continue
                return  # slot handed straight to the waiter; counts unchanged
            self._async_free += 1
            self._in_use -= 1
            self._async_in_use -= 1


class _MessagesProxy:
    def __init__(self, parent: "AnthropicRetryClient") -> None:
        self._parent = parent

    def create(self, **kwargs: Any) -> Any:
        return self._parent._create_message(**kwargs)

    def count_tokens(self, **kwargs: Any) -> Any:
        return self._parent._count_tokens(**kwargs)


class AnthropicRetryClient:
    """Drop-in Anthropic client wrapper with per-attempt cost reservation, backoff retry, and JSONL logging."""

    def __init__(
        self,
        sdk_client: Any,
        *,
        ledger: CostLedger,
        usage_log: UsageLogger,
        lane: str,
        timeout_s: float | None = None,
        default_max_tokens: int | None = None,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_schedule: tuple[float, ...] = DEFAULT_BACKOFF_SCHEDULE,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._sdk = sdk_client
        self.ledger = ledger
        self.usage_log = usage_log
        self.lane = lane
        self.timeout_s = timeout_s
        self.default_max_tokens = default_max_tokens
        self.max_attempts = max(1, int(max_attempts))
        self.backoff_schedule = tuple(backoff_schedule)
        self._sleep = sleep_fn
        self.retries = 0
        self.messages = _MessagesProxy(self)

    def _sdk_call(self, method: str, kwargs: dict[str, Any]) -> tuple[Any, Any]:
        """Call messages.<method>; use with_raw_response when the SDK offers it (R-02) to read headers.

        Returns (parsed response, response headers or None). Test fakes without with_raw_response keep
        the plain call and log null rate-limit fields.
        """
        messages_api = self._sdk.messages
        raw_api = getattr(messages_api, "with_raw_response", None)
        raw_fn = getattr(raw_api, method, None) if raw_api is not None else None
        if callable(raw_fn):
            raw = raw_fn(**kwargs)
            return raw.parse(), getattr(raw, "headers", None)
        return getattr(messages_api, method)(**kwargs), None

    def _create_message(self, **kwargs: Any) -> Any:
        _assert_ends_with_user(kwargs.get("messages"))
        call_id = f"ant-{uuid.uuid4().hex[:12]}"
        model_req = str(kwargs.get("model") or "")
        effective_timeout = kwargs.get("timeout", self.timeout_s)
        effort = _extract_effort(kwargs)
        max_tokens = kwargs.get("max_tokens") or self.default_max_tokens
        if max_tokens is None or int(max_tokens) <= 0:
            raise ValueError(f"Anthropic call requires positive max_tokens, got {max_tokens!r}")
        max_tokens = int(max_tokens)

        payload_chars = count_chars_in_payload(
            {
                "system": kwargs.get("system"),
                "messages": kwargs.get("messages"),
                "tools": kwargs.get("tools"),
            }
        )
        input_est = estimate_input_tokens(payload_chars)
        cache_ctrl = _has_cache_control({"system": kwargs.get("system"), "messages": kwargs.get("messages"), "tools": kwargs.get("tools")})

        for attempt in range(1, self.max_attempts + 1):
            try:
                res = self.ledger.reserve(
                    call_id=call_id,
                    lane=self.lane,
                    model=model_req,
                    attempt=attempt,
                    input_estimate=input_est,
                    max_tokens=max_tokens,
                    max_tokens_source="explicit",
                    has_cache_control=cache_ctrl,
                )
            except CapExceededError as exc:
                self.usage_log.log(
                    provider="anthropic",
                    lane=self.lane,
                    model_requested=model_req,
                    model_returned=None,
                    attempt=attempt,
                    status="cap_refused",
                    status_code=None,
                    error_type=type(exc).__name__,
                    cost_usd=0.0,
                    latency_s=0.0,
                    timeout_s=effective_timeout,
                    call_id=call_id,
                    effort=effort,
                    thinking_tokens=None,
                )
                raise

            t0 = time.perf_counter()
            try:
                resp, resp_headers = self._sdk_call("create", kwargs)
            except Exception as exc:
                latency = time.perf_counter() - t0
                status, status_code, is_timeout, retryable = _classify_anthropic_exception(exc)
                st = self.ledger.settle(
                    res.reservation_id,
                    status=status,
                    timeout_retained=is_timeout,
                )
                self.usage_log.log(
                    provider="anthropic",
                    lane=self.lane,
                    model_requested=model_req,
                    model_returned=None,
                    attempt=attempt,
                    status=status,
                    status_code=status_code,
                    error_type=type(exc).__name__,
                    cost_usd=float(st.actual_usd),
                    latency_s=latency,
                    timeout_s=effective_timeout,
                    call_id=call_id,
                    effort=effort,
                    thinking_tokens=None,
                    **ratelimit_fields(_headers_from_exception(exc)),
                )
                if retryable and attempt < self.max_attempts:
                    delay = self.backoff_schedule[min(attempt - 1, len(self.backoff_schedule) - 1)]
                    self.retries += 1
                    log.warning(
                        "Anthropic %s call retrying attempt %d/%d after %s (sleep %.1fs)",
                        self.lane,
                        attempt + 1,
                        self.max_attempts,
                        type(exc).__name__,
                        delay,
                    )
                    self._sleep(delay)
                    continue
                raise

            latency = time.perf_counter() - t0
            model_ret = getattr(resp, "model", None)
            stop_reason = getattr(resp, "stop_reason", None)
            usage_obj = getattr(resp, "usage", None)
            inp, out, cr, cw = _usage_ints(usage_obj)
            thinking_toks = _extract_thinking_tokens(usage_obj)
            if stop_reason == "refusal":
                call_status = "model_refusal"
                err_type: str | None = "model_refusal"
            elif stop_reason == "model_context_window_exceeded":
                call_status = "model_context_window_exceeded"
                err_type = "model_context_window_exceeded"
            else:
                call_status = "ok"
                err_type = None
            st = self.ledger.settle(
                res.reservation_id,
                input_tokens=inp,
                output_tokens=out,
                cache_read_input_tokens=cr,
                cache_creation_input_tokens=cw,
                status=call_status,
            )
            self.usage_log.log(
                provider="anthropic",
                lane=self.lane,
                model_requested=model_req,
                model_returned=model_ret,
                attempt=attempt,
                status=call_status,
                status_code=200,
                error_type=err_type,
                input_tokens=inp,
                output_tokens=out,
                cache_read_input_tokens=cr,
                cache_creation_input_tokens=cw,
                cost_usd=float(st.actual_usd),
                latency_s=latency,
                timeout_s=effective_timeout,
                call_id=call_id,
                effort=effort,
                thinking_tokens=thinking_toks,
                **ratelimit_fields(resp_headers),
            )
            return resp

    def _count_tokens(self, **kwargs: Any) -> Any:
        """Count prompt tokens via Anthropic count_tokens without ledger reserve (cost=0)."""
        _assert_ends_with_user(kwargs.get("messages"))
        call_id = f"ant-{uuid.uuid4().hex[:12]}"
        model_req = str(kwargs.get("model") or "")
        effective_timeout = kwargs.get("timeout", self.timeout_s)
        effort = _extract_effort(kwargs)

        for attempt in range(1, self.max_attempts + 1):
            t0 = time.perf_counter()
            try:
                resp, resp_headers = self._sdk_call("count_tokens", kwargs)
            except Exception as exc:
                latency = time.perf_counter() - t0
                status, status_code, _is_timeout, retryable = _classify_anthropic_exception(exc)
                self.usage_log.log(
                    provider="anthropic",
                    lane="count_tokens",
                    model_requested=model_req,
                    model_returned=None,
                    attempt=attempt,
                    status=status,
                    status_code=status_code,
                    error_type=type(exc).__name__,
                    cost_usd=0.0,
                    latency_s=latency,
                    timeout_s=effective_timeout,
                    call_id=call_id,
                    effort=effort,
                    thinking_tokens=None,
                    **ratelimit_fields(_headers_from_exception(exc)),
                )
                if retryable and attempt < self.max_attempts:
                    delay = self.backoff_schedule[min(attempt - 1, len(self.backoff_schedule) - 1)]
                    self.retries += 1
                    self._sleep(delay)
                    continue
                raise

            latency = time.perf_counter() - t0
            inp = int(getattr(resp, "input_tokens", 0) or 0)
            self.usage_log.log(
                provider="anthropic",
                lane="count_tokens",
                model_requested=model_req,
                model_returned=None,
                attempt=attempt,
                status="ok",
                status_code=200,
                error_type=None,
                input_tokens=inp,
                output_tokens=0,
                cache_read_input_tokens=0,
                cache_creation_input_tokens=0,
                cost_usd=0.0,
                latency_s=latency,
                timeout_s=effective_timeout,
                call_id=call_id,
                effort=effort,
                thinking_tokens=None,
                **ratelimit_fields(resp_headers),
            )
            return resp


# --------------------------------------------------------------------------- LiteLLM / PageIndex hook
def _provider_for_litellm_model(model: str) -> str:
    return "azure_openai" if model.startswith("openai/") else "anthropic"


@dataclass
class _PendingLiteLLMCall:
    call_id: str
    lane: str
    provider: str
    model_requested: str
    timeout_s: float | None
    started_perf: float
    reservation: Reservation | None
    billable: bool
    attempt: int = 1


@dataclass
class LiteLLMHookState:
    ledger: CostLedger
    usage_log: UsageLogger
    tree_reserve_max_tokens: int
    lane: str = "tree"
    lock: threading.Lock = field(default_factory=threading.Lock)
    _cond: threading.Condition = field(init=False, repr=False)
    tracked_reservation_ids: list[str] = field(default_factory=list)
    refusal_error: BaseException | None = None
    open_reservations: list[str] = field(default_factory=list)
    wrapper_calls: int = 0
    custom_logger_calls: int = 0
    fewer_logger_events: bool = False
    bypass_detected: bool = False
    limiter: TreeCallLimiter | None = None
    _seen_logger_call_ids: set[str] = field(default_factory=set, repr=False)

    def __post_init__(self) -> None:
        self._cond = threading.Condition(self.lock)

    def record_refusal(self, exc: BaseException) -> None:
        with self._cond:
            if self.refusal_error is None:
                self.refusal_error = exc

    def record_custom_logger_event(self, call_id: str | None = None) -> None:
        with self._cond:
            if call_id:
                if call_id in self._seen_logger_call_ids:
                    return
                self._seen_logger_call_ids.add(call_id)
            self.custom_logger_calls += 1
            self._cond.notify_all()

    def wait_for_custom_logger(self, timeout_s: float) -> None:
        """Wait up to timeout_s while CustomLogger count lags wrapper_calls."""
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        with self._cond:
            while self.custom_logger_calls < self.wrapper_calls:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(timeout=remaining)

    def start_attempt(
        self,
        *,
        call_id: str,
        model: str,
        messages: Any,
        kwargs: dict[str, Any],
        attempt: int = 1,
    ) -> _PendingLiteLLMCall:
        provider = _provider_for_litellm_model(model)
        norm = normalize_model_name(model)
        billable = self.ledger.is_billable(norm)
        timeout_s = kwargs.get("timeout")
        explicit_max = kwargs.get("max_tokens")
        if explicit_max is not None:
            max_tokens = int(explicit_max)
            max_tokens_source = "explicit"
        else:
            max_tokens = self.tree_reserve_max_tokens
            max_tokens_source = "tree_reserve_max_tokens"

        reservation: Reservation | None = None
        if billable:
            chars = count_chars_in_payload({"messages": messages, "tools": kwargs.get("tools")})
            input_est = estimate_input_tokens(chars)
            try:
                reservation = self.ledger.reserve(
                    call_id=call_id,
                    lane=self.lane,
                    model=norm,
                    attempt=attempt,
                    input_estimate=input_est,
                    max_tokens=max_tokens,
                    max_tokens_source=max_tokens_source,
                    has_cache_control=_has_cache_control({"messages": messages, "tools": kwargs.get("tools")}),
                )
            except CapExceededError as exc:
                self.record_refusal(exc)
                self.usage_log.log(
                    provider=provider,
                    lane=self.lane,
                    model_requested=model,
                    model_returned=None,
                    attempt=attempt,
                    status="cap_refused",
                    status_code=None,
                    error_type=type(exc).__name__,
                    cost_usd=0.0,
                    latency_s=0.0,
                    timeout_s=timeout_s,
                    call_id=call_id,
                )
                raise

        entry = _PendingLiteLLMCall(
            call_id=call_id,
            lane=self.lane,
            provider=provider,
            model_requested=model,
            timeout_s=timeout_s,
            started_perf=time.perf_counter(),
            reservation=reservation,
            billable=billable,
            attempt=attempt,
        )
        with self._cond:
            self.wrapper_calls += 1
            if reservation is not None:
                self.tracked_reservation_ids.append(reservation.reservation_id)
            self._cond.notify_all()
        return entry

    def handle_success(self, entry: _PendingLiteLLMCall, response_obj: Any) -> None:
        latency = max(0.0, time.perf_counter() - entry.started_perf)
        model_ret = getattr(response_obj, "model", None)
        inp, out, cr, cw = _usage_ints(getattr(response_obj, "usage", None))
        if entry.provider == "azure_openai":
            # S11G1-09: OpenAI prompt_tokens already include the cached tokens; bill them once (as cache read).
            if cr > inp:
                log.warning("tree call %s: cached tokens %d exceed prompt tokens %d; input set to 0",
                            entry.call_id, cr, inp)
            inp = max(0, inp - cr)
        cost_usd: float | None = None
        if entry.reservation is not None:
            st = self.ledger.settle(
                entry.reservation.reservation_id,
                input_tokens=inp,
                output_tokens=out,
                cache_read_input_tokens=cr,
                cache_creation_input_tokens=cw,
                status="ok",
            )
            cost_usd = float(st.actual_usd)
        self.usage_log.log(
            provider=entry.provider,
            lane=entry.lane,
            model_requested=entry.model_requested,
            model_returned=model_ret,
            attempt=entry.attempt,
            status="ok",
            status_code=200,
            error_type=None,
            input_tokens=inp,
            output_tokens=out,
            cache_read_input_tokens=cr,
            cache_creation_input_tokens=cw,
            cost_usd=cost_usd,
            latency_s=latency,
            timeout_s=entry.timeout_s,
            call_id=entry.call_id,
            **ratelimit_fields(_headers_from_litellm_response(response_obj)),
        )

    def handle_failure(
        self,
        entry: _PendingLiteLLMCall,
        exception: BaseException,
        *,
        retry_wait_s: float | None = None,
    ) -> None:
        latency = max(0.0, time.perf_counter() - entry.started_perf)
        is_timeout = _is_timeout_exception(exception)
        status = "timeout" if is_timeout else "error"
        status_code = _extract_status_code(exception)
        error_type = type(exception).__name__
        cost_usd: float | None = None
        if entry.reservation is not None:
            st = self.ledger.settle(
                entry.reservation.reservation_id,
                status=status,
                timeout_retained=is_timeout,
            )
            cost_usd = float(st.actual_usd)
        self.usage_log.log(
            provider=entry.provider,
            lane=entry.lane,
            model_requested=entry.model_requested,
            model_returned=None,
            attempt=entry.attempt,
            status=status,
            status_code=status_code,
            error_type=error_type,
            cost_usd=cost_usd,
            latency_s=latency,
            timeout_s=entry.timeout_s,
            call_id=entry.call_id,
            retry_wait_s=retry_wait_s,
            **ratelimit_fields(_headers_from_exception(exception)),
        )


def _call_id_from_litellm_kwargs(kwargs: Any) -> str | None:
    if not isinstance(kwargs, dict):
        return None
    cid = kwargs.get("litellm_call_id")
    if cid:
        return str(cid)
    params = kwargs.get("litellm_params")
    if isinstance(params, dict) and params.get("litellm_call_id"):
        return str(params["litellm_call_id"])
    return None


def _build_custom_logger(state: LiteLLMHookState, litellm_mod: Any):
    """Cross-check CustomLogger that counts LiteLLM events independently of the wrapper."""
    base_cls: type = object
    try:
        from litellm.integrations.custom_logger import CustomLogger  # type: ignore

        base_cls = CustomLogger
    except Exception:
        base_cls = getattr(litellm_mod, "CustomLogger", object) or object

    class PageIndexLiteLLMLogger(base_cls):  # type: ignore[misc,valid-type]
        def __init__(self) -> None:
            if base_cls is not object:
                super().__init__(message_logging=True)
            self._state = state

        def log_pre_api_call(self, model, messages, kwargs):
            return None

        def log_success_event(self, kwargs, response_obj, start_time, end_time):
            self._state.record_custom_logger_event(_call_id_from_litellm_kwargs(kwargs))

        async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
            self._state.record_custom_logger_event(_call_id_from_litellm_kwargs(kwargs))

        def log_failure_event(self, kwargs, response_obj, start_time, end_time):
            self._state.record_custom_logger_event(_call_id_from_litellm_kwargs(kwargs))

        async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
            self._state.record_custom_logger_event(_call_id_from_litellm_kwargs(kwargs))

    return PageIndexLiteLLMLogger()


def _flush_litellm_async_worker(timeout_s: float) -> None:
    """Drain LiteLLM's GLOBAL_LOGGING_WORKER queue on a fresh loop when no loop is running."""
    try:
        asyncio.get_running_loop()
        return
    except RuntimeError:
        pass
    try:
        from litellm.litellm_core_utils.logging_worker import GLOBAL_LOGGING_WORKER  # type: ignore
    except Exception:
        return
    q = getattr(GLOBAL_LOGGING_WORKER, "_queue", None)
    if q is None:
        return
    try:
        asyncio.run(asyncio.wait_for(GLOBAL_LOGGING_WORKER.flush(), timeout=max(0.1, float(timeout_s))))
    except Exception:
        pass


def _attach_logger(litellm_mod: Any, logger_obj: Any) -> list[str] | None:
    mgr = getattr(litellm_mod, "logging_callback_manager", None)
    if mgr is not None and hasattr(mgr, "add_litellm_callback"):
        mgr.add_litellm_callback(logger_obj)
        return None
    orig_callbacks = list(getattr(litellm_mod, "callbacks", []) or [])
    litellm_mod.callbacks = [*orig_callbacks, logger_obj]
    return orig_callbacks


def _detach_logger(litellm_mod: Any, logger_obj: Any, orig_callbacks: list[str] | None) -> None:
    mgr = getattr(litellm_mod, "logging_callback_manager", None)
    if mgr is not None and hasattr(mgr, "remove_callback_from_all_lists"):
        mgr.remove_callback_from_all_lists(logger_obj, require_self=False)
    if orig_callbacks is not None:
        litellm_mod.callbacks = orig_callbacks
    for attr in ("callbacks", "input_callback", "_async_input_callback", "success_callback", "failure_callback",
                 "_async_success_callback", "_async_failure_callback"):
        lst = getattr(litellm_mod, attr, None)
        if isinstance(lst, list):
            while logger_obj in lst:
                lst.remove(logger_obj)


@contextmanager
def litellm_usage_logger(
    ledger: CostLedger,
    usage_log: UsageLogger,
    *,
    tree_reserve_max_tokens: int = 32000,
    lane: str = "tree",
    settle_timeout_s: float = 10.0,
    litellm_module: Any = None,
    call_timeout_s: float | None = None,
    max_concurrency: int | None = None,
    max_tries: int = TREE_RETRY_MAX_TRIES,
    sleep_fn: Callable[[float], Any] = time.sleep,
    async_sleep_fn: Callable[[float], Any] = asyncio.sleep,
):
    """Wrap litellm.completion / acompletion as primary accounting path with CustomLogger cross-check.

    S11b3: call_timeout_s (V2-02) is forced into every call when given; max_concurrency (V2-03) limits
    concurrent calls with TreeCallLimiter; HTTP 429/5xx are retried up to max_tries tries (V2-04a), each
    try reserved and settled separately, the last error re-raised unchanged. A slot is held only while a
    try runs (not during the wait), and latency starts after the slot is acquired.
    """
    limiter = TreeCallLimiter(max_concurrency) if max_concurrency is not None else None
    tries = max(1, int(max_tries))
    using_real_litellm = litellm_module is None
    if litellm_module is None:
        try:
            import litellm as litellm_module  # type: ignore
        except ImportError:
            if os.environ.get("REGCLAW_STUB") == "1":
                yield LiteLLMHookState(
                    ledger=ledger,
                    usage_log=usage_log,
                    tree_reserve_max_tokens=tree_reserve_max_tokens,
                    lane=lane,
                )
                return
            raise

    state = LiteLLMHookState(
        ledger=ledger,
        usage_log=usage_log,
        tree_reserve_max_tokens=tree_reserve_max_tokens,
        lane=lane,
        limiter=limiter,
    )
    logger_obj = _build_custom_logger(state, litellm_module)
    orig_completion = litellm_module.completion
    orig_acompletion = getattr(litellm_module, "acompletion", None)
    orig_callbacks = _attach_logger(litellm_module, logger_obj)

    def _prepare(args: tuple[Any, ...], kwargs: dict[str, Any]) -> tuple[str, str, Any, dict[str, Any]]:
        call_kwargs = dict(kwargs)
        base_id = str(call_kwargs.get("litellm_call_id") or f"ltm-{uuid.uuid4().hex[:12]}")
        if call_timeout_s is not None:
            call_kwargs["timeout"] = call_timeout_s
        model = str(args[0] if args else call_kwargs.get("model") or "")
        messages = args[1] if len(args) > 1 else call_kwargs.get("messages")
        return base_id, model, messages, call_kwargs

    def _try_kwargs(base_id: str, attempt: int, call_kwargs: dict[str, Any]) -> dict[str, Any]:
        # One LiteLLM call id per HTTP try, so the CustomLogger cross-check counts every try (R-07);
        # usage/ledger rows keep base_id as call_id with attempt = try number.
        kw = dict(call_kwargs)
        kw["litellm_call_id"] = base_id if attempt == 1 else f"{base_id}-a{attempt}"
        return kw

    def wrapped_completion(*args: Any, **kwargs: Any) -> Any:
        base_id, model, messages, call_kwargs = _prepare(args, kwargs)
        attempt = 1
        while True:
            kind = limiter.acquire_sync() if limiter is not None else None
            wait: float | None = None
            try:
                kw = _try_kwargs(base_id, attempt, call_kwargs)
                entry = state.start_attempt(call_id=base_id, model=model, messages=messages, kwargs=kw, attempt=attempt)
                try:
                    resp = orig_completion(*args, **kw)
                except Exception as exc:
                    wait = tree_retry_wait_s(exc, attempt, max_tries=tries)
                    state.handle_failure(entry, exc, retry_wait_s=wait)
                    if wait is None:
                        raise
                else:
                    state.handle_success(entry, resp)
                    return resp
            finally:
                if kind is not None:
                    limiter.release(kind)
            log.warning("tree call %s: HTTP retry %d/%d after %.1fs", base_id, attempt + 1, tries, wait)
            sleep_fn(wait)
            attempt += 1

    async def wrapped_acompletion(*args: Any, **kwargs: Any) -> Any:
        assert orig_acompletion is not None
        base_id, model, messages, call_kwargs = _prepare(args, kwargs)
        attempt = 1
        while True:
            kind = await limiter.acquire_async() if limiter is not None else None
            wait: float | None = None
            try:
                kw = _try_kwargs(base_id, attempt, call_kwargs)
                entry = state.start_attempt(call_id=base_id, model=model, messages=messages, kwargs=kw, attempt=attempt)
                try:
                    resp = await orig_acompletion(*args, **kw)
                except Exception as exc:
                    wait = tree_retry_wait_s(exc, attempt, max_tries=tries)
                    state.handle_failure(entry, exc, retry_wait_s=wait)
                    if wait is None:
                        raise
                else:
                    state.handle_success(entry, resp)
                    return resp
            finally:
                if kind is not None:
                    limiter.release(kind)
            log.warning("tree call %s: HTTP retry %d/%d after %.1fs", base_id, attempt + 1, tries, wait)
            await async_sleep_fn(wait)
            attempt += 1

    litellm_module.completion = wrapped_completion
    if orig_acompletion is not None:
        litellm_module.acompletion = wrapped_acompletion

    try:
        yield state
    finally:
        litellm_module.completion = orig_completion
        if orig_acompletion is not None:
            litellm_module.acompletion = orig_acompletion
        if using_real_litellm or getattr(litellm_module, "__name__", None) == "litellm":
            _flush_litellm_async_worker(settle_timeout_s)
        state.wait_for_custom_logger(settle_timeout_s)
        state.open_reservations = ledger.open_reservation_ids(state.tracked_reservation_ids)
        if state.custom_logger_calls > state.wrapper_calls:
            state.bypass_detected = True
            log.error(
                "LiteLLM CustomLogger counted more calls (%d) than wrapper (%d); call path bypassed wrapper",
                state.custom_logger_calls,
                state.wrapper_calls,
            )
        elif state.custom_logger_calls < state.wrapper_calls:
            state.fewer_logger_events = True
            log.warning(
                "LiteLLM CustomLogger counted fewer calls (%d) than wrapper (%d)",
                state.custom_logger_calls,
                state.wrapper_calls,
            )
        _detach_logger(litellm_module, logger_obj, orig_callbacks)


# --------------------------------------------------------------------------- Azure judge wrapper (httpx transport)
class ModelVersionGuard:
    """Check fixed expectations when supplied, or learn each deployment's first version."""

    def __init__(self, *, expected_models: dict[str, str] | None = None) -> None:
        self._lock = threading.Lock()
        self._expected = dict(expected_models or {})
        self._observed: dict[str, str] = {}
        self._violations: list[dict[str, Any]] = []

    @property
    def observed_models(self) -> dict[str, str]:
        with self._lock:
            return dict(self._observed)

    @property
    def violations(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(v) for v in self._violations]

    def check(self, *, deployment: str, returned_model: str | None, lane: str) -> str | None:
        fixed_expected = self._expected.get(deployment)
        model_str = str(returned_model) if returned_model else None
        if fixed_expected is None:
            model_str = (model_str or "").strip()
            if not model_str:
                return None
        with self._lock:
            expected = fixed_expected or self._observed.get(deployment)
            if expected is not None and model_str != expected:
                self._violations.append(
                    {
                        "ts_utc": now_utc_iso(),
                        "lane": lane,
                        "deployment": deployment,
                        "expected_model": expected,
                        "observed_model": model_str,
                    }
                )
                error_type = ExpectedModelMismatchError if fixed_expected is not None else ModelVersionChangedError
                raise error_type(
                    deployment=deployment,
                    expected_model=expected,
                    observed_model=model_str,
                    lane=lane,
                )
            if model_str is not None:
                self._observed[deployment] = model_str
            return model_str


def _azure_timeout_from_request(request: httpx.Request, default_timeout: float | None) -> float | None:
    ext = (request.extensions or {}).get("timeout")
    if isinstance(ext, dict):
        for key in ("read", "connect", "pool"):
            val = ext.get(key)
            if val is not None:
                try:
                    return float(val)
                except (TypeError, ValueError):
                    pass
    return default_timeout


def _rebuild_httpx_response(resp: httpx.Response, raw_bytes: bytes, request: httpx.Request) -> httpx.Response:
    headers = [
        (k, v)
        for k, v in resp.headers.multi_items()
        if k.lower() not in ("content-encoding", "transfer-encoding", "content-length")
    ]
    return httpx.Response(
        status_code=resp.status_code,
        headers=headers,
        content=raw_bytes,
        request=request,
        extensions=resp.extensions,
    )


class GuardedAsyncTransport(httpx.AsyncBaseTransport):
    """httpx AsyncBaseTransport performing retry, usage.jsonl logging, and ModelVersionGuard checks."""

    def __init__(
        self,
        *,
        usage_log: UsageLogger,
        guard: ModelVersionGuard,
        inner: httpx.AsyncBaseTransport | None = None,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_schedule: tuple[float, ...] = DEFAULT_BACKOFF_SCHEDULE,
        sleep_fn: Callable[[float], Any] = asyncio.sleep,
        timeout_s: float | None = None,
        judging_usage: bool = False,
    ) -> None:
        self._usage_log = usage_log
        self._guard = guard
        self._owns_inner = inner is None
        self._inner = (
            inner
            if inner is not None
            else httpx.AsyncHTTPTransport(limits=httpx.Limits(max_keepalive_connections=0))
        )
        self._max_attempts = max(1, int(max_attempts))
        self._backoff_schedule = tuple(backoff_schedule)
        self._sleep = sleep_fn
        self._timeout_s = timeout_s
        self._judging_usage = judging_usage

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        call_id = f"az-{uuid.uuid4().hex[:12]}"
        req_model = "unknown"
        try:
            body_bytes = await request.aread()
            if body_bytes:
                parsed = json.loads(body_bytes.decode("utf-8"))
                if isinstance(parsed, dict) and parsed.get("model"):
                    req_model = str(parsed["model"])
        except Exception:
            pass

        path_str = request.url.path or ""
        lane = "embedding" if "embeddings" in path_str else "judge"
        effective_timeout = _azure_timeout_from_request(request, self._timeout_s)

        for attempt in range(1, self._max_attempts + 1):
            t0 = time.perf_counter()
            try:
                resp = await self._inner.handle_async_request(request)
                try:
                    raw_bytes = await resp.aread()
                finally:
                    await resp.aclose()
            except (httpx.TimeoutException, TimeoutError) as exc:
                latency = time.perf_counter() - t0
                self._usage_log.log(
                    provider="azure_openai",
                    lane=lane,
                    model_requested=req_model,
                    model_returned=None,
                    attempt=attempt,
                    status="timeout",
                    status_code=None,
                    error_type=type(exc).__name__,
                    cost_usd=None,
                    latency_s=latency,
                    timeout_s=effective_timeout,
                    call_id=call_id,
                )
                if attempt < self._max_attempts:
                    delay = self._backoff_schedule[min(attempt - 1, len(self._backoff_schedule) - 1)]
                    await self._sleep(delay)
                    continue
                raise
            except (httpx.TransportError, OSError) as exc:
                latency = time.perf_counter() - t0
                self._usage_log.log(
                    provider="azure_openai",
                    lane=lane,
                    model_requested=req_model,
                    model_returned=None,
                    attempt=attempt,
                    status="error",
                    status_code=None,
                    error_type=type(exc).__name__,
                    cost_usd=None,
                    latency_s=latency,
                    timeout_s=effective_timeout,
                    call_id=call_id,
                )
                if attempt < self._max_attempts:
                    delay = self._backoff_schedule[min(attempt - 1, len(self._backoff_schedule) - 1)]
                    await self._sleep(delay)
                    continue
                raise

            except (Exception, asyncio.CancelledError) as exc:
                if self._judging_usage:
                    self._usage_log.log(
                        provider="azure_openai",
                        lane=lane,
                        model_requested=req_model,
                        model_returned=None,
                        attempt=attempt,
                        status="cancelled" if isinstance(exc, asyncio.CancelledError) else "error",
                        status_code=None,
                        error_type=type(exc).__name__,
                        cost_usd=None,
                        latency_s=time.perf_counter() - t0,
                        timeout_s=effective_timeout,
                        call_id=call_id,
                    )
                raise
            latency = time.perf_counter() - t0
            rebuilt = _rebuild_httpx_response(resp, raw_bytes, request)

            if resp.status_code >= 400 and not self._judging_usage:
                retryable = resp.status_code in (408, 429) or resp.status_code >= 500
                self._usage_log.log(
                    provider="azure_openai",
                    lane=lane,
                    model_requested=req_model,
                    model_returned=None,
                    attempt=attempt,
                    status="error",
                    status_code=resp.status_code,
                    error_type=f"HTTP{resp.status_code}",
                    cost_usd=None,
                    latency_s=latency,
                    timeout_s=effective_timeout,
                    call_id=call_id,
                )
                if retryable and attempt < self._max_attempts:
                    delay = self._backoff_schedule[min(attempt - 1, len(self._backoff_schedule) - 1)]
                    await self._sleep(delay)
                    continue
                return rebuilt

            data: dict[str, Any] = {}
            try:
                parsed_resp = json.loads(raw_bytes.decode("utf-8"))
                if isinstance(parsed_resp, dict):
                    data = parsed_resp
            except Exception:
                pass
            model_ret = data.get("model")
            usage = data.get("usage")
            judging_fields = {}
            if self._judging_usage:
                total_tokens = None
                reasoning_tokens = None
                try:
                    inp, out, cr, cw = _usage_ints(usage if isinstance(usage, dict) else None)
                    if isinstance(usage, dict) and isinstance(usage.get("prompt_tokens"), int):
                        total_tokens = usage.get("total_tokens")
                        if type(total_tokens) is not int:
                            total_tokens = inp + out
                    if isinstance(usage, dict):
                        details = usage.get("completion_tokens_details")
                        if isinstance(details, dict):
                            rt = details.get("reasoning_tokens")
                            if type(rt) is int:
                                reasoning_tokens = rt
                except (TypeError, ValueError, OverflowError):
                    inp = out = cr = cw = 0
                judging_fields["total_tokens"] = total_tokens
                judging_fields["reasoning_tokens"] = reasoning_tokens
            else:
                inp, out, cr, cw = _usage_ints(usage)
            try:
                if resp.status_code < 400 or model_ret is not None:
                    self._guard.check(deployment=req_model, returned_model=model_ret, lane=lane)
            except ModelVersionChangedError as exc:
                self._usage_log.log(
                    provider="azure_openai",
                    lane=lane,
                    model_requested=req_model,
                    model_returned=model_ret,
                    attempt=attempt,
                    status="model_version_changed",
                    status_code=resp.status_code,
                    error_type=type(exc).__name__,
                    input_tokens=inp,
                    output_tokens=out,
                    cache_read_input_tokens=cr,
                    cache_creation_input_tokens=cw,
                    cost_usd=None,
                    latency_s=latency,
                    timeout_s=effective_timeout,
                    call_id=call_id,
                    **judging_fields,
                )
                raise

            is_error = resp.status_code >= 400
            self._usage_log.log(
                provider="azure_openai",
                lane=lane,
                model_requested=req_model,
                model_returned=model_ret,
                attempt=attempt,
                status="error" if is_error else "ok",
                status_code=resp.status_code,
                error_type=f"HTTP{resp.status_code}" if is_error else None,
                input_tokens=inp,
                output_tokens=out,
                cache_read_input_tokens=cr,
                cache_creation_input_tokens=cw,
                cost_usd=None,
                latency_s=latency,
                timeout_s=effective_timeout,
                call_id=call_id,
                **judging_fields,
            )
            if is_error and (resp.status_code in (408, 429) or resp.status_code >= 500):
                if attempt < self._max_attempts:
                    delay = self._backoff_schedule[min(attempt - 1, len(self._backoff_schedule) - 1)]
                    await self._sleep(delay)
                    continue
            return rebuilt

        raise RuntimeError("Unreachable retry exhaustion in GuardedAsyncTransport")

    async def aclose(self) -> None:
        if self._owns_inner:
            await self._inner.aclose()


def build_guarded_async_openai(
    *,
    base_url: str,
    api_key: str,
    timeout: float,
    usage_log: UsageLogger,
    guard: ModelVersionGuard | None = None,
    inner_transport: httpx.AsyncBaseTransport | None = None,
    async_openai_cls: Any = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    backoff_schedule: tuple[float, ...] = DEFAULT_BACKOFF_SCHEDULE,
    sleep_fn: Callable[[float], Any] = asyncio.sleep,
    judging_usage: bool = False,
) -> Any:
    """Create a genuine openai.AsyncOpenAI wired to GuardedAsyncTransport (no ledger; Azure only)."""
    if async_openai_cls is None:
        from openai import AsyncOpenAI

        async_openai_cls = AsyncOpenAI
    guard_obj = guard if guard is not None else ModelVersionGuard()
    transport = GuardedAsyncTransport(
        usage_log=usage_log,
        guard=guard_obj,
        inner=inner_transport,
        max_attempts=max_attempts,
        backoff_schedule=backoff_schedule,
        sleep_fn=sleep_fn,
        timeout_s=timeout,
        judging_usage=judging_usage,
    )
    http_client = httpx.AsyncClient(transport=transport, timeout=timeout)
    client = async_openai_cls(
        base_url=base_url,
        api_key=api_key,
        max_retries=0,
        timeout=timeout,
        http_client=http_client,
    )
    try:
        setattr(client, "_model_guard", guard_obj)
        setattr(client, "_guarded_http_client", http_client)
    except Exception:
        pass
    return client
