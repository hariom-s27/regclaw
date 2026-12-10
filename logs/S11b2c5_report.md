# S11b2c-5 unseal and statistics

## PLAIN SUMMARY

- Unseal checks the frozen grades, labels, and regrades and saves file fingerprints.
- Stats reports correctness, page hits, agreement, and which judge repeats counted.
- The targeted tests passed. The full Windows suite hit a socket failure, and the isolated rerun passed.
- No real S11 data exists yet. Every numerical example in the tests is synthetic. There were 0 paid calls and 0 Azure calls.
- The real unseal and stats run in the live S11b3 step.

## SELF-AUDIT

### 1. Asked vs done

Part A surveyed the contracts and planned the work. Part B added unseal in `dc55e7d`. Part C added core stats in `2e2ce7f`. Part D added primary Ragas statistics in `7fdbd01`. Part E records the decisions and Windows evidence. The base was `c0bb826` on `main`. These references come from Hariom’s supplied commit evidence.

### 2. Decisions I made myself

- Use stable artifact names in the unseal record so input path overrides preserve the same pin identifiers. Real stats verifies every pin and parses the same byte snapshots, so a later file change does not enter the report. `eval/s11/unseal.py:28`, `eval/s11/stats.py:98`, `eval/s11/stats.py:140`, `tests/test_s11b2c5_stats.py:418`.
- Use the same statistics and report functions for verified real inputs and marked fixture inputs. The marker declares fixture mode and the path guard keeps reads within the fixture tree. `eval/s11/stats.py:78`, `eval/s11/stats.py:186`, `eval/s11/stats.py:996`.
- Name the optional public copies `unseal_sha256.json` and `stats_sha256.json`. They hold fingerprints and administrative counts. Each public copy is a separate write, so the private outputs can exist before the copy succeeds. `eval/s11/unseal.py:23`, `eval/s11/unseal.py:238`, `eval/s11/stats.py:32`, `eval/s11/stats.py:996`.

Part E weighed keeping the current branch as-is and adding a consolidated report. The report puts the decision, fixture and Windows evidence in one place. Its documentation-only commit is easy to revert.

### 3. Deviations

Part A ran repository-status and current-branch checks before the narrower command list was read. The request was read from its attachment file outside the repository. H-01 corrected the prompt’s wording of a hit. H-10 corrected the synthetic rollup fixture after review established that one judging attempt covers all systems. The approved corrections are in the decision table.

### 4. How I implemented it

Part B added `eval/s11/unseal.py` and `tests/test_s11b2c5_unseal.py`. Parts C and D added and extended `eval/s11/stats.py` and `tests/test_s11b2c5_stats.py`. The entry points are at `eval/s11/unseal.py:286` and `eval/s11/stats.py:1046`. The core summary, Ragas summary, and report writer are at `eval/s11/stats.py:581`, `eval/s11/stats.py:802`, and `eval/s11/stats.py:996`. Part E adds this report.

### 5. Checks with real output

The **Test counts** section records Hariom’s Windows outputs. Part A’s case-insensitive literal search returned zero matches for each reserved fixture word in the permitted roots before the new tests were written. The scope and exclusions are in **Part A facts**.

### 6. Frozen items untouched

No edits to `eval/s10/`, files in the S10 code lock, the S11 driver, ledger, judging modules, metrics, input builder, grading, or judge validation. `tests/_s11_leakcheck.py`, the locked PR-65 test, `specs/`, the golden and prompt files, existing manifests, `eval/eval_pageindex.py`, `pageindex/`, `report.pdf`, and installed packages were untouched.

### 7. Holdouts and sealed files

No real holdouts, golden or prompt contents, grading keys, grades, labels, verdicts, scores, or saved runs were opened during authoring. The artifact schemas came from source and synthetic fixtures.

### 8. Safety

No `.env` or local run-data access. No evaluation runs, test runs, commits or pushes by the report author. No scratch files or writes outside the repository. The Part A attachment read is recorded above.

### 9. Paid and external calls

0 paid calls and 0 Azure calls. Total cost USD 0.

### 10. Not checked or assumed

The supplied results check synthetic behavior. Real S11b3 inputs, the Windows suite at the final report commit, and CI were pending at report authoring.

### 11. Errors, retries, and checks

The two initial repository checks completed with a warning that an optional user-level ignore file could not be read. They were not retried. Later inspections used the named source, test, configuration and report paths and the permitted directory listings. The Windows full suite at Part D hit PR-65, and Hariom reran the failed case on its own. The full-suite and isolated results are recorded separately. No runs started during authoring.

