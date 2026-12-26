"""S11G1 Part B1: provider switch, S11-G settings and prices, arm paths, tree-lane effort, Azure cached-token fix,
and the A3 freeze check. Offline: network blocked (tests/_netguard.py), files only in tmp_path, invented words only."""
from __future__ import annotations

from decimal import Decimal
import importlib
import json
import logging
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
import pytest
import yaml

from eval.s11 import driver as s11_driver  # inserts pageindex/ into sys.path (driver.py:35-36)
from eval.s11.ledger import CostLedger, UsageLogger, compute_actual_cost_usd, load_prices
from tests._netguard import block_network
from tests.test_s11b2c_driver import _setup_fixture_repo, _write_dev_effort_via_run

import pi_client
import pi_common

REPO = Path(__file__).resolve().parents[1]
S11G_SETTINGS = REPO / "pageindex" / "pi_settings_s11g.yaml"
S11G_PRICES = REPO / "pageindex" / "pi_prices_s11g.yaml"
SECRET = "test-key-not-real"
ENDPOINT = "https://quindle-res.openai.azure.com/"

# Values of every pre-existing Settings field at 04cf3ef (pi_common.py:35-77, pi_settings.yaml).
EXISTING_DEFAULTS = {
    "index_mode": "standard",
    "index_model": "anthropic/claude-sonnet-5-5",
    "summary_model": "anthropic/claude-sonnet-5-5",
    "agent_model": "claude-sonnet-5-5",
    "verifier_model": "claude-haiku-5-5",
    "toc_check_page_num": 20,
    "max_page_num_each_node": 10,
    "max_token_num_each_node": 20000,
    "if_add_node_id": "yes",
    "if_add_node_summary": "yes",
    "if_add_doc_description": "yes",
    "if_add_node_text": "no",
    "litellm_max_tokens": 16000,
    "judge_model": None,
    "judge_repeats": 3,
    "embedding_model": "text-embedding-3-small",
    "allow_unpinned_pageindex": False,
    "agent_max_turns": 12,
    "max_pages_per_fetch": 12,
    "max_pages_total": 40,
    "overview_char_budget": 24000,
    "answer_effort": "medium",
    "verifier_effort": "medium",
    "agent_max_tokens": 32000,
    "verifier_max_tokens": 16000,
    "tree_reserve_max_tokens": 32000,
    "agent_timeout_s": 600.0,
    "verifier_timeout_s": 180.0,
    "judge_timeout_s": 180.0,
}

S11G_KEYS = {
    "answer_provider": "azure_openai",
    "agent_model": "gpt-5-mini",
    "verifier_model": "gpt-5-mini",
    "answer_effort": "medium",
    "verifier_effort": "low",
    "index_mode": "standard",
    "index_model": "openai/gpt-5-mini",
    "summary_model": "openai/gpt-5-mini",
    "index_reasoning_effort": "medium",
    "litellm_max_tokens": None,
    "max_page_num_each_node": 10,
    "max_token_num_each_node": 1,
}

AZURE_OK = dict(answer_provider="azure_openai", verifier_effort="low",
                agent_model="gpt-5-mini", verifier_model="gpt-5-mini")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    for key in ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY", "OPENAI_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    block_network(monkeypatch, "s11g settings/budget tests forbid network")


def _azure_env(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", ENDPOINT)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", SECRET)


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# ----------------------------------------------------------------------------- S11G1-04 provider switch
def test_t1_default_and_repo_settings_keep_every_existing_value():
    for s in (pi_common.Settings(), pi_common.load_settings()):
        for name, expected in EXISTING_DEFAULTS.items():
            assert getattr(s, name) == expected, name
        assert s.store_dir == pi_common.ROOT / "store"
        assert s.answer_provider == "anthropic"
        assert s.index_reasoning_effort is None
    assert set(pi_common.Settings.model_fields) == set(EXISTING_DEFAULTS) | {
        "store_dir", "answer_provider", "index_reasoning_effort"}


@pytest.mark.parametrize("kwargs", [
    {"verifier_effort": "low"},                                                    # T2a
    {**AZURE_OK, "verifier_effort": "medium"},                                     # T2b
    {**AZURE_OK, "agent_model": "claude-sonnet-5-5"},                              # T2c
    {**AZURE_OK, "verifier_model": "claude-haiku-5-5"},                            # T2d
    {**AZURE_OK, "answer_provider": "openai"},                                     # T2e
    {"answer_provider": "azure_openai", "verifier_effort": "low"},                 # default Claude models
    {**AZURE_OK, "verifier_effort": "high"},
], ids=["anth-low", "az-medium", "az-agent-claude", "az-verifier-claude", "unknown-provider",
        "az-default-models", "az-high"])
