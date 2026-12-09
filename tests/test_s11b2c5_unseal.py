"""Offline unseal tests using synthetic artifacts under pytest's temporary directory."""

from __future__ import annotations

import builtins
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sys

import pytest

from eval.s11 import freeze, unseal
from tests._netguard import block_network
from tests._s11_leakcheck import assert_no_source_words


GRADE, LABEL, VERDICT_TEXT, SCORE_TEXT, QID, ANSWER, GOLDEN_TEXT = (
    "Brestolvin", "Cralmudex", "Drovimquel", "Eskravunt", "Fomtrelvix", "Glandovresk", "Hiskumbrel",
)
SCORE = 0.875
RUNS = ("main_r1", "main_r2", "main_r3")
REPEATS = (1, 2, 3)
GRADE_TIME = "2026-12-07T12:00:00.000Z"
REGRADE_TIME = "2026-12-08T12:00:00.000Z"
UNSEAL_TIME = "2026-12-09T12:00:00.000Z"
COMMIT = hashlib.sha1(b"synthetic commit").hexdigest()
MAIN_EXPORT = "grading/export/export_manifest.json"
REGRADE_EXPORT = "grading/regrade/export_manifest.json"
LABELS_EXPORT = "judge_val/export/export_manifest.json"
GRADES_FREEZE = "grading/freeze/grades_freeze.json"
REGRADE_FREEZE = "grading/freeze/regrade_freeze.json"
LABELS_FREEZE = "judge_val/freeze/labels_freeze.json"
GRADES_CSV = "grading/export/grades.csv"
REGRADE_CSV = "grading/regrade/grades.csv"
LABELS_CSV = "judge_val/export/labels.csv"
JUDGE_PREFIX = "judging/main_r1/primary/repeat_1"
KEYS = ("grading/key/key.json", "grading/key_regrade/key.json", "judge_val/key/key.json")
HIDDEN_FIELDS = re.compile(r"\b(?:PI|HY|WD|HY5|grade|label|supported|not_supported|verdict|score)\b", re.I)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    block_network(monkeypatch)
    monkeypatch.setenv("RAGAS_DO_NOT_TRACK", "true")


@pytest.fixture
def judging_dependencies():
    pytest.importorskip("ragas")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class SyntheticTree:
    repo: Path
    omit: tuple[str, ...]

    @property
    def root(self):
        return self.repo / "s11"

    @property
    def record(self):
        return self.root / "unseal/unseal_record.json"

    @property
    def public_copy(self):
        return self.repo / "tracked/unseal_sha256.json"

    def write(self, name, raw):
        relative = Path(name)
        if not any(relative.is_relative_to(missing) for missing in self.omit):
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        return _sha(raw)

    def write_json(self, name, document):
        return self.write(name, json.dumps(document).encode("utf-8"))

    def read_json(self, name):
        return json.loads((self.root / name).read_bytes())

    def invoke(self, *, public=False, extra=()):
        args = ["--s11-root", str(self.root), "--tracked-manifest-dir", str(self.public_copy.parent)]
        if public:
            args.append("--public-copy")
        return unseal.main([*args, *extra])


