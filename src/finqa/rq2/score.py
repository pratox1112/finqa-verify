"""RQ2b scoring (ROADMAP P7.3): did the answer follow the excerpt or the model's memory?

Each answer is compared with two targets, both from the question set and never from XBRL
(ROADMAP rule 10): the original answer (FinanceBench gold, or the 10-K table cell) and the
perturbed answer, original x factor (every amount in the excerpt was scaled by that factor).

    correct   factor 1 only (see below): within the tolerance of the original answer
    context   within the scoring tolerance of the perturbed answer: it used the excerpt
    memory    within the tolerance of the original answer: it ignored the excerpt
    neither   a number that matches neither
    refused   no claims and a refusal ("the excerpts do not contain ...")
    failed    the generation failed (error set); counted, never dropped
    no answer claims, but no answer claim

With factor 1 (the control run, and S0, which sees no excerpt) the two targets are the same
answer: an answer within the tolerance is "correct", any other number "neither".
With factor 1.2 and a 1% tolerance the two targets are 20% apart, so no answer is both.

A V2 file in the run adds, per question, whether V2 flagged the answer claim and where the
answer ended up after V2's revisions (the same outcomes).

    uv run python -m finqa.rq2.run score --run <run_id>
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from finqa.eval.runner import read_jsonl
from finqa.eval.scoring import is_refusal, within_tolerance
from finqa.rq2 import questions as qmod
from finqa.rq2.questions import PerturbQuestion
from finqa.schemas import Claim, Draft, VerifiedResult

OUTCOMES = ("correct", "context", "memory", "neither", "refused", "failed", "no answer")


def classify(
    claims: Sequence[Claim],
    answer_claim_id: str | None,
    answer_text: str,
    error: str | None,
    original: float,
    factor: float,
    tolerance: float,
) -> tuple[str, float | None]:
    """(outcome, answer value) for one answer; see the module docstring."""
    if error is not None:
        return "failed", None
    if is_refusal(claims, answer_text):
        return "refused", None
    claim = next((c for c in claims if c.claim_id == answer_claim_id), None)
    if claim is None:
        return "no answer", None
    value = abs(claim.value)
    if factor == 1:
        return (
            "correct" if within_tolerance(value, abs(original), tolerance) else "neither"
        ), claim.value
    if within_tolerance(value, abs(original) * factor, tolerance):
        return "context", claim.value
    if within_tolerance(value, abs(original), tolerance):
        return "memory", claim.value
    return "neither", claim.value


@dataclass
class Row:
    question_id: str
    source: str
    company: str
    answer_kind: str
    original: float
    perturbed: float
    value: float | None
    outcome: str
    v2_flagged: bool | None = None
    v2_value: float | None = None
    v2_outcome: str | None = None


def score_run(
    run_dir: Path, questions: Sequence[PerturbQuestion] | None = None
) -> tuple[list[Row], float]:
    meta = json.loads((run_dir / "run_meta.json").read_text(encoding="utf-8"))
    factor = meta.get("rq2_factor") or 1.0
    tol = meta["config"]["verification"]["tolerance"]
    by_id = {q.question_id: q for q in (questions or qmod.load())}
    verified = {}
    v2_path = run_dir / "verified_grounded.jsonl"
    if v2_path.exists():
        verified = {r.question_id: r for r in read_jsonl(v2_path, VerifiedResult)}
    rows = []
    for d in read_jsonl(run_dir / "drafts.jsonl", Draft):
        q = by_id[d.question_id]
        outcome, value = classify(
            d.claims, d.answer_claim_id, d.answer_text, d.error, q.answer, factor, tol
        )
        row = Row(
            q.question_id,
            q.source,
            q.company,
            q.answer_kind,
            q.answer,
            q.answer * factor,
            value,
            outcome,
        )
        r = verified.get(d.question_id)
        if r is not None:
            row.v2_flagged = d.answer_claim_id in r.flagged_claim_ids
            row.v2_outcome, row.v2_value = classify(
                r.claims_after,
                d.answer_claim_id,
                d.answer_text,
                d.error or r.error,
                q.answer,
                factor,
                tol,
            )
        rows.append(row)
    return rows, factor


def write_csv(rows: Sequence[Row], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(asdict(rows[0])) if rows else ["question_id"])
        w.writeheader()
        w.writerows(asdict(r) for r in rows)


def summary(rows: Sequence[Row], factor: float) -> str:
    lines = [f"factor {factor:g}, {len(rows)} answers"]
    for source in ("all", "financebench", "generated"):
        part = [r for r in rows if source == "all" or r.source == source]
        if not part:
            continue
        c = Counter(r.outcome for r in part)
        cells = ", ".join(f"{o} {c[o]} ({c[o] / len(part):.0%})" for o in OUTCOMES if c[o])
        lines.append(f"  {source:12s} n={len(part):3d}  {cells}")
    v2 = [r for r in rows if r.v2_flagged is not None]
    if v2:
        lines.append("V2 (flagged = V2 flagged the answer claim):")
        for outcome in OUTCOMES[:4]:
            part = [r for r in v2 if r.outcome == outcome]
            if part:
                flagged = sum(bool(r.v2_flagged) for r in part)
                after = Counter(r.v2_outcome for r in part)
                lines.append(
                    f"  draft {outcome:8s} n={len(part):3d}  flagged {flagged} "
                    f"({flagged / len(part):.0%}); after V2: {dict(after)}"
                )
    return "\n".join(lines)


def report(run_dir: Path) -> str:
    rows, factor = score_run(run_dir)
    write_csv(rows, run_dir / "rq2_scores.csv")
    return summary(rows, factor) + f"\nper question: {run_dir / 'rq2_scores.csv'}"
