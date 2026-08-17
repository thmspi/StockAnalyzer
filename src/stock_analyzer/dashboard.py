"""Interactive Streamlit workflow for data, search, and scenario analysis."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import MutableMapping
from dataclasses import asdict
from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st
from dotenv import load_dotenv

from stock_analyzer.engine import simulate, simulate_dca
from stock_analyzer.models import BacktestConfig, SearchSpace, StrategyParams
from stock_analyzer.optimizer import run_hybrid_search, run_random_search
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
    "sell_profit_threshold": "Profit required before selling",
    "sell_fraction": "Position sold per signal",
}

PARAMETER_HELP = {
    "base_invest_fraction": "Share of each monthly contribution invested before signals apply.",
    "increase_threshold": "21-session gain that activates the reduced-buy rule.",
    "increase_reduction": "How much the base purchase is reduced after a qualifying gain.",
    "decrease_threshold": (
        "Drawdown from the trailing 252-session high that activates extra buying."
    ),
    "decrease_extra": "Additional purchase as a multiple of the base purchase.",
    "sell_profit_threshold": (
        "Gain over average purchase cost required to sell. A 0% target causes immediate sales."
    ),
    "sell_fraction": "Share of the position sold per signal. Set this to 0% to disable selling.",
}

PLOT_POINT_LIMIT = 50_000
PERSISTED_RESULT_LIMIT = 10_000
AUTO_DOWNLOAD_LIMIT = 50_000
PLOTLY_CHART_CONFIG = {
    "displayModeBar": "hover",
    "displaylogo": False,
    "responsive": True,
}

APP_CSS = """
<style>
:root {
    --surface: rgba(17, 24, 39, 0.72);
    --surface-strong: rgba(24, 33, 48, 0.92);
    --border: rgba(148, 163, 184, 0.16);
    --text-muted: #94a3b8;
    --accent: #9aa8ff;
}

.stApp {
    background: #080c14;
}

[data-testid="stHeader"],
[data-testid="stToolbar"],
[data-testid="stDecoration"] {
    display: none !important;
}

.block-container {
    max-width: 1480px;
    padding-top: 2rem !important;
    padding-bottom: 5rem;
}

h1, h2, h3 {
    letter-spacing: -0.035em;
}

h1 {
    font-size: clamp(2.15rem, 4vw, 3.45rem) !important;
    font-weight: 650 !important;
    margin-bottom: 0.25rem !important;
}

h2, h3 {
    font-weight: 620 !important;
}

[data-testid="stCaptionContainer"] {
    color: var(--text-muted);
}

[data-testid="stVerticalBlockBorderWrapper"] {
    background: var(--surface);
    border-color: var(--border) !important;
    border-radius: 18px;
}

[data-testid="stMetric"] {
    min-height: 126px;
    padding: 1.05rem 1.15rem;
    background: var(--surface-strong);
    border: 1px solid var(--border);
    border-radius: 14px;
}

[data-testid="stMetricLabel"] {
    color: var(--text-muted);
    min-height: 1.5rem;
}

[data-testid="stMetricValue"] {
    font-size: clamp(1.6rem, 2.25vw, 2.35rem);
    letter-spacing: -0.04em;
}

[data-testid="stMetricDelta"] {
    min-height: 1.25rem;
}

.stButton > button,
.stDownloadButton > button,
[data-testid="stFormSubmitButton"] > button {
    min-height: 2.75rem;
    border-radius: 10px;
    font-weight: 600;
}

[data-baseweb="input"] > div,
[data-baseweb="select"] > div,
[data-baseweb="base-input"] {
    border-radius: 10px !important;
}

[data-testid="stExpander"],
[data-testid="stDataFrame"] {
    border-color: var(--border);
    border-radius: 12px;
    overflow: hidden;
}

[data-testid="stTabs"] [data-baseweb="tab-list"] {
    gap: 1.5rem;
    border-bottom: 1px solid var(--border);
}

[data-testid="stTabs"] [data-baseweb="tab"] {
    padding-left: 0;
    padding-right: 0;
}

.app-kicker {
    margin-bottom: .35rem;
    color: var(--accent);
    font-size: .76rem;
    font-weight: 700;
    letter-spacing: .14em;
    text-transform: uppercase;
}

.app-subtitle {
    max-width: 760px;
    margin: 0 0 1.6rem;
    color: var(--text-muted);
    font-size: 1.05rem;
    line-height: 1.65;
}

.section-eyebrow {
    color: var(--accent);
    font-size: .72rem;
    font-weight: 700;
    letter-spacing: .12em;
    text-transform: uppercase;
}

.section-heading {
    margin: .25rem 0 .2rem;
    font-size: 1.45rem;
    font-weight: 620;
    letter-spacing: -.025em;
}

.section-copy {
    margin: 0 0 1.15rem;
    color: var(--text-muted);
    font-size: .92rem;
}

