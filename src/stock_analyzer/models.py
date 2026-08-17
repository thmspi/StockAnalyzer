"""Typed configuration and result models for the simulator."""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import date
from typing import Any

import pandas as pd


def _validate_fraction(name: str, value: float) -> None:
    if not 0 <= value <= 1:
        raise ValueError(f"{name} must be between 0 and 1")


@dataclass(frozen=True, slots=True)
class StrategyParams:
    """One fully specified timing strategy."""

    base_invest_fraction: float = 0.5
    increase_threshold: float = 0.10
    increase_reduction: float = 0.5
    decrease_threshold: float = 0.20
    decrease_extra: float = 1.0
    sell_profit_threshold: float = 0.30
    sell_fraction: float = 0.25

    def __post_init__(self) -> None:
        _validate_fraction("base_invest_fraction", self.base_invest_fraction)
        _validate_fraction("increase_reduction", self.increase_reduction)
        _validate_fraction("sell_fraction", self.sell_fraction)
        for name in (
            "increase_threshold",
            "decrease_threshold",
            "decrease_extra",
            "sell_profit_threshold",
        ):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} cannot be negative")

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> StrategyParams:
        """Construct parameters from a row-like mapping."""
        return cls(**{field.name: float(values[field.name]) for field in fields(cls)})


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    """Fixed portfolio and execution assumptions for a backtest."""

    start_date: date
    end_date: date
    monthly_contribution: float
    initial_reserve: float = 0.0
    contribution_day: int = 1
    commission_pct: float = 0.0
    slippage_bps: float = 5.0
    fractional_shares: bool = True

    def __post_init__(self) -> None:
        if self.start_date < date(2007, 1, 1):
            raise ValueError("start_date must be on or after 2007-01-01")
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date")
        if self.monthly_contribution <= 0:
            raise ValueError("monthly_contribution must be positive")
        if self.initial_reserve < 0:
            raise ValueError("initial_reserve cannot be negative")
        if not 1 <= self.contribution_day <= 28:
            raise ValueError("contribution_day must be between 1 and 28")
        if self.commission_pct < 0 or self.slippage_bps < 0:
            raise ValueError("trading costs cannot be negative")


@dataclass(frozen=True, slots=True)
class SearchSpace:
    """Editable inclusive ranges for random search."""

    base_invest_fraction: tuple[float, float] = (0.0, 1.0)
    increase_threshold: tuple[float, float] = (0.0, 0.25)
    increase_reduction: tuple[float, float] = (0.0, 1.0)
    decrease_threshold: tuple[float, float] = (0.0, 0.60)
    decrease_extra: tuple[float, float] = (0.0, 3.0)
    sell_profit_threshold: tuple[float, float] = (0.05, 2.0)
    sell_fraction: tuple[float, float] = (0.10, 1.0)

    def __post_init__(self) -> None:
        for field in fields(self):
            lower, upper = getattr(self, field.name)
            if lower < 0 or upper < lower:
                raise ValueError(f"{field.name} must have a non-negative, ordered range")
        for name in ("base_invest_fraction", "increase_reduction", "sell_fraction"):
            if getattr(self, name)[1] > 1:
                raise ValueError(f"{name} cannot exceed 1")

    def as_dict(self) -> dict[str, tuple[float, float]]:
        """Return ranges keyed by strategy parameter name."""
        return {field.name: getattr(self, field.name) for field in fields(self)}


@dataclass(slots=True)
class BacktestResult:
    """Detailed output for one simulated strategy."""

    metrics: dict[str, float]
    equity_curve: pd.DataFrame
    trades: pd.DataFrame
    warnings: list[str]
