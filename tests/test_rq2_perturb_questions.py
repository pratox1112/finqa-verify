"""RQ2b question set (finqa.rq2.perturb_questions): hand-made chunks and XBRL facts, no index."""

from __future__ import annotations

import random
from collections import Counter

from finqa.ingestion.xbrl import Fact, Metric
from finqa.rq2.perturb_questions import (
    Candidate,
    Cell,
    calc_candidates,
    calc_question_text,
    company_candidates,
    find_cell,
    generated_calc_questions,
    generated_questions,
    gold_chunks,
    is_lookup,
    label_matches,
    question_text,
    sample,
    table_cells,
)
from finqa.schemas import Chunk

INCOME = """### Years ended December 31

| (Millions, except per share amounts) | 2018 |  | 2017 |  | 2016 |  |
| --- | --- | --- | --- | --- | --- | --- |
| Net sales | $ | 32,765 | $ | 31,657 | $ | 30,109 |
| Gain on sale of businesses |  | (547) |  | (586) |  | (111) |
| Operating income |  | 7,207 |  | 7,692 |  | 7,027 |
| Provision for income taxes |  | 1,637 |  | 2,679 |  | 1,995 |
| Earnings per share — diluted | $ | 8.89 | $ | 7.93 | $ | 8.16 |
"""

BALANCE = """| (Millions) | 2018 | 2017 |
| --- | --- | --- |
| Inventories, total | 4,366 | 4,034 |
| Total current assets | 13,709 | 14,277 |
"""

METRICS = {
    "revenue": Metric("revenue", "USD", "duration", ("Revenues",), ("revenue", "net sales")),
    "income_tax_expense": Metric(
        "income_tax_expense",
        "USD",
        "duration",
        ("IncomeTaxExpenseBenefit",),
        ("income tax expense", "provision for income taxes"),
    ),
    "inventory": Metric("inventory", "USD", "instant", ("InventoryNet",), ("inventories",)),
}

CIK = "0000066740"
ACC = "0001558370-19-000470"


def chunk(
    i: int, text: str, *, table: bool = True, scale: float | None = 1e6, section: str = "Item 8"
) -> Chunk:
    return Chunk(
        chunk_id=f"{CIK}-{ACC}-item-8-{i}",
        cik=CIK,
        ticker="MMM",
        form="10-K",
        fiscal_year=2018,
        period="FY2018",
        section=section,
        is_table=table,
        unit_scale=scale,
        text=text,
        source_accession=ACC,
    )


def fact(
    concept: str, value: float, start: str | None, end: str = "2018-12-31", acc: str = ACC
) -> Fact:
    return Fact(concept, "USD", start, end, value, acc, "10-K", "2019-02-07", 2018, "FY")


MANIFEST = [
    {
        "cik": CIK,
        "form": "10-K",
        "fiscal_year": "2018",
        "period": "FY2018",
        "period_of_report": "2018-12-31",
        "accession": ACC,
    },
]
COMPANY = {"company": "3M", "cik": CIK}


def test_table_cells_reads_numbers_with_their_row_label() -> None:
    cells = table_cells(INCOME)
    assert Cell("Net sales", 32765.0, 5) in cells
    assert Cell("Gain on sale of businesses", -547.0, 3) in cells  # parentheses: negative
    assert Cell("Earnings per share — diluted", 8.89, 1) in cells
    assert all(c.label != "(Millions, except per share amounts)" for c in cells)  # header row


def test_label_matches_whole_words_only() -> None:
    assert label_matches("Provision for income taxes", ("provision for income taxes",))
    assert label_matches("Inventories, total", ("inventories",))
    assert not label_matches("Net sales growth", ("sales growth rate",))
    assert not label_matches("Deferred revenues", ("revenue",))  # "revenues" is not "revenue"


def test_find_cell_matches_the_scaled_value_in_a_row_naming_the_metric() -> None:
    chunks = [chunk(1, "text only", table=False), chunk(2, INCOME)]
    hit = find_cell(chunks, 1_637_000_000, METRICS["income_tax_expense"].aliases, 3)
    assert hit is not None and hit[0].chunk_id.endswith("-2")
    assert hit[1] == Cell("Provision for income taxes", 1637.0, 4)


