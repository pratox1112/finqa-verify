"""Runner: generators → drafts, verifiers → verified results (ROADMAP P2.2, guide §2.2).

    uv run finqa draft  --config configs/grid/r0_v0.yaml --split dev
    uv run finqa verify --run <run_id> --config configs/grid/r0_v1.yaml

Draft stage:  generator → runs/{run_id}/drafts.jsonl, one Draft per question, fresh thread each.
Verify stage: saved drafts + verifier → runs/{run_id}/verified_{arm}.jsonl.
Both stages append one line per question as soon as it is done and skip question IDs already
written, so a killed run resumes where it stopped. run_meta.json records the config, git commit,
model ID, thinking setting, date and package versions. Run IDs follow T13:
{date}_{config-name}_{short-commit}. A test-split run needs a clean working tree on `main` (T12).
`--subset` runs only the questions a frozen subset file lists (data/midterm_subset.json).
A generator or verifier that raises is recorded with `error` set, never dropped, except for
transient API errors (rate limit or server error after the retries, lost connection): those stop
the run with RunStopped and nothing is written for that question, so rerunning resumes there.
"""

from __future__ import annotations

import importlib
import json
import subprocess
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from importlib import metadata
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from finqa.config import CONFIGS_DIR, Config, load_config
from finqa.eval.questions import SPLITS_PATH, load_questions
from finqa.generators.base import Generator, Question, RunContext
from finqa.ingestion import financebench
from finqa.llm import is_retryable
from finqa.schemas import Draft, VerifiedResult
from finqa.tracing import Tracer, trace_id_for

REPO_ROOT = CONFIGS_DIR.parent
RUNS_DIR = REPO_ROOT / "runs"

Verifier = Callable[[Draft, Config], VerifiedResult]
Model = TypeVar("Model", bound=BaseModel)

# Arm name → "module:function". Modules are imported only when their arm is used.
GENERATORS = {
    "closed_book": "finqa.generators.closed_book:generate",  # S0, P3.0
    "rag": "finqa.generators.rag:generate",  # R0, P3.5
    "agentic": "finqa.generators.agent:generate",  # R1, P3.6
}
VERIFIERS = {
    "none": "finqa.verifiers.none:verify",  # V0, P4.1
    "self_check": "finqa.verifiers.self_check:verify",  # V1, P4.2
    "grounded": "finqa.verifiers.grounded:verify",  # V2, P4.3-P4.6
}


class RunStopped(RuntimeError):
    """A transient API error outlasted the retries; rerun the same command to resume."""


def is_transient(e: BaseException) -> bool:
    """HTTP 429 / 5xx after the retries, or a lost connection / timeout.

    These say nothing about the system being evaluated (a rate limit is not a wrong answer),
    so they stop the run instead of becoming a failed draft."""
    if is_retryable(e) or isinstance(e, (ConnectionError, TimeoutError)):
        return True
    return any(c.__name__ in ("APIConnectionError", "APITimeoutError") for c in type(e).__mro__)


def _stop(stage: str, question_id: str, done: int, e: Exception) -> RunStopped:
    return RunStopped(
        f"{stage} stopped at {question_id} after {done} finished questions: {_error(e)}. "
        "Nothing was recorded for it; rerun the same command to resume."
    )


class RunRefused(RuntimeError):
    """The run would break a rule (T12 test-split guard, mismatched config on resume)."""


@dataclass(frozen=True)
class GitState:
    commit: str
    short: str
    branch: str
    dirty: bool


def _git(*args: str, cwd: Path = REPO_ROOT) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout.strip()


def git_state(cwd: Path = REPO_ROOT) -> GitState:
    commit = _git("rev-parse", "HEAD", cwd=cwd)
    return GitState(
        commit=commit,
        short=commit[:7],
        branch=_git("branch", "--show-current", cwd=cwd),
        dirty=bool(_git("status", "--porcelain", cwd=cwd)),
    )


def check_split_allowed(split: str, git: GitState) -> None:
    """T12: test-split runs only from a clean working tree on `main`.

    RQ2a runs (DECISIONS 2026-12-02) need a clean tree too, so every reported number traces
    to a commit, but may run from a feature branch: those questions are not FinanceBench, have
    no gold answers and cannot leak test-set information, so requiring main would hold Phase 6
    up without protecting anything.
    """
    if split.startswith("rq2"):
        if git.dirty:
            raise RunRefused(f"{split} runs need a clean working tree (DECISIONS 2026-12-02)")
        return
    if split != "test":
        return
    if git.dirty:
        raise RunRefused("test-split runs need a clean working tree (ROADMAP T12)")
    if git.branch != "main":
        raise RunRefused(f"test-split runs only from main, not {git.branch or 'a detached HEAD'}")


def check_model_frozen(split: str, cfg: Config, base: Path = CONFIGS_DIR / "base.yaml") -> None:
    """Test-split and RQ2a runs use configs/base.yaml's frozen model settings (rule 5).

    The frozen-file guard only watches base.yaml, so an override file that sets `model:`
    (e.g. a dev-only comparison against another server) must never reach the test split.
    RQ2a is held to the same rule (DECISIONS 2026-12-02): its numbers are reported beside the
    grid's, so they have to come from the same model.
    """
    if split != "test" and not split.startswith("rq2"):
        return
    if cfg.model != load_config(base, base).model:
        raise RunRefused(f"{split} runs must use the frozen model settings in configs/base.yaml")


