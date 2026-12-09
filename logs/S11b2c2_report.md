# S11b2c-2 report: blinded grading and judge validation

## PLAIN SUMMARY

- This step prepares saved answers for blind grading.
- Practice uses dev answers. Main grading uses three sessions.
- Regrade uses new IDs after a 24-hour wait.
- Judge validation draws statements for blind labeling.
- Stats, kappa, and unseal move to the next prompt.

## SELF-AUDIT

### 1. Asked vs done

Part A surveyed the saved-run, judging, and metrics contracts. Part B added grading and regrade. Part C added judge validation and label freezes. Part E records that work. The base was `60fde9f` on `main`. The Part B commit was `ea2b37d` and the Part C commit was `e8bc026`, from the supplied commit references. The plans and rulings were approved by the reviewer on 9 Dec 2026.

### 2. Decisions I made myself

The regrade export rebuilds the original public views from their sources, then compares their bytes and SHAs with the saved export before writing the new views. This keeps the regrade tied to the first grading material without opening the main grading key. The regrade key holds the new ID and original blind ID. See `eval/s11/grading.py:430` and `tests/test_s11b2c2_grading.py:453`.

The judge-validation context SHA uses the ordered context strings encoded as compact UTF-8 JSON. The draw SHA uses the ordered source identities, so the fingerprint can change when the selected statements change at the same sample size. See `eval/s11/judge_val.py:63` and `eval/s11/judge_val.py:221`.

### 3. Deviations

Two repository-status checks ran alongside the initial attachment read, before its narrower command list had been applied. Both checks fell outside that list. The reviewer acknowledged the deviation on 9 Dec 2026. G-04 is an approved scope change.

### 4. How I implemented it

Part B reads completed saved runs, writes blind views and templates, and freezes the exact CSV bytes after validation. Part C selects primary repeat-1 statements, records their source SHAs, and applies the same raw-byte freeze check to labels. The module entry points are `eval/s11/grading.py:484` and `eval/s11/judge_val.py:331`. The existing entry points were left untouched.

### 5. Checks with real output

The test counts below come from the supplied Windows results. The starting baseline is also recorded at `logs/S11b2c4_report.md:10`. All reported runs used fakes.

| Windows checkpoint | New cases | Targeted passed | Full passed | Full skipped | Full failed |
|---|---:|---:|---:|---:|---:|
| Baseline at `ac30e39`, equivalent code at base `60fde9f` | 0 | — | 2965 | 4 | 0 |
| Part B code at `ea2b37d` | 14 | 14 | 2979 | 4 | 0 |
| Part C code at `e8bc026` | 15 | 15 | 2994 | 4 | 0 |

The report commit is docs-only. The last full Windows suite ran on the code committed in `e8bc026`, so its result of 2994 passed, 4 skipped, and 0 failed stands. CI is pending at report authoring.

The Part A case-insensitive search returned zero matches for each of the twelve reserved fixture words in the permitted roots `eval/s10/`, `eval/s11/`, `tests/`, `logs/`, and `tasks.py`, with golden and prompt content excluded. The grading, practice, and regrade seeds appear literally at `tests/test_s11b2c2_grading.py:180`, `tests/test_s11b2c2_grading.py:293`, and `tests/test_s11b2c2_grading.py:469`. The judge-validation seed appears literally at `tests/test_s11b2c2_judge_val.py:338` and `tests/test_s11b2c2_judge_val.py:391`.

### 6. Frozen items

No edits to `eval/s10/`, files in the S10 code lock, the S11 driver, ledger, judging, metrics or input builder, `tests/_s11_leakcheck.py`, `specs/`, golden or prompt files, existing manifests, `eval/eval_pageindex.py`, `pageindex/`, `report.pdf`, or installed packages.

### 7. Holdouts and sealed files

No holdout, golden or prompt content, real keys, grades, labels, scores, or saved runs were opened while preparing this work. The golden shape came from the loader and synthetic fixtures.

### 8. Safety

No local data or environment secrets were opened. No evaluations, commits, or pushes were started during authoring. Changes were limited to the two approved modules, their two test files, and this report. There were no dependency changes or scratch files.

### 9. Paid and external calls

0. Cost for this step was USD 0.

### 10. What was not checked or was assumed

The supplied Windows results establish fake-mode behavior. No live run or live judgment was validated in this step. The manifest tracking conclusion is based on `.gitignore:35`.

