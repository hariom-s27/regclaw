"""Offline judge-validation selection, blinding, and freeze tests."""

from __future__ import annotations

import hashlib
import json
import random
import re
import sys
import unicodedata

import pytest

from eval.s11 import judge_val
from eval.s11.grading import GradingRefused
from tests._netguard import block_network
from tests._s11_leakcheck import assert_no_source_words


HIDDEN = ("Rovkalimse", "Sultravex", "Tormelquin", "Ubraxenol", "Varquimest")
SOURCE_TOKENS = re.compile(r"\b(?:PI|HY|WD|HY5|dev_r1|main_r[123])\b", re.IGNORECASE)
VERDICT_FIELDS = re.compile(r"\b(?:supported|not_supported|reason|verdict)\b", re.IGNORECASE)
RUNS = ("main_r1", "main_r2", "main_r3")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    block_network(monkeypatch)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _put_json(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json.dumps(document).encode("utf-8"))
    return path


def _read_json(path):
    return json.loads(path.read_bytes())


def _jsonl(records):
    return "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records).encode("utf-8")


def _assert_blind(content):
    assert SOURCE_TOKENS.search(content) is None
    assert VERDICT_FIELDS.search(content) is None
    assert_no_source_words(content, list(HIDDEN))


def _attempt(root, run, attempt=1, *, repeat=1, judge="primary"):
    return root / "judging" / run / judge / f"repeat_{repeat}" / f"attempt_{attempt}"


def _input_row(run, system, qid, *, pages=(14, 2)):
    from eval.s11.ragas_inputs import compute_ragas_input_sha256

    fields = {
        "user_input": "Synthetic question?",
        "response": "Synthetic answer.",
        "retrieved_contexts": [f"Synthetic page café {page}." for page in pages],
        "reference": "Synthetic reference.",
    }
    return {**fields, "run_id": run, "system": system, "question_id": qid, "kept_pages": list(pages),
            "input_sha256": compute_ragas_input_sha256(**fields)}


def _inputs(root, run, rows):
    path = root / "judging" / run / "inputs/inputs.jsonl"
    manifest = _put_json(path.with_name("inputs_manifest.json"), {
        "schema": "s11-judging-inputs-v1",
        "built_by": "primary",
        "source_run_folder": str(root / "runs" / run),
        "inputs_sha256": _sha(_jsonl(rows)),
        "line_count": len(rows),
        "excluded_by_reason": {"unanswerable": 1},
        "excluded_by_system": {},
    })
    path.write_bytes(_jsonl(rows))
    return path, manifest


def _recorder(row, *, text="Synthetic statement.", verdict=1, repeat=1, metric="faithfulness",
              model="NLIStatementOutput"):
    return {"run_id": row["run_id"], "system": row["system"], "question_id": row["question_id"],
            "repeat": repeat, "metric": metric, "response_model": model,
            "output": {"statements": [{"statement": text, "reason": HIDDEN[1], "verdict": verdict}]}}


def _save_attempt(root, run, records, *, attempt=1, repeat=1, status="completed", judge="primary"):
    target = _attempt(root, run, attempt, repeat=repeat, judge=judge)
    _put_json(target / "manifest.json", {
        "status": status,
        "repeat_invalid": status == "infra_failed" and attempt == 2,
        "judge": {"id": judge, "deployment": "gpt-4.1-mini" if judge == "primary" else "gpt-5-mini"},
        "repeat": repeat,
        "attempt": attempt,
        "inputs_sha256": _sha((root / "judging" / run / "inputs/inputs.jsonl").read_bytes()),
    })
    (target / "recorder.jsonl").write_bytes(_jsonl(records))
    return target


