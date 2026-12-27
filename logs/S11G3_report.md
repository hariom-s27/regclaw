# S11G3 report: S11-G dev probe (diagnosis only)

Label: provisional (GPT). Branch s11g/dev-probe. Code commit 935f28c (2 files, 1645 insertions: 750 + 895 lines; source: Hariom's message).

## PLAIN SUMMARY
1. S11G3 adds a diagnosis-only command for the provisional (GPT) arm S11-G. It looks at why answers cite the wrong page.
2. It runs 27 items. Block A: 3 dev questions and 2 placed facts on the real guideline pages. Block B: 2 invented facts, each with one of two trial fixes (an end label on each page, or a page hint in the repair message).
3. Code gives each claim a page class, each item an outcome, and each cell a count. It draws no conclusion and changes no setting, prompt, rule or checker.
4. 98 new offline tests. Windows full suite: 3506 passed, 1 known flaky failure that passed when run alone, 4 skipped.
5. No real run yet and 0 paid calls. The real run needs Hariom's explicit yes.

## What was built
- eval/s11/s11g_dev_probe.py (new, 750 lines): `python -m eval.s11.s11g_dev_probe --real`.
- tests/test_s11g_dev_probe.py (new, 895 lines): 36 test functions. 29 run once and 7 are parametrized with 69 cases, giving 98 cases.
- Order of a run:
  1. refuse (exit 2)
  2. paid lock (exit 3)
  3. input check (exit 4)
  4. write-once folder (exit 3)
  5. settings, prices, ledger with cap min(30, spent + 2)
  6. 27 items
  7. summary, then exit 0 or 1
- Each item goes through eval.s11.answer.run_wd_answer with out_dir=None and a fresh copy of the page dict.
- Both fixes exist only inside this command. Every replaced name is restored, also on errors.
- Reused without copying:
  - from eval/s11/s11g_canary.py: ClientCapture, cap_for, _new_folder, _fill_from_rows, _find_in_chain, scrub, build_wd_pages and others
  - from eval/s11/s11g_check_probe.py: TextCapture, claim_entries, _probe_secrets

## Decisions → code → tests (file:line at 935f28c)
Code lines are in eval/s11/s11g_dev_probe.py. Tests are in tests/test_s11g_dev_probe.py (test name, then the line where it starts).

| Id | Decision | Code | Tests |
|---|---|---|---|
| S11G3-01 | test before the S11-G freeze; diagnosis only: no change to any setting, prompt, rule, checker, answer code, canary or earlier probe | whole module; docstring :1-35 | d22 (:781) |
| S11G3-02 | Block A, real guideline: 3 dev questions and 2 placed facts, 3 repeats = 15 answers | :355-361, :607-612, :618-652 | d7 (:302), d18c (:717) |
| S11G3-03 | Block B: 2 canary facts x 3 repeats x 2 fixes = 12 answers on the invented document (see Df5) | :362-366, :607-615, :633-648 | d7 (:302), d9 (:375), d10 (:403), d17 (:681) |
| S11G3-04 | F1 end label and F2 page hint, Block B only, never together | :112-113, :251-258, :309-347 | d9 (:375), d9b (:394), d10 (:403), d11 (:458), d11b (:483) |
| S11G3-05 | both fixes exist only inside the new command; the wrapper is always removed | :320-347, :642-648 | d11b (:483), d22 (:781), d23b (:808) |
| S11G3-06 | settings unchanged: answer effort "medium", checker effort "low", one repair round | :599-600, :659-673 | d22 (:781) |
| S11G3-07 | page class for every claim of every check round; per-item computed fields | :265-306, :401-446, :472-477 | d12 (:524), d13 (:572), d13b (:584), d13c (:613) |
| S11G3-08 | reading rules fixed before any real run | this report | none (no code) |
| S11G3-09 | no effort.json; the run does not count for the later effort choice | docstring :22-23; no write of effort.json anywhere in the module | d7 (:302, assertion at :345) |
| S11G3-10 | command, --real only, refusals, lock, input check, folder, settings, imports, what is saved, what is printed | :56-96, :590-605, :210-247, :552-569, :698-723 | d1-d4 (:186-207), d5 (:245), d6 (:267), d8 (:349), d24 (:823), d25 (:849) |
| S11G3-11 | USD 2 stop: cap min(30, spent + 2); a failed item is recorded and the next one runs; a cap refusal or model change ends the run; item files are write-once; summary; exit rule; printed lines | :486-507, :511-569, :602-604, :626-693 | d19 (:729), d20 (:742), d20b (:765), d21 (:770), d23 (:796), d26 (:860), d27 (:883) |
| S11G3-12 | quotation marks are only counted (class quote_marks, read by hand), never accepted | :114, :283-287 | d12 (:524) |
| S11G3-13 | plan gates, Windows full suite, CI, review before merge | process | none (no code) |
| NEW a | order of the 27 answers: mixed, repeat by repeat, so an early stop hits every cell about equally; item ids a_r{r}_dev-0X, a_r{r}_fact_{q}, b_r{r}_endlabel_{q}, b_r{r}_pagehint_{q} | :357-366 | d7 (:302) |
| NEW b | page classes: first match wins, on the unlabelled in-memory pages | :265-306, :610-615 | d12 (:524) |
| NEW c | lost_refused = wrong_first when repaired and refusal are both true, else 0 | :426 | d14 (:645) |
| NEW d | extra outcome wrong_page_not_lost (wrong_first > 0), with its own Block A reading rule | :440-441 | d13 (:572), d14 (:645) |
| NEW e | fact_kept: a claim whose cited pages are exactly [known_page] | :401-408, :429-430 | d13c (:613), d15 (:660) |
| NEW f | the F2 hint replaces the reason; verdicts, texts, pages and evidence are never changed | :113, :256-258, :334-338 | d10 (:403), d11 (:458) |
| NEW g | placing the facts in memory: middle of the page, next page if short, one page each | :180-207, :616-620 | d18 (:694), d18b (:710), d18c (:717) |
| NEW h | Block B is compared with 0 of 6 kept on 27 Dec 2026 (not a same-day comparison) | this report | none (no code) |
| NEW i | input check after the lock and before any folder, reservation or call; exit 4; only the check name printed | :127-157, :210-247, :595-598, :711-713 | d5 (:245), d5b (:257) |
| Q1 | read_by_hand also covers a claim of class "right" with a final verdict in FAIL in any round | :431-433 | d13 (:572), d16 (:669) |
| Q2 | a target page that already holds a fact moves to the next higher eligible page | :190-191 | d18b (:710) |
| Q3 | quote marks and whitespace stripped together from both ends; nothing left → not_found, before the comparison | :283-285 | d12 (:524) |
| Q4 | a page of 400+ characters with no whitespace at or after its middle → exit 4, facts_placed | :196-198 | d5 (:245) |
| Q5 | cell outcome counts cover all 3 planned items | :530, :538 | d7 (:302) |
| P1 | any Exception in a check → InputCheckFailed(check name), no message and no chained error; a page loader error counts as page_count; BaseException is not caught | :140-152, :237-244 | d5 (:245), d5b (:257) |
| P2 | 7 extra tests | test file | d5 (:245), d12 (:524), d14 (:645), d16 (:669), d17 (:681, two cases), d18b (:710) |
| P3 | Df1 stated under "Where it fails" | this report | none (no code) |

## Facts from the Part A survey (read-only, files at 23eb198)
- Every CONTEXT fact was confirmed at the stated file:line, with two exceptions (Df3):
  - load_frozen_golden returns 5 keys: schema, pdf_sha256, page_convention, test and dev.
  - The raw tool input that TextCapture sees comes from RecordingClient.
- Both fixes can be done without editing another file. verify_and_repair looks up verify_with_usage as a module global (pageindex/pi_agent.py:553). So an outer wrapper installed after TextCapture changes the repair message (:606-610), while TextCapture keeps a deep copy of the original reasons (eval/s11/s11g_check_probe.py:265).
- What can be imported from s11g_check_probe.py:
  - as they are: TextCapture, claim_entries, _probe_secrets
  - tied to that probe's own item fields: _base_item, _run_one and its exit code
- Effect of the F1 end label:
  - The label "=== End of PDF page {n} ===" does not contain "=== PDF page ", so the start-label count of format_page_blocks is unchanged.
  - split_claims reads the answer text only, so it is unaffected.
  - The code rule (pageindex/pi_agent.py:504-507) is affected only for a quote that crosses two cited pages (Df1).
- load_frozen_golden normally raises GoldenValidationError (a ValueError). A broken manifest file could raise another error type: eval/s11/golden.py:646-647 reads the manifest outside any try block, so an OSError, a JSON error or a KeyError there would not be a GoldenValidationError. The input check catches those too (P1), and it never prints or keeps an error message, so no error text can reach the screen or a file.
- Every combination of verdict, quote and cited pages gets exactly one page class and one outcome, because both lists are first-match.
- ExpectedModelMismatchError is a subclass of ModelVersionChangedError (pageindex/pi_client.py:101).
- Reservation per call on the real 116 pages, a Part A estimate assuming 3 to 4.5 characters per token:
  - about USD 0.082-0.091 for an answer call
  - about USD 0.050-0.059 for a check call
  - For comparison, logs/S11G2_report.md:96-97 gives 0.081 / 0.049 on invented text.
  - Basis: reservation = input characters / 3 + max_tokens (answer 32,000, checker 16,000), at the gpt-5-mini prices in pageindex/pi_prices_s11g.yaml.
  - Only one call is reserved at a time, so the cap refuses a call only when less than its reservation remains. Whether all 27 items fit under the USD 2 stop depends on real token use, which is not known before the run.

## Reading rules, fixed before the run (S11G3-08, word for word)
Three repeats only describe what happened; they prove no rate. The result never changes a setting by itself; Hariom decides.

Block A:

| Result | Meaning | Next |
|---|---|---|
| lost ≥ 1 in dev-01 or dev-02 | the problem is real on the guideline | fix table before the freeze, with "keep and report" as an option |
| lost = 0 in dev-01 and dev-02, lost ≥ 1 in the facts | page citing is fragile, weaker evidence | same fix table |
| lost = 0 in both, but outcome wrong_page_not_lost at least once | wrong pages happen; the repair fixed or removed them | read these answers by hand; if the fact is gone from the final answer, treat it as lost; otherwise report the counts |
| no wrong page in dev-01, dev-02 or the facts, all planned items have a result | not seen here; the random text was the likely cause | close the question with counts |
| more than half of all wrong pages are minus_11 | the model probably reads printed page numbers | clearer page labels lead the fix table |
| outcome read_by_hand (for example: quote not found, or the checker itself rejected a sentence with the right page) | code can't tell | read by hand, report separately |
| dev-03 is not refused in any repeat, or an answerable question or a fact question is refused without a wrong page first | a different problem | its own open problem |
| items without a result, or any other pattern | a loss that was found still counts, but "not seen" can't be claimed | report counts; no rerun without a new yes |

Block B (compared with 0 of 6 kept on 27 Dec 2026, same text, code, settings and model name; not a same-day comparison, NEW h):

| Result | Meaning | Next |
|---|---|---|
| fact_kept in at least 5 of the 6 answers of a fix | that fix works on the invented text | it may enter the fix table |
| fact_kept in fewer than 5 of 6 | that fix does not work well enough | it does not enter the table as a solution |
| Block A shows a loss and a fix works | a fix is worth deciding | fix table; the chosen fix is confirmed on the dev questions before the freeze, with its own spend yes |
| Block A shows a loss and no fix works | a real weakness of this system with this model | keep it and report it |
| Block A shows no loss | no fix is needed | no fix is adopted, even if one works |
| fewer than 6 results for a fix | not enough answers | no "works" claim unless 5 are already kept |

### Definitions, as the code computes them
- **Page class** of a claim (:265-306). The first match wins, and the page texts are the unlabelled in-memory pages of the item's document.
  1. not_a_fact: the final verdict is "no_factual_content".
  2. no_citation: the claim cites no page.
  3. invalid_page: a cited page is not among the document's pages.
  4. no_quote: the quote is missing or blank.
  5. right: the first 80 normalised characters of the quote are in the joined cited pages (the code rule's test).
  6. not_found: nothing is left after quote marks and whitespace are stripped from both ends of the normalised quote (Q3).
  7. quote_marks: that stripped quote passes the test of step 5.
  8. not_found: the first 80 characters of the stripped quote are fewer than 20.
  9. Otherwise those characters are searched on each single page; "held" is every page that contains them. If no page does, the first neighbouring pair (joined with one space) that contains them is held. Then:
     - page_break: held came from a pair, and one of the two pages is cited.
     - minus_11: some held page h has h − 11 among the cited pages.
     - other_wrong: held is not empty.
     - not_found: held is empty.
- **Wrong page:** page class minus_11 or other_wrong (:124).
- **wrong_first:** the number of wrong-page claims in check round 1, if that round finished (:420, :423).
- **lost_deleted:** in the last check round, if that round finished, the number of wrong-page claims whose text is in dropped_sentences (:421, :424-425). The code does not go back to an earlier round.
- **lost_refused** (NEW c): wrong_first if repaired and refusal are both true, otherwise 0 (:426).
- **lost:** lost_deleted + lost_refused (:427-428).
- **fact_kept** (fact items in Block A and Block B; null for dev items; :401-408):
  - true if the final answer has a claim whose cited pages are exactly [known_page], and whose text without its citations contains, as a whole word and case-insensitive, "blue" (question 1) or "nine" or "9" (question 2)
  - false otherwise
  - null when there is no final answer
  - known_page is the page where the fact was really placed in Block A (:616, :620), and the canary page (37 or 88) in Block B.
- **gold_page_cited** (dev-01 and dev-02 only, null otherwise): for answer_1, answer_2 and final_answer, whether any cited page is in the union of the gold page sets (:414-419).
- **Outcome** of an item (:431-446). The first match wins:
  1. failed: status is not "ok". Items not run after an early end are "not_run", so they are "failed" too.
  2. lost: lost > 0.
  3. refused: refusal is true.
  4. wrong_page_not_lost: wrong_first > 0 (NEW d).
  5. read_by_hand: any of these:
     - in any round, a claim has class no_quote, not_found, page_break, quote_marks, invalid_page or no_citation
     - in any round, a claim has class right but a final verdict in pi_agent.FAIL (Q1)
     - dropped_sentences is not empty
     - fact_kept is false
  6. clean: none of the above.
- **Cell summary** (:524-545), for 9 cells, holds only counts, with no percentages, statistics or conclusion text:
  - planned (3), n (items with status "ok"), no_result (planned − n)
  - outcome counts over all 3 planned items (Q5)
  - the sums of wrong_first, lost_deleted and lost_refused
  - the page-class counts of round 1
  - the fact_kept count (null for the dev cells)

## Differences between the prompt and the code
| Id | Prompt | Code (file:line) | Effect |
|---|---|---|---|
| Df1 | S11G3-04 F1: "nothing else changes" | answer.py passes the same page dict to the answer request, the checker and the code rule | a correct quote that crosses two cited pages is rejected, because the end label stands between them (test d17, item b_r2_endlabel_1) |
| Df2 | CONTEXT: S11G2 cited "27 for 37" | 37 − 27 = 10, not 11 | such a citation counts as other_wrong, not minus_11 |
| Df3 | CONTEXT: load_frozen_golden returns "pdf_sha256", "test" and "dev"; TextCapture's wrapper sees the raw tool input | it returns 5 keys; the raw input comes from RecordingClient | none on the code |
| Df4 | S11G3-10: input check "after the lock and before any folder" | the paid lock is taken first (:595) | the lock file exists even after an exit 4 |
| Df5 | the prompt lists S11G3-03 with S11G3-13 under "Process" | the code runs Block B as items b_r{r}_endlabel_{q} and b_r{r}_pagehint_{q} (:362-366) | wrong label in the prompt; S11G3-03 is Block B |
| Q1 | outcome read_by_hand lists six classes, dropped sentences and fact_kept false | :432 also counts a "right" claim with a FAIL verdict | approved by Hariom (Q1) |

## Test counts (Hariom's output, 27 Dec 2026, Windows, fake mode)
| Run | Passed | Failed | Skipped | Time |
|---|---|---|---|---|
| targeted run (7 test files) | 274 | 0 | 0 | 107.03 s |
| full suite, main set | 3506 | 1 | 4 | 1137.80 s (1 warning) |
| the two small sets before it | 20 and 1 | 0 | 0 | — |
| tests/test_s10b2h_retest_a3.py::test_http_security_and_page, run alone afterwards | 1 | 0 | 0 | 38.19 s |

- The one failure was tests/test_s10b2h_retest_a3.py::test_http_security_and_page with WinError 10053. That test is known to be flaky, and it passed when run alone.
- Check: 3409 before (CONTEXT; logs/S11G2_report.md:114) + 98 new = 3507 = 3506 passed + 1 failed.

## Where it fails / what broke
- No real run yet, so nothing is known about the real arm.
- Only 2 dev questions have a page. Three repeats describe what happened and prove no rate.
- The facts placed in the real text are easy to notice.
- Block B has no same-day answers without a fix. It is compared with 0 of 6 kept on 27 Dec 2026.
- The invented text may be easier or harder for the model than a guideline.
- The checker is the same model as the generator (gpt-5-mini).
- A quote broken by a line-end hyphen in the PDF text counts as not found.
- Df1 (P3): with fix 1, a correct quote that crosses two cited pages is rejected, because the end label stands between them.
- A quote that differs from the PDF text in its apostrophes, or that is cut with "...", can count as not_found. It is then read by hand.
- Only the first 80 characters of the quote are compared, and only the first matching neighbouring pair is held for a cross-page quote.
- minus_11 assumes the fixed offset of 11 between physical and printed page numbers. Any other offset counts as other_wrong (Df2).
- The F2 hint is computed by code from the in-memory pages. The real system has no such hint, so a good F2 result shows where the problem is, not a fix that is ready to use.
- Ctrl-C during a paid call can leave one open reservation in the S11-G ledger (logs/S11G2_report.md:147).
- The lock file exists after an exit 4 (Df4).
- In the Windows full suite, test_http_security_and_page failed with WinError 10053. It is known to be flaky, and it passed when run alone (1 passed, 38.19 s). No new test failed.

## Left for later
- The real run.
- Any decision on a fix.
- PR-108 (a quote wrapped in quotation marks fails the code rule).
- The S11-G registration.

## SELF-AUDIT
This audit covers the session that wrote the code and this report.

1. **Asked vs done:**
   - Part A survey: done (facts above).
   - Part B code and tests: done (commit 935f28c; source: Hariom's message).
   - Part C report: done (this file).
   - Full suite at the final commit, push and PR: not done yet. The commands go to Hariom, and the gh pr create command comes after the final full-suite result.
2. **Decisions I made myself:**
   - Item records carry cell and q_no; Block B items carry known_page 37 or 88.
   - pagehint_rounds is saved for pagehint items only; other items have null.
   - The settings block of the output records both fix texts.
   - Cell counts list only the values that occur, in a fixed order.
   - F2 counts its own rounds.
   - page_length is the stripped length of the used page before the fact is placed.
   - Rejected option: copying helpers instead of importing them (the prompt forbids it).
3. **Deviations:** none. Two counts were misstated during the step and corrected before this report: 23 test functions instead of 36, and 751 module lines instead of 750.
4. **How I implemented it:**
   - eval/s11/s11g_dev_probe.py (command), with main functions load_inputs, place_facts, endlabel_pages, PageHint, page_class, compute_fields, cell_summary, run_dev_probe and main
   - tests/test_s11g_dev_probe.py (98 offline cases)
   - logs/S11G3_report.md (this file)
5. **Checks with real output:** see "Test counts" (Hariom's output).
6. **Frozen items untouched:** pageindex/ (all files), every existing file in eval/s11/ and tests/, tests/conftest.py, llm/, eval/s10/, docs/, report.pdf, the answer rules file, the golden file, the manifests.
7. **Holdouts, sealed files, test items, keys and data\ not opened:**
   - Not opened, listed, searched or hashed: the golden file, eval/s11/prompts/, manifest contents, specs/, .env, data\.
   - Tests use an invented golden dict with a marker word and invented pages, and write only to tmp_path.
8. **Safety:**
   - I made no git writes or runs and ran no command.
   - Nothing was written outside the repo.
   - No AI attribution anywhere.
   - No guard or permission blocked anything.
   - I did not read the session transcript, as Hariom ruled.
   - A second session, opened by mistake during Part C, looked for the prompt file with file-name searches in the whole repo and outside it, and ran git log once. This is against the rules. By its own account, relayed by Hariom, it opened no file in the protected folders and printed one directory name from inside the data folder. It was stopped, and its results were not used here.
9. **Paid/external calls:** 0.
10. **Not checked / assumed:**
    - The real-call cost is an estimate (3 to 4.5 characters per token) and could be off if the real text tokenizes differently.
    - How the real guideline text behaves under the quote match is unknown until the run.
    - The git state (branch, commit, line counts) comes from Hariom's messages, not from a command of mine.
11. **Errors, retries, and every command and tool-call type I used:**
    - Read and Grep on repo files; Grep on pageindex/pi_client.py.
    - Write and Edit only on the three allowed files.
    - No shell, git, python or pytest.
    - Hariom ran every test, git and gh command.
    - No errors.
12. **Risks for later steps + what I need from Hariom:**
    - Hariom's explicit yes for the real run (one run, USD 2 stop).
    - 429s are possible on 116-page calls (the adapter waits and retries).
    - Df1 makes fix 1 look worse on cross-page quotes.
    - The open-reservation risk on Ctrl-C.
