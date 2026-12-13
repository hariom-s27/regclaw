"""Offline tests for S11b3 V2-05 (one hash definition), V2-06 (tree freeze) and V2-14 (fake end-to-end chain:
build -> real writers -> audit -> tree freeze -> driver tree check). Invented titles only; every file lives
in pytest's tmp_path; no network (netguard on)."""
import hashlib
import json
from pathlib import Path

import pytest

import _netguard
from _s11_leakcheck import assert_no_source_words
from eval.s11 import driver as s11_driver
from eval.s11 import tree_audit, tree_build, tree_freeze
from eval.s11.freeze import normalise_lf

NOW = "2026-12-13T00:00:00Z"
TITLES = ["Quillon Ferns", "Marrow Lanterns", "Tamsel Roofs"] + [
    f"Annexure {n}: Velvet Gourd {n}" for n in ("I", "II", "III", "IV", "V", "VI", "VII")
]
INVENTED_WORDS = ["Quillon Ferns", "Marrow Lanterns", "Tamsel Roofs", "Velvet Gourd"]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    _netguard.block_network(monkeypatch, "s11b3 tree freeze tests forbid network")
    monkeypatch.setattr(tree_build, "installed_pageindex_commit", lambda: tree_build.PAGEINDEX_PIN_SHA)


def _nodes():
    return [
        {"title": t, "node_id": f"{i:04d}", "start_index": 16 + i * 10, "end_index": 25 + i * 10, "nodes": []}
        for i, t in enumerate(TITLES)
    ]


def _entries():
    out = []
    for i, t in enumerate(TITLES):
        numeral = tree_audit.extract_annexure_numeral(t)
        out.append(
            {"index": i, "title": t, "expected_start": 16 + i * 10, "is_annexure": numeral is not None,
             "annexure_numeral": numeral}
        )
    return out


class FakeClassic:
    async def check_title_appearance(item, page_list, start_index=1, model=None):
        return {"list_index": item.get("list_index"), "answer": "yes"}

    async def verify_toc(page_list, list_result, start_index=1, N=None, model=None):
        return 1.0, []

    async def meta_processor(page_list, mode=None, toc_content=None, toc_page_list=None, start_index=1, opt=None, logger=None):
        return []

    def merge_tree(structure):
        return structure


def _fake_build_fn(*, oversized_pre_merge=False, doc_name="x.pdf"):
    def build(pdf_arg, settings, *, ledger, usage_log, **kw):
        pre = _nodes()
        if oversized_pre_merge:
            pre[0]["end_index"] = 30  # 15-page pre-merge leaf -> audit condition 7 fails; final tree passes 1-6
        FakeClassic.merge_tree(pre)  # instrumented: writes the pre-merge snapshot
        return {"doc_name": doc_name, "structure": _nodes()}

    return build


class Repo:
    def __init__(self, tmp_path: Path):
        self.root = tmp_path / "repo"
        self.builds_root = self.root / "data" / "s11" / "tree"
        self.contents = self.root / "data" / "s11" / "contents.json"
        self.contents.parent.mkdir(parents=True, exist_ok=True)
        self.contents.write_text(json.dumps({"entries": _entries()}), encoding="utf-8")
        self.pdf = tmp_path / "doc.pdf"
        self.pdf.write_bytes(b"%PDF-1.4 synthetic\n")
        self.runs = tmp_path / "runs"
        self.manifest_rel = tree_freeze.DEFAULT_TREE_FREEZE_MANIFEST

    @property
    def manifest_path(self) -> Path:
        return self.root / self.manifest_rel

    def build(self, **kw) -> Path:
        manifest = tree_build.run_tree_build(
            self.pdf,
            builds_root=self.builds_root,
            ledger_path=self.runs / "ledger.jsonl",
            usage_log_path=self.runs / "usage.jsonl",
            lock_path=self.runs / "paid.lock",
            allow_stub_for_test=True,
            build_tree_fn=_fake_build_fn(**kw),
            classic_mod=FakeClassic,
        )
        return Path(manifest["tree_path"]).parent

    def audit(self, build_dir: Path, *, tree_path: Path | None = None, name: str | None = None) -> Path:
        out = self.root / "data" / "s11" / (name or f"audit_{build_dir.name}.json")
        rc = tree_audit.main(
            [
                "audit",
                "--tree", str(tree_path or build_dir / "tree.json"),
                "--contents-json", str(self.contents),
                "--pre-merge-tree", str(build_dir / "pre_merge_snapshot.json"),
                "--out", str(out),
            ]
        )
        assert rc == 0
        return out

    def freeze(self, build_dir: Path, audit_path: Path):
        return tree_freeze.freeze_tree(build_dir, audit_path, root=self.root, now=NOW)


