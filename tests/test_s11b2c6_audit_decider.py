"""Offline tests for the S11 decider and its snapshot provenance."""

from hashlib import sha256
import json
from pathlib import Path

import pytest

import _netguard
from eval.s11 import tree_audit


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    _netguard.block_network(monkeypatch, "S11 audit decider tests forbid network")


def _node(node_id, title, start, end, **extras):
    return {
        "node_id": node_id,
        "title": title,
        "start_index": start,
        "end_index": end,
        **extras,
    }


def _entry(index, title, expected_start):
    numeral = tree_audit.extract_annexure_numeral(title)
    return {
        "index": index,
        "title": title,
        "expected_start": expected_start,
        "is_annexure": numeral is not None,
        "annexure_numeral": numeral,
    }


def _tree(nodes):
    return {"doc_name": "invented.pdf", "structure": nodes}


def _envelope(*structures):
    return {
        "schema": "s11-tree-instrument-v1",
        "pre_merge_call_count": len(structures),
        "snapshots": [{"structure": structure} for structure in structures],
    }


def _short_audit(nodes, *, entries=None, **kwargs):
    if entries is None:
        entries = [_entry(0, "Cobalt Kites", 20)]
    return tree_audit.audit_tree(
        _tree(nodes), entries, coverage_start=20, coverage_end=29, expected_annexures=0, **kwargs
    )


def _condition_seven(result, variant):
    return result["variants"][variant]["criteria"]["leaves_le_10_pages"]


@pytest.fixture
def cli_inputs(tmp_path):
    titles = ["Cobalt Kites", "Birch Spoons", "Jade Baskets"]
    titles += [
        f"Annexure {numeral}: Painted Marble {numeral}"
        for numeral in ("I", "II", "III", "IV", "V", "VI", "VII")
    ]
    nodes = []
    entries = []
    for index, title in enumerate(titles):
        start = 16 + index * 10
        nodes.append(_node(f"node-{index}", title, start, start + 9))
        entries.append(_entry(index, title, start))
    tree_path = tmp_path / "tree.json"
    contents_path = tmp_path / "contents.json"
    out_path = tmp_path / "audit.json"
    tree_path.write_text(json.dumps(_tree(nodes)), encoding="utf-8")
    contents_path.write_text(json.dumps({"entries": entries}), encoding="utf-8")
    args = ["audit", "--tree", str(tree_path), "--contents-json", str(contents_path), "--out", str(out_path)]
    return args, out_path, nodes


def test_result_reports_variant_a_and_seven_decider_conditions():
    final = [_node("final-0", "Cobalt Kites", 20, 29)]
    pre_merge = [_node("pre-0000", "Cobalt Kites", 20, 29)]
    result = _short_audit(final, pre_merge_tree=_envelope(pre_merge))

    assert result["pass_variant_a"] is result["variants"]["A"]["pass"] is True
    assert "overall_pass" not in result
    assert result["decider_pass"] is True
    assert result["decider_fail_reason"] is None
    assert result["pre_merge_snapshot_count"] == result["pre_merge_call_count"] == 1
    assert result["pre_merge_file_sha256"] is None
    assert result["pre_merge_file_sha256_lf"] is None
    assert result["tree_file_sha256_raw"] is None and result["tree_file_sha256_lf"] is None
    assert result["decider_rule"] == (
        "A3: conditions 1-6 from variant B (final tree); condition 7 from the "
        "pre-merge snapshot; missing or ambiguous pre-merge snapshot = FAIL"
    )
    rule_bytes = result["decider_rule"].encode("utf-8")
    assert len(rule_bytes) == 135
    assert sha256(rule_bytes).hexdigest() == "2d4c3d7f42be43b4415846750a03bf156a5a81c2003f3d732377fc00f127dbfe"
    expected_values = [1.0, 1.0, 0, 0, 0, 0, 0]
    expected_thresholds = [0.95, 0.95, 0, 0, 0, 0, 0]
    assert result["decider_conditions"] == [
        {
            "condition": number,
            "value": value,
            "threshold": threshold,
            "pass": True,
            "source": "variant_b_final" if number < 7 else "pre_merge",
        }
        for number, (value, threshold) in enumerate(zip(expected_values, expected_thresholds), start=1)
    ]


