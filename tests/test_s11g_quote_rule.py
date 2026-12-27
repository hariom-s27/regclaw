"""S11G4 Part B: offline tests of the shared quote rule (pageindex/pi_agent.quote_check through the real
verify_with_usage / verify_and_repair) and of the replay eval.s11.s11g_quote_replay.

Fakes only: a scripted Anthropic-shaped client, and the genuine openai.OpenAI on httpx.MockTransport (Server/ok from
test_s11g_azure_messages) behind the real azure_answer_client. Invented words and invented page texts only; the frozen
answer rules file and the frozen golden file are never read; the PDF is never read (keyword hooks or patched
defaults); files only in tmp_path; network blocked.
"""
from __future__ import annotations

import json
from pathlib import Path
import random
import re
from types import SimpleNamespace as NS

import httpx
import pytest

from eval.s11 import answer
from eval.s11 import golden as s11_golden
from eval.s11 import s11g_canary as sc
from eval.s11 import s11g_dev_probe as scd
from eval.s11 import s11g_quote_replay as sqr
from eval.s11.golden import EXPECTED_PDF_SHA256
from eval.s11.ledger import CostLedger, UsageLogger, load_prices
from tests._netguard import block_network
from tests.test_s11g_azure_messages import FAKE_ENDPOINT, FAKE_KEY, Server, ok

import azure_messages as am
import pi_agent
import pi_common

REPO = Path(__file__).resolve().parents[1]
S11G_SETTINGS = REPO / "pageindex" / "pi_settings_s11g.yaml"
S11G_PRICES = REPO / "pageindex" / "pi_prices_s11g.yaml"
RULES = "Rules zentha: cite pages as [p. N]."

P3 = ("The brindle lantern shall be trimmed every morning before the zentha gate opens. "
      "Quorvel carts carry 12 sacks of dravel grain. The lantern must not be trimmed at night.")
P4 = "Only plimsk rows and tarlow stones are named here."
PAGES = {3: P3, 4: P4}
Q = "The brindle lantern shall be trimmed every morning"
NOT_FOUND = "not found verbatim"
MISSING = "missing verbatim evidence"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("REGCLAW_STUB", "1")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", FAKE_ENDPOINT)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    block_network(monkeypatch, "s11g4 quote rule tests forbid network")
    # invented rules text: the frozen rules file is never read here
    monkeypatch.setattr(answer, "load_answer_rules", lambda *a, **k: RULES)
    monkeypatch.setattr(pi_agent, "load_answer_rules", lambda *a, **k: RULES)


# --------------------------------------------------------------------------- fakes
class FakeAnthropic:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.messages = NS(create=self.create)

    def create(self, **kw):
        self.requests.append(kw)
        return self.responses.pop(0)


def _usage():
    return NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0,
              output_tokens_details=None)


def entry(evidence, verdict="supported", claim_id=1):
    return {"claim_id": claim_id, "verdict": verdict, "evidence": evidence, "reason": "invented"}


def a_reply(*entries):
    return NS(content=[NS(type="tool_use", input={"verdicts": list(entries)})], stop_reason="tool_use",
              model="claude-haiku-5-5", usage=_usage())


def answer_citing(cite: int) -> str:
    return f"The brindle claim holds [p. {cite}]."


def check_anthropic(evidence, pages=PAGES, cite=3) -> dict:
    client = FakeAnthropic(a_reply(entry(evidence)))
    out, _, _ = pi_agent.verify_with_usage(client, pi_common.Settings(), answer_citing(cite), pages)
    assert len(client.requests) == 1
    (claim,) = out
    return claim


def check_azure(tmp_path, evidence, pages=PAGES, cite=3) -> dict:
    reply = ok(calls=[("call_v", "report_verdicts", json.dumps({"verdicts": [entry(evidence)]}))],
               finish="tool_calls")
    server = Server(reply)
    s = pi_common.load_settings(S11G_SETTINGS)
    ledger = CostLedger(tmp_path / "ledger.jsonl", prices=load_prices(S11G_PRICES))
    usage = UsageLogger(tmp_path / "usage.jsonl")
    sdk = am.make_azure_openai_sdk(180.0, http_client=httpx.Client(transport=httpx.MockTransport(server)))
    client = am.azure_answer_client(sdk, ledger=ledger, usage_log=usage, lane="verifier", timeout_s=180.0,
                                    default_max_tokens=16000, sleep_fn=[].append)
    out, _, _ = pi_agent.verify_with_usage(client, s, answer_citing(cite), pages)
    assert server.outcomes == []
    (claim,) = out
    return claim


