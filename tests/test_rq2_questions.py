"""The RQ2a question set (ROADMAP P6.2). No network: every case here is made by hand."""

import json
from pathlib import Path

import pytest

from finqa.rq2.questions import (
    CAP_PER_COMPANY,
    absolute_change,
    QUESTION_TYPE,
    RestatementQuestion,
    ask,
    build,
    doc_names,
    headline,
    load,
    load_questions,
    months_between,
    period_label,
    possessive,
    question_id,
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
    assert [c.period_end for c in select(group_by_event([big, showy]), cap=1)] == ["2017-12-31"]


def test_at_most_cap_events_per_company_biggest_first() -> None:
    cases = [
        case(end="2016-12-31", start="2016-01-01", values=(100.0, 110.0)),
        case(end="2017-12-31", start="2017-01-01", values=(100.0, 400.0)),
        case(end="2018-12-31", start="2018-01-01", values=(100.0, 250.0)),
    ]
    kept = select(group_by_event(cases), cap=2)
    assert [c.period_end for c in kept] == ["2017-12-31", "2018-12-31"]


def test_the_cap_applies_per_company_not_overall() -> None:
    cases = [
        case(company="A", end="2016-12-31", start="2016-01-01", values=(100.0, 900.0)),
        case(company="A", end="2017-12-31", start="2017-01-01", values=(100.0, 800.0)),
        case(company="A", end="2018-12-31", start="2018-01-01", values=(100.0, 700.0)),
        case(company="B", end="2016-12-31", start="2016-01-01", values=(100.0, 110.0)),
    ]
    kept = select(group_by_event(cases), cap=2)
    assert sorted(c.company for c in kept) == ["A", "A", "B"]  # B's small move survives
    assert CAP_PER_COMPANY == 2


def test_selection_does_not_depend_on_event_order() -> None:
    cases = [
        case(end="2016-12-31", start="2016-01-01", values=(100.0, 140.0)),
        case(end="2017-12-31", start="2017-01-01", values=(100.0, 140.0)),  # tie, broken by period
    ]
    forward = select(group_by_event(cases), cap=1)
    backward = select(group_by_event(list(reversed(cases))), cap=1)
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


def test_conflict_kind_comes_from_the_spot_check_sheet(tmp_path: Path) -> None:
    sheet = tmp_path / "sheet.csv"
    sheet.write_text(
        "company,metric,period_start,period_end,conflict_kind\n"
        "3M,operating_income,2016-01-01,2016-12-31,reclassification\n",
        encoding="utf-8",
    )
    built = build([case()], LABELS, doc_names(MANIFEST), spot_check_kinds(sheet))
    assert built[0].conflict_kind == "reclassification"


def test_an_instant_case_matches_the_sheet_despite_its_empty_start(tmp_path: Path) -> None:
    # The sheet writes None as "", so the lookup key has to use "" too.
    sheet = tmp_path / "sheet.csv"
    sheet.write_text(
        "company,metric,period_start,period_end,conflict_kind\n"
        "3M,operating_income,,2016-12-31,error_correction\n",
        encoding="utf-8",
    )
    built = build([case(start=None)], LABELS, doc_names(MANIFEST), spot_check_kinds(sheet))
    assert built[0].conflict_kind == "error_correction"


def test_a_missing_sheet_is_not_an_error() -> None:
    assert spot_check_kinds(Path("does-not-exist.csv")) == {}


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
