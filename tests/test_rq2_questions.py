"""The RQ2a question set (ROADMAP P6.2). No network: every case here is made by hand."""

import json
from pathlib import Path

import pytest

from finqa.rq2.questions import (
    CAP_PER_COMPANY,
    EXCLUDED,
    MIN_MATCH_DIGITS,
    QUESTION_TYPE,
    RestatementQuestion,
    absolute_change,
    ask,
    build,
    chunk_text,
    doc_names,
    headline,
    is_printed,
    load,
    load_questions,
    months_between,
    period_label,
    possessive,
    printed_forms,
    question_id,
    retrievable,
    select,
    spot_check_kinds,
    write_jsonl,
)
from finqa.rq2.restatements import Case, group_by_event

LABELS = {"operating_income": "operating income", "revenue": "revenue", "total_assets": "assets"}


def case(
    company: str = "3M",
    metric: str = "operating_income",
    start: str | None = "2016-01-01",
    end: str = "2016-12-31",
    change: float = 0.2,
    original: str = "acc-1",
    restated: str = "acc-2",
    values: tuple[float, float] = (100.0, 120.0),
) -> Case:
    return Case(
        company=company,
        cik="0000066740",
        metric=metric,
        concept="OperatingIncomeLoss",
        unit="USD",
        period_start=start,
        period_end=end,
        original_value=values[0],
        original_accession=original,
        original_form="10-K",
        original_filed="2017-02-09",
        restated_value=values[1],
        restated_accession=restated,
        restated_form="10-K",
        restated_filed="2019-02-07",
        relative_change=change,
        filings=2,
        distinct_values=2,
        revised_more_than_once=False,
    )


# --- How a period is said -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ("2016-01-01", "2016-12-31", "fiscal year 2016"),
        ("2017-01-01", "2017-12-30", "fiscal year 2017"),  # 52/53-week year, still a year
        ("2018-01-01", "2018-03-31", "the three months ended March 31, 2018"),
        ("2017-01-01", "2017-07-01", "the six months ended July 1, 2017"),
        ("2016-01-01", "2016-09-30", "the nine months ended September 30, 2016"),
        (None, "2017-12-31", "as of December 31, 2017"),
    ],
)
def test_the_period_is_said_the_way_a_filing_says_it(
    start: str | None, end: str, expected: str
) -> None:
    assert period_label(start, end) == expected


def test_a_span_with_no_word_for_it_falls_back_to_its_dates() -> None:
    # A one-month stub period (a transition period, a part-year after a fiscal-year change)
    # is a real duration, but no filing calls it anything, so the question gives the dates.
    assert months_between("2016-01-01", "2016-02-10") == 1
    assert period_label("2016-01-01", "2016-02-10") == (
        "the period from January 1, 2016 to February 10, 2016"
    )
    assert months_between(None, "2016-12-31") is None  # an instant has no length


def test_a_company_name_ending_in_s_takes_a_bare_apostrophe() -> None:
    assert possessive("General Mills") == "General Mills'"
    assert possessive("3M") == "3M's"


# --- The question ---------------------------------------------------------------------------


def test_the_question_names_no_filing() -> None:
    text = ask(case(), LABELS)
    assert text == "What was 3M's operating income for fiscal year 2016?"
    for word in ("10-K", "10-Q", "acc-1", "acc-2", "restated", "as reported"):
        assert word not in text  # the ambiguity is the experiment (DECISIONS 2026-12-01)


def test_a_balance_sheet_question_reads_as_of_rather_than_for() -> None:
    assert ask(case(metric="total_assets", start=None), LABELS) == (
        "What was 3M's assets as of December 31, 2016?"
    )


def test_ids_are_stable_and_separate_a_year_from_the_quarter_ending_with_it() -> None:
    year = question_id(case(start="2018-01-01", end="2018-12-31"))
    quarter = question_id(case(start="2018-10-01", end="2018-12-31"))
    assert year == "rq2_3m_20181231_12m_operating_income"
    assert quarter == "rq2_3m_20181231_3m_operating_income"
    assert question_id(case(start=None, end="2018-12-31")).endswith("_inst_operating_income")


# --- Selection ------------------------------------------------------------------------------