### 11. Errors and retries

The two initial repository-status checks succeeded and reported that an optional user-level ignore file could not be read. An initial Part E search for test references returned no matches. A narrower retry returned the current anchors. The remaining inspections read approved source, test, configuration, and log files. No evaluations or test runs started during authoring.

### 12. Risks and handoff

The reviewer still needs CI results before merge. The final Windows evidence is the suite on `e8bc026`. The next prompt needs decisions on per-item hit records and run-level metric validity. The A3 handoff needs the blinding, retry, and freeze rules below.

## Decision to file and test

| Decision | File and line | Test or evidence |
|---|---|---|
| D46-10 · Blind main grading views, exact order, CSV, and separate mapping | `eval/s11/grading.py:80`, `eval/s11/grading.py:162`, `eval/s11/grading.py:211` | Main export contract, blinding, and draw order at `tests/test_s11b2c2_grading.py:164`, `tests/test_s11b2c2_grading.py:223`, `tests/test_s11b2c2_grading.py:267`. |
| D46-11 · Validate every grade row and verify the write-once raw-byte freeze | `eval/s11/grading.py:257`, `eval/s11/grading.py:377`, `eval/s11/grading.py:395` | CSV errors, raw-byte changes, and counts-only validation at `tests/test_s11b2c2_grading.py:324`, `tests/test_s11b2c2_grading.py:370`, `tests/test_s11b2c2_grading.py:406`. |
| D46-12 · Draw from primary repeat-1 faithfulness statements and blind the label view | `eval/s11/judge_val.py:111`, `eval/s11/judge_val.py:149`, `eval/s11/judge_val.py:190`, `eval/s11/judge_val.py:216` | Primary repeat selection, retry substitution, literal draw, and blinding at `tests/test_s11b2c2_judge_val.py:147`, `tests/test_s11b2c2_judge_val.py:161`, `tests/test_s11b2c2_judge_val.py:315`, `tests/test_s11b2c2_judge_val.py:352`. |
| D46-18 · Practice on nine dev answers and grade three sessions of 48 | `eval/s11/grading.py:32`, `eval/s11/grading.py:177`, `eval/s11/grading.py:211` | Main session allocation and practice export at `tests/test_s11b2c2_grading.py:164`, `tests/test_s11b2c2_grading.py:282`. |
| D46-19 · Timed draw of 16 regrade IDs and independent freeze | `eval/s11/grading.py:90`, `eval/s11/grading.py:395`, `eval/s11/grading.py:430` | Time boundary, literal regrade draw, and separate validation at `tests/test_s11b2c2_grading.py:426`, `tests/test_s11b2c2_grading.py:453`, `tests/test_s11b2c2_grading.py:499`. Agreement and changed-grade counts are moved to the next prompt (G-04). |
| N-01 · Survey, approval gates, and part boundaries | this report, SELF-AUDIT section 1 | Review approvals and supplied commit references `ea2b37d` and `e8bc026`. Part D moved under G-04. |
| N-02 · Read-only scope and human-run validation | this report, Deviations and Checks with real output | Audit of the initial command deviation and supplied targeted and full Windows results. |
| N-03 · Module entry points and frozen shared code | `eval/s11/grading.py:484`, `eval/s11/judge_val.py:331` | Both export tests exercise the new entry points. See `tests/test_s11b2c2_grading.py:164` and `tests/test_s11b2c2_judge_val.py:352`. |
| N-04 · Write-once export and provenance from completed main runs | `eval/s11/grading.py:97`, `eval/s11/grading.py:211` | Manifest SHAs, schedule checks, and existing targets at `tests/test_s11b2c2_grading.py:164`, `tests/test_s11b2c2_grading.py:237`, `tests/test_s11b2c2_grading.py:525`. |
| N-05 · Public row flags and required answers for failures and refusals | `eval/s11/grading.py:154`, `eval/s11/grading.py:162`, `eval/s11/grading.py:257` | Row shape, hidden failure cause, and grade restrictions at `tests/test_s11b2c2_grading.py:164`, `tests/test_s11b2c2_grading.py:223`, `tests/test_s11b2c2_grading.py:351`. |
| N-06 · Exact CSV header and values, encoding tolerance, and refusal locations | `eval/s11/grading.py:257` | Valid encodings and invalid rows at `tests/test_s11b2c2_grading.py:310` and `tests/test_s11b2c2_grading.py:324`. |
| N-07 · Session views, template sessions, and freeze dates | `eval/s11/grading.py:177`, `eval/s11/grading.py:190`, `eval/s11/grading.py:395` | Export boundaries and date validation at `tests/test_s11b2c2_grading.py:164` and `tests/test_s11b2c2_grading.py:370`. |
| N-08 · Practice marker, separate mapping, and import refusal | `eval/s11/grading.py:211`, `eval/s11/grading.py:257`, `eval/s11/grading.py:308` | Practice export and both refusal paths at `tests/test_s11b2c2_grading.py:282`. |
| N-09 · Regrade and judge-validation draws, shortfalls, and draw fingerprints | `eval/s11/grading.py:90`, `eval/s11/grading.py:430`, `eval/s11/judge_val.py:190`, `eval/s11/judge_val.py:221` | Regrade and judge-validation formulas, shortfall, and identity SHA at `tests/test_s11b2c2_grading.py:453`, `tests/test_s11b2c2_judge_val.py:315`, `tests/test_s11b2c2_judge_val.py:335`, `tests/test_s11b2c2_judge_val.py:352`. |
| N-10 · Included input join, final attempt, normalized deduplication, and sealed verdict | `eval/s11/judge_val.py:63`, `eval/s11/judge_val.py:85`, `eval/s11/judge_val.py:111`, `eval/s11/judge_val.py:149` | Retry, missing input identity, recorder fields, and deduplication at `tests/test_s11b2c2_judge_val.py:161`, `tests/test_s11b2c2_judge_val.py:221`, `tests/test_s11b2c2_judge_val.py:246`, `tests/test_s11b2c2_judge_val.py:284`. |
| N-11 · Blind view, ordered pages, exact label CSV, and label freeze | `eval/s11/judge_val.py:216`, `eval/s11/judge_val.py:255`, `eval/s11/judge_val.py:300` | Blinding, good and bad CSV rows, and raw freeze at `tests/test_s11b2c2_judge_val.py:352`, `tests/test_s11b2c2_judge_val.py:410`, `tests/test_s11b2c2_judge_val.py:424`, `tests/test_s11b2c2_judge_val.py:449`. |
| N-13 · Regrade export gate only | `eval/s11/grading.py:435`, `eval/s11/grading.py:440` | At exactly 24 hours the export accepts. Before the boundary or with an unseal-record path present it refuses. See `tests/test_s11b2c2_grading.py:426`. The rest of N-13 is moved to the next prompt (G-04). |
| N-16 · Synthetic offline fixtures, leak checks, exclusive writes, and deterministic draws | `tests/conftest.py:12`, `tests/_netguard.py:28`, `tests/_s11_leakcheck.py:76` | Representative tests at `tests/test_s11b2c2_grading.py:223`, `tests/test_s11b2c2_grading.py:525`, `tests/test_s11b2c2_judge_val.py:352`, `tests/test_s11b2c2_judge_val.py:502`. Stats and kappa checks move with G-04. |
| N-17 · Targeted and full validation, then report and CI handoff | `tasks.py:50`, this report, Checks with real output | Supplied Windows results above. CI is pending at report authoring. |
| N-19 · Practice sort, seed, and blind IDs | `eval/s11/grading.py:27`, `eval/s11/grading.py:80`, `eval/s11/grading.py:211` | Independent practice ordering at `tests/test_s11b2c2_grading.py:282`. |
| N-21 · SHA-only tracked freeze copies | `eval/s11/grading.py:25`, `eval/s11/grading.py:395`, `eval/s11/judge_val.py:300` | Main, regrade, and label copies at `tests/test_s11b2c2_grading.py:370`, `tests/test_s11b2c2_grading.py:499`, `tests/test_s11b2c2_judge_val.py:449`. The unseal copy moves with G-04. |
| G-01 · Each new module has its own entry point | `eval/s11/grading.py:484`, `eval/s11/judge_val.py:331` | CLI export paths at `tests/test_s11b2c2_grading.py:164` and `tests/test_s11b2c2_judge_val.py:352`. |
| G-02 · Check full coverage, then exclude HY5 | `eval/s11/grading.py:116`, `eval/s11/grading.py:133` | Missing HY5 record refuses and the complete export has 144 grading answers. See `tests/test_s11b2c2_grading.py:237` and `tests/test_s11b2c2_grading.py:164`. |
| G-03 · Earlier part without manifest uses the STOPPED SHA, flag, and count | `eval/s11/grading.py:123`, `eval/s11/grading.py:238` | Resumed export succeeds with the earlier part flagged, and a final STOPPED marker still refuses. See `tests/test_s11b2c2_grading.py:237`. |
| G-04 · Scope split and regrade path check | this report, SELF-AUDIT section 1, `eval/s11/grading.py:435` | Report scope and path-only unseal-record refusal at `tests/test_s11b2c2_grading.py:426`. |
| G-05 · Full validation before freezes, tracked default, literal draws, and in-memory regrade rebuild | `eval/s11/grading.py:25`, `eval/s11/grading.py:395`, `eval/s11/grading.py:430` | `tests/test_s11b2c2_grading.py:267`, `tests/test_s11b2c2_grading.py:282`, `tests/test_s11b2c2_grading.py:370`, `tests/test_s11b2c2_grading.py:453`, `tests/test_s11b2c2_grading.py:499`. |
| G-06 · Missing primary repeat-1 folder or pending retry prevents export | `eval/s11/judge_val.py:85`, `eval/s11/judge_val.py:154` | Refusal without output for each missing folder and a pending retry at `tests/test_s11b2c2_judge_val.py:188`. |
| G-07 · Labels freeze validates first and validation requires a matching freeze | `eval/s11/judge_val.py:300`, `eval/s11/judge_val.py:318` | Invalid labels, missing freeze, and changed bytes at `tests/test_s11b2c2_judge_val.py:449` and `tests/test_s11b2c2_judge_val.py:480`. |
| G-08 · Take a short stratum in sorted order without consuming a draw | `eval/s11/judge_val.py:201` | Literal shortfall formula at `tests/test_s11b2c2_judge_val.py:335`. |
| G-09 · Included-only input rows and three source SHAs per run | `eval/s11/ragas_inputs.py:248`, `eval/s11/ragas_inputs.py:256`, `eval/s11/judge_val.py:149`, `eval/s11/judge_val.py:177` | Excluded recorder item contributes nothing and source SHAs match the selected artifacts. See `tests/test_s11b2c2_judge_val.py:221` and `tests/test_s11b2c2_judge_val.py:403`. |

