"""S11 tree freeze (A3-16, A3-17): write-once eval/s11/manifests/tree_v1.json for one audited tree build.

Usage (no paid calls, no network; reads only the build dir and the audit result):
  .venv\\Scripts\\python -m eval.s11.tree_freeze --build-dir data/s11/tree/build_1 --audit <audit_result.json>

Refuses unless tree.json, pre_merge_snapshot.json and build_manifest.json exist in the build dir, their raw
and LF sha256 equal the build manifest, the audit result's tree shas and pre-merge shas equal the files, and
the audit decider allows a freeze: decider_pass true, or build 2 with decider_fail_reason exactly [7]
(labelled "tree failed audit condition 7 (leaf size)"). The manifest holds repo-relative paths, shas,
config and decider fields only (no titles or page text).

Exit codes:
  0  manifest written
  2  refused (a precondition failed) or invalid input
  3  refused: the manifest already exists (write-once)
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.s11.freeze import FreezeError, normalise_lf, validate_rel_path  # noqa: E402

TREE_FREEZE_SCHEMA = "s11-tree-freeze-v1"
# Must equal eval.s11.tree_build.BUILD_MANIFEST_SCHEMA (not imported: tree_build pulls in the paid stack;
# a test pins the two values together).
BUILD_MANIFEST_SCHEMA = "s11-tree-build-v1"
DEFAULT_TREE_FREEZE_MANIFEST = "eval/s11/manifests/tree_v1.json"
CONDITION7_LABEL = "tree failed audit condition 7 (leaf size)"

TREE_FILE = "tree.json"
SNAPSHOT_FILE = "pre_merge_snapshot.json"
BUILD_MANIFEST_FILE = "build_manifest.json"

_HEX_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


class TreeFreezeError(ValueError):
    """A tree-freeze precondition failed; the message names the reason (never file contents)."""


def shas_of_bytes(raw: bytes) -> dict[str, str]:
    """V2-05: sha256 of the raw bytes and of the LF-normalised bytes (freeze.normalise_lf)."""
    return {
        "sha256_raw": hashlib.sha256(raw).hexdigest(),
        "sha256_lf": hashlib.sha256(normalise_lf(raw)).hexdigest(),
    }


def file_shas(path: Path | str) -> dict[str, str]:
    """Raw and LF sha256 of one file."""
    return shas_of_bytes(Path(path).read_bytes())


def _repo_rel(root: Path, path: Path) -> str:
    root_res = root.resolve()
    res = path.resolve()
    if not res.is_relative_to(root_res) or res == root_res:
        raise TreeFreezeError(f"path is outside the repository root: {path.name}")
    return res.relative_to(root_res).as_posix()


def _read_json(path: Path, label: str) -> Any:
    try:
        return json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TreeFreezeError(f"{label} is unreadable or not valid JSON") from exc


def _require_sha(doc: dict[str, Any], key: str, label: str) -> str:
    val = doc.get(key)
    if not isinstance(val, str) or not _HEX_SHA_RE.match(val):
        raise TreeFreezeError(f"{label} has no valid {key}")
    return val


def _decide_label(audit: dict[str, Any], build_number: int) -> str | None:
    decider_pass = audit.get("decider_pass")
    fail_reason = audit.get("decider_fail_reason")
    if decider_pass is True:
        if fail_reason is not None:
            raise TreeFreezeError("audit result is inconsistent: decider_pass is true but decider_fail_reason is set")
        return None
    only_condition_7 = (
        isinstance(fail_reason, list)
        and len(fail_reason) == 1
        and type(fail_reason[0]) is int
        and fail_reason[0] == 7
    )
    if decider_pass is False and build_number == 2 and only_condition_7:
        return CONDITION7_LABEL
    raise TreeFreezeError(
        "audit decider does not allow a freeze: "
        f"decider_pass={decider_pass!r}, decider_fail_reason={fail_reason!r}, build_number={build_number}"
    )


def freeze_tree(
    build_dir: Path | str,
    audit_path: Path | str,
    *,
    root: Path = ROOT,
    manifest_rel: str = DEFAULT_TREE_FREEZE_MANIFEST,
    now: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Check one build dir + audit result and write the write-once tree-freeze manifest (LF line endings)."""
    root = Path(root)
    try:
        manifest_lex, _, manifest_posix = validate_rel_path(root, manifest_rel)
    except FreezeError as exc:
        raise TreeFreezeError(str(exc)) from exc
    if manifest_lex.exists() or manifest_lex.is_symlink():
        raise FileExistsError(f"tree-freeze manifest already exists (write-once): {manifest_posix}")

    bdir = Path(build_dir).resolve()
    audit_abs = Path(audit_path).resolve()
    if not bdir.is_dir():
        raise TreeFreezeError("build dir not found")
    tree_abs = bdir / TREE_FILE
    snap_abs = bdir / SNAPSHOT_FILE
    bm_abs = bdir / BUILD_MANIFEST_FILE
    for p in (tree_abs, snap_abs, bm_abs):
        if not p.is_file():
            raise TreeFreezeError(f"missing {p.name} in build dir")
    if not audit_abs.is_file():
        raise TreeFreezeError("audit result file not found")
    rels = {
        "tree": _repo_rel(root, tree_abs),
        "pre_merge_snapshot": _repo_rel(root, snap_abs),
        "audit_result": _repo_rel(root, audit_abs),
        "build_manifest": _repo_rel(root, bm_abs),
    }

    shas = {
        "tree": file_shas(tree_abs),
        "pre_merge_snapshot": file_shas(snap_abs),
        "audit_result": file_shas(audit_abs),
        "build_manifest": file_shas(bm_abs),
    }

    bm = _read_json(bm_abs, BUILD_MANIFEST_FILE)
    if not isinstance(bm, dict) or bm.get("schema") != BUILD_MANIFEST_SCHEMA:
        raise TreeFreezeError(f"{BUILD_MANIFEST_FILE} has an unexpected schema")
    build_number = bm.get("build_number")
    if type(build_number) is not int or build_number not in (1, 2):
        raise TreeFreezeError(f"{BUILD_MANIFEST_FILE} has an invalid build_number")
    config = bm.get("config")
    if not isinstance(config, dict):
        raise TreeFreezeError(f"{BUILD_MANIFEST_FILE} has no config")
    for key, actual in (
        ("tree_sha256_raw", shas["tree"]["sha256_raw"]),
        ("tree_sha256_lf", shas["tree"]["sha256_lf"]),
        ("pre_merge_snapshot_sha256_raw", shas["pre_merge_snapshot"]["sha256_raw"]),
        ("pre_merge_snapshot_sha256_lf", shas["pre_merge_snapshot"]["sha256_lf"]),
    ):
        if _require_sha(bm, key, BUILD_MANIFEST_FILE) != actual:
            raise TreeFreezeError(f"{key} in {BUILD_MANIFEST_FILE} does not match the file in the build dir")

    audit = _read_json(audit_abs, "audit result")
    if not isinstance(audit, dict):
        raise TreeFreezeError("audit result is not a JSON object")
    for key, actual in (
        ("tree_file_sha256_raw", shas["tree"]["sha256_raw"]),
        ("tree_file_sha256_lf", shas["tree"]["sha256_lf"]),
        ("pre_merge_file_sha256", shas["pre_merge_snapshot"]["sha256_raw"]),
        ("pre_merge_file_sha256_lf", shas["pre_merge_snapshot"]["sha256_lf"]),
    ):
        if _require_sha(audit, key, "audit result") != actual:
            raise TreeFreezeError(f"audit result {key} does not match the build dir file (audit of another tree?)")

    label = _decide_label(audit, build_number)

    doc: dict[str, Any] = {
        "schema": TREE_FREEZE_SCHEMA,
        "build_number": build_number,
        "config": json.loads(json.dumps(config)),
        "files": {name: {"path": rels[name], **shas[name]} for name in rels},
        "decider_pass": audit.get("decider_pass"),
        "decider_fail_reason": audit.get("decider_fail_reason"),
        "decider_rule": audit.get("decider_rule"),
        "pass_variant_a": audit.get("pass_variant_a"),
        "label": label,
        "created_utc": now or datetime.now(timezone.utc).isoformat(),
    }
    payload = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    manifest_lex.parent.mkdir(parents=True, exist_ok=True)
    with manifest_lex.open("x", encoding="utf-8", newline="\n") as fh:
        fh.write(payload)
    return manifest_lex, doc


