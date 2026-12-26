"""Shared pieces for the PageIndex rebuild: settings, manifest, tree helpers, PDF access.

Page numbers everywhere in this project are 1-based PHYSICAL PDF page indices
(page 1 = first page of the file), which is what PageIndex writes into
start_index / end_index. PyMuPDF is 0-based, so we always convert with p - 1.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator, model_validator

load_dotenv()
ROOT = Path(__file__).resolve().parent


AGENT_TIMEOUT_S = 600.0
VERIFIER_TIMEOUT_S = 180.0
JUDGE_TIMEOUT_S = 180.0
ANSWER_EFFORT_CHOICES = ("medium", "high")
# S11G1-04: answer/verifier provider. "anthropic" = registered study (default); "azure_openai" = the
# separate provisional (GPT) arm S11-G, generator and verifier both gpt-5-mini.
ANSWER_PROVIDERS = ("anthropic", "azure_openai")
VERIFIER_EFFORT_CHOICES = ("low", "medium")
AZURE_ANSWER_MODEL = "gpt-5-mini"
# S11G1-04: deployment -> returned model string fixed for the S11-G answer lanes (ModelVersionGuard).
EXPECTED_AZURE_ANSWER_MODELS = {"gpt-5-mini": "gpt-5-mini-2025-08-07"}
# S11G1-10: reasoning_effort for the tree lane; Azure route only, None = not sent.
INDEX_REASONING_EFFORTS = ("low", "medium", "high")


# --------------------------------------------------------------------------- settings
class Settings(BaseModel):
    store_dir: Path = ROOT / "store"
    # "standard" = PageIndex classic pipeline: the LLM finds the TOC / headings and
    # writes titles (matches the internship report). "flash" = layout-based, LLM only
    # for summaries + tree expansion (released Aug 2026, after the internship).
    index_mode: str = "standard"
    # LiteLLM model names (used inside PageIndex). Provider prefix is required for Claude.
    index_model: str = "anthropic/claude-sonnet-5-5"
    summary_model: str = "anthropic/claude-sonnet-5-5"
    # Anthropic SDK model names (used by our agent + verifier).
    agent_model: str = "claude-sonnet-5-5"
    verifier_model: str = "claude-haiku-5-5"
    # PageIndex config.yaml options (defaults copied from the repo's config.yaml)
    toc_check_page_num: int = 20
    max_page_num_each_node: int = 10
    max_token_num_each_node: int = 20000
    if_add_node_id: str = "yes"
    if_add_node_summary: str = "yes"
    if_add_doc_description: str = "yes"   # repo default is "no"; we want it for the manifest
    if_add_node_text: str = "no"          # keep text in the PDF, not in tree.json
    # LiteLLM sends no max_tokens from PageIndex; give Claude room for long TOC JSON.
    # anthropic/ route only. The opt-in Azure route (openai/<deployment>) must NOT cap
    # (R22 P4: hidden reasoning tokens -> finish_reason=length loops), so set null there.
    litellm_max_tokens: Optional[int] = 16000
    # Ragas judge (ADR 0029 draft, R22 R2/R3/D2). Azure deployment, REQUIRED for a Ragas run; no default.
    judge_model: Optional[str] = None
    judge_repeats: int = 3
    embedding_model: str = "text-embedding-3-small"
    # R22 D1: ingest refuses a PageIndex commit other than PAGEINDEX_PIN_SHA unless this is
    # true (or --allow-unpinned-pageindex); the manifest then records "unpinned: <commit>".
    allow_unpinned_pageindex: bool = False
    # agent budgets and timeouts
    agent_max_turns: int = 12
    max_pages_per_fetch: int = 12
    max_pages_total: int = 40
    overview_char_budget: int = 24000
    answer_effort: str = "medium"
    verifier_effort: str = "medium"
    agent_max_tokens: int = 32000
    verifier_max_tokens: int = 16000
    tree_reserve_max_tokens: int = 32000
    agent_timeout_s: float = AGENT_TIMEOUT_S
    verifier_timeout_s: float = VERIFIER_TIMEOUT_S
    judge_timeout_s: float = JUDGE_TIMEOUT_S
    # S11G1-04 / S11G1-10 (defaults keep the registered Anthropic study unchanged)
    answer_provider: str = "anthropic"
    index_reasoning_effort: Optional[str] = None

    @field_validator("answer_effort")
    @classmethod
    def _valid_answer_effort(cls, v: str) -> str:
        if not isinstance(v, str) or v not in ANSWER_EFFORT_CHOICES:
            raise ValueError(f"answer_effort must be one of {ANSWER_EFFORT_CHOICES}, got {v!r}")
        return v

    @field_validator("verifier_effort")
    @classmethod
    def _valid_verifier_effort(cls, v: str) -> str:
        # Which value is allowed depends on answer_provider (checked in _provider_rules).
        if not isinstance(v, str) or v not in VERIFIER_EFFORT_CHOICES:
            raise ValueError(f"verifier_effort must be one of {VERIFIER_EFFORT_CHOICES}, got {v!r}")
        return v

    @field_validator("answer_provider")
    @classmethod
    def _valid_answer_provider(cls, v: str) -> str:
        if not isinstance(v, str) or v not in ANSWER_PROVIDERS:
            raise ValueError(f"answer_provider must be one of {ANSWER_PROVIDERS}, got {v!r}")
        return v

    @field_validator("index_reasoning_effort")
    @classmethod
    def _valid_index_reasoning_effort(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in INDEX_REASONING_EFFORTS:
            raise ValueError(f"index_reasoning_effort must be null or one of {INDEX_REASONING_EFFORTS}, got {v!r}")
        return v

    @model_validator(mode="after")
    def _provider_rules(self) -> "Settings":
        """S11G1-04: anthropic -> verifier_effort 'medium' (unchanged); azure_openai -> verifier_effort 'low'
        and agent_model == verifier_model == 'gpt-5-mini'. Any other combination is refused."""
        if self.answer_provider == "anthropic":
            if self.verifier_effort != "medium":
                raise ValueError(f"verifier_effort is fixed to 'medium' for answer_provider 'anthropic', "
                                 f"got {self.verifier_effort!r}")
        else:
            if self.verifier_effort != "low":
                raise ValueError(f"answer_provider 'azure_openai' requires verifier_effort 'low', "
                                 f"got {self.verifier_effort!r}")
            for name in ("agent_model", "verifier_model"):
                if getattr(self, name) != AZURE_ANSWER_MODEL:
                    raise ValueError(f"answer_provider 'azure_openai' requires {name} {AZURE_ANSWER_MODEL!r}, "
                                     f"got {getattr(self, name)!r}")
        return self

    @field_validator("store_dir", mode="before")
    @classmethod
    def _resolve_store_dir(cls, v: Path | str) -> Path:
        p = Path(v)
        return p if p.is_absolute() else (ROOT / p).resolve()

    @field_validator("agent_max_tokens", "verifier_max_tokens", "tree_reserve_max_tokens")
    @classmethod
    def _positive_tokens(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"max_tokens must be > 0, got {v!r}")
        return v

    @field_validator("agent_timeout_s", "verifier_timeout_s", "judge_timeout_s")
    @classmethod
    def _positive_timeout(cls, v: float) -> float:
        if not math.isfinite(v) or v <= 0:
            raise ValueError(f"timeout must be finite and > 0, got {v!r}")
        return float(v)

    @field_validator("index_mode")
    @classmethod
    def _known_mode(cls, v: str) -> str:
        # R22 P1: PageIndex's own default is now "flash"; we never rely on that default.
        if v not in INDEX_MODES:
            raise ValueError(f"index_mode must be one of {INDEX_MODES}, got {v!r}")
        return v


INDEX_MODES = ("standard", "flash")   # standard = primary (ADR 0006); flash = labelled comparison


def load_settings(path: Path = ROOT / "pi_settings.yaml") -> Settings:
    data = {}
    if Path(path).exists():
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    return Settings(**data)


# --------------------------------------------------------------------------- model routes
# PageIndex commit pinned in requirements_partII.txt (R22 D1). pyproject says 0.2.10,
# which is not a tag, so the commit is the identity we record.
PAGEINDEX_PIN_SHA = "50a71b686d0397df7cb193c33806eb035574b890"

# R22 D2: LiteLLM and Ragas both detect reasoning models BY NAME, so an Azure deployment
# must be named exactly like the model it serves. Anything else is refused at startup.
KNOWN_AZURE_DEPLOYMENTS = ("gpt-5-mini", "gpt-4.1-mini", "o4-mini", "text-embedding-3-small",
                           "gpt-oss-120b")   # gpt-oss-120b: S11G1-13 judge probe
ANTHROPIC_ROUTE, AZURE_ROUTE = "anthropic/", "openai/"


def check_deployment_names(names: dict[str, str]) -> None:
    """Refuse any Azure deployment name outside KNOWN_AZURE_DEPLOYMENTS (role -> name)."""
    bad = {role: n for role, n in names.items() if n not in KNOWN_AZURE_DEPLOYMENTS}
    if bad:
        raise ValueError(f"Unknown Azure deployment name(s) {bad}; allowed exactly: "
                         f"{list(KNOWN_AZURE_DEPLOYMENTS)}. Reasoning detection is by name, "
                         "so the deployment must be named after its model.")


def is_reasoning_model(name: str) -> bool:
    """gpt-5* and o<digit>* are reasoning models (R22 R3)."""
    return bool(re.match(r"(gpt-5|o\d)", name or ""))


def model_route(model: str) -> str:
    """'anthropic' (default route) or 'azure_openai' (opt-in, LiteLLM openai/<deployment>)."""
    if model.startswith(ANTHROPIC_ROUTE):
        return "anthropic"
    if model.startswith(AZURE_ROUTE):
        return "azure_openai"
    raise ValueError(f"PageIndex model {model!r} must start with {ANTHROPIC_ROUTE!r} (default) "
                     f"or {AZURE_ROUTE!r} (opt-in Azure v1 route, ADR 0029 draft); bare names "
                     "would go to PageIndex's own default provider.")


def azure_v1_base_url(endpoint: str) -> str:
    """https://<resource>.openai.azure.com -> https://<resource>.openai.azure.com/openai/v1/"""
    return endpoint.rstrip("/") + "/openai/v1/"


