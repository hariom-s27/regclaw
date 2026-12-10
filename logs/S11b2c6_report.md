# S11b2c6 audit decider

## PLAIN SUMMARY

- The audit takes conditions 1–6 from Variant B on the final tree and checks the leaf size before merging.
- The leaf check needs a snapshot from exactly one merge call. Missing or ambiguous input makes the audit decision fail.
- A leaf can span at most 10 pages. The final tree still gets its own leaf check in Variants A and B.
- The report shows the decision, the snapshot counts, the snapshot file hash when available, and which leaves exceed the limit.
- Hariom's Windows run passed 42 targeted tests and 3,092 full-suite tests, with 4 skips and 0 failures in the full suite.

## SELF-AUDIT

### 1. Asked vs done

Part A surveyed the existing audit and snapshot writer. Part B implemented the approved changes in `68422e6` on `s11b2c6/audit-decider`, based on `main` at `3f4c50d`. Hariom supplied the commit stat of 3 files, 531 insertions and 32 deletions. Part C adds this report. The branch and base are from the task record.

### 2. Decisions I made myself

The plan compared keeping the existing audit with adding the requested decider and snapshot identity check. The approved choice implements the A3 decision while retaining the existing A, B and available C diagnostics. The main compatibility costs are the renamed A pass field and rejection of a custom Python leaf limit. A code revert is sufficient to undo the change. No additional decisions were made during reporting.

### 3. Deviations

No deviations. The plan revisions and report wording follow P-01 through P-10.

### 4. How I implemented it

- `eval/s11/tree_audit.py` validates the leaf limit in `_validate_leaf_limit`, interprets the snapshot in `_extract_pre_merge_structure`, projects the seven results through `_decider_conditions`, and records oversized leaves through `_oversized_leaf_report`. `audit_tree` assembles the result. `main` and `audit_summary_counts` write the audit and print its summary.
- `tests/test_s11b2b_tree_audit.py` has only the eight approved field substitutions. `tests/test_s11b2c6_audit_decider.py` adds 23 cases using invented trees, temporary files and the existing network guard. A source comparison confirmed the scoped substitutions and the unchanged audit parser, matcher, intro rule, conditions 1–6 and Contents CLI.
- Hariom received the branch check, targeted pytest and full-suite commands, exact staging paths and commit commands. The Part C handoff also gives the branch push, remote ref check, PR creation, CI check and final-HEAD Windows suite commands.

### 5. Checks with real output

Hariom's pasted output for Part B is recorded under **Test counts**. The tests and commit were run by Hariom.

### 6. Frozen items untouched

`eval/s10/` and the files listed in its code lock, `eval/s11/tree_build.py`, `eval/s11/tree_instrument.py`, `eval/s11/driver.py`, `eval/s11/ledger.py`, all S11 judging, grading, judge-val, unseal, stats, metrics and Ragas modules, `tests/_s11_leakcheck.py`, `specs/`, `eval/s11/golden_v1.json`, `eval/s11/prompts/`, existing S11 manifests, `eval/eval_pageindex.py`, `pageindex/`, `report.pdf` and installed packages. The audit's Contents parser, expected-start window, normaliser, scorer, one-to-one matcher, intro rule and variant semantics for conditions 1–6 were preserved.

### 7. Holdouts, sealed files, keys and data

No holdout, sealed file, secret file or item under `data/` was opened, listed, searched, copied or hashed.

### 8. Safety

All work stayed inside the repo. Only the approved files were edited. No local test, build, commit, push or PR command was executed during the editing turns. No scratch files, secret reads, new dependency or attribution. No guard or permission block.

### 9. Paid/external calls

0.

### 10. Not checked / assumed

No real tree or guideline was opened. The branch, base and Part B commit are recorded from the task and Hariom's output. The final report commit, remote ref, PR checks and Windows full suite at the final HEAD are pending.

### 11. Errors, retries, every command I ran

No shell command failed. The report verification was repeated with explicit UTF-8 after the first read used PowerShell's default encoding. The direct search of the S11 manifests returned no matching audit-file reference. The read-only shell commands for Parts A–C, including report verification, were:

