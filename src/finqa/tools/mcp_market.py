"""Market-data MCP server (ROADMAP P10.1, guide §3.1 item 5). DEMO ONLY.

    uv run python -m finqa.tools.mcp_market          # MCP server over stdio

Two tools, both backed by `yfinance` (unofficial Yahoo Finance data):

- `get_price(ticker, date=None)`: the closing price on the last trading day on or before
  `date` (default: the latest close).
- `get_financials(ticker, statement="income", frequency="annual")`: an income statement,
  balance sheet or cash-flow statement, as {period end: {line item: value}}.

Every call is logged with a UTC timestamp, to the Python log and as one JSON line in
`runs/mcp_market/calls.jsonl` (gitignored), and every result carries `retrieved_at`: live
market data changes, so a demo answer that used it must say when it was fetched.

This is NOT an experiment tool. Market data never goes into a config in `configs/`, never
reaches a generator or verifier in an experiment run, and never decides correctness
(CLAUDE.md, research integrity). Only the Streamlit demo (P10.2) uses it.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

SOURCE = "yfinance (unofficial Yahoo Finance data; demo only, not used in experiments)"
LOG_PATH = Path("runs/mcp_market/calls.jsonl")
STATEMENTS = {"income": "income_stmt", "balance": "balance_sheet", "cashflow": "cash_flow"}
FREQUENCIES = ("annual", "quarterly")
LOOKBACK_DAYS = 10  # a dated price falls back to the last trading day within this window

log = logging.getLogger(__name__)

TickerFactory = Callable[[str], Any]  # yfinance.Ticker, or a fake in tests
Clock = Callable[[], datetime]


class MarketDataError(ValueError):
    """Bad arguments, or yfinance returned no data for them."""


def _yf_ticker(symbol: str) -> Any:
    import yfinance  # imported lazily: unit tests and experiment code never load it

    return yfinance.Ticker(symbol)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _clean_symbol(ticker: str) -> str:
    symbol = ticker.strip().upper()
    if not symbol or len(symbol) > 12 or not all(c.isalnum() or c in ".-^=" for c in symbol):
        raise MarketDataError(f"not a ticker symbol: {ticker!r}")
    return symbol


def _log_call(
    path: Path | None, when: datetime, tool: str, args: dict[str, Any], error: str | None
) -> None:
    entry = {"timestamp": when.isoformat(), "tool": tool, "args": args, "ok": error is None}
    if error is not None:
        entry["error"] = error
    log.info("%s %s %s", tool, json.dumps(args), "ok" if error is None else f"error: {error}")
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")


def _logged(
    tool: str, args: dict[str, Any], body: Callable[[], dict], clock: Clock, log_path: Path | None
) -> dict:
    """Run `body`, log the call with its timestamp, stamp the result."""
    when = clock()
    try:
        result = body()
    except Exception as e:
        _log_call(log_path, when, tool, args, f"{type(e).__name__}: {e}")
        if isinstance(e, MarketDataError):
            raise
        raise MarketDataError(f"{tool} failed for {args}: {e}") from e
    _log_call(log_path, when, tool, args, None)
    return {**result, "retrieved_at": when.isoformat(), "source": SOURCE}


def get_price(
    ticker: str,
    on: str | None = None,
    *,
    ticker_factory: TickerFactory = _yf_ticker,
    clock: Clock = _utcnow,
    log_path: Path | None = LOG_PATH,
) -> dict:
    """Closing price of `ticker` on the last trading day on or before `on` (YYYY-MM-DD), or
    the latest close if `on` is None."""
    args = {"ticker": ticker, "date": on}

    def body() -> dict:
        symbol = _clean_symbol(ticker)
        t = ticker_factory(symbol)
        if on is None:
            frame = t.history(period="5d")
        else:
            try:
                day = date.fromisoformat(on)
            except ValueError as e:
                raise MarketDataError(f"date must be YYYY-MM-DD, got {on!r}") from e
            start = day - timedelta(days=LOOKBACK_DAYS)
            frame = t.history(start=start.isoformat(), end=(day + timedelta(days=1)).isoformat())
            if frame is not None and len(frame):
                frame = frame[[_day(i) <= day for i in frame.index]]
        if frame is None or not len(frame) or "Close" not in frame:
            raise MarketDataError(
                f"no price data for {symbol}" + (f" on or before {on}" if on else "")
            )
        last = frame.iloc[-1]
        return {
            "ticker": symbol,
            "date": _day(frame.index[-1]).isoformat(),
            "close": float(last["Close"]),
            "requested_date": on,
        }

    return _logged("get_price", args, body, clock, log_path)


def get_financials(
    ticker: str,
    statement: str = "income",
    frequency: str = "annual",
    *,
    ticker_factory: TickerFactory = _yf_ticker,
    clock: Clock = _utcnow,
    log_path: Path | None = LOG_PATH,
) -> dict:
    """One financial statement of `ticker`: statement is income, balance or cashflow;
    frequency is annual or quarterly. Returns {period end: {line item: value}}, newest first,
    with missing values left out."""
    args = {"ticker": ticker, "statement": statement, "frequency": frequency}

    def body() -> dict:
        symbol = _clean_symbol(ticker)
        if statement not in STATEMENTS:
            raise MarketDataError(
                f"statement must be one of {sorted(STATEMENTS)}, got {statement!r}"
            )
        if frequency not in FREQUENCIES:
            raise MarketDataError(
                f"frequency must be one of {list(FREQUENCIES)}, got {frequency!r}"
            )
        attr = STATEMENTS[statement]
        frame = getattr(
            ticker_factory(symbol), attr if frequency == "annual" else f"quarterly_{attr}"
        )
        if frame is None or frame.empty:
            raise MarketDataError(f"no {frequency} {statement} statement for {symbol}")
        periods: dict[str, dict[str, float]] = {}
        for column in sorted(frame.columns, key=_day, reverse=True):
            values = {
                str(item): float(v)
                for item, v in frame[column].items()
                if v is not None and not (isinstance(v, float) and math.isnan(v))
            }
            if values:
                periods[_day(column).isoformat()] = values
        return {
            "ticker": symbol,
            "statement": statement,
            "frequency": frequency,
            "periods": periods,
        }

    return _logged("get_financials", args, body, clock, log_path)


def _day(stamp: Any) -> date:
    """A pandas Timestamp, datetime or date as a calendar date."""
    if isinstance(stamp, datetime):
        return stamp.date()
    if isinstance(stamp, date):
        return stamp
    return stamp.date()  # pandas Timestamp


def build_server(
    ticker_factory: TickerFactory = _yf_ticker,
    clock: Clock = _utcnow,
    log_path: Path | None = LOG_PATH,
) -> Any:
    """The MCP server with both tools registered."""
    from mcp.server.mcpserver import MCPServer

    server = MCPServer(
        "finqa-market-data",
        instructions="Live market data from yfinance, for the demo only. Every result says "
        "when it was retrieved; it is not from SEC filings.",
    )

    @server.tool(name="get_price")
    def price_tool(ticker: str, date: str | None = None) -> dict:
        """Closing price of a ticker on the last trading day on or before `date`
        (YYYY-MM-DD), or the latest close. Live data from yfinance; demo only."""
        return get_price(
            ticker, date, ticker_factory=ticker_factory, clock=clock, log_path=log_path
        )

    @server.tool(name="get_financials")
    def financials_tool(ticker: str, statement: str = "income", frequency: str = "annual") -> dict:
        """A company's income, balance or cashflow statement (annual or quarterly) from
        yfinance, as {period end: {line item: value}}. Demo only; not SEC filings."""
        return get_financials(
            ticker,
            statement,
            frequency,
            ticker_factory=ticker_factory,
            clock=clock,
            log_path=log_path,
        )

    return server


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    build_server().run("stdio")


if __name__ == "__main__":
    main()
