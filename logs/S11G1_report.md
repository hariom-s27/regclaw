# S11G1 report: provisional GPT arm S11-G (Azure answer path, canary, judge probe)

- Branch: `s11g/azure-adapter`, from main `04cf3ef`.
- Commits:
  - B1 `374d6bc`: provider switch, prices, A3 freeze check;
  - B2 `a9d17e4`: Azure answer adapter;
  - C1 `407ff5c`: canary and judge probe;
  - C2: this report, ADR 0030 and one README row.
- Every output of this arm is labelled **provisional (GPT)**. GPT results never
  support Claude claims.

## PLAIN SUMMARY

1. S11-G is a separate, provisional arm. Azure OpenAI gpt-5-mini is both the
   answer generator and the citation verifier. The registered Anthropic study is
   unchanged and stays the default.
2. The arm is selected only by `answer_provider: azure_openai`, in its own
   settings file. It has its own price table, ledger and usage log under
   `data/runs/s11g/`.
3. An adapter gives the existing agent and verifier code the same interface over
   Azure Chat Completions. It adds:
   - a model-version guard;
   - retry rules;
   - a ledger reservation and settlement for every try.
4. A canary (four items on invented text, at least eight model calls) and a judge probe (gpt-oss-120b) are
   written and tested on fakes. Neither has been run against Azure, so no real
   call has been made.
5. Tests on Windows (fake mode), from Hariom's pasted output: B1 3248, B2 3305,
   C1 3353 passed. Each run had 4 skipped and 0 failed.

## SELF-AUDIT

1. **Asked vs done**
   - Asked for C2: this report, ADR 0030 and one README row.
   - All three are written. Nothing was run and no git command was used.
   - Over the whole task, Parts A, B1, B2, C1 and C2 are done, each after its
     own plan gate.
2. **Decisions I made myself**
   - the ADR title and the README row wording;
   - the extra "Where it fails" items marked *(added)*;
   - in C1, a separate error-chain search for the judge probe (Differences, 4).
3. **Deviations**
   - none in C2;
   - the earlier deviations are listed under Differences.
4. **How I implemented it**
   - Each decision is listed with its code location in the table below.
   - Line numbers were checked against the code at C2 time.
5. **Checks with real output**
   - The test counts are from Hariom's pasted output (table below).
   - No check was run for C2. It changes documents only.
6. **Frozen items**
   - untouched: `eval/s10/`, `llm/`, `specs/`, the golden set and prompts, every
     existing manifest;
   - also untouched: `pageindex/pi_prices.yaml`, `pageindex/pi_settings.yaml`,
     `report.pdf`, the shared test guard files (conftest, _netguard,
     _s11_leakcheck), and `eval/s11/tree_build.py`;
   - also untouched: `eval/s11/ledger.py`, the existing canaries, and the judging,
     grading, stats, metrics and cost modules;
   - B1 added A3 to the driver's freeze list without changing any manifest.
   - B1 added one A3 line to the fixture list in `tests/test_s11b2c_driver.py`
     (`:162`); no expected value changed.
7. **Holdouts and sealed files**
   - none opened: the golden set, the prompts, `specs/` and manifest contents
     (names only);
   - nothing under `data/` was opened or listed;
   - `.env` was never opened, and no key appears anywhere.
8. **Safety**
   - The canary and the probe refuse to run unless they are run on purpose, and
     refuse if the stub flag is set, if the paid lock is held, or if the output
     folder exists.
   - Error text is scrubbed of keys.
   - Invented texts are never printed.
9. **Paid/external calls**
   - 0.
10. **Not checked / assumed**
    - whether Azure Chat Completions accepts the strict forced tool and the
      parallel tool calls (needs the canary);
    - the prices on Microsoft's page;
    - whether the gpt-oss-120b deployment accepts `top_p`, `temperature` and
      `max_tokens` (needs the probe);
    - the tree lane outside the canary has no model-version guard (from the B1
      scope; not re-checked at C2 time).
11. **Errors and retries; actions used**
    - Errors: in C1, the probe first reported the wrong error class; this was
      fixed before hand-off (Differences, 4).
    - Actions used: read-only search, file edits, directory listing.
    - No scripts, no package installs, no git, no network.
12. **Risks for later steps + what I need from Hariom**
    - Hariom runs the real canary first. Its exit code decides whether this arm
      can continue.
    - The judge probe runs only after gpt-oss-120b is deployed.

