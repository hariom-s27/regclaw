# S11b3-H report: Azure canary, cost per question, ragas test-thread fix

Branch `s11b3/h-azure-cost` (from main 1b9587a). Commits: fa21fef (B1, HA-02), 9db6f21 (HA-07), 972ab11 (B2, HA-03).

## PLAIN SUMMARY

1. A new Azure canary checks that the three judging deployments return the expected model strings; the real canary run 20261225T141736Z returned HTTP 200 and a match on all three (exit code 0).
2. Cost per question is now computed from saved answer records with the repo price file, in Decimal, through the existing ledger pricing function.
3. Calls and the navigation / answer / check time split are not in the answer records (a prereg §6 gap); they are listed as missing, never estimated.
4. An intermittent test race with ragas's import-time analytics thread (already noted in logs/S11b2b_report.md:118) was removed in tests/conftest.py.
5. Full suite at 972ab11: 3220 passed, 4 skipped, 0 failed; no paid Anthropic call in this step.

## SELF-AUDIT

1. **Asked vs done.** HA-02 Azure canary: done (B1). HA-03 cost per question: done (B2). HA-07 test-isolation fix: done (option C; Fix A could not work, see Differences). Part C report: this file. Push and PR: commands given to Hariom.
2. **Decisions I made myself.** Canary: `finish_reason` is null for the embedding call; `latency_s` is wall time including retries; the key value is replaced by `[redacted]` before the 300-character cut; a failed call does not stop the next one; the private `ragas_inputs._JudgingUsageLog` is used together with `_make_judging_client` (both pinned by a test). Cost: a record without `system` / `question_id` or with a non-mapping `usage` raises ValueError; `tokens` is a shallow copy of the usage blocks. All other choices were approved rulings (B1 Q1-Q3, D1-D4; B2 P1-P6, Q2-Q4 and the rule order; HA-07 option C).
3. **Deviations.** Part A: one off-list read-only command (a folder-name listing piped to a name filter) and two early content searches that did not exclude `eval/s1*/manifests/**` (no manifest path appeared in their output); reported at the Part A stop, rule followed afterwards. HA-07: Fix A replaced by option C, as HA-07 allowed.
4. **How I implemented it.** See "Decision → file:line → test" below.
5. **Checks with real output.** Hariom's runs: B1 alone 3197 passed, 1 failed, 4 skipped; B1 + HA-07 3200 passed, 4 skipped, 0 failed; B2 3220 passed, 4 skipped, 0 failed. Real Azure canary: see "Real Azure canary result".
6. **Frozen items untouched.** No edit to eval/s10/, specs/, eval/s11/golden_v1.json, eval/s11/prompts/, manifests, report.pdf, tests/_s11_leakcheck.py, pageindex/pi_agent.py, pageindex/pi_client.py, or the logic of driver, answer, judging, ragas_inputs, grading, judge-val, unseal and stats.
7. **Holdouts, sealed files, keys and data\ not opened.** .env, data\, specs/, the golden file, prompts and manifest contents were not opened; the canary folder is named only from Hariom's message; the only canary values used are the lines Hariom printed and pasted. The manifest-content scan in item 3 is the one exception (no hits shown).
8. **Safety.** No git, test, script or pip runs by me; writes only to the files listed below; nothing outside the repo; no attribution in code, commits or this report.
9. **Paid/external calls.** By me: 0. Hariom ran the real Azure canary once (3 Azure calls; Azure usage is not billed against the Anthropic cap). No Anthropic call.
10. **Not checked / assumed.** Reasoning-token headroom of gpt-5-mini on real judge prompts. Python 3.11 thread name suffix `(_flush_loop)` (used by the isolation test). Anthropic `output_tokens` already include thinking tokens (Q2 ruling; cost prices output only).
11. **Errors, retries, every command and tool-call type.** Tool calls used: file reads, content searches, folder-name listings (`Get-ChildItem -Name`), file writes and edits. Errors: one wrong test expectation (scrub cut) found and fixed before hand-over; no other errors or retries.
12. **Risks for later and what I need from Hariom.** See "Where it fails / what is missing" and "Left for later".