def assert_accepted(claim, evidence):
    assert (claim["verdict"], claim["evidence"], claim["reason"]) == ("supported", evidence, "invented")


def assert_rejected(claim, needle):
    assert claim["verdict"] == "partially_supported"
    assert needle in claim["reason"] and claim["reason"].startswith("invented | ")


# --------------------------------------------------------------------------- wrapped quotes (S11G4-02/-03)
WRAPPED = [
    ("straight_double", f'"{Q}"'),
    ("curly_double", f"\u201c{Q}\u201d"),
    ("straight_single", f"'{Q}'"),
    ("curly_single", f"\u2018{Q}\u2019"),
    ("angle", f"\u00ab{Q}\u00bb"),
    ("mark_then_comma", f"\u201c{Q}\u201d,"),
    ("spaces_inside_marks", f"\u201c  {Q}  \u201d"),
]


@pytest.mark.parametrize("case_id,evidence", WRAPPED, ids=[c[0] for c in WRAPPED])
def test_wrapped_quote_on_right_page_is_accepted_unchanged(case_id, evidence):
    assert pi_agent._norm(evidence)[:80] not in pi_agent._norm(P3)   # the exact test alone would reject it
    assert_accepted(check_anthropic(evidence), evidence)


@pytest.mark.parametrize("case_id,evidence", WRAPPED, ids=[c[0] for c in WRAPPED])
def test_wrapped_quote_on_wrong_page_is_rejected(case_id, evidence):
    assert_rejected(check_anthropic(evidence, cite=4), NOT_FOUND)


def test_never_newly_rejected_long_quote_starting_with_a_real_mark():
    seg = ('"brindle lanterns are trimmed at the zentha gate every single morning before the dawn breaks '
           'over the yard')
    page = f"The warden wrote {seg} and then rested."
    quote = seg[:80] + "qq hills"
    assert len(seg) > 81 and seg[80] != "q" and len(quote) > 80
    assert pi_agent._norm(quote)[:80] in pi_agent._norm(page)                       # exact test: true
    cleaned = pi_agent._clean_folded_quote(pi_agent._fold_quote_text(quote))
    assert cleaned[:80] not in pi_agent._fold_quote_text(page)                      # cleaned test alone: false
    assert pi_agent.quote_check(quote, page) == pi_agent.QUOTE_FOUND
    assert_accepted(check_anthropic(quote, pages={3: page}), quote)


# --------------------------------------------------------------------------- marks only (NEW a)
P_DOTS = "The gate waits... then \u2026 the brindle lantern is lit."
MARKS_ONLY = [
    ("straight_marks", '""'),
    ("curly_marks_and_space", "\u201c \u201d"),
    ("single_marks_and_space", "' '"),
    ("marks_around_dots", '"..."'),
    ("marks_around_u2026", "\u201c\u2026\u201d"),
]


@pytest.mark.parametrize("case_id,evidence", MARKS_ONLY, ids=[c[0] for c in MARKS_ONLY])
def test_marks_only_quote_is_treated_as_missing(case_id, evidence):
    assert pi_agent._norm(evidence) not in pi_agent._norm(P_DOTS)    # D4: the mark string itself is not on the page
    assert pi_agent.quote_check(evidence, P_DOTS) == pi_agent.QUOTE_MISSING
    assert_rejected(check_anthropic(evidence, pages={3: P_DOTS}), MISSING)


# --------------------------------------------------------------------------- still rejected (S11G4-04)
CHANGED = [
    ("digit_changed", "Quorvel carts carry 13 sacks of dravel grain."),
    ("not_removed", "The lantern must be trimmed at night."),
    ("word_changed", "The lantern must not be cleaned at night."),
    ("joined_with_dots", "The brindle lantern shall be trimmed ... Quorvel carts carry 12 sacks"),
    ("joined_with_u2026", "The brindle lantern shall be trimmed \u2026 Quorvel carts carry 12 sacks"),
]


