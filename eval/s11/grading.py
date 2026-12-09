"""Offline, blinded S11 grading exports and write-once CSV freezes."""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import random
import re
import sys
from typing import Any

from eval.s11.ledger import WriteOnceError, now_utc_iso, write_once_json


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_S11_ROOT = ROOT / "data/s11"
DEFAULT_GOLDEN = ROOT / "eval/s11/golden_v1.json"
DEFAULT_GOLDEN_MANIFEST = ROOT / "eval/s11/manifests/golden_v1.json"
DEFAULT_TRACKED_MANIFEST_DIR = ROOT / "eval/s11/manifests/s11b3"
GRADE_SEED = "S11-v1|grade"
PRACTICE_SEED = "S11-v1|practice"
REGRADE_SEED = "S11-v1|regrade"
GRADE_HEADER = ("blind_id", "grade", "invented_specific", "session")
PRACTICE_MARKER = "PRACTICE_NEVER_SCORED.txt"
GRADE_COUNT, PRACTICE_COUNT, REGRADE_COUNT, SESSION_SIZE = 144, 9, 16, 48
EXPORT_SCHEMA = "s11-grading-export-v1"
REGRADE_SCHEMA = "s11-regrade-export-v1"
FREEZE_SCHEMA = "s11-grading-freeze-v1"


class GradingRefused(ValueError):
    """A validation message that is safe to print while scores are sealed."""


