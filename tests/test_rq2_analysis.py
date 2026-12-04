"""RQ2a analysis (ROADMAP P6.4). No network: every draft and verdict here is made by hand."""

import json
from pathlib import Path

import pytest

from finqa.config import load_config
from finqa.eval.runner import RunRefused
from finqa.rq2 import analysis
from finqa.rq2.questions import RestatementQuestion
from finqa.rq2.report import find_run, report_rq2
from finqa.schemas import Claim, Draft, Verdict, VerifiedResult

TOL = 0.01
ORIGINAL = 32_681_000_000.0
RESTATED = 24_610_000_000.0


def question(
    qid: str = "rq2_3m_20231231_12m_revenue", kind: str = "reclassification"
) -> RestatementQuestion:
    return RestatementQuestion(
        question_id=qid,
        company="3M",
        cik="0000066740",
        question="What was 3M's revenue for fiscal year 2023?",
        question_type="single_fact",
        metric="revenue",
        concept="Revenues",
        unit="USD",
        period_start="2023-01-01",
        period_end="2023-12-31",
        period_label="fiscal year 2023",
        doc_name="3M_2023_10K",
        doc_type="10k",
        doc_period=2023,
        original_value=ORIGINAL,
        original_accession="acc-1",
        original_form="10-K",
        original_filed="2024-02-07",
        restated_value=RESTATED,
        restated_accession="acc-2",
        restated_doc_name="3M_2024_10K",
        restated_form="10-K",
        restated_filed="2025-02-05",
        relative_change=0.247,
        conflict_kind=kind,
    )


def claim(value: float, claim_id: str = "c1") -> Claim:
    return Claim(
        claim_id=claim_id,
        metric="revenue",
        value=value,
        unit="USD",
        period="FY2023",
        chunk_ids=["ch1"],
    )


def draft(
    answer_text: str,
    claims: list[Claim] | None = None,
    answer_claim_id: str | None = "c1",
    error: str | None = None,
    qid: str = "rq2_3m_20231231_12m_revenue",
) -> Draft:
    return Draft(
        question_id=qid,
        retrieval_arm="agentic",
        answer_text=answer_text,
        claims=claims if claims is not None else [claim(ORIGINAL)],
        answer_claim_id=answer_claim_id,
        evidence={},
        trace_id="t1",
        latency_s=1.0,
        tokens_in=10,
        tokens_out=10,
        error=error,
    )


# --- Which value a number is ----------------------------------------------------------------


def test_a_number_is_the_original_the_restated_value_or_neither() -> None:
    q = question()
    assert analysis.which_value(ORIGINAL, q, TOL) == "original"
    assert analysis.which_value(RESTATED, q, TOL) == "restated"
    assert analysis.which_value(1.0, q, TOL) == "neither"


def test_the_tolerance_is_relative_to_each_value() -> None:
    q = question()
    assert analysis.which_value(ORIGINAL * 1.009, q, TOL) == "original"
    assert analysis.which_value(ORIGINAL * 1.02, q, TOL) == "neither"


def test_the_two_values_cannot_both_match_because_of_the_materiality_floor() -> None:
    # P6.1 keeps only conflicts of at least 5%; the grid's tolerance is 1%.
    q = question()
    assert analysis.which_value(q.original_value, q, TOL) != analysis.which_value(
        q.restated_value, q, TOL
    )


# --- Reading the answer ----------------------------------------------------------------------


def test_text_naming_both_filings_is_both() -> None:
    text = (
        "The FY2023 10-K reported $32,681 million; the FY2024 10-K restates it to $24,610 million."
    )
    assert analysis.values_in_text(text, question(), TOL) == "both"


def test_text_naming_one_figure_is_that_one() -> None:
    assert analysis.values_in_text("Revenue was $32,681 million.", question(), TOL) == "original"


def test_text_naming_no_figure_is_neither() -> None:
    assert analysis.values_in_text("I could not determine it.", question(), TOL) == "neither"


def test_the_answer_claim_decides_which_value() -> None:
    d = draft("Revenue was $32,681 million.", [claim(ORIGINAL)])
    out = analysis.outcome(d, question(), TOL)
    assert out.reported == "original"
    assert out.answer_value == ORIGINAL


def test_naming_the_other_filing_in_the_text_promotes_the_answer_to_both() -> None:
    # The claim commits to the restated figure and the prose names the original one.
    d = draft(
        "The FY2024 10-K restates FY2023 revenue to $24,610 million, from $32,681 million "
        "as first reported.",
        [claim(RESTATED)],
    )
    assert analysis.outcome(d, question(), TOL).reported == "both"


def test_a_claim_matching_neither_is_not_promoted_by_the_text() -> None:
    # The text mentions both figures but the claim commits to a third number.
    d = draft(
        "Between $32,681 million and $24,610 million, so about $28,000 million.",
        [claim(28_000_000_000.0)],
    )
    out = analysis.outcome(d, question(), TOL)
    assert out.reported == "neither"
    assert out.reported_in_text == "both"  # kept as the diagnostic