def _make_freezes(tree, regrade_time):
    # Deliberately unreadable grades and labels prove that the gate needs only their frozen bytes.
    grades_sha = tree.write(GRADES_CSV, GRADE.encode())
    regrade_sha = tree.write(REGRADE_CSV, GRADE.encode() + b"\r\n")
    labels_sha = tree.write(LABELS_CSV, LABEL.encode())
    grade_key_sha = tree.write_json(KEYS[0], {"G001": {"system": "PI", "run": RUNS[0], "qid": QID}})
    regrade_key_sha = tree.write_json(KEYS[1], {"R01": "G001"})
    label_key_sha = tree.write_json(KEYS[2], {"V01": {
        "system": "PI", "run": RUNS[0], "qid": QID, "statement_index": 0,
        "context_sha256": _sha(b"[]"), "verdict": 1,
    }})
    grade_rows_sha = tree.write_json("grading/export/rows.json", {"G001": {
        "type": "answerable", "no_answer": False, "code_refusal": False, "session": 1,
    }})
    regrade_rows_sha = tree.write_json("grading/regrade/rows.json", {"R01": {
        "type": "answerable", "no_answer": False, "code_refusal": False,
    }})
    grade_export_sha = tree.write_json(MAIN_EXPORT, {
        "schema": "s11-grading-export-v1", "practice": False,
        "files_sha256": {"rows.json": grade_rows_sha, "key/key.json": grade_key_sha},
    })
    regrade_export_sha = tree.write_json(REGRADE_EXPORT, {
        "schema": "s11-regrade-export-v1", "grading_export_manifest_sha256": grade_export_sha,
        "files_sha256": {"rows.json": regrade_rows_sha, "key_regrade/key.json": regrade_key_sha},
    })
    labels_export_sha = tree.write_json(LABELS_EXPORT, {
        "schema": "s11-judge-val-export-v1", "drawn_count": 1,
        "files_sha256": {"key/key.json": label_key_sha},
    })
    tree.write_json(GRADES_FREEZE, {
        "schema": "s11-grading-freeze-v1", "regrade": False, "frozen_at_utc": GRADE_TIME,
        "file_sha256": grades_sha, "export_manifest_sha256": grade_export_sha,
        "session_dates": ["2026-12-07"] * 3,
    })
    tree.write_json(REGRADE_FREEZE, {
        "schema": "s11-grading-freeze-v1", "regrade": True, "frozen_at_utc": regrade_time,
        "file_sha256": regrade_sha, "export_manifest_sha256": regrade_export_sha,
    })
    tree.write_json(LABELS_FREEZE, {
        "schema": "s11-judge-val-labels-freeze-v1", "frozen_at_utc": REGRADE_TIME,
        "file_sha256": labels_sha, "export_manifest_sha256": labels_export_sha,
    })


def _write_attempt(tree, run, repeat, attempt, *, status="completed"):
    prefix = f"judging/{run}/primary/repeat_{repeat}/attempt_{attempt}"
    inputs = tree.read_json(f"judging/{run}/inputs/inputs_manifest.json")
    tree.write_json(f"{prefix}/manifest.json", {
        "status": status, "repeat_invalid": attempt == 2 and status == "infra_failed",
        "judge": {"id": "primary", "deployment": "gpt-4.1-mini"},
        "repeat": repeat, "attempt": attempt, "inputs_sha256": inputs["inputs_sha256"],
        "metric_validity": {},
    })
    tree.write_json(f"{prefix}/results.json", {
        "status": status, "items": [{
            "run_id": run, "question_id": QID, "system": "PI", "repeat": repeat,
            "metrics": {"faithfulness": {"value": SCORE, "is_nan": False, "error_type": None}},
            "flags": {"faith_zero_no_context": False}, "diagnostic": SCORE_TEXT,
        }], "metrics": {},
    })
    verdict = {"output": {"statements": [{"statement": ANSWER, "reason": VERDICT_TEXT, "verdict": 1}]}}
    tree.write(f"{prefix}/recorder.jsonl", json.dumps(verdict).encode() + b"\n")