### 12. Risks and what I need from Hariom

Write-once files can require human recovery after an interrupted write. The Windows full suite at the final head, CI, and the reviewer’s approval on CI are the remaining checks before merge.

## Decision → file:line → test

| Decision | File and line | Test or evidence |
|---|---|---|
| D46-13 · Exact correctness, sign tests, and refusals | `eval/s11/stats.py:446`, `eval/s11/stats.py:454`, `eval/s11/stats.py:516` | Known sign test, all ties, and the full fixture at `tests/test_s11b2c5_stats.py:442`, `tests/test_s11b2c5_stats.py:453`, `tests/test_s11b2c5_stats.py:600`. |
| D46-14 · Majority R/C hits and Wilson intervals | `eval/s11/stats.py:467`, `eval/s11/stats.py:477`, `eval/s11/stats.py:548` | Wilson, scorer equivalence, and the full fixture at `tests/test_s11b2c5_stats.py:438`, `tests/test_s11b2c5_stats.py:489`, `tests/test_s11b2c5_stats.py:600`. |
| D46-14 · Ragas question values, pairing, and SD | `eval/s11/stats.py:735`, `eval/s11/stats.py:775`, `eval/s11/stats.py:837` | Pairing, sample SD, and unavailable judge SD at `tests/test_s11b2c5_stats.py:822`, `tests/test_s11b2c5_stats.py:846`, `tests/test_s11b2c5_stats.py:877`. |
| D46-15 · Kappa, raw and observed agreement, rates and indices | `eval/s10/agreement.py:76`, `eval/s10/agreement.py:92`, `eval/s11/stats.py:408`, `eval/s11/stats.py:501`, `eval/s11/stats.py:581` | Known agreement table, undefined rates and full stratum results at `tests/test_s11b2c5_stats.py:460`, `tests/test_s11b2c5_stats.py:470`, `tests/test_s11b2c5_stats.py:600`. |
| D46-19 · Regrade agreement and first-grade correctness | `eval/s11/stats.py:350`, `eval/s11/stats.py:516`, `eval/s11/stats.py:569` | Regrade mapping and first-grade means in `tests/test_s11b2c5_stats.py:600`. |
| N-12 · Separability on unrounded values | `eval/s11/stats.py:775` | Below, above, and exactly at threshold, zero difference, missing SD, and defined-only averaging at `tests/test_s11b2c5_stats.py:889`, `tests/test_s11b2c5_stats.py:913`. |
| N-13 · Three freezes, raw digests, the 24-hour boundary, and write-once unseal | `eval/s11/unseal.py:74`, `eval/s11/unseal.py:238` | Missing freeze, changed CSV or export, early regrade, existing record, and blind success at `tests/test_s11b2c5_unseal.py:235`, `tests/test_s11b2c5_unseal.py:240`, `tests/test_s11b2c5_unseal.py:248`, `tests/test_s11b2c5_unseal.py:255`, `tests/test_s11b2c5_unseal.py:260`, `tests/test_s11b2c5_unseal.py:342`. |
| N-14 · Verified real or marked fixture input, exact fractions, exclusive output | `eval/s11/stats.py:78`, `eval/s11/stats.py:140`, `eval/s11/stats.py:817`, `eval/s11/stats.py:996` | Unseal requirement, existing outputs, verified snapshots, and fixture reports at `tests/test_s11b2c5_stats.py:334`, `tests/test_s11b2c5_stats.py:408`, `tests/test_s11b2c5_stats.py:418`, `tests/test_s11b2c5_stats.py:600`. |
| N-16 · Synthetic fixtures and offline guards | `tests/conftest.py:12`, `tests/_netguard.py:28`, `tests/_s11_leakcheck.py:76` | Blind-output and full-fixture checks at `tests/test_s11b2c5_unseal.py:342`, `tests/test_s11b2c5_stats.py:600`. |
| N-20 · Stats scope and S11c deferrals | This report, **Left for later** | Approved scope decision. |
| N-21 · Optional SHA-only public copies | `eval/s11/unseal.py:238`, `eval/s11/stats.py:996` | Copy fingerprints, field allowlists and existing-copy refusal at `tests/test_s11b2c5_unseal.py:342`, `tests/test_s11b2c5_unseal.py:417`, `tests/test_s11b2c5_stats.py:408`, `tests/test_s11b2c5_stats.py:600`. |
| N-22 · HY5 single-run retrieval hits | `eval/s11/driver.py:219`, `eval/s11/stats.py:548` | Retrieval-only result and label at `tests/test_s11b2c5_stats.py:489`, `tests/test_s11b2c5_stats.py:600`. |
| G-01 · Standalone entry points | `eval/s11/unseal.py:286`, `eval/s11/stats.py:1046` | Entry-point coverage at `tests/test_s11b2c5_unseal.py:342`, `tests/test_s11b2c5_stats.py:600`. |
| M-01 · Plan gates and separate commits | This report, **Asked vs done** and **Test counts** | Approved plans and Hariom’s supplied commits. |
| M-02 · Read-only authoring and human-run validation | This report, **Deviations**, **Safety**, and **Test counts** | Part A command deviation and Hariom’s supplied results. |
| M-03 · Scoped files and shared-module permissions | This report, **How I implemented it** and **Frozen items untouched** | H-03 private imports and supplied change lists. |
| M-04 · Recomputed hits and source fingerprints | `eval/s11/stats.py:477`, `eval/s11/stats.py:1024` | Hit equivalence, rules version, metrics SHA, and golden SHA at `tests/test_s11b2c5_stats.py:489`, `tests/test_s11b2c5_stats.py:600`. |
| M-05 · Final attempt, finite repeats, and strict-rule drops | `eval/s11/ragas_inputs.py:1018`, `eval/s11/ragas_inputs.py:1038`, `eval/s11/stats.py:112`, `eval/s11/stats.py:646`, `eval/s11/stats.py:690`, `eval/s11/stats.py:735` | Valid, invalid, retry, nonfinite, zero-included and strict-drop cases at `tests/test_s11b2c5_stats.py:706`, `tests/test_s11b2c5_stats.py:716`, `tests/test_s11b2c5_stats.py:725`, `tests/test_s11b2c5_stats.py:743`, `tests/test_s11b2c5_stats.py:754`, `tests/test_s11b2c5_stats.py:772`, `tests/test_s11b2c5_stats.py:790`, `tests/test_s11b2c5_stats.py:797`. |
| M-06 · Freeze and export contracts and path defaults | `eval/s11/unseal.py:29`, `eval/s11/unseal.py:74`, `eval/s11/grading.py:338`, `eval/s11/grading.py:367`, `eval/s11/grading.py:395`, `eval/s11/judge_val.py:300` | Missing freeze, changed export, and successful unseal at `tests/test_s11b2c5_unseal.py:235`, `tests/test_s11b2c5_unseal.py:248`, `tests/test_s11b2c5_unseal.py:342`. |
| M-07 · Golden, run, and judging pin inventory | `eval/s11/unseal.py:121`, `eval/s11/unseal.py:146`, `eval/s11/unseal.py:199`, `eval/s11/stats.py:140` | Incomplete inventory, helper parity, pin mismatch, unpinned input and verified snapshots at `tests/test_s11b2c5_unseal.py:266`, `tests/test_s11b2c5_unseal.py:271`, `tests/test_s11b2c5_unseal.py:320`, `tests/test_s11b2c5_unseal.py:325`, `tests/test_s11b2c5_unseal.py:438`, `tests/test_s11b2c5_stats.py:348`, `tests/test_s11b2c5_stats.py:362`, `tests/test_s11b2c5_stats.py:418`. |
| M-08 · Fixture marker and guarded input paths | `eval/s11/stats.py:78`, `eval/s11/stats.py:1046` | Unsafe path, override refusal and marked synthetic run at `tests/test_s11b2c5_stats.py:381`, `tests/test_s11b2c5_stats.py:398`, `tests/test_s11b2c5_stats.py:600`. |
| M-09 · Exact integer verdict and stratum shortfalls | `eval/s11/judge_val.py:141`, `eval/s11/judge_val.py:190`, `eval/s11/judge_val.py:230`, `eval/s11/stats.py:408` | Strict verdict type and stratum tables at `tests/test_s11b2c5_stats.py:483`, `tests/test_s11b2c5_stats.py:600`. |
| M-10 · Markdown definitions and administrative-only output | `eval/s11/stats.py:837`, `eval/s11/stats.py:893`, `eval/s11/stats.py:996` | Report sections, fixture banner, and output field allowlists at `tests/test_s11b2c5_stats.py:600`. |
| M-11 · Reviewer-computed expectations | This report, **Test counts** and the approved trace tables | Approved fraction, Wilson, agreement, and Ragas fixture values. |
| M-12 · Targeted and Windows full-suite checks, then CI | `tasks.py:50`, `.github/workflows/ci.yml:18`, this report, **Test counts** | Hariom’s checkpoint results. Final-head Windows and CI pending. |
| M-13 · A3 handoff | This report, **Left for later** | M-04, M-05, M-07, M-08, H-04 and H-09 are listed. |
| H-01 · Hit uses any overlap with the gold union | `eval/s11/metrics.py:319`, `eval/s11/stats.py:41`, `eval/s11/stats.py:477` | Preregistration §6 and the overlap and report checks at `tests/test_s11b2c5_stats.py:489`, `tests/test_s11b2c5_stats.py:600`. |
| H-02 · Public hit primitives and scorer equivalence | `eval/s11/metrics.py:170`, `eval/s11/metrics.py:309`, `eval/s11/metrics.py:484`, `eval/s11/metrics.py:532`, `eval/s11/stats.py:477` | Synthetic equivalence against both frozen scorers at `tests/test_s11b2c5_stats.py:489`. |
| H-03 · Approved `_git_head_info` and `_freeze_time` imports, hash-only inventories, and `code_version_missing` | `eval/s11/driver.py:183`, `eval/s11/grading.py:367`, `eval/s11/unseal.py:146`, `eval/s11/unseal.py:199`, `eval/s11/unseal.py:256` | Missing commit, source file set and SHA equivalence, and final-attempt parity at `tests/test_s11b2c5_unseal.py:430`, `tests/test_s11b2c5_unseal.py:438`. |
| H-04 · Completed `attempt_1` is final, `stray_attempt_count` is recorded, and final `STOPPED` refuses | `eval/s11/unseal.py:182`, `eval/s11/unseal.py:199`, `eval/s11/unseal.py:261` | Stray retry and final `STOPPED` at `tests/test_s11b2c5_unseal.py:283`, `tests/test_s11b2c5_unseal.py:424`. |
| H-05 · Real stats refuses unpinned inputs | `eval/s11/stats.py:98`, `eval/s11/stats.py:140` | Changed, omitted and replaced inputs at `tests/test_s11b2c5_stats.py:348`, `tests/test_s11b2c5_stats.py:362`, `tests/test_s11b2c5_stats.py:418`. |
| H-06 · Additional unseal cases | `tests/test_s11b2c5_unseal.py:424`, `tests/test_s11b2c5_unseal.py:430`, `tests/test_s11b2c5_unseal.py:438` | Stopped attempt, missing commit, and helper equivalence included in the Part B 30-case result. |
| H-07 · Per-quantity undefined kappa | `eval/s11/stats.py:501`, `eval/s11/stats.py:893` | All-supported and empty tables preserve raw counts at `tests/test_s11b2c5_stats.py:470`. |
| H-08 · Regrade agreement and changes by type | `eval/s11/stats.py:569`, `eval/s11/stats.py:893` | Agreement `x/16`, changed `16 − x`, and type-specific counts and denominators at `tests/test_s11b2c5_stats.py:600`. |
| H-09 · Missing score and conflicting identity handling | `eval/s11/stats.py:646`, `eval/s11/stats.py:690` | Missing row or value invalidates the system and metric for the repeat. Duplicate and conflicting rows refuse. `tests/test_s11b2c5_stats.py:754`, `tests/test_s11b2c5_stats.py:772`. |
| H-10 · Attempt validity applies across systems | `eval/s11/ragas_inputs.py:1018`, `eval/s11/ragas_inputs.py:1038`, `tests/test_s11b2c5_stats.py:660` | Rollup fixture uses HY-only metric invalidity. A separate exhausted retry excludes the repeat for all systems. `tests/test_s11b2c5_stats.py:716`, `tests/test_s11b2c5_stats.py:725`. |
| R1 · Trace expectations | Approved trace tables for B, C and D | Inputs and expected outcomes were approved before implementation. H-10 approved the corrected retry fixture and additional case. |
| R2 · Unchanged leak test helper | `tests/_s11_leakcheck.py:76` | Initial zero-match search and synthetic output checks at `tests/test_s11b2c5_unseal.py:342`, `tests/test_s11b2c5_stats.py:600`. |
| R3 · Classify failures before edits | This report, **Differences** and **Where it fails / what broke** | H-10 was a fixture conflict identified before running tests. Hariom classified PR-65 as a known Windows socket flake and reran the locked test in isolation. |
| R-BF · Shared and private code boundaries | `eval/s11/driver.py:183`, `eval/s11/grading.py:367`, this report, **Frozen items untouched** | H-03 approval and the existing-helper equivalence at `tests/test_s11b2c5_unseal.py:438`. |
| R-BG · Library exception fakes | `tests/test_s11b2c5_unseal.py:235`, `tests/test_s11b2c5_stats.py:754` | None needed. New failure cases use synthetic artifact states. |

