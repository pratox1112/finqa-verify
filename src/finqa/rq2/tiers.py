"""RQ2b company tiers (ROADMAP P7.4; DECISIONS 2026-12-01): large / mid / small by revenue.

P7.4 planned market caps from yfinance. Instead the tiers come from data already in the repo,
offline and reproducible: each company's annual revenue in its latest 10-K up to FY2023
(XBRL company facts, the largest of the `revenue` concepts of data/metric_map.yaml for the
latest 12-month period), ranked into three near-equal groups. Revenue measures how much a company is
written about as well as market cap does, and needs no network or price date.

    uv run python -m finqa.rq2.tiers      → data/company_tiers.csv
"""

from __future__ import annotations

import csv
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from finqa.ingestion import companies as companies_mod
from finqa.ingestion import xbrl
from finqa.ingestion.financebench import DATA_DIR

OUT_PATH = DATA_DIR / "company_tiers.csv"
LAST_YEAR = 2023  # every company has a 10-K for FY2023 in the XBRL cache
TIERS = ("large", "mid", "small")


def annual_revenue(
    cik: str,
    concepts: Sequence[str],
    last_year: int = LAST_YEAR,
    facts: Callable[[str, str, str], list[xbrl.Fact]] = xbrl.facts,
) -> tuple[float, str, str] | None:
    """(value, fiscal year end, concept): 12-month revenue in a 10-K, for the latest fiscal
    year ending by `last_year` that any revenue concept reports; the largest value for that
    year (a company that changed concepts still reports its old one for some lines)."""
    annual = [
        f
        for concept in concepts
        for f in facts(cik, concept, "USD")
        if f.form.startswith("10-K")
        and xbrl.duration_months(f) == 12
        and int(f.end[:4]) <= last_year
    ]
    if not annual:
        return None
    end = max(f.end for f in annual)
    best = max((f for f in annual if f.end == end), key=lambda f: f.value)
    return best.value, best.end, best.concept


def assign(revenues: dict[str, float]) -> dict[str, str]:
    """Rank by revenue, highest first, into three near-equal tiers (extra ones go to the top)."""
    ranked = sorted(revenues, key=lambda c: -revenues[c])
    n = len(ranked)
    cuts = (n - 2 * (n // 3), n - n // 3)  # 31 -> 11 large, 10 mid, 10 small
    return {
        c: TIERS[0] if i < cuts[0] else TIERS[1] if i < cuts[1] else TIERS[2]
        for i, c in enumerate(ranked)
    }


def build() -> list[dict[str, str]]:
    concepts = xbrl.load_metric_map()["revenue"].concepts
    found: dict[str, tuple[float, str, str]] = {}
    for c in companies_mod.load():
        got = annual_revenue(c["cik"], concepts)
        if got is None:
            raise ValueError(f"{c['company']}: no annual revenue in XBRL")
        found[c["company"]] = got
    tiers = assign({k: v[0] for k, v in found.items()})
    return [
        {
            "company": name,
            "revenue_usd": f"{value:.0f}",
            "fiscal_year_end": end,
            "concept": concept,
            "tier": tiers[name],
        }
        for name, (value, end, concept) in sorted(found.items(), key=lambda kv: -kv[1][0])
    ]


def write(rows: list[dict[str, str]], path: Path = OUT_PATH) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def load(path: Path = OUT_PATH) -> dict[str, str]:
    with path.open(encoding="utf-8") as f:
        return {r["company"]: r["tier"] for r in csv.DictReader(f)}


def main() -> int:
    rows = build()
    write(rows)
    for r in rows:
        print(f"{r['tier']:6s} {int(r['revenue_usd']) / 1e9:8.1f}B  {r['company']}")
    print(f"wrote {len(rows)} companies to {OUT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
