# S11G2 report: S11-G check probe (diagnosis only)

Branch `s11g/check-probe` from main 0c47001. Code commit 593f5c3. Label of every output: "provisional (GPT)".

## PLAIN SUMMARY
1. A new paid command, `python -m eval.s11.s11g_check_probe --real`, can now show what happens in the S11-G citation check (Azure gpt-5-mini, effort "low"): both WD answers failed their first check in the canary, were rewritten, and ended without a citation to the right page. The canary stores no verdicts, so a second rejection is likely but not shown.
2. Part 1 runs the two canary WD items 3 times each through the real answer path and saves both answers, every check round and, per claim, the raw verdict, the final verdict and the rule that rejected it.
3. Part 2 calls the checker 36 times directly: one true and one false invented sentence, against 1, 8 or 116 pages, at effort "low" and "medium".
4. No setting, prompt, rule, checker or answer code changed. 56 new offline tests; full Windows fake suite: 3409 passed, 4 skipped, 0 failed.
5. The probe has not been run for real yet, so the cause is still unknown.

## What was built
| File | Role |
|---|---|
| `eval/s11/s11g_check_probe.py` | the probe command (Part 1 + Part 2, capture, budget, write-once files, summary) |
| `tests/test_s11g_check_probe.py` | 56 offline tests (fakes only, every path in tmp_path, network blocked) |

Main functions (all in `eval/s11/s11g_check_probe.py`):
- `cap_for` :111
- `_probe_secrets` :116
- `item_plan` :130
- `rejected_by` :151-175 and `claim_entries` :178
- `RecordingClient` :226 and `TextCapture.installed` :249-277
- `_fill_part1` :312, `_fill_part2` :329, `_run_one` :340-383
- `check_probe_exit_code` :387-398, `part2_summary` :401-420, `summary_lines` :437-456
- `run_check_probe` :460-575, `main` :579-600

## Decisions → code → tests
| Decision | Code (file:line in eval/s11/s11g_check_probe.py) | Tests (tests/test_s11g_check_probe.py) |
|---|---|---|
| S11G2-01 diagnosis only, nothing else changed | only the two new files; loaded settings never changed (:500-506) | T10 :289, T19 :497 |
| S11G2-02 one command, `--real` only, exit 2/3, lock, write-once folder | `main` :579-597, refusals :474, folder :480 | T1 :119, T2 :126, T3 :132, T4 :140, T17 :462 |
| S11G2-02 settings, prices, this arm's ledger and usage log | :477, :481-487 | T5 :155, T16 :427 |
| S11G2-02 reuse of the canary, never copied | imports :58-82 | T19 :497 |
| S11G2-02 invented text only; no pages, rules, key or endpoint saved or printed | `_probe_secrets` :116-121, scrub :378 | T16 :427, T16b :453 |
| S11G2-02 capture by replacing two functions, always restored | `RecordingClient` :226-237, `TextCapture.installed` :249-277 | T5 :155, T14 :385, T14b :395, T15 :409 |
| S11G2-03 Part 1: 3 × 2 WD items, real `run_wd_answer`, unchanged settings | `part1_call` :491-495, `_fill_part1` :312-326 | T5 :155, T6 :196, T7 :209 |
| S11G2-03 `rejected_by` | `rejected_by` :151-175, `claim_entries` :178-205 | T8 :252 (12 cases :233-247), T8b :273 |
| S11G2-04 Part 2: 36 checker calls, client as answer.py builds it | `part2_call` :497-512 | T5 :155, T6 :196 |
| S11G2-04 sentences and page sets | :97-105 | T18 :480, T20 :505 |
| S11G2-04 effort "medium" only through an unvalidated settings copy | :503-506 | T9 :281, T10 :289 |
| S11G2-05 cap min(30.0, spent + 1.0) | `cap_for` :111-113, :485-486 | T12 :353, T23 :575 |
| S11G2-05 failed item recorded, next runs; cap or model mismatch ends the run | `_run_one` :363-383, loop :519-529 | T11 :299, T11b :312, T11c :324, T12 :353, T13 :374 |
| S11G2-05 one file per finished item; final `check_probe.json` | :529, :574 | T5 :155, T15 :409 |
| S11G2-05 exit rule; verdicts never count | `check_probe_exit_code` :387-398 | T7 :209, T22 :545, T22 cases :564, T22b :570 |
| S11G2-05 printed lines, no model text | `summary_lines` :437-456 | T16 :427, T21 :515 |
| S11G2-06 short tests, Windows full suite, CI, merge after review; run by Hariom | none (process) | see "Test counts" |

