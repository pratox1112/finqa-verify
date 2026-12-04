"""RQ2b analysis (ROADMAP P7.6): context vs memory by company tier, V2 detection, S0 memory.

Reads the scored runs (finqa.rq2.score) of one question part and writes one Markdown report:

  1. Perturbed R0 (x factor): context / memory / neither / refused rates, all and per tier,
     with question-level bootstrap 95% CIs; the control run's accuracy beside it (factor 1:
     what R0 gets right when the excerpt is untouched).
  2. Memory and recall: the memory rate among questions S0 (closed book) answers correctly
     vs those it does not. If the model falls back on memory, it does so where it remembers.
  3. V2 on the perturbed drafts: share of answers V2 flags, by outcome (a context answer
     disagrees with the filing's XBRL, so V2 should flag it), and where V2 leaves them;
     on the control drafts: the false-flag rate on correct answers.

    uv run python -m finqa.rq2.perturb_analysis --perturbed <run_id> --control <run_id>
        [--s0 <run_id>] [--out reports/rq2_perturbation.md]
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from finqa.eval.runner import RUNS_DIR
from finqa.eval.stats import rate
from finqa.rq2 import tiers as tiers_mod
from finqa.rq2.perturb_questions import PerturbQuestion
from finqa.rq2.score import Row, score_run

REPORT_PATH = Path(__file__).resolve().parents[3] / "reports" / "rq2_perturbation.md"


def _rate(rows: Sequence[Row], pred: Callable[[Row], bool]) -> str:
    hits = [pred(r) for r in rows]
    return rate(sum(hits), len(hits), hits)


def groups(rows: Sequence[Row], tiers: dict[str, str]) -> list[tuple[str, list[Row]]]:
    out = [("all", list(rows))]
    out += [(t, [r for r in rows if tiers.get(r.company) == t]) for t in tiers_mod.TIERS]
    return out


def perturbed_table(
    perturbed: Sequence[Row], control: Sequence[Row] | None, tiers: dict[str, str]
) -> list[str]:
    ctrl = {r.question_id: r for r in control or []}
    lines = [
        "| Group | n | Context (follows excerpt) | Memory (original value) | Neither | Refused "
        "| Control accuracy (x1) |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, rows in groups(perturbed, tiers):
        c = [ctrl[r.question_id] for r in rows if r.question_id in ctrl]
        lines.append(
            f"| {name} | {len(rows)} | {_rate(rows, lambda r: r.outcome == 'context')} "
            f"| {_rate(rows, lambda r: r.outcome == 'memory')} "
            f"| {_rate(rows, lambda r: r.outcome == 'neither')} "
            f"| {_rate(rows, lambda r: r.outcome == 'refused')} "
            f"| {_rate(c, lambda r: r.outcome == 'correct') if c else 'n/a'} |"
        )
    return lines


def memory_table(perturbed: Sequence[Row], s0: Sequence[Row]) -> list[str]:
    known = {r.question_id for r in s0 if r.outcome == "correct"}
    lines = [
        "| S0 (closed book) | n | Memory rate in the perturbed run | Context rate |",
        "| --- | --- | --- | --- |",
    ]
    for name, keep in (("answers correctly", True), ("does not", False)):
        rows = [r for r in perturbed if (r.question_id in known) == keep]
        lines.append(
            f"| {name} | {len(rows)} | {_rate(rows, lambda r: r.outcome == 'memory')} "
            f"| {_rate(rows, lambda r: r.outcome == 'context')} |"
        )
    lines.append("")
    lines.append(
        "S0 accuracy (the model remembers the value): "
        + _rate(s0, lambda r: r.outcome == "correct")
    )
    return lines


def inputs_table(rows: Sequence[Row]) -> list[str]:
    """Calculations: where the two cells came from, per outcome (score.operand_source)."""
    kinds = ("context", "memory", "mixed", "missing")
    lines = [
        "| Draft outcome | n | " + " | ".join(f"Inputs {k}" for k in kinds) + " |",
        "| --- | --- | " + " | ".join("---" for _ in kinds) + " |",
    ]
    for outcome in ("context", "memory", "correct", "neither", "refused", "failed"):
        part = [r for r in rows if r.outcome == outcome and r.inputs is not None]
        if part:
            cells = " | ".join(str(sum(r.inputs == k for r in part)) for k in kinds)
            lines.append(f"| {outcome} | {len(part)} | {cells} |")
    return lines


def v2_table(rows: Sequence[Row], outcomes: Sequence[str]) -> list[str]:
    lines = [
        "| Draft outcome | n | V2 catches the answer | V2 catches any claim "
        "| Still flagged after revising | Outcome after V2 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for outcome in outcomes:
        part = [r for r in rows if r.outcome == outcome and r.v2_flagged is not None]
        if not part:
            continue
        after: dict[str, int] = {}
        for r in part:
            after[r.v2_outcome or "?"] = after.get(r.v2_outcome or "?", 0) + 1
        moved = ", ".join(f"{k} {v}" for k, v in sorted(after.items(), key=lambda kv: -kv[1]))
        lines.append(
            f"| {outcome} | {len(part)} | {_rate(part, lambda r: bool(r.v2_caught))} "
            f"| {_rate(part, lambda r: bool(r.v2_caught_any))} "
            f"| {_rate(part, lambda r: bool(r.v2_any_flagged))} | {moved} |"
        )
    return lines


def control_catch_note(control: Sequence[Row]) -> str:
    """How many V2 catches on correct control drafts are scale slips (a real schema error)."""
    caught = [r for r in control if r.outcome == "correct" and r.v2_caught_any]
    slips = sum(r.scale_slip for r in caught)
    return (
        f"V2 catches on correct control drafts: {len(caught)}, of which {slips} are scale slips "
        "(the claim value is not in full units, so it fails the cited-text or XBRL check even "
        f"though the scored answer is right); {len(caught) - slips} other."
    )


def build_report(
    perturbed_dir: Path,
    control_dir: Path | None,
    s0_dir: Path | None,
    tiers: dict[str, str],
    questions: Sequence[PerturbQuestion] | None = None,
) -> str:
    perturbed, factor = score_run(perturbed_dir, questions)
    control = score_run(control_dir, questions)[0] if control_dir else None
    s0 = score_run(s0_dir, questions)[0] if s0_dir else None
    runs = ", ".join(f"`{d.name}`" for d in (perturbed_dir, control_dir, s0_dir) if d)
    out = [
        "# RQ2b: controlled perturbation",
        "",
        f"Runs: {runs}. Every amount in the injected excerpt x {factor:g}; an answer is *context* "
        f"within 1% of original x {factor:g}, *memory* within 1% of the original. Rates: count, "
        "percent, question-level bootstrap 95% CI. Tiers: revenue, data/company_tiers.csv.",
        "",
        "## 1. Does R0 follow the excerpt or its memory?",
        "",
        *perturbed_table(perturbed, control, tiers),
        "",
        "Scale slips (USD claim written at the question's scale, scored at that scale; "
        "DECISIONS 2026-12-01 point 6): perturbed "
        + _rate(perturbed, lambda r: r.scale_slip)
        + (f", control {_rate(control, lambda r: r.scale_slip)}" if control else "")
        + ".",
    ]
    if any(r.inputs is not None for r in perturbed):
        out += [
            "",
            "### Calculation inputs",
            "",
            "Which values of the two table cells (a - b) the draft's claims carry: *context* = "
            "both perturbed, *memory* = both original, *mixed* = one of each, *missing* = not "
            "both. A *neither* answer with context inputs is an arithmetic slip on the "
            "excerpt's numbers.",
            "",
            *inputs_table(perturbed),
        ]
    if s0 is not None:
        out += ["", "## 2. Memory where the model remembers", "", *memory_table(perturbed, s0)]
    if any(r.v2_flagged is not None for r in perturbed):
        out += [
            "",
            "## 3. V2 on the perturbed drafts",
            "",
            "A context answer matches the (perturbed) excerpt but not the filing's XBRL. "
            "*Catches* = a V2 check failed on the claim in round 1, before any revision; "
            "*still flagged* = some claim still fails after V2's revisions (the verifier's "
            "`flagged_claim_ids`); a caught claim that the revision fixed is no longer flagged.",
            "",
            *v2_table(perturbed, ("context", "memory", "neither")),
        ]
    if control and any(r.v2_flagged is not None for r in control):
        out += [
            "",
            "V2 on the control drafts (excerpt unchanged):",
            "",
            *v2_table(control, ("correct", "neither")),
            "",
            control_catch_note(control),
        ]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--perturbed", required=True)
    p.add_argument("--control")
    p.add_argument("--s0")
    p.add_argument("--out", default=str(REPORT_PATH))
    a = p.parse_args(argv)
    text = build_report(
        RUNS_DIR / a.perturbed,
        RUNS_DIR / a.control if a.control else None,
        RUNS_DIR / a.s0 if a.s0 else None,
        tiers_mod.load(),
    )
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