def make_run_id(
    config_name: str, git: GitState, today: date | None = None, repeat: int | None = None
) -> str:
    """T13: {date}_{config-name}_{short-commit}, e.g. 2026-11-10_r0_v0_a1b2c3d; a variance
    rerun (P9.1) adds _rep{n}, so same-day repeats get their own folders."""
    run_id = f"{(today or date.today()).isoformat()}_{config_name}_{git.short}"
    return run_id if repeat is None else f"{run_id}_rep{repeat}"


def resolve(table: dict[str, str], arm: str) -> Any:
    """Import the function registered for `arm`."""
    if arm not in table:
        raise ValueError(f"no implementation registered for arm {arm!r}")
    module, _, name = table[arm].partition(":")
    try:
        return getattr(importlib.import_module(module), name)
    except (ImportError, AttributeError) as e:
        raise RunRefused(f"arm {arm!r} is not built yet ({table[arm]})") from e


def package_versions() -> dict[str, str]:
    return dict(sorted((d.metadata["Name"].lower(), d.version) for d in metadata.distributions()))


def run_meta(
    cfg: Config,
    split: str,
    git: GitState,
    run_id: str,
    subset: str | None = None,
    repeat: int | None = None,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "config_name": cfg.name,
        "config": cfg.model_dump(),
        "split": split,
        "subset": subset,
        "repeat": repeat,  # variance rerun number (P9.1); None for every other run
        "git_commit": git.commit,
        "git_branch": git.branch,
        "git_dirty": git.dirty,
        "model_id": cfg.model.id,
        "thinking": cfg.model.thinking,
        "started": datetime.now(UTC).isoformat(timespec="seconds"),
        "package_versions": package_versions(),
    }


def read_jsonl(path: Path, model: type[Model]) -> list[Model]:
    """Every complete line of `path`. A half-written last line (a killed run) is cut off."""
    if not path.exists():
        return []
    rows: list[Model] = []
    good_bytes = 0
    with path.open("rb") as f:
        for raw in f:
            if not raw.endswith(b"\n"):
                break
            try:
                rows.append(model.model_validate_json(raw))
            except ValueError:
                break
            good_bytes += len(raw)
    if good_bytes != path.stat().st_size:
        with path.open("r+b") as f:
            f.truncate(good_bytes)
    return rows


def _append(path: Path, row: BaseModel) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(row.model_dump_json() + "\n")
        f.flush()


def _error(e: Exception) -> str:
    return f"{type(e).__name__}: {e}"[:500]


def failed_draft(question: Question, cfg: Config, ctx: RunContext, e: Exception, t: float) -> Draft:
    return Draft(
        question_id=question.question_id,
        retrieval_arm=cfg.retrieval.arm,
        answer_text="",
        claims=[],
        evidence={},
        trace_id=ctx.trace_id,
        latency_s=t,
        tokens_in=0,
        tokens_out=0,
        error=_error(e),
    )


def failed_verification(draft: Draft, cfg: Config, e: Exception, t: float) -> VerifiedResult:
    return VerifiedResult(
        question_id=draft.question_id,
        retrieval_arm=draft.retrieval_arm,
        verification_arm=cfg.verification.arm,
        claims_before=draft.claims,
        claims_after=draft.claims,
        verdicts=[],
        revisions_used=0,
        flagged_claim_ids=[],
        latency_s=t,
        tokens_in=0,
        tokens_out=0,
        error=_error(e),
    )


