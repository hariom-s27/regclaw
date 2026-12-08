"""Offline tests of the S11 judging command and its artifact contracts."""
from __future__ import annotations

import asyncio
from copy import deepcopy
import hashlib
import json

import httpx
import pytest

pytest.importorskip("ragas")

from instructor.core import FailedAttempt, InstructorRetryException
from pydantic import BaseModel

from eval.s11 import judging, ragas_inputs
from eval.s11.ledger import PaidLockHeld, UsageLogger, WriteOnceError
from pi_client import (
    ExpectedModelMismatchError,
    GuardedAsyncTransport,
    ModelVersionChangedError,
    ModelVersionGuard,
    build_guarded_async_openai,
)
from tests._netguard import block_network
from tests._s11_leakcheck import assert_no_source_words


SOURCE_WORDS = ["Kelvurnix", "Tembravol", "Plozendir"]
FAKE_SCORE = 0.123457


class ProbeResponse(BaseModel):
    score: float


class ProbeMetric:
    """Call the real Ragas wrappers with a small response schema."""

    def __init__(self, name, llm, embeddings, calls, behavior):
        self.name = name
        self.llm = llm
        self.embeddings = embeddings
        self.calls = calls
        self.behavior = behavior

    async def ascore(self, **kwargs):
        inputs = deepcopy(kwargs)
        self.calls.append((self.name, inputs))
        if self.behavior is not None:
            await self.behavior(self.name, inputs)
        response = await self.llm.agenerate(inputs["user_input"], ProbeResponse)
        if self.name == "answer_relevancy":
            await self.embeddings.aembed_text(inputs["response"])
        return response.score


def _probe_metrics(monkeypatch, *, behavior=None):
    original = ragas_inputs.build_s11_ragas_metrics
    calls = []

    def build(*args, **kwargs):
        metrics, recorder = original(*args, **kwargs)
        return {
            name: (ProbeMetric(name, metric.llm, getattr(metric, "embeddings", None), calls, behavior), bind)
            for name, (metric, bind) in metrics.items()
        }, recorder

    monkeypatch.setattr(ragas_inputs, "build_s11_ragas_metrics", build)
    return calls


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    block_network(monkeypatch)


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj), encoding="utf-8")


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _answer(system, qid, *, pages=(1,), status="ok", refusal=False):
    return {
        "system": system, "question_id": qid, "status": status, "refusal": refusal,
        "answer": f"{SOURCE_WORDS[0]} [p. 1].", "pages_given": list(pages),
    }


@pytest.fixture
def saved_run(tmp_path, monkeypatch):
    pdf = tmp_path / "fake.pdf"
    pdf.write_bytes(b"synthetic document")
    golden = tmp_path / "fake-golden.json"
    golden_manifest = tmp_path / "fake-golden-manifest.json"
    golden_manifest.write_text("{}", encoding="utf-8")
    pdf_sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
    runs_root = tmp_path / "runs"

    def make(run_name="main_r1", *, systems=("PI",), qids=("q1",), split_parts=False):
        run_dir = runs_root / run_name
        part = run_dir / ("part_2" if split_parts else "part_1")
        for system in systems:
            for qid in qids:
                source_part = run_dir / "part_1" if split_parts and system == systems[0] else part
                record = _answer(system, qid)
                _write_json(source_part / system.lower() / f"{qid}.json", record)
        if split_parts:
            _write_json(run_dir / "part_1" / "STOPPED", {"stop_reason": "synthetic"})
        _write_json(part / "run_manifest.json", {
            "schema": judging.RUN_MANIFEST_SCHEMA,
            "run_name": run_name, "part_name": part.name, "part_number": int(part.name[-1]),
            "status": "completed", "order": {"systems": list(systems), "question_ids": list(qids)},
            "pdf_path": str(pdf), "pdf_sha256": pdf_sha,
            "golden_manifest_sha256": hashlib.sha256(golden_manifest.read_bytes()).hexdigest(),
        })
        items = [
            {"id": qid, "answerable": True, "question": f"{SOURCE_WORDS[1]} {qid}", "reference": SOURCE_WORDS[2]}
            for qid in qids
        ]
        monkeypatch.setattr(judging, "load_frozen_golden", lambda *_: deepcopy({
            "pdf_sha256": pdf_sha, "dev": items, "test": items,
        }))
        return part

    monkeypatch.setattr(judging, "extract_all_pages", lambda _: ({1: SOURCE_WORDS[2]}, []))

    def argv(run_name="main_r1", *options):
        return [
            "judge", "--run", run_name, "--runs-root", str(runs_root),
            "--judging-root", str(tmp_path / "judging"), "--smoke-root", str(tmp_path / "smoke"),
            "--golden", str(golden), "--golden-manifest", str(golden_manifest), *options,
        ]

    return make, argv