def test_cli_reports_decider_and_raw_snapshot_digest(cli_inputs, tmp_path, capsys):
    args, out_path, nodes = cli_inputs
    snapshot_path = tmp_path / "pre_merge_snapshot.json"
    raw = (" \r\n" + json.dumps(_envelope(nodes), indent=2) + "\r\n").encode("utf-8")
    snapshot_path.write_bytes(raw)
    (tmp_path / "build_manifest.json").write_text(
        json.dumps({"config": {"max_page_num_each_node": 9}}), encoding="utf-8"
    )

    assert tree_audit.main([*args, "--pre-merge-tree", str(snapshot_path)]) == 0
    stdout = capsys.readouterr().out
    assert all(node["title"] not in stdout for node in nodes)
    summary = json.loads(stdout)
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    for output in (summary, saved):
        assert "overall_pass" not in output
        assert output["pass_variant_a"] is output["variants"]["A"]["pass"] is True
        assert output["decider_pass"] is True
        assert output["decider_fail_reason"] is None
        assert output["leaf_limit_used"] == 10
        assert output["pre_merge_snapshot_count"] == output["pre_merge_call_count"] == 1
        assert output["pre_merge_file_sha256"] == sha256(raw).hexdigest()
        # S11b3 V2-05: LF sha next to the raw one (raw has CRLF, so they differ); tree file raw + LF shas.
        assert output["pre_merge_file_sha256_lf"] == sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
        assert output["pre_merge_file_sha256_lf"] != output["pre_merge_file_sha256"]
        tree_raw = Path(args[2]).read_bytes()
        assert output["tree_file_sha256_raw"] == sha256(tree_raw).hexdigest()
        assert output["tree_file_sha256_lf"] == sha256(tree_raw.replace(b"\r\n", b"\n")).hexdigest()
    for key in ("decider_rule", "decider_conditions", "oversized_leaves"):
        assert summary[key] == saved[key]


def test_cli_omitted_snapshot_writes_missing_result(cli_inputs, capsys):
    args, out_path, _ = cli_inputs

    assert tree_audit.main(args) == 0
    summary = json.loads(capsys.readouterr().out)
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    for output in (summary, saved):
        assert output["decider_pass"] is False
        assert output["decider_fail_reason"] == "pre_merge_missing"
        assert output["pre_merge_snapshot_count"] is None
        assert output["pre_merge_call_count"] is None
        assert output["pre_merge_file_sha256"] is None
        assert output["pre_merge_file_sha256_lf"] is None
        assert output["tree_file_sha256_raw"] == sha256(Path(args[2]).read_bytes()).hexdigest()
        assert output["oversized_leaves"]["pre_merge"] is None


@pytest.mark.parametrize("failure", ["missing", "unreadable", "malformed"])
def test_cli_snapshot_input_error_creates_no_output(cli_inputs, tmp_path, capsys, monkeypatch, failure):
    args, out_path, nodes = cli_inputs
    snapshot_path = tmp_path / "pre_merge_snapshot.json"
    if failure == "unreadable":
        snapshot_path.write_text(json.dumps(_envelope(nodes)), encoding="utf-8")

        def unreadable(_path):
            raise PermissionError("simulated snapshot read failure")

        monkeypatch.setattr(tree_audit, "_read_pre_merge_file", unreadable)
    elif failure == "malformed":
        snapshot_path.write_bytes(b"{malformed")

    with pytest.raises(SystemExit) as error:
        tree_audit.main([*args, "--pre-merge-tree", str(snapshot_path)])

    assert error.value.code != 0
    assert not out_path.exists()
    assert not capsys.readouterr().out


def test_final_merged_leaf_does_not_fail_decider():
    final = [_node("final-0", "Cobalt Kites", 20, 31, key_items=["Birch Spoons", "Jade Baskets"])]
    children = [_node("pre-0001", "Birch Spoons", 20, 25), _node("pre-0002", "Jade Baskets", 26, 31)]
    pre_merge = [_node("pre-0000", "Cobalt Kites", 20, 31, nodes=children)]
    result = _short_audit(final, pre_merge_tree=_envelope(pre_merge))

    assert _condition_seven(result, "A")["pass"] is False
    assert _condition_seven(result, "B")["pass"] is False
    assert result["decider_pass"] is True
    assert result["oversized_leaves"] == {
        "final": {
            "leaves": [
                {"node_id": "final-0", "start_index": 20, "end_index": 31, "page_count": 12, "reason": "merged"}
            ],
            "counts_by_reason": {"merged": 1, "intro": 0, "unsplit": 0},
        },
        "pre_merge": {"leaves": [], "counts_by_reason": {"intro": 0, "unsplit": 0}},
    }


