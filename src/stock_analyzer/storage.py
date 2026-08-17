"""Local SQLite persistence for price history and reproducible runs."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from stock_analyzer.provider import MarketDataProvider


def _json_default(value: object) -> str | float | int:
    if isinstance(value, (datetime, date, pd.Timestamp)):
        return value.isoformat()
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.bool_):
        return bool(value)
    raise TypeError(f"Cannot serialize {type(value).__name__}")


class LocalStore:
    """Small, process-safe SQLite store created beneath the workspace."""

    def __init__(self, path: Path | str = Path(".data/stock_analyzer.db")) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS prices (
                    symbol TEXT NOT NULL,
                    date TEXT NOT NULL,
                    open REAL NOT NULL,
                    high REAL,
                    low REAL,
                    close REAL NOT NULL,
                    volume REAL,
                    PRIMARY KEY (symbol, date)
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    configuration TEXT NOT NULL,
                    results TEXT NOT NULL
                );
                """
            )

    def upsert_prices(self, symbol: str, prices: pd.DataFrame) -> None:
        rows: list[tuple[str, str, float, float, float, float, float]] = []
        for record in prices.to_dict(orient="records"):
            rows.append(
                (
                    symbol.upper(),
                    pd.Timestamp(str(record["date"])).date().isoformat(),
                    float(str(record["open"])),
                    float(str(record.get("high", np.nan))),
                    float(str(record.get("low", np.nan))),
                    float(str(record["close"])),
                    float(str(record.get("volume", np.nan))),
                )
            )
        with self._connect() as connection:
            connection.executemany(
                """
                INSERT INTO prices(symbol, date, open, high, low, close, volume)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, date) DO UPDATE SET
                    open=excluded.open,
                    high=excluded.high,
                    low=excluded.low,
                    close=excluded.close,
                    volume=excluded.volume
                """,
                rows,
            )

    def load_prices(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT date, open, high, low, close, volume
                FROM prices
                WHERE symbol = ? AND date BETWEEN ? AND ?
                ORDER BY date
                """,
                (symbol.upper(), start.isoformat(), end.isoformat()),
            ).fetchall()
        columns = ["date", "open", "high", "low", "close", "volume"]
        frame = pd.DataFrame([tuple(row) for row in rows], columns=columns)
        if not frame.empty:
            frame["date"] = pd.to_datetime(frame["date"])
        return frame

    def save_run(
        self,
        symbol: str,
        configuration: dict[str, Any],
        results: list[dict[str, Any]],
    ) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO runs(created_at, symbol, configuration, results)
                VALUES (?, ?, ?, ?)
                """,
                (
                    datetime.now().astimezone().isoformat(),
                    symbol.upper(),
                    json.dumps(configuration, default=_json_default),
                    json.dumps(results, default=_json_default),
                ),
            )
            if cursor.lastrowid is None:
                raise RuntimeError("SQLite did not return a run identifier")
            return int(cursor.lastrowid)

    def load_run(self, run_id: int) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, created_at, symbol, configuration, results FROM runs WHERE id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Run {run_id} does not exist")
        return {
            "id": int(row["id"]),
            "created_at": str(row["created_at"]),
            "symbol": str(row["symbol"]),
            "configuration": json.loads(row["configuration"]),
            "results": json.loads(row["results"]),
        }


class MarketDataService:
    """Cache-first orchestration around a market-data provider."""

    def __init__(
        self,
        provider: MarketDataProvider,
        store: LocalStore,
        *,
        namespace: str = "",
    ) -> None:
        self.provider = provider
        self.store = store
        self.namespace = namespace.strip().lower()

    def _cache_symbol(self, symbol: str) -> str:
        return f"{self.namespace}:{symbol}" if self.namespace else symbol

    def history(
        self, symbol: str, start: date, end: date, *, refresh: bool = False
    ) -> pd.DataFrame:
        cache_symbol = self._cache_symbol(symbol)
        cached = self.store.load_prices(cache_symbol, start, end)
        start_tolerance = pd.Timestamp(start) + pd.Timedelta(days=7)
        end_tolerance = pd.Timestamp(end) - pd.Timedelta(days=7)
        cache_covers_range = (
            not cached.empty
            and cached["date"].min() <= start_tolerance
            and cached["date"].max() >= end_tolerance
        )
        if cache_covers_range and not refresh:
            return cached
        fetched = self.provider.fetch_daily(symbol, start, end)
        self.store.upsert_prices(cache_symbol, fetched)
        return self.store.load_prices(cache_symbol, start, end)
