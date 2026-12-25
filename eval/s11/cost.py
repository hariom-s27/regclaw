"""S11 cost per question (HA-03): pure functions over saved answer records; no I/O, no CLI.

Prices come from pageindex/pi_prices.yaml through eval.s11.ledger (load_prices, compute_actual_cost_usd); this
module adds no pricing arithmetic. Money is Decimal throughout (the ledger quantizes each result to 1e-10).

Prereg §6 fields and where they come from (eval/s11/answer.py record layout):
  tokens by kind  usage.{answer,verifier,total}.{input,output,cache_read,cache_write} (answer.py:59-79)
  dollars         cost_usd per role: answer -> model_returned, verifier -> verifier_model_returned
  latency         latency_s (answer.py:117), total only
  calls           not in the record (answer.py:59-66 drops pi_agent's count) -> always listed in "missing"
  time split      navigation / answer / check time is not recorded -> always listed in "missing"
  run             not in the record; taken from record["run"] or the run= argument, else listed in "missing"
thinking_tokens are copied but never priced on their own: output_tokens already include them.

A record sums every call of a role. For a tiered model (Haiku) the tier is chosen per call by its prompt tokens
(input + cache_read + cache_write). If the summed prompt exceeds the lowest tier's limit, the per-call tiers cannot be
told, so that role's USD is None and "haiku_tier_ambiguous" is listed; nothing is estimated.
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import sys
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.s11.ledger import (  # noqa: E402
    PriceTable,
    UnknownModelPriceError,
    compute_actual_cost_usd,
    resolve_model_spec,
)

COST_SCHEMA = "s11-cost-per-question-v1"
TOKEN_KINDS = ("input", "output", "cache_read", "cache_write")
ALWAYS_MISSING = ("calls", "time_split")
ROLES = (("answer", "model_returned"), ("verifier", "verifier_model_returned"))
TIER_AMBIGUOUS = "haiku_tier_ambiguous"


def _token_value(value: Any, where: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{where} must be a non-negative int, got {value!r}")
    return value


def _tokens(usage: Mapping[str, Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for kind in TOKEN_KINDS:
        if kind not in usage:
            raise ValueError(f"usage lacks {kind!r}")
        out[kind] = _token_value(usage[kind], kind)
    return out


def cost_usd(usage: Mapping[str, Any], model: str, prices: PriceTable) -> Decimal | None:
    """USD for one call's usage block via ledger.compute_actual_cost_usd; None for a non-billable model.

    Raises ValueError for a missing kind or a non-int/negative count, UnknownModelPriceError for an unknown model.
    """
    t = _tokens(usage)
    return compute_actual_cost_usd(
        prices,
        model,
        input_tokens=t["input"],
        output_tokens=t["output"],
        cache_read_input_tokens=t["cache_read"],
        cache_creation_input_tokens=t["cache_write"],
    )


def tier_ambiguous(usage: Mapping[str, Any], model: str, prices: PriceTable) -> bool:
    """True if the model is tiered and the summed prompt tokens exceed its lowest tier's limit."""
    t = _tokens(usage)
    spec = resolve_model_spec(prices, model)
    if not spec.bill_against_cap or not spec.prompt_tiers:
        return False
    lowest = spec.prompt_tiers[0].max_prompt_tokens
    if lowest is None:
        return False
    return t["input"] + t["cache_read"] + t["cache_write"] > lowest


def _role_usd(
    usage: Mapping[str, Any],
    role: str,
    model: Any,
    prices: PriceTable,
    missing: set[str],
) -> Decimal | None:
    # 1 block or key missing
    block = usage.get(role)
    if not isinstance(block, Mapping):
        missing.add(f"usage.{role}")
        return None
    absent = [kind for kind in TOKEN_KINDS if kind not in block]
    if absent:
        missing.update(f"usage.{role}.{kind}" for kind in absent)
        return None
    t = {kind: _token_value(block[kind], f"usage.{role}.{kind}") for kind in TOKEN_KINDS}
    # 2 all-zero block costs nothing, whatever the model
    if not any(t.values()):
        return Decimal("0")
    # 3 model not recorded
    if model is None:
        missing.add(f"{role}_model")
        return None
    # 4 unknown or non-billable model
    try:
        spec = resolve_model_spec(prices, str(model))
    except UnknownModelPriceError:
        missing.add(f"{role}_model_price")
        return None
    if not spec.bill_against_cap:
        missing.add(f"{role}_model_price")
        return None
    # 5 per-call tier cannot be told from the summed block
    if tier_ambiguous(t, str(model), prices):
        missing.add(TIER_AMBIGUOUS)
        return None
    # 6 price it
    return cost_usd(t, str(model), prices)


def per_question_cost(
    records: Iterable[Mapping[str, Any]],
    prices: PriceTable,
    *,
    run: str | None = None,
) -> list[dict[str, Any]]:
    """One row per (system, run, question_id): tokens by kind, calls, USD per role and total, latency, missing.

    record["run"] wins over the run argument. A duplicate (system, run, question_id) raises ValueError.
    """
    rows: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any, Any]] = set()
    for record in records:
        if "system" not in record or "question_id" not in record:
            raise ValueError("record lacks system or question_id")
        system = record["system"]
        question_id = record["question_id"]
        row_run = record.get("run", run)
        key = (system, row_run, question_id)
        if key in seen:
            raise ValueError(f"duplicate record for (system, run, question_id) = {key!r}")
        seen.add(key)

        missing: set[str] = set(ALWAYS_MISSING)
        if row_run is None:
            missing.add("run")

        usage = record.get("usage")
        tokens: dict[str, Any] | None
        usd: dict[str, Decimal | None] = {"answer": None, "verifier": None, "total": None}
        if usage is None:
            missing.add("usage")
            tokens = None
        else:
            if not isinstance(usage, Mapping):
                raise ValueError(f"usage of {key!r} is not a mapping")
            tokens = {name: dict(block) if isinstance(block, Mapping) else block for name, block in usage.items()}
            for role, model_field in ROLES:
                usd[role] = _role_usd(usage, role, record.get(model_field), prices, missing)
            if usd["answer"] is not None and usd["verifier"] is not None:
                usd["total"] = usd["answer"] + usd["verifier"]

        if "latency_s" in record:
            latency = record["latency_s"]
        else:
            latency = None
            missing.add("latency_s")

        rows.append({
            "system": system,
            "run": row_run,
            "question_id": question_id,
            "status": record.get("status"),
            "tokens": tokens,
            "calls": None,
            "usd": usd,
            "latency_s": latency,
            "time_split": None,
            "missing": sorted(missing),
        })
    return rows


__all__ = [
    "ALWAYS_MISSING",
    "COST_SCHEMA",
    "TIER_AMBIGUOUS",
    "TOKEN_KINDS",
    "cost_usd",
    "per_question_cost",
    "tier_ambiguous",
]