def test_pre_merge_unsplit_leaf_fails_condition_seven():
    final = [_node("final-0", "Cobalt Kites", 20, 29)]
    pre_merge = [_node("pre-0000", "Cobalt Kites", 20, 30)]
    result = _short_audit(final, pre_merge_tree=_envelope(pre_merge))

    assert result["decider_pass"] is False
    assert result["decider_fail_reason"] == [7]
    assert result["oversized_leaves"]["pre_merge"] == {
        "leaves": [
            {"node_id": "pre-0000", "start_index": 20, "end_index": 30, "page_count": 11, "reason": "unsplit"}
        ],
        "counts_by_reason": {"intro": 0, "unsplit": 1},
    }


def test_pre_merge_intro_leaf_fails_condition_seven():
    final = [_node("final-0", "Cobalt Kites", 20, 29)]
    pre_merge = [_node("pre-0000", "Cobalt Kites (InTrO) ", 20, 30)]
    result = _short_audit(final, pre_merge_tree=_envelope(pre_merge))

    assert result["decider_pass"] is False
    assert result["decider_fail_reason"] == [7]
    assert result["oversized_leaves"]["pre_merge"] == {
        "leaves": [
            {"node_id": "pre-0000", "start_index": 20, "end_index": 30, "page_count": 11, "reason": "intro"}
        ],
        "counts_by_reason": {"intro": 1, "unsplit": 0},
    }


@pytest.mark.parametrize("snapshot,count", [(None, None), (_envelope(), 0)], ids=["omitted", "empty-envelope"])
def test_missing_pre_merge_snapshot_fails_closed(snapshot, count):
    final = [_node("final-0", "Cobalt Kites", 20, 29)]
    result = _short_audit(final, pre_merge_tree=snapshot)

    assert result["decider_pass"] is False
    assert result["decider_fail_reason"] == "pre_merge_missing"
    assert result["pre_merge_snapshot_count"] == result["pre_merge_call_count"] == count
    assert "C" not in result["variants"]
    assert result["decider_conditions"][-1] == {
        "condition": 7,
        "value": None,
        "threshold": 0,
        "pass": False,
        "source": "pre_merge",
    }
    assert result["oversized_leaves"]["pre_merge"] is None


def test_multiple_snapshots_fail_closed():
    final = [_node("final-0", "Cobalt Kites", 20, 29)]
    first = [_node("pre-0000", "Cobalt Kites", 20, 30)]
    last = [_node("pre-0000", "Cobalt Kites", 20, 24), _node("pre-0001", "Birch Spoons", 25, 29)]
    result = _short_audit(final, pre_merge_tree=_envelope(first, last))

    assert result["pre_merge_snapshot_count"] == result["pre_merge_call_count"] == 2
    assert result["decider_pass"] is False
    assert result["decider_fail_reason"] == "pre_merge_ambiguous"
    assert result["oversized_leaves"]["pre_merge"] is None
    assert _condition_seven(result, "C")["pass"] is True


@pytest.mark.parametrize("wrap", [False, True], ids=["bare-list", "direct-object"])
def test_direct_snapshot_forms_are_ambiguous(wrap):
    final = [_node("final-0", "Cobalt Kites", 20, 29)]
    pre_merge = [_node("pre-0000", "Cobalt Kites", 20, 29)]
    snapshot = {"structure": pre_merge} if wrap else pre_merge
    result = _short_audit(final, pre_merge_tree=snapshot)

    assert result["pre_merge_snapshot_count"] is None
    assert result["pre_merge_call_count"] is None
    assert result["decider_pass"] is False
    assert result["decider_fail_reason"] == "pre_merge_ambiguous"
    assert result["oversized_leaves"]["pre_merge"] is None
    assert _condition_seven(result, "C")["pass"] is True


