from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd

from stock_analyzer.storage import LocalStore, MarketDataService


def test_price_cache_and_run_round_trip(tmp_path: Path) -> None:
    store = LocalStore(tmp_path / "stock.db")
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(["2007-01-02", "2007-01-03"]),
            "open": [10.0, 11.0],
            "high": [11.0, 12.0],
            "low": [9.0, 10.0],
            "close": [10.5, 11.5],
            "volume": [100.0, 200.0],
        }
    )

    store.upsert_prices("AAPL", prices)
    loaded = store.load_prices("AAPL", date(2007, 1, 2), date(2007, 1, 3))
    run_id = store.save_run("AAPL", {"seed": 42}, [{"trial": 0, "wealth": 100.0}])
    saved = store.load_run(run_id)

    assert loaded["close"].tolist() == [10.5, 11.5]
    assert saved["configuration"]["seed"] == 42
    assert saved["results"][0]["wealth"] == 100.0


def test_market_data_cache_is_namespaced_by_provider(tmp_path: Path) -> None:
    class StubProvider:
        def __init__(self, close: float) -> None:
            self.close = close
            self.calls = 0

        def fetch_daily(self, symbol: str, start: date, end: date) -> pd.DataFrame:
            self.calls += 1
            return pd.DataFrame(
                {
                    "date": pd.to_datetime(["2007-01-02", "2007-01-03"]),
                    "open": [self.close, self.close],
                    "close": [self.close, self.close],
                }
            )

    store = LocalStore(tmp_path / "stock.db")
    tiingo = StubProvider(10.0)
    twelve = StubProvider(20.0)

    tiingo_history = MarketDataService(tiingo, store, namespace="tiingo").history(
        "AAPL", date(2007, 1, 1), date(2007, 1, 5)
    )
    twelve_history = MarketDataService(twelve, store, namespace="twelve-data").history(
        "AAPL", date(2007, 1, 1), date(2007, 1, 5)
    )

    assert tiingo_history["close"].tolist() == [10.0, 10.0]
    assert twelve_history["close"].tolist() == [20.0, 20.0]
    assert tiingo.calls == twelve.calls == 1
