"""The demo's saved answers (ROADMAP P10.2): `app/demo_bundle.json`, committed.

    uv run python -m finqa.demo.bundle --dev <run_id> --restatement <run_id> \
        [--perturbation <run_id> ...]

A clean clone has no GPU, search index or runs, so the demo (Gate 10) replays real answers
from saved runs instead: each named run's drafts and V2 results (verified_grounded.jsonl),
turned into demo entries by finqa.demo.view. Only dev-split and RQ2 runs are accepted, never
the test split (DECISIONS 2026-12-05). Rebuild it after rerunning those runs; never edit it by
hand.

- dev: an agent run on the dev split, verified with V2; the reference shown is the
  FinanceBench gold answer.
- restatement: the RQ2a V2 run; the reference is the two values the filings report.
- perturbation: an RQ2b run on perturbed evidence, verified with V2; the reference is the
  value in the original filing and the perturbation factor.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from finqa.config import Config
from finqa.demo import view
from finqa.eval.runner import RUNS_DIR, RunRefused, read_jsonl
from finqa.schemas import Draft, VerifiedResult

REPO_ROOT = Path(__file__).resolve().parents[3]
BUNDLE_PATH = REPO_ROOT / "app" / "demo_bundle.json"
VERIFIED_FILE = "verified_grounded.jsonl"
ALLOWED_SPLITS = {"dev": {"dev"}, "restatement": {"rq2_restatements"}}  # perturbation: any but test


def load_run(run_dir: Path, kind: str) -> tuple[dict, list[Draft], dict[str, VerifiedResult]]:
    meta = json.loads((run_dir / "run_meta.json").read_text(encoding="utf-8"))
    split = meta["split"]
    if split == "test" or (kind in ALLOWED_SPLITS and split not in ALLOWED_SPLITS[kind]):
        raise RunRefused(
            f"{run_dir.name} is a {split!r} run; the {kind} demo examples need "
            f"{sorted(ALLOWED_SPLITS.get(kind, {'a non-test split'}))}"
        )
    drafts = read_jsonl(run_dir / "drafts.jsonl", Draft)
    verified = {v.question_id: v for v in read_jsonl(run_dir / VERIFIED_FILE, VerifiedResult)}
    if not verified:
        raise RunRefused(f"{run_dir.name} has no {VERIFIED_FILE}: run V2 on it first")
    return meta, drafts, verified


def _dev_context() -> dict[str, tuple[str, str, dict[str, Any]]]:
    from finqa.ingestion import financebench

    return {
        r["financebench_id"]: (
            r["question"],
            r["company"],
            {"label": "FinanceBench gold answer", "text": str(r["answer"])},
        )
        for r in financebench.load()
    }


def _restatement_context() -> dict[str, tuple[str, str, dict[str, Any]]]:
    from finqa.rq2 import questions

    out = {}
    for q in questions.load():
        original = view.format_value(q.original_value, q.unit)
        restated = view.format_value(q.restated_value, q.unit)
        out[q.question_id] = (
            q.question,
            q.company,
            {
                "label": "What the filings report",
                "text": f"original {original} ({q.original_form} filed "
                f"{q.original_filed}); restated {restated} ({q.restated_form} "
                f"filed {q.restated_filed}). Both are truthful filings: neither is gold.",
            },
        )
    return out


def _perturbation_context(cfg: Config) -> dict[str, tuple[str, str, dict[str, Any]]]:
    from finqa.rq2 import perturb_questions

    factor = cfg.perturbation.factor if cfg.perturbation else None
    out = {}
    for q in perturb_questions.load():
        text = f"value in the original filing {view.format_value(q.answer, 'USD')}"
        if factor is not None:
            text += f"; every number in the evidence the model saw was multiplied by {factor:g}"
        out[q.question_id] = (
            q.question,
            q.company,
            {"label": "Original filing vs the perturbed evidence", "text": text},
        )
    return out


def entries(run_dir: Path, kind: str) -> list[dict[str, Any]]:
    meta, drafts, verified = load_run(run_dir, kind)
    if kind == "dev":
        context = _dev_context()
    elif kind == "restatement":
        context = _restatement_context()
    else:
        context = _perturbation_context(Config.model_validate(meta["config"]))
    out = []
    for d in drafts:
        if d.question_id not in context:
            raise RunRefused(f"{run_dir.name}: no question text for {d.question_id}")
        question, company, reference = context[d.question_id]
        out.append(
            view.entry(
                d,
                verified.get(d.question_id),
                kind=kind,
                question=question,
                company=company,
                run_id=run_dir.name,
                reference=reference,
            )
        )
    return out


def build(runs: dict[str, list[str]], runs_dir: Path = RUNS_DIR) -> dict[str, Any]:
    """{kind: [run_id, ...]} -> the bundle."""
    out: dict[str, Any] = {"runs": {}, "entries": []}
    for kind, run_ids in runs.items():
        for run_id in run_ids:
            run_dir = runs_dir / run_id
            meta = json.loads((run_dir / "run_meta.json").read_text(encoding="utf-8"))
            out["runs"][run_id] = {
                "kind": kind,
                "split": meta["split"],
                "config": meta["config_name"],
                "model": meta["config"]["model"]["id"],
                "commit": meta.get("git_commit", "")[:7],
            }
            out["entries"] += entries(run_dir, kind)
    return out


def write(bundle: dict[str, Any], path: Path = BUNDLE_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(bundle, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--dev", action="append", default=[], help="dev-split agent run with V2")
    p.add_argument("--restatement", action="append", default=[], help="RQ2a V2 run")
    p.add_argument("--perturbation", action="append", default=[], help="RQ2b V2 run")
    p.add_argument("--out", type=Path, default=BUNDLE_PATH)
    a = p.parse_args(argv)
    runs = {"dev": a.dev, "restatement": a.restatement, "perturbation": a.perturbation}
    bundle = build({k: v for k, v in runs.items() if v})
    path = write(bundle, a.out)
    print(f"wrote {path}: {len(bundle['entries'])} entries from {len(bundle['runs'])} runs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