@pytest.fixture
def make_tree(tmp_path, monkeypatch):
    monkeypatch.setattr(unseal, "ROOT", tmp_path)
    monkeypatch.setattr(unseal, "now_utc_iso", lambda: UNSEAL_TIME)

    def make(*, omit=(), retries=None, regrade_time=REGRADE_TIME, missing_commit=False):
        tree = SyntheticTree(tmp_path, tuple(omit))
        retries = retries or {}
        head = tmp_path / ".git/HEAD"
        head.parent.mkdir()
        head.write_text("ref: refs/heads/synthetic" if missing_commit else COMMIT, encoding="utf-8")
        golden_name = "eval/s11/golden_v1.json"
        golden = tmp_path / golden_name
        golden.parent.mkdir(parents=True)
        golden.write_bytes(json.dumps({"test": [{"id": QID, "question": GOLDEN_TEXT}]}, indent=2)
                           .replace("\n", "\r\n").encode())
        golden_manifest, _ = freeze.freeze_manifest(
            [golden_name], "eval/s11/manifests/golden_v1.json", root=tmp_path, now=GRADE_TIME,
        )
        _make_freezes(tree, regrade_time)
        for run in RUNS:
            systems = ("PI", "HY", "HY5", "WD") if run == RUNS[0] else ("PI", "HY", "WD")
            final_part = 2 if run == RUNS[0] else 1
            tree.write_json(f"runs/{run}/part_{final_part}/run_manifest.json", {
                "schema": "s11-run-manifest-v1", "run_name": run, "part_name": f"part_{final_part}",
                "part_number": final_part, "status": "completed",
                "order": {"systems": list(systems), "question_ids": [QID]},
                "golden_manifest_sha256": _sha(golden_manifest.read_bytes()),
            })
            if final_part == 2:
                tree.write_json(f"runs/{run}/part_1/STOPPED", {"stop_reason": "synthetic"})
            for system in systems:
                part = 1 if system == "PI" else final_part
                record = {"system": system, "question_id": QID}
                if system == "HY5":
                    record["selected_pages"] = [1]
                else:
                    record.update(answer=ANSWER, status="ok", refusal=False, pages_given=[1])
                tree.write_json(f"runs/{run}/part_{part}/{system.lower()}/{QID}.json", record)
            inputs_sha = tree.write(f"judging/{run}/inputs/inputs.jsonl", json.dumps({
                "run_id": run, "system": "PI", "question_id": QID, "response": ANSWER,
            }).encode() + b"\n")
            tree.write_json(f"judging/{run}/inputs/inputs_manifest.json", {
                "schema": "s11-judging-inputs-v1", "built_by": "primary", "inputs_sha256": inputs_sha,
            })
            for repeat in REPEATS:
                retry_status = retries.get((run, repeat))
                _write_attempt(tree, run, repeat, 1, status="infra_failed" if retry_status else "completed")
                if retry_status:
                    _write_attempt(tree, run, repeat, 2, status=retry_status)
        return tree

    return make


def _assert_blind(output):
    assert_no_source_words(output, [GRADE, LABEL, VERDICT_TEXT, SCORE_TEXT, QID, ANSWER, GOLDEN_TEXT])
    assert HIDDEN_FIELDS.search(output) is None
    assert str(SCORE) not in output


def _assert_refused(tree, capsys):
    record_before = tree.record.read_bytes() if tree.record.is_file() else None
    copy_before = tree.public_copy.read_bytes() if tree.public_copy.is_file() else None
    assert tree.invoke(public=True) != 0
    stdout, stderr = capsys.readouterr()
    assert stdout == ""
    assert stderr.startswith("REFUSED ")
    _assert_blind(stderr)
    assert (tree.record.read_bytes() if tree.record.is_file() else None) == record_before
    assert (tree.public_copy.read_bytes() if tree.public_copy.is_file() else None) == copy_before


@pytest.mark.parametrize("missing", [GRADES_FREEZE, REGRADE_FREEZE, LABELS_FREEZE])
def test_refuses_missing_freeze(make_tree, capsys, missing):
    _assert_refused(make_tree(omit=(missing,)), capsys)


@pytest.mark.parametrize("changed", [GRADES_CSV, REGRADE_CSV, LABELS_CSV])
def test_refuses_changed_frozen_csv(make_tree, capsys, changed):
    tree = make_tree()
    path = tree.root / changed
    path.write_bytes(path.read_bytes() + b"\r\n")
    _assert_refused(tree, capsys)


