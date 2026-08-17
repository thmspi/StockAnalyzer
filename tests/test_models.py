from datetime import date

import pytest

from stock_analyzer.models import BacktestConfig, SearchSpace, StrategyParams


def test_backtest_config_accepts_any_start_on_or_after_2007() -> None:
    config = BacktestConfig(
        start_date=date(2007, 5, 17),
        end_date=date(2008, 5, 17),
        monthly_contribution=1_000,
    )

    assert config.start_date == date(2007, 5, 17)


@pytest.mark.parametrize(
    ("start", "end", "message"),
    [
        (date(2006, 12, 31), date(2008, 1, 1), "2007"),
        (date(2008, 1, 1), date(2008, 1, 1), "after"),
    ],
)
def test_backtest_config_rejects_invalid_dates(start: date, end: date, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        BacktestConfig(start_date=start, end_date=end, monthly_contribution=1_000)


def test_strategy_parameters_validate_fraction_boundaries() -> None:
    with pytest.raises(ValueError, match="base_invest_fraction"):
        StrategyParams(base_invest_fraction=1.1)


def test_search_space_rejects_reversed_range() -> None:
    with pytest.raises(ValueError, match="increase_threshold"):
        SearchSpace(increase_threshold=(0.3, 0.1))


def test_default_search_space_includes_no_sell_boundary() -> None:
    assert SearchSpace().sell_fraction[0] == 0.0
