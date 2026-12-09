# S11b2c-3 judging

Branch `s11b2c3/judging` from `main` at `a77d019`. Implementation commits `12222a1` (Part B) and `1466d83` (Part C). Branch, commits, change counts, and test results are from Hariom's pasted outputs on 8–9 Dec 2026.

## PLAIN SUMMARY

- Part B added judging for completed S11 runs using verified inputs and write-once attempt artifacts.
- The judging command records Azure usage and model versions, stops on fatal errors, and allows a repeat retry after infrastructure failure.
- Part C added cached sensitivity judging using the primary input SHA and records the forced-temperature note in sensitivity manifests.
- The final Windows full suite reported 2958 passed, 4 skipped, and 0 failed. All validation used fakes.
- J-22 moved the driver fixes and flaky test to S11b2c-4. Live Azure confirmation and unsealing remain pending.

## SELF-AUDIT

### 1. Asked vs done (evidence)

Reported Parts B and C and the Part A survey. Part B added the repeat evaluator, CLI, cache verification, Azure attempt records, stop and retry handling, and smoke labelling. Part C added the public sensitivity selector and verified both judges' request bodies in fake transport tests. This report is the only Part E file.

### 2. Decisions I made myself

- Bound attempt 2 to the input SHA recorded by attempt 1 to keep a retry on the same input snapshot.
- Recomputed the row hash after tampering in the sensitivity test so the separate file SHA check detects the edit.
- For smoke attempt 2, selected only the judge whose attempt 1 ended `infra_failed` to preserve the successful judge's artifacts.

### 3. Deviations

No deviations from the approved rulings. J-22 moved Part D to S11b2c-4. The Part C amendment added the shared manifest writer to the approved file list so both sensitivity paths get the same note from the judge configuration.

### 4. How I implemented it

- Part B, `12222a1`: 4 files, +1491/-44. `eval/s11/judging.py` handles CLI and artifact routing, `eval/s11/ragas_inputs.py` handles verified repeats and the legacy wrapper, `pageindex/pi_client.py` handles Azure model checks and request accounting, and `tests/test_s11b2c3_judging.py` exercises those paths with fakes.
- Part C, `1466d83`: 3 files, +186/-8. `eval/s11/judging.py` selects the sensitivity configuration and requires cached inputs, `eval/s11/ragas_inputs.py` writes the config's temperature note, and `tests/test_s11b2c3_sensitivity.py` verifies the cached path and request bodies.
- Hariom received targeted and full Windows validation instructions and exact-path commit instructions. No files were copied. The file and line references below are from source inspection. The change counts are from the pasted outputs.

### 5. Checks with real output

Hariom's Windows outputs show 2914 passed, 1 failed, and 4 skipped at baseline. Part B added 35 collected cases and finished at 2950 passed, 0 failed, and 4 skipped. Part C added 8 collected cases and finished at 2958 passed, 0 failed, and 4 skipped. The first Part B targeted run had 47 passed and 1 failed. The corrected Part B run had 49 passed, and Part C targeted had 43 passed. The test-count section records each suite.

### 6. Frozen items untouched

The reported changes leave `eval/s10/`, its lock-listed files, `specs/`, `eval/s11/golden_v1.json`, `eval/s11/prompts/`, `eval/s11/manifests/`, `eval/eval_pageindex.py`, `report.pdf`, and installed packages untouched.

### 7. Holdouts and sealed files not opened

No holdout files were opened. eval/s11/golden_v1.json and eval/s11/prompts/ (frozen) were not opened.

### 8. Safety

No repository history changes, pushes, or validation runs were performed during report preparation. `.env` and `data/` were not opened. No credentials were printed. No scratch files, writes outside the repo, or attribution were added. No guard, hook, or permission blocks occurred.

### 9. Paid/external calls

USD 0 for this step. The supplied test results are from fakes. Azure usage records belong to the judging attempt and carry no Anthropic ledger entries. Judging acquires no paid lock.

### 10. Not checked / assumed

Branch, commits, and test counts are from Hariom's pasted outputs. Live request acceptance, deployment versions, and live usage remain unconfirmed. Model strings in the config are the expected versions.

### 11. Errors, retries, and runs started

The first Part B targeted run exposed a fixture error in the stored-attempt exception case. The fixture was corrected and the subsequent validation counts are recorded below. Report preparation used read-only checks of named source and test files and the report directory. No tests or live runs were started while preparing this report.

### 12. Risks for later and what is needed from Hariom

The S11b3 checklist needs the Azure deployment checks and smoke evidence. The infra repeat retry and other A3 items still need the addendum. S11b2c-2 owns unsealing after the grades freeze. S11b2c-4 owns the driver fixes and the known flaky test.

## Decision, source, and test

