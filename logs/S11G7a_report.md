# S11G-7a Report: `MD_JSON` for `gpt-oss-120b` and Judge Probe v2

## PLAIN SUMMARY

1. `gpt-oss-120b` failed probe run 1 (`20261230T145645Z`, provisional (GPT)) on JSON mode across 4 HTTP 200 tries (`{'final{': 0}` / `{'final{': 'statements'}`).
2. `eval/s11/ragas_inputs.py` now switches only `gpt-oss-120b` to Instructor `MD_JSON`; `gpt-4.1-mini` and `gpt-5-mini` still use `llm_factory` unchanged.
3. Both `judge_probe.json` (`s11g-judge-probe-v2`) and judging `manifest.json` (`manifest["judge"]["instructor_mode"]`) record `"MD_JSON"` or `"JSON"`.
4. The probe now runs two known-answer rows (`K1`, `K2`) with `--probe-judge`, strict exit rules, `reasoning_tokens` logging, and full scrubbed failed-attempt diagnostics whose per-try tokens come from HTTP 200 judging usage rows.
5. Part B is committed at `b20281c`; Windows full suite reported `3642 passed, 4 skipped, 0 failed` (from the Windows run output; fakes only, 0 paid calls).

## Decision -> File:Line -> Test

| Decision | File:Line | Test(s) |
|---|---|---|
| S11G7-04 (other judges unchanged) | `eval/s11/ragas_inputs.py:483-496` (`else: llm = llm_factory(...)`) | `tests/test_s11g_judge_probe_fix.py` (`test_p1_build_metrics_mode_dispatch`, `test_p2_request_body_md_json_vs_json`), `tests/test_s11b2b_ragas_inputs.py:513-532` |
| S11G7-05 (`MD_JSON` map, `InstructorLLM`, `instructor_mode` in probe & manifest) | `eval/s11/ragas_inputs.py:61-68`, `:483-496`, `:1049`; `eval/s11/s11g_canary.py:1034` | `tests/test_s11g_judge_probe_fix.py` (`test_p1`, `test_p2`, `test_p3`, `test_p4`, `test_p12`) |
| S11G7-06 (full scrubbed failed-attempt diagnostics on probe only; HTTP 200 usage-row tokens) | `eval/s11/s11g_canary.py` (`_scrub_full`), `:781-872`, `:1014`, `:1050-1065` | `tests/test_s11g_judge_probe_fix.py` (`test_p5`, `test_p5b`, `test_p5c`, `test_p11`); `tests/test_s11g_canary.py` (`test_j2`) |
| S11G7-07 (K1/K2 rows, `--probe-judge`, `s11g-judge-probe-v2`, single lock/folder/guard, K2 runs after K1 failure) | `eval/s11/s11g_canary.py` (`PROBE_SCHEMA`, `PROBE_JUDGES`, `PROBE_K2_QUESTION`, `PROBE_K2_ANSWER`, `PROBE_ROWS`), `:875-934`, `:971-1047`, `:1069-1112` | `tests/test_s11g_judge_probe_fix.py` (`test_p6`, `test_p8`, `test_p9`); `tests/test_s11g_canary.py` (`test_k5`, `test_j1`, `test_j2`, `test_j3`) |
| S11G7-07b (allowed updates in `test_s11g_canary.py`) | `tests/test_s11g_canary.py:171-181`, `:468-545` | `test_k5_judge_probe_refusals`, `_probe_replies`, `_run_probe`, `test_j1`, `test_j2`, `test_j3` |
| S11G7-08 (strict probe pass rule and summary hiding scores/text) | `eval/s11/s11g_canary.py:937-968`, `:1050-1065` | `tests/test_s11g_judge_probe_fix.py` (`test_p6`, `test_p7`, `test_p8`); `tests/test_s11g_canary.py` (`test_j1`) |
| S11G7-09 (no `reasoning_effort` for `gpt-oss-120b`; `reasoning_tokens` in judging usage log & probe) | `pageindex/pi_client.py:1367-1385`; `eval/s11/ragas_inputs.py:846-856`; `eval/s11/s11g_canary.py:1019` | `tests/test_s11g_judge_probe_fix.py` (`test_p10`); `tests/test_s11g_canary.py` (`test_j3`) |
| S11G7-20 (ADR 0033 and README row) | `docs/decisions/0033-gpt-oss-judge-reply-format.md`; `docs/decisions/README.md` | doc-only (no test) |

