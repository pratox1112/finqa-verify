"""Restatement detection (ROADMAP P6.1) on the 3M XBRL fixture. No network.

`tests/fixtures/xbrl` holds 3M's real OperatingIncomeLoss, Assets and effective-tax-rate
facts for periods ending 2016-12-31 to 2018-12-31. Its one real conflict is the ASU 2017-07
pension-cost reclassification, which moved 2016 operating income from $7,223M to $7,027M
(2.7%) and 2017 from $7,820M to $7,692M (1.6%) — both below the 10% floor, so the fixture
exercises the floor on real data rather than on invented numbers.

Edge cases that the fixture cannot show (a value revised twice, a value that returns to the
original, a zero original) use clearly synthetic facts, marked as such.
"""

import csv
from pathlib import Path

import pytest

from finqa.ingestion.xbrl import Fact, Metric
from finqa.rq2.restatements import (
    ABSOLUTE_FLOORS,
    MATERIALITY_FLOOR,
    MINIMUM_BASE,
    Case,
    case_for,
    company_cases,
    dedupe_by_metric_period,
    group_by_event,
    is_ratio,
    write_sheet,
)

ROOT = Path(__file__).parent / "fixtures" / "xbrl"
COMPANY = {"company": "3M", "cik": "0000066740"}
OPERATING_INCOME = Metric("operating_income", "USD", "duration", ("OperatingIncomeLoss",))
TOTAL_ASSETS = Metric("total_assets", "USD", "instant", ("Assets",))
EFFECTIVE_TAX_RATE = Metric(
    "effective_tax_rate", "%", "duration", ("EffectiveIncomeTaxRateContinuingOperations",)
)
METRICS = {
    "operating_income": OPERATING_INCOME,
    "total_assets": TOTAL_ASSETS,
    "effective_tax_rate": EFFECTIVE_TAX_RATE,
}

# The fixture's filings, all of which were downloaded and indexed.
FY2016_10K = "0001558370-17-000479"
FY2017_10K = "0001558370-18-000535"
FY2018_10K = "0001558370-19-000470"
FY2019_10K = "0001558370-20-000581"
INDEXED = {FY2016_10K, FY2017_10K, FY2018_10K, FY2019_10K}


def synthetic(values_by_filing: list[tuple[float, str, str]], unit: str = "USD") -> list[Fact]:
    """Facts invented for a test: (value, accession, filed) for one made-up period."""
    return [
        Fact(
            concept="SyntheticConcept",
            unit=unit,
            start="2020-01-01",
            end="2020-12-31",
            value=value,
            accession=accession,
            form="10-K",
            filed=filed,
            fiscal_year=None,
            fiscal_period=None,
        )
        for value, accession, filed in values_by_filing
    ]


def test_the_floor_rejects_revisions_smaller_than_it() -> None:
    # The fixture's largest real revision is 2.7%, so nothing clears the 10% floor.
    assert company_cases(COMPANY, METRICS, INDEXED, root=ROOT, include_ratios=True) == []
    assert MATERIALITY_FLOOR == 0.05


def test_a_lower_floor_finds_the_known_pension_reclassification() -> None:
    cases = company_cases(COMPANY, METRICS, INDEXED, floor=0.01, root=ROOT, include_ratios=True)
    fy2017 = next(
        c for c in cases if (c.period_start, c.period_end) == ("2017-01-01", "2017-12-31")
    )
    assert fy2017.metric == "operating_income"
    assert fy2017.original_value == 7_820_000_000.0
    assert fy2017.restated_value == 7_692_000_000.0
    assert fy2017.original_accession == FY2017_10K
    assert fy2017.restated_accession == FY2019_10K
    assert fy2017.relative_change == pytest.approx(128 / 7820, abs=5e-7)  # stored rounded to 6dp
    assert fy2017.conflict_kind == ""  # never guessed by detection


