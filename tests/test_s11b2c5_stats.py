"""Offline tests for the S11 statistics CLI and core calculations."""

from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction
import hashlib
import json
from pathlib import Path

import pytest

from eval.s11 import freeze, golden, metrics, stats, unseal
from tests._netguard import block_network
from tests._s11_leakcheck import assert_no_source_words


QUESTION, REFERENCE, CLAIM, ANSWER, NOTE = (
    "Jaltrovenix", "Kremosvald", "Lumbratix", "Nostrevlik", "Prandulvex",
)
RUNS = ("main_r1", "main_r2", "main_r3")
SYSTEMS = ("PI", "HY", "WD")
RAGAS_METRICS = ("faithfulness", "answer_relevancy", "answer_correctness")
ITEMS = golden.EXPECTED_TEST_IDS
ANSWERABLE = ITEMS[:golden.TEST_ANSWERABLE_COUNT]
GOLDEN = "eval/s11/golden_v1.json"
GOLDEN_MANIFEST = "eval/s11/manifests/golden_v1.json"
GRADES_CSV = "grading/export/grades.csv"
GRADES_KEY = "grading/key/key.json"
REGRADE_CSV = "grading/regrade/grades.csv"
LABELS_CSV = "judge_val/export/labels.csv"
LABEL_KEY = "judge_val/key/key.json"
RECORD = "unseal/unseal_record.json"
RESULT = "judging/main_r1/primary/repeat_1/attempt_1/results.json"
SAVED_ANSWER = f"runs/main_r1/part_1/pi/{ITEMS[0]}.json"
COUNT_FIELDS = {
    "answer_count": 144, "hy5_record_count": 16, "grade_row_count": 144,
    "regrade_row_count": 16, "label_count": 12,
}


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    block_network(monkeypatch)
    monkeypatch.setenv("RAGAS_DO_NOT_TRACK", "true")
    monkeypatch.setattr(stats, "ROOT", tmp_path / "synthetic_repo")


@pytest.fixture
def judging_dependencies():
    pytest.importorskip("ragas")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class SyntheticTree:
    root: Path

    def write(self, name, raw):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return _sha(raw)

    def write_json(self, name, payload):
        return self.write(name, json.dumps(payload).encode())

    def read_json(self, name):
        return json.loads((self.root / name).read_bytes())

    @property
    def json_report(self):
        return self.root / "stats/final/stats.json"

    @property
    def markdown_report(self):
        return self.root / "stats/final/stats.md"

    @property
    def copy(self):
        return self.root / "tracked/stats_sha256.json"

    def invoke(self, *, fixture=True, public=False):
        args = ["--fixture" if fixture else "--s11-root", str(self.root)]
        if public:
            args.extend(["--public-copy", "--tracked-manifest-dir", str(self.copy.parent)])
        return stats.main(args)

    def make_unseal(self, capsys):
        assert unseal.main(["--s11-root", str(self.root)]) == 0
        capsys.readouterr()


def _gold_item(qid, *, answerable):
    return {
        "id": qid, "type": "multi_page" if answerable else "unanswerable_near_miss", "answerable": answerable,
        "question": QUESTION, "reference": REFERENCE if answerable else golden.EXPECTED_REFUSAL,
        "reference_claims": [CLAIM] if answerable else [], "gold_page_sets": [[2, 4], [8, 9]] if answerable else [],
        "unanswerable_note": "" if answerable else NOTE,
    }


def _answer_and_grade(run, system, qid):
    answerable = qid in ANSWERABLE
    page = 2
    if ((system == "PI" and run in RUNS[:2] and qid in ITEMS[8:12])
            or (system, run, qid) == ("HY", RUNS[0], ITEMS[0])
            or (system == "WD" and qid == ITEMS[11])):
        page = 30
    refusal = not answerable and (system, run, qid) != ("PI", RUNS[0], ITEMS[12])
    refusal = refusal or (system, run, qid) == ("PI", RUNS[0], ITEMS[2])
    status = "failed:empty_answer" if (system, run, qid) == ("HY", RUNS[1], ITEMS[3]) else "ok"
    half_grades = (("HY", RUNS[0], ITEMS[0]), ("PI", RUNS[0], ITEMS[1]), ("WD", RUNS[1], ITEMS[0]))
    grade = "0.5" if (system, run, qid) in half_grades else "1"
    if answerable and (refusal or status != "ok"):
        grade = "0"
    invented = "yes" if (system, run, qid) == ("HY", RUNS[1], ITEMS[13]) else "no"
    saved = {
        "system": system, "question_id": qid, "answer": f"{ANSWER} [p. {page}].", "status": status,
        "refusal": refusal, "pages_given": list(range(1, golden.MAX_PAGE + 1)) if system == "WD" else [page],
    }
    flags = {"type": "answerable" if answerable else "unanswerable", "no_answer": status != "ok", "code_refusal": refusal}
    return saved, flags, grade if answerable else "", "" if answerable else invented


def _write_runs(tree, golden_manifest_sha):
    key, rows, cells = {}, {}, {}
    for run in RUNS:
        systems = ("PI", "HY", "HY5", "WD") if run == RUNS[0] else SYSTEMS
        final = 2 if run == RUNS[0] else 1
        tree.write_json(f"runs/{run}/part_{final}/run_manifest.json", {
            "schema": "s11-run-manifest-v1", "run_name": run, "part_name": f"part_{final}",
            "part_number": final, "status": "completed", "golden_manifest_sha256": golden_manifest_sha,
            "order": {"systems": list(systems), "question_ids": list(ITEMS)},
        })
        for system in systems:
            part = 1 if system == "PI" else final
            for qid in ITEMS:
                path = f"runs/{run}/part_{part}/{system.lower()}/{qid}.json"
                if system == "HY5":
                    tree.write_json(path, {"system": system, "question_id": qid,
                                           "selected_pages": [2] if qid in ITEMS[:8] else [30]})
                    continue
                saved, flags, grade, invented = _answer_and_grade(run, system, qid)
                tree.write_json(path, saved)
                blind_id = f"G{len(key) + 1:03d}"
                session = len(key) // 48 + 1
                key[blind_id] = {"system": system, "run": run, "qid": qid}
                rows[blind_id] = {**flags, "session": session}
                cells[blind_id] = grade, invented, str(session)
    return key, rows, cells


