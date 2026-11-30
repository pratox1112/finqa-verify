"""Variance report (ROADMAP P9.1): R1-V0 and R1-V2 rerun three times, cache off.

    uv run finqa draft  --config configs/variance/r1_v0_nocache.yaml --split test \
        --subset data/midterm_subset.json --repeat 1        # then --repeat 2, --repeat 3
    uv run finqa verify --run <each repeat> --config configs/variance/r1_v0_nocache.yaml
    uv run finqa verify --run <each repeat> --config configs/variance/r1_v2_nocache.yaml
    uv run finqa report --milestone variance

Reads the three repeats (run_meta.json: config r1_v0_nocache, the test split, the midterm
subset, repeat 1-3; the latest-started run per repeat), checks they come from one clean main
commit with the cache off and cover the 40 subset questions in both cells, scores them against
FinanceBench gold like every other report (text answers through the run's model as judge, with
the judge's cache on, so a (question, answer text) pair seen before gets the same verdict and
re-running the report is stable; an answer text new in a repeat is a new judge call), and writes
docs/RESULTS_VARIANCE.md. Temperature stays 0 (frozen), so the spread is serving
nondeterminism at T=0 (DECISIONS 2026-11-29). The grid's R1 run on the same 40 questions is
shown for reference when it is in runs/.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from finqa.config import Config
from finqa.eval import stats, tables
from finqa.eval.report_grid import find_newest_full_test_run
from finqa.eval.runner import RunRefused, read_jsonl
from finqa.eval.scoring import Gold, Judge, load_gold
from finqa.generators.base import Question
from finqa.schemas import Draft, VerifiedResult

RESULTS_FILE = "RESULTS_VARIANCE.md"
CONFIG_NAME = "r1_v0_nocache"  # configs/variance/; the V2 cell is verified on these drafts
SUBSET = "midterm_subset.json"
REPEATS = (1, 2, 3)
CELLS = {"R1-V0": "none", "R1-V2": "grounded"}  # label -> verification arm
GRID_CONFIG = "r1_v0"  # the grid's R1 draft run, for the reference row


def find_repeats(runs_dir: Path) -> dict[int, tuple[Path, dict]]:
    """Repeat number -> (run folder, meta): the latest-started run of each repeat."""
    found: dict[int, tuple[str, Path, dict]] = {}
    for meta_path in runs_dir.glob("*/run_meta.json"):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        key = (meta["config_name"], meta["split"], meta.get("subset"))
        repeat = meta.get("repeat")
        if key != (CONFIG_NAME, "test", SUBSET) or repeat not in REPEATS:
            continue
        candidate = (meta["started"], meta_path.parent, meta)
        # the latest start wins; an older complete run of the same repeat is not a fallback
        if repeat not in found or candidate[:2] > found[repeat][:2]:
            found[repeat] = candidate
    missing = [r for r in REPEATS if r not in found]
    if missing:
        listed = ", ".join(str(r) for r in missing)
        raise RunRefused(f"no {CONFIG_NAME} test run on {SUBSET} for repeat {listed}")
    return {r: (found[r][1], found[r][2]) for r in REPEATS}


def check_repeats(metas: Mapping[int, dict]) -> str:
    """The commit all repeats share; refuses mixed commits, a run not from a clean main, or a
    run with the cache on (the runner refuses --repeat with the cache on too)."""
    commits = {m["git_commit"] for m in metas.values()}
    if len(commits) != 1:
        raise RunRefused(
            "the variance repeats come from different commits (the latest-started run of each "
            "repeat is used; remove stray run folders)"
        )
    for r, m in metas.items():
        if m["git_branch"] != "main" or m["git_dirty"]:
            raise RunRefused(f"repeat {r} was not run from a clean main")
        if m["config"]["llm"].get("cache", True):
            raise RunRefused(f"repeat {r} ran with the response cache on")
    return commits.pop()


def load_cell(
    run_dir: Path, arm: str, ids: set[str], what: str
) -> tuple[list[Draft], list[VerifiedResult]]:
    """One run's drafts and its verified_{arm}.jsonl, restricted to `ids` and checked to cover
    them exactly once."""
    drafts = [d for d in read_jsonl(run_dir / "drafts.jsonl", Draft) if d.question_id in ids]
    verified = [
        v
        for v in read_jsonl(run_dir / f"verified_{arm}.jsonl", VerifiedResult)
        if v.question_id in ids
    ]
    for name, got in (
        ("drafts", [d.question_id for d in drafts]),
        (arm, [v.question_id for v in verified]),
    ):
        if len(got) != len(set(got)):
            raise RunRefused(f"{what}: {name} repeats a question")
        if set(got) != ids:
            raise RunRefused(
                f"{what} covers {len(set(got) & ids)} of the {len(ids)} subset questions "
                f"({name} in {run_dir.name}); finish the run first, or remove a stray "
                "run folder of the same repeat (the latest-started one is used)"
            )
    return drafts, verified


def cached_judge_config(cfg: Config) -> Config:
    """The run's config with the response cache on, for the judge only: identical (question,
    answer text) pairs get identical verdicts. Answer texts new in a repeat still need a judge
    call, so the judge's own T=0 nondeterminism can enter the spread for text answers."""
    return cfg.model_copy(update={"llm": cfg.llm.model_copy(update={"cache": True})})


