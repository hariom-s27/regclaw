"""S11G4 replay (S11G4-10, NEW c): the S11G4 quote rule on the saved quotes of one finished S11-G dev probe run.

Usage (offline, free):
  .venv\\Scripts\\python -m eval.s11.s11g_quote_replay --run 20261227T130949Z

It reads data/runs/s11g/dev_probe/<run>/dev_probe.json (schema "s11g-dev-probe-v1") and the guideline PDF (sha256 must
equal eval.s11.golden.EXPECTED_PDF_SHA256, exactly 116 pages). It never opens the golden file, takes no lock, uses no
ledger, no model and no network, and writes no file. It reads and prints no environment value.

It rebuilds the page texts the checker saw in each item:
  kind "dev" (fix "none")               -> the real pages
  kind "fact", block "A" (fix "none")   -> place_facts(real pages)[0]
  fix "endlabel"                        -> endlabel_pages(build_wd_pages())
  fix "pagehint"                        -> build_wd_pages()
and takes every claim of every round with raw_verdict "supported", a non-blank raw_quote and at least one cited page.
For each quote: old = the exact test alone (written out below); new = pi_agent.quote_check (the shared rule).

Printed: counts, item ids, round and claim numbers only. Never a quote, answer, reason, question or page number.

Exit codes:
  0  matches_saved equals quotes and newly_rejected is 0
  1  otherwise
  2  bad option, file, schema, PDF or page
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "pageindex") not in sys.path:
    sys.path.insert(0, str(ROOT / "pageindex"))

from eval.s11.golden import EXPECTED_PDF_SHA256  # noqa: E402  (a constant; the golden file is never opened)
from eval.s11.s11g_canary import build_wd_pages  # noqa: E402
from eval.s11.s11g_dev_probe import (  # noqa: E402
    DEFAULT_PROBE_ROOT,
    EXPECTED_PAGES,
    PDF_PATH,
    PROBE_SCHEMA,
    InputCheckFailed,
    endlabel_pages,
    place_facts,
)
from eval.s11.whole_doc import extract_all_pages  # noqa: E402
import pi_agent  # noqa: E402
from pi_common import sha256_file  # noqa: E402

RUN_RE = re.compile(r"[0-9]{8}T[0-9]{6}Z")
OLD_PREFIX = 80
ELLIPSES = ("...", "\u2026")


class ReplayRefused(RuntimeError):
    """An input check failed; carries only the check's name."""

    def __init__(self, check: str) -> None:
        self.check = check
        super().__init__(check)


def _old_norm(t: str) -> str:
    """The exact test's normaliser as it stood before S11G4 (pi_agent._norm), written out here on purpose."""
    return re.sub(r"\s+", " ", t).strip().lower()


def old_accepts(quote: str, cited_text: str) -> bool:
    """The exact test alone: the first 80 characters of the normalised quote are in the normalised cited text."""
    return _old_norm(quote)[:OLD_PREFIX] in _old_norm(cited_text)


def _default_pdf_sha256() -> str:
    return sha256_file(PDF_PATH)


def _default_pages() -> tuple[dict[int, str], list[int]]:
    return extract_all_pages(PDF_PATH)


def _guard(check: str, fn: Callable[[], Any]) -> Any:
    """Run fn; an expected input error becomes ReplayRefused(check), raised outside the except block."""
    failed = False
    try:
        return fn()
    except ReplayRefused:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError, InputCheckFailed):
        failed = True
    if failed:
        raise ReplayRefused(check)
    return None   # unreachable