## Part A facts

### Grading and judge-validation artifacts

| Artifact | Repository-relative path and contract | Source |
|---|---|---|
| First grading data | `data/s11/grading/export/grades.csv`. Header `blind_id,grade,invented_specific,session`. Answerable grades are `0`, `0.5`, or `1`. A failed or refused answer requires `0`. Unanswerable records use `yes` or `no` for `invented_specific` and leave grade blank. `data/s11/grading/export/rows.json` holds public grading flags and sessions. | `eval/s11/grading.py:29`, `eval/s11/grading.py:154`, `eval/s11/grading.py:211`, `eval/s11/grading.py:257` |
| First grading provenance | `data/s11/grading/export/export_manifest.json` uses `s11-grading-export-v1`. It records practice status, file fingerprints, source parts, the missing-manifest count, golden SHA, runtime version and draw seed. `data/s11/grading/key/key.json` maps G IDs to system, run and question. | `eval/s11/grading.py:211`, `eval/s11/grading.py:221`, `eval/s11/grading.py:239` |
| Regrade data and provenance | `data/s11/grading/regrade/grades.csv` uses the first-grade fields without `session`. `data/s11/grading/regrade/rows.json` holds the regrade flags. `data/s11/grading/key_regrade/key.json` maps R IDs to G IDs. `data/s11/grading/regrade/export_manifest.json` uses `s11-regrade-export-v1` and records file fingerprints, the first export SHA, the drawn-ID SHA, runtime version and draw seed. | `eval/s11/grading.py:269`, `eval/s11/grading.py:334`, `eval/s11/grading.py:456`, `eval/s11/grading.py:468` |
| Grade freezes | `data/s11/grading/freeze/grades_freeze.json` and `data/s11/grading/freeze/regrade_freeze.json` use `s11-grading-freeze-v1`. They record `regrade`, `frozen_at_utc`, `file_sha256`, and `export_manifest_sha256`. The first-grade freeze also records session dates. `frozen_at_utc` uses a UTC `Z` suffix. | `eval/s11/grading.py:338`, `eval/s11/grading.py:367`, `eval/s11/grading.py:395` |
| Judge-validation data | `data/s11/judge_val/export/labels.csv` uses `val_id,label` with `supported` and `not_supported`. `data/s11/judge_val/key/key.json` maps V IDs to system, run, question, statement index, context SHA and exact integer `verdict`. `1` means supported and `0` means not supported. | `eval/s11/judge_val.py:38`, `eval/s11/judge_val.py:141`, `eval/s11/judge_val.py:221`, `eval/s11/judge_val.py:255` |
| Judge-validation provenance | `data/s11/judge_val/export/export_manifest.json` uses `s11-judge-val-export-v1`. It records source runs, file fingerprints, ordered strata and counts, invalid repeats, draw count and SHA, runtime version and draw seed. `data/s11/judge_val/freeze/labels_freeze.json` uses `s11-judge-val-labels-freeze-v1` and records `frozen_at_utc`, `file_sha256` and `export_manifest_sha256`. | `eval/s11/judge_val.py:36`, `eval/s11/judge_val.py:190`, `eval/s11/judge_val.py:240`, `eval/s11/judge_val.py:300` |