def correct(rows: Sequence[tables.Row]) -> dict[str, bool]:
    return {r.question_id: r.outcome == "correct" for r in rows}


def pp(x: float) -> str:
    return f"{100 * x:.1f}"


def spread_table(
    rows: Mapping[str, Mapping[int, Sequence[tables.Row]]],
    reference: Mapping[str, Sequence[tables.Row]] | None,
    failures: Mapping[str, Mapping[int, tuple[int, int]]],
) -> str:
    """Accuracy per repeat with its bootstrap CI, then mean, SD and range across repeats, and
    the failed generations / verifications per repeat (scored incorrect / as the draft), so a
    failure-driven drop is not read as model nondeterminism."""
    lines = [
        "| Cell | " + " | ".join(f"Repeat {r}" for r in REPEATS) + " | Mean | SD (pp) | "
        "Range (pp) | Failed gen / verify per repeat | Grid run (cached) |",
        "|---|" + "---|" * (len(REPEATS) + 5),
    ]
    for label, by_repeat in rows.items():
        accs, cells = [], []
        for r in REPEATS:
            ok = [x.outcome == "correct" for x in by_repeat[r]]
            accs.append(sum(ok) / len(ok))
            cells.append(stats.rate(sum(ok), len(ok), ok))
        ref = "not in runs/"
        if reference is not None:
            ok = [x.outcome == "correct" for x in reference[label]]
            ref = stats.rate(sum(ok), len(ok), ok)
        failed = ", ".join(f"{g}/{v}" for g, v in (failures[label][r] for r in REPEATS))
        lines.append(
            f"| {label} | "
            + " | ".join(cells)
            + f" | {pp(statistics.mean(accs))}% | {pp(statistics.stdev(accs))} | "
            f"{pp(max(accs) - min(accs))} | {failed} | {ref} |"
        )
    return "\n".join(lines)


def stability_table(
    rows: Mapping[str, Mapping[int, Sequence[tables.Row]]],
    drafts: Mapping[int, Sequence[Draft]],
    n: int,
) -> str:
    """Per question across the repeats: same outcome every time, correct in all, in none, and
    (drafts) the same answer text every time."""
    lines = [
        "| Cell | Same outcome in all repeats | Correct in all | Correct in none | Mixed |",
        "|---|---|---|---|---|",
    ]
    for label, by_repeat in rows.items():
        outcomes: dict[str, set[str]] = {}
        correct_count: dict[str, int] = {}
        for r in REPEATS:
            for x in by_repeat[r]:
                outcomes.setdefault(x.question_id, set()).add(x.outcome)
                correct_count[x.question_id] = correct_count.get(x.question_id, 0) + (
                    x.outcome == "correct"
                )
        same = sum(len(o) == 1 for o in outcomes.values())
        all_ok = sum(c == len(REPEATS) for c in correct_count.values())
        none_ok = sum(c == 0 for c in correct_count.values())
        lines.append(
            f"| {label} | {same}/{n} | {all_ok}/{n} | {none_ok}/{n} | {n - all_ok - none_ok}/{n} |"
        )
    texts: dict[str, set[str]] = {}
    failed: set[str] = set()
    for r in REPEATS:
        for d in drafts[r]:
            texts.setdefault(d.question_id, set()).add(d.answer_text)
            if d.error is not None:
                failed.add(d.question_id)
    identical = sum(len(t) == 1 for qid, t in texts.items() if qid not in failed)
    note = f" ({len(failed)} with a failed generation in some repeat are not counted)"
    return (
        "\n".join(lines)
        + f"\n\nDraft answer text identical in all repeats: {identical}/{n} questions"
        + (note if failed else "")
        + "."
    )


def effect_table(rows: Mapping[str, Mapping[int, Sequence[tables.Row]]]) -> str:
    """The V2 effect (R1-V2 minus R1-V0 accuracy) in each repeat, with its paired McNemar test,
    so the spread of the effect can be compared with the grid's."""
    lines = [
        "| Repeat | R1-V2 − R1-V0 (pp) | Paired 95% CI (pp) | V2 fixed / broke | McNemar p |",
        "|---|---|---|---|---|",
    ]
    for r in REPEATS:
        v0, v2 = correct(rows["R1-V0"][r]), correct(rows["R1-V2"][r])
        ids = sorted(v0)
        a, b = [v0[i] for i in ids], [v2[i] for i in ids]
        test = stats.mcnemar(a, b)
        ci = stats.paired_diff_ci(a, b)
        assert ci is not None
        diff = (sum(b) - sum(a)) / len(ids)
        lines.append(
            f"| {r} | {100 * diff:+.1f} | [{100 * ci[0]:+.1f}, {100 * ci[1]:+.1f}] | "
            f"{test.only_b} / {test.only_a} | {test.p_value:.3f} |"
        )
    return "\n".join(lines)


