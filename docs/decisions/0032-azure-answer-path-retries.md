---
status: accepted
date: 2026-12-28
conflict-id: none (implementation rule, design unchanged)
evidence: offline tests on fakes; one finished provisional (GPT) dev probe run (20261227T130949Z)
---
# 0032: Azure answer-path retries, connect budget, and direct cause in usage log

## Context and Problem Statement

All answer and citation-check calls on the provisional (GPT) arm S11-G go through
`pageindex/azure_messages.py` (Azure OpenAI `gpt-5-mini`). Before this change, the
adapter allowed 5 tries for HTTP 408, 429 and 5xx (waits 5, 10, 20, 40 s) and 3
tries for every timeout or connection error (waits 2, 4 s). Only `httpx.ConnectError`
settled at USD 0; `httpx.ConnectTimeout` settled the full reservation.

In one finished provisional (GPT) dev probe run (`20261227T130949Z`), 102 tries
gave 74 ok, 25 HTTP 429 (all passed on the next try after waits of 4 to 6 s), and
3 timeouts after about 21 s although the configured limits are 600 s (agent) and
180 s (verifier). One call passed on its last allowed try. Those 3 timeouts booked
their full reservation (USD 0.2109).

On Windows, a TCP connection attempt gives up after about 21 s. With `openai`
2.54.0 over `httpx` 0.28.1 and `httpcore` 1.0.9, that arrives as
`openai.APITimeoutError` whose direct `__cause__` is `httpx.ConnectTimeout`. A
failed name lookup or refused connection arrives as `openai.APIConnectionError`
whose direct `__cause__` is `httpx.ConnectError`. In `httpcore` 1.0.9, both are
raised only while opening the TCP, Unix socket, or TLS connection, before the
target HTTP request is written.

After the adapter gives up, `eval/s11/driver.py` retries the item once and saves
it as failed for good; the 4th consecutive infrastructure failure stops the run
(`MAX_CONSECUTIVE_INFRA = 3`). With 3 tries and waits of 2 and 4 s, an outage of
about 12 s can lose an answer. The study registration says only "after the
wrapper's retries" and fixes no retry numbers.

## Decision Drivers

- Keep the registered Anthropic path, judging code, driver, and tree lane
  unchanged.
- Separate connection-open failures (request never sent) from failures after a
  connection opened (request may have been sent and billed).
- Handle burst HTTP 429/5xx and brief network outages without losing answers
  unnecessarily, while keeping a fixed upper bound on tries and waits.
- Do not add speculative pacing or header-driven token budgeting when calls run
  one at a time and 429 replies already pass on the next try.
- Record the cause class name without adding fields to the usage row or ledger
  and without ever logging message text, addresses, or keys.

## Considered Options

- A: keep 5 HTTP tries and 3 transport tries, settling `ConnectTimeout` at full
  reservation.
- B: add client-side pacing (waiting before a first send, counting tokens, or
  scheduling from rate-limit headers).
- C: raise HTTP 408/429/5xx to 8 tries with clamped retry-after hints, split
  never-opened connection errors into a separate 10-try budget that settles USD 0,
  keep post-open failures at 3 tries retained, and log the direct cause class name
  in `error_type`.

## Decision Outcome

Chosen option: C.

- Option A leaves a ~12 s outage able to lose an answer, settles never-opened
  `ConnectTimeout` tries at full reservation, and hides the underlying `httpx`
  cause in the usage log.
- Option B adds state and timing complexity with no evidence of need: calls are
  sent one at a time, and all 25 HTTP 429 replies in `20261227T130949Z`
  (provisional (GPT)) passed on the next try after 4 to 6 s.

This rule applies only in `pageindex/azure_messages.py` (no change to max tokens,
timeouts, effort, prompts, settings, driver, judging, tree build, or Anthropic
client):

1. **No pacing.** No waiting before a first send, no token counting, and no use of
   rate-limit headers for scheduling.
