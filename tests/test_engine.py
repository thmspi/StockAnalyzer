from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from stock_analyzer.engine import build_decision_schedule, simulate
from stock_analyzer.models import BacktestConfig, StrategyParams


def test_schedule_uses_prior_close_and_supports_mid_month_start(
    rising_prices: pd.DataFrame,
) -> None:
    config = BacktestConfig(
        start_date=date(2007, 5, 17),
        end_date=date(2007, 8, 31),
        monthly_contribution=1_000,
        contribution_day=17,
        slippage_bps=0,
    )

    schedule = build_decision_schedule(rising_prices, config)

    assert schedule.iloc[0]["date"] == pd.Timestamp("2007-05-17")
    first_price_index = rising_prices.index[rising_prices["date"] == schedule.iloc[0]["date"]][0]
    assert schedule.iloc[0]["signal_close"] == rising_prices.iloc[first_price_index - 1]["close"]
    assert len(schedule) == 4


def test_decrease_rule_overrides_increase_and_can_use_reserve() -> None:
    dates = pd.bdate_range("2006-01-02", "2007-04-30")
    close = np.full(len(dates), 100.0)
    close[-30:-1] = np.linspace(60.0, 90.0, 29)
    close[-1] = 90.0
    prices = pd.DataFrame({"date": dates, "open": close, "close": close})
    config = BacktestConfig(
        start_date=date(2007, 4, 30),
        end_date=date(2007, 5, 31),
        monthly_contribution=100,
        initial_reserve=500,
        contribution_day=28,
        slippage_bps=0,
    )
    params = StrategyParams(
        base_invest_fraction=0.5,
        increase_threshold=0.1,
        increase_reduction=1.0,
        decrease_threshold=0.05,
        decrease_extra=2.0,
        sell_profit_threshold=2.0,
        sell_fraction=0.5,
    )

    result = simulate(prices, config, params)

    first_buy = result.trades.query("side == 'buy'").iloc[0]
    assert first_buy["reason"] == "annual decrease"
    assert first_buy["gross"] == pytest.approx(150.0)


def test_profit_sale_executes_before_same_cycle_buy() -> None:
    dates = pd.bdate_range("2006-01-02", "2007-03-30")
    close = np.full(len(dates), 100.0)
    prices = pd.DataFrame({"date": dates, "open": close, "close": close})
    config = BacktestConfig(
        start_date=date(2007, 1, 1),
        end_date=date(2007, 3, 31),
        monthly_contribution=100,
        initial_reserve=100,
        contribution_day=1,
        slippage_bps=0,
    )
    params = StrategyParams(
        base_invest_fraction=1.0,
        increase_threshold=1.0,
        increase_reduction=0.0,
        decrease_threshold=1.0,
        decrease_extra=0.0,
        sell_profit_threshold=0.0,
        sell_fraction=0.5,
    )

    result = simulate(prices, config, params)
    march_trades = result.trades[result.trades["date"] == pd.Timestamp("2007-03-01")]

    assert list(march_trades["side"]) == ["sell", "buy"]
    assert result.metrics["cash"] >= 0
    assert result.metrics["shares"] >= 0


def test_profit_sale_records_the_exact_trigger_context() -> None:
    dates = pd.bdate_range("2006-01-02", "2007-03-30")
    prices = pd.DataFrame({"date": dates, "open": 100.0, "close": 100.0})
    config = BacktestConfig(
        start_date=date(2007, 1, 1),
        end_date=date(2007, 3, 31),
        monthly_contribution=100,
        contribution_day=1,
        slippage_bps=0,
    )
    params = StrategyParams(
        base_invest_fraction=1.0,
        sell_profit_threshold=0.0,
        sell_fraction=0.5,
    )

    result = simulate(prices, config, params)
    sale = result.trades.query("side == 'sell'").iloc[0]

    assert sale["signal_close"] == pytest.approx(100.0)
    assert sale["average_cost_before"] == pytest.approx(100.0)
    assert sale["signal_gain"] == pytest.approx(0.0)
    assert sale["required_gain"] == pytest.approx(0.0)
    assert sale["position_fraction_sold"] == pytest.approx(0.5)
    assert sale["net_proceeds"] == pytest.approx(sale["gross"] - sale["fee"])
    assert sale["shares_after"] >= 0


def test_zero_sell_fraction_does_not_create_fake_sell_actions() -> None:
    dates = pd.bdate_range("2006-01-02", "2007-03-30")
    prices = pd.DataFrame({"date": dates, "open": 100.0, "close": 100.0})
    config = BacktestConfig(
        start_date=date(2007, 1, 1),
        end_date=date(2007, 3, 31),
        monthly_contribution=100,
        contribution_day=1,
        slippage_bps=0,
    )

    result = simulate(
        prices,
        config,
        StrategyParams(
            base_invest_fraction=1.0,
            sell_profit_threshold=0.0,
            sell_fraction=0.0,
        ),
    )

    assert result.trades.query("side == 'sell'").empty


def test_simulation_disables_unavailable_lookbacks_without_blocking() -> None:
    dates = pd.bdate_range("2007-01-02", "2007-03-30")
    prices = pd.DataFrame({"date": dates, "open": 10.0, "close": 10.0})
    config = BacktestConfig(
        start_date=date(2007, 1, 2),
        end_date=date(2007, 3, 30),
        monthly_contribution=100,
        slippage_bps=0,
    )

    result = simulate(prices, config, StrategyParams(base_invest_fraction=1.0))

    assert set(result.trades["reason"]) == {"base"}
    assert result.warnings


def test_drawdown_ignores_external_contribution_jumps(rising_prices: pd.DataFrame) -> None:
    config = BacktestConfig(
        start_date=date(2007, 1, 1),
        end_date=date(2007, 12, 31),
        monthly_contribution=1_000,
        slippage_bps=0,
    )

    result = simulate(rising_prices, config, StrategyParams(base_invest_fraction=0.0))

    assert result.metrics["max_drawdown"] == pytest.approx(0.0)
    assert result.metrics["terminal_wealth"] == pytest.approx(12_000.0)


def test_time_weighted_return_treats_contribution_as_start_of_day_capital() -> None:
    prices = pd.DataFrame(
        {
            "date": pd.to_datetime(["2007-01-02", "2007-01-03", "2007-02-01", "2007-02-02"]),
            "open": [10.0, 10.0, 10.0, 20.0],
            "close": [10.0, 10.0, 20.0, 20.0],
        }
    )
    config = BacktestConfig(
        start_date=date(2007, 1, 2),
        end_date=date(2007, 2, 2),
        monthly_contribution=100,
        slippage_bps=0,
    )

    result = simulate(prices, config, StrategyParams(base_invest_fraction=1.0))

    assert result.equity_curve.iloc[-1]["performance_index"] == pytest.approx(2.0)