def _write_grading(tree, golden_sha, key, rows, cells):
    grades = "blind_id,grade,invented_specific,session\r\n" + "".join(
        ",".join((blind_id, *values)) + "\r\n" for blind_id, values in cells.items()
    )
    export_sha = tree.write_json("grading/export/export_manifest.json", {
        "schema": "s11-grading-export-v1", "practice": False, "golden_sha256": golden_sha,
        "files_sha256": {"rows.json": tree.write_json("grading/export/rows.json", rows),
                         "key/key.json": tree.write_json(GRADES_KEY, key)},
    })
    tree.write_json("grading/freeze/grades_freeze.json", {
        "schema": "s11-grading-freeze-v1", "regrade": False, "frozen_at_utc": "2026-12-07T12:00:00.000Z",
        "file_sha256": tree.write(GRADES_CSV, grades.encode()), "export_manifest_sha256": export_sha,
    })
    old_ids = [blind_id for blind_id, row in key.items() if row["system"] == "PI" and row["run"] == RUNS[0]]
    regrade_key = {f"R{index:02d}": old for index, old in enumerate(reversed(old_ids), 1)}
    regrade_rows, lines = {}, ["blind_id,grade,invented_specific"]
    for new, old in regrade_key.items():
        regrade_rows[new] = {name: value for name, value in rows[old].items() if name != "session"}
        grade, invented, _ = cells[old]
        if key[old]["qid"] == ITEMS[0]:
            grade = "0.5"
        if key[old]["qid"] == ITEMS[12]:
            invented = "yes"
        lines.append(",".join((new, grade, invented)))
    regrade_export_sha = tree.write_json("grading/regrade/export_manifest.json", {
        "schema": "s11-regrade-export-v1", "grading_export_manifest_sha256": export_sha,
        "files_sha256": {"rows.json": tree.write_json("grading/regrade/rows.json", regrade_rows),
                         "key_regrade/key.json": tree.write_json("grading/key_regrade/key.json", regrade_key)},
    })
    tree.write_json("grading/freeze/regrade_freeze.json", {
        "schema": "s11-grading-freeze-v1", "regrade": True, "frozen_at_utc": "2026-12-08T12:00:00.000Z",
        "file_sha256": tree.write(REGRADE_CSV, ("\n".join(lines) + "\n").encode()),
        "export_manifest_sha256": regrade_export_sha,
    })


def _write_judge_validation(tree, *, bad_verdict):
    lines = ["val_id,label"]
    key = {}
    for system, table in zip(SYSTEMS, (((3, 1), (0, 1)), ((2, 0), (1, 1)), ((1, 1), (1, 0))), strict=True):
        for row, counts in enumerate(table):
            for column, count in enumerate(counts):
                for _ in range(count):
                    val_id = f"V{len(key) + 1:02d}"
                    label = "supported" if row == 0 else "not_supported"
                    key[val_id] = {"system": system, "run": RUNS[0], "qid": ITEMS[0],
                                   "statement_index": len(key), "context_sha256": _sha(b"[]"), "verdict": 1 - column}
                    lines.append(f"{val_id},{label}")
    if bad_verdict is not None:
        key["V01"]["verdict"] = bad_verdict
    export_sha = tree.write_json("judge_val/export/export_manifest.json", {
        "schema": "s11-judge-val-export-v1", "drawn_count": len(key), "stratum_order": list(SYSTEMS),
        "counts": {"drawn": [5, 4, 3], "shortfall": [9, 9, 10]},
        "files_sha256": {"key/key.json": tree.write_json(LABEL_KEY, key)},
    })
    tree.write_json("judge_val/freeze/labels_freeze.json", {
        "schema": "s11-judge-val-labels-freeze-v1", "frozen_at_utc": "2026-12-08T12:00:00.000Z",
        "file_sha256": tree.write(LABELS_CSV, ("\n".join(lines) + "\n").encode()), "export_manifest_sha256": export_sha,
    })


def _judge_input(run, system, qid, *, empty_context):
    from eval.s11.ragas_inputs import compute_ragas_input_sha256

    content = {"user_input": QUESTION, "response": ANSWER, "reference": REFERENCE,
               "retrieved_contexts": [] if empty_context else [CLAIM]}
    return {"run_id": run, "system": system, "question_id": qid,
            **content, "input_sha256": compute_ragas_input_sha256(**content)}


def _judge_attempt(
    run, *, repeat, attempt, status, inputs_sha, inputs, faith_scores, invalid_faithfulness, invalid_all_metrics,
    attempt_scores,
):
    items, validity = [], {}
    common_score = attempt_scores.get((run, repeat, attempt))
    for system in SYSTEMS:
        rows = [row for row in inputs if row["system"] == system]
        values = faith_scores.get((run, system, repeat, attempt), (0.50,) * len(rows))
        for row, faith in zip(rows, values, strict=True):
            metric_values = (faith, 0.50, 0.50) if common_score is None else (common_score,) * len(RAGAS_METRICS)
            scores = {name: {"value": value, "is_nan": value is None, "error_type": None}
                      for name, value in zip(RAGAS_METRICS, metric_values, strict=True)}
            items.append({"run_id": run, "system": system, "question_id": row["question_id"], "repeat": repeat,
                          "input_sha256": row["input_sha256"], "metrics": scores,
                          "flags": {"faith_zero_no_context": not row["retrieved_contexts"]}})
        validity[system] = {}
        for metric in RAGAS_METRICS:
            identity = run, system, repeat
            invalid = identity in invalid_all_metrics or (metric == "faithfulness" and identity in invalid_faithfulness)
            reason = "no_included_items" if not rows else "nan_or_error" if invalid else None
            validity[system][metric] = {"valid": reason is None, "reason": reason, "counts": {"included": len(rows)}}
    manifest = {
        "status": status, "repeat_invalid": attempt == 2 and status == "infra_failed",
        "judge": {"id": "primary", "deployment": "gpt-4.1-mini"},
        "repeat": repeat, "attempt": attempt, "inputs_sha256": inputs_sha, "metric_validity": validity,
    }
    return manifest, {"status": status, "items": items, "metrics": {}}


