"""Produce write-once S11 statistics from verified local artifacts."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
from typing import Any

from eval.s10.agreement import cohen_kappa, po
from eval.s11 import freeze, golden, grading, judge_val, metrics
from eval.s11.ledger import now_utc_iso, write_once_json
from eval.s11.unseal import (
    FREEZE_INPUTS, GOLDEN_MANIFEST_PATH, GOLDEN_PATH, PRIMARY_REPEATS,
    RECORD_PATH, RECORD_SCHEMA, UnsealPaths,
)


ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "s11-stats-v1"
FIXTURE_MARKER = "S11_FIXTURE_TREE.txt"
OUTPUT_DIR = "stats/final"
PUBLIC_COPY_NAME = "stats_sha256.json"
GRADE_ROWS = "grading/export/rows.json"
REGRADE_ROWS = "grading/regrade/rows.json"
GRADE_KEY = "grading/key/key.json"
REGRADE_KEY = "grading/key_regrade/key.json"
LABEL_KEY = "judge_val/key/key.json"
ADDITIONAL_INPUTS = (GRADE_ROWS, REGRADE_ROWS, GRADE_KEY, REGRADE_KEY, LABEL_KEY)
SYSTEMS = judge_val.STRATA
SIGN_UNDEFINED = "undefined (no non-tied questions)"
HIT_DEFINITION = "hit = (· ∩ U ≠ ∅)"
WILSON_Z = 1.959964
PART = re.compile(r"part_([0-9]+)")
RUN_ARTIFACT = re.compile(r"runs/(main_r[123])/part_[0-9]+/(?:run_manifest\.json|(?:pi|hy|wd|hy5)/[\w-]+\.json)")
JUDGING_ARTIFACT = re.compile(
    r"judging/(main_r[123])/(?:inputs/(?:inputs\.jsonl|inputs_manifest\.json)|"
    r"primary/repeat_[123]/attempt_[12]/(?:manifest\.json|results\.json|recorder\.jsonl))"
)


class StatsRefused(ValueError):
    """A statistics precondition failed with a message safe for the CLI."""


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sha_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _object(raw: bytes) -> dict[str, Any]:
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise StatsRefused("Invalid statistics input object")
    return payload


def _within(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise StatsRefused("Artifact path escapes its input or output root")
    return resolved


def _fixture_root(path: Path, repo_root: Path) -> Path:
    root = path.resolve()
    folded = tuple(part.casefold() for part in root.parts)
    data = tuple(part.casefold() for part in (repo_root / "data").resolve().parts)
    if folded[:len(data)] == data or ("data", "s11") in zip(folded, folded[1:]):
        raise StatsRefused("Fixture path overlaps the local data tree")
    if not _within(root / FIXTURE_MARKER, root).is_file():
        raise StatsRefused("Fixture marker is required")
    return root


def _fixed_paths(paths: UnsealPaths) -> dict[str, Path]:
    fixed = {logical: paths.freeze_inputs[name] for name, logical in FREEZE_INPUTS.items()}
    fixed.update({name: paths.s11_root / name for name in ADDITIONAL_INPUTS})
    fixed[GOLDEN_PATH] = paths.golden
    fixed[GOLDEN_MANIFEST_PATH] = paths.golden_manifest
    return fixed


@dataclass(frozen=True)
class VerifiedArtifacts:
    raw: dict[str, bytes]
    digests: dict[str, str]
    record_sha: str | None = None

    def require(self, name: str) -> bytes:
        if name not in self.raw:
            raise StatsRefused("Required input is absent from the verified artifacts")
        return self.raw[name]

    def object(self, name: str) -> dict[str, Any]:
        return _object(self.require(name))


def _final_primary_attempt(artifacts: VerifiedArtifacts, run: str, repeat: int) -> str:
    prefix = f"judging/{run}/primary/repeat_{repeat}"
    status = artifacts.object(f"{prefix}/attempt_1/manifest.json").get("status")
    if status == "completed":
        return f"{prefix}/attempt_1"
    if status == "infra_failed":
        return f"{prefix}/attempt_2"
    raise StatsRefused("Invalid primary attempt in the unseal inventory")


def _require_primary_inventory(artifacts: VerifiedArtifacts) -> dict[tuple[str, int], str]:
    from eval.s11.judging import MAIN_RUNS

    expected = set()
    selected = {}
    for run in MAIN_RUNS:
        prefix = f"judging/{run}"
        expected.update(f"{prefix}/inputs/{name}" for name in ("inputs.jsonl", "inputs_manifest.json"))
        for repeat in PRIMARY_REPEATS:
            expected.add(f"{prefix}/primary/repeat_{repeat}/attempt_1/manifest.json")
            final = _final_primary_attempt(artifacts, run, repeat)
            selected[run, repeat] = final
            expected.update(f"{final}/{name}" for name in ("manifest.json", "results.json", "recorder.jsonl"))
    if expected != {name for name in artifacts.digests if name.startswith("judging/")}:
        raise StatsRefused("Incomplete primary judging inventory")
    return selected


def _verify_pins(paths: UnsealPaths) -> VerifiedArtifacts:
    record_raw = (paths.s11_root / RECORD_PATH).read_bytes()
    record = _object(record_raw)
    pins = record.get("artifact_sha256")
    stamp = record.get("unsealed_at_utc")
    counts = ("main_run_count", "final_repeat_count", "pinned_file_count", "stray_attempt_count")
    if (record.get("schema") != RECORD_SCHEMA or not isinstance(stamp, str) or "T" not in stamp
            or not stamp.endswith("Z") or not isinstance(pins, dict)
            or any(type(record.get(name)) is not int or record[name] < 0 for name in counts)
            or record["pinned_file_count"] != len(pins)
            or not isinstance(record.get("code_version"), dict) or type(record.get("code_version_missing")) is not bool
            or not isinstance(record.get("python_version"), str)):
        raise StatsRefused("Invalid unseal record")
    datetime.fromisoformat(stamp)
    fixed = _fixed_paths(paths)
    if not fixed.keys() <= pins.keys():
        raise StatsRefused("Required input is absent from the unseal record")

    raw: dict[str, bytes] = {}
    for name, expected in pins.items():
        if not isinstance(expected, str) or re.fullmatch(r"[0-9a-f]{64}", expected) is None:
            raise StatsRefused("Invalid unseal fingerprint")
        if name in fixed:
            path = fixed[name]
            keep = True
        elif RUN_ARTIFACT.fullmatch(name):
            path = _within(paths.runs_root / name.removeprefix("runs/"), paths.runs_root)
            keep = True
        elif JUDGING_ARTIFACT.fullmatch(name):
            path = _within(paths.judging_root / name.removeprefix("judging/"), paths.judging_root)
            keep = not name.endswith("/recorder.jsonl")
        else:
            raise StatsRefused("Unexpected artifact in the unseal record")
        if keep:
            raw[name] = path.read_bytes()
            actual = _sha(raw[name])
        else:
            actual = _sha_file(path)
        if actual != expected:
            raise StatsRefused("Pinned artifact fingerprint does not match")

    artifacts = VerifiedArtifacts(raw, pins, _sha(record_raw))
    _require_primary_inventory(artifacts)
    return artifacts


def _fixture_artifacts(paths: UnsealPaths) -> VerifiedArtifacts:
    from eval.s11.driver import SYSTEM_DIRS
    from eval.s11.judging import MAIN_RUNS

    files = _fixed_paths(paths)
    root = paths.s11_root
    for run in MAIN_RUNS:
        run_dir = _within(paths.runs_root / run, root)
        parts = []
        for entry in run_dir.iterdir():
            match = PART.fullmatch(entry.name)
            if match and _within(entry, root).is_dir():
                parts.append((int(match[1]), entry))
        parts.sort()
        if not parts or [number for number, _ in parts] != list(range(1, len(parts) + 1)):
            raise StatsRefused("Fixture requires contiguous run parts")
        final = parts[-1][1]
        stopped = final / "STOPPED"
        if stopped.exists() or stopped.is_symlink():
            raise StatsRefused("Fixture final run part is stopped")
        files[f"runs/{run}/{final.name}/run_manifest.json"] = final / "run_manifest.json"
        for _, part in parts:
            for directory in SYSTEM_DIRS.values():
                folder = _within(part / directory, root)
                for source in sorted(folder.glob("*.json")):
                    files[f"runs/{run}/{part.name}/{directory}/{source.name}"] = source
    raw = {name: _within(path, root).read_bytes() for name, path in files.items()}
    artifacts = VerifiedArtifacts(raw, {name: _sha(payload) for name, payload in raw.items()})

    def capture(name: str, *, keep: bool = True) -> None:
        if name in artifacts.digests:
            return
        path = _within(root / name, root)
        if keep:
            payload = path.read_bytes()
            artifacts.raw[name] = payload
            artifacts.digests[name] = _sha(payload)
        else:
            artifacts.digests[name] = _sha_file(path)

    for run in MAIN_RUNS:
        for name in ("inputs.jsonl", "inputs_manifest.json"):
            capture(f"judging/{run}/inputs/{name}")
        for repeat in PRIMARY_REPEATS:
            first = f"judging/{run}/primary/repeat_{repeat}/attempt_1"
            capture(f"{first}/manifest.json")
            final = _final_primary_attempt(artifacts, run, repeat)
            for attempt in {first, final}:
                stopped = _within(root / attempt, root) / "STOPPED"
                if stopped.exists() or stopped.is_symlink():
                    raise StatsRefused("Fixture primary judging attempt is stopped")
            capture(f"{final}/manifest.json")
            capture(f"{final}/results.json")
            capture(f"{final}/recorder.jsonl", keep=False)
    return artifacts


def _golden_items(artifacts: VerifiedArtifacts) -> dict[str, dict[str, Any]]:
    raw = artifacts.require(GOLDEN_PATH)
    manifest = artifacts.object(GOLDEN_MANIFEST_PATH)
    entries = manifest.get("files")
    lf = freeze.normalise_lf(raw)
    if (manifest.get("schema") != freeze.SCHEMA or not isinstance(entries, list) or len(entries) != 1
            or not isinstance(entries[0], dict) or entries[0].get("sha256_lf") != _sha(lf)
            or entries[0].get("bytes_lf") != len(lf)):
        raise StatsRefused("Golden freeze fingerprint does not match")
    golden_doc = golden.validate_frozen_doc(_object(raw))
    return {item["id"]: item for item in golden_doc["test"]}


def _load_run_records(
    artifacts: VerifiedArtifacts, items: dict[str, dict[str, Any]],
) -> dict[tuple[str, str, str], dict[str, Any]]:
    from eval.s11.driver import RUN_MANIFEST_SCHEMA, SYSTEM_DIRS, systems_for_run
    from eval.s11.judging import MAIN_RUNS

    records = {}
    system_for_dir = {directory: system for system, directory in SYSTEM_DIRS.items()}
    for number, run in enumerate(MAIN_RUNS, 1):
        prefix = f"runs/{run}/"
        names = [name for name in artifacts.raw if name.startswith(prefix)]
        manifests = [name for name in names if name.endswith("/run_manifest.json")]
        if len(manifests) != 1:
            raise StatsRefused("Required final run manifest is absent or ambiguous")
        manifest_name = manifests[0]
        manifest = artifacts.object(manifest_name)
        final_part = manifest_name.split("/")[2]
        part_number = int(final_part.removeprefix("part_"))
        systems = systems_for_run(is_dev=False, run_num=number)
        order = manifest.get("order")
        qids = order.get("question_ids") if isinstance(order, dict) else None
        if (manifest.get("schema") != RUN_MANIFEST_SCHEMA or manifest.get("run_name") != run
                or manifest.get("part_name") != final_part or manifest.get("part_number") != part_number
                or manifest.get("status") != "completed" or not isinstance(qids, list)
                or any(not isinstance(qid, str) for qid in qids) or len(qids) != len(items)
                or set(qids) != items.keys() or order.get("systems") != list(systems)
                or manifest.get("golden_manifest_sha256") != artifacts.digests[GOLDEN_MANIFEST_PATH]):
            raise StatsRefused("Completed run does not match the golden schedule")
        remaining = {(run, system, qid) for system in systems for qid in qids}
        for name in names:
            if name == manifest_name:
                continue
            _, _, part, directory, filename = name.split("/")
            system = system_for_dir[directory]
            identity = run, system, filename.removesuffix(".json")
            record = artifacts.object(name)
            if (identity not in remaining or not 1 <= int(part.removeprefix("part_")) <= part_number
                    or (record.get("system"), record.get("question_id")) != identity[1:]):
                raise StatsRefused("Saved record does not match the completed run schedule")
            if system != "HY5" and (not isinstance(record.get("answer"), str)
                                    or not isinstance(record.get("status"), str)
                                    or type(record.get("refusal")) is not bool):
                raise StatsRefused("Invalid saved answer fields")
            pages = record.get("selected_pages" if system == "HY5" else "pages_given", [])
            if not isinstance(pages, list) or any(type(page) is not int for page in pages):
                raise StatsRefused("Invalid saved retrieval pages")
            remaining.remove(identity)
            records[identity] = record
        if remaining:
            raise StatsRefused("Saved records do not cover the completed run schedule")
    return records


def _check_export_links(artifacts: VerifiedArtifacts) -> None:
    layout = (
        ("grades", "grading_export_manifest", grading.FREEZE_SCHEMA, grading.EXPORT_SCHEMA,
         {"rows.json": GRADE_ROWS, "key/key.json": GRADE_KEY}),
        ("regrade", "regrade_export_manifest", grading.FREEZE_SCHEMA, grading.REGRADE_SCHEMA,
         {"rows.json": REGRADE_ROWS, "key_regrade/key.json": REGRADE_KEY}),
        ("labels", "judge_val_export_manifest", judge_val.FREEZE_SCHEMA, judge_val.EXPORT_SCHEMA,
         {"key/key.json": LABEL_KEY}),
    )
    for kind, export_name, freeze_schema, export_schema, pinned_files in layout:
        export_path = FREEZE_INPUTS[export_name]
        export = artifacts.object(export_path)
        frozen = artifacts.object(FREEZE_INPUTS[f"{kind}_freeze"])
        files = export.get("files_sha256")
        if (frozen.get("schema") != freeze_schema or export.get("schema") != export_schema
                or frozen.get("file_sha256") != artifacts.digests[FREEZE_INPUTS[f"{kind}_csv"]]
                or frozen.get("export_manifest_sha256") != artifacts.digests[export_path]
                or not isinstance(files, dict)
                or any(files.get(name) != artifacts.digests[path] for name, path in pinned_files.items())):
            raise StatsRefused("Frozen statistics inputs do not match their export fingerprints")
        if kind != "labels" and frozen.get("regrade") is not (kind == "regrade"):
            raise StatsRefused("Invalid grading freeze kind")
        if kind == "grades" and (export.get("practice") is not False
                                 or export.get("golden_sha256") != artifacts.digests[GOLDEN_PATH]):
            raise StatsRefused("Grading export does not match the main golden")
        if kind == "regrade" and export.get("grading_export_manifest_sha256") != artifacts.digests[
            FREEZE_INPUTS["grading_export_manifest"]
        ]:
            raise StatsRefused("Regrade export does not match the first grading export")


@dataclass(frozen=True)
class CoreInputs:
    items: dict[str, dict[str, Any]]
    records: dict[tuple[str, str, str], dict[str, Any]]
    grades: dict[tuple[str, str, str], dict[str, str]]
    regrade_pairs: list[tuple[bool, str, str]]
    judge_tables: dict[str, list[list[int]]]
    shortfalls: dict[str, int]


def _load_grades(
    artifacts: VerifiedArtifacts,
    items: dict[str, dict[str, Any]],
    records: dict[tuple[str, str, str], dict[str, Any]],
) -> tuple[dict[tuple[str, str, str], dict[str, str]], list[tuple[bool, str, str]]]:
    rows = artifacts.object(GRADE_ROWS)
    regrade_rows = artifacts.object(REGRADE_ROWS)
    key = artifacts.object(GRADE_KEY)
    regrade_key = artifacts.object(REGRADE_KEY)
    grade_ids = [f"G{number:03d}" for number in range(1, grading.GRADE_COUNT + 1)]
    regrade_ids = {f"R{number:02d}" for number in range(1, grading.REGRADE_COUNT + 1)}
    if rows.keys() != key.keys() or rows.keys() != set(grade_ids) or regrade_rows.keys() != regrade_ids:
        raise StatsRefused("Invalid grading row or key coverage")
    if (regrade_key.keys() != regrade_rows.keys()
            or any(not isinstance(old, str) or old not in key for old in regrade_key.values())
            or len(set(regrade_key.values())) != len(regrade_key)):
        raise StatsRefused("Invalid regrade key coverage")

    expected = {identity for identity in records if identity[1] in SYSTEMS}
    identities = {}
    for index, blind_id in enumerate(grade_ids):
        mapping = key[blind_id]
        if not isinstance(mapping, dict) or any(not isinstance(mapping.get(field), str)
                                               for field in ("run", "system", "qid")):
            raise StatsRefused("Invalid grading key entry")
        identity = mapping["run"], mapping["system"], mapping["qid"]
        if identity not in expected:
            raise StatsRefused("Invalid grading key coverage")
        expected.remove(identity)
        identities[blind_id] = identity
        record = records[identity]
        row = rows[blind_id]
        question_type = "answerable" if items[identity[2]]["answerable"] else "unanswerable"
        if (not isinstance(row, dict) or row.get("type") != question_type
                or row.get("no_answer") is not (record["status"] != "ok")
                or row.get("code_refusal") is not record["refusal"]
                or type(row.get("session")) is not int or row["session"] != index // grading.SESSION_SIZE + 1):
            raise StatsRefused("Grade row flags do not match the saved answer")
    if expected:
        raise StatsRefused("Invalid grading key coverage")

    for new, old in regrade_key.items():
        flags = regrade_rows[new]
        if not isinstance(flags, dict) or any(flags.get(name) != rows[old][name]
                                              for name in ("type", "no_answer", "code_refusal")):
            raise StatsRefused("Regrade row flags do not match the first grade")
        if type(flags["no_answer"]) is not bool or type(flags["code_refusal"]) is not bool:
            raise StatsRefused("Invalid regrade row flags")
    first = grading.parse_grades(artifacts.require(FREEZE_INPUTS["grades_csv"]), rows)
    second = grading.parse_grades(artifacts.require(FREEZE_INPUTS["regrade_csv"]), regrade_rows, regrade=True)
    pairs = []
    for new, old in regrade_key.items():
        answerable = rows[old]["type"] == "answerable"
        field = "grade" if answerable else "invented_specific"
        pairs.append((answerable, first[old][field], second[new][field]))
    return {identities[blind_id]: grade for blind_id, grade in first.items()}, pairs


def _load_judge_validation(artifacts: VerifiedArtifacts) -> tuple[dict[str, list[list[int]]], dict[str, int]]:
    export = artifacts.object(FREEZE_INPUTS["judge_val_export_manifest"])
    count = export.get("drawn_count")
    counts = export.get("counts")
    if (type(count) is not int or not 0 <= count <= sum(judge_val.QUOTAS)
            or export.get("stratum_order") != list(SYSTEMS) or not isinstance(counts, dict)):
        raise StatsRefused("Invalid judge-validation export counts")
    ids = [f"V{number:02d}" for number in range(1, count + 1)]
    key = artifacts.object(LABEL_KEY)
    if key.keys() != set(ids):
        raise StatsRefused("Invalid judge-validation key coverage")
    labels = judge_val.parse_labels(artifacts.require(FREEZE_INPUTS["labels_csv"]), ids)
    tables = {system: [[0, 0], [0, 0]] for system in SYSTEMS}
    for val_id, label in labels.items():
        entry = key[val_id]
        if not isinstance(entry, dict):
            raise StatsRefused("Invalid judge-validation key entry")
        system, verdict = entry.get("system"), entry.get("verdict")
        if system not in SYSTEMS or type(verdict) is not int or verdict not in (0, 1):
            raise StatsRefused("Invalid judge-validation key entry")
        tables[system][int(label == "not_supported")][1 - verdict] += 1
    drawn = [sum(map(sum, tables[system])) for system in SYSTEMS]
    shortfalls = [quota - size for quota, size in zip(judge_val.QUOTAS, drawn, strict=True)]
    if (any(shortfall < 0 for shortfall in shortfalls)
            or counts.get("drawn") != drawn or counts.get("shortfall") != shortfalls):
        raise StatsRefused("Judge-validation stratum counts do not match the key")
    return tables, dict(zip(SYSTEMS, shortfalls, strict=True))


def _load_core_inputs(artifacts: VerifiedArtifacts) -> CoreInputs:
    _check_export_links(artifacts)
    items = _golden_items(artifacts)
    records = _load_run_records(artifacts, items)
    grades, pairs = _load_grades(artifacts, items, records)
    tables, shortfalls = _load_judge_validation(artifacts)
    return CoreInputs(items, records, grades, pairs, tables, shortfalls)


def sign_test(wins: int, losses: int) -> Fraction | None:
    k = wins + losses
    if not k:
        return None
    tail = sum(math.comb(k, i) for i in range(min(wins, losses) + 1))
    return min(Fraction(1), Fraction(2 * tail, 2**k))


def paired_correctness(differences: dict[str, Fraction]) -> dict[str, Any]:
    values = list(differences.values())
    wins = sum(value > 0 for value in values)
    losses = sum(value < 0 for value in values)
    k = wins + losses
    return {
        "n": len(values), "wins": wins, "ties": len(values) - k, "losses": losses, "k": k,
        "p": sign_test(wins, losses), "p_undefined_reason": None if k else SIGN_UNDEFINED,
        "median": statistics.median(values), "range": (min(values), max(values)),
        "differences": differences,
    }


def wilson_95(hits: int, n: int) -> tuple[float, float]:
    if n <= 0 or not 0 <= hits <= n:
        raise StatsRefused("Invalid counts for a Wilson interval")
    z_squared = WILSON_Z**2
    denominator = n + z_squared
    centre = (hits + z_squared / 2) / denominator
    half = WILSON_Z / denominator * math.sqrt(hits * (n - hits) / n + z_squared / 4)
    return max(0.0, centre - half), min(1.0, centre + half)


def item_hits(
    record: dict[str, Any], golden_item: dict[str, Any], *, run_id: str,
) -> tuple[bool | None, bool | None]:
    if record["system"] == "HY5":
        scored = metrics.score_hy5_record(record, golden_item, run_id=run_id)
        return scored["hit_R"], scored["hit_C"]
    if not golden_item["answerable"]:
        return None, None
    gold_sets = golden_item["gold_page_sets"]
    pages = {int(page) for page in record.get("pages_given", [])}
    hit_r, _, _, _ = metrics.compute_set_metrics(pages, gold_sets)
    answer = str(record.get("answer") or "")
    refusal = bool(record["refusal"]) if "refusal" in record else metrics.refusal_detected(answer)
    if str(record["status"]) != "ok" or refusal:
        return hit_r, False
    cited = set(metrics.parse_citations(answer).pages)
    hit_c, _, _, _ = metrics.compute_set_metrics(cited, gold_sets)
    return hit_r, hit_c


def _rate(numerator: int, denominator: int) -> Fraction | None:
    return Fraction(numerator, denominator) if denominator else None


def kappa_summary(table: list[list[int]]) -> dict[str, Any]:
    (a, b), (c, d) = table
    n = a + b + c + d
    observed = po(table, exact=True)
    kappa = cohen_kappa(table, exact=True)
    return {
        "table": table, "n": n, "agreement_count": a + d,
        "p_o": observed if isinstance(observed, Fraction) else None,
        "p_e": _rate((a + b) * (a + c) + (c + d) * (b + d), n * n),
        "kappa": kappa if isinstance(kappa, Fraction) else None,
        "p_pos": _rate(2 * a, 2 * a + b + c), "p_neg": _rate(2 * d, 2 * d + b + c),
        "prevalence_index": _rate(abs(a - d), n), "bias_index": _rate(abs(b - c), n),
    }


def _correctness(inputs: CoreInputs, answerable: list[str]) -> dict[str, Any]:
    from eval.s11.judging import MAIN_RUNS

    means = {}
    refusals = {}
    answerable_ids = set(answerable)
    for system in SYSTEMS:
        means[system] = {
            qid: sum(Fraction(inputs.grades[run, system, qid]["grade"]) for run in MAIN_RUNS) / len(MAIN_RUNS)
            for qid in answerable
        }
        correct = over = 0
        for run in MAIN_RUNS:
            for qid in inputs.items:
                refused = inputs.records[run, system, qid]["refusal"]
                if qid in answerable_ids:
                    over += refused
                else:
                    correct += refused and inputs.grades[run, system, qid]["invented_specific"] == "no"
        refusals[system] = {
            "correct": correct, "unanswerable_n": (len(inputs.items) - len(answerable)) * len(MAIN_RUNS),
            "over_refusals": over, "answerable_n": len(answerable) * len(MAIN_RUNS),
        }
    return {
        "question_means": means, "refusals": refusals,
        "comparisons": {
            other: paired_correctness({qid: means["PI"][qid] - means[other][qid] for qid in answerable})
            for other in ("HY", "WD")
        },
    }


def _hits(inputs: CoreInputs, answerable: list[str]) -> dict[str, Any]:
    from eval.s11.judging import MAIN_RUNS

    result = {}
    for system in (*SYSTEMS, "HY5"):
        runs = MAIN_RUNS[:1] if system == "HY5" else MAIN_RUNS
        label = "HY5: 1 run" if system == "HY5" else system
        majority = {"R": 0} if system == "HY5" else {"R": 0, "C": 0}
        threshold = len(runs) // 2 + 1
        for qid in answerable:
            per_run = [item_hits(inputs.records[run, system, qid], inputs.items[qid], run_id=run) for run in runs]
            for index, kind in enumerate(majority):
                majority[kind] += sum(pair[index] is True for pair in per_run) >= threshold
        result[system] = {
            "label": label, "run_count": len(runs),
            **{kind: {"hits": hits, "n": len(answerable), "wilson_95": wilson_95(hits, len(answerable))}
               for kind, hits in majority.items()},
        }
    return result


def _regrade(pairs: list[tuple[bool, str, str]]) -> dict[str, Any]:
    by_type = {}
    for title, answerable in (("answerable", True), ("unanswerable", False)):
        matches = [first == second for kind, first, second in pairs if kind is answerable]
        n, agreement = len(matches), sum(matches)
        by_type[title] = {"n": n, "agreement": agreement, "changed": n - agreement}
    agreement = sum(row["agreement"] for row in by_type.values())
    n = len(pairs)
    return {"n": n, "agreement": agreement, "changed": n - agreement,
            "fraction": _rate(agreement, n), "by_type": by_type}


def _summarize_core(inputs: CoreInputs) -> dict[str, object]:
    answerable = [qid for qid, item in inputs.items.items() if item["answerable"]]
    overall = [[sum(table[i][j] for table in inputs.judge_tables.values()) for j in range(2)] for i in range(2)]
    strata = {
        system: {"table": table, "n": sum(map(sum, table)), "shortfall": inputs.shortfalls[system]}
        for system, table in inputs.judge_tables.items()
    }
    return {
        "correctness": _correctness(inputs, answerable),
        "hits": _hits(inputs, answerable),
        "judge_agreement": {"overall": kappa_summary(overall), "strata": strata},
        "regrade_agreement": _regrade(inputs.regrade_pairs),
    }


def _included_ragas_items(
    artifacts: VerifiedArtifacts, inputs: CoreInputs,
) -> dict[tuple[str, str], dict[str, str]]:
    from eval.s11.judging import INPUTS_SCHEMA, MAIN_RUNS
    from eval.s11.ragas_inputs import compute_ragas_input_sha256

    expected = {
        (run, system, qid) for (run, system, qid), row in inputs.records.items()
        if system in SYSTEMS and inputs.items[qid]["answerable"] and row["status"] == "ok" and not row["refusal"]
    }
    included: dict[tuple[str, str], dict[str, str]] = {(run, system): {} for run in MAIN_RUNS for system in SYSTEMS}
    for run in MAIN_RUNS:
        name = f"judging/{run}/inputs/inputs.jsonl"
        rows = artifacts.require(name).splitlines()
        manifest = artifacts.object(f"judging/{run}/inputs/inputs_manifest.json")
        if (manifest.get("schema") != INPUTS_SCHEMA or manifest.get("built_by") != "primary"
                or manifest.get("smoke") or manifest.get("inputs_sha256") != artifacts.digests[name]
                or type(manifest.get("line_count")) is not int or manifest["line_count"] != len(rows)):
            raise StatsRefused("Invalid primary judging inputs manifest")
        for raw in rows:
            row = _object(raw)
            system, qid = row.get("system"), row.get("question_id")
            identity = (run, system, qid)
            if (row.get("run_id") != run or system not in SYSTEMS or not isinstance(qid, str)
                    or identity not in expected):
                raise StatsRefused("Duplicate or unexpected primary judging input")
            contexts = row.get("retrieved_contexts")
            if (not isinstance(contexts, list) or any(not isinstance(context, str) for context in contexts)
                    or any(not isinstance(row.get(field), str) for field in ("user_input", "response", "reference"))):
                raise StatsRefused("Invalid primary judging input fields")
            digest = compute_ragas_input_sha256(
                user_input=row["user_input"], response=row["response"],
                retrieved_contexts=contexts, reference=row["reference"],
            )
            if row.get("input_sha256") != digest:
                raise StatsRefused("Primary judging item fingerprint does not match")
            expected.remove(identity)
            included[run, system][qid] = digest
    if expected:
        raise StatsRefused("Primary judging inputs do not cover the eligible answers")
    return included


@dataclass(frozen=True)
class RepeatEvidence:
    manifest: dict[str, Any]
    included: dict[str, dict[str, str]]
    scores: dict[str, dict[str, dict[str, Any]]]


def _load_ragas_repeats(
    artifacts: VerifiedArtifacts, inputs: CoreInputs,
) -> dict[tuple[str, int], RepeatEvidence]:
    from eval.s11.ragas_inputs import JUDGE_CONFIGS

    included = _included_ragas_items(artifacts, inputs)
    repeats = {}
    deployment = JUDGE_CONFIGS["primary"].deployment
    for (run, repeat), final in _require_primary_inventory(artifacts).items():
        manifest = artifacts.object(f"{final}/manifest.json")
        result = artifacts.object(f"{final}/results.json")
        attempt = int(final[-1])
        status = manifest.get("status")
        judge = manifest.get("judge")
        digest = artifacts.digests[f"judging/{run}/inputs/inputs.jsonl"]
        if (status not in ("completed", "infra_failed") or status != result.get("status")
                or manifest.get("repeat_invalid") is not (attempt == 2 and status == "infra_failed")
                or type(manifest.get("repeat")) is not int or manifest["repeat"] != repeat
                or type(manifest.get("attempt")) is not int or manifest["attempt"] != attempt
                or not isinstance(judge, dict) or judge.get("id") != "primary" or judge.get("deployment") != deployment
                or manifest.get("smoke") or manifest.get("inputs_sha256") != digest):
            raise StatsRefused("Primary judging result and manifest do not match")
        if attempt == 2:
            first = final.rsplit("/", 1)[0] + "/attempt_1/manifest.json"
            if artifacts.object(first).get("inputs_sha256") != digest:
                raise StatsRefused("Primary judging retry has different inputs")
        rows = result.get("items")
        if not isinstance(rows, list):
            raise StatsRefused("Invalid primary judging result items")
        expected = {system: included[run, system] for system in SYSTEMS}
        scores: dict[str, dict[str, dict[str, Any]]] = {system: {} for system in SYSTEMS}
        for row in rows:
            if not isinstance(row, dict):
                raise StatsRefused("Invalid primary judging result item")
            system, qid = row.get("system"), row.get("question_id")
            if (row.get("run_id") != run or type(row.get("repeat")) is not int or row["repeat"] != repeat
                    or system not in SYSTEMS or not isinstance(qid, str) or qid not in expected[system]
                    or row.get("input_sha256") != expected[system][qid] or qid in scores[system]):
                raise StatsRefused("Duplicate or conflicting primary judging result item")
            scores[system][qid] = row
        repeats[run, repeat] = RepeatEvidence(manifest, expected, scores)
    return repeats


def _repeat_values(
    evidence: RepeatEvidence, system: str, metric: str,
) -> tuple[dict[str, float] | None, str | None]:
    included = evidence.included[system]
    manifest = evidence.manifest
    if not included:
        return None, "no_included_items"
    if manifest.get("repeat_invalid") is True:
        return None, "repeat_invalid"
    if manifest.get("status") != "completed":
        return None, "attempt_not_completed"
    validity = manifest.get("metric_validity")
    by_system = validity.get(system) if isinstance(validity, dict) else None
    entry = by_system.get(metric) if isinstance(by_system, dict) else None
    if not isinstance(entry, dict) or entry.get("valid") is not True:
        reason = entry.get("reason") if isinstance(entry, dict) else None
        return None, reason if reason in ("nan_or_error", "no_included_items") else "metric_invalid"
    counts = entry.get("counts")
    if not isinstance(counts, dict) or type(counts.get("included")) is not int or counts["included"] != len(included):
        return None, "included_count_mismatch"

    values = {}
    for qid in included:
        row = evidence.scores[system].get(qid)
        metrics_row = row.get("metrics") if row is not None else None
        score = metrics_row.get(metric) if isinstance(metrics_row, dict) else None
        if not isinstance(score, dict) or "value" not in score:
            return None, "missing_item_score"
        value = score["value"]
        if (type(value) not in (int, float) or not math.isfinite(value)
                or score.get("is_nan") is not False or score.get("error_type") is not None):
            return None, "nonfinite_or_error"
        # The writer stores empty-context faithfulness as finite zero, so it contributes normally.
        values[qid] = float(value)
    return values, None


def _mean(values: list[float]) -> float | None:
    return statistics.mean(values) if values else None


def _sample_sd(values: list[float]) -> float | None:
    return statistics.stdev(values) if len(values) >= 2 else None


def _rollup_ragas_metric(
    repeats: dict[tuple[str, int], RepeatEvidence], system: str, metric: str, qids: list[str],
) -> dict[str, Any]:
    from eval.s11.judging import MAIN_RUNS
    from eval.s11.ragas_inputs import WD_FAITHFULNESS_LABEL

    runs = {}
    for run in MAIN_RUNS:
        valid = []
        validity = {}
        for repeat in PRIMARY_REPEATS:
            evidence = repeats[run, repeat]
            scores, reason = _repeat_values(evidence, system, metric)
            validity[str(repeat)] = {"valid": scores is not None, "reason": reason, "attempt": evidence.manifest["attempt"]}
            if scores is not None:
                valid.append(scores)
        item_summaries = {}
        if valid:
            for qid in valid[0]:
                values = [scores[qid] for scores in valid]
                item_summaries[qid] = {"value": statistics.mean(values), "judge_sd": _sample_sd(values)}
        runs[run] = {"valid_repeat_count": len(valid), "included": bool(valid),
                     "repeat_validity": validity, "items": item_summaries}

    questions = {}
    for qid in qids:
        items = [run["items"][qid] for run in runs.values() if qid in run["items"]]
        values = [item["value"] for item in items]
        judge_sds = [item["judge_sd"] for item in items if item["judge_sd"] is not None]
        questions[qid] = {
            "value": _mean(values), "run_sd": _sample_sd(values), "included_run_count": len(values),
            "judge_sd": _mean(judge_sds), "judge_sd_run_count": len(judge_sds),
        }
    return {
        "label": WD_FAITHFULNESS_LABEL if system == "WD" and metric == "faithfulness" else None,
        "runs": runs, "questions": questions, "included_run_count": sum(run["included"] for run in runs.values()),
        "strict_drop_count": sum(0 < run["valid_repeat_count"] < len(PRIMARY_REPEATS) for run in runs.values()),
    }


def _ragas_comparison(pi: dict[str, Any], comparator: dict[str, Any], qids: list[str]) -> dict[str, Any]:
    pi_questions, other_questions = pi["questions"], comparator["questions"]
    differences = {
        qid: pi_questions[qid]["value"] - other_questions[qid]["value"] for qid in qids
        if pi_questions[qid]["value"] is not None and other_questions[qid]["value"] is not None
    }
    pi_sds = [pi_questions[qid]["judge_sd"] for qid in differences if pi_questions[qid]["judge_sd"] is not None]
    other_sds = [other_questions[qid]["judge_sd"] for qid in differences if other_questions[qid]["judge_sd"] is not None]
    pi_mean, other_mean = _mean(pi_sds), _mean(other_sds)
    abs_difference = _mean([abs(value) for value in differences.values()])
    threshold = None if abs_difference is None else 0.5 * abs_difference
    used = None if pi_mean is None or other_mean is None else max(pi_mean, other_mean)
    if used is None or threshold is None:
        verdict = "undefined (no judge SD)"
    elif abs_difference == 0 or used >= threshold:
        verdict = "not separable"
    else:
        verdict = "separable"
    return {
        "label": comparator.get("label"), "paired_count": len(differences), "dropped_count": len(qids) - len(differences),
        "differences": differences, "mean_absolute_difference": abs_difference, "threshold": threshold,
        "pi_mean_judge_sd": pi_mean, "pi_judge_sd_question_count": len(pi_sds),
        "comparator_mean_judge_sd": other_mean, "comparator_judge_sd_question_count": len(other_sds),
        "judge_sd_used": used, "verdict": verdict,
    }


def _summarize_ragas(artifacts: VerifiedArtifacts, inputs: CoreInputs) -> dict[str, object]:
    from eval.s11.ragas_inputs import RAGAS_METRICS

    qids = [qid for qid, item in inputs.items.items() if item["answerable"]]
    repeats = _load_ragas_repeats(artifacts, inputs)
    report = {}
    for metric in RAGAS_METRICS:
        systems = {system: _rollup_ragas_metric(repeats, system, metric, qids) for system in SYSTEMS}
        report[metric] = {
            "systems": systems,
            "comparisons": {other: _ragas_comparison(systems["PI"], systems[other], qids) for other in ("HY", "WD")},
        }
    return report


def _json_value(value: Any) -> Any:
    if isinstance(value, Fraction):
        return {"exact": f"{value.numerator}/{value.denominator}", "decimal": round(float(value), 6)}
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _display(value: Fraction | None) -> str:
    if value is None:
        return "undefined"
    return f"{value.numerator}/{value.denominator} ({float(value):.6f})"


def _ragas_number(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.6f}"


def _render_ragas(report: dict[str, Any]) -> list[str]:
    lines = [
        "", "## D46-14 Ragas", "",
        "Primary judge only. An included run has at least one valid repeat for the system and metric. "
        "The strict rule requires all three repeats and the drop count includes only runs retained by the ordinary rule.",
        "", "Each question mean averages its included run values, and each run value averages its valid repeats. "
        "Run SD is the sample SD across run values. Judge SD averages the within-run sample SDs that are defined. "
        "A sample SD requires at least two observations.",
        "", "Pairing requires a question mean for both systems. Mean judge SD uses paired questions with a defined judge SD. "
        "Separability uses the larger mean judge SD and half the mean absolute paired difference.",
    ]
    for metric, block in report.items():
        lines.extend([
            "", f"### {metric.replace('_', ' ').capitalize()}", "",
            "| System | Run | Valid repeats / planned | Excluded repeat reasons |",
            "|---|---|---:|---|",
        ])
        for system, rollup in block["systems"].items():
            label = f"{system} ({rollup['label']})" if rollup["label"] else system
            for run, record in rollup["runs"].items():
                excluded = ", ".join(f"repeat {repeat}: {entry['reason']}"
                                     for repeat, entry in record["repeat_validity"].items() if not entry["valid"])
                lines.append(f"| {label} | {run} | {record['valid_repeat_count']} / {len(PRIMARY_REPEATS)} | {excluded or '—'} |")
        lines.extend(["", "| System | Included runs | Strict-rule drops |", "|---|---:|---:|"])
        for system, rollup in block["systems"].items():
            label = f"{system} ({rollup['label']})" if rollup["label"] else system
            lines.append(f"| {label} | {rollup['included_run_count']} / {len(rollup['runs'])} | {rollup['strict_drop_count']} |")

        lines.extend([
            "", "| System | Question | Mean | Included runs | Run SD | Judge SD | Runs with judge SD |",
            "|---|---|---:|---:|---:|---:|---:|",
        ])
        for system, rollup in block["systems"].items():
            label = f"{system} ({rollup['label']})" if rollup["label"] else system
            for qid, question in rollup["questions"].items():
                lines.append(
                    f"| {label} | {qid} | {_ragas_number(question['value'])} | {question['included_run_count']} | "
                    f"{_ragas_number(question['run_sd'])} | {_ragas_number(question['judge_sd'])} | {question['judge_sd_run_count']} |"
                )
        lines.extend([
            "", "| Comparison | Paired questions | Dropped questions | PI mean judge SD (n) | Comparator mean judge SD (n) | "
            "Larger mean judge SD | Mean absolute paired difference | Half that difference | Verdict |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---|",
        ])
        for other, pair in block["comparisons"].items():
            label = f"PI vs {other} ({pair['label']})" if pair["label"] else f"PI vs {other}"
            lines.append(
                f"| {label} | {pair['paired_count']} | {pair['dropped_count']} | "
                f"{_ragas_number(pair['pi_mean_judge_sd'])} ({pair['pi_judge_sd_question_count']}) | "
                f"{_ragas_number(pair['comparator_mean_judge_sd'])} ({pair['comparator_judge_sd_question_count']}) | "
                f"{_ragas_number(pair['judge_sd_used'])} | {_ragas_number(pair['mean_absolute_difference'])} | "
                f"{_ragas_number(pair['threshold'])} | {pair['verdict']} |"
            )
    return lines


def _render_markdown(report: dict[str, Any]) -> str:
    lines = ["# S11 statistics", ""]
    if report["fixture"]:
        lines.extend(["**FIXTURE**", ""])
    correctness = report["correctness"]
    means = correctness["question_means"]
    comparisons = correctness["comparisons"]
    lines.extend([
        "## D46-13 Correctness and refusals", "",
        "Each answerable question uses the mean of its three first grades. Differences are PI minus the comparator.",
        "", "| Question | PI mean | HY mean | WD mean | PI − HY | PI − WD |",
        "|---|---:|---:|---:|---:|---:|",
    ])
    for qid in means["PI"]:
        values = [means[system][qid] for system in SYSTEMS]
        values.extend(comparisons[other]["differences"][qid] for other in ("HY", "WD"))
        lines.append(f"| {qid} | " + " | ".join(_display(value) for value in values) + " |")
    lines.append("")
    for other, pair in comparisons.items():
        p = pair["p_undefined_reason"] or _display(pair["p"])
        low, high = pair["range"]
        lines.append(
            f"- PI vs {other}, n = {pair['n']} paired answerable questions. "
            f"W/T/L = {pair['wins']}/{pair['ties']}/{pair['losses']}, k = {pair['k']} non-ties, "
            f"descriptive two-sided sign-test p = {p}. Median difference {_display(pair['median'])}, "
            f"range [{_display(low)}, {_display(high)}]."
        )
    lines.extend([
        "", "Correct refusals require a code refusal and `invented_specific=no` on an unanswerable item. "
        "An over-refusal is a code refusal on an answerable item.", "",
        "| System | Correct refusals / unanswerable items | Over-refusals / answerable items |",
        "|---|---:|---:|",
    ])
    for system, row in correctness["refusals"].items():
        lines.append(f"| {system} | {row['correct']} / {row['unanswerable_n']} | "
                     f"{row['over_refusals']} / {row['answerable_n']} |")

    lines.extend([
        "", "## D46-14 R/C hits", "",
        f"`{HIT_DEFINITION}`, where U is the union of gold pages. R uses pages given to the answer step. "
        "C uses citations in the post-repair answer and counts failed answers and refusals as misses.", "",
        "A majority hit requires a hit in at least two of three runs. HY5 uses its single retrieval run. "
        "Intervals are Wilson 95% intervals over answerable questions.", "",
        "| System | Hit type | Hits / answerable questions | Wilson 95% interval |", "|---|---|---:|---|",
    ])
    for system in report["hits"].values():
        for kind in ("R", "C"):
            if kind in system:
                row = system[kind]
                low, high = row["wilson_95"]
                lines.append(f"| {system['label']} | {kind} | {row['hits']} / {row['n']} | [{low:.4f}, {high:.4f}] |")

    lines.extend(_render_ragas(report["ragas"]))
    agreement = report["judge_agreement"]
    overall = agreement["overall"]
    lines.extend([
        "", "## D46-15 Judge validation agreement", "",
        "Rows are Hariom’s frozen labels and columns are the judge’s verdicts. Both use supported, then not supported.",
        "", "| Stratum | Both supported (a) | Hariom only (b) | Judge only (c) | Both not supported (d) | n | Shortfall |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ])
    for label, row in (("Overall", overall), *agreement["strata"].items()):
        (a, b), (c, d) = row["table"]
        lines.append(f"| {label} | {a} | {b} | {c} | {d} | {row['n']} | {row.get('shortfall', '—')} |")
    definitions = (
        ("Observed agreement p_o", "p_o", "(a+d)/n"),
        ("Expected agreement p_e", "p_e", "sum of the products of corresponding marginal proportions"),
        ("Cohen’s kappa", "kappa", "(p_o−p_e)/(1−p_e)"), ("Positive agreement", "p_pos", "2a/(2a+b+c)"),
        ("Negative agreement", "p_neg", "2d/(2d+b+c)"), ("Prevalence index", "prevalence_index", "|a−d|/n"),
        ("Bias index", "bias_index", "|b−c|/n"),
    )
    if overall["p_o"] is None:
        observed = "undefined"
    else:
        observed = f"{100 * float(overall['p_o']):.6f}%"
    lines.extend(["", f"Raw agreement is {overall['agreement_count']} of {overall['n']} drawn statements ({observed}).", ""])
    for label, key, definition in definitions:
        value = _display(overall[key])
        if overall[key] is None:
            reason = "expected agreement equals one" if key == "kappa" and overall["n"] else "zero denominator"
            value = f"undefined ({reason})"
        lines.append(f"- {label} ({definition}), n = {overall['n']}: {value}.")

    regrade = report["regrade_agreement"]
    lines.extend([
        "", "## D46-19 Regrade agreement", "",
        f"Exact agreement is {regrade['agreement']}/{regrade['n']}, or {_display(regrade['fraction'])}. "
        f"Changed items = {regrade['changed']}. Correctness above uses the first grades.", "",
        "| Record type and comparison | Identical | Changed | n |", "|---|---:|---:|---:|",
    ])
    for key, label in (("answerable", "Answerable grade"), ("unanswerable", "Unanswerable invented_specific")):
        part = regrade["by_type"][key]
        lines.append(f"| {label} | {part['agreement']} | {part['changed']} | {part['n']} |")
    return "\n".join([*lines, ""])


def _write_once_markdown(path: Path, body: str) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())


def write_stats(
    paths: UnsealPaths, *, fixture: bool = False, public_copy: Path | None = None,
) -> dict[str, object]:
    final = paths.s11_root / OUTPUT_DIR
    json_path, markdown_path = final / "stats.json", final / "stats.md"
    targets = [json_path, markdown_path]
    if public_copy is not None:
        targets.append(public_copy)
    if fixture:
        root = _fixture_root(paths.s11_root, paths.repo_root)
        for target in targets:
            _within(target, root)
    if len({target.resolve() for target in targets}) != len(targets):
        raise StatsRefused("Statistics output destinations must be distinct")
    if any(target.exists() or target.is_symlink() for target in targets):
        raise StatsRefused("Statistics output already exists")

    artifacts = _fixture_artifacts(paths) if fixture else _verify_pins(paths)
    inputs = _load_core_inputs(artifacts)
    counts = {
        "answer_count": sum(key[1] in SYSTEMS for key in inputs.records),
        "hy5_record_count": sum(key[1] == "HY5" for key in inputs.records),
        "grade_row_count": len(inputs.grades), "regrade_row_count": len(inputs.regrade_pairs),
        "label_count": sum(sum(map(sum, table)) for table in inputs.judge_tables.values()),
    }
    report = {
        "schema": SCHEMA, "fixture": fixture, "mode": "FIXTURE" if fixture else "REAL",
        "rules_version": metrics.METRICS_RULES_VERSION,
        "metrics_sha256": _sha_file(Path(__file__).with_name("metrics.py")),
        "golden_sha256": artifacts.digests[GOLDEN_PATH], "unseal_record_sha256": artifacts.record_sha,
        **_summarize_core(inputs),
        "ragas": _summarize_ragas(artifacts, inputs),
    }
    body = _render_markdown(report)
    document = _json_value(report)
    write_once_json(json_path, document)
    _write_once_markdown(markdown_path, body)
    hashes = {"stats_json_sha256": _sha_file(json_path), "stats_md_sha256": _sha_file(markdown_path)}
    summary: dict[str, object] = {"stats_json": str(json_path), "stats_md": str(markdown_path), **hashes, **counts}
    if public_copy is not None:
        write_once_json(public_copy, {**hashes, **counts, "written_at_utc": now_utc_iso()})
        summary.update(public_copy=str(public_copy), public_copy_sha256=_sha_file(public_copy))
    return summary


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise StatsRefused("Invalid command arguments")


def main(argv: list[str] | None = None) -> int:
    parser = _ArgumentParser(prog="python -m eval.s11.stats")
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--s11-root", type=Path)
    parser.add_argument("--runs-root", type=Path)
    parser.add_argument("--judging-root", type=Path)
    parser.add_argument("--golden", type=Path)
    parser.add_argument("--golden-manifest", type=Path)
    for name, relative in FREEZE_INPUTS.items():
        parser.add_argument("--" + name.replace("_", "-"), type=Path, help=f"default: S11 root / {relative}")
    parser.add_argument("--public-copy", action="store_true")
    parser.add_argument("--tracked-manifest-dir", type=Path)
    try:
        args = parser.parse_args(argv)
        fixture = args.fixture is not None
        overrides = (args.s11_root, args.runs_root, args.judging_root, args.golden, args.golden_manifest,
                     *(getattr(args, name) for name in FREEZE_INPUTS))
        if fixture and any(path is not None for path in overrides):
            raise StatsRefused("Fixture mode cannot use real-mode path overrides")
        s11_root = args.fixture if fixture else args.s11_root or ROOT / "data/s11"
        golden_root = s11_root if fixture else ROOT
        paths = UnsealPaths(
            repo_root=ROOT, s11_root=s11_root, runs_root=args.runs_root or s11_root / "runs",
            judging_root=args.judging_root or s11_root / "judging", golden=args.golden or golden_root / GOLDEN_PATH,
            golden_manifest=args.golden_manifest or golden_root / GOLDEN_MANIFEST_PATH,
            freeze_inputs={name: getattr(args, name) or s11_root / relative for name, relative in FREEZE_INPUTS.items()},
        )
        tracked_root = args.tracked_manifest_dir or golden_root / "eval/s11/manifests/s11b3"
        public_copy = tracked_root / PUBLIC_COPY_NAME if args.public_copy else None
        summary = write_stats(paths, fixture=fixture, public_copy=public_copy)
    except StatsRefused as exc:
        print(f"REFUSED {exc}", file=sys.stderr)
        return 2
    except (OSError, ImportError, RuntimeError, ValueError):
        print("REFUSED Cannot verify, read, or write statistics artifacts", file=sys.stderr)
        return 2
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
