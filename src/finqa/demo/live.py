"""The demo's live mode (ROADMAP P10.2): answer a new question with R1 + V2.

Live mode runs the real pipeline: the agent (R1) drafts an answer, grounded verification (V2)
checks and revises it, both with the experiment settings of `configs/grid/r1_v2.yaml` and the
frozen model. It needs what a clean clone does not have, so the app offers it only when
`available()` says so: a model endpoint (VLLM_BASE_URL, e.g. the Explorer vLLM server through
an SSH tunnel) and the search index in data/chroma (shared artifact location, CONTRIBUTING.md).

Live answers are demo output: they go to no run folder and are never scored.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from finqa.config import CONFIGS_DIR, Config, Secrets, load_config
from finqa.demo import view
from finqa.generators.base import Question, RunContext
from finqa.schemas import Draft, VerifiedResult

LIVE_CONFIG = CONFIGS_DIR / "grid" / "r1_v2.yaml"
RUN_ID = "demo"  # agent traces go to runs/demo/agent_traces/ (gitignored)

Generate = Callable[[Question, Config, RunContext], Draft]
Verify = Callable[[Draft, Config, str, str | None], VerifiedResult]


def available(secrets: Secrets | None = None, index_dir: Path | None = None) -> tuple[bool, str]:
    """(True, "") if live mode can run here, else (False, what is missing)."""
    if index_dir is None:
        from finqa.ingestion.index import INDEX_DIR

        index_dir = INDEX_DIR
    secrets = secrets or Secrets()
    cfg = load_config(LIVE_CONFIG)
    missing = []
    if cfg.model.id.startswith("vllm:") and not secrets.vllm_base_url:
        missing.append("a model endpoint (set VLLM_BASE_URL in .env)")
    if cfg.model.id.startswith("groq:") and not secrets.groq_api_key:
        missing.append("a Groq key (set GROQ_API_KEY in .env)")
    if not index_dir.exists():
        missing.append(f"the search index ({index_dir}; see CONTRIBUTING.md, shared artifacts)")
    return (not missing, " and ".join(missing))


def _generate(question: Question, cfg: Config, ctx: RunContext) -> Draft:
    from finqa.generators import agent

    return agent.generate(question, cfg, ctx)


def _verify(draft: Draft, cfg: Config, question: str, cik: str | None) -> VerifiedResult:
    from finqa.llm import LLM
    from finqa.verifiers.grounded import GroundedVerifier

    return GroundedVerifier(cfg, LLM(cfg), context=lambda _: (question, cik))(draft, cfg)


def answer(
    question: str,
    company: str,
    cik: str | None,
    *,
    cfg: Config | None = None,
    generate: Generate = _generate,
    verify: Verify = _verify,
) -> dict[str, Any]:
    """Draft and verify one new question; returns a demo entry (finqa.demo.view)."""
    if not question.strip():
        raise ValueError("ask a question first")
    cfg = cfg or load_config(LIVE_CONFIG)
    qid = f"demo_{uuid.uuid4().hex[:12]}"
    q = Question(
        question_id=qid,
        company=company,
        question=question.strip(),
        doc_name="",
        doc_type="",
        doc_period=0,
        question_type="",
    )
    draft = generate(q, cfg, RunContext(run_id=RUN_ID, thread_id=qid, trace_id=qid))
    verified = verify(draft, cfg, q.question, cik)
    return view.entry(
        draft, verified, kind="live", question=q.question, company=company, run_id="live"
    )