| Deferred decision | Status | Evidence |
|---|---|---|
| D46-13 · Correctness and refusal statistics | moved to the next prompt (G-04) | Scope ruling. |
| D46-14 · Hit intervals and Ragas summaries | moved to the next prompt (G-04) | Scope ruling. |
| D46-15 · Kappa and agreement table | moved to the next prompt (G-04) | Scope ruling. |
| N-12 · Separability | moved to the next prompt (G-04) | Scope ruling. |
| N-13 · Remaining unseal checks, record, and score access gates | moved to the next prompt (G-04) | Scope ruling. |
| N-14 · Real and fixture statistics outputs | moved to the next prompt (G-04) | Scope ruling. |
| N-20 · Stats scope and exclusions | moved to the next prompt (G-04) | Scope ruling. |
| N-22 · HY5 single-run interval | moved to the next prompt (G-04) | Scope ruling. |

## Part A facts

| Area | Finding and source |
|---|---|
| Existing CLI | The run driver registers `dev` and `main` at `eval/s11/driver.py:1216`. Judging registers `judge` at `eval/s11/judging.py:264`. `tasks.py:66` is the general task dispatcher. There is no shared S11 registry in those entry points. |
| Golden loader | `load_frozen_golden` verifies the LF-normalized manifest and requires exactly the requested golden file at `eval/s11/golden.py:626`. `type`, `answerable`, `question`, `reference_claims`, and `gold_page_sets` are validated at `eval/s11/golden.py:195`. The top-level `dev` list defines dev membership at `eval/s11/golden.py:273`. The recorded PDF SHA is checked at `eval/s11/golden.py:314`. |
| Saved answers and completion | `answer` is the post-repair output. `status`, `stop_reason`, and `refusal` are recorded with it at `eval/s11/answer.py:82` and `eval/s11/answer.py:279`. The driver writes system records at `eval/s11/driver.py:574`. `load_completed_run` checks contiguous parts and requires a completed final manifest without a final STOPPED marker at `eval/s11/judging.py:58`. `_load_source_records` checks identity, duplicates, and coverage at `eval/s11/judging.py:92`. The same helpers accept dev with `smoke=True`. |
| Hit metrics | Answer records have `pages_given` at `eval/s11/answer.py:104`. HY5 uses `selected_pages` at `eval/s11/metrics.py:494`. Metrics expose `R`, `hit_R`, and `hit_C` at `eval/s11/metrics.py:382`, `eval/s11/metrics.py:411`, and `eval/s11/metrics.py:426`. Persistence requires an `out_path` at `eval/s11/metrics.py:527` and `eval/s11/metrics.py:621`. The driver writes answer and retrieval records and does not write metric records. |
| Judging inputs and attempts | `eval/s11/judging.py:117` defines `inputs.jsonl` and `inputs_manifest.json`. The writer puts only included items in the JSONL at `eval/s11/ragas_inputs.py:248` and `eval/s11/ragas_inputs.py:256`. Row and file SHAs are verified at `eval/s11/ragas_inputs.py:726`. Attempt folders and retry preconditions are at `eval/s11/judging.py:183`. Attempt `results.json` holds scores, and `manifest.json` supplies `repeat_invalid` and metric validity by system and metric at `eval/s11/ragas_inputs.py:1018`. |
| Faithfulness recorder | `eval/s11/ragas_inputs.py:381` records structured output with run, system, question ID, repeat, metric, and response model. `NLIStatementOutput` has an ordered statement list containing text, verdict, and reason, as represented at `tests/test_s11b2b_ragas_inputs.py:73`. The identity joins it to the verified input’s `retrieved_contexts` and `kept_pages` at `eval/s11/ragas_inputs.py:195`. |
| S10 agreement | `cohen_kappa(t, exact=False)` accepts a square count table at `eval/s10/agreement.py:92`. For binary agreement the table is `[[a, b], [c, d]]`. An empty table or expected agreement of one yields an undefined kappa at `eval/s10/agreement.py:81`. `po(t, exact=False)` supplies raw agreement at `eval/s10/agreement.py:76`. |
| Writes, raw hashes, and code version | `write_once_json` uses exclusive creation and flushes the file at `eval/s11/ledger.py:105`. The shared UTC format comes from `eval/s11/ledger.py:55`. `eval/s11/freeze.py:68` uses LF-normalized SHA for existing asset manifests. CSV freezes hash raw bytes at `eval/s11/grading.py:342` and `eval/s11/judge_val.py:289`. The driver’s code-revision helper is at `eval/s11/driver.py:183`. |
| Runtime and tracking | `.venv/pyvenv.cfg:3` records Python 3.11.17. The Part A import survey found no direct `numpy` or `statistics` imports in the permitted S11 modules. `.gitignore:35` ignores local S11 data and no inspected rule matches the proposed JSON copies under `eval/s11/manifests/s11b3/`. |
| Reserved fixture words and scope | The zero-match result and search boundary are recorded in the audit above. Part A recommended keeping the judgment of hit sources, metric validity, and downstream access gates together in the next prompt. G-04 adopted that split. |

