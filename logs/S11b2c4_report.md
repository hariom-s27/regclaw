# S11b2c-4 driver fixes

Branch `s11b2c4/driver-fixes` from `c3726de`. Hariom supplied the commit history, change counts, and Windows results on 9 Dec 2026.

## PLAIN SUMMARY

- The driver records an unexpected stop after it creates a part, if the part has neither a stop marker nor a run manifest.
- Existing run files stay in place and the original error still propagates. The manifest now records the full Python version string.
- The tests use invented leak-fixture words and record retry delays only on the test thread.
- The final Windows code run at `ac30e39` had 2,965 passed, 4 skipped, and 0 failed. The earlier flake did not reproduce in the five isolated before runs.
- The report is the only change after that code run. Push, PR, PR CI, approval in chat, and merge are pending.

## SELF-AUDIT

### 1. Asked vs done (evidence)

Part A surveyed run parts, stop markers, CLI exit codes, the paid lock, Python versions, the leak helper, and the retry test. Part B implemented the driver and driver tests in `c188c47`. Part C updated the three approved test files in `ac30e39`. Part D adds only `logs/S11b2c4_report.md`.

### 2. Decisions I made myself

The shared writer uses an optional `exception_chain` field on unhandled-stop markers. The chain visits an explicit cause before the context and records class names only. The artifact guard treats symlinks as occupied paths. The completed-run release test compares manifest bytes before and after release fails.

### 3. Deviations

Part A ran `git status --short --branch` before reading the command list. It was outside the approved list and showed `main`. Part A also read the prompt from an attachment path outside the repo because the request came as an attached file. Both reads caused no harm. The later edits followed the approved plans and amendments. The early Part C commands, stray commit and recovery, and proof command substitution are recorded under What broke.

### 4. How I implemented it

`eval/s11/driver.py:611` collects the exception chain, `:628` formats and writes the stop marker, and `:1128` handles errors after the lock block. `tests/test_s11b2c_driver.py:1104–1227` adds six cases, and `:1046` adds one K1 parameter. Part C changes fixture literals and the retry test's local sleep replacement. The validation commands given to Hariom are below. The report uses the pasted results.

### 5. Checks with real output

The Windows results table and five-run summaries are below. The case-insensitive word search returned zero matches before the Part C edit for each of the 14 used words. Afterward, both searches returned 36 matches across the two approved fixture files, with all 14 words present.

### 6. Frozen items untouched

`eval/s10/` and its lock-listed files, `eval/s11/ledger.py`, `tests/_s11_leakcheck.py`, `specs/`, `eval/s11/golden_v1.json`, `eval/s11/prompts/`, `eval/s11/manifests/`, `eval/eval_pageindex.py`, `report.pdf`, and installed packages were untouched.

### 7. Holdouts and sealed files

No holdout or sealed S11 content was opened.

### 8. Safety

Hariom ran validation and committed Parts B and C. The report author started no repository runs, tests, commits, or pushes. No `.env` or `data/` content was accessed. No scratch files or files outside the repo were written.

### 9. Paid/external calls

0.

### 10. Not checked / assumed

The Windows results and commit history come from Hariom's output. The run at `ac30e39` is the final Windows code run because the report commit adds only this file. PR CI and review approval are pending. The hard-kill and Windows unlock timing cases were assessed from the supplied runtime behavior and code.

### 11. Errors, retries, every command, runs started

Part A ran the unapproved `git status --short --branch` and saw `main`. It also read the prompt from an attachment path outside the repo. The attachment path is omitted here. One narrow judging search returned no matches after the broader search had already found the reader. The zero-match fixture proofs returned exit code `1` as expected. The read-only command log is below. No runs were started.

### 12. Risks for later steps and what I need from Hariom

Push the report commit, open the PR, and wait for PR CI and review approval before merging. Marker durability, lock cleanup, and the retry thread assumption are described below.

## Decisions, code, and tests

