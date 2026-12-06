"""What the Streamlit demo shows for one answer (ROADMAP P10.2). Pure functions, no I/O.

`entry(...)` turns a Draft and its V2 VerifiedResult into one plain-JSON demo entry: the
answer text, every final claim with a badge, and the cited filing excerpts with links to the
filing on SEC EDGAR. The demo bundle (finqa.demo.bundle) and the app's live mode both use it,
so saved and live answers look the same.

Badges, from the checks of V2's last round (the claims as finally reported):

- **unverifiable**: V2 could not confirm the number: a check still fails after revision, no
  check could run, or verification itself failed.
- **revised**: V2 changed the number, and no check of the new number fails.
- **verified**: unchanged, at least one check passed and none failed.

A badge describes the verifier's checks, not correctness: the demo never says an answer is
right or wrong (correctness is scored only against FinanceBench gold; CLAUDE.md).
"""

from __future__ import annotations

import re
from typing import Any

from finqa.schemas import Chunk, Claim, Draft, Verdict, VerifiedResult

VERIFIED, REVISED, UNVERIFIABLE = "verified", "revised", "unverifiable"
EXCERPT_CHARS = 8000  # longer excerpts are cut at a line break
_ROUND = re.compile(r"^round (\d+): ")


def last_round(verdicts: list[Verdict]) -> list[Verdict]:
    """The verdicts of the last check round (V2 prefixes each reason with "round N: ")."""
    rounds = [int(m.group(1)) if (m := _ROUND.match(v.reason)) else 1 for v in verdicts]
    if not rounds:
        return []
    last = max(rounds)
    return [v for v, r in zip(verdicts, rounds, strict=True) if r == last]


def badge(claim: Claim, before: Claim | None, verdicts: list[Verdict]) -> tuple[str, str]:
    """(badge, why) for one final claim, given its verdicts from the last round."""
    failed = [v for v in verdicts if v.ok is False]
    passed = [v for v in verdicts if v.ok is True]
    if failed:
        return UNVERIFIABLE, "; ".join(f"{v.check}: {_reason(v)}" for v in failed)
    changed = before is None or before.value != claim.value
    if changed:
        was = "new claim" if before is None else f"was {format_value(before.value, before.unit)}"
        return REVISED, f"revised by grounded verification ({was})"
    if passed:
        return VERIFIED, "; ".join(f"{v.check}: {_reason(v)}" for v in passed)
    return UNVERIFIABLE, "no check could run on this number"


def _reason(v: Verdict) -> str:
    return _ROUND.sub("", v.reason)


def format_value(value: float, unit: str) -> str:
    if unit == "USD":
        for scale, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
            if abs(value) >= scale:
                return f"${value / scale:,.2f}{suffix}"
        return f"${value:,.2f}"
    if unit == "USD/share":
        return f"${value:,.2f}/share"
    if unit == "%":
        return f"{value:,.2f}%"
    if unit == "shares":
        return f"{value:,.0f} shares"
    if unit == "days":
        return f"{value:,.1f} days"
    return f"{value:,.4g}"


def edgar_url(chunk: Chunk) -> str:
    """The filing's folder on SEC EDGAR."""
    return (
        f"https://www.sec.gov/Archives/edgar/data/{int(chunk.cik)}/"
        f"{chunk.source_accession.replace('-', '')}/"
    )


def citation(chunk: Chunk) -> dict[str, Any]:
    text = chunk.text
    if len(text) > EXCERPT_CHARS:
        cut = text.rfind("\n", 0, EXCERPT_CHARS)
        text = text[: cut if cut > 0 else EXCERPT_CHARS] + "\n…"
    return {
        "ticker": chunk.ticker,
        "form": chunk.form,
        "fiscal_year": chunk.fiscal_year,
        "section": chunk.section,
        "accession": chunk.source_accession,
        "url": edgar_url(chunk),
        "is_table": chunk.is_table,
        "unit_scale": chunk.unit_scale,
        "excerpt": text,
    }