@pytest.mark.parametrize("changed", [MAIN_EXPORT, REGRADE_EXPORT, LABELS_EXPORT])
def test_refuses_changed_export_manifest(make_tree, capsys, changed):
    tree = make_tree()
    path = tree.root / changed
    path.write_bytes(path.read_bytes() + b"\n")
    _assert_refused(tree, capsys)


def test_refuses_early_regrade_freeze(make_tree, capsys):
    tree = make_tree(regrade_time="2026-12-08T11:59:59.999Z")
    _assert_refused(tree, capsys)


def test_refuses_existing_unseal_record(make_tree, capsys):
    tree = make_tree()
    tree.write("unseal/unseal_record.json", b"already present")
    _assert_refused(tree, capsys)


def test_refuses_missing_repeat(make_tree, capsys, judging_dependencies):
    _assert_refused(make_tree(omit=(JUDGE_PREFIX,)), capsys)


@pytest.mark.parametrize("retry", [False, True])
def test_refuses_missing_final_attempt_manifest(make_tree, capsys, judging_dependencies, retry):
    missing = f"{JUDGE_PREFIX}/attempt_2" if retry else f"{JUDGE_PREFIX}/attempt_1/manifest.json"
    retries = {(RUNS[0], 1): "completed"} if retry else None
    _assert_refused(make_tree(omit=(missing,), retries=retries), capsys)


def test_refuses_orphan_retry(make_tree, capsys, judging_dependencies):
    tree = make_tree(omit=(f"{JUDGE_PREFIX}/attempt_1",))
    _write_attempt(tree, RUNS[0], 1, 2)
    _assert_refused(tree, capsys)


def test_completed_first_attempt_is_final(make_tree, judging_dependencies):
    tree = make_tree()
    _write_attempt(tree, RUNS[0], 1, 2)
    assert tree.invoke(public=True) == 0
    record = json.loads(tree.record.read_bytes())
    copy = json.loads(tree.public_copy.read_bytes())
    pins = record["artifact_sha256"]
    assert pins[f"{JUDGE_PREFIX}/attempt_1/results.json"] == _sha(
        (tree.root / f"{JUDGE_PREFIX}/attempt_1/results.json").read_bytes()
    )
    assert not any(name.startswith(f"{JUDGE_PREFIX}/attempt_2/") for name in pins)
    stray_attempts = [tree.root / JUDGE_PREFIX / "attempt_2"]
    assert record["stray_attempt_count"] == copy["stray_attempt_count"] == sum(p.exists() for p in stray_attempts)


@pytest.mark.parametrize("status", ["completed", "infra_failed"])
def test_pins_retry_final_attempt(make_tree, judging_dependencies, status):
    tree = make_tree(retries={(RUNS[0], 1): status})
    assert tree.invoke() == 0
    pins = json.loads(tree.record.read_bytes())["artifact_sha256"]
    expected = {f"{JUDGE_PREFIX}/attempt_1/manifest.json"}
    expected.update(f"{JUDGE_PREFIX}/attempt_2/{name}" for name in ("manifest.json", "results.json", "recorder.jsonl"))
    assert {name: digest for name, digest in pins.items() if name.startswith(JUDGE_PREFIX + "/")} == {
        name: _sha((tree.root / name).read_bytes()) for name in expected
    }


def test_refuses_retry_with_different_inputs(make_tree, capsys, judging_dependencies):
    tree = make_tree(retries={(RUNS[0], 1): "completed"})
    name = f"{JUDGE_PREFIX}/attempt_2/manifest.json"
    manifest = tree.read_json(name)
    manifest["inputs_sha256"] = _sha(b"different inputs")
    tree.write_json(name, manifest)
    _assert_refused(tree, capsys)


@pytest.mark.parametrize("missing", ["results.json", "recorder.jsonl"])
def test_refuses_missing_final_attempt_file(make_tree, capsys, judging_dependencies, missing):
    _assert_refused(make_tree(omit=(f"{JUDGE_PREFIX}/attempt_1/{missing}",)), capsys)