## Differences and rulings

The following resolutions were approved by the reviewer on 9 Dec 2026.

| Ruling | Difference or question | Resolution and evidence |
|---|---|---|
| G-01 | N-03 referred to a shared existing S11 CLI. The run and judging entry points are in frozen files. | Each new module owns its CLI. See `eval/s11/grading.py:484` and `eval/s11/judge_val.py:331`. |
| G-02 | N-04 requires 144 answers. The main-run-1 schedule also carries HY5. | Check the full source schedule, then leave the retrieval-only lane out of the 144 answers. See `eval/s11/driver.py:219` and `eval/s11/grading.py:116`. |
| G-03 | An earlier contributing part can have a STOPPED file without a run manifest. | Record the STOPPED SHA and `part_without_manifest` flag and print the count. Final completion still uses J-06. See `eval/s11/driver.py:1128`, `eval/s11/judging.py:74`, and `eval/s11/grading.py:123`. |
| G-04 | The original sequence included Part D. Metric records and attempt-to-run validity still need decisions. | Move stats, kappa, and unseal to the next prompt. Retain the regrade export’s unseal-record existence check at `eval/s11/grading.py:435`. |
| G-05 | Grading needed explicit pre-freeze validation, a tracked default, independent seed evidence, and a private regrade rebuild. | Validate before writing, default the tracked directory to `eval/s11/manifests/s11b3/`, compute the expected draws literally in tests, and rebuild the original views in memory. See `eval/s11/grading.py:25`, `eval/s11/grading.py:395`, and `eval/s11/grading.py:430`. |
| G-06 | An infrastructure failure can be on disk while attempt 2 is pending. A main run can lack its primary repeat-1 folder. | Refuse both states before creating output. Count explicitly invalid final repeats with zero pool contribution. See `eval/s11/judge_val.py:85`, `eval/s11/judge_val.py:154`, and `eval/s11/judge_val.py:183`. |
| G-07 | N-11 specified the label freeze and CSV without spelling out the validation command’s freeze prerequisite. | Require a matching freeze for validation and run full CSV validation before freezing. See `eval/s11/judge_val.py:300` and `eval/s11/judge_val.py:318`. |
| G-08 | The shortfall rule needed an explicit random-state interpretation. | Take all short strata in sorted order without a random draw, and preserve one generator for the final shuffle. See `eval/s11/judge_val.py:190` and `tests/test_s11b2c2_judge_val.py:335`. |
| G-09 | Inclusion could have been encoded as a column or by file membership. The export also needed per-run provenance. | The file holds included rows only. Use verified membership and record the SHA of `inputs_manifest.json`, the selected attempt manifest, and its recorder for each main run. See `eval/s11/ragas_inputs.py:256` and `eval/s11/judge_val.py:149`. |

