import pandas as pd
from streamlit.testing.v1 import AppTest

from stock_analyzer.dashboard import (
    APP_CSS,
    PARAMETER_HELP,
    PARAMETER_LABELS,
    PLOTLY_CHART_CONFIG,
    _format_currency_delta,
    _inspection_trials,
    _rank_top_results,
    _replace_loaded_dataset,
    _results_for_persistence,
    _sample_plot_results,
    _sell_action_log,
)


def test_plotly_toolbar_includes_reset_view_controls() -> None:
    assert PLOTLY_CHART_CONFIG["displayModeBar"] == "hover"
    assert PLOTLY_CHART_CONFIG["displaylogo"] is False
    assert PLOTLY_CHART_CONFIG["responsive"] is True


def test_benchmark_delta_places_sign_before_currency_symbol() -> None:
    assert _format_currency_delta(-2_485_804) == "-$2,485,804 vs DCA"
    assert _format_currency_delta(3_957) == "+$3,957 vs DCA"
    assert _format_currency_delta(0) == "$0 vs DCA"


def test_sell_controls_clearly_explain_how_to_disable_selling() -> None:
    assert PARAMETER_LABELS["sell_profit_threshold"] == "Profit required before selling"
    assert PARAMETER_LABELS["sell_fraction"] == "Position sold per signal"
    assert "0%" in PARAMETER_HELP["sell_fraction"]
    assert "disable" in PARAMETER_HELP["sell_fraction"].lower()
    assert "immediate" in PARAMETER_HELP["sell_profit_threshold"].lower()


def test_sell_action_log_explains_each_trigger() -> None:
    trades = pd.DataFrame(
        [
            {
                "date": pd.Timestamp("2024-03-01"),
                "side": "sell",
                "shares": 2.5,
                "price": 125.0,
                "gross": 312.5,
                "fee": 1.0,
                "net_proceeds": 311.5,
                "shares_after": 7.5,
                "signal_close": 124.0,
                "average_cost_before": 100.0,
                "signal_gain": 0.24,
                "required_gain": 0.20,
                "position_fraction_sold": 0.25,
            },
            {"date": pd.Timestamp("2024-03-01"), "side": "buy", "shares": 1.0},
        ]
    )

    actions = _sell_action_log(trades)

    assert len(actions) == 1
    assert actions.iloc[0]["Trigger"] == (
        "Prior close $124.00 was 24.00% above average cost $100.00, "
        "meeting the required 20.00% gain. Sold 25.00% of the position."
    )


def test_sell_audit_renders_all_actions_and_summary() -> None:
    app = AppTest.from_string(
        """
from types import SimpleNamespace
import pandas as pd
from stock_analyzer.dashboard import _render_sell_audit

sale = {
    "date": pd.Timestamp("2024-03-01"), "side": "sell", "shares": 2.5,
    "price": 125.0, "gross": 312.5, "fee": 1.0, "net_proceeds": 311.5,
    "shares_after": 7.5, "signal_close": 124.0, "average_cost_before": 100.0,
    "signal_gain": 0.24, "required_gain": 0.20, "position_fraction_sold": 0.25,
}
second_sale = {**sale, "date": pd.Timestamp("2024-04-01")}
_render_sell_audit(SimpleNamespace(trades=pd.DataFrame([sale, second_sale])))
"""
    ).run(timeout=20)

    assert not app.exception
    assert app.metric[0].label == "Sell actions"
    assert app.metric[0].value == "2"
    assert len(app.dataframe[0].value) == 2


def test_sell_audit_explains_when_strategy_never_sells() -> None:
    app = AppTest.from_string(
        """
from types import SimpleNamespace
import pandas as pd
from stock_analyzer.dashboard import _render_sell_audit

_render_sell_audit(SimpleNamespace(trades=pd.DataFrame(columns=["side"])))
"""
    ).run(timeout=20)

    assert not app.exception
    assert any("made no sell actions" in message.value for message in app.info)


def test_replacing_market_history_clears_stale_analysis_state() -> None:
    state = {
        "results": pd.DataFrame({"trial": [1]}),
        "run_config": object(),
        "manual": object(),
    }
    prices = pd.DataFrame({"date": [pd.Timestamp("2024-01-02")], "open": [100.0], "close": [101.0]})

    _replace_loaded_dataset(
        state,
        prices=prices,
        symbol="NVDA",
        start_date=pd.Timestamp("2024-01-01").date(),
        end_date=pd.Timestamp("2024-12-31").date(),
        provider="Tiingo",
    )

    assert state["loaded_symbol"] == "NVDA"
    assert state["prices"] is prices
    assert "results" not in state
    assert "run_config" not in state
    assert "manual" not in state