def _rewrite_json(path: Path, mutate) -> None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    mutate(doc)
    path.write_text(json.dumps(doc), encoding="utf-8")


# --------------------------------------------------------------------------- V2-05

def test_file_shas_raw_vs_lf_differ_on_crlf(tmp_path):
    p = tmp_path / "crlf.json"
    p.write_bytes(b'{"a": 1}\r\n')
    shas = tree_freeze.file_shas(p)
    assert shas["sha256_raw"] == hashlib.sha256(b'{"a": 1}\r\n').hexdigest()
    assert shas["sha256_lf"] == hashlib.sha256(b'{"a": 1}\n').hexdigest()
    assert shas["sha256_raw"] != shas["sha256_lf"]
    lf = tmp_path / "lf.json"
    lf.write_bytes(b'{"a": 1}\n')
    assert tree_freeze.file_shas(lf)["sha256_raw"] == tree_freeze.file_shas(lf)["sha256_lf"] == shas["sha256_lf"]


def test_build_manifest_schema_pinned_to_tree_build():
    assert tree_freeze.BUILD_MANIFEST_SCHEMA == tree_build.BUILD_MANIFEST_SCHEMA


def test_driver_tree_check_uses_lf_sha(tmp_path):
    repo = Repo(tmp_path)
    b1 = repo.build()
    repo.freeze(b1, repo.audit(b1))
    raw = (b1 / "tree.json").read_bytes()
    alt = raw.replace(b"\r\n", b"\n") if b"\r\n" in raw else raw.replace(b"\n", b"\r\n")
    assert alt != raw and normalise_lf(alt) == normalise_lf(raw)
    alt_path = tmp_path / "tree_other_line_endings.json"
    alt_path.write_bytes(alt)
    sha, payload = s11_driver._validate_tree_file(alt_path, hashlib.sha256(alt).hexdigest(), repo.manifest_path)
    assert sha == hashlib.sha256(alt).hexdigest() and isinstance(payload["structure"], list)