| Decision | File and line | Test or evidence |
|---|---|---|
| C4-04. Save `sys.version` beside `platform.python_version()`. | `eval/s11/driver.py:1094–1104` | `tests/test_s11b2c_driver.py:532,573–575` verifies both values in the saved manifest. |
| C4-05. Handle exceptions around the whole lock block and track only a part created by this call. | `eval/s11/driver.py:753–770,1126–1151` | `tests/test_s11b2c_driver.py:1104,1142,1922–1942` covers setup, release, and pre-part contention. |
| C4-06. Catch `BaseException` and re-raise the original. | `eval/s11/driver.py:1128–1151` | `tests/test_s11b2c_driver.py:1178,1195` checks exception identity. |
| C4-07. Reuse the stop format and record up to 10 exception class names. | `eval/s11/driver.py:611–647,1015–1023,1140–1145` | `tests/test_s11b2c_driver.py:1104,1142,1178` checks unhandled reasons and chains. |
| C4-08. Preserve existing marker bytes and annotate other writer failures. | `eval/s11/driver.py:1133–1151` and `eval/s11/ledger.py:105–117` | `tests/test_s11b2c_driver.py:1158,1195` checks marker bytes and the permission-error note. |
| C4-09. Preserve CLI statuses and Ctrl-C propagation. | `eval/s11/driver.py:1250–1267` | `tests/test_s11b2c_driver.py:1093,1104,1123,1142,1158,1178,1939` and the real-mode guard test at `:1617`. |
| C4-10. Keep lock release and close behavior. | `eval/s11/ledger.py:74–102` | Source survey. The close call is in the inner `finally` and is attempted even if unlock raises. |
| C4-11. Add targeted driver coverage. | `tests/test_s11b2c_driver.py:532,734,1049,1104–1227,1922` | Six new test functions and one K1 parameter. HTTP 503 was added to the existing classification loop. |
| C4-12. Use invented words in the leak fixtures and source lists. | `tests/test_s11b2c_driver.py:47–63,83,589,599,623,650` and `tests/test_s11b2c_tree_build.py:326,343,347,355,426` | Driver at `tests/test_s11b2c_driver.py:1949,1954`, tree build at `tests/test_s11b2c_tree_build.py:426`, and the word proof below. |
| C4-13. Record retry sleeps only on the test thread. | `tests/test_s10b2g_friend_tool.py:496–500,543–549` | Existing assertions at `:557,561`. The save path calls the retry loop synchronously at `eval/s10/friend_tool.py:87–113,158–175,238–258`. |
| C4-14. Repeat the same isolated command five times before and after. | `tests/test_s11b2b_ragas_inputs.py` and `tests/test_s10b2g_friend_tool.py:496` | All ten summaries are below. |
| C4-18. Skip an unhandled marker when either artifact exists. | `eval/s11/driver.py:757–762,1128–1146` and `eval/s11/judging.py:82` | `tests/test_s11b2c_driver.py:1123` checks completed manifest bytes, absence of `STOPPED`, and exit `1`. `:1142` checks the two-error chain when no manifest exists. |
| C4-19. Amend the replacement list. | `tests/test_s11b2c3_judging.py:30` and `tests/test_s11b2c_driver.py:47–55` | Kelvurnix had a prior match and was dropped. Zorbik, Vexel, Plonko, and Snorf were kept. All 14 replacement words passed the proof below. |
| C4-20. Undo the stray commit and retain a backup branch. | `17f6fba`, then `c188c47` and `ac30e39` | Hariom's commit history records the soft reset and backup branch. |

## Part A survey

The file references in this table are from the survey before Part B unless marked otherwise.

