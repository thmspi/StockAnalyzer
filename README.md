# Stock Analyzer

A local Streamlit dashboard for exploring monthly investment timing rules on a selected US stock. It searches Tiingo's adjusted daily history, runs a reproducible random parameter search, displays the Pareto frontier, compares results with fixed monthly DCA, and supports manual scenario tweaking. Twelve Data and CSV imports remain available as fallbacks.

This is an exploratory research tool, not investment advice or a validated forecast. Optimizing one stock over all visible history is particularly vulnerable to selection bias and overfitting.

## Quick start

1. Create a free Tiingo account and copy `.env.example` to `.env`.
2. Put your personal token in `TIINGO_API_TOKEN`. Keep it private.
3. Install and launch:

```bash
uv sync
uv run streamlit run app.py
```

The token is sent through Tiingo's `Authorization` header, stays server-side, and `.env` is excluded from Git. If `TWELVE_DATA_API_KEY` is also configured, the dashboard offers a provider selector with Tiingo as the default. A daily OHLC CSV can be uploaded when API history is unavailable. CSV files require `date` (or `datetime`), `open`, and `close`; `high`, `low`, and `volume` are optional.

## Workflow

1. Search for a US ticker or enter one manually.
2. Choose any analysis start date on or after `2007-01-01` and an end date.
3. Load dividend/split-adjusted daily history. The app silently requests roughly 400 earlier calendar days for signal warm-up and identifies Tiingo as the data source.
4. Configure the monthly contribution, costs, search method, trial budget, and parameter ranges.
5. Launch either a reproducible random search or the hybrid broad-plus-scoped search. Hybrid
   spends 60% of its budget across the full range and 40% refining diverse elite regions.
6. Compare the five strongest combinations with DCA, inspect the Pareto frontier, then manually
   edit a selected strategy.

The dashboard accepts up to 600,000 trials. On the reference MSFT history, 10,000 hybrid trials
take roughly six seconds on the development machine; actual runtime varies with hardware and the
selected history. Large charts display a hard-capped representative sample while rankings and
opt-in CSV downloads use the complete output. To control memory and database growth, runs above
10,000 trials persist a deterministic 10,000-row summary spanning the strongest wealth, drawdown,
deployment, and Pareto candidates; the complete result remains available in the active session.

Runs and cached price data are stored in `.data/stock_analyzer.db`. Provider-specific cache namespaces prevent Tiingo and Twelve Data observations from being mixed. Results and trade logs can also be exported as CSV.

## Strategy semantics

- Decisions occur monthly on the first trading session on or after the configured day (1–28).
- Signals use the previous close; orders execute at the current open with configurable slippage and commission.
- A 21-session positive return can reduce the base buy.
- A drawdown from the trailing 252-session high can increase the buy using accumulated reserve and overrides the increase rule.
- A gain over weighted average purchase cost triggers a partial sale. A same-cycle sale is executed before the buy.
- Cash cannot become negative; borrowing, shorting, taxes, reserve interest, and brokerage execution are out of scope.
- Dividends are represented through adjusted prices and therefore behave like automatic reinvestment.

The Pareto frontier maximizes terminal wealth and average capital deployment while minimizing contribution-adjusted maximum drawdown. XIRR, turnover, cash, positions, and profit are reported as supporting metrics.

## Development checks

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy src
uv run pytest
uv run bandit -q -r src
uv run pip-audit
```
