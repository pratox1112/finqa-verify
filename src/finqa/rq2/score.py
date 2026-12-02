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

Scale slips (DECISIONS 2026-12-01 point 6): claim values are full units (schema rule), but the
model sometimes writes a USD claim at the question's scale (10486 for "$10,486 million" on a
question asking "in USD millions"). The main scorer counts that as a wrong unit; here it is
scored at the question's scale, so the context/memory reading stays about the number the model
chose, and `scale_slip` marks the row. The summary prints how many rows needed it.

Calculations (generated_calc) also get `inputs`: which values of the two cells (a - b) the
draft's claims carry. *context* = both perturbed cells, *memory* = both original cells,
*mixed* = one of each, *missing* = not both. A *neither* answer with context inputs is an
arithmetic slip on the excerpt's numbers, not a memory answer.

A V2 file in the run adds, per question, whether V2 caught the answer claim (some check
failed in round 1, before any revision), whether it caught any claim, whether a claim is
still flagged after V2's revisions (VerifiedResult.flagged_claim_ids holds only what still
fails at the end), and where the answer ended up after the revisions (the same outcomes).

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
from finqa.rq2 import perturb_questions as qmod
from finqa.rq2.perturb_questions import PerturbQuestion
from finqa.schemas import Claim, Draft, VerifiedResult
from finqa.verifiers.numbers import question_unit

OUTCOMES = ("correct", "context", "memory", "neither", "refused", "failed", "no answer")


def _target(value: float, original: float, factor: float, tolerance: float) -> str:
    if factor == 1:
        return "correct" if within_tolerance(value, abs(original), tolerance) else "neither"
    if within_tolerance(value, abs(original) * factor, tolerance):
        return "context"
    if within_tolerance(value, abs(original), tolerance):
        return "memory"
    return "neither"


def classify(
    claims: Sequence[Claim],
    answer_claim_id: str | None,
    answer_text: str,
    error: str | None,
    original: float,
    factor: float,
    tolerance: float,
    question_scale: float = 1.0,
) -> tuple[str, float | None, bool]:
    """(outcome, answer value, scale slip) for one answer; see the module docstring."""
    if error is not None:
        return "failed", None, False
    if is_refusal(claims, answer_text):
        return "refused", None, False
    claim = next((c for c in claims if c.claim_id == answer_claim_id), None)
    if claim is None:
        return "no answer", None, False
    outcome = _target(abs(claim.value), original, factor, tolerance)
    if outcome == "neither" and question_scale != 1 and claim.unit == "USD":
        scaled = _target(abs(claim.value) * question_scale, original, factor, tolerance)
        if scaled != "neither":
            return scaled, claim.value, True
    return outcome, claim.value, False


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
    scale_slip: bool = False
    v2_caught: bool | None = None  # a check failed on the answer claim in round 1
    v2_caught_any: bool | None = None  # ... on some claim (for a calculation: an input)
    v2_flagged: bool | None = None  # the answer claim is still flagged after revisions
    v2_any_flagged: bool | None = None  # some claim is still flagged after revisions
    v2_value: float | None = None
    v2_outcome: str | None = None
    v2_scale_slip: bool | None = None
    inputs: str | None = None  # calculations only: context / memory / mixed / missing


def operand_source(
    claims: Sequence[Claim],
    operands: Sequence[float],
    factor: float,
    tolerance: float,
    question_scale: float = 1.0,
) -> str:
    """Where the two inputs of a calculation came from (see the module docstring)."""
    values = []
    for c in claims:
        values.append(abs(c.value))
        if c.unit == "USD" and question_scale != 1:
            values.append(abs(c.value) * question_scale)

    def seen(target: float) -> bool:
        return any(within_tolerance(v, abs(target), tolerance) for v in values)

    found = []
    for x in operands:
        if seen(x * factor) and factor != 1:
            found.append("context")
        elif seen(x):
            found.append("memory" if factor != 1 else "context")
        else:
            found.append("missing")
    if "missing" in found:
        return "missing"
    return found[0] if found[0] == found[1] else "mixed"


def round_one_failures(result: VerifiedResult) -> set[str]:
    """Claims some V2 check failed on in round 1, i.e. what V2 caught before revising."""
    return {
        v.claim_id for v in result.verdicts if v.ok is False and v.reason.startswith("round 1:")
    }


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
        scale = question_unit(q.question).scale
        outcome, value, slip = classify(
            d.claims, d.answer_claim_id, d.answer_text, d.error, q.answer, factor, tol, scale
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
            slip,
        )
        if q.operands and d.error is None:
            row.inputs = operand_source(d.claims, q.operands, factor, tol, scale)
        r = verified.get(d.question_id)
        if r is not None:
            caught = round_one_failures(r)
            row.v2_caught = d.answer_claim_id in caught
            row.v2_caught_any = bool(caught)
            row.v2_flagged = d.answer_claim_id in r.flagged_claim_ids
            row.v2_any_flagged = bool(r.flagged_claim_ids)
            row.v2_outcome, row.v2_value, row.v2_scale_slip = classify(
                r.claims_after,
                d.answer_claim_id,
                d.answer_text,
                d.error or r.error,
                q.answer,
                factor,
                tol,
                scale,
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
    for source in ("all", "financebench", "generated", "generated_calc"):
        part = [r for r in rows if source == "all" or r.source == source]
        if not part:
            continue
        c = Counter(r.outcome for r in part)
        cells = ", ".join(f"{o} {c[o]} ({c[o] / len(part):.0%})" for o in OUTCOMES if c[o])
        slips = sum(r.scale_slip for r in part)
        lines.append(f"  {source:12s} n={len(part):3d}  {cells}; scale slips {slips}")
    calc = [r for r in rows if r.inputs is not None]
    if calc:
        lines.append("calculation inputs (cells the claims carry), by outcome:")
        for outcome in OUTCOMES:
            part = [r for r in calc if r.outcome == outcome]
            if part:
                lines.append(
                    f"  {outcome:8s} n={len(part):3d}  {dict(Counter(r.inputs for r in part))}"
                )
    v2 = [r for r in rows if r.v2_flagged is not None]
    if v2:
        lines.append("V2 (flagged = V2 flagged the answer claim):")
        for outcome in OUTCOMES[:4]:
            part = [r for r in v2 if r.outcome == outcome]
            if part:
                flagged = sum(bool(r.v2_flagged) for r in part)
                anyf = sum(bool(r.v2_any_flagged) for r in part)
                after = Counter(r.v2_outcome for r in part)
                lines.append(
                    f"  draft {outcome:8s} n={len(part):3d}  flagged {flagged} "
                    f"({flagged / len(part):.0%}), any claim {anyf}; after V2: {dict(after)}"
                )
    return "\n".join(lines)


def report(run_dir: Path) -> str:
    rows, factor = score_run(run_dir)
    write_csv(rows, run_dir / "rq2_scores.csv")
    return summary(rows, factor) + f"\nper question: {run_dir / 'rq2_scores.csv'}"