## Three details approved later
1. One command runs both parts. There is no option to skip a part, and no command-line option reaches a test hook (`main` :582; T17 :462).
2. Effort "medium" exists only inside the probe, as `s.model_copy(update={"verifier_effort": "medium"})` (:506), with a comment saying it skips the settings rule on purpose (:503-505). Pydantic 2.13.5 `model_copy` does not validate. The settings still refuse this combination (T9 :281), and the loaded settings object is unchanged after a run (T10 :289).
3. One file per finished item, `items/NN_<id>.json`, written with `write_once_json` as soon as the item ends (:529). After an interruption only the finished files exist (T15 :409).

## Plan fixes (F1-F4)
| Fix | What changed and why | Code | Test |
|---|---|---|---|
| F1 | `root`, `lock_path` and `arm_root` default to None and are resolved inside the function at call time, so tests can redirect all three and no test touches `data\` | :475-477 | `redirect` :109; T1-T4 :119-140; T16 :427 (main writes all 43 files under tmp_path); T17 :462 |
| F2 | `rejected_by` order matches pi_agent.py: no tool call before the page check (:481-486); page not given (:493); no entry for the claim; supported but no pages / empty quote / quote not found; otherwise model. A repeated claim id: the last one wins (:487) | :154-175, :188 | T8 cases "no_tool_before_page_check" :233 and "duplicate_id_last_wins" :244 |
| F3 | The exit rule checks the returned model of every call really made (proxy records), not the record's verifier field, so an exact refusal (which runs no check) is not an error | :356, :395-396 | T22 :545 (refusal → 0), T11d :342 |
| F4 | A Part 1 item keeps its record's exact `status`, `check_status` and `stop_reason` (for example "failed:max_tokens"); any status other than "ok" gives exit 1 | :317-320, :393 | T11b :312, T22 cases :564 |

## Review fixes (R1-R3)
| Fix | What changed and why | Code | Test |
|---|---|---|---|
| R1 | Each Part 2 cell also reports `planned` (= 3) and `no_result` (= planned − n), so a cell with fewer results is visible on screen; n keeps its meaning | :414-415, :449 | T5 :155 (all 12 cells planned 3, no_result 0), T21 :515, T11c :324 |
| R2 | Three more run tests: Part 1 answer cut off; Part 2 check cut off; Part 1 exact refusal | none (tests only) | T11b :312, T11c :324, T11d :342 |
| R3 | Removed an unused constant `KNOWN_PAGE` | (removed) | none |

## Facts from the Part A survey (files at 0c47001; read-only)
- `pageindex/pi_agent.py`
  - `format_page_blocks` :96-101, `split_claims` :411-420, `VERIFY_PROMPT` :382-398, `FAIL` :518.
  - `verify_with_usage` :449-509 reads only `verifier_model`, `verifier_max_tokens`, `verifier_effort` and `verifier_timeout_s` (:461-467).
  - It returns early with no model call when there are no claims (:452-453).
  - It raises `_VerifierStopError` on max_tokens, refusal or context overflow (:472-480).
- Code rules on top of the model's verdict, in order:
  1. No tool_use block or a non-dict input → every claim "unsupported" (:481-486).
  2. Cited page not given (:493-494).
  3. No entry for the claim → "unsupported" (:490-491).
  4. Raw "supported" with no cited pages, an empty quote, or a quote whose first 80 normalised characters are not on the cited pages (:495-507).
- `verify_and_repair` :521-685 calls `verify_with_usage` as a module global (:553) and returns only the last round's verdicts. answer.py does not store them (`_make_record` :82-118).
- `eval/s11/answer.py`
  - `run_wd_answer` :343-368, `answer_from_pages` :184-312.
  - The Azure clients are looked up at call time (:203, :254).
  - `answer_pre_repair` is "" when the first answer fails (:233).
- `pageindex/azure_messages.py`
  - `azure_answer_client` :608-629.
  - Reply blocks: `TextBlock` :63-66, `ToolUseBlock` :69-75.
  - Each try is reserved and settled before the next one (:480-590). `except Exception` at :538 does not catch Ctrl-C.
- `pageindex/pi_common.py`: Settings refuses `verifier_effort` "medium" with `answer_provider` "azure_openai" (:128-131). Settings has no `model_config`, so no validation on assignment.
- Pydantic 2.13.5 (`pydantic/version.py:11`): `model_copy(update=...)` does not validate (`main.py:405`, :412-425).
- `eval/s11/s11g_canary.py`: `build_wd_pages` :305-309, `WD_FACTS` :153-156, `WD_ITEMS` :157-160, `scrub` :176, `_secrets` :185, `check_settings` :216, `check_module_identity` :224, `_RecordingUsageLogger` :243, `ClientCapture` :256-284, `_refuse_unless_real` :575, `_new_folder` :584, path constants :97-106.
- `eval/s11/ledger.py`: `write_once_json` :105, `paid_lock` :70-71, `default_s11_paths` :60.
- The shared test fakes live in `tests/test_s11g_azure_messages.py` (:29-111).
- Both replaced functions are looked up at call time, so the capture sees every answer and check call. `check_module_identity` guards against a second copy of either module.
- One reservation is open at a time.
  - Estimate for a 116-page answer call: about USD 0.081 (about 67,700 input tokens × 0.25/1M + 32,000 max output tokens × 2.00/1M).
  - Estimate for a 116-page check call: about USD 0.049.
  - Both are estimates from `pageindex/pi_prices_s11g.yaml`, without the rules text length.

## Differences between the prompt and the code
| Id | Prompt | Code (file:line) | Effect |
|---|---|---|---|
| D1 | S11G2-03 lists four code rules | pi_agent.py:481-494 has three more (no tool call, no entry, page check first) | included in `rejected_by` (F2) |
| D2 | S11G2-03 "first answer" | answer.py:233 sets `answer_pre_repair` to "" if the first answer fails | answer_1 and answer_2 come from the proxy texts (same `_text_of` source) |
| D3 | S11G2-04 "exactly as answer.py builds it" | answer.py:256 passes `sdk_client`, which is None in a real run | the probe passes None |
| D4 | CONTEXT: fakes in test_s11g_canary.py | defined in test_s11g_azure_messages.py:29-111, re-imported at test_s11g_canary.py:21 | imported from test_s11g_azure_messages |
| D5 | none | s11g_canary.py:225-226 cites pi_agent.py:700/729; the imports are at :703/:732 | cosmetic; not changed (read-only file) |

## Test counts (from Hariom's output, 27 Dec 2026, Windows, fake mode)
| Run | Passed | Skipped | Failed |
|---|---|---|---|
| short tests, first version | 164 | 0 | 0 |
| short tests after R1-R3 | 167 | 0 | 0 |
| full suite before commit 593f5c3 (1365.75 s) | 3409 | 4 | 0 |
| the two smaller suites | 20 and 1 | — | 0 |
| full suite before this branch (becdbbc, same files as main 0c47001) | 3353 | 4 | 0 |

New tests: 3409 − 3353 = 56. The real ledger file kept the same size and time across the first short test run, and no check_probe folder existed (Hariom's check).

## How the result will be read, fixed before the run
| What we see | What it means | Next |
|---|---|---|
| True sentence accepted with 1 or 8 pages, rejected at least 2 of 3 times with 116 pages (effort low) | document size is the likely cause | new decision on how WD answers are checked |
| Same, but effort medium accepts it at least 2 of 3 times with 116 pages and rejects the false sentence 3 of 3 times | low effort is the likely cause | propose a change of checker effort |
| True sentence rejected at least 2 of 3 times even with 1 page (effort low) | size is not the cause: the checker or its quote rule fails anyway | read the raw verdicts and quotes, new decision |
| Raw verdict "supported", but a code rule rejects the quote | the quote rule is the likely cause | read the quotes, new decision |
| False sentence accepted in any cell | the checker is too lenient in that setting | that setting is ruled out |
| True sentence accepted everywhere, but Part 1 still fails | the answers are the likely problem (format, page or wording) | read the Part 1 texts |
| Nothing fails | the canary failure was not repeated | report the counts, decide on more repeats |
| Any other pattern | no clear cause | report the counts, draw no conclusion |

- Three repeats per cell only describe what happened. They prove no rate.
- The result changes no setting by itself. Any change to the checker or its effort needs its own decision.
- Part 1 is read per item:
  - Did the rewritten answer repeat the first one?
  - Which rule (`rejected_by`) failed each round: the model's own verdict or a code rule?
  - Was the known page cited in answer_1, answer_2 and the final answer?
- Part 2 is read per cell: planned, n, no_result, verdict counts, accepted, rejected_by counts. A false sentence that is accepted, or a true sentence that is rejected, is reported as a count, not as a percentage.
- No statistics and no conclusion text are computed by the probe.

## Where it fails / what broke
- No real run yet, so the cause is still unknown.
- One invented fact and three repeats per cell only describe. They prove no rate.
- Invented filler may be easier or harder for the checker than a real guideline, in ways nobody knows.
- In the canary, 116 invented pages were about 36,300 tokens per checker call (36,293 and 36,297). A real document may be larger.
- The checker is the same model as the generator (gpt-5-mini).
- Ctrl-C during a paid call can leave one open reservation in the S11-G ledger (azure_messages.py:538 catches `Exception` only). Later runs count it as committed.
- The first version of the summary hid failed Part 2 calls behind a smaller n. The review found it and R1 fixed it. No test failed in any run above.

## Left for later
- The real probe run (one run, stop at USD 1, after Hariom's explicit yes).
- Any decision on the checker (effort, prompt, or keeping it as is).
- The S11-G registration.

## SELF-AUDIT
1. **Asked vs done:**
   - Part A survey: done.
   - Part B code and tests: done (593f5c3).
   - Plan fixes F1-F4: done.
   - Review fixes R1-R3: done.
   - Part C report: done (this file).
   - PR: commands given; run by Hariom.
2. **Decisions made by the coder:**
   - The canary's `ClientCapture` is reused for the test hooks, rather than a new client wrapper.
   - `rejected_by` is decided during the run from the in-memory pages, rather than from reason strings.
   - answer_1 and answer_2 come from the proxy texts.
   - A Part 2 checker stop keeps its own status, for example "failed:verifier_max_tokens".
   - `--real` is the only option.
3. **Deviations:** none.
4. **How it was implemented:** see "What was built".
5. **Checks with real output:** see "Test counts".
6. **Frozen items untouched:** pageindex/ (all files), eval/s11/answer.py, eval/s11/s11g_canary.py, eval/s11/ledger.py, every existing test, tests/conftest.py, tests/_netguard.py, tests/_s11_leakcheck.py, llm/, eval/s10/, docs/, report.pdf, the answer rules file, the golden file, the manifests.
7. **Holdouts, sealed files, keys and data\:** not opened, listed, searched or hashed. Tests write only to tmp_path.
8. **Safety:**
   - The coder made no git writes and ran no commands.
   - Nothing was written outside the repo.
   - No AI attribution anywhere.
   - No guard or permission blocked anything.
9. **Paid/external calls:** 0.
10. **Not checked / assumed:**
    - The reservation figures leave out the rules text length.
    - KeyboardInterrupt passing through httpx's MockTransport was shown by the test passing, not by reading httpx.
11. **Errors, retries, tool calls:**
    - Read-only file reads and searches on repo files and installed openai/pydantic.
    - Writes only to the three allowed files.
    - No errors.
    - Hariom ran every test, git and gh command.
12. **Risks for later steps:**
    - 429s are possible near 250,000 tokens per minute in Part 1 (the adapter waits and retries).
    - The open-reservation risk on Ctrl-C.
    - The real run needs Hariom's explicit yes.
