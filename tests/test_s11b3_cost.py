"""Offline tests for eval.s11.cost (HA-03): invented records, a price file in tmp_path with the rates of
pageindex/pi_prices.yaml, hand-computed Decimal expectations. No network; files only in tmp_path."""
from decimal import Decimal

import pytest

import _netguard
from eval.s11 import cost
from eval.s11.ledger import UnknownModelPriceError, load_prices

SONNET = "claude-sonnet-5-5-20261101"
HAIKU = "claude-haiku-5-5-20261101"
PRICES_YAML = """\
per_tokens: 1000000
cap_usd: 60.0
models:
  claude-sonnet-5-5: {provider: anthropic, bill_against_cap: true, input_per_1m: 2.00, output_per_1m: 10.00, cache_read_per_1m: 0.10, cache_write_5m_per_1m: 2.50}
  claude-haiku-5-5:
    provider: anthropic
    bill_against_cap: true
    prompt_tiers:
      - {max_prompt_tokens: 100000, input_per_1m: 0.10, output_per_1m: 0.50, cache_read_per_1m: 0.01, cache_write_5m_per_1m: 0.125}
      - {max_prompt_tokens: null, input_per_1m: 0.50, output_per_1m: 2.50, cache_read_per_1m: 0.05, cache_write_5m_per_1m: 0.625}
  gpt-4.1-mini: {provider: azure_openai, bill_against_cap: false}
"""


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    _netguard.block_network(monkeypatch, "s11b3 cost tests forbid network")


@pytest.fixture
def prices(tmp_path):
    path = tmp_path / "prices.yaml"
    path.write_text(PRICES_YAML, encoding="utf-8")
    return load_prices(path)


def _block(i, o, cr, cw, thinking=None):
    return {"input": i, "output": o, "cache_read": cr, "cache_write": cw, "thinking_tokens": thinking}


def _total(a, v):
    out = {k: a[k] + v[k] for k in cost.TOKEN_KINDS}
    ta, tv = a.get("thinking_tokens"), v.get("thinking_tokens")
    out["thinking_tokens"] = None if ta is None and tv is None else (ta or 0) + (tv or 0)
    return out


def _record(*, system="HY", qid="q1", answer, verifier, model=SONNET, vmodel=HAIKU, latency=12.3456, **extra):
    rec = {
        "system": system, "question_id": qid, "status": "ok",
        "model_returned": model, "verifier_model_returned": vmodel,
        "usage": {"answer": answer, "verifier": verifier, "total": _total(answer, verifier)},
        "latency_s": latency,
    }
    rec.update(extra)
    return rec


def _all_money_is_decimal_or_none(row):
    return all(v is None or (isinstance(v, Decimal) and not isinstance(v, bool)) for v in row["usd"].values())


# --------------------------------------------------------------------------- cost_usd (one call)

def test_cost_usd_sonnet(prices):
    got = cost.cost_usd(_block(1000, 500, 20000, 4000), SONNET, prices)
    assert isinstance(got, Decimal) and got == Decimal("0.0190000000")


def test_cost_usd_haiku_low_tier_at_boundary(prices):
    assert cost.cost_usd(_block(50000, 2000, 30000, 20000), HAIKU, prices) == Decimal("0.0088000000")


def test_cost_usd_haiku_high_tier(prices):
    assert cost.cost_usd(_block(100001, 1000, 0, 0), HAIKU, prices) == Decimal("0.0525005000")


def test_cache_read_and_write_priced_separately(prices):
    assert cost.cost_usd(_block(0, 0, 1_000_000, 0), SONNET, prices) == Decimal("0.1000000000")
    assert cost.cost_usd(_block(0, 0, 0, 1_000_000), SONNET, prices) == Decimal("2.5000000000")


def test_cost_usd_non_billable_returns_none(prices):
    assert cost.cost_usd(_block(1000, 500, 0, 0), "gpt-4.1-mini", prices) is None


def test_cost_usd_unknown_model_raises(prices):
    with pytest.raises(UnknownModelPriceError):
        cost.cost_usd(_block(10, 0, 0, 0), "unknown-model-x", prices)


@pytest.mark.parametrize(
    "usage",
    [
        _block(1.5, 0, 0, 0),
        _block(True, 0, 0, 0),
        _block(-1, 0, 0, 0),
        {"input": 1, "output": 0, "cache_read": 0},
    ],
    ids=["float", "bool", "negative", "missing_cache_write"],
)
def test_cost_usd_rejects_bad_tokens(prices, usage):
    with pytest.raises(ValueError):
        cost.cost_usd(usage, SONNET, prices)


def test_cost_usd_delegates_to_ledger(prices, monkeypatch):
    seen = []

    def spy(prices_arg, model, **kwargs):
        seen.append((prices_arg, model, kwargs))
        return Decimal("1.2345")

    monkeypatch.setattr(cost, "compute_actual_cost_usd", spy)
    assert cost.cost_usd(_block(1, 2, 3, 4, thinking=99), SONNET, prices) == Decimal("1.2345")
    assert seen == [(prices, SONNET, {
        "input_tokens": 1, "output_tokens": 2, "cache_read_input_tokens": 3, "cache_creation_input_tokens": 4,
    })]