def _judging_files(
    included, *, faith_scores=None, invalid_faithfulness=(), invalid_all_metrics=(), attempts=None,
    attempt_scores=None, empty_contexts=(),
):
    faith_scores = faith_scores or {}
    attempts = attempts or {}
    attempt_scores = attempt_scores or {}
    files = {}
    for run in RUNS:
        prefix = f"judging/{run}"
        rows = [_judge_input(run, system, qid, empty_context=(run, system, qid) in empty_contexts)
                for system in SYSTEMS for qid in included.get((run, system), ())]
        raw = b"".join(json.dumps(row).encode() + b"\n" for row in rows)
        inputs_sha = _sha(raw)
        files[f"{prefix}/inputs/inputs.jsonl"] = raw
        files[f"{prefix}/inputs/inputs_manifest.json"] = json.dumps({
            "schema": "s11-judging-inputs-v1", "built_by": "primary", "inputs_sha256": inputs_sha, "line_count": len(rows),
        }).encode()
        for repeat in (1, 2, 3):
            for attempt, status in enumerate(attempts.get((run, repeat), ("completed",)), 1):
                path = f"{prefix}/primary/repeat_{repeat}/attempt_{attempt}"
                manifest, results = _judge_attempt(run, repeat=repeat, attempt=attempt, status=status,
                                                   inputs_sha=inputs_sha, inputs=rows, faith_scores=faith_scores,
                                                   invalid_faithfulness=invalid_faithfulness,
                                                   invalid_all_metrics=invalid_all_metrics, attempt_scores=attempt_scores)
                files[f"{path}/manifest.json"] = json.dumps(manifest).encode()
                files[f"{path}/results.json"] = json.dumps(results).encode()
                files[f"{path}/recorder.jsonl"] = b""
    return files


def _write_judging_pins(tree):
    included = {}
    for run in RUNS:
        for system in SYSTEMS:
            eligible = []
            for qid in ANSWERABLE:
                saved, _, _, _ = _answer_and_grade(run, system, qid)
                if saved["status"] == "ok" and not saved["refusal"]:
                    eligible.append(qid)
            included[run, system] = eligible
    for name, raw in _judging_files(included).items():
        tree.write(name, raw)


@pytest.fixture
def make_tree(tmp_path, monkeypatch):
    def make(*, bad_verdict=None):
        root = tmp_path / "synthetic"
        tree = SyntheticTree(root)
        monkeypatch.setattr(stats, "ROOT", root)
        monkeypatch.setattr(unseal, "ROOT", root)
        tree.write("S11_FIXTURE_TREE.txt", b"synthetic inputs\n")
        golden_sha = tree.write_json(GOLDEN, {
            "schema": golden.SCHEMA, "pdf_sha256": golden.EXPECTED_PDF_SHA256,
            "page_convention": golden.EXPECTED_PAGE_CONVENTION,
            "test": [_gold_item(qid, answerable=qid in ANSWERABLE) for qid in ITEMS],
            "dev": [_gold_item(qid, answerable=True) for qid in golden.EXPECTED_DEV_IDS],
        })
        manifest, _ = freeze.freeze_manifest([GOLDEN], GOLDEN_MANIFEST, root=root)
        key, rows, cells = _write_runs(tree, _sha(manifest.read_bytes()))
        _write_grading(tree, golden_sha, key, rows, cells)
        _write_judge_validation(tree, bad_verdict=bad_verdict)
        _write_judging_pins(tree)
        return tree
    return make


def _refused(tree, capsys, *, fixture=False, public=False):
    assert tree.invoke(fixture=fixture, public=public) != 0
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("REFUSED ")
    assert_no_source_words(err, [QUESTION, REFERENCE, CLAIM, ANSWER, NOTE])


@pytest.mark.parametrize("record", [None, {"schema": "invalid"}])
def test_stats_refuses_missing_or_invalid_unseal(tmp_path, capsys, monkeypatch, record):
    tree = SyntheticTree(tmp_path)
    if record is not None:
        tree.write_json(RECORD, record)

    def unexpected_open(*args, **kwargs):
        pytest.fail("Stats opened a sealed input before validating the unseal record")

    monkeypatch.setattr(stats, "_fixed_paths", unexpected_open)
    _refused(tree, capsys)
    assert not tree.json_report.exists() and not tree.markdown_report.exists()


@pytest.mark.parametrize("changed", [GRADES_CSV, RESULT, GOLDEN, SAVED_ANSWER])
def test_stats_refuses_changed_pin_before_parsing(make_tree, capsys, monkeypatch, judging_dependencies, changed):
    tree = make_tree()
    tree.make_unseal(capsys)
    tree.write(changed, (tree.root / changed).read_bytes() + b"\n")

    def unexpected_parse(*args, **kwargs):
        pytest.fail("Stats parsed a score input before verifying all pins")

    monkeypatch.setattr(stats, "_load_core_inputs", unexpected_parse)
    _refused(tree, capsys)
    assert not tree.json_report.exists() and not tree.markdown_report.exists()


@pytest.mark.parametrize("removed", [SAVED_ANSWER, GRADES_KEY, RESULT])
def test_stats_refuses_unpinned_required_input(make_tree, capsys, monkeypatch, judging_dependencies, removed):
    tree = make_tree()
    tree.make_unseal(capsys)
    record = tree.read_json(RECORD)
    del record["artifact_sha256"][removed]
    record["pinned_file_count"] = len(record["artifact_sha256"])
    tree.write_json(RECORD, record)
    original_open = Path.open

    def watch_open(self, *args, **kwargs):
        assert self.resolve() != (tree.root / removed).resolve(), "Stats opened an unpinned input"
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", watch_open)
    _refused(tree, capsys)
    assert not tree.json_report.exists() and not tree.markdown_report.exists()


@pytest.mark.parametrize("scenario", ["no_marker", "data_s11", "repo_data"])
def test_stats_refuses_unsafe_fixture(tmp_path, capsys, monkeypatch, scenario):
    repo = tmp_path / "synthetic_repo"
    monkeypatch.setattr(stats, "ROOT", repo)
    paths = {"no_marker": tmp_path / "unmarked", "data_s11": tmp_path / "DaTa" / "S11" / "marked",
             "repo_data": repo / "data" / "marked"}
    tree = SyntheticTree(paths[scenario])
    if scenario != "no_marker":
        tree.write("S11_FIXTURE_TREE.txt", b"synthetic")

    def unexpected_open(*args, **kwargs):
        pytest.fail("Stats entered fixture loading before checking the fixture guard")

    monkeypatch.setattr(stats, "_fixture_artifacts", unexpected_open)
    _refused(tree, capsys, fixture=True)
    assert not tree.json_report.exists() and not tree.markdown_report.exists()


def test_fixture_refuses_real_input_override(tmp_path, capsys):
    tree = SyntheticTree(tmp_path / "marked")
    tree.write("S11_FIXTURE_TREE.txt", b"synthetic")
    assert stats.main(["--fixture", str(tree.root), "--golden", str(tmp_path / "other.json")]) != 0
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("REFUSED ")
    assert not tree.json_report.exists() and not tree.markdown_report.exists()


@pytest.mark.parametrize("name", ["stats/final/stats.json", "stats/final/stats.md", "tracked/stats_sha256.json"])
def test_stats_refuses_existing_output(tmp_path, capsys, name):
    tree = SyntheticTree(tmp_path)
    tree.write("S11_FIXTURE_TREE.txt", b"synthetic")
    previous = b"existing output"
    tree.write(name, previous)
    _refused(tree, capsys, fixture=True, public=True)
    assert (tree.root / name).read_bytes() == previous
    assert {path for path in (tree.json_report, tree.markdown_report, tree.copy) if path.exists()} == {tree.root / name}