### Runs, judging, and reusable helpers

- **Golden and saved answers.** The golden loader validates test and dev splits, answerability, claims, and gold page sets. Its freeze check uses LF-normalized bytes. The run reader requires contiguous parts and a completed final manifest without `STOPPED`. Saved `answer` is post-repair. R reads `pages_given`, while HY5 uses `selected_pages`. C reads citations in the saved answer. These hit calculations need page IDs and do not inspect the PDF page text used by C5. `eval/s11/golden.py:195`, `eval/s11/golden.py:374`, `eval/s11/golden.py:626`, `eval/s11/judging.py:58`, `eval/s11/judging.py:92`, `eval/s11/answer.py:37`, `eval/s11/answer.py:279`, `eval/s11/hybrid.py:422`, `eval/s11/metrics.py:170`, `eval/s11/metrics.py:309`, `eval/s11/metrics.py:473`.
- **Judging layout.** Each main run has `inputs.jsonl` and `inputs_manifest.json`. Primary repeats have numbered attempts. A retry requires an infrastructure failure in the first attempt and the same inputs. A second infrastructure failure marks the repeat invalid. Item scores are in `results.json`, recorded judge outputs are in `recorder.jsonl`, and the last-written `manifest.json` records status and metric validity. `eval/s11/judging.py:126`, `eval/s11/judging.py:161`, `eval/s11/judging.py:183`, `eval/s11/ragas_inputs.py:659`, `eval/s11/ragas_inputs.py:1018`, `eval/s11/ragas_inputs.py:1038`, `eval/s11/ragas_inputs.py:1048`.
- **Pin inventory.** Pin all three freezes and completed CSVs, linked export manifests, the golden and its manifest, each final run manifest, and each scheduled answer or HY5 record across parts. Pin primary judging inputs, the first-attempt manifest on a retry, and each selected final manifest, result and recorder file. Key and row-data fingerprints come from the verified exports. Stats checks the bytes before interpretation. `eval/s11/unseal.py:74`, `eval/s11/unseal.py:121`, `eval/s11/unseal.py:146`, `eval/s11/unseal.py:199`, `eval/s11/stats.py:140`.
- **Helpers.** `now_utc_iso` supplies UTC time, `write_once_json` opens exclusively and flushes to disk, and `file_entry` checks LF-normalized fingerprints. `_git_head_info` reads the head and a loose reference. `po` and `cohen_kappa` have exact arithmetic modes. `eval/s11/ledger.py:55`, `eval/s11/ledger.py:105`, `eval/s11/freeze.py:68`, `eval/s11/freeze.py:159`, `eval/s11/driver.py:183`, `eval/s10/agreement.py:76`, `eval/s10/agreement.py:92`.
- **Fixtures and local setup.** `saved_sources`, `make_judging` and `saved_run` cover parts of the layout and use loader substitutions or optional dependencies. The new cases build complete synthetic inputs for the contracts they exercise. The local environment reports runtime 3.11.17 and CI uses 3.11. `.gitignore:35` covers local S11 data, and the checked rules leave the tracked SHA-copy directory eligible. `tests/test_s11b2c2_grading.py:49`, `tests/test_s11b2c2_judge_val.py:108`, `tests/test_s11b2c3_judging.py:99`, `.venv/pyvenv.cfg:3`, `.github/workflows/ci.yml:15`.
- **Initial reserved-word check.** Part A found zero matches for each of `Brestolvin`, `Cralmudex`, `Drovimquel`, `Eskravunt`, `Fomtrelvix`, `Glandovresk`, `Hiskumbrel`, `Jaltrovenix`, `Kremosvald`, `Lumbratix`, `Nostrevlik`, and `Prandulvex`. The case-insensitive literal check used `eval/s10/`, `eval/s11/`, `tests/`, `logs/`, and `tasks.py`, with golden and prompt contents excluded. Source is the Part A audit before the new tests used these words.