| Area | Confirmed finding |
|---|---|
| Run structure and E-10 | `eval/s11/driver.py:91,650–652` defines the default root and run names. `:458–491` loads prior records and chooses the next contiguous part. The lock block spans `:714–1088`, completed-schedule refusal is at `:715–720`, and exclusive part creation is at `:723–727`. A refusal before creation leaves no new part artifacts. |
| Setup and E-11 | Page extraction and PI-store setup follow creation at `eval/s11/driver.py:733–743`. The stop switch is checked inside the loop before each item at `:826–836`. |
| Item failure | `eval/s11/driver.py:844–862,964–971` catches `Exception`. Before Part B, an item Ctrl-C passed those handlers and skipped their marker write. `PaidLockHeld` is an immediate item stop at `:262–275`. |
| Marker writer | `eval/s11/driver.py:973–985` used the exclusive JSON writer for `schema`, `run_name`, `part_name`, `stopped_utc`, `stop_reason`, and `consec_infra`. The schema is `s11-stopped-v1`. `eval/s11/ledger.py:105–117` uses mode `"x"`, flushes and syncs, and wraps an existing destination in `WriteOnceError`, a `FileExistsError` subclass. |
| Reader compatibility | `eval/s11/judging.py:82` checks run marker presence, and pre-change `tests/test_s11b2c_driver.py:860,917,1038,1202,1244` checks presence or absence. `tests/test_s11b2c3_judging.py:118,215` builds minimal run markers. No reader checked the exact key set of the run marker. `eval/s11/judging.py:202` and `tests/test_s11b2c3_judging.py:355,397,495` concern the separate judging-attempt marker written at `eval/s11/ragas_inputs.py:958`. |
| Exit codes and real-mode gate | `eval/s11/driver.py:1189–1200` returns `2` for `ERROR`, `3` for `REFUSED`, `1` for `FAILED`, `0` for a completed manifest, and `4` for a stopped manifest. `KeyboardInterrupt` and `SystemExit` propagate through `main`. The real-mode gate is at `:146–152`. |
| Lock | `eval/s11/ledger.py:74–91` opens the persistent lock file and takes a nonblocking Windows byte lock or POSIX flock. Acquisition failure becomes `PaidLockHeld`. Unlock is attempted before close at `:93–102`. |
| Python and manifest | The laptop configuration reports Python `3.11.17` at `.venv/pyvenv.cfg:3`. CI selects Python `3.11` at `.github/workflows/ci.yml:16`. Both support `BaseException.add_note`. The original `python_version` was in `code_and_packages` at `eval/s11/driver.py:1056–1060`. |
| HTTP 503 and K1 | The classification list at `tests/test_s11b2c_driver.py:695–711` lacked 503. The circuit breaker and resume tests already used it at `:874,1259`. The K1 case list was at `:979–991`. |
| Leak fixtures | `tests/_s11_leakcheck.py:65–96` extracts words of at least three letters, strips allowlisted schema tokens from output, and checks literal and case-folded substrings and non-ASCII source letters. The driver fixtures at `tests/test_s11b2c_driver.py:44–59` and the tree-build fixtures at `tests/test_s11b2c_tree_build.py:326,343,347,355,426` shared eight ordinary words. The driver had six more. |
| Retry thread | `tests/test_s10b2g_friend_tool.py:539` patched the shared sleep function. The synchronous save path at `eval/s10/friend_tool.py:87–113,158–175,238–258` calls sleep on the caller's thread. The old assertions at `tests/test_s10b2g_friend_tool.py:547,551` matched the production delay sequence. The test file was absent from `eval/s10/manifests/s10c_code_lock.json`. |
| Historical flake | The Part A attachment reports 425,132 extra sleeps and a 39-minute Windows full-suite run, compared with about 16 minutes. `logs/S11b2c3_report.md:149` records the background-sleep mechanism. |
| Runtime behavior | The Part A attachment records that a release exception propagates with the body exception as its context, re-raising Ctrl-C preserves the Windows Ctrl-C exit status, and closing the handle or ending the process releases the Windows lock with possible lag. These were supplied runtime facts. |
| Test mode | `tasks.py:50–63` and `tests/conftest.py:11–13` set stub mode. `tests/_netguard.py:28–49` provides the opt-in network guard used by the tree and Ragas tests and by the new driver fixture. The tree compatibility check uses a package skip at `tests/test_s11b2c_tree_build.py:540`. |