def azure_credentials() -> tuple[str, str]:
    """Endpoint + key from the environment at call time only (never hard-coded or logged)."""
    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT")
    key = os.environ.get("AZURE_OPENAI_API_KEY")
    if not endpoint or not key:
        raise RuntimeError("Azure route selected: set AZURE_OPENAI_ENDPOINT and "
                           "AZURE_OPENAI_API_KEY in .env (see .env.example).")
    if "OPENAI_BASE_URL" in os.environ:
        print("[warn] OPENAI_BASE_URL is set: it redirects every OpenAI call in this process. "
              "The Azure route passes api_base explicitly; unset OPENAI_BASE_URL.", file=sys.stderr)
    return endpoint, key


def require_index_models(s: Settings) -> None:
    """R22 P2: index and summary models must be set explicitly (PageIndex's own defaults
    gpt-6-luna / gpt-6-sol 404 on Azure and are not retried)."""
    for name in ("index_model", "summary_model"):
        if not (getattr(s, name) or "").strip():
            raise ValueError(f"{name} must be set explicitly in pi_settings.yaml")


def index_backend(s: Settings) -> dict:
    """Per-call LiteLLM kwargs for PageIndex's indexing lane (pageindex.utils._llm_backend).

    The dict applies to EVERY call in the lane, so index and summary models must share a
    route (otherwise an Azure key would be sent to Anthropic, or vice versa).
    The returned dict may hold a secret: never log it or write it to a manifest.
    """
    require_index_models(s)
    routes = {model_route(s.index_model), model_route(s.summary_model)}
    if len(routes) != 1:
        raise ValueError("index_model and summary_model must use the same route "
                         f"(got {s.index_model!r} and {s.summary_model!r})")
    if routes == {"anthropic"}:
        if s.index_reasoning_effort is not None:
            raise ValueError("index_reasoning_effort is for the Azure route only (S11G1-10); set it to null "
                             "on the anthropic/ route.")
        return {} if s.litellm_max_tokens is None else {"max_tokens": s.litellm_max_tokens}
    if s.litellm_max_tokens is not None:
        raise ValueError("Azure route: set litellm_max_tokens: null. R22 P4: no max_tokens cap on "
                         "PageIndex calls (hidden reasoning tokens -> finish_reason=length loops).")
    check_deployment_names({"index_model": s.index_model[len(AZURE_ROUTE):],
                            "summary_model": s.summary_model[len(AZURE_ROUTE):]})
    endpoint, key = azure_credentials()
    backend = {"api_base": azure_v1_base_url(endpoint), "api_key": key}
    if s.index_reasoning_effort is not None:
        backend["reasoning_effort"] = s.index_reasoning_effort
    return backend