def test_stats_real_mode_uses_verified_snapshot(make_tree, capsys, monkeypatch, judging_dependencies):
    tree = make_tree()
    tree.make_unseal(capsys)
    verify = stats._verify_pins

    def mutate_after_verification(paths):
        verified = verify(paths)
        tree.write(GRADES_CSV, b"altered after verification")
        tree.write(RESULT, b"altered after verification")
        return verified

    monkeypatch.setattr(stats, "_verify_pins", mutate_after_verification)
    assert tree.invoke(fixture=False) == 0
    report = json.loads(tree.json_report.read_bytes())
    assert report["fixture"] is False and report["mode"] == "REAL"
    assert report["unseal_record_sha256"] == _sha((tree.root / RECORD).read_bytes())
    assert report["correctness"]["question_means"]["PI"][ITEMS[0]] == {"exact": "1/1", "decimal": 1.0}
    _assert_cli_ragas(report)


def test_wilson_known_value():
    assert stats.wilson_95(8, 12) == pytest.approx((0.3906, 0.8619), abs=1e-4)


def test_paired_correctness_known_sign_and_tie_rule():
    differences = [Fraction(1, 6)] * 7 + [Fraction(0)] * 3 + [Fraction(-1, 6)] * 2
    result = stats.paired_correctness(dict(zip(ANSWERABLE, differences, strict=True)))
    assert (result["wins"], result["ties"], result["losses"], result["k"]) == (7, 3, 2, 9)
    assert result["p"] == Fraction(23, 128)
    assert result["median"] == Fraction(1, 6)
    assert result["range"] == (Fraction(-1, 6), Fraction(1, 6))
    assert stats._json_value(result["median"]) == {"exact": "1/6", "decimal": 0.166667}
    assert stats._json_value(result["p"]) == {"exact": "23/128", "decimal": 0.179688}


def test_sign_test_undefined_without_non_ties():
    result = stats.paired_correctness(dict.fromkeys(ANSWERABLE, Fraction(0)))
    assert (result["wins"], result["ties"], result["losses"], result["k"]) == (0, 12, 0, 0)
    assert result["p"] is None and result["p_undefined_reason"] == "undefined (no non-tied questions)"
    assert result["median"] == Fraction(0) and result["range"] == (Fraction(0), Fraction(0))


def test_kappa_known_value():
    result = stats.kappa_summary([[30, 3], [2, 5]])
    assert result["p_o"] == Fraction(35, 40)
    assert result["p_e"] == Fraction(1112, 1600)
    assert float(result["kappa"]) == pytest.approx(0.590164, abs=1e-6)
    assert result["p_pos"] == Fraction(60, 65) and result["p_neg"] == Fraction(10, 15)
    assert result["prevalence_index"] == Fraction(25, 40) and result["bias_index"] == Fraction(1, 40)


@pytest.mark.parametrize("supported", [5, 0])
def test_kappa_undefined_rates(supported):
    table = [[supported, 0], [0, 0]]
    result = stats.kappa_summary(table)
    assert result["table"] == table and result["n"] == result["agreement_count"] == supported
    assert result["kappa"] is None and result["p_neg"] is None
    if supported:
        assert result["p_o"] == result["p_e"] == result["p_pos"] == result["prevalence_index"] == Fraction(1)
        assert result["bias_index"] == Fraction(0)
    else:
        assert all(result[field] is None for field in ("p_o", "p_e", "p_pos", "prevalence_index", "bias_index"))


@pytest.mark.parametrize("verdict", [True, "1", 2])
def test_judge_verdict_requires_exact_binary_integer(make_tree, capsys, judging_dependencies, verdict):
    tree = make_tree(bad_verdict=verdict)
    _refused(tree, capsys, fixture=True)
    assert not tree.json_report.exists() and not tree.markdown_report.exists()


def test_hit_equivalence_with_frozen_scorers():
    answerable, unanswerable = (_gold_item(ITEMS[0], answerable=True), _gold_item(ITEMS[12], answerable=False))
    page_text = {2: f"{ANSWER} 3.", 8: f"{REFERENCE} 3.", 30: f"{NOTE} 3."}
    scenarios = (
        (answerable, "ok", False, [2, 2], f"{ANSWER} is 3 [p. 2].", (True, True)),
        (answerable, "ok", False, [8], f"{ANSWER} is 3 [p. 8] [p. x].", (True, True)),
        (answerable, "ok", False, [], f"{ANSWER} is 3 [p. 30].", (False, False)),
        (answerable, "ok", False, [2], ANSWER, (True, False)),
        (answerable, "failed:empty_answer", False, [2], f"{ANSWER} [p. 2].", (True, False)),
        (answerable, "ok", True, [2], f"{ANSWER} [p. 2].", (True, False)),
        (unanswerable, "ok", True, [2], ANSWER, (None, None)),
    )
    for system in SYSTEMS:
        for item, status, refusal, pages, answer, expected in scenarios:
            record = {"system": system, "question_id": item["id"], "status": status,
                      "refusal": refusal, "pages_given": pages, "answer": answer}
            oracle = metrics.score_result_record(record, item, page_text, run_id=RUNS[0])
            assert stats.item_hits(record, item, run_id=RUNS[0]) == (oracle["hit_R"], oracle["hit_C"]) == expected
    for item, expected in ((answerable, (True, None)), (unanswerable, (None, None))):
        record = {"system": "HY5", "question_id": item["id"], "selected_pages": [2]}
        oracle = metrics.score_hy5_record(record, item, run_id=RUNS[0])
        assert stats.item_hits(record, item, run_id=RUNS[0]) == (oracle["hit_R"], oracle["hit_C"]) == expected


