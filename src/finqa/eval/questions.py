"""Questions for a split.

"dev" and "test" are FinanceBench records joined with data/splits.json (ROADMAP P2.1).
"rq2_restatements" is the RQ2a question set built by `finqa.rq2.questions` (ROADMAP P6.2):
questions whose two source filings disagree, with no FinanceBench gold answer.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from finqa.generators.base import Question
from finqa.ingestion import financebench
from finqa.rq2 import questions as rq2

SPLITS_PATH = Path(__file__).resolve().parents[3] / "data" / "splits.json"
FINANCEBENCH_SPLITS = ("dev", "test")


def load_splits(path: Path = SPLITS_PATH) -> dict[str, Any]:
    return dict(json.loads(path.read_text(encoding="utf-8")))


def to_question(record: dict[str, Any], question_type: str) -> Question:
    evidence = tuple(
        e["evidence_text"] for e in record.get("evidence") or [] if e.get("evidence_text")
    )
    return Question(
        question_id=record["financebench_id"],
        company=record["company"],
        question=record["question"],
        doc_name=record["doc_name"],
        doc_type=record["doc_type"],
        doc_period=int(record["doc_period"]),
        question_type=question_type,
        gold_evidence=evidence,
    )


def load_questions(
    split: str,
    splits_path: Path = SPLITS_PATH,
    financebench_path: Path = financebench.DEFAULT_PATH,
    rq2_path: Path = rq2.QUESTIONS_PATH,
) -> list[Question]:
    """Questions of `split`, in the order the split's own file lists them.

    "rq2_restatements" comes from the RQ2a question file, not FinanceBench; those questions
    carry no gold answer and no gold evidence (ROADMAP P6.2).
    """
    if split == "rq2_restatements":
        if not rq2_path.exists():
            raise ValueError(
                f"no RQ2a question set at {rq2_path}; build it with "
                "`uv run python -m finqa.rq2.questions` (ROADMAP P6.2)"
            )
        return rq2.load_questions(rq2_path)
    splits = load_splits(splits_path)
    if split not in FINANCEBENCH_SPLITS:
        raise ValueError(f"unknown split {split!r}")
    records = financebench.by_id(financebench.load(financebench_path))
    missing = [q for q in splits[split] if q not in records]
    if missing:
        raise ValueError(
            f"{len(missing)} {split} questions not in FinanceBench, e.g. {missing[:3]}"
        )
    types = splits["question_types"]
    return [to_question(records[q], types[q]) for q in splits[split]]