def _fake_http(*, wrong_lane=None, wrong_model="unregistered-model", error=None, error_deployment=None):
    requests = []

    async def handle(request):
        body = json.loads(request.content)
        deployment = body["model"]
        embedding = deployment == ragas_inputs.EMBEDDING_DEPLOYMENT
        lane = "embedding" if embedding else "judge"
        requests.append((lane, deepcopy(body)))
        if error is not None and (error_deployment is None or deployment == error_deployment):
            if error == "connection":
                raise httpx.ConnectError("synthetic", request=request)
            if error == "timeout":
                raise httpx.ReadTimeout("synthetic", request=request)
            return httpx.Response(error, json={"error": {"message": "synthetic"}})
        models = {config.deployment: config.expected_model for config in ragas_inputs.JUDGE_CONFIGS.values()}
        model = deployment if embedding else models[deployment]
        if lane == wrong_lane:
            model = wrong_model
        if embedding:
            reply = {
                "object": "list", "data": [{"object": "embedding", "embedding": [1.0, 0.0], "index": 0}],
                "usage": {"prompt_tokens": 11, "total_tokens": 11},
            }
        else:
            reply = {
                "id": f"response-{len(requests)}", "object": "chat.completion", "created": 1,
                "choices": [{"index": 0, "finish_reason": "stop", "message": {
                    "role": "assistant", "content": json.dumps({"score": FAKE_SCORE}),
                }}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9},
            }
        if model is not None:
            reply["model"] = model
        return httpx.Response(200, json=reply)

    async def no_sleep(_delay):
        return None

    def factory(usage, guard):
        return build_guarded_async_openai(
            base_url="https://azure.example.invalid/openai/v1/", api_key="synthetic",
            timeout=10, usage_log=usage, guard=guard, inner_transport=httpx.MockTransport(handle),
            judging_usage=True, sleep_fn=no_sleep,
        )

    return factory, requests


def _attempt(tmp_path, *, run="main_r1", root="judging", judge="primary", repeat=1, attempt=1):
    return tmp_path / root / run / judge / f"repeat_{repeat}" / f"attempt_{attempt}"


def _drift():
    return ModelVersionChangedError(deployment="fake", expected_model="expected", observed_model="observed", lane="judge")


@pytest.mark.parametrize("problem", ["dev", "missing", "stopped_status", "stopped_file"])
def test_judge_requires_completed_main_run(tmp_path, saved_run, problem):
    make, argv = saved_run
    run_name = "dev_r1" if problem == "dev" else "main_r1"
    part = make(run_name)
    manifest = part / "run_manifest.json"
    if problem == "missing":
        manifest.unlink()
    elif problem == "stopped_status":
        _write_json(manifest, {**_read_json(manifest), "status": "stopped"})
    elif problem == "stopped_file":
        _write_json(part / "STOPPED", {"stop_reason": "synthetic"})
    factory, requests = _fake_http()
    assert judging.main(argv(run_name), client_factory=factory) != 0
    assert not (tmp_path / "judging").exists()
    assert requests == []


def test_requires_real_flag_and_unset_stub_for_real_clients(saved_run, monkeypatch, tmp_path):
    make, argv = saved_run
    make()
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setattr(judging, "prepare_judging_inputs", lambda *a, **k: pytest.fail("entered the judging path"))
    assert judging.main(argv("main_r1", "--real")) != 0
    assert judging.main(argv("dev_r1", "--smoke", "--real")) != 0
    monkeypatch.delenv("REGCLAW_STUB")
    assert judging.main(argv()) != 0
    assert not (tmp_path / "judging").exists()
    assert not (tmp_path / "smoke").exists()