## Decision → file:line → test

| Decision | File:line | Test (file :: test) |
|---|---|---|
| HA-02 refusals (no --real, REGCLAW_STUB set), paid lock, write-once folder | eval/s11/azure_canary.py:218-257 (`run_azure_canary`), :274 (`main`, exit 2 / 3 / 1) | tests/test_s11b3_azure_canary.py :: test_refuses_without_real, test_refuses_when_stub_set, test_refuses_when_paid_lock_held, test_write_once_folder_refused, test_cli_has_no_test_hook |
| HA-02 same client and deployments as judging (D1) | eval/s11/azure_canary.py:121 (`_default_client_factory` → `ragas_inputs._make_judging_client`) | test_judging_factory_and_usage_logger_names_exist, test_default_factory_delegates_to_judging_factory |
| HA-02 expected strings from the judging config (J-15), never retyped | eval/s11/azure_canary.py:70 (`_call_specs`), :89 (`expected_models`) | test_expected_strings_come_from_judging_config |
| HA-02 three call shapes (max_tokens 16; reasoning_effort low + max_completion_tokens 256; one embedding) | eval/s11/azure_canary.py:61-63, :126 (`_one_call`) | test_request_shapes, test_happy_path_json_usage_and_exit_0 |
| HA-02 mismatch recorded, not raised (also when wrapped) | eval/s11/azure_canary.py:94 (`find_version_error`), :126 (`_one_call`) | test_gpt5_mismatch_recorded_not_raised, test_find_version_error_unwraps_cause_context_and_attempts |
| HA-02 error message cut to 300 characters, no key or header values | eval/s11/azure_canary.py:112 (`scrub`) | test_http_401_recorded_without_key_or_headers, test_scrub_replaces_secret_then_cuts |
| HA-02 printed lines, `tokens=-` when no usage (Q3), exit-code rule | eval/s11/azure_canary.py:199 (`match_label`), :208 (`azure_canary_exit_code`), :264 (`summary_lines`) | test_main_stdout_lines_and_no_leak, test_http_401_recorded_without_key_or_headers |
| HA-02 usage.jsonl next to azure_canary.json (Q1); attempts and mismatch on every record (Q2) | eval/s11/azure_canary.py:218-257, :126 | test_happy_path_json_usage_and_exit_0 |
| HA-03 one call priced through the ledger, Decimal, no new pricing code (Q4) | eval/s11/cost.py:59 (`cost_usd`) | tests/test_s11b3_cost.py :: test_cost_usd_sonnet, test_cost_usd_haiku_low_tier_at_boundary, test_cost_usd_haiku_high_tier, test_cache_read_and_write_priced_separately, test_cost_usd_non_billable_returns_none, test_cost_usd_unknown_model_raises, test_cost_usd_rejects_bad_tokens (4 cases), test_cost_usd_delegates_to_ledger |
| HA-03 rule order 1-6 (missing key; all-zero → 0; model None; unknown / non-billable; tier ambiguous; price) | eval/s11/cost.py:87-125 (`_role_usd`; steps at :94, :104, :107, :111, :120, :124), :75 (`tier_ambiguous`) | test_per_question_missing_usage_key, test_per_question_failed_record_zero_cost, test_per_question_missing_answer_model, test_per_question_unknown_model_no_raise, test_per_question_haiku_tier_ambiguous |
| HA-03 per (system, run, question) rows; calls and time split always missing (Q3); run from record or argument (P5) | eval/s11/cost.py:39, :128 (`per_question_cost`) | test_per_question_full_record, test_per_question_hy5_no_usage, test_per_question_run_sources, test_per_question_duplicate_key_raises |
| HA-07 stop the ragas analytics thread before each test (option C) | tests/conftest.py:18 (`_stop_ragas_analytics_thread`), :32-34 (`stop_ragas_analytics`) | tests/test_ragas_analytics_isolation.py :: test_no_ragas_analytics_thread_alive_after_import, test_patched_global_sleep_is_not_called_by_ragas |