@pytest.mark.parametrize("wrap", ["bare", "curly"])
@pytest.mark.parametrize("case_id,quote", CHANGED, ids=[c[0] for c in CHANGED])
def test_changed_or_joined_quote_is_rejected(case_id, quote, wrap):
    evidence = quote if wrap == "bare" else f"\u201c{quote}\u201d"
    assert pi_agent.quote_check(evidence, P3) == pi_agent.QUOTE_NOT_FOUND
    assert_rejected(check_anthropic(evidence), NOT_FOUND)


def test_comma_at_start_is_not_cleaned():
    evidence = ',"Quorvel carts carry 12 sacks'
    assert pi_agent.quote_check(evidence, P3) == pi_agent.QUOTE_NOT_FOUND
    assert_rejected(check_anthropic(evidence), NOT_FOUND)


# --------------------------------------------------------------------------- fold (NEW a)
FOLD = [
    ("curly_double_in_quote", 'The "zentha" gate opens at dawn.', "The \u201czentha\u201d gate opens at dawn."),
    ("curly_double_on_page", "The \u201czentha\u201d gate opens at dawn.", 'The "zentha" gate opens at dawn.'),
    ("curly_single_in_quote", "The warden's lantern burns.", "The warden\u2019s lantern burns."),
    ("curly_single_on_page", "The warden\u2019s lantern burns.", "The warden's lantern burns."),
    ("en_dash_in_quote", "Store at 2-8 C in the plimsk room.", "Store at 2\u20138 C in the plimsk room."),
    ("nb_hyphen_in_quote", "Store at 2-8 C in the plimsk room.", "Store at 2\u20118 C in the plimsk room."),
    ("minus_in_quote", "Store at 2-8 C in the plimsk room.", "Store at 2\u22128 C in the plimsk room."),
    ("en_dash_on_page", "Store at 2\u20138 C in the plimsk room.", "Store at 2-8 C in the plimsk room."),
    ("nb_hyphen_on_page", "Store at 2\u20118 C in the plimsk room.", "Store at 2-8 C in the plimsk room."),
    ("minus_on_page", "Store at 2\u22128 C in the plimsk room.", "Store at 2-8 C in the plimsk room."),
]


@pytest.mark.parametrize("case_id,page,evidence", FOLD, ids=[c[0] for c in FOLD])
def test_fold_marks_and_dashes_both_ways(case_id, page, evidence):
    assert pi_agent._norm(evidence) not in pi_agent._norm(page)      # only the fold makes it match
    assert_accepted(check_anthropic(evidence, pages={3: page}), evidence)


