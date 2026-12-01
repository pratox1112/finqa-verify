"""Writing report outputs safely: archive before overwrite, and generated blocks in shared docs.

`write(path, text)` is how every report writes a file. If the file already exists with other
content, the old version is first copied to runs/_archive/<UTC time>/<path from the repo root>
(runs/ is gitignored, so the tree stays clean), then the new text is written. Nothing a report
replaces is lost, including untracked outputs such as runs/*/scores.jsonl.

docs/RESULTS.md is shared: the m1 report writes it whole, and other reports put their own
sections into it as named blocks

    <!-- finqa:NAME begin -->
    ...
    <!-- finqa:NAME end -->

`put_block` replaces one named block (or appends it); `extract_blocks` returns every block, so
the m1 report keeps them when it rewrites the file. Malformed markers are refused, never
silently dropped. Each block's first line names the command that generated it.
"""

from __future__ import annotations

import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

from finqa.eval.runner import RUNS_DIR, RunRefused

REPO_ROOT = RUNS_DIR.parent
ARCHIVE_ROOT = RUNS_DIR / "_archive"  # tests point this at a temporary folder
_STAMP: str | None = None  # one archive folder per process (one report run)

_MARKER = re.compile(r"^<!-- finqa:([a-z0-9-]+) (begin|end) -->$", re.M)


def _stamp() -> str:
    global _STAMP
    if _STAMP is None:
        _STAMP = datetime.now(UTC).strftime("%Y-%m-%dT%H-%M-%S-%fZ")
    return _STAMP


def _archive_path(path: Path) -> Path:
    """A free path under this run's archive folder: the file's path from the repo root (or,
    outside the repo, its full path with the drive or root as the first folder), with .1, .2, ...
    appended when one report run replaces the same file more than once."""
    path = path.absolute()  # not resolve(): a symlinked runs/ keeps repo-relative names
    try:
        rel = path.relative_to(REPO_ROOT.absolute())
    except ValueError:
        anchor = re.sub(r"[^A-Za-z0-9]", "", path.anchor) or "root"
        rel = Path(anchor, *path.parts[1:])
    base = ARCHIVE_ROOT / _stamp() / rel
    candidate, n = base, 0
    while candidate.exists():
        n += 1
        candidate = base.with_name(f"{base.name}.{n}")
    return candidate


def _read_exact(path: Path, encoding: str) -> str:
    with path.open(encoding=encoding, newline="") as f:
        return f.read()


def write(path: Path, text: str, encoding: str = "utf-8") -> Path | None:
    """Write `text` to `path` exactly as given (no newline translation), archiving an existing
    different version first (never replacing an earlier archive copy). Returns the archive
    copy's path, or None when nothing was replaced. Archives always go under the repo's
    runs/_archive, whatever runs_dir a report was given. `encoding="utf-8-sig"` for the
    Excel sheets."""
    archived = None
    if path.exists() and _read_exact(path, encoding) != text:
        archived = _archive_path(path)
        archived.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, archived)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding=encoding, newline="") as f:
        f.write(text)
    return archived


def _begin(name: str) -> str:
    return f"<!-- finqa:{name} begin -->"


def _end(name: str) -> str:
    return f"<!-- finqa:{name} end -->"


def extract_blocks(text: str) -> list[tuple[str, str]]:
    """Every named block, in order, as (name, the block's full text including its markers).
    Refuses an unmatched, nested or repeated marker, and any line mentioning `<!-- finqa:`
    that is not exactly a marker (e.g. trailing spaces), so a block is never silently lost.
    Markers inside code fences count as markers too."""
    for line in text.splitlines():
        if "<!-- finqa:" in line and not _MARKER.fullmatch(line):
            raise RunRefused(f"malformed block marker line: {line!r}")
    blocks: list[tuple[str, str]] = []
    open_name: str | None = None
    start = 0
    seen: set[str] = set()
    for m in _MARKER.finditer(text):
        name, kind = m.group(1), m.group(2)
        if kind == "begin":
            if open_name is not None:
                raise RunRefused(f"block {name!r} begins inside block {open_name!r}")
            if name in seen:
                raise RunRefused(f"block {name!r} appears twice")
            open_name, start = name, m.start()
        else:
            if open_name != name:
                raise RunRefused(f"block end {name!r} without its begin")
            blocks.append((name, text[start : m.end()]))
            seen.add(name)
            open_name = None
    if open_name is not None:
        raise RunRefused(f"block {open_name!r} has no end marker")
    return blocks


def make_block(name: str, body: str) -> str:
    if not re.fullmatch(r"[a-z0-9-]+", name):
        raise RunRefused(f"bad block name {name!r}")
    if "<!-- finqa:" in body:
        raise RunRefused(f"block {name!r} body contains a block marker")
    return f"{_begin(name)}\n{body.strip()}\n{_end(name)}"


def put_block(text: str, name: str, body: str) -> str:
    """`text` with block `name` replaced by `body` (appended at the end if absent); the rest of
    the text is unchanged. The result is checked to parse."""
    block = make_block(name, body)
    result = None
    for found, old in extract_blocks(text):
        if found == name:
            result = text.replace(old, block, 1)
    if result is None:
        result = (text.rstrip("\n") + "\n\n" if text.strip() else "") + block + "\n"
    extract_blocks(result)
    return result


def keep_blocks(new_text: str, old_text: str) -> str:
    """`new_text` (a whole regenerated file) followed by every block of `old_text`, in order."""
    blocks = extract_blocks(old_text)
    if extract_blocks(new_text):
        raise RunRefused("a regenerated file must not contain blocks of its own")
    if not blocks:
        return new_text
    return new_text.rstrip("\n") + "\n\n" + "\n\n".join(b for _, b in blocks) + "\n"