| Decision | Source | Test |
|---|---|---|
| J-01 | Scope: Parts B and C done; Part D (J-10, J-11) moved to S11b2c-4 (J-22) | — |
| J-02 Shared repeat evaluator, input SHA verification, legacy wrapper | `eval/s11/ragas_inputs.py:726,915,1053,1110` and `eval/s11/judging.py:249` | `tests/test_s11b2c3_judging.py:235,269` and `tests/test_s11b2b_ragas_inputs.py:372` |
| J-03 `ModelVersionChangedError`, `ExpectedModelMismatchError`, `WriteOnceError`, and `PaidLockHeld` escape metric handling and write `STOPPED` | `eval/s11/ragas_inputs.py:528–550,575–586,958` and `pageindex/pi_client.py:75` | `tests/test_s11b2c3_judging.py:325,369,488` |
| J-04 Input provenance and write-once attempt artifacts | `eval/s11/judging.py:117–174,273–275` and `eval/s11/ragas_inputs.py:786,807,962,1048–1049` | `tests/test_s11b2c3_judging.py:235,291,458,641` |
| J-05 Infrastructure classification and repeat retry | `eval/s11/ragas_inputs.py:552–574,992–993,1020` and `eval/s11/judging.py:183–215,268–269` | `tests/test_s11b2c3_judging.py:401,425,625` |
| J-06 Eligible completed runs and HY5 exclusion | `eval/s11/judging.py:58–85` and `eval/s11/ragas_inputs.py:150–170` | `tests/test_s11b2c3_judging.py:205,235,291` |
| J-07 Judge selection, cached sensitivity, and request parameters | `eval/s11/judging.py:117–139,177–180,267,295` and `eval/s11/ragas_inputs.py:63–76,474,1009–1026` | `tests/test_s11b2c3_sensitivity.py:49,63,76,123,147` |
| J-08 Guarded Azure calls and per-attempt usage | `eval/s11/ragas_inputs.py:807–855,998–1008` and `pageindex/pi_client.py:933–1098,1108` | `tests/test_s11b2c3_judging.py:458,512` |
| J-09 Recorder on each attempt | `eval/s11/ragas_inputs.py:292,489–494,983–986` | `tests/test_s11b2c3_judging.py:235,458` |
| J-10 | moved to S11b2c-4 (J-22) | — |
| J-11 | moved to S11b2c-4 (J-22) | — |
| J-12 | Not code (tool choice, recorded outside the repo) | — |
| J-13 | Process rules: fakes only, 0 Azure calls, plan gate per Part, Hariom ran all tests and git; see self-audit items 8, 9 and 11 | — |
| J-14 Fresh judge and embedding requests | `eval/s11/ragas_inputs.py:474,485,983–989` | `tests/test_s11b2c3_judging.py:458` |
| J-15 Fixed expected versions for judging | `eval/s11/ragas_inputs.py:59–76,977–981` and `pageindex/pi_client.py:75,810–857,1033–1050` | `tests/test_s11b2c3_judging.py:488,502` |
| J-16 Count-only output | `eval/s11/judging.py:218–232,303–311` | `tests/test_s11b2c3_judging.py:547` |
| J-17 Bounded concurrency and sorted results | `eval/s11/judging.py:270` and `eval/s11/ragas_inputs.py:857–888,1032` | `tests/test_s11b2c3_judging.py:565,585` |
| J-18 Dev smoke run and prompt maxima | `eval/s11/judging.py:58–62,231–232,283–295` and `eval/s11/ragas_inputs.py:796,1008,1047` | `tests/test_s11b2c3_judging.py:593,625` |
| J-19 | not code: S11b3 checklist | — |
| J-20 Live-mode gate and Azure-only judging | `eval/s11/driver.py:146–152`, `eval/s11/judging.py:282`, and `eval/s11/ragas_inputs.py:842–855` | `tests/test_s11b2c3_judging.py:222` |
| J-21 Smoke folder markers, manifest flag, and normal JSONL | `eval/s11/ragas_inputs.py:786–806,1047` and `eval/s11/judging.py:169–173` | `tests/test_s11b2c3_judging.py:593,625` and `tests/test_s11b2c3_sensitivity.py:147` |
| J-22 Driver and flaky test moved to S11b2c-4 | approved ruling (J-22) | — |
| J-23 Shared response-read retry and accounting | `pageindex/pi_client.py:933–982` | `tests/test_s11b2c3_judging.py:512` and `tests/test_s11b1_judge_guard.py:42,137` |

## Part A facts

Ragas input and Azure guard line numbers are from the pre-Part B survey where marked. The decision table above cites their post-Part C locations.