## Differences

| Item | Evidence and disposition |
|---|---|
| H-01 hit wording | The prompt said “fully covered.” Preregistration §6 and `eval/s11/metrics.py:319` use any overlap with the gold union. H-01 corrected the prompt. |
| D46-15 helper anchors | The prompt swapped the references. Observed agreement `po` is at `eval/s10/agreement.py:76` and `cohen_kappa` is at `eval/s10/agreement.py:92`. |
| M-02 authoring commands | Part A’s initial repository-status and current-branch checks were outside the command list. The request was read from its attachment file outside the repository. Source is the Part A audit. |
| H-10 retry fixture | The planned rollup initially represented exhausted retry failure as HY-only. The attempt status applies across systems. The approved fixture uses HY-only metric invalidity in the rollup case and a separate exhausted-retry test for global invalidity. `eval/s11/ragas_inputs.py:1018`, `tests/test_s11b2c5_stats.py:660`, `tests/test_s11b2c5_stats.py:725`. |

## Test counts

Hariom’s pasted Windows outputs supply the checkpoint results and commit references. The preceding report also records the 2,994-pass baseline at `logs/S11b2c2_report.md:41`. Cases run in the full suite are the sum of passed and failed, with skips shown separately.

| Checkpoint | Change size supplied | New cases | Targeted passed | Full cases run | Full passed | Full failed | Full skipped |
|---|---:|---:|---:|---:|---:|---:|---:|
| Base `c0bb826` | — | — | — | 2,994 | 2,994 | 0 | 4 |
| B `dc55e7d` | +784 | 30 | 30 | 3,024 | 3,024 | 0 | 4 |
| C `2e2ce7f` | — | 27 | 27 | 3,051 | 3,051 | 0 | 4 |
| D `7fdbd01` | +731/−32 | 18 | 75 | 3,069 | 3,068 | 1 | 4 |