hr {
    border-color: var(--border) !important;
}

#MainMenu, footer {
    visibility: hidden;
}

@media (max-width: 760px) {
    .block-container {
        padding: 1.25rem 1rem 3rem;
    }

    [data-testid="stMetric"] {
        min-height: 108px;
    }
}
</style>
"""


@st.cache_resource
def _store() -> LocalStore:
    return LocalStore()


def _format_percent(value: float) -> str:
    return f"{value:.2%}"


def _format_currency(value: float) -> str:
    rounded = round(value)
    return f"-${abs(rounded):,.0f}" if rounded < 0 else f"${rounded:,.0f}"


def _format_currency_delta(value: float) -> str:
    rounded = round(value)
    if rounded < 0:
        return f"-${abs(rounded):,.0f} vs DCA"
    if rounded > 0:
        return f"+${rounded:,.0f} vs DCA"
    return "$0 vs DCA"


def _sell_action_log(trades: pd.DataFrame) -> pd.DataFrame:
    """Build a readable audit table from detailed sell records."""
    columns = {
        "date": "Date",
        "shares": "Shares sold",
        "price": "Execution price",
        "gross": "Gross proceeds",
        "fee": "Fees",
        "net_proceeds": "Net proceeds",
        "shares_after": "Shares remaining",
        "signal_close": "Prior close",
        "average_cost_before": "Average cost",
        "signal_gain": "Gain vs cost",
        "required_gain": "Required gain",
        "position_fraction_sold": "Position sold",
    }
    sells = trades.loc[trades["side"].eq("sell")].copy()
    if sells.empty:
        return pd.DataFrame(columns=[*columns.values(), "Trigger"])
    sells["Trigger"] = sells.apply(
        lambda row: (
            f"Prior close ${row['signal_close']:,.2f} was {row['signal_gain']:.2%} "
            f"above average cost ${row['average_cost_before']:,.2f}, meeting the required "
            f"{row['required_gain']:.2%} gain. Sold "
            f"{row['position_fraction_sold']:.2%} of the position."
        ),
        axis=1,
    )
    return sells[[*columns, "Trigger"]].rename(columns=columns).reset_index(drop=True)


def _render_sell_audit(strategy: Any) -> None:
    actions = _sell_action_log(strategy.trades)
    with st.expander(f"Sell actions & triggers · {len(actions):,}", expanded=True):
        if actions.empty:
            st.info("This strategy made no sell actions during the selected period.")
            return
        st.caption(
            "The trigger uses the previous trading close, compared with weighted average "
            "purchase cost. The sale executes at the monthly decision-day open after slippage."
        )
        summary = st.columns(3, gap="medium")
        summary[0].metric("Sell actions", f"{len(actions):,}")
        summary[1].metric("Net proceeds", _format_currency(actions["Net proceeds"].sum()))
        summary[2].metric("Fees paid", _format_currency(actions["Fees"].sum()))
        st.dataframe(
            actions,
            width="stretch",
            hide_index=True,
            height=min(620, 38 * (len(actions) + 1) + 4),
            column_config={
                "Date": st.column_config.DateColumn("Date", format="YYYY-MM-DD"),
                "Shares sold": st.column_config.NumberColumn("Shares sold", format="%.4f"),
                "Execution price": st.column_config.NumberColumn("Execution price", format="$%.2f"),
                "Gross proceeds": st.column_config.NumberColumn("Gross proceeds", format="$%.2f"),
                "Fees": st.column_config.NumberColumn("Fees", format="$%.2f"),
                "Net proceeds": st.column_config.NumberColumn("Net proceeds", format="$%.2f"),
                "Shares remaining": st.column_config.NumberColumn(
                    "Shares remaining", format="%.4f"
                ),
                "Prior close": st.column_config.NumberColumn("Prior close", format="$%.2f"),
                "Average cost": st.column_config.NumberColumn("Average cost", format="$%.2f"),
                "Gain vs cost": st.column_config.NumberColumn("Gain vs cost", format="percent"),
                "Required gain": st.column_config.NumberColumn("Required gain", format="percent"),
                "Position sold": st.column_config.NumberColumn("Position sold", format="percent"),
                "Trigger": st.column_config.TextColumn("Why it sold", width="large"),
            },
        )
        st.download_button(
            "Download sell actions",
            actions.to_csv(index=False).encode(),
            file_name="stock-analyzer-sell-actions.csv",
            mime="text/csv",
        )


def _rank_top_results(
    results: pd.DataFrame,
    dca_terminal_wealth: float,
    *,
    limit: int = 5,
) -> pd.DataFrame:
    required = {"trial", "terminal_wealth", "total_contributions"}
    if missing := required.difference(results.columns):
        raise ValueError(f"results are missing ranking fields: {', '.join(sorted(missing))}")
    if limit <= 0:
        raise ValueError("ranking limit must be positive")
    ranked = results.nlargest(limit, "terminal_wealth").copy().reset_index(drop=True)
    ranked.insert(0, "rank", range(1, len(ranked) + 1))
    ranked["total_profit"] = ranked["terminal_wealth"] - ranked["total_contributions"]
    ranked["dca_difference"] = ranked["terminal_wealth"] - dca_terminal_wealth
    ranked["beats_dca"] = ranked["dca_difference"] > 0
    return ranked


def _sample_plot_results(
    results: pd.DataFrame,
    *,
    limit: int = PLOT_POINT_LIMIT,
) -> pd.DataFrame:
    if len(results) <= limit:
        return results
    if limit <= 0:
        raise ValueError("plot limit must be positive")
    pareto_mask = (
        results["is_pareto"].astype(bool)
        if "is_pareto" in results
        else pd.Series(False, index=results.index)
    )
    frontier_indices = results.index[pareto_mask]
    remainder_indices = results.index[~pareto_mask]
    frontier_count = min(len(frontier_indices), max(1, limit // 2))
    remainder_count = min(len(remainder_indices), limit - frontier_count)
    chosen_frontier = np.random.default_rng(42).choice(
        frontier_indices.to_numpy(), size=frontier_count, replace=False
    )
    chosen_remainder = np.random.default_rng(43).choice(
        remainder_indices.to_numpy(), size=remainder_count, replace=False
    )
    selected_indices = [*chosen_frontier.tolist(), *chosen_remainder.tolist()]
    remaining_slots = limit - len(selected_indices)
    if remaining_slots:
        unused_indices = results.index.difference(selected_indices)
        chosen_indices = np.random.default_rng(44).choice(
            unused_indices.to_numpy(),
            size=min(remaining_slots, len(unused_indices)),
            replace=False,
        )
        selected_indices.extend(chosen_indices.tolist())
    return results.loc[selected_indices].sort_index().reset_index(drop=True)


def _results_for_persistence(
    results: pd.DataFrame,
    *,
    limit: int = PERSISTED_RESULT_LIMIT,
) -> pd.DataFrame:
    if len(results) <= limit:
        return results
    if limit <= 0:
        raise ValueError("persistence limit must be positive")
    quota = max(1, limit // 5)
    candidate_indices = [
        *results.nlargest(quota, "terminal_wealth").index.tolist(),
        *results.nsmallest(quota, "max_drawdown").index.tolist(),
        *results.nlargest(quota, "capital_deployment").index.tolist(),
    ]
    if "is_pareto" in results:
        frontier_indices = results.index[results["is_pareto"].astype(bool)]
        if len(frontier_indices) > quota:
            frontier_indices = pd.Index(
                np.random.default_rng(42).choice(
                    frontier_indices.to_numpy(), size=quota, replace=False
                )
            )
        candidate_indices.extend(frontier_indices.tolist())
    selected_indices = list(dict.fromkeys(candidate_indices))[:limit]
    remaining_slots = limit - len(selected_indices)
    if remaining_slots:
        unused_indices = results.index.difference(selected_indices)
        selected_indices.extend(
            np.random.default_rng(43)
            .choice(
                unused_indices.to_numpy(),
                size=min(remaining_slots, len(unused_indices)),
                replace=False,
            )
            .tolist()
        )
    return results.loc[selected_indices]


def _inspection_trials(
    results: pd.DataFrame,
    top: pd.DataFrame,
    *,
    limit: int = 100,
) -> list[int]:
    if limit <= 0:
        raise ValueError("inspection limit must be positive")
    candidates = top["trial"].astype(int).tolist()
    remaining = max(0, limit - len(candidates))
    if not remaining or "is_pareto" not in results:
        return list(dict.fromkeys(candidates))[:limit]
    pareto_mask = results["is_pareto"].astype(bool)
    quota = max(1, remaining // 3)
    pareto_wealth = results.loc[pareto_mask, "terminal_wealth"]
    pareto_drawdown = results.loc[pareto_mask, "max_drawdown"]
    pareto_deployment = results.loc[pareto_mask, "capital_deployment"]
    representative_indices = [
        *pareto_wealth.nlargest(quota).index.tolist(),
        *pareto_drawdown.nsmallest(quota).index.tolist(),
        *pareto_deployment.nlargest(quota).index.tolist(),
    ]
    candidates.extend(results.loc[representative_indices, "trial"].astype(int).tolist())
    return list(dict.fromkeys(candidates))[:limit]


def _section_header(step: str, title: str, description: str) -> None:
    st.markdown(
        f"""
        <div class="section-eyebrow">{step}</div>
        <h2 class="section-heading">{title}</h2>
        <div class="section-copy">{description}</div>
        """,
        unsafe_allow_html=True,
    )


def _style_figure(figure: Any, *, height: int = 460) -> Any:
    figure.update_layout(
        height=height,
        margin={"l": 12, "r": 12, "t": 58, "b": 12},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"color": "#cbd5e1"},
        title={"font": {"size": 18, "color": "#f8fafc"}, "x": 0},
        legend={
            "orientation": "h",
            "yanchor": "bottom",
            "y": 1.02,
            "xanchor": "right",
            "x": 1,
            "title": None,
        },
        hovermode="x unified",
    )
    figure.update_xaxes(showgrid=False, zeroline=False)
    figure.update_yaxes(gridcolor="rgba(148,163,184,0.12)", zeroline=False)
    return figure


def _make_provider(name: str, credential: str) -> MarketDataProvider:
    if name == "Tiingo":
        return TiingoProvider(credential)
    if name == "Twelve Data":
        return TwelveDataProvider(credential)
    raise ValueError(f"Unsupported market-data provider: {name}")


def _replace_loaded_dataset(
    state: MutableMapping[str, Any],
    *,
    prices: pd.DataFrame,
    symbol: str,
    start_date: date,
    end_date: date,
    provider: str,
) -> None:
    """Activate loaded history and invalidate analysis derived from older data."""
    state["prices"] = prices
    state["symbol"] = symbol
    state["loaded_symbol"] = symbol
    state["start_date"] = start_date
    state["loaded_start_date"] = start_date
    state["requested_start_date"] = start_date
    state["end_date"] = end_date
    state["loaded_end_date"] = end_date
    state["requested_end_date"] = end_date
    state["data_provider"] = provider
    for key in ("results", "run_config", "manual"):
        state.pop(key, None)


def _render_data_panel(provider_name: str | None, credential: str | None) -> None:
    with st.container(border=True):
        _section_header(
            "01 · Market data",
            "Choose the history to analyze",
            "Search a US-listed security, confirm the period, then load adjusted daily prices.",
        )
        if not provider_name or not credential:
            st.warning(
                "TIINGO_API_TOKEN is not configured and no fallback provider is available. "
                "Add a token to a local .env file or upload a CSV."
            )
        else:
            st.caption(f"Connected to {provider_name}")

        query_column, search_column = st.columns([5, 1], gap="medium", vertical_alignment="bottom")
        with query_column:
            query = st.text_input("Search US stocks", placeholder="Microsoft or MSFT")
        with search_column:
            search_clicked = st.button("Search", width="stretch", disabled=not credential)
        if search_clicked and provider_name and credential:
            provider: MarketDataProvider | None = None
            try:
                provider = _make_provider(provider_name, credential)
                st.session_state.symbol_matches = provider.search(query)
            except (DataProviderError, ValueError) as error:
                st.error(str(error))
            finally:
                if provider is not None:
                    provider.close()

        matches = st.session_state.get("symbol_matches", [])
        if matches:
            labels = [match.label for match in matches]
            selected_label = st.selectbox("Search results", labels)
            selected_match = matches[labels.index(selected_label)]
            st.session_state.symbol = selected_match.symbol

        earliest = date(2007, 1, 1)
        latest = date.today()
        market_columns = st.columns([1.2, 1, 1], gap="medium")
        with market_columns[0]:
            symbol = (
                st.text_input("Ticker", value=st.session_state.get("symbol", "AAPL"))
                .upper()
                .strip()
            )
            st.session_state.symbol = symbol
        with market_columns[1]:
            start_date = st.date_input(
                "Analysis start",
                value=st.session_state.get("start_date", earliest),
                min_value=earliest,
                max_value=latest - timedelta(days=1),
            )
        with market_columns[2]:
            end_date = st.date_input(
                "Analysis end",
                value=st.session_state.get("end_date", latest),
                min_value=earliest + timedelta(days=1),
                max_value=latest,
            )
        st.session_state.requested_start_date = start_date
        st.session_state.requested_end_date = end_date

        with st.expander("CSV fallback", expanded=False):
            uploaded = st.file_uploader(
                "Upload daily prices",
                type="csv",
                help=(
                    "Required columns: date (or datetime), open, close. "
                    "High, low, and volume are optional."
                ),
            )

        action_columns = st.columns([4, 1.4], gap="medium", vertical_alignment="bottom")
        with action_columns[0]:
            refresh = st.checkbox(
                "Refresh cached history",
                help="Request the complete period from the provider instead of using local data.",
            )
        with action_columns[1]:
            load_clicked = st.button("Load history", type="primary", width="stretch")

        if load_clicked:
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
                _replace_loaded_dataset(
                    st.session_state,
                    prices=prices,
                    symbol=symbol,
                    start_date=start_date,
                    end_date=end_date,
                    provider=loaded_provider,
                )
                st.success(
                    f"{symbol} · {len(prices):,} observations · "
                    f"{prices['date'].min().date()} to {prices['date'].max().date()} · "
                    f"{loaded_provider}"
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
        help=PARAMETER_HELP[name],
    )
    return (
        (float(chosen[0]), float(chosen[1]))
        if is_multiple
        else (
            float(chosen[0]) / 100,
            float(chosen[1]) / 100,
        )
    )


def _build_configuration() -> tuple[BacktestConfig, SearchSpace, int, int, str]:
    with st.container(border=True):
        _section_header(
            "02 · Strategy search",
            "Define the experiment",
            "Set contribution assumptions and the parameter ranges sampled by the optimizer.",
        )
        search_columns = st.columns([2, 1], gap="medium", vertical_alignment="bottom")
        search_method = search_columns[0].selectbox(
            "Search method",
            ["Hybrid · broad + scoped", "Random only"],
            help=(
                "Hybrid searches the full range first, then spends 40% of the budget "
                "refining diverse high-performing regions."
            ),
        )
        trials = search_columns[1].number_input(
            "Trial budget",
            1,
            600_000,
            value=10_000,
            step=10_000,
            help="Increase toward 600,000 for a longer run. Runtime scales with history length.",
        )

        fixed_columns = st.columns(3, gap="medium", vertical_alignment="bottom")
        monthly = fixed_columns[0].number_input(
            "Monthly contribution", 1.0, value=1_000.0, help="Amount added each month in USD."
        )
        reserve = fixed_columns[1].number_input(
            "Starting reserve", 0.0, value=0.0, help="Cash available before the first contribution."
        )
        contribution_day = fixed_columns[2].number_input(
            "Execution day", 1, 28, value=1, help="First trading day on or after this date."
        )

        cost_columns = st.columns(4, gap="medium", vertical_alignment="bottom")
        commission = cost_columns[0].number_input(
            "Commission", 0.0, value=0.0, step=0.01, help="Percentage charged per trade."
        )
        slippage = cost_columns[1].number_input(
            "Slippage", 0.0, value=5.0, help="Basis points applied on each side of a trade."
        )
        fractional = cost_columns[2].checkbox("Fractional shares", value=True)
        seed = cost_columns[3].number_input(
            "Random seed", 0, value=42, help="Keep this fixed for reproducible samples."
        )

        defaults = SearchSpace()
        with st.expander("Parameter ranges", expanded=True):
            range_columns = st.columns(2, gap="large")
            ranges: dict[str, tuple[float, float]] = {}
            for index, (name, default) in enumerate(defaults.as_dict().items()):
                with range_columns[index % 2]:
                    ranges[name] = _range_input(name, default)

            if ranges["sell_fraction"] == (0.0, 0.0):
                st.info("Selling is disabled because position sold per signal is fixed at 0%.")
            elif ranges["sell_profit_threshold"][0] == 0.0:
                st.warning(
                    "A 0% profit requirement permits selling as soon as price reaches "
                    "average cost. "
                    "Set position sold per signal to 0% if you want a no-sell strategy."
                )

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
    return config, SearchSpace(**ranges), int(trials), int(seed), str(search_method)


def _render_metrics(strategy: Any, dca: Any) -> None:
    columns = st.columns(5, gap="medium")
    columns[0].metric("Terminal wealth", _format_currency(strategy.metrics["terminal_wealth"]))
    columns[1].metric(
        "Net profit",
        _format_currency(strategy.metrics["profit"]),
        _format_currency_delta(
            strategy.metrics["terminal_wealth"] - dca.metrics["terminal_wealth"]
        ),
        delta_color="normal",
    )
    columns[2].metric("XIRR", _format_percent(strategy.metrics["xirr"]))
    columns[3].metric("Max drawdown", _format_percent(strategy.metrics["max_drawdown"]))
    columns[4].metric("Average reserve", _format_percent(strategy.metrics["average_cash_ratio"]))


def _render_detailed_result(
    prices: pd.DataFrame,
    config: BacktestConfig,
    row: pd.Series,
    dca: Any | None = None,
) -> None:
    params = StrategyParams.from_mapping(row.to_dict())
    strategy = simulate(prices, config, params)
    dca = dca or simulate_dca(prices, config)
    _render_metrics(strategy, dca)
    for warning in strategy.warnings:
        st.info(warning)
    _render_sell_audit(strategy)

    strategy_curve = strategy.equity_curve.copy()
    strategy_curve["scenario"] = "Selected strategy"
    dca_curve = dca.equity_curve.copy()
    dca_curve["scenario"] = "Fixed monthly DCA"
    curves = pd.concat([strategy_curve, dca_curve], ignore_index=True)
    portfolio_figure = px.line(
        curves,
        x="date",
        y="portfolio_value",
        color="scenario",
        color_discrete_map={
            "Selected strategy": "#9aa8ff",
            "Fixed monthly DCA": "#38bdf8",
        },
        labels={"portfolio_value": "Portfolio value", "date": "", "scenario": ""},
        title="Portfolio value",
    )
    st.plotly_chart(
        _style_figure(portfolio_figure, height=500),
        width="stretch",
        config=PLOTLY_CHART_CONFIG,
    )
    chart_columns = st.columns(2, gap="medium", vertical_alignment="top")
    with chart_columns[0]:
        allocation = strategy_curve.melt(
            id_vars="date",
            value_vars=["cash", "holdings_value"],
            var_name="allocation",
            value_name="value",
        )
        allocation_figure = px.area(
            allocation,
            x="date",
            y="value",
            color="allocation",
            color_discrete_map={"cash": "#64748b", "holdings_value": "#9aa8ff"},
            labels={"value": "Value", "date": "", "allocation": ""},
            title="Reserve and holdings",
        )
        st.plotly_chart(
            _style_figure(allocation_figure, height=390),
            width="stretch",
            config=PLOTLY_CHART_CONFIG,
        )
    with chart_columns[1]:
        drawdown_figure = px.line(
            strategy_curve,
            x="date",
            y="drawdown",
            labels={"drawdown": "Drawdown", "date": ""},
            title="Contribution-adjusted drawdown",
        )
        drawdown_figure.update_traces(line_color="#f59e0b")
        st.plotly_chart(
            _style_figure(drawdown_figure, height=390),
            width="stretch",
            config=PLOTLY_CHART_CONFIG,
        )

    annual = (
        strategy_curve.set_index("date")["performance_index"]
        .resample("YE")
        .last()
        .pct_change()
        .rename("return")
        .reset_index()
    )
    with st.expander("Annual returns and trade log"):
        annual_figure = px.bar(
            annual,
            x="date",
            y="return",
            labels={"return": "Return", "date": ""},
            title="Calendar-year return",
        )
        annual_figure.update_traces(marker_color="#9aa8ff")
        st.plotly_chart(
            _style_figure(annual_figure, height=360),
            width="stretch",
            config=PLOTLY_CHART_CONFIG,
        )
        st.dataframe(strategy.trades, width="stretch", hide_index=True)
        st.download_button(
            "Download trade log",
            strategy.trades.to_csv(index=False).encode(),
            file_name="stock-analyzer-trades.csv",
            mime="text/csv",
        )


def _render_top_results(top: pd.DataFrame, dca: Any, total_trials: int) -> None:
    if top.empty:
        st.info("No strategy results are available yet. Run the search to compare combinations.")
        return
    st.markdown(f"### Top {len(top)} sampled combinations")
    st.caption(
        f"Ranked by terminal wealth · DCA terminal wealth "
        f"{_format_currency(dca.metrics['terminal_wealth'])}"
    )
    best_difference = float(top.iloc[0]["dca_difference"])
    outperformers = int(top["beats_dca"].sum())
    if best_difference > 0:
        st.success(
            f"{outperformers} of the top {len(top)} combinations beat DCA. "
            f"The best finished {_format_currency_delta(best_difference)}."
        )
    else:
        st.warning(
            f"None of the {total_trials:,} sampled combinations beat DCA. "
            f"The best finished {_format_currency_delta(best_difference)}."
        )

    cards = st.columns(len(top), gap="small")
    for card, (_, row) in zip(cards, top.iterrows(), strict=True):
        card.metric(
            f"#{int(row['rank'])} · Trial {int(row['trial'])} total profit",
            _format_currency(float(row["total_profit"])),
            _format_currency_delta(float(row["dca_difference"])),
            delta_color="normal",
        )

    display = top.copy()
    display["terminal_wealth_display"] = display["terminal_wealth"].map(_format_currency)
    display["total_profit_display"] = display["total_profit"].map(_format_currency)
    display["dca_difference_display"] = display["dca_difference"].map(
        lambda value: _format_currency_delta(float(value)).removesuffix(" vs DCA")
    )
    display_columns = [
        "rank",
        "trial",
        "search_phase",
        "terminal_wealth_display",
        "total_profit_display",
        "dca_difference_display",
        "xirr",
        "max_drawdown",
        *PARAMETER_LABELS,
    ]
    st.dataframe(
        display[[column for column in display_columns if column in display]],
        width="stretch",
        hide_index=True,
        column_config={
            "rank": st.column_config.NumberColumn("Rank", format="#%d"),
            "trial": st.column_config.NumberColumn("Trial", format="%d"),
            "search_phase": st.column_config.TextColumn("Search phase"),
            "terminal_wealth_display": st.column_config.TextColumn("Terminal wealth"),
            "total_profit_display": st.column_config.TextColumn("Total profit"),
            "dca_difference_display": st.column_config.TextColumn("Difference vs DCA"),
            "xirr": st.column_config.NumberColumn("XIRR", format="percent"),
            "max_drawdown": st.column_config.NumberColumn("Max drawdown", format="percent"),
            "base_invest_fraction": st.column_config.NumberColumn(
                PARAMETER_LABELS["base_invest_fraction"], format="percent"
            ),
            "increase_threshold": st.column_config.NumberColumn(
                PARAMETER_LABELS["increase_threshold"], format="percent"
            ),
            "increase_reduction": st.column_config.NumberColumn(
                PARAMETER_LABELS["increase_reduction"], format="percent"
            ),
            "decrease_threshold": st.column_config.NumberColumn(
                PARAMETER_LABELS["decrease_threshold"], format="percent"
            ),
            "decrease_extra": st.column_config.NumberColumn(
                PARAMETER_LABELS["decrease_extra"], format="%.2fx"
            ),
            "sell_profit_threshold": st.column_config.NumberColumn(
                PARAMETER_LABELS["sell_profit_threshold"], format="percent"
            ),
            "sell_fraction": st.column_config.NumberColumn(
                PARAMETER_LABELS["sell_fraction"], format="percent"
            ),
        },
    )


def _render_results(prices: pd.DataFrame, config: BacktestConfig, results: pd.DataFrame) -> None:
    with st.container(border=True):
        _section_header(
            "03 · Results",
            "Compare risk, return, and deployment",
            "Inspect a Pareto candidate, compare it with fixed monthly DCA, or tune it manually.",
        )
        st.warning(
            "Exploratory backtest · All visible history was used for optimization. "
            "Treat small improvements over DCA as noise until validated out of sample."
        )
        if results.empty:
            st.info("No strategy results are available yet. Run the search again.")
            return
        dca = simulate_dca(prices, config)
        top = _rank_top_results(results, dca.metrics["terminal_wealth"])
        _render_top_results(top, dca, len(results))
        pareto_mask = results["is_pareto"].astype(bool)
        pareto_count = int(pareto_mask.sum())
        pareto_top_indices = results.loc[pareto_mask, "terminal_wealth"].nlargest(100).index
        pareto_top = results.loc[pareto_top_indices].sort_values("terminal_wealth", ascending=False)
        inspect_trials = _inspection_trials(results, top)
        selected_trial = st.selectbox(
            "Strategy to inspect",
            inspect_trials,
            format_func=lambda trial: f"Trial {trial}",
        )
        selected = results.loc[results["trial"] == selected_trial].iloc[0]

        overview_tab, frontier_tab, manual_tab = st.tabs(
            ["Overview", "Pareto candidates", "Manual scenario"]
        )
        with overview_tab:
            _render_detailed_result(prices, config, selected, dca)

        with frontier_tab:
            hover_columns = ["trial"]
            if "search_phase" in results:
                hover_columns.append("search_phase")
            hover_columns.extend(PARAMETER_LABELS)
            plot_results = _sample_plot_results(results)
            if len(plot_results) < len(results):
                st.caption(
                    f"Chart shows {len(plot_results):,} representative points from "
                    f"{len(results):,} trials. Rankings and downloads use the complete result set."
                )
            figure = px.scatter(
                plot_results,
                x="max_drawdown",
                y="terminal_wealth",
                color="capital_deployment",
                symbol="is_pareto",
                color_continuous_scale=["#334155", "#9aa8ff"],
                hover_data=hover_columns,
                labels={
                    "max_drawdown": "Maximum drawdown",
                    "terminal_wealth": "Terminal wealth",
                    "capital_deployment": "Capital deployment",
                    "is_pareto": "Pareto optimal",
                },
                title=f"{pareto_count:,} Pareto-optimal combinations",
            )
            st.plotly_chart(
                _style_figure(figure, height=520),
                width="stretch",
                config=PLOTLY_CHART_CONFIG,
            )
            st.dataframe(
                pareto_top[
                    [
                        "trial",
                        "terminal_wealth",
                        "xirr",
                        "max_drawdown",
                        "capital_deployment",
                        *PARAMETER_LABELS,
                    ]
                ],
                width="stretch",
                hide_index=True,
                column_config={
                    "terminal_wealth": st.column_config.NumberColumn(
                        "Terminal wealth", format="$%.2f"
                    ),
                    "xirr": st.column_config.NumberColumn("XIRR", format="percent"),
                    "max_drawdown": st.column_config.NumberColumn("Max drawdown", format="percent"),
                    "capital_deployment": st.column_config.NumberColumn(
                        "Capital deployed", format="percent"
                    ),
                },
            )
            if len(results) <= AUTO_DOWNLOAD_LIMIT or st.checkbox(
                "Prepare full CSV download",
                help="Large files are built only on request to keep dashboard reruns responsive.",
            ):
                st.download_button(
                    "Download optimization results",
                    results.to_csv(index=False).encode(),
                    file_name="stock-analyzer-optimization.csv",
                    mime="text/csv",
                )
            else:
                st.caption(f"The full {len(results):,}-row CSV is not prepared until requested.")

        with manual_tab:
            st.caption(
                "To disable selling, set Position sold per signal to 0%. "
                "A 0% profit requirement does not disable selling."
            )
            with st.form("manual-scenario"):
                manual_values: dict[str, float] = {}
                columns = st.columns(2, gap="large")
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
                                help=PARAMETER_HELP[name],
                            )
                            / factor
                        )
                scenario_name = st.text_input(
                    "Scenario name", value=f"Trial {selected_trial} · manual"
                )
                submitted = st.form_submit_button(
                    "Recalculate scenario", type="primary", width="stretch"
                )
            if submitted:
                manual_params = StrategyParams(**manual_values)
                manual_result = simulate(prices, config, manual_params)
                st.session_state.manual = (scenario_name, manual_params, manual_result)
            if manual := st.session_state.get("manual"):
                name, params, result = manual
                st.markdown(f"### {name}")
                _render_metrics(result, dca)
                payload = pd.DataFrame([{**asdict(params), **result.metrics}])
                action_columns = st.columns(2, gap="medium")
                with action_columns[0]:
                    if st.button("Save scenario", width="stretch"):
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
                with action_columns[1]:
                    st.download_button(
                        "Download scenario",
                        payload.to_csv(index=False).encode(),
                        file_name="stock-analyzer-scenario.csv",
                        mime="text/csv",
                        width="stretch",
                    )


def main() -> None:
    load_dotenv()
    st.set_page_config(
        page_title="Stock timing simulator",
        page_icon="📈",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    st.markdown(APP_CSS, unsafe_allow_html=True)
    st.markdown(
        '<div class="app-kicker">Investment research workspace</div>', unsafe_allow_html=True
    )
    st.title("Stock timing simulator")
    st.markdown(
        """
        <p class="app-subtitle">
            Test monthly allocation rules against adjusted US stock history, compare every result
            with fixed DCA, and refine promising strategies without leaving the dashboard.
        </p>
        """,
        unsafe_allow_html=True,
    )
    st.caption(
        "Research tool only · Backtested performance is hypothetical and is not investment advice."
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
    if "prices" in st.session_state and "loaded_symbol" not in st.session_state:
        st.session_state.loaded_symbol = st.session_state.get("symbol")
        st.session_state.loaded_start_date = st.session_state.get("start_date")
        st.session_state.loaded_end_date = st.session_state.get("end_date")
    _render_data_panel(provider_name, credential)

    prices = st.session_state.get("prices")
    if prices is None:
        return
    loaded_symbol = st.session_state.get("loaded_symbol", "Unknown")
    request_is_current = (
        st.session_state.get("symbol") == loaded_symbol
        and st.session_state.get("requested_start_date")
        == st.session_state.get("loaded_start_date")
        and st.session_state.get("requested_end_date") == st.session_state.get("loaded_end_date")
    )
    st.caption(
        f"Active dataset · {loaded_symbol} · "
        f"{st.session_state.get('data_provider', 'Unknown provider')} · {len(prices):,} rows"
    )
    if not request_is_current:
        requested_symbol = st.session_state.get("symbol", "the requested ticker")
        st.warning(
            f"Load {requested_symbol} history for the selected dates before running a search. "
            f"The active dataset remains {loaded_symbol}; existing results were not relabeled."
        )
        return
    config, space, trials, seed, search_method = _build_configuration()
    if st.button("Run strategy search", type="primary", width="stretch"):
        method_label = "hybrid" if search_method.startswith("Hybrid") else "random"
        progress_bar = st.progress(0.0, text=f"Running {method_label} search…")
        try:
            search = run_hybrid_search if method_label == "hybrid" else run_random_search
            results = search(
                prices,
                config,
                space,
                trials=trials,
                seed=seed,
                progress=lambda value: progress_bar.progress(
                    value, text=f"Running {method_label} search…"
                ),
            )
            st.session_state.results = results
            st.session_state.run_config = config
            persisted_results = _results_for_persistence(results)
            configuration = {
                "config": asdict(config),
                "search_space": asdict(space),
                "trials": trials,
                "seed": seed,
                "search_method": method_label,
                "persisted_results": len(persisted_results),
                "result_storage": (
                    "complete" if len(persisted_results) == len(results) else "representative"
                ),
                "data_provider": st.session_state.get("data_provider", "unknown"),
            }
            try:
                run_id = _store().save_run(
                    loaded_symbol,
                    configuration,
                    persisted_results.to_dict(orient="records"),
                )
                saved_note = (
                    f"Run {run_id} saved locally"
                    if len(persisted_results) == len(results)
                    else f"Run {run_id} saved with {len(persisted_results):,} representative rows"
                )
                progress_bar.progress(1.0, text=saved_note)
            except (
                sqlite3.Error,
                OSError,
                MemoryError,
                OverflowError,
                RuntimeError,
                TypeError,
            ) as error:
                progress_bar.progress(1.0, text="Search complete; local save failed")
                st.warning(f"Results remain available in this session but were not saved: {error}")
        except ValueError as error:
            st.error(str(error))

    results = st.session_state.get("results")
    if results is not None:
        _render_results(prices, st.session_state.run_config, results)