def test_t2_invalid_provider_combinations_raise(kwargs):
    with pytest.raises(ValueError):
        pi_common.Settings(**kwargs)


def test_t2f_valid_azure_combination():
    s = pi_common.Settings(**AZURE_OK)
    assert (s.answer_provider, s.verifier_effort, s.agent_model, s.verifier_model) == (
        "azure_openai", "low", "gpt-5-mini", "gpt-5-mini")
    assert s.answer_effort == "medium"


def test_t3_expected_answer_models_equal_the_judging_sensitivity_entry():
    pytest.importorskip("ragas")
    ragas_inputs = importlib.import_module("eval.s11.ragas_inputs")
    sens = ragas_inputs.JUDGE_CONFIGS["sensitivity"]
    assert pi_common.EXPECTED_AZURE_ANSWER_MODELS == {sens.deployment: sens.expected_model}
    assert pi_common.EXPECTED_AZURE_ANSWER_MODELS == {"gpt-5-mini": "gpt-5-mini-2025-08-07"}


def test_t4_s11g_settings_file_keys_values_and_defaults():
    raw_text = S11G_SETTINGS.read_text(encoding="utf-8")
    assert raw_text.splitlines()[0].startswith("#")
    assert "provisional (GPT) arm S11-G" in raw_text.splitlines()[0]
    assert "other settings keep their defaults" in raw_text.splitlines()[0]
    raw = yaml.safe_load(raw_text)
    assert raw == S11G_KEYS
    s = pi_common.load_settings(S11G_SETTINGS)
    for name, expected in S11G_KEYS.items():
        assert getattr(s, name) == expected, name
    assert (s.agent_max_turns, s.max_pages_per_fetch, s.max_pages_total) == (12, 12, 40)
    assert (s.agent_max_tokens, s.verifier_max_tokens) == (32000, 16000)


# ----------------------------------------------------------------------------- S11G1-09 budget
def test_t5_s11g_prices():
    raw_text = S11G_PRICES.read_text(encoding="utf-8")
    assert ("# Source: LiteLLM 1.106.0 price map, read 2026-12-25; not confirmed on Microsoft's price page. "
            "text-embedding-3-small costs USD 0.02 per 1M input tokens and is not billed against the cap.") in raw_text
    raw = yaml.safe_load(raw_text)
    assert raw["currency"] == "USD"
    prices = load_prices(S11G_PRICES)
    assert prices.per_tokens == 1_000_000 and prices.cap_usd == Decimal("30.0")
    assert set(prices.models) == {"gpt-5-mini", "gpt-4.1-mini", "gpt-oss-120b", "text-embedding-3-small"}
    expected = {
        "gpt-5-mini": (Decimal("0.25"), Decimal("0.025"), Decimal("2.00")),
        "gpt-4.1-mini": (Decimal("0.40"), Decimal("0.10"), Decimal("1.60")),
        "gpt-oss-120b": (Decimal("0.15"), None, Decimal("0.60")),
    }
    for name, (inp, cached, out) in expected.items():
        spec = prices.models[name]
        assert spec.provider == "azure_openai" and spec.bill_against_cap is True, name
        assert (spec.input_per_1m, spec.cache_read_per_1m, spec.output_per_1m) == (inp, cached, out), name
        assert spec.cache_write_5m_per_1m is None and spec.prompt_tiers == ()
    emb = prices.models["text-embedding-3-small"]
    assert emb.provider == "azure_openai" and emb.bill_against_cap is False


def test_t6_worked_cost_example():
    prices = load_prices(S11G_PRICES)
    cost = compute_actual_cost_usd(prices, "gpt-5-mini-2025-08-07", input_tokens=200, output_tokens=300,
                                   cache_read_input_tokens=800, cache_creation_input_tokens=0)
    assert cost == Decimal("0.00067")   # (200*0.25 + 800*0.025 + 300*2.00) / 1M


def test_t7_s11g_run_paths_with_root(tmp_path):
    ledger_p, usage_p = pi_common.s11g_run_paths(tmp_path)
    assert ledger_p == tmp_path / "data" / "runs" / "s11g" / "ledger.jsonl"
    assert usage_p == tmp_path / "data" / "runs" / "s11g" / "usage.jsonl"
    assert list(tmp_path.iterdir()) == []


def test_t7b_s11g_run_paths_default_root_is_the_repo():
    ledger_p, usage_p = pi_common.s11g_run_paths()
    assert ledger_p == REPO / "data" / "runs" / "s11g" / "ledger.jsonl"
    assert usage_p == REPO / "data" / "runs" / "s11g" / "usage.jsonl"


