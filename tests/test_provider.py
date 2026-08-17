from __future__ import annotations

from datetime import date
from io import StringIO

import httpx
import pandas as pd
import pytest
from dotenv import dotenv_values

from stock_analyzer.provider import DataProviderError, TiingoProvider, TwelveDataProvider


def test_symbol_search_filters_us_stocks() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/symbol_search"
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "symbol": "AAPL",
                        "instrument_name": "Apple",
                        "exchange": "NASDAQ",
                        "country": "United States",
                        "instrument_type": "Common Stock",
                    },
                    {
                        "symbol": "APC.F",
                        "instrument_name": "Apple",
                        "exchange": "Frankfurt",
                        "country": "Germany",
                        "instrument_type": "Common Stock",
                    },
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.test")
    provider = TwelveDataProvider("secret", client=client)

    results = provider.search("Apple")

    assert [item.symbol for item in results] == ["AAPL"]


def test_history_is_normalized_and_sorted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["adjust"] == "all"
        return httpx.Response(
            200,
            json={
                "values": [
                    {
                        "datetime": "2007-01-03",
                        "open": "11",
                        "high": "12",
                        "low": "10",
                        "close": "11.5",
                        "volume": "200",
                    },
                    {
                        "datetime": "2007-01-02",
                        "open": "10",
                        "high": "11",
                        "low": "9",
                        "close": "10.5",
                        "volume": "100",
                    },
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.test")
    provider = TwelveDataProvider("secret", client=client)

    history = provider.fetch_daily("AAPL", date(2007, 1, 1), date(2007, 1, 5))

    assert history["date"].is_monotonic_increasing
    assert history.iloc[0]["close"] == 10.5


def test_provider_surfaces_api_errors() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"status": "error", "message": "No data"})
        ),
        base_url="https://api.test",
    )
    provider = TwelveDataProvider("secret", client=client)

    with pytest.raises(DataProviderError, match="No data"):
        provider.fetch_daily("BAD", date(2007, 1, 1), date(2007, 1, 5))


def test_history_skips_empty_pre_ipo_chunks() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["start_date"] == "2007-01-01":
            return httpx.Response(
                200,
                json={"status": "error", "message": "No data is available on specified dates"},
            )
        return httpx.Response(
            200,
            json={
                "values": [
                    {
                        "datetime": "2020-01-02",
                        "open": "10",
                        "high": "11",
                        "low": "9",
                        "close": "10.5",
                        "volume": "100",
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.test")
    provider = TwelveDataProvider("secret", client=client)

    history = provider.fetch_daily("NEW", date(2007, 1, 1), date(2020, 1, 5))

    assert history["date"].tolist() == [pd.Timestamp("2020-01-02")]


def test_tiingo_search_uses_header_auth_and_filters_results() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Token secret"
        assert request.url.path == "/tiingo/utilities/search"
        assert request.url.params["query"] == "Apple"
        return httpx.Response(
            200,
            json=[
                {"ticker": "AAPL", "name": "Apple Inc", "assetType": "Stock", "isActive": True},
                {"ticker": "OLD", "name": "Old Corp", "assetType": "Stock", "isActive": False},
                {"ticker": "FUNDX", "name": "A Fund", "assetType": "Mutual Fund", "isActive": True},
            ],
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.test")
    provider = TiingoProvider("secret", client=client)

    results = provider.search("Apple")

    assert [item.symbol for item in results] == ["AAPL"]


def test_tiingo_history_prefers_adjusted_ohlcv() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Token secret"
        assert request.url.path == "/tiingo/daily/AAPL/prices"
        assert request.url.params["startDate"] == "2007-01-01"
        assert request.url.params["endDate"] == "2007-01-05"
        assert request.url.params["resampleFreq"] == "daily"
        return httpx.Response(
            200,
            json=[
                {
                    "date": "2007-01-02T00:00:00.000Z",
                    "open": 100.0,
                    "high": 110.0,
                    "low": 90.0,
                    "close": 105.0,
                    "volume": 1_000,
                    "adjOpen": 10.0,
                    "adjHigh": 11.0,
                    "adjLow": 9.0,
                    "adjClose": 10.5,
                    "adjVolume": 10_000,
                    "divCash": 0.2,
                    "splitFactor": 1.0,
                }
            ],
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.test")
    provider = TiingoProvider("secret", client=client)

    history = provider.fetch_daily("aapl", date(2007, 1, 1), date(2007, 1, 5))

    assert history.iloc[0]["open"] == 10.0
    assert history.iloc[0]["close"] == 10.5
    assert history.iloc[0]["volume"] == 10_000


def test_tiingo_rejects_double_equals_dotenv_assignment() -> None:
    token = dotenv_values(stream=StringIO("TIINGO_API_TOKEN==secret\n"))["TIINGO_API_TOKEN"]
    assert isinstance(token, str)

    with pytest.raises(ValueError, match="use a single '='"):
        TiingoProvider(token)


def test_tiingo_surfaces_api_error_detail() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(404, json={"detail": "Ticker not found"})
        ),
        base_url="https://api.test",
    )
    provider = TiingoProvider("secret", client=client)

    with pytest.raises(DataProviderError, match="Ticker not found"):
        provider.fetch_daily("BAD", date(2007, 1, 1), date(2007, 1, 5))