def test_original_is_the_earliest_indexed_filing_and_restated_the_latest() -> None:
    cases = company_cases(COMPANY, METRICS, INDEXED, floor=0.01, root=ROOT, include_ratios=True)
    fy2016 = next(
        c for c in cases if (c.period_start, c.period_end) == ("2016-01-01", "2016-12-31")
    )
    # Reported unchanged in the FY2016 and FY2017 10-Ks, recast in the FY2018 one.
    assert fy2016.original_value == 7_223_000_000.0
    assert fy2016.original_accession == FY2016_10K
    assert fy2016.restated_value == 7_027_000_000.0
    assert fy2016.restated_accession == FY2018_10K
    assert fy2016.filings == 3
    assert fy2016.distinct_values == 2
    assert fy2016.revised_more_than_once is False


def test_a_period_in_only_one_indexed_filing_is_not_a_case() -> None:
    # Without the recasting filing there is one value left, which no question can contrast.
    assert (
        company_cases(COMPANY, METRICS, {FY2018_10K}, floor=0.01, root=ROOT, include_ratios=True)
        == []
    )


def test_values_in_filings_outside_the_index_are_ignored() -> None:
    # Drop the FY2018 10-K: the remaining two filings both report 2016 as $7,223M.
    cases = company_cases(
        COMPANY, METRICS, INDEXED - {FY2018_10K}, floor=0.01, root=ROOT, include_ratios=True
    )
    assert not [c for c in cases if c.period_end == "2016-12-31"]


def test_instant_metrics_without_a_conflict_produce_nothing() -> None:
    # 3M's Assets are reported consistently in the fixture; instants have no start date.
    cases = company_cases(COMPANY, {"total_assets": TOTAL_ASSETS}, INDEXED, floor=0.001, root=ROOT)
    assert cases == []


def test_ratio_metrics_are_dropped_unless_asked_for() -> None:
    # A tax rate is computed, not a line item in the filing, and it moves whenever either
    # input does, so it is out of the question set by default (DECISIONS 2026-12-01).
    assert is_ratio(EFFECTIVE_TAX_RATE) is True
    assert is_ratio(OPERATING_INCOME) is False
    only_a_ratio = {"effective_tax_rate": EFFECTIVE_TAX_RATE}
    assert company_cases(COMPANY, only_a_ratio, INDEXED, floor=0.001, root=ROOT) == []


def test_a_large_relative_move_on_a_near_zero_base_is_not_material() -> None:
    # Diluted EPS of -0.02 restated to -0.04 doubles in relative terms but moves two cents.
    per_share = Metric("eps_diluted", "USD/share", "duration", ("EarningsPerShareDiluted",))
    group = synthetic([(-0.02, "a", "2021-01-01"), (-0.04, "b", "2022-01-01")], unit="USD/share")
    assert ABSOLUTE_FLOORS["USD/share"] == 0.10
    assert case_for("X", "1", per_share, group, {"a", "b"}, floor=0.05) is None


def test_a_per_share_move_over_the_absolute_floor_is_kept() -> None:
    per_share = Metric("eps_diluted", "USD/share", "duration", ("EarningsPerShareDiluted",))
    group = synthetic([(2.34, "a", "2021-01-01"), (2.54, "b", "2022-01-01")], unit="USD/share")
    case = case_for("X", "1", per_share, group, {"a", "b"}, floor=0.05)
    assert case is not None and case.restated_value == 2.54


def test_units_without_an_absolute_floor_use_the_relative_one_alone() -> None:
    # A dollar amount is held to the 5% floor only: no absolute threshold to clear.
    assert "USD" not in ABSOLUTE_FLOORS
    group = synthetic([(100e6, "a", "2021-01-01"), (120e6, "b", "2022-01-01")])
    assert case_for("X", "1", OPERATING_INCOME, group, {"a", "b"}, floor=0.05) is not None


def test_a_value_that_returns_to_the_original_is_not_a_conflict() -> None:
    group = synthetic(
        [(100e6, "a", "2021-01-01"), (200e6, "b", "2022-01-01"), (100e6, "c", "2023-01-01")]
    )
    assert case_for("X", "1", OPERATING_INCOME, group, {"a", "b", "c"}, floor=0.10) is None


def test_more_than_two_reported_values_is_flagged() -> None:
    group = synthetic(
        [(100e6, "a", "2021-01-01"), (150e6, "b", "2022-01-01"), (200e6, "c", "2023-01-01")]
    )
    case = case_for("X", "1", OPERATING_INCOME, group, {"a", "b", "c"}, floor=0.10)
    assert case is not None
    assert case.distinct_values == 3
    assert case.revised_more_than_once is True
    assert case.original_value == 100e6 and case.restated_value == 200e6


