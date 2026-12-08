# S11b2c-1: tree-audit fix, tree-build command, run driver

Date: 2026-12-08 (source: Hariom's pasted outputs).
Branch: `s11b2c1/driver-judging` (source: supplied FACTS; not checked with git here).
Implementation commits: A2 manifest `c84d0ca`; Part B `d1bf999`; Part C `166433b`; baseline main `fb5458b` (source: supplied FACTS).

## 1. PLAIN SUMMARY

- Part B restricts variant B containment to key-item matches; title matches retain the start-distance rule, and Condition 3 counts titles only.
- Part B adds a separate, real-mode, write-once tree-build command with registered settings, build limits, instrumentation, build-local logs and the paid lock.
- Part C adds dev/main orchestration with deterministic ordering, resume, PI-coupled HY budgets, effort selection, retry/stop rules and run manifests.
- Supplied Windows results end at 2915 passed, 4 skipped, 0 failed; CI runs #169, #170 and #171 were green; paid calls in this step were 0 (source: FACTS).
- Judging and cached re-judging remain deferred; the judging prompt adds the recorded manifest/handler work before S11b3 live execution under the USD 60 cap.

## 2. SELF-AUDIT

### 1. Asked vs done (evidence)

Created only `logs/S11b2c1_report.md` after "OK plan". No code or tests changed. Surveyed the requested implementation and tests, mapped decisions to evidence, inventoried refusals, checked the requested manifest fields and classification cases, and recorded the approved distinctions. Parts B and C were already committed; their provenance and validation come from Hariom's supplied FACTS and pasted outputs, not a run performed for this report.

### 2. Decisions I made myself

Read whole source files, grouped the refusal inventory into named checks, and distinguished direct tests from code-only evidence. K3 is guaranteed by construction: main uses the effort dev wrote, and that decision file is write-once. No code-design decision was made here. Earlier-session implementation choices beyond the supplied record: not recorded (earlier session not available).

### 3. Deviations

No deviations in this report task. E-07 permitted the recorded read-only shell commands. E-08 through E-15 approved the distinctions and reporting instructions recorded below. Earlier-session deviations beyond the supplied record: not recorded (earlier session not available).

### 4. How I implemented it (files, commands given, copied)

Source for the following file inventories: Hariom's diff-stat output pasted on 8 Dec 2026.

- A2 manifest, `c84d0ca`, separately: `eval/s11/manifests/prereg_addendum_a2.json`, 11 added lines. The broader `fb5458b..d1bf999` stat includes this commit; it is not part of the Part B-only file list.
- Part B, `c84d0ca..d1bf999`: `eval/s11/tree_audit.py`, `eval/s11/tree_build.py`, `tests/test_s11b2b_tree_audit.py`, `tests/test_s11b2c_tree_build.py`. Pasted stat: 4 files, 1129 insertions, 1 deletion.
- Part C, `d1bf999..166433b`: `eval/s11/answer.py`, `eval/s11/driver.py`, `eval/s11/hybrid.py`, `pageindex/pi_agent.py`, `pageindex/pi_client.py`, `tests/test_s11b2c_driver.py`. Pasted stat: 6 files, 3123 insertions, 9 deletions.
- This report task: `logs/S11b2c1_report.md` only. No files copied and no scratch files created. Earlier implementation commands actually run: not recorded (earlier session not available).

Commands given to Hariom in this report task: collect-only commands for the tree-build, driver and tree-audit test files; at handoff, branch verification, the tree-build test file containing the logs-directory check, staging of the exact report path, and one single-line commit command. None of those project/test/git commands was executed here. The read-only inspection command record is under audit item 11.

### 5. Checks with real output (numbers)

All suite totals, CI results and historical paid-call counts are supplied FACTS. Per-file collection totals and changed-file inventories are from Hariom's pasted outputs dated 8 Dec 2026. The test-count section preserves those sources and states the supported arithmetic. No tests, collection, git commands or project scripts were run for this report.

### 6. Frozen items untouched

This report task did not edit `eval/s10/`, `specs/`, `eval/s11/golden_v1.json`, `eval/s11/prompts/answer_rules_v1.txt`, `eval/s11/manifests/*`, `eval/eval_pageindex.py`, `report.pdf` or installed packages. The approved A2 manifest commit is recorded separately above. The supplied Part B-only and Part C diff stats list no frozen-file changes.

### 7. Holdouts and sealed files not opened

Neither sealed S11 file was opened. Nothing under `data\` was opened, listed, searched, printed, copied or hashed. No holdout was opened. References to paths and schemas in source/tests were inspected without accessing their targets.

### 8. Safety

No commit, push, test run, project-script execution, package command or network call by this report task. `.env` was not opened and no keys were printed. No file outside the repo was accessed or changed, no scratch file was created, and no attribution or authorship trailer was added. Hariom reports that the reviewer checked the implementation commit messages and found no attribution. No guard, hook or permission block occurred during this report task.

### 9. Paid/external calls

0 for this report task. Paid calls in S11b2c-1: 0, from the supplied FACTS. Static inspection did not execute any client or ledger code.

### 10. Not checked / assumed

Git state and historical runs were not independently rerun or inspected with git. Installed packages were not opened. Linux skip conclusions below are static guard analysis combined with the supplied package-absence facts, not a fresh Linux run. CI green covers only tests that ran there; the supplied Windows full suite is the full proof for this step. Live calls remain untested. Missing direct tests are identified below. Earlier-session details absent from the supplied record: not recorded (earlier session not available).

### 11. Errors, retries, runs started

No command failures, test retries, project runs or paid runs were started here. Some early reads were repeated because displayed output was truncated. Historical R3 expectation failures and the known flaky tests are recorded in "Where it fails / what broke", sourced to FACTS; other earlier-session errors or retries are not recorded (earlier session not available).

Complete shell-command record for this report task, in submission order; all commands below were read-only inspection commands:

<details>
<summary>Read-only command record</summary>

```powershell
Get-Content -LiteralPath CLAUDE.md
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' logs/S11b2b_report.md eval/s11/tree_audit.py eval/s11/tree_build.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' 'tree_build|tree_audit|s11.driver|s11 import driver|model_context_window_exceeded|running.event.loop|logs[/\\]|glob\(.*log|rglob\(.*log' tests
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' tasks.py tests/conftest.py tests/_s11_leakcheck.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' logs/S11b2b_report.md
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' eval/s11/tree_build.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' eval/s11/tree_audit.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' 'tree_build|tree_audit|s11.driver|s11 import driver|model_context_window_exceeded|running.event.loop|logs[/\\]|glob\(.*log|rglob\(.*log' tests
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' eval/s11/driver.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' eval/s11/ragas_inputs.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' 'logs|S11b2c|model_context_window_exceeded|running.event.loop' tests
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' eval/s11/hybrid.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' eval/s11/answer.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' eval/s11/ledger.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' pageindex/pi_client.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' pageindex/pi_agent.py
```

```powershell
rg -n -i --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' 'logs|rglob.*md|glob.*md' tests
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' tests/test_s11b2c_driver.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' tests/test_s11b2c_tree_build.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' tests/test_s11b2b_tree_audit.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' 'rglob|os\.walk|\.glob\(|\.iterdir\(' tests
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' 'cap_usd|bill_against_cap' pageindex/pi_prices.yaml
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' 'def test_.*(ledger|cap|lock|write_once)|class Test.*(Ledger|Cap|Lock)|s11.ledger|evaluate_ragas_run' tests
```

```powershell
rg -n -i --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' 'ls-files|tracked.files|suffix.*md|markdown|sensitive|attribution|report.*scan|scan.*report' tests logs
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' tests/test_s8_prompt_versions.py tests/test_s11b1_ledger.py tests/test_s11b2b_ragas_inputs.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' 'mcp/test|test_.*(scan|secret|leak)|logs.*test|test.*logs' logs
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' tests/test_s10c3_render.py
```

```powershell
Get-ChildItem -LiteralPath logs -Name
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^' eval/s11/tree_instrument.py tests/test_s11b2b_tree_instrument.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' 'importorskip|skipif|pytest\.mark\.skip|pytest\.skip|^def test_|^@pytest.mark.parametrize' tests/test_s11b2c_tree_build.py tests/test_s11b2c_driver.py tests/test_s11b2b_tree_audit.py
```

```powershell
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**' '^## |^### [0-9]+[.]' logs/S11b2c1_report.md
```

</details>

The report was created with a file-edit operation, not a shell write command. No tests or scripts were added to verify this documentation change.

### 12. Risks for later + what I need from Hariom

Judging, live execution, failure-handler coverage and remaining protocol work are listed below. Hariom must verify the branch, run the named logs-directory-check test file, stage and commit only this report. The later full Windows suite, push, PR, CI review and merge remain Hariom's steps under the reviewer's approval gates.

## 3. Decision -> file:line -> test (file::name)

"Confirmed" below means static code and test-assertion inspection. It does not claim that tests were executed for this report. Historical change attribution comes from the supplied diff stats.

| Decision | Finding and code evidence | Test evidence |
|---|---|---|
| S11b2c-02 | Different: main order is sorted then shuffled with the registered seed, `eval/s11/driver.py:196`, `:208`; compact UTF-8 JSON hash, `:213`; shared schedule, `:711`; saved order, `:1022`. Python field differs at `:1060` (E-08). | `tests/test_s11b2c_driver.py::test_order_dev_sorted`; `tests/test_s11b2c_driver.py::test_order_main_deterministic_and_distinct`; `tests/test_s11b2c_driver.py::test_main_r1_system_sequence_and_hy5_once`. No test requiring sys.version. |
| S11b2c-03 | Confirmed with E-10 boundary: content causes at `eval/s11/driver.py:112`, `:248`; exception classes at `:262`; immediate rerun at `:844`; infra-twice record before circuit stop at `:891`. | `tests/test_s11b2c_driver.py::test_classify_outcome_all_failure_table_rows`; `tests/test_s11b2c_driver.py::test_content_failure_never_retried`; `tests/test_s11b2c_driver.py::test_infra_retry_once_then_success_resets_counter`; `tests/test_s11b2c_driver.py::test_infra_twice_records_failed_and_continues`. |
| S11b2c-04 | Confirmed: load any saved status at `eval/s11/driver.py:458`; exclude completed pairs at `:716`; new part at `:723`; deterministic order at `:709`. | `tests/test_s11b2c_driver.py::test_resume_creates_part_2_skips_recorded_and_couples_hy`. No separate dev-resume test found. |
| S11b2c-05 | Confirmed: distinct PI pages required at `eval/s11/driver.py:240`; fallback/cap at `eval/s11/hybrid.py:78` and driver `:230`; local PI manifest at `:494`; tree hash checked at `:648`; HY5 placement at `:219`. | `tests/test_s11b2c_driver.py::test_hy_budget_coupling_flags_and_missing_pi_refusal`; `tests/test_s11b2c_driver.py::test_pi_uses_run_local_manifest_and_unchanged_pi_agent`; `tests/test_s11b2c_driver.py::test_tree_sha_and_pdf_sha_mismatch_refused_before_item_1`; `tests/test_s11b2c_driver.py::test_main_r1_system_sequence_and_hy5_once`; `tests/test_s11b2c_driver.py::test_main_r2_r3_omit_hy5`. |
| S11b2c-06 | Confirmed CLI behavior, with stdout wording difference below: guard at `eval/s11/tree_build.py:115`; allocation/limit at `:132`; exclusive creation at `:251`; lock at `:240`; manifest at `:279`; separate command at `:339`. | `tests/test_s11b2c_tree_build.py::test_tree_build_refuses_stub_mode_or_missing_real_flag`; `tests/test_s11b2c_tree_build.py::test_tree_build_refuses_third_build_and_existing_folder`; `tests/test_s11b2c_tree_build.py::test_tree_build_refuses_held_paid_lock`; `tests/test_s11b2c_tree_build.py::test_tree_build_chdir_jsonlogger_manifest_and_zero_leak`. |
| S11b2c-07 | Confirmed guards/defaults: `eval/s11/driver.py:91`, `:638`, `:714`, `:725`, `:828`, `:1002`; ledger defaults at `eval/s11/ledger.py:60`; cap at `:23`, `:499`, and `pageindex/pi_prices.yaml:5`. Requested manifest fields mapped below, including naming/granularity differences. | `tests/test_s11b2c_driver.py::test_write_once_refuses_completed_run_and_existing_effort_and_cli_real_guard`; `tests/test_s11b2c_driver.py::test_stop_switch_checked_before_every_item`; `tests/test_s11b2c_driver.py::test_paid_lock_held_and_released_on_stop_and_manifest_zero_leak`; `tests/test_s11b1_ledger.py::test_ledger_cap_reserve_settle_timeout_retained_and_reload`; `tests/test_s11b1_ledger.py::test_usage_logger_fields_settings_and_q3_requirements`. |
| S11b2c-08 | Not done: moved to judging prompt. Existing helper at `eval/s11/ragas_inputs.py:620` has the problems below. | No completed judging-orchestration test found. |
| S11b2c-09 | Not done: moved to judging prompt. Inputs are rebuilt at `eval/s11/ragas_inputs.py:649`. | No completed cached re-judging test found. |
| S11b2c-20 | Confirmed: containment only for key_item at `eval/s11/tree_audit.py:860`; title distance at `:863`; Condition 3 title-only at `:875`; A/C disable containment at `:1025`, `:1055`. | `tests/test_s11b2b_tree_audit.py::test_variant_b_title_match_3_pages_early_fails_cond2`; `tests/test_s11b2b_tree_audit.py::test_variant_b_key_item_match_inside_span_pm1_passes_cond2`; `tests/test_s11b2b_tree_audit.py::test_variant_b_key_item_match_outside_span_pm1_fails_cond2`; `tests/test_s11b2b_tree_audit.py::test_variant_a_unchanged_on_existing_fixture`; `tests/test_s11b2b_tree_audit.py::test_one_to_one_matching_tie_breaks_and_variants_a_b_c`. |
| K1 | Confirmed during item execution: immediate-stop classification at `eval/s11/driver.py:262`, no rerun at `:849`, STOPPED at `:975`. Pre-run refusals follow E-10. | `tests/test_s11b2c_driver.py::test_classify_outcome_all_failure_table_rows`; `tests/test_s11b2c_driver.py::test_k1_immediate_stop_no_retry`. Coverage limits below. |
| K2 | Different only in the Python-version requirement: `eval/s11/driver.py:1060` records platform.python_version(), not sys.version. Order/hash behavior is confirmed at `:196`, `:213`, `:1022`. | Order tests under S11b2c-02; no sys.version assertion. |
| K3 | Confirmed by construction: non-ok or turn-cap selection at `eval/s11/driver.py:300`; exclusive effort write at `:999`; validation at `:529`; main adopts the choice at `:702`. | `tests/test_s11b2c_driver.py::test_dev_runs_9_items_at_medium_and_writes_effort_json`; `tests/test_s11b2c_driver.py::test_effort_rule_k3_medium_vs_high_and_main_validation`. No direct dev-infra-twice-to-HIGH test found; status logic at `:315` covers that case. |
| K4 | Confirmed: registered defaults at `eval/s11/tree_build.py:46`; explicit CLI node limits at `:351`; overrides recorded at `:298` and printed through `:326`. | `tests/test_s11b2c_tree_build.py::test_tree_build_k4_cli_overrides_recorded_and_printed`; `tests/test_s11b2c_tree_build.py::test_tree_build_chdir_jsonlogger_manifest_and_zero_leak`. |
| K5 | Confirmed: build invocation inside both CWD and instrumentation contexts at `eval/s11/tree_build.py:265`. | `tests/test_s11b2c_tree_build.py::test_tree_build_chdir_jsonlogger_manifest_and_zero_leak`; `tests/test_s11b2c_tree_build.py::test_tree_build_instrument_restored_after_fake_build_tree_raises`. |
| K6 | Confirmed: usage classification at `pageindex/pi_client.py:330`; navigation at `pageindex/pi_agent.py:330`; verifier labels at `:251`, `:467`; shared answer classification at `eval/s11/answer.py:177`. | `tests/test_s11b2c_driver.py::test_k6_pi_client_context_window_exceeded`; `tests/test_s11b2c_driver.py::test_k6_pi_agent_nav_and_verifier_context_window_exceeded`; `tests/test_s11b2c_driver.py::test_k6_answer_py_hy_wd_context_window_exceeded`. |
| K7 | Confirmed: strict threshold comparison at `eval/s11/driver.py:123`, `:879`, `:910` stops on the fourth consecutive infra-failed attempt; second-attempt record at `:896` precedes STOPPED; reset at `:914`. | `tests/test_s11b2c_driver.py::test_three_consecutive_infra_then_success_does_not_stop`; `tests/test_s11b2c_driver.py::test_four_consecutive_infra_stops_run_writes_stopped`; `tests/test_s11b2c_driver.py::test_infra_retry_once_then_success_resets_counter`. |
| K8 | Confirmed: running-loop guard at `eval/s11/hybrid.py:150`, `:174`, `:318`; local PI manifest/tree validation as under S11b2c-05. | `tests/test_s11b2c_driver.py::test_hy_refuses_inside_running_event_loop`; `tests/test_s11b2c_driver.py::test_pi_uses_run_local_manifest_and_unchanged_pi_agent`; `tests/test_s11b2c_driver.py::test_tree_sha_and_pdf_sha_mismatch_refused_before_item_1`. |
| K9 | Confirmed normal lock/cap path: whole run inside `eval/s11/driver.py:714`; unlock/close in `eval/s11/ledger.py:93`; reservation cap at `:499`. E-12 cleanup-error limitation remains. | `tests/test_s11b2c_driver.py::test_paid_lock_held_and_released_on_stop_and_manifest_zero_leak`; `tests/test_s11b1_ledger.py::test_paid_lock_contender_and_cleanup`; `tests/test_s11b1_ledger.py::test_ledger_cap_reserve_settle_timeout_retained_and_reload`. |

## 4. Code facts checked

### Registered behavior

- Tree audit: variant B uses `node_start - 1 <= expected_start <= node_end + 1` only for match_source key_item; title matches retain absolute start distance at most 1. A/C use the title rule. Condition 3 counts title matches only (`eval/s11/tree_audit.py:860`, `:875`, `:1020`, `:1050`). Historical no-change attribution for A/C is supported by the Part B stat and regression tests, not a git run here.
- Tree build: default root `data\s11\tree`, limit 2, registered standard mode, index_model and summary_model `anthropic/claude-sonnet-5-5`, toc_check_page_num 20, max_page_num_each_node 10, max_token_num_each_node 20000, summaries on and node text off (`eval/s11/tree_build.py:43`, `:46`, `:99`). The CLI exposes the two explicit node-limit options and the lock option (`:351`, `:355`). The build runs under the paid lock, CWD change and instrumentation (`:240`, `:265`); config, package/commit metadata, UTC times, build-log path, tree hash and ledger totals enter the manifest (`:279`). Default lock path is `data\runs\s11_paid.lock` (`eval/s11/ledger.py:66`).
- Main order: runs 1, 2, 3 start from sorted IDs and shuffle with random.Random(f"S11-v1|order|{run_num}") (`eval/s11/driver.py:196`). The same order is used for each system (`:712`); run 1 places HY5 after HY and before WD (`:219`). Dev IDs are sorted without shuffling (`:203`).
- Outcomes: content failures are not rerun; infra errors get one immediate item rerun after wrapper retries; the second infra failure records failed:infra_twice. A successful returned outcome resets the consecutive infra counter. Four consecutive infra-failed attempts stop the run, with the second-attempt failed record written first (`eval/s11/driver.py:262`, `:844`, `:891`, `:914`). The fixed refusal sentence is an ordinary status-ok answer with a refusal flag, not a content failure (`pageindex/pi_agent.py:559`; driver `:255`).
- Resume: saved records of any status are loaded, completed pairs skipped and a new part allocated (`eval/s11/driver.py:458`, `:716`, `:723`). The order/seed algorithm stays fixed (`:709`).
- HY: distinct saved PI pages determine k; 0 falls back to 5 with k_fallback_5, above 40 caps at 40 with k_capped_40 (`eval/s11/driver.py:230`, `:240`; `eval/s11/hybrid.py:78`). Missing PI records refuse HY; running-event-loop calls refuse before hybrid work (`eval/s11/hybrid.py:150`, `:174`, `:318`). Required --tree-sha is validated before any item (`eval/s11/driver.py:556`, `:648`, `:1123`).
- K3: any non-ok dev result or max_turns selects HIGH; otherwise MEDIUM (`eval/s11/driver.py:315`). Dev starts at medium (`:691`), writes effort.json once (`:999`), and main reads and uses that decision (`:696`, `:702`). The effort guarantee holds by construction, not by comparing an extra argument. A dev failed:infra_twice result is non-ok and therefore selects HIGH; a direct test for that exact dev scenario was not found.
- Defaults: runs root `data\s11\runs`, cache `data\s11\embed_cache`, stop file `data\runs\s11_STOP` (`eval/s11/driver.py:91`). Ledger, usage and lock come from default_s11_paths (`eval/s11/ledger.py:60`). The configured cap is USD 60 (`pageindex/pi_prices.yaml:5`); reservation refusal is at `eval/s11/ledger.py:499`. Answer/navigation/verifier wrappers receive the shared ledger (`eval/s11/answer.py:203`, `:251`; `pageindex/pi_agent.py:696`, `:714`); billed wrapper attempts reserve before the call (`pageindex/pi_client.py:248`).
- K6: model_context_window_exceeded becomes failed:model_context_window_exceeded or failed:verifier_model_context_window_exceeded downstream (`eval/s11/answer.py:177`; `pageindex/pi_agent.py:251`, `:330`, `:467`). Client usage records the specific cause (`pageindex/pi_client.py:330`).
- Fake-suite entry points: `tasks.py:50` sets REGCLAW_STUB and runs its suites; `tests/conftest.py:11` defaults tests to stub mode. These entry points were read, not executed.

A2 identity is supplied FACTS, not independently hashed here: `specs/S11_PREREG_ADDENDUM_A2.md`, sha256_lf `3d967b0af798cc936d0149188d062731e4e6c9af6c361f75605c5db40cbb995c`, 9700 bytes; manifest `eval/s11/manifests/prereg_addendum_a2.json`, committed as `c84d0ca`.

### Row -07 run-manifest field check (E-14)

Source: static manifest construction in `eval/s11/driver.py:1002` through `:1087`, plus the collector at `:420`. "Present as" identifies nested or differently named fields; it does not claim a literal top-level key with the row's shorthand name.

| Requested field | Present or missing; file:line |
|---|---|
| phase | Present semantically as mode, `eval/s11/driver.py:1005`; literal phase key missing. Naming Difference. |
| run | Present as run_name and run_number, `eval/s11/driver.py:1004`, `:1006`. |
| part | Present as part_name and part_number, `eval/s11/driver.py:1007`, `:1008`. |
| order | Present as order.question_ids, with seed and systems, `eval/s11/driver.py:1022`, `:1024`, `:1026`. |
| order_sha256 | Present inside order, `eval/s11/driver.py:1025`; canonical hash construction at `:213`. |
| python_version | Present as code_and_packages.python_version, `eval/s11/driver.py:1060`; value is platform.python_version(). sys.version is missing, accepted Difference E-08. |
| golden manifest sha | Present as golden_manifest_sha256, `eval/s11/driver.py:1021`. |
| prereg manifest sha | Present in frozen_sha256, `eval/s11/driver.py:1019`; registration at `:98`; manifest_sha256 collected at `:436`. |
| A1 manifest sha | Present in the same map, `eval/s11/driver.py:1019`, registration `:99`, collector `:436`. |
| A2 manifest sha | Present in the same map, `eval/s11/driver.py:1019`, registration `:100`, collector `:436`. |
| answer_rules sha | Present through the answer-rules entry registered at `eval/s11/driver.py:102`: its manifest hash at `:436` and source-file sha256_lf entries at `:438`, embedded through `:1019`. No separate flat answer_rules_sha field. Frozen file not opened here. |
| tree sha256 (main only) | Present as tree_sha256, `eval/s11/driver.py:1018`. Also recorded for dev because validation at `:648` is unconditional. Scope Difference: not main-only. |
| effort | Present as settings.effort, source and decision-file hash, `eval/s11/driver.py:1029`, `:1030`, `:1031`. |
| models | Requested generator/verifier/embedding settings at `eval/s11/driver.py:1032` through `:1035`; returned generator/verifier models and observed embedding models at `:1078` through `:1082`. |
| anthropic-version header value | Present as settings.anthropic_version, `eval/s11/driver.py:1044`; obtained from the SDK constant by `:177`. This records the configured constant, not a captured wire request. |
| start/end UTC | Present as start_utc and end_utc, `eval/s11/driver.py:1013`, `:1014`. |
| counts by status | Present as aggregate ok/refusal/content-failed/infra-twice counts, `eval/s11/driver.py:1072` through `:1075`, plus completion totals at `:1068`. A histogram keyed by every exact status string is missing; granularity Difference. |

### Refusal inventory

12 grouped checks; 8 have a direct test for at least one branch. Source: the cited-code/test inventory below, counted as requested in the report approval; this is not a runtime count or a claim that every branch in a tested group has coverage.

Logical refusals below precede new part/result creation. Acquiring the OS lock can create its backing file; that persistent file is described separately. CLI validation exceptions use the nonzero handler at `eval/s11/driver.py:1189`, write-once/held-lock exceptions at `:1192`, and other exceptions at `:1195`. Direct API calls raise instead of returning a process exit code.

| Check | Code and output/exit behavior | Direct test |
|---|---|---|
| Required CLI arguments / invalid main run choice | `eval/s11/driver.py:1121`, `:1123`, `:1159`, `:1162`: argument parsing rejects before execution, without run output; nonzero exit. | No test found. |
| Missing --real / REGCLAW_STUB still set | `eval/s11/driver.py:146`, `:638`: preflight rejection, no run output; nonzero at `:1189`. | `tests/test_s11b2c_driver.py::test_write_once_refuses_completed_run_and_existing_effort_and_cli_real_guard`, cases at `:1513`, `:1532`. |
| Invalid internal mode / main run number | `eval/s11/driver.py:641`, `:206`: validation before part creation; nonzero through CLI. | No test found. |
| Missing PDF/tree, malformed or mismatched tree SHA, invalid tree JSON/shape | `eval/s11/driver.py:645`, `:163`, `:556`: rejection before output; nonzero. | `tests/test_s11b2c_driver.py::test_tree_sha_and_pdf_sha_mismatch_refused_before_item_1` covers mismatches. Other branches: no direct test found. |
| Freeze/golden validation, PDF SHA, dev/test IDs | `eval/s11/driver.py:420`, `:668`, `:676`, `:679`, `:693`, `:705`: pre-part rejection, no run output; nonzero. | `tests/test_s11b2c_driver.py::test_tree_sha_and_pdf_sha_mismatch_refused_before_item_1` covers PDF mismatch. Other driver rejection branches: no direct test found. |
| Existing dev effort destination | `eval/s11/driver.py:689`: refuses overwrite before part creation; nonzero at `:1192`. | `tests/test_s11b2c_driver.py::test_write_once_refuses_completed_run_and_existing_effort_and_cli_real_guard`. |
| Missing/unreadable/invalid main effort decision or provenance mismatch | `eval/s11/driver.py:529`, `:696`: rejects before part creation; nonzero. A valid choice is adopted at `:702`. | `tests/test_s11b2c_driver.py::test_effort_rule_k3_medium_vs_high_and_main_validation` covers missing decision and tree provenance mismatch. Other rejection branches: no direct test found. |
| Paid lock held | `eval/s11/driver.py:714`, `:723`, `:826`, `:1192`: refuses before part creation, no new run output, nonzero. E-10 accepted boundary. | `tests/test_s11b2c_driver.py::test_paid_lock_held_and_released_on_stop_and_manifest_zero_leak`, `:1739`, `:1753`; test uses direct API refusal. CLI exit follows `:1192`. |
| Prior run path not a directory, noncontiguous parts, duplicate records, malformed prior JSON | `eval/s11/driver.py:458`, `:471`, `:485`, `:487`, `:490`: load-state failure before new part creation; nonzero. | No direct rejection test found. |
| Run already complete | `eval/s11/driver.py:716`: refuses before creating another part; nonzero. | `tests/test_s11b2c_driver.py::test_write_once_refuses_completed_run_and_existing_effort_and_cli_real_guard`. |
| Existing unfinished run/part directories | Resume, not refusal: `eval/s11/driver.py:458`, `:716`, `:723` selects a new part and skips saved items. | `tests/test_s11b2c_driver.py::test_resume_creates_part_2_skips_recorded_and_couples_hy`. |
| Conflicting next-part path | `eval/s11/driver.py:725`, `:727`: exclusive creation refuses overwrite; nonzero. | No direct collision test found. |

These logical checks do not establish write-nothing behavior for arbitrary filesystem failures during directory creation at `eval/s11/driver.py:722` or `:725`; no direct failure-injection test was found.

Startup stop file is an in-run stop, not a pre-run refusal (E-11): the part exists at `eval/s11/driver.py:725`, PI-store setup occurs at `:735`, then the stop file is checked at `:828`. The event is appended at `:832`, STOPPED written at `:975`, run manifest at `:1087`, and the CLI exits nonzero at `:1200`. The startup case is `tests/test_s11b2c_driver.py::test_stop_switch_checked_before_every_item` at `:1206`.

### Paid-lock mechanism

The paid lock is an OS lock backed by a file that stays on disk. `eval/s11/ledger.py:76` opens/creates the file; Windows locking is at `:84`, Unix flock at `:88`; normal finally cleanup unlocks/closes at `:93` through `:102`, with no unlink. File existence alone is not the held-lock check. The default backing path is `data\runs\s11_paid.lock` (`:66`).

The OS releases the lock on process exit. The holder termination and subsequent reacquisition are exercised by `tests/test_s11b1_ledger.py::test_paid_lock_contender_and_cleanup`, with termination at `:213` and reacquisition at `:229`. This does not inject an unlock/close failure.

### Differences and accepted distinctions

| Decision / wording | What the code does |
|---|---|
| S11b2c-02/K2: sys.version requested | `eval/s11/driver.py:1060` records platform.python_version() as python_version. Accepted E-08: the judging prompt adds sys.version and keeps python_version. |
| K1: PaidLockHeld implies STOPPED | Accepted E-10: pre-run refusal at `eval/s11/driver.py:714` precedes part creation at `:723` and handler at `:826`; CLI REFUSED handler at `:1192`. Evidence `tests/test_s11b2c_driver.py:1739`, `:1753`. STOPPED applies during a run once a part exists. |
| Pre-run refusals called REFUSED | Literal CLI labels differ: ERROR at `eval/s11/driver.py:1189`, REFUSED at `:1192`, FAILED at `:1195`; all are nonzero. |
| Row -07 field naming | phase is mode (`eval/s11/driver.py:1005`); run/part use name and number fields (`:1004`, `:1006`, `:1007`, `:1008`); order/hash and version are nested (`:1022`, `:1060`). Literal phase key is missing; semantic value is present. |
| Tree SHA main-only | `eval/s11/driver.py:1018` records it for dev as well, following unconditional validation at `:648`. |
| Counts by exact status | `eval/s11/driver.py:1072` through `:1075` aggregates outcome classes; no per-exact-status histogram is emitted. |
| Tree build prints counts only | `eval/s11/tree_build.py:319` also prints config, hashes, UTC, package/commit metadata and build-log basename. It excludes source/tree text; explicit override printing is required by K4. |
| Unexpected errors always create STOPPED | Setup after part creation but before `eval/s11/driver.py:826`, and lock cleanup outside that handler, can reach `:1195` without STOPPED. Accepted for reporting under E-12/E-13; outer-handler work is deferred below. |

K3 is not a missing argument-comparison check: the approved guarantee is by construction, as described above. Fragile ordinary-word leak fixtures are a known test limitation below, not a code change in this report.

## 5. Test counts

### Supplied Windows and CI results

Source: original FACTS, accepted as Hariom's earlier outputs/decision log; not rerun here.

| Revision | Windows full fake suite: passed | Skipped | Failed |
|---|---|---|---|
| fb5458b | 2871 | 4 | 0 |
| d1bf999 | 2885 | 4 | 0 |
| 166433b | 2915 | 4 | 0 |

CI runs #169, #170, #171: green, per FACTS. Paid calls in S11b2c-1: 0, per FACTS.

### Hariom's collection output, 8 Dec 2026

| File | Collected items | Source detail |
|---|---|---|
| tests/test_s11b2c_tree_build.py | 7 | Pasted collect output names all tree-build tests. |
| tests/test_s11b2c_driver.py | 30 | Pasted collect output includes test_k1_immediate_stop_no_retry with 7 parameter cases. |
| tests/test_s11b2b_tree_audit.py | 19 | Pasted collect output: 12 earlier items plus 7 new items. |

The new audit items are `test_variant_b_title_match_3_pages_early_fails_cond2`; `test_variant_b_key_item_match_inside_span_pm1_passes_cond2[19]`, `[22]`, `[25]`; `test_variant_b_key_item_match_outside_span_pm1_fails_cond2[18]`, `[26]`; and `test_variant_a_unchanged_on_existing_fixture` (source: pasted collection output).

Supported arithmetic: B: +14 = 7 tree-build + 7 new audit; C: +30 driver. Sources: the suite totals above, pasted collection totals, and the Part B-only/Part C diff stats. The B-only stat changes no other test file; the C stat changes only the driver test file. The separate A2 manifest addition in the broader baseline-to-B stat is not a test-file change.

### Linux skip boundary

Source: static skip-guard inspection of the new tests, plus FACTS that Linux CI lacks litellm/ragas/PyPDF2/pageindex. These are dependency-based expectations, not a fresh Linux collection/run.

| New test set | Explicit skip evidence |
|---|---|
| Tree-build compatibility item | `tests/test_s11b2c_tree_build.py::test_tree_build_subprocess_import_and_pageindex_compat`, defined at `:504`, calls pytest.importorskip("pageindex.utils") at `:540`. With the supplied absent dependency it skips there; the subprocess import assertion before that line can already have run. |
| Remaining new tree-build items | No importorskip/skipif guard in the tests defined at `tests/test_s11b2c_tree_build.py:108`, `:142`, `:221`, `:259`, `:309`, `:429`. |
| New driver items | No explicit importorskip/skipif guard found in `tests/test_s11b2c_driver.py`; definitions start at `:360` and include the K1 parametrization at `:979`. The collected count is 30 from Hariom's output. |
| New audit items | No explicit importorskip/skipif guard in the new cases at `tests/test_s11b2b_tree_audit.py:915`, `:953`, `:993`, `:1033`; the collected new-item count is 7 from Hariom's output. |

The older `tests/test_s11b2b_tree_audit.py::test_contents_real_synthetic_pdf_pymupdf_and_pypdf2_parity` also has importorskip guards at `:446` and `:447`, so the supplied absent PyPDF2 skips that existing item. Other dependency-sensitive tests elsewhere can skip as stated in FACTS. CI green covers only tests that ran there; the supplied Windows full suite is the full proof for this step.

### Test involving repo logs/

`tests/test_s11b2c_tree_build.py::test_tree_build_chdir_jsonlogger_manifest_and_zero_leak` snapshots directory entries at `:313` and compares them at `:385`: the build must add nothing to repo logs/. It does not inspect report contents. A report already present before the test starts is compatible with the snapshot comparison. No report-content scanner was found in the permitted search paths. `tests/_s11_leakcheck.py:76` checks supplied output strings, not report files.

## 6. Where it fails / what broke

### Supplied R3 expectation failures and known flakes

Source: original FACTS. The three Part B/C failures were expectation bugs, not code bugs: fake secret word Desc collided with the key if_add_doc_description; one collided with item_done; and an expectation used the wrong guard order. The recorded correction is to use invented leak-test words. Current fixture source collections still contain ordinary dictionary words (`tests/test_s11b2c_driver.py:44`; `tests/test_s11b2c_tree_build.py:426`), so substring-based leak assertions remain fragile and false failures are possible. No fixture/source text is reproduced here.

Known Windows flakes, from FACTS: `tests/test_s10b2h_retest_a3.py::test_http_security_and_page` can hit WinError 10053; `tests/test_s10b2g_friend_tool.py::test_permission_retries_third_attempt_or_all_five` can race a ragas analytics thread against a global time.sleep patch. They pass when run alone. Linux dependency skips and the resulting CI evidence boundary are listed above.

### Build/run limits and untested failure boundaries

- A crashed build counts toward the 2-build limit. Allocation occurs before the build (`eval/s11/tree_build.py:251`, `:267`); enumeration counts matching build entries without requiring a completed manifest (`:139`). The crash test and limit test are separate; no direct next-allocation-after-crash test was found.
- The driver has only run against fakes; no live call yet (FACTS). Runtime behavior against real services remains for later.
- An item-raised PaidLockHeld is classified as immediate stop (`eval/s11/driver.py:269`, `:849`) and follows the STOPPED path at `:975`. No direct test injects it during an item: classification only at `tests/test_s11b2c_driver.py:725`.
- Lock release/close errors at `eval/s11/ledger.py:97` through `:102` occur outside the item handler and reach `eval/s11/driver.py:1195`; STOPPED is not guaranteed. No test (E-12).
- Setup errors after part creation at `eval/s11/driver.py:725`, such as page extraction at `:734`, occur before the item handler at `:826`; they can leave partial output without STOPPED and reach the CLI handler at `:1195`. No direct setup-failure test found. E-13 defers one outer handler and failure-injection tests.
- The refusal inventory identifies further branches without direct tests. Broad grouped coverage must not be read as proof of every validation branch, arbitrary filesystem errors, dev resume, or the exact dev-infra-twice effort scenario.

### Classification versus end-to-end K1 coverage (E-15)

Classification test: `tests/test_s11b2c_driver.py::test_classify_outcome_all_failure_table_rows`, defined at `:678`. End-to-end immediate-stop test: `tests/test_s11b2c_driver.py::test_k1_immediate_stop_no_retry`, parameter list at `:979` and definition at `:991`. Sources: inspected assertions and Hariom's pasted parameter collection.

| Case requested | Classification test | End-to-end K1 parameter list |
|---|---|---|
| HTTP 408 | Present, `tests/test_s11b2c_driver.py:704` | Absent; infra behavior, not an immediate-stop case. |
| HTTP 422 | Present, `tests/test_s11b2c_driver.py:722` | Absent. |
| HTTP 429 | Present, `tests/test_s11b2c_driver.py:705`, `:706` | Absent; infra behavior. |
| HTTP 500 | Present, `tests/test_s11b2c_driver.py:707` | Absent; infra behavior. |
| HTTP 502 | Present, `tests/test_s11b2c_driver.py:708` | Absent; infra behavior. |
| HTTP 503 | No test in this classification list | No test in this K1 parameter list. Separate coverage below. |
| HTTP 504 | Present, `tests/test_s11b2c_driver.py:709` | Absent; infra behavior. |
| HTTP 529 | Present, `tests/test_s11b2c_driver.py:710` | Absent; infra behavior. |
| Connection error | Present for the client/transport/builtin connection cases, `tests/test_s11b2c_driver.py:696` through `:699` | Absent. |
| Timeout | Present for the client/transport/builtin timeout cases, `tests/test_s11b2c_driver.py:700` through `:703` | Absent. |
| PaidLockHeld | Present, `tests/test_s11b2c_driver.py:725` | Absent; no direct in-item injection test. |
| WriteOnceError | Present, `tests/test_s11b2c_driver.py:726` | Absent. |
| Unexpected exception | Present as RuntimeError, `tests/test_s11b2c_driver.py:727` | Absent. |
| Navigation turn cap | Present as failed:max_turns, `tests/test_s11b2c_driver.py:684` | Not an exception parameter. |
| Empty answer | Present, `tests/test_s11b2c_driver.py:685` | Not an exception parameter. |
| Generator max_tokens | Present, `tests/test_s11b2c_driver.py:686` | Not an exception parameter. |
| Generator model_context_window_exceeded | Present, `tests/test_s11b2c_driver.py:687` | Not an exception parameter. |
| Model refusal | Present, `tests/test_s11b2c_driver.py:688` | Not an exception parameter. |
| Verifier max_tokens | Present, `tests/test_s11b2c_driver.py:689` | Not an exception parameter. |
| Verifier model_context_window_exceeded | Present, `tests/test_s11b2c_driver.py:690` | Not an exception parameter. |

The end-to-end K1 list covers HTTP 400, 401, 403, 404, 413, ModelVersionChangedError and CapExceededError at `tests/test_s11b2c_driver.py:982` through `:988`. Content causes are also run through `tests/test_s11b2c_driver.py::test_content_failure_never_retried` at `:930`. Fixed-sentence refusal is classified as a normal refusal answer at `:680`.

HTTP 503 has no test in the requested classification/K1 pair, but it is not globally untested: `tests/test_s11b2c_driver.py::test_four_consecutive_infra_stops_run_writes_stopped` raises it at `:874`, and `tests/test_s11b2c_driver.py::test_resume_creates_part_2_skips_recorded_and_couples_hy` raises it at `:1259`. The judging prompt should extend the appropriate classification/retry parametrization; HTTP 503 remains an infra case, not an immediate-stop parameter.

### evaluate_ragas_run against pre-registration section 7

The supplied decision says these behaviors conflict with section 7; the frozen specification was not opened here. All three named code behaviors are confirmed:

- Always rebuilds inputs: `eval/s11/ragas_inputs.py:649` calls build_ragas_inputs; `:217` invokes the writer; exclusive output creation at `:178` refuses an existing input file. There is no cached-input route in this helper.
- Repeats internally: `eval/s11/ragas_inputs.py:676` loops repeats and `:677` loops included items.
- Swallows ModelVersionChangedError: the broad Exception handler at `eval/s11/ragas_inputs.py:497` returns metric error data at `:498`, rather than propagating the exception. `_run_one_metric` is used from `:536`.

`tests/test_s11b2b_ragas_inputs.py::test_nan_from_empty_statements_and_exception_invalidate_run` covers generic metric-error invalidation. No specific model-version propagation test was found. Rows -08/-09 remain not done.

## 7. Left for later

- Judging prompt: implement S11b2c-08 and -09; fix evaluate_ragas_run input reuse, repeat orchestration and model-version error propagation before claiming section 7 compliance.
- Judging prompt, E-08: add sys.version as an extra run-manifest field and keep python_version.
- Judging prompt, E-13: add one outer handler covering setup errors after `eval/s11/driver.py:725` (including `:734`) and lock release/close errors at `eval/s11/ledger.py:97` through `:102`. If the part folder exists and has no STOPPED, write STOPPED with the reason. Add one setup-error test and one lock-release-error test. Do not overwrite an existing STOPPED.
- Judging prompt: add a direct in-item PaidLockHeld test; extend the appropriate classification/retry parametrization for HTTP 503, preserving infra classification. The current requested classification/K1 pair has no 503 case, despite separate circuit-breaker/resume coverage.
- Switch fragile ordinary-word leak fixtures to invented words. No fixture changes were made for this report.
- S11b2c-2: rows 10-15, 18, 19.
- A3: rows 03, 12, 13, 14, 15, 18, 19 plus K1, K2, K7; include the K3 note that dev infra_twice is non-ok and selects HIGH. Freeze PR-71 node limits before tree build 1. Source: approved future-work list in the task.
- A3, E-12: write the stale-lock removal rule. Removing a stale backing file requires the exact path and explicit yes. The default is `data\runs\s11_paid.lock`; existence alone does not mean an OS lock is held. No removal is authorized or performed here.
- S11b3 live execution under the USD 60 cap. The driver still needs live validation; paid calls for this implementation step remain 0.
- Handoff after this report: Hariom verifies the branch, runs the named logs-directory-check test file, stages only `logs/S11b2c1_report.md` and makes the supplied single-line commit without a trailer. After the reviewer's OK, Hariom runs `.venv\Scripts\python tasks.py test`, pushes and opens the PR titled "S11b2c-1: tree-audit fix, tree-build command, run driver" with the PLAIN SUMMARY as its body. CI is checked, and merge occurs only after the reviewer's OK on the CI screenshot. These steps were not executed here.
