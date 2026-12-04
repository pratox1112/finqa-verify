"""RQ2b perturbation (ROADMAP P7.2; DECISIONS 2026-11-30): every amount in an excerpt x factor.

One uniform factor for every amount keeps the excerpt self-consistent: a total still equals
the sum of its rows, and a difference or average of amounts scales by the same factor, so the
expected answer to a perturbed question is the original answer x factor. Ratios between
amounts do not change, so percentages, rates and margins are left as they are.

What is scaled:
  * table body cells that are a plain number ("32,765", "(547)", "8.89", "$ 1,426");
  * in any other text (prose, row labels, headings): an amount written with "$", or followed by
    "thousand", "million" or "billion" ("$15", "$1.6 billion", "2,400 million").
What is not:
  * table header rows (above the "| --- |" line) and four-digit years (1900-2099, no comma);
  * percentages ("12.5%", "12.5 percent") and every cell of a row about a percentage, ratio,
    rate ("Effective tax rate"; not "Effect of exchange rate changes") or headcount;
  * share counts: a row whose label starts with the shares (weighted-average, basic, diluted
    shares), and
    "1,538 million shares" in text. Per-share amounts *are* scaled, so EPS = net income /
    shares still holds (both sides x factor); an amount about shares ("Treasury stock, at cost
    (122 shares)") is scaled too.
A scaled number keeps its sign style (parentheses or minus), its thousands separators and its
decimals; a decimal is added when rounding moves it by more than 0.5%, so the perturbed
excerpt still answers within the 1% scoring tolerance.

A perturbed chunk gets a new ID, "<original id>#x<factor>", and keeps its header data (company,
form, period, section, table scale); factor 1 returns the chunk unchanged (the control run).
"""

from __future__ import annotations

import math
import re

from finqa.schemas import Chunk

YEAR = re.compile(r"(?:19|20)\d\d")
_CELL = re.compile(
    r"(?P<pre>\(?-?\$?\s*)(?P<num>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?P<post>\)?)"
)
_PROSE = re.compile(
    r"(?P<pre>\$\s?\(?-?)(?P<num>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"|(?<![\w.,])(?P<bare>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"(?=\s+(?:thousand|million|billion)s?\b(?!\s+(?:common\s+|preferred\s+)?shares))",
    re.IGNORECASE,
)
_SKIP_ROW = re.compile(
    r"%|percent|\bratios?\b|\b(?:tax|interest|growth|exchange|discount) rates?\b(?!\s+chang)"
    r"|\brates?\s*$|\bemployees\b|headcount|\bnumber of\b",
    re.IGNORECASE,
)
# A share count: a row whose label starts with the shares ("Weighted-average shares outstanding",
# "Average Shares Outstanding — Basic", "Diluted shares"), never a per-share row. A row that
# only mentions shares ("Class B — 1,227 shares outstanding", "Treasury stock, at cost (122
# shares)") is an amount in the balance sheet and is scaled.
_SHARE_COUNT = re.compile(
    r"^(?!.*\bper\b[\w\s]{0,20}\bshare\b)"
    r"(?:weighted[- ]average|average|basic|diluted|(?:common )?shares|number of)\b.*\bshares?\b",
    re.IGNORECASE,
)
_SEPARATOR = re.compile(r"[\s|:\-]+")
MAX_ROUNDING = 0.005  # relative change rounding may make before a decimal is added


def scale_number(text: str, factor: float) -> str:
    """`text` (digits with optional commas and decimals) x factor, in the same style."""
    value = float(text.replace(",", ""))
    decimals = len(text.partition(".")[2])
    new = value * factor
    while decimals < 3 and new and abs(round(new, decimals) - new) > MAX_ROUNDING * abs(new):
        decimals += 1
    commas = "," in text or (new >= 1000 and math.floor(value) < 1000)
    return f"{new:{',' if commas else ''}.{decimals}f}"


def is_year(text: str) -> bool:
    return YEAR.fullmatch(text) is not None


def _scale_prose(text: str, factor: float) -> str:
    def sub(m: re.Match[str]) -> str:
        num = m.group("num") or m.group("bare")
        if is_year(num) and m.group("bare"):
            return m.group(0)
        start = m.start("num") if m.group("num") else m.start("bare")
        return m.group(0)[: start - m.start()] + scale_number(num, factor)

    return _PROSE.sub(sub, text)


def scaled_row(label: str) -> bool:
    """Whether a table row's numbers are amounts (scaled) rather than rates, counts or shares."""
    return not _SKIP_ROW.search(label) and not _SHARE_COUNT.search(label)


def _scale_cell(cell: str, factor: float) -> str:
    stripped = cell.strip()
    m = _CELL.fullmatch(stripped)
    if m is None or is_year(m.group("num")):
        return _scale_prose(cell, factor)
    new = m.group("pre") + scale_number(m.group("num"), factor) + m.group("post")
    return cell.replace(stripped, new, 1)


def _scale_table_row(line: str, factor: float) -> str:
    inner = line.strip()
    lead, trail = inner.startswith("|"), inner.endswith("|")
    cells = inner.strip("|").split("|")
    label = next((c.strip() for c in cells if c.strip() and _CELL.fullmatch(c.strip()) is None), "")
    if not scaled_row(label):
        out = [_scale_prose(c, factor) if c.strip() == label else c for c in cells]
    else:
        out = [_scale_cell(c, factor) for c in cells]
    body = "|".join(out)
    indent = line[: len(line) - len(line.lstrip())]
    return f"{indent}{'|' if lead else ''}{body}{'|' if trail else ''}"


def perturb_text(text: str, factor: float) -> str:
    """Every amount in `text` (Markdown tables and prose) x factor; see the module docstring."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    for i, raw in enumerate(lines):
        line = raw.rstrip("\r\n")
        end = raw[len(line) :]
        is_row = line.lstrip().startswith("|")
        if not is_row:
            out.append(_scale_prose(line, factor) + end)
            continue
        nxt = lines[i + 1].rstrip("\r\n") if i + 1 < len(lines) else ""
        header = nxt.lstrip().startswith("|") and _SEPARATOR.fullmatch(nxt) is not None
        if header or _SEPARATOR.fullmatch(line):
            out.append(raw)
        else:
            out.append(_scale_table_row(line, factor) + end)
    return "".join(out)


def perturbed_id(chunk_id: str, factor: float) -> str:
    return f"{chunk_id}#x{factor:g}"


def perturb_chunk(chunk: Chunk, factor: float) -> Chunk:
    """The chunk with every amount x factor and a new ID; factor 1 returns it unchanged."""
    if factor == 1:
        return chunk
    return chunk.model_copy(
        update={
            "chunk_id": perturbed_id(chunk.chunk_id, factor),
            "text": perturb_text(chunk.text, factor),
        }
    )
