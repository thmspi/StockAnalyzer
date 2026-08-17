---
status: resolved
trigger: "MSFT does not work: ticker search, loading, and validation all fail"
created: 2026-08-17
updated: 2026-08-17T18:22:42+02:00
---

## Symptoms

- Expected behavior: Searching for or entering `MSFT` validates the ticker and loads its historical prices from Tiingo.
- Actual behavior: Ticker search, load, and validation do not work for `MSFT`.
- Error messages: None supplied yet; reproduce from the application and tests.
- Timeline: Unknown.
- Reproduction: Enter or search `MSFT`, then validate or load the ticker.

## Current Focus

- hypothesis: Resolved: an accidental second '=' in the TIINGO_API_TOKEN assignment prepended '=' to the credential; the configuration and defensive handling are fixed.
- test: Complete; the user supplied a dashboard screenshot showing loaded MSFT optimization results.
- expecting: Satisfied; MSFT search/history data loaded in the real interactive workflow.
- next_action: Archive the resolved session and commit the scoped fix and debug records.
- reasoning_checkpoint:
- tdd_checkpoint:

## Evidence

- timestamp: 2026-08-17T00:01:00+02:00
  checked: Repository inventory and text search for Tiingo, ticker, symbol, and MSFT.
  found: The dashboard search calls provider.search(), history calls MarketDataService.history() then provider.fetch_daily(), and no separate ticker-validation implementation was found. Existing Tiingo tests cover AAPL only. The worktree has no tracked source edits; only .planning is untracked.
  implication: Search and load converge on TiingoProvider, while the reported validation failure is likely perceived through those same provider operations. Provider behavior is the first boundary to inspect and reproduce.

- timestamp: 2026-08-17T00:03:00+02:00
  checked: TiingoProvider, MarketDataService, provider tests, app smoke tests, project configuration, and README.
  found: Tiingo tests mock only AAPL and assume search records contain isActive=true and assetType=Stock. History transforms Tiingo adjusted fields and the cache only stores normalized OHLCV. No MSFT regression test or live integration test exists.
  implication: The current suite cannot reproduce an MSFT-specific live response or schema mismatch; baseline tests and a safe live probe are required before selecting a hypothesis.

- timestamp: 2026-08-17T00:05:00+02:00
  checked: Complete dashboard initialization, configured credential presence, and narrow provider/app tests.
  found: Dashboard calls load_dotenv(), selects Tiingo when it is the only configured credential, and the local .env contains a non-empty 41-character Tiingo token. All 9 narrow tests pass; the command exits nonzero only because running a subset triggers the repository-wide 80% coverage threshold.
  implication: Missing credentials and deterministic mocked-provider failures are not the cause. The live Tiingo boundary is the next discriminating test.

- timestamp: 2026-08-17T00:07:00+02:00
  checked: Live TiingoProvider.search("MSFT") with the configured .env token and retries disabled.
  found: Tiingo immediately returned DataProviderError: "Invalid token." before search results or history parsing could occur.
  implication: The failure is at authentication, upstream of all ticker-specific logic. A comparison symbol and token-format metadata will distinguish an invalid credential from an MSFT-specific defect.

- timestamp: 2026-08-17T00:08:00+02:00
  checked: Live Tiingo search comparison for AAPL and MSFT plus non-secret credential metadata.
  found: Both AAPL and MSFT return the identical "Invalid token." error. The loaded token is 41 characters: 40 alphanumeric characters, one punctuation character, and no whitespace.
  implication: The issue is definitively credential-wide, not MSFT-specific. The anomalous punctuation character is a strong candidate for a copy/paste formatting defect.

- timestamp: 2026-08-17T00:10:00+02:00
  checked: Location of the only non-alphanumeric token character and live searches after removing only that boundary character in memory.
  found: The character is '=' (code point 61) at index 0. With only that leading '=' removed, live Tiingo searches for both AAPL and MSFT succeed and return their expected symbols.
  implication: The .env line has an accidental second assignment equals. This experimentally confirms the authentication mechanism and rules out ticker-specific search behavior.

- timestamp: 2026-08-17T00:11:00+02:00
  checked: Live MSFT fetch_daily for 2024-01-02 through 2024-01-10 using the one-character-corrected credential in memory.
  found: Tiingo returned 7 rows, and TiingoProvider normalized them successfully from 2024-01-02 through 2024-01-10 with all expected columns.
  implication: Search and history both work for MSFT once authentication is corrected. The root cause is fully confirmed and downstream provider/cache hypotheses are eliminated.

- timestamp: 2026-08-17T00:13:00+02:00
  checked: Applied fix and regression coverage.
  found: Removed only the accidental second '=' from the local TIINGO_API_TOKEN assignment. Added a mocked MSFT regression exercising Tiingo search, authentication header, history endpoint, and adjusted-close normalization.
  implication: The runtime credential is corrected and the originally reported ticker now has explicit automated provider coverage.