def s11g_run_paths(root: Path | None = None) -> tuple[Path, Path]:
    """S11G1-09: (ledger, usage log) of the provisional (GPT) arm S11-G, without touching disk.
    The default root is the repo root (ROOT is the pageindex folder). The paid lock stays the shared
    S11 one (eval.s11.ledger.default_s11_paths)."""
    base = Path(root) if root is not None else ROOT.parent
    run_dir = base / "data" / "runs" / "s11g"
    return run_dir / "ledger.jsonl", run_dir / "usage.jsonl"


def installed_pageindex_commit() -> str:
    """Commit of the installed pageindex (pip's direct_url.json), or 'unknown (...)'."""
    from importlib import metadata
    try:
        raw = metadata.distribution("pageindex").read_text("direct_url.json")
    except metadata.PackageNotFoundError:
        return "unknown (not installed)"
    try:
        return json.loads(raw or "{}").get("vcs_info", {}).get("commit_id") or "unknown (not a VCS install)"
    except ValueError:
        return "unknown (unreadable direct_url.json)"


# --------------------------------------------------------------------------- manifest
class DocRecord(BaseModel):
    doc_id: str                         # "<family>@<version>", e.g. "cdsco-gdp@2019"
    family: str                         # stable name for all editions of one guideline
    title: str
    version: str
    effective_date: Optional[date] = None
    superseded: bool = False
    sha256: str
    pdf_path: str                       # content-addressed copy inside store/pdfs
    tree_path: str                      # store/trees/<sha16>.json (PageIndex output, untouched)
    page_count: int
    doc_description: str = ""
    index_mode: str
    index_model: str
    pageindex_version: str
    built_at: datetime
    # Added for R22 (defaults keep older manifests loadable). Never holds a secret.
    summary_model: str = ""
    index_route: str = ""               # "anthropic" | "azure_openai"
    pageindex_commit: str = "unknown"