def test_driver_refuses_missing_or_bad_tree_manifest(tmp_path):
    tree = tmp_path / "tree.json"
    tree.write_text(json.dumps({"structure": []}), encoding="utf-8")
    raw_sha = hashlib.sha256(tree.read_bytes()).hexdigest()
    with pytest.raises(s11_driver.DriverValidationError, match="Tree-freeze manifest check failed"):
        s11_driver._validate_tree_file(tree, raw_sha, tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema": "other"}), encoding="utf-8")
    with pytest.raises(s11_driver.DriverValidationError, match="unexpected schema"):
        s11_driver._validate_tree_file(tree, raw_sha, bad)


# --------------------------------------------------------------------------- V2-06

def test_freeze_build1_pass_writes_lf_manifest_repo_relative_no_text(tmp_path):
    repo = Repo(tmp_path)
    b1 = repo.build()
    audit = repo.audit(b1)
    path, doc = repo.freeze(b1, audit)
    assert path == repo.manifest_path
    raw = path.read_bytes()
    assert b"\r\n" not in raw  # R-06: LF line endings like freeze.py
    saved = json.loads(raw.decode("utf-8"))
    assert saved == doc
    assert set(saved) == {
        "schema", "build_number", "config", "files", "decider_pass", "decider_fail_reason", "decider_rule",
        "pass_variant_a", "label", "created_utc",
    }
    assert saved["schema"] == "s11-tree-freeze-v1" and saved["build_number"] == 1
    assert saved["label"] is None and saved["decider_pass"] is True and saved["decider_fail_reason"] is None
    assert saved["created_utc"] == NOW
    cfg = saved["config"]
    assert (cfg["litellm_max_tokens"], cfg["litellm_timeout_s"], cfg["max_concurrency"]) == (32000, 1200, 4)
    expected_paths = {
        "tree": "data/s11/tree/build_1/tree.json",
        "pre_merge_snapshot": "data/s11/tree/build_1/pre_merge_snapshot.json",
        "audit_result": "data/s11/audit_build_1.json",
        "build_manifest": "data/s11/tree/build_1/build_manifest.json",
    }
    for name, rel in expected_paths.items():
        entry = saved["files"][name]
        assert entry["path"] == rel
        assert entry == {"path": rel, **tree_freeze.file_shas(repo.root / rel)}
    assert_no_source_words(raw.decode("utf-8"), INVENTED_WORDS)


def _mut_unlink(name):
    return lambda b, a: (b / name).unlink()


def _mut_append(name):
    return lambda b, a: (b / name).write_bytes((b / name).read_bytes() + b" ")


def _mut_bm(key):
    return lambda b, a: _rewrite_json(b / "build_manifest.json", lambda d: d.pop(key))


def _mut_audit(**changes):
    def apply(b, a):
        def mutate(d):
            for k, v in changes.items():
                if v is _DROP:
                    d.pop(k)
                else:
                    d[k] = v

        _rewrite_json(a, mutate)

    return apply


_DROP = object()

REFUSALS = [
    ("missing_tree", _mut_unlink("tree.json"), "missing tree.json"),
    ("missing_snapshot", _mut_unlink("pre_merge_snapshot.json"), "missing pre_merge_snapshot.json"),
    ("missing_build_manifest", _mut_unlink("build_manifest.json"), "missing build_manifest.json"),
    ("tree_changed", _mut_append("tree.json"), "tree_sha256_raw in build_manifest.json does not match"),
    ("snapshot_changed", _mut_append("pre_merge_snapshot.json"), "pre_merge_snapshot_sha256_raw in build_manifest"),
    ("build_manifest_without_lf_sha", _mut_bm("tree_sha256_lf"), "has no valid tree_sha256_lf"),
    ("audit_without_tree_shas", _mut_audit(tree_file_sha256_raw=_DROP), "has no valid tree_file_sha256_raw"),
    ("audit_tree_sha_other", _mut_audit(tree_file_sha256_lf="1" * 64), "audit of another tree"),
    ("audit_pre_merge_sha_wrong", _mut_audit(pre_merge_file_sha256="0" * 64), "pre_merge_file_sha256 does not match"),
    ("pre_merge_missing", _mut_audit(decider_pass=False, decider_fail_reason="pre_merge_missing"), "does not allow"),
    ("build1_condition7", _mut_audit(decider_pass=False, decider_fail_reason=[7]), "does not allow"),
    ("build1_condition2_7", _mut_audit(decider_pass=False, decider_fail_reason=[2, 7]), "does not allow"),
    ("inconsistent_pass", _mut_audit(decider_pass=True, decider_fail_reason=[7]), "inconsistent"),
]


@pytest.mark.parametrize("name,mutate,reason", REFUSALS, ids=[r[0] for r in REFUSALS])
def test_freeze_refusals(tmp_path, name, mutate, reason):
    repo = Repo(tmp_path)
    b1 = repo.build()
    audit = repo.audit(b1)
    mutate(b1, audit)
    with pytest.raises(tree_freeze.TreeFreezeError, match=reason):
        repo.freeze(b1, audit)
    assert not repo.manifest_path.exists()


def test_freeze_refuses_paths_outside_root(tmp_path):
    repo = Repo(tmp_path)
    b1 = repo.build()
    audit = repo.audit(b1)
    other_root = tmp_path / "other_root"
    other_root.mkdir()
    with pytest.raises(tree_freeze.TreeFreezeError, match="outside the repository root"):
        tree_freeze.freeze_tree(b1, audit, root=other_root, now=NOW)
    assert not (other_root / tree_freeze.DEFAULT_TREE_FREEZE_MANIFEST).exists()


def test_freeze_write_once_and_cli_exit_codes(tmp_path, capsys):
    repo = Repo(tmp_path)
    b1 = repo.build()
    audit = repo.audit(b1)
    args = ["--build-dir", str(b1), "--audit", str(audit)]
    capsys.readouterr()
    assert tree_freeze.main(args, root=repo.root, now=NOW) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["build_number"] == 1
    assert_no_source_words(out, INVENTED_WORDS)
    before = repo.manifest_path.read_bytes()
    assert tree_freeze.main(args, root=repo.root, now=NOW) == 3
    assert repo.manifest_path.read_bytes() == before
    with pytest.raises(FileExistsError):
        repo.freeze(b1, audit)
    other = ["--build-dir", str(b1), "--audit", str(tmp_path / "nope.json"), "--manifest", "eval/s11/manifests/t2.json"]
    assert tree_freeze.main(other, root=repo.root, now=NOW) == 2


# --------------------------------------------------------------------------- V2-14 chain

def test_chain_build_audit_freeze_driver_accepts(tmp_path):
    repo = Repo(tmp_path)
    b1 = repo.build()
    tree_path = b1 / "tree.json"
    raw = tree_path.read_bytes()
    bm = json.loads((b1 / "build_manifest.json").read_text(encoding="utf-8"))
    assert (bm["tree_sha256_raw"] != bm["tree_sha256_lf"]) == (b"\r\n" in raw)  # CRLF on Windows writers
    audit = repo.audit(b1)
    audit_doc = json.loads(audit.read_text(encoding="utf-8"))
    assert audit_doc["decider_pass"] is True
    assert audit_doc["tree_file_sha256_raw"] == bm["tree_sha256_raw"]
    assert audit_doc["tree_file_sha256_lf"] == bm["tree_sha256_lf"]
    _, doc = repo.freeze(b1, audit)
    assert doc["files"]["tree"]["sha256_lf"] == bm["tree_sha256_lf"]
    sha, payload = s11_driver._validate_tree_file(tree_path, hashlib.sha256(raw).hexdigest(), repo.manifest_path)
    assert sha == bm["tree_sha256_raw"] and len(payload["structure"]) == len(TITLES)


def test_chain_one_byte_changed_driver_refuses(tmp_path):
    repo = Repo(tmp_path)
    b1 = repo.build()
    repo.freeze(b1, repo.audit(b1))
    tree_path = b1 / "tree.json"
    raw = tree_path.read_bytes()
    changed = raw.replace(b"x.pdf", b"y.pdf", 1)
    assert changed != raw and len(changed) == len(raw)
    tree_path.write_bytes(changed)
    with pytest.raises(s11_driver.DriverValidationError, match="Tree LF SHA-256 mismatch"):
        s11_driver._validate_tree_file(tree_path, hashlib.sha256(changed).hexdigest(), repo.manifest_path)


def test_chain_audit_of_other_tree_freeze_refuses(tmp_path):
    repo = Repo(tmp_path)
    b1 = repo.build()
    other_tree = repo.root / "data" / "s11" / "other_tree.json"
    doc = json.loads((b1 / "tree.json").read_text(encoding="utf-8"))
    doc["doc_name"] = "other.pdf"
    other_tree.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    audit_other = repo.audit(b1, tree_path=other_tree, name="audit_other.json")
    with pytest.raises(tree_freeze.TreeFreezeError, match="audit of another tree"):
        repo.freeze(b1, audit_other)
    assert not repo.manifest_path.exists()


def test_chain_build1_condition7_refused(tmp_path):
    repo = Repo(tmp_path)
    b1 = repo.build(oversized_pre_merge=True)
    audit = repo.audit(b1)
    assert json.loads(audit.read_text(encoding="utf-8"))["decider_fail_reason"] == [7]
    with pytest.raises(tree_freeze.TreeFreezeError, match="does not allow"):
        repo.freeze(b1, audit)


def test_chain_build2_condition7_accepted_and_labelled(tmp_path):
    repo = Repo(tmp_path)
    repo.build()  # build 1 (consumed)
    b2 = repo.build(oversized_pre_merge=True)
    assert b2.name == "build_2"
    audit = repo.audit(b2)
    audit_doc = json.loads(audit.read_text(encoding="utf-8"))
    assert audit_doc["decider_pass"] is False and audit_doc["decider_fail_reason"] == [7]
    _, doc = repo.freeze(b2, audit)
    assert doc["build_number"] == 2
    assert doc["label"] == "tree failed audit condition 7 (leaf size)"
    assert doc["decider_fail_reason"] == [7]
    raw = (b2 / "tree.json").read_bytes()
    s11_driver._validate_tree_file(b2 / "tree.json", hashlib.sha256(raw).hexdigest(), repo.manifest_path)


def test_chain_build2_conditions_2_and_7_refused(tmp_path):
    repo = Repo(tmp_path)
    repo.build()
    b2 = repo.build(oversized_pre_merge=True)
    audit = repo.audit(b2)
    _rewrite_json(audit, lambda d: d.update(decider_pass=False, decider_fail_reason=[2, 7]))
    with pytest.raises(tree_freeze.TreeFreezeError, match="does not allow"):
        repo.freeze(b2, audit)
    assert not repo.manifest_path.exists()
