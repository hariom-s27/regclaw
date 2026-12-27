# S11G4 report: quote check with outer marks, and saved check rounds

Branch `s11g/quote-check`, from main 2bee6a6. Commits: Part B 7d0c05f, Part C
88b5904, Part D (this report). All run results are labelled "provisional (GPT)".

## PLAIN SUMMARY

1. The shared citation check now accepts a right-page quote wrapped in quotation
   marks. Meaning changes, wrong pages and quotes joined with "..." stay rejected.
2. Every check round is saved in the answer record as `checks` (17th field, for PI,
   HY and WD). It never reaches grading, judge inputs, metrics or the screen.
3. Offline replay of the finished provisional (GPT) dev probe run: 3 quotes newly
   accepted, 0 newly rejected, all 37 old decisions reproduced, exit 0. These are
   the numbers fixed before the run.
4. Tests: Part B targeted 303 passed; Part C targeted 466 passed; Windows full
   suite 3597 passed, 4 skipped, 0 failed.
5. 0 paid calls. Wrong page numbers are kept and reported (decided). Left for
   later: call pacing before the golden runs, the 80-character limit, and two older
   checker problems that must be decided before the registered arm runs.

## SELF-AUDIT

1. **Asked vs done**
   - Part A survey and facts: done (section "Part A facts").
   - Part B quote rule, replay and tests: done (7d0c05f; replay as expected).
   - Part C saved check rounds and tests: done (88b5904; tests passed).
   - Part D ADR 0031, README row, this report and the PR commands: done.
2. **Decisions I made myself**
   - Replay stderr shows only "REFUSED: <check name>".
   - The replay rejects items whose kind, block and fix fit none of the four page
     sets (exit 2).
   - A small helper `cli_json_view`, so the --json rule can be tested without the
     frozen rules file (approved in review).
   - Extra tests beyond the plan: a comma at the start is not cleaned, a Unicode
     digit in --run is rejected, and the invented run's preconditions are checked.
3. **Deviations:** no deviations. One test was fixed by ruling: T16d case (b) runs
   through `verify_with_usage` and `_check_round`, because the repair message needs
   a reason (see "Left for later").
4. **How I implemented it**
   - `pageindex/pi_agent.py`:
     - the quote rule: `quote_check`, `_fold_quote_text`, `_clean_folded_quote`,
       `_QUOTE_FOLD`, `QUOTE_PREFIX_CHARS`, and the quote branch of
       `verify_with_usage`;
     - saved rounds: `_check_round`, and `checks` in all six returns of
       `verify_and_repair`, in `answer_question` and in `_failed`;
     - `cli_json_view`.
   - `eval/s11/answer.py`: `RESULT_KEYS` (17 names), `_make_record(checks=...)` and
     its three callers.
   - `eval/s11/driver.py`: `"checks": []` in the infra_twice record.
   - `eval/s11/s11g_quote_replay.py`: the offline replay (new).
   - Tests:
     - `tests/test_s11g_quote_rule.py` (new);
     - `tests/test_s11g_saved_checks.py` (new);
     - `tests/test_s11b2_answer.py` (key list and function name only).