## Differences

| Decision | Survey finding or amendment |
|---|---|
| C4-03 | The initial status showed `main`. Hariom later confirmed creation of `s11b2c4/driver-fixes` at `c3726de`. |
| C4-07 | The existing marker had no message or chain field at `eval/s11/driver.py:973–985` before Part B. The approved format adds only the optional class-name list. |
| C4-10 | The ledger already attempts close when unlock raises. This was recorded as a survey finding at `eval/s11/ledger.py:93–102`. |
| C4-12 and C4-19 | The original list supplied 12 words for at least 14 ordinary words, and Kelvurnix was already used. C4-19 supplied a revised list. All five new candidates had zero prior matches. |
| C4-18 | The initial plan would have written a marker after release failed even if a completed manifest existed. The amendment checks both artifacts. A marker would make judging refuse the final part at `eval/s11/judging.py:82`, while full saved coverage already makes the driver refuse a rerun at pre-change `eval/s11/driver.py:715–720`. |
| Test setup | The socket guard is opt-in. The pre-change driver test module did not install it. Part B uses it in the new offline driver fixture at `tests/test_s11b2c_driver.py:339–341`. |

## Windows validation and change history

Hariom's pasted output is the source for the commit IDs, counts, and timings. Part B `c188c47` changed two files with +599/-380. The whitespace-ignored driver diff was +73/-10 and passed review. Part C `ac30e39` changed three files with +28/-18 and passed review.

| Run | Before or reference | New cases | Passed | Skipped | Failed | Time |
|---|---|---:|---:|---:|---:|---:|
| Baseline full suite at `c3726de` | Baseline | 0 | 2,958 | 4 | 0 | 902.31s |
| Part B driver targeted | 30 collected in `logs/S11b2c1_report.md:336` | 7 | 37 | 0 | 0 | 17.23s |
| Part B full suite | 2,958 passed | 7 | 2,965 | 4 | 0 | 693.22s |
| Part C combined targeted | 37 driver + 7 tree build + 6 retry cases | 0 | 50 | 0 | 0 | 36.57s |
| Part C full suite at `ac30e39` | 2,965 passed | 0 | 2,965 | 4 | 0 | 702.38s |

The targeted reference uses the tree-build collection in `logs/S11b2c1_report.md:335` and the three stages by two outcomes at `tests/test_s10b2g_friend_tool.py:494–495`. The Windows full suite at `ac30e39` is the final code run. The report commit adds only `logs/S11b2c4_report.md`.

### C4-14 five-run summaries

Hariom ran the before set on 9 Dec at `c3726de` and the after set after the Part C edits. Each line is from Hariom's pasted output.

| Run | Before | After |
|---:|---|---|
| 1 | 16 passed in 27.88s | 16 passed in 30.23s |
| 2 | 16 passed in 33.30s | 16 passed in 28.83s |
| 3 | 16 passed in 28.16s | 16 passed in 21.47s |
| 4 | 16 passed in 34.15s | 16 passed in 21.06s |
| 5 | 16 passed in 46.22s | 16 passed in 21.12s |

The flake did not reproduce in the five isolated before runs.

### C4-12 word proof

The pre-edit search found zero occurrences of each used replacement. The post-edit search found 36 occurrences, including all 14 words, with 20 in `tests/test_s11b2c_driver.py` and 16 in `tests/test_s11b2c_tree_build.py`. Hariom's equivalent case-insensitive search over the same paths and exclusions produced the same counts. The patterns containing the replacement words are omitted from this report so rerunning the proof still matches only the fixture files.

### Windows commands given to Hariom

```powershell
git branch --show-current
```

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_s11b2c_driver.py
```

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_s11b2c_driver.py tests/test_s11b2c_tree_build.py "tests/test_s10b2g_friend_tool.py::test_permission_retries_third_attempt_or_all_five"
```

