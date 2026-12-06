"""The reproducibility package (ROADMAP P11.2): one zip, attached to a GitHub release.

    uv run python -m finqa.repro build  --runs-dir runs --cache-dir .cache/llm \
        [--cache-dir <another machine's .cache/llm> ...] --labels <final_labels.jsonl> \
        --out finqa-repro.zip
    uv run python -m finqa.repro check  finqa-repro.zip
    uv run python -m finqa.repro unpack finqa-repro.zip

The package holds what git does not: every published run (PUBLISHED, the runs named in the
results files), the response cache that replays them, and the claim labels. It also carries
copies of the files that define the experiments (REPO_FILES: configs, frozen prompts, the split,
the scope and the decisions log) as they were at the release commit, so the package can be read
on its own. MANIFEST.json records the commit and a SHA-256 for every file.

`build` refuses rather than ship an incomplete or mixed package: a published run that is
missing or lacks a file its report reads, labels that are not the reported ones, two cache
copies of one request that disagree, anything that looks like an API key, or a working tree
that is not a clean `main` (the copies must match the tagged commit). Optional runs (the
Groq-served pilot and midterm subset) are listed in the manifest as missing when absent.

`unpack` checks every checksum, then puts runs into `runs/` and the cache into `.cache/llm/`,
never overwriting a different file. After it, `uv run finqa report` regenerates the results.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from finqa.eval.runner import REPO_ROOT, GitState, RunRefused, git_state

CACHE_DIR = REPO_ROOT / ".cache" / "llm"
RUNS_DIR = REPO_ROOT / "runs"
MANIFEST = "MANIFEST.json"
ZIP_TIME = (2026, 1, 1, 0, 0, 0)  # fixed, so the same inputs give the same zip bytes


@dataclass(frozen=True)
class Published:
    path: str  # under runs/
    used_by: str  # the results file it is behind
    files: tuple[str, ...] = ("run_meta.json", "drafts.jsonl")
    optional: bool = False


# The files each kind of run must have: what its report reads.
DRAFTS = ("run_meta.json", "drafts.jsonl")
GRID = (*DRAFTS, "verified_none.jsonl", "verified_self_check.jsonl", "verified_grounded.jsonl")
V0_V2 = (*DRAFTS, "verified_none.jsonl", "verified_grounded.jsonl")
V2 = (*DRAFTS, "verified_grounded.jsonl")

# The runs behind every published result, as each results file names them.
PUBLISHED: tuple[Published, ...] = (
    Published("2026-11-08_s0_closed_book_835b8b8", "docs/RESULTS.md"),
    Published("2026-11-08_r0_v0_835b8b8", "docs/RESULTS.md"),
    Published("2026-11-22_r0_v0_7309952", "docs/RESULTS_P3.md, docs/RESULTS_GRID.md", GRID),
    Published("2026-11-22_r0_calc_v0_7309952", "docs/RESULTS_P3.md"),
    Published("2026-11-22_r1_nocalc_v0_7309952", "docs/RESULTS_P3.md"),
    Published("2026-11-22_r1_v0_7309952", "docs/RESULTS_P3.md, docs/RESULTS_GRID.md", GRID),
    *(
        Published(f"2026-11-30_r1_v0_nocache_e2d6c18_rep{n}", "docs/RESULTS_VARIANCE.md", V0_V2)
        for n in (1, 2, 3)
    ),
    Published("2026-12-02_restatement_v0_ed6bae0", "docs/RESULTS_RQ2.md"),
    Published("2026-12-02_restatement_v2_ed6bae0", "docs/RESULTS_RQ2.md", V2),
    *(
        run
        for part, commit, date, report in (
            ("generated", "a90997c", "2026-12-01", "reports/rq2_perturbation.md"),
            ("generated_calc", "6ccae40", "2026-12-01", "reports/rq2_perturbation_calc.md"),
            ("financebench", "9d1ced8", "2026-12-04", "reports/rq2_perturbation_financebench.md"),
        )
        for run in (
            Published(f"{date}_r0_perturbed_{commit}_{part}", report, V2),
            Published(f"{date}_r0_original_{commit}_{part}", report, V2),
            Published(f"{date}_s0_{commit}_{part}", report),
        )
    ),
    Published("2026-11-07_s0_closed_book_876a8ae", "docs/RESULTS_midterm_subset.md", optional=True),
    Published("2026-11-07_r0_v0_876a8ae", "docs/RESULTS_midterm_subset.md", optional=True),
    Published("pilot/2026-10-30_pilot_6de325e", "docs/PILOT.md", ("results.jsonl",), True),
)

LABELS_PATH = "labels/ai_double/final_labels.jsonl"  # under runs/
LABELS_MD5 = "cf11e4beaa7e6fb69a379d95fdbfc085"  # the reported labels (DECISIONS 2026-12-02)

# Committed files that define the experiments, copied as they are at the release commit.
REPO_FILES = (
    "configs",
    "src/finqa/prompts",
    "src/finqa/schemas.py",
    "data/splits.json",
    "data/midterm_subset.json",
    "data/SCOPE.md",
    "data/financebench_audit.csv",
    "data/gold_errata.csv",
    "data/metric_map.yaml",
    "data/rq2_restatements.jsonl",
    "data/rq2_perturb_questions.jsonl",
    "data/company_tiers.csv",
    "docs/DECISIONS.md",
    "docs/LABELING_PROTOCOL.md",
)

# Groq keys, Langfuse secret keys and OpenAI-style keys; none should ever be in a run or cache.
SECRET = re.compile(rb"gsk_[A-Za-z0-9]{20,}|sk-lf-[A-Za-z0-9-]{8,}|sk-[A-Za-z0-9]{32,}")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _files(root: Path) -> Iterable[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


def check_runs(runs_dir: Path) -> tuple[list[str], list[str]]:
    """(problems, missing optional runs) for the published runs under runs_dir."""
    problems, missing_optional = [], []
    for run in PUBLISHED:
        folder = runs_dir / run.path
        if not folder.is_dir():
            if run.optional:
                missing_optional.append(run.path)
            else:
                problems.append(f"{run.path}: missing (behind {run.used_by})")
            continue
        for name in run.files:
            if not (folder / name).is_file():
                problems.append(f"{run.path}: no {name}")
        meta = folder / "run_meta.json"
        if meta.is_file():
            run_id = json.loads(meta.read_text(encoding="utf-8")).get("run_id")
            if run_id is not None and run_id != PurePosixPath(run.path).name:
                problems.append(f"{run.path}: run_meta.json names {run_id!r}")
    return problems, missing_optional


def merge_caches(cache_dirs: list[Path]) -> tuple[dict[str, bytes], list[str]]:
    """Every cache file by its path under .cache/llm, and the requests whose copies differ."""
    merged: dict[str, bytes] = {}
    conflicts = []
    for cache in cache_dirs:
        if not cache.is_dir():
            conflicts.append(f"{cache}: not a folder")
            continue
        for path in _files(cache):
            key = path.relative_to(cache).as_posix()
            data = path.read_bytes()
            if key in merged and merged[key] != data:
                conflicts.append(f"cache {key}: differs between copies")
            merged.setdefault(key, data)
    return merged, conflicts


def build(
    runs_dir: Path,
    cache_dirs: list[Path],
    labels: Path,
    out: Path,
    *,
    repo_root: Path = REPO_ROOT,
    git: Callable[[], GitState] = git_state,
    labels_md5: str = LABELS_MD5,
) -> dict[str, Any]:
    state = git()
    if state.dirty or state.branch != "main":
        raise RunRefused(
            f"build from a clean checkout of main (now: branch {state.branch!r}, "
            f"{'dirty' if state.dirty else 'clean'}), so the copied files match the release"
        )
    problems, missing_optional = check_runs(runs_dir)
    cache, conflicts = merge_caches(cache_dirs)
    problems += conflicts
    if not labels.is_file():
        problems.append(f"labels: no file at {labels}")
    elif hashlib.md5(labels.read_bytes()).hexdigest() != labels_md5:
        problems.append(f"labels: {labels} is not the reported file (md5 {labels_md5})")

    entries: dict[str, bytes] = {}
    for run in PUBLISHED:
        folder = runs_dir / run.path
        if folder.is_dir():
            for path in _files(folder):
                entries[f"runs/{run.path}/{path.relative_to(folder).as_posix()}"] = (
                    path.read_bytes()
                )
    if labels.is_file():
        entries[f"runs/{LABELS_PATH}"] = labels.read_bytes()
    for key, data in cache.items():
        entries[f".cache/llm/{key}"] = data
    for name in REPO_FILES:
        source = repo_root / name
        paths = _files(source) if source.is_dir() else [source]
        for path in paths:
            if not path.is_file():
                problems.append(f"repo file {name}: missing")
                continue
            entries[f"repo/{path.relative_to(repo_root).as_posix()}"] = path.read_bytes()

    problems += [
        f"{name}: looks like it holds an API key"
        for name, data in entries.items()
        if SECRET.search(data)
    ]
    if problems:
        raise RunRefused("package not built:\n  " + "\n  ".join(problems))

    manifest = {
        "commit": state.commit,
        "runs": [
            {"path": r.path, "used_by": r.used_by, "optional": r.optional}
            for r in PUBLISHED
            if r.path not in missing_optional
        ],
        "missing_optional": missing_optional,
        "labels_md5": labels_md5,
        "files": {name: sha256(entries[name]) for name in sorted(entries)},
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in [MANIFEST, *sorted(entries)]:
            data = (
                json.dumps(manifest, indent=1).encode() + b"\n"
                if name == MANIFEST
                else entries[name]
            )
            z.writestr(zipfile.ZipInfo(name, date_time=ZIP_TIME), data, zipfile.ZIP_DEFLATED)
    return manifest


def check(package: Path) -> dict[str, Any]:
    """The manifest, after checking every file's checksum and that no required run is missing."""
    with zipfile.ZipFile(package) as z:
        manifest = json.loads(z.read(MANIFEST))
        names = set(z.namelist()) - {MANIFEST}
        problems = [f"{n}: not in the package" for n in manifest["files"] if n not in names]
        problems += [f"{n}: not in the manifest" for n in sorted(names - set(manifest["files"]))]
        problems += [
            f"{n}: checksum differs"
            for n, digest in manifest["files"].items()
            if n in names and sha256(z.read(n)) != digest
        ]
    listed = {r["path"] for r in manifest["runs"]}
    problems += [
        f"run {r.path}: missing" for r in PUBLISHED if not r.optional and r.path not in listed
    ]
    if problems:
        raise RunRefused(f"{package} failed its check:\n  " + "\n  ".join(problems))
    return manifest


