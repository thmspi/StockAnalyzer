"""Deterministic event-driven backtest engine."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import cast

import numpy as np
import pandas as pd

from stock_analyzer.models import BacktestConfig, BacktestResult, StrategyParams

PRICE_COLUMNS = ("date", "open", "close")


@dataclass(frozen=True, slots=True)
class DecisionEvent:
    """Typed monthly event derived from the public schedule DataFrame."""

    date: pd.Timestamp
    signal_close: float
    increase_return: float
    annual_drawdown: float
    increase_ready: bool
    annual_ready: bool


def schedule_events(schedule: pd.DataFrame) -> dict[pd.Timestamp, DecisionEvent]:
    """Convert schedule rows to typed events for simulation."""
    events: dict[pd.Timestamp, DecisionEvent] = {}
    for record in schedule.to_dict(orient="records"):
        event = DecisionEvent(
            date=pd.Timestamp(str(record["date"])),
            signal_close=float(str(record["signal_close"])),
            increase_return=float(str(record["increase_return"])),
            annual_drawdown=float(str(record["annual_drawdown"])),
            increase_ready=bool(record["increase_ready"]),
            annual_ready=bool(record["annual_ready"]),
        )
        events[event.date] = event
    return events


def normalize_prices(prices: pd.DataFrame) -> pd.DataFrame:
    """Validate and normalize provider or CSV price data."""
    missing = set(PRICE_COLUMNS).difference(prices.columns)
    if missing:
        raise ValueError(f"price data is missing columns: {', '.join(sorted(missing))}")
    normalized = prices.copy()
    normalized["date"] = pd.to_datetime(normalized["date"]).dt.tz_localize(None).dt.normalize()
    for column in ("open", "close"):
        normalized[column] = pd.to_numeric(normalized[column], errors="coerce")
    normalized = normalized.dropna(subset=["date", "open", "close"])
    normalized = normalized[(normalized["open"] > 0) & (normalized["close"] > 0)]
    normalized = (
        normalized.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
    )
    if normalized.empty:
        raise ValueError("price data contains no valid observations")
    return normalized


def build_decision_schedule(prices: pd.DataFrame, config: BacktestConfig) -> pd.DataFrame:
    """Build monthly execution rows with signals known before each open."""
    normalized = normalize_prices(prices)
    start = pd.Timestamp(config.start_date)
    end = pd.Timestamp(config.end_date)
    eligible = normalized[(normalized["date"] >= start) & (normalized["date"] <= end)].copy()
    if eligible.empty:
        raise ValueError("no prices are available inside the selected backtest period")
    eligible["month"] = eligible["date"].dt.to_period("M")

    rows: list[dict[str, object]] = []
    closes = normalized["close"].to_numpy(dtype=float)
    for _, month in eligible.groupby("month", sort=True):
        candidates = month[month["date"].dt.day >= config.contribution_day]
        if candidates.empty:
            continue
        execution = candidates.iloc[0]
        price_index = int(execution.name)
        signal_index = price_index - 1
        signal_close = closes[signal_index] if signal_index >= 0 else np.nan
        increase_ready = signal_index >= 21
        annual_ready = signal_index >= 251
        increase_return = signal_close / closes[signal_index - 21] - 1 if increase_ready else np.nan
        annual_high = (
            float(np.max(closes[signal_index - 251 : signal_index + 1])) if annual_ready else np.nan
        )
        annual_drawdown = 1 - signal_close / annual_high if annual_ready else np.nan
        rows.append(
            {
                "date": execution["date"],
                "price_index": price_index,
                "open": float(execution["open"]),
                "signal_close": float(signal_close),
                "increase_return": float(increase_return),
                "annual_drawdown": float(annual_drawdown),
                "increase_ready": increase_ready,
                "annual_ready": annual_ready,
            }
        )
    if not rows:
        raise ValueError("the selected period has no monthly execution dates")
    return pd.DataFrame(rows)


def _money_weighted_return(cashflows: Iterable[tuple[date, float]]) -> float:
    grouped: defaultdict[date, float] = defaultdict(float)
    for flow_date, amount in cashflows:
        grouped[flow_date] += amount
    ordered = sorted(grouped.items())
    if (
        not ordered
        or not any(amount < 0 for _, amount in ordered)
        or not any(amount > 0 for _, amount in ordered)
    ):
        return float("nan")
    origin = ordered[0][0]
    years = np.array([(flow_date - origin).days / 365.25 for flow_date, _ in ordered])
    amounts = np.array([amount for _, amount in ordered], dtype=float)

    def net_present_value(rate: float) -> float:
        return float(np.sum(amounts / np.power(1 + rate, years)))

    lower, upper = -0.9999, 10.0
    while net_present_value(upper) > 0 and upper < 1_000_000:
        upper *= 2
    if net_present_value(lower) * net_present_value(upper) > 0:
        return float("nan")
    for _ in range(100):
        midpoint = (lower + upper) / 2
        if net_present_value(midpoint) > 0:
            lower = midpoint
        else:
            upper = midpoint
    return (lower + upper) / 2


def simulate(
    prices: pd.DataFrame,
    config: BacktestConfig,
    params: StrategyParams,
) -> BacktestResult:
    """Simulate one strategy with detailed daily equity and trade logs."""
    normalized = normalize_prices(prices)
    schedule = build_decision_schedule(normalized, config)
    event_by_date = schedule_events(schedule)
    visible = normalized[
        (normalized["date"] >= pd.Timestamp(config.start_date))
        & (normalized["date"] <= pd.Timestamp(config.end_date))
    ]

    cash = config.initial_reserve
    shares = 0.0
    average_cost = 0.0
    total_contributions = config.initial_reserve
    total_traded = 0.0
    previous_value = config.initial_reserve
    performance_index = 1.0
    peak_index = 1.0
    max_drawdown = 0.0
    cash_ratio_sum = 0.0
    cash_ratio_observations = 0
    slippage = config.slippage_bps / 10_000
    trades: list[dict[str, object]] = []
    equity_rows: list[dict[str, float | pd.Timestamp]] = []
    cashflows: list[tuple[date, float]] = []
    if config.initial_reserve:
        cashflows.append((config.start_date, -config.initial_reserve))

    date_values = cast(list[str], visible["date"].dt.strftime("%Y-%m-%d").tolist())
    open_values = visible["open"].to_numpy(dtype=float)
    close_values = visible["close"].to_numpy(dtype=float)
    for date_value, open_value, close_value in zip(
        date_values, open_values, close_values, strict=True
    ):
        current_date = pd.Timestamp(date_value)
        open_price = float(open_value)
        close_price = float(close_value)
        external_flow = 0.0
        event = event_by_date.get(current_date)
        if event is not None:
            external_flow = config.monthly_contribution
            cash += external_flow
            total_contributions += external_flow
            cashflows.append((current_date.date(), -external_flow))

            if shares > 0 and event.signal_close >= average_cost * (
                1 + params.sell_profit_threshold
            ):
                quantity = shares * params.sell_fraction
                if quantity > 0:
                    average_cost_before = average_cost
                    signal_gain = event.signal_close / average_cost_before - 1
                    fill_price = open_price * (1 - slippage)
                    gross = quantity * fill_price
                    fee = gross * config.commission_pct
                    net_proceeds = gross - fee
                    cash += net_proceeds
                    shares -= quantity
                    total_traded += gross
                    if shares <= 1e-12:
                        shares = 0.0
                        average_cost = 0.0
                    trades.append(
                        {
                            "date": current_date,
                            "side": "sell",
                            "shares": quantity,
                            "price": fill_price,
                            "gross": gross,
                            "fee": fee,
                            "net_proceeds": net_proceeds,
                            "cash_after": cash,
                            "shares_after": shares,
                            "reason": "profit target",
                            "signal_close": event.signal_close,
                            "average_cost_before": average_cost_before,
                            "signal_gain": signal_gain,
                            "required_gain": params.sell_profit_threshold,
                            "position_fraction_sold": params.sell_fraction,
                        }
                    )

            base_target = config.monthly_contribution * params.base_invest_fraction
            reason = "base"
            target = base_target
            if event.annual_ready and event.annual_drawdown >= params.decrease_threshold:
                target = base_target * (1 + params.decrease_extra)
                reason = "annual decrease"
            elif event.increase_ready and event.increase_return >= params.increase_threshold:
                target = base_target * (1 - params.increase_reduction)
                reason = "monthly increase"

            fill_price = open_price * (1 + slippage)
            available = min(target, cash)
            unit_cost = fill_price * (1 + config.commission_pct)
            quantity = available / unit_cost if unit_cost > 0 else 0.0
            if not config.fractional_shares:
                quantity = float(np.floor(quantity))
            if quantity > 0:
                gross = quantity * fill_price
                fee = gross * config.commission_pct
                total_cost = gross + fee
                previous_basis = shares * average_cost
                cash -= total_cost
                shares += quantity
                average_cost = (previous_basis + total_cost) / shares
                total_traded += gross
                trades.append(
                    {
                        "date": current_date,
                        "side": "buy",
                        "shares": quantity,
                        "price": fill_price,
                        "gross": gross,
                        "fee": fee,
                        "cash_after": cash,
                        "reason": reason,
                    }
                )

        value = cash + shares * close_price
        opening_capital = previous_value + external_flow
        if opening_capital > 0:
            daily_factor = max(value / opening_capital, 0.0)
            performance_index *= daily_factor
        performance_index = max(performance_index, 0.0)
        peak_index = max(peak_index, performance_index)
        drawdown = 1 - performance_index / peak_index if peak_index else 0.0
        max_drawdown = max(max_drawdown, drawdown)
        if value > 0:
            cash_ratio_sum += cash / value
            cash_ratio_observations += 1
        equity_rows.append(
            {
                "date": current_date,
                "portfolio_value": value,
                "cash": cash,
                "holdings_value": shares * close_price,
                "performance_index": performance_index,
                "drawdown": drawdown,
            }
        )
        previous_value = value

    terminal_wealth = previous_value
    cashflows.append((config.end_date, terminal_wealth))
    average_cash_ratio = (
        cash_ratio_sum / cash_ratio_observations if cash_ratio_observations else 1.0
    )
    metrics = {
        "terminal_wealth": terminal_wealth,
        "total_contributions": total_contributions,
        "profit": terminal_wealth - total_contributions,
        "xirr": _money_weighted_return(cashflows),
        "max_drawdown": max_drawdown,
        "average_cash_ratio": average_cash_ratio,
        "capital_deployment": 1 - average_cash_ratio,
        "turnover": total_traded / total_contributions if total_contributions else 0.0,
        "cash": cash,
        "shares": shares,
        "average_cost": average_cost,
    }
    warnings: list[str] = []
    if not bool(schedule["increase_ready"].all()):
        warnings.append("The 21-session increase signal used neutral behavior during warm-up.")
    if not bool(schedule["annual_ready"].all()):
        warnings.append("The 252-session decrease signal used neutral behavior during warm-up.")
    trade_columns = [
        "date",
        "side",
        "shares",
        "price",
        "gross",
        "fee",
        "net_proceeds",
        "cash_after",
        "shares_after",
        "reason",
        "signal_close",
        "average_cost_before",
        "signal_gain",
        "required_gain",
        "position_fraction_sold",
    ]
    return BacktestResult(
        metrics=metrics,
        equity_curve=pd.DataFrame(equity_rows),
        trades=pd.DataFrame(trades, columns=trade_columns),
        warnings=warnings,
    )


def simulate_dca(prices: pd.DataFrame, config: BacktestConfig) -> BacktestResult:
    """Run the fixed monthly 100% investment benchmark."""
    return simulate(
        prices,
        config,
        StrategyParams(
            base_invest_fraction=1.0,
            increase_threshold=10.0,
            increase_reduction=0.0,
            decrease_threshold=10.0,
            decrease_extra=0.0,
            sell_profit_threshold=10_000.0,
            sell_fraction=1.0,
        ),
    )
