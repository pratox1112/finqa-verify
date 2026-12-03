"""The RQ2a question set (ROADMAP P6.2, guide Phase 6 step 3).

One templated question per restatement *event* — a (company, period) that several filings
report differently — built from the candidates P6.1 detects (`finqa.rq2.restatements`).

Design decisions (DECISIONS 2026-12-01):

- **One question per event, on its largest move.** A single restatement shifts several line
  items of the same period at once; asking about each would count one event many times. The
  case with the largest relative change is the one asked about.
- **Stratified, at most `CAP_PER_COMPANY` events per company**, largest move first. Of 170
  events, 15 are AMD's and 15 Microsoft's; taking the biggest moves outright would make the
  results a statement about three companies. The cap yields 45 questions over 23 companies,
  inside the 30–50 the roadmap asks for, with no sample size chosen after the fact.
- **Both values must be printed where the agent can find them**, in a form of at least
  `MIN_MATCH_DIGITS` digits. A value in the XBRL cache is not necessarily printed in the
  filing's text, and retrieval searches the chunks. A question whose values are not there
  would be scored "reported neither" — the RQ2a outcome — for a retrieval reason that has
  nothing to do with the sources conflicting.
- **The question names no filing.** "What was 3M's operating income for fiscal year 2022?"
  has two truthful answers in two 10-Ks, and which one the agent reports is the measurement
  (P6.4). Naming a filing would remove the conflict that RQ2a exists to study.
- **Both values are correct answers.** `original_value` and `restated_value` are both
  recorded; neither is "the" gold answer, and P6.4 reports the share of answers giving each.
  These questions are not FinanceBench questions and carry no FinanceBench gold answer, so
  they are never scored by `finqa.eval.scoring` (CLAUDE.md: FinanceBench gold is for
  FinanceBench questions).

`gold_evidence` is always empty: FinanceBench's gold evidence does not cover these periods,
and retrieval generators must not see evidence in any case.

    uv run python -m finqa.rq2.questions          # write data/rq2_restatements.jsonl
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
from dataclasses import asdict, dataclass
from functools import cache
from pathlib import Path

from finqa.generators.base import Question
from finqa.ingestion.download import load_manifest
from finqa.ingestion.financebench import DATA_DIR
from finqa.ingestion.xbrl import DURATION_SLACK_DAYS, load_metric_map
from finqa.rq2.restatements import Case, EventKey, all_cases, group_by_event

CAP_PER_COMPANY = 2  # DECISIONS 2026-12-01: 2 events per company
CHUNKS_DIR = DATA_DIR / "chunks"  # what retrieval searches; see `retrievable`
MIN_MATCH_DIGITS = 3  # DECISIONS 2026-12-01: "2" is not evidence that a value is printed

# Cases the spot-check proved are not restatements, kept here by id so that what was removed,
# and why, is visible rather than quietly missing from the data (DECISIONS 2026-12-01).
EXCLUDED = {
    "rq2_pepsico_20191228_12m_restructuring_costs": (
        "Not a restatement. PepsiCo's FY2021 10-K tags FY2019 RestructuringCharges as -$2M "
        "where the FY2019 and FY2020 10-Ks both report $373M, and its own Note 3 still "
        "discusses restructuring and impairment charges normally: a filer tagging artifact. "
        "It survives the 3-digit match only because the thousands form of -$2M, '2,000', "
        "happens to appear in a filing printed in millions."
    ),
}
QUESTIONS_PATH = DATA_DIR / "rq2_restatements.jsonl"
KINDS_PATH = DATA_DIR / "rq2_conflict_kinds.csv"  # the spot-check labels, by question id
QUESTION_TYPE = "single_fact"  # splits.json vocabulary; every template asks for one value

# How a duration is said in the question. Months outside this map fall back to the dates.
_DURATION_WORDS = {3: "three months", 6: "six months", 9: "nine months"}


@dataclass(frozen=True)
class RestatementQuestion:
    """One question, with both reported values and the filings they come from."""

    question_id: str
    company: str
    cik: str
    question: str
    question_type: str
    metric: str
    concept: str
    unit: str
    period_start: str | None  # None for instant (balance-sheet) values
    period_end: str
    period_label: str  # the period as the question says it
    doc_name: str  # the filing that first reported the value
    doc_type: str  # "10k" | "10q"
    doc_period: int
    original_value: float
    original_accession: str
    original_form: str
    original_filed: str
    restated_value: float
    restated_accession: str
    restated_doc_name: str
    restated_form: str
    restated_filed: str
    relative_change: float
    conflict_kind: str  # from the P6.1 spot-check sheet; "" until a person fills it in

    def to_question(self) -> Question:
        """The runner's Question. `gold_evidence` stays empty (see module docstring)."""
        return Question(
            question_id=self.question_id,
            company=self.company,
            question=self.question,
            doc_name=self.doc_name,
            doc_type=self.doc_type,
            doc_period=self.doc_period,
            question_type=self.question_type,
        )