## Part A Facts Confirmed (Installed Packages & Repo)

- Installed versions: `ragas` 0.4.3, `instructor` 1.17.0, `openai` 2.54.0 (from `.venv/Lib/site-packages/*dist-info/METADATA` and `instructor/__init__.py:72`).
- `instructor.from_openai` accepts the genuine `openai.AsyncOpenAI` returned by `pageindex/pi_client.py:1439-1482` with `Mode.MD_JSON` (`instructor/v2/providers/openai/client.py:55-60, 90-96, 120-157`; `instructor/v2/providers/openai/handlers.py:51-61, 935`), returning `AsyncInstructor`. `InstructorLLM._check_client_async()` detects it as async (`ragas/llms/base.py:926-927`).
- `ragas/llms/base.py:556` hard-codes `instructor.Mode.JSON` (no `mode` arg in `llm_factory`, `:579`); `InstructorModelArgs` defaults are `temperature=0.01`, `top_p=0.1`, `max_tokens=1024` (`:724-727`); `InstructorAdapter.create_llm` is at `ragas/llms/adapters/instructor.py:36-50`.
- `OpenAIJSONHandler` sets `response_format={"type": "json_object"}` and validates raw text (`handlers.py:851-931`). `OpenAIMDJSONHandler` omits `response_format`, appends a user prompt requesting a ```` ```json ```` code block (`:987`), and extracts the last complete JSON object or array via `extract_json_from_codeblock` (`instructor/v2/core/json.py:13-57`).
- `FailedAttempt` (`instructor/v2/core/errors.py:103-135`): `attempt_number`, `exception`, `completion`. `InstructorRetryException` (`:188-232`): `last_completion`, `messages`, `n_attempts`, `total_usage`, `create_kwargs`, `failed_attempts`. `AsyncInstructor.create` defaults `max_retries=3` (`instructor/v2/core/client.py:798`), giving up to 4 attempts (`instructor/v2/core/retry.py:573`).
- `instructor` 1.17.0 overwrites each completion's `usage` in place with cumulative `total_usage` (`instructor/v2/core/usage.py:42-66`, called from `retry.py:331` and `:627`), which is initialized with `reasoning_tokens=0` (`retry.py:203-205`). Per-try tokens in `judge_probe.json` therefore come from `GuardedAsyncTransport`'s HTTP 200 judging usage rows instead of `completion.usage`.
- In `instructor` 1.17.0, an HTTP error after parse failures is re-raised (`retry.py:600-620`) and wrapped in `InstructorRetryException` whose `failed_attempts` holds only the parse failures (`retry.py:713-735`), while `usage.jsonl` ends with the transport's non-200 tries. `_attach_usage_tokens` filters to `status_code == 200` before slicing `[-len(attempts):]`.
- `openai.types.chat.ChatCompletion` (`chat_completion.py:39-250`) holds `choices[0].finish_reason`, `choices[0].message.content`, and `usage`. `ChatCompletionMessage` (`chat_completion_message.py:57-90`) declares no reasoning field; `openai._models.BaseModel` sets `extra="allow"` (`_models.py:128-130`), so any provider reasoning field lands in `message.model_extra`. `CompletionUsage` (`completion_usage.py:10-63`) holds `completion_tokens`, `prompt_tokens`, `total_tokens`, and `completion_tokens_details.reasoning_tokens`.
- `Faithfulness.ascore` (`ragas/metrics/collections/faithfulness/metric.py:84-146`) makes 2 calls (`StatementGeneratorOutput` at `:136`, `NLIStatementOutput` at `:145`) and does not wrap exceptions. `ragas_inputs._run_one_metric` discards non-fatal exception objects, so `_ExceptionKeeper.exc` (`eval/s11/s11g_canary.py:755-766`) is where the probe reads the original `InstructorRetryException` / `IncompleteOutputException`.
- Existing tests: none pinned exact key sets of `manifest.json` (`_judge_attempt`) or `_JudgingUsageLog`. `tests/test_s11b1_judge_guard.py:106` pins the 27-field `USAGE_FIELDS` schema for `UsageLogger` (`judging_usage=False`), which was left untouched. Only `tests/test_s11g_canary.py` (`test_j1` to `test_j3`) pinned `judge_probe.json` keys and was updated under S11G7-07b.
- `GuardedAsyncTransport` parses `data = json.loads(raw_bytes.decode("utf-8"))` and `usage = data.get("usage")` at `pageindex/pi_client.py:1358-1388`, so `completion_tokens_details.reasoning_tokens` is directly available there.

## Differences

- **D1 (S11G7-06 - message reasoning field):** `openai` 2.54.0 `ChatCompletionMessage` declares no reasoning field (`chat_completion_message.py:57-90`); `extra="allow"` places extra fields in `message.model_extra`. `_reasoning_field_chars` checks `model_extra` (and attributes for `SimpleNamespace` fakes) for keys containing `"reasoning"` with `str` values, storing lengths only.
- **D2 (S11G7-06 - `IncompleteOutputException`):** `retry_async_v2` re-raises `IncompleteOutputException` directly on `finish_reason == "length"` (`retry.py:659, 707`) without wrapping it in `InstructorRetryException`. `_extract_failed_attempts` handles both classes.
- **D3 (S11G7-05 - `instructor_mode` placement in judging manifest):** Placed at `manifest["judge"]["instructor_mode"]` alongside the other per-judge fields (`id`, `deployment`, `embedding_deployment`); kept top-level in `judge_probe.json` per S11G7-07.
- **D4 (S11G7-06 / S11G7-08 / Test 5 - printed summary line):** `probe_summary_lines` prints only per-row `pass`/`score_finite` and error class names (0 characters of error message text <= 300, no reply text, no score values).
- **D5 (S11G7-07 - unknown `--probe-judge` exit):** Missing `--probe-judge` (with `--judge-probe`) and `--probe-judge` without `--judge-probe` return `2` via `CanaryRefused`; an unknown choice exits via `argparse` `SystemExit(2)` (matching `tests/test_s11b2c3_judging.py:389` and `tests/test_s11b3_azure_canary.py:216`).
- **D6 (S11G7-07b - `test_j2` runs K2):** Because K2 runs even when K1 fails, `test_j2_judge_probe_400_rejected_parameter` scripts two HTTP 400 replies (`http_status_codes == [400, 400]`, 2 requests).
- **D7 (CONTEXT line range):** `instructor/v2/core/json.py:13-21` is signature + docstring only; the body continues to `:57`.
- **D8 (`test_p5c` `error_class`):** When 2 parse failures are followed by 3 HTTP 500 tries, `InstructorRetryException.__cause__` is `openai.InternalServerError` (subclass of `openai.APIError`). Existing `_probe_error` (`eval/s11/s11g_canary.py:769-779`) unwraps to `openai.APIError`, so `K1["error_class"]` is `"InternalServerError"` (while `failed_attempts` retains both parse tries with their HTTP 200 tokens). Ruled kept as `"InternalServerError"`.

## Probe Run 1 Context (provisional (GPT))

- Run `20261230T145645Z`: `python -m eval.s11.s11g_canary --judge-probe --real`, exit `1`, 4 attempts (all HTTP 200), returned model `gpt-oss-120b`, 2,838 prompt tokens, 633 completion tokens, `InstructorRetryException` from `ValidationError` (missing `"statements"`), parsed as `{'final{': 0}` (attempt 1) and `{'final{': 'statements'}` (last), 300-char error cap; Azure accepted `max_tokens` 8192, `temperature` 0.01, `top_p` 0.1.

## Test Counts

All counts below are from the Windows run output:

- Baseline at `d17b3c2` (recorded before this step): `3620 passed, 4 skipped, 1 failed` (known flaky test; passed 5 of 5 alone).
- Part B targeted run before R3 fixes: `4 failed, 150 passed` (`test_p5`, `test_p5b` = code, `instructor` cumulative `usage` overwrite; `test_p6`, `test_j1` = expectation, `"0.0"` matched `cost_usd=0.000276`).
- Part B targeted run after first fix round (before `test_p5c`): `154 passed`.
- `test_p5c` alone: `1 passed`.
- `collect-only` of `tests/test_s11g_judge_probe_fix.py`: `21 tests`.
- Windows full suite at Part B commit `b20281c`: `3642 passed, 4 skipped, 0 failed`.
- No targeted run was executed after `test_p5c` was added.

## Where It Fails / What Broke

- `MD_JSON` is proven on offline fakes only; no live Azure `gpt-oss-120b` re-probe has run yet.
- The channel-label explanation for probe run 1 (`provisional (GPT)`) is inferred, not proven.
- `extract_json_from_codeblock` returns the last complete JSON object or array in the text; if `gpt-oss-120b` echoes the JSON schema after its answer, the schema will be picked and fail validation.
- Two invented rows (`K1`, `K2`) check basic formatting and polarity only; they say little about judge quality on real answers.
- The reasoning default for `gpt-oss-120b` on Azure is not known.

## Left for Later (S11G-7b and S11G-7c; not started)

- The arm profile
- The S11-G tree build and its connection retries
- The crashed-build rule
- The driver arm
- The S11-G judge configs and judging CLI arm
- The judging ledger and cap
- S11-G judging retries
- The second judge on the 40 hand labels
- The answer-record call counts and time split
- The four adapter tests

## SELF-AUDIT

1. **Asked vs done**:
   - Part A read-only survey: **done** (all listed files and pinned packages checked with `file:line`).
   - Part B code + tests (`S11G7-04..09`): **done**, committed at `b20281c` (Hariom).
   - Part B R3 fixes (`_attach_usage_tokens` using HTTP 200 judging usage rows; `test_j1`/`test_p6` key=value checks; `test_p5c`): **done**.
   - Part C (`0033-gpt-oss-judge-reply-format.md`, `docs/decisions/README.md` row, `logs/S11G7a_report.md`): **done**; commit, final full suite, push, and PR pending Hariom.
2. **Decisions I made myself**:
   - Placed `"instructor_mode"` inside `manifest["judge"]` (D3; confirmed in review).
   - Handled `IncompleteOutputException` directly in `_extract_failed_attempts` (D2; accepted).
   - Inspected `message.model_extra` for reasoning-field char lengths (D1; accepted).
   - Required integer `completion_tokens < 8192` and per-call `returned_model` substring check (confirmed in review).
   - Split `test_p7` model test into `wrong_model_mid_run` and `wrong_model_all_calls`, and used `sleep_fn=_no_sleep` in `tests/test_s11g_judge_probe_fix.py`.
3. **Deviations**:
   - `test_p5c` asserts `error_class == "InternalServerError"` instead of `"InstructorRetryException"` (D8; kept after review).
   - All Part B edits matched the approved allowlist; no other deviations.
4. **How I implemented it**:
   - `eval/s11/ragas_inputs.py`: `JUDGE_INSTRUCTOR_MODES`, `instructor_mode_for`, `MD_JSON` branch in `build_s11_ragas_metrics`, `reasoning_tokens` in `_JudgingUsageLog.log`, `manifest["judge"]["instructor_mode"]`.
   - `pageindex/pi_client.py`: `completion_tokens_details.reasoning_tokens` extraction inside `GuardedAsyncTransport.handle_async_request` (`self._judging_usage` path only).
   - `eval/s11/s11g_canary.py`: `s11g-judge-probe-v2`, `K1`/`K2` rows, `_scrub_full`, `_reasoning_field_chars`, `_completion_attempt_fields`, `_attach_usage_tokens` (HTTP 200 filter + tail alignment), `_extract_failed_attempts`, `_probe_rows`, strict `judge_probe_exit_code`, `--probe-judge`, updated `probe_summary_lines`.
   - `tests/test_s11g_canary.py`: updated only the 6 S11G7-07b functions/helpers.
   - `tests/test_s11g_judge_probe_fix.py`: 21 offline tests (`pytest.importorskip` for `ragas`/`instructor`).
   - `docs/decisions/0033-gpt-oss-judge-reply-format.md`: ADR 0033.
   - `docs/decisions/README.md`: one new row for 0033.
   - `logs/S11G7a_report.md`: this report.
5. **Checks with real output**:
   - Baseline at `d17b3c2`: `3620 passed, 4 skipped, 1 failed` (recorded before this step).
   - Targeted pre-R3: `4 failed, 150 passed`; post-first-fix targeted (before `test_p5c`): `154 passed`; `test_p5c` alone: `1 passed`; `collect-only` on `tests/test_s11g_judge_probe_fix.py`: `21 tests`; Windows full suite at `b20281c`: `3642 passed, 4 skipped, 0 failed` (from the Windows run output).
   - Part C final full suite after Part C commit: pending Hariom.
6. **Frozen items untouched**:
   - `eval/eval_pageindex.py`, `eval/s11/judging.py`, `eval/s11/driver.py`, `eval/s11/answer.py`, `pageindex/pi_common.py`, `pageindex/pi_prices_s11g.yaml`, `tests/conftest.py`, installed packages, `report.pdf`, and all other files outside the Part B/C allowlists.
7. **Holdouts, sealed files, test items, keys and `data\` not opened**:
   - Confirmed. None of `.env`, `data\`, `eval/s11/golden_v1.json`, `eval/s11/prompts/`, `specs/`, or `eval/s1*/manifests/` were opened, listed, searched, or read.
8. **Safety**:
   - No git writes or test/script runs by me, nothing outside the repo, no AI attribution, no blocks hit.
9. **Paid/external calls**:
   - `0`.
10. **Not checked / assumed, and how it could be wrong**:
    - Live Azure `gpt-oss-120b` response format under `MD_JSON` and Azure's reasoning default are unchecked until probe run 2 of 2.
    - No targeted run was executed after `test_p5c` was added (only `test_p5c` alone and the full suite at `b20281c`).
    - Part C doc commit, final full suite, push, and PR have not been run yet.
11. **Errors, retries, and every command and tool-call type I used**:
    - Shell commands run across Parts A to C (4 total, all `Get-ChildItem -Name`, no `-Recurse`, no pipes, never `data\`):
      - `Get-ChildItem -Name .venv\Lib\site-packages` (exit 0; PowerShell profile load printed `Access is denied`)
      - `Get-ChildItem -Name .venv\Lib\site-packages\instructor\v2\core` (exit 0; same profile message)
      - `Get-ChildItem -Name tests` (exit 0; same profile message)
      - `Get-ChildItem -Name docs\decisions` (exit 0; same profile message)
    - Errors/retries: 0 failed tool calls; 2 Part B fix rounds triggered by Hariom's test output (`4 failed, 150 passed` -> R3 fixes; then HTTP 200 filter + `test_p5c`).
12. **Risks for later steps + what I need from Hariom**:
    - Risk: run 2 of 2 is the last allowed probe for `gpt-oss-120b`; a second failure means no second judge (`SG-06`).
    - Needed from Hariom: run the Part C commit, final full suite, push, `git ls-remote`, and `gh pr create` commands below.