The N-11 view retains `all 116 pages`. The printed stratum arrays follow PI, HY, WD order, documented in the export manifest at `eval/s11/judge_val.py:244`.

## Where it fails / what broke

- The `all 116 pages` context line makes WD recognizable in judge validation even though the view omits system names. See `eval/s11/judge_val.py:216`.
- A person with local file access could open a key folder directly. Blinding relies on keeping those files undisclosed until unseal. See `eval/s11/grading.py:211` and `eval/s11/judge_val.py:221`.
- A grader can recognize a question or an answer during regrade. Recognition can inflate the agreement measured later, even after the delay and a new ID draw. See `eval/s11/grading.py:430`.
- A spreadsheet saved from Excel in an unsupported format is refused by import. A valid CSV re-save after freezing can also change its byte SHA. These refusals are by design. See `eval/s11/grading.py:257`, `eval/s11/grading.py:377`, and `eval/s11/judge_val.py:255`.
- A hard kill can leave a partially written folder or one side of a two-destination write. Exclusive creation blocks reuse of that target. Manual cleanup of the partial output is then needed before repeating the command. See `eval/s11/grading.py:211` and `eval/s11/judge_val.py:221`.
- The judge-validation pool depends on the recorder format `NLIStatementOutput` and the ordered statement list with integer verdicts. A recorder schema change requires checking the pool reader before trusting a draw. See `eval/s11/judge_val.py:111`.
- A pending judge retry blocks export by design under G-06. This avoids freezing a pool before the final attempt is available. See `eval/s11/judge_val.py:85`.