def load_tree_freeze_sha_lf(manifest_path: Path | str) -> str:
    """Return files.tree.sha256_lf from a tree-freeze manifest (driver tree check, V2-05)."""
    path = Path(manifest_path)
    if not path.is_file():
        raise TreeFreezeError(f"tree-freeze manifest not found: {path.name}")
    doc = _read_json(path, "tree-freeze manifest")
    if not isinstance(doc, dict) or doc.get("schema") != TREE_FREEZE_SCHEMA:
        raise TreeFreezeError("tree-freeze manifest has an unexpected schema")
    tree_entry = (doc.get("files") or {}).get("tree") if isinstance(doc.get("files"), dict) else None
    if not isinstance(tree_entry, dict):
        raise TreeFreezeError("tree-freeze manifest has no files.tree entry")
    return _require_sha(tree_entry, "sha256_lf", "tree-freeze manifest files.tree")


def main(argv: list[str] | None = None, *, root: Path = ROOT, now: str | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m eval.s11.tree_freeze",
        description="Write-once S11 tree-freeze manifest for one audited build (A3-16, A3-17).",
    )
    ap.add_argument("--build-dir", required=True, help="Build directory holding tree.json, snapshot and build manifest")
    ap.add_argument("--audit", required=True, help="Audit result JSON written by eval.s11.tree_audit audit --out")
    ap.add_argument("--manifest", default=DEFAULT_TREE_FREEZE_MANIFEST, help="Repo-relative output manifest path")
    args = ap.parse_args(argv)
    try:
        _, doc = freeze_tree(args.build_dir, args.audit, root=root, manifest_rel=args.manifest, now=now)
    except FileExistsError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3
    except (TreeFreezeError, OSError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    summary = {
        "manifest": args.manifest.replace("\\", "/"),
        "schema": doc["schema"],
        "build_number": doc["build_number"],
        "decider_pass": doc["decider_pass"],
        "decider_fail_reason": doc["decider_fail_reason"],
        "label": doc["label"],
        "files": doc["files"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = [
    "BUILD_MANIFEST_SCHEMA",
    "CONDITION7_LABEL",
    "DEFAULT_TREE_FREEZE_MANIFEST",
    "TREE_FREEZE_SCHEMA",
    "TreeFreezeError",
    "file_shas",
    "freeze_tree",
    "load_tree_freeze_sha_lf",
    "main",
    "shas_of_bytes",
]