## Part A facts (file:line)

- Guarded Azure client: `ModelVersionChangedError` / `ExpectedModelMismatchError` at pageindex/pi_client.py:80-102 (keyword-only constructor :83-90); `ModelVersionGuard` :1135-1182; `GuardedAsyncTransport` :1213-1430 (one usage row per HTTP attempt; retries only on 408, 429 and 5xx, 3 attempts, backoff 2 / 4 / 8 s, :58-59 and :1419-1423; on a mismatch it logs the row with tokens, then raises, :1377-1397); `build_guarded_async_openai` :1433-1476.
- openai re-raises OpenAIError subclasses unwrapped (installed openai `_base_client.py` :1728-1730), so the guard error normally arrives unwrapped.
- Expected-model config (J-15): eval/s11/ragas_inputs.py:59-76 (primary gpt-4.1-mini → gpt-4.1-mini-2025-04-14; sensitivity gpt-5-mini → gpt-5-mini-2025-08-07; the embedding deployment is expected to return its own name, :979).
- Judging client: `_make_judging_client` eval/s11/ragas_inputs.py:842-854 (endpoint and key from the environment, judge timeout 180 s, judging usage logger), default factory of `judge_one_repeat` :926; guard built at :977-981.
- Answer records (eval/s11/answer.py:56-118, written by eval/s11/driver.py:599, :615, :619): tokens by kind per role at answer.py:59-79; total latency only at :117; the per-role call count that pageindex/pi_agent.py keeps (:236, :271) is dropped by answer.py:59-66; no run field (the run name is only in the folder path, driver.py:704); HY5 records hold no usage (driver.py:364-382).
- Prices: `load_prices` eval/s11/ledger.py:158-214; `compute_actual_cost_usd` :303-341 (tier chosen on input + cache read + cache write, :332; results quantized to 1e-10, :24, :243-244); pageindex/pi_prices.yaml:19-31 (Haiku tiers at 100000 prompt tokens); Azure models have no prices (:33-43).
- ragas analytics: the installed ragas/_analytics.py starts a daemon `_flush_loop` thread at import (:149, :153, :287) that loops on `time.sleep(1)` while `_running` (:157-158); `RAGAS_DO_NOT_TRACK` (:41) only gates sending in `track()` (:224-225).

## Prereg §6 fields in the answer records

| §6 field | In the records? | cost.py |
|---|---|---|
| input / output / cache-read / cache-write tokens | yes, per role (answer.py:59-79) | copied into `tokens`; missing key → `usage.<role>.<kind>` |
| calls | no (answer.py:59-66) | `calls` = null; `"calls"` always in `missing` |
| dollars | no, computed | `usd.answer`, `usd.verifier`, `usd.total` (Decimal or null) |
| latency | total only (answer.py:117) | `latency_s`; absent → `"latency_s"` |
| navigation vs answer vs check time | no | `time_split` = null; `"time_split"` always in `missing` |
| run | no (folder path only) | from the record or the `run=` argument; else `"run"` |

## Real Azure canary result

Canary run 20261225T141736Z, run by Hariom on 2026-12-25. Printed lines:

```
primary status=200 expected=gpt-4.1-mini-2025-04-14 returned=gpt-4.1-mini-2025-04-14 match=yes tokens=27
sensitivity status=200 expected=gpt-5-mini-2025-08-07 returned=gpt-5-mini-2025-08-07 match=yes tokens=227
embedding status=200 expected=text-embedding-3-small returned=text-embedding-3-small match=yes tokens=16
```

From azure_canary.json (values pasted by Hariom): primary finish_reason stop, completion 1; sensitivity finish_reason stop, completion 202 (canary cap 256); embedding finish_reason null, completion 0; exit_code 0. The printed `tokens=` value is the total (prompt + completion).

