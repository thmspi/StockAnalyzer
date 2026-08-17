from datetime import date

import pandas as pd
import pytest

from stock_analyzer.engine import simulate
from stock_analyzer.models import BacktestConfig, SearchSpace, StrategyParams
from stock_analyzer.optimizer import mark_pareto_frontier, run_hybrid_search, run_random_search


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


def test_hybrid_search_is_deterministic_and_uses_both_phases(
    rising_prices: pd.DataFrame,
) -> None:
    config = BacktestConfig(
        start_date=date(2007, 1, 1),
        end_date=date(2008, 1, 1),
        monthly_contribution=500,
    )
    space = SearchSpace()
    progress: list[float] = []

    first = run_hybrid_search(
        rising_prices,
        config,
        space,
        trials=25,
        seed=17,
        broad_fraction=0.6,
        progress=progress.append,
    )
    second = run_hybrid_search(
        rising_prices,
        config,
        space,
        trials=25,
        seed=17,
        broad_fraction=0.6,
    )

    pd.testing.assert_frame_equal(first, second)
    assert first["search_phase"].value_counts().to_dict() == {"broad": 15, "scoped": 10}
    assert ((first["base_invest_fraction"] == 1.0) & (first["sell_fraction"] == 0.0)).any()
    assert progress[-1] == 1.0
    for name, (lower, upper) in space.as_dict().items():
        assert first[name].between(lower, upper).all()


def test_scalable_pareto_matches_brute_force_with_ties() -> None:
    results = pd.DataFrame(
        {
            "terminal_wealth": [100, 100, 100, 110, 90, 120, 120],
            "max_drawdown": [0.2, 0.2, 0.1, 0.3, 0.4, 0.5, 0.5],
            "capital_deployment": [0.8, 0.8, 0.7, 0.9, 1.0, 0.6, 0.6],
        }
    )
    expected: list[bool] = []
    for index, row in results.iterrows():
        dominated = False
        for other_index, other in results.iterrows():
            if index == other_index:
                continue
            no_worse = (
                other["terminal_wealth"] >= row["terminal_wealth"]
                and other["max_drawdown"] <= row["max_drawdown"]
                and other["capital_deployment"] >= row["capital_deployment"]
            )
            strictly_better = (
                other["terminal_wealth"] > row["terminal_wealth"]
                or other["max_drawdown"] < row["max_drawdown"]
                or other["capital_deployment"] > row["capital_deployment"]
            )
            dominated |= no_worse and strictly_better
        expected.append(not dominated)

    assert mark_pareto_frontier(results).tolist() == expected
