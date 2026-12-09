"""Offline checks of the cached sensitivity command and Azure judge requests."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json

import pytest

pytest.importorskip("ragas")

from eval.s11 import answer, driver, hybrid, judging, ragas_inputs, whole_doc
from tests._netguard import block_network
from tests.test_s11b2c3_judging import (
    _attempt,
    _fake_http,
    _probe_metrics,
    _read_json,
    _read_jsonl,
    saved_run,
)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    block_network(monkeypatch)


def _reject_answer_execution(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Sensitivity entered the answer or input-building path")

    for name in ("_load_source_records", "load_frozen_golden", "extract_all_pages"):
        monkeypatch.setattr(judging, name, forbidden)
    monkeypatch.setattr(ragas_inputs, "build_ragas_inputs", forbidden)
    monkeypatch.setattr(driver, "run_dev", forbidden)
    monkeypatch.setattr(driver, "run_main", forbidden)
    for module, name in (
        (answer, "run_pi_answer"),
        (hybrid, "run_hy"),
        (hybrid, "run_hy5_retrieval"),
        (whole_doc, "run_wd"),
    ):
        monkeypatch.setattr(module, name, forbidden)
        monkeypatch.setattr(driver, name, forbidden)


@pytest.mark.parametrize("repeat", [2, 3])
def test_sensitivity_refuses_repeats_two_and_three(tmp_path, saved_run, monkeypatch, capsys, repeat):
    make, argv = saved_run
    make()
    _reject_answer_execution(monkeypatch)
    factory, requests = _fake_http()

    code = judging.main(argv("main_r1", "--judge", "sensitivity", "--repeat", str(repeat)), client_factory=factory)

    assert code != 0
    assert "Sensitivity requires repeat 1" in capsys.readouterr().err
    assert not (tmp_path / "judging").exists()
    assert requests == []


def test_sensitivity_requires_primary_inputs(tmp_path, saved_run, monkeypatch, capsys):
    make, argv = saved_run
    make()
    _reject_answer_execution(monkeypatch)
    factory, requests = _fake_http()

    assert judging.main(argv("main_r1", "--judge", "sensitivity"), client_factory=factory) != 0
    assert "Existing primary judging inputs are required" in capsys.readouterr().err
    assert not (tmp_path / "judging").exists()
    assert requests == []


@pytest.mark.parametrize("tampered", [False, True])
def test_sensitivity_reuses_cached_inputs_without_answer_execution(tmp_path, saved_run, monkeypatch, tampered):
    make, argv = saved_run
    make()
    _probe_metrics(monkeypatch)
    factory, _ = _fake_http()
    assert judging.main(argv("main_r1", "--judge", "primary"), client_factory=factory) == 0

    inputs_dir = tmp_path / "judging" / "main_r1" / "inputs"
    inputs_path = inputs_dir / "inputs.jsonl"
    manifest_path = inputs_dir / "inputs_manifest.json"
    primary_sha = _read_json(_attempt(tmp_path) / "manifest.json")["inputs_sha256"]
    assert _read_json(manifest_path)["inputs_sha256"] == primary_sha
    if tampered:
        row, = _read_jsonl(inputs_path)
        row["response"] += " Tembravol"
        row["input_sha256"] = ragas_inputs.compute_ragas_input_sha256(
            user_input=row["user_input"], response=row["response"],
            retrieved_contexts=row["retrieved_contexts"], reference=row["reference"],
        )
        inputs_path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    before = (inputs_path.read_bytes(), manifest_path.read_bytes())

    verified_paths = []
    verify = ragas_inputs.load_verified_inputs

    def record_verification(path, manifest):
        verified_paths.append(deepcopy((path, manifest)))
        return verify(path, manifest)

    monkeypatch.setattr(ragas_inputs, "load_verified_inputs", record_verification)
    _reject_answer_execution(monkeypatch)
    factory, requests = _fake_http()
    code = judging.main(argv("main_r1", "--judge", "sensitivity"), client_factory=factory)

    assert verified_paths == [(inputs_path, manifest_path)]
    assert (inputs_path.read_bytes(), manifest_path.read_bytes()) == before
    folder = _attempt(tmp_path, judge="sensitivity")
    if tampered:
        assert code != 0
        assert not folder.exists()
        assert requests == []
    else:
        assert code == 0
        assert _read_json(folder / "manifest.json")["inputs_sha256"] == primary_sha
        assert hashlib.sha256(before[0]).hexdigest() == primary_sha


def test_judge_payload_over_fake_http(saved_run, monkeypatch):
    make, argv = saved_run
    make()
    _probe_metrics(monkeypatch)
    request_bodies = {}
    for judge_id in ("primary", "sensitivity"):
        factory, requests = _fake_http()
        assert judging.main(argv("main_r1", "--judge", judge_id), client_factory=factory) == 0
        request_bodies[judge_id] = [body for lane, body in requests if lane == "judge"]
        assert request_bodies[judge_id]

    for body in request_bodies["primary"]:
        assert body["temperature"] == 0.01
        assert body["top_p"] == 0.1
        assert body["max_tokens"] == 8192
    for body in request_bodies["sensitivity"]:
        assert body["reasoning_effort"] == "low"
        assert body["max_completion_tokens"] == 8192
        assert body["temperature"] == 1.0
        assert "top_p" not in body
        assert "max_tokens" not in body


@pytest.mark.parametrize("smoke", [False, True])
def test_sensitivity_manifest_records_forced_temperature(tmp_path, saved_run, monkeypatch, smoke):
    make, argv = saved_run
    run = "dev_r1" if smoke else "main_r1"
    root = "smoke" if smoke else "judging"
    make(run)
    _probe_metrics(monkeypatch)
    factory, _ = _fake_http()

    if smoke:
        assert judging.main(argv(run, "--smoke"), client_factory=factory) == 0
    else:
        for judge_id in ("primary", "sensitivity"):
            assert judging.main(argv(run, "--judge", judge_id), client_factory=factory) == 0

    primary = _read_json(_attempt(tmp_path, run=run, root=root) / "manifest.json")
    sensitivity = _read_json(_attempt(tmp_path, run=run, root=root, judge="sensitivity") / "manifest.json")
    assert sensitivity["judge"]["temperature_note"] == "temperature forced to 1.0 by Ragas"
    assert "temperature_note" not in primary["judge"]
    assert sensitivity["inputs_sha256"] == primary["inputs_sha256"]