def test_find_cell_needs_a_stated_scale_enough_digits_and_the_right_row() -> None:
    aliases = METRICS["revenue"].aliases
    assert find_cell([chunk(1, INCOME, scale=None)], 32_765e6, aliases, 3) is None
    assert find_cell([chunk(1, INCOME)], 32_765e6, aliases, 6) is None  # only 5 digits shown
    assert find_cell([chunk(1, INCOME)], 7_207e6, aliases, 3) is None  # operating income row


def test_find_cell_prefers_item_8() -> None:
    chunks = [chunk(1, INCOME, section="Item 7"), chunk(2, INCOME)]
    hit = find_cell(chunks, 32_765e6, METRICS["revenue"].aliases, 3)
    assert hit is not None and hit[0].section == "Item 8"


def test_company_candidates_keep_original_unrestated_values_found_in_a_table() -> None:
    facts = {
        "Revenues": [
            fact("Revenues", 32_765e6, "2018-01-01"),
            fact("Revenues", 8_000e6, "2018-10-01"),  # a quarter: not annual
            fact("Revenues", 32_765e6, "2018-01-01", acc="0000000000-20-000001"),  # later filing
        ],
        "IncomeTaxExpenseBenefit": [fact("IncomeTaxExpenseBenefit", 1_637e6, "2018-01-01")],
        "InventoryNet": [fact("InventoryNet", 4_366e6, None)],
    }
    drops: Counter[str] = Counter()
    out = company_candidates(
        COMPANY,
        MANIFEST,
        METRICS,
        2015,
        3,
        facts=lambda cik, concept, unit: facts.get(concept, []),
        chunks_for=lambda cik, acc: [chunk(1, INCOME), chunk(2, BALANCE)],
        restated=lambda cik, mm: {("income_tax_expense", "2018-01-01", "2018-12-31")},
        drops=drops,
    )
    assert sorted(c.metric for c in out) == ["inventory", "revenue"]
    assert drops["restated"] == 1
    inv = next(c for c in out if c.metric == "inventory")
    assert inv.cell.label == "Inventories, total" and inv.fiscal_year == 2018


def test_company_candidates_drop_values_no_table_shows() -> None:
    drops: Counter[str] = Counter()
    out = company_candidates(
        COMPANY,
        MANIFEST,
        METRICS,
        2015,
        3,
        facts=lambda cik, concept, unit: (
            [fact("Revenues", 99_999e6, "2018-01-01")] if concept == "Revenues" else []
        ),
        chunks_for=lambda cik, acc: [chunk(1, INCOME)],
        restated=lambda cik, mm: set(),
        drops=drops,
    )
    assert out == [] and drops["no table row shows the value"] == 1


def _cand(metric: str, year: int) -> Candidate:
    return Candidate(
        "3M", CIK, metric, year, ACC, chunk(1, INCOME), Cell("Net sales", 32765.0, 5), "Revenues"
    )


def test_sample_takes_distinct_metrics_spread_over_years_and_is_reproducible() -> None:
    pool = [_cand(m, y) for m in ("a", "b", "c") for y in (2018, 2019, 2020)]
    first = sample(pool, 3, random.Random(7))
    assert len({c.metric for c in first}) == 3
    assert len({c.fiscal_year for c in first}) == 3
    assert first == sample(pool, 3, random.Random(7))
    assert len(sample(pool, 5, random.Random(7))) == 3  # only three metrics exist


def test_generated_question_answer_is_the_table_cell_not_xbrl() -> None:
    c = _cand("revenue", 2018)
    (q,) = generated_questions({"3M": [c]}, METRICS, 5, seed=1)
    assert q.answer == 32_765e6  # cell 32,765 x table scale 1e6
    assert q.chunk_ids == [c.chunk.chunk_id] and q.answer_kind == "lookup"
    assert q.question == "What was 3M's total revenue in FY2018? Answer in USD millions."


