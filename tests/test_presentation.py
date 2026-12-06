"""The presentation (presentation/index.html) quotes only committed results.

Every number on the slides comes from the deck's FACTS block, and each fact carries the line it
is quoted from and the file that line is in. These tests check that each quote is still in its
file and that the fact's value is the number the quote shows, so a regenerated results file that
changes a number fails here instead of leaving a stale slide. The worked example
(presentation/example.html) is checked against the saved demo answer it replays.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DECK = (ROOT / "presentation" / "index.html").read_text(encoding="utf-8")
EXAMPLE = (ROOT / "presentation" / "example.html").read_text(encoding="utf-8")
FACTS = json.loads(re.search(r'<script id="facts"[^>]*>(.*?)</script>', DECK, re.S).group(1))


@pytest.mark.parametrize("key", sorted(FACTS))
def test_fact_is_quoted_from_its_source(key: str) -> None:
    fact = FACTS[key]
    text = (ROOT / fact["source"]).read_text(encoding="utf-8")
    assert fact["quote"] in text, f"{key}: quote not found in {fact['source']}"


@pytest.mark.parametrize("key", sorted(FACTS))
def test_fact_value_is_the_quoted_number(key: str) -> None:
    fact, value = FACTS[key], FACTS[key]["value"]
    if "note" in fact:  # a value computed from the quote, e.g. "65/145 = 44.8%"
        k, n, pct = re.fullmatch(r"(\d+)/(\d+) = ([\d.]+)%", fact["note"]).groups()
        assert f"{k}/{n}" in fact["quote"]
        assert round(int(k) / int(n) * 100, 1) == float(pct) == value
        return
    forms = {str(value), f"{value:.1f}", f"{value:.2f}", f"{value:.5f}"}
    if float(value).is_integer():
        forms |= {str(int(value)), f"{int(value):,}"}
    assert any(f in fact["quote"] for f in forms), f"{key}: {value} not in {fact['quote']!r}"


def test_every_fact_used_on_a_slide_exists() -> None:
    used = set(re.findall(r'data-(?:fact|tofact|meter|w)="([\w-]+)"', DECK))
    used |= set(re.findall(r'\bv\("([\w-]+)"\)', DECK))
    assert used <= set(FACTS), used - set(FACTS)


def test_talk_is_ten_minutes() -> None:
    main = re.findall(
        r'<section class="slide" data-section="(?!Backup)[^"]*"[^>]*data-time="(\d+)"', DECK
    )
    assert len(main) == 15
    assert sum(map(int, main)) == 600


def test_worked_example_matches_the_saved_answer() -> None:
    bundle = json.loads((ROOT / "app" / "demo_bundle.json").read_text(encoding="utf-8"))
    entry = next(e for e in bundle["entries"] if e["id"] == "financebench_id_10285")
    excerpt = next(iter(entry["citations"].values()))["excerpt"]
    for number in ("31,213", "30,313", "18,568", "17,641", "12,645", "12,672"):
        assert number in excerpt and number in EXAMPLE
    shown = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", EXAMPLE)).replace("&amp;", "&")
    assert entry["answer_text"] in shown
    (claim,) = entry["claims"]
    assert claim["badge"] == "revised" and claim["display"] == "$12.64B"
    assert claim["display"] in EXAMPLE
    assert "revised by grounded verification (was $12.64K)" in EXAMPLE
