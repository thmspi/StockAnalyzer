"""Seeded random search and multi-objective Pareto selection."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import cast

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from stock_analyzer.engine import build_decision_schedule, normalize_prices, schedule_events
from stock_analyzer.models import BacktestConfig, SearchSpace

ProgressCallback = Callable[[float], None]


def mark_pareto_frontier(results: pd.DataFrame) -> pd.Series:
    """Mark rows not dominated on wealth, drawdown, and deployment."""
    required = {"terminal_wealth", "max_drawdown", "capital_deployment"}
    if missing := required.difference(results.columns):
        raise ValueError(f"results are missing Pareto metrics: {', '.join(sorted(missing))}")
    values = results[list(required)].to_numpy(dtype=float)
    wealth = results["terminal_wealth"].to_numpy(dtype=float)
    drawdown = results["max_drawdown"].to_numpy(dtype=float)
    deployment = results["capital_deployment"].to_numpy(dtype=float)
    frontier = np.ones(len(results), dtype=bool)
    for index in range(len(results)):
        dominates = (
            (wealth >= wealth[index])
            & (drawdown <= drawdown[index])
            & (deployment >= deployment[index])
            & (
                (wealth > wealth[index])
                | (drawdown < drawdown[index])
                | (deployment > deployment[index])
            )
        )
        dominates[index] = False
        frontier[index] = not bool(np.any(dominates))
    del values
    return pd.Series(frontier, index=results.index, name="is_pareto")


def sample_parameters(space: SearchSpace, trials: int, seed: int) -> pd.DataFrame:
    """Uniformly sample the configured strategy ranges."""
    if trials <= 0:
        raise ValueError("trials must be positive")
    generator = np.random.default_rng(seed)
    sampled = {
        name: generator.uniform(lower, upper, size=trials)
        for name, (lower, upper) in space.as_dict().items()
    }
    return pd.DataFrame(sampled)


def _vector_xirr(
    terminal_values: NDArray[np.float64],
    config: BacktestConfig,
    contribution_dates: list[pd.Timestamp],
) -> NDArray[np.float64]:
    origin = config.start_date if config.initial_reserve else contribution_dates[0].date()
    negative_dates: list[date] = []
    negative_amounts: list[float] = []
    if config.initial_reserve:
        negative_dates.append(config.start_date)
        negative_amounts.append(-config.initial_reserve)
    negative_dates.extend(timestamp.date() for timestamp in contribution_dates)
    negative_amounts.extend([-config.monthly_contribution] * len(contribution_dates))
    years = np.array([(flow_date - origin).days / 365.25 for flow_date in negative_dates])
    amounts = np.array(negative_amounts, dtype=float)
    terminal_year = (config.end_date - origin).days / 365.25

    def npv(rates: NDArray[np.float64]) -> NDArray[np.float64]:
        discounts = np.power(1 + rates[:, None], years[None, :])
        values = np.sum(amounts[None, :] / discounts, axis=1) + terminal_values / np.power(
            1 + rates, terminal_year
        )
        return np.asarray(values, dtype=float)

    lower = np.full(len(terminal_values), -0.9999)
    upper = np.full(len(terminal_values), 10.0)
    for _ in range(20):
        needs_more = npv(upper) > 0
        if not bool(np.any(needs_more)):
            break
        upper[needs_more] *= 2
    for _ in range(80):
        midpoint = (lower + upper) / 2
        positive = npv(midpoint) > 0
        lower[positive] = midpoint[positive]
        upper[~positive] = midpoint[~positive]
    return np.asarray((lower + upper) / 2, dtype=float)


def _evaluate_batch(
    prices: pd.DataFrame,
    config: BacktestConfig,
    sampled: pd.DataFrame,
) -> pd.DataFrame:
    normalized = normalize_prices(prices)
    schedule = build_decision_schedule(normalized, config)
    events = schedule_events(schedule)
    visible = normalized[
        (normalized["date"] >= pd.Timestamp(config.start_date))
        & (normalized["date"] <= pd.Timestamp(config.end_date))
    ]
    count = len(sampled)
    cash = np.full(count, config.initial_reserve, dtype=float)
    shares = np.zeros(count)
    average_cost = np.zeros(count)
    total_traded = np.zeros(count)
    previous_value = np.full(count, config.initial_reserve, dtype=float)
    performance_index = np.ones(count)
    peak_index = np.ones(count)
    max_drawdown = np.zeros(count)
    cash_ratio_sum = np.zeros(count)
    cash_ratio_observations = 0
    slippage = config.slippage_bps / 10_000

    base_fraction = sampled["base_invest_fraction"].to_numpy(dtype=float)
    increase_threshold = sampled["increase_threshold"].to_numpy(dtype=float)
    increase_reduction = sampled["increase_reduction"].to_numpy(dtype=float)
    decrease_threshold = sampled["decrease_threshold"].to_numpy(dtype=float)
    decrease_extra = sampled["decrease_extra"].to_numpy(dtype=float)
    sell_profit_threshold = sampled["sell_profit_threshold"].to_numpy(dtype=float)
    sell_fraction = sampled["sell_fraction"].to_numpy(dtype=float)

    date_values = cast(list[str], visible["date"].dt.strftime("%Y-%m-%d").tolist())
    open_values = visible["open"].to_numpy(dtype=float)
    close_values = visible["close"].to_numpy(dtype=float)
    for date_value, open_value, close_value in zip(
        date_values, open_values, close_values, strict=True
    ):
        current_date = pd.Timestamp(date_value)
        open_price = float(open_value)
        close_price = float(close_value)
        event = events.get(current_date)
        external_flow = 0.0
        if event is not None:
            external_flow = config.monthly_contribution
            cash += external_flow

            sell_mask = (shares > 0) & (
                event.signal_close >= average_cost * (1 + sell_profit_threshold)
            )
            sell_quantity = np.where(sell_mask, shares * sell_fraction, 0.0)
            sell_price = open_price * (1 - slippage)
            sell_gross = sell_quantity * sell_price
            sell_fee = sell_gross * config.commission_pct
            cash += sell_gross - sell_fee
            shares -= sell_quantity
            average_cost = np.where(shares <= 1e-12, 0.0, average_cost)
            total_traded += sell_gross

            base_target = config.monthly_contribution * base_fraction
            decrease_mask = np.full(count, bool(event.annual_ready)) & (
                event.annual_drawdown >= decrease_threshold
            )
            increase_mask = (
                (~decrease_mask)
                & np.full(count, bool(event.increase_ready))
                & (event.increase_return >= increase_threshold)
            )
            target = np.where(
                decrease_mask,
                base_target * (1 + decrease_extra),
                np.where(increase_mask, base_target * (1 - increase_reduction), base_target),
            )
            buy_price = open_price * (1 + slippage)
            available = np.minimum(target, cash)
            unit_cost = buy_price * (1 + config.commission_pct)
            buy_quantity = available / unit_cost
            if not config.fractional_shares:
                buy_quantity = np.floor(buy_quantity)
            buy_gross = buy_quantity * buy_price
            buy_fee = buy_gross * config.commission_pct
            total_cost = buy_gross + buy_fee
            previous_basis = shares * average_cost
            cash -= total_cost
            shares += buy_quantity
            average_cost = np.divide(
                previous_basis + total_cost,
                shares,
                out=np.zeros_like(shares),
                where=shares > 0,
            )
            total_traded += buy_gross

        value = cash + shares * close_price
        opening_capital = previous_value + external_flow
        has_previous_value = opening_capital > 0
        daily_factor = np.ones(count)
        daily_factor[has_previous_value] = np.maximum(
            value[has_previous_value] / opening_capital[has_previous_value], 0.0
        )
        performance_index *= daily_factor
        peak_index = np.maximum(peak_index, performance_index)
        drawdown = 1 - np.divide(
            performance_index,
            peak_index,
            out=np.ones_like(performance_index),
            where=peak_index > 0,
        )
        max_drawdown = np.maximum(max_drawdown, drawdown)
        if bool(np.any(value > 0)):
            cash_ratio_sum += np.divide(cash, value, out=np.zeros_like(cash), where=value > 0)
            cash_ratio_observations += 1
        previous_value = value

    total_contributions = config.initial_reserve + len(schedule) * config.monthly_contribution
    average_cash_ratio = (
        cash_ratio_sum / cash_ratio_observations if cash_ratio_observations else np.ones(count)
    )
    contribution_dates = [pd.Timestamp(str(value)) for value in schedule["date"].tolist()]
    xirr = _vector_xirr(previous_value, config, contribution_dates)
    return pd.DataFrame(
        {
            "terminal_wealth": previous_value,
            "total_contributions": total_contributions,
            "profit": previous_value - total_contributions,
            "xirr": xirr,
            "max_drawdown": max_drawdown,
            "average_cash_ratio": average_cash_ratio,
            "capital_deployment": 1 - average_cash_ratio,
            "turnover": total_traded / total_contributions,
            "cash": cash,
            "shares": shares,
            "average_cost": average_cost,
        }
    )


def run_random_search(
    prices: pd.DataFrame,
    config: BacktestConfig,
    space: SearchSpace,
    *,
    trials: int = 10_000,
    seed: int = 42,
    progress: ProgressCallback | None = None,
) -> pd.DataFrame:
    """Evaluate a reproducible random sample and mark its Pareto frontier."""
    sampled = sample_parameters(space, trials, seed)
    metric_batches: list[pd.DataFrame] = []
    batch_size = 512
    for start in range(0, trials, batch_size):
        end = min(start + batch_size, trials)
        metric_batches.append(_evaluate_batch(prices, config, sampled.iloc[start:end]))
        if progress is not None:
            progress(end / trials)
    metrics = pd.concat(metric_batches, ignore_index=True)
    output = pd.concat([sampled.reset_index(drop=True), metrics], axis=1)
    output.insert(0, "trial", np.arange(trials))
    output["is_pareto"] = mark_pareto_frontier(output)
    return output
