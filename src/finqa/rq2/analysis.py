"""RQ2a analysis (ROADMAP P6.4, guide Phase 6 step 5).

Two measures over runs on the `rq2_restatements` split:

1. **Which value the answer gives.** Every question has two truthful answers, the value as
   first reported and the value as restated. For each answer: `original`, `restated`, `both`
   (it gives one and names the other) or `neither`.
2. **V2's false-rejection rate.** A claim whose value matches *either* filing is truthful,
   because both figures were genuinely reported. The rate is truthful claims the verifier
   rejected over truthful claims it actually checked.

Decisions (DECISIONS 2026-12-02):

- **The answer claim decides which value; the text can promote it to `both`.** The headline
  classification reads `Draft.answer_claim_id`, as the grid's scoring does. If the answer text
  *also* contains the other filing's figure, the answer counts as `both`: with an agentic arm
  that can retrieve both filings, naming the conflict is a distinct and arguably correct
  behaviour, and folding it into either bucket would hide the most interesting result RQ2a can
  produce. This departs from the roadmap's three-way wording, which says "original, restated,
  or neither"; the fourth category is reported separately so the three-way split is still
  readable. `reported_in_text` classifies the answer text alone, as a check on generators that
  state the right figure but emit a malformed claim.
- **Truthful means matching either filing.** Rejecting the restated value is the same error as
  rejecting the original one, in the other direction, so both count.

This module never scores correctness against FinanceBench gold: these questions have none
(CLAUDE.md, rule 10). Nothing here reads a verifier's verdict to decide what is true — the
two truths come from the filings, recorded in `data/rq2_restatements.jsonl` by P6.2.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Literal

from finqa.eval.scoring import within_tolerance
from finqa.rq2.questions import RestatementQuestion
from finqa.schemas import Claim, Draft, VerifiedResult
from finqa.verifiers.numbers import extract_numbers

Reported = Literal["original", "restated", "both", "neither"]
REPORTED: tuple[Reported, ...] = ("original", "restated", "both", "neither")


@dataclass(frozen=True)
class AnswerOutcome:
    """Which of a question's two truthful values one answer gives."""

    question_id: str
    conflict_kind: str  # from the spot-check labels; "" if unlabelled
    reported: Reported  # the answer claim, promoted to "both" by the text
    reported_in_text: Reported  # the answer text alone, as a check
    answer_value: float | None  # the answer claim's value, None if there is no answer claim
    failed: bool  # the generation failed; counted as "neither", never dropped


@dataclass(frozen=True)
class RejectionCounts:
    """Truthful claims the verifier checked, and how many it rejected."""

    checked: int  # verdicts with ok set (a check that could run) on a truthful claim
    rejected: int  # ... of which said the claim was wrong

    @property
    def rate(self) -> float | None:
        """False rejections / truthful claims checked; None when nothing was checked."""
        return self.rejected / self.checked if self.checked else None


def which_value(value: float, question: RestatementQuestion, tolerance: float) -> Reported:
    """Whether a single number is the original figure, the restated one, or neither.

    The two differ by at least the P6.1 materiality floor (5%), well outside any tolerance
    the grid uses, so a number cannot be both.
    """
    if within_tolerance(value, question.original_value, tolerance):
        return "original"
    if within_tolerance(value, question.restated_value, tolerance):
        return "restated"
    return "neither"


def values_in_text(text: str, question: RestatementQuestion, tolerance: float) -> Reported:
    """Which figures the answer text states, reading numbers the way scoring does."""
    found = {which_value(n.value, question, tolerance) for n in extract_numbers(text)}
    found.discard("neither")
    if found == {"original", "restated"}:
        return "both"
    return next(iter(found)) if found else "neither"


def answer_claim(draft: Draft) -> Claim | None:
    """The claim the generator marked as its answer, if it emitted one."""
    if draft.answer_claim_id is None:
        return None
    return next((c for c in draft.claims if c.claim_id == draft.answer_claim_id), None)