| Survey item | Finding and evidence |
|---|---|
| Existing Ragas code | **Confirmed.** Pre-Part B `eval/s11/ragas_inputs.py:178,217` wrote the builder's JSONL exclusively. `:253,369,407` defined the recorder, flags, and metric factory. The evaluator at `:620` called the builder at `:649` and nested repeat and item loops at `:676–678`. Its metric handler at `:497–498`, called at `:536`, converted exceptions to metric errors. |
| Existing driver, lock, and tests | **Confirmed.** `eval/s11/driver.py:716–720` checked saved record coverage, `:725` created the part, `:734–735` performed setup, `:826,847` began item handling, and `:1002–1087` built the manifest with `python_version` at `:1060`. CLI catches are at `:1189–1197`. `eval/s11/ledger.py:90–102` raises the lock contention error and releases and closes the lock. `tests/test_s11b2c_driver.py:695–711` omits HTTP 503 from the classification list, while `:874,1259` exercise it elsewhere. The K1 cases are at `:979–991` and the leak fixtures at `:44–59` and `tests/test_s11b2c_tree_build.py:326,343,347,355,426`. |
| Instructor errors | **Confirmed.** The installed `InstructorRetryException` exposes `failed_attempts[*].exception`. An SDK-level `ModelVersionChangedError` is preserved by the SDK, then wrapped by Instructor and retained as the cause. Instructor also stores parse-attempt exceptions. `.venv/Lib/site-packages/instructor/v2/core/errors.py:64–69,103–133,188`, `.venv/Lib/site-packages/instructor/v2/core/retry.py:599–620,655–665,710–738`, and `.venv/Lib/site-packages/openai/_base_client.py:1728–1729`. |
| Ragas analytics | **Confirmed.** The analytics batcher starts its daemon at import and sleeps in the loop. The telemetry opt-out suppresses posts. Pre-Part B `eval/s11/ragas_inputs.py:23–29` set the opt-out before its Ragas imports. `.venv/Lib/site-packages/ragas/_analytics.py:46–49,132–164,222–234,287–289`. |
| S10 lock membership | **Confirmed.** `tests/test_s10b2g_friend_tool.py` is absent from both `files` and `provenance_tests` in `eval/s10/manifests/s10c_code_lock.json:5–296,306–356`. |
| Azure model guard | **Confirmed.** Pre-Part B `pageindex/pi_client.py:806–851` learned the first nonempty returned model per deployment and raised on drift. The deployment comes from the request body at `:909–917` and the returned model comes from response JSON at `:1001–1011`. With the SDK installed, `ModelVersionChangedError` subclasses its `OpenAIError` at `:23–27,54`. |
| Retry layers | **Confirmed.** The installed SDK defaults to `max_retries=2`, while the guarded builder sets it to `0`. The transport allows up to `3` HTTP attempts. Ragas supplies no Instructor override. Instructor uses `max_retries=3` for this async path, with up to `4` attempts on retryable parse errors. It wraps SDK failures without a parse retry. Pre-Part B `pageindex/pi_client.py:50–51,925–999,1092`, `.venv/Lib/site-packages/openai/_constants.py:10`, `.venv/Lib/site-packages/ragas/llms/base.py:1080–1114`, `.venv/Lib/site-packages/instructor/v2/core/client.py:793–838`, and `.venv/Lib/site-packages/instructor/v2/core/retry.py:52–61,570–581,710–738`. |
| Cache and parameters | **Confirmed.** `llm_factory` and `embedding_factory` default to `cache=None`. `InstructorLLM` installs response caching only with a backend. Its reasoning-model mapping forces temperature `1.0`, maps the token limit to `max_completion_tokens`, and removes `top_p`. The pre-Part B recorder forwarded requests directly. `.venv/Lib/site-packages/ragas/llms/base.py:579–584,724–727,771–784,833–883`, `.venv/Lib/site-packages/ragas/embeddings/base.py:37–48,655–662,843`, pre-Part B `eval/s11/ragas_inputs.py:358–366`. |
| Completion signal | **Different in form.** Completion is the final part's `run_manifest.json` with `status` set to `completed`. The driver uses saved record coverage for rerun refusal. `eval/s11/driver.py:458–491,715–731,764,1002–1011,1087`. J-06 additionally checks `STOPPED` in the final part. |
| Embeddings | **Confirmed.** Pre-Part B `eval/s11/ragas_inputs.py:427–446` created embeddings through `embedding_factory` on the same Azure client used for judging. `eval/eval_pageindex.py:133–147` wired that client to the guarded builder. The embedding provider calls the SDK for single and batch inputs in `.venv/Lib/site-packages/ragas/embeddings/openai_provider.py:57–69,108–126`. |
| Legacy evaluator tests and CLI pattern | **Confirmed.** `tests/test_s11b2b_ragas_inputs.py:166–185,239–285,295–369,402–444,447–531` covers exclusions, paths, empty context, metric validity, recorder compatibility, flags, and settings. J-02 preserved those tests. The existing CLI module pattern is at `eval/s11/driver.py:1119–1204`. |