class Manifest(BaseModel):
    documents: dict[str, DocRecord] = Field(default_factory=dict)

    def by_hash(self, sha: str) -> Optional[DocRecord]:
        return next((d for d in self.documents.values() if d.sha256 == sha), None)


def manifest_path(s: Settings) -> Path:
    return Path(s.store_dir) / "manifest.json"


def load_manifest(s: Settings) -> Manifest:
    p = manifest_path(s)
    if not p.exists():
        return Manifest()
    return Manifest.model_validate_json(p.read_text(encoding="utf-8"))


def save_manifest(s: Settings, m: Manifest) -> None:
    p = manifest_path(s)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(m.model_dump_json(indent=2), encoding="utf-8")
    os.replace(tmp, p)  # atomic: a crash never leaves a half-written manifest


def resolve_edition(m: Manifest, family: str, version: Optional[str] = None,
                    as_of: Optional[date] = None) -> DocRecord:
    """Pick the edition to answer from.
    - explicit version -> exact match
    - as_of date      -> newest edition whose effective_date <= as_of
    - neither         -> newest non-superseded edition
    """
    cands = [d for d in m.documents.values() if d.family == family]
    if not cands:
        raise KeyError(f"No documents registered for family '{family}'")
    if version:
        for d in cands:
            if d.version == version:
                return d
        raise KeyError(f"{family} has no version '{version}' "
                       f"(have: {sorted(d.version for d in cands)})")
    if as_of:
        cands = [d for d in cands if d.effective_date is None or d.effective_date <= as_of]
    else:
        live = [d for d in cands if not d.superseded]
        cands = live or cands
    if not cands:
        raise KeyError(f"No edition of {family} in force on {as_of}")
    return max(cands, key=lambda d: (d.effective_date or date.min, d.built_at))


