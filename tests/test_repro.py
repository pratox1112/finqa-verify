"""The reproducibility package (ROADMAP P11.2): finqa.repro build / check / unpack."""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path

import pytest

from finqa import repro
from finqa.eval.runner import GitState, RunRefused

ROOT = Path(__file__).resolve().parents[1]
CLEAN_MAIN = GitState(commit="a" * 40, short="aaaaaaa", branch="main", dirty=False)
LABELS = b'{"claim": "c1", "label": "correct"}\n'


def make_runs(runs_dir: Path, *, skip: str | None = None, optional: bool = True) -> None:
    for run in repro.PUBLISHED:
        if run.path == skip or (run.optional and not optional):
            continue
        folder = runs_dir / run.path
        folder.mkdir(parents=True)
        for name in run.files:
            body = {"run_id": Path(run.path).name} if name == "run_meta.json" else {"x": 1}
            (folder / name).write_text(json.dumps(body), encoding="utf-8")


def make_cache(cache: Path, files: dict[str, str]) -> Path:
    for key, text in files.items():
        (cache / key).parent.mkdir(parents=True, exist_ok=True)
        (cache / key).write_text(text, encoding="utf-8")
    return cache


@pytest.fixture
def setup(tmp_path: Path) -> dict[str, Path]:
    runs = tmp_path / "runs"
    make_runs(runs)
    labels = tmp_path / "final_labels.jsonl"
    labels.write_bytes(LABELS)
    return {
        "runs": runs,
        "cache": make_cache(tmp_path / "cache", {"ab/ab12.json": '{"r": 1}'}),
        "labels": labels,
        "out": tmp_path / "pkg.zip",
    }


def build(s: dict[str, Path], **kw: object) -> dict:
    args = {
        "repo_root": ROOT,
        "git": lambda: CLEAN_MAIN,
        "labels_md5": hashlib.md5(LABELS).hexdigest(),
    }
    args.update(kw)
    return repro.build(s["runs"], [s["cache"]], s["labels"], s["out"], **args)  # type: ignore[arg-type]


# --- The published run list matches the results files -----------------------------------------


@pytest.mark.parametrize("run", [r for r in repro.PUBLISHED], ids=lambda r: r.path)
def test_every_published_run_is_named_in_its_results_file(run: repro.Published) -> None:
    name = Path(run.path).name
    texts = [(ROOT / f).read_text(encoding="utf-8") for f in run.used_by.split(", ")]
    assert any(name in t for t in texts)


def test_every_run_named_in_a_results_header_is_published() -> None:
    files = ["docs/RESULTS_P3.md", "docs/RESULTS_GRID.md", "docs/RESULTS_VARIANCE.md"]
    files += ["docs/RESULTS_RQ2.md", "docs/RESULTS_midterm_subset.md", "docs/PILOT.md"]
    files += [f"reports/{p.name}" for p in sorted((ROOT / "reports").glob("rq2_perturbation*.md"))]
    named = set()
    for f in files:
        head = "\n".join((ROOT / f).read_text(encoding="utf-8").splitlines()[:8])
        named |= set(re.findall(r"20\d\d-\d\d-\d\d_[a-z0-9_]+_[0-9a-f]{7}(?:_[a-z0-9_]+)?", head))
    published = {Path(r.path).name for r in repro.PUBLISHED}
    assert named <= published, named - published


def test_midterm_runs_match_the_pinned_report_runs() -> None:
    from finqa.eval.report import M1_RUNS

    published = {Path(r.path).name for r in repro.PUBLISHED}
    assert set(M1_RUNS["full"]) <= published
    assert set(M1_RUNS["subset"]) <= published


def test_repo_files_exist() -> None:
    for name in repro.REPO_FILES:
        assert (ROOT / name).exists(), name


# --- build ------------------------------------------------------------------------------------


def test_build_writes_every_run_cache_labels_and_repo_copy(setup: dict[str, Path]) -> None:
    m = build(setup)
    assert m["commit"] == CLEAN_MAIN.commit
    assert m["missing_optional"] == []
    with zipfile.ZipFile(setup["out"]) as z:
        names = set(z.namelist())
    assert "runs/2026-11-22_r1_v0_7309952/verified_self_check.jsonl" in names
    assert "runs/pilot/2026-10-30_pilot_6de325e/results.jsonl" in names
    assert f"runs/{repro.LABELS_PATH}" in names
    assert ".cache/llm/ab/ab12.json" in names
    assert "repo/data/splits.json" in names
    assert "repo/configs/base.yaml" in names
    assert "repo/src/finqa/prompts/FROZEN.txt" in names


def test_build_is_byte_identical_for_the_same_inputs(setup: dict[str, Path]) -> None:
    build(setup)
    first = setup["out"].read_bytes()
    build(setup)
    assert setup["out"].read_bytes() == first


def test_build_refuses_a_missing_required_run(tmp_path: Path, setup: dict[str, Path]) -> None:
    setup["runs"] = tmp_path / "other_runs"
    make_runs(setup["runs"], skip="2026-11-08_r0_v0_835b8b8")
    with pytest.raises(RunRefused, match="2026-11-08_r0_v0_835b8b8: missing"):
        build(setup)
    assert not setup["out"].exists()