def test_rendered_negative_benchmark_delta_is_not_presented_as_a_gain() -> None:
    app = AppTest.from_string(
        """
from types import SimpleNamespace
from stock_analyzer.dashboard import _render_metrics

strategy = SimpleNamespace(metrics={
    "terminal_wealth": 339_517.0,
    "profit": 103_517.0,
    "xirr": 0.0356,
    "max_drawdown": 0.5675,
    "average_cash_ratio": 0.6566,
})
dca = SimpleNamespace(metrics={"terminal_wealth": 2_825_321.0})
_render_metrics(strategy, dca)
"""
    ).run(timeout=20)

    assert not app.exception
    assert app.metric[1].delta == "-$2,485,804 vs DCA"


def test_visual_system_removes_streamlit_chrome_and_avoids_mint_accent() -> None:
    assert '[data-testid="stHeader"]' in APP_CSS
    assert "display: none !important" in APP_CSS
    assert "#6ee7b7" not in APP_CSS.lower()
    assert "radial-gradient" not in APP_CSS.lower()


def test_top_results_are_ranked_and_compared_with_dca() -> None:
    results = pd.DataFrame(
        {
            "trial": [10, 11, 12, 13, 14, 15, 16],
            "terminal_wealth": [180, 260, 210, 300, 240, 120, 280],
            "total_contributions": [100] * 7,
            "profit": [80, 160, 110, 200, 140, 20, 180],
        }
    )

    top = _rank_top_results(results, dca_terminal_wealth=250, limit=5)

    assert top["rank"].tolist() == [1, 2, 3, 4, 5]
    assert top["trial"].tolist() == [13, 16, 11, 14, 12]
    assert top["total_profit"].tolist() == [200, 180, 160, 140, 110]
    assert top["dca_difference"].tolist() == [50, 30, 10, -10, -40]
    assert top["beats_dca"].tolist() == [True, True, True, False, False]


def test_top_results_support_fewer_than_five_trials() -> None:
    results = pd.DataFrame(
        {
            "trial": [1, 2],
            "terminal_wealth": [90, 80],
            "total_contributions": [50, 50],
        }
    )

    top = _rank_top_results(results, dca_terminal_wealth=100)

    assert len(top) == 2
    assert top["total_profit"].tolist() == [40, 30]
    assert not top["beats_dca"].any()


def test_empty_top_results_render_a_clear_state() -> None:
    app = AppTest.from_string(
        """
from types import SimpleNamespace
import pandas as pd
from stock_analyzer.dashboard import _render_top_results

dca = SimpleNamespace(metrics={"terminal_wealth": 100.0})
_render_top_results(pd.DataFrame(), dca, 0)
"""
    ).run(timeout=20)

    assert not app.exception
    assert any("No strategy results" in message.value for message in app.info)


def test_plot_sample_is_hard_capped_even_when_every_result_is_pareto() -> None:
    results = pd.DataFrame(
        {
            "trial": range(100),
            "is_pareto": [True] * 100,
            "terminal_wealth": range(100),
        }
    )

    sampled = _sample_plot_results(results, limit=20)

    assert len(sampled) == 20
    assert sampled["is_pareto"].all()


def test_large_persistence_sample_is_bounded_and_keeps_objective_extremes() -> None:
    results = pd.DataFrame(
        {
            "trial": range(100),
            "terminal_wealth": range(100),
            "max_drawdown": [value / 100 for value in reversed(range(100))],
            "capital_deployment": [value / 100 for value in range(100)],
            "is_pareto": [value % 2 == 0 for value in range(100)],
        }
    )

    persisted = _results_for_persistence(results, limit=20)

    assert len(persisted) == 20
    assert results["terminal_wealth"].idxmax() in persisted.index
    assert results["max_drawdown"].idxmin() in persisted.index
    assert results["capital_deployment"].idxmax() in persisted.index


def test_inspection_choices_are_bounded_for_an_all_pareto_frontier() -> None:
    results = pd.DataFrame(
        {
            "trial": range(1_000),
            "terminal_wealth": range(1_000),
            "max_drawdown": [value / 1_000 for value in range(1_000)],
            "capital_deployment": [value / 1_000 for value in reversed(range(1_000))],
            "is_pareto": [True] * 1_000,
        }
    )
    top = results.nlargest(5, "terminal_wealth")

    choices = _inspection_trials(results, top, limit=50)

    assert len(choices) <= 50
    assert set(top["trial"]).issubset(choices)