def _load_run(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise ReplayRefused("run_file")
    doc = _guard("run_file", lambda: json.loads(path.read_text(encoding="utf-8")))
    if not isinstance(doc, dict) or doc.get("schema") != PROBE_SCHEMA:
        raise ReplayRefused("schema")
    items = doc.get("items")
    if not isinstance(items, list):
        raise ReplayRefused("schema")
    return items


def _load_pages(pdf_sha256_fn: Callable[[], str], pages_loader: Callable[[], tuple[dict[int, str], list[int]]]
                ) -> dict[int, str]:
    if _guard("pdf_sha256", pdf_sha256_fn) != EXPECTED_PDF_SHA256:
        raise ReplayRefused("pdf_sha256")

    def take() -> dict[int, str]:
        raw, _empty = pages_loader()
        return {int(p): (t or "") for p, t in raw.items()}

    pages = _guard("page_count", take)
    if set(pages) != set(range(1, EXPECTED_PAGES + 1)):
        raise ReplayRefused("page_count")
    return pages


def _page_set(item: dict[str, Any], sets: dict[str, dict[int, str]]) -> dict[int, str]:
    kind, block, fix = item["kind"], item["block"], item["fix"]
    if kind == "dev" and fix == "none":
        return sets["dev"]
    if kind == "fact" and block == "A" and fix == "none":
        return sets["fact"]
    if kind == "fact" and block == "B" and fix in ("endlabel", "pagehint"):
        return sets[fix]
    raise ReplayRefused("item_kind")


def _selected(claim: dict[str, Any]) -> bool:
    quote = claim["raw_quote"]
    return (claim["raw_verdict"] == "supported" and isinstance(quote, str) and bool(quote.strip())
            and bool(claim["pages"]))


def _replay(items: list[dict[str, Any]], sets: dict[str, dict[int, str]]) -> tuple[int, list[str]]:
    quotes = old_n = new_n = matches = longer = ellipsis = 0
    newly_acc: list[tuple[str, int, Any]] = []
    newly_rej = 0
    still_classes: Counter = Counter()
    for item in items:
        texts = _page_set(item, sets)
        for chk in item["checks"]:
            for claim in chk["claims"]:
                if not _selected(claim):
                    continue
                pages = [int(p) for p in claim["pages"]]
                if any(p not in texts for p in pages):
                    raise ReplayRefused("cited_page")
                quote = claim["raw_quote"].strip()
                joined = " ".join(texts[p] for p in pages)
                old = old_accepts(quote, joined)
                new = pi_agent.quote_check(quote, joined) == pi_agent.QUOTE_FOUND
                saved_ok = claim["final_verdict"] == "supported"
                quotes += 1
                old_n += old
                new_n += new
                matches += old == saved_ok
                if len(_old_norm(quote)) > OLD_PREFIX:
                    longer += 1
                if new and not old:
                    newly_acc.append((str(item["id"]), int(chk["round"]), claim["claim_id"]))
                if old and not new:
                    newly_rej += 1
                if not old and not new:
                    still_classes[str(claim["page_class"])] += 1
                    if any(e in quote for e in ELLIPSES):
                        ellipsis += 1
    still = sum(still_classes.values())
    lines = [
        f"quotes={quotes} old_accepted={old_n} new_accepted={new_n} newly_accepted={len(newly_acc)} "
        f"newly_rejected={newly_rej} still_rejected={still}",
        f"matches_saved={matches}",
        "still_rejected_by_page_class" + "".join(f" {k}={still_classes[k]}" for k in sorted(still_classes)),
        f"still_rejected_with_ellipsis={ellipsis}",
        f"longer_than_80={longer}",
    ]
    lines.extend(f"newly_accepted item={i} round={r} claim={c}" for i, r, c in newly_acc)
    code = 0 if matches == quotes and newly_rej == 0 else 1
    return code, lines


def run_replay(
    run: str,
    *,
    root: Path | str | None = None,
    pdf_sha256_fn: Callable[[], str] | None = None,
    pages_loader: Callable[[], tuple[dict[int, str], list[int]]] | None = None,
) -> tuple[int, list[str]]:
    """Return (exit code 0/1, output lines). Raises ReplayRefused for exit 2. Keyword arguments are test hooks only;
    defaults are resolved here at call time."""
    if not isinstance(run, str) or not RUN_RE.fullmatch(run):
        raise ReplayRefused("run_option")
    root_abs = Path(root) if root is not None else DEFAULT_PROBE_ROOT
    items = _load_run(root_abs / run / "dev_probe.json")
    real = _load_pages(pdf_sha256_fn if pdf_sha256_fn is not None else _default_pdf_sha256,
                       pages_loader if pages_loader is not None else _default_pages)
    placed = _guard("facts_placed", lambda: place_facts(real)[0])
    wd = build_wd_pages()
    sets = {"dev": real, "fact": placed, "endlabel": endlabel_pages(wd), "pagehint": wd}
    return _guard("run_file", lambda: _replay(items, sets))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.s11.s11g_quote_replay",
                                 description="S11G4 quote-rule replay on one finished S11-G dev probe run.")
    ap.add_argument("--run", required=True, help="run folder name, e.g. 20261227T130949Z")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    try:
        code, lines = run_replay(args.run)
    except ReplayRefused as exc:
        print(f"REFUSED: {exc.check}", file=sys.stderr)
        return 2
    for line in lines:
        print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())


__all__ = ["ReplayRefused", "main", "old_accepts", "run_replay"]