def test_a_zero_original_is_skipped_rather_than_dividing_by_zero() -> None:
    group = synthetic([(0.0, "a", "2021-01-01"), (500e6, "b", "2022-01-01")])
    assert case_for("X", "1", OPERATING_INCOME, group, {"a", "b"}, floor=0.10) is None


def test_a_dollar_base_below_the_minimum_is_a_tagging_artifact_not_a_restatement() -> None:
    # Amcor's Q3 FY2019 10-Q tags net income as -34 dollars (a pre-merger shell entity)
    # against $112.6M later: a 3,311,765x "change" (DECISIONS 2026-12-01).
    assert MINIMUM_BASE["USD"] == 1_000_000.0
    group = synthetic([(-34.0, "a", "2021-01-01"), (112_600_000.0, "b", "2022-01-01")])
    assert case_for("X", "1", OPERATING_INCOME, group, {"a", "b"}, floor=0.05) is None


def test_a_dollar_base_over_the_minimum_is_kept() -> None:
    group = synthetic([(2_000_000.0, "a", "2021-01-01"), (3_000_000.0, "b", "2022-01-01")])
    assert case_for("X", "1", OPERATING_INCOME, group, {"a", "b"}, floor=0.05) is not None


def test_units_without_a_base_floor_are_not_held_to_one() -> None:
    # A per-share value of $2.34 is a real line item; only dollars have a base floor.
    assert "USD/share" not in MINIMUM_BASE
    per_share = Metric("eps_diluted", "USD/share", "duration", ("EarningsPerShareDiluted",))
    group = synthetic([(2.34, "a", "2021-01-01"), (2.54, "b", "2022-01-01")], unit="USD/share")
    assert case_for("X", "1", per_share, group, {"a", "b"}, floor=0.05) is not None


def make_case(metric: str, concept: str, filings: int, end: str = "2022-12-31") -> Case:
    return Case(
        company="X",
        cik="1",
        metric=metric,
        concept=concept,
        unit="USD",
        period_start="2022-01-01",
        period_end=end,
        original_value=100.0,
        original_accession="a",
        original_form="10-K",
        original_filed="2023-01-01",
        restated_value=200.0,
        restated_accession="b",
        restated_form="10-K",
        restated_filed="2024-01-01",
        relative_change=1.0,
        filings=filings,
        distinct_values=2,
        revised_more_than_once=False,
    )


def test_one_metric_and_period_keeps_the_concept_with_the_most_filings() -> None:
    kept = make_case("revenue", "Revenues", filings=3)
    dropped = make_case("revenue", "RevenueFromContractWithCustomer", filings=2)
    assert dedupe_by_metric_period([dropped, kept]) == [kept]
    assert dedupe_by_metric_period([kept, dropped]) == [kept]  # order does not matter


def test_events_group_the_metrics_of_one_company_and_period() -> None:
    revenue = make_case("revenue", "Revenues", filings=2)
    gross_profit = make_case("gross_profit", "GrossProfit", filings=2)
    other_period = make_case("revenue", "Revenues", filings=2, end="2021-12-31")
    events = group_by_event([revenue, gross_profit, other_period])
    assert len(events) == 2
    assert set(events[("X", "2022-01-01", "2022-12-31")]) == {revenue, gross_profit}


def test_the_sheet_leaves_conflict_kind_and_notes_for_a_person(tmp_path: Path) -> None:
    path = write_sheet([make_case("revenue", "Revenues", filings=2)], tmp_path / "sheet.csv")
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    assert len(rows) == 1
    assert rows[0]["conflict_kind"] == ""
    assert rows[0]["notes"] == ""
    assert rows[0]["original_accession"] == "a"
    assert rows[0]["restated_value"] == "200.0"


def test_the_sheet_has_a_header_even_with_no_cases(tmp_path: Path) -> None:
    path = write_sheet([], tmp_path / "empty.csv")
    header = path.read_text(encoding="utf-8").splitlines()[0]
    assert "conflict_kind" in header and "notes" in header
