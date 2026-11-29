"""Variance report (ROADMAP P9.1) from fake cache-off reruns. No model calls."""

import json
from pathlib import Path

import pytest
from test_report import FIXTURE, GOLD, judge_says_no
from test_report_grid import fake_verify
from test_report_p3 import git

from finqa.cli import build_parser
from finqa.config import CONFIGS_DIR, Config
from finqa.eval import report, report_variance, runner
from finqa.eval.questions import load_questions
from finqa.generators.base import Question, RunContext
from finqa.schemas import Claim, Draft

IDS = ["fb_synth_001", "fb_synth_002", "fb_synth_003"]


def fake_generate(question: Question, cfg: Config, ctx: RunContext) -> Draft:
    """fb_synth_001 is right (42) except in repeat 2; fb_synth_003 always right (1200);
    fb_synth_002 has a text gold the judge always rejects."""
    qid = question.question_id
    value = {"fb_synth_001": 42.0, "fb_synth_003": 1200.0}.get(qid, 1.0)
    if qid == "fb_synth_001" and ctx.run_id.endswith("_rep2"):
        value = 7.0
    claim = Claim(
        claim_id="c1", metric="answer", value=value, unit="USD", period="FY2022", chunk_ids=[]
    )
    return Draft(
        question_id=qid,
        retrieval_arm=cfg.retrieval.arm,
        answer_text=f"{value}",
        claims=[claim],
        answer_claim_id="c1",
        evidence={},
        trace_id=ctx.trace_id,
        latency_s=1.0,
        tokens_in=100,
        tokens_out=10,
    )


def draft(runs: Path, splits: Path, data: Path, repeat: int, state=None) -> str:
    runner.draft_command(
        str(CONFIGS_DIR / "variance" / "r1_v0_nocache.yaml"),
        split="test",
        subset=data / report_variance.SUBSET,
        runs_dir=runs,
        splits_path=splits,
        financebench_path=FIXTURE,
        git=state or git(),
        generator=fake_generate,
        repeat=repeat,
    )
    return next(p.name for p in runs.iterdir() if p.name.endswith(f"_rep{repeat}"))


def verify(runs: Path, run_id: str, config: str, state=None) -> None:
    runner.verify_command(
        run_id,
        str(CONFIGS_DIR / config),
        runs_dir=runs,
        git=state or git(),
        verifier=fake_verify,
    )


@pytest.fixture
def setup(tmp_path: Path):
    splits = tmp_path / "splits.json"
    types = dict(zip(IDS, ["single_fact", "calculation", "qualitative"], strict=True))
    splits.write_text(json.dumps({"dev": [], "test": IDS, "question_types": types}))
    data = tmp_path / "data"
    data.mkdir()
    (data / report_variance.SUBSET).write_text(json.dumps({"ids": IDS}))
    runs = tmp_path / "runs"
    run_ids = {}
    for r in report_variance.REPEATS:
        run_ids[r] = draft(runs, splits, data, r)
        verify(runs, run_ids[r], "variance/r1_v0_nocache.yaml")
        verify(runs, run_ids[r], "variance/r1_v2_nocache.yaml")
    questions = {q.question_id: q for q in load_questions("test", splits, FIXTURE)}
    return runs, tmp_path / "docs", data, questions, splits, run_ids


def make_report(runs, docs, data, questions, make_judge=None) -> int:
    return report.report_command(
        "variance",
        runs_dir=runs,
        docs_dir=docs,
        data_dir=data,
        questions=questions,
        gold=GOLD,
        make_judge=make_judge or (lambda cfg, run_id: judge_says_no),
    )


def row(out: str, start: str) -> str:
    return next(line for line in out.splitlines() if line.startswith(start))


def test_report_writes_the_spread(setup) -> None:
    runs, docs, data, questions, _, run_ids = setup
    assert make_report(runs, docs, data, questions) == 0
    out = (docs / report_variance.RESULTS_FILE).read_text(encoding="utf-8")
    for r, run_id in run_ids.items():
        assert f"repeat {r} `{run_id}`" in out
    assert "main at `ccccccc`" in out and "serving nondeterminism at T=0" in out
    # V0: 2/3, 1/3, 2/3 -> mean 55.6%, SD 19.2 pp, range 33.3 pp
    v0 = row(out, "| R1-V0 | 2/3")
    assert "| 1/3, 33.3% [" in v0 and "| 55.6% | 19.2 | 33.3 | 0/0, 0/0, 0/0 | not in runs/ |" in v0
    # V2 corrects fb_synth_001 every time: 2/3 in each repeat
    v2 = row(out, "| R1-V2 | 2/3")
    assert v2.count("2/3, 66.7% [") == 3 and "| 66.7% | 0.0 | 0.0 |" in v2
    # stability
    assert "| R1-V0 | 2/3 | 1/3 | 1/3 | 1/3 |" in out
    assert "| R1-V2 | 3/3 | 2/3 | 1/3 | 0/3 |" in out
    assert "Draft answer text identical in all repeats: 2/3 questions." in out
    # V2 effect per repeat: +0 in repeats 1 and 3, +33.3 (one fix) in repeat 2
    assert row(out, "| 1 | +0.0 |").endswith("| 0 / 0 | 1.000 |")
    assert row(out, "| 2 | +33.3 |").endswith("| 1 / 0 | 1.000 |")
    for run_id in run_ids.values():
        for arm in ("none", "grounded"):
            lines = (runs / run_id / f"scores_{arm}.jsonl").read_text().splitlines()
            assert len(lines) == 3