2. **Three separate retry groups (no counter resets another):**
   - **HTTP 408, 429 and 5xx:** at most `STATUS_MAX_TRIES = 8` tries
     (`STATUS_BACKOFF_S = (5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0)`, sum 255.0 s).
     When the server provides a numeric `retry-after` or `retry-after-ms` hint
     (`retry_after_seconds`), wait that value clamped to at least
     `RETRY_AFTER_MIN_S = 1.0` s and at most `RETRY_AFTER_CAP_S = 60.0` s. The
     usage row keeps the raw hint in `retry_after_s` and the actual wait in
     `retry_wait_s`.
   - **Connection never opened:** at most `CONNECT_MAX_TRIES = 10` tries
     (`CONNECT_BACKOFF_S = (5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0, 60.0, 60.0)`,
     sum 375.0 s). Applies only when the caught exception is an
     `openai.APIConnectionError` (`APITimeoutError` is a subclass) AND its direct
     `__cause__` is an instance of `httpx.ConnectError` or `httpx.ConnectTimeout`.
     Deeper causes, `__context__`, and message text are never inspected. Both
     classes share this one counter.
   - **Every other connection failure or timeout** (for example `ReadTimeout`,
     `WriteTimeout`, `PoolTimeout`, `ReadError`, `WriteError`,
     `RemoteProtocolError`, no cause, or an unknown/deeper cause): unchanged at
     `TRANSPORT_MAX_TRIES = 3` tries (`TRANSPORT_BACKOFF_S = (2.0, 4.0)`, sum
     6.0 s), full reservation kept.
3. **USD 0 booking for never-opened tries.** A try matching the never-opened group
   settles with `timeout_retained=False` (USD 0 in `eval/s11/ledger.py`). Status
   stays `"timeout"` for `APITimeoutError` and `"error"` otherwise. Existing
   ledger files are never rewritten.
4. **Cause in the usage log.** In the connection branch only, `error_type` is
   `<openai class>:<direct cause class>` (for example
   `APITimeoutError:ConnectTimeout`, `APIConnectionError:ReadError`), or the
   openai class name alone when `__cause__` is `None`. Class names only; no new
   field is added to `USAGE_FIELDS` or the ledger; every other branch keeps its
   existing `error_type`.
5. **Unchanged request and error propagation.** The JSON request body is identical
   on every try. After the last allowed try, the original exception is raised
   unchanged.

For the Azure answer path only, this decision replaces the retry numbers behind
[ADR 0030](0030-azure-answer-path-gpt-arm.md) (`pageindex/azure_messages.py:38-43`
at ADR 0030). ADR 0030 itself is not edited.

## Consequences

- Never-opened `ConnectTimeout` and `ConnectError` tries survive outages up to
  375 s of waits (plus connect time) and book USD 0 instead of retaining the full
  reservation.
- HTTP 408, 429 and 5xx tries survive up to 255 s of waits (or clamped server
  hints between 1.0 s and 60.0 s).
- A wrong address or TLS certificate error now takes over 6 minutes (10 tries,
  375 s wait plus connect timeouts) to fail.
- The driver repeats a failed item once. An answer is lost only if the outage
  outlasts both item tries: at least 750 s of waits when the connection never
  opens. The 4th failure in a row still stops the run.
- A connection that breaks after opening still gets only 3 tries and may wait for
  the full timeout (600 s or 180 s) before failing.
- The USD 0 rule is based on `httpcore` source inspection and has not yet been
  compared with an Azure bill.
- Waits are included inside the saved `latency_s` of an answer; splitting wait
  time from active call time must be solved before latency is reported.
- The tree lane does not retry connection errors itself (`pageindex/pi_client.py:306-309`),
  and a crashed build counts toward the limit of 2 builds; this must be solved
  before the tree build runs.

## Confirmation

- Offline tests on fakes (Windows, fake mode, 29 Dec 2026):
  - `tests/test_s11g_connection_retries.py` (24 new cases) plus the 5 updated
    functions named in `logs/S11G5_report.md`.
  - Targeted run (10 files): 378 passed, 0 failed, 1 warning (72.79 s).
  - Full suite: 3620 passed, 1 failed, 4 skipped, 1 warning (832.11 s); small sets
    20 and 1 passed. The single failure was the pre-existing Windows-flaky
    `tests/test_s10b2h_retest_a3.py::test_http_security_and_page` (WinError 10053,
    line 354; failed once more alone at line 355 in 2.17 s, then passed 5 of 5
    times alone).
- Part B commit: `b4c215e`.

## Evidence and Status

- Accepted on 2026-12-28 on branch `s11g/connection-retries` (from `main`
  `00bf8e3`).
- Design unchanged; this is an implementation rule for the provisional (GPT)
  arm's Azure answer adapter only.
- Behaviour is proven on offline fakes, not on a real outage.
- A test confirms only the behaviour it exercises.
