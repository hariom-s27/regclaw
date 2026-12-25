"""Offline tests for the S11 Azure canary (HA-02). Fakes only: the genuine openai.AsyncOpenAI built by
build_guarded_async_openai over an httpx.MockTransport (routes by request model), invented texts and an invented key.
Refusals (no --real, stub set, lock held), write-once folder, happy path, request shapes, expected strings read from
the judging config, a gpt-5-mini mismatch, a wrapped mismatch, an HTTP 401, and no key or invented text in stdout or
files. No network (netguard on); files only in tmp_path."""
from contextlib import contextmanager
from datetime import datetime, timezone
import inspect
import json
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
from types import SimpleNamespace as NS

import httpx
import pytest

pytest.importorskip("ragas")

import _netguard  # noqa: E402
from _s11_leakcheck import assert_no_source_words  # noqa: E402
from eval.s11 import azure_canary, ragas_inputs  # noqa: E402
from pi_client import ExpectedModelMismatchError, build_guarded_async_openai  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FAKE_KEY = "azure-canary-fake-key-0000-not-real"
HEADER_MARKER = "Hdrmarkzzq7"
DISTINCT_WORDS = ["Vexmor", "Quindle", "dravel"]
FIXED_NOW = datetime(2026, 12, 14, 10, 15, 0, tzinfo=timezone.utc)
STAMP = "20261214T101500Z"
CALL_NAMES = ["primary", "sensitivity", "embedding"]
RECORD_KEYS = {
    "name", "deployment", "model_expected", "model_returned", "mismatch", "http_status", "finish_reason",
    "tokens", "latency_s", "attempts", "error_class", "error_message",
}
LINE_RE = re.compile(r"^(\w+) status=(\d+|-) expected=\S+ returned=\S+ match=(yes|no|-) tokens=(\d+|-)$")
USAGE = {
    "gpt-4.1-mini": {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9},
    "gpt-5-mini": {"prompt_tokens": 13, "completion_tokens": 40, "total_tokens": 53},
    "text-embedding-3-small": {"prompt_tokens": 11, "total_tokens": 11},
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", FAKE_KEY)
    _netguard.block_network(monkeypatch, "s11b3 Azure canary tests forbid network")


class FakeAzure:
    """MockTransport handler: returns each deployment's expected model (read from the judging config when built)
    unless overridden; records (path, body)."""

    def __init__(self, *, models=None, error_status=None, error_deployment=None):
        self.models = {**azure_canary.expected_models(), **(models or {})}
        self.error_status = error_status
        self.error_deployment = error_deployment
        self.requests = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        deployment = body["model"]
        self.requests.append({"path": request.url.path, "body": body})
        if self.error_status is not None and deployment == self.error_deployment:
            return httpx.Response(
                self.error_status,
                json={"error": {"code": str(self.error_status), "message": f"Access denied for key {FAKE_KEY}"}},
                headers={"x-canary-marker": HEADER_MARKER},
            )
        if request.url.path.endswith("/embeddings"):
            reply = {
                "object": "list", "model": self.models[deployment],
                "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2]}],
                "usage": dict(USAGE[deployment]),
            }
        else:
            reply = {
                "id": "chat-1", "object": "chat.completion", "created": 1, "model": self.models[deployment],
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "x"}}],
                "usage": dict(USAGE[deployment]),
            }
        return httpx.Response(200, json=reply)


def _factory(api):
    async def no_sleep(_delay):
        return None

    def factory(usage, guard):
        # Same arguments as ragas_inputs._make_judging_client, with a fake key and the mock transport.
        return build_guarded_async_openai(
            base_url="https://azure.example.invalid/openai/v1/", api_key=FAKE_KEY, timeout=10,
            usage_log=usage, guard=guard, inner_transport=httpx.MockTransport(api),
            judging_usage=True, sleep_fn=no_sleep,
        )

    return factory


def _run(tmp_path, api, now=FIXED_NOW):
    return azure_canary.run_azure_canary(
        real=False,
        root=tmp_path / "azure_canary",
        lock_path=tmp_path / "paid.lock",
        client_factory=_factory(api),
        now_fn=lambda: now,
        allow_stub_for_test=True,
    )


def _calls_by_name(doc):
    return {c["name"]: c for c in doc["calls"]}


