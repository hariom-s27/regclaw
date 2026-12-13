"""Offline tests for the S11b3 canary (V2-09, P-01..P-07). Fakes only: the real Anthropic SDK over an
httpx2.MockTransport (routes by path and model), a fake litellm module for the tree call, invented texts from
eval.s11.canary. Refusals (stub set, no --real, lock held), exit-code rule, write-once folder, text-free
canary.json, and the D12a equality of the navigator request. No network (netguard on); files in tmp_path."""
from contextlib import contextmanager
import copy
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
from types import ModuleType, SimpleNamespace as NS

import anthropic
import httpx2
import pytest

import _netguard
from _s11_leakcheck import assert_no_source_words
from eval.s11 import canary
from eval.s11 import precount
import pi_agent
from pi_common import Settings

ROOT = Path(__file__).resolve().parents[1]
FAKE_KEY = "sk-ant-canary-fake-key-0000-not-real"
HEADER_MARKER = "Hdrmarkzzq9"
DISTINCT_WORDS = ["Brastovian", "Plimsoll", "Tarnwick", "Orrely", "grevin", "quorns", "Spindles", "Handbook"]
FIXED_NOW = datetime(2026, 12, 14, 10, 15, 0, tzinfo=timezone.utc)
STAMP = "20261214T101500Z"
CALL_NAMES = ["tree_continuation", "haiku_verifier", "navigator_first_turn", "count_tokens_wd", "count_tokens_pi"]
CALL_KEYS = {
    "name", "lane", "model_requested", "model_returned", "http_status", "stop_reason", "input_tokens",
    "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "thinking_tokens", "cost_usd",
    "attempts", "ratelimit", "error_class", "error_message",
}
RL_HEADERS = {
    "anthropic-ratelimit-requests-limit": "50",
    "anthropic-ratelimit-requests-remaining": "49",
    "anthropic-ratelimit-input-tokens-limit": "30000",
    "anthropic-ratelimit-input-tokens-remaining": "29000",
    "anthropic-ratelimit-output-tokens-limit": "8000",
    "anthropic-ratelimit-output-tokens-remaining": "7999",
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    _netguard.block_network(monkeypatch, "s11b3 canary tests forbid network")


def _msg(model, stop_reason, content, inp=40, out=12):
    return {
        "id": "msg_c1", "type": "message", "role": "assistant", "model": model, "stop_reason": stop_reason,
        "stop_sequence": None, "content": content, "usage": {"input_tokens": inp, "output_tokens": out},
    }


class FakeAPI:
    """MockTransport handler for the SDK lane; records requests (path, body, headers)."""

    def __init__(self, *, nav_stop="tool_use", verifier_stop="tool_use", verifier_status=200, nav_status=200,
                 count_status=200):
        self.requests = []
        self.nav_stop = nav_stop
        self.verifier_stop = verifier_stop
        self.verifier_status = verifier_status
        self.nav_status = nav_status
        self.count_status = count_status

    @staticmethod
    def _error(status):
        return httpx2.Response(
            status,
            json={"type": "error", "error": {"type": "invalid_request_error", "message": "Gorvel spindle mismatch"}},
            headers={"x-canary-marker": HEADER_MARKER, **RL_HEADERS},
        )

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content.decode("utf-8"))
        self.requests.append({"path": request.url.path, "body": body, "headers": dict(request.headers)})
        if request.url.path.endswith("/count_tokens"):
            if self.count_status != 200:
                return self._error(self.count_status)
            return httpx2.Response(200, json={"input_tokens": 321}, headers=RL_HEADERS)
        if body["model"] == "claude-haiku-5-5":
            if self.verifier_status != 200:
                return self._error(self.verifier_status)
            verdicts = [{"claim_id": i, "verdict": "supported", "evidence": "", "reason": "ok"} for i in (1, 2)]
            content = [{"type": "tool_use", "id": "toolu_v", "name": "report_verdicts", "input": {"verdicts": verdicts}}]
            return httpx2.Response(200, json=_msg("claude-haiku-5-5-20261101", self.verifier_stop, content), headers=RL_HEADERS)
        if self.nav_status != 200:
            return self._error(self.nav_status)
        content = [{"type": "tool_use", "id": "toolu_n", "name": "get_node", "input": {"node_id": "0000"}}]
        return httpx2.Response(200, json=_msg("claude-sonnet-5-5-20261101", self.nav_stop, content), headers=RL_HEADERS)