## Test counts per commit

Source: Hariom's pasted full-suite output (Windows, fake mode).

| State | Passed | Skipped | Failed |
|---|---|---|---|
| caf75b4 (baseline) | 3183 | 4 | 0 |
| fa21fef (B1) before HA-07 | 3197 | 4 | 1 (tests/test_s10c1_part_a.py::test_other_retryable_statuses_keep_retry_policy[409], the ragas thread race) |
| fa21fef + 9db6f21 (B1 + HA-07) | 3200 | 4 | 0 |
| 972ab11 (B2) | 3220 | 4 | 0 |

## Differences

- D1 (B1): the canary imports the private `ragas_inputs._make_judging_client` (and `_JudgingUsageLog`) without editing them; a test fails clearly if either name disappears.
- D2 (B1): `_make_judging_client` needs a usage log, so the canary also writes a text-free usage.jsonl next to azure_canary.json (approved, Q1).
- D3 (B1): judging builds a two-entry guard per run (ragas_inputs.py:977-981); the canary builds one three-entry guard from the same config values.
- D4 (B1): the prompt's interpreter path `..venv\Scripts\python.exe` was read as `.\.venv\Scripts\python.exe`.
- HA-07: the requested Fix A (`RAGAS_DO_NOT_TRACK` in conftest) cannot stop the thread, which starts unconditionally at import (ragas/_analytics.py:149-158, :287); option C stops it instead. The race predates B1: ragas was already imported at collection by tests/test_s11b2b_ragas_inputs.py:12, tests/test_s11b2c3_judging.py:12 and tests/test_s11b2c3_sensitivity.py:10, and logs/S11b2b_report.md:118 and :221 record it as residual. It is intermittent: a test fails only if the thread wakes while its `time.sleep` patch is active (tests/test_s10c1_part_a.py:57).
- Canary `tokens=` is the total (prompt + completion), not completion only (eval/s11/azure_canary.py:264); the gpt-5-mini figure below therefore uses the completion count (202), not the printed 227.
- The canary cap (256) is not the judge cap: the Ragas judge runs with max_tokens 8192 (eval/eval_pageindex.py:84, :125-130), converted to max_completion_tokens for gpt-5-mini (eval/s11/ragas_inputs.py:1010-1011).

## Where it fails / what is missing

- The canary checks model names on invented text, not judging quality.
- One call per model says nothing about rate limits or latency under load.
- Calls and the navigation / answer / check time split are not in the answer records (prereg §6 gap); cost.py lists them as missing and never estimates them.
- Azure judge cost is not covered: pi_prices.yaml has no Azure prices, and judge usage is not in the answer records.
- Cost uses recorded tokens and the repo price file, which may lag official prices.
- A summed Haiku verifier block above 100000 prompt tokens gets USD null (`haiku_tier_ambiguous`); WD verifier cost may often be null for this reason, and a question total is null whenever a part is.
- Pricing a record's summed tokens once can differ from the ledger's per-call rounding by at most n × 0.5e-10 USD (n = calls in the record).
- On a one-word canary gpt-5-mini used 202 completion tokens (mostly reasoning) and finished with stop under the canary cap of 256; the judge cap is 8192 (eval/eval_pageindex.py:84), converted to max_completion_tokens (ragas_inputs.py:1010-1011); reasoning headroom on real judge prompts is not yet checked.
- The Anthropic canary (eval/s11/canary.py) is still blocked: the Anthropic key is invalid (HTTP 401).

## Left for later

- Check gpt-5-mini reasoning headroom on real judge prompts (for example one smoke judging run) before the sensitivity judge is used.
- A4 if a returned Azure model string ever differs from the expected one.
- A valid Anthropic key, then the real Anthropic canary run.
- Build 1.
- If call counts are wanted per question, record them in future answer records (a change to answer.py, which is frozen logic and needs its own decision).
