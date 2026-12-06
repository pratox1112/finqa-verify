"""Streamlit demo (P10.2): badges, citations, the saved-answer bundle, live mode, the app."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from finqa.config import Secrets, load_config
from finqa.demo import bundle, live, view
from finqa.eval.runner import RunRefused
from finqa.schemas import Chunk, Claim, Draft, Verdict, VerifiedResult

REPO = Path(__file__).resolve().parents[1]
CHUNK = Chunk(
    chunk_id="k1",
    cik="0000066740",
    ticker="MMM",
    form="10-K",
    fiscal_year=2022,
    period="FY2022",
    section="item-8",
    is_table=True,
    unit_scale=1e6,
    text="Net sales 100 120",
    source_accession="0000066740-23-000014",
)


def claim(cid: str, value: float, chunks: tuple[str, ...] = ("k1",)) -> Claim:
    return Claim(
        claim_id=cid,
        metric="net sales",
        value=value,
        unit="USD",
        period="FY2022",
        chunk_ids=list(chunks),
    )


def draft(claims: list[Claim], qid: str = "q1") -> Draft:
    return Draft(
        question_id=qid,
        retrieval_arm="agentic",
        answer_text="Net sales were $120M.",
        claims=claims,
        answer_claim_id=claims[0].claim_id if claims else None,
        evidence={"k1": CHUNK, "k2": CHUNK.model_copy(update={"chunk_id": "k2"})},
        trace_id="t",
        latency_s=1.0,
        tokens_in=1,
        tokens_out=1,
    )


def v(cid: str, ok: bool | None, rnd: int = 1, check: str = "cited_text") -> Verdict:
    return Verdict(claim_id=cid, ok=ok, check=check, reason=f"round {rnd}: because")


def verified(d: Draft, after: list[Claim], verdicts: list[Verdict], **kw) -> VerifiedResult:
    return VerifiedResult(
        question_id=d.question_id,
        retrieval_arm="agentic",
        verification_arm="grounded",
        claims_before=d.claims,
        claims_after=after,
        verdicts=verdicts,
        revisions_used=kw.get("rev", 0),
        flagged_claim_ids=[],
        latency_s=0,
        tokens_in=0,
        tokens_out=0,
        error=kw.get("error"),
    )


# --- badges -----------------------------------------------------------------------------------


def test_last_round_keeps_only_the_final_checks():
    vs = [v("c1", False, 1), v("c1", True, 2), v("c1", None, 2, "xbrl")]
    assert [x.ok for x in view.last_round(vs)] == [True, None]
    assert view.last_round([]) == []


def test_badges():
    c = claim("c1", 120e6)
    assert view.badge(c, c, [v("c1", True), v("c1", None, check="xbrl")])[0] == "verified"
    assert view.badge(c, c, [v("c1", True), v("c1", False, check="xbrl")])[0] == "unverifiable"
    assert view.badge(c, c, [v("c1", None)]) == (
        "unverifiable",
        "no check could run on this number",
    )
    mark, why = view.badge(c, claim("c1", 100e6), [v("c1", True)])
    assert mark == "revised" and "$100.00M" in why
    assert view.badge(c, None, [])[0] == "revised"
    # a revised number whose check still fails is not reported as revised
    assert view.badge(c, claim("c1", 100e6), [v("c1", False)])[0] == "unverifiable"


@pytest.mark.parametrize(
    ("value", "unit", "text"),
    [
        (394.3e9, "USD", "$394.30B"),
        (5.5e6, "USD", "$5.50M"),
        (12.5, "%", "12.50%"),
        (3.1, "USD/share", "$3.10/share"),
        (0.5, "ratio", "0.5"),
    ],
)
def test_format_value(value, unit, text):
    assert view.format_value(value, unit) == text


def test_edgar_url():
    assert (
        view.edgar_url(CHUNK) == "https://www.sec.gov/Archives/edgar/data/66740/000006674023000014/"
    )


def test_entry_uses_final_claims_and_cites_only_their_chunks():
    d = draft([claim("c1", 100e6), claim("c2", 5.0, ())])
    r = verified(
        d,
        [claim("c1", 120e6), claim("c2", 5.0, ())],
        [v("c1", False, 1), v("c1", True, 2), v("c2", None, 2)],
        rev=1,
    )
    e = view.entry(d, r, kind="dev", question="Q?", company="3M", run_id="run")
    assert [(c["display"], c["badge"]) for c in e["claims"]] == [
        ("$120.00M", "revised"),
        ("$5.00", "unverifiable"),
    ]
    assert e["claims"][0]["is_answer"] and list(e["citations"]) == ["k1"]
    assert e["citations"]["k1"]["url"].endswith("000006674023000014/")
    assert e["revisions_used"] == 1


def test_entry_when_verification_failed_or_missing():
    d = draft([claim("c1", 100e6)])
    failed = view.entry(
        d,
        verified(d, d.claims, [], error="boom"),
        kind="dev",
        question="Q",
        company="3M",
        run_id="r",
    )
    assert failed["claims"][0]["badge"] == "unverifiable" and "boom" in failed["claims"][0]["why"]
    none = view.entry(d, None, kind="dev", question="Q", company="3M", run_id="r")
    assert none["claims"][0]["why"] == "not verified"


def test_long_excerpts_are_cut_at_a_line_break():
    long = CHUNK.model_copy(update={"text": "| a | 1 |\n" * 2000})
    text = view.citation(long)["excerpt"]
    assert len(text) <= view.EXCERPT_CHARS + 2 and text.endswith("| a | 1 |\n…")
    assert view.citation(CHUNK)["excerpt"] == CHUNK.text


# --- bundle -----------------------------------------------------------------------------------


def write_run(root: Path, run_id: str, split: str, with_verified: bool = True) -> Path:
    run = root / run_id
    run.mkdir(parents=True)
    cfg = load_config(REPO / "configs" / "grid" / "r1_v2.yaml").model_dump()
    meta = {"config_name": "r1_v2", "split": split, "config": cfg, "git_commit": "abcdef123"}
    (run / "run_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    d = draft([claim("c1", 120e6)])
    (run / "drafts.jsonl").write_text(d.model_dump_json() + "\n", encoding="utf-8")
    if with_verified:
        r = verified(d, d.claims, [v("c1", True)])
        (run / bundle.VERIFIED_FILE).write_text(r.model_dump_json() + "\n", encoding="utf-8")
    return run


def test_bundle_from_a_dev_run(tmp_path, monkeypatch):
    write_run(tmp_path, "run_dev", "dev")
    monkeypatch.setattr(
        bundle,
        "_dev_context",
        lambda: {"q1": ("Q?", "3M", {"label": "FinanceBench gold answer", "text": "$120M"})},
    )
    b = bundle.build({"dev": ["run_dev"]}, runs_dir=tmp_path)
    assert b["runs"]["run_dev"]["split"] == "dev" and b["runs"]["run_dev"]["commit"] == "abcdef1"
    (e,) = b["entries"]
    assert (e["kind"], e["question"], e["claims"][0]["badge"]) == ("dev", "Q?", "verified")
    path = bundle.write(b, tmp_path / "out" / "bundle.json")
    assert json.loads(path.read_text(encoding="utf-8")) == b


@pytest.mark.parametrize(
    ("split", "kind"),
    [
        ("test", "dev"),
        ("test", "perturbation"),
        ("dev", "restatement"),
        ("rq2_restatements", "dev"),
    ],
)
def test_bundle_refuses_the_wrong_split(tmp_path, split, kind):
    run = write_run(tmp_path, "r", split)
    with pytest.raises(RunRefused):
        bundle.load_run(run, kind)


def test_bundle_needs_v2_results(tmp_path):
    with pytest.raises(RunRefused, match="no verified_grounded"):
        bundle.load_run(write_run(tmp_path, "r", "dev", with_verified=False), "dev")


def test_committed_bundle_is_dev_and_rq2_only():
    b = json.loads(bundle.BUNDLE_PATH.read_text(encoding="utf-8"))
    assert b["entries"]
    assert all(r["split"] != "test" for r in b["runs"].values())
    for e in b["entries"]:
        assert e["kind"] in {"dev", "restatement", "perturbation"} and e["run_id"] in b["runs"]
        for c in e["claims"]:
            assert c["badge"] in {view.VERIFIED, view.REVISED, view.UNVERIFIABLE}


# --- live mode --------------------------------------------------------------------------------


def test_live_needs_an_endpoint_and_the_index(tmp_path):
    ok, missing = live.available(Secrets(_env_file=None), index_dir=tmp_path / "nope")
    assert not ok and "VLLM_BASE_URL" in missing and "search index" in missing
    ok, missing = live.available(
        Secrets(_env_file=None, vllm_base_url="http://localhost:8000/v1"), index_dir=tmp_path
    )
    assert ok and missing == ""


def test_live_answer_drafts_then_verifies():
    seen = {}

    def gen(q, cfg, ctx):
        seen["q"], seen["ctx"] = q, ctx
        return draft([claim("c1", 120e6)], qid=q.question_id)

    def ver(d, cfg, question, cik):
        seen["verify"] = (question, cik)
        return verified(d, d.claims, [v("c1", True)])

    e = live.answer(" Net sales FY2022? ", "3M", "0000066740", generate=gen, verify=ver)
    assert seen["q"].company == "3M" and seen["q"].question == "Net sales FY2022?"
    assert seen["q"].gold_evidence == () and seen["ctx"].run_id == "demo"
    assert seen["verify"] == ("Net sales FY2022?", "0000066740")
    assert e["kind"] == "live" and e["claims"][0]["badge"] == "verified"
    with pytest.raises(ValueError):
        live.answer("  ", "3M", None, generate=gen, verify=ver)


def test_live_uses_the_experiment_r1_v2_settings():
    cfg = load_config(live.LIVE_CONFIG)
    assert (cfg.retrieval.arm, cfg.verification.arm) == ("agentic", "grounded")


# --- the app ----------------------------------------------------------------------------------


def test_app_runs_from_the_bundle_alone():
    """Gate 10: the app opens on "Ask a question" and the saved answers need no model, index
    or network (market data toggle off)."""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(REPO / "app" / "streamlit_app.py"), default_timeout=120).run()
    assert not at.exception
    assert [t.label for t in at.tabs][0] == "Ask a question"
    assert any("Every number gets checked" in m.value for m in at.markdown)
    at.radio(key="collection").set_value("restatement").run()
    assert not at.exception
    assert any("neither is gold" in m.value for m in at.markdown)


def test_example_pill_fills_the_question():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(REPO / "app" / "streamlit_app.py"), default_timeout=120).run()
    at.pills(key="example").set_value("Paypal").run()
    assert at.selectbox(key="company").value == "Paypal"
    assert "PayPal" in at.text_area(key="question").value


# --- filing excerpts --------------------------------------------------------------------------

SEC_TABLE = """**BALANCE SHEETS**