## Differences

| Decision | Prompt or ruling | Source | Observed behavior |
|---|---|---|---|
| R2 | Use `assert_no_source_words` for leak checks. The original wording described whole words. | `tests/_s11_leakcheck.py:65–92` | The helper extracts fixture words and checks substrings in the scrubbed output. Hariom approved leaving it unchanged and using invented fixture words. |
| J-06 | Judge completed runs. | `eval/s11/driver.py:730,1009,1087` and `eval/s11/judging.py:76–85` | The final part must carry a completed manifest and be free of `STOPPED`. Earlier stopped parts may contribute saved records. |
| J-07 | Require an existing verified primary cache for sensitivity. | `eval/s11/judging.py:117–139,295` | Standard sensitivity uses the primary cache and never builds inputs. |
| J-11 / J-22 | The prompt gave an approximate sleep-patch line and moved the fix to a new prompt. | `tests/test_s10b2g_friend_tool.py:539,547–551` | The patch is at `:539`. The assertions at `:547,551` see a shared delay list. S11b2c-4 owns the fix. |
| J-15 | Missing returned model fails only in judging. | `pageindex/pi_client.py:829–857` | The fixed-expectation path rejects missing models. The default guard still learns the first nonempty returned model. |
| J-20 / J-21 | Require real-mode confirmation, use no judging lock, and label smoke folders and manifests. | `eval/s11/judging.py:282–295` and `eval/s11/ragas_inputs.py:796,1047` | Real judging and smoke require `--real` with `REGCLAW_STUB` unset. Smoke has `SMOKE_NEVER_SCORED.txt` and `smoke: true` in manifests. JSONL keeps its normal format. |
| J-23 | Record the response-read change for the shared client. | `pageindex/pi_client.py:933–982` | Response reading is inside the shared retry handlers, including on the default path. |

## Test counts

Source for all counts is Hariom's pasted outputs from 8–9 Dec 2026. The full-suite cases run column adds passed and failed, with skipped cases shown separately.

| Windows full suite | Newly collected | Cases run | Passed | Failed | Skipped |
|---|---:|---:|---:|---:|---:|
| Baseline at f453bb0 (same files as main a77d019) | — | 2915 | 2914 | 1 | 4 |
| After Part B, `12222a1` | 35 | 2950 | 2950 | 0 | 4 |
| After Part C, `1466d83` | 8 | 2958 | 2958 | 0 | 4 |

| Targeted suite | Passed | Failed |
|---|---:|---:|
| First Part B run | 47 | 1 |
| Part B after correction, judging plus Ragas inputs and judge guard files | 49 | 0 |
| Part C, judging and sensitivity files | 43 | 0 |

`tests/test_s11b2c3_judging.py` collected 35 cases. `tests/test_s11b2c3_sensitivity.py` collected 8. The Part C targeted total is 35 + 8 = 43.

## Where it fails / what broke

- **R3 fixture failure.** The first Part B targeted run failed `tests/test_s11b2c3_judging.py::test_stop_found_in_instructor_failed_attempts[failed_attempts-PaidLockHeld]`. The fixture omitted required arguments to `InstructorRetryException` and raised `TypeError` before the walker could inspect the stored `PaidLockHeld`. The correction at `tests/test_s11b2c3_judging.py:379–387` supplies the constructor arguments and retains the terminal cause. The expected fatal stop and production code were unchanged by that correction.
- **Live scope.** The checks above use fakes. The configured `gpt-5-mini-2025-08-07` returned model string remains unconfirmed until the smoke run.
- **Validity.** Under §6, one n/a invalidates the affected metric for the run. The report must account for that run's invalid metric. See `eval/s11/ragas_inputs.py:674–722`.
- **Infrastructure retry.** The judge repeat retry is implemented and tested. It still needs to be recorded in an addendum.
- **Known Windows flake.** The global sleep patch in `tests/test_s10b2g_friend_tool.py:539` can still collect Ragas background sleeps. S11b2c-4 owns the thread-scoped patch.

shared Azure client: response-read errors are now retried and logged on every path

## Left for later

- **S11b2c-4** covers J-10 driver fixes and J-11's flaky test under J-22.
- **S11b2c-2** includes unsealing scores after the grades freeze.
- **A3** records the J-03 stop list, J-05 infra repeat retry, J-07 interpretation, J-16 output limits, J-18 smoke, J-20 real-mode gate, and J-21 smoke labelling.
- **J-19** is the Azure check on the S11b3 checklist. Complete it before S11b3.