```powershell
Get-Content -LiteralPath CLAUDE.md
Get-Content -LiteralPath logs/S11b2b_report.md
Get-Content -LiteralPath logs/S11b2c1_report.md
Get-Content -LiteralPath eval/s11/tree_audit.py
Get-Content -LiteralPath eval/s11/tree_instrument.py
Get-Content -LiteralPath eval/s11/tree_build.py
Get-Content -LiteralPath tests/test_s11b2b_tree_audit.py
Get-Content -LiteralPath tests/conftest.py
Get-Content -LiteralPath .gitignore
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' '.' .github/workflows
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' 'overall_pass|tree_audit|tree_instrument' eval/s11 tests logs tasks.py CLAUDE.md .gitignore .github/workflows
Get-Content -LiteralPath tests/test_s11b2b_tree_instrument.py
Get-Content -LiteralPath tests/_netguard.py
Get-Content -LiteralPath .github/workflows/ci.yml
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' 'overall_pass|FORECAST_MAX_PAGES_PER_NODE|max_leaf_pages|pre_merge_snapshots|tree_audit[.]py|tree_instrument[.]py' eval/s11 tests logs tasks.py CLAUDE.md .gitignore .github/workflows
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' 'tree_audit[.]py' eval/s11/manifests
Get-Content -LiteralPath eval/s10/manifests/s10c_code_lock.json
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' 'def iter_nodes|def test\(|pytest|REGCLAW_STUB|basetemp' tasks.py
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' 'merge_tree\(|add_intro_nodes\(|max_page_num_each_node|key_items' .venv/Lib/site-packages/pageindex/page_index_classic.py .venv/Lib/site-packages/pageindex/tree_optimize.py
Get-Content -LiteralPath pageindex/pi_common.py
rg -n -C 4 --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' 'toc_tree = add_intro_nodes|return add_intro_nodes|if \(not node|get_child_nodes|def add_intro_nodes|node\["key_items"\] = titles' .venv/Lib/site-packages/pageindex/page_index_classic.py .venv/Lib/site-packages/pageindex/tree_optimize.py
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' 'overall_pass' eval/s11 tests logs tasks.py CLAUDE.md .gitignore .github/workflows
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' '\b(max_leaf_pages|audit_tree_variant|audit_tree)\b' eval/s11 tests logs tasks.py CLAUDE.md .gitignore .github/workflows
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' '^def fuzzy_title_score|SequenceMatcher|def _extract_pre_merge_structure|def audit_tree|def audit_summary_counts|def main|def write_once_json|pre_merge_call_count' eval/s11/tree_audit.py eval/s11/tree_instrument.py eval/s11/ledger.py
Get-Content -LiteralPath eval/s11/tree_audit.py
Get-Content -LiteralPath tests/test_s11b2b_tree_audit.py
Get-Content -LiteralPath tests/test_s11b2c6_audit_decider.py
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' 'overall_pass|pass_variant_a|REGISTERED_LEAF_MAX_PAGES|^def |^@pytest.mark.parametrize' eval/s11/tree_audit.py tests/test_s11b2b_tree_audit.py tests/test_s11b2c6_audit_decider.py
Get-Content -LiteralPath eval/s11/tree_audit.py
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' 'overall_pass|pass_variant_a|_DECIDER_RULE|REGISTERED_LEAF_MAX_PAGES|^def (_validate_leaf_limit|_leaf_page_count|_extract_pre_merge_structure|_oversized_leaf_report|_decider_conditions|audit_tree|audit_summary_counts|_read_pre_merge_file|main|test_)|declared_count|_read_pre_merge_file|pre_merge_file_sha256' eval/s11/tree_audit.py tests/test_s11b2c6_audit_decider.py tests/test_s11b2b_tree_audit.py
Get-ChildItem -Name logs
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' 'REGISTERED_LEAF_MAX_PAGES|_DECIDER_RULE|def is_intro_node|_is_leaf|def _extract_pre_merge_structure|declared_count|snapshot_failure|counts_by_reason|def _decider_conditions|def audit_tree\(|pass_variant_a|decider_fail_reason|pre_merge_file_sha256|def _read_pre_merge_file|--pre-merge-tree|def test_|pre_merge_call_count|pre_merge_snapshot[.]json|write_once_json\(target' eval/s11/tree_audit.py eval/s11/tree_instrument.py eval/s11/tree_build.py tests/test_s11b2c6_audit_decider.py
rg -n --glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/**' 'py-version|python-version|Run stub tests|tasks[.]py test|REGCLAW_STUB|def block_network|fields|19 \|' CLAUDE.md .github/workflows/ci.yml tests/conftest.py tests/_netguard.py logs/S11b2c1_report.md
Get-Content -LiteralPath logs/S11b2c6_report.md
Get-Content -LiteralPath logs/S11b2c6_report.md -Encoding UTF8
Get-Content -LiteralPath logs/S11b2c6_report.md -Encoding UTF8
```