def _fake_litellm(finish_reason="stop"):
    fake = ModuleType("litellm")
    fake.callbacks = []
    fake.acompletion = None
    fake.calls = []

    def completion(**kw):
        fake.calls.append(copy.deepcopy(kw))
        resp = NS(
            model="claude-sonnet-5-5-20261101",
            usage=NS(prompt_tokens=40, completion_tokens=12),
            choices=[NS(finish_reason=finish_reason, message=NS(content="[]"))],
        )
        resp._hidden_params = {"additional_headers": {f"llm_provider-{k}": v for k, v in RL_HEADERS.items()}}
        return resp

    fake.completion = completion
    return fake


def _run(tmp_path, api, fake_litellm, now=FIXED_NOW):
    def sdk_factory(timeout_s):
        # As our code builds it (pi_agent.py:697/:716): max_retries=0, float timeout; test key + mock transport.
        return anthropic.Anthropic(
            api_key=FAKE_KEY, max_retries=0, timeout=timeout_s,
            http_client=httpx2.Client(transport=httpx2.MockTransport(api)),
        )

    return canary.run_canary(
        real=False,
        root=tmp_path / "canary",
        ledger_path=tmp_path / "ledger.jsonl",
        usage_log_path=tmp_path / "usage.jsonl",
        lock_path=tmp_path / "paid.lock",
        sdk_factory=sdk_factory,
        litellm_module=fake_litellm,
        now_fn=lambda: now,
        allow_stub_for_test=True,
    )


# --------------------------------------------------------------------------- refusals

