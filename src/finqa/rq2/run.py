"""RQ2b runs (ROADMAP P7.3; DECISIONS 2026-11-30): R0 on injected evidence, S0, and V2.

R0 normally retrieves its excerpts. Here each question's evidence (data/rq2_perturb_questions.jsonl,
`chunk_ids`) is injected instead, with every amount x `perturbation.factor` (finqa.rq2.perturb);
the prompt, excerpt format and Answer call are R0's own (finqa.generators.rag), unchanged. Factor
1 is the control run: the original excerpts. S0 (closed book) answers the same questions with no
excerpts, which shows what the model remembers. V2 verifies a run's saved drafts as usual, with
the question set giving each question's text and company.

    uv run python -m finqa.rq2.run draft  --config configs/rq2/r0_perturbed.yaml
    uv run python -m finqa.rq2.run verify --run <run_id> --config configs/rq2/r0_perturbed_v2.yaml
    uv run python -m finqa.rq2.run score  --run <run_id>

Runs land in runs/<run_id>/ like every other run (finqa.eval.runner: drafts.jsonl, resume,
run_meta.json, T13 run IDs). The FinanceBench part is test-split, so a full run needs clean
`main` (T12) and the frozen model settings. `--part generated` runs only the 155 generated
questions, which are not FinanceBench questions, so it may run from a branch (still with the
frozen model settings); `--part financebench` the 14 test questions. `--smoke N` runs only
the first N generated questions and is allowed from a branch, to check a server end to end.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, cast

from finqa.config import Config, load_config
from finqa.eval.runner import (
    RUNS_DIR,
    GitState,
    RunRefused,
    check_model_frozen,
    check_split_allowed,
    git_state,
    make_run_id,
    run_draft,
    run_meta,
    run_verify,
)
from finqa.generators.base import Question, RunContext
from finqa.generators.rag import RagGenerator
from finqa.llm import LLM, REPO_ROOT
from finqa.rq2 import perturb_questions as qmod
from finqa.rq2.perturb import perturb_chunk
from finqa.rq2.perturb_questions import PerturbQuestion
from finqa.schemas import Chunk, Draft


def as_question(q: PerturbQuestion) -> Question:
    """The runner's Question for one RQ2b question (no gold evidence: generators never see it)."""
    year = int(q.period[2:6])
    return Question(
        question_id=q.question_id,
        company=q.company,
        question=q.question,
        doc_name=f"{q.company}_{year}_10K",
        doc_type="10k",
        doc_period=year,
        question_type="single_fact" if q.answer_kind == "lookup" else "calculation",
    )


def evidence(q: PerturbQuestion, factor: float, chunks_for: Any = qmod.index_chunks) -> list[Chunk]:
    """The question's evidence chunks from the index, each perturbed by `factor`."""
    by_id = {c.chunk_id: c for c in chunks_for(q.cik, q.accession)}
    missing = [i for i in q.chunk_ids if i not in by_id]
    if missing:
        raise ValueError(f"{q.question_id}: evidence not in the index: {missing}")
    return [perturb_chunk(by_id[i], factor) for i in q.chunk_ids]


class InjectedRag(RagGenerator):
    """R0 with the excerpts given, not retrieved: everything else is RagGenerator's."""

    def __init__(
        self,
        cfg: Config,
        llm: LLM,
        injected: dict[str, list[Chunk]],
        *,
        traces_root: Path | None = None,
    ) -> None:
        # no resolver or search: retrieve() below replaces the only code that uses them
        super().__init__(cfg, llm, cast(Any, None), cast(Any, None), traces_root=traces_root)
        self.injected = injected
        self._current: str | None = None

    def retrieve(self, company: str, question: str) -> list[Chunk]:
        assert self._current is not None
        return self.injected[self._current]

    def __call__(self, question: Question, ctx: RunContext) -> Draft:
        self._current = question.question_id
        try:
            return super().__call__(question, ctx)
        finally:
            self._current = None


def _factor(cfg: Config) -> float:
    if cfg.perturbation is None:
        raise RunRefused(f"config {cfg.name!r} has no perturbation: section (configs/rq2/)")
    return cfg.perturbation.factor


PARTS = ("all", "financebench", "generated", "generated_calc")