def test_build_lists_missing_optional_runs(tmp_path: Path, setup: dict[str, Path]) -> None:
    setup["runs"] = tmp_path / "no_optional"
    make_runs(setup["runs"], optional=False)
    m = build(setup)
    assert set(m["missing_optional"]) == {r.path for r in repro.PUBLISHED if r.optional}


def test_build_refuses_a_run_without_a_verified_file(setup: dict[str, Path]) -> None:
    (setup["runs"] / "2026-11-22_r0_v0_7309952" / "verified_grounded.jsonl").unlink()
    with pytest.raises(RunRefused, match="no verified_grounded.jsonl"):
        build(setup)


def test_build_refuses_a_run_meta_for_another_run(setup: dict[str, Path]) -> None:
    meta = setup["runs"] / "2026-12-02_restatement_v0_ed6bae0" / "run_meta.json"
    meta.write_text(json.dumps({"run_id": "something_else"}), encoding="utf-8")
    with pytest.raises(RunRefused, match="names 'something_else'"):
        build(setup)


def test_build_refuses_other_labels(setup: dict[str, Path]) -> None:
    with pytest.raises(RunRefused, match="not the reported file"):
        build(setup, labels_md5="0" * 32)


@pytest.mark.parametrize(
    "state",
    [
        GitState(commit="a" * 40, short="aaaaaaa", branch="feature", dirty=False),
        GitState(commit="a" * 40, short="aaaaaaa", branch="main", dirty=True),
    ],
)
def test_build_refuses_outside_clean_main(setup: dict[str, Path], state: GitState) -> None:
    with pytest.raises(RunRefused, match="clean checkout of main"):
        build(setup, git=lambda: state)


def test_build_merges_caches_and_refuses_disagreeing_copies(
    tmp_path: Path, setup: dict[str, Path]
) -> None:
    other = make_cache(tmp_path / "cache2", {"ab/ab12.json": '{"r": 1}', "cd/cd34.json": "{}"})
    m = repro.build(
        setup["runs"],
        [setup["cache"], other],
        setup["labels"],
        setup["out"],
        repo_root=ROOT,
        git=lambda: CLEAN_MAIN,
        labels_md5=hashlib.md5(LABELS).hexdigest(),
    )
    assert {".cache/llm/ab/ab12.json", ".cache/llm/cd/cd34.json"} <= set(m["files"])

    make_cache(other, {"ab/ab12.json": '{"r": 2}'})
    with pytest.raises(RunRefused, match="ab/ab12.json: differs"):
        repro.build(
            setup["runs"],
            [setup["cache"], other],
            setup["labels"],
            setup["out"],
            repo_root=ROOT,
            git=lambda: CLEAN_MAIN,
            labels_md5=hashlib.md5(LABELS).hexdigest(),
        )


def test_build_refuses_anything_that_looks_like_a_key(setup: dict[str, Path]) -> None:
    make_cache(setup["cache"], {"ef/ef56.json": '{"k": "gsk_' + "A1" * 15 + '"}'})
    with pytest.raises(RunRefused, match="ef56.json: looks like it holds an API key"):
        build(setup)


# --- check and unpack -------------------------------------------------------------------------


def test_check_passes_a_fresh_package(setup: dict[str, Path]) -> None:
    build(setup)
    assert repro.check(setup["out"])["commit"] == CLEAN_MAIN.commit


def test_check_catches_a_changed_file(tmp_path: Path, setup: dict[str, Path]) -> None:
    build(setup)
    tampered = tmp_path / "tampered.zip"
    with zipfile.ZipFile(setup["out"]) as src, zipfile.ZipFile(tampered, "w") as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == ".cache/llm/ab/ab12.json":
                data = b'{"r": 999}'
            dst.writestr(info, data)
    with pytest.raises(RunRefused, match="ab12.json: checksum differs"):
        repro.check(tampered)


def test_unpack_writes_runs_and_cache_only(tmp_path: Path, setup: dict[str, Path]) -> None:
    build(setup)
    clone = tmp_path / "clone"
    written, same = repro.unpack(setup["out"], clone)
    assert written > 0 and same == 0
    assert (clone / "runs" / repro.LABELS_PATH).read_bytes() == LABELS
    assert (clone / ".cache/llm/ab/ab12.json").is_file()
    assert not (clone / "repo").exists()
    assert repro.unpack(setup["out"], clone) == (0, written)


def test_unpack_never_overwrites_a_different_file(tmp_path: Path, setup: dict[str, Path]) -> None:
    build(setup)
    clone = tmp_path / "clone"
    make_cache(clone / ".cache" / "llm", {"ab/ab12.json": "mine"})
    with pytest.raises(RunRefused, match="already exist with different content"):
        repro.unpack(setup["out"], clone)
    assert (clone / ".cache/llm/ab/ab12.json").read_text(encoding="utf-8") == "mine"
    assert not (clone / "runs").exists()


def test_cli_check_reports_ok(setup: dict[str, Path], capsys: pytest.CaptureFixture[str]) -> None:
    build(setup)
    assert repro.main(["check", str(setup["out"])]) == 0
    assert "files OK" in capsys.readouterr().out