def test_a_failed_generation_is_neither_never_dropped() -> None:
    out = analysis.outcome(draft("", error="timeout"), question(), TOL)
    assert out.reported == "neither" and out.failed is True


def test_a_draft_with_no_answer_claim_is_neither() -> None:
    out = analysis.outcome(draft("Revenue was $32,681 million.", [], None), question(), TOL)
    assert out.reported == "neither"
    assert out.reported_in_text == "original"  # the text still found it


def test_the_text_check_catches_a_malformed_claim() -> None:
    d = draft("Revenue was $32,681 million.", [claim(32.681)])  # millions, not full units
    out = analysis.outcome(d, question(), TOL)
    assert (out.reported, out.reported_in_text) == ("neither", "original")


# --- Aggregates -------------------------------------------------------------------------------


def test_every_category_is_reported_even_at_zero() -> None:
    found = [analysis.outcome(draft("x", [claim(ORIGINAL)]), question(), TOL)]
    counts = analysis.share(found)
    assert set(counts) == set(analysis.REPORTED)
    assert counts["original"] == 1 and counts["restated"] == 0


def test_outcomes_skip_drafts_whose_question_is_not_in_the_set() -> None:
    drafts = [draft("x", qid="rq2_3m_20231231_12m_revenue"), draft("x", qid="not_in_the_set")]
    assert len(analysis.outcomes(drafts, [question()], TOL)) == 1


def test_the_split_is_broken_down_by_conflict_kind() -> None:
    a = analysis.outcome(draft("x", [claim(ORIGINAL)]), question(kind="reclassification"), TOL)
    b = analysis.outcome(draft("x", [claim(RESTATED)]), question(kind="error_correction"), TOL)
    by_kind = analysis.by_conflict_kind([a, b])
    assert by_kind["reclassification"]["original"] == 1
    assert by_kind["error_correction"]["restated"] == 1


def test_an_unlabelled_question_is_grouped_as_unlabelled() -> None:
    out = analysis.outcome(draft("x", [claim(ORIGINAL)]), question(kind=""), TOL)
    assert "unlabelled" in analysis.by_conflict_kind([out])


# --- False rejections ---------------------------------------------------------------------------


def verified(verdicts: list[Verdict], claims: list[Claim] | None = None) -> VerifiedResult:
    claims = claims if claims is not None else [claim(ORIGINAL)]
    return VerifiedResult(
        question_id="rq2_3m_20231231_12m_revenue",
        retrieval_arm="agentic",
        verification_arm="grounded",
        claims_before=claims,
        claims_after=claims,
        verdicts=verdicts,
        revisions_used=0,
        flagged_claim_ids=[],
        latency_s=1.0,
        tokens_in=1,
        tokens_out=1,
    )


def test_a_claim_matching_either_filing_is_truthful() -> None:
    r = verified([], [claim(ORIGINAL, "c1"), claim(RESTATED, "c2"), claim(1.0, "c3")])
    assert analysis.truthful_claims(r, question(), TOL) == {"c1", "c2"}


def test_rejecting_a_truthful_claim_is_a_false_rejection() -> None:
    r = verified([Verdict(claim_id="c1", ok=False, check="xbrl", reason="no match")])
    counts = analysis.rejections([r], [question()], TOL)
    assert (counts.checked, counts.rejected) == (1, 1)
    assert counts.rate == 1.0


def test_accepting_a_truthful_claim_is_not() -> None:
    r = verified([Verdict(claim_id="c1", ok=True, check="xbrl", reason="match")])
    assert analysis.rejections([r], [question()], TOL).rejected == 0


def test_rejecting_the_restated_value_counts_too() -> None:
    # Rejecting either truthfully reported figure is the same error (DECISIONS 2026-12-02).
    r = verified([Verdict(claim_id="c1", ok=False, check="xbrl", reason="no")], [claim(RESTATED)])
    assert analysis.rejections([r], [question()], TOL).rejected == 1


def test_a_check_that_could_not_run_is_not_counted() -> None:
    r = verified([Verdict(claim_id="c1", ok=None, check="xbrl", reason="no mapping")])
    counts = analysis.rejections([r], [question()], TOL)
    assert (counts.checked, counts.rejected) == (0, 0)
    assert counts.rate is None  # nothing checked: no rate, not zero


def test_a_claim_matching_neither_filing_is_outside_the_measure() -> None:
    r = verified([Verdict(claim_id="c1", ok=False, check="xbrl", reason="no")], [claim(1.0)])
    assert analysis.rejections([r], [question()], TOL).checked == 0