@pytest.mark.parametrize("problem", ["stopped", "missing", "duplicate"])
def test_refuses_incomplete_run_inventory(make_tree, capsys, judging_dependencies, problem):
    name = f"runs/main_r1/part_1/pi/{QID}.json"
    tree = make_tree(omit=(name,) if problem == "missing" else ())
    if problem == "stopped":
        tree.write("runs/main_r1/part_2/STOPPED", b"synthetic")
    if problem == "duplicate":
        tree.write_json(f"runs/main_r1/part_2/pi/{QID}.json", tree.read_json(name))
    _assert_refused(tree, capsys)


def test_refuses_golden_freeze_mismatch(make_tree, capsys):
    tree = make_tree()
    golden = tree.repo / "eval/s11/golden_v1.json"
    golden.write_bytes(golden.read_bytes() + b" ")
    _assert_refused(tree, capsys)


def test_writes_blind_record_and_public_copy(make_tree, capsys, judging_dependencies, monkeypatch):
    from eval.s11 import grading, judge_val

    tree = make_tree(omit=(GRADES_CSV,))
    alternate_grades = tree.root / "alternate/first.csv"
    tree.write("alternate/first.csv", GRADE.encode())
    original_open = Path.open
    original_builtin_open = builtins.open
    original_loads = json.loads
    expected_paths = {tree.root / name for name in KEYS}

    def watch_open(path, *args, **kwargs):
        assert path not in expected_paths, "Unseal opened a sealed key"
        return original_open(path, *args, **kwargs)

    def watch_builtin_open(file, *args, **kwargs):
        if isinstance(file, (str, Path)):
            assert Path(file) not in expected_paths, "Unseal opened a sealed key"
        return original_builtin_open(file, *args, **kwargs)

    def watch_loads(raw, *args, **kwargs):
        if isinstance(raw, (str, bytes)):
            payload = raw if isinstance(raw, str) else raw.decode("utf-8", errors="replace")
            for secret in (VERDICT_TEXT, SCORE_TEXT, ANSWER, GOLDEN_TEXT):
                assert secret not in payload, "Unseal parsed a sealed payload"
        return original_loads(raw, *args, **kwargs)

    def deny_csv(*args, **kwargs):
        pytest.fail("Unseal parsed a sealed CSV")

    with monkeypatch.context() as guard:
        guard.setattr(Path, "open", watch_open)
        guard.setattr(builtins, "open", watch_builtin_open)
        guard.setattr(json, "loads", watch_loads)
        guard.setattr(grading, "parse_grades", deny_csv)
        guard.setattr(judge_val, "parse_labels", deny_csv)
        assert tree.invoke(public=True, extra=("--grades-csv", str(alternate_grades))) == 0

    stdout, stderr = capsys.readouterr()
    raw_copy = tree.public_copy.read_text(encoding="utf-8")
    assert stderr == ""
    for output in (stdout, raw_copy):
        _assert_blind(output)
    record = json.loads(tree.record.read_bytes())
    summary = json.loads(stdout)
    copy = json.loads(raw_copy)
    count_fields = {"main_run_count", "final_repeat_count", "pinned_file_count", "stray_attempt_count"}
    assert set(record) == count_fields | {
        "schema", "unsealed_at_utc", "code_version", "code_version_missing", "python_version", "artifact_sha256",
    }
    assert record["schema"] == "s11-unseal-v1"
    assert record["unsealed_at_utc"] == copy["unsealed_at_utc"] == UNSEAL_TIME
    assert record["code_version"] == {"head": COMMIT, "commit": COMMIT}
    assert record["code_version_missing"] is False
    assert record["python_version"] == sys.version
    pins = record["artifact_sha256"]
    assert {name: record[name] for name in count_fields} == {name: copy[name] for name in count_fields}
    assert {name: record[name] for name in count_fields} == {name: summary[name] for name in count_fields}
    assert record["pinned_file_count"] == len(pins)
    assert record["main_run_count"] == len(RUNS)
    assert record["final_repeat_count"] == len(RUNS) * len(REPEATS)
    assert set(summary) == count_fields | {"record_sha256", "public_copy_sha256"}
    assert set(copy) == count_fields | {"record_sha256", "unsealed_at_utc", "sha256"}
    assert summary["record_sha256"] == copy["record_sha256"] == _sha(tree.record.read_bytes())
    assert summary["public_copy_sha256"] == _sha(tree.public_copy.read_bytes())
    assert copy["sha256"] == sorted(pins.values())
    assert pins[GRADES_CSV] == _sha(alternate_grades.read_bytes())
    for name in (GRADES_FREEZE, REGRADE_FREEZE, LABELS_FREEZE, MAIN_EXPORT, REGRADE_EXPORT, LABELS_EXPORT,
                 REGRADE_CSV, LABELS_CSV, *KEYS,
                 f"runs/main_r1/part_1/pi/{QID}.json", f"runs/main_r1/part_2/hy5/{QID}.json"):
        assert pins[name] == _sha((tree.root / name).read_bytes())
    for name in ("eval/s11/golden_v1.json", "eval/s11/manifests/golden_v1.json"):
        assert pins[name] == _sha((tree.repo / name).read_bytes())