# ----------------------------------------------------------------------------- S11G1-09 cached-token fix
def _hook_state(tmp_path, prices_path=None):
    prices = load_prices(prices_path) if prices_path is not None else None
    ledger = CostLedger(tmp_path / "ledger.jsonl", prices=prices)
    usage = UsageLogger(tmp_path / "usage.jsonl")
    return ledger, pi_client.LiteLLMHookState(ledger=ledger, usage_log=usage, tree_reserve_max_tokens=32000)


def _run_hook(state, model, prompt, cached, completion):
    entry = state.start_attempt(call_id="ltm-s11g-1", model=model,
                                messages=[{"role": "user", "content": "Vexmor plinth list?"}], kwargs={})
    resp = NS(model="returned-model", usage=NS(prompt_tokens=prompt, completion_tokens=completion,
                                               prompt_tokens_details=NS(cached_tokens=cached)))
    state.handle_success(entry, resp)


def test_t8_azure_route_bills_cached_tokens_once(tmp_path):
    ledger, state = _hook_state(tmp_path, S11G_PRICES)
    _run_hook(state, "openai/gpt-5-mini", prompt=1000, cached=800, completion=300)
    settle = [r for r in _jsonl(tmp_path / "ledger.jsonl") if r["event"] == "settle"]
    assert len(settle) == 1
    assert (settle[0]["input_tokens"], settle[0]["cache_read_input_tokens"], settle[0]["output_tokens"]) == (200, 800, 300)
    assert Decimal(str(settle[0]["actual_usd"])) == Decimal("0.00067")
    assert ledger.spent_usd == Decimal("0.00067")
    row = _jsonl(tmp_path / "usage.jsonl")[0]
    assert row["provider"] == "azure_openai"
    assert (row["input_tokens"], row["cache_read_input_tokens"], row["output_tokens"]) == (200, 800, 300)
    assert row["cost_usd"] == pytest.approx(0.00067)


def test_t8b_cached_above_prompt_clamps_to_zero_and_warns_once(tmp_path, caplog):
    _, state = _hook_state(tmp_path, S11G_PRICES)
    with caplog.at_level(logging.WARNING, logger="pageindex.client"):
        _run_hook(state, "openai/gpt-5-mini", prompt=100, cached=150, completion=10)
    row = _jsonl(tmp_path / "usage.jsonl")[0]
    assert (row["input_tokens"], row["cache_read_input_tokens"]) == (0, 150)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and r.name == "pageindex.client"]
    assert len(warnings) == 1
    msg = warnings[0].getMessage()
    assert "150" in msg and "100" in msg and "Vexmor" not in msg


def test_t9_anthropic_route_unchanged(tmp_path):
    ledger, state = _hook_state(tmp_path)   # default pi_prices.yaml
    _run_hook(state, "anthropic/claude-sonnet-5-5", prompt=1000, cached=800, completion=300)
    row = _jsonl(tmp_path / "usage.jsonl")[0]
    assert row["provider"] == "anthropic"
    assert (row["input_tokens"], row["cache_read_input_tokens"], row["output_tokens"]) == (1000, 800, 300)
    assert ledger.spent_usd == Decimal("0.00508")   # (1000*2.00 + 800*0.10 + 300*10.00) / 1M
    assert row["cost_usd"] == pytest.approx(0.00508)


# ----------------------------------------------------------------------------- S11G1-10 tree effort
def test_t10a_azure_route_adds_reasoning_effort_only_when_set(monkeypatch):
    _azure_env(monkeypatch)
    base = dict(index_model="openai/gpt-5-mini", summary_model="openai/gpt-5-mini", litellm_max_tokens=None)
    assert pi_common.index_backend(pi_common.Settings(**base, index_reasoning_effort="medium")) == {
        "api_base": "https://quindle-res.openai.azure.com/openai/v1/", "api_key": SECRET,
        "reasoning_effort": "medium"}
    assert pi_common.index_backend(pi_common.Settings(**base)) == {
        "api_base": "https://quindle-res.openai.azure.com/openai/v1/", "api_key": SECRET}
    backend = pi_common.index_backend(pi_common.load_settings(S11G_SETTINGS))
    assert backend["reasoning_effort"] == "medium"
    assert "max_tokens" not in backend and "max_completion_tokens" not in backend


def test_t10b_anthropic_route_refuses_index_effort():
    with pytest.raises(ValueError, match="Azure route only"):
        pi_common.index_backend(pi_common.Settings(index_reasoning_effort="low"))


@pytest.mark.parametrize("bad", ["minimal", "none", "", "HIGH"])
def test_t10c_unknown_index_effort_refused(bad):
    with pytest.raises(ValueError):
        pi_common.Settings(index_reasoning_effort=bad)