The Part D full-suite failure was `tests/test_s10b2h_retest_a3.py::test_http_security_and_page` with `WinError 10053`, the locked Windows socket case tracked as PR-65. Hariom’s isolated rerun reported 1 passed. The full-suite row still records the failure. The test is at `tests/test_s10b2h_retest_a3.py:343`.

Part E adds documentation and no test cases. The Windows full suite at the final head and CI results are pending.

## Where it fails / what broke

- **Live evidence.** No real S11 data exists yet. Every numerical example in the tests is synthetic. There were 0 paid calls and 0 Azure calls, based on the authoring audit. The real unseal and stats run in the live S11b3 step.
- **Repeats per run.** Included runs can average different numbers of valid repeats. Stats weights each included run equally for a question and reports valid-repeat counts and strict-rule drops. `eval/s11/stats.py:735`.
- **Hit provenance.** Hits are recomputed at stats time, so results depend on the metrics source in use. The report records its raw SHA and rules version. `eval/s11/stats.py:477`, `eval/s11/stats.py:1024`.
- **One release.** A single unseal record releases all gated inputs together. `eval/s11/unseal.py:238`.
- **Kappa and skew.** Mostly supported labels can yield high raw agreement with low kappa. If both raters use only the same class, kappa is undefined. The report keeps the raw counts and separate rates. `eval/s10/agreement.py:81`, `eval/s11/stats.py:501`.
- **HY5.** HY5 contributes one retrieval run, so its hit rate has no across-run confirmation. `eval/s11/driver.py:219`, `eval/s11/stats.py:548`.
- **WD faithfulness.** The judge receives the whole document as context. The report labels those results “not like-for-like (whole document as context).” `eval/s11/ragas_inputs.py:57`, `eval/s11/stats.py:735`.
- **Regrade recognition.** Recognizing a previously graded answer can inflate agreement despite the 24-hour separation. `eval/s11/grading.py:430`, `eval/s11/stats.py:569`.
- **Fixture declaration.** A hand-made marker declares fixture mode. Path checks restrict input locations and the report discloses fixture mode. The marker alone offers no proof of the input’s origin. `eval/s11/stats.py:78`, `eval/s11/stats.py:996`.
- **Interrupted writes.** A hard kill can leave a partial file at an exclusive-write destination. A later invocation refuses an existing output. `eval/s11/ledger.py:105`, `eval/s11/stats.py:989`, `eval/s11/stats.py:996`.
- **Packed refs.** `_git_head_info` can return no commit when the head points to a packed ref. Unseal records `unknown` and sets `code_version_missing`. `eval/s11/driver.py:183`, `eval/s11/unseal.py:256`.
- **Optional copy failure.** The private unseal record and public copy are separate writes. Failure writing the copy can leave a valid private record. `eval/s11/unseal.py:273`, `eval/s11/unseal.py:276`.
- **PR-65.** The Part D Windows suite hit `WinError 10053` in the locked socket test. Hariom’s isolated rerun passed. The locked test remained unchanged. `tests/test_s10b2h_retest_a3.py:343`.

## Left for later

- **S11b3** runs real unseal and stats after the live artifacts and freezes exist.
- **S11c** owns C1–C5 summaries, cost, latency, and the `gpt-5-mini` sensitivity comparison under N-20.
- **A3** records M-04 hit recomputation and provenance, M-05 repeat validity and strict-rule drops, M-07 score and input pinning, M-08 fixture protection, H-04 stray attempts and stopped final attempts, and H-09 missing versus conflicting score rows.
- **Review** requires the Windows full suite at the final head, CI, and reviewer approval on CI before merge.