def results_markdown(
    run_ids: Mapping[int, str],
    commit: str,
    rows: Mapping[str, Mapping[int, Sequence[tables.Row]]],
    drafts: Mapping[int, Sequence[Draft]],
    reference: Mapping[str, Sequence[tables.Row]] | None,
    reference_run: str | None,
    n: int,
    failures: Mapping[str, Mapping[int, tuple[int, int]]],
) -> str:
    runs = ", ".join(f"repeat {r} `{run_ids[r]}`" for r in REPEATS)
    ref = (
        f"Grid reference: `{reference_run}` (cached responses), the same {n} questions."
        if reference_run
        else "Grid reference: the grid's R1 run is not in runs/, so its column is empty."
    )
    return (
        "\n\n".join(
            [
                "# Variance reruns (ROADMAP P9.1)",
                "Generated by `uv run finqa report --milestone variance`; do not edit by hand.",
                f"R1-V0 and R1-V2 rerun {len(REPEATS)} times on the {n}-question midterm test "
                f"subset (`data/{SUBSET}`) with the response cache off (`configs/variance/`), from "
                f"main at `{commit[:7]}`: {runs}. Temperature is 0 (the frozen model settings), so "
                "the spread is serving nondeterminism at T=0, not sampling variation "
                "(DECISIONS 2026-11-29). Strict scoring against FinanceBench gold; a failed "
                "generation scores incorrect, a failed verification as its unchanged draft. "
                "The judge's cache stays on, so a repeated answer text gets the same verdict; "
                "a new answer text is a new judge call. Bootstrap 95% CIs over questions. " + ref,
                "**Table V-A. Accuracy per repeat**",
                spread_table(rows, reference, failures),
                "SD: the sample standard deviation of the repeat accuracies, in percentage points.",
                "**Table V-B. Per-question stability across repeats**",
                stability_table(rows, drafts, n),
                "**Table V-C. The V2 effect in each repeat**",
                effect_table(rows),
            ]
        )
        + "\n"
    )


def grid_reference(
    runs_dir: Path,
    questions: dict[str, Question],
    gold: dict[str, Gold],
    ids: set[str],
    make_judge: Callable[[Config, str], Judge],
) -> tuple[dict[str, list[tables.Row]], str] | None:
    """The grid's R1 cells scored on the subset questions, or None when its run is absent."""
    try:
        run_dir, meta = find_newest_full_test_run(runs_dir, GRID_CONFIG)
    except RunRefused:
        return None
    cfg = Config.model_validate(meta["config"])
    judge = make_judge(cfg, run_dir.name)
    out: dict[str, list[tables.Row]] = {}
    for label, arm in CELLS.items():
        drafts, verified = load_cell(run_dir, arm, ids, f"grid {label}")
        out[label] = tables.score_run(
            drafts, questions, gold, cfg.verification.tolerance, judge, verified=verified
        )
    return out, run_dir.name


def report_variance(
    runs_dir: Path,
    docs_dir: Path,
    questions: dict[str, Question],
    gold: dict[str, Gold] | None,
    make_judge: Callable[[Config, str], Judge],
    subset_path: Path,
) -> int:
    """Score the three repeats of both cells and write docs/RESULTS_VARIANCE.md."""
    gold = gold or load_gold()
    ids = set(json.loads(subset_path.read_text(encoding="utf-8"))["ids"])
    if not ids <= set(questions):
        raise RunRefused(f"{subset_path.name} has IDs that are not test questions")
    found = find_repeats(runs_dir)
    commit = check_repeats({r: meta for r, (_, meta) in found.items()})
    rows: dict[str, dict[int, list[tables.Row]]] = {label: {} for label in CELLS}
    drafts_by_repeat: dict[int, list[Draft]] = {}
    failures: dict[str, dict[int, tuple[int, int]]] = {label: {} for label in CELLS}
    for r, (run_dir, meta) in found.items():
        cfg = cached_judge_config(Config.model_validate(meta["config"]))
        judge = make_judge(cfg, run_dir.name)
        for label, arm in CELLS.items():
            drafts, verified = load_cell(run_dir, arm, ids, f"repeat {r} {label}")
            drafts_by_repeat[r] = drafts
            failures[label][r] = (
                sum(d.error is not None for d in drafts),
                sum(v.error is not None for v in verified),
            )
            rows[label][r] = tables.score_run(
                drafts, questions, gold, cfg.verification.tolerance, judge, verified=verified
            )
    for r, (run_dir, _) in found.items():
        for label, arm in CELLS.items():
            tables.write_rows(rows[label][r], run_dir / f"scores_{arm}.jsonl")
    ref = grid_reference(runs_dir, questions, gold, ids, make_judge)
    docs_dir.mkdir(parents=True, exist_ok=True)
    (docs_dir / RESULTS_FILE).write_text(
        results_markdown(
            {r: found[r][0].name for r in REPEATS},
            commit,
            rows,
            drafts_by_repeat,
            ref[0] if ref else None,
            ref[1] if ref else None,
            len(ids),
            failures,
        ),
        encoding="utf-8",
    )
    print(f"variance: {len(REPEATS)} repeats x {len(CELLS)} cells -> {docs_dir / RESULTS_FILE}")
    return 0