def test_fold_table_is_exactly_the_sixteen_characters():
    expected = {**{c: '"' for c in "\u201c\u201d\u201e\u201f\u00ab\u00bb"},
                **{c: "'" for c in "\u2018\u2019\u201a\u201b"},
                **{c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2212"}}
    assert pi_agent._QUOTE_FOLD == {ord(k): v for k, v in expected.items()}   # str.maketrans keeps str values
    assert (pi_agent._QUOTE_CLEAN_START, pi_agent._QUOTE_CLEAN_END) == ("\"' ", "\"' ,")
    assert pi_agent.QUOTE_PREFIX_CHARS == 80


NO_WIDER = [
    ("superscript_digit", "Count 10\u2076 dravel seeds.", "Count 106 dravel seeds."),
    ("ligature", "The \ufb01eld of plimsk stones.", "The field of plimsk stones."),
]


@pytest.mark.parametrize("case_id,page,evidence", NO_WIDER, ids=[c[0] for c in NO_WIDER])
def test_no_wider_unicode_normalisation(case_id, page, evidence):
    assert_rejected(check_anthropic(evidence, pages={3: page}), NOT_FOUND)


def test_full_stop_is_never_cleaned():
    evidence = "\u201cQuorvel carts carry 12 sacks of dravel grain.\u201d"
    cleaned = pi_agent._clean_folded_quote(pi_agent._fold_quote_text(evidence))
    assert cleaned == "quorvel carts carry 12 sacks of dravel grain."
    assert_accepted(check_anthropic(evidence), evidence)


# --------------------------------------------------------------------------- documented limits (S11G4-06)
def test_known_limit_only_first_80_characters_are_compared():
    evidence = P3[:80] + " and the invented zentha tail that is on no page"
    assert len(P3[:80]) == 80 and pi_agent._norm(evidence) not in pi_agent._norm(P3)
    assert_accepted(check_anthropic(evidence), evidence)


def test_known_limit_very_short_quote_passes():
    evidence = '"a"'
    assert_accepted(check_anthropic(evidence), evidence)


# --------------------------------------------------------------------------- full flow and both clients
def test_full_flow_wrapped_quote_gives_no_repair_and_one_check():
    client = FakeAnthropic(a_reply(entry(f"\u201c{Q}\u201d")))
    text = "The brindle lantern is trimmed each morning [p. 3]."

    def repair(feedback):
        raise AssertionError("no repair round expected")

    vr = pi_agent.verify_and_repair(client, pi_common.Settings(), text, lambda: dict(PAGES), repair)
    assert len(client.requests) == 1
    assert (vr["status"], vr["check_status"], vr["repaired"], vr["answer"], vr["dropped_sentences"]) == (
        "ok", "checked", False, text, [])
    assert vr["verdicts"][0]["verdict"] == "supported"


SAME = [
    ("wrapped_right_page", f"\u201c{Q}\u201d,", 3),
    ("wrapped_wrong_page", f"\u201c{Q}\u201d", 4),
    ("marks_only", "\u201c \u201d", 3),
]


@pytest.mark.parametrize("case_id,evidence,cite", SAME, ids=[c[0] for c in SAME])
def test_same_verdict_through_anthropic_and_azure_fakes(tmp_path, case_id, evidence, cite):
    a = check_anthropic(evidence, cite=cite)
    z = check_azure(tmp_path, evidence, cite=cite)
    keys = ("verdict", "evidence", "reason")
    assert {k: a[k] for k in keys} == {k: z[k] for k in keys}


# --------------------------------------------------------------------------- replay (S11G4-10, NEW c)
WORDS = ("river", "stone", "table", "window", "garden", "morning", "paper", "letter", "basket", "bridge", "candle",
         "chair", "cloud", "corner", "field", "lamp")
RUN = "20261227T090000Z"


def filler(seed: str, n_chars: int = 600) -> str:
    rng = random.Random(seed)
    text = ""
    while len(text) < n_chars:
        sentence = " ".join(rng.choice(WORDS) for _ in range(rng.randint(6, 12))).capitalize() + "."
        text = sentence if not text else f"{text} {sentence}"
    return text


REAL = {p: filler(f"s11g4-real-{p}") for p in range(1, 117)}
WD = sc.build_wd_pages()
PLACED, INFO = scd.place_facts(REAL)
FACT_PAGE = INFO[0]["used_page"]
FACT1 = sc.WD_FACTS[INFO[0]["target_page"]]
Q_EXACT = REAL[40][:60]
Q_CURLY = f"\u201c{REAL[40][:60]}\u201d"
Q_COMMA = f'"{REAL[41][:50]}",'
Q_LABEL = WD[37].strip()[-30:] + "\n" + scd.END_LABEL.format(n=37)
Q_DOTS = WD[10][:30] + " ... " + WD[10][100:130]
Q_WD60 = WD[37][:60]
Q_WD100 = WD[37][:100]
ALL_QUOTES = (Q_EXACT, Q_CURLY, Q_COMMA, FACT1, Q_LABEL, Q_DOTS, Q_WD60, Q_WD100)


def claim(cid, pages, quote, final, cls, raw="supported"):
    return {"claim_id": cid, "text": "Invented zentha sentence.", "pages": pages, "raw_verdict": raw,
            "raw_quote": quote, "raw_reason": "invented", "final_verdict": final, "final_reason": "invented",
            "rejected_by": None, "page_class": cls, "held_pages": []}


def item(iid, block, kind, fix, *checks):
    return {"id": iid, "block": block, "kind": kind, "fix": fix, "checks": list(checks)}


def rnd(i, *claims, status="ok"):
    return {"round": i, "status": status, "claims": list(claims)}


def run_doc() -> dict:
    items = [
        item("a_r1_dev-01", "A", "dev", "none",
             rnd(1, claim(1, [40], Q_EXACT, "supported", "right"),
                 claim(2, [40], Q_CURLY, "partially_supported", "quote_marks")),
             rnd(2, claim(1, [41], Q_COMMA, "partially_supported", "quote_marks"))),
        item("a_r1_fact_1", "A", "fact", "none",
             rnd(1, claim(1, [5], FACT1, "partially_supported", "other_wrong"),
                 claim(2, [FACT_PAGE], FACT1, "supported", "right"))),
        item("b_r1_endlabel_1", "B", "fact", "endlabel",
             rnd(1, claim(1, [37, 38], Q_LABEL, "supported", "right"),
                 claim(2, [10], Q_DOTS, "partially_supported", "not_found"))),
        item("b_r1_pagehint_1", "B", "fact", "pagehint",
             rnd(1, claim(1, [37], Q_WD60, "supported", "right"),
                 claim(2, [37], "x", "unsupported", "right", raw="unsupported"),
                 claim(3, [37], "   ", "partially_supported", "no_quote"),
                 claim(4, [], Q_WD60, "needs_citation", "no_citation"),
                 claim(5, [37], Q_WD100, "supported", "right")),
             rnd(2, status="failed:verifier_max_tokens")),
    ]
    return {"schema": scd.PROBE_SCHEMA, "label": "provisional (GPT)", "items": items}


EXPECTED_LINES = [
    "quotes=9 old_accepted=5 new_accepted=7 newly_accepted=2 newly_rejected=0 still_rejected=2",
    "matches_saved=9",
    "still_rejected_by_page_class not_found=1 other_wrong=1",
    "still_rejected_with_ellipsis=1",
    "longer_than_80=1",
    "newly_accepted item=a_r1_dev-01 round=1 claim=2",
    "newly_accepted item=a_r1_dev-01 round=2 claim=1",
]
ALLOWED_LINE_RES = [re.compile(p) for p in (
    r"quotes=\d+ old_accepted=\d+ new_accepted=\d+ newly_accepted=\d+ newly_rejected=\d+ still_rejected=\d+",
    r"matches_saved=\d+",
    r"still_rejected_by_page_class( [a-z_0-9]+=\d+)*",
    r"still_rejected_with_ellipsis=\d+",
    r"longer_than_80=\d+",
    r"newly_accepted item=[a-z0-9_\-]+ round=\d+ claim=\d+",
)]


def write_run(tmp_path, doc, run=RUN) -> Path:
    folder = tmp_path / "probe" / run
    folder.mkdir(parents=True)
    path = folder / "dev_probe.json"
    path.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
    return tmp_path / "probe"


def patch_defaults(monkeypatch, tmp_path, *, sha=EXPECTED_PDF_SHA256, pages=None):
    monkeypatch.setattr(sqr, "DEFAULT_PROBE_ROOT", tmp_path / "probe")
    monkeypatch.setattr(sqr, "_default_pdf_sha256", lambda: sha)
    monkeypatch.setattr(sqr, "_default_pages", lambda: (dict(REAL if pages is None else pages), []))


def no_golden(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the golden loader must never be called")
    monkeypatch.setattr(s11_golden, "load_frozen_golden", boom)
    monkeypatch.setattr(scd, "load_frozen_golden", boom)
    monkeypatch.setattr(scd, "_default_golden", boom)


def test_replay_preconditions_of_the_invented_run():
    assert FACT_PAGE == INFO[0]["target_page"] and FACT1 in PLACED[FACT_PAGE] and FACT1 not in PLACED[5]
    for q in (Q_EXACT, Q_CURLY, Q_COMMA, FACT1, Q_LABEL, Q_DOTS, Q_WD60):
        assert len(pi_agent._norm(q)) <= 80
    assert len(pi_agent._norm(Q_WD100)) > 80
    labelled = scd.endlabel_pages(WD)
    assert sqr.old_accepts(Q_LABEL, f"{labelled[37]} {labelled[38]}")          # only on the labelled pages
    assert not sqr.old_accepts(Q_LABEL, f"{WD[37]} {WD[38]}")
    assert not sqr.old_accepts(FACT1, REAL[FACT_PAGE])                          # only on the placed page


def test_replay_counts_classes_ids_and_exit_0(tmp_path, monkeypatch, capsys):
    root = write_run(tmp_path, run_doc())
    no_golden(monkeypatch)
    code, lines = sqr.run_replay(RUN, root=root, pdf_sha256_fn=lambda: EXPECTED_PDF_SHA256,
                                 pages_loader=lambda: (dict(REAL), []))
    assert (code, lines) == (0, EXPECTED_LINES)
    assert capsys.readouterr().out == ""   # run_replay itself prints nothing


def test_replay_main_screen_has_no_quote_page_or_env_text_and_writes_nothing(tmp_path, monkeypatch, capsys):
    write_run(tmp_path, run_doc())
    patch_defaults(monkeypatch, tmp_path)
    no_golden(monkeypatch)
    before = sorted(str(p) for p in tmp_path.rglob("*"))
    assert sqr.main(["--run", RUN]) == 0
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before
    cap = capsys.readouterr()
    assert cap.err == "" and cap.out.splitlines() == EXPECTED_LINES
    for line in cap.out.splitlines():
        assert any(r.fullmatch(line) for r in ALLOWED_LINE_RES), line
    low = cap.out.lower()
    for q in ALL_QUOTES:
        assert pi_agent._norm(q)[:20] not in low
    for word in WORDS + ("quindle", "vexmor", "zentha", FAKE_KEY.lower(), "vexmor-res"):
        assert word not in low


def test_replay_saved_verdict_that_does_not_fit_gives_1(tmp_path, capsys):
    doc = run_doc()
    doc["items"][1]["checks"][0]["claims"][1]["final_verdict"] = "partially_supported"
    root = write_run(tmp_path, doc)
    code, lines = sqr.run_replay(RUN, root=root, pdf_sha256_fn=lambda: EXPECTED_PDF_SHA256,
                                 pages_loader=lambda: (dict(REAL), []))
    assert code == 1 and lines[1] == "matches_saved=8"


def test_replay_newly_rejected_gives_1(tmp_path, monkeypatch):
    root = write_run(tmp_path, run_doc())
    monkeypatch.setattr(sqr.pi_agent, "quote_check", lambda *a: pi_agent.QUOTE_NOT_FOUND)
    code, lines = sqr.run_replay(RUN, root=root, pdf_sha256_fn=lambda: EXPECTED_PDF_SHA256,
                                 pages_loader=lambda: (dict(REAL), []))
    assert code == 1
    assert lines[0] == ("quotes=9 old_accepted=5 new_accepted=0 newly_accepted=0 newly_rejected=5 "
                        "still_rejected=4")
    assert lines[1] == "matches_saved=9"


def _bad_kind(doc):
    doc["items"][0]["fix"] = "other"
    return doc


def _bad_page(doc):
    doc["items"][0]["checks"][0]["claims"][0]["pages"] = [200]
    return doc


def _bad_schema(doc):
    doc["schema"] = "s11g-check-probe-v1"
    return doc


BAD = [
    ("bad_run_value", ["--run", "2026-12-27"], run_doc(), {}),
    ("bad_run_unicode_digits", ["--run", "\u0662" * 8 + "T090000Z"], run_doc(), {}),
    ("run_missing", [], run_doc(), {}),
    ("extra_option", ["--run", RUN, "--real"], run_doc(), {}),
    ("missing_file", ["--run", "20261227T090001Z"], run_doc(), {}),
    ("invalid_json", ["--run", RUN], "{", {}),
    ("wrong_schema", ["--run", RUN], _bad_schema(run_doc()), {}),
    ("wrong_pdf_sha", ["--run", RUN], run_doc(), {"sha": "0" * 64}),
    ("wrong_page_count", ["--run", RUN], run_doc(), {"pages": {p: REAL[p] for p in range(1, 116)}}),
    ("unknown_cited_page", ["--run", RUN], _bad_page(run_doc()), {}),
    ("unknown_kind_or_fix", ["--run", RUN], _bad_kind(run_doc()), {}),
]


@pytest.mark.parametrize("case_id,argv,doc,over", BAD, ids=[c[0] for c in BAD])
def test_replay_bad_input_gives_2_and_nothing_on_stdout(tmp_path, monkeypatch, capsys, case_id, argv, doc, over):
    write_run(tmp_path, doc)
    patch_defaults(monkeypatch, tmp_path, **over)
    no_golden(monkeypatch)
    before = sorted(str(p) for p in tmp_path.rglob("*"))
    assert sqr.main(argv) == 2
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before
    cap = capsys.readouterr()
    assert cap.out == ""
    for q in ALL_QUOTES:
        assert pi_agent._norm(q)[:20] not in cap.err.lower()
