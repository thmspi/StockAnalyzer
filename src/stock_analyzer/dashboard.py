"""Interactive Streamlit workflow for data, search, and scenario analysis."""

from __future__ import annotations

import os
from dataclasses import asdict
from datetime import date, timedelta
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st
from dotenv import load_dotenv

from stock_analyzer.engine import simulate, simulate_dca
from stock_analyzer.models import BacktestConfig, SearchSpace, StrategyParams
from stock_analyzer.optimizer import run_random_search
from stock_analyzer.provider import (
    DataProviderError,
    MarketDataProvider,
    TiingoProvider,
    TwelveDataProvider,
    read_price_csv,
)
from stock_analyzer.storage import LocalStore, MarketDataService

PARAMETER_LABELS = {
    "base_invest_fraction": "Base contribution invested",
    "increase_threshold": "Monthly increase threshold",
    "increase_reduction": "Increase buy reduction",
    "decrease_threshold": "Annual drawdown threshold",
    "decrease_extra": "Extra decrease purchase",
    "sell_profit_threshold": "Sell profit target",
    "sell_fraction": "Position fraction sold",
}


@st.cache_resource
def _store() -> LocalStore:
    return LocalStore()


def _format_percent(value: float) -> str:
    return f"{value:.2%}"


def _make_provider(name: str, credential: str) -> MarketDataProvider:
    if name == "Tiingo":
        return TiingoProvider(credential)
    if name == "Twelve Data":
        return TwelveDataProvider(credential)
    raise ValueError(f"Unsupported market-data provider: {name}")


def _render_data_panel(provider_name: str | None, credential: str | None) -> None:
    st.subheader("1. Select data")
    if not provider_name or not credential:
        st.warning(
            "TIINGO_API_TOKEN is not configured and no fallback provider is available. "
            "Add a token to a local .env file or upload a CSV."
        )
    else:
        st.caption(f"Market data provider: {provider_name}")

    query_column, search_column = st.columns([4, 1])
    with query_column:
        query = st.text_input("Search US stocks", placeholder="Apple or AAPL")
    with search_column:
        st.write("")
        search_clicked = st.button("Search", use_container_width=True, disabled=not credential)
    if search_clicked and provider_name and credential:
        provider = _make_provider(provider_name, credential)
        try:
            st.session_state.symbol_matches = provider.search(query)
        except DataProviderError as error:
            st.error(str(error))
        finally:
            provider.close()

    matches = st.session_state.get("symbol_matches", [])
    if matches:
        labels = [match.label for match in matches]
        selected_label = st.selectbox("Search results", labels)
        selected_match = matches[labels.index(selected_label)]
        st.session_state.symbol = selected_match.symbol

    symbol = st.text_input("Ticker", value=st.session_state.get("symbol", "AAPL")).upper().strip()
    st.session_state.symbol = symbol
    uploaded = st.file_uploader(
        "Optional CSV fallback",
        type="csv",
        help=(
            "Required columns: date (or datetime), open, close. High, low, and volume are optional."
        ),
    )

    earliest = date(2007, 1, 1)
    latest = date.today()
    date_columns = st.columns(2)
    with date_columns[0]:
        start_date = st.date_input(
            "Analysis start",
            value=st.session_state.get("start_date", earliest),
            min_value=earliest,
            max_value=latest - timedelta(days=1),
        )
    with date_columns[1]:
        end_date = st.date_input(
            "Analysis end",
            value=st.session_state.get("end_date", latest),
            min_value=earliest + timedelta(days=1),
            max_value=latest,
        )
    refresh = st.checkbox("Refresh cached API history")

    if st.button("Load history", type="primary", use_container_width=True):
        if end_date <= start_date:
            st.error("Analysis end must be after the start date.")
            return
        try:
            if uploaded is not None:
                prices = read_price_csv(uploaded.getvalue())
                loaded_provider = "CSV upload"
            elif provider_name and credential:
                warmup_start = start_date - timedelta(days=400)
                provider = _make_provider(provider_name, credential)
                try:
                    service = MarketDataService(
                        provider,
                        _store(),
                        namespace=provider_name,
                    )
                    prices = service.history(symbol, warmup_start, end_date, refresh=refresh)
                finally:
                    provider.close()
                loaded_provider = provider_name
            else:
                st.error("Configure TIINGO_API_TOKEN or upload a CSV before loading history.")
                return
            st.session_state.prices = prices
            st.session_state.start_date = start_date
            st.session_state.end_date = end_date
            st.session_state.data_provider = loaded_provider
            st.success(
                f"Loaded {len(prices):,} daily observations from "
                f"{prices['date'].min().date()} to {prices['date'].max().date()} "
                f"using {loaded_provider}."
            )
        except (DataProviderError, ValueError) as error:
            st.error(str(error))


