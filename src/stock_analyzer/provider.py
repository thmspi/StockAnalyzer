"""Market-data provider abstraction and Twelve Data integration."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date, timedelta
from io import BytesIO
from typing import Any, Protocol, cast

import httpx
import pandas as pd

from stock_analyzer.engine import normalize_prices


class DataProviderError(RuntimeError):
    """Raised when market data cannot be retrieved or normalized."""


@dataclass(frozen=True, slots=True)
class SymbolMatch:
    """A normalized stock-search result."""

    symbol: str
    name: str
    exchange: str

    @property
    def label(self) -> str:
        return f"{self.symbol} — {self.name} ({self.exchange})"


class MarketDataProvider(Protocol):
    """Interface implemented by external or local price providers."""

    def search(self, query: str) -> list[SymbolMatch]: ...

    def fetch_daily(self, symbol: str, start: date, end: date) -> pd.DataFrame: ...

    def close(self) -> None: ...


class TiingoProvider:
    """Tiingo end-of-day client using adjusted OHLCV and header authentication."""

    def __init__(
        self,
        token: str,
        *,
        client: httpx.Client | None = None,
        retry_attempts: int = 3,
    ) -> None:
        token = token.strip()
        if not token:
            raise ValueError("A Tiingo API token is required")
        if token.startswith("="):
            raise ValueError(
                "TIINGO_API_TOKEN is malformed; use a single '=' between the name and token"
            )
        self._client = client or httpx.Client(
            base_url="https://api.tiingo.com",
            timeout=30,
            headers={
                "Authorization": f"Token {token}",
                "Content-Type": "application/json",
            },
        )
        if client is not None:
            self._client.headers["Authorization"] = f"Token {token}"
        self._owns_client = client is None
        self._retry_attempts = retry_attempts

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> TiingoProvider:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get(self, endpoint: str, params: dict[str, Any]) -> Any:
        last_error: Exception | None = None
        for attempt in range(self._retry_attempts):
            try:
                response = self._client.get(endpoint, params=params)
                if response.status_code == 429 and attempt + 1 < self._retry_attempts:
                    time.sleep(min(2**attempt, 4))
                    continue
                if response.is_error:
                    try:
                        payload = response.json()
                    except ValueError:
                        payload = {}
                    detail = payload.get("detail") or payload.get("message") or response.text
                    raise DataProviderError(
                        str(detail or f"Tiingo returned HTTP {response.status_code}")
                    )
                return response.json()
            except (httpx.HTTPError, ValueError) as error:
                last_error = error
                if attempt + 1 < self._retry_attempts:
                    time.sleep(min(2**attempt, 4))
        raise DataProviderError(f"Tiingo request failed: {last_error}") from last_error

    def search(self, query: str) -> list[SymbolMatch]:
        if not query.strip():
            return []
        payload = self._get("/tiingo/utilities/search", {"query": query.strip()})
        if not isinstance(payload, list):
            raise DataProviderError("Tiingo returned an invalid search response")
        matches: list[SymbolMatch] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            asset_type = str(item.get("assetType", ""))
            if not bool(item.get("isActive")) or asset_type.lower() not in {"stock", "etf"}:
                continue
            ticker = str(item.get("ticker", "")).upper()
            if not ticker:
                continue
            matches.append(
                SymbolMatch(
                    symbol=ticker,
                    name=str(item.get("name") or ticker),
                    exchange=f"Tiingo {asset_type}",
                )
            )
        return matches

    def fetch_daily(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        if end < start:
            raise ValueError("history end date must not precede start date")
        normalized_symbol = symbol.upper().strip().replace(".", "-")
        payload = self._get(
            f"/tiingo/daily/{normalized_symbol}/prices",
            {
                "startDate": start.isoformat(),
                "endDate": end.isoformat(),
                "resampleFreq": "daily",
            },
        )
        if not isinstance(payload, list) or not payload:
            raise DataProviderError(f"No Tiingo daily history returned for {normalized_symbol}")
        source = pd.DataFrame(payload)
        required = {"date", "adjOpen", "adjHigh", "adjLow", "adjClose", "adjVolume"}
        if missing := required.difference(source.columns):
            raise DataProviderError(
                f"Tiingo history is missing adjusted fields: {', '.join(sorted(missing))}"
            )
        adjusted = pd.DataFrame(
            {
                "date": source["date"],
                "open": source["adjOpen"],
                "high": source["adjHigh"],
                "low": source["adjLow"],
                "close": source["adjClose"],
                "volume": source["adjVolume"],
                "dividend": source.get("divCash", 0.0),
                "split_factor": source.get("splitFactor", 1.0),
            }
        )
        for column in ("open", "high", "low", "close", "volume", "dividend", "split_factor"):
            adjusted[column] = pd.to_numeric(adjusted[column], errors="coerce")
        return normalize_prices(adjusted)


class TwelveDataProvider:
    """Free-key Twelve Data client with bounded retries and pagination."""

    def __init__(
        self,
        api_key: str,
        *,
        client: httpx.Client | None = None,
        retry_attempts: int = 3,
    ) -> None:
        if not api_key:
            raise ValueError("A Twelve Data API key is required")
        self._api_key = api_key
        self._client = client or httpx.Client(
            base_url="https://api.twelvedata.com",
            timeout=30,
            headers={"Authorization": f"apikey {api_key}"},
        )
        self._owns_client = client is None
        self._retry_attempts = retry_attempts

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> TwelveDataProvider:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        request_params = dict(params)
        if "Authorization" not in self._client.headers:
            request_params["apikey"] = self._api_key
        last_error: Exception | None = None
        for attempt in range(self._retry_attempts):
            try:
                response = self._client.get(endpoint, params=request_params)
                if response.status_code == 429 and attempt + 1 < self._retry_attempts:
                    time.sleep(min(2**attempt, 4))
                    continue
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise DataProviderError("Twelve Data returned a non-object response")
                if payload.get("status") == "error" or "code" in payload:
                    raise DataProviderError(str(payload.get("message", "Unknown provider error")))
                return cast(dict[str, Any], payload)
            except (httpx.HTTPError, ValueError) as error:
                last_error = error
                if attempt + 1 < self._retry_attempts:
                    time.sleep(min(2**attempt, 4))
        raise DataProviderError(f"Twelve Data request failed: {last_error}") from last_error

    def search(self, query: str) -> list[SymbolMatch]:
        if not query.strip():
            return []
        payload = self._get("/symbol_search", {"symbol": query.strip(), "outputsize": 20})
        matches: list[SymbolMatch] = []
        for item in payload.get("data", []):
            country = str(item.get("country", ""))
            instrument_type = str(item.get("instrument_type", ""))
            if country != "United States" or "stock" not in instrument_type.lower():
                continue
            matches.append(
                SymbolMatch(
                    symbol=str(item["symbol"]),
                    name=str(item.get("instrument_name", item["symbol"])),
                    exchange=str(item.get("exchange", "US")),
                )
            )
        return matches

    def fetch_daily(self, symbol: str, start: date, end: date) -> pd.DataFrame:
        if end < start:
            raise ValueError("history end date must not precede start date")
        frames: list[pd.DataFrame] = []
        cursor = start
        # Ten calendar years stays well below the documented 5,000 daily-row cap.
        while cursor <= end:
            chunk_end = min(end, cursor + timedelta(days=3650))
            try:
                payload = self._get(
                    "/time_series",
                    {
                        "symbol": symbol.upper().strip(),
                        "interval": "1day",
                        "start_date": cursor.isoformat(),
                        "end_date": chunk_end.isoformat(),
                        "adjust": "all",
                        "order": "ASC",
                        "timezone": "America/New_York",
                    },
                )
            except DataProviderError as error:
                message = str(error).lower()
                if "no data" in message or "not available" in message:
                    cursor = chunk_end + timedelta(days=1)
                    continue
                raise
            values = payload.get("values")
            if not values:
                message = payload.get("message", f"No daily history returned for {symbol}")
                raise DataProviderError(str(message))
            frame = pd.DataFrame(values).rename(columns={"datetime": "date"})
            frames.append(frame)
            cursor = chunk_end + timedelta(days=1)
        if not frames:
            raise DataProviderError(f"No data returned for {symbol}")
        combined = pd.concat(frames, ignore_index=True)
        for column in ("high", "low", "volume"):
            if column in combined:
                combined[column] = pd.to_numeric(combined[column], errors="coerce")
        return normalize_prices(combined)


def read_price_csv(contents: bytes) -> pd.DataFrame:
    """Normalize a user-supplied daily OHLC CSV file."""
    try:
        frame = pd.read_csv(BytesIO(contents))
    except (pd.errors.ParserError, UnicodeDecodeError) as error:
        raise DataProviderError("The uploaded file is not a readable CSV") from error
    frame.columns = [str(column).strip().lower() for column in frame.columns]
    if "datetime" in frame and "date" not in frame:
        frame = frame.rename(columns={"datetime": "date"})
    try:
        return normalize_prices(frame)
    except ValueError as error:
        raise DataProviderError(str(error)) from error