def test_question_text_for_balance_sheet_items() -> None:
    assert question_text("Costco", "inventory", "instant", 2019) == (
        "What was the amount of Costco's total inventories at the end of FY2019? "
        "Answer in USD millions."
    )


def test_gold_chunks_needs_each_evidence_item() -> None:
    chunks = [chunk(1, INCOME), chunk(2, BALANCE)]
    ids, found = gold_chunks(
        chunks, [BALANCE, "a page that is nowhere in the filing at all"], 4, 0.6
    )
    assert ids == [chunks[1].chunk_id] and found == 1


def test_is_lookup_allows_financebench_rounding() -> None:
    chunks = [chunk(1, BALANCE)]
    ids = [chunks[0].chunk_id]
    assert is_lookup(chunks, ids, 4_366e6, 0.01)
    assert is_lookup(chunks, ids, 4.37e9, 0.01)  # gold rounded to $4.37B
    assert not is_lookup(chunks, ids, 8_400e6, 0.01)  # a sum of cells: a calculation


# --- generated calculations (DECISIONS 2026-12-01 point 8) -----------------------------------

CURRENT = """| (Millions) | 2018 | 2017 |
| --- | --- | --- |
| Total current assets | 13,709 | 14,277 |
| Total current liabilities | 7,244 | 7,687 |
"""

WITH_WC_ROW = CURRENT + "| Working capital | 6,465 | 6,590 |\n"


def _calc_pair(text: str, a_value: float = 13709.0, b_value: float = 7244.0) -> list[Candidate]:
    c = chunk(3, text)
    return [
        Candidate("3M", CIK, "current_assets", 2018, ACC, c,
                  Cell("Total current assets", a_value, 5), "AssetsCurrent"),
        Candidate("3M", CIK, "current_liabilities", 2018, ACC, c,
                  Cell("Total current liabilities", b_value, 4), "LiabilitiesCurrent"),
    ]  # fmt: skip


def test_calc_candidate_answer_is_the_difference_of_the_two_cells() -> None:
    (c,) = calc_candidates(_calc_pair(CURRENT), 1.2, 0.01)
    assert c.template == "net_working_capital"
    assert c.answer == (13_709 - 7_244) * 1e6
    assert c.chunk_ids == [f"{CIK}-{ACC}-item-8-3"]  # one chunk holds both cells


def test_calc_candidate_dropped_when_the_answer_is_a_cell_of_the_evidence() -> None:
    drops: Counter[str] = Counter()
    assert calc_candidates(_calc_pair(WITH_WC_ROW), 1.2, 0.01, drops) == []
    assert drops["generated_calc: the answer is a cell of the evidence (a lookup)"] == 1


def test_calc_candidate_dropped_when_rounding_after_perturbation_moves_the_answer() -> None:
    # 1,001 - 1,000 = 1; x1.2 prints 1,201 - 1,200 = 1, not 1.2
    text = CURRENT.replace("13,709", "1,001").replace("7,244", "1,000")
    drops: Counter[str] = Counter()
    assert calc_candidates(_calc_pair(text, 1001.0, 1000.0), 1.2, 0.01, drops) == []
    assert drops["generated_calc: rounding after perturbation moves the answer"] == 1


def test_calc_question_text_states_the_definition_and_the_unit() -> None:
    assert calc_question_text("AMD", "free_cash_flow", "duration", 2019) == (
        "What was AMD's free cash flow in FY2019? Define free cash flow as net cash provided by "
        "operating activities less capital expenditure. Answer in USD millions."
    )


def test_generated_calc_questions_carry_both_operands() -> None:
    metrics = {
        "current_assets": Metric("current_assets", "USD", "instant", ("AssetsCurrent",), ()),
    }
    (q,) = generated_calc_questions({"3M": calc_candidates(_calc_pair(CURRENT), 1.2, 0.01)},
                                    metrics, seed=1)  # fmt: skip
    assert q.question_id == "pc-0001" and q.source == "generated_calc"
    assert q.answer_kind == "calculation" and q.operands == [13_709e6, 7_244e6]
    assert "at the end of FY2018" in q.question