- timestamp: 2026-08-17T00:14:00+02:00
  checked: Focused regression, credential metadata after the edit, live MSFT search/history through the normal load_dotenv path, and Ruff on the changed test.
  found: The regression passes; the loaded token is now 40 alphanumeric characters; live search returns MSFT matches; live history returns 7 normalized rows for 2024-01-02 through 2024-01-10; Ruff passes.
  implication: The original issue is self-verified at both the automated and live integration levels. Full-suite regression verification remains.

- timestamp: 2026-08-17T00:15:00+02:00
  checked: Complete repository tests, lint, and type checking.
  found: All 26 tests pass with 86.92% coverage; Ruff reports no issues; mypy reports no issues in 6 source files.
  implication: No adjacent automated regression was introduced. Independent code review and final secret-safety inspection remain.

- timestamp: 2026-08-17T00:16:00+02:00
  checked: Independent code review and final diff/ignore inspection.
  found: No secret exposure or high-severity issue. Reviewer identified one medium test-quality issue: the mocked MSFT happy-path test bypasses dotenv and would pass before the configuration fix. .env is confirmed ignored and absent from git diff.
  implication: Replace the redundant test with a faithful double-equals dotenv reproduction and validate malformed credentials before calling Tiingo.

- timestamp: 2026-08-17T00:18:00+02:00
  checked: Root-cause-specific provider and Streamlit regressions after addressing review.
  found: The dotenv test reproduces TIINGO_API_TOKEN==secret as a value beginning with '=' and confirms TiingoProvider rejects it with single-equals guidance. The dashboard test confirms the error is rendered without an app exception. Both focused tests pass; Ruff and mypy pass.
  implication: Automated coverage now guards the actual configuration failure rather than merely exercising an MSFT happy path.

- timestamp: 2026-08-17T00:19:00+02:00
  checked: Full post-review test suite, live MSFT search/history with ordinary load_dotenv, and git whitespace validation.
  found: All 27 tests pass with 86.98% coverage; live MSFT search succeeds and live history returns 7 normalized rows for the test range; git diff --check passes.
  implication: The exact original workflow and adjacent automated behavior are verified after the final implementation changes.

- timestamp: 2026-08-17T00:20:00+02:00
  checked: Independent re-review of the revised provider validation, dashboard handling, tests, and secret safety.
  found: Reviewer reported no critical, high, medium, or low findings and approved the changes. The real .env remains ignored and no credential appears in the diff.
  implication: Self-verification is complete; only human confirmation of the interactive dashboard workflow remains before resolution/archive.

- timestamp: 2026-08-17T18:22:42+02:00
  checked: Human verification in the real Streamlit dashboard.
  found: The user supplied a screenshot showing loaded MSFT optimization results and asked about the strategy output, visually confirming that ticker search and historical-data loading succeeded.
  implication: The original end-to-end MSFT loading failure is resolved in the user's interactive workflow; the separate strategy-performance question does not invalidate this fix.

## Eliminated

- hypothesis: The dashboard fails because TIINGO_API_TOKEN is absent or Tiingo is not selected.
  evidence: .env exists with a non-empty token, main() loads it, and Tiingo is automatically selected when no Twelve Data key is configured.
  timestamp: 2026-08-17T00:05:00+02:00

- hypothesis: MSFT-specific search filtering, history normalization, or cache handling causes the failure.
  evidence: AAPL and MSFT fail identically with the configured token, while both searches succeed when only the token's leading '=' is removed, before any ticker-specific parsing or cache logic changes.
  timestamp: 2026-08-17T00:10:00+02:00

## Resolution

- root_cause: The local .env assigns TIINGO_API_TOKEN with two equals signs. python-dotenv treats the second '=' as part of the credential, producing a 41-character value that begins with '='. Tiingo rejects that malformed credential as "Invalid token." for every ticker, so MSFT search, validation, and history all fail before ticker-specific code runs.
- fix: Corrected TIINGO_API_TOKEN==... to TIINGO_API_TOKEN=... in the local .env file; added fail-fast validation for accidental leading '=' credentials; made dashboard search render provider-construction errors safely; added provider and Streamlit regressions reproducing the double-equals dotenv assignment.
- verification: Focused provider and dashboard regressions pass; full suite passes (27 tests, 86.98% coverage); Ruff and mypy pass; live MSFT search and 2024-01-02..2024-01-10 history both succeed using the corrected .env credential; git diff --check passes; the user supplied a dashboard screenshot confirming MSFT optimization results load in the real interactive workflow.
- files_changed: [.env, src/stock_analyzer/provider.py, src/stock_analyzer/dashboard.py, tests/test_provider.py, tests/test_app.py]