def unpack(package: Path, repo_root: Path = REPO_ROOT) -> tuple[int, int]:
    """Check, then copy runs/ and .cache/llm/ into repo_root: (written, already there)."""
    manifest = check(package)
    written = same = 0
    clashes = []
    with zipfile.ZipFile(package) as z:
        targets = [n for n in manifest["files"] if n.startswith(("runs/", ".cache/llm/"))]
        for name in targets:
            target = repo_root / name
            if target.exists():
                if target.read_bytes() == z.read(name):
                    same += 1
                else:
                    clashes.append(name)
        if clashes:
            raise RunRefused(
                "these files already exist with different content; move them aside first:\n  "
                + "\n  ".join(clashes)
            )
        for name in targets:
            target = repo_root / name
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(name))
                written += 1
    return written, same


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="collect the published runs, cache and labels into a zip")
    b.add_argument("--runs-dir", type=Path, default=RUNS_DIR)
    b.add_argument("--cache-dir", type=Path, action="append", help="repeat to merge caches")
    b.add_argument("--labels", type=Path, default=RUNS_DIR / LABELS_PATH)
    b.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("check", help="verify a package's checksums")
    c.add_argument("package", type=Path)
    u = sub.add_parser("unpack", help="check, then copy runs and cache into this clone")
    u.add_argument("package", type=Path)
    a = p.parse_args(argv)
    try:
        if a.command == "build":
            m = build(a.runs_dir, a.cache_dir or [CACHE_DIR], a.labels, a.out)
            print(
                f"wrote {a.out}: {len(m['runs'])} runs, {len(m['files'])} files, commit "
                f"{m['commit'][:7]}; optional runs missing: {m['missing_optional'] or 'none'}"
            )
        elif a.command == "check":
            m = check(a.package)
            print(f"{a.package}: {len(m['files'])} files OK, commit {m['commit'][:7]}")
        else:
            written, same = unpack(a.package)
            print(f"unpacked: {written} files written, {same} already there")
    except RunRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
