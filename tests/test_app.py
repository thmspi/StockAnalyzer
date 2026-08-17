from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from stock_analyzer.models import BacktestConfig


def test_dashboard_loads_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIINGO_API_TOKEN", "")
    monkeypatch.setenv("TWELVE_DATA_API_KEY", "")
    app = AppTest.from_file(Path(__file__).parents[1] / "app.py").run(timeout=20)

    assert not app.exception
    assert app.title[0].value == "Stock timing simulator"
    assert any("TIINGO_API_TOKEN" in warning.value for warning in app.warning)


def test_dashboard_accepts_tiingo_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIINGO_API_TOKEN", "test-token")
    monkeypatch.setenv("TWELVE_DATA_API_KEY", "")
    app = AppTest.from_file(Path(__file__).parents[1] / "app.py").run(timeout=20)

    assert not app.exception
    assert not any("TIINGO_API_TOKEN is not configured" in warning.value for warning in app.warning)


def test_dashboard_explains_double_equals_tiingo_assignment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TIINGO_API_TOKEN", "=secret")
    monkeypatch.setenv("TWELVE_DATA_API_KEY", "")
    app = AppTest.from_file(Path(__file__).parents[1] / "app.py").run(timeout=20)

    app.text_input[0].set_value("MSFT")
    app.button[0].click().run(timeout=20)

    assert not app.exception
    assert any("use a single '='" in error.value for error in app.error)


def test_results_workspace_renders_and_recalculates_manual_scenario(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TIINGO_API_TOKEN", "")
    monkeypatch.setenv("TWELVE_DATA_API_KEY", "")
    dates = pd.bdate_range("2006-01-02", "2008-12-31")
    prices = pd.DataFrame(
        {
            "date": dates,
            "open": [50 + index * 0.04 for index in range(len(dates))],
            "close": [50.1 + index * 0.04 for index in range(len(dates))],
        }
    )
    config = BacktestConfig(
        start_date=date(2007, 1, 1),
        end_date=date(2008, 12, 31),
        monthly_contribution=1_000,
    )
    results = pd.DataFrame(
        [
            {
                "trial": 7,
                "base_invest_fraction": 0.5,
                "increase_threshold": 0.1,
                "increase_reduction": 0.5,
                "decrease_threshold": 0.2,
                "decrease_extra": 1.0,
                "sell_profit_threshold": 0.3,
                "sell_fraction": 0.25,
                "terminal_wealth": 24_000.0,
                "total_contributions": 24_000.0,
                "profit": 0.0,
                "xirr": 0.0,
                "max_drawdown": 0.1,
                "average_cash_ratio": 0.2,
                "capital_deployment": 0.8,
                "turnover": 1.0,
                "cash": 1_000.0,
                "shares": 100.0,
                "average_cost": 50.0,
                "is_pareto": True,
            }
        ]
    )
    app = AppTest.from_file(Path(__file__).parents[1] / "app.py")
    app.session_state["prices"] = prices
    app.session_state["start_date"] = config.start_date
    app.session_state["end_date"] = config.end_date
    app.session_state["data_provider"] = "Test data"
    app.session_state["symbol"] = "TEST"
    app.session_state["results"] = results
    app.session_state["run_config"] = config

    app.run(timeout=30)

    assert not app.exception
    assert [tab.label for tab in app.tabs] == [
        "Overview",
        "Pareto candidates",
        "Manual scenario",
    ]
    assert any(selectbox.label == "Strategy to inspect" for selectbox in app.selectbox)
    assert any(
        number_input.label == "Position sold per signal" for number_input in app.number_input
    )
    assert any("vs DCA" in (metric.delta or "") for metric in app.metric)
    assert any("total profit" in metric.label.lower() for metric in app.metric)
    assert any("dca_difference_display" in dataframe.value.columns for dataframe in app.dataframe)
    metric_count_before_manual = len(app.metric)

    recalculate = next(button for button in app.button if button.label == "Recalculate scenario")
    recalculate.click().run(timeout=30)

    assert not app.exception
    assert "manual" in app.session_state
    assert len(app.metric) == metric_count_before_manual + 5


def test_ticker_change_cannot_relabel_or_search_stale_prices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TIINGO_API_TOKEN", "")
    monkeypatch.setenv("TWELVE_DATA_API_KEY", "")
    dates = pd.bdate_range("2006-01-02", "2007-12-31")
    prices = pd.DataFrame({"date": dates, "open": 100.0, "close": 100.0})
    config = BacktestConfig(
        start_date=date(2007, 1, 1),
        end_date=date(2007, 12, 31),
        monthly_contribution=1_000,
    )
    app = AppTest.from_file(Path(__file__).parents[1] / "app.py")
    app.session_state["prices"] = prices
    app.session_state["start_date"] = config.start_date
    app.session_state["end_date"] = config.end_date
    app.session_state["data_provider"] = "Test data"
    app.session_state["symbol"] = "MSFT"
    app.session_state["results"] = pd.DataFrame()
    app.session_state["run_config"] = config
    app.run(timeout=20)

    ticker = next(field for field in app.text_input if field.label == "Ticker")
    ticker.set_value("NVDA").run(timeout=20)

    assert app.session_state["loaded_symbol"] == "MSFT"
    assert any(
        "Load NVDA history" in warning.value and "MSFT" in warning.value for warning in app.warning
    )
    assert not app.tabs