## Left for later

- **Next prompt.** Stats, kappa, and unseal cover D46-13, D46-14, D46-15, N-12 through N-14, N-20, and N-22, plus the D46-19 agreement counts. The regrade export part of N-13 is already in Part B.
- **Open metric sources.** Decide where the per-item `hit_R` and `hit_C` records come from because the driver writes no metric records. Decide how final attempt-level metric validity rolls up to a run before averaging repeats. See `eval/s11/metrics.py:532` and `eval/s11/ragas_inputs.py:1038`.
- **N-20 exclusions.** C1-C5 summaries, cost, latency, and sensitivity comparison.
- **A3 checklist.** Carry forward N-05 forced grades for failures and refusals, N-06 exact CSV and raw freeze bytes, N-09 seeded draws and shortfalls, N-10 included-input and final-attempt joins, N-12 separability, and N-13 timing and access gates. Add G-03 for earlier-part STOPPED provenance, G-06 for missing or pending repeats, and G-08 for short strata that consume no random draw.
- **S11b3 hand order from N-18.** Practice → grade three sessions → freeze grades → label judge validation → freeze labels → wait at least 24 hours after the grades freeze → regrade 16 → freeze regrade → unseal → stats.
- **PR handoff.** Stage this report alone and open the PR from `s11b2c2/grading-stats` to `main`. Merge after the reviewer approves the CI result.