def test_one_question_per_event_asks_about_the_largest_move() -> None:
    small = case(metric="revenue", change=0.06)
    large = case(metric="operating_income", change=0.31)
    assert headline([small, large]) is large


def test_events_are_ranked_by_how_many_dollars_moved_not_by_percent() -> None:
    # The small line item moves 90%, the large one 10%: the large one is the restatement a
    # reader would notice, and relative ranking is what promoted the Amcor artifact.
    big = case(end="2017-12-31", start="2017-01-01", change=0.10, values=(1e9, 1.1e9))
    showy = case(end="2016-12-31", start="2016-01-01", change=0.90, values=(2e6, 3.8e6))
    assert absolute_change(big) > absolute_change(showy)
    ranked = select(group_by_event([big, showy]), cap=1, require_retrievable=False)
    assert [c.period_end for c in ranked] == ["2017-12-31"]


def test_at_most_cap_events_per_company_biggest_first() -> None:
    cases = [
        case(end="2016-12-31", start="2016-01-01", values=(100.0, 110.0)),
        case(end="2017-12-31", start="2017-01-01", values=(100.0, 400.0)),
        case(end="2018-12-31", start="2018-01-01", values=(100.0, 250.0)),
    ]
    kept = select(group_by_event(cases), cap=2, require_retrievable=False)
    assert [c.period_end for c in kept] == ["2017-12-31", "2018-12-31"]


def test_the_cap_applies_per_company_not_overall() -> None:
    cases = [
        case(company="A", end="2016-12-31", start="2016-01-01", values=(100.0, 900.0)),
        case(company="A", end="2017-12-31", start="2017-01-01", values=(100.0, 800.0)),
        case(company="A", end="2018-12-31", start="2018-01-01", values=(100.0, 700.0)),
        case(company="B", end="2016-12-31", start="2016-01-01", values=(100.0, 110.0)),
    ]
    kept = select(group_by_event(cases), cap=2, require_retrievable=False)
    assert sorted(c.company for c in kept) == ["A", "A", "B"]  # B's small move survives
    assert CAP_PER_COMPANY == 2


def test_selection_does_not_depend_on_event_order() -> None:
    cases = [
        case(end="2016-12-31", start="2016-01-01", values=(100.0, 140.0)),
        case(end="2017-12-31", start="2017-01-01", values=(100.0, 140.0)),  # tie, broken by period
    ]
    forward = select(group_by_event(cases), cap=1, require_retrievable=False)
    backward = select(group_by_event(list(reversed(cases))), cap=1, require_retrievable=False)
    assert len(forward) == 1
    assert [c.period_end for c in forward] == [c.period_end for c in backward]


# --- Building and writing -------------------------------------------------------------------


MANIFEST = [
    {
        "company": "3M",
        "accession": "acc-1",
        "form": "10-K",
        "fiscal_year": "2016",
        "fiscal_period": "FY",
    },
    {
        "company": "3M",
        "accession": "acc-2",
        "form": "10-Q",
        "fiscal_year": "2019",
        "fiscal_period": "Q2",
    },
]


def test_doc_names_follow_financebench_naming() -> None:
    docs = doc_names(MANIFEST)
    assert docs["acc-1"] == ("3M_2016_10K", 2016, "10k")
    assert docs["acc-2"] == ("3M_2019Q2_10Q", 2019, "10q")


def test_a_question_keeps_both_values_and_both_filings() -> None:
    built = build([case()], LABELS, doc_names(MANIFEST), {})
    assert len(built) == 1
    q = built[0]
    assert (q.original_value, q.restated_value) == (100.0, 120.0)
    assert q.doc_name == "3M_2016_10K" and q.restated_doc_name == "3M_2019Q2_10Q"
    assert q.doc_type == "10k" and q.doc_period == 2016
    assert q.question_type == QUESTION_TYPE
    assert q.conflict_kind == ""  # no spot-check sheet