@pytest.fixture
def make_judging(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGAS_DO_NOT_TRACK", "true")
    pytest.importorskip("ragas")

    def make(name="s11", *, verdict=1):
        root = tmp_path / name
        rows = {}
        for index, (run, system) in enumerate(zip(RUNS, ("PI", "HY", "WD"), strict=True), 1):
            row = _input_row(run, system, f"{HIDDEN[0]}-{index:02d}")
            rows[run] = row
            _inputs(root, run, [row])
            _save_attempt(root, run, [_recorder(row, text=f"Synthetic statement {index}.", verdict=verdict)])
        return root, rows

    return make


def _cli(command, root, *, tracked=None):
    argv = [command, "--s11-root", str(root)]
    if tracked is not None:
        argv.extend(["--tracked-manifest-dir", str(tracked)])
    return judge_val.main(argv)


def _statement(system, run, qid, index, text, *, contexts=None):
    if contexts is None:
        contexts = ["Synthetic context."]
    return judge_val.Statement(system, run, qid, index, text, judge_val.context_sha256(contexts), (1,), 1)


def _label_fixture(root, raw=b"val_id,label\nV01,supported\nV02,not_supported\n", *, count=2):
    folder = root / "judge_val/export"
    _put_json(folder / "export_manifest.json", {"schema": "s11-judge-val-export-v1", "drawn_count": count})
    path = folder / "labels.csv"
    path.write_bytes(raw)
    return path


def test_primary_repeat_one_only(make_judging):
    root, rows = make_judging()
    run = "main_r1"
    row = rows[run]
    _save_attempt(root, run, [_recorder(row, text=HIDDEN[2], repeat=2)], repeat=2)
    _save_attempt(root, run, [_recorder(row, text=HIDDEN[2])], judge="sensitivity")
    second = _save_attempt(root, run, [_recorder(row, text=HIDDEN[2])], attempt=2)
    (second / "manifest.json").write_bytes(b"malformed unused attempt")
    pool, sources, invalid = judge_val.load_pool(root / "judging")
    assert [item.text for item in pool] == [f"Synthetic statement {i}." for i in (1, 2, 3)]
    assert {name: item["selected_attempt"] for name, item in sources.items()} == {run: "attempt_1" for run in RUNS}
    assert invalid == 0


def test_infra_retry_and_invalid_repeat(make_judging, capsys):
    root, rows = make_judging()
    for run in RUNS[:2]:
        _save_attempt(root, run, [_recorder(rows[run], text=HIDDEN[2])], status="infra_failed")
    _save_attempt(root, "main_r1", [_recorder(rows["main_r1"], text="Retry yielded a statement.", verdict=0)], attempt=2)
    invalid_attempt = _save_attempt(root, "main_r2", [], attempt=2, status="infra_failed")
    ignored_raw = b"incomplete recorder text"
    (invalid_attempt / "recorder.jsonl").write_bytes(ignored_raw)
    assert _cli("export", root) == 0
    captured = capsys.readouterr()
    _assert_blind(captured.out + captured.err)
    summary = json.loads(captured.out)
    assert summary["invalid_repeats"] == 1
    assert summary["drawn"] == [1, 0, 1]
    folder = root / "judge_val/export"
    manifest = _read_json(folder / "export_manifest.json")
    assert {name: entry["selected_attempt"] for name, entry in manifest["source_runs"].items()} == {
        "main_r1": "attempt_2", "main_r2": "attempt_2", "main_r3": "attempt_1",
    }
    assert manifest["source_runs"]["main_r2"]["recorder_sha256"] == _sha(ignored_raw)
    view = (folder / "view.md").read_text(encoding="utf-8")
    _assert_blind(view)
    assert "Retry yielded a statement." in view
    assert "Synthetic statement 2." not in view
    assert "Synthetic statement 3." in view


def test_incomplete_or_mismatched_attempt_refuses(make_judging, capsys):
    root, rows = make_judging()

    def assert_refused(message):
        assert _cli("export", root) == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == f"REFUSED {message}\n"
        _assert_blind(captured.err)
        assert not (root / "judge_val").exists()

    for run in RUNS:
        repeat_dir = _attempt(root, run).parent
        displaced = repeat_dir.with_name("repeat_missing")
        repeat_dir.rename(displaced)
        assert_refused("Primary repeat 1 folder is required for each main run")
        displaced.rename(repeat_dir)

    run = "main_r1"
    _save_attempt(root, run, [_recorder(rows[run])], status="infra_failed")
    assert_refused("Primary repeat 1 retry is pending")
    target = _save_attempt(root, run, [_recorder(rows[run])], attempt=2)
    stopped = _put_json(target / "STOPPED", {"detail": HIDDEN[1]})
    assert_refused("Primary repeat was stopped")
    stopped.rename(stopped.with_name("STOPPED.fixture"))
    path = target / "manifest.json"
    original = _read_json(path)
    for change in ({"inputs_sha256": "0" * 64}, {"repeat": 2}, {"attempt": 1},
                   {"judge": {"id": "sensitivity", "deployment": "gpt-5-mini"}}):
        _put_json(path, {**original, **change})
        assert_refused("Primary repeat manifest does not match verified inputs or attempt metadata")


def test_verified_inputs_bind_included_set(make_judging, capsys):
    root, rows = make_judging()
    run = "main_r1"
    included = rows[run]
    excluded = {**included, "question_id": f"{HIDDEN[0]}-excluded"}
    _save_attempt(root, run, [_recorder(included), _recorder(excluded, text=HIDDEN[2])])
    pool, _, _ = judge_val.load_pool(root / "judging")
    assert len(pool) == 3
    assert {item.qid for item in pool} == {row["question_id"] for row in rows.values()}

    path = root / "judging/main_r1/inputs/inputs.jsonl"
    path.write_bytes(b" " + path.read_bytes())
    assert _cli("export", root) == 2
    captured = capsys.readouterr()
    assert captured.err == "REFUSED Cannot verify primary judging inputs\n"
    _assert_blind(captured.err)

    _inputs(root, run, [{**included, "input_sha256": "0" * 64}])
    assert _cli("export", root) == 2
    captured = capsys.readouterr()
    assert captured.err == "REFUSED Cannot verify primary judging inputs\n"
    _assert_blind(captured.err)
    assert not (root / "judge_val").exists()


def test_recorder_selects_verdict_bearing_statements(make_judging):
    root, rows = make_judging()
    run = "main_r1"
    included = rows[run]
    no_nli = _input_row(run, "PI", f"{HIDDEN[0]}-empty", pages=())
    _inputs(root, run, [included, no_nli])
    generated = _recorder(included, model="StatementGeneratorOutput")
    generated["output"] = {"statements": [HIDDEN[2]]}
    nli = _recorder(included, text="First statement.")
    nli["output"]["statements"].append({"statement": "Second statement.", "reason": HIDDEN[1], "verdict": 0})
    _save_attempt(root, run, [generated, nli, _recorder(included, metric="answer_correctness")])
    pool, _, _ = judge_val.load_pool(root / "judging")
    actual = [(item.qid, item.statement_index, item.text, item.verdict) for item in pool if item.run == run]
    assert actual == [(included["question_id"], 0, "First statement.", 1),
                      (included["question_id"], 1, "Second statement.", 0)]


def test_malformed_recorder_refuses_without_echo(make_judging, capsys):
    root, rows = make_judging()
    run = "main_r1"
    invalid_output = _recorder(rows[run])
    invalid_output["output"] = {"detail": HIDDEN[1]}
    invalid_item = _recorder(rows[run], verdict=HIDDEN[3])
    for raw, message in (
        (f'{{"{HIDDEN[1]}"'.encode(), "Invalid judge recorder JSONL"),
        (_jsonl([invalid_output]), "Invalid faithfulness verdict output"),
        (_jsonl([invalid_item]), "Invalid faithfulness statement or verdict"),
    ):
        (_attempt(root, run) / "recorder.jsonl").write_bytes(raw)
        assert _cli("export", root) == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == f"REFUSED {message}\n"
        assert SOURCE_TOKENS.search(captured.err) is None
        assert_no_source_words(captured.err, list(HIDDEN))
        assert not (root / "judge_val").exists()


def test_context_hash_and_deduplication(make_judging):
    root, rows = make_judging()
    run = "main_r1"
    first = rows[run]
    second = _input_row(run, "PI", f"{HIDDEN[0]}-second")
    from eval.s11.ragas_inputs import compute_ragas_input_sha256

    second["response"] = "A different response with the same context."
    second["input_sha256"] = compute_ragas_input_sha256(
        user_input=second["user_input"], response=second["response"],
        retrieved_contexts=second["retrieved_contexts"], reference=second["reference"],
    )
    reverse = _input_row(run, "PI", f"{HIDDEN[0]}-reverse", pages=(2, 14))
    other = _input_row(run, "HY", f"{HIDDEN[0]}-other")
    assert first["input_sha256"] != second["input_sha256"]
    _inputs(root, run, [first, second, reverse, other])
    _save_attempt(root, run, [
        _recorder(second, text="alpha  BETA"), _recorder(reverse, text="alpha beta"),
        _recorder(other, text="alpha beta"), _recorder(first, text="Ａlpha\t beta"),
    ])
    pool, _, _ = judge_val.load_pool(root / "judging")
    chosen, counts = judge_val.draw_judge_val(pool)
    context_sha = _sha(json.dumps(first["retrieved_contexts"], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    picked = {item.qid: item for item in chosen}
    assert second["question_id"] not in picked
    assert picked[first["question_id"]].text == "Ａlpha\t beta"
    assert picked[first["question_id"]].context_sha == picked[other["question_id"]].context_sha == context_sha
    assert picked[reverse["question_id"]].context_sha != context_sha
    assert counts["duplicates_removed"] == [1, 0, 0]


def test_draw_matches_literal_full_formula():
    pool = [_statement(system, f"main_r{n % 3 + 1}", f"item-{n // 2:02d}", n % 2, f"Statement {n}.")
            for system, size in (("WD", 14), ("HY", 14), ("PI", 15)) for n in range(size, 0, -1)]
    for seed in ("S11-v1|judge-val", "alternate judge validation seed"):
        rng = random.Random(seed)
        expected = []
        for system, quota in (("PI", 14), ("HY", 13), ("WD", 13)):
            stratum = sorted((item for item in pool if item.system == system), key=lambda item: (
                item.run, item.qid, item.statement_index, " ".join(unicodedata.normalize("NFKC", item.text).casefold().split()),
            ))
            expected.extend(rng.sample(stratum, quota))
        rng.shuffle(expected)
        drawn, counts = judge_val.draw_judge_val(pool, seed=seed)
        assert drawn == expected == judge_val.draw_judge_val(list(reversed(pool)), seed=seed)[0]
        assert len(expected) == 40
        assert counts["drawn"] == [14, 13, 13]
        assert counts["shortfall"] == [0, 0, 0]
    assert judge_val.draw_judge_val(pool)[0] != judge_val.draw_judge_val(pool, seed="alternate judge validation seed")[0]


def test_draw_matches_literal_shortfall_formula():
    pool = [_statement(system, "main_r1", f"item-{n:02d}", 0, f"Statement {n}.")
            for system, size in (("WD", 14), ("HY", 2)) for n in range(size, 0, -1)]
    rng = random.Random("S11-v1|judge-val")
    expected = []
    for system, quota in (("PI", 14), ("HY", 13), ("WD", 13)):
        stratum = sorted((item for item in pool if item.system == system), key=lambda item: (
            item.run, item.qid, item.statement_index, " ".join(unicodedata.normalize("NFKC", item.text).casefold().split()),
        ))
        expected.extend(stratum if len(stratum) < quota else rng.sample(stratum, quota))
    rng.shuffle(expected)
    drawn, counts = judge_val.draw_judge_val(pool)
    assert drawn == expected
    assert counts["drawn"] == [0, 2, 13]
    assert counts["shortfall"] == [14, 11, 0]


def test_export_artifacts_and_blinding(make_judging, capsys):
    root, rows = make_judging()
    other_root, _ = make_judging("verdict-flipped", verdict=0)
    exported_files = []
    for destination in (root, other_root):
        assert _cli("export", destination) == 0
        captured = capsys.readouterr()
        _assert_blind(captured.out + captured.err)
        assert captured.err == ""
        summary = json.loads(captured.out)
        assert set(summary) == {"pool_before_dedup", "pool_after_dedup", "duplicates_removed", "drawn",
                                "shortfall", "invalid_repeats", "sha256"}
        assert summary["drawn"] == [1, 1, 1]
        assert summary["shortfall"] == [13, 12, 12]
        folder = destination / "judge_val/export"
        assert {path.name for path in folder.iterdir()} == {"view.md", "labels.csv", "export_manifest.json"}
        view = (folder / "view.md").read_bytes()
        template = (folder / "labels.csv").read_bytes()
        _assert_blind(view.decode("utf-8"))
        _assert_blind(template.decode("utf-8"))
        exported_files.append((view, template))
    assert exported_files[0] == exported_files[1]
    folder = root / "judge_val/export"
    manifest = _read_json(folder / "export_manifest.json")
    key_path = root / "judge_val/key/key.json"
    key = _read_json(key_path)
    other_key = _read_json(other_root / "judge_val/key/key.json")
    assert list(key) == ["V01", "V02", "V03"]
    assert exported_files[0][1] == b"val_id,label\nV01,\nV02,\nV03,\n"
    view, _ = exported_files[0]
    lines = []
    for val_id, item in key.items():
        run = item["run"]
        source = rows[run]
        assert item == {"run": run, "system": source["system"], "qid": source["question_id"], "statement_index": 0,
                        "context_sha256": judge_val.context_sha256(source["retrieved_contexts"]), "verdict": 1}
        assert other_key[val_id] == {**item, "verdict": 0}
        pages = "all 116 pages" if run == "main_r3" else "PDF pages 14, 2"
        lines.append(f"## {val_id}\n\nSynthetic statement {run[-1]}.\n\nContext: {pages}\n\n")
    rng = random.Random("S11-v1|judge-val")
    identity_order = [(rows[run]["system"], run, rows[run]["question_id"], 0) for run in RUNS]
    rng.shuffle(identity_order)
    assert [(row["system"], row["run"], row["qid"], row["statement_index"]) for row in key.values()] == identity_order
    assert view.decode() == "".join(lines)
    assert manifest["stratum_order"] == ["PI", "HY", "WD"]
    assert manifest["python_version"] == sys.version
    assert manifest["draw_seed"] == "S11-v1|judge-val"
    assert manifest["drawn_id_list_sha256"] == _sha(json.dumps(identity_order, separators=(",", ":")).encode())
    assert manifest["files_sha256"] == {"view.md": _sha(view), "labels.csv": _sha(exported_files[0][1]),
                                         "key/key.json": _sha(key_path.read_bytes())}
    assert manifest["source_runs"] == {run: {
        "selected_attempt": "attempt_1",
        "inputs_manifest_sha256": _sha((root / "judging" / run / "inputs/inputs_manifest.json").read_bytes()),
        "attempt_manifest_sha256": _sha((_attempt(root, run) / "manifest.json").read_bytes()),
        "recorder_sha256": _sha((_attempt(root, run) / "recorder.jsonl").read_bytes()),
    } for run in RUNS}


def test_labels_accept_approved_csv_variants(tmp_path):
    ids = ["V01", "V02"]
    expected = {"V01": "supported", "V02": "not_supported"}
    raw = b"val_id,label\nV01,supported\nV02,not_supported\n"
    padded = "val_id,label\r\n V02 , not_supported \r\n V01 , supported \r\n".encode("utf-8-sig")
    assert judge_val.parse_labels(raw, ids) == judge_val.parse_labels(padded, ids) == expected
    root = tmp_path / "s11"
    _label_fixture(root, b"val_id,label\n", count=0)
    assert judge_val.freeze_labels(root, tmp_path / "tracked")["rows"] == 0
    assert judge_val.validate_labels(root) == {"rows": 0, "valid": True}
    with pytest.raises(GradingRefused, match="CSV row 2, field val_id"):
        judge_val.parse_labels(b"val_id,label\nV01,supported\n", [])


def test_labels_reject_bad_rows_without_echo(tmp_path, capsys):
    root = tmp_path / "s11"
    path = _label_fixture(root)
    raw = path.read_bytes()
    for invalid, row, field in (
        (raw.replace(b"val_id", b"val id"), 1, "header"),
        (raw.replace(b"V01", b"\xff"), 2, "encoding"),
        (raw.replace(b"\n", b"\r", 1), 1, "line_ending"),
        (raw.replace(b"V01,supported", b"V01,"), 2, "label"),
        (raw.replace(b"V01,supported", b"V01,Supported"), 2, "label"),
        (raw.replace(b"V01,supported", f"V01,{HIDDEN[4]}".encode()), 2, "label"),
        (raw.replace(b"V02", b"V01"), 3, "val_id"),
        (raw.replace(b"V02", b"V03"), 3, "val_id"),
        (b"val_id,label\nV01,supported\n", 3, "val_id"),
        (raw + b"V03,supported\n", 4, "val_id"),
        (raw.replace(b"V01,supported", b"V01,supported,extra"), 2, "columns"),
    ):
        path.write_bytes(invalid)
        assert _cli("labels-validate", root) == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == f"REFUSED CSV row {row}, field {field}\n"
        _assert_blind(captured.err)


def test_labels_freeze_validates_and_hashes_raw_bytes(tmp_path, monkeypatch, capsys):
    root = tmp_path / "s11"
    tracked = tmp_path / "tracked"
    path = _label_fixture(root)
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b"not_supported", b""))
    assert _cli("labels-freeze", root, tracked=tracked) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "REFUSED CSV row 3, field label\n"
    assert not (root / "judge_val/freeze").exists()
    assert not tracked.exists()
    frozen_bytes = b"\xef\xbb\xbf" + raw.replace(b"\n", b"\r\n")
    path.write_bytes(frozen_bytes)
    monkeypatch.setattr(judge_val, "now_utc_iso", lambda: "2026-10-01T09:00:00.000Z")
    assert _cli("labels-freeze", root, tracked=tracked) == 0
    captured = capsys.readouterr()
    _assert_blind(captured.out + captured.err)
    frozen = root / "judge_val/freeze/labels_freeze.json"
    export_sha = _sha((path.parent / "export_manifest.json").read_bytes())
    assert _read_json(frozen) == {"schema": "s11-judge-val-labels-freeze-v1", "frozen_at_utc": "2026-10-01T09:00:00.000Z",
                                  "file_sha256": _sha(frozen_bytes), "export_manifest_sha256": export_sha}
    sha_copy = {"file_sha256": _sha(frozen_bytes), "manifest_sha256": _sha(frozen.read_bytes())}
    assert _read_json(tracked / "labels_freeze.json") == sha_copy
    assert json.loads(captured.out) == {**sha_copy, "rows": 2, "valid": True}
    assert judge_val.validate_labels(root) == {"rows": 2, "valid": True}
    path.write_bytes(frozen_bytes.replace(b"\r\n", b"\n"))
    with pytest.raises(GradingRefused, match="SHA mismatch"):
        judge_val.validate_labels(root)


def test_labels_validate_prints_counts_only(tmp_path, capsys):
    root = tmp_path / "s11"
    path = _label_fixture(root)
    assert _cli("labels-validate", root) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "REFUSED Labels freeze manifest is required\n"
    _assert_blind(captured.err)
    judge_val.freeze_labels(root, tmp_path / "tracked")
    assert _cli("labels-validate", root) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    _assert_blind(captured.out)
    assert json.loads(captured.out) == {"valid": True, "rows": 2}
    path.write_bytes(path.read_bytes().replace(b"V01,supported", b"V01,not_supported"))
    assert _cli("labels-validate", root) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "REFUSED Labels freeze manifest SHA mismatch\n"
    _assert_blind(captured.err)


def test_judge_val_writes_are_exclusive(tmp_path):
    for name, companion in (("export", "key"), ("key", "export")):
        root = tmp_path / name
        marker = _put_json(root / "judge_val" / name / "marker.json", {"preserve": True})
        original = marker.read_bytes()
        with pytest.raises(GradingRefused, match="already exists"):
            judge_val.export_judge_val(root)
        assert marker.read_bytes() == original
        assert not (root / "judge_val" / companion).exists()

    for place in ("local", "tracked"):
        root = tmp_path / place / "s11"
        tracked = root.parent / "tracked"
        _label_fixture(root)
        local_path = root / "judge_val/freeze/labels_freeze.json"
        tracked_path = tracked / "labels_freeze.json"
        existing, companion = (local_path, tracked_path) if place == "local" else (tracked_path, local_path)
        _put_json(existing, {"preserve": True})
        original = existing.read_bytes()
        with pytest.raises(GradingRefused, match="already exists"):
            judge_val.freeze_labels(root, tracked)
        assert existing.read_bytes() == original
        assert not companion.exists()