def _assert_correctness(report):
    correctness = report["correctness"]
    means = correctness["question_means"]
    assert means == {
        "PI": {**dict.fromkeys(ANSWERABLE, {"exact": "1/1", "decimal": 1.0}),
               ITEMS[1]: {"exact": "5/6", "decimal": 0.833333}, ITEMS[2]: {"exact": "2/3", "decimal": 0.666667}},
        "HY": {**dict.fromkeys(ANSWERABLE, {"exact": "1/1", "decimal": 1.0}),
               ITEMS[0]: {"exact": "5/6", "decimal": 0.833333}, ITEMS[3]: {"exact": "2/3", "decimal": 0.666667}},
        "WD": {**dict.fromkeys(ANSWERABLE, {"exact": "1/1", "decimal": 1.0}),
               ITEMS[0]: {"exact": "5/6", "decimal": 0.833333}},
    }
    zero = {"exact": "0/1", "decimal": 0.0}
    narrower, wider = (
        ({"exact": "-1/3", "decimal": -0.333333}, {"exact": "1/6", "decimal": 0.166667}),
        ({"exact": "-1/3", "decimal": -0.333333}, {"exact": "1/3", "decimal": 0.333333}),
    )
    expected = (
        ("HY", (2, 8, 2, 4), wider, {ITEMS[3]: wider[1]}),
        ("WD", (1, 9, 2, 3), narrower, {}),
    )
    for other, counts, bounds, exceptions in expected:
        comparison = correctness["comparisons"][other]
        assert comparison["n"] == len(ANSWERABLE)
        assert tuple(comparison[name] for name in ("wins", "ties", "losses", "k")) == counts
        assert comparison["p"] == {"exact": "1/1", "decimal": 1.0}
        assert comparison["median"] == zero and comparison["range"] == list(bounds)
        assert comparison["differences"] == {
            **dict.fromkeys(ANSWERABLE, zero), ITEMS[0]: narrower[1],
            ITEMS[1]: {"exact": "-1/6", "decimal": -0.166667}, ITEMS[2]: narrower[0], **exceptions,
        }
    assert correctness["refusals"] == {
        system: {"correct": correct, "unanswerable_n": 12, "over_refusals": over, "answerable_n": 36}
        for system, correct, over in (("PI", 11, 1), ("HY", 11, 0), ("WD", 12, 0))
    }


def _assert_hits_and_agreement(report):
    bounds = {8: (0.3906, 0.8619), 11: (0.6461, 0.9851), 12: (0.7575, 1.0000)}
    expected_hits = {"PI": {"R": 8, "C": 8}, "HY": {"R": 12, "C": 12}, "WD": {"R": 12, "C": 11}, "HY5": {"R": 8}}
    for system, expected in expected_hits.items():
        hits = report["hits"][system]
        assert hits.keys() == {"label", "run_count", *expected}
        for kind, count in expected.items():
            assert hits[kind]["n"] == len(ANSWERABLE) and hits[kind]["hits"] == count
            assert hits[kind]["wilson_95"] == pytest.approx(bounds[count], abs=1e-4)
    assert report["hits"]["HY5"]["label"] == "HY5: 1 run"

    judges = report["judge_agreement"]
    overall = judges["overall"]
    assert overall["table"] == [[6, 2], [2, 2]] and overall["n"] == 12 and overall["agreement_count"] == 8
    assert overall["p_o"] == {"exact": "2/3", "decimal": 0.666667}
    assert overall["p_e"] == {"exact": "5/9", "decimal": 0.555556}
    assert overall["kappa"] == {"exact": "1/4", "decimal": 0.25}
    assert overall["p_pos"] == {"exact": "3/4", "decimal": 0.75}
    assert overall["p_neg"] == {"exact": "1/2", "decimal": 0.5}
    assert overall["prevalence_index"] == {"exact": "1/3", "decimal": 0.333333}
    assert overall["bias_index"] == {"exact": "0/1", "decimal": 0.0}
    assert judges["strata"] == {
        "PI": {"table": [[3, 1], [0, 1]], "n": 5, "shortfall": 9},
        "HY": {"table": [[2, 0], [1, 1]], "n": 4, "shortfall": 9},
        "WD": {"table": [[1, 1], [1, 0]], "n": 3, "shortfall": 10},
    }

    regrade = report["regrade_agreement"]
    assert (regrade["agreement"], regrade["n"], regrade["changed"]) == (14, 16, 2)
    assert regrade["fraction"] == {"exact": "7/8", "decimal": 0.875}
    for kind, n in (("answerable", len(ANSWERABLE)), ("unanswerable", len(ITEMS) - len(ANSWERABLE))):
        assert regrade["by_type"][kind] == {"n": n, "agreement": n - 1, "changed": 1}


def _assert_cli_ragas(report):
    ragas = report["ragas"]
    assert set(ragas) == set(RAGAS_METRICS)
    for metric, block in ragas.items():
        for system, rollup in block["systems"].items():
            assert tuple(row["valid_repeat_count"] for row in rollup["runs"].values()) == (3, 3, 3)
            assert rollup["included_run_count"] == 3 and rollup["strict_drop_count"] == 0
            assert rollup["label"] == (WD_FAITHFULNESS_LABEL if system == "WD" and metric == "faithfulness" else None)
            for question in rollup["questions"].values():
                assert (question["value"], question["run_sd"], question["judge_sd"]) == (0.5, 0.0, 0.0)
        for comparator, pair in block["comparisons"].items():
            assert pair["paired_count"] == 12 and pair["dropped_count"] == 0
            assert pair["mean_absolute_difference"] == pair["judge_sd_used"] == 0.0
            assert pair["verdict"] == "not separable"
            assert pair["label"] == (WD_FAITHFULNESS_LABEL if comparator == "WD" and metric == "faithfulness" else None)


def test_stats_fixture_writes_complete_report(make_tree, capsys, judging_dependencies):
    tree = make_tree()
    assert tree.invoke(public=True) == 0
    out, err = capsys.readouterr()
    assert err == "" and not (tree.root / RECORD).exists()
    report = json.loads(tree.json_report.read_bytes())
    markdown = tree.markdown_report.read_text(encoding="utf-8")
    assert report["fixture"] is True and report["mode"] == "FIXTURE" and "**FIXTURE**" in markdown
    assert report["rules_version"] == "s11-metrics-v1"
    assert report["metrics_sha256"] == _sha(Path(metrics.__file__).read_bytes())
    assert report["golden_sha256"] == _sha((tree.root / GOLDEN).read_bytes())
    assert report["unseal_record_sha256"] is None
    for title in ("D46-13 Correctness and refusals", "D46-14 R/C hits", "D46-14 Ragas", "D46-15 Judge validation agreement",
                  "D46-19 Regrade agreement"):
        assert f"## {title}" in markdown
    assert "hit = (· ∩ U ≠ ∅)" in markdown and "HY5: 1 run" in markdown
    assert "Exact agreement is 14/16" in markdown and "Changed items = 2" in markdown
    assert WD_FAITHFULNESS_LABEL in markdown and "not separable" in markdown
    _assert_correctness(report)
    _assert_hits_and_agreement(report)
    _assert_cli_ragas(report)

    copy_raw = tree.copy.read_text(encoding="utf-8")
    for text in (out, copy_raw):
        assert_no_source_words(text, [QUESTION, REFERENCE, CLAIM, ANSWER, NOTE])
    summary, copy = json.loads(out), json.loads(copy_raw)
    hashes = {"stats_json_sha256": _sha(tree.json_report.read_bytes()),
              "stats_md_sha256": _sha(tree.markdown_report.read_bytes())}
    assert summary == {"stats_json": str(tree.json_report), "stats_md": str(tree.markdown_report),
                       "public_copy": str(tree.copy), "public_copy_sha256": _sha(tree.copy.read_bytes()),
                       **hashes, **COUNT_FIELDS}
    assert copy == {**hashes, **COUNT_FIELDS, "written_at_utc": copy["written_at_utc"]}