def _range_input(name: str, default: tuple[float, float]) -> tuple[float, float]:
    label = PARAMETER_LABELS[name]
    is_multiple = name == "decrease_extra"
    display_default = tuple(value if is_multiple else value * 100 for value in default)
    bounded_fraction = name in {"base_invest_fraction", "increase_reduction", "sell_fraction"}
    upper_limit = 10.0 if is_multiple else (100.0 if bounded_fraction else 1_000.0)
    chosen = st.slider(
        label,
        min_value=0.0,
        max_value=upper_limit,
        value=display_default,
        step=0.05 if is_multiple else 0.5,
        help="Multiplier" if is_multiple else "Percentage range",
    )
    return (
        (float(chosen[0]), float(chosen[1]))
        if is_multiple
        else (
            float(chosen[0]) / 100,
            float(chosen[1]) / 100,
        )
    )


def _build_configuration() -> tuple[BacktestConfig, SearchSpace, int, int]:
    st.subheader("2. Configure and launch")
    fixed_columns = st.columns(4)
    monthly = fixed_columns[0].number_input("Monthly contribution (USD)", 1.0, value=1_000.0)
    reserve = fixed_columns[1].number_input("Initial reserve (USD)", 0.0, value=0.0)
    contribution_day = fixed_columns[2].number_input("Monthly execution day", 1, 28, value=1)
    trials = fixed_columns[3].number_input("Random trials", 1, 100_000, value=10_000, step=1_000)

    cost_columns = st.columns(4)
    commission = cost_columns[0].number_input("Commission (%)", 0.0, value=0.0, step=0.01)
    slippage = cost_columns[1].number_input("Slippage (bps/side)", 0.0, value=5.0)
    fractional = cost_columns[2].checkbox("Fractional shares", value=True)
    seed = cost_columns[3].number_input("Random seed", 0, value=42)

    defaults = SearchSpace()
    with st.expander("Parameter search ranges", expanded=True):
        range_columns = st.columns(2)
        ranges: dict[str, tuple[float, float]] = {}
        for index, (name, default) in enumerate(defaults.as_dict().items()):
            with range_columns[index % 2]:
                ranges[name] = _range_input(name, default)

    config = BacktestConfig(
        start_date=st.session_state.start_date,
        end_date=st.session_state.end_date,
        monthly_contribution=float(monthly),
        initial_reserve=float(reserve),
        contribution_day=int(contribution_day),
        commission_pct=float(commission) / 100,
        slippage_bps=float(slippage),
        fractional_shares=bool(fractional),
    )
    return config, SearchSpace(**ranges), int(trials), int(seed)


def _render_metrics(strategy: Any, dca: Any) -> None:
    columns = st.columns(5)
    columns[0].metric("Terminal wealth", f"${strategy.metrics['terminal_wealth']:,.0f}")
    columns[1].metric(
        "Profit",
        f"${strategy.metrics['profit']:,.0f}",
        f"${strategy.metrics['terminal_wealth'] - dca.metrics['terminal_wealth']:,.0f} vs DCA",
    )
    columns[2].metric("XIRR", _format_percent(strategy.metrics["xirr"]))
    columns[3].metric("Max drawdown", _format_percent(strategy.metrics["max_drawdown"]))
    columns[4].metric("Average reserve", _format_percent(strategy.metrics["average_cash_ratio"]))