### 12. Risks for later + what I need from Hariom

Consumers of the old pass field need to use `pass_variant_a`. A snapshot that cannot establish a unique merge call makes the decider fail even when the final tree passes its checks. Hariom will verify the pushed ref, run the Windows full suite at the final HEAD, and wait for the reviewer's OK on CI before merging.

## Decision → file:line → test

Unless a path is given, test names and test lines in the last column refer to `tests/test_s11b2c6_audit_decider.py`. Code references are at `68422e6` unless marked as baseline.

| Decision | File and line | Test or evidence |
|---|---|---|
| A3-12a | `eval/s11/tree_audit.py:1170,1202` | `test_result_reports_variant_a_and_seven_decider_conditions`, `test_cli_reports_decider_and_raw_snapshot_digest`, and the renamed assertions at `tests/test_s11b2b_tree_audit.py:123,210,218,225,233,390,428,1059`. |
| A3-12b | `eval/s11/tree_audit.py:38–41,1071–1103,1163–1174` | `test_result_reports_variant_a_and_seven_decider_conditions`, `test_decider_uses_b_presence_when_a_fails`, `test_decider_uses_b_start_when_a_passes`. |
| A3-10 | `eval/s11/tree_audit.py:904–912,1009–1038,1148–1165` | Merge, reversed-range, missing and multiple-snapshot cases at `:179,351,230,248`. |
| A3-12c | `eval/s11/tree_audit.py:36,837–845,909,989,1175` | `test_registered_leaf_limit_boundaries`, `test_nonregistered_leaf_limit_raises`, `test_cli_reports_decider_and_raw_snapshot_digest`. |
| A3-03e | `eval/s11/tree_audit.py:1041–1068,1179–1182` | Merge, unsplit and intro records at `:179,199,214`. |
| A3-12d | `eval/s11/tree_audit.py:1187–1213,1480–1484` | `test_cli_reports_decider_and_raw_snapshot_digest`. |
| S11b2c6-01 | `CLAUDE.md:89–112`; this report | Plan approvals, Part B commit evidence and the Part C report. |
| S11b2c6-02 | `CLAUDE.md:104–114` | Supplied branch and base, and read-only command ledger. |
| S11b2c6-03 | `eval/s11/tree_audit.py:837–1213,1373–1377,1466–1484`; `tests/test_s11b2b_tree_audit.py:123`; `tests/test_s11b2c6_audit_decider.py:84` | Scoped source comparison and Hariom's commit stat. |
| S11b2c6-04 | `tests/conftest.py:11–13`; `.github/workflows/ci.yml:10–19` | Hariom's targeted and Windows full-suite output. Final-HEAD Windows suite and CI pending. |
| S11b2c6-05 | `tests/_netguard.py:28–48`; `tests/test_s11b2c6_audit_decider.py:12–15,64–81` | Network guard, invented inputs, temporary files and read-only command ledger. |
| P-01 | `eval/s11/tree_instrument.py:64–73`; `eval/s11/tree_audit.py:1009–1038,1176–1177` | Unique, empty, multiple, direct-form and mismatched-count cases at `:84,230,248,262,277`. |
| P-02 | `eval/s11/tree_audit.py:1407,1466–1484` | `test_cli_omitted_snapshot_writes_missing_result`, `test_cli_snapshot_input_error_creates_no_output`. |
| P-03 | `eval/s11/tree_audit.py:837–841,858–861,1114–1117` | `test_nonregistered_leaf_limit_raises`, `test_registered_leaf_limit_boundaries`; call-site inventory in the approved Part B plan. |
| P-04 | `eval/s11/tree_audit.py:1148–1161,1179–1182` | Unavailable pre-merge diagnostics asserted at `:230,248,262,277`. |
| P-05 | `eval/s11/tree_audit.py:38–41,1172` | `test_result_reports_variant_a_and_seven_decider_conditions` asserts the exact rule text, byte count and digest. |
| P-06 | `eval/s11/tree_audit.py:1178,1210,1466–1481` | `test_cli_reports_decider_and_raw_snapshot_digest`, `test_cli_omitted_snapshot_writes_missing_result`. |
| P-07 | `.venv/Lib/site-packages/pageindex/page_index_classic.py:1174–1176,1231–1239,1269`; `CLAUDE.md:11` | Installed-source survey, Differences and the approved intro wording. |
| P-08 | `tests/test_s11b2c6_audit_decider.py:142,158,262,277,325,339` | Revised R1 cases and Hariom's 42 targeted passes. |
| P-09 | `eval/s11/tree_audit.py:1020–1031` | The boolean case at `:276–287` reports a null call count and an ambiguous result. |
| P-10 | `eval/s11/tree_audit.py:1373–1374,1472`; `tests/test_s11b2c6_audit_decider.py:158–167` | The unreadable case patches only the audit's snapshot reader. |