```powershell
1..5 | ForEach-Object { .\.venv\Scripts\python.exe -m pytest -q tests/test_s11b2b_ragas_inputs.py "tests/test_s10b2g_friend_tool.py::test_permission_retries_third_attempt_or_all_five" 2>&1 | Select-Object -Last 1 }
```

```powershell
.\.venv\Scripts\python.exe tasks.py test
```

## Where it fails

- Exclusive creation prevents an overwrite, but a hard kill can leave a partial `STOPPED` file. The writer opens before it writes and syncs the content at `eval/s11/ledger.py:105–117`.
- A Ctrl-C during the marker write is caught. The original error receives a `STOPPED write failed: KeyboardInterrupt` note, and its exit behavior takes precedence. See `eval/s11/driver.py:1147–1151`.
- If release fails after the run completed, C4-18 leaves the completed manifest unchanged and writes no marker. The command reports the release error on stderr and exits `1` for the tested `OSError`. See `eval/s11/driver.py:1126–1151,1258–1260` and `tests/test_s11b2c_driver.py:1123`.
- Windows lock release can lag after an unlock error. The ledger attempts to close the descriptor even when the unlock call raises. See `eval/s11/ledger.py:93–102` and the Part A runtime facts.
- The retry filter assumes that the save retry loop sleeps on the caller's thread. The synchronous chain satisfies that assumption today. The fix addresses the shared sleep patch intercepting the Ragas background thread. The five isolated before runs all passed, so the fix rests on that mechanism and the earlier full-suite incident recorded at `logs/S11b2c3_report.md:149`.

## What broke

- In Part A, `git status --short --branch` ran outside the read-only command list and showed `main`. The prompt was also read from an attachment path outside the repo because it came as a file attachment. Both actions were reads and caused no harm.
- Part C commands were run before the Part B edits were on disk. The resulting stray commit `17f6fba` had the wrong paths and the Part C message. Hariom undid it with a soft reset and retained a backup branch before committing both Part B files.
- The original proof search command was unavailable on Hariom's PowerShell PATH. An equivalent repository search with the same words, paths, and exclusions produced the proof.

## Left for later

- S11b2c-2 owns unsealing after the grades freeze.
- A3 requires the exact path and an explicit yes before a stale lock file is removed.
- After the report commit, push `s11b2c4/driver-fixes`, open the PR against `main`, and wait for CI on the PR and approval in chat before merging.

## Read-only command log

The entries below identify each shell invocation. Search commands used `--glob '!eval/s11/golden_v1.json' --glob '!eval/s11/prompts/' --glob '!eval/s11/manifests/'`. All but the Part A friend import and cross-reference searches also used `--glob '!eval/s11/prompts/**' --glob '!eval/s11/manifests/**'`. Candidate patterns are identified by purpose to keep the word proof reproducible.

### Part A