def test_primary_reuses_inputs_for_three_repeats(tmp_path, saved_run, monkeypatch):
    make, argv = saved_run
    final_part = make(systems=("PI", "HY5"), split_parts=True)
    factory, _ = _fake_http()
    _probe_metrics(monkeypatch)
    original = ragas_inputs.build_ragas_inputs
    builds = []

    def counted(records, golden_by_id, pages, **kwargs):
        builds.append(deepcopy((records, golden_by_id, pages, kwargs)))
        return original(records, golden_by_id, pages, **kwargs)

    monkeypatch.setattr(ragas_inputs, "build_ragas_inputs", counted)
    monkeypatch.setattr(ragas_inputs, "evaluate_ragas_run", lambda *a, **k: pytest.fail("legacy wrapper called"))
    for repeat in (1, 2, 3):
        assert judging.main(argv("main_r1", "--repeat", str(repeat)), client_factory=factory) == 0
    inputs_dir = tmp_path / "judging" / "main_r1" / "inputs"
    provenance = _read_json(inputs_dir / "inputs_manifest.json")
    inputs_sha = hashlib.sha256((inputs_dir / "inputs.jsonl").read_bytes()).hexdigest()
    assert len(builds) == 1
    assert provenance["inputs_sha256"] == inputs_sha
    assert provenance["line_count"] == 1
    assert provenance["excluded_by_reason"]["not_applicable_system"] == 1
    assert provenance["source_record_sha256"] == {
        "part_1/pi/q1.json": hashlib.sha256((final_part.parent / "part_1/pi/q1.json").read_bytes()).hexdigest(),
        "part_2/hy5/q1.json": hashlib.sha256((final_part / "hy5/q1.json").read_bytes()).hexdigest(),
    }
    for repeat in (1, 2, 3):
        folder = _attempt(tmp_path, repeat=repeat)
        assert {path.name for path in folder.iterdir()} == {"results.json", "recorder.jsonl", "usage.jsonl", "manifest.json"}
        assert _read_json(folder / "manifest.json")["inputs_sha256"] == inputs_sha


