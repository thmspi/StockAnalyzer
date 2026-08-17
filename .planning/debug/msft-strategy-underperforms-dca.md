---
status: diagnosed
trigger: "MSFT optimized strategy materially underperforms DCA when sell_fraction is zero"
created: 2026-08-17
updated: 2026-08-17T18:48:00+02:00
---

## Symptoms

DATA_START
- Expected behavior: Explain the selected strategy's result relative to normal DCA using controlled comparisons and the saved/latest MSFT run.
- Actual behavior: With sell_fraction manually set to 0, selected strategy terminal wealth is $339,517 versus DCA about $2.825M; XIRR is 3.56%, max drawdown 56.75%, and average reserve 65.66%.
- Constraint: Do not change code unless a concrete bug is reproduced.
DATA_END

## Current Focus

- hypothesis: Confirmed: run 2's constrained search forces immediate profit-taking and excludes no-sale/DCA points; the $339,517 card is the selected optimizer row, whereas a submitted zero-sale manual scenario reaches about $2.823M.
- test: Complete. Exact saved-run replay, one-variable comparisons, cash-flow reconciliation, scalar/vector agreement, UI flow inspection, and full test suite all support the same mechanism.
- expecting: Satisfied. No performance-calculation defect was reproduced.
- next_action: Return the root-cause report; no source change is warranted for the reported performance issue.
- reasoning_checkpoint:
- tdd_checkpoint:

## Evidence

- timestamp: 2026-08-17T18:33:11+02:00
  checked: Knowledge-base availability and repository inventory.
  found: No `.planning/debug/knowledge-base.md` exists. The tracked tree contains no saved MSFT export, but `.data/stock_analyzer.db` exists with two MSFT optimization runs; latest run 2 was saved at 2026-08-17T18:24:25+02:00 and contains about 6.9 MB of results.
  implication: The latest run is reproducible from local SQLite rather than inferred from the screenshot.

- timestamp: 2026-08-17T18:33:11+02:00
  checked: Complete scalar simulation, vectorized optimizer, models, persistence, and relevant tests.
  found: Each month always adds the contribution to cash, then buys `monthly_contribution * base_invest_fraction`, reduced further only on the monthly-increase signal or increased on an annual drawdown. The buy is capped by current cash but never targets accumulated reserve except through `decrease_extra`. Selling is independent and occurs first; `sell_fraction=0` makes sale quantity zero but leaves all buy sizing unchanged. DCA is a separate parameter point with base fraction 1, no reductions/extras, and an unreachable sell threshold.
  implication: The leading semantic explanation is testable: zero selling is not DCA because deployment remains governed by base fraction and increase reduction. Scalar and vectorized paths visibly implement the same equations, but run-level comparison is still needed to rule out a numeric mismatch.

- timestamp: 2026-08-17T18:36:00+02:00
  checked: Latest saved MSFT run configuration and Pareto rows.
  found: Run 2 covers 2007-01-01 through 2026-08-17 with $1,000 monthly contributions, zero initial reserve, 5 bps slippage, 10,000 trials, and seed 42. Its search space fixes `sell_profit_threshold` at exactly 0 while sampling `sell_fraction` from 0.10 to 1.00. The top-wealth Pareto row is trial 2655 and exactly matches the reported metrics: $339,516.66 wealth, 3.56% XIRR, 56.75% drawdown, and 65.66% average reserve. Crucially, that persisted row has `sell_fraction=0.100543`, not zero.
  implication: The reported metric card is definitively the selected optimizer result. A true manual zero-sale result cannot have been persisted in that row; the manual form requires pressing “Recalculate manual scenario,” and its result renders in a separate section below the selected result.

- timestamp: 2026-08-17T18:41:00+02:00
  checked: Scalar replay of trial 2655 against all 5,210 cached Tiingo MSFT observations and controlled one-variable variants.
  found: The scalar replay exactly matches the optimizer row at $339,516.66, 3.56% XIRR, 56.75% drawdown, and 65.66% average reserve. Changing only `sell_fraction` from 0.100543 to 0 produces $2,823,140.45, 21.64% XIRR, and 0.13% average reserve. Changing only `sell_profit_threshold` from 0 to 10,000 gives the identical $2,823,140.45. DCA produces $2,825,320.28; setting sell=0, base fraction=1, and increase reduction=0 also produces exactly $2,825,320.28.
  implication: Selling, not buy gating, explains virtually the entire $2.486M gap. A real zero-sale recomputation is only $2,179.83 below DCA, and buy-control differences explain that small remainder.