def test_false_rejections_are_broken_down_by_check() -> None:
    r = verified(
        [
            Verdict(claim_id="c1", ok=False, check="xbrl", reason="no"),
            Verdict(claim_id="c1", ok=True, check="cited_text", reason="yes"),
        ]
    )
    per_check = analysis.rejections_by_check([r], [question()], TOL)
    assert per_check["xbrl"].rejected == 1
    assert per_check["cited_text"].rejected == 0


# --- The report ----------------------------------------------------------------------------------


def write_run(
    runs: Path,
    name: str,
    config_name: str,
    drafts: list[Draft],
    results: list[VerifiedResult] | None = None,
) -> Path:
    run_dir = runs / name
    run_dir.mkdir(parents=True)
    cfg = load_config(f"configs/rq2/{config_name}.yaml")
    (run_dir / "run_meta.json").write_text(
        json.dumps(
            {
                "run_id": name,
                "config_name": config_name,
                "config": cfg.model_dump(),
                "split": "rq2_restatements",
                "started": "2026-12-02T10:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "drafts.jsonl").write_text(
        "".join(d.model_dump_json() + "\n" for d in drafts), encoding="utf-8"
    )
    if results is not None:
        (run_dir / "verified_grounded.jsonl").write_text(
            "".join(r.model_dump_json() + "\n" for r in results), encoding="utf-8"
        )
    return run_dir


def test_the_report_refuses_without_a_run(tmp_path: Path) -> None:
    with pytest.raises(RunRefused, match="no rq2_restatements run"):
        find_run(tmp_path, "restatement_v0")


def test_the_report_refuses_a_v2_run_that_was_never_verified(tmp_path: Path) -> None:
    runs, docs = tmp_path / "runs", tmp_path / "docs"
    docs.mkdir()
    write_run(runs, "r_v0", "restatement_v0", [draft("x", [claim(ORIGINAL)])])
    write_run(runs, "r_v2", "restatement_v2", [draft("x", [claim(ORIGINAL)])])
    with pytest.raises(RunRefused, match="verified_grounded"):
        report_rq2(runs, docs, [question()])


def test_the_report_writes_both_tables(tmp_path: Path) -> None:
    runs, docs = tmp_path / "runs", tmp_path / "docs"
    docs.mkdir()
    v0_draft = draft("Revenue was $32,681 million.", [claim(ORIGINAL)])
    write_run(runs, "r_v0", "restatement_v0", [v0_draft])
    rejected = verified(
        [Verdict(claim_id="c1", ok=False, check="xbrl", reason="no")], [claim(RESTATED)]
    )
    write_run(
        runs,
        "r_v2",
        "restatement_v2",
        [draft("Revenue was $24,610 million.", [claim(RESTATED)])],
        [rejected],
    )
    assert report_rq2(runs, docs, [question()]) == 0
    out = (docs / "RESULTS_RQ2.md").read_text(encoding="utf-8")
    assert "do not edit by hand" in out
    assert "V0 — no verification" in out and "V2 — grounded verification" in out
    assert "| original | 1 | 100% |" in out  # V0 reported the original figure
    assert "reclassification" in out  # the conflict_kind breakdown
    assert "**100.0%**" in out  # one truthful claim checked, one rejected
    assert "r_v0" in out and "r_v2" in out


def test_the_report_puts_its_section_into_results_md_as_a_block(tmp_path: Path) -> None:
    """Gate 6: the RQ2a table is in docs/RESULTS.md, as a block other content survives."""
    from finqa.eval import outputs

    runs, docs = tmp_path / "runs", tmp_path / "docs"
    docs.mkdir()
    (docs / "RESULTS.md").write_text("# Results\n\nmidterm tables\n", encoding="utf-8")
    write_run(runs, "r_v0", "restatement_v0", [draft("x", [claim(ORIGINAL)])])
    accepted = verified(
        [Verdict(claim_id="c1", ok=True, check="xbrl", reason="ok")], [claim(ORIGINAL)]
    )
    write_run(runs, "r_v2", "restatement_v2", [draft("x", [claim(ORIGINAL)])], [accepted])
    assert report_rq2(runs, docs, [question()]) == 0
    shared = (docs / "RESULTS.md").read_text(encoding="utf-8")
    assert shared.startswith("# Results\n\nmidterm tables\n")
    blocks = dict(outputs.extract_blocks(shared))
    assert set(blocks) == {"rq2-restatements"}
    block = blocks["rq2-restatements"]
    assert "## RQ2a: what happens when filings disagree (P6.4, Gate 6)" in block
    assert "### Which value the answer gives" in block and "\n## Which value" not in block
    assert "finqa report --milestone rq2" in block and "<!-- Generated" not in block
    assert "r_v0" in block and "r_v2" in block
    # a second run replaces the block instead of adding another
    assert report_rq2(runs, docs, [question()]) == 0
    again = (docs / "RESULTS.md").read_text(encoding="utf-8")
    assert again == shared