def test_refuses_when_stub_set(tmp_path, monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    root = tmp_path / "canary"
    rc = canary.main(["--real", "--root", str(root), "--ledger", str(tmp_path / "l.jsonl"),
                      "--usage-log", str(tmp_path / "u.jsonl"), "--lock", str(tmp_path / "p.lock")])
    assert rc == 2
    assert not root.exists() and not (tmp_path / "p.lock").exists()


def test_refuses_without_real(tmp_path, monkeypatch):
    monkeypatch.delenv("REGCLAW_STUB", raising=False)
    root = tmp_path / "canary"
    rc = canary.main(["--root", str(root), "--lock", str(tmp_path / "p.lock")])
    assert rc == 2
    assert not root.exists()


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
    lock = tmp_path / "runs" / "paid.lock"
    root = tmp_path / "canary"
    with _holding_lock_child(lock):
        rc = canary.main(["--real", "--root", str(root), "--ledger", str(tmp_path / "l.jsonl"),
                          "--usage-log", str(tmp_path / "u.jsonl"), "--lock", str(lock)])
    assert rc == 3
    assert not root.exists()


def test_cli_has_no_test_hook(tmp_path):
    for hook in ("--allow-stub-for-test", "--sdk-factory", "--now"):
        with pytest.raises(SystemExit) as err:
            canary.main(["--real", hook, "x", "--root", str(tmp_path / "c")])
        assert err.value.code == 2


# --------------------------------------------------------------------------- happy path

def test_happy_path_requests_json_and_exit_0(tmp_path, capsys):
    api = FakeAPI()
    fake = _fake_litellm()
    code, doc, folder = _run(tmp_path, api, fake)
    assert code == 0 and doc["exit_code"] == 0
    assert folder == tmp_path / "canary" / STAMP
    saved_text = (folder / "canary.json").read_text(encoding="utf-8")
    assert json.loads(saved_text) == doc

    calls = doc["calls"]
    assert [c["name"] for c in calls] == CALL_NAMES
    assert all(set(c) == CALL_KEYS for c in calls)
    assert [c["model_requested"] for c in calls] == [
        "anthropic/claude-sonnet-5-5", "claude-haiku-5-5", "claude-sonnet-5-5", "claude-sonnet-5-5", "claude-sonnet-5-5",
    ]
    assert [c["http_status"] for c in calls] == [200] * 5
    assert [c["stop_reason"] for c in calls] == ["stop", "tool_use", "tool_use", None, None]
    assert [c["model_returned"] for c in calls[:3]] == [
        "claude-sonnet-5-5-20261101", "claude-haiku-5-5-20261101", "claude-sonnet-5-5-20261101",
    ]
    assert calls[3]["input_tokens"] == calls[4]["input_tokens"] == 321
    assert all(c["error_class"] is None and c["attempts"] == 1 for c in calls)
    assert all(c["ratelimit"]["ratelimit_requests_limit"] == 50 for c in calls)
    assert all(c["ratelimit"]["ratelimit_output_tokens_limit"] == 8000 for c in calls)
    assert calls[3]["cost_usd"] == calls[4]["cost_usd"] == "0"
    assert Decimal(doc["total_cost_usd"]) == sum(Decimal(c["cost_usd"]) for c in calls) > 0
    s = doc["settings"]
    assert (s["tree_max_tokens"], s["verifier_max_tokens"], s["agent_max_tokens"]) == (32000, 16000, 32000)
    assert (s["tree_timeout_s"], s["effort"], s["max_concurrency"]) == (1200, "medium", 4)

    # (a) tree lane: continuation shape, 32000, timeout forced to 1200 by the wrapper
    (tree_kw,) = fake.calls
    assert [m["role"] for m in tree_kw["messages"]] == ["user", "assistant", "user"]
    assert tree_kw["max_tokens"] == 32000 and tree_kw["timeout"] == 1200
    assert tree_kw["model"] == "anthropic/claude-sonnet-5-5"
    assert tree_kw["drop_params"] is True and tree_kw["max_retries"] == 0

    # (b)-(d) SDK lane requests
    posts = [r for r in api.requests if r["path"] == "/v1/messages"]
    counts = [r for r in api.requests if r["path"] == "/v1/messages/count_tokens"]
    assert len(posts) == 2 and len(counts) == 2
    verifier = next(r["body"] for r in posts if r["body"]["model"] == "claude-haiku-5-5")
    assert verifier["max_tokens"] == 16000
    assert verifier["tool_choice"] == {"type": "tool", "name": "report_verdicts"}
    assert verifier["output_config"] == {"effort": "medium"}
    nav = next(r["body"] for r in posts if r["body"]["model"] == "claude-sonnet-5-5")
    assert nav["max_tokens"] == 32000 and len(nav["tools"]) == 3
    assert nav["tool_choice"] == {"type": "auto"} and nav["output_config"] == {"effort": "medium"}
    assert [m["role"] for m in nav["messages"]] == ["user"]  # one turn, no tool execution
    assert "tools" not in counts[0]["body"] and len(counts[1]["body"]["tools"]) == 3

    # printed summary: exact formats, no text
    for line in canary.summary_lines(doc):
        print(line)
    out = capsys.readouterr().out
    lines = out.splitlines()
    call_re = re.compile(
        r"^(\w+) status=(\d+|-) stop_reason=(\S+) model=(\S+) input_tokens=\d+ output_tokens=\d+ cost_usd=\S+$"
    )
    assert [call_re.match(x).group(1) for x in lines[:5]] == CALL_NAMES
    assert lines[5:] == [
        f"ratelimit {n} requests_limit=50 input_tokens_limit=30000 output_tokens_limit=8000" for n in CALL_NAMES
    ]
    for text in (saved_text, out):
        assert_no_source_words(text, DISTINCT_WORDS)
        assert FAKE_KEY not in text


# --------------------------------------------------------------------------- exit-code rule, errors, write-once

@pytest.mark.parametrize(
    "api_kwargs,finish,expected",
    [
        ({"nav_stop": "max_tokens"}, "stop", 1),
        ({"nav_stop": "refusal"}, "stop", 1),
        ({}, "length", 1),
        ({}, "content_filter", 1),
        ({"verifier_status": 400}, "stop", 1),
        ({"verifier_stop": "max_tokens"}, "stop", 1),
        ({"count_status": 400}, "stop", 0),
    ],
    ids=["nav_max_tokens", "nav_refusal", "tree_length", "tree_content_filter", "verifier_http_400",
         "verifier_max_tokens", "count_tokens_400_only"],
)
def test_exit_code_rule(tmp_path, api_kwargs, finish, expected):
    code, doc, folder = _run(tmp_path, FakeAPI(**api_kwargs), _fake_litellm(finish))
    assert code == expected == doc["exit_code"]
    assert (folder / "canary.json").is_file()
    assert [c["name"] for c in doc["calls"]] == CALL_NAMES  # later calls still ran


def test_error_path_keeps_message_without_key_or_header_values(tmp_path, capsys):
    code, doc, folder = _run(tmp_path, FakeAPI(nav_status=400), _fake_litellm())
    assert code == 1
    nav = doc["calls"][2]
    assert nav["http_status"] == 400 and nav["error_class"] == "BadRequestError"
    assert "Gorvel spindle mismatch" in nav["error_message"] and len(nav["error_message"]) <= 300
    saved_text = (folder / "canary.json").read_text(encoding="utf-8")
    for line in canary.summary_lines(doc):
        print(line)
    out = capsys.readouterr().out
    for text in (saved_text, out):
        assert FAKE_KEY not in text
        assert HEADER_MARKER not in text
        assert "x-api-key" not in text.lower()


def test_write_once_folder_refused(tmp_path):
    (tmp_path / "canary" / STAMP).mkdir(parents=True)
    api = FakeAPI()
    fake = _fake_litellm()
    with pytest.raises(canary.WriteOnceError):
        _run(tmp_path, api, fake)
    assert api.requests == [] and fake.calls == []
    assert list((tmp_path / "canary" / STAMP).iterdir()) == []


# --------------------------------------------------------------------------- D12a equality (P-01)

def test_navigator_request_equals_run_agent_first_turn_and_precount(tmp_path, monkeypatch):
    monkeypatch.setattr(pi_agent, "load_answer_rules", lambda *a, **k: canary.CANARY_RULES_TEXT)
    s = Settings(answer_effort="medium")
    structure = copy.deepcopy(list(canary.CANARY_OUTLINE))
    captured = []

    def create(**kw):
        captured.append(copy.deepcopy(kw))
        return NS(
            stop_reason="end_turn", model="claude-sonnet-5-5", content=[NS(type="text", text="Done.")],
            usage=NS(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0),
        )

    sess = pi_agent.Session(rec=canary.CANARY_REC, tree={"structure": structure}, nodes={}, s=s)
    answer, _, _ = pi_agent.run_agent(NS(messages=NS(create=create)), sess, canary.CANARY_QUESTION)
    assert answer == "Done." and len(captured) == 1

    expected = canary.build_navigator_first_turn_request(
        canary.CANARY_REC, structure, canary.CANARY_QUESTION, s, rules_text=canary.CANARY_RULES_TEXT
    )
    assert captured[0] == expected

    tree_path = tmp_path / "tree.json"
    tree_path.write_text(
        json.dumps({"doc_description": canary.CANARY_REC.doc_description, "structure": structure}), encoding="utf-8"
    )
    pre = precount.build_pi_first_precount_request(
        tree_path, canary.CANARY_QUESTION, s=s, title=canary.CANARY_REC.title,
        version=canary.CANARY_REC.version, page_count_val=canary.CANARY_REC.page_count,
    )
    trimmed = {k: v for k, v in expected.items() if k not in ("max_tokens", "timeout")}
    assert pre == trimmed
