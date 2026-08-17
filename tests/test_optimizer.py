from datetime import date

import pandas as pd
import pytest

from stock_analyzer.engine import simulate
from stock_analyzer.models import BacktestConfig, SearchSpace, StrategyParams
from stock_analyzer.optimizer import mark_pareto_frontier, run_random_search


def test_random_search_is_deterministic(rising_prices: pd.DataFrame) -> None:
    config = BacktestConfig(
        start_date=date(2007, 1, 1),
        end_date=date(2008, 1, 1),
        monthly_contribution=500,
    )

    first = run_random_search(rising_prices, config, SearchSpace(), trials=12, seed=42)
    second = run_random_search(rising_prices, config, SearchSpace(), trials=12, seed=42)

    pd.testing.assert_frame_equal(first, second)
    assert first["is_pareto"].any()


def test_pareto_frontier_marks_only_non_dominated_rows() -> None:
    results = pd.DataFrame(
        {
            "terminal_wealth": [110.0, 100.0, 105.0, 120.0],
            "max_drawdown": [0.20, 0.30, 0.10, 0.40],
            "capital_deployment": [0.8, 0.7, 0.9, 0.5],
        }
    )

    marked = mark_pareto_frontier(results)

    assert marked.tolist() == [True, False, True, True]


def test_search_metrics_match_detailed_engine(rising_prices: pd.DataFrame) -> None:
    config = BacktestConfig(
        start_date=date(2007, 1, 1),
        end_date=date(2008, 1, 1),
        monthly_contribution=500,
    )
    params = StrategyParams()
    fixed = SearchSpace(
        **{
            name: (value, value)
            for name, value in {
                "base_invest_fraction": params.base_invest_fraction,
                "increase_threshold": params.increase_threshold,
                "increase_reduction": params.increase_reduction,
                "decrease_threshold": params.decrease_threshold,
                "decrease_extra": params.decrease_extra,
                "sell_profit_threshold": params.sell_profit_threshold,
                "sell_fraction": params.sell_fraction,
            }.items()
        }
    )

    searched = run_random_search(rising_prices, config, fixed, trials=1, seed=1).iloc[0]
    detailed = simulate(rising_prices, config, params)

    for metric in ("terminal_wealth", "max_drawdown", "capital_deployment", "turnover"):
        assert searched[metric] == pytest.approx(detailed.metrics[metric])