1. `Get-Content -Raw -LiteralPath` read the attached prompt outside the repo. The attachment path is omitted.
2. `Get-Content -Raw -LiteralPath CLAUDE.md`.
3. `git status --short --branch`. Outside the command list. Output showed `main`.
4. `Get-Content -Raw -LiteralPath 'eval/s11/driver.py'`.
5. `Get-Content -Raw -LiteralPath 'eval/s11/ledger.py'`.
6. `Get-Content -Raw -LiteralPath 'tests/test_s11b2c_driver.py'`.
7. `Get-Content -Raw -LiteralPath 'tests/test_s11b2c_tree_build.py'`.
8. `Get-Content -Raw -LiteralPath 'tasks.py','tests/conftest.py','tests/_netguard.py','tests/_s11_leakcheck.py'`.
9. `Get-Content -Raw -Encoding UTF8 -LiteralPath 'logs/S11b2c3_report.md','logs/S11b2c1_report.md'`.
10. `Get-Content -Raw -LiteralPath '.venv/pyvenv.cfg','.gitignore'`.
11. `Get-ChildItem -Name -LiteralPath '.github/workflows'`.
12. `rg -n -C 2` for friend test imports, the test name, and the sleep patch in `tests/test_s10b2g_friend_tool.py`.
13. `Get-Content -Raw -LiteralPath 'eval/s10/manifests/s10c_code_lock.json'`.
14. `Get-Content -Raw -LiteralPath '.github/workflows/ci.yml'`.
15. `rg -n -A 57` for the friend test's stage parameterization in `tests/test_s10b2g_friend_tool.py`.
16. `rg -n -C 14` for time, retry, write, and thread references in `eval/s10/friend_tool.py`.
17. `rg -i -o -n` for the original 12 candidates over `eval pageindex tests logs tasks.py`.
18. `rg -n` for `STOPPED`, `_execute_run`, `code_and_packages`, `python_version`, and `assert_no_leak` in `eval/s11 tests`.
19. `rg -n -C 5` for `_atomic_write`, `do_POST`, `save`, and `HTTPServer` in `eval/s10/friend_tool.py`.
20. `rg -n` for the status-code, timeout, and connection helper definitions in `pageindex/pi_client.py`.
21. `rg -n -C 7` for `app.save` in `eval/s10/friend_tool.py`.
22. `rg -n -C 4` for the final-part marker reader in `eval/s11/judging.py`. This narrow search returned no matches. Invocation 18 had already identified the reader.
23. `rg -n` for guard imports and uses in `tests/test_s11b2c_driver.py tests/test_s11b2c_tree_build.py tests/test_s10b2g_friend_tool.py tests/test_s11b2b_ragas_inputs.py tasks.py`.

### Part B

1. `rg -n -i` for `s11-stopped-v1|STOPPED` in `eval/s11 tests` before editing.
2. `Get-Content -Raw -LiteralPath 'eval/s11/driver.py'` before editing.
3. `Get-Content -Raw -LiteralPath 'tests/test_s11b2c_driver.py'` before editing.
4. `Get-Content -Raw -LiteralPath 'eval/s11/driver.py'` after editing.
5. `Get-Content -Raw -LiteralPath 'tests/test_s11b2c_driver.py'` after editing.
6. `rg -i -o -n` for the 16 revised candidates over `eval pageindex tests logs tasks.py`.
7. `rg -n -C 3` for `STOPPED|s11-stopped-v1` in `eval/s11/judging.py eval/s11/ragas_inputs.py tests/test_s11b2c3_judging.py`.

### Part C

1. `rg -n` for the original words, retained tokens, and leak helper calls in `tests/test_s11b2c_driver.py tests/test_s11b2c_tree_build.py`.
2. `rg -n -A 58` for the friend test's stage parameterization in `tests/test_s10b2g_friend_tool.py` before editing.
3. `rg -i -o -n` for the 14 used candidates over `eval pageindex tests logs tasks.py` before editing.
4. `rg -n` for the old and replacement words, retained tokens, and leak helper calls in `tests/test_s11b2c_driver.py tests/test_s11b2c_tree_build.py` after editing.
5. `rg -n -A 67` for the friend test's stage parameterization in `tests/test_s10b2g_friend_tool.py` after editing.
6. `rg -i -o -n` for the 14 used candidates over `eval pageindex tests logs tasks.py` after editing.

### Part D

1. `Get-ChildItem -Name -LiteralPath logs`.
2. `rg -n` for the driver control flow, manifest fields, and exit handlers in `eval/s11/driver.py`.
3. `rg -n` for the test definitions, fixture anchors, and delay assertions in `tests/test_s11b2c_driver.py tests/test_s11b2c_tree_build.py tests/test_s10b2g_friend_tool.py`.
4. `Get-Content -Raw -Encoding UTF8 -LiteralPath 'logs/S11b2c4_report.md'` to verify the saved report.
5. `Get-Content -Raw -Encoding UTF8 -LiteralPath 'logs/S11b2c4_report.md'` to verify the final wording.