@pytest.mark.parametrize("missing", [False, True])
def test_invalid_input_sha_refuses_without_writes(tmp_path, saved_run, monkeypatch, missing):
    make, argv = saved_run
    make()
    _probe_metrics(monkeypatch)
    factory, requests = _fake_http()
    assert judging.main(argv(), client_factory=factory) == 0
    path = tmp_path / "judging/main_r1/inputs/inputs.jsonl"
    row, = _read_jsonl(path)
    if missing:
        row.pop("input_sha256")
    else:
        row["response"] += " Tembravol"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    provenance = _read_json(path.with_name("inputs_manifest.json"))
    provenance["inputs_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    _write_json(path.with_name("inputs_manifest.json"), provenance)
    before = deepcopy(requests)
    assert judging.main(argv("main_r1", "--repeat", "2"), client_factory=factory) != 0
    assert not _attempt(tmp_path, repeat=2).parent.exists()
    assert requests == before


def test_inclusion_context_and_hy5_counts(tmp_path, saved_run, monkeypatch):
    make, argv = saved_run
    qids = ("included", "unanswerable", "failed", "refused", "retrieval")
    make(qids=qids)
    count_records = [
        _answer("PI", "included", pages=()), _answer("PI", "unanswerable"),
        _answer("HY", "failed", status="failed:max_turns"), _answer("WD", "refused", refusal=True),
        _answer("HY5", "retrieval"),
    ]
    monkeypatch.setattr(judging, "_load_source_records", lambda _: (deepcopy(count_records), {}))
    load_golden = judging.load_frozen_golden

    def golden(*args):
        doc = load_golden(*args)
        next(item for item in doc["test"] if item["id"] == "unanswerable")["answerable"] = False
        return doc

    monkeypatch.setattr(judging, "load_frozen_golden", golden)
    calls = _probe_metrics(monkeypatch)
    factory, _ = _fake_http()
    assert judging.main(argv(), client_factory=factory) == 0
    folder = _attempt(tmp_path)
    manifest = _read_json(folder / "manifest.json")
    assert manifest["counts"]["included"] == manifest["counts"]["judged"] == 1
    assert manifest["counts"]["excluded_by_reason"] == {
        "unanswerable": 1, "failed_item": 1, "refusal": 1, "not_applicable_system": 1,
    }
    row, = _read_json(folder / "results.json")["items"]
    assert row["metrics"]["faithfulness"]["value"] == 0.0
    assert row["flags"]["faith_zero_no_context"] is True
    assert [name for name, _ in calls] == ["answer_relevancy", "answer_correctness"]


@pytest.mark.parametrize("wrapped", [False, True])
def test_direct_and_instructor_wrapped_model_drift_stop(tmp_path, saved_run, monkeypatch, wrapped):
    make, argv = saved_run
    make(qids=("q1", "q2"))

    async def direct(_metric, _inputs):
        raise _drift()

    calls = _probe_metrics(monkeypatch, behavior=None if wrapped else direct)
    factory, requests = _fake_http()
    caught = []
    if wrapped:
        # Force the original drift error from the real inner HTTP transport in the Instructor path.
        async def failing_http(_request):
            raise _drift()

        def factory(usage, guard):
            return build_guarded_async_openai(
                base_url="https://azure.example.invalid/openai/v1/", api_key="synthetic",
                timeout=10, usage_log=usage, guard=guard, inner_transport=httpx.MockTransport(failing_http),
                judging_usage=True,
            )

        original = ragas_inputs._fatal_judging_error

        def classify(exc):
            caught.append(type(exc))
            return original(exc)

        monkeypatch.setattr(ragas_inputs, "_fatal_judging_error", classify)
    assert judging.main(argv(), client_factory=factory) != 0
    assert _read_json(_attempt(tmp_path) / "STOPPED") == {
        "reason": "ModelVersionChangedError", "system": "PI", "item_id": "q1",
        "metric": "faithfulness", "repeat": 1, "attempt": 1,
    }
    assert [metric for metric, _ in calls] == ["faithfulness"]
    if wrapped:
        assert InstructorRetryException in caught
    else:
        assert requests == []


@pytest.mark.parametrize("location,error_type", [
    ("failed_attempts", PaidLockHeld), ("context", WriteOnceError), ("cause", ExpectedModelMismatchError),
])
def test_stop_found_in_instructor_failed_attempts(tmp_path, saved_run, monkeypatch, location, error_type):
    make, argv = saved_run
    make()

    async def fail(_metric, _inputs):
        if error_type is ExpectedModelMismatchError:
            error = error_type(deployment="fake", expected_model="expected", observed_model=None, lane="judge")
        else:
            error = error_type("synthetic")
        if location == "failed_attempts":
            raise InstructorRetryException(
                "synthetic",
                last_completion=None,
                n_attempts=1,
                total_usage=None,
                messages=[],
                create_kwargs={},
                failed_attempts=[FailedAttempt(1, error)],
            ) from ValueError("terminal error")
        if location == "cause":
            raise RuntimeError("wrapper") from error
        wrapper = RuntimeError("wrapper")
        wrapper.__context__ = error
        raise wrapper

    _probe_metrics(monkeypatch, behavior=fail)
    factory, _ = _fake_http()
    assert judging.main(argv(), client_factory=factory) != 0
    assert _read_json(_attempt(tmp_path) / "STOPPED")["reason"] == error_type.__name__


@pytest.mark.parametrize("error", ["connection", "timeout", 408, 429, 503])
def test_only_infra_failure_permits_attempt_two(tmp_path, saved_run, monkeypatch, error):
    make, argv = saved_run
    make()
    _probe_metrics(monkeypatch)
    factory, requests = _fake_http(error=error)
    assert judging.main(argv("main_r1", "--attempt", "2"), client_factory=factory) != 0
    assert not (tmp_path / "judging").exists()
    assert requests == []
    for attempt in (1, 2):
        assert judging.main(argv("main_r1", "--attempt", str(attempt)), client_factory=factory) != 0
        folder = _attempt(tmp_path, attempt=attempt)
        manifest = _read_json(folder / "manifest.json")
        assert manifest["status"] == "infra_failed"
        assert manifest["repeat_invalid"] is (attempt == 2)
        assert _read_json(folder / "results.json")["items"]
        assert not manifest["metric_validity"]["PI"]["faithfulness"]["valid"]
    before = deepcopy(requests)
    with pytest.raises(SystemExit) as refusal:
        judging.main(argv("main_r1", "--attempt", "3"), client_factory=factory)
    assert refusal.value.code != 0
    assert requests == before
    assert not _attempt(tmp_path, attempt=3).exists()


def test_ordinary_error_and_nan_do_not_permit_retry(tmp_path, saved_run, monkeypatch):
    make, argv = saved_run
    make()

    class NanMetric:
        async def ascore(self, **_inputs):
            return float("nan")

    class ErrorMetric:
        async def ascore(self, **_inputs):
            raise ValueError("synthetic")

    _probe_metrics(monkeypatch)
    original = ragas_inputs.build_s11_ragas_metrics

    def build(*args, **kwargs):
        metrics, recorder = original(*args, **kwargs)
        metrics["faithfulness"] = NanMetric(), metrics["faithfulness"][1]
        metrics["answer_relevancy"] = ErrorMetric(), metrics["answer_relevancy"][1]
        return metrics, recorder

    monkeypatch.setattr(ragas_inputs, "build_s11_ragas_metrics", build)
    factory, _ = _fake_http()
    assert judging.main(argv(), client_factory=factory) == 0
    manifest = _read_json(_attempt(tmp_path) / "manifest.json")
    assert manifest["status"] == "completed"
    assert manifest["counts"]["errors_by_class"] == {"ValueError": 1}
    for name in ("faithfulness", "answer_relevancy"):
        assert manifest["metric_validity"]["PI"][name]["reason"] == "nan_or_error"
    assert judging.main(argv("main_r1", "--attempt", "2"), client_factory=factory) != 0
    assert not _attempt(tmp_path, attempt=2).exists()


def test_repeats_send_fresh_requests_and_reconcile_usage(tmp_path, saved_run, monkeypatch):
    make, argv = saved_run
    make()
    factory, requests = _fake_http()
    _probe_metrics(monkeypatch)
    baseline = 0
    primary = ragas_inputs.JUDGE_CONFIGS["primary"].deployment
    for repeat in (1, 2, 3):
        assert judging.main(argv("main_r1", "--repeat", str(repeat)), client_factory=factory) == 0
        folder = _attempt(tmp_path, repeat=repeat)
        recorder = _read_jsonl(folder / "recorder.jsonl")
        usage = _read_jsonl(folder / "usage.jsonl")
        manifest = _read_json(folder / "manifest.json")
        assert recorder and {row["repeat"] for row in recorder} == {repeat}
        assert (folder / "recorder.jsonl").read_bytes()
        assert len(usage) == sum(manifest["request_counts"].values())
        assert manifest["request_counts"] == {primary: 3, ragas_inputs.EMBEDDING_DEPLOYMENT: 1}
        assert all(row["status"] == "ok" and row["attempt"] == 1 for row in usage)
        assert {tuple(row[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens")) for row in usage} == {
            (7, 2, 9), (11, 0, 11),
        }
        if repeat == 1:
            baseline = sum(lane == "judge" for lane, _ in requests)
    assert sum(lane == "judge" for lane, _ in requests) == 3 * baseline
    assert len(requests) == sum(
        len(_read_jsonl(_attempt(tmp_path, repeat=repeat) / "usage.jsonl")) for repeat in (1, 2, 3)
    )


@pytest.mark.parametrize("lane,model", [("judge", "wrong"), ("embedding", "wrong"), ("judge", None)])
def test_expected_model_mismatch_stops_on_first_response(tmp_path, saved_run, monkeypatch, lane, model):
    make, argv = saved_run
    make()
    _probe_metrics(monkeypatch)
    factory, _ = _fake_http(wrong_lane=lane, wrong_model=model)
    assert judging.main(argv(), client_factory=factory) != 0
    folder = _attempt(tmp_path)
    assert _read_json(folder / "STOPPED")["reason"] == "ExpectedModelMismatchError"
    usage = _read_jsonl(folder / "usage.jsonl")
    assert usage[-1]["status"] == "model_version_changed"
    assert usage[-1]["returned_model"] == model
    assert not (folder / "manifest.json").exists()


def test_default_guard_learns_the_first_model():
    guard = ModelVersionGuard()
    assert guard.check(deployment="fake", returned_model=None, lane="judge") is None
    assert guard.check(deployment="fake", returned_model="learned", lane="judge") == "learned"
    assert guard.observed_models == {"fake": "learned"}
    with pytest.raises(ModelVersionChangedError) as drift:
        guard.check(deployment="fake", returned_model="changed", lane="judge")
    assert type(drift.value) is ModelVersionChangedError


def test_default_transport_retries_and_logs_response_read_timeout(tmp_path):
    class TimeoutBody(httpx.AsyncByteStream):
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise httpx.ReadTimeout("synthetic body read timeout")

    requests = []

    async def handle(request):
        requests.append(deepcopy(json.loads(request.content)))
        if len(requests) == 1:
            return httpx.Response(200, stream=TimeoutBody())
        return httpx.Response(200, json={"model": "learned"})

    async def no_sleep(_delay):
        return None

    usage_path = tmp_path / "usage.jsonl"

    async def send():
        transport = GuardedAsyncTransport(
            usage_log=UsageLogger(usage_path), guard=ModelVersionGuard(),
            inner=httpx.MockTransport(handle), sleep_fn=no_sleep,
        )
        async with httpx.AsyncClient(transport=transport) as client:
            return await client.post("https://azure.example.invalid/chat/completions", json={"model": "fake"})

    response = asyncio.run(send())
    assert response.status_code == 200
    assert response.json() == {"model": "learned"}
    assert [(row["attempt"], row["status"]) for row in _read_jsonl(usage_path)] == [(1, "timeout"), (2, "ok")]


def test_stdout_omits_scores_and_source_words(tmp_path, saved_run, monkeypatch, capsys):
    make, argv = saved_run
    make()
    _probe_metrics(monkeypatch)
    factory, _ = _fake_http()
    assert judging.main(argv(), client_factory=factory) == 0
    item, = _read_json(_attempt(tmp_path) / "results.json")["items"]
    assert item["metrics"]["faithfulness"]["value"] == FAKE_SCORE
    captured = capsys.readouterr()
    assert str(FAKE_SCORE) not in captured.out
    assert "mean" not in captured.out and "question_id" not in captured.out
    assert_no_source_words(captured.out + captured.err, SOURCE_WORDS)
    assert set(json.loads(captured.out)) == {
        "counts", "metric_validity", "inputs_sha256", "request_counts", "returned_models",
    }


@pytest.mark.parametrize("concurrency", [1, 4])
def test_results_sorted_at_supported_concurrency(tmp_path, saved_run, monkeypatch, concurrency):
    make, argv = saved_run
    make(systems=("PI", "HY"), qids=("q2", "q1"))

    async def make_completion_order_differ(name, input):
        if name == "faithfulness" and input["user_input"].endswith("q1"):
            await asyncio.sleep(0.015)

    _probe_metrics(monkeypatch, behavior=make_completion_order_differ)
    factory, _ = _fake_http()
    assert judging.main(argv("main_r1", "--concurrency", str(concurrency)), client_factory=factory) == 0
    folder = _attempt(tmp_path)
    items = _read_json(folder / "results.json")["items"]
    assert [(row["system"], row["question_id"]) for row in items] == [
        ("HY", "q1"), ("HY", "q2"), ("PI", "q1"), ("PI", "q2"),
    ]
    assert _read_json(folder / "manifest.json")["concurrency"] == concurrency


@pytest.mark.parametrize("concurrency", [0, 5])
def test_concurrency_outside_bounds_refused(saved_run, concurrency):
    _, argv = saved_run
    with pytest.raises(SystemExit) as refusal:
        judging.main(argv("main_r1", "--concurrency", str(concurrency)))
    assert refusal.value.code != 0


@pytest.mark.parametrize("empty", [False, True])
def test_smoke_uses_dev_and_labels_every_artifact(tmp_path, saved_run, monkeypatch, capsys, empty):
    make, argv = saved_run
    make("main_r1")
    dev = make("dev_r1")
    if empty:
        _write_json(dev / "pi" / "q1.json", _answer("PI", "q1", refusal=True))
    _probe_metrics(monkeypatch)
    factory, requests = _fake_http()
    assert judging.main(argv("main_r1", "--smoke"), client_factory=factory) != 0
    assert not (tmp_path / "smoke").exists()
    assert judging.main(argv("dev_r1", "--smoke"), client_factory=factory) == 0
    smoke_root = tmp_path / "smoke"
    for folder in (smoke_root, *(path for path in smoke_root.rglob("*") if path.is_dir())):
        assert (folder / "SMOKE_NEVER_SCORED.txt").read_text(encoding="utf-8") == "smoke: never scored\n"
    for manifest in (*smoke_root.rglob("manifest.json"), *smoke_root.rglob("inputs_manifest.json")):
        assert _read_json(manifest)["smoke"] is True
    assert {body["model"] for lane, body in requests if lane == "judge"} == (
        set() if empty else {config.deployment for config in ragas_inputs.JUDGE_CONFIGS.values()}
    )
    for judge_id, config in ragas_inputs.JUDGE_CONFIGS.items():
        folder = _attempt(tmp_path, run="dev_r1", root="smoke", judge=judge_id)
        recorder = _read_jsonl(folder / "recorder.jsonl")
        if empty:
            assert recorder == []
        else:
            assert recorder and all(tuple(row) == ragas_inputs.RECORDER_FIELDS for row in recorder)
        assert _read_json(folder / "manifest.json")["max_prompt_tokens"] == {
            config.deployment: 0 if empty else 7, ragas_inputs.EMBEDDING_DEPLOYMENT: 0 if empty else 11,
        }
    assert all("max_prompt_tokens" in json.loads(line) for line in capsys.readouterr().out.splitlines())


def test_smoke_retries_only_the_infra_failed_judge(tmp_path, saved_run, monkeypatch):
    make, argv = saved_run
    make("dev_r1")
    _probe_metrics(monkeypatch)
    sensitivity = ragas_inputs.JUDGE_CONFIGS["sensitivity"].deployment
    failing_factory, _ = _fake_http(error=503, error_deployment=sensitivity)
    assert judging.main(argv("dev_r1", "--smoke"), client_factory=failing_factory) != 0
    factory, requests = _fake_http()
    assert judging.main(argv("dev_r1", "--smoke", "--attempt", "2"), client_factory=factory) == 0
    assert {body["model"] for lane, body in requests if lane == "judge"} == {sensitivity}
    assert not _attempt(tmp_path, run="dev_r1", root="smoke", attempt=2).exists()
    out = _attempt(tmp_path, run="dev_r1", root="smoke", judge="sensitivity", attempt=2)
    assert (out / "SMOKE_NEVER_SCORED.txt").is_file()
    assert _read_json(out / "manifest.json")["status"] == "completed"


def test_write_once_refuses_existing_outputs(tmp_path, saved_run, monkeypatch):
    make, argv = saved_run
    make()
    _probe_metrics(monkeypatch)
    factory, requests = _fake_http()
    out = _attempt(tmp_path)
    out.mkdir(parents=True)
    sentinel = out / "manifest.json"
    sentinel.write_bytes(b"untouched")
    assert judging.main(argv(), client_factory=factory) != 0
    assert sentinel.read_bytes() == b"untouched"
    partial = tmp_path / "judging/main_r1/inputs"
    partial.mkdir()
    assert judging.main(argv("main_r1", "--repeat", "2"), client_factory=factory) != 0
    assert not _attempt(tmp_path, repeat=2).exists()
    assert list(partial.iterdir()) == []
    assert requests == []