def test_judge_keeps_its_cache(setup) -> None:
    runs, docs, data, questions, _, _ = setup
    seen: list[bool] = []

    def make_judge(cfg: Config, run_id: str):
        seen.append(cfg.llm.cache)
        return judge_says_no

    make_report(runs, docs, data, questions, make_judge)
    assert seen == [True, True, True]


def test_grid_run_is_the_reference(setup) -> None:
    runs, docs, data, questions, splits, _ = setup
    from test_report_grid import draft as grid_draft

    grid_draft(runs, splits, "grid/r1_v0.yaml")  # the helper's glob also matches _nocache
    (run_id,) = [p.name for p in runs.glob("*_r1_v0_ccccccc")]
    verify(runs, run_id, "grid/r1_v0.yaml")
    verify(runs, run_id, "grid/r1_v2.yaml")
    assert make_report(runs, docs, data, questions) == 0
    out = (docs / report_variance.RESULTS_FILE).read_text(encoding="utf-8")
    assert f"Grid reference: `{run_id}` (cached responses)" in out
    assert "not in runs/" not in out
    # grid R1 gets fb_synth_001 and fb_synth_003 right: 2/3 in both cells
    assert row(out, "| R1-V0 | 2/3").endswith("| 0/0, 0/0, 0/0 | 2/3, 66.7% [0.0–100.0] |")
    assert row(out, "| R1-V2 | 2/3").endswith("| 0/0, 0/0, 0/0 | 2/3, 66.7% [0.0–100.0] |")


def test_variance_runs_are_not_picked_as_grid_runs(setup) -> None:
    from finqa.eval.report_grid import find_newest_full_test_run

    runs = setup[0]
    with pytest.raises(runner.RunRefused, match="no full test-split run of r1_v0"):
        find_newest_full_test_run(runs, "r1_v0")


def test_failures_are_shown_per_repeat(setup) -> None:
    runs, docs, data, questions, _, run_ids = setup
    path = runs / run_ids[3] / "drafts.jsonl"
    drafts = runner.read_jsonl(path, Draft)
    drafts[2] = drafts[2].model_copy(
        update={"answer_text": "", "claims": [], "answer_claim_id": None, "error": "boom"}
    )
    path.write_text("".join(d.model_dump_json() + "\n" for d in drafts))
    assert make_report(runs, docs, data, questions) == 0
    out = (docs / report_variance.RESULTS_FILE).read_text(encoding="utf-8")
    # fb_synth_003 failed in repeat 3: scored incorrect, and counted in the failure column
    assert "| 0/0, 0/0, 1/0 |" in row(out, "| R1-V0 | 2/3")
    assert "(1 with a failed generation in some repeat are not counted)" in out


def test_missing_repeat_refused(setup) -> None:
    runs, docs, data, questions, _, run_ids = setup
    (runs / run_ids[3] / "run_meta.json").unlink()
    with pytest.raises(runner.RunRefused, match="repeat 3"):
        make_report(runs, docs, data, questions)


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"git_commit": "d" * 40}, "different commits"),
        ({"git_dirty": True}, "clean main"),
        ({"cache": True}, "cache on"),
    ],
)
def test_bad_repeat_refused(setup, change, match) -> None:
    runs, docs, data, questions, _, run_ids = setup
    meta_path = runs / run_ids[2] / "run_meta.json"
    meta = json.loads(meta_path.read_text())
    if "cache" in change:
        meta["config"]["llm"]["cache"] = True
    else:
        meta.update(change)
    meta_path.write_text(json.dumps(meta))
    with pytest.raises(runner.RunRefused, match=match):
        make_report(runs, docs, data, questions)
    assert not (docs / report_variance.RESULTS_FILE).exists()


def test_unfinished_verify_refused(setup) -> None:
    runs, docs, data, questions, _, run_ids = setup
    path = runs / run_ids[1] / "verified_grounded.jsonl"
    path.write_text("".join(path.read_text().splitlines(keepends=True)[:2]))
    with pytest.raises(runner.RunRefused, match="covers 2 of the 3"):
        make_report(runs, docs, data, questions)


def test_cli_has_the_variance_milestone() -> None:
    args = build_parser().parse_args(["report", "--milestone", "variance"])
    assert args.milestone == "variance"