# --------------------------------------------------------------------------- D1: the judging factory is there

def test_judging_factory_and_usage_logger_names_exist():
    factory = getattr(ragas_inputs, "_make_judging_client", None)
    assert callable(factory), (
        "eval.s11.ragas_inputs._make_judging_client is missing; eval.s11.azure_canary depends on it (D1)"
    )
    assert list(inspect.signature(factory).parameters) == ["usage_log", "guard"]
    assert callable(getattr(ragas_inputs, "_JudgingUsageLog", None)), (
        "eval.s11.ragas_inputs._JudgingUsageLog is missing; eval.s11.azure_canary depends on it (D1)"
    )


def test_default_factory_delegates_to_judging_factory(monkeypatch):
    monkeypatch.setattr(ragas_inputs, "_make_judging_client", lambda usage_log, guard: ("judging", usage_log, guard))
    assert azure_canary._default_client_factory("u", "g") == ("judging", "u", "g")


# --------------------------------------------------------------------------- refusals

def test_refuses_without_real(tmp_path, monkeypatch):
    monkeypatch.delenv("REGCLAW_STUB", raising=False)
    api = FakeAzure()
    monkeypatch.setattr(ragas_inputs, "_make_judging_client", _factory(api))
    root = tmp_path / "azure_canary"
    assert azure_canary.main(["--root", str(root), "--lock", str(tmp_path / "p.lock")]) == 2
    assert not root.exists() and api.requests == []