def _render_detailed_result(prices: pd.DataFrame, config: BacktestConfig, row: pd.Series) -> None:
    params = StrategyParams.from_mapping(row.to_dict())
    strategy = simulate(prices, config, params)
    dca = simulate_dca(prices, config)
    _render_metrics(strategy, dca)
    for warning in strategy.warnings:
        st.info(warning)

    strategy_curve = strategy.equity_curve.copy()
    strategy_curve["scenario"] = "Selected strategy"
    dca_curve = dca.equity_curve.copy()
    dca_curve["scenario"] = "Fixed monthly DCA"
    curves = pd.concat([strategy_curve, dca_curve], ignore_index=True)
    st.plotly_chart(
        px.line(curves, x="date", y="portfolio_value", color="scenario", title="Portfolio value"),
        use_container_width=True,
    )
    chart_columns = st.columns(2)
    with chart_columns[0]:
        allocation = strategy_curve.melt(
            id_vars="date",
            value_vars=["cash", "holdings_value"],
            var_name="allocation",
            value_name="value",
        )
        st.plotly_chart(
            px.area(
                allocation, x="date", y="value", color="allocation", title="Reserve and holdings"
            ),
            use_container_width=True,
        )
    with chart_columns[1]:
        st.plotly_chart(
            px.line(strategy_curve, x="date", y="drawdown", title="Contribution-adjusted drawdown"),
            use_container_width=True,
        )

    annual = (
        strategy_curve.set_index("date")["performance_index"]
        .resample("YE")
        .last()
        .pct_change()
        .rename("return")
        .reset_index()
    )
    st.plotly_chart(
        px.bar(annual, x="date", y="return", title="Rolling calendar-year return"),
        use_container_width=True,
    )
    st.dataframe(strategy.trades, use_container_width=True, hide_index=True)
    st.download_button(
        "Download trade log",
        strategy.trades.to_csv(index=False).encode(),
        file_name="stock-analyzer-trades.csv",
        mime="text/csv",
    )


