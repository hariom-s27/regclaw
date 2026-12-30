---
status: accepted
date: 2026-12-30
conflict-id: none (implementation rule, design unchanged)
evidence: offline tests on fakes; one provisional (GPT) judge probe run (20261230T145645Z)
---
# 0033: MD_JSON reply format for gpt-oss-120b and judge probe v2

## Context and Problem Statement

`gpt-oss-120b` is the planned sensitivity (second) Ragas judge for the separate
provisional (GPT) arm S11-G, only if it passes the judge probe. Its main judge is
`gpt-4.1-mini`. No golden run and no judging have happened yet.

In probe run 1 (`20261230T145645Z`, provisional (GPT)),
`python -m eval.s11.s11g_canary --judge-probe --real` exited `1` after 4 attempts
(all HTTP 200), returning model `gpt-oss-120b`, with 2,838 prompt tokens and 633
completion tokens. The failure was `InstructorRetryException` wrapping a Pydantic
`ValidationError`: Ragas `StatementGeneratorOutput` had no `"statements"` field.
The reply was parsed as `{'final{': 0}` on attempt 1 and `{'final{': 'statements'}`
on the last attempt. Only 300 characters of the error were saved. Azure accepted
`max_tokens` 8192, `temperature` 0.01, and `top_p` 0.1.

Likely cause (inferred, not proven): Ragas 0.4.3's `llm_factory` patches OpenAI
clients with `instructor.Mode.JSON` (`ragas/llms/base.py:556`), which sends
`response_format: {"type": "json_object"}` (`instructor/v2/providers/openai/handlers.py:867`)
and validates the entire message content with `model_validate_json` (`:926-931`).
That forces JSON from the first output token; `gpt-oss-120b` emits a channel label
(`"final"`) first, and the label lands inside the JSON object.

At most 2 probe runs per judge are allowed in total. Run 1 of `gpt-oss-120b` is
used, so the next run is the last one for that judge and must save full
diagnostics for every failed try.

## Decision Drivers

- Keep `gpt-4.1-mini`, `gpt-5-mini`, `eval/eval_pageindex.py`, the judging CLI,
  judge configs, the driver, and all answer code unchanged.
- Switch only `gpt-oss-120b` to a mode that does not force JSON from the first
  token, without rewriting requests inside the HTTP transport or stripping reply
  text by hand.
- Record the Instructor mode in both the probe artifact and the judging manifest
  so provenance is explicit per deployment.
- Make the final probe run self-diagnosing on failures (full scrubbed reply text,
  `finish_reason`, reasoning-field character counts, and accurate per-try token
  counts) without ever printing reply text, score values, or secrets.
- Evaluate two known-answer rows (supported and unsupported) with a strict exit
  rule so a broken judge cannot pass on a single finite score.
- Log `reasoning_tokens` when Azure reports `completion_tokens_details.reasoning_tokens`
  without sending `reasoning_effort` for `gpt-oss-120b`.

## Considered Options

- A: keep `instructor.Mode.JSON` (`response_format json_object`).
- B: use `instructor.Mode.MD_JSON` for `gpt-oss-120b` only (other judges stay on
  `llm_factory` / `Mode.JSON`).
- C: use `instructor.Mode.JSON_SCHEMA`.
- D: use `instructor.Mode.TOOLS`.
- E: remove `response_format` inside `GuardedAsyncTransport`.
- F: strip prefix text from replies before validation.

## Decision Outcome

Chosen option: B.

- Option A failed all 4 attempts in probe run 1 (provisional (GPT)).
- Options C, D, E, and F are rejected and not built: `JSON_SCHEMA` and `TOOLS`
  change the wire contract more broadly than needed (and Ragas avoids `TOOLS` for
  Pydantic `Dict` fields, `ragas/llms/base.py:540-545`), transport mutation hides
  the real mode from Instructor, and manual text stripping adds fragile ad-hoc
  parsing.

Exact rules adopted in this step:

1. **Other judges unchanged (S11G7-04).** `gpt-4.1-mini` and `gpt-5-mini` are
   still built with `llm_factory(judge, client=client, cache=None, **eval_pageindex.judge_kwargs(judge))`.
   `eval/eval_pageindex.py`, the judging CLI, judge configs, the driver, and all
   answer code are untouched.
