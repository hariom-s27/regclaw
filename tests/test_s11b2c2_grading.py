"""Synthetic, offline tests of the S11 grading commands."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import random
import re
import sys

import pytest

from eval.s11 import grading
from tests._netguard import block_network
from tests._s11_leakcheck import assert_no_source_words


HIDDEN = ("Frelquodax", "Mivorantel", "Ostrevulk", "Pandrixol", "Quembratil")
HIDDEN_TOKEN = re.compile(r"\b(?:PI|HY|WD|HY5|dev_r1|main_r[123])\b", re.IGNORECASE)
FREEZE_TIME = datetime(2026, 10, 1, 9, tzinfo=timezone.utc)
SESSION_DATES = ("2026-09-28", "2026-09-29", "2026-09-30")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    block_network(monkeypatch)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _put_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _read_json(path):
    return json.loads(path.read_bytes())


def _assert_blind(content):
    assert HIDDEN_TOKEN.search(content) is None
    assert_no_source_words(content, list(HIDDEN))


@pytest.fixture
def saved_sources(tmp_path, monkeypatch):
    pytest.importorskip("ragas")
    from eval.s11 import golden, judging

    root = tmp_path / "s11"
    golden_path = _put_json(tmp_path / "synthetic-golden.json", {"fixture": True})
    golden_manifest = _put_json(tmp_path / "synthetic-golden-manifest.json", {"fixture": True})
    golden_manifest_sha = _sha(golden_manifest.read_bytes())

    def make_items(count, *, dev=False):
        items = []
        for number in range(1, count + 1):
            answerable = number <= 12
            items.append({
                "id": f"{HIDDEN[0]}-{'d' if dev else 't'}-{number:02d}",
                "question": f"Synthetic question {number}?",
                "answerable": answerable,
                "reference_claims": ["Synthetic first claim.", "Synthetic second claim."] if answerable else [],
                "gold_page_sets": [[2, 4], [5]] if answerable else [],
            })
        return items

    splits = {"test": make_items(16), "dev": make_items(3, dev=True)}
    monkeypatch.setattr(golden, "load_frozen_golden", lambda *_: splits)
    schedules = {
        "main_r1": ("PI", "HY", "HY5", "WD"),
        "main_r2": ("PI", "HY", "WD"),
        "main_r3": ("PI", "HY", "WD"),
        "dev_r1": ("PI", "HY", "WD"),
    }
    for run_name, systems in schedules.items():
        items = splits["dev" if run_name == "dev_r1" else "test"]
        run = root / "runs" / run_name
        final_part = "part_2" if run_name == "main_r1" else "part_1"
        if final_part == "part_2":
            _put_json(run / "part_1/STOPPED", {"reason": HIDDEN[1]})
        for system in systems:
            part = "part_1" if run_name == "main_r1" and system == "PI" else final_part
            for number, item in enumerate(items, 1):
                record = {"system": system, "question_id": item["id"], "status": "ok"}
                if system != "HY5":
                    record.update(answer=f"Repaired response {number}.", refusal=False,
                                  answer_pre_repair=HIDDEN[2], usage={"detail": HIDDEN[3]})
                if run_name == "main_r1" and system == "PI":
                    if number == 1:
                        record.update(status=f"failed:{HIDDEN[1]}", answer=HIDDEN[1])
                    if number == 2:
                        record.update(answer="Synthetic refusal wording.", refusal=True)
                    if number == 3:
                        record.update(answer="Repaired response.\r\n```\r\nIndented  text.\r\n")
                _put_json(run / part / system.lower() / f"{item['id']}.json", record)
        _put_json(run / final_part / "run_manifest.json", {
            "schema": judging.RUN_MANIFEST_SCHEMA,
            "run_name": run_name,
            "part_name": final_part,
            "part_number": int(final_part[-1]),
            "status": "completed",
            "golden_manifest_sha256": golden_manifest_sha,
            "order": {"systems": list(systems), "question_ids": [item["id"] for item in items]},
        })
    return root, golden_path, golden_manifest


def _export_cli(command, source):
    root, golden_path, golden_manifest = source
    return grading.main([
        command, "--s11-root", str(root), "--golden", str(golden_path),
        "--golden-manifest", str(golden_manifest),
    ])


def _view_ids(view):
    return re.findall(r"^## ([GPR]\d+)$", view, re.MULTILINE)


def _csv_bytes(rows, *, regrade=False):
    lines = ["blind_id,grade,invented_specific" + ("" if regrade else ",session")]
    for blind_id, flags in rows.items():
        if flags["type"] == "answerable":
            grade = "0" if flags["no_answer"] or flags["code_refusal"] else "0.5"
            invented = ""
        else:
            grade = ""
            invented = "no" if flags["no_answer"] else "yes"
        suffix = "" if regrade else f",{flags['session']}"
        lines.append(f"{blind_id},{grade},{invented}{suffix}")
    return ("\n".join(lines) + "\n").encode()


def _prepare_csv(root, *, regrade=False):
    # Minimal export metadata for tests that exercise the CSV commands without judging dependencies.
    folder = root / "grading" / ("regrade" if regrade else "export")
    ids = [f"R{i:02d}" for i in range(1, 17)] if regrade else [f"G{i:03d}" for i in range(1, 145)]
    rows = {}
    for index, blind_id in enumerate(ids):
        rows[blind_id] = {"type": "unanswerable" if index % 4 == 3 else "answerable",
                          "no_answer": False, "code_refusal": False}
        if not regrade:
            rows[blind_id]["session"] = index // 48 + 1
    rows_path = _put_json(folder / "rows.json", rows)
    schema = "s11-regrade-export-v1" if regrade else "s11-grading-export-v1"
    _put_json(folder / "export_manifest.json", {
        "schema": schema, "practice": False, "files_sha256": {"rows.json": _sha(rows_path.read_bytes())},
    })
    path = folder / "grades.csv"
    path.write_bytes(_csv_bytes(rows, regrade=regrade))
    return path


def _fill_export(root):
    folder = root / "grading/export"
    (folder / "grades.csv").write_bytes(_csv_bytes(_read_json(folder / "rows.json")))


def test_main_export_contract(saved_sources, capsys):
    root, golden_path, _ = saved_sources
    assert _export_cli("export", saved_sources) == 0
    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert captured.err == ""
    assert output["rows"] == 144
    folder = root / "grading/export"
    key_folder = root / "grading/key"
    manifest = _read_json(folder / "export_manifest.json")
    key = _read_json(key_folder / "key.json")
    expected_ids = [f"G{number:03d}" for number in range(1, 145)]
    schedule = [(system, run, f"{HIDDEN[0]}-t-{number:02d}")
                for system in ("PI", "HY", "WD") for run in ("main_r1", "main_r2", "main_r3")
                for number in range(1, 17)]
    schedule.sort()
    random.Random("S11-v1|grade").shuffle(schedule)
    assert key == {blind_id: {"system": system, "run": run, "qid": qid}
                   for blind_id, (system, run, qid) in zip(expected_ids, schedule, strict=True)}
    rows = _read_json(folder / "rows.json")
    views = []
    for session, start in enumerate((0, 48, 96), 1):
        view = (folder / f"view_s{session}.md").read_bytes().decode("utf-8")
        views.append(view)
        assert _view_ids(view) == expected_ids[start:start + 48]
    for index, blind_id in enumerate(expected_ids):
        system, run, qid = schedule[index]
        number = int(qid.rsplit("-", 1)[1])
        assert rows[blind_id] == {
            "type": "answerable" if number <= 12 else "unanswerable",
            "no_answer": (system, run, number) == ("PI", "main_r1", 1),
            "code_refusal": (system, run, number) == ("PI", "main_r1", 2),
            "session": index // 48 + 1,
        }
    combined = "".join(views)
    assert combined.count("[no answer produced]") == 1
    assert combined.count("Code-detected refusal: yes") == 1
    assert "````text\nRepaired response.\r\n```\r\nIndented  text.\r\n````" in combined
    assert "Type: answerable\n\nSynthetic question 3?\n\nReference claims:\n\n" in combined
    assert "1. Synthetic first claim.\n2. Synthetic second claim.\n\nGold page sets: [[2, 4], [5]]" in combined
    assert "Type: unanswerable\n\nSynthetic question 13?\n\n```text" in combined
    assert (folder / "grades.csv").read_text(encoding="utf-8").splitlines() == [
        "blind_id,grade,invented_specific,session", *(f"{blind_id},,,{i // 48 + 1}" for i, blind_id in enumerate(expected_ids)),
    ]
    assert set(manifest["files_sha256"]) == {
        "view_s1.md", "view_s2.md", "view_s3.md", "grades.csv", "rows.json", "key/key.json",
    }
    for name, sha in manifest["files_sha256"].items():
        path = key_folder / "key.json" if name == "key/key.json" else folder / name
        assert _sha(path.read_bytes()) == sha
    for part in manifest["source_parts"]:
        part_path = root / part["folder"]
        if "run_manifest_sha256" in part:
            assert _sha((part_path / "run_manifest.json").read_bytes()) == part["run_manifest_sha256"]
    assert manifest["golden_sha256"] == _sha(golden_path.read_bytes())
    assert manifest["python_version"] == sys.version
    assert manifest["draw_seed"] == "S11-v1|grade"


def test_grading_export_blinding(saved_sources, capsys):
    root = saved_sources[0]
    assert _export_cli("export", saved_sources) == 0
    captured = capsys.readouterr()
    for content in (captured.out, captured.err):
        _assert_blind(content)
    folder = root / "grading/export"
    assert {path.name for path in folder.iterdir()} == {
        "view_s1.md", "view_s2.md", "view_s3.md", "grades.csv", "rows.json", "export_manifest.json",
    }
    for name in ("view_s1.md", "view_s2.md", "view_s3.md", "grades.csv", "rows.json"):
        _assert_blind((folder / name).read_text(encoding="utf-8"))


def test_main_export_requires_complete_schedule(saved_sources, capsys):
    root = saved_sources[0]
    final = root / "runs/main_r1/part_2"
    record = next((final / "hy5").glob("*.json"))
    hidden = record.with_suffix(".bak")
    record.rename(hidden)
    assert _export_cli("export", saved_sources) == 2
    _assert_blind(capsys.readouterr().err)
    assert not (root / "grading").exists()
    hidden.rename(record)

    stopped = _put_json(final / "STOPPED", {"reason": HIDDEN[1]})
    assert _export_cli("export", saved_sources) == 2
    _assert_blind(capsys.readouterr().err)
    assert not (root / "grading").exists()
    stopped.rename(final / "STOPPED.checked")

    assert _export_cli("export", saved_sources) == 0
    captured = capsys.readouterr()
    _assert_blind(captured.out)
    assert json.loads(captured.out)["parts_without_manifest"] == 1
    manifest = _read_json(root / "grading/export/export_manifest.json")
    assert manifest["part_without_manifest_count"] == 1
    assert [entry for entry in manifest["source_parts"] if entry.get("part_without_manifest")] == [{
        "folder": "runs/main_r1/part_1",
        "part_without_manifest": True,
        "stopped_sha256": _sha((root / "runs/main_r1/part_1/STOPPED").read_bytes()),
    }]


def test_grading_draw_order():
    records = [grading.GradingItem(system, run, f"q{number:02d}", "Question?", True, ["Claim."], [[1]],
                                   "Answer.", False, False)
               for system in ("WD", "PI", "HY") for run in ("main_r3", "main_r1", "main_r2")
               for number in range(16, 0, -1)]
    expected = sorted(records, key=lambda record: (record.system, record.run, record.qid))
    random.Random("S11-v1|grade").shuffle(expected)
    assert grading.draw_grading(records) == expected
    assert grading.draw_grading(list(reversed(records))) == expected
    other = sorted(records, key=lambda record: (record.system, record.run, record.qid))
    random.Random("grading test seed").shuffle(other)
    assert grading.draw_grading(records, seed="grading test seed") == other
    assert other != expected


def test_practice_export_and_rejection(saved_sources, capsys):
    root = saved_sources[0]
    assert _export_cli("practice-export", saved_sources) == 0
    captured = capsys.readouterr()
    _assert_blind(captured.out)
    assert json.loads(captured.out)["rows"] == 9
    folder = root / "grading/practice"
    view = (folder / "view_practice.md").read_text(encoding="utf-8")
    _assert_blind(view)
    assert _view_ids(view) == [f"P{number:02d}" for number in range(1, 10)]
    ordered = sorted((system, f"{HIDDEN[0]}-d-{n:02d}") for system in ("PI", "HY", "WD") for n in (1, 2, 3))
    random.Random("S11-v1|practice").shuffle(ordered)
    assert _read_json(root / "grading/key_practice/key.json") == {
        f"P{number:02d}": {"system": system, "run": "dev_r1", "qid": qid}
        for number, (system, qid) in enumerate(ordered, 1)
    }
    assert (folder / "PRACTICE_NEVER_SCORED.txt").is_file()
    assert not (folder / "key.json").exists()
    assert not (folder / "grades.csv").exists()
    main_folder = root / "grading/export"
    main_folder.mkdir()
    (main_folder / "PRACTICE_NEVER_SCORED.txt").write_bytes(b"")
    assert grading.main(["grades-validate", "--s11-root", str(root)]) == 2
    assert capsys.readouterr().err == "REFUSED Practice answers cannot be scored\n"
    with pytest.raises(grading.GradingRefused, match="CSV row 2, field blind_id"):
        grading.parse_grades(b"blind_id,grade,invented_specific,session\nP01,0,,1\n", {})


def test_csv_accepts_approved_encodings(tmp_path):
    path = _prepare_csv(tmp_path)
    raw = path.read_bytes()
    rows = _read_json(path.parent / "rows.json")
    header, *records = raw.decode().splitlines()
    padded = [header, *[",".join(f" {value} " for value in row.split(",")) for row in records]]
    bom_crlf = ("\r\n".join(padded) + "\r\n").encode("utf-8-sig")
    parsed = grading.parse_grades(raw, rows)
    assert len(parsed) == 144
    assert parsed == grading.parse_grades(bom_crlf, rows)
    assert parsed["G001"] == {"blind_id": "G001", "grade": "0.5", "invented_specific": "", "session": "1"}
    assert parsed["G004"] == {"blind_id": "G004", "grade": "", "invented_specific": "yes", "session": "1"}


def test_csv_reports_row_and_field_only(tmp_path, capsys):
    root = tmp_path
    path = _prepare_csv(root)
    raw = path.read_bytes()
    cases = [
        (raw.replace(b"blind_id", b"Blind id", 1), 1, "header"),
        (raw.rsplit(b"\n", 2)[0] + b"\n", 145, "blind_id"),
        (raw + b"G001,0,,1\n", 146, "blind_id"),
        (raw.replace(b"G001", HIDDEN[4].encode(), 1), 2, "blind_id"),
        (raw.replace(b"G002", b"G001", 1), 3, "blind_id"),
        (raw.replace(b"G001,0.5", b'G001,"0,5"', 1), 2, "grade"),
        (raw.replace(b"G001,0.5", b"G001,.5", 1), 2, "grade"),
        (raw.replace(b"G004,,yes", b"G004,,Yes", 1), 5, "invented_specific"),
        (raw.replace(b"G001,0.5,,1", b"G001,0.5,,1,extra", 1), 2, "columns"),
        (raw.replace(b"G004,,yes", b"G004,,", 1), 5, "invented_specific"),
        (raw.replace(b"G001,0.5,,1", b"G001,0.5,,2", 1), 2, "session"),
        (raw.replace(b"G001", b"\xff", 1), 2, "encoding"),
        (raw.replace(b"\n", b"\r", 1), 1, "line_ending"),
    ]
    for invalid, row, field in cases:
        path.write_bytes(invalid)
        assert grading.main(["grades-validate", "--s11-root", str(root)]) == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err == f"REFUSED CSV row {row}, field {field}\n"


def test_csv_enforces_failure_and_refusal_rules():
    rows = {
        "G001": {"type": "answerable", "no_answer": True, "code_refusal": False, "session": 1},
        "G002": {"type": "answerable", "no_answer": False, "code_refusal": True, "session": 1},
        "G003": {"type": "unanswerable", "no_answer": True, "code_refusal": False, "session": 1},
    }
    raw = _csv_bytes(rows)
    parsed = grading.parse_grades(raw, rows)
    assert [parsed[key]["grade"] for key in ("G001", "G002")] == ["0", "0"]
    assert parsed["G003"]["invented_specific"] == "no"
    for old, new, message in (
        (b"G001,0", b"G001,0.5", "CSV row 2, field grade"),
        (b"G002,0", b"G002,1", "CSV row 3, field grade"),
        (b"G003,,no", b"G003,,yes", "CSV row 4, field invented_specific"),
    ):
        with pytest.raises(grading.GradingRefused, match=message):
            grading.parse_grades(raw.replace(old, new), rows)


def test_grades_freeze_checks_dates_and_raw_bytes(tmp_path, capsys):
    root = tmp_path / "s11"
    tracked = tmp_path / "tracked"
    path = _prepare_csv(root)
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b"G001,0.5", b"G001,", 1))
    assert grading.main([
        "grades-freeze", "--s11-root", str(root), "--tracked-manifest-dir", str(tracked),
        "--session-dates", *SESSION_DATES,
    ]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "REFUSED CSV row 2, field grade\n"
    assert not (root / "grading/freeze").exists()
    assert not tracked.exists()
    path.write_bytes(raw)
    for invalid in (("2026-9-28", *SESSION_DATES[1:]), ("2026-02-30", *SESSION_DATES[1:])):
        with pytest.raises(grading.GradingRefused, match="session date"):
            grading.freeze_grades(root, tracked, session_dates=invalid, now=FREEZE_TIME)
    assert not (root / "grading/freeze").exists()
    assert not tracked.exists()
    result = grading.freeze_grades(root, tracked, session_dates=SESSION_DATES, now=FREEZE_TIME)
    manifest_path = root / "grading/freeze/grades_freeze.json"
    manifest = _read_json(manifest_path)
    assert manifest["session_dates"] == list(SESSION_DATES)
    assert manifest["frozen_at_utc"] == "2026-10-01T09:00:00.000Z"
    assert manifest["file_sha256"] == result["file_sha256"] == _sha(raw)
    assert _read_json(tracked / "grades_freeze.json") == {
        "file_sha256": _sha(raw), "manifest_sha256": _sha(manifest_path.read_bytes()),
    }
    assert grading.validate_grades(root)["valid"] is True
    path.write_bytes(raw.replace(b"\n", b"\r\n"))
    with pytest.raises(grading.GradingRefused, match="manifest SHA mismatch"):
        grading.validate_grades(root)


def test_grades_validate_counts_only(tmp_path, capsys):
    root = tmp_path / "s11"
    tracked = tmp_path / "tracked"
    _prepare_csv(root)
    argv = ["grades-validate", "--s11-root", str(root)]
    assert grading.main(argv) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "REFUSED Grading freeze manifest is required\n"
    grading.freeze_grades(root, tracked, session_dates=SESSION_DATES, now=FREEZE_TIME)
    assert grading.main(argv) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    _assert_blind(captured.out)
    assert json.loads(captured.out) == {
        "valid": True, "rows": 144, "by_type": {"answerable": 108, "unanswerable": 36},
        "by_session": {"1": 48, "2": 48, "3": 48},
    }


def test_regrade_export_time_and_unseal_gate(saved_sources, tmp_path):
    root = saved_sources[0]
    grading.export_grading(*saved_sources)
    _fill_export(root)
    ready = FREEZE_TIME + timedelta(hours=24)
    with pytest.raises(grading.GradingRefused, match="freeze manifest is required"):
        grading.export_regrade(*saved_sources, now=ready)
    grading.freeze_grades(root, tmp_path / "tracked", session_dates=SESSION_DATES, now=FREEZE_TIME)
    csv_path = root / "grading/export/grades.csv"
    raw = csv_path.read_bytes()
    csv_path.write_bytes(raw.replace(b"\n", b"\r\n"))
    with pytest.raises(grading.GradingRefused, match="manifest SHA mismatch"):
        grading.export_regrade(*saved_sources, now=ready)
    csv_path.write_bytes(raw)
    with pytest.raises(grading.GradingRefused, match="requires 24 hours"):
        grading.export_regrade(*saved_sources, now=ready - timedelta(seconds=1))
    unseal = root / "unseal/unseal_record.json"
    unseal.parent.mkdir()
    unseal.write_bytes(b"invalid JSON so the gate must use only existence")
    with pytest.raises(grading.GradingRefused, match="closed after unseal"):
        grading.export_regrade(*saved_sources, now=ready)
    assert not (root / "grading/regrade").exists()
    assert not (root / "grading/key_regrade").exists()
    unseal.rename(unseal.with_suffix(".fixture"))
    assert grading.export_regrade(*saved_sources, now=ready)["rows"] == 16


def test_regrade_draw_and_public_view(saved_sources, tmp_path, monkeypatch, capsys):
    root = saved_sources[0]
    grading.export_grading(*saved_sources)
    _fill_export(root)
    grading.freeze_grades(root, tmp_path / "tracked", session_dates=SESSION_DATES, now=FREEZE_TIME)
    original_folder = root / "grading/export"
    original = {}
    for session in (1, 2, 3):
        text = (original_folder / f"view_s{session}.md").read_bytes().decode("utf-8")
        for entry in re.split(r"(?=^## G\d{3}$)", text, flags=re.MULTILINE):
            if entry:
                heading, body = entry.split("\n", 1)
                original[heading.removeprefix("## ")] = body
    original_key = root / "grading/key/key.json"
    original_key.rename(original_key.with_suffix(".sealed"))
    ids = sorted(f"G{number:03d}" for number in range(1, 145))
    rng = random.Random("S11-v1|regrade")
    expected = rng.sample(ids, 16)
    rng.shuffle(expected)
    other_rng = random.Random("regrade test seed")
    other = other_rng.sample(ids, 16)
    other_rng.shuffle(other)
    assert grading.draw_regrade(ids) == grading.draw_regrade(list(reversed(ids))) == expected
    assert grading.draw_regrade(ids, seed="regrade test seed") == other
    assert other != expected
    monkeypatch.setattr(grading, "now_utc_iso", lambda: "2026-10-02T09:00:00.000Z")
    assert _export_cli("regrade-export", saved_sources) == 0
    captured = capsys.readouterr()
    _assert_blind(captured.out)
    folder = root / "grading/regrade"
    assert {path.name for path in folder.iterdir()} == {"view.md", "rows.json", "grades.csv", "export_manifest.json"}
    key = _read_json(root / "grading/key_regrade/key.json")
    assert key == {f"R{number:02d}": blind_id for number, blind_id in enumerate(expected, 1)}
    assert len(set(key.values())) == 16
    view = (folder / "view.md").read_bytes().decode("utf-8")
    _assert_blind(view)
    assert view == "".join(f"## {new_id}\n{original[old_id]}" for new_id, old_id in key.items())
    assert (folder / "grades.csv").read_text(encoding="utf-8").splitlines() == [
        "blind_id,grade,invented_specific", *(f"{new_id},," for new_id in key),
    ]
    manifest = _read_json(folder / "export_manifest.json")
    assert manifest["drawn_id_list_sha256"] == _sha(json.dumps(expected, separators=(",", ":")).encode("utf-8"))
    assert manifest["python_version"] == sys.version
    assert not original_key.exists()


def test_regrade_freeze_and_validate(tmp_path, capsys):
    root = tmp_path / "s11"
    tracked = tmp_path / "tracked"
    path = _prepare_csv(root, regrade=True)
    raw = path.read_bytes()
    freeze_argv = ["regrade-freeze", "--s11-root", str(root), "--tracked-manifest-dir", str(tracked)]
    path.write_bytes(raw.replace(b"blind_id,grade,invented_specific", b"blind_id,grade,invented_specific,session"))
    assert grading.main(freeze_argv) == 2
    assert capsys.readouterr().err == "REFUSED CSV row 1, field header\n"
    assert not tracked.exists()
    path.write_bytes(raw)
    assert grading.main(freeze_argv) == 0
    _assert_blind(capsys.readouterr().out)
    validate_argv = ["regrade-validate", "--s11-root", str(root)]
    assert grading.main(validate_argv) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"valid": True, "rows": 16, "by_type": {"answerable": 12, "unanswerable": 4}}
    _assert_blind(captured.out)
    copy = _read_json(tracked / "regrade_freeze.json")
    assert copy == {"file_sha256": _sha(raw),
                    "manifest_sha256": _sha((root / "grading/freeze/regrade_freeze.json").read_bytes())}
    path.write_bytes(raw.replace(b"\n", b"\r\n"))
    assert grading.main(validate_argv) == 2
    assert capsys.readouterr().err == "REFUSED Grading freeze manifest SHA mismatch\n"


def test_grading_writes_are_exclusive(tmp_path):
    for name, options in (("export", {}), ("key", {}), ("practice", {"practice": True}),
                          ("key_practice", {"practice": True}), ("regrade", {}), ("key_regrade", {})):
        root = tmp_path / name
        marker = _put_json(root / "grading" / name / "marker.json", {"preserve": name})
        original = marker.read_bytes()
        with pytest.raises(grading.GradingRefused, match="already exists"):
            if name in ("regrade", "key_regrade"):
                grading.export_regrade(root, tmp_path / "golden", tmp_path / "golden-manifest")
            else:
                grading.export_grading(root, tmp_path / "golden", tmp_path / "golden-manifest", **options)
        assert marker.read_bytes() == original
        assert list((root / "grading").iterdir()) == [marker.parent]

    for regrade, filename in ((False, "grades_freeze.json"), (True, "regrade_freeze.json")):
        for destination in ("authoritative", "tracked"):
            root = tmp_path / filename / destination / "s11"
            tracked = root.parent / "tracked"
            _prepare_csv(root, regrade=regrade)
            local_path = root / "grading/freeze" / filename
            tracked_path = tracked / filename
            existing, other = (local_path, tracked_path) if destination == "authoritative" else (tracked_path, local_path)
            _put_json(existing, {"preserve": True})
            original = existing.read_bytes()
            with pytest.raises(grading.GradingRefused, match="already exists"):
                grading.freeze_grades(root, tracked, regrade=regrade, session_dates=SESSION_DATES, now=FREEZE_TIME)
            assert existing.read_bytes() == original
            assert not other.exists()