def _render_results(prices: pd.DataFrame, config: BacktestConfig, results: pd.DataFrame) -> None:
    st.subheader("3. Explore results")
    st.warning(
        "Exploratory result: all visible history was used for optimization. "
        "It is not an out-of-sample forecast."
    )
    pareto = results[results["is_pareto"]].sort_values("terminal_wealth", ascending=False)
    figure = px.scatter(
        results,
        x="max_drawdown",
        y="terminal_wealth",
        color="capital_deployment",
        symbol="is_pareto",
        hover_data=["trial", *PARAMETER_LABELS],
        title=f"Random search — {len(pareto):,} Pareto-optimal combinations",
    )
    st.plotly_chart(figure, use_container_width=True)

    st.dataframe(
        pareto[
            [
                "trial",
                "terminal_wealth",
                "xirr",
                "max_drawdown",
                "capital_deployment",
                *PARAMETER_LABELS,
            ]
        ].head(100),
        use_container_width=True,
        hide_index=True,
        column_config={
            "terminal_wealth": st.column_config.NumberColumn(format="$%.2f"),
            "xirr": st.column_config.NumberColumn(format="percent"),
            "max_drawdown": st.column_config.NumberColumn(format="percent"),
            "capital_deployment": st.column_config.NumberColumn(format="percent"),
        },
    )
    selected_trial = st.selectbox("Inspect Pareto trial", pareto["trial"].astype(int).tolist())
    selected = results.loc[results["trial"] == selected_trial].iloc[0]
    _render_detailed_result(prices, config, selected)

    st.subheader("4. Manual scenario")
    with st.form("manual-scenario"):
        manual_values: dict[str, float] = {}
        columns = st.columns(2)
        for index, name in enumerate(PARAMETER_LABELS):
            with columns[index % 2]:
                is_multiple = name == "decrease_extra"
                factor = 1 if is_multiple else 100
                manual_values[name] = (
                    st.number_input(
                        PARAMETER_LABELS[name],
                        min_value=0.0,
                        max_value=10.0 if is_multiple else 10_000.0,
                        value=float(selected[name]) * factor,
                        step=0.05 if is_multiple else 0.5,
                    )
                    / factor
                )
        scenario_name = st.text_input("Scenario name", value=f"Trial {selected_trial} tweaked")
        submitted = st.form_submit_button("Recalculate manual scenario", type="primary")
    if submitted:
        manual_params = StrategyParams(**manual_values)
        manual_result = simulate(prices, config, manual_params)
        st.session_state.manual = (scenario_name, manual_params, manual_result)
    if manual := st.session_state.get("manual"):
        name, params, result = manual
        st.markdown(f"#### {name}")
        dca = simulate_dca(prices, config)
        _render_metrics(result, dca)
        payload = pd.DataFrame([{**asdict(params), **result.metrics}])
        if st.button("Save manual scenario locally"):
            scenario_id = _store().save_run(
                st.session_state.symbol,
                {
                    "name": name,
                    "kind": "manual",
                    "config": asdict(config),
                    "parameters": asdict(params),
                },
                [result.metrics],
            )
            st.success(f"Manual scenario saved as run {scenario_id}.")
        st.download_button(
            "Download manual scenario",
            payload.to_csv(index=False).encode(),
            file_name="stock-analyzer-scenario.csv",
            mime="text/csv",
        )

    st.download_button(
        "Download all optimization results",
        results.to_csv(index=False).encode(),
        file_name="stock-analyzer-optimization.csv",
        mime="text/csv",
    )


def main() -> None:
    load_dotenv()
    st.set_page_config(page_title="Stock timing simulator", page_icon="📈", layout="wide")
    st.title("Stock timing simulator")
    st.caption(
        "Explore monthly allocation rules against historical US stock prices from 2007 onward."
    )
    st.info(
        "Research tool only — not investment advice. "
        "Backtested performance is hypothetical and can be overfit."
    )
    credentials = {
        name: value
        for name, value in {
            "Tiingo": os.getenv("TIINGO_API_TOKEN"),
            "Twelve Data": os.getenv("TWELVE_DATA_API_KEY"),
        }.items()
        if value
    }
    provider_name: str | None = None
    credential: str | None = None
    if credentials:
        provider_name = (
            st.selectbox("Data provider", list(credentials))
            if len(credentials) > 1
            else next(iter(credentials))
        )
        credential = credentials[provider_name]
    _render_data_panel(provider_name, credential)

    prices = st.session_state.get("prices")
    if prices is None:
        return
    config, space, trials, seed = _build_configuration()
    if st.button("Run random search", type="primary", use_container_width=True):
        progress_bar = st.progress(0.0, text="Evaluating strategies…")
        try:
            results = run_random_search(
                prices,
                config,
                space,
                trials=trials,
                seed=seed,
                progress=lambda value: progress_bar.progress(value, text="Evaluating strategies…"),
            )
            st.session_state.results = results
            st.session_state.run_config = config
            configuration = {
                "config": asdict(config),
                "search_space": asdict(space),
                "trials": trials,
                "seed": seed,
                "data_provider": st.session_state.get("data_provider", "unknown"),
            }
            run_id = _store().save_run(
                st.session_state.symbol,
                configuration,
                results.to_dict(orient="records"),
            )
            progress_bar.progress(1.0, text=f"Run {run_id} saved locally")
        except ValueError as error:
            st.error(str(error))

    results = st.session_state.get("results")
    if results is not None:
        _render_results(prices, st.session_state.run_config, results)
