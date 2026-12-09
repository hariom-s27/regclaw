"""Judge saved S11 answer records and report counts without revealing scores."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
import hashlib
import json
import logging
from pathlib import Path
import sys
from typing import Any, Callable

from eval.s11 import ragas_inputs
from eval.s11.driver import (
    DEFAULT_GOLDEN_MANIFEST_PATH,
    DEFAULT_GOLDEN_PATH,
    DEFAULT_RUNS_ROOT,
    ROOT,
    RUN_MANIFEST_SCHEMA,
    SYSTEM_DIRS,
    RealModeRequiredError,
    _PART_DIR_RE,
    _check_real_mode,
)
from eval.s11.golden import load_frozen_golden
from eval.s11.ledger import WriteOnceError, write_once_json
from eval.s11.whole_doc import extract_all_pages
from pi_common import sha256_file

DEFAULT_JUDGING_ROOT = Path("data/s11/judging")
DEFAULT_SMOKE_ROOT = Path("data/s11/judging_smoke")
INPUTS_SCHEMA = "s11-judging-inputs-v1"
MAIN_RUNS = ("main_r1", "main_r2", "main_r3")


class JudgingRefused(ValueError):
    """A judging command failed one of its preflight checks."""


@dataclass(frozen=True)
class CompletedRun:
    run_dir: Path
    parts: tuple[Path, ...]
    manifest: dict[str, Any]


def _read_manifest(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_bytes())
    except (OSError, UnicodeError, ValueError) as exc:
        raise JudgingRefused(f"Cannot read {path.name}") from exc
    if not isinstance(document, dict):
        raise JudgingRefused(f"Invalid {path.name}")
    return document


def load_completed_run(run_dir: Path, *, smoke: bool) -> CompletedRun:
    if smoke and run_dir.name != "dev_r1":
        raise JudgingRefused("Smoke requires dev_r1")
    if not smoke and run_dir.name not in MAIN_RUNS:
        raise JudgingRefused("Judging requires main_r1, main_r2, or main_r3")
    if not run_dir.is_dir():
        raise JudgingRefused("Run folder is missing")

    numbered = []
    for entry in run_dir.iterdir():
        match = _PART_DIR_RE.fullmatch(entry.name)
        if match and entry.is_dir():
            numbered.append((int(match.group(1)), entry))
    numbered.sort()
    if not numbered or [number for number, _ in numbered] != list(range(1, len(numbered) + 1)):
        raise JudgingRefused("Run requires contiguous part folders")
    part_number, final_part = numbered[-1]
    manifest = _read_manifest(final_part / "run_manifest.json")
    if (
        manifest.get("schema") != RUN_MANIFEST_SCHEMA
        or manifest.get("run_name") != run_dir.name
        or manifest.get("part_name") != final_part.name
        or manifest.get("part_number") != part_number
        or manifest.get("status") != "completed"
        or _path_exists(final_part / "STOPPED")
    ):
        raise JudgingRefused("Final part is not completed")
    return CompletedRun(run_dir, tuple(part for _, part in numbered), manifest)


def _path_exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _load_source_records(run: CompletedRun) -> tuple[list[dict[str, Any]], dict[str, str]]:
    records: dict[tuple[str, str], dict[str, Any]] = {}
    shas = {}
    for part in run.parts:
        for system, directory in SYSTEM_DIRS.items():
            for path in sorted((part / directory).glob("*.json")):
                key = (system, path.stem)
                if key in records:
                    raise WriteOnceError("Duplicate source record across run parts")
                raw = path.read_bytes()
                try:
                    record = json.loads(raw)
                except (UnicodeError, ValueError) as exc:
                    raise JudgingRefused("Invalid source record JSON") from exc
                if not isinstance(record, dict) or (record.get("system"), record.get("question_id")) != key:
                    raise JudgingRefused("Source record does not match its path")
                records[key] = record
                shas[path.relative_to(run.run_dir).as_posix()] = hashlib.sha256(raw).hexdigest()
    order = run.manifest["order"]
    expected = {(system, qid) for system in order["systems"] for qid in order["question_ids"]}
    if records.keys() != expected:
        raise JudgingRefused("Source records do not match the completed run schedule")
    return list(records.values()), shas


def prepare_judging_inputs(
    run: CompletedRun,
    inputs_dir: Path,
    *,
    golden_path: Path,
    golden_manifest_path: Path,
    smoke_root: Path | None,
    allow_build: bool,
) -> tuple[Path, Path]:
    inputs_path = inputs_dir / "inputs.jsonl"
    manifest_path = inputs_dir / "inputs_manifest.json"
    if _path_exists(inputs_dir):
        manifest = _read_manifest(manifest_path)
        if (
            manifest.get("schema") != INPUTS_SCHEMA
            or manifest.get("source_run_folder") != str(run.run_dir)
            or manifest.get("built_by") != "primary"
            or bool(manifest.get("smoke")) != (smoke_root is not None)
        ):
            raise JudgingRefused("Existing inputs do not match the source run")
        return inputs_path, manifest_path
    if not allow_build:
        raise JudgingRefused("Existing primary judging inputs are required")

    records, shas = _load_source_records(run)
    if sha256_file(golden_manifest_path) != run.manifest["golden_manifest_sha256"]:
        raise JudgingRefused("Golden manifest SHA does not match the completed run")
    golden = load_frozen_golden(golden_path, golden_manifest_path)
    pdf_path = Path(run.manifest["pdf_path"])
    if sha256_file(pdf_path) != run.manifest["pdf_sha256"] or golden["pdf_sha256"] != run.manifest["pdf_sha256"]:
        raise JudgingRefused("PDF SHA does not match the completed run")
    pages, _ = extract_all_pages(pdf_path)
    items = golden["dev" if smoke_root is not None else "test"]
    golden_by_id = {item["id"]: item for item in items}

    ragas_inputs.create_judging_folder(inputs_dir, smoke_root=smoke_root)
    assembled = ragas_inputs.build_ragas_inputs(
        records, golden_by_id, pages, run_id=run.run_dir.name, out_jsonl=inputs_path,
    )
    excluded_by_system: dict[str, dict[str, int]] = {}
    for entry in assembled["excluded"]:
        counts = excluded_by_system.setdefault(entry["system"], {})
        reason = entry["reason"]
        counts[reason] = counts.get(reason, 0) + 1
    provenance = {
        "schema": INPUTS_SCHEMA,
        "built_by": "primary",
        "source_run_folder": str(run.run_dir),
        "source_record_sha256": shas,
        "inputs_sha256": sha256_file(inputs_path),
        "line_count": len(assembled["included"]),
        "excluded_by_reason": {"not_applicable_system": 0, **assembled["excluded_by_reason"]},
        "excluded_by_system": excluded_by_system,
    }
    if smoke_root is not None:
        provenance["smoke"] = True
    write_once_json(manifest_path, provenance)
    return inputs_path, manifest_path


def resolve_judge_config(judge_id: str, repeat: int) -> ragas_inputs.JudgeConfig:
    if judge_id == "sensitivity" and repeat != 1:
        raise JudgingRefused("Sensitivity requires repeat 1")
    return ragas_inputs.JUDGE_CONFIGS[judge_id]


def _attempt_targets(
    run_root: Path,
    judge_ids: tuple[str, ...],
    *,
    repeat: int,
    attempt: int,
) -> list[tuple[ragas_inputs.JudgeConfig, Path, str | None]]:
    targets = []
    for judge_id in judge_ids:
        judge_config = resolve_judge_config(judge_id, repeat)
        repeat_root = run_root / judge_id / f"repeat_{repeat}"
        attempt_dir = repeat_root / f"attempt_{attempt}"
        if _path_exists(attempt_dir):
            raise WriteOnceError("Judging attempt already exists")
        prior_inputs_sha = None
        if attempt == 2:
            prior = repeat_root / "attempt_1"
            prior_manifest = prior / "manifest.json"
            if (
                _path_exists(prior / "STOPPED")
                or not prior_manifest.is_file()
            ):
                continue
            prior_doc = _read_manifest(prior_manifest)
            if prior_doc.get("status") != "infra_failed":
                continue
            prior_inputs_sha = prior_doc.get("inputs_sha256")
            if not isinstance(prior_inputs_sha, str):
                raise JudgingRefused("Attempt 1 is missing its input SHA")
        targets.append((judge_config, attempt_dir, prior_inputs_sha))
    if not targets:
        raise JudgingRefused("Attempt 2 requires an infra_failed attempt 1")
    return targets


def _print_summary(manifest: dict[str, Any]) -> None:
    if manifest["status"] == "stopped":
        print(f"STOPPED {manifest['stop_reason']}")
        return
    summary = {name: manifest[name] for name in (
        "counts", "metric_validity", "inputs_sha256", "request_counts", "returned_models",
    )}
    if manifest["status"] == "infra_failed":
        if manifest["repeat_invalid"]:
            summary["repeat_validity"] = {"valid": False, "reason": "infra_failed"}
        else:
            summary["attempt_validity"] = {"valid": False, "reason": "infra_failed", "retry_available": True}
    if manifest.get("smoke"):
        summary["max_prompt_tokens"] = manifest["max_prompt_tokens"]
    print(json.dumps(summary, sort_keys=True))


async def _run_attempts(
    inputs_path: Path,
    inputs_manifest: Path,
    targets: list[tuple[ragas_inputs.JudgeConfig, Path, str | None]],
    *,
    repeat: int,
    attempt: int,
    concurrency: int,
    smoke_root: Path | None,
    client_factory: Callable[..., Any] | None,
) -> int:
    status = 0
    for judge_config, out_dir, prior_inputs_sha in targets:
        overrides = {"client_factory": client_factory} if client_factory is not None else {}
        manifest = await ragas_inputs.judge_one_repeat(
            inputs_path, inputs_manifest, judge_config,
            repeat=repeat, attempt=attempt, out_dir=out_dir, concurrency=concurrency,
            smoke_root=smoke_root, prior_inputs_sha=prior_inputs_sha, **overrides,
        )
        _print_summary(manifest)
        if manifest["status"] == "stopped":
            return 1
        if manifest["status"] == "infra_failed":
            status = 1
    return status


def main(argv: list[str] | None = None, *, client_factory: Callable[..., Any] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m eval.s11.judging")
    subcommands = parser.add_subparsers(dest="command", required=True)
    judge = subcommands.add_parser("judge", help="Judge completed S11 runs using cached inputs")
    judge.add_argument("--run", required=True)
    judge.add_argument("--judge", default="primary", choices=tuple(ragas_inputs.JUDGE_CONFIGS))
    judge.add_argument("--repeat", type=int, default=1, choices=(1, 2, 3))
    judge.add_argument("--attempt", type=int, default=1, choices=(1, 2))
    judge.add_argument("--concurrency", type=int, default=1, choices=range(1, 5))
    judge.add_argument("--smoke", action="store_true")
    judge.add_argument("--real", action="store_true")
    judge.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS_ROOT)
    judge.add_argument("--judging-root", type=Path, default=DEFAULT_JUDGING_ROOT)
    judge.add_argument("--smoke-root", type=Path, default=DEFAULT_SMOKE_ROOT)
    judge.add_argument("--golden", type=Path, default=ROOT / DEFAULT_GOLDEN_PATH)
    judge.add_argument("--golden-manifest", type=Path, default=ROOT / DEFAULT_GOLDEN_MANIFEST_PATH)
    args = parser.parse_args(argv)

    log_level = logging.root.manager.disable
    try:
        _check_real_mode(real=args.real, allow_stub_for_test=client_factory is not None)
        if args.smoke and args.repeat != 1:
            raise JudgingRefused("Smoke requires repeat 1")
        if args.run not in (*MAIN_RUNS, "dev_r1"):
            raise JudgingRefused("Unknown S11 run name")
        run = load_completed_run((args.runs_root / args.run).resolve(), smoke=args.smoke)
        smoke_root = args.smoke_root.resolve() if args.smoke else None
        output_root = smoke_root if smoke_root is not None else args.judging_root.resolve()
        run_root = output_root / run.run_dir.name
        judge_ids = ("primary", "sensitivity") if args.smoke else (args.judge,)
        targets = _attempt_targets(run_root, judge_ids, repeat=args.repeat, attempt=args.attempt)
        inputs, provenance = prepare_judging_inputs(
            run, run_root / "inputs", golden_path=args.golden, golden_manifest_path=args.golden_manifest,
            smoke_root=smoke_root, allow_build=args.attempt == 1 and "primary" in judge_ids,
        )
        # Libraries may log request details and model outputs while reporting failures.
        logging.disable(logging.CRITICAL)
        return asyncio.run(_run_attempts(
            inputs, provenance, targets, repeat=args.repeat, attempt=args.attempt,
            concurrency=args.concurrency, smoke_root=smoke_root, client_factory=client_factory,
        ))
    except (RealModeRequiredError, JudgingRefused, ragas_inputs.InputValidationError) as exc:
        print(f"STOPPED {exc}", file=sys.stderr)
        return 2
    except WriteOnceError:
        print("STOPPED WriteOnceError", file=sys.stderr)
        return 3
    except Exception as exc:
        print(f"STOPPED {type(exc).__name__}", file=sys.stderr)
        return 1
    finally:
        logging.disable(log_level)


if __name__ == "__main__":
    sys.exit(main())