def select(
    qs: list[PerturbQuestion], smoke: int | None, part: str = "all"
) -> tuple[list[PerturbQuestion], str]:
    """(questions, split label). A part with FinanceBench questions is test-split ("test",
    T12: clean main only). The generated questions are not FinanceBench questions, so the
    generated parts alone (lookups "generated", calculations "generated_calc") are split by
    their part name and may run from a branch; `--smoke N` is the
    first N generated questions (split "smoke")."""
    if smoke is not None:
        if smoke < 1:
            raise RunRefused("--smoke counts from 1")
        return [q for q in qs if q.source == "generated"][:smoke], "smoke"
    if part not in PARTS:
        raise RunRefused(f"--part is one of {', '.join(PARTS)}")
    if part == "all":
        return qs, "test"
    return [q for q in qs if q.source == part], "test" if part == "financebench" else part


def make_generator(cfg: Config, qs: list[PerturbQuestion]) -> Any:
    arm = cfg.retrieval.arm
    if arm == "rag":
        if cfg.retrieval.calculator:
            raise RunRefused("RQ2b injects into R0 only (calculator: false)")
        factor = _factor(cfg)
        injected = {q.question_id: evidence(q, factor) for q in qs}
        gen = InjectedRag(cfg, LLM(cfg), injected, traces_root=REPO_ROOT / "runs")
        return lambda question, cfg, ctx: gen(question, ctx)
    if arm == "closed_book":
        from finqa.generators.closed_book import generate

        return generate
    raise RunRefused(f"RQ2b runs R0 (rag) or S0 (closed_book), not {arm!r}")


def draft_command(
    config_path: str,
    smoke: int | None = None,
    part: str = "all",
    questions_path: Path = qmod.OUT_PATH,
    runs_dir: Path = RUNS_DIR,
    git: GitState | None = None,
    generator: Any = None,
) -> str:
    cfg = load_config(config_path)
    qs, split = select(qmod.load(questions_path), smoke, part)
    git = git or git_state()
    check_split_allowed(split, git)
    # every result run uses the frozen model, test split or not; only a smoke run may differ
    check_model_frozen("smoke" if split == "smoke" else "test", cfg)
    generator = generator or make_generator(cfg, qs)
    run_id = make_run_id(cfg.name, git)
    if smoke is not None:
        run_id += f"_smoke{smoke}"
    elif part != "all":
        run_id += f"_{part}"
    meta = run_meta(cfg, split, git, run_id, questions_path.name)
    meta["rq2_factor"] = cfg.perturbation.factor if cfg.perturbation else None
    drafts = run_draft(cfg, [as_question(q) for q in qs], generator, runs_dir / run_id, meta)
    failed = sum(d.error is not None for d in drafts)
    print(f"{run_id}: {len(drafts)} drafts ({failed} failed) → {runs_dir / run_id}")
    return run_id


def verify_command(
    run_id: str,
    config_path: str,
    questions_path: Path = qmod.OUT_PATH,
    runs_dir: Path = RUNS_DIR,
    git: GitState | None = None,
) -> None:
    from finqa.verifiers.grounded import ARM, GroundedVerifier

    cfg = load_config(config_path)
    if cfg.verification.arm != ARM:
        raise RunRefused("RQ2b verifies with V2 (verification.arm: grounded)")
    run_dir = runs_dir / run_id
    split = json.loads((run_dir / "run_meta.json").read_text(encoding="utf-8"))["split"]
    check_split_allowed(split, git or git_state())
    check_model_frozen(split, cfg)
    by_id = {q.question_id: q for q in qmod.load(questions_path)}

    def context(question_id: str) -> tuple[str, str | None]:
        q = by_id[question_id]
        return q.question, q.cik

    verifier = GroundedVerifier(cfg, LLM(cfg), context=context)
    results = run_verify(cfg, run_dir, lambda d, c: verifier(d, c))
    failed = sum(r.error is not None for r in results)
    print(f"{run_id}: {len(results)} verified with V2 ({failed} failed)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("draft")
    d.add_argument("--config", required=True)
    d.add_argument("--smoke", type=int)
    d.add_argument("--part", choices=PARTS, default="all")
    v = sub.add_parser("verify")
    v.add_argument("--run", required=True)
    v.add_argument("--config", required=True)
    s = sub.add_parser("score")
    s.add_argument("--run", required=True)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "draft":
            draft_command(args.config, args.smoke, args.part)
        elif args.cmd == "verify":
            verify_command(args.run, args.config)
        else:
            from finqa.rq2.score import report

            print(report(RUNS_DIR / args.run))
    except RunRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