@dataclass(frozen=True)
class GradingItem:
    system: str
    run: str
    qid: str
    question: str
    answerable: bool
    reference_claims: list[str]
    gold_page_sets: list[list[int]]
    answer: str
    no_answer: bool
    code_refusal: bool


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _read_json(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    document = json.loads(raw)
    if not isinstance(document, dict):
        raise GradingRefused("Invalid grading JSON object")
    return document, _sha(raw)


def _exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _require_new(*paths: Path) -> None:
    if any(_exists(path) for path in paths):
        raise GradingRefused("Grading output already exists")


def _blind_ids(prefix: str, count: int, width: int) -> list[str]:
    return [f"{prefix}{number:0{width}d}" for number in range(1, count + 1)]


def draw_grading(
    records: list[GradingItem], *, practice: bool = False, seed: str | None = None,
) -> list[GradingItem]:
    order = sorted(records, key=lambda item: (item.system, item.run, item.qid))
    if seed is None:
        seed = PRACTICE_SEED if practice else GRADE_SEED
    random.Random(seed).shuffle(order)
    return order


def draw_regrade(blind_ids: list[str], *, seed: str = REGRADE_SEED) -> list[str]:
    rng = random.Random(seed)
    chosen = rng.sample(sorted(blind_ids), REGRADE_COUNT)
    rng.shuffle(chosen)
    return chosen


def _source_items(
    s11_root: Path, golden_path: Path, golden_manifest_path: Path, *, practice: bool,
) -> tuple[list[GradingItem], list[dict[str, Any]], str]:
    # These imports stay local so validation and freezes do not load the judging dependencies.
    from eval.s11.driver import systems_for_run
    from eval.s11.golden import GoldenValidationError, load_frozen_golden
    from eval.s11.judging import MAIN_RUNS, JudgingRefused, _load_source_records, load_completed_run

    try:
        golden = load_frozen_golden(golden_path, golden_manifest_path)
        golden_sha = _sha(golden_path.read_bytes())
        golden_manifest_sha = _sha(golden_manifest_path.read_bytes())
        items = {item["id"]: item for item in golden["dev" if practice else "test"]}
        records = []
        parts = []
        run_names = ("dev_r1",) if practice else MAIN_RUNS
        for number, run_name in enumerate(run_names, 1):
            run = load_completed_run((s11_root / "runs" / run_name).resolve(), smoke=practice)
            if run.manifest.get("golden_manifest_sha256") != golden_manifest_sha:
                raise GradingRefused("Run and golden manifest SHA mismatch")
            source, _ = _load_source_records(run)
            systems = systems_for_run(is_dev=practice, run_num=number)
            expected = {(system, qid) for system in systems for qid in items}
            if {(row["system"], row["question_id"]) for row in source} != expected:
                raise GradingRefused("Saved records do not match the grading schedule")

            for part in run.parts:
                entry = {"folder": f"runs/{run_name}/{part.name}"}
                manifest = part / "run_manifest.json"
                if _exists(manifest):
                    entry["run_manifest_sha256"] = _sha(manifest.read_bytes())
                else:
                    entry.update(part_without_manifest=True, stopped_sha256=_sha((part / "STOPPED").read_bytes()))
                parts.append(entry)

            for row in source:
                system = row["system"]
                if system == "HY5":
                    continue
                qid = row["question_id"]
                item = items[qid]
                status, answer, refusal = row["status"], row["answer"], row["refusal"]
                if not isinstance(status, str) or not isinstance(answer, str) or type(refusal) is not bool:
                    raise GradingRefused("Invalid saved answer fields")
                no_answer = status != "ok"
                records.append(GradingItem(
                    system, run_name, qid, item["question"], item["answerable"],
                    item["reference_claims"], item["gold_page_sets"],
                    "[no answer produced]" if no_answer else answer, no_answer, refusal,
                ))
    except (JudgingRefused, GoldenValidationError, WriteOnceError, KeyError, TypeError, OSError) as exc:
        raise GradingRefused("Cannot verify completed grading sources") from exc
    if len(records) != (PRACTICE_COUNT if practice else GRADE_COUNT):
        raise GradingRefused("Unexpected number of saved answers")
    return records, parts, golden_sha


def _row_flags(item: GradingItem) -> dict[str, Any]:
    return {
        "type": "answerable" if item.answerable else "unanswerable",
        "no_answer": item.no_answer,
        "code_refusal": item.code_refusal,
    }


def _view_entry(blind_id: str, item: GradingItem) -> str:
    item_type = _row_flags(item)["type"]
    lines = [f"## {blind_id}", "", f"Type: {item_type}", "", item.question, ""]
    if item.answerable:
        lines.extend(["Reference claims:", ""])
        lines.extend(f"{number}. {claim}" for number, claim in enumerate(item.reference_claims, 1))
        lines.extend(["", f"Gold page sets: {json.dumps(item.gold_page_sets)}", ""])
    longest = max((len(run) for run in re.findall(r"`+", item.answer)), default=0)
    fence = "`" * max(3, longest + 1)
    separator = "" if item.answer.endswith(("\n", "\r")) else "\n"
    lines.extend([f"{fence}text\n{item.answer}{separator}{fence}", "",
                  f"Code-detected refusal: {'yes' if item.code_refusal else 'no'}", "", ""])
    return "\n".join(lines)


def _main_views(items: dict[str, GradingItem]) -> tuple[dict[str, bytes], dict[str, dict[str, Any]]]:
    views = {}
    rows = {}
    ordered_items = list(items.items())
    for session, start in enumerate(range(0, GRADE_COUNT, SESSION_SIZE), 1):
        entries = ordered_items[start:start + SESSION_SIZE]
        view = "".join(_view_entry(blind_id, item) for blind_id, item in entries)
        views[f"view_s{session}.md"] = view.encode("utf-8")
        for blind_id, item in entries:
            rows[blind_id] = {**_row_flags(item), "session": session}
    return views, rows


def _template(rows: dict[str, dict[str, Any]], *, regrade: bool = False) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(GRADE_HEADER[:-1] if regrade else GRADE_HEADER)
    for blind_id, flags in rows.items():
        fields = [blind_id, "", ""]
        if not regrade:
            fields.append(flags["session"])
        writer.writerow(fields)
    return output.getvalue().encode("utf-8")


def _write_files(folder: Path, files: dict[str, bytes]) -> dict[str, str]:
    shas = {}
    for name, raw in files.items():
        with (folder / name).open("xb") as stream:
            stream.write(raw)
        shas[name] = _sha(raw)
    return shas


def export_grading(
    s11_root: Path, golden_path: Path, golden_manifest_path: Path, *, practice: bool = False,
) -> dict[str, Any]:
    grading_root = s11_root / "grading"
    folder = grading_root / ("practice" if practice else "export")
    key_folder = grading_root / ("key_practice" if practice else "key")
    _require_new(folder, key_folder)
    records, parts, golden_sha = _source_items(s11_root, golden_path, golden_manifest_path, practice=practice)
    ids = _blind_ids("P", PRACTICE_COUNT, 2) if practice else _blind_ids("G", GRADE_COUNT, 3)
    items = dict(zip(ids, draw_grading(records, practice=practice), strict=True))
    key = {
        blind_id: {"system": item.system, "run": item.run, "qid": item.qid}
        for blind_id, item in items.items()
    }
    folder.mkdir(parents=True, exist_ok=False)
    key_folder.mkdir(exist_ok=False)
    key_path = write_once_json(key_folder / "key.json", key)
    shas = {f"{key_folder.name}/key.json": _sha(key_path.read_bytes())}
    if practice:
        view = "".join(_view_entry(blind_id, item) for blind_id, item in items.items())
        shas.update(_write_files(folder, {"view_practice.md": view.encode("utf-8"),
                                          PRACTICE_MARKER: b"Practice answers are never scored.\n"}))
    else:
        views, rows = _main_views(items)
        shas.update(_write_files(folder, {**views, "grades.csv": _template(rows)}))
        rows_path = write_once_json(folder / "rows.json", rows)
        shas["rows.json"] = _sha(rows_path.read_bytes())
    missing_count = sum(part.get("part_without_manifest", False) for part in parts)
    manifest_path = write_once_json(folder / "export_manifest.json", {
        "schema": EXPORT_SCHEMA,
        "practice": practice,
        "files_sha256": shas,
        "source_parts": parts,
        "part_without_manifest_count": missing_count,
        "golden_sha256": golden_sha,
        "python_version": sys.version,
        "draw_seed": PRACTICE_SEED if practice else GRADE_SEED,
    })
    return {"rows": len(items), "parts_without_manifest": missing_count,
            "sha256": [*shas.values(), _sha(manifest_path.read_bytes())]}


def _csv_error(row: int, field: str) -> GradingRefused:
    return GradingRefused(f"CSV row {row}, field {field}")


def parse_grades(
    raw: bytes, rows: dict[str, dict[str, Any]], *, regrade: bool = False,
) -> dict[str, dict[str, str]]:
    """Validate an exact byte snapshot and report only the location of a CSV error."""
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _csv_error(raw.count(b"\n", 0, exc.start) + 1, "encoding") from exc
    bare_cr = re.search(rb"\r(?!\n)", raw)
    if bare_cr:
        raise _csv_error(raw.count(b"\n", 0, bare_cr.start()) + 1, "line_ending")
    reader = csv.reader(io.StringIO(content, newline=""), strict=True)
    header = GRADE_HEADER[:-1] if regrade else GRADE_HEADER
    parsed = {}
    row_number = 0
    try:
        if next(reader, None) != list(header):
            raise _csv_error(1, "header")
        row_number = 1
        for record in reader:
            row_number += 1
            if len(record) != len(header):
                raise _csv_error(row_number, "columns")
            values = dict(zip(header, (value.strip(" ") for value in record), strict=True))
            blind_id = values["blind_id"]
            if blind_id.startswith("P") or blind_id not in rows or blind_id in parsed:
                raise _csv_error(row_number, "blind_id")
            flags = rows[blind_id]
            grade, invented = values["grade"], values["invented_specific"]
            if flags["type"] == "answerable":
                allowed = ("0",) if flags["no_answer"] or flags["code_refusal"] else ("0", "0.5", "1")
                if grade not in allowed:
                    raise _csv_error(row_number, "grade")
                if invented:
                    raise _csv_error(row_number, "invented_specific")
            else:
                if grade:
                    raise _csv_error(row_number, "grade")
                allowed = ("no",) if flags["no_answer"] else ("yes", "no")
                if invented not in allowed:
                    raise _csv_error(row_number, "invented_specific")
            if not regrade and values["session"] != str(flags["session"]):
                raise _csv_error(row_number, "session")
            parsed[blind_id] = values
    except csv.Error as exc:
        raise _csv_error(row_number + 1, "csv") from exc
    if len(parsed) != len(rows):
        raise _csv_error(row_number + 1, "blind_id")
    return parsed


def _load_export(
    folder: Path, *, regrade: bool,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any], str]:
    if _exists(folder / PRACTICE_MARKER):
        raise GradingRefused("Practice answers cannot be scored")
    manifest, manifest_sha = _read_json(folder / "export_manifest.json")
    schema = REGRADE_SCHEMA if regrade else EXPORT_SCHEMA
    if manifest.get("schema") != schema or (not regrade and manifest.get("practice") is not False):
        raise GradingRefused("Invalid grading export manifest")
    rows, rows_sha = _read_json(folder / "rows.json")
    shas = manifest.get("files_sha256")
    if not isinstance(shas, dict) or shas.get("rows.json") != rows_sha:
        raise GradingRefused("Grading row metadata SHA mismatch")
    expected_ids = _blind_ids("R", REGRADE_COUNT, 2) if regrade else _blind_ids("G", GRADE_COUNT, 3)
    if rows.keys() != set(expected_ids):
        raise GradingRefused("Invalid grading row metadata IDs")
    for index, blind_id in enumerate(expected_ids):
        flags = rows[blind_id]
        if (not isinstance(flags, dict) or flags.get("type") not in ("answerable", "unanswerable")
                or type(flags.get("no_answer")) is not bool or type(flags.get("code_refusal")) is not bool):
            raise GradingRefused("Invalid grading row metadata fields")
        if not regrade and (type(flags.get("session")) is not int or flags["session"] != index // SESSION_SIZE + 1):
            raise GradingRefused("Invalid grading row metadata session")
    return rows, manifest, manifest_sha


def _grades_folder(s11_root: Path, regrade: bool) -> Path:
    return s11_root / "grading" / ("regrade" if regrade else "export")


def _freeze_name(regrade: bool) -> str:
    return "regrade_freeze.json" if regrade else "grades_freeze.json"


def _grade_snapshot(s11_root: Path, *, regrade: bool) -> tuple[dict[str, Any], str, str]:
    folder = _grades_folder(s11_root, regrade)
    rows, _, manifest_sha = _load_export(folder, regrade=regrade)
    raw = (folder / "grades.csv").read_bytes()
    parsed = parse_grades(raw, rows, regrade=regrade)
    counts: dict[str, Any] = {
        "valid": True,
        "rows": len(parsed),
        "by_type": {kind: sum(flags["type"] == kind for flags in rows.values())
                    for kind in ("answerable", "unanswerable")},
    }
    if not regrade:
        counts["by_session"] = {session: sum(flags["session"] == session for flags in rows.values())
                                for session in range(1, GRADE_COUNT // SESSION_SIZE + 1)}
    return counts, _sha(raw), manifest_sha


def _utc_text(now: datetime | None) -> str:
    if now is None:
        return now_utc_iso()
    if now.utcoffset() is None:
        raise GradingRefused("A timezone-aware clock is required")
    return now.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _freeze_time(document: dict[str, Any]) -> datetime:
    stamp = document.get("frozen_at_utc")
    if not isinstance(stamp, str) or "T" not in stamp or not stamp.endswith("Z"):
        raise GradingRefused("Invalid grading freeze timestamp")
    try:
        return datetime.fromisoformat(stamp)
    except ValueError as exc:
        raise GradingRefused("Invalid grading freeze timestamp") from exc


def _verify_freeze(s11_root: Path, csv_sha: str, export_sha: str, *, regrade: bool) -> dict[str, Any]:
    try:
        document, _ = _read_json(s11_root / "grading/freeze" / _freeze_name(regrade))
    except FileNotFoundError as exc:
        raise GradingRefused("Grading freeze manifest is required") from exc
    if (document.get("schema") != FREEZE_SCHEMA or document.get("regrade") is not regrade
            or document.get("file_sha256") != csv_sha or document.get("export_manifest_sha256") != export_sha):
        raise GradingRefused("Grading freeze manifest SHA mismatch")
    _freeze_time(document)
    return document


def validate_grades(s11_root: Path, *, regrade: bool = False) -> dict[str, Any]:
    counts, csv_sha, export_sha = _grade_snapshot(s11_root, regrade=regrade)
    _verify_freeze(s11_root, csv_sha, export_sha, regrade=regrade)
    return counts


def freeze_grades(
    s11_root: Path, tracked_manifest_dir: Path, *, regrade: bool = False,
    session_dates: tuple[str, ...] = (), now: datetime | None = None,
) -> dict[str, Any]:
    counts, csv_sha, export_sha = _grade_snapshot(s11_root, regrade=regrade)
    if not regrade:
        if len(session_dates) != 3 or any(not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", stamp)
                                          for stamp in session_dates):
            raise GradingRefused("Three session dates in YYYY-MM-DD format are required")
        try:
            for stamp in session_dates:
                date.fromisoformat(stamp)
        except ValueError as exc:
            raise GradingRefused("Invalid grading session date") from exc
    name = _freeze_name(regrade)
    manifest_path = s11_root / "grading/freeze" / name
    tracked_path = tracked_manifest_dir / name
    if tracked_path.resolve() == manifest_path.resolve():
        raise GradingRefused("Grading freeze destinations must be distinct")
    _require_new(manifest_path, tracked_path)
    document = {
        "schema": FREEZE_SCHEMA,
        "regrade": regrade,
        "frozen_at_utc": _utc_text(now),
        "file_sha256": csv_sha,
        "export_manifest_sha256": export_sha,
    }
    if not regrade:
        document["session_dates"] = list(session_dates)
    write_once_json(manifest_path, document)
    manifest_sha = _sha(manifest_path.read_bytes())
    write_once_json(tracked_path, {"file_sha256": csv_sha, "manifest_sha256": manifest_sha})
    return {**counts, "file_sha256": csv_sha, "manifest_sha256": manifest_sha}


def export_regrade(
    s11_root: Path, golden_path: Path, golden_manifest_path: Path, *, now: datetime | None = None,
) -> dict[str, Any]:
    folder = _grades_folder(s11_root, True)
    key_folder = s11_root / "grading/key_regrade"
    if _exists(s11_root / "unseal/unseal_record.json"):
        raise GradingRefused("Regrade export is closed after unseal")
    _require_new(folder, key_folder)
    _, csv_sha, export_sha = _grade_snapshot(s11_root, regrade=False)
    freeze = _verify_freeze(s11_root, csv_sha, export_sha, regrade=False)
    if _freeze_time({"frozen_at_utc": _utc_text(now)}) - _freeze_time(freeze) < timedelta(hours=24):
        raise GradingRefused("Regrade export requires 24 hours after the grades freeze")

    records, parts, golden_sha = _source_items(s11_root, golden_path, golden_manifest_path, practice=False)
    main_folder = _grades_folder(s11_root, False)
    original_rows, manifest, manifest_sha = _load_export(main_folder, regrade=False)
    items = dict(zip(_blind_ids("G", GRADE_COUNT, 3), draw_grading(records), strict=True))
    views, rows = _main_views(items)
    if (manifest_sha != export_sha or manifest.get("golden_sha256") != golden_sha
            or manifest.get("source_parts") != parts or manifest.get("draw_seed") != GRADE_SEED
            or rows != original_rows):
        raise GradingRefused("Original grading export no longer matches its sources")
    for name, raw in views.items():
        if _sha(raw) != manifest["files_sha256"].get(name) or (main_folder / name).read_bytes() != raw:
            raise GradingRefused("Original grading view no longer matches its sources")

    chosen = draw_regrade(list(items))
    key = dict(zip(_blind_ids("R", REGRADE_COUNT, 2), chosen, strict=True))
    regrade_rows = {new_id: _row_flags(items[old_id]) for new_id, old_id in key.items()}
    view = "".join(_view_entry(new_id, items[old_id]) for new_id, old_id in key.items())
    folder.mkdir(parents=True, exist_ok=False)
    key_folder.mkdir(exist_ok=False)
    key_path = write_once_json(key_folder / "key.json", key)
    shas = _write_files(folder, {"view.md": view.encode("utf-8"),
                                "grades.csv": _template(regrade_rows, regrade=True)})
    rows_path = write_once_json(folder / "rows.json", regrade_rows)
    shas.update({"rows.json": _sha(rows_path.read_bytes()), "key_regrade/key.json": _sha(key_path.read_bytes())})
    draw_sha = _sha(json.dumps(chosen, separators=(",", ":")).encode("utf-8"))
    path = write_once_json(folder / "export_manifest.json", {
        "schema": REGRADE_SCHEMA,
        "files_sha256": shas,
        "grading_export_manifest_sha256": export_sha,
        "drawn_id_list_sha256": draw_sha,
        "python_version": sys.version,
        "draw_seed": REGRADE_SEED,
    })
    return {"rows": len(key), "sha256": [*shas.values(), draw_sha, _sha(path.read_bytes())]}


class _GradingArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise GradingRefused("Invalid grading command arguments. Use --help for usage.")


def main(argv: list[str] | None = None) -> int:
    parser = _GradingArgumentParser(prog="python -m eval.s11.grading")
    commands = parser.add_subparsers(dest="command", required=True)
    exports = ("export", "practice-export", "regrade-export")
    freezes = ("grades-freeze", "regrade-freeze")
    for name in (*exports, *freezes, "grades-validate", "regrade-validate"):
        command = commands.add_parser(name)
        command.add_argument("--s11-root", type=Path, default=DEFAULT_S11_ROOT)
        if name in exports:
            command.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
            command.add_argument("--golden-manifest", type=Path, default=DEFAULT_GOLDEN_MANIFEST)
        if name in freezes:
            command.add_argument("--tracked-manifest-dir", type=Path, default=DEFAULT_TRACKED_MANIFEST_DIR)
        if name == "grades-freeze":
            command.add_argument("--session-dates", nargs=3, required=True)
    try:
        args = parser.parse_args(argv)
        if args.command in ("export", "practice-export"):
            result = export_grading(args.s11_root, args.golden, args.golden_manifest,
                                    practice=args.command == "practice-export")
        elif args.command == "regrade-export":
            result = export_regrade(args.s11_root, args.golden, args.golden_manifest)
        elif args.command in freezes:
            result = freeze_grades(args.s11_root, args.tracked_manifest_dir,
                                   regrade=args.command == "regrade-freeze",
                                   session_dates=tuple(getattr(args, "session_dates", ())))
        else:
            result = validate_grades(args.s11_root, regrade=args.command == "regrade-validate")
    except GradingRefused as exc:
        print(f"REFUSED {exc}", file=sys.stderr)
        return 2
    except (OSError, UnicodeError, json.JSONDecodeError, ImportError):
        print("REFUSED Cannot read or write grading artifacts or load source dependencies", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
