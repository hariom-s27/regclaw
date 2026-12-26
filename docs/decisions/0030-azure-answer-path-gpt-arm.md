---
status: accepted (provisional)
date: 2026-12-25
conflict-id: C-GPT extension
evidence: offline contracts on fakes; no live answer-path call yet
---
# 0030: Azure answer path for a separate provisional GPT arm (S11-G)

## Context and Problem Statement

[ADR 0029](0029-azure-route-part-ii-indexing-judge.md) opened an opt-in Azure v1
route for Part II indexing and the Ragas judge. Its option B, an Azure adapter for
the navigation agent and the citation verifier, "is explicitly deferred to a
separate decision". This ADR is that decision.

The registered S11 study runs its agent and verifier on Anthropic models. Until
Anthropic access is available, no Part II answer can be produced. The question is
whether, and how, Azure OpenAI gpt-5-mini may produce answers without weakening
the registered study.

## Decision Drivers

- The Anthropic path stays the default and the registered configuration. Every
  existing test keeps its expected values.
- There is no silent fallback. A GPT answer is produced only when it is asked for
  explicitly, and it is labelled "provisional (GPT)".
- The agent and verifier roles, the answer rules and the metric definitions do
  not change.
- Keys stay out of code, tests, logs, ledgers and manifests. All tests run
  offline on fakes.
- Every paid try is reserved and settled in a cost ledger, under a USD cap.

## Considered Options

- A: wait for a valid Anthropic key and produce no Part II answers until then.
- B: replace Claude with GPT inside the registered study.
- C: a separate provisional arm, S11-G, with its own settings, prices, ledger and
  usage log. The registered study is left as it is.

## Decision Outcome

Chosen option: C, a separate provisional arm. Option A blocks all Part II answer
work. Option B would change the registered design and mix GPT results into the
Claude claims.

- **Provider switch.** `answer_provider` defaults to `"anthropic"`.
  `"azure_openai"` selects the arm (`pageindex/pi_common.py:31-37`, `:88`). The
  arm's settings file, `pageindex/pi_settings_s11g.yaml`, sets:
  - gpt-5-mini as both generator and verifier;
  - verifier effort `low`;
  - the tree lane on `openai/gpt-5-mini` with `reasoning_effort` `medium`;
  - `litellm_max_tokens: null`.
- **Adapter.** `pageindex/azure_messages.py` gives the answer callers the same
  `.messages.create(...)` surface they already use, over Azure Chat Completions:
  - request translation: `translate_request`, `:217-285`;
  - reply translation: `translate_reply`, `:311-352`;
  - a strict schema for the forced verdict tool: `_make_strict`, `:176-194`;
  - a model-version guard: gpt-5-mini must return gpt-5-mini-2025-08-07;
  - its own retry rules (`:38-43`);
  - one ledger reservation and settlement, plus one usage row, per try
    (`_create`, `:456-590`).
- **Wiring.** The answer client is built by `azure_answer_client` only when the
  switch is set (`eval/s11/answer.py:202`, `:253`; `pageindex/pi_agent.py:701`,
  `:730`).
- **Money.** The arm has its own price table, `pageindex/pi_prices_s11g.yaml`,
  and its own ledger and usage log under `data/runs/s11g/` (`s11g_run_paths`,
  `pageindex/pi_common.py:270-276`). The paid lock stays the shared S11 lock.
  The arm's cap is USD 30 (`cap_usd` in `pageindex/pi_prices_s11g.yaml`). One
  canary run stops at USD 2 above the spend before it.
- **Checks before any real run.** A canary and a judge probe run on invented text
  (`eval/s11/s11g_canary.py`). Neither has been run yet.

## Consequences

- GPT results never support Claude claims. They are reported only as
  "provisional (GPT)", apart from the registered study.
- The citation check is a **self-check**: the verifier is the same model as the
  generator. It is backed by a code rule (`pageindex/pi_agent.py:493-507`) that
  applies to every claim the model marks supported:
  - The claim must cite pages that were fetched in the session.
  - It must carry a non-empty evidence quote, otherwise it becomes
    `partially_supported`.
  - The first 80 characters of that quote, lower-cased and with whitespace
    collapsed, must appear in the joined text of the cited pages, otherwise it
    becomes `partially_supported`.
  - The rule checks only those first 80 characters, not the whole quote.
- Reasoning text is not carried between turns: Chat Completions returns no
  reasoning items to send back.
- The prices in `pi_prices_s11g.yaml` are not yet confirmed on Microsoft's price
  page.
- Judging cost is outside the ledger.
- A wrong tool-argument type is a tool error on this arm only. On the Anthropic
  path it still raises, which keeps that path unchanged
  (`pageindex/pi_agent.py:225-229`).

## Confirmation

- Offline tests:
  - `tests/test_s11g_settings_budget.py`
  - `tests/test_s11g_azure_messages.py`
  - `tests/test_s11g_answer_path.py`
  - `tests/test_s11g_canary.py`
- Full suite on Windows after the canary commit: 3353 passed, 4 skipped,
  0 failed.
- No live call has been made. Whether Azure Chat Completions handles the tool
  loop and the strict forced verdict is unproven until the canary runs.

## Evidence and Status

- Accepted (provisional) on 2026-12-25, for the separate arm only.
- ADR 0029 is still `proposed`. This ADR does not change it.
- The evidence is the code and test files named above, and
  `logs/S11G1_report.md`.
- A test confirms only the behaviour it exercises.
