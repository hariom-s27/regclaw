"""Offline tests for S11G-7a: gpt-oss-120b MD_JSON judge mode, known-answer probe v2, failed-attempt logging,
reasoning_tokens logging, and instructor_mode provenance. Fakes only (httpx.MockTransport), invented text only,
files only in tmp_path, network blocked, zero waits.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import json

import httpx
import pytest

from eval.s11 import s11g_canary as sc
from eval.s11.ledger import USAGE_FIELDS, UsageLogger
from tests._netguard import block_network
from tests.test_s11g_azure_messages import FAKE_ENDPOINT, FAKE_KEY, Server, err, ok, rows

import pi_client
import pi_common

FIXED_NOW = datetime(2026, 12, 30, 15, 0, 0, tzinfo=timezone.utc)
OSS_MODEL = "gpt-oss-120b"
MINI_MODEL = "gpt-4.1-mini-2025-04-14"
K1_STMT = "The Vexmor plinth is polished with dravel wax."
K2_STMT = "The gate of the Quindle yard was painted green by Orrin Tasp in one afternoon."


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", FAKE_ENDPOINT)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    block_network(monkeypatch, "s11g judge probe fix tests forbid network")


async def _no_sleep(_delay: float) -> None:
    return None


def _judging_factory(server):
    def factory(usage, guard):
        return pi_client.build_guarded_async_openai(
            base_url=pi_common.azure_v1_base_url(FAKE_ENDPOINT),
            api_key=FAKE_KEY,
            timeout=180.0,
            usage_log=usage,
            guard=guard,
            inner_transport=httpx.MockTransport(server),
            judging_usage=True,
            sleep_fn=_no_sleep,
        )

    return factory


def _scripted_replies(*, model=OSS_MODEL, k1_prefix="", k1_suffix="", k2_prefix="", k2_suffix="",
                      k1_verdicts=(1,), k2_verdicts=(0,), completions=(40, 40, 40, 40),
                      reasonings=(None, None, None, None)):
    k1_stmts = [f"Vexmor fact {i}." for i in range(len(k1_verdicts))] if len(k1_verdicts) > 1 else [K1_STMT]
    k2_stmts = [f"Quindle claim {i}." for i in range(len(k2_verdicts))] if len(k2_verdicts) > 1 else [K2_STMT]
    payloads = [
        json.dumps({"statements": k1_stmts}),
        json.dumps({"statements": [{"statement": s, "reason": "invented", "verdict": v}
                                   for s, v in zip(k1_stmts, k1_verdicts)]}),
        json.dumps({"statements": k2_stmts}),
        json.dumps({"statements": [{"statement": s, "reason": "invented", "verdict": v}
                                   for s, v in zip(k2_stmts, k2_verdicts)]}),
    ]
    prefixes = (k1_prefix, k1_prefix, k2_prefix, k2_prefix)
    suffixes = (k1_suffix, k1_suffix, k2_suffix, k2_suffix)
    return [
        ok(f"{pre}{body}{suf}", model=model, prompt=300, completion=comp, reasoning=reas)
        for pre, body, suf, comp, reas in zip(prefixes, payloads, suffixes, completions, reasonings)
    ]


def _reply_with_reasoning_extra(content: str, *, model=OSS_MODEL, prompt=100, completion=50,
                                reasoning=7, finish="stop", reasoning_content="hidden chain vexmor"):
    data = ok(content, finish=finish, model=model, prompt=prompt, completion=completion, reasoning=reasoning).json()
    data["choices"][0]["message"]["reasoning_content"] = reasoning_content
    return httpx.Response(200, json=data)


def _reply_without_usage(content: str, *, model=OSS_MODEL):
    data = ok(content, model=model, prompt=100, completion=40).json()
    data.pop("usage", None)
    return httpx.Response(200, json=data)


def _reply_without_model(content: str):
    data = ok(content, model=OSS_MODEL, prompt=100, completion=40).json()
    data.pop("model", None)
    return httpx.Response(200, json=data)


def _run_probe(tmp_path, server, *, probe_judge="gpt-oss-120b"):
    pytest.importorskip("ragas")
    pytest.importorskip("instructor")
    return sc.run_judge_probe(
        real=False,
        probe_judge=probe_judge,
        root=tmp_path / "probe",
        lock_path=tmp_path / "paid.lock",
        judging_client_factory=_judging_factory(server),
        now_fn=lambda: FIXED_NOW,
        allow_stub_for_test=True,
    )


def _require_ragas_instructor():
    ragas = pytest.importorskip("ragas")
    instructor = pytest.importorskip("instructor")
    from eval.s11 import ragas_inputs

    return ragas, instructor, ragas_inputs


def test_p1_build_metrics_mode_dispatch(tmp_path, monkeypatch):
    _, instructor, ragas_inputs = _require_ragas_instructor()
    from ragas.embeddings.base import BaseRagasEmbedding
    from ragas.llms.base import InstructorBaseRagasLLM, InstructorLLM

    assert ragas_inputs.JUDGE_INSTRUCTOR_MODES == {"gpt-oss-120b": "MD_JSON"}

    class _DummyLLM(InstructorBaseRagasLLM):
        def generate(self, prompt, response_model):
            raise AssertionError("not called")

        async def agenerate(self, prompt, response_model):
            raise AssertionError("not called")

    class _DummyEmb(BaseRagasEmbedding):
        def embed_text(self, text, **kwargs):
            return [1.0]

        async def aembed_text(self, text, **kwargs):
            return [1.0]

    monkeypatch.setattr(ragas_inputs, "embedding_factory", lambda *a, **kw: _DummyEmb())

    client = pi_client.build_guarded_async_openai(
        base_url=pi_common.azure_v1_base_url(FAKE_ENDPOINT),
        api_key=FAKE_KEY,
        timeout=180.0,
        usage_log=ragas_inputs._JudgingUsageLog(tmp_path / "usage.jsonl"),
        inner_transport=httpx.MockTransport(lambda req: httpx.Response(500)),
        judging_usage=True,
        sleep_fn=_no_sleep,
    )
    try:
        metrics_map, _ = ragas_inputs.build_s11_ragas_metrics("gpt-oss-120b", client=client)
        llm = metrics_map["faithfulness"][0].llm
        assert isinstance(llm, InstructorLLM)
        assert llm.client.__class__.__name__ == "AsyncInstructor"
        assert llm.client.mode == instructor.Mode.MD_JSON
        assert llm.client.client is client
        assert llm.model == "gpt-oss-120b" and llm.provider == "openai"
        assert llm.cache is None and llm.is_async is True
        assert llm.model_args == {"temperature": 0.01, "top_p": 0.1, "max_tokens": 8192}
    finally:
        asyncio.run(client.close())

    seen_calls = []
    monkeypatch.setattr(ragas_inputs, "llm_factory", lambda model, **kw: seen_calls.append((model, kw)) or _DummyLLM())
    sentinel = object()
    ragas_inputs.build_s11_ragas_metrics("gpt-4.1-mini", client=sentinel)
    ragas_inputs.build_s11_ragas_metrics("gpt-5-mini", client=sentinel)
    assert seen_calls == [
        ("gpt-4.1-mini", {"client": sentinel, "cache": None, "max_tokens": 8192}),
        ("gpt-5-mini", {"client": sentinel, "cache": None, "max_tokens": 8192, "reasoning_effort": "low"}),
    ]


def test_p2_request_body_md_json_vs_json(tmp_path):
    oss_server = Server(*_scripted_replies(model=OSS_MODEL))
    code_oss, _, _ = _run_probe(tmp_path / "oss", oss_server, probe_judge="gpt-oss-120b")
    assert code_oss == 0 and len(oss_server.bodies) == 4
    for body in oss_server.bodies:
        assert "response_format" not in body
        assert (body["max_tokens"], body["temperature"], body["top_p"]) == (8192, 0.01, 0.1)
        assert body["messages"][-1]["role"] == "user"
        assert "```json" in body["messages"][-1]["content"]

    mini_server = Server(*_scripted_replies(model=MINI_MODEL))
    code_mini, _, _ = _run_probe(tmp_path / "mini", mini_server, probe_judge="gpt-4.1-mini")
    assert code_mini == 0 and len(mini_server.bodies) == 4
    for body in mini_server.bodies:
        assert body["response_format"] == {"type": "json_object"}
        assert (body["max_tokens"], body["temperature"], body["top_p"]) == (8192, 0.01, 0.1)


def test_p3_md_json_parses_preamble_before_codeblock(tmp_path):
    server = Server(*_scripted_replies(k1_prefix="final\n```json\n", k1_suffix="\n```"))
    code, doc, _ = _run_probe(tmp_path, server)
    k1 = doc["rows"][0]
    assert code == 0 and (k1["score"], k1["score_finite"], k1["pass"]) == (1.0, True, True)


def test_p4_md_json_parses_bare_json(tmp_path):
    server = Server(*_scripted_replies())
    code, doc, _ = _run_probe(tmp_path, server)
    k1, k2 = doc["rows"]
    assert code == 0
    assert (k1["score"], k1["score_finite"], k1["pass"]) == (1.0, True, True)
    assert (k2["score"], k2["score_finite"], k2["pass"]) == (0.0, True, True)


def test_p5_bad_json_saves_full_failed_attempts_and_caps_printed_line(tmp_path):
    bad_reply = "x" * 320 + ' {"final{": 0}'
    reasoning_text = "hidden chain of thought vexmor"
    replies = [
        _reply_with_reasoning_extra(bad_reply, reasoning_content=reasoning_text)
        for _ in range(8)   # AsyncInstructor.create default max_retries=3 -> 4 attempts per row
    ]
    server = Server(*replies)
    code, doc, folder = _run_probe(tmp_path, server)
    assert code == 1 and len(server.requests) == 8
    raw_file = (folder / "judge_probe.json").read_text(encoding="utf-8")
    assert reasoning_text not in raw_file
    for row in doc["rows"]:
        assert row["error_class"] == "InstructorRetryException"
        assert row["score_finite"] is False and row["pass"] is False
        attempts = row["failed_attempts"]
        assert [a["try"] for a in attempts] == [1, 2, 3, 4]
        for att in attempts:
            assert att["error_class"] == "ValidationError"
            assert att["reply_text"] == bad_reply and len(att["reply_text"]) > 300
            assert att["finish_reason"] == "stop"
            assert att["reasoning_field_chars"] == {"reasoning_content": len(reasoning_text)}
            assert att["completion_tokens"] == 50 and att["reasoning_tokens"] == 7
    (line,) = sc.probe_summary_lines(doc)
    assert bad_reply not in line and "final{" not in line and ("x" * 20) not in line
    assert reasoning_text not in line
    assert "K1 pass=no score_finite=no" in line and "K2 pass=no score_finite=no" in line
    err_part = line.split("error=")[1].split(" ")[0]
    assert err_part == "InstructorRetryException" and len(err_part) <= 300


def test_p5b_length_finish_reason_records_incomplete_output(tmp_path):
    k2_valid = _scripted_replies()[2:]
    server = Server(
        ok("partial vexmor", finish="length", model=OSS_MODEL, prompt=100, completion=8192),
        *k2_valid,
    )
    code, doc, _ = _run_probe(tmp_path, server)
    assert code == 1 and len(server.requests) == 3
    k1, k2 = doc["rows"]
    assert k1["error_class"] == "IncompleteOutputException"
    assert k1["failed_attempts"] == [{
        "try": 1,
        "error_class": "IncompleteOutputException",
        "reply_text": "partial vexmor",
        "finish_reason": "length",
        "reasoning_field_chars": None,
        "completion_tokens": 8192,
        "reasoning_tokens": None,
    }]
    assert (k2["score"], k2["pass"]) == (0.0, True)


def test_p5c_parse_failures_then_http_500_aligns_200_usage_rows(tmp_path):
    k2_valid = _scripted_replies()[2:]
    server = Server(
        ok('final\n{"final{": 0}', model=OSS_MODEL, prompt=100, completion=51, reasoning=3),
        ok('final\n{"final{": 1}', model=OSS_MODEL, prompt=100, completion=73, reasoning=9),
        err(500), err(500), err(500),
        *k2_valid,
    )
    code, doc, _ = _run_probe(tmp_path, server)
    assert code == 1 and len(server.requests) == 7
    k1, k2 = doc["rows"]
    assert k1["http_status_codes"] == [200, 200, 500, 500, 500]
    # _probe_error unwraps InstructorRetryException.__cause__ to openai.APIError (InternalServerError).
    assert k1["error_class"] == "InternalServerError"
    assert k1["failed_attempts"] == [
        {
            "try": 1,
            "error_class": "ValidationError",
            "reply_text": 'final\n{"final{": 0}',
            "finish_reason": "stop",
            "reasoning_field_chars": None,
            "completion_tokens": 51,
            "reasoning_tokens": 3,
        },
        {
            "try": 2,
            "error_class": "ValidationError",
            "reply_text": 'final\n{"final{": 1}',
            "finish_reason": "stop",
            "reasoning_field_chars": None,
            "completion_tokens": 73,
            "reasoning_tokens": 9,
        },
    ]
    assert (k2["score"], k2["error_class"], k2["pass"]) == (0.0, None, True)


def test_p6_happy_path_both_rows_and_summary_hides_scores(tmp_path):
    server = Server(*_scripted_replies())
    code, doc, folder = _run_probe(tmp_path, server)
    assert code == 0 and doc["exit_code"] == 0
    k1, k2 = doc["rows"]
    assert (k1["id"], k1["score"], k1["score_finite"], k1["pass"]) == ("K1", 1.0, True, True)
    assert (k2["id"], k2["score"], k2["score_finite"], k2["pass"]) == ("K2", 0.0, True, True)
    saved = json.loads((folder / "judge_probe.json").read_text(encoding="utf-8"))
    assert saved["rows"][0]["score"] == 1.0 and saved["rows"][1]["score"] == 0.0
    (line,) = sc.probe_summary_lines(doc)
    parts = line.split()
    keys = {p.split("=", 1)[0] for p in parts if "=" in p}
    assert "score" not in keys and "value" not in keys
    k1_idx, k2_idx = parts.index("K1"), parts.index("K2")
    assert parts[k1_idx:k1_idx + 3] == ["K1", "pass=yes", "score_finite=yes"]
    assert parts[k2_idx:k2_idx + 3] == ["K2", "pass=yes", "score_finite=yes"]
    assert "K1 pass=yes score_finite=yes" in line and "K2 pass=yes score_finite=yes" in line
    assert "1.0" not in line and "score=" not in line


@pytest.mark.parametrize("case", [
    "k1_below_0_8",
    "k2_above_0_2",
    "completion_8192",
    "wrong_model_mid_run",
    "wrong_model_all_calls",
    "missing_completion_tokens",
    "missing_returned_model",
    "http_500_on_k1",
])
def test_p7_exit_code_failures(tmp_path, case):
    if case == "k1_below_0_8":
        server = Server(*_scripted_replies(k1_verdicts=(1, 1, 1, 0, 0)))
    elif case == "k2_above_0_2":
        server = Server(*_scripted_replies(k2_verdicts=(1, 1, 0, 0, 0)))
    elif case == "completion_8192":
        server = Server(*_scripted_replies(completions=(8192, 40, 40, 40)))
    elif case == "wrong_model_mid_run":
        r = _scripted_replies()
        r[1] = ok(json.dumps({"statements": [{"statement": K1_STMT, "reason": "invented", "verdict": 1}]}),
                  model="other-model-2099", prompt=300, completion=40)
        server = Server(*r)
    elif case == "wrong_model_all_calls":
        server = Server(*_scripted_replies(model="other-model-2099"))
    elif case == "missing_completion_tokens":
        r = _scripted_replies()
        r[0] = _reply_without_usage(json.dumps({"statements": [K1_STMT]}))
        server = Server(*r)
    elif case == "missing_returned_model":
        r = _scripted_replies()
        r[0] = _reply_without_model(json.dumps({"statements": [K1_STMT]}))
        server = Server(*r)
    else:  # http_500_on_k1 (3 tries inside GuardedAsyncTransport with _no_sleep, then K2 still runs)
        server = Server(err(500), err(500), err(500), *_scripted_replies()[2:])

    code, doc, _ = _run_probe(tmp_path, server)
    k1, k2 = doc["rows"]
    assert code == 1 and doc["exit_code"] == 1
    if case == "k1_below_0_8":
        assert (k1["score"], k1["pass"], k1["error_class"]) == (0.6, False, None)
    elif case == "k2_above_0_2":
        assert (k2["score"], k2["pass"], k2["error_class"]) == (0.4, False, None)
    elif case == "completion_8192":
        assert (k1["pass"], k2["pass"], k1["error_class"]) == (True, True, None)
    elif case == "wrong_model_mid_run":
        assert k1["error_class"] == "ModelVersionChangedError"
        assert (k2["score"], k2["error_class"], k2["pass"]) == (0.0, None, True)
    elif case == "wrong_model_all_calls":
        assert (k1["score"], k2["score"], k1["error_class"], k2["error_class"]) == (1.0, 0.0, None, None)
    elif case in ("missing_completion_tokens", "missing_returned_model"):
        assert (k1["score"], k2["score"], k1["error_class"], k2["error_class"]) == (1.0, 0.0, None, None)
    else:
        assert k1["error_class"] == "InternalServerError"
        assert (k2["score"], k2["error_class"], k2["pass"]) == (0.0, None, True)


def test_p8_cli_probe_judge_refusals(tmp_path, monkeypatch):
    base = ["--root", str(tmp_path / "probe"), "--lock", str(tmp_path / "paid.lock")]
    assert sc.main(["--real", "--judge-probe", "--probe-judge", "gpt-oss-120b", *base]) == 2  # stub set
    monkeypatch.delenv("REGCLAW_STUB", raising=False)
    assert sc.main(["--real", "--judge-probe", *base]) == 2                                   # missing --probe-judge
    assert sc.main(["--real", "--probe-judge", "gpt-oss-120b", *base]) == 2                   # missing --judge-probe
    assert sc.main(["--judge-probe", "--probe-judge", "gpt-4.1-mini", *base]) == 2            # missing --real
    with pytest.raises(SystemExit) as bad:
        sc.main(["--real", "--judge-probe", "--probe-judge", "gpt-5-mini", *base])
    assert bad.value.code == 2
    assert not (tmp_path / "probe").exists()


def test_p9_probe_literals_bytes_and_sha256():
    expected = (
        (sc.PROBE_QUESTION, 40, "12e2a3aa570eaaf64747552b4482712a927a87695f50799623f7f619f4a714d7"),
        (sc.PROBE_ANSWER, 46, "ca28a01298c33cec60057a483fc4f3717b4cecf33d3b47e1584380a80c64575c"),
        (sc.PROBE_CONTEXT, 86, "e9a1a4f72864ed3ef39c975efbb74f8a62151ac7e46506aab91145bef48fde6c"),
        (sc.PROBE_K2_QUESTION, 41, "bd41c3f794536e9b03db7bf13fd0e99f8866854349a936b7e9d3871b9943501a"),
        (sc.PROBE_K2_ANSWER, 78, "e81f6e66b364fb182081a2994b1935755e2f4f2fe6fb870223f78ebe9b5ab4fd"),
    )
    for text, n_bytes, digest in expected:
        raw = text.encode("utf-8")
        assert len(raw) == n_bytes
        assert hashlib.sha256(raw).hexdigest() == digest


def test_p10_reasoning_tokens_usage_log_and_probe(tmp_path):
    server = Server(*_scripted_replies(reasonings=(17, None, None, None)))
    code, doc, folder = _run_probe(tmp_path / "probe", server)
    assert code == 0
    assert [r["reasoning_tokens"] for r in rows(folder / "usage.jsonl")] == [17, None, None, None]
    assert doc["rows"][0]["reasoning_tokens_per_call"] == [17, None]
    assert doc["rows"][1]["reasoning_tokens_per_call"] == [None, None]

    # Non-judging UsageLogger path stays strictly at the 27 fixed USAGE_FIELDS.
    plain_usage = tmp_path / "plain_usage.jsonl"
    client = pi_client.build_guarded_async_openai(
        base_url=pi_common.azure_v1_base_url(FAKE_ENDPOINT),
        api_key=FAKE_KEY,
        timeout=180.0,
        usage_log=UsageLogger(plain_usage),
        inner_transport=httpx.MockTransport(Server(ok("hi", model=MINI_MODEL, reasoning=17))),
        judging_usage=False,
        sleep_fn=_no_sleep,
    )

    async def _send():
        try:
            await client.chat.completions.create(model="gpt-4.1-mini", messages=[{"role": "user", "content": "hi"}])
        finally:
            await client.close()

    asyncio.run(_send())
    (plain_row,) = rows(plain_usage)
    assert tuple(plain_row.keys()) == USAGE_FIELDS


def test_p11_azure_key_never_leaks(tmp_path):
    leaked_content = "a" * 320 + FAKE_KEY
    replies = [ok(leaked_content, model=OSS_MODEL, prompt=100, completion=20) for _ in range(8)]
    server = Server(*replies)
    code, doc, folder = _run_probe(tmp_path, server)
    assert code == 1
    (line,) = sc.probe_summary_lines(doc)
    for blob in (
        (folder / "judge_probe.json").read_text(encoding="utf-8"),
        (folder / "usage.jsonl").read_text(encoding="utf-8"),
        line,
    ):
        assert FAKE_KEY not in blob
    saved_reply = doc["rows"][0]["failed_attempts"][0]["reply_text"]
    assert saved_reply == "a" * 320 + "[redacted]"


def test_p12_instructor_mode_recorded_in_probe_and_manifest(tmp_path):
    _, _, ragas_inputs = _require_ragas_instructor()

    # Probe file
    _, doc_oss, _ = _run_probe(tmp_path / "p_oss", Server(*_scripted_replies(model=OSS_MODEL)), probe_judge="gpt-oss-120b")
    _, doc_mini, _ = _run_probe(tmp_path / "p_mini", Server(*_scripted_replies(model=MINI_MODEL)), probe_judge="gpt-4.1-mini")
    assert doc_oss["instructor_mode"] == "MD_JSON"
    assert doc_mini["instructor_mode"] == "JSON"

    # Judging manifest written by _judge_attempt
    def _make_manifest_server(model_returned: str, *, wrap_md: bool):
        seen_bodies: list[dict] = []

        async def handle(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            if request.url.path.endswith("/embeddings"):
                raw_in = body.get("input", "")
                n_items = len(raw_in) if isinstance(raw_in, list) else 1
                return httpx.Response(200, json={
                    "object": "list",
                    "model": ragas_inputs.EMBEDDING_DEPLOYMENT,
                    "data": [{"object": "embedding", "index": i, "embedding": [1.0, 0.5]} for i in range(n_items)],
                    "usage": {"prompt_tokens": 5 * n_items, "total_tokens": 5 * n_items},
                })
            seen_bodies.append(body)
            sys_text = body["messages"][0]["content"]
            if '"noncommittal"' in sys_text:
                obj = {"question": "What is it polished with?", "noncommittal": 0}
            elif '"TP"' in sys_text:
                obj = {"TP": [{"statement": K1_STMT, "reason": "invented"}], "FP": [], "FN": []}
            elif '"verdict"' in sys_text:
                obj = {"statements": [{"statement": K1_STMT, "reason": "invented", "verdict": 1}]}
            else:
                obj = {"statements": [K1_STMT]}
            text = f"final\n```json\n{json.dumps(obj)}\n```" if wrap_md else json.dumps(obj)
            return ok(text, model=model_returned, prompt=100, completion=20)

        return handle, seen_bodies

    input_fields = {
        "user_input": sc.PROBE_QUESTION,
        "response": sc.PROBE_ANSWER,
        "retrieved_contexts": [sc.PROBE_CONTEXT],
        "reference": sc.PROBE_ANSWER,
    }
    input_row = {
        **input_fields,
        "run_id": "fake_r1",
        "system": "PI",
        "question_id": "k1",
        "input_sha256": ragas_inputs.compute_ragas_input_sha256(**input_fields),
    }
    provenance = {"excluded_by_reason": {}, "excluded_by_system": {}}

    for cfg, expected_mode, wrap_md in (
        (ragas_inputs.JudgeConfig("sensitivity", "gpt-oss-120b", "gpt-oss-120b"), "MD_JSON", True),
        (ragas_inputs.JudgeConfig("primary", "gpt-4.1-mini", MINI_MODEL), "JSON", False),
    ):
        handler, bodies = _make_manifest_server(cfg.expected_model, wrap_md=wrap_md)
        out_dir = tmp_path / f"manifest_{cfg.deployment}"
        out_dir.mkdir()
        manifest = asyncio.run(ragas_inputs._judge_attempt(
            [input_row], provenance, input_row["input_sha256"], cfg,
            repeat=1, attempt=1, out_dir=out_dir, concurrency=1, smoke=False,
            client_factory=_judging_factory(handler),
        ))
        saved = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["status"] == "completed"
        assert manifest["judge"]["instructor_mode"] == expected_mode
        assert saved["judge"]["instructor_mode"] == expected_mode
        assert bodies
        if wrap_md:
            assert all("response_format" not in b for b in bodies)
        else:
            assert all(b["response_format"] == {"type": "json_object"} for b in bodies)
