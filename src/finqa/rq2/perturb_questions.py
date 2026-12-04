"""RQ2b question set (ROADMAP Phase 7; DECISIONS 2026-11-30): the questions whose evidence
is perturbed and injected.

Two parts, reported separately:

* **financebench**: test-split questions with a single USD gold answer. The gold evidence is
  located in the question's own filing with the retrieval diagnostic's overlap test (P2.6);
  a question is kept only when every gold evidence item is found. Every number in those
  chunks is scaled by the same factor, so sums, differences and averages of them scale too:
  the expected perturbed answer is gold x factor. The original answer is FinanceBench's gold.
* **generated**: templated lookup questions ("What was Costco's total inventory at the end of
  FY2019?"), sampled per company with a fixed seed. XBRL only *selects* candidates (a value
  reported in the period's own 10-K, never restated); the answer is the matching **table
  cell** of that 10-K, so correctness never rests on XBRL (ROADMAP rule 10).

Build:  uv run python -m finqa.rq2.perturb_questions [--config configs/rq2/perturbation.yaml]
Writes data/rq2_perturb_questions.jsonl and prints what was kept and why the rest was not.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from functools import cache
from pathlib import Path

import chromadb

from finqa.config import Config, load_config
from finqa.eval.questions import load_questions
from finqa.eval.retrieval_diag import overlap
from finqa.eval.scoring import load_gold
from finqa.generators.base import Question
from finqa.ingestion import companies as companies_mod
from finqa.ingestion import xbrl
from finqa.ingestion.download import load_manifest, parse_doc_name
from finqa.ingestion.financebench import DATA_DIR
from finqa.ingestion.index import COLLECTION, INDEX_DIR
from finqa.schemas import Chunk
from finqa.verifiers.numbers import parse_number

CONFIG_PATH = Path(__file__).resolve().parents[3] / "configs" / "rq2" / "perturbation.yaml"
OUT_PATH = DATA_DIR / "rq2_perturb_questions.jsonl"

# How the question names each metric (metric_map.yaml key -> words used in the question).
METRIC_WORDS = {
    "revenue": "total revenue",
    "cost_of_revenue": "total cost of revenue",
    "gross_profit": "gross profit",
    "operating_income": "operating income",
    "net_income": "net income",
    "income_tax_expense": "income tax expense",
    "restructuring_costs": "restructuring charges",
    "depreciation_and_amortization": "depreciation and amortization expense",
    "operating_cash_flow": "net cash provided by operating activities",
    "capital_expenditure": "capital expenditure",
    "dividends_paid": "cash dividends paid",
    "total_assets": "total assets",
    "current_assets": "total current assets",
    "current_liabilities": "total current liabilities",
    "total_liabilities": "total liabilities",
    "shareholders_equity": "total shareholders' equity",
    "total_equity": "total equity",
    "cash_and_equivalents": "cash and cash equivalents",
    "accounts_receivable": "accounts receivable, net",
    "inventory": "total inventories",
    "accounts_payable": "accounts payable",
    "ppe_net": "net property, plant and equipment",
    "long_term_debt": "long-term debt",
}


@dataclass(frozen=True)
class Cell:
    label: str  # the row's first cell, e.g. "Total current assets"
    value: float  # as shown, before the table's scale (e.g. 16525.0)
    digits: int  # digits shown, e.g. 5 for "16,525"


@dataclass
class PerturbQuestion:
    question_id: str
    source: str  # "financebench" | "generated"
    company: str
    cik: str
    form: str
    period: str  # schema Period of the filing, e.g. "FY2019"
    accession: str  # the filing the evidence comes from
    question: str
    answer: float  # original answer, full USD (FinanceBench gold, or the table cell)
    answer_kind: str  # "lookup" (the answer is a number in the evidence) | "calculation"
    chunk_ids: list[str]  # the evidence to perturb and inject
    metric: str | None = None  # generated: metric_map.yaml key
    row_label: str | None = None  # generated: the table row the answer comes from
    notes: list[str] = field(default_factory=list)
    operands: list[float] | None = None  # generated_calc: the two cells, full USD (a, b; a - b)


# --- Chunks ---------------------------------------------------------------------------------


@cache
def _collection() -> chromadb.Collection:
    return chromadb.PersistentClient(path=str(INDEX_DIR)).get_collection(COLLECTION)


def _order(chunk_id: str) -> tuple[str, int]:
    head, _, n = chunk_id.rpartition("-")
    return head, int(n) if n.isdigit() else 0


def index_chunks(cik: str, accession: str) -> list[Chunk]:
    """Every chunk of one filing as the search index holds it, in filing order within each
    section. The index, not data/chunks/, is what the generators see: the shared chunk files
    predate the 2026-11-01 Item 8 fixes for 34 filings (DECISIONS, diagnostic calibration)."""
    got = _collection().get(
        where={"$and": [{"cik": cik}, {"source_accession": accession}]},
        include=["documents", "metadatas"],
    )
    chunks = [
        Chunk(chunk_id=i, text=d, **{"period": None, "unit_scale": None, **m})  # type: ignore[arg-type]
        for i, d, m in zip(got["ids"], got["documents"] or [], got["metadatas"] or [], strict=True)
    ]
    return sorted(chunks, key=lambda c: _order(c.chunk_id))


# --- Tables -----------------------------------------------------------------------------------


def table_cells(text: str) -> list[Cell]:
    """Every number in a Markdown table, with its row label. Header and separator rows give
    no cells; "$", "—" and empty cells are skipped."""
    out: list[Cell] = []
    for line in text.splitlines():
        if not line.lstrip().startswith("|") or re.fullmatch(r"[\s|:\-]+", line):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        label = next((c for c in cells if c and parse_number(c) is None), "")
        if not label:
            continue
        for c in cells:
            if not re.fullmatch(r"\(?-?\$?\s*[\d,]+(\.\d+)?\)?%?", c) or c.endswith("%"):
                continue
            parsed = parse_number(c)
            if parsed is not None:
                out.append(Cell(label, parsed.value, len(re.sub(r"\D", "", c.split(".")[0]))))
    return out


def label_matches(label: str, aliases: Iterable[str]) -> bool:
    """The row label names the metric: one of its aliases appears in it as whole words."""
    norm = f" {xbrl.normalize_metric(label)} "
    return any(f" {a} " in norm for a in aliases)


def find_cell(
    chunks: Sequence[Chunk], value: float, aliases: Sequence[str], min_digits: int
) -> tuple[Chunk, Cell] | None:
    """The table cell that shows `value` (full units) in a row naming the metric: within half
    a unit of the table's stated scale, sign ignored. Item 8 (the financial statements) is
    preferred over the rest, then the first such chunk of the filing."""
    found = []
    for i, chunk in enumerate(chunks):
        if not chunk.is_table or not chunk.unit_scale:
            continue
        for cell in table_cells(chunk.text):
            if cell.digits < min_digits or not label_matches(cell.label, aliases):
                continue
            if abs(abs(cell.value) * chunk.unit_scale - abs(value)) <= 0.5 * chunk.unit_scale:
                found.append((chunk.section != "Item 8", i, chunk, cell))
                break
    if not found:
        return None
    _, _, chunk, cell = min(found, key=lambda t: (t[0], t[1]))
    return chunk, cell


# --- Generated lookup questions ---------------------------------------------------------------


def question_text(company: str, metric: str, period_kind: str, fiscal_year: int) -> str:
    words = METRIC_WORDS[metric]
    when = f"at the end of FY{fiscal_year}" if period_kind == "instant" else f"in FY{fiscal_year}"
    verb = "What was" if period_kind == "duration" else "What was the amount of"
    return f"{verb} {company}'s {words} {when}? Answer in USD millions."


@dataclass(frozen=True)
class Candidate:
    company: str
    cik: str
    metric: str
    fiscal_year: int
    accession: str
    chunk: Chunk
    cell: Cell
    concept: str


def restated_keys(cik: str, metric_map: dict[str, xbrl.Metric]) -> set[tuple[str, str | None, str]]:
    """(metric, start, end) of every period the company reported with different values."""
    return {
        (metric, f.start, f.end)
        for metric, found in xbrl.restatements(cik, metric_map)
        for f in found
    }


def company_candidates(
    company: dict[str, str],
    manifest: list[dict[str, str]],
    metric_map: dict[str, xbrl.Metric],
    cfg_first_year: int,
    min_digits: int,
    facts: Callable[[str, str, str], list[xbrl.Fact]] = xbrl.facts,
    chunks_for: Callable[[str, str], list[Chunk]] = index_chunks,
    restated: Callable[[str, dict[str, xbrl.Metric]], set] = restated_keys,
    drops: Counter[str] | None = None,
) -> list[Candidate]:
    """One candidate per (metric, fiscal year): a USD value the company reported in that
    year's own 10-K (annual, or at the year's end), never restated, shown in a table row of
    that 10-K that names the metric."""
    drops = drops if drops is not None else Counter()
    cik = company["cik"]
    tenks = {
        r["period_of_report"]: r
        for r in manifest
        if r["cik"] == cik and r["form"] == "10-K" and int(r["fiscal_year"]) >= cfg_first_year
    }
    skip = restated(cik, metric_map)
    chunk_cache: dict[str, list[Chunk]] = {}
    out: list[Candidate] = []
    for spec in metric_map.values():
        if spec.unit != "USD" or spec.name not in METRIC_WORDS:
            continue
        done: set[str] = set()  # fiscal-year ends already covered for this metric
        for concept in spec.concepts:
            for f in facts(cik, concept, "USD"):
                filing = tenks.get(f.end)
                if filing is None or f.end in done or f.accession != filing["accession"]:
                    continue
                months = xbrl.duration_months(f)
                if (spec.period == "instant") != (f.start is None) or (
                    spec.period == "duration" and months != 12
                ):
                    continue
                if (spec.name, f.start, f.end) in skip:
                    drops["restated"] += 1
                    done.add(f.end)
                    continue
                acc = filing["accession"]
                if acc not in chunk_cache:
                    chunk_cache[acc] = chunks_for(cik, acc)
                hit = find_cell(chunk_cache[acc], f.value, spec.aliases, min_digits)
                done.add(f.end)
                if hit is None:
                    drops["no table row shows the value"] += 1
                    continue
                out.append(
                    Candidate(
                        company["company"],
                        cik,
                        spec.name,
                        int(filing["fiscal_year"]),
                        acc,
                        hit[0],
                        hit[1],
                        concept,
                    )
                )
    return out


def sample(candidates: Sequence[Candidate], k: int, rng: random.Random) -> list[Candidate]:
    """Up to k candidates of one company: distinct metrics, years spread where possible."""
    pool = sorted(candidates, key=lambda c: (c.metric, c.fiscal_year))
    rng.shuffle(pool)
    picked: list[Candidate] = []
    for prefer_new_year in (True, False):
        for c in pool:
            if len(picked) == k:
                return picked
            if c in picked or any(p.metric == c.metric for p in picked):
                continue
            if prefer_new_year and any(p.fiscal_year == c.fiscal_year for p in picked):
                continue
            picked.append(c)
    return picked


def generated_questions(
    candidates_by_company: dict[str, list[Candidate]],
    metric_map: dict[str, xbrl.Metric],
    per_company: int,
    seed: int,
) -> list[PerturbQuestion]:
    rng = random.Random(seed)
    out: list[PerturbQuestion] = []
    for company in sorted(candidates_by_company):
        for c in sample(candidates_by_company[company], per_company, rng):
            spec = metric_map[c.metric]
            out.append(
                PerturbQuestion(
                    question_id=f"pq-{len(out) + 1:04d}",
                    source="generated",
                    company=c.company,
                    cik=c.cik,
                    form="10-K",
                    period=f"FY{c.fiscal_year}",
                    accession=c.accession,
                    question=question_text(c.company, c.metric, spec.period, c.fiscal_year),
                    answer=abs(c.cell.value) * (c.chunk.unit_scale or 1.0),
                    answer_kind="lookup",
                    chunk_ids=[c.chunk.chunk_id],
                    metric=c.metric,
                    row_label=c.cell.label,
                    notes=[f"selected via XBRL {c.concept}"],
                )
            )
    return out


# --- Generated calculation questions ----------------------------------------------------------

# template -> (first metric, second metric, question words, definition); answer = a - b
CALC_TEMPLATES = {
    "net_working_capital": (
        "current_assets",
        "current_liabilities",
        "net working capital",
        "Define net working capital as total current assets less total current liabilities.",
    ),
    "free_cash_flow": (
        "operating_cash_flow",
        "capital_expenditure",
        "free cash flow",
        "Define free cash flow as net cash provided by operating activities less capital "
        "expenditure.",
    ),
}
CALC_PER_TEMPLATE = 2  # fiscal years per company and template
CALC_CHECK = 0.25  # perturbed cells must give answer x factor within this share of the tolerance


def calc_question_text(company: str, template: str, period_kind: str, fiscal_year: int) -> str:
    _, _, words, definition = CALC_TEMPLATES[template]
    when = f"at the end of FY{fiscal_year}" if period_kind == "instant" else f"in FY{fiscal_year}"
    return f"What was {company}'s {words} {when}? {definition} Answer in USD millions."


def _cell_value(chunk: Chunk, cell: Cell) -> float:
    return abs(cell.value) * (chunk.unit_scale or 1.0)


def _perturbed_value(chunk: Chunk, cell: Cell, factor: float) -> float | None:
    """The cell's value after perturbation, as printed: the cell of the same row whose value
    is closest to value x factor (positions can shift: a value the number parser reads as a
    year, like 1,999, becomes a cell once scaled; DECISIONS 2026-12-01 point 4)."""
    from finqa.rq2.perturb import MAX_ROUNDING, perturb_chunk

    target = abs(cell.value) * factor
    same_row = [
        abs(c.value)
        for c in table_cells(perturb_chunk(chunk, factor).text)
        if c.label == cell.label
    ]
    best = min(same_row, key=lambda v: abs(v - target), default=None)
    if best is None or abs(best - target) > 2 * MAX_ROUNDING * target + 0.5:
        return None
    return best * (chunk.unit_scale or 1.0)


@dataclass(frozen=True)
class CalcCandidate:
    template: str
    a: Candidate
    b: Candidate

    @property
    def answer(self) -> float:
        return _cell_value(self.a.chunk, self.a.cell) - _cell_value(self.b.chunk, self.b.cell)

    @property
    def chunk_ids(self) -> list[str]:
        ids = [self.a.chunk.chunk_id]
        return ids + [self.b.chunk.chunk_id] if self.b.chunk.chunk_id not in ids else ids


def calc_candidates(
    candidates: Sequence[Candidate],
    factor: float,
    tolerance: float,
    drops: Counter[str] | None = None,
) -> list[CalcCandidate]:
    """Every (template, fiscal year) of one company whose two cells are lookup candidates of
    the same 10-K, kept only if the calculation survives the perturbation (see the module
    docstring)."""
    drops = drops if drops is not None else Counter()
    by_key = {(c.metric, c.fiscal_year): c for c in candidates}
    out: list[CalcCandidate] = []
    for template, (ma, mb, _, _) in CALC_TEMPLATES.items():
        for year in sorted({c.fiscal_year for c in candidates}):
            a, b = by_key.get((ma, year)), by_key.get((mb, year))
            if a is None or b is None or a.accession != b.accession:
                continue
            cand = CalcCandidate(template, a, b)
            ans = cand.answer
            if template == "free_cash_flow" and a.cell.value < 0:
                drops["generated_calc: operating cash flow negative"] += 1
                continue
            if ans == 0:
                drops["generated_calc: answer is 0"] += 1
                continue
            evidence = [a.chunk] if a.chunk.chunk_id == b.chunk.chunk_id else [a.chunk, b.chunk]
            if any(
                c.is_table
                and c.unit_scale
                and any(
                    abs(_cell_value(c, x) - abs(ans)) <= 0.5 * c.unit_scale
                    for x in table_cells(c.text)
                )
                for c in evidence
            ):
                drops["generated_calc: the answer is a cell of the evidence (a lookup)"] += 1
                continue
            pa = _perturbed_value(a.chunk, a.cell, factor)
            pb = _perturbed_value(b.chunk, b.cell, factor)
            if pa is None or pb is None:
                drops["generated_calc: cell not found after perturbation"] += 1
                continue
            if abs((pa - pb) - ans * factor) > CALC_CHECK * tolerance * abs(ans * factor):
                drops["generated_calc: rounding after perturbation moves the answer"] += 1
                continue
            out.append(cand)
    return out


def generated_calc_questions(
    calc_by_company: dict[str, list[CalcCandidate]],
    metric_map: dict[str, xbrl.Metric],
    seed: int,
    per_template: int = CALC_PER_TEMPLATE,
) -> list[PerturbQuestion]:
    rng = random.Random(seed + 1)  # its own stream: the lookup sample stays as it was
    out: list[PerturbQuestion] = []
    for company in sorted(calc_by_company):
        for template in CALC_TEMPLATES:
            pool = sorted(
                (c for c in calc_by_company[company] if c.template == template),
                key=lambda c: c.a.fiscal_year,
            )
            rng.shuffle(pool)
            for c in sorted(pool[:per_template], key=lambda c: c.a.fiscal_year):
                period_kind = metric_map[c.a.metric].period
                out.append(
                    PerturbQuestion(
                        question_id=f"pc-{len(out) + 1:04d}",
                        source="generated_calc",
                        company=c.a.company,
                        cik=c.a.cik,
                        form="10-K",
                        period=f"FY{c.a.fiscal_year}",
                        accession=c.a.accession,
                        question=calc_question_text(
                            c.a.company, template, period_kind, c.a.fiscal_year
                        ),
                        answer=c.answer,
                        answer_kind="calculation",
                        chunk_ids=c.chunk_ids,
                        metric=template,
                        row_label=f"{c.a.cell.label} - {c.b.cell.label}",
                        notes=[f"selected via XBRL {c.a.concept}, {c.b.concept}"],
                        operands=[
                            _cell_value(c.a.chunk, c.a.cell),
                            _cell_value(c.b.chunk, c.b.cell),
                        ],
                    )
                )
    return out


# --- FinanceBench questions -------------------------------------------------------------------


def gold_chunks(
    chunks: Sequence[Chunk], gold_evidence: Sequence[str], n: int, threshold: float
) -> tuple[list[str], int]:
    """Chunks of the filing that hold a gold evidence item (overlap >= threshold), and how
    many of the items were found."""
    ids: list[str] = []
    found = 0
    for item in gold_evidence:
        hits = [c.chunk_id for c in chunks if overlap(c.text, item, n) >= threshold]
        found += bool(hits)
        ids.extend(h for h in hits if h not in ids)
    return ids, found


def is_lookup(chunks: Sequence[Chunk], ids: Sequence[str], gold: float, tolerance: float) -> bool:
    """The gold value itself is a table cell of the evidence, up to the scoring tolerance
    (FinanceBench often rounds: a gold of $4.6B for a cell of 4,625 millions); else it is
    computed from the evidence."""
    for c in chunks:
        if c.chunk_id in ids and c.is_table and c.unit_scale:
            slack = max(0.5 * c.unit_scale, tolerance * abs(gold))
            if any(
                abs(abs(cell.value) * c.unit_scale - abs(gold)) <= slack
                for cell in table_cells(c.text)
            ):
                return True
    return False


def financebench_questions(
    questions: Sequence[Question],
    cfg: Config,
    manifest: list[dict[str, str]],
    ciks: dict[str, str],
    chunks_for: Callable[[str, str], list[Chunk]] = index_chunks,
    drops: Counter[str] | None = None,
) -> list[PerturbQuestion]:
    drops = drops if drops is not None else Counter()
    gold = load_gold()
    out: list[PerturbQuestion] = []
    for q in questions:
        g = gold[q.question_id]
        if g.answer_kind != "number" or g.unit != "USD" or g.value is None:
            continue
        if g.value == 0:
            drops["financebench: gold is 0 (scaling cannot change it)"] += 1
            continue
        form, year, fp = parse_doc_name(q.doc_name)
        period = f"FY{year}" if fp == "FY" else f"{fp} FY{year}"
        cik = ciks[q.company]
        filing = next(
            (
                r
                for r in manifest
                if r["cik"] == cik and r["form"] == form and r["period"] == period
            ),
            None,
        )
        if filing is None:
            drops["financebench: filing not in the manifest"] += 1
            continue
        chunks = chunks_for(cik, filing["accession"])
        ids, found = gold_chunks(
            chunks,
            q.gold_evidence,
            cfg.diagnostics.evidence_shingle_size,
            cfg.diagnostics.evidence_overlap_threshold,
        )
        if not q.gold_evidence or found < len(q.gold_evidence):
            drops["financebench: a gold evidence item is not in the index"] += 1
            continue
        out.append(
            PerturbQuestion(
                question_id=q.question_id,
                source="financebench",
                company=q.company,
                cik=cik,
                form=form,
                period=period,
                accession=filing["accession"],
                question=q.question,
                answer=abs(g.value),
                answer_kind=(
                    "lookup"
                    if is_lookup(chunks, ids, g.value, cfg.verification.tolerance)
                    else "calculation"
                ),
                chunk_ids=ids,
            )
        )
    return out


# --- Build ------------------------------------------------------------------------------------


def build(cfg: Config) -> tuple[list[PerturbQuestion], Counter[str]]:
    if cfg.perturbation is None:
        raise ValueError(f"config {cfg.name!r} has no perturbation section")
    p = cfg.perturbation
    manifest = load_manifest()
    companies = companies_mod.load()
    ciks = {c["company"]: c["cik"] for c in companies}
    metric_map = xbrl.load_metric_map()
    drops: Counter[str] = Counter()

    fb = financebench_questions(load_questions("test"), cfg, manifest, ciks, drops=drops)
    by_company = {
        c["company"]: company_candidates(
            c, manifest, metric_map, p.first_fiscal_year, p.min_table_digits, drops=drops
        )
        for c in companies
    }
    gen = generated_questions(by_company, metric_map, p.per_company, p.seed)
    calc_by_company = {
        company: calc_candidates(cands, p.factor, cfg.verification.tolerance, drops)
        for company, cands in by_company.items()
    }
    calc = generated_calc_questions(calc_by_company, metric_map, p.seed)
    for company, cands in by_company.items():
        if len({c.metric for c in cands}) < p.per_company:
            drops[f"generated: {company} has fewer than {p.per_company} metrics"] += 1
    return fb + gen + calc, drops


def write(questions: Sequence[PerturbQuestion], path: Path = OUT_PATH) -> None:
    with path.open("w", encoding="utf-8") as f:
        for q in questions:
            f.write(json.dumps(asdict(q), ensure_ascii=False) + "\n")


def load(path: Path = OUT_PATH) -> list[PerturbQuestion]:
    with path.open(encoding="utf-8") as f:
        return [PerturbQuestion(**json.loads(line)) for line in f if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default=str(CONFIG_PATH))
    parser.add_argument("--out", default=str(OUT_PATH))
    args = parser.parse_args(argv)
    questions, drops = build(load_config(args.config))
    write(questions, Path(args.out))
    by = Counter((q.source, q.answer_kind) for q in questions)
    print(f"wrote {len(questions)} questions to {args.out}")
    for (source, kind), n in sorted(by.items()):
        print(f"  {source:12s} {kind:11s} {n}")
    print(
        "per company (generated):",
        dict(Counter(q.company for q in questions if q.source == "generated")),
    )
    print("dropped:")
    for reason, n in drops.most_common():
        print(f"  {n:5d}  {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