WD_FAITHFULNESS_LABEL = "not like-for-like (whole document as context)"
R1, R2, R3 = RUNS
ROLLUP_QIDS = ["A", "B", "C"]


def _ragas_fixture(included, *, attempts=None, **options):
    files = _judging_files(included, attempts=attempts, **options)
    # On retry, the record pins the earlier manifest and the selected attempt's artifacts.
    prior_outputs = {
        f"judging/{run}/primary/repeat_{repeat}/attempt_1/{name}"
        for (run, repeat), statuses in (attempts or {}).items() if len(statuses) > 1
        for name in ("results.json", "recorder.jsonl")
    }
    pins = {name: _sha(raw) for name, raw in files.items() if name not in prior_outputs}
    raw = {name: files[name] for name in pins if not name.endswith("/recorder.jsonl")}
    qids = {qid for ids in included.values() for qid in ids}
    inputs = stats.CoreInputs(
        {qid: {"answerable": True} for qid in sorted(qids)},
        {(run, system, qid): {"status": "ok", "refusal": False}
         for (run, system), ids in included.items() for qid in ids},
        {}, [], {}, {},
    )
    return stats.VerifiedArtifacts(raw, pins), inputs


@pytest.fixture
def rollup_artifacts(judging_dependencies):
    included = {
        (R1, "PI"): ("A", "B"), (R1, "HY"): ("A", "B"), (R1, "WD"): ("A", "B"),
        (R2, "PI"): ("A",), (R2, "HY"): ("A", "B"), (R2, "WD"): (),
        (R3, "PI"): ("A", "B", "C"), (R3, "HY"): ("A", "B"), (R3, "WD"): ("A", "B"),
    }
    values = {
        (R1, "PI"): ((0.25, 0.00), (0.50, 0.00), (0.75, 0.00)),
        (R1, "HY"): ((0.90, 0.90), (0.50, 0.75), (0.75, 0.25)),
        (R1, "WD"): ((0.75, 0.50), (0.50, 0.25), (0.25, 0.75)),
        (R2, "PI"): ((0.125,), (0.375,), (0.625,)),
        (R2, "HY"): ((0.25, 0.25), (0.50, None), (0.75, 0.75)),
        (R3, "PI"): ((0.875, 0.25, 0.50), (0.50, 0.50, 0.50), (0.25, 0.75, 0.50)),
        (R3, "HY"): ((0.125, 0.25), (0.25, 0.50), (0.375, 0.75)),
        (R3, "WD"): ((0.50, 0.25), (0.50, 0.50), (0.50, 0.75)),
    }
    faith = {(run, system, repeat, 1): scores for (run, system), rows in values.items()
             for repeat, scores in enumerate(rows, 1)}
    for system, repeat_one in (("PI", (0.25, 0.00)), ("HY", (0.25, 0.50)), ("WD", (0.75, 0.50))):
        faith[R1, system, 1, 2] = repeat_one
    return _ragas_fixture(
        included, faith_scores=faith, empty_contexts={(R1, "PI", "B")},
        attempts={(R1, 1): ("infra_failed", "completed")}, attempt_scores={(R1, 1, 1): 0.90},
        invalid_all_metrics={(R1, "HY", 3)},
        invalid_faithfulness={(R1, "WD", 2), (R3, "PI", 2), (R3, "PI", 3),
                              (R3, "HY", 1), (R3, "HY", 2), (R3, "HY", 3)},
    )


@pytest.fixture
def rollup_repeats(rollup_artifacts):
    return stats._load_ragas_repeats(*rollup_artifacts)


@pytest.fixture
def rollup(rollup_artifacts):
    return stats._summarize_ragas(*rollup_artifacts)


def _close(actual, expected):
    if expected is None:
        assert actual is None
    else:
        assert actual == pytest.approx(expected, abs=1e-6)


def test_ragas_all_valid_includes_empty_context_zero(rollup, rollup_repeats):
    run = rollup["faithfulness"]["systems"]["PI"]["runs"][R1]
    assert run["valid_repeat_count"] == 3 and run["included"] is True
    assert run["items"] == {"A": {"value": 0.50, "judge_sd": 0.25}, "B": {"value": 0.0, "judge_sd": 0.0}}
    for repeat in (1, 2, 3):
        evidence = rollup_repeats[R1, repeat]
        assert evidence.scores["PI"]["B"]["flags"]["faith_zero_no_context"] is True
        assert stats._repeat_values(evidence, "PI", "faithfulness")[0]["B"] == 0.0


def test_ragas_system_metric_invalid_repeat_is_excluded(rollup):
    for metric in RAGAS_METRICS:
        run = rollup[metric]["systems"]["HY"]["runs"][R1]
        assert run["valid_repeat_count"] == 2
        assert run["repeat_validity"]["3"] == {"valid": False, "reason": "nan_or_error", "attempt": 1}
        expected = (0.375, 0.625) if metric == "faithfulness" else (0.50, 0.50)
        assert tuple(run["items"][qid]["value"] for qid in ("A", "B")) == expected


def test_ragas_exhausted_retry_excludes_repeat_for_all_systems(judging_dependencies):
    included = {(R1, system): ("A",) for system in SYSTEMS}
    faith = {(R1, "PI", 1, 1): (0.25,), (R1, "PI", 2, 1): (0.75,)}
    faith.update({(R1, system, 3, attempt): (0.90,) for system in SYSTEMS for attempt in (1, 2)})
    report = stats._summarize_ragas(*_ragas_fixture(
        included, faith_scores=faith, attempts={(R1, 3): ("infra_failed", "infra_failed")},
    ))
    for metric, block in report.items():
        for system, rollup in block["systems"].items():
            run = rollup["runs"][R1]
            assert run["valid_repeat_count"] == 2 and run["included"] is True
            assert rollup["included_run_count"] == rollup["strict_drop_count"] == 1
            assert run["repeat_validity"]["3"] == {"valid": False, "reason": "repeat_invalid", "attempt": 2}
            assert run["items"]["A"]["value"] == 0.50
            sd = 0.353553 if metric == "faithfulness" and system == "PI" else 0.0
            _close(run["items"]["A"]["judge_sd"], sd)