def kinds_file(tmp_path: Path, *rows: tuple[str, str]) -> Path:
    """A spot-check label file, as data/rq2_conflict_kinds.csv is written."""
    path = tmp_path / "kinds.csv"
    lines = ["question_id,conflict_kind,annotator,dated,evidence"]
    lines += [f"{qid},{kind},ai:test,2026-12-02,because" for qid, kind in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_conflict_kind_comes_from_the_committed_label_file(tmp_path: Path) -> None:
    # The labels live in data/, not in the regenerable sheet under runs/
    # (DECISIONS 2026-12-02): rebuilding the sheet must not erase a judgement.
    qid = question_id(case())
    built = build(
        [case()],
        LABELS,
        doc_names(MANIFEST),
        spot_check_kinds(kinds_file(tmp_path, (qid, "reclassification"))),
    )
    assert built[0].conflict_kind == "reclassification"


def test_an_instant_case_is_labelled_by_its_own_id(tmp_path: Path) -> None:
    qid = question_id(case(start=None))
    assert qid.endswith("_inst_operating_income")
    built = build(
        [case(start=None)],
        LABELS,
        doc_names(MANIFEST),
        spot_check_kinds(kinds_file(tmp_path, (qid, "error_correction"))),
    )
    assert built[0].conflict_kind == "error_correction"


def test_an_unlabelled_question_is_left_blank_not_guessed(tmp_path: Path) -> None:
    built = build(
        [case()],
        LABELS,
        doc_names(MANIFEST),
        spot_check_kinds(kinds_file(tmp_path, ("rq2_someone_else", "unclear"))),
    )
    assert built[0].conflict_kind == ""


def test_a_missing_label_file_is_not_an_error() -> None:
    assert spot_check_kinds(Path("does-not-exist.csv")) == {}


def test_every_shipped_question_carries_a_label() -> None:
    import json

    from finqa.rq2.questions import KINDS_PATH, QUESTIONS_PATH

    kinds = spot_check_kinds(KINDS_PATH)
    questions = [json.loads(line) for line in QUESTIONS_PATH.open(encoding="utf-8")]
    unlabelled = [q["question_id"] for q in questions if q["question_id"] not in kinds]
    assert not unlabelled, f"no spot-check label for {unlabelled}"
    assert set(kinds.values()) <= {"error_correction", "reclassification", "unclear"}


def test_the_runner_question_carries_no_gold_evidence() -> None:
    built = build([case()], LABELS, doc_names(MANIFEST), {})
    runner_question = built[0].to_question()
    assert runner_question.gold_evidence == ()  # these have no FinanceBench gold
    assert runner_question.question_id == built[0].question_id
    assert runner_question.company == "3M"


def test_the_file_round_trips(tmp_path: Path) -> None:
    built = build([case()], LABELS, doc_names(MANIFEST), {})
    path = write_jsonl(built, tmp_path / "rq2.jsonl")
    assert load(path) == built
    assert [q.question_id for q in load_questions(path)] == [built[0].question_id]


def test_every_line_is_one_json_object(tmp_path: Path) -> None:
    path = write_jsonl(build([case()], LABELS, doc_names(MANIFEST), {}), tmp_path / "rq2.jsonl")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert set(json.loads(lines[0])) == set(RestatementQuestion.__dataclass_fields__)


# --- Retrievability: is the value printed where the agent can find it? ----------------------


def chunks(tmp_path: Path, cik: str, accession: str, *lines: str) -> Path:
    """A chunk file holding one filing's text, as the index stores it."""
    folder = tmp_path / cik
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{accession}.jsonl"
    path.write_text(
        "\n".join(json.dumps({"chunk_id": f"c{i}", "text": t}) for i, t in enumerate(lines)),
        encoding="utf-8",
    )
    chunk_text.cache_clear()
    return path


def test_a_value_is_matched_at_the_scale_the_filing_prints_it() -> None:
    # XBRL holds full units; the filing prints millions.
    assert "24,610" in printed_forms(24_610_000_000.0)
    assert "24610" in printed_forms(24_610_000_000.0)
    assert "2.34" in printed_forms(2.34)
    assert "155" in printed_forms(155_000_000.0)


def test_a_sign_is_ignored_because_filings_print_negatives_in_brackets() -> None:
    assert printed_forms(-19_000_000.0) == printed_forms(19_000_000.0)


def test_a_form_too_short_to_be_evidence_is_not_used() -> None:
    # -$2M in a table printed in millions is "2", which matches almost any table
    # (DECISIONS 2026-12-01). Only the thousands form carries enough digits.
    assert MIN_MATCH_DIGITS == 3
    assert "2" not in printed_forms(-2_000_000.0)
    assert "2,000" in printed_forms(-2_000_000.0)
    assert "61" not in printed_forms(61_000_000.0)


def test_a_value_with_no_long_enough_form_counts_as_not_printed(tmp_path: Path) -> None:
    chunks(tmp_path, "1", "acc-1", "| Restructuring | 2 |  | 373 |")
    assert is_printed("1", "acc-1", 2_000_000.0, tmp_path) is False


def test_a_value_printed_in_the_filing_is_retrievable(tmp_path: Path) -> None:
    chunks(tmp_path, "1", "acc-1", "| Total equity | 155 |  |  | 877 |")
    assert is_printed("1", "acc-1", 155_000_000.0, tmp_path) is True


def test_a_value_only_in_xbrl_is_not_retrievable(tmp_path: Path) -> None:
    # Netflix reports GrossProfit in XBRL but never prints "gross profit" in the filing.
    chunks(tmp_path, "1", "acc-1", "| Revenues | 3,286,000 |", "| Cost of revenues | 2,294,121 |")
    assert is_printed("1", "acc-1", 991_879_000.0, tmp_path) is False


def test_a_filing_with_no_chunks_is_not_retrievable(tmp_path: Path) -> None:
    chunk_text.cache_clear()
    assert is_printed("1", "never-indexed", 100.0, tmp_path) is False


def test_a_case_needs_both_values_printed_not_just_one(tmp_path: Path) -> None:
    chunks(tmp_path, "0000066740", "acc-1", "| Net sales | 24,668 |")
    chunks(tmp_path, "0000066740", "acc-2", "| Net sales | 18,565 |")  # not the restated 18,608
    one_sided = case(values=(24_668_000_000.0, 18_608_000_000.0), company="3M")
    assert retrievable(one_sided, tmp_path) is False
    chunks(tmp_path, "0000066740", "acc-2", "| Net sales | 18,608 |")
    assert retrievable(one_sided, tmp_path) is True


def test_an_event_is_represented_by_a_line_item_the_agent_can_find(tmp_path: Path) -> None:
    # The event's largest move is XBRL-only; the smaller, printed one carries the question.
    chunks(tmp_path, "0000066740", "acc-1", "| Net sales | 100 |")
    chunks(tmp_path, "0000066740", "acc-2", "| Net sales | 140 |")
    hidden = case(metric="gross_profit", values=(7e9, 9e9))
    printed = case(metric="revenue", values=(100e6, 140e6))
    kept = select(group_by_event([hidden, printed]), cap=2, root=tmp_path)
    assert [c.metric for c in kept] == ["revenue"]


def test_an_event_with_nothing_printed_is_dropped(tmp_path: Path) -> None:
    chunks(tmp_path, "0000066740", "acc-1", "| nothing useful |")
    chunks(tmp_path, "0000066740", "acc-2", "| nothing useful |")
    assert select(group_by_event([case(values=(100e6, 140e6))]), cap=2, root=tmp_path) == []


def test_the_filter_can_be_turned_off_for_inspection(tmp_path: Path) -> None:
    chunks(tmp_path, "0000066740", "acc-1", "| nothing useful |")
    chunks(tmp_path, "0000066740", "acc-2", "| nothing useful |")
    kept = select(
        group_by_event([case(values=(100e6, 140e6))]),
        cap=2,
        require_retrievable=False,
        root=tmp_path,
    )
    assert len(kept) == 1


def test_a_case_the_spot_check_rejected_is_excluded_by_id(tmp_path: Path) -> None:
    # PepsiCo's FY2019 restructuring is a tagging artifact, not a restatement
    # (DECISIONS 2026-12-01); it is named so the removal is visible, with its reason.
    assert "rq2_pepsico_20191228_12m_restructuring_costs" in EXCLUDED
    assert "Not a restatement" in EXCLUDED["rq2_pepsico_20191228_12m_restructuring_costs"]
    rejected = case(
        company="PepsiCo",
        metric="restructuring_costs",
        start="2018-12-30",
        end="2019-12-28",
        values=(373e6, -2e6),
    )
    assert question_id(rejected) in EXCLUDED
    assert select(group_by_event([rejected]), cap=2, require_retrievable=False) == []
