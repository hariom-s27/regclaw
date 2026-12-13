"""Offline tests for S11b3 V2-07: precount --wd-only (no tree, one printed value) and the unchanged default.

Fakes only: a scripted SDK with count_tokens behind the real AnthropicRetryClient (keyword-only client_factory
hook, P-04), invented answer rules (eval.s11.answer.load_answer_rules monkeypatched, so the frozen rules file is
never read), a small invented PDF in tmp_path. No network (netguard on)."""
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

import _netguard
from eval.s11 import answer as s11_answer
from eval.s11 import precount
from eval.s11.ledger import CostLedger, UsageLogger
from pi_client import AnthropicRetryClient

INVENTED_RULES = "Answer from the Zelvorn pages only."


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    _netguard.block_network(monkeypatch, "s11b3 precount tests forbid network")
    monkeypatch.setattr(s11_answer, "load_answer_rules", lambda *a, **k: INVENTED_RULES)


@pytest.fixture
def pdf(tmp_path):
    fitz = pytest.importorskip("fitz")
    path = tmp_path / "doc.pdf"
    doc = fitz.open()
    for text in ("Quorvel brandish page one.", "Snitherby flange page two."):
        doc.new_page().insert_text((72, 72), text)
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def tree(tmp_path):
    path = tmp_path / "tree.json"
    path.write_text(
        json.dumps({"doc_description": "Invented", "structure": [
            {"node_id": "0000", "title": "Quorvel", "start_index": 1, "end_index": 2, "summary": "Pages 1-2."}]}),
        encoding="utf-8",
    )
    return path


class _CountSDK:
    def __init__(self, counts):
        self.counts = list(counts)
        self.calls = []
        self.messages = NS(count_tokens=self.count_tokens)

    def count_tokens(self, **kw):
        self.calls.append(kw)
        return NS(input_tokens=self.counts.pop(0))


def _factory(sdk):
    def make(s, ledger_path, usage_path):
        return AnthropicRetryClient(
            sdk, ledger=CostLedger(Path(ledger_path)), usage_log=UsageLogger(Path(usage_path)),
            lane="count_tokens", timeout_s=s.agent_timeout_s,
        )

    return make


def _args(tmp_path, *extra):
    return [*extra, "--ledger", str(tmp_path / "ledger.jsonl"), "--usage-log", str(tmp_path / "usage.jsonl")]


def test_wd_only_prints_one_value_without_tree(tmp_path, pdf, capsys):
    sdk = _CountSDK([1234])
    rc = precount.main(_args(tmp_path, "--pdf", str(pdf), "--wd-only"), client_factory=_factory(sdk))
    assert rc == 0
    assert capsys.readouterr().out == "wd_input_tokens=1234\n"
    assert len(sdk.calls) == 1
    assert "tools" not in sdk.calls[0] and sdk.calls[0]["system"][0]["text"] == INVENTED_RULES
    assert not (tmp_path / "ledger.jsonl").exists()  # count_tokens never reserves
    rows = [json.loads(x) for x in (tmp_path / "usage.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1 and rows[0]["lane"] == "count_tokens" and rows[0]["cost_usd"] == 0.0


def test_wd_only_out_file_has_one_key(tmp_path, pdf, capsys):
    out = tmp_path / "counts.json"
    rc = precount.main(
        _args(tmp_path, "--pdf", str(pdf), "--wd-only", "--out", str(out)), client_factory=_factory(_CountSDK([77]))
    )
    assert rc == 0
    assert json.loads(out.read_text(encoding="utf-8")) == {"wd_input_tokens": 77}


def test_default_still_requires_tree(tmp_path, pdf):
    sdk = _CountSDK([1])
    with pytest.raises(SystemExit) as err:
        precount.main(_args(tmp_path, "--pdf", str(pdf)), client_factory=_factory(sdk))
    assert err.value.code == 2
    assert sdk.calls == []


def test_default_output_unchanged(tmp_path, pdf, tree, capsys, monkeypatch):
    monkeypatch.setattr(precount, "build_pi_system_text", lambda rec, structure, s: "Invented navigator text")
    sdk = _CountSDK([1234, 456])
    rc = precount.main(_args(tmp_path, "--pdf", str(pdf), "--tree", str(tree)), client_factory=_factory(sdk))
    assert rc == 0
    assert capsys.readouterr().out == "wd_input_tokens=1234 pi_first_input_tokens=456\n"
    assert len(sdk.calls) == 2 and sdk.calls[1]["tool_choice"] == {"type": "auto"}


def test_wd_only_with_tree_refused(tmp_path, pdf, tree):
    sdk = _CountSDK([1])
    with pytest.raises(SystemExit) as err:
        precount.main(_args(tmp_path, "--pdf", str(pdf), "--wd-only", "--tree", str(tree)), client_factory=_factory(sdk))
    assert err.value.code == 2
    assert sdk.calls == []
