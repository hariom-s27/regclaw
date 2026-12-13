# S11b3-1b report: tree-build hardening, tree freeze, precount --wd-only and canary

Branch `s11b3/build-hardening`. Part B1 commit `a019956` (15 files). Part B2 commit `93752b1`. Part C adds this report.

## PLAIN SUMMARY

1. The tree build is safer now: each call may write up to 32000 tokens, waits at most 1200 s, at most N calls run at once (default 4), and busy or server errors are retried up to 5 times with waits.
2. Both of our API paths now write the rate-limit numbers that the API sends back into the usage log.
3. The tree, snapshot and audit files get the same two fingerprints everywhere (raw bytes and LF bytes), and the run driver only accepts a tree whose LF fingerprint matches the new freeze file.
4. A new freeze command only freezes an audited build that passes, or build 2 when only condition 7 fails (then it is labelled).
5. precount can count the whole-document request alone, and a canary command (code and fake tests only, not run yet) will test the paid request path on invented text; the full fake suite is 3183 passed, 4 skipped, 0 failed.

## SELF-AUDIT

1. **Asked vs done.** Part A survey and plans: done. Part B1 (V2-01, -02, -03, -04a, -04b, -05, -06, -08, -14 and rulings R-01 to R-09, F-01 to F-03, W-01): coded, tested, committed as `a019956`. Part B2 (V2-07, V2-09, W-02, P-01 to P-07): coded, tested, committed as `93752b1`. Part C: this report. Evidence: the decision table and test counts below.
2. **Decisions I made myself.**
   - Sync tree calls use only the reserved sync slot, never an async slot (simpler than taking a free async slot; the total still never exceeds N).
   - One LiteLLM call id per HTTP try (`base`, then `base-a<n>`), so the logger cross-check counts each try (R-07).
   - A non-numeric `retry-after` (for example an HTTP date) is treated as absent.
   - Tree-freeze is a new module (no paid stack import; the driver and the audit import its hash helper).
   - The canary records cost as the ledger change around each call and writes `"0"` when nothing changed.
   - Canary: any exception on calls (a)-(c) gives exit 1 (stricter than status and stop reason alone).
   - In the canary tests the verifier error case uses HTTP 400, not 500, because the SDK lane would sleep 2 s and 4 s on 5xx.