## Decision → file:line → test

| Decision | Where (file:line) | Test(s) |
|---|---|---|
| S11G1-01 Scope: adapter, budget, A3 check, canary first. Tree build, run driver, judging, answer-record schema and real calls are not in this step. | `eval/s11/tree_build.py` and the judging modules unchanged | full suite, existing expected values unmodified |
| S11G1-02 Parts A, B1, B2, C1, C2, each with a plan gate | commits `374d6bc`, `a9d17e4`, `407ff5c` | per-commit counts below |
| S11G1-03 Branch from main `04cf3ef` | `s11g/azure-adapter` | not applicable |
| S11G1-04 Provider switch, default anthropic | `pageindex/pi_common.py:31-37`, `:88`, `:106-136` | `test_s11g_settings_budget.py` t1, t2, t2f, t3, t4 |
| S11G1-05 Wiring: Azure client only when the switch is set | `eval/s11/answer.py:202`, `:253`; `pageindex/pi_agent.py:701`, `:730`; `pageindex/azure_messages.py:608-629` | `test_s11g_answer_path.py` ap1–ap9, ap7 (default never builds Azure) |
| S11G1-05 Rate-limit headers only in `last_rate_limits` | `pageindex/azure_messages.py:44-50` | `test_s11g_azure_messages.py` p14 |
| S11G1-06 Request translation | `pageindex/azure_messages.py:98-285` (from `_get`, `_reject_extra_keys`, `_system_message`) | q1–q16, q8b–q8d |
| S11G1-07 Reply translation and usage mapping | `pageindex/azure_messages.py:289-352`; HTTP 400 content_filter branch in `_create` `:503-507` | p1–p10b, p11–p13b |
| S11G1-08 Retries: 408/429/5xx up to 5 tries; timeout or connection error up to 3 | `pageindex/azure_messages.py:38-43`, `:498-537` | r1–r13 |
| S11G1-09 Prices, run paths, cached tokens billed once on the tree lane | `pageindex/pi_prices_s11g.yaml`; `pageindex/pi_common.py:270-276`; `pageindex/pi_client.py:824-829` | t5, t6, t7, t7b, t8, t8b, t9 |
| S11G1-10 Tree-lane reasoning effort, Azure route only | `pageindex/pi_common.py:38-39`, `:253-266` | t10a, t10b, t10c, t12 |
| S11G1-11 A3 in the freeze list | `eval/s11/driver.py:99-106` | t13a, t13b |
| S11G1-12 Canary | `eval/s11/s11g_canary.py:594-730` (exit rule `:513`) | `test_s11g_canary.py` k1–k19b |
| S11G1-13 Judge probe | `eval/s11/s11g_canary.py:751-875` | k5, j1, j2, j3 |
| S11G1-14 Records | this report; `docs/decisions/0030-azure-answer-path-gpt-arm.md`; `docs/decisions/README.md` | none (no repo test reads these) |
| S11G1-15 Checks: targeted, full suite, CI, merge after review | run by Hariom | not applicable |
| B1-R1 Index effort refused on the Anthropic route | `pageindex/pi_common.py:253-256` | t10b |
| B1-R2 `s11g_run_paths` defaults to the repo root | `pageindex/pi_common.py:274` | t7b |
| B1-R3 Input clamped at 0 with one warning | `pageindex/pi_client.py:826-829`; `pageindex/azure_messages.py:298-301` | t8b, r16 |
| B1-R4 Stop if LiteLLM refuses the injected client | not triggered | t12 |
| B2-R1 D1–D6 | for example `azure_answer_client` (D1), separate retry budgets (D3, `:474-475`), D5 (`:160-162`), D6 (`:578-583`) | r13, q8d, p9 |
| B2-R2 The canary builds its ledger from `pi_prices_s11g.yaml` | `eval/s11/s11g_canary.py:618-620` | k6, k11 |
| B2-R3 An unknown error after a reservation keeps the full reservation | `pageindex/azure_messages.py:538-545`, `:557-561` | r14 |
| B2-R4 A connection error settles 0 only if the cause is `httpx.ConnectError` | `pageindex/azure_messages.py:526-531` | r10, r10b |
| B2-R5 AP8 and AP9 | not applicable | ap8, ap9 |
| B2-R6 Key secrecy | not applicable | `test_invented_key_never_in_logs_ledger_usage_or_errors` |
| B2-R7 (a)–(g): a thinking count of 0 stays 0; a 400 content_filter does not count as forced_tool_missing; text blocks joined with ""; strict input checks raise before any reservation; test hooks `http_client` and `sleep_fn`; unexpected SDK exceptions follow B2-R3 (the clamp is B2-R10) | `pageindex/azure_messages.py:307` (thinking); `:503-507` (content_filter returns before `translate_reply`, so the stats are untouched); `:170` (join); `:457` before `:480` (checks before reserve); `:603-604`, `:381`, `:616` (hooks); `:538-545` (unexpected exceptions) | q12, q13_q14 (no ledger row); r1–r5 (waits via `sleep_fn`); test helper `make()` at `tests/test_s11g_azure_messages.py:100-107` (both hooks); q7_q8 (one text block only). No direct test for a thinking count of 0, for content_filter vs forced_tool_missing, or for an unexpected SDK exception |
| B2-R8 An HTTP 200 reply without usage keeps the reservation | `pageindex/azure_messages.py:552-553` | r15 |
| B2-R9 option (b): a wrong argument type is a tool error on the Azure arm only | `pageindex/pi_agent.py:225-229` | ap10 (×2), ap11 (×2) |
| B2-R10 Cached tokens above prompt tokens: input 0, one warning | `pageindex/azure_messages.py:298-301` | r16 |
| C1-R1 Plan decisions D1–D7 and D12: client capture, cap from settled spend, tree call shape, item status, filler, real answer rules, probe imports, tracing left as it is | `eval/s11/s11g_canary.py:256` (capture); `:211-213`, `:618-620` (cap); `:634-653` (tree call); `:462-473` (status); `:288-303` (filler); the canary does not override the answer rules; `:766`, `:817` (probe imports); tracing has no change | k14, k11b, k17, k10/k10b/k11, k13, k6 (the tests replace the rules at `tests/test_s11g_canary.py:49-50`), j1 |
| C1-R2 Tree mismatch is recorded and the next items run; a pi/wd mismatch or cap refusal ends the canary | `eval/s11/s11g_canary.py:475-479` | k10, k10b, k11 |
| C1-R3 B2-R8 and B2-R10 as planned; B2-R9 as option (b) | `pageindex/azure_messages.py:552-553`, `:298-301`; `pageindex/pi_agent.py:225-229` | r15, r16, ap10, ap11 |
| C1-R4 J1–J3 must run on Windows, not skip | `tests/test_s11g_canary.py:490`, `:505`, `:515` | j1, j2, j3: ran on Windows, not skipped (Hariom's output) |
| C1-R5 Safety checks raise explicit errors | `eval/s11/s11g_canary.py:216-241` | k15b |

## Part A facts (file:line, checked at C2 time)

1. openai's sync client raises `APITimeoutError` at
   `openai/_base_client.py:1098`, and other transport failures as
   `APIConnectionError` at `:1115`. Both use `raise ... from err`, so
   `__cause__` is the httpx error. B2-R4 relies on this.
2. Ledger:
   - `spent_usd` (`eval/s11/ledger.py:444`) counts settled amounts only;
   - `committed_usd` (`:454`) adds open reservations;
   - `settle(..., timeout_retained=True)` settles the full reservation
     (`:555-557`).
3. The usage logger is `UsageLogger` (`eval/s11/ledger.py:671`). It was not
   changed; rate-limit headers stay out of it.
4. The answer clients are built at `eval/s11/answer.py:202`, `:253` and
   `pageindex/pi_agent.py:701`, `:730`.
5. Before B2-R9, `_run_tool` caught only `ValueError` and `KeyError`
   (`pageindex/pi_agent.py:223-224`), so a `TypeError` from a wrongly typed
   argument ended the item.
6. The verifier's evidence rule is at `pageindex/pi_agent.py:493-507`: fetched
   pages, a non-empty quote, and the first 80 characters (normalised) found in
   the cited pages' text.
7. LiteLLM points `TIKTOKEN_CACHE_DIR` at its bundled tokenizer folder
   (`litellm/litellm_core_utils/default_encoding.py:17-28`), so token counting
   should need no download; not confirmed by a run.
8. Judge kwargs are `max_tokens` 8192, plus `reasoning_effort` only for models
   detected as reasoning models by name (`eval/eval_pageindex.py:126-129`).
9. Ragas defaults to `top_p` 0.1 and `max_tokens` 1024 (`ragas/llms/base.py:725-726`).
   It renames `max_tokens` and drops `top_p` only for models that need
   `max_completion_tokens` (`:871-881`).
10. `index_backend` applies one route to every indexing call
    (`pageindex/pi_common.py:241-267`).
11. The driver's freeze list is `eval/s11/driver.py:99-106`.

## Differences

1. **Quote rule.** The ADR does not claim a full word-for-word check. The code
   checks the first 80 characters of the quote, lower-cased and with whitespace
   collapsed, in the joined text of the cited pages (C2-R2).
2. **ADR 0029 is still `proposed`.** ADR 0030 builds on it and leaves it as it
   is (C2-R3).
3. **conflict-id.** ADR 0030 uses `C-GPT extension`, as given. ADR 0029 wrote
   `C-GPT (extension, DC-1 option A)`.
4. **Judge-probe error class.** `ragas_inputs._original_error` would report the
   httpx error, because `__context__` is still set after openai's
   `raise ... from None`. The probe therefore searches the chain itself
   (`eval/s11/s11g_canary.py:751`) and still records `metric_error_type`. J2
   asserts `BadRequestError`.
5. **B2-R9 is scoped to the Azure arm** (option b). On the Anthropic path a
   wrong argument type still raises (ap11).
6. **The canary's USD 2 window starts from settled spend**
   (`eval/s11/s11g_canary.py:211-213`), while the cap is checked against
   committed spend (Part A fact 2).
## Test counts per commit (source: Hariom's pasted output)

| Commit | Targeted passed | Full passed | Skipped | Failed |
|---|---|---|---|---|
| B1 `374d6bc` | 150 | 3248 | 4 | 0 |
| B2 `a9d17e4` | 102 | 3305 | 4 | 0 |
| C1 `407ff5c` | 111 | 3353 | 4 | 0 |

- New test cases, as differences between full-suite counts (3220 on main, then
  3248, 3305, 3353): B1 28, B2 57, C1 48 (42 in
  `test_s11g_canary.py` + 2 in `test_s11g_azure_messages.py` + 4 in
  `test_s11g_answer_path.py`).
- C1's J1–J3 ran on the laptop and were not skipped.

## Where it fails / what broke

- **No real call yet.** It is unproven that Chat Completions supports the tool
  loop, the strict forced verdict and the parallel tool calls for this
  deployment. The canary has not been run.
- **The citation check is a self-check.** The verifier is the same gpt-5-mini as
  the generator. The only independent guard is the code rule at
  `pageindex/pi_agent.py:493-507`, and that covers only the first 80 characters
  of the quote.
- **Reasoning text is not carried between turns.** The adapter sends only text
  and tool calls back (`pageindex/azure_messages.py:147-173`).
- **Prices are not confirmed on Microsoft's page.** `pageindex/pi_prices_s11g.yaml`
  is unverified, and every ledger amount depends on it.
- **Judging cost is outside the ledger.** The probe computes its cost from tokens
  and the price table but does not write it to the ledger
  (`eval/s11/s11g_canary.py:857`).
- **Answer records still lack call counts and the time split.** The counts exist
  only on the client (`.stats`, `pageindex/azure_messages.py:469-471`).
  Answer-record schema changes were out of scope (S11G1-01).
- **A wrong tool-argument type still crashes an item on the Claude path.** This
  is B2-R9 option (b) (`pageindex/pi_agent.py:225-229`).
- **`canary.json` is written only at the end** (`eval/s11/s11g_canary.py:730`).
  An interrupted run leaves only the ledger and usage log.
- **The judge probe is outside the USD 2 stop.** It has no ledger reservation
  (`eval/s11/s11g_canary.py:806-857`).
- *(added)* **Open reservations shrink the window.** Open reservations left by an
  earlier crashed run count toward the cap but not toward settled spend, so they
  shrink the USD 2 window (Differences, 6).
- *(added)* **gpt-oss-120b is not detected as a reasoning model by name.** It
  therefore gets `max_tokens` 8192 and ragas' default `top_p`
  (`eval/eval_pageindex.py:126-129`; `ragas/llms/base.py:725`). J3 checks
  the parameters sent; the real deployment may reject them.

## Left for later

- The real canary, run by Hariom.
- The judge probe, after gpt-oss-120b is deployed.
- Registration of the S11-G arm.
- The tree build, run driver and judging for this arm.