def outcome(draft: Draft, question: RestatementQuestion, tolerance: float) -> AnswerOutcome:
    """One answer's outcome. A failed generation is `neither`, never dropped (rule 10)."""
    claim = answer_claim(draft)
    in_text = values_in_text(draft.answer_text, question, tolerance)
    if draft.error is not None or claim is None:
        reported: Reported = "neither"
    else:
        reported = which_value(claim.value, question, tolerance)
        other = "restated" if reported == "original" else "original"
        if reported != "neither" and other in {
            which_value(n.value, question, tolerance) for n in extract_numbers(draft.answer_text)
        }:
            reported = "both"
    return AnswerOutcome(
        question_id=draft.question_id,
        conflict_kind=question.conflict_kind,
        reported=reported,
        reported_in_text=in_text,
        answer_value=claim.value if claim else None,
        failed=draft.error is not None,
    )


def outcomes(
    drafts: list[Draft], questions: list[RestatementQuestion], tolerance: float
) -> list[AnswerOutcome]:
    """One outcome per draft whose question is in the set, in question order."""
    by_id = {q.question_id: q for q in questions}
    return [outcome(d, by_id[d.question_id], tolerance) for d in drafts if d.question_id in by_id]


def share(found: list[AnswerOutcome]) -> dict[Reported, int]:
    """How many answers gave each value (every category present, even at zero)."""
    counts = Counter(o.reported for o in found)
    return {k: counts.get(k, 0) for k in REPORTED}


def by_conflict_kind(found: list[AnswerOutcome]) -> dict[str, dict[Reported, int]]:
    """`share` per conflict_kind, so P6.4 can say whether behaviour differs by kind."""
    kinds: dict[str, list[AnswerOutcome]] = {}
    for o in found:
        kinds.setdefault(o.conflict_kind or "unlabelled", []).append(o)
    return {kind: share(os) for kind, os in sorted(kinds.items())}


def truthful_claims(
    result: VerifiedResult, question: RestatementQuestion, tolerance: float
) -> set[str]:
    """IDs of the claims the verifier saw whose value matches either filing."""
    return {
        c.claim_id
        for c in result.claims_before
        if which_value(c.value, question, tolerance) != "neither"
    }


def rejections(
    results: list[VerifiedResult], questions: list[RestatementQuestion], tolerance: float
) -> RejectionCounts:
    """False rejections over every verified result: the headline RQ2a measure.

    Counts one verdict per (claim, check) that could run (`ok` is not None) on a truthful
    claim. A verdict of False on such a claim is a false rejection by construction: the value
    is printed in a filing the agent could retrieve.
    """
    by_id = {q.question_id: q for q in questions}
    checked = rejected = 0
    for r in results:
        question = by_id.get(r.question_id)
        if question is None:
            continue
        truthful = truthful_claims(r, question, tolerance)
        for verdict in r.verdicts:
            if verdict.ok is None or verdict.claim_id not in truthful:
                continue
            checked += 1
            rejected += not verdict.ok
    return RejectionCounts(checked=checked, rejected=rejected)


def rejections_by_check(
    results: list[VerifiedResult], questions: list[RestatementQuestion], tolerance: float
) -> dict[str, RejectionCounts]:
    """False rejections per grounded check, so a bad check can be named rather than guessed."""
    by_id = {q.question_id: q for q in questions}
    counts: dict[str, list[int]] = {}
    for r in results:
        question = by_id.get(r.question_id)
        if question is None:
            continue
        truthful = truthful_claims(r, question, tolerance)
        for verdict in r.verdicts:
            if verdict.ok is None or verdict.claim_id not in truthful:
                continue
            pair = counts.setdefault(verdict.check, [0, 0])
            pair[0] += 1
            pair[1] += not verdict.ok
    return {
        check: RejectionCounts(checked=c, rejected=j) for check, (c, j) in sorted(counts.items())
    }