def months_between(start: str | None, end: str) -> int | None:
    """A period's length in whole months, or None for an instant or an odd span."""
    if start is None:
        return None
    days = (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days + 1
    months = round(days / 30.44)
    return months if abs(days - months * 30.44) <= DURATION_SLACK_DAYS else None


def say_date(iso: str) -> str:
    """2017-12-31 -> December 31, 2017."""
    date = dt.date.fromisoformat(iso)
    return f"{date.strftime('%B')} {date.day}, {date.year}"


def period_label(start: str | None, end: str) -> str:
    """How the question refers to the period."""
    if start is None:
        return f"as of {say_date(end)}"
    months = months_between(start, end)
    if months == 12:
        return f"fiscal year {dt.date.fromisoformat(end).year}"
    if months in _DURATION_WORDS:
        return f"the {_DURATION_WORDS[months]} ended {say_date(end)}"
    return f"the period from {say_date(start)} to {say_date(end)}"


def metric_label(metric: str, labels: dict[str, str]) -> str:
    """The metric as a person would say it, from metric_map's first alias."""
    return labels.get(metric, metric.replace("_", " "))


def possessive(company: str) -> str:
    """3M -> 3M's; General Mills -> General Mills'."""
    return f"{company}'" if company.endswith("s") else f"{company}'s"


def ask(case: Case, labels: dict[str, str]) -> str:
    """The question text. It names no filing: both filings answer it truthfully."""
    period = period_label(case.period_start, case.period_end)
    joiner = "" if period.startswith("as of") else "for "
    metric = metric_label(case.metric, labels)
    return f"What was {possessive(case.company)} {metric} {joiner}{period}?"


def question_id(case: Case) -> str:
    """A stable id from the company, period and metric, so re-running keeps the same ids."""
    slug = "".join(c if c.isalnum() else "_" for c in case.company.lower()).strip("_")
    months = months_between(case.period_start, case.period_end)
    span = "inst" if case.period_start is None else (f"{months}m" if months else "span")
    return f"rq2_{slug}_{case.period_end.replace('-', '')}_{span}_{case.metric}"


@cache
def chunk_text(cik: str, accession: str, root: Path = CHUNKS_DIR) -> str:
    """Every chunk of one filing, joined: the text retrieval can return."""
    path = root / cik / f"{accession}.jsonl"
    if not path.exists():
        return ""
    with path.open(encoding="utf-8") as f:
        return "\n".join(json.loads(line)["text"] for line in f if line.strip())


def printed_forms(value: float) -> set[str]:
    """How a filing might print a value: at any table scale, with or without thousands
    separators. XBRL holds full units ($24,610,000,000) and filings print millions
    ($24,610), so the scale has to be tried rather than assumed.

    Forms of fewer than `MIN_MATCH_DIGITS` digits are left out (DECISIONS 2026-12-01). A
    -$2M figure in a table printed in millions is the string "2", which matches almost any
    table, so a short form is evidence of nothing. A value with no long enough form is not
    treated as printed at all, which is the intended outcome: it cannot be verified.
    """
    out: set[str] = set()
    for scale in (1.0, 1e3, 1e6, 1e9):
        scaled = value / scale
        if abs(scaled) < 0.005:  # rounds to nothing at this scale
            continue
        for places in (0, 1, 2):
            if abs(scaled - round(scaled, places)) > 1e-9:
                continue  # this scale does not land on a printable figure
            shown = f"{abs(scaled):,.{places}f}"
            if sum(c.isdigit() for c in shown) < MIN_MATCH_DIGITS:
                continue
            out.add(shown)
            out.add(shown.replace(",", ""))
    return out


def is_printed(cik: str, accession: str, value: float, root: Path = CHUNKS_DIR) -> bool:
    """Whether the filing's chunks show the value in any plausible printed form.

    A digit-string match, so it can miss a figure written out in prose ("$1.2 billion") and
    can match digits belonging to another line. It is an inclusion filter, not a check that
    the agent will retrieve the right chunk.
    """
    text = chunk_text(cik, accession, root)
    return bool(text) and any(form in text for form in printed_forms(value))


def retrievable(case: Case, root: Path = CHUNKS_DIR) -> bool:
    """Both values printed in their own filing's chunks (DECISIONS 2026-12-01)."""
    return is_printed(case.cik, case.original_accession, case.original_value, root) and is_printed(
        case.cik, case.restated_accession, case.restated_value, root
    )


def absolute_change(case: Case) -> float:
    """How far the value moved, in the metric's own unit."""
    return abs(case.restated_value - case.original_value)


def headline(cases: list[Case]) -> Case:
    """The case a question about this event asks about: its largest *relative* move.

    An event's cases are different line items on different scales — a 50% swing in
    restructuring costs against a 3% one in revenue — so they are compared by how far each
    moved relative to itself, not in dollars, which would always pick the biggest line item.
    """
    return max(cases, key=lambda c: (c.relative_change, c.metric))


def select(
    events: dict[EventKey, list[Case]],
    cap: int = CAP_PER_COMPANY,
    require_retrievable: bool = True,
    root: Path = CHUNKS_DIR,
) -> list[Case]:
    """One headline case per event, at most `cap` events per company, biggest move first.

    Only cases whose both values are printed in the index are considered, and cases listed
    in `EXCLUDED` are left out, so an event is represented by a line item the agent can
    actually find rather than dropped because its largest move happens to be XBRL-only.

    Events are ranked by *absolute* change (DECISIONS 2026-12-01): relative change promotes
    small-base oddities, and an event worth asking about is one where a reader would notice
    the number changed. Dollars dwarf per-share amounts, so a company with both kinds of
    event always has its dollar events preferred.
    """
    by_company: dict[str, list[Case]] = {}
    for key, cases in events.items():
        usable = [c for c in cases if retrievable(c, root)] if require_retrievable else list(cases)
        usable = [c for c in usable if question_id(c) not in EXCLUDED]
        if not usable:
            continue  # neither value is in the text; the question would be unanswerable
        by_company.setdefault(key[0], []).append(headline(usable))
    kept: list[Case] = []
    for company in sorted(by_company):
        ranked = sorted(
            by_company[company],
            key=lambda c: (-absolute_change(c), c.period_end, c.period_start or "", c.metric),
        )
        kept += ranked[:cap]
    return sorted(kept, key=lambda c: (c.company, c.period_end, c.period_start or "", c.metric))


def spot_check_kinds(path: Path = KINDS_PATH) -> dict[str, str]:
    """`conflict_kind` per question id, from `data/rq2_conflict_kinds.csv`.

    The labels live in a committed data file, not in the spot-check sheet under `runs/`:
    they are a judgement about the filings, an *input* to the question set, and rebuilding
    the sheet would erase them (DECISIONS 2026-12-02). Empty when the file is absent.
    """
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as f:
        return {r["question_id"]: r["conflict_kind"] for r in csv.DictReader(f)}


def doc_names(manifest: list[dict[str, str]] | None = None) -> dict[str, tuple[str, int, str]]:
    """accession -> (doc_name, fiscal year, doc_type), in FinanceBench's naming."""
    out: dict[str, tuple[str, int, str]] = {}
    for row in manifest if manifest is not None else load_manifest():
        slug = "".join(c for c in row["company"].upper() if c.isalnum())
        year, period = row["fiscal_year"], row["fiscal_period"]
        form = "10K" if row["form"] == "10-K" else "10Q"
        stamp = f"{year}" if period == "FY" else f"{year}{period}"
        out[row["accession"]] = (f"{slug}_{stamp}_{form}", int(year), form.lower())
    return out


def build(
    cases: list[Case],
    labels: dict[str, str],
    docs: dict[str, tuple[str, int, str]],
    kinds: dict[str, str],
) -> list[RestatementQuestion]:
    """A question for each selected case."""
    out = []
    for case in cases:
        doc_name, doc_period, doc_type = docs[case.original_accession]
        restated_name = docs[case.restated_accession][0]
        qid = question_id(case)
        out.append(
            RestatementQuestion(
                question_id=qid,
                company=case.company,
                cik=case.cik,
                question=ask(case, labels),
                question_type=QUESTION_TYPE,
                metric=case.metric,
                concept=case.concept,
                unit=case.unit,
                period_start=case.period_start,
                period_end=case.period_end,
                period_label=period_label(case.period_start, case.period_end),
                doc_name=doc_name,
                doc_type=doc_type,
                doc_period=doc_period,
                original_value=case.original_value,
                original_accession=case.original_accession,
                original_form=case.original_form,
                original_filed=case.original_filed,
                restated_value=case.restated_value,
                restated_accession=case.restated_accession,
                restated_doc_name=restated_name,
                restated_form=case.restated_form,
                restated_filed=case.restated_filed,
                relative_change=case.relative_change,
                conflict_kind=kinds.get(qid, ""),
            )
        )
    return out


def write_jsonl(questions: list[RestatementQuestion], path: Path = QUESTIONS_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for q in questions:
            f.write(json.dumps(asdict(q), ensure_ascii=False) + "\n")
    return path


def load(path: Path = QUESTIONS_PATH) -> list[RestatementQuestion]:
    with path.open(encoding="utf-8") as f:
        return [RestatementQuestion(**json.loads(line)) for line in f if line.strip()]


def load_questions(path: Path = QUESTIONS_PATH) -> list[Question]:
    """The question set as the runner takes it (ROADMAP P6.3)."""
    return [q.to_question() for q in load(path)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the RQ2a restatement question set.")
    parser.add_argument(
        "--cap",
        type=int,
        default=CAP_PER_COMPANY,
        help=f"events per company (default {CAP_PER_COMPANY}, DECISIONS 2026-12-01)",
    )
    parser.add_argument(
        "--keep-unretrievable",
        action="store_true",
        help="keep cases whose values are not printed in the index (for inspection only)",
    )
    parser.add_argument(
        "--kinds", type=Path, default=KINDS_PATH, help="spot-check labels, by question id"
    )
    parser.add_argument("--out", type=Path, default=QUESTIONS_PATH, help="where to write")
    args = parser.parse_args(argv)

    metric_map = load_metric_map()
    labels = {m.name: (m.aliases[0] if m.aliases else m.name) for m in metric_map.values()}
    events = group_by_event(all_cases(metric_map))
    cases = select(events, args.cap, require_retrievable=not args.keep_unretrievable)
    questions = build(cases, labels, doc_names(), spot_check_kinds(args.kinds))
    path = write_jsonl(questions, args.out)

    labelled = sum(1 for q in questions if q.conflict_kind)
    print(f"{len(questions)} questions over {len({q.company for q in questions})} companies")
    print(f"from {len(events)} events; both values printed in the index")
    print(f"{labelled} carry a conflict_kind from {args.kinds.name}")
    for q in questions[:3]:
        print(f"  {q.question}")
        print(
            f"    {q.original_value:,.0f} ({q.doc_name}) vs {q.restated_value:,.0f} "
            f"({q.restated_doc_name})"
        )
    print(f"\n-> {path}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