def test_t11_known_deployments_include_gpt_oss_120b():
    assert pi_common.KNOWN_AZURE_DEPLOYMENTS == (
        "gpt-5-mini", "gpt-4.1-mini", "o4-mini", "text-embedding-3-small", "gpt-oss-120b")
    pi_common.check_deployment_names({"judge": "gpt-oss-120b"})


# ----------------------------------------------------------------------------- S11G1-10 offline LiteLLM body
class _OfflineEncoding:
    """Stand-in tokenizer (copied from tests/test_s11b3_litellm_body.py) so tiktoken is never downloaded."""

    name = "offline-test-encoding"

    def encode(self, text, *args, **kwargs):
        return list(range(len(str(text).split())))

    def decode(self, tokens, *args, **kwargs):
        return " ".join("tok" for _ in tokens)


AZURE_REPLY = {
    "id": "chatcmpl-quindle-1",
    "object": "chat.completion",
    "created": 1766620800,
    "model": "gpt-5-mini-2025-08-07",
    "choices": [{"index": 0, "finish_reason": "stop",
                 "message": {"role": "assistant", "content": "{\"plinth\": \"Vexmor\"}"}}],
    "usage": {"prompt_tokens": 1000, "completion_tokens": 300, "total_tokens": 1300,
              "prompt_tokens_details": {"cached_tokens": 800},
              "completion_tokens_details": {"reasoning_tokens": 200}},
}


def test_t12_litellm_body_for_azure_tree_call(monkeypatch, tmp_path):
    litellm = pytest.importorskip("litellm")
    openai = pytest.importorskip("openai")
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    litellm_main = importlib.import_module("litellm.main")
    monkeypatch.setattr(litellm_main, "_encoding_cache", _OfflineEncoding())
    from litellm.litellm_core_utils.logging_worker import GLOBAL_LOGGING_WORKER

    for attr in ("_queue", "_worker_task", "_sem", "_bound_loop"):
        monkeypatch.setattr(GLOBAL_LOGGING_WORKER, attr, None)

    _azure_env(monkeypatch)
    backend = pi_common.index_backend(pi_common.load_settings(S11G_SETTINGS))
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append({"path": request.url.path, "body": json.loads(request.content.decode("utf-8"))})
        return httpx.Response(200, json=AZURE_REPLY)

    client = openai.OpenAI(api_key=SECRET, base_url=backend["api_base"], max_retries=0,
                           http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    ledger = CostLedger(tmp_path / "ledger.jsonl", prices=load_prices(S11G_PRICES))
    usage = UsageLogger(tmp_path / "usage.jsonl")
    pageindex_kwargs = {
        "model": "openai/gpt-5-mini",
        "messages": [{"role": "user", "content": "List the Vexmor plinths of the Quindle yard as JSON."}],
        "drop_params": True,
        "max_retries": 0,
        **backend,
    }
    with pi_client.litellm_usage_logger(ledger, usage, settle_timeout_s=0.05, call_timeout_s=1200):
        resp = litellm.completion(**pageindex_kwargs, client=client)

    assert resp.choices[0].message.content == "{\"plinth\": \"Vexmor\"}"
    assert len(captured) == 1
    assert captured[0]["path"].endswith("/openai/v1/chat/completions")
    body = captured[0]["body"]
    assert body["model"] == "gpt-5-mini"
    assert body["reasoning_effort"] == "medium"
    assert "max_tokens" not in body and "max_completion_tokens" not in body
    assert SECRET not in json.dumps(body)
    assert ledger.spent_usd == Decimal("0.00067")
    row = _jsonl(tmp_path / "usage.jsonl")[0]
    assert row["provider"] == "azure_openai"
    assert (row["input_tokens"], row["cache_read_input_tokens"], row["output_tokens"]) == (200, 800, 300)


# ----------------------------------------------------------------------------- S11G1-11 A3 freeze check
def test_t13a_freeze_list_includes_a3_after_a2(tmp_path):
    fm = s11_driver.FREEZE_MANIFESTS
    assert len(fm) == 6
    i2 = fm.index("eval/s11/manifests/prereg_addendum_a2.json")
    assert fm[i2 + 1] == "eval/s11/manifests/prereg_addendum_a3.json"
    fix = _setup_fixture_repo(tmp_path)
    out = s11_driver._verify_freeze_manifests(fm, repo_root=fix["root"])
    assert set(out) == set(fm)


def test_t13b_changed_a3_file_makes_driver_refuse(tmp_path):
    fix = _setup_fixture_repo(tmp_path)
    (tmp_path / "specs" / "S11_PREREG_ADDENDUM_A3.md").write_text("a3 changed\n", encoding="utf-8")
    with pytest.raises(s11_driver.DriverValidationError, match="prereg_addendum_a3"):
        _write_dev_effort_via_run(fix)
    assert not fix["runs_root"].exists()
    assert not fix["ledger_path"].exists()