def test_ragas_manifest_metric_invalid_is_local(rollup):
    faith = rollup["faithfulness"]["systems"]["WD"]["runs"][R1]
    assert faith["valid_repeat_count"] == 2
    assert faith["repeat_validity"]["2"]["reason"] == "nan_or_error"
    assert tuple(faith["items"][qid]["value"] for qid in ("A", "B")) == (0.50, 0.625)
    for metric in RAGAS_METRICS[1:]:
        run = rollup[metric]["systems"]["WD"]["runs"][R1]
        assert run["valid_repeat_count"] == 3 and run["repeat_validity"]["2"]["valid"]
        assert tuple(run["items"][qid]["value"] for qid in ("A", "B")) == (0.50, 0.50)


def test_ragas_nonfinite_item_invalidates_system_metric_repeat(rollup, rollup_repeats):
    faith = rollup["faithfulness"]["systems"]["HY"]["runs"][R2]
    assert faith["valid_repeat_count"] == 2
    assert faith["repeat_validity"]["2"]["reason"] == "nonfinite_or_error"
    assert tuple(faith["items"][qid]["value"] for qid in ("A", "B")) == (0.50, 0.50)
    for metric in RAGAS_METRICS[1:]:
        run = rollup[metric]["systems"]["HY"]["runs"][R2]
        assert run["valid_repeat_count"] == 3 and run["repeat_validity"]["2"]["valid"]
        assert tuple(run["items"][qid]["value"] for qid in ("A", "B")) == (0.50, 0.50)

    evidence = rollup_repeats[R2, 2]
    a, b = (evidence.scores["HY"][qid] for qid in ("A", "B"))
    missing_value = {**b, "metrics": {**b["metrics"], "faithfulness": {"is_nan": False, "error_type": None}}}
    for hy_scores in ({"A": a}, {"A": a, "B": missing_value}):
        changed = replace(evidence, scores={**evidence.scores, "HY": hy_scores})
        assert stats._repeat_values(changed, "HY", "faithfulness") == (None, "missing_item_score")


def test_ragas_retry_replaces_infra_failed_first_attempt(rollup, rollup_repeats, rollup_artifacts):
    evidence = rollup_repeats[R1, 1]
    assert evidence.manifest["attempt"] == 2
    assert stats._repeat_values(evidence, "HY", "faithfulness") == ({"A": 0.25, "B": 0.50}, None)
    run = rollup["faithfulness"]["systems"]["HY"]["runs"][R1]
    assert tuple(run["items"][qid]["value"] for qid in ("A", "B")) == (0.375, 0.625)

    artifacts, inputs = rollup_artifacts
    filename = f"judging/{R1}/primary/repeat_1/attempt_2/results.json"
    original = artifacts.object(filename)
    rows = original["items"]
    for changed in ([*rows, rows[0]], [{**rows[0], "run_id": R2}, *rows[1:]]):
        raw = json.dumps({**original, "items": changed}).encode()
        corrupted = replace(artifacts, raw={**artifacts.raw, filename: raw}, digests={**artifacts.digests, filename: _sha(raw)})
        with pytest.raises(stats.StatsRefused, match="Duplicate or conflicting"):
            stats._load_ragas_repeats(corrupted, inputs)


def test_ragas_no_included_items(rollup):
    for metric in RAGAS_METRICS:
        run = rollup[metric]["systems"]["WD"]["runs"][R2]
        assert run["valid_repeat_count"] == 0 and not run["included"] and run["items"] == {}
        assert {item["reason"] for item in run["repeat_validity"].values()} == {"no_included_items"}


def test_ragas_excludes_all_invalid_runs_and_counts_strict_drops(rollup):
    faith_counts = {"PI": ((3, 3, 1), 3, 1), "HY": ((2, 2, 0), 2, 2), "WD": ((2, 0, 3), 2, 1)}
    other_counts = {"PI": ((3, 3, 3), 3, 0), "HY": ((2, 3, 3), 3, 1), "WD": ((3, 0, 3), 2, 0)}
    for metric, block in rollup.items():
        expected = faith_counts if metric == "faithfulness" else other_counts
        for system, (repeats, included, drops) in expected.items():
            lane = block["systems"][system]
            assert tuple(run["valid_repeat_count"] for run in lane["runs"].values()) == repeats
            assert lane["included_run_count"] == included and lane["strict_drop_count"] == drops
    excluded = rollup["faithfulness"]["systems"]["HY"]["runs"][R3]
    assert excluded["included"] is False and excluded["items"] == {}


def _assert_ragas_comparison(pair, *, differences, paired, dropped, means, counts, used, absolute, threshold, verdict):
    assert pair["paired_count"] == paired and pair["dropped_count"] == dropped
    assert pair["differences"] == pytest.approx(differences, abs=1e-6)
    assert (pair["pi_judge_sd_question_count"], pair["comparator_judge_sd_question_count"]) == counts
    _close(pair["pi_mean_judge_sd"], means[0])
    _close(pair["comparator_mean_judge_sd"], means[1])
    _close(pair["judge_sd_used"], used)
    _close(pair["mean_absolute_difference"], absolute)
    _close(pair["threshold"], threshold)
    assert pair["verdict"] == verdict


def test_ragas_pairs_only_questions_with_values_on_both_sides(rollup):
    comparisons = rollup["faithfulness"]["comparisons"]
    _assert_ragas_comparison(comparisons["HY"], differences={"A": 7 / 48, "B": -0.4375}, paired=2, dropped=1,
                             means=(0.125, 0.265165), counts=(2, 2), used=0.265165, absolute=7 / 24,
                             threshold=0.145833, verdict="not separable")
    _assert_ragas_comparison(comparisons["WD"], differences={"A": 1 / 12, "B": -0.4375}, paired=2, dropped=1,
                             means=(0.125, 0.195083), counts=(2, 2), used=0.195083, absolute=25 / 96,
                             threshold=0.130208, verdict="not separable")
    assert comparisons["WD"]["label"] == WD_FAITHFULNESS_LABEL
    for metric in RAGAS_METRICS[1:]:
        block = rollup[metric]
        for lane in block["systems"].values():
            for question in lane["questions"].values():
                if question["value"] is not None:
                    assert question["value"] == 0.5
                for field in ("run_sd", "judge_sd"):
                    if question[field] is not None:
                        assert question[field] == 0.0
        for pair in block["comparisons"].values():
            assert (pair["paired_count"], pair["dropped_count"]) == (2, 1)
            assert pair["mean_absolute_difference"] == pair["pi_mean_judge_sd"] == pair["comparator_mean_judge_sd"] == 0.0
            assert pair["verdict"] == "not separable"