## Part A facts

| Item | Source and finding |
|---|---|
| Original pass field | At baseline `3f4c50d`, `eval/s11/tree_audit.py:1065` returned Variant A's pass as `overall_pass`, and `:1085` copied it to stdout. The permitted exact search found only those production references and the eight assertions in `tests/test_s11b2b_tree_audit.py:123,210,218,225,233,390,428,1059`. Hariom supplied the tracked-file search result. |
| Condition 7 and the leaf rule | At baseline, `eval/s11/tree_audit.py:740–749,843–846,884–893,920,968–973` marked nodes with missing, null or empty `nodes` as leaves, included intro and merged leaves, and failed a reversed range. The inclusive length gives 10 pages for `20..29` and 11 for `20..30`. Range `30..29` fails. The current implementation is at `:747–755,844–845,903–912,939`. |
| Limit sources | Baseline `eval/s11/tree_audit.py:36–38,840,1014` defaulted to the forecast threshold of 10 through the Python keyword. There was no audit CLI leaf-limit flag at `:1272–1279`. The distinct build option at `eval/s11/tree_build.py:351` controls the splitting configuration recorded at `:285–301`. The audit uses no build manifest or tree metadata for condition 7. |
| Snapshot input and count | `eval/s11/tree_build.py:255–266` supplies `pre_merge_snapshot.json` in the build folder. `eval/s11/tree_instrument.py:37–42,142–157,172` deep-copies the tree, assigns pre-order IDs, appends one snapshot per merge that returns successfully, and writes the envelope once on successful context exit. The envelope carries `pre_merge_call_count` and `snapshots[].structure` at `:64–73`. Two calls in one file are exercised at `tests/test_s11b2b_tree_instrument.py:177–197`. The classic entry point calls merge at `.venv/Lib/site-packages/pageindex/page_index_classic.py:1269`. Baseline `audit --pre-merge-tree` read the JSON at `eval/s11/tree_audit.py:1277,1337–1342`. C selected the last envelope entry or accepted direct structures at `:990–1003,1043–1059`. |
| Intro recognition | Baseline `eval/s11/tree_audit.py:162–165,747–748,769` normalised and case-folded the title, trimmed trailing whitespace, then checked for ` (intro)`. Intro nodes were excluded from Contents matching and still evaluated as leaves when childless. |
| Node-level key items | Baseline `eval/s11/tree_audit.py:714–720,778–782` reads `key_items` as a list of strings on the node. The installed merge assigns the titles to the keeper at `.venv/Lib/site-packages/pageindex/tree_optimize.py:618–628`. `tests/test_s11b2b_tree_instrument.py:253–262` exercises the final keys and the original children in the saved snapshot. |
| Pin check | The permitted searches found no S11 manifest or test pin of `tree_audit.py` by SHA or line. The audit file was absent from the `files` map in `eval/s10/manifests/s10c_code_lock.json:5`. |
| Audit CLI output | Baseline `eval/s11/tree_audit.py:1070–1087,1342–1345` wrote the full result once and printed a summary of the rules version, ignored keys, pass field, variant criteria, counts and report IDs. Current `:1187–1213,1480–1484` carries the added fields in that summary. |

## Differences