|  | As of 2022 | As of 2022 | As of 2021 | As of 2021 |
| --- | --- | --- | --- | --- |
|  | (In millions) |  |  |  |
| ASSETS |  |  |  |  |
| Cash | $ | 7,776 | $ | 5,197 |
| Investments | 3,092 |  | 4,303 |  |
| Margin | 12.5 | % | (1.2 | )% |
Amounts are unaudited."""


def test_segments_split_text_and_tables():
    kinds = [k for k, _ in view.segments(SEC_TABLE)]
    assert kinds == ["text", "table", "text"]
    assert view.segments("no table here") == [("text", "no table here")]


def test_sec_tables_are_cleaned():
    ((_, rows),) = [s for s in view.segments(SEC_TABLE) if s[0] == "table"]
    assert rows[0] == ["", "As of 2022", "As of 2021"]  # spacer columns dropped
    assert rows[3] == ["Cash", "$7,776", "$5,197"]  # "$" joined to its number
    assert rows[4] == ["Investments", "3,092", "4,303"]
    assert rows[5] == ["Margin", "12.5%", "(1.2)%"]
    assert all(len(r) == 3 for r in rows)


@pytest.mark.parametrize(
    ("cell", "number"),
    [
        ("$7,776", 7776.0),
        ("(1,234)", -1234.0),
        ("12.5%", 12.5),
        ("$(3.5)", -3.5),
        ("Total", None),
        ("", None),
    ],
)
def test_cell_number(cell, number):
    assert view.cell_number(cell) == number


def test_matches_uses_the_table_scale():
    assert view.matches("57,517", [57_517e6], 1e6)
    assert view.matches("12.5%", [12.5], 1e6)  # printed as is
    assert not view.matches("57,517", [52_574e6], 1e6)
    assert not view.matches("0", [0.0], None)


def test_entry_keeps_each_check():
    d = draft([claim("c1", 100e6)])
    r = verified(d, d.claims, [v("c1", True), v("c1", None, check="xbrl")])
    e = view.entry(d, r, kind="dev", question="Q", company="3M", run_id="r")
    assert e["claims"][0]["checks"] == [
        {"check": "cited_text", "ok": True, "reason": "because"},
        {"check": "xbrl", "ok": None, "reason": "because"},
    ]
    assert e["citations"]["k1"]["unit_scale"] == 1e6 and e["citations"]["k1"]["is_table"]