def test_ragas_run_and_judge_sd_use_sample_sd_on_the_correct_axis(rollup):
    systems = rollup["faithfulness"]["systems"]
    expected_runs = {
        "PI": {R1: {"A": (0.5, 0.25), "B": (0.0, 0.0)}, R2: {"A": (0.375, 0.25)},
               R3: {"A": (0.875, None), "B": (0.25, None), "C": (0.5, None)}},
        "HY": {R1: {"A": (0.375, 0.176777), "B": (0.625, 0.176777)},
               R2: {"A": (0.5, 0.353553), "B": (0.5, 0.353553)}, R3: {}},
        "WD": {R1: {"A": (0.5, 0.353553), "B": (0.625, 0.176777)}, R2: {},
               R3: {"A": (0.5, 0.0), "B": (0.5, 0.25)}},
    }
    for system, runs in expected_runs.items():
        for run, expected in runs.items():
            scores = systems[system]["runs"][run]["items"]
            assert scores.keys() == expected.keys()
            for qid, (mean, judge_sd) in expected.items():
                _close(scores[qid]["value"], mean)
                _close(scores[qid]["judge_sd"], judge_sd)
    expected_questions = {
        "PI": {"A": (7 / 12, 0.260208, 0.25, 2), "B": (0.125, 0.176777, 0.0, 1), "C": (0.5, None, None, 0)},
        "HY": {"A": (0.4375, 0.088388, 0.265165, 2), "B": (0.5625, 0.088388, 0.265165, 2)},
        "WD": {"A": (0.5, 0.0, 0.176777, 2), "B": (0.5625, 0.088388, 0.213388, 2)},
    }
    for system, questions in expected_questions.items():
        for qid, (mean, run_sd, judge_sd, sd_n) in questions.items():
            row = systems[system]["questions"][qid]
            _close(row["value"], mean)
            _close(row["run_sd"], run_sd)
            _close(row["judge_sd"], judge_sd)
            assert row["judge_sd_run_count"] == sd_n


def test_ragas_judge_sd_na_with_one_valid_repeat(rollup):
    pi = rollup["faithfulness"]["systems"]["PI"]
    assert pi["runs"][R3]["valid_repeat_count"] == 1
    assert pi["questions"]["C"] == {
        "value": 0.5, "run_sd": None, "included_run_count": 1, "judge_sd": None, "judge_sd_run_count": 0,
    }
    for metric in RAGAS_METRICS[1:]:
        row = rollup[metric]["systems"]["PI"]["questions"]["C"]
        assert row["run_sd"] is None and row["judge_sd"] == 0.0


@pytest.mark.parametrize("scenario", ["below", "above", "exact", "zero", "missing"])
def test_ragas_separability(judging_dependencies, scenario):
    cases = {
        "below": ((0.625, 0.75, 0.875), (0.125, 0.25, 0.375), (0.75, 0.125), (0.25, 0.125), 0.125, 0.5, 0.25, "separable"),
        "above": ((0.25, 0.50, 0.75), (0.125, 0.25, 0.375), (0.5, 0.25), (0.25, 0.125), 0.25, 0.25, 0.125, "not separable"),
        "exact": ((0.25, 0.50, 0.75), (0.0, 0.0, 0.0), (0.5, 0.25), (0.0, 0.0), 0.25, 0.5, 0.25, "not separable"),
        "zero": ((0.50, 0.50, 0.50), (0.50, 0.50, 0.50), (0.5, 0.0), (0.5, 0.0), 0.0, 0.0, 0.0, "not separable"),
        "missing": ((0.75, 0.25, 0.875), (0.125, 0.25, 0.375), (0.75, None), (0.25, 0.125), None, 0.5, 0.25,
                    "undefined (no judge SD)"),
    }
    pi_scores, hy_scores, pi, hy, used, absolute, threshold, verdict = cases[scenario]
    scores = {(R1, system, repeat, 1): (value,) for system, values in (("PI", pi_scores), ("HY", hy_scores))
              for repeat, value in enumerate(values, 1)}
    invalid = {(R1, "PI", 2), (R1, "PI", 3)} if scenario == "missing" else set()
    block = stats._summarize_ragas(*_ragas_fixture({(R1, "PI"): ("A",), (R1, "HY"): ("A",)},
                                                 faith_scores=scores, invalid_faithfulness=invalid))["faithfulness"]
    for system, expected in (("PI", pi), ("HY", hy)):
        question = block["systems"][system]["questions"]["A"]
        _close(question["value"], expected[0])
        _close(question["judge_sd"], expected[1])
    _assert_ragas_comparison(block["comparisons"]["HY"], differences={"A": pi[0] - hy[0]}, paired=1, dropped=0,
                             means=(pi[1], hy[1]), counts=(int(pi[1] is not None), 1), used=used, absolute=absolute,
                             threshold=threshold, verdict=verdict)


def test_ragas_separability_averages_only_defined_paired_question_sds(judging_dependencies):
    included = {(R1, "PI"): ("A",), (R1, "HY"): ("A", "B"), (R2, "PI"): ("B",)}
    scores = {
        (R1, "PI", 1, 1): (0.625,), (R1, "PI", 2, 1): (0.75,), (R1, "PI", 3, 1): (0.875,),
        (R1, "HY", 1, 1): (0.125, 0.25), (R1, "HY", 2, 1): (0.25, 0.375), (R1, "HY", 3, 1): (0.375, 0.50),
        (R2, "PI", 1, 1): (0.875,), (R2, "PI", 2, 1): (0.25,), (R2, "PI", 3, 1): (0.125,),
    }
    block = stats._summarize_ragas(*_ragas_fixture(included, faith_scores=scores,
                                                 invalid_faithfulness={(R2, "PI", 2), (R2, "PI", 3)}))["faithfulness"]
    for system, qid, mean, sd in (("PI", "A", 0.75, 0.125), ("PI", "B", 0.875, None),
                                  ("HY", "A", 0.25, 0.125), ("HY", "B", 0.375, 0.125)):
        question = block["systems"][system]["questions"][qid]
        _close(question["value"], mean)
        _close(question["judge_sd"], sd)
    _assert_ragas_comparison(block["comparisons"]["HY"], differences={"A": 0.5, "B": 0.5}, paired=2, dropped=0,
                             means=(0.125, 0.125), counts=(1, 2), used=0.125, absolute=0.5,
                             threshold=0.25, verdict="separable")
