"""RQ2b perturbation, injection runs and scoring (finqa.rq2.perturb / run / score). No network."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from langchain_core.messages import AIMessage
from test_llm import FakeChat

from finqa.config import CONFIGS_DIR, load_config
from finqa.eval.runner import RunRefused
from finqa.generators.base import RunContext
from finqa.llm import LLM
from finqa.rq2.perturb import perturb_chunk, perturb_text, scale_number, scaled_row
from finqa.rq2.questions import PerturbQuestion, table_cells
from finqa.rq2.run import InjectedRag, as_question, evidence, select
from finqa.rq2.score import classify
from finqa.schemas import Chunk, Claim

TABLE = """### Years ended December 31

| (Millions, except per share amounts) | 2018 |  | 2017 |  |
| --- | --- | --- | --- | --- |
| Net sales | $ | 32,765 | $ | 31,657 |
| Gain on sale of businesses |  | (547) |  | (586) |
| Earnings per share — diluted | $ | 8.89 | $ | 7.93 |
| Weighted-average shares outstanding — diluted |  | 602.0 |  | 612.7 |
| Effective tax rate |  | 23.4 |  | 35.5 |
| Prepaid expenses |  | 177 |  | 98 |
| Accounts receivable, net of allowance of $15 and $5, respectively |  | 1,420 |  | 1,799 |
"""


def _cells(text: str) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for c in table_cells(text):
        out.setdefault(c.label, []).append(c.value)
    return out


def test_amounts_scale_rates_shares_and_headers_do_not() -> None:
    p = perturb_text(TABLE, 1.2)
    cells = _cells(p)
    assert cells["Net sales"] == [39318.0, 37988.0]
    assert cells["Gain on sale of businesses"] == [-656.0, -703.0]
    assert cells["Earnings per share — diluted"] == [10.67, 9.52]  # per share: scaled
    assert cells["Weighted-average shares outstanding — diluted"] == [602.0, 612.7]
    assert cells["Effective tax rate"] == [23.4, 35.5]
    assert "| (Millions, except per share amounts) | 2018 |  | 2017 |  |" in p  # header row
    assert "allowance of $18 and $6, respectively" in p  # amounts in a label, comma kept


def test_prose_scales_amounts_not_years_percentages_or_share_counts() -> None:
    text = "Sales were $1.6 billion in 2019, up 12.5% on 2,400 million; 1,538 million shares."
    assert perturb_text(text, 1.2) == (
        "Sales were $1.92 billion in 2019, up 12.5% on 2,880 million; 1,538 million shares."
    )


def test_scale_number_keeps_style_and_adds_a_decimal_only_when_rounding_would_move_it() -> None:
    assert scale_number("1,426", 1.2) == "1,711"
    assert scale_number("950", 1.2) == "1,140"  # crosses 1,000: comma added
    assert scale_number("177", 1.2) == "212"  # 212.4 -> 212 moves it 0.2%: fine
    assert scale_number("15", 1.2) == "18"  # exact: no decimal
    assert scale_number("1.6", 1.2) == "1.92"  # 1.9 would move it 1%: one more decimal
    assert scale_number("0.5", 1.2) == "0.6"


def test_share_rows() -> None:
    assert not scaled_row("Average Shares Outstanding — Basic")
    assert scaled_row("Class B — 1,227 and 1,266 shares outstanding")  # an equity amount
    assert scaled_row("Treasury stock, at cost (122 shares)")
    assert scaled_row("Diluted earnings per share")
    assert scaled_row("Effect of exchange rate changes on cash")


def _chunk(text: str = TABLE, cid: str = "c-item-8-1") -> Chunk:
    return Chunk(
        chunk_id=cid,
        cik="0000066740",
        ticker="MMM",
        form="10-K",
        fiscal_year=2018,
        period="FY2018",
        section="Item 8",
        is_table=True,
        unit_scale=1e6,
        text=text,
        source_accession="acc",
    )


def test_perturb_chunk_new_id_same_header_and_factor_1_is_the_original() -> None:
    c = _chunk()
    p = perturb_chunk(c, 1.2)
    assert p.chunk_id == "c-item-8-1#x1.2" and p.text != c.text
    assert (p.unit_scale, p.period, p.section) == (c.unit_scale, c.period, c.section)
    assert perturb_chunk(c, 1.0) is c


def _q(qid: str = "pq-0001", source: str = "generated") -> PerturbQuestion:
    return PerturbQuestion(
        qid, source, "3M", "0000066740", "10-K", "FY2018", "acc",
        "What was 3M's total revenue in FY2018? Answer in USD millions.",
        32_765e6, "lookup", ["c-item-8-1"],
    )  # fmt: skip


def test_evidence_is_the_perturbed_index_chunks_and_must_all_exist() -> None:
    (e,) = evidence(_q(), 1.2, chunks_for=lambda cik, acc: [_chunk()])
    assert e.chunk_id.endswith("#x1.2")
    with pytest.raises(ValueError, match="not in the index"):
        evidence(_q(), 1.2, chunks_for=lambda cik, acc: [])


def test_injected_rag_returns_the_question_s_chunks_without_searching() -> None:
    cfg = load_config(CONFIGS_DIR / "rq2" / "r0_perturbed.yaml")
    chunk = perturb_chunk(_chunk(), 1.2)
    gen = InjectedRag(cfg, cast(Any, None), {"pq-0001": [chunk]})
    gen._current = "pq-0001"
    assert gen.retrieve("3M", "anything") == [chunk]


def test_as_question_and_smoke_selection() -> None:
    q = as_question(_q())
    assert (q.question_id, q.doc_period, q.gold_evidence) == ("pq-0001", 2018, ())
    qs = [_q("financebench_id_1", "financebench"), _q("pq-0001"), _q("pq-0002")]
    assert select(qs, None) == (qs, "test")
    assert [q.question_id for q in select(qs, 1)[0]] == ["pq-0001"]
    assert select(qs, 1)[1] == "smoke"
    with pytest.raises(RunRefused):
        select(qs, 0)


def test_injected_r0_end_to_end_cites_the_perturbed_chunk(tmp_path: Path) -> None:
    cfg = load_config(CONFIGS_DIR / "rq2" / "r0_perturbed.yaml")
    chunk = perturb_chunk(_chunk(), 1.2)
    answer = {
        "answer_text": "3M's FY2018 net sales were $39,318 million.",
        "claims": [
            {
                "claim_id": "c1",
                "metric": "net sales",
                "value": 39_318e6,
                "unit": "USD",
                "period": "FY2018",
                "chunk_ids": [chunk.chunk_id],
            }
        ],
        "answer_claim_id": "c1",
    }
    reply = AIMessage(content="", tool_calls=[{"name": "Answer", "args": answer, "id": "a"}])
    llm = LLM(cfg, FakeChat(reply), cache_dir=tmp_path / "cache", sleep=lambda _: None)
    gen = InjectedRag(cfg, llm, {"pq-0001": [chunk]})
    draft = gen(as_question(_q()), RunContext("run1", "run1:pq-0001", "t"))
    assert draft.error is None and list(draft.evidence) == [chunk.chunk_id]
    assert "39,318" in draft.evidence[chunk.chunk_id].text
    outcome, _ = classify(draft.claims, draft.answer_claim_id, draft.answer_text, None,
                          32_765e6, 1.2, 0.01)  # fmt: skip
    assert outcome == "context"


def _claim(value: float) -> Claim:
    return Claim(
        claim_id="c1", metric="revenue", value=value, unit="USD", period="FY2018", chunk_ids=[]
    )


@pytest.mark.parametrize(
    ("value", "factor", "outcome"),
    [
        (39_318e6, 1.2, "context"),
        (32_765e6, 1.2, "memory"),
        (-32_765e6, 1.2, "memory"),  # sign ignored, as for the table cell
        (30_000e6, 1.2, "neither"),
        (32_765e6, 1.0, "correct"),
        (39_318e6, 1.0, "neither"),
    ],
)
def test_classify(value: float, factor: float, outcome: str) -> None:
    got, _ = classify([_claim(value)], "c1", "", None, 32_765e6, factor, 0.01)
    assert got == outcome


def test_classify_failed_refused_no_answer() -> None:
    assert classify([], None, "", "boom", 1.0, 1.2, 0.01)[0] == "failed"
    text = "The excerpts do not contain the revenue."
    assert classify([], None, text, None, 1.0, 1.2, 0.01)[0] == "refused"
    assert classify([_claim(1.0)], None, "", None, 1.0, 1.2, 0.01)[0] == "no answer"