# --------------------------------------------------------------------------- hashing / pdf
def sha256_file(path: str | Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def text_layer_report(pdf_path: str | Path, min_chars: int = 25) -> dict:
    """Detect scanned / image-only PDFs before spending LLM calls on them."""
    import pdfplumber
    empty, total = 0, 0
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            total += 1
            if len((page.extract_text() or "").strip()) < min_chars:
                empty += 1
    return {"pages": total, "empty_pages": empty,
            "scanned": total > 0 and empty / total > 0.9}


_SPEC = re.compile(r"^\s*\d+(\s*-\s*\d+)?(\s*,\s*\d+(\s*-\s*\d+)?)*\s*$")


def parse_page_spec(spec: str) -> list[int]:
    """'5', '3,7', '5-10', '1-3,7,9-12' -> sorted unique ints (same grammar as
    PageIndex's get_page_content tool)."""
    if not _SPEC.match(spec or ""):
        raise ValueError(f"Bad page spec '{spec}'. Use e.g. '5', '5-8' or '3,7,10-12'.")
    pages: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = (int(x) for x in part.split("-"))
            if a < 1 or b < 1:
                raise ValueError("Page numbers must be >= 1 (1-based physical PDF pages)")
            if a > b:
                raise ValueError(f"Range '{part}' has start > end")
            pages.update(range(a, b + 1))
        else:
            p = int(part)
            if p < 1:
                raise ValueError("Page numbers must be >= 1 (1-based physical PDF pages)")
            pages.add(p)
    return sorted(pages)


def fetch_pages(pdf_path: str | Path, pages: list[int]) -> dict[int, str]:
    """Physical 1-based page numbers -> page text, via PyMuPDF (0-based internally)."""
    import fitz  # PyMuPDF
    out = {}
    with fitz.open(pdf_path) as doc:
        for p in pages:
            if 1 <= p <= doc.page_count:
                out[p] = doc[p - 1].get_text()
    return out


def page_count(pdf_path: str | Path) -> int:
    import fitz
    with fitz.open(pdf_path) as doc:
        return doc.page_count


# --------------------------------------------------------------------------- tree helpers
def load_tree(path: str | Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def iter_nodes(nodes: list[dict], depth: int = 1) -> Iterator[tuple[dict, int]]:
    for n in nodes or []:
        yield n, depth
        yield from iter_nodes(n.get("nodes") or [], depth + 1)


def node_map(structure: list[dict]) -> dict[str, dict]:
    return {n["node_id"]: n for n, _ in iter_nodes(structure) if n.get("node_id")}


def subtree_span(node: dict) -> tuple[int, int]:
    """Page span of a node INCLUDING its descendants.
    In the classic pipeline a parent's own end_index can stop where its first child
    starts, so never trust a parent's end_index to cover the whole chapter."""
    starts, ends = [], []
    for n, _ in iter_nodes([node]):
        if n.get("start_index") is not None:
            starts.append(n["start_index"])
        if n.get("end_index") is not None:
            ends.append(n["end_index"])
    return (min(starts) if starts else None, max(ends) if ends else None)


def _format_key_items(n: dict, key_items_chars: int) -> str:
    if not key_items_chars:
        return ""
    items = [str(x).replace("\n", " ").strip() for x in (n.get("key_items") or []) if str(x).strip()]
    if not items:
        return ""
    joined = "; ".join(items)
    cut = joined[:key_items_chars] + "…" if len(joined) > key_items_chars else joined
    return " · also: " + cut


def _line(n: dict, depth: int, summary_chars: int, key_items_chars: int = 160) -> str:
    a, b = subtree_span(n)
    pages = f"p. {a}" if a == b else f"pp. {a}-{b}"
    also = _format_key_items(n, key_items_chars)
    kids = len(n.get("nodes") or [])
    more = f" [+{kids} sub-sections]" if kids else ""
    s = (n.get("summary") or "").replace("\n", " ").strip()
    if summary_chars and s:
        s = " — " + (s[:summary_chars] + "…" if len(s) > summary_chars else s)
    else:
        s = ""
    return f"{'  ' * (depth - 1)}[{n.get('node_id', '?')}] {n.get('title', '')} ({pages}){also}{more}{s}"


def outline(structure: list[dict], max_depth: int = 2, summary_chars: int = 160,
            char_budget: int = 24000, key_items_chars: int = 160) -> str:
    """Compact, token-cheap view of the tree. Degrades gracefully: if the outline
    is over budget, drop key_items, then summaries, then drop a level."""
    for depth_cap, chars, ki_chars in (
        (max_depth, summary_chars, key_items_chars),
        (max_depth, summary_chars, 0),
        (max_depth, 0, 0),
        (max(1, max_depth - 1), 0, 0),
    ):
        lines = [_line(n, d, chars, ki_chars) for n, d in iter_nodes(structure) if d <= depth_cap]
        text = "\n".join(lines)
        if len(text) <= char_budget:
            return text
    return text[:char_budget] + "\n…(truncated; use get_node to drill down)"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