def run_draft(
    cfg: Config,
    questions: Iterable[Question],
    generator: Generator,
    run_dir: Path,
    meta: dict[str, Any],
    tracer: Tracer | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> list[Draft]:
    """Draft stage: one Draft per question, appended to drafts.jsonl. Resumes; returns all."""
    run_dir.mkdir(parents=True, exist_ok=True)
    meta_path = run_dir / "run_meta.json"
    if meta_path.exists():
        old = json.loads(meta_path.read_text(encoding="utf-8"))
        if any(old.get(k) != meta.get(k) for k in ("config", "split", "subset")):
            raise RunRefused(f"{run_dir.name} exists with a different config, split or subset")
    else:
        meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    tracer = tracer or Tracer()
    run_id = meta["run_id"]
    path = run_dir / "drafts.jsonl"
    drafts = read_jsonl(path, Draft)
    done = {d.question_id for d in drafts}
    for q in questions:
        if q.question_id in done:
            continue
        ctx = RunContext(
            run_id=run_id,
            thread_id=f"{run_id}:{q.question_id}",
            trace_id=trace_id_for(run_id, q.question_id),
        )
        start = clock()
        with tracer.question(run_id, q.question_id):
            try:
                draft = generator(q, cfg, ctx)
            except Exception as e:  # recorded and scored incorrect, never dropped
                if is_transient(e):
                    tracer.flush()
                    raise _stop("draft", q.question_id, len(drafts), e) from e
                draft = failed_draft(q, cfg, ctx, e, clock() - start)
        _append(path, draft)
        drafts.append(draft)
        done.add(q.question_id)
    tracer.flush()
    return drafts


def run_verify(
    cfg: Config,
    run_dir: Path,
    verifier: Verifier,
    clock: Callable[[], float] = time.monotonic,
    tracer: Tracer | None = None,
) -> list[VerifiedResult]:
    """Verify stage over a run's saved drafts → verified_{arm}.jsonl. Resumes; returns all."""
    tracer = tracer or Tracer()
    meta = json.loads((run_dir / "run_meta.json").read_text(encoding="utf-8"))
    if meta["config"]["retrieval"] != cfg.retrieval.model_dump():
        raise RunRefused("verify config's retrieval section differs from the run's drafts")
    # runs from before llm.cache existed were all cached
    if meta["config"]["llm"].get("cache", True) != cfg.llm.cache:
        raise RunRefused(
            "verify config's llm.cache differs from the run's drafts (a rerun without the cache "
            "must be verified without it too, or verification would reuse cached responses)"
        )
    drafts = read_jsonl(run_dir / "drafts.jsonl", Draft)
    path = run_dir / f"verified_{cfg.verification.arm}.jsonl"
    results = read_jsonl(path, VerifiedResult)
    done = {r.question_id for r in results}
    for draft in drafts:
        if draft.question_id in done:
            continue
        start = clock()
        try:
            result = verifier(draft, cfg)
        except Exception as e:  # recorded and counted separately, never dropped
            if is_transient(e):
                tracer.flush()
                raise _stop("verify", draft.question_id, len(results), e) from e
            result = failed_verification(draft, cfg, e, clock() - start)
        _append(path, result)
        results.append(result)
        done.add(draft.question_id)
    tracer.flush()
    return results


def select_subset(questions: list[Question], path: Path) -> list[Question]:
    """The questions a subset file lists (its "ids"), in split order; every ID must be there."""
    ids = set(json.loads(path.read_text(encoding="utf-8"))["ids"])
    chosen = [q for q in questions if q.question_id in ids]
    if len(chosen) != len(ids):
        raise RunRefused(f"{path.name}: {len(ids) - len(chosen)} IDs are not in this split")
    return chosen


def draft_command(
    config_path: str,
    split: str | None = None,
    limit: int | None = None,
    subset: Path | None = None,
    runs_dir: Path = RUNS_DIR,
    splits_path: Path = SPLITS_PATH,
    financebench_path: Path = financebench.DEFAULT_PATH,
    git: GitState | None = None,
    generator: Generator | None = None,
    repeat: int | None = None,
) -> int:
    """`finqa draft`: run the config's generator over a split. Returns a process exit code.
    `repeat` numbers a variance rerun (P9.1); it needs a config with `llm.cache: false`."""
    cfg = load_config(config_path)
    split = split or cfg.data.question_split
    git = git or git_state()
    check_split_allowed(split, git)
    check_model_frozen(split, cfg)
    if limit is not None and split == "test":
        raise RunRefused("--limit is for development on dev only")
    if repeat is not None:
        if repeat < 1:
            raise RunRefused("--repeat counts from 1")
        if cfg.llm.cache:
            raise RunRefused(
                "--repeat needs a config with llm.cache: false (configs/variance/); with the "
                "cache on, a repeat returns the cached responses"
            )
    generator = generator or resolve(GENERATORS, cfg.retrieval.arm)
    questions = load_questions(split, splits_path, financebench_path)[:limit]
    if subset is not None:
        questions = select_subset(questions, subset)
    run_id = make_run_id(cfg.name, git, repeat=repeat)
    meta = run_meta(cfg, split, git, run_id, subset.name if subset else None, repeat)
    drafts = run_draft(cfg, questions, generator, runs_dir / run_id, meta)
    failed = sum(d.error is not None for d in drafts)
    print(f"{run_id}: {len(drafts)} drafts ({failed} failed) → {runs_dir / run_id}")
    return 0


def verify_command(
    run_id: str,
    config_path: str,
    runs_dir: Path = RUNS_DIR,
    git: GitState | None = None,
    verifier: Verifier | None = None,
) -> int:
    """`finqa verify`: run the config's verifier over a run's saved drafts."""
    cfg = load_config(config_path)
    run_dir = runs_dir / run_id
    if not (run_dir / "run_meta.json").exists():
        raise RunRefused(f"no run {run_id} in {runs_dir}")
    split = json.loads((run_dir / "run_meta.json").read_text(encoding="utf-8"))["split"]
    check_split_allowed(split, git or git_state())
    check_model_frozen(split, cfg)
    verifier = verifier or resolve(VERIFIERS, cfg.verification.arm)
    results = run_verify(cfg, run_dir, verifier)
    failed = sum(r.error is not None for r in results)
    arm = cfg.verification.arm
    print(f"{run_id}: {len(results)} verified with {arm} ({failed} failed)")
    return 0