@pytest.mark.parametrize("declared_count,reported_count", [(2, 2), (True, None)], ids=["mismatch", "bool"])
def test_single_snapshot_with_mismatched_call_count_is_ambiguous(declared_count, reported_count):
    final = [_node("final-0", "Cobalt Kites", 20, 29)]
    pre_merge = [_node("pre-0000", "Cobalt Kites", 20, 29)]
    snapshot = _envelope(pre_merge)
    snapshot["pre_merge_call_count"] = declared_count
    result = _short_audit(final, pre_merge_tree=snapshot)

    assert result["pre_merge_snapshot_count"] == 1
    assert result["pre_merge_call_count"] == reported_count
    assert result["decider_pass"] is False
    assert result["decider_fail_reason"] == "pre_merge_ambiguous"
    assert result["oversized_leaves"]["pre_merge"] is None
    assert _condition_seven(result, "C")["pass"] is True


def test_decider_uses_b_presence_when_a_fails():
    entries = [_entry(0, "Cobalt Kites", 20), _entry(1, "Birch Spoons", 25)]
    final = [_node("final-0", "Cobalt Kites", 20, 29, key_items=["Birch Spoons"])]
    pre_merge = [_node("pre-0000", "Cobalt Kites", 20, 24), _node("pre-0001", "Birch Spoons", 25, 29)]
    result = _short_audit(final, entries=entries, pre_merge_tree=_envelope(pre_merge))
    a = result["variants"]["A"]["criteria"]
    b = result["variants"]["B"]["criteria"]

    assert a["presence_95pct"]["rate"] == 0.5
    assert a["presence_95pct"]["pass"] is False
    assert a["start_within_1_page_95pct"]["rate"] == 1.0
    assert a["start_within_1_page_95pct"]["pass"] is True
    assert b["presence_95pct"]["matched"] == b["start_within_1_page_95pct"]["within_tolerance"] == 2
    assert result["decider_pass"] is True


def test_decider_uses_b_start_when_a_passes():
    final = [
        _node("final-0", "Cobalt Kitep", 20, 23),
        _node("final-1", "Birch Spoons", 24, 29, key_items=["Cobalt Kites"]),
    ]
    pre_merge = [_node("pre-0000", "Cobalt Kites", 20, 29)]
    result = _short_audit(final, pre_merge_tree=_envelope(pre_merge))
    b = result["variants"]["B"]

    assert result["variants"]["A"]["pass"] is True
    assert b["matches"][0]["match_source"] == "key_item"
    assert b["criteria"]["start_within_1_page_95pct"]["pass"] is False
    assert result["decider_pass"] is False
    assert result["decider_fail_reason"] == [2]


@pytest.mark.parametrize("entry_point", ["audit_tree", "audit_tree_variant"])
def test_nonregistered_leaf_limit_raises(entry_point):
    final = [_node("final-0", "Cobalt Kites", 20, 29)]
    entries = [_entry(0, "Cobalt Kites", 20)]

    with pytest.raises(ValueError, match="max_leaf_pages"):
        if entry_point == "audit_tree":
            _short_audit(final, entries=entries, max_leaf_pages=9)
        else:
            tree_audit.audit_tree_variant(
                final, entries, variant="A", allow_key_items=False, contained_start_check=False, max_leaf_pages=9
            )


@pytest.mark.parametrize("end,limit,passes", [(29, None, True), (30, 10, False)], ids=["ten-pages", "eleven-pages"])
def test_registered_leaf_limit_boundaries(end, limit, passes):
    final = [_node("final-0", "Cobalt Kites", 20, end)]
    pre_merge = [_node("pre-0000", "Cobalt Kites", 20, end)]
    result = _short_audit(final, pre_merge_tree=_envelope(pre_merge), max_leaf_pages=limit)

    for variant in ("A", "B", "C"):
        assert _condition_seven(result, variant)["pass"] is passes
    assert result["decider_pass"] is passes
    assert result["decider_fail_reason"] == (None if passes else [7])
    assert result["leaf_limit_used"] == 10


def test_reversed_pre_merge_leaf_fails_condition_seven():
    final = [_node("final-0", "Cobalt Kites", 20, 29)]
    pre_merge = [_node("pre-0000", "Cobalt Kites", 20, 29), _node("pre-0001", "Birch Spoons", 30, 29)]
    result = _short_audit(final, pre_merge_tree=_envelope(pre_merge))

    assert result["decider_pass"] is False
    assert result["decider_fail_reason"] == [7]
    assert result["decider_conditions"][-1]["value"] == 1
    assert result["oversized_leaves"]["pre_merge"]["leaves"] == []
