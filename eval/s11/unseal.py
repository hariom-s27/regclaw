"""Verify frozen S11 inputs and record their SHA-256 digests before scoring."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

from eval.s11 import freeze, grading, judge_val
from eval.s11.grading import _freeze_time
from eval.s11.ledger import now_utc_iso, write_once_json


ROOT = Path(__file__).resolve().parents[2]
RECORD_SCHEMA = "s11-unseal-v1"
RECORD_PATH = "unseal/unseal_record.json"
PUBLIC_COPY_NAME = "unseal_sha256.json"
GOLDEN_PATH = "eval/s11/golden_v1.json"
GOLDEN_MANIFEST_PATH = "eval/s11/manifests/golden_v1.json"
PRIMARY_REPEATS = range(1, 4)

# Logical names in the record stay the same when command-line paths are overridden.
FREEZE_INPUTS = {
    "grades_freeze": "grading/freeze/grades_freeze.json",
    "regrade_freeze": "grading/freeze/regrade_freeze.json",
    "labels_freeze": "judge_val/freeze/labels_freeze.json",
    "grading_export_manifest": "grading/export/export_manifest.json",
    "regrade_export_manifest": "grading/regrade/export_manifest.json",
    "judge_val_export_manifest": "judge_val/export/export_manifest.json",
    "grades_csv": "grading/export/grades.csv",
    "regrade_csv": "grading/regrade/grades.csv",
    "labels_csv": "judge_val/export/labels.csv",
}


class UnsealRefused(ValueError):
    """An unseal precondition failed with a message safe for the CLI."""


@dataclass(frozen=True)
class UnsealPaths:
    repo_root: Path
    s11_root: Path
    runs_root: Path
    judging_root: Path
    golden: Path
    golden_manifest: Path
    freeze_inputs: dict[str, Path]


def _sha_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _read_manifest(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    document = json.loads(raw)
    if not isinstance(document, dict):
        raise UnsealRefused("Invalid manifest object")
    return document, hashlib.sha256(raw).hexdigest()


def _exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _verify_freezes(paths: UnsealPaths) -> dict[str, str]:
    pins: dict[str, str] = {}
    times = {}
    exports = (
        ("grades", "grades_freeze", "grading_export_manifest", grading.FREEZE_SCHEMA, grading.EXPORT_SCHEMA,
         "grading", {"rows.json": "export/rows.json", "key/key.json": "key/key.json"}),
        ("regrade", "regrade_freeze", "regrade_export_manifest", grading.FREEZE_SCHEMA, grading.REGRADE_SCHEMA,
         "grading", {"rows.json": "regrade/rows.json", "key_regrade/key.json": "key_regrade/key.json"}),
        ("labels", "labels_freeze", "judge_val_export_manifest", judge_val.FREEZE_SCHEMA, judge_val.EXPORT_SCHEMA,
         "judge_val", {"key/key.json": "key/key.json"}),
    )
    for kind, freeze_name, export_name, freeze_schema, export_schema, folder, entries in exports:
        csv_name = f"{kind}_csv"
        frozen, freeze_sha = _read_manifest(paths.freeze_inputs[freeze_name])
        export, export_sha = _read_manifest(paths.freeze_inputs[export_name])
        csv_sha = _sha_file(paths.freeze_inputs[csv_name])
        if (frozen.get("schema") != freeze_schema or export.get("schema") != export_schema
                or frozen.get("file_sha256") != csv_sha or frozen.get("export_manifest_sha256") != export_sha):
            raise UnsealRefused("Freeze and export fingerprints do not match")
        if kind != "labels" and frozen.get("regrade") is not (kind == "regrade"):
            raise UnsealRefused("Invalid grading freeze kind")
        if kind == "grades" and export.get("practice") is not False:
            raise UnsealRefused("Main grading export is required")
        if kind == "regrade" and export.get("grading_export_manifest_sha256") != pins[
            FREEZE_INPUTS["grading_export_manifest"]
        ]:
            raise UnsealRefused("Regrade export does not match the first grading export")
        times[kind] = _freeze_time(frozen)
        pins[FREEZE_INPUTS[freeze_name]] = freeze_sha
        pins[FREEZE_INPUTS[export_name]] = export_sha
        pins[FREEZE_INPUTS[csv_name]] = csv_sha

        # The frozen export binds these digests. The files stay sealed here.
        file_shas = export.get("files_sha256")
        if not isinstance(file_shas, dict):
            raise UnsealRefused("Missing export fingerprints")
        for name, target in entries.items():
            digest = file_shas.get(name)
            if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise UnsealRefused("Invalid export fingerprint")
            pins[f"{folder}/{target}"] = digest

    if times["regrade"] - times["grades"] < timedelta(hours=24):
        raise UnsealRefused("Regrade freeze requires 24 hours after the grades freeze")
    return pins


def _pin_golden(paths: UnsealPaths) -> dict[str, str]:
    root = paths.repo_root.resolve()
    golden_rel = paths.golden.absolute().relative_to(root).as_posix()
    manifest_rel = paths.golden_manifest.absolute().relative_to(root).as_posix()
    _, golden_path, golden_name = freeze.validate_rel_path(root, golden_rel)
    _, manifest_path, _ = freeze.validate_rel_path(root, manifest_rel)
    manifest, manifest_sha = _read_manifest(manifest_path)
    entries = manifest.get("files")
    if (set(manifest) != {"schema", "created_utc", "files"} or manifest["schema"] != freeze.SCHEMA
            or not isinstance(manifest["created_utc"], str) or not manifest["created_utc"].strip()
            or not isinstance(entries, list) or len(entries) != 1):
        raise UnsealRefused("Invalid golden freeze manifest")

    # Check the fixed golden path rather than following paths supplied by the manifest.
    expected = entries[0]
    actual = freeze.file_entry(root, golden_name)
    if expected != actual or type(expected["bytes_lf"]) is not int:
        raise UnsealRefused("Golden freeze fingerprint does not match")
    raw = golden_path.read_bytes()
    lf = freeze.normalise_lf(raw)
    if len(lf) != actual["bytes_lf"] or hashlib.sha256(lf).hexdigest() != actual["sha256_lf"]:
        raise UnsealRefused("Golden freeze fingerprint does not match")
    return {GOLDEN_PATH: hashlib.sha256(raw).hexdigest(), GOLDEN_MANIFEST_PATH: manifest_sha}


def _pin_completed_runs(paths: UnsealPaths) -> dict[str, str]:
    from eval.s11.driver import SYSTEM_DIRS, systems_for_run
    from eval.s11.judging import MAIN_RUNS, load_completed_run

    pins: dict[str, str] = {}
    for number, name in enumerate(MAIN_RUNS, 1):
        run = load_completed_run(paths.runs_root / name, smoke=False)
        manifest_path = run.parts[-1] / "run_manifest.json"
        manifest, sha = _read_manifest(manifest_path)
        if manifest != run.manifest:
            raise UnsealRefused("Final run manifest changed during unseal")
        pins[f"runs/{name}/{run.parts[-1].name}/run_manifest.json"] = sha
        order = manifest.get("order")
        systems = systems_for_run(is_dev=False, run_num=number)
        if not isinstance(order, dict) or order.get("systems") != list(systems):
            raise UnsealRefused("Invalid completed run schedule")
        qids = order.get("question_ids")
        if (not isinstance(qids, list) or not qids or any(not isinstance(qid, str) or not qid for qid in qids)
                or len(set(qids)) != len(qids)):
            raise UnsealRefused("Invalid completed run schedule")

        remaining = {(system, qid) for system in systems for qid in qids}
        for part in run.parts:
            for system, directory in SYSTEM_DIRS.items():
                for source in sorted((part / directory).glob("*.json")):
                    identity = (system, source.stem)
                    if identity not in remaining:
                        raise UnsealRefused("Duplicate or unexpected saved run record")
                    remaining.remove(identity)
                    logical_path = source.relative_to(run.run_dir).as_posix()
                    pins[f"runs/{name}/{logical_path}"] = _sha_file(source)
        if remaining:
            raise UnsealRefused("Saved run records do not cover the completed schedule")
    return pins


def _attempt_manifest(
    directory: Path, *, repeat: int, attempt: int, deployment: str, inputs_sha: str,
) -> tuple[dict[str, Any], str]:
    if _exists(directory / "STOPPED"):
        raise UnsealRefused("Primary judging attempt was stopped")
    manifest, digest = _read_manifest(directory / "manifest.json")
    judge = manifest.get("judge")
    status = manifest.get("status")
    if (not isinstance(judge, dict) or judge.get("id") != "primary" or judge.get("deployment") != deployment
            or manifest.get("smoke") or type(manifest.get("repeat")) is not int or manifest["repeat"] != repeat
            or type(manifest.get("attempt")) is not int or manifest["attempt"] != attempt
            or manifest.get("inputs_sha256") != inputs_sha or status not in ("completed", "infra_failed")
            or manifest.get("repeat_invalid") is not (attempt == 2 and status == "infra_failed")):
        raise UnsealRefused("Invalid primary judging attempt manifest")
    return manifest, digest


def _pin_primary_attempts(paths: UnsealPaths) -> tuple[dict[str, str], int]:
    from eval.s11.judging import INPUTS_SCHEMA, MAIN_RUNS
    from eval.s11.ragas_inputs import JUDGE_CONFIGS

    pins: dict[str, str] = {}
    stray_attempt_count = 0
    deployment = JUDGE_CONFIGS["primary"].deployment
    for run in MAIN_RUNS:
        run_dir = paths.judging_root / run
        inputs_dir = run_dir / "inputs"
        provenance, provenance_sha = _read_manifest(inputs_dir / "inputs_manifest.json")
        inputs_sha = _sha_file(inputs_dir / "inputs.jsonl")
        if (provenance.get("schema") != INPUTS_SCHEMA or provenance.get("built_by") != "primary"
                or provenance.get("smoke") or provenance.get("inputs_sha256") != inputs_sha):
            raise UnsealRefused("Invalid primary judging inputs fingerprint")
        pins[f"judging/{run}/inputs/inputs_manifest.json"] = provenance_sha
        pins[f"judging/{run}/inputs/inputs.jsonl"] = inputs_sha

        for repeat in PRIMARY_REPEATS:
            repeat_dir = run_dir / "primary" / f"repeat_{repeat}"
            if not repeat_dir.is_dir():
                raise UnsealRefused("Required primary repeat is missing")
            first, retry = repeat_dir / "attempt_1", repeat_dir / "attempt_2"
            metadata = {"repeat": repeat, "deployment": deployment, "inputs_sha": inputs_sha}
            first_manifest, digest = _attempt_manifest(first, attempt=1, **metadata)
            base = f"judging/{run}/primary/repeat_{repeat}"
            pins[f"{base}/attempt_1/manifest.json"] = digest
            final = first
            if first_manifest["status"] == "infra_failed":
                _, digest = _attempt_manifest(retry, attempt=2, **metadata)
                pins[f"{base}/attempt_2/manifest.json"] = digest
                final = retry
            elif _exists(retry):
                stray_attempt_count += 1
            for name in ("results.json", "recorder.jsonl"):
                pins[f"{base}/{final.name}/{name}"] = _sha_file(final / name)
    return pins, stray_attempt_count


def unseal(paths: UnsealPaths, *, public_copy: Path | None = None) -> dict[str, object]:
    target = paths.s11_root / RECORD_PATH
    if _exists(target) or (public_copy is not None and _exists(public_copy)):
        raise UnsealRefused("Unseal output already exists")
    if public_copy is not None and public_copy.resolve() == target.resolve():
        raise UnsealRefused("Unseal destinations must be distinct")

    pins = _verify_freezes(paths)
    pins.update(_pin_golden(paths))
    pins.update(_pin_completed_runs(paths))
    attempt_pins, stray_attempt_count = _pin_primary_attempts(paths)
    pins.update(attempt_pins)

    from eval.s11.driver import _git_head_info
    from eval.s11.judging import MAIN_RUNS

    code_version = _git_head_info(paths.repo_root)
    commit = code_version.get("commit")
    code_version_missing = not commit
    counts = {
        "main_run_count": len(MAIN_RUNS),
        "final_repeat_count": len(MAIN_RUNS) * len(PRIMARY_REPEATS),
        "pinned_file_count": len(pins),
        "stray_attempt_count": stray_attempt_count,
    }
    timestamp = now_utc_iso()
    record = {
        "schema": RECORD_SCHEMA,
        "unsealed_at_utc": timestamp,
        "code_version": {**code_version, "commit": commit or "unknown"},
        "code_version_missing": code_version_missing,
        "python_version": sys.version,
        "artifact_sha256": dict(sorted(pins.items())),
        **counts,
    }
    write_once_json(target, record)
    summary: dict[str, object] = {**counts, "record_sha256": _sha_file(target)}
    if public_copy is not None:
        write_once_json(public_copy, {**summary, "unsealed_at_utc": timestamp, "sha256": sorted(pins.values())})
        summary["public_copy_sha256"] = _sha_file(public_copy)
    return summary


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise UnsealRefused("Invalid command arguments")


def main(argv: list[str] | None = None) -> int:
    parser = _ArgumentParser(prog="python -m eval.s11.unseal")
    parser.add_argument("--s11-root", type=Path, default=ROOT / "data/s11")
    parser.add_argument("--runs-root", type=Path)
    parser.add_argument("--judging-root", type=Path)
    for name, relative in FREEZE_INPUTS.items():
        parser.add_argument("--" + name.replace("_", "-"), type=Path, help=f"default: S11 root / {relative}")
    parser.add_argument("--golden", type=Path, default=ROOT / GOLDEN_PATH)
    parser.add_argument("--golden-manifest", type=Path, default=ROOT / GOLDEN_MANIFEST_PATH)
    parser.add_argument("--public-copy", action="store_true")
    parser.add_argument("--tracked-manifest-dir", type=Path, default=ROOT / "eval/s11/manifests/s11b3")
    try:
        args = parser.parse_args(argv)
        paths = UnsealPaths(
            repo_root=ROOT,
            s11_root=args.s11_root,
            runs_root=args.runs_root or args.s11_root / "runs",
            judging_root=args.judging_root or args.s11_root / "judging",
            golden=args.golden,
            golden_manifest=args.golden_manifest,
            freeze_inputs={name: getattr(args, name) or args.s11_root / relative
                           for name, relative in FREEZE_INPUTS.items()},
        )
        copy = args.tracked_manifest_dir / PUBLIC_COPY_NAME if args.public_copy else None
        summary = unseal(paths, public_copy=copy)
    except UnsealRefused as exc:
        print(f"REFUSED {exc}", file=sys.stderr)
        return 2
    except (OSError, ImportError, ValueError):
        print("REFUSED Cannot verify or write unseal artifacts", file=sys.stderr)
        return 2
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