5. **Checks with real output** (from Hariom's output)
   - Part B targeted run: 303 passed, 0 failed, 0 skipped, 10414.22 s. The laptop
     probably slept; this is not proven.
   - `tests/test_s11g_quote_rule.py` alone: 67 passed in 18.26 s.
   - Replay: see "Replay numbers".
   - Part C targeted run: 466 passed, 0 failed, 0 skipped, 188.76 s.
   - Windows full suite after Part C: 3597 passed, 4 skipped, 0 failed, 1 warning,
     1200.13 s. 3507 + 67 + 23 = 3597.
6. **Frozen items untouched:**
   - the answer rules file, the frozen golden file and all manifests;
   - the prompts folder and the specs folder;
   - ADR 0030 and report.pdf;
   - the two finished probes, `eval/s11/s11g_check_probe.py` and
     `eval/s11/s11g_dev_probe.py`.
7. **Holdouts, sealed files, test items, keys and data:** not opened. The tests
   never read the PDF, the golden file or the rules file. The replay reads only the
   saved run file and the PDF, at run time, on Hariom's laptop.
8. **Safety:**
   - Hariom ran every test, replay and git command.
   - Nothing was written outside the repo, and there is no AI attribution.
   - No guard or permission block was met.
9. **Paid/external calls:** 0.
10. **Not checked / assumed**
    - The expected replay numbers were counted from the saved run during review,
      before the replay. They matched exactly.
    - No code file pins a sha of the changed files. The manifests were not opened,
      so this rests on the code alone.
    - CI on Linux is checked after the push.
11. **Errors, retries, commands and tool-call types**
    - One test comparison was fixed before handover (`str.maketrans` keeps string
      values).
    - One test was fixed after review (T16d case (b)).
    - Tool calls: Read, Grep, Edit and Write on repo files, and one
      `Get-ChildItem -Name` on two manifest folders (names only).
12. **Risks for later steps + what is needed from Hariom:** the "Left for later"
    items, above all the two older checker problems, before the registered arm
    runs.

## Decision → file:line → test

| Decision | File:line | Test |
|---|---|---|
| S11G4-01 wrong pages unchanged | no code change | `test_wrapped_quote_on_wrong_page_is_rejected` |
| S11G4-02/-03/-05, NEW a: quote rule | `pageindex/pi_agent.py:434-473`, `:548` | `test_wrapped_quote_on_right_page_is_accepted_unchanged`, `test_marks_only_quote_is_treated_as_missing`, `test_fold_marks_and_dashes_both_ways`, `test_fold_table_is_exactly_the_sixteen_characters`, `test_no_wider_unicode_normalisation`, `test_full_stop_is_never_cleaned`, `test_comma_at_start_is_not_cleaned`, `test_never_newly_rejected_long_quote_starting_with_a_real_mark` |
| S11G4-04 "..." rejected | `pageindex/pi_agent.py:457` | `test_changed_or_joined_quote_is_rejected` |
| S11G4-06 80 characters | `pageindex/pi_agent.py:434` | `test_known_limit_only_first_80_characters_are_compared`, `test_known_limit_very_short_quote_passes` |
| S11G4-07, NEW b: saved checks | `pageindex/pi_agent.py:568`, `:626`, `:631`, six returns `:648-760`, `:878`, `:906`; `eval/s11/answer.py:54`, `:120`, `:249`, `:314`, `:418`; `eval/s11/driver.py:362` | `tests/test_s11g_saved_checks.py` T12–T17, T19 |
| D2: --json print | `pageindex/pi_agent.py:910`, `:937` | T18 |
| S11G4-08 one shared rule | `pageindex/pi_agent.py:548` | `test_same_verdict_through_anthropic_and_azure_fakes` |
| S11G4-09 repair message unchanged | not edited; `tests/test_s11g_answer_path.py:173`, `:239` still pass | — |
| S11G4-10, NEW c: replay | `eval/s11/s11g_quote_replay.py:56`, `:74`, `:145`, `:188`, `:192`, `:213` | `test_replay_*` (6 functions) |
| S11G4-11 process | Parts B, C and D one at a time | targeted runs, full suite, CI |
| NEW d: 17-key list | `tests/test_s11b2_answer.py:318`, `:352-370` | `test_shared_check_repair_drop_thinking_sum_and_exact_17_key_write_once_record` |
| NEW e: decision record | `docs/decisions/0031-quote-check-outer-marks.md` (names the two replaced bullets of ADR 0030; ADR 0030 not edited) | no test |

## Part A facts (at 2bee6a6)

- All CONTEXT facts were confirmed, with these additions:
  - `eval/s11/driver.py` imports `RESULT_KEYS` (:38) but uses it nowhere else.
  - The dev probe sends labelled pages for end-label items, but computed the
    saved page class on unlabelled pages (`eval/s11/s11g_dev_probe.py:613`).
  - `EXPECTED_PDF_SHA256` is a constant at `eval/s11/golden.py:32`.
- Every reader of the answer record takes named fields only, so none fails or
  passes on the new field: grading, judging, ragas inputs, metrics, cost, the
  adapter, the canary and the probes.
- The only screen leak was the `pi_agent.py --json` print. It is now closed.
- No code file pins a sha of the three changed modules. The driver records their
  shas at run time (`eval/s11/driver.py:407-420`).
- No existing test used a quote that the new second test could accept, so no
  expected value changed.
- Importing the replay runs `load_dotenv()` (`pageindex/pi_common.py:23`), as
  every S11 module does. The replay reads and prints no environment value
  (accepted, D1).

## Replay numbers (provisional (GPT), run 20261227T130949Z)

| Count | Expected (fixed before the run) | Seen |
|---|---|---|
| quotes | 37 | 37 |
| old_accepted | 18 | 18 |
| new_accepted | 21 | 21 |
| newly_accepted | 3 | 3 |
| newly_rejected | 0 | 0 |
| still_rejected | 16 | 16 |
| matches_saved | 37 | 37 |
| still rejected, not_found | 4 | 4 |
| still rejected, other_wrong | 12 | 12 |
| still rejected with "..." | 1 | 1 |
| longer than 80 characters | 3 | 3 |
| newly accepted ids | a_r1_dev-01 r1 c1; a_r2_dev-02 r1 c1, c2 | same |
| exit code | 0 | 0 |

The 16 still rejected:

- **14 cite a wrong page:**
  - 12 have the saved class `other_wrong`;
  - 2 have the saved class `not_found` and were identified by hand from the saved
    run. In both, quotation marks plus a comma stopped the page search.
  - 13 of the 14 are on invented facts. 1 is on a real question, in the repair
    round after a right page had been rejected.
- **The other 2 of the 4 `not_found`:** the quote joined with "...", and the quote
  with changed words.

## Differences (prompt vs code)

- **D1:** the replay's imports run `load_dotenv()`. Accepted as today's behaviour.
- **D2:** `pi_agent.py --json` would have printed `checks`. It now leaves it out.
- **D3:** the checker's reply can overwrite a claim's id, text or pages
  (`{**claim, **entry}` in `verify_with_usage`). Reported, not fixed. `checks`
  saves what the code acted on.
- **D4:** a marks-only quote that literally appears on the page is accepted by the
  exact test, because step 1 runs first.
- **D5:** the finished check probe's `rejected_by` would label a marks-only quote
  that is not on the page as `quote_not_found`, while the real reason is now
  "missing verbatim evidence quote". That module is unchanged.
- **D6:** `tests/test_tracing.py` and `tests/test_s11b1_ledger.py` were added to
  the targeted runs.

## Where it fails / what broke

- The replay uses the same data that showed the problem. It shows the rule works
  as designed, not how often it helps.
- Only 2 real answerable questions were in that run.
- Text after character 80 is not checked.
- Very short quotes pass.
- Quotes joined with "..." and quotes broken by a line-end hyphen still fail.
- The repair message can still contradict itself: it lists the checker's
  "supported" reason next to the code's rejection.
- The checker is the same model as the generator on the provisional arm.
- Wrong page numbers are kept and reported (14 of 37 quotes in the replayed run;
  see "Replay numbers").
- Nothing broke in the existing suite.
- The Part B targeted run took 10414.22 s, probably because the laptop slept (not
  proven). The same new test file alone took 18.26 s.

## Left for later

- Call pacing and connection retries, before the golden runs.
- Wrong refusals in 2 of the 12 first answers on invented text.
- The 80-character limit.
- A note in the registration of the provisional arm, and in the next addendum of
  the registered arm.
- Old line numbers in the comments of the two finished probes and in ADR 0030.
- **Older checker problem 1:** a checker reply without "reason" crashes the repair
  message (`pageindex/pi_agent.py:680` reads `v['reason']` directly).
- **Older checker problem 2 (D3):** a checker reply can overwrite a claim's id,
  text or pages.
- Both older problems are blocked by the strict schema on Azure, and both must be
  decided before the registered arm runs.