def test_refuses_when_stub_set(tmp_path, monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    api = FakeAzure()
    monkeypatch.setattr(ragas_inputs, "_make_judging_client", _factory(api))
    root = tmp_path / "azure_canary"
    assert azure_canary.main(["--real", "--root", str(root), "--lock", str(tmp_path / "p.lock")]) == 2
    assert not root.exists() and not (tmp_path / "p.lock").exists() and api.requests == []


_LOCK_HOLDER_CHILD = """
import queue, socket, sys, threading
from pathlib import Path
lock_path = Path(sys.argv[1]).resolve()
def denied(*a, **k): raise AssertionError('child network forbidden')
socket.socket.connect = denied
from eval.s11.ledger import paid_lock
with paid_lock(lock_path=lock_path):
    print('READY', flush=True)
    q = queue.Queue()
    threading.Thread(target=lambda: q.put(sys.stdin.readline()), daemon=True).start()
    q.get(timeout=30)
"""


@contextmanager
def _holding_lock_child(lock_path: Path):
    proc = subprocess.Popen(
        [sys.executable, "-B", "-c", _LOCK_HOLDER_CHILD, str(lock_path)],
        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    ready = queue.Queue()
    reader = threading.Thread(target=lambda: ready.put(proc.stdout.readline()), daemon=True)
    reader.start()
    try:
        assert ready.get(timeout=30) == "READY\n"
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=30)
        reader.join(timeout=30)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            stream.close()


def test_refuses_when_paid_lock_held(tmp_path, monkeypatch):
    monkeypatch.delenv("REGCLAW_STUB", raising=False)
    api = FakeAzure()
    monkeypatch.setattr(ragas_inputs, "_make_judging_client", _factory(api))
    lock = tmp_path / "runs" / "paid.lock"
    root = tmp_path / "azure_canary"
    with _holding_lock_child(lock):
        rc = azure_canary.main(["--real", "--root", str(root), "--lock", str(lock)])
    assert rc == 3
    assert not root.exists() and api.requests == []


def test_write_once_folder_refused(tmp_path):
    folder = tmp_path / "azure_canary" / STAMP
    folder.mkdir(parents=True)
    api = FakeAzure()
    with pytest.raises(azure_canary.WriteOnceError):
        _run(tmp_path, api)
    assert api.requests == []
    assert list(folder.iterdir()) == []


def test_cli_has_no_test_hook(tmp_path):
    for hook in ("--allow-stub-for-test", "--client-factory", "--now"):
        with pytest.raises(SystemExit) as err:
            azure_canary.main(["--real", hook, "x", "--root", str(tmp_path / "c")])
        assert err.value.code == 2


# --------------------------------------------------------------------------- happy path and request shapes

def test_happy_path_json_usage_and_exit_0(tmp_path):
    code, doc, folder = _run(tmp_path, FakeAzure())
    assert code == 0 and doc["exit_code"] == 0
    assert folder == tmp_path / "azure_canary" / STAMP
    assert json.loads((folder / "azure_canary.json").read_text(encoding="utf-8")) == doc
    assert doc["schema"] == "s11-azure-canary-v1" and set(doc) == {"schema", "created_utc", "calls", "exit_code"}

    calls = doc["calls"]
    assert [c["name"] for c in calls] == CALL_NAMES
    assert all(set(c) == RECORD_KEYS for c in calls)
    assert [c["deployment"] for c in calls] == ["gpt-4.1-mini", "gpt-5-mini", "text-embedding-3-small"]
    assert [c["model_expected"] for c in calls] == [
        "gpt-4.1-mini-2025-04-14", "gpt-5-mini-2025-08-07", "text-embedding-3-small",
    ]
    assert [c["model_returned"] for c in calls] == [c["model_expected"] for c in calls]
    assert [c["http_status"] for c in calls] == [200, 200, 200]
    assert [c["finish_reason"] for c in calls] == ["stop", "stop", None]
    assert [c["tokens"] for c in calls] == [
        {"prompt": 7, "completion": 2, "total": 9},
        {"prompt": 13, "completion": 40, "total": 53},
        {"prompt": 11, "completion": 0, "total": 11},
    ]
    assert all(c["mismatch"] is False and c["attempts"] == 1 for c in calls)
    assert all(c["error_class"] is None and c["error_message"] is None for c in calls)
    assert all(isinstance(c["latency_s"], float) and c["latency_s"] >= 0 for c in calls)

    usage_rows = [json.loads(x) for x in (folder / "usage.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["deployment"] for r in usage_rows] == ["gpt-4.1-mini", "gpt-5-mini", "text-embedding-3-small"]
    assert [r["status_code"] for r in usage_rows] == [200, 200, 200]


def test_request_shapes(tmp_path):
    api = FakeAzure()
    _run(tmp_path, api)
    assert [r["path"] for r in api.requests] == [
        "/openai/v1/chat/completions", "/openai/v1/chat/completions", "/openai/v1/embeddings",
    ]
    primary, sensitivity, embedding = (r["body"] for r in api.requests)
    assert primary["model"] == "gpt-4.1-mini" and primary["max_tokens"] == 16
    assert "reasoning_effort" not in primary and "max_completion_tokens" not in primary
    assert primary["messages"] == [{"role": "user", "content": azure_canary.CANARY_CHAT_TEXT}]
    assert sensitivity["model"] == "gpt-5-mini"
    assert sensitivity["reasoning_effort"] == "low" and sensitivity["max_completion_tokens"] == 256
    assert "max_tokens" not in sensitivity
    assert embedding["model"] == "text-embedding-3-small"
    assert embedding["input"] == azure_canary.CANARY_EMBED_TEXT


def test_expected_strings_come_from_judging_config(tmp_path, monkeypatch):
    invented = "gpt-4.1-mini-zz-invented"
    monkeypatch.setitem(
        ragas_inputs.JUDGE_CONFIGS, "primary", ragas_inputs.JudgeConfig("primary", "gpt-4.1-mini", invented)
    )
    code, doc, _ = _run(tmp_path, FakeAzure())
    primary = _calls_by_name(doc)["primary"]
    assert primary["model_expected"] == invented == primary["model_returned"]
    assert azure_canary.match_label(primary) == "yes" and code == 0


# --------------------------------------------------------------------------- mismatch, wrapped mismatch, 401

def test_gpt5_mismatch_recorded_not_raised(tmp_path, capsys):
    drift = "gpt-5-mini-2026-01-01"
    code, doc, folder = _run(tmp_path, FakeAzure(models={"gpt-5-mini": drift}))
    assert code == 1 == doc["exit_code"]
    by = _calls_by_name(doc)
    sens = by["sensitivity"]
    assert sens["mismatch"] is True and sens["error_class"] == "ExpectedModelMismatchError"
    assert sens["model_expected"] == "gpt-5-mini-2025-08-07" and sens["model_returned"] == drift
    assert sens["http_status"] == 200 and sens["finish_reason"] is None and sens["attempts"] == 1
    assert sens["tokens"] == {"prompt": 13, "completion": 40, "total": 53}
    assert len(sens["error_message"]) <= 300
    assert azure_canary.match_label(by["embedding"]) == "yes"  # the next call still ran
    assert azure_canary.match_label(by["primary"]) == "yes"
    for line in azure_canary.summary_lines(doc):
        print(line)
    lines = capsys.readouterr().out.splitlines()
    assert lines[1] == f"sensitivity status=200 expected=gpt-5-mini-2025-08-07 returned={drift} match=no tokens=53"


def _mismatch():
    return ExpectedModelMismatchError(
        deployment="gpt-5-mini", expected_model="expected-x", observed_model="observed-y", lane="judge"
    )


def test_find_version_error_unwraps_cause_context_and_attempts():
    inner = _mismatch()
    try:
        try:
            raise inner
        except ExpectedModelMismatchError as exc:
            raise RuntimeError("outer") from exc
    except RuntimeError as outer:
        assert azure_canary.find_version_error(outer) is inner

    inner2 = _mismatch()
    try:
        try:
            raise inner2
        except ExpectedModelMismatchError:
            raise ValueError("context only")
    except ValueError as outer2:
        assert azure_canary.find_version_error(outer2) is inner2

    inner3 = _mismatch()
    holder = RuntimeError("retries exhausted")
    holder.failed_attempts = [NS(exception=ValueError("first")), NS(exception=inner3)]
    assert azure_canary.find_version_error(holder) is inner3
    assert azure_canary.find_version_error(RuntimeError("plain")) is None


def test_http_401_recorded_without_key_or_headers(tmp_path, capsys):
    code, doc, folder = _run(tmp_path, FakeAzure(error_status=401, error_deployment="gpt-4.1-mini"))
    assert code == 1
    primary = _calls_by_name(doc)["primary"]
    assert primary["http_status"] == 401 and primary["error_class"] == "AuthenticationError"
    assert primary["model_returned"] is None and primary["mismatch"] is False
    assert primary["tokens"] is None and primary["attempts"] == 1 and primary["finish_reason"] is None
    assert "[redacted]" in primary["error_message"] and len(primary["error_message"]) <= 300
    assert azure_canary.match_label(primary) == "-"
    assert [c["http_status"] for c in doc["calls"][1:]] == [200, 200]
    for line in azure_canary.summary_lines(doc):
        print(line)
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "primary status=401 expected=gpt-4.1-mini-2025-04-14 returned=- match=- tokens=-"
    for text in (
        out,
        (folder / "azure_canary.json").read_text(encoding="utf-8"),
        (folder / "usage.jsonl").read_text(encoding="utf-8"),
    ):
        assert FAKE_KEY not in text and HEADER_MARKER not in text
        assert "x-canary-marker" not in text.lower() and "api-key" not in text.lower()


def test_scrub_replaces_secret_then_cuts():
    text = "a" * 295 + FAKE_KEY
    out = azure_canary.scrub(text, (FAKE_KEY,))
    assert FAKE_KEY not in out and len(out) == 300 and out == "a" * 295 + "[reda"
    assert azure_canary.scrub("plain", ("",)) == "plain"


# --------------------------------------------------------------------------- CLI stdout through the real default factory

def test_main_stdout_lines_and_no_leak(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("REGCLAW_STUB", raising=False)
    api = FakeAzure()
    monkeypatch.setattr(ragas_inputs, "_make_judging_client", _factory(api))
    root = tmp_path / "azure_canary"
    rc = azure_canary.main(["--real", "--root", str(root), "--lock", str(tmp_path / "p.lock")])
    assert rc == 0 and len(api.requests) == 3
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert [LINE_RE.match(x).group(1) for x in lines] == CALL_NAMES
    assert all(LINE_RE.match(x).group(3) == "yes" for x in lines)
    (folder,) = list(root.iterdir())
    assert "azure_canary.json" in captured.err and "azure_canary.json" not in captured.out
    for text in (
        captured.out,
        (folder / "azure_canary.json").read_text(encoding="utf-8"),
        (folder / "usage.jsonl").read_text(encoding="utf-8"),
    ):
        assert_no_source_words(text, DISTINCT_WORDS)
        assert FAKE_KEY not in text