- timestamp: 2026-08-17T18:41:00+02:00
  checked: Trial 2655 trade and cash-flow totals.
  found: Across 236 contributions ($236,000), trial 2655 executes 191 nonzero sales totaling $530,912.14 and buys totaling $467,362.03, ending with $299,550.11 cash and only 80.68 shares. The identity $236,000 contributions + $530,912 sales - $467,362 buys = $299,550 cash holds apart from rounding.
  implication: The high reserve is mechanically accounted for: repeated sales recycle more than twice the contributed capital into cash, but monthly buy targets are based on the $1,000 contribution rather than total cash/portfolio value, so sale proceeds accumulate instead of being promptly reinvested.

- timestamp: 2026-08-17T18:45:00+02:00
  checked: All 10,000 saved rows and the configured/default search semantics.
  found: Trial 2655 is the maximum-wealth row in the entire saved search, not just the displayed Pareto subset. Every saved row is constrained to `sell_profit_threshold=0` and `sell_fraction>=0.10`; the lowest average reserve anywhere in the run is 65.66%. The model default search range is threshold 5%-200% and sale fraction 10%-100%, while DCA uses an unreachable 1,000,000% threshold and therefore is not a possible random-search point. The Pareto calculation compares only sampled rows and does not inject DCA.
  implication: “Optimized” means best within the user-constrained forced-sale search space. It does not guarantee beating DCA, and this run could not even test the no-sale policy that succeeds in the controlled replay.

- timestamp: 2026-08-17T18:45:00+02:00
  checked: Focused engine and optimizer tests.
  found: All 9 relevant tests pass, including exact scalar/vector metric agreement. The command is nonzero only because running a partial suite leaves repository-wide coverage at 57.25%, below the global 80% gate.
  implication: No scalar/vector calculation mismatch was reproduced. A full-suite run is needed only to clear the repository coverage wrapper.

- timestamp: 2026-08-17T18:48:00+02:00
  checked: Complete dashboard selected/manual rendering flow and full repository test suite.
  found: The Overview tab always renders the selected optimizer row. The Manual scenario tab requires “Recalculate scenario” before it stores and renders a separate result below the form. The UI explicitly says a 0% profit requirement causes immediate sales and that position sold per signal must be 0% to disable selling. All 29 tests pass with 86.98% coverage.
  implication: The visible $339,517 overview metric remains expected after merely editing a manual field; the zero-sale result must be read from the separately rendered manual scenario after submission. The implementation is internally consistent and regression checks are green.

- timestamp: 2026-08-17T18:48:00+02:00
  checked: Trade log behavior when `sell_fraction=0`.
  found: The scalar simulator appends zero-share, zero-gross “sell” rows whenever the profit condition is true, even though portfolio values match the genuine no-sale threshold case exactly.
  implication: This is a separate, reproducible trade-log presentation defect, not a cause of the performance discrepancy. No source change was made because this session is diagnose-only and the reported metric calculation is correct.

## Eliminated

- hypothesis: With `sell_fraction=0`, buy gating alone leaves about 65.66% in reserve and causes the $339,517 terminal result.
  evidence: A controlled scalar replay with only `sell_fraction=0` yields $2,823,140 and 0.13% average reserve. The $339,517 persisted row has `sell_fraction=0.100543`, not zero.
  timestamp: 2026-08-17T18:41:00+02:00

## Resolution

- root_cause: Run 2 was configured with `sell_profit_threshold=[0,0]` and `sell_fraction=[0.10,1.00]`, so every sampled strategy had to sell at least 10% of any position whenever the prior close was at or above average cost. Trial 2655, the best-wealth row in that constrained search, repeatedly sold $530,912 against only $236,000 of contributions. Because subsequent buys are sized from the $1,000 monthly contribution rather than accumulated cash, $299,550 of proceeds remained in reserve, producing the $339,517 terminal wealth. That metric belongs to the selected optimizer row (`sell_fraction=0.100543`), not to a recalculated manual zero-sale scenario. DCA/no-sale was outside the saved search space and is not injected into Pareto selection.
- fix: No source fix required for the reported performance. Recalculate the Manual scenario with `sell_fraction=0`, or include 0 in the sale-fraction search range / raise the profit threshold, then read the manual result rather than the Overview card. Separately, zero-quantity sell rows could be suppressed in a future trade-log cleanup.
- verification: Exact scalar replay matched saved trial 2655. Changing only `sell_fraction` to 0 (or only making the sell threshold unreachable) raised terminal wealth to $2,823,140 with 0.13% average reserve; DCA was $2,825,320. Setting sell=0, base=1, and increase reduction=0 matched DCA exactly. Cash-flow totals reconcile, scalar/vector agreement tests pass, and the full suite passes 29 tests at 86.98% coverage.
- files_changed: []