def entry(
    draft: Draft,
    verified: VerifiedResult | None,
    *,
    kind: str,
    question: str,
    company: str,
    run_id: str,
    reference: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One demo entry (plain JSON) for a Draft and its V2 result."""
    before = {c.claim_id: c for c in draft.claims}
    final = draft.claims if verified is None or verified.error else verified.claims_after
    rounds = last_round(verified.verdicts) if verified and not verified.error else []
    claims = []
    for c in final:
        if verified is None:
            mark, why = UNVERIFIABLE, "not verified"
        elif verified.error:
            mark, why = UNVERIFIABLE, f"verification failed: {verified.error}"
        else:
            mark, why = badge(
                c, before.get(c.claim_id), [v for v in rounds if v.claim_id == c.claim_id]
            )
        claims.append(
            {
                "claim_id": c.claim_id,
                "metric": c.metric,
                "value": c.value,
                "unit": c.unit,
                "display": format_value(c.value, c.unit),
                "period": c.period,
                "expression": c.expression,
                "chunk_ids": list(c.chunk_ids),
                "badge": mark,
                "why": why,
                "is_answer": c.claim_id == draft.answer_claim_id,
                "checks": [
                    {"check": v.check, "ok": v.ok, "reason": _reason(v)}
                    for v in rounds
                    if v.claim_id == c.claim_id
                ],
            }
        )
    cited = {cid for c in final for cid in c.chunk_ids}
    return {
        "id": draft.question_id,
        "kind": kind,
        "question": question,
        "company": company,
        "run_id": run_id,
        "answer_text": draft.answer_text,
        "generation_error": draft.error,
        "claims": claims,
        "citations": {
            cid: citation(draft.evidence[cid]) for cid in sorted(cited) if cid in draft.evidence
        },
        "revisions_used": verified.revisions_used if verified else 0,
        "reference": reference,
    }


# --- Filing excerpts ------------------------------------------------------------------------
# Chunks keep tables as markdown (finqa.ingestion.parse), in the SEC layout: "$" and "%" in
# their own cells, and spacer columns that repeat the header. The demo shows them as tables.

_NUMBER = re.compile(r"^\(?-?\$?\s*\(?([\d,]*\.?\d+)\)?\s*%?\)?$")
_SEPARATOR = re.compile(r":?-{2,}:?")


def segments(text: str) -> list[tuple[str, Any]]:
    """An excerpt as [("text", str) | ("table", rows)], rows a list of cell lists; markdown
    separator rows are dropped."""
    out: list[tuple[str, Any]] = []
    block: list[str] = []
    in_table = False

    def flush() -> None:
        if in_table:
            rows = [[c.strip() for c in s.strip().strip("|").split("|")] for s in block]
            rows = [
                r for r in rows if not all(_SEPARATOR.fullmatch(c) for c in r if c) or not any(r)
            ]
            if rows:
                out.append(("table", clean_table(rows)))
        elif "".join(block).strip():
            out.append(("text", "\n".join(block).strip()))
        block.clear()

    for line in text.splitlines():
        is_row = line.strip().startswith("|")
        if is_row != in_table:
            flush()
            in_table = is_row
        block.append(line)
    flush()
    return out


def clean_table(rows: list[list[str]]) -> list[list[str]]:
    """Join "$" to the number after it and "%" or ")" to the one before, then drop columns
    that are empty in every row but the header (SEC spacer columns)."""
    width = max(len(r) for r in rows)
    fixed = []
    for r in rows:
        cells = r + [""] * (width - len(r))
        for i, c in enumerate(cells):
            if c in {"$", "($", "$("} and i + 1 < width and cells[i + 1]:
                cells[i], cells[i + 1] = c + cells[i + 1], ""
            elif c in {"%", ")", ")%", "%)"} and i > 0:
                j = i - 1
                while j > 0 and not cells[j]:
                    j -= 1
                if cells[j]:
                    cells[j], cells[i] = cells[j] + c, ""
        fixed.append(cells)
    body = fixed[1:] if len(fixed) > 1 else fixed
    keep = [i for i in range(width) if i == 0 or any(r[i] for r in body)]
    return [[r[i] for i in keep] for r in fixed]


def cell_number(cell: str) -> float | None:
    """The number in a table cell ("$ 7,776", "(1,234)", "12.5%"), negative in parentheses."""
    m = _NUMBER.match(cell.replace(" ", ""))
    if not m:
        return None
    value = float(m.group(1).replace(",", ""))
    return -value if "(" in cell or "-" in cell else value


def matches(cell: str, values: list[float], scale: float | None, tol: float = 0.005) -> bool:
    """Whether a cell shows one of the claim values, as printed or times the table's scale."""
    n = cell_number(cell)
    if n is None or n == 0:
        return False
    for v in values:
        for printed in (n, n * scale if scale else None):
            if printed is not None and abs(abs(printed) - abs(v)) <= tol * abs(v):
                return True
    return False
