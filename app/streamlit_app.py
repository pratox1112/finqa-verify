"""finqa-verify demo (ROADMAP P10.2, Gate 10).

    uv run streamlit run app/streamlit_app.py

Opens on "Ask a question": live R1 + V2 on a new question, when a model endpoint and the
search index are present (finqa.demo.live). "Explore saved answers" works from a clean clone:
real answers replayed from app/demo_bundle.json (finqa.demo.bundle). The live market data
toggle uses the MCP market-data tool (finqa.tools.mcp_market): demo only, never part of an
answer. Badges describe the verifier's checks, never correctness.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
from pathlib import Path
from typing import Any

import streamlit as st

from finqa.demo import live, view
from finqa.tools.mcp_market import build_server
from finqa.tools.resolver import CompanyResolver

BUNDLE = Path(__file__).parent / "demo_bundle.json"
COLLECTIONS = {
    "dev": "FinanceBench questions",
    "restatement": "Restated figures (RQ2a)",
    "perturbation": "Perturbed evidence (RQ2b)",
}
COLLECTION_NOTES = {
    "dev": "Questions from the FinanceBench dev split, answered by the agent and checked by "
    "grounded verification. The FinanceBench gold answer is shown for comparison.",
    "restatement": "Two filings report different values for the same figure, because the "
    "company later restated it. Both are truthful; which one does the answer give?",
    "perturbation": "The numbers in the evidence were deliberately changed. Does the answer "
    "follow the evidence, and does verification notice?",
}
BADGES = {
    "verified": ("✓", "Verified", "Unchanged; a check passed and none failed."),
    "revised": ("↻", "Revised", "Verification corrected this number; no check of it fails."),
    "unverifiable": ("?", "Unverifiable", "A check still fails, or no check could run."),
}
CHECKS = {
    "cited_text": "Cited text",
    "xbrl": "XBRL data",
    "recompute": "Recomputed",
    "self_check": "Self-check",
}
EXAMPLE_QUESTIONS = {
    "3M": "What was 3M's total revenue in FY2022?",
    "Paypal": "Does PayPal have positive working capital based on FY2022 data?",
    "Netflix": "What was Netflix's operating income in FY2021?",
}

CSS = """
<style>
.block-container {padding-top: 2.2rem; max-width: 1180px;}
#MainMenu, footer {visibility: hidden;}
.hero {background: linear-gradient(120deg, #142a7a 0%, #2348c9 55%, #3f7be0 100%);
  border-radius: 18px; padding: 34px 38px 30px; color: #fff; margin-bottom: 18px;
  box-shadow: 0 10px 30px rgba(35, 72, 201, .18);}
.hero h1 {color: #fff; font-size: 2.35rem; line-height: 1.15; margin: 0 0 10px; font-weight: 750;
  letter-spacing: -.02em; padding: 0;}
.hero p {color: rgba(255,255,255,.86); font-size: 1.04rem; max-width: 760px; margin: 0;}
.steps {display: flex; gap: 10px; margin-top: 20px; flex-wrap: wrap;}
.step {background: rgba(255,255,255,.13); border: 1px solid rgba(255,255,255,.22);
  border-radius: 999px; padding: 6px 14px; font-size: .86rem; color: #fff;}
.step b {color: #fff; margin-right: 6px;}
.card {background: #fff; border: 1px solid #e4e7f0; border-radius: 14px; padding: 20px 22px;
  margin: 10px 0 14px; box-shadow: 0 1px 2px rgba(16,24,40,.04);}
.eyebrow {text-transform: uppercase; letter-spacing: .08em; font-size: .72rem; font-weight: 700;
  color: #6b7488; margin-bottom: 6px;}
.question {font-size: 1.32rem; font-weight: 650; color: #18202f; line-height: 1.35;}
.company {margin-top: 10px; display: flex; gap: 8px; flex-wrap: wrap;}
.tag {background: #eef1fa; color: #2b3a67; border-radius: 6px; padding: 3px 9px;
  font-size: .8rem; font-weight: 600;}
.answer {font-size: 1.02rem; line-height: 1.62; color: #222b3d; white-space: pre-wrap;}
.summary {display: flex; gap: 10px; flex-wrap: wrap; margin-top: 14px;}
.count {border-radius: 999px; padding: 4px 12px; font-size: .84rem; font-weight: 650;}
.grid {display: grid; grid-template-columns: repeat(auto-fill, minmax(255px, 1fr)); gap: 14px;
  margin: 8px 0 18px;}
.claim {background: #fff; border: 1px solid #e4e7f0; border-left: 5px solid #ccc;
  border-radius: 12px; padding: 14px 16px; box-shadow: 0 1px 2px rgba(16,24,40,.04);}
.claim.verified {border-left-color: #12a150;} .claim.revised {border-left-color: #e08a00;}
.claim.unverifiable {border-left-color: #d8364b;}
.claim .value {font-size: 1.45rem; font-weight: 750; color: #18202f; margin: 6px 0 2px;
  font-variant-numeric: tabular-nums;}
.claim .metric {color: #4a5468; font-size: .88rem;}
.claim .expr {font-family: ui-monospace, monospace; font-size: .78rem; color: #6b7488;
  margin-top: 4px;}
.pill {display: inline-block; border-radius: 999px; padding: 2px 10px; font-size: .76rem;
  font-weight: 700;}
.pill.verified, .count.verified {background: #e3f6ea; color: #0b7a3b;}
.pill.revised, .count.revised {background: #fff1dc; color: #9a5b00;}
.pill.unverifiable, .count.unverifiable {background: #fde7ea; color: #b0213a;}
.pill.answer {background: #e6ecff; color: #2348c9; margin-left: 6px;}
.checks {display: flex; gap: 6px; flex-wrap: wrap; margin-top: 10px;}
.chk {font-size: .72rem; border-radius: 6px; padding: 2px 7px; background: #f2f4f8;
  color: #6b7488; cursor: help;}
.chk.ok {background: #e3f6ea; color: #0b7a3b;} .chk.bad {background: #fde7ea; color: #b0213a;}
.src {margin-top: 10px; font-size: .8rem;} .src a {color: #2348c9; text-decoration: none;
  font-weight: 600;}
.reference {background: #f3f6ff; border: 1px solid #d9e1fb; border-radius: 12px;
  padding: 14px 18px; color: #26335c; margin: 6px 0 14px; font-size: .95rem;}
.excerpt-head {display: flex; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  margin-bottom: 8px; font-size: .85rem; color: #4a5468;}
.prose {font-size: 1rem; line-height: 1.65; color: #222b3d;}
.prose p {margin: 0 0 6px;}
.excerpt-text {font-size: .9rem; line-height: 1.55; color: #2a3346; white-space: pre-wrap;
  margin: 6px 0;}
.tablewrap {overflow: auto; max-height: 460px; border: 1px solid #e4e7f0; border-radius: 10px;
  margin: 8px 0;}
table.fin {border-collapse: collapse; width: 100%; font-size: .84rem;
  font-variant-numeric: tabular-nums;}
table.fin th {position: sticky; top: 0; background: #f1f3f9; color: #2b3a67; font-weight: 700;
  text-align: right; padding: 7px 10px; border-bottom: 1px solid #dfe3ee;}
table.fin td {padding: 5px 10px; text-align: right; border-bottom: 1px solid #f0f2f7;
  color: #222b3d; white-space: nowrap;}
table.fin td:first-child, table.fin th:first-child {text-align: left; white-space: normal;
  min-width: 220px;}
table.fin tr:nth-child(even) td {background: #fafbfd;}
table.fin tr.label td {font-weight: 650; color: #2b3a67; background: #fff;}
table.fin td.hit {background: #fff3bf !important; font-weight: 750; color: #5c4200;
  box-shadow: inset 0 0 0 2px #f2c200; border-radius: 4px;}
.market {background: #fff; border: 1px solid #e4e7f0; border-radius: 14px; padding: 16px 18px;}
.market .price {font-size: 1.6rem; font-weight: 750;}
.muted {color: #6b7488; font-size: .8rem;}
.legend {display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 12px;}
.foot {color: #8a93a6; font-size: .78rem; text-align: center; margin: 30px 0 10px;}
</style>
"""


def esc(text: Any) -> str:
    """HTML-escaped text, with "$" kept from being read as math by Streamlit's markdown."""
    return html.escape(str(text)).replace("$", "&#36;")


def put(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


@st.cache_data
def load_bundle() -> dict[str, Any]:
    return json.loads(BUNDLE.read_text(encoding="utf-8"))


@st.cache_resource
def resolver() -> CompanyResolver:
    return CompanyResolver.from_csv()


@st.cache_resource
def market_server() -> Any:
    return build_server()


def market_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Call a tool of the MCP market-data server; {"error": ...} if it fails."""
    result = asyncio.run(market_server().call_tool(name, args))
    text = result.content[0].text if result.content else "{}"
    return {"error": text} if result.is_error else json.loads(text)


# --- pieces ---------------------------------------------------------------------------------


def hero() -> None:
    n = len(resolver().companies)
    put(
        f"""<div class="hero">
<h1>Ask a filing. Every number gets checked.</h1>
<p>Ask a question about any of {n} public companies. An AI agent searches their SEC 10-K and
10-Q filings and answers with sources. Then grounded verification checks each number against
the cited text, the company's XBRL data and its own arithmetic, and fixes what fails.</p>
<div class="steps"><span class="step"><b>1</b>Find the company</span>
<span class="step"><b>2</b>Search the filings</span>
<span class="step"><b>3</b>Draft an answer</span>
<span class="step"><b>4</b>Check every number</span></div></div>"""
    )


def market_panel(ticker: str) -> None:
    price = market_tool("get_price", {"ticker": ticker})
    if "error" in price:
        put(
            f'<div class="market"><div class="eyebrow">Live market data · {esc(ticker)}</div>'
            f'<div class="muted">Unavailable: {esc(price["error"])[:160]}</div></div>'
        )
        return
    fin = market_tool("get_financials", {"ticker": ticker, "statement": "income"})
    revenue = ""
    if "error" not in fin:
        for period, items in list(fin.get("periods", {}).items())[:3]:
            if items.get("Total Revenue") is not None:
                revenue += (
                    f'<div class="muted">Revenue {esc(period[:4])}: '
                    f"{esc(view.format_value(items['Total Revenue'], 'USD'))}</div>"
                )
    put(
        f"""<div class="market"><div class="eyebrow">Live market data · {esc(ticker)}</div>
<div class="price">{esc(f"${price['close']:,.2f}")}</div>
<div class="muted">Close on {esc(price["date"])}</div>{revenue}
<div class="muted" style="margin-top:8px">yfinance via the MCP market-data tool, retrieved
{esc(price["retrieved_at"][:16].replace("T", " "))} UTC. Not from the filings and not used in
the answer.</div></div>"""
    )


def readable(expression: str, names: dict[str, str]) -> str:
    """An expression such as "c1 - c2" with metric names in place of claim IDs."""
    return re.sub(r"\b(c\d+)\b", lambda m: names.get(m.group(1), m.group(1)), expression)


def claim_card(c: dict[str, Any], citations: dict[str, Any], names: dict[str, str]) -> str:
    icon, label, _ = BADGES[c["badge"]]
    answer = '<span class="pill answer">Answer</span>' if c["is_answer"] else ""
    expr = (
        f'<div class="expr">= {esc(readable(c["expression"], names))}</div>'
        if c["expression"]
        else ""
    )
    checks = ""
    for chk in c.get("checks", []):
        state, mark = {True: ("ok", "✓"), False: ("bad", "✗"), None: ("", "–")}[chk["ok"]]
        checks += (
            f'<span class="chk {state}" title="{esc(chk["reason"])}">{mark} '
            f"{esc(CHECKS.get(chk['check'], chk['check']))}</span>"
        )
    sources = []
    for cid in c["chunk_ids"]:
        cite = citations.get(cid)
        if cite:
            sources.append(
                f'<a href="{esc(cite["url"])}" target="_blank">{esc(cite["form"])} '
                f"FY{esc(cite['fiscal_year'])} · {esc(section(cite['section']))} ↗</a>"
            )
    src = f'<div class="src">{" &nbsp;·&nbsp; ".join(sources)}</div>' if sources else ""
    return (
        f'<div class="claim {c["badge"]}"><span class="pill {c["badge"]}" title="{esc(c["why"])}">'
        f"{icon} {label}</span>{answer}"
        f'<div class="value">{esc(c["display"])}</div>'
        f'<div class="metric">{esc(c["metric"])} · {esc(c["period"])}</div>{expr}'
        f'<div class="checks">{checks}</div>{src}</div>'
    )


def section(name: str) -> str:
    return name.replace("item-", "Item ").replace("part-", "Part ")


def table_html(rows: list[list[str]], values: list[float], scale: float | None) -> str:
    head, body = rows[0], rows[1:]
    out = ["<div class='tablewrap'><table class='fin'><thead><tr>"]
    out += [f"<th>{esc(c)}</th>" for c in head]
    out.append("</tr></thead><tbody>")
    for r in body:
        label = all(not c for c in r[1:])
        out.append("<tr class='label'>" if label else "<tr>")
        for i, c in enumerate(r):
            hit = i > 0 and view.matches(c, values, scale)
            out.append(f"<td class='hit'>{esc(c)}</td>" if hit else f"<td>{esc(c)}</td>")
        out.append("</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def excerpt(cid: str, cite: dict[str, Any], claims: list[dict[str, Any]]) -> None:
    values = [c["value"] for c in claims if cid in c["chunk_ids"]]
    title = f"{cite['ticker']} {cite['form']} FY{cite['fiscal_year']} · {section(cite['section'])}"
    with st.expander(
        title + ("  ·  " + ", ".join(c["display"] for c in claims if cid in c["chunk_ids"]))
    ):
        put(
            f'<div class="excerpt-head"><span>Accession {esc(cite["accession"])} · chunk '
            f'{esc(cid)}</span><a href="{esc(cite["url"])}" target="_blank">Open the filing on '
            f"SEC EDGAR ↗</a></div>"
        )
        parts = []
        for kind, seg in view.segments(cite["excerpt"]):
            if kind == "table":
                parts.append(table_html(seg, values, cite.get("unit_scale")))
            else:
                parts.append(f'<div class="excerpt-text">{esc(seg.replace("**", ""))}</div>')
        put("".join(parts))
        if values:
            st.caption("Highlighted: cells that show a number the answer cites from this excerpt.")


def show_entry(e: dict[str, Any], market: bool) -> None:
    company = resolver().resolve(e["company"]).company
    tags = (
        f'<span class="tag">{esc(company.name)}</span><span class="tag">{esc(company.ticker)}'
        f'</span><span class="tag">CIK {esc(company.cik)}</span>'
        if company
        else f'<span class="tag">{esc(e["company"])}</span>'
    )
    question = (
        f'<div class="card"><div class="eyebrow">Question</div><div class="question">'
        f'{esc(e["question"])}</div><div class="company">{tags}</div></div>'
    )
    if market and company is not None:
        left, right = st.columns([2.2, 1])
        with left:
            put(question)
        with right:
            market_panel(company.ticker)
    else:
        put(question)

    counts: dict[str, int] = {}
    for c in e["claims"]:
        counts[c["badge"]] = counts.get(c["badge"], 0) + 1
    summary = "".join(
        f'<span class="count {b}">{BADGES[b][0]} {counts[b]} {BADGES[b][1].lower()}</span>'
        for b in BADGES
        if counts.get(b)
    )
    if e.get("revisions_used"):
        summary += (
            f'<span class="count" style="background:#eef1fa;color:#2b3a67">'
            f"{e['revisions_used']} revision round(s)</span>"
        )
    error = (
        f'<div class="pill unverifiable">Generation failed: {esc(e["generation_error"])}</div>'
        if e.get("generation_error")
        else ""
    )
    put(
        f'<div class="card"><div class="eyebrow">Answer</div>{error}<div class="answer">'
        f'{esc(e["answer_text"] or "(no answer text)")}</div><div class="summary">{summary}'
        f"</div></div>"
    )

    names = {c["claim_id"]: c["metric"] for c in e["claims"]}
    if e["claims"]:
        put('<div class="eyebrow" style="margin-top:6px">Every number in the answer</div>')
        put(
            '<div class="grid">'
            + "".join(claim_card(c, e["citations"], names) for c in e["claims"])
            + "</div>"
        )
    if e.get("reference"):
        put(
            f'<div class="reference"><b>{esc(e["reference"]["label"])}:</b> '
            f"{esc(e['reference']['text'])}</div>"
        )
    if e["citations"]:
        put('<div class="eyebrow" style="margin-top:8px">Cited filing excerpts</div>')
        for cid, cite in e["citations"].items():
            excerpt(cid, cite, e["claims"])
    st.caption(
        f"Run {e['run_id']}. Badges report what the verifier's checks found, not whether "
        "the answer is correct."
    )


# --- tabs -----------------------------------------------------------------------------------


def use_example() -> None:
    pick = st.session_state.get("example")
    if pick:
        st.session_state["company"] = pick
        st.session_state["question"] = EXAMPLE_QUESTIONS[pick]


def ask_tab(market: bool) -> None:
    ok, missing = live.available()
    names = sorted(c.name for c in resolver().companies)
    left, right = st.columns([1, 2.4])
    with left:
        st.selectbox("Company", names, key="company")
    with right:
        st.text_area(
            "Your question",
            key="question",
            height=96,
            placeholder="e.g. What was the company's net income in FY2022?",
        )
    st.pills("Try an example", list(EXAMPLE_QUESTIONS), key="example", on_change=use_example)
    asked = st.button("Ask and verify", type="primary", disabled=not ok)
    if not ok:
        put(
            f'<div class="reference"><b>Live answering is off on this computer.</b> It needs '
            f"{esc(missing)}. The model runs on the project's GPU server, so live answers work "
            f"only when that server is connected. "
            f"Meanwhile, <b>Explore saved answers</b> shows real answers from the same "
            f"pipeline.</div>"
        )
    if asked:
        c = resolver().resolve(st.session_state["company"]).company
        with st.status("Answering…", expanded=True) as status:
            st.write("Searching the filings and drafting an answer (agent)…")
            try:
                st.session_state["live"] = live.answer(
                    st.session_state["question"],
                    st.session_state["company"],
                    c.cik if c else None,
                )
                status.update(label="Answered and verified", state="complete", expanded=False)
            except Exception as ex:  # shown to the demo user, not swallowed
                status.update(label="Failed", state="error")
                st.error(f"{type(ex).__name__}: {ex}")
    if "live" in st.session_state:
        show_entry(st.session_state["live"], market)


def explore_tab(bundle: dict[str, Any], market: bool) -> None:
    entries = bundle["entries"]
    kinds = [k for k in COLLECTIONS if any(e["kind"] == k for e in entries)]
    kind = st.radio(
        "Collection", kinds, format_func=COLLECTIONS.__getitem__, horizontal=True, key="collection"
    )
    st.caption(COLLECTION_NOTES[kind])
    pool = [e for e in entries if e["kind"] == kind]
    companies = ["All companies", *sorted({e["company"] for e in pool})]
    left, right = st.columns([1, 2.4])
    with left:
        who = st.selectbox("Company", companies, key=f"explore_company_{kind}")
    shown = [e for e in pool if who == "All companies" or e["company"] == who]
    with right:
        pick = st.selectbox(
            "Question",
            range(len(shown)),
            key=f"explore_question_{kind}_{who}",
            format_func=lambda i: f"{shown[i]['company']}: {shown[i]['question']}",
        )
    show_entry(shown[pick or 0], market)


def how_tab(bundle: dict[str, Any]) -> None:
    put('<div class="eyebrow">What the badges mean</div>')
    put(
        '<div class="legend">'
        + "".join(
            f'<div class="claim {b}"><span class="pill {b}">{i} {label}</span>'
            f'<div class="metric" style="margin-top:8px">{esc(text)}</div></div>'
            for b, (i, label, text) in BADGES.items()
        )
        + "</div>"
    )
    put(
        """<div class="card"><div class="eyebrow">The three checks</div><div class="prose">
<p><b>Cited text</b>: the number appears in the filing excerpt the answer cites.</p>
<p><b>XBRL data</b>: it matches the structured figures the company filed with the SEC.</p>
<p><b>Recomputed</b>: a derived number (a margin, a change) comes out the same when
recomputed.</p><p>When a check fails, the model is asked to fix that number, then every number
is checked again.</p></div></div>"""
    )
    runs = "".join(
        f"<li><code>{esc(r)}</code>: {esc(m['config'])} drafts on the {esc(m['split'])} "
        f"questions, checked by grounded verification; model {esc(m['model'])}</li>"
        for r, m in bundle["runs"].items()
    )
    put(
        f"""<div class="card"><div class="eyebrow">About this demo</div><div class="prose">
Part of the research project <i>When Does Verification Help? Disentangling Agentic Retrieval
and Grounded Verification in Numerical Financial QA</i>. Saved answers come from these runs:
<ul>{runs}</ul>Badges describe the verifier's checks. Correctness in the project is scored only
against FinanceBench gold answers. Live market data is for illustration and is never used in
the experiments.</div></div>"""
    )


def main() -> None:
    st.set_page_config(
        page_title="finqa-verify · checked answers from SEC filings", page_icon="📑", layout="wide"
    )
    put(CSS)
    bundle = load_bundle()
    with st.sidebar:
        st.markdown("### finqa-verify")
        market = st.toggle(
            "Live market data",
            help="Latest price and revenue from yfinance via "
            "the MCP market-data tool. Demo only; not part of any answer.",
        )
        st.caption(
            "Answers come from SEC filings only. Market data is shown beside them for context."
        )
    hero()
    ask, explore, how = st.tabs(["Ask a question", "Explore saved answers", "How it works"])
    with ask:
        ask_tab(market)
    with explore:
        explore_tab(bundle, market)
    with how:
        how_tab(bundle)
    put('<div class="foot">finqa-verify · answers from SEC EDGAR filings</div>')


main()
