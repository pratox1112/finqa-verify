"""Restatement detection for RQ2a (ROADMAP P6.1, guide Phase 6 step 1).

A *case* is one (company, metric, period) that two filings report with different values:
the value as first reported and the value as it stands in the most recent filing covering
that period. Both filings must be in `data/filings_manifest.csv`, or the agent cannot
retrieve either value and the question would be unanswerable from the index (P6.3).

Selection rules (DECISIONS 2026-12-01):

- **Materiality floor.** The restated value must differ from the original by at least
  `MATERIALITY_FLOOR` (relative) *and*, for units in `ABSOLUTE_FLOORS`, by at least that
  absolute amount. A relative floor alone passes trivial moves on a near-zero base: diluted
  EPS going -0.02 to -0.04 is a two-cent revision, not a conflict worth asking about.
- **Base floor.** The originally reported value must itself be a plausible line item
  (`MINIMUM_BASE`). A dollar figure below $1M is a tagging artifact at these companies, and
  the relative change measured against it is noise of any size.
- **Derived ratios are out.** A ratio is computed, not printed as a line item, so a question
  about one asks the model to calculate rather than retrieve, and the ratio moves whenever
  either input does. `--with-ratios` puts them back for inspection.
- **Reclassifications are in scope.** A change of presentation (discontinued operations,
  held-for-sale, segment redefinition, a new accounting standard) counts the same as an
  error correction: to the generator and to V2 the two are indistinguishable. Which kind a
  case is goes in `conflict_kind`, assigned by a person during the spot-check, never guessed
  here.

`conflict_kind` is left empty by this module. Detection never decides why two filings
disagree; a person reads both filings and fills it in (guide Phase 6 step 2).

    uv run python -m finqa.rq2.restatements                 # write the spot-check sheet
    uv run python -m finqa.rq2.restatements --with-ratios   # include derived ratios
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from finqa.ingestion import companies as co
from finqa.ingestion.download import load_manifest
from finqa.ingestion.financebench import DATA_DIR
from finqa.ingestion.xbrl import FACTS_DIR, Fact, Metric, distinct_values, load_metric_map
from finqa.ingestion.xbrl import restatements as candidate_groups

MATERIALITY_FLOOR = 0.05  # relative; DECISIONS 2026-12-01
# Minimum absolute change, by schema unit, for units where a relative floor alone is not
# enough because values sit near zero (DECISIONS 2026-12-01). Units absent from this map
# are held to the relative floor only.
ABSOLUTE_FLOORS = {"USD/share": 0.10}
# Smallest originally reported value, by unit, that is a real consolidated line item rather
# than a tagging artifact (DECISIONS 2026-12-01). Amcor's Q3 FY2019 10-Q tags net income as
# -34 dollars, a pre-merger shell entity, against $112.6M in every later filing; relative
# change against such a base is meaningless. Units absent from this map have no base floor.
MINIMUM_BASE = {"USD": 1_000_000.0}
RATIO_UNITS = frozenset({"%"})  # derived ratios, not line items printed in a filing
CONFLICT_KINDS = ("error_correction", "reclassification", "unclear")
SHEET_PATH = DATA_DIR.parent / "runs" / "rq2" / "restatement_candidates.csv"

# The period key a case is grouped under: one real event (a spin-off, a standard adoption)
# moves several metrics of the same period at once, and P6.2 wants one question per event.
EventKey = tuple[str, str | None, str]


@dataclass(frozen=True)
class Case:
    """One (company, metric, period) reported with different values in two filings."""

    company: str
    cik: str
    metric: str
    concept: str
    unit: str
    period_start: str | None  # None for instant (balance-sheet) facts
    period_end: str
    original_value: float
    original_accession: str
    original_form: str
    original_filed: str
    restated_value: float
    restated_accession: str
    restated_form: str
    restated_filed: str
    relative_change: float
    filings: int  # distinct indexed filings reporting this period
    distinct_values: int
    revised_more_than_once: bool
    conflict_kind: str = ""  # filled by a person at the spot-check, never here

    @property
    def event(self) -> EventKey:
        return (self.company, self.period_start, self.period_end)


def indexed_accessions(manifest: list[dict[str, str]] | None = None) -> set[str]:
    """The accessions of filings that were downloaded, parsed and indexed."""
    return {row["accession"] for row in (manifest if manifest is not None else load_manifest())}


def is_ratio(metric: Metric) -> bool:
    """A derived ratio (e.g. effective tax rate) rather than a reported line item."""
    return metric.unit in RATIO_UNITS


def case_for(
    company: str,
    cik: str,
    metric: Metric,
    group: list[Fact],
    indexed: set[str],
    floor: float = MATERIALITY_FLOOR,
) -> Case | None:
    """The case for one (metric, period) group of facts, or None if it is not one.

    The original value is the one in the earliest indexed filing covering the period and the
    restated value the one in the latest; a period whose newest filing agrees with the first
    is not a conflict, whatever happened in between.
    """
    found = sorted(
        (f for f in group if f.accession in indexed), key=lambda f: (f.filed, f.accession)
    )
    if len({f.accession for f in found}) < 2:
        return None  # only one indexed filing: the other value is not retrievable
    original, restated = found[0], found[-1]
    if abs(original.value) < max(MINIMUM_BASE.get(metric.unit, 0.0), 1e-12):
        return None  # a zero or artifact base makes relative change meaningless
    moved = abs(restated.value - original.value)
    if moved < ABSOLUTE_FLOORS.get(metric.unit, 0.0):
        return None  # a large relative move on a near-zero base is not a material one
    change = moved / abs(original.value)
    if change < floor:
        return None
    values = distinct_values(found)
    return Case(
        company=company,
        cik=cik,
        metric=metric.name,
        concept=original.concept,
        unit=metric.unit,
        period_start=original.start,
        period_end=original.end,
        original_value=original.value,
        original_accession=original.accession,
        original_form=original.form,
        original_filed=original.filed,
        restated_value=restated.value,
        restated_accession=restated.accession,
        restated_form=restated.form,
        restated_filed=restated.filed,
        relative_change=round(change, 6),
        filings=len({f.accession for f in found}),
        distinct_values=len(values),
        revised_more_than_once=len(values) > 2,
    )


def dedupe_by_metric_period(cases: list[Case]) -> list[Case]:
    """One case per (metric, period).

    A metric can map to several us-gaap concepts; when more than one of them reports the
    same period, the concept with the most indexed filings is kept (ties broken by concept
    name, so the result does not depend on iteration order), and one line item never
    produces two cases for the same period.
    """
    best: dict[tuple[str, str | None, str], Case] = {}
    for case in cases:
        key = (case.metric, case.period_start, case.period_end)
        kept = best.get(key)
        if kept is None or (case.filings, case.concept) > (kept.filings, kept.concept):
            best[key] = case
    return sorted(best.values(), key=lambda c: (c.period_end, c.period_start or "", c.metric))


def company_cases(
    company: dict[str, str],
    metric_map: dict[str, Metric],
    indexed: set[str],
    floor: float = MATERIALITY_FLOOR,
    include_ratios: bool = False,
    root: Path = FACTS_DIR,
    since: str = "2014-01-01",
) -> list[Case]:
    """Every case for one company, at most one per (metric, period)."""
    found: list[Case] = []
    for name, group in candidate_groups(company["cik"], metric_map, since=since, root=root):
        metric = metric_map[name]
        if not include_ratios and is_ratio(metric):
            continue
        case = case_for(company["company"], company["cik"], metric, group, indexed, floor)
        if case is not None:
            found.append(case)
    return dedupe_by_metric_period(found)


def all_cases(
    metric_map: dict[str, Metric] | None = None,
    indexed: set[str] | None = None,
    floor: float = MATERIALITY_FLOOR,
    include_ratios: bool = False,
    root: Path = FACTS_DIR,
    companies: list[dict[str, str]] | None = None,
) -> list[Case]:
    """Cases for every company in `data/companies.csv`."""
    metric_map = metric_map if metric_map is not None else load_metric_map()
    indexed = indexed if indexed is not None else indexed_accessions()
    rows = companies if companies is not None else co.load()
    out: list[Case] = []
    for company in rows:
        out += company_cases(company, metric_map, indexed, floor, include_ratios, root)
    return sorted(out, key=lambda c: (c.company, c.period_end, c.period_start or "", c.metric))


def group_by_event(cases: list[Case]) -> dict[EventKey, list[Case]]:
    """Cases grouped by (company, period): one restatement moves several metrics at once."""
    events: dict[EventKey, list[Case]] = defaultdict(list)
    for case in cases:
        events[case.event].append(case)
    return dict(events)


def write_sheet(cases: list[Case], path: Path = SHEET_PATH) -> Path:
    """The spot-check sheet: every case, with `conflict_kind` and `notes` left blank for the
    person who reads both filings (guide Phase 6 step 2)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [f.name for f in fields(Case)]
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[*columns, "notes"])
        writer.writeheader()
        for case in cases:
            writer.writerow({**asdict(case), "notes": ""})
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Detect restatement candidates for RQ2a.")
    parser.add_argument(
        "--floor",
        type=float,
        default=MATERIALITY_FLOOR,
        help=f"relative materiality floor (default {MATERIALITY_FLOOR}, DECISIONS 2026-12-01)",
    )
    parser.add_argument(
        "--with-ratios",
        action="store_true",
        help="include derived ratios (out of the question set by default, DECISIONS 2026-12-01)",
    )
    parser.add_argument("--company", help="only this company (for checking one case by hand)")
    parser.add_argument("--out", type=Path, default=SHEET_PATH, help="where to write the sheet")
    args = parser.parse_args(argv)

    companies = co.load()
    if args.company:
        companies = [c for c in companies if c["company"] == args.company]
        if not companies:
            parser.error(f"no company named {args.company!r} in data/companies.csv")

    cases = all_cases(floor=args.floor, include_ratios=args.with_ratios, companies=companies)
    events = group_by_event(cases)
    path = write_sheet(cases, args.out)

    by_metric: dict[str, int] = defaultdict(int)
    for case in cases:
        by_metric[case.metric] += 1
    print(f"{len(cases)} cases at a {args.floor:.0%} floor, {len(events)} distinct events")
    print(f"{len({c.company for c in cases})} of {len(companies)} companies")
    for metric, n in sorted(by_metric.items(), key=lambda kv: (-kv[1], kv[0]))[:10]:
        print(f"  {metric:30} {n:>4}")
    print(f"\nspot-check sheet -> {path}")
    print(f"fill conflict_kind with one of: {', '.join(CONFLICT_KINDS)}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
