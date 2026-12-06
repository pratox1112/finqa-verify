"""Market-data MCP server (P10.1). Fake tickers only; the live check is an integration test."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest

from finqa.tools import mcp_market as mm

NOW = datetime(2026, 12, 5, 14, 30, tzinfo=UTC)

# Made-up numbers: the tests check the plumbing, not real market data.
PRICES = pd.DataFrame(
    {"Close": [10.0, 11.0, 12.0], "Volume": [1, 2, 3]},
    index=pd.to_datetime(["2024-03-06", "2024-03-07", "2024-03-08"]),  # Wed, Thu, Fri
)
INCOME = pd.DataFrame(
    {
        pd.Timestamp("2022-12-31"): {"Total Revenue": 100.0, "Net Income": float("nan")},
        pd.Timestamp("2023-12-31"): {"Total Revenue": 120.0, "Net Income": 15.0},
    }
)


class FakeTicker:
    def __init__(self, symbol: str, prices: pd.DataFrame = PRICES, income: pd.DataFrame = INCOME):
        self.symbol = symbol
        self.prices = prices
        self.income_stmt = income
        self.quarterly_income_stmt = income.iloc[:, :1]
        self.balance_sheet = pd.DataFrame()
        self.calls: list[dict] = []

    def history(self, **kwargs):
        self.calls.append(kwargs)
        if "start" in kwargs:
            lo, hi = pd.Timestamp(kwargs["start"]), pd.Timestamp(kwargs["end"])
            return self.prices[(self.prices.index >= lo) & (self.prices.index < hi)]
        return self.prices


@pytest.fixture
def deps(tmp_path: Path) -> dict:
    return {
        "ticker_factory": FakeTicker,
        "clock": lambda: NOW,
        "log_path": tmp_path / "calls.jsonl",
    }


def log_lines(deps: dict) -> list[dict]:
    return [json.loads(s) for s in deps["log_path"].read_text(encoding="utf-8").splitlines()]


def test_latest_price_is_the_last_close(deps):
    out = mm.get_price("aapl", **deps)
    assert (out["ticker"], out["date"], out["close"]) == ("AAPL", "2024-03-08", 12.0)
    assert out["retrieved_at"] == NOW.isoformat()
    assert "demo only" in out["source"]


def test_dated_price_falls_back_to_the_last_trading_day(deps):
    out = mm.get_price("AAPL", "2024-03-10", **deps)  # a Sunday
    assert (out["date"], out["close"], out["requested_date"]) == ("2024-03-08", 12.0, "2024-03-10")
    assert mm.get_price("AAPL", "2024-03-07", **deps)["close"] == 11.0


@pytest.mark.parametrize("bad", [{"on": "2020-01-01"}, {"on": "March 8"}, {"ticker": "A A; rm"}])
def test_price_errors_are_raised_and_logged(deps, bad):
    with pytest.raises(mm.MarketDataError):
        mm.get_price(bad.get("ticker", "AAPL"), bad.get("on"), **deps)
    (entry,) = log_lines(deps)
    assert entry["ok"] is False and entry["error"] and entry["timestamp"] == NOW.isoformat()


def test_financials_newest_first_without_missing_values(deps):
    out = mm.get_financials("aapl", **deps)
    assert list(out["periods"]) == ["2023-12-31", "2022-12-31"]
    assert out["periods"]["2023-12-31"] == {"Total Revenue": 120.0, "Net Income": 15.0}
    assert out["periods"]["2022-12-31"] == {"Total Revenue": 100.0}
    assert out["retrieved_at"] == NOW.isoformat()


def test_quarterly_financials(deps):
    out = mm.get_financials("AAPL", "income", "quarterly", **deps)
    assert list(out["periods"]) == ["2022-12-31"]


@pytest.mark.parametrize(
    "args",
    [("AAPL", "equity", "annual"), ("AAPL", "income", "monthly"), ("AAPL", "balance", "annual")],
)
def test_financials_errors(deps, args):
    with pytest.raises(mm.MarketDataError):
        mm.get_financials(*args, **deps)


def test_unexpected_failures_become_market_data_errors(deps):
    def broken(symbol):
        raise ConnectionError("offline")

    with pytest.raises(mm.MarketDataError, match="offline"):
        mm.get_price("AAPL", ticker_factory=broken, clock=deps["clock"], log_path=deps["log_path"])
    assert "ConnectionError" in log_lines(deps)[0]["error"]


def test_every_call_is_logged_with_a_timestamp(deps):
    mm.get_price("AAPL", **deps)
    mm.get_financials("MSFT", "income", **deps)
    first, second = log_lines(deps)
    assert first == {
        "timestamp": NOW.isoformat(),
        "tool": "get_price",
        "args": {"ticker": "AAPL", "date": None},
        "ok": True,
    }
    assert second["tool"] == "get_financials" and second["args"]["ticker"] == "MSFT"


def test_server_exposes_both_tools(deps):
    server = mm.build_server(**deps)

    async def run():
        names = sorted(t.name for t in await server.list_tools())
        result = await server.call_tool("get_price", {"ticker": "AAPL", "date": "2024-03-07"})
        return names, result

    names, result = asyncio.run(run())
    assert names == ["get_financials", "get_price"]
    assert not result.is_error
    assert json.loads(result.content[0].text)["close"] == 11.0


def test_market_data_is_not_in_any_experiment_config():
    """Demo only (CLAUDE.md): no config in configs/ may name the market-data tool."""
    configs = Path(__file__).resolve().parents[1] / "configs"
    for path in configs.rglob("*.yaml"):
        text = path.read_text(encoding="utf-8").lower()
        for word in ("mcp_market", "market_data", "yfinance", "get_price", "get_financials"):
            assert word not in text, f"{path.name} mentions {word}"


def test_experiment_code_never_imports_the_server():
    src = Path(mm.__file__).resolve().parents[1]
    for path in src.rglob("*.py"):
        if path.name != "mcp_market.py":
            assert "mcp_market" not in path.read_text(encoding="utf-8"), path


@pytest.mark.integration
def test_live_price_and_financials(tmp_path):
    out = mm.get_price("AAPL", log_path=tmp_path / "calls.jsonl")
    assert out["close"] > 0
    fin = mm.get_financials("AAPL", log_path=tmp_path / "calls.jsonl")
    assert fin["periods"]
