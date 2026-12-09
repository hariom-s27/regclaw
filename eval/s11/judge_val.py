"""Offline selection and label freezing for blinded S11 faithfulness validation."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import io
import json
from pathlib import Path
import random
import re
import sys
from typing import Any
import unicodedata

from eval.s11.grading import (
    DEFAULT_S11_ROOT,
    DEFAULT_TRACKED_MANIFEST_DIR,
    GradingRefused,
    _GradingArgumentParser,
    _blind_ids,
    _csv_error,
    _exists,
    _freeze_time,
    _read_json,
    _require_new,
    _sha,
    _write_files,
)
from eval.s11.ledger import now_utc_iso, write_once_json


STRATA = ("PI", "HY", "WD")
QUOTAS = (14, 13, 13)
DRAW_SEED = "S11-v1|judge-val"
EXPORT_SCHEMA = "s11-judge-val-export-v1"
FREEZE_SCHEMA = "s11-judge-val-labels-freeze-v1"
LABEL_HEADER = ("val_id", "label")
LABELS = ("supported", "not_supported")
FREEZE_NAME = "labels_freeze.json"


@dataclass(frozen=True)
class Statement:
    system: str
    run: str
    qid: str
    statement_index: int
    text: str
    context_sha: str
    pages: tuple[int, ...]
    verdict: int

    @property
    def normalized_text(self) -> str:
        return " ".join(unicodedata.normalize("NFKC", self.text).casefold().split())

    @property
    def identity(self) -> tuple[str, str, str, int]:
        return self.system, self.run, self.qid, self.statement_index


def context_sha256(retrieved_contexts: list[str]) -> str:
    """Hash the ordered context list independently of the full scoring input."""
    return _sha(json.dumps(retrieved_contexts, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _attempt_manifest(
    target: Path, *, attempt: int, deployment: str, inputs_sha: str,
) -> tuple[dict[str, Any], str]:
    if _exists(target / "STOPPED"):
        raise GradingRefused("Primary repeat was stopped")
    manifest, manifest_sha = _read_json(target / "manifest.json")
    judge = manifest.get("judge")
    status = manifest.get("status")
    if (not isinstance(judge, dict) or judge.get("id") != "primary" or judge.get("deployment") != deployment
            or manifest.get("smoke") or type(manifest.get("repeat")) is not int or manifest["repeat"] != 1
            or type(manifest.get("attempt")) is not int or manifest["attempt"] != attempt
            or manifest.get("inputs_sha256") != inputs_sha or status not in ("completed", "infra_failed")
            or manifest.get("repeat_invalid") is not (attempt == 2 and status == "infra_failed")):
        raise GradingRefused("Primary repeat manifest does not match verified inputs or attempt metadata")
    return manifest, manifest_sha


def _final_attempt(repeat_dir: Path, *, deployment: str, inputs_sha: str) -> tuple[Path, str, bool]:
    if not repeat_dir.is_dir():
        raise GradingRefused("Primary repeat 1 folder is required for each main run")
    first = repeat_dir / "attempt_1"
    manifest, manifest_sha = _attempt_manifest(first, attempt=1, deployment=deployment, inputs_sha=inputs_sha)
    if manifest["status"] == "completed":
        return first, manifest_sha, False
    retry = repeat_dir / "attempt_2"
    if not retry.is_dir():
        raise GradingRefused("Primary repeat 1 retry is pending")
    manifest, manifest_sha = _attempt_manifest(retry, attempt=2, deployment=deployment, inputs_sha=inputs_sha)
    return retry, manifest_sha, manifest["repeat_invalid"]


def _included_items(rows: list[dict[str, Any]], run: str) -> dict[tuple[str, str], tuple[str, tuple[int, ...]]]:
    included = {}
    for row in rows:
        identity = (row["system"], row["question_id"])
        pages, contexts = row.get("kept_pages"), row["retrieved_contexts"]
        if (row["run_id"] != run or identity in included or not isinstance(pages, list)
                or len(pages) != len(contexts) or any(type(page) is not int or page < 1 for page in pages)):
            raise GradingRefused("Verified judging input has invalid item or context metadata")
        included[identity] = (context_sha256(contexts), tuple(pages))
    return included


def _recorder_statements(
    raw: bytes, run: str, included: dict[tuple[str, str], tuple[str, tuple[int, ...]]],
) -> list[Statement]:
    if not raw:
        return []
    pool = []
    seen_items = set()
    for line in raw.removesuffix(b"\n").split(b"\n"):
        try:
            record = json.loads(line)
        except (UnicodeError, ValueError) as exc:
            raise GradingRefused("Invalid judge recorder JSONL") from exc
        if not isinstance(record, dict):
            raise GradingRefused("Invalid judge recorder row")
        if record.get("metric") != "faithfulness" or record.get("response_model") != "NLIStatementOutput":
            continue
        system, qid = record.get("system"), record.get("question_id")
        if (record.get("run_id") != run or type(record.get("repeat")) is not int or record["repeat"] != 1
                or system not in STRATA or not isinstance(qid, str)):
            raise GradingRefused("Invalid faithfulness recorder item metadata")
        identity = (system, qid)
        if identity not in included:
            continue
        if identity in seen_items:
            raise GradingRefused("Duplicate faithfulness verdict output for one item")
        seen_items.add(identity)
        payload = record.get("output")
        if not isinstance(payload, dict) or not isinstance(payload.get("statements"), list):
            raise GradingRefused("Invalid faithfulness verdict output")
        context_sha, pages = included[identity]
        for index, item in enumerate(payload["statements"]):
            if (not isinstance(item, dict) or not isinstance(item.get("statement"), str)
                    or type(item.get("verdict")) is not int or item["verdict"] not in (0, 1)):
                raise GradingRefused("Invalid faithfulness statement or verdict")
            pool.append(Statement(system, run, qid, index, item["statement"], context_sha, pages, item["verdict"]))
    return pool


def load_pool(judging_root: Path) -> tuple[list[Statement], dict[str, dict[str, str]], int]:
    # Labels commands stay available without the optional judging dependencies.
    from eval.s11.judging import INPUTS_SCHEMA, MAIN_RUNS
    from eval.s11.ragas_inputs import InputValidationError, JUDGE_CONFIGS, load_verified_inputs

    repeat_dirs = {run: judging_root / run / "primary/repeat_1" for run in MAIN_RUNS}
    if any(not directory.is_dir() for directory in repeat_dirs.values()):
        raise GradingRefused("Primary repeat 1 folder is required for each main run")
    pool = []
    sources = {}
    invalid_repeats = 0
    for run, repeat_dir in repeat_dirs.items():
        inputs_dir = judging_root / run / "inputs"
        inputs_manifest_path = inputs_dir / "inputs_manifest.json"
        try:
            rows, provenance, inputs_sha = load_verified_inputs(inputs_dir / "inputs.jsonl", inputs_manifest_path)
        except InputValidationError as exc:
            raise GradingRefused("Cannot verify primary judging inputs") from exc
        document, inputs_manifest_sha = _read_json(inputs_manifest_path)
        if (document != provenance or provenance.get("schema") != INPUTS_SCHEMA
                or provenance.get("built_by") != "primary" or provenance.get("smoke")):
            raise GradingRefused("Invalid primary judging input provenance")
        # The judging writer puts only included rows in inputs.jsonl (ragas_inputs.py:248-256).
        included = _included_items(rows, run)
        attempt, attempt_sha, invalid = _final_attempt(
            repeat_dir, deployment=JUDGE_CONFIGS["primary"].deployment, inputs_sha=inputs_sha,
        )
        recorder = (attempt / "recorder.jsonl").read_bytes()
        sources[run] = {
            "selected_attempt": attempt.name,
            "inputs_manifest_sha256": inputs_manifest_sha,
            "attempt_manifest_sha256": attempt_sha,
            "recorder_sha256": _sha(recorder),
        }
        if invalid:
            invalid_repeats += 1
        else:
            pool.extend(_recorder_statements(recorder, run, included))
    return pool, sources, invalid_repeats


def draw_judge_val(
    pool: list[Statement], *, seed: str = DRAW_SEED,
) -> tuple[list[Statement], dict[str, list[int]]]:
    rng = random.Random(seed)
    chosen = []
    counts: dict[str, list[int]] = {key: [] for key in (
        "pool_before_dedup", "pool_after_dedup", "duplicates_removed", "drawn", "shortfall",
    )}
    for system, quota in zip(STRATA, QUOTAS, strict=True):
        ordered = sorted((item for item in pool if item.system == system),
                         key=lambda item: (item.run, item.qid, item.statement_index, item.normalized_text))
        distinct: dict[tuple[str, str], Statement] = {}
        for item in ordered:
            distinct.setdefault((item.normalized_text, item.context_sha), item)
        stratum = list(distinct.values())
        sample = stratum if len(stratum) < quota else rng.sample(stratum, quota)
        chosen.extend(sample)
        counts["pool_before_dedup"].append(len(ordered))
        counts["pool_after_dedup"].append(len(stratum))
        counts["duplicates_removed"].append(len(ordered) - len(stratum))
        counts["drawn"].append(len(sample))
        counts["shortfall"].append(quota - len(sample))
    rng.shuffle(chosen)
    return chosen, counts


def _view_entry(val_id: str, item: Statement) -> str:
    pages = "all 116 pages" if item.system == "WD" else "PDF pages " + ", ".join(map(str, item.pages))
    return f"## {val_id}\n\n{item.text}\n\nContext: {pages}\n\n"


def export_judge_val(s11_root: Path) -> dict[str, Any]:
    root = s11_root / "judge_val"
    folder, key_folder = root / "export", root / "key"
    _require_new(folder, key_folder)
    pool, sources, invalid_repeats = load_pool(s11_root / "judging")
    chosen, counts = draw_judge_val(pool)
    ids = _blind_ids("V", len(chosen), 2)
    view = "".join(_view_entry(val_id, item) for val_id, item in zip(ids, chosen, strict=True))
    template = "val_id,label\n" + "".join(f"{val_id},\n" for val_id in ids)
    key = {val_id: {"system": item.system, "run": item.run, "qid": item.qid, "statement_index": item.statement_index,
                   "context_sha256": item.context_sha, "verdict": item.verdict}
           for val_id, item in zip(ids, chosen, strict=True)}
    draw_sha = _sha(json.dumps([item.identity for item in chosen], separators=(",", ":")).encode("utf-8"))

    folder.mkdir(parents=True, exist_ok=False)
    key_folder.mkdir(exist_ok=False)
    files = _write_files(folder, {"view.md": view.encode("utf-8"), "labels.csv": template.encode("utf-8")})
    key_path = write_once_json(key_folder / "key.json", key)
    files["key/key.json"] = _sha(key_path.read_bytes())
    manifest = write_once_json(folder / "export_manifest.json", {
        "schema": EXPORT_SCHEMA,
        "files_sha256": files,
        "source_runs": sources,
        "stratum_order": list(STRATA),
        "counts": counts,
        "invalid_repeats": invalid_repeats,
        "drawn_count": len(chosen),
        "drawn_id_list_sha256": draw_sha,
        "python_version": sys.version,
        "draw_seed": DRAW_SEED,
    })
    return {**counts, "invalid_repeats": invalid_repeats, "sha256": [*files.values(), draw_sha, _sha(manifest.read_bytes())]}


def parse_labels(raw: bytes, val_ids: list[str]) -> dict[str, str]:
    """Read exact label values while keeping CSV refusals free of cell contents."""
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _csv_error(raw.count(b"\n", 0, exc.start) + 1, "encoding") from exc
    bare_cr = re.search(rb"\r(?!\n)", raw)
    if bare_cr:
        raise _csv_error(raw.count(b"\n", 0, bare_cr.start()) + 1, "line_ending")
    expected = set(val_ids)
    labels = {}
    reader = csv.reader(io.StringIO(content, newline=""), strict=True)
    row_number = 0
    try:
        if next(reader, None) != list(LABEL_HEADER):
            raise _csv_error(1, "header")
        row_number = 1
        for row in reader:
            row_number += 1
            if len(row) != len(LABEL_HEADER):
                raise _csv_error(row_number, "columns")
            val_id, label = (value.strip(" ") for value in row)
            if val_id not in expected or val_id in labels:
                raise _csv_error(row_number, "val_id")
            if label not in LABELS:
                raise _csv_error(row_number, "label")
            labels[val_id] = label
    except csv.Error as exc:
        raise _csv_error(row_number + 1, "csv") from exc
    if len(labels) != len(expected):
        raise _csv_error(row_number + 1, "val_id")
    return labels


def _label_snapshot(s11_root: Path) -> tuple[int, str, str]:
    folder = s11_root / "judge_val/export"
    export, export_sha = _read_json(folder / "export_manifest.json")
    count = export.get("drawn_count")
    if export.get("schema") != EXPORT_SCHEMA or type(count) is not int or not 0 <= count <= sum(QUOTAS):
        raise GradingRefused("Invalid judge-validation export manifest")
    raw = (folder / "labels.csv").read_bytes()
    labels = parse_labels(raw, _blind_ids("V", count, 2))
    return len(labels), _sha(raw), export_sha


def freeze_labels(s11_root: Path, tracked_manifest_dir: Path) -> dict[str, Any]:
    count, csv_sha, export_sha = _label_snapshot(s11_root)
    path = s11_root / "judge_val/freeze" / FREEZE_NAME
    tracked = tracked_manifest_dir / FREEZE_NAME
    if tracked.resolve() == path.resolve():
        raise GradingRefused("Label freeze destinations must be distinct")
    _require_new(path, tracked)
    write_once_json(path, {
        "schema": FREEZE_SCHEMA,
        "frozen_at_utc": now_utc_iso(),
        "file_sha256": csv_sha,
        "export_manifest_sha256": export_sha,
    })
    manifest_sha = _sha(path.read_bytes())
    write_once_json(tracked, {"file_sha256": csv_sha, "manifest_sha256": manifest_sha})
    return {"rows": count, "valid": True, "file_sha256": csv_sha, "manifest_sha256": manifest_sha}


def validate_labels(s11_root: Path) -> dict[str, Any]:
    count, csv_sha, export_sha = _label_snapshot(s11_root)
    try:
        manifest, _ = _read_json(s11_root / "judge_val/freeze" / FREEZE_NAME)
    except FileNotFoundError as exc:
        raise GradingRefused("Labels freeze manifest is required") from exc
    if (manifest.get("schema") != FREEZE_SCHEMA or manifest.get("file_sha256") != csv_sha
            or manifest.get("export_manifest_sha256") != export_sha):
        raise GradingRefused("Labels freeze manifest SHA mismatch")
    _freeze_time(manifest)
    return {"rows": count, "valid": True}


def main(argv: list[str] | None = None) -> int:
    parser = _GradingArgumentParser(prog="python -m eval.s11.judge_val")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("export", "labels-freeze", "labels-validate"):
        command = commands.add_parser(name)
        command.add_argument("--s11-root", type=Path, default=DEFAULT_S11_ROOT)
        if name == "labels-freeze":
            command.add_argument("--tracked-manifest-dir", type=Path, default=DEFAULT_TRACKED_MANIFEST_DIR)
    try:
        args = parser.parse_args(argv)
        if args.command == "export":
            result = export_judge_val(args.s11_root)
        elif args.command == "labels-freeze":
            result = freeze_labels(args.s11_root, args.tracked_manifest_dir)
        else:
            result = validate_labels(args.s11_root)
    except GradingRefused as exc:
        print(f"REFUSED {exc}", file=sys.stderr)
        return 2
    except (OSError, UnicodeError, json.JSONDecodeError, ImportError):
        print("REFUSED Cannot read or write judge-validation artifacts or load source dependencies", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