# --------------------------------------------------------------------------- per_question_cost

def test_per_question_full_record(prices):
    answer = _block(1000, 500, 20000, 4000, thinking=300)
    verifier = _block(50000, 2000, 30000, 20000)
    (row,) = cost.per_question_cost([_record(answer=answer, verifier=verifier)], prices, run="main_r1")
    assert (row["system"], row["run"], row["question_id"], row["status"]) == ("HY", "main_r1", "q1", "ok")
    assert row["usd"] == {
        "answer": Decimal("0.0190000000"),
        "verifier": Decimal("0.0088000000"),
        "total": Decimal("0.0278000000"),
    }
    assert row["tokens"]["answer"] == answer and row["tokens"]["verifier"] == verifier
    assert row["tokens"]["total"] == {
        "input": 51000, "output": 2500, "cache_read": 50000, "cache_write": 24000, "thinking_tokens": 300,
    }
    assert row["calls"] is None and row["time_split"] is None and row["latency_s"] == 12.3456
    assert row["missing"] == ["calls", "time_split"]
    assert _all_money_is_decimal_or_none(row)


def test_per_question_haiku_tier_ambiguous(prices):
    rec = _record(system="WD", qid="q2", answer=_block(2000, 100, 0, 0), verifier=_block(90000, 1000, 0, 20000))
    (row,) = cost.per_question_cost([rec], prices, run="main_r1")
    assert row["usd"] == {"answer": Decimal("0.0050000000"), "verifier": None, "total": None}
    assert row["missing"] == ["calls", "haiku_tier_ambiguous", "time_split"]


def test_per_question_failed_record_zero_cost(prices):
    zero = _block(0, 0, 0, 0)
    rec = _record(answer=dict(zero), verifier=dict(zero), model=None, vmodel=None, latency=0.0,
                  status="failed:infra_twice")
    (row,) = cost.per_question_cost([rec], prices, run="main_r1")
    assert row["usd"] == {"answer": Decimal("0"), "verifier": Decimal("0"), "total": Decimal("0")}
    assert row["missing"] == ["calls", "time_split"] and row["status"] == "failed:infra_twice"
    assert _all_money_is_decimal_or_none(row)


def test_per_question_missing_answer_model(prices):
    rec = _record(answer=_block(1000, 500, 20000, 4000), verifier=_block(0, 0, 0, 0), model=None, vmodel=None)
    (row,) = cost.per_question_cost([rec], prices, run="main_r1")
    assert row["usd"] == {"answer": None, "verifier": Decimal("0"), "total": None}
    assert row["missing"] == ["answer_model", "calls", "time_split"]


def test_per_question_unknown_model_no_raise(prices):
    rec = _record(answer=_block(1000, 500, 0, 0), verifier=_block(0, 0, 0, 0), model="unknown-model-x")
    (row,) = cost.per_question_cost([rec], prices, run="main_r1")
    assert row["usd"] == {"answer": None, "verifier": Decimal("0"), "total": None}
    assert row["missing"] == ["answer_model_price", "calls", "time_split"]


def test_per_question_missing_usage_key(prices):
    answer = {"input": 1000, "output": 500, "cache_read": 0, "thinking_tokens": None}
    verifier = _block(0, 0, 0, 0)
    rec = {
        "system": "HY", "question_id": "q1", "status": "ok", "model_returned": SONNET,
        "verifier_model_returned": None, "latency_s": 1.0,
        "usage": {"answer": answer, "verifier": verifier, "total": dict(verifier)},
    }
    (row,) = cost.per_question_cost([rec], prices, run="main_r1")
    assert row["usd"]["answer"] is None and row["usd"]["total"] is None
    assert "usage.answer.cache_write" in row["missing"]


def test_per_question_hy5_no_usage(prices):
    rec = {"system": "HY5", "question_id": "q1", "status": "ok", "selected_pages": [1, 2]}
    (row,) = cost.per_question_cost([rec], prices, run="main_r1")
    assert row["tokens"] is None and row["latency_s"] is None
    assert row["usd"] == {"answer": None, "verifier": None, "total": None}
    assert row["missing"] == ["calls", "latency_s", "time_split", "usage"]


def test_per_question_run_sources(prices):
    zero = _block(0, 0, 0, 0)
    (no_run,) = cost.per_question_cost([_record(answer=dict(zero), verifier=dict(zero))], prices)
    assert no_run["run"] is None and "run" in no_run["missing"]
    rec = _record(answer=dict(zero), verifier=dict(zero), run="main_r2")
    (with_run,) = cost.per_question_cost([rec], prices, run="main_r1")
    assert with_run["run"] == "main_r2" and "run" not in with_run["missing"]


def test_per_question_duplicate_key_raises(prices):
    zero = _block(0, 0, 0, 0)
    recs = [_record(answer=dict(zero), verifier=dict(zero)), _record(answer=dict(zero), verifier=dict(zero))]
    with pytest.raises(ValueError):
        cost.per_question_cost(recs, prices, run="main_r1")
