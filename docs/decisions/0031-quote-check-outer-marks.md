---
status: accepted
date: 2026-12-27
conflict-id: none (implementation rule, design unchanged)
evidence: offline tests on fakes; one offline replay of a finished provisional (GPT) dev probe run
---
# 0031: Quote check accepts outer quotation marks; check rounds are saved

## Context and Problem Statement

All three S11 answer systems (PI, HY, WD) share one citation check and one repair
round. A checker model gives a verdict and a short quote for each sentence. For a
"supported" verdict, code then looks for the quote on the cited pages. If the quote
is not there, the verdict becomes `partially_supported`, the sentence goes to one
repair round, and if it fails again it is deleted.

In one provisional (GPT) dev probe run (27 answers), the checker gave 37 non-empty
quotes, all with the raw verdict "supported". The code accepted 18 and rejected 19:

- 3 were on the right page but wrapped in quotation marks; one of them also had a
  comma after the closing mark. In one item, the right page was cited, the wrapped
  quote was rejected, the repair moved the citation to a wrong page, and the whole
  answer was deleted.
- 14 cited a wrong page:
  - 12 have the saved page class `other_wrong`;
  - 2 have the saved class `not_found` and were identified by hand from the saved
    run. In both, quotation marks plus a comma stopped the page search.
  - 13 of the 14 are on invented facts. 1 is on a real question, in the repair
    round after a right page had been rejected.
- 1 joined two passages with "...".
- 1 changed the words.

The last two are the other 2 of the 4 quotes with the class `not_found`.

The saved answer record also held no verdicts, although the registration says
every verdict is saved.

## Decision Drivers

- One shared rule for every arm and every system; no switch and no setting.
- A quote that the old rule accepts must never be rejected by the new one.
- A changed meaning (a digit, a removed "not", a different word) stays rejected.
- The repair message and the wrong-page behaviour do not change.
- The saved check results stay in the saved record only. They never reach a
  grading sheet, a judge input, a metric or the screen.

## Considered Options

- A: keep the rule as it is.
- B: give a page hint or an end label in the shared prompt or the shared page text.
  These were tried only inside the dev probe: the page hint kept the fact in 4 of
  6 answers and the end label in 2 of 6. The bar fixed before that run was 5 of 6.
- C: accept outer quotation marks and fold typographic marks and dashes, with
  nothing else changed.
- D: split quotes joined with "..." and check each part.

## Decision Outcome

Chosen option: C.

- Option A can delete right answers.
- Option B changes the shared prompt or page text for every system and did not
  reach its bar.
- Option D accepts quotes the checker stitched together, which is weaker evidence.

The rule applies only where the old rule applied: verdict "supported", every cited
page given, at least one cited page, and a non-blank quote
(`pageindex/pi_agent.py:548`, `quote_check` at `:457`).

1. **Exact test (unchanged):** the first 80 characters of the normalised quote
   (whitespace collapsed, trimmed, lower-cased) appear in the normalised joined text
   of the cited pages. If so, the quote is accepted and the check stops.
2. **Fold (second test only, both sides):** the same normalisation, plus single
   characters mapped to one plain character:
   - curly, low and angle double marks become `"`;
   - curly and low single marks become `'`;
   - the hyphen, non-breaking hyphen, figure dash, en dash, em dash and minus sign
     become `-`.

   Nothing else changes: no other Unicode normalisation, and no change to digits,
   superscripts, ligatures or words (`_QUOTE_FOLD`, `:439`).
3. **Clean:** remove straight double marks, straight single marks and spaces from
   the start of the folded quote, and the same plus commas from the end
   (`_clean_folded_quote`, `:452`). A full stop, "..." and the single ellipsis
   character are never removed.
4. **Empty after cleaning:** if no letter or digit is left, the quote is treated as
   missing, with the existing reason "missing verbatim evidence quote".
5. **Cleaned test:** the first 80 characters of the cleaned quote appear in the
   folded cited text. If so, the quote is accepted and the verdict, reason and
   evidence stay exactly as the checker gave them. If not, it is rejected with the
   existing verdict and reason.

Quotes joined with "..." are not accepted by any new rule. Only the first 80
characters are compared, in both tests.

Every check round is also saved:

- `verify_and_repair` returns `checks`, one entry per round that ran, with its
  status (`"ok"` or the verifier-stop status).
- Each claim keeps six named fields: claim id, text, pages, verdict, evidence and
  reason. These are fresh copies, taken after the code rules ran (`_check_round`,
  `:568`).
- `checks` is the 17th and last field of every PI, HY and WD answer record
  (`eval/s11/answer.py:54`).
- The driver's infra_twice record carries `[]` (`eval/s11/driver.py:362`).
- The `pi_agent.py --json` print leaves it out (`cli_json_view`,
  `pageindex/pi_agent.py:910`).

For both arms, this decision replaces two bullets in the Consequences of
[ADR 0030](0030-azure-answer-path-gpt-arm.md): the bullet that the first 80
characters of the quote must appear in the cited pages, and the bullet that the rule
checks only those first 80 characters. ADR 0030 itself is not edited.

## Consequences

- Right-page quotes in quotation marks are no longer rejected. On the replayed run,
  3 more quotes are accepted, none is newly rejected, and 16 stay rejected.
- Wrong page numbers are kept and reported. This is a known weakness, not changed
  here. In the replayed run, 14 of the 37 quotes cited a wrong page.
- Text after character 80 is not checked, and a very short quote can pass.
- Quotes joined with "...", and quotes broken by a line-end hyphen, still fail.
- The checker is the same model as the generator on the provisional arm.
- Saved records are larger: they now hold every check round.

## Confirmation

- Offline tests: `tests/test_s11g_quote_rule.py` (67 tests) and
  `tests/test_s11g_saved_checks.py` (23 tests).
- Replay: `python -m eval.s11.s11g_quote_replay --run 20261227T130949Z` gave the
  counts fixed before the run, with exit 0. The numbers are in
  `logs/S11G4_report.md`.
- Full suite on Windows after the saved-checks commit: 3597 passed, 4 skipped,
  0 failed.

## Evidence and Status

- Accepted on 2026-12-27. The design is unchanged; this is an implementation rule
  of the shared check.
- The replay uses the same data that showed the problem. It shows the rule works as
  designed, not how often it helps.
- A test confirms only the behaviour it exercises.