3. **Deviations.** None beyond the accepted Differences D5, D10 to D14 and the two test changes above.
4. **How I implemented it.** Files: `eval/s11/tree_build.py`, `eval/s11/tree_freeze.py` (new), `eval/s11/tree_audit.py` (output fields only), `eval/s11/driver.py` (tree check only), `eval/s11/ledger.py` (usage fields only), `pageindex/pi_client.py`, `pageindex/pi_ingest.py`, `eval/s11/precount.py`, `eval/s11/canary.py` (new), tests listed in the decision table. Commands given to Hariom: `git branch --show-current`, targeted `pytest` runs, `tasks.py test`, `git add` and `git commit` per Part.
5. **Checks with real output** (all from Hariom's pasted output):

   | Run | Passed | Skipped | Failed |
   |---|---|---|---|
   | Baseline full suite at `9f57904` (from the prompt) | 3092 | 4 | 0 |
   | B1 targeted, first run | 173 | n/a | 5 (F-01, F-02) |
   | B1 targeted after fixes | 179 | n/a | 0 |
   | B1 full suite | 3163 | 4 | 0 |
   | B2 targeted | 44 | n/a | 0 |
   | B2 full suite | 3183 | 4 | 0 |

   New tests: 3163 − 3092 = 71 in B1; 3183 − 3163 = 20 in B2; 91 in total.
6. **Frozen items untouched.** Installed packages (only read), `eval/s10/`, `specs/`, `eval/s11/golden_v1.json`, `eval/s11/prompts/`, existing files in `eval/s11/manifests/`, `tests/_s11_leakcheck.py` (imported, not edited), `report.pdf`. In `eval/s11/tree_audit.py` the Contents parser, normaliser, scorer, matcher, intro rule, conditions 1-7 and the decider are unchanged; only output fields were added. `pageindex/pi_agent.py` is unchanged (P-01). Lock check C (prompt) printed nothing.
7. **Holdouts, sealed files, keys and data\ not opened.** `.env`, `data\`, `specs/`, `eval/s11/golden_v1.json`, `eval/s11/prompts/` and the contents of the S10/S11 manifest files were not opened. Tests patch out the answer-rules loader; the canary never reads the prompts folder.
8. **Safety.** No commit, push, test or script run by me; no git writes; nothing written outside the repo; no scratch files; no AI attribution; no guard or permission block occurred. The network guard was never relaxed.
9. **Paid/external calls.** 0.
10. **Not checked / assumed.**
    - Which of the two bundled tokenizer files in litellm 1.106.0 (`litellm_core_utils/tokenizers/`) is cl100k_base was not checked.
    - Whether a real run imports litellm's `default_encoding.py` before the first token count was not checked.
    - Whether LiteLLM keeps the rate-limit headers on real replies is only checked by the offline body test with a mock reply.
    - Haiku 5.5 forced tool use and real input sizes are not known until the canary runs.
11. **Errors, retries, commands and tool call types.** Tool call types: file read, content search, file edit, file write. Commands: two read-only folder listings (`Get-ChildItem -Name`: repo folders in Part A; the litellm tokenizers folder in Part C). One content search used a wrong package path and was repeated with the right one. No git, python, pytest or pip run by me. Test failures F-01 and F-02 were classified by the reviewer before any change (see below).
12. **Risks for later and what I need from Hariom.** Tokenizer availability before the canary; the canary real run; N chosen from its headers; see "Left for later".

## Decision → file:line → test

Line numbers are at `93752b1`.

| Decision | File:line | Test (file :: test) |
|---|---|---|
| V2-01 output limit 32000 | `eval/s11/tree_build.py:59`, `:110` (settings) | `tests/test_s11b2c_tree_build.py` :: `test_v2_01_tree_limit_32000_in_settings_and_backend`; `tests/test_s11b3_tree_lane.py` :: `test_reserve_uses_backend_max_tokens_32000` |
| V2-02 timeout 1200 on every tree call | `eval/s11/tree_build.py:60`, `:291`, `:321`; `pageindex/pi_ingest.py:74`; `pageindex/pi_client.py:1038` | `tests/test_s11b3_tree_lane.py` :: `test_timeout_1200_forced_on_every_tree_call_sync_and_async`, `test_no_timeout_injected_unless_requested` |
| V2-03 concurrency limit N | `pageindex/pi_client.py:325` (`TreeCallLimiter`); `eval/s11/tree_build.py:61`, `:121`, `:322`, `:387` | `tests/test_s11b3_tree_lane.py` :: `test_concurrency_limit_two_sequential_event_loops`, `test_concurrency_limit_two_threads_two_loops`, `test_sync_call_on_loop_thread_never_deadlocks`, `test_slot_wait_not_counted_as_latency`, `test_cancelled_waiter_leaks_no_slot`, `test_limiter_bounds_and_default_shape`; `tests/test_s11b2c_tree_build.py` :: `test_v2_03_max_concurrency_option_recorded_and_bounded` |
| V2-04a tree retry on 429/5xx | `pageindex/pi_client.py:62`, `:297`, `:1050`, `:1076` | `tests/test_s11b3_tree_lane.py` :: `test_retry_after_seconds_used`, `test_retry_after_cap_ms_and_unparseable`, `test_backoff_schedule_five_try_limit_reraises_original`, `test_529_is_retried`, `test_not_retried`, `test_async_retry_uses_async_sleep`, `test_slot_released_during_retry_wait`, `test_cap_refusal_not_retried_by_wrapper` |
| V2-04b rate-limit fields, both lanes | `pageindex/pi_client.py:70`, `:266`, `:276`, `:284`, `:465`; `eval/s11/ledger.py:648-655`, `:659` | `tests/test_s11b3_tree_lane.py` :: `test_ratelimit_fields_on_success_and_null_when_absent`, `test_ratelimit_fields_on_status_error`, `test_ratelimit_fields_helper_parsing`, `test_litellm_mapped_error_headers_and_connection_500_not_retried`; `tests/test_s11b3_sdk_lane_headers.py` (5 tests); `tests/test_s11b2_client_updates.py` :: `test_usage_logger_19_fields_effort_and_thinking_tokens` (pin 19 → 27) |
| V2-05 raw + LF shas | `eval/s11/tree_freeze.py:52`; `eval/s11/tree_build.py:337-340`; `eval/s11/tree_audit.py:1181`, `:1474`, `:1493`; `eval/s11/driver.py:97`, `:558`, `:700`, `:1207` | `tests/test_s11b3_tree_freeze.py` :: `test_file_shas_raw_vs_lf_differ_on_crlf`, `test_driver_tree_check_uses_lf_sha`, `test_driver_refuses_missing_or_bad_tree_manifest`; `tests/test_s11b2c_driver.py` :: `test_tree_lf_mismatch_vs_tree_freeze_manifest_refused_before_item_1`; `tests/test_s11b2c6_audit_decider.py` (CLI tests extended) |
| V2-06 tree freeze | `eval/s11/tree_freeze.py:39`, `:87`, `:108`, `:197`, `:216` | `tests/test_s11b3_tree_freeze.py` :: `test_freeze_refusals` (13 cases), `test_freeze_build1_pass_writes_lf_manifest_repo_relative_no_text`, `test_freeze_refuses_paths_outside_root`, `test_freeze_write_once_and_cli_exit_codes` |
| V2-07 precount --wd-only | `eval/s11/precount.py:94`, `:110`, `:116`, `:126` | `tests/test_s11b3_precount.py` (5 tests) |
| V2-08 offline LiteLLM body | test only | `tests/test_s11b3_litellm_body.py` :: `test_pageindex_kwargs_body_sync`, `test_pageindex_kwargs_body_async` (single and continuation each) |
| V2-09 canary | `eval/s11/canary.py:76`, `:130`, `:187`, `:232`, `:242`, `:258`, `:391`, `:410` | `tests/test_s11b3_canary.py` (15 cases) |
| V2-11 no stop switch | no code added; the refusal re-raise stays at `pageindex/pi_ingest.py` (build_tree) | existing `tests/test_s11b1_litellm_hook.py` |
| V2-13 no git writes by the coding agent | process | n/a |
| V2-14 fake end-to-end chain | test only | `tests/test_s11b3_tree_freeze.py` :: `test_chain_build_audit_freeze_driver_accepts`, `test_chain_one_byte_changed_driver_refuses`, `test_chain_audit_of_other_tree_freeze_refuses`, `test_chain_build1_condition7_refused`, `test_chain_build2_condition7_accepted_and_labelled`, `test_chain_build2_conditions_2_and_7_refused` |
| R-01 N−1 async + 1 sync slot, bounds 2-64 | `pageindex/pi_client.py:325`; `eval/s11/tree_build.py:121` | as V2-03 |
| R-02 SDK lane uses with_raw_response | `pageindex/pi_client.py:465` | `tests/test_s11b3_sdk_lane_headers.py` :: `test_success_headers_via_raw_response_real_sdk`, `test_count_tokens_headers_via_raw_response` |
| R-03 keep raw --tree-sha, add LF check | `eval/s11/driver.py:558` | as V2-05 |
| R-04 timeout only when build_tree gets it | `pageindex/pi_ingest.py:42`, `:74` | `test_no_timeout_injected_unless_requested` |
| R-05 8 usage field names, `pre_merge_file_sha256_lf` | `eval/s11/ledger.py:648-655`; `eval/s11/tree_audit.py:1181` | as V2-04b, V2-05 |
| R-06 tree_v1.json LF, write-once | `eval/s11/tree_freeze.py:197` | `test_freeze_build1_pass_writes_lf_manifest_repo_relative_no_text`, `test_freeze_write_once_and_cli_exit_codes` |
| R-07 logger cross-check per HTTP try | `pageindex/pi_client.py:1043` | `tests/test_s11b3_tree_lane.py` :: `test_retries_do_not_trip_bypass_cross_check` (sync/async × 2 scenarios) |
| R-08 test hook keyword-only | `eval/s11/tree_build.py:237` | `tests/test_s11b2c_tree_build.py` :: `test_r08_cli_has_no_stub_bypass_and_still_refuses` |
| R-09 shared-module diff shown at the B1 STOP | process | n/a |
| F-01 tokenizer download in offline test | `tests/test_s11b3_litellm_body.py` (env fixture) | the 4 body tests |
| F-02 SDK streaming check in test | `tests/test_s11b3_sdk_lane_headers.py` (`_real_sdk`) | `test_real_construction_does_not_raise_for_32000_and_16000` |
| F-03 no other changes | process | n/a |
| W-01 warnings analysed | `pageindex/pi_client.py:939` (code from before B1) | n/a (read-only) |
| W-02 reset LiteLLM logging worker in tests | `tests/test_s11b3_litellm_body.py` (env fixture) | B2 targeted run without the warnings |
| P-01 canary request builder (D12 option a) | `eval/s11/canary.py:130` | `tests/test_s11b3_canary.py` :: `test_navigator_request_equals_run_agent_first_turn_and_precount` |
| P-02 --wd-only with --tree refused | `eval/s11/precount.py:126` | `test_wd_only_with_tree_refused` |
| P-03 invented rules text in canary | `eval/s11/canary.py:76` | `test_happy_path_requests_json_and_exit_0` |
| P-04 keyword-only test hooks | `eval/s11/precount.py:110`; `eval/s11/canary.py:242` | `test_cli_has_no_test_hook` |
| P-05 tree call keeps 5 tries | `eval/s11/canary.py:242` (run_canary) | `test_happy_path_requests_json_and_exit_0` |
| P-06 error message kept, no key or header value | `eval/s11/canary.py:72`, `:187` | `test_error_path_keeps_message_without_key_or_header_values` |
| P-07 model_requested recorded | `eval/s11/canary.py:215` | `test_happy_path_requests_json_and_exit_0` |
| D5, D11, D13, D14 accepted; D12 → option a | see Differences | as above |

## Part A facts (file:line)

- Tree build chain: `eval/s11/tree_build.py` → `pageindex/pi_ingest.py:42` (`build_tree`, backend hook set at the start of the function) → pageindex 0.2.10 (commit 50a71b6), `page_index_classic.py:1242-1294` (`page_index_main`, `asyncio.run` at `:1294`) → pageindex 0.2.10, `utils.py:168` (`llm_completion`) and `:211` (`llm_acompletion`) → our wrapper in `pageindex/pi_client.py` → litellm 1.106.0.
- Before this step the limit was 16000 and the reserve used it (backend `max_tokens` via `pageindex/pi_common.py:208`); `REGISTERED_TREE_RESERVE_MAX_TOKENS = 32000` applied only when a call had no `max_tokens` (D1).
- No timeout was passed; litellm 1.106.0, `constants.py:587`: default request timeout 6000 s.
- PageIndex retries every error except 400/401/403/404 ten times with a 1 s sleep: pageindex 0.2.10, `utils.py:176-208` (sync), `:216-244` (async).
- PageIndex concurrency: pageindex 0.2.10, `utils.py:888` (64 summaries), `:1062` (gate); `page_index_classic.py:1099-1103`, `:161`, `:1196-1200`, `:1232-1236` (gather without limit). Sync `llm_completion` runs on the event-loop thread inside `meta_processor` (`page_index_classic.py:1127-1147`), which made a plain N-slot limit able to deadlock (D3).
- Ledger refusal: `pageindex/pi_ingest.py` re-raises the recorded refusal after PageIndex's retries (V2-11).
- litellm client injection: litellm 1.106.0, `main.py:1331-1332`, `:2898`, `:2931`; `llms/anthropic/chat/handler.py:277` (async), `:498-504` (sync needs `HTTPHandler`); `llms/custom_httpx/http_handler.py:623-682`, `:1399-1416`.
- litellm headers: success, litellm 1.106.0, `llms/anthropic/chat/transformation.py:2663` and `llms/anthropic/common_utils.py:2085-2099` (`llm_provider-` prefix in `_hidden_params["additional_headers"]`); errors, `litellm_core_utils/exception_mapping_utils.py:2396`, `:2739-2751` (`litellm_response_headers`), `llms/anthropic/chat/handler.py:296-307`, `:512-524`.
- litellm error mapping: `exception_mapping_utils.py:548-553`, `:611-617` (529 and overloaded → status 500), `:632-638` (504 → Timeout), `:2746-2752` (unmapped → `APIConnectionError`, `exceptions.py:915` status 500).
- litellm stop-reason mapping: litellm 1.106.0, `litellm_core_utils/core_helpers.py:201-204`.
- Anthropic SDK: anthropic 1.14.0 uses httpx2 (`_base_client.py:40-42`); raw responses via `resources/messages/messages.py:103`, `:3130-3139`, `_response.py:84`, `:313`; streaming check `resources/messages/messages.py:1017-1020`, `:1226-1229`, `_base_client.py:854-863`, `_constants.py:10`, `:20`; `httpx2` `Timeout` is a dataclass (httpx2, `_config.py:79-97`).
- Our SDK clients: `pageindex/pi_agent.py:697`, `:716`; `eval/s11/answer.py:202`, `:249`; `eval/s11/precount.py` (default client); per-call timeouts `pageindex/pi_agent.py:319`, `:462`, `eval/s11/answer.py:140`, `:160`. `pageindex/pi_client.py` builds no SDK client.
- Hashes before this step: `eval/s11/freeze.py:32-34` (`normalise_lf`), `:75`; the build manifest recorded only the raw tree sha; the driver hashed raw bytes; `eval/s11/ledger.py` `write_once_json` writes in text mode (CRLF on Windows).
- Prices: `pageindex/pi_prices.yaml:8-31` (Sonnet 2.00/10.00/2.50 per 1M; Haiku tier 1 0.10/0.50).
- Canary cost upper bound (one successful try each, input bounded at 3000 tokens): Sonnet tree 0.3260 + Haiku 0.0083 + Sonnet navigator 0.3275 + count_tokens 0 = 0.662 USD; ledger worst case with retained timeouts about 1.33 USD.
- `.gitignore:11`, `:35`: `data/runs/` and `data/s11/` are ignored; `eval/s11/manifests/tree_v1.json` can be committed.

## Differences

| ID | Prompt text | File:line | What the code does | Ruling |
|---|---|---|---|---|
| D1 | V2-01 "reserve per tree call uses 32000" | `eval/s11/tree_build.py:57`; `pageindex/pi_client.py` (`start_attempt`) | The 32000 reserve constant applied only without `max_tokens`; the backend's 16000 was the reserve before. Now 32000. | noted |
| D2 | "freeze.py:75-78" | `eval/s11/freeze.py:32-34`, `:75` | LF function is `normalise_lf`; reused. | noted |
| D3 | V2-03 "at most N" | pageindex 0.2.10, `page_index_classic.py:1127-1147`, `:1196-1200` | Sync calls on the loop thread could deadlock a plain N limit. | R-01: N−1 async + 1 sync, bounds 2-64 |
| D4 | V2-04a "5, 10, 20, 40, 60 s" | `pageindex/pi_client.py:62` | 5 tries give 4 waits; 60 s is used only as the cap. | noted |
| D5 | V2-04a status rules | litellm 1.106.0, `exception_mapping_utils.py:548-553`, `:611-617`, `:632-638`, `:2746-2752` | 529 arrives as 500 (retried); 504 arrives as a timeout (not retried); unmapped errors arrive as connection errors (not retried). | accepted |
| D6 | "PageIndex behaves as today" | pageindex 0.2.10, `utils.py:182-208` | Up to 10 PageIndex tries × 5 wrapper tries. | noted |
| D7 | V2-04b on exceptions | litellm 1.106.0, `llms/anthropic/chat/handler.py:296-307` | Headers reachable; null when no HTTP reply. | noted |
| D8 | V2-04b SDK success | `pageindex/pi_client.py:465` | Plain `create()` gives no headers; raw-response path used. | R-02 |
| D9 | V2-05 driver | `eval/s11/driver.py:558` | Raw `--tree-sha` check kept; LF check added. | R-03 |
| D10 | V2-08 "exactly PageIndex's kwargs" | litellm 1.106.0, `main.py:2898`, `:2911` | `client` and a fake `api_key` added for offline injection. | accepted |
| D11 | build manifest paths | `eval/s11/tree_build.py` (manifest) | Build manifest paths are absolute; tree_v1.json stores repo-relative paths, so the build dir must be inside the repo. | accepted |
| D12 | V2-09(c) "same request builder" | `pageindex/pi_agent.py:305-319` | No separate builder exists; canary copies it, pinned by an equality test. | P-01, option a |
| D13 | V2-09 tree call stop_reason | litellm 1.106.0, `litellm_core_utils/core_helpers.py:201-204` | Records `finish_reason`; `length` = max_tokens, `content_filter` = refusal. | accepted |
| D14 | V2-09(b) real verifier | `pageindex/pi_agent.py:444-475` | `verify_with_usage` returns no status, stop reason or headers; canary reads them from the usage row and a create proxy. | accepted |

## Where it fails / what broke

- "Processing failed" is still possible: PageIndex raises `Exception('Processing failed')` when its TOC/verify ladder ends without an accepted result (pageindex 0.2.10, `page_index_classic.py:1164-1165`). No code here prevents it; it depends on model output. A crashed build still uses one of the two builds.
- The build is slower: at most N tree calls run at once (N−1 async + 1 sync; default 4) where PageIndex would otherwise run up to 64 summaries (pageindex 0.2.10, `utils.py:888`). A 429 or 5xx waits per `retry-after` (capped at 60 s) or 5, 10, 20, 40 s; sync waits block the event-loop thread, as PageIndex's own 1 s retry sleep already does.
- Up to 50 HTTP tries per PageIndex call: our wrapper makes up to 5 tries and re-raises the original error, and PageIndex then retries that call up to 10 times (pageindex 0.2.10, `utils.py:182-208`, `:222-244`), so the worst case is 5 × 10 = 50 HTTP tries, each reserved and settled separately in the ledger.
- Rate-limit headers may be missing on some errors: timeouts and connection errors have no HTTP reply (all 7 fields null). LiteLLM attaches headers to mapped errors (litellm 1.106.0, `exception_mapping_utils.py:2739-2751`), and some error classes are built without a response, so only that attached copy carries them. Anthropic 529 arrives as status 500 (`:611-617`); a 504 arrives as a timeout and is not retried (`:632-638`).
- The canary tests the request path on invented text, not the PDF: its rules text, pages, outline and question are invented constants, so it says nothing about token counts, latency or model behaviour on the 116-page guideline.
- N = 4 is a default until the canary's real rate-limit headers (requests, input-token and output-token limits) are read.
- Haiku 5.5 forced `tool_choice` (`report_verdicts`) is only confirmed by the canary's real verifier call; fake tests cannot confirm what the API accepts.
- Tokenizer file at run time: litellm loads the cl100k_base encoding for completions (litellm 1.106.0, `main.py:2942` → `:9419-9443` → `_lazy_imports.py:94-97`), and PageIndex counts tokens through LiteLLM (pageindex 0.2.10, `utils.py:85-92`). litellm ships cached tokenizer files (`litellm_core_utils/tokenizers/`) and points `TIKTOKEN_CACHE_DIR` at them only when `default_encoding.py` is imported (`:17-30`); in the offline test the encoding load tried a download (F-01). Which of the two bundled files is cl100k_base was not checked. The real run needs a filled `TIKTOKEN_CACHE_DIR` (or network at that moment), otherwise a download is attempted; tokenizer availability is to be checked before the canary run.
- W-01 warnings ("coroutine 'wait_for' was never awaited" at `pageindex/pi_client.py:956` and the Proactor `_ssock` error) came from older test setup: `tests/test_pi_ingest.py:16-23` has its own connect guard without the socketpair exception, and it met a LiteLLM global logging queue left behind by the new real-LiteLLM body tests. The code dates from before B1; no real-build effect (ledger settlement is inline in the wrapper). Fixed test-only by W-02 in `tests/test_s11b3_litellm_body.py`; `tests/test_pi_ingest.py` is unchanged.
- B1 test failures F-01 and F-02 (5 failed, 173 passed in the first targeted run), both classified by the reviewer as test-setup bugs:
  - F-01: the four LiteLLM body tests tried to download cl100k_base and the network guard blocked it; fixed in the test only by setting `litellm.main._encoding_cache` to an offline stand-in (litellm 1.106.0, `main.py:9410`, checked first at `:9422`); the guard is unchanged.
  - F-02: `test_success_headers_via_raw_response_real_sdk` hit the SDK's "Streaming is required" check (anthropic 1.14.0, `_base_client.py:854-863`; condition at `resources/messages/messages.py:1017-1020`) because the test built its client without a timeout. Our real clients pass a float timeout (`pageindex/pi_agent.py:697`, `:716`; `eval/s11/answer.py:202`, `:249`; `eval/s11/precount.py`) plus per-call timeouts, so they do not raise for 32000 or 16000. The test now builds the client the same way, and a new test proves it, with a control case that does raise.

## No stop switch (V2-11)

No stop switch was added to `eval/s11/tree_build.py`. A ledger refusal (`CapExceededError`, no status code) is not retried by our wrapper, is still retried 10 times by PageIndex, and is then re-raised by `build_tree` in `pageindex/pi_ingest.py`.

## Left for later

- Canary real run (`.\.venv\Scripts\python.exe -m eval.s11.canary --real`), after checking tokenizer availability.
- Choosing N from the canary's rate-limit headers.
- A4 text and its freeze.
- WD pre-count (`precount --wd-only`).
- Build 1 (`--max-page-num-each-node 10 --max-token-num-each-node 1`), then audit and tree freeze.
- Cost per question in S11c.