2. **`MD_JSON` for `gpt-oss-120b` only (S11G7-05).** `eval/s11/ragas_inputs.py`
   defines `JUDGE_INSTRUCTOR_MODES = {"gpt-oss-120b": "MD_JSON"}` and
   `instructor_mode_for(deployment)`. For deployments in that map,
   `build_s11_ragas_metrics` constructs
   `InstructorLLM(client=instructor.from_openai(client, mode=instructor.Mode.MD_JSON), model=judge, provider="openai", model_args=InstructorModelArgs(), cache=None, **eval_pageindex.judge_kwargs(judge))`,
   matching `ragas/llms/adapters/instructor.py:36-50` with only the mode changed.
   `MD_JSON` omits `response_format`, appends a user instruction asking for a
   ```` ```json ```` code block, and extracts the last complete JSON object or
   array via `extract_json_from_codeblock` (`instructor/v2/core/json.py:13-57`).
   Both `judge_probe.json` (top-level `"instructor_mode"`) and the judging
   manifest (`manifest["judge"]["instructor_mode"]`) record `"MD_JSON"` or `"JSON"`.
3. **Full failed-attempt diagnostics on probe only (S11G7-06).** When a probe row
   raises `InstructorRetryException` or `IncompleteOutputException` (for
   `finish_reason == "length"`), `judge_probe.json` stores per try: `try`,
   `error_class`, full secret-scrubbed `reply_text` (no 300-character cut),
   `finish_reason`, `reasoning_field_chars` (character lengths only for string
   fields containing `"reasoning"` on `message.model_extra` or message attributes;
   text never saved), `completion_tokens`, and `reasoning_tokens`. Per-try token
   counts are taken from the last `len(attempts)` HTTP 200 judging usage rows of
   that probe row (never from `completion.usage`, because `instructor` 1.17.0
   overwrites each reply's `usage` in place with cumulative totals at
   `instructor/v2/core/usage.py:42-66`). If fewer than `len(attempts)` HTTP 200
   rows exist, both token fields are set to `null`. The printed summary line shows
   per-row `pass`/`score_finite` and error class names only, never message text,
   reply text, or score values. Real judging (`eval/s11/judging.py`) does not save
   failed-attempt text.
4. **Known-answer probe v2 and judge choice (S11G7-07, S11G7-08).**
   `PROBE_SCHEMA` becomes `"s11g-judge-probe-v2"`. Required CLI option
   `--probe-judge` accepts only `gpt-oss-120b` or `gpt-4.1-mini` (missing
   `--probe-judge` with `--judge-probe`, `--probe-judge` without `--judge-probe`,
   or unknown choice exits `2`). Both rows - `K1` (supported) and `K2`
   (unsupported) - run inside one paid lock, one write-once folder, one
   `usage.jsonl`, and one `ModelVersionGuard` in learn mode; `K2` still runs if
   `K1` fails. Exit `0` only if every HTTP status is `200`, both scores are finite
   floats with no error, every returned model name contains the deployment name,
   every call has integer `completion_tokens < 8192`, `K1 >= 0.8`, and `K2 <= 0.2`.
5. **Reasoning setting and token logging (S11G7-09).** Send no
   `reasoning_effort` for `gpt-oss-120b` (`eval_pageindex.judge_kwargs` already
   omits it). When Azure returns `usage.completion_tokens_details.reasoning_tokens`
   as an integer, `GuardedAsyncTransport` (`judging_usage=True` path only) and
   `_JudgingUsageLog` record it as `"reasoning_tokens"` (else `null`); the
   non-judging `UsageLogger` 27-field schema is untouched.

## Consequences

- `MD_JSON` is verified on offline fakes only; live Azure behaviour on
  `gpt-oss-120b` is untested until probe run 2 of 2 runs.
- The channel-label explanation for probe run 1 remains inferred, not proven.
- Because `extract_json_from_codeblock` returns the last complete JSON object or
  array in the text, a reply that echoes the JSON schema after its answer will
  select the schema and fail validation.
- Two invented rows (`K1`, `K2`) check basic formatting and polarity only; they
  say little about judge quality on real answers.
- The reasoning default for `gpt-oss-120b` on Azure is not known.
- Run 2 of 2 is the last allowed probe for `gpt-oss-120b`.
- `judge_probe.json` moves to schema `s11g-judge-probe-v2` (previous readers in
  `tests/test_s11g_canary.py` were updated under S11G7-07b).

## Confirmation

- Part B commit: `b20281c`.
- Offline tests on fakes (Windows, fake mode, from the Windows run output):
  - Baseline at `d17b3c2` (recorded before this step): `3620 passed, 4 skipped, 1 failed`
    (the known flaky test; passed 5 of 5 alone).
  - Targeted run before R3 fixes: `4 failed, 150 passed`.
  - Targeted run after first fix round (before `test_p5c`): `154 passed`.
  - `test_p5c` alone: `1 passed`.
  - `collect-only` of `tests/test_s11g_judge_probe_fix.py`: `21 tests`.
  - Windows full suite at `b20281c`: `3642 passed, 4 skipped, 0 failed`.
  - No targeted run was executed after `test_p5c` was added.

## Evidence and Status

- Accepted on `2026-12-30` on branch `s11g/judge-probe-fix` (from `main`
  `fa99243`).
- Implementation rule only; study design is unchanged.
- Behaviour is proven on offline fakes only, not on a live Azure `gpt-oss-120b`
  re-probe.