def test_refuses_existing_public_copy(make_tree, capsys):
    tree = make_tree()
    tree.public_copy.parent.mkdir()
    tree.public_copy.write_bytes(b"already present")
    _assert_refused(tree, capsys)


def test_refuses_stopped_final_attempt(make_tree, capsys, judging_dependencies):
    tree = make_tree(retries={(RUNS[0], 1): "completed"})
    tree.write(f"{JUDGE_PREFIX}/attempt_2/STOPPED", ANSWER.encode())
    _assert_refused(tree, capsys)


def test_records_unknown_when_commit_is_missing(make_tree, judging_dependencies):
    tree = make_tree(missing_commit=True)
    assert tree.invoke() == 0
    record = json.loads(tree.record.read_bytes())
    assert record["code_version"] == {"head": "refs/heads/synthetic", "commit": "unknown"}
    assert record["code_version_missing"] is True


def test_inventory_and_selection_match_existing_helpers(make_tree, judging_dependencies):
    from eval.s11 import judge_val, judging

    tree = make_tree(retries={(RUNS[1], 1): "completed", (RUNS[2], 1): "infra_failed"})
    _write_attempt(tree, RUNS[0], 1, 2)
    assert tree.invoke() == 0
    pins = json.loads(tree.record.read_bytes())["artifact_sha256"]
    for run in RUNS:
        completed = judging.load_completed_run(tree.root / "runs" / run, smoke=False)
        _, expected_sources = judging._load_source_records(completed)
        run_prefix = f"runs/{run}/"
        assert {name.removeprefix(run_prefix): digest for name, digest in pins.items()
                if name.startswith(run_prefix) and not name.endswith("/run_manifest.json")} == expected_sources

        inputs = tree.read_json(f"judging/{run}/inputs/inputs_manifest.json")
        repeat = f"judging/{run}/primary/repeat_1"
        selected, expected_sha, invalid = judge_val._final_attempt(
            tree.root / repeat, deployment="gpt-4.1-mini", inputs_sha=inputs["inputs_sha256"],
        )
        final_prefix = selected.relative_to(tree.root).as_posix()
        assert pins[f"{final_prefix}/manifest.json"] == expected_sha
        assert {name for name in pins if name.startswith(repeat + "/") and name.endswith("/results.json")} == {
            f"{final_prefix}/results.json",
        }
        assert tree.read_json(f"{final_prefix}/manifest.json")["repeat_invalid"] is invalid