| Decision | Prompt or ruling | Baseline evidence and approved change |
|---|---|---|
| A3-12a, P-07 | Rename the A pass field and record the repository rule. | `CLAUDE.md:11` generally prohibits renaming JSON fields. The task explicitly approved changing `overall_pass` to `pass_variant_a`. Baseline producers were `eval/s11/tree_audit.py:1065,1085`. |
| A3-12b, A3-10 | Use final B conditions 1–6 and pre-merge condition 7 for the decider. | Baseline `eval/s11/tree_audit.py:1043–1066` exposed the A pass and reported C when supplied. The new decider requires an identified pre-merge snapshot. A and B retain the registered final-tree condition 7. |
| P-01, empty envelope | Report `pre_merge_missing` for an envelope with zero entries. | Baseline `eval/s11/tree_audit.py:990–999` raised `ValueError` on an empty list. Current `:1024–1025` returns the missing status and the audit can write its result. |
| P-01, P-04, P-09 | Require one captured snapshot and a declared integer call count of 1. Use `null` for unavailable pre-merge oversized-leaf details. | Baseline `eval/s11/tree_audit.py:990–1003,1043–1059` accepted direct forms and the last envelope entry for C without checking counts. The new gate treats direct forms, multiple snapshots and a mismatched declaration as ambiguous. For a nonempty envelope, a boolean, string or float declaration is ambiguous and its reported call count is `null`. |
| P-02, P-06 | An omitted snapshot option writes a missing-snapshot result. A bad supplied file exits nonzero. Record the raw-byte hash when a snapshot file is read successfully. | Baseline `eval/s11/tree_audit.py:1337–1344` parsed JSON text before writing the audit. Current `:1466–1484` handles read and parse errors before writing, and records the digest of the bytes it actually read. |
| A3-12c, P-03 | Keep the keyword and require `None` or integer `10`. | Baseline `eval/s11/tree_audit.py:840,890,970,1014` accepted a Python override. The call-site survey found no existing caller supplying another value. The build split setting at `eval/s11/tree_build.py:351` remains separate. |
| P-07, intro sequence | Report both intro passes with the approved wording below. | `.venv/Lib/site-packages/pageindex/page_index_classic.py:1231–1239` runs an intro pass before recursive splitting and another before the merge at `:1269`. |

## Test counts

Windows results are from Hariom's pasted output for the Part B work committed as `68422e6`. The full-suite baseline was supplied for `1ae6795` with the same code as `main` at `3f4c50d`.

| Suite | Before | New cases | Passed | Failed | Skipped |
|---|---:|---:|---:|---:|---:|
| Targeted audit files | 19 collected, `logs/S11b2c1_report.md:337` | 23 | 42 | 0 | 0 |
| Windows full suite | 3,069 passed, 4 skipped, 0 failed | 23 | 3,092 | 0 | 4 |

Hariom reported one pre-existing Pydantic `ReadOnly` warning in the full suite. The new-case count comes from the approved trace table and the parameterizations in `tests/test_s11b2c6_audit_decider.py`. Final-HEAD Windows and CI results are pending.

## Where it fails / what broke

- Condition 7 judged before the merge is weaker than the registered final-tree rule. The merge test passes the decider with a 12-page final leaf after two 6-page pre-merge leaves passed. Both final-tree variants fail condition 7 in that case. `tests/test_s11b2c6_audit_decider.py:179–196`.
- Merged leaves can hide where their children sit. `key_items` hold child titles. The final keeper has its own span, and the removed children's spans are absent from those strings. `.venv/Lib/site-packages/pageindex/tree_optimize.py:618–628`.
- Intro leaves created by the second intro pass (after splitting, before merge) get no further split pass; intro leaves from the first pass can be split. `.venv/Lib/site-packages/pageindex/page_index_classic.py:1174–1176,1231–1239,1269`.
- The decider depends on the pre-merge snapshot written by `tree_instrument.py`. When the snapshot is missing or ambiguous, the result records that status and leaves `oversized_leaves.pre_merge` null. `eval/s11/tree_instrument.py:142–157,172`; `eval/s11/tree_audit.py:1145–1182`.
- For a multi-entry envelope, the approved wording is “On ambiguous snapshot input, Variant C is still computed from the last snapshot only; it is a diagnostic, not the decider's pre-merge check.” For direct ambiguous inputs, C uses the supplied structure. `eval/s11/tree_audit.py:1026–1037,1148–1163`.

## Left for later

- Cite implementation commit `68422e6` in the A3 text.
- Run tree build 1 separately using the approved 10-page and 1-token settings through the existing build options in `eval/s11/tree_build.py:351–352`.
- Verify the pushed branch head, run the Windows full suite at the final HEAD, and merge only after the reviewer's OK on CI.
