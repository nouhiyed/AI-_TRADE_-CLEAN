# V3 root-cause research audit (research only)

## Scope and safety

This audit does not change production strategy rules, the trailing-stop policy, the DEMO ledger, or LIVE permissions. Its first task is to make the historical evaluation match the actual shared DEMO account. No filter or new signal is approved by this document.

## Confirmed implementation gaps

1. **Confidence is not calibrated.** `FuturesAgent` assigns 75.0 to every successful V3 plan and 0.0 to every rejected plan; `SpotAgent` does the same. The default Autopilot minimum is 60.0, so the confidence gate does not rank successful setups by expected quality.
2. **Runtime learning is observational, not adaptive.** `LearningEngine` requires 150 completed Standard trades and `random_baseline_compared` remains false. `evaluate()` therefore returns without disabling or adapting a setup. This is safer than unvalidated auto-learning, but it is not a functioning predictive learner.
3. **Execution parity differs between scripts.** The production WebSocket entry gate permits a maximum drift of 0.30 ATR (or 0.02% of planned price, whichever is larger). The base `scripts/backtest_v3_2y.py` validator uses 0.10 ATR. The later research diagnostics explicitly override the validator to 0.30 ATR. Historical workflows must use one shared canonical validator.
4. **The advertised market universe is overstated.** The README says 250 symbols per market, but `BinanceMarketData.fetch_top_symbols` clamps the limit to 30, and both current scan paths request 30.
5. **Nominal target RR is not realized exit RR.** V3 calculates a take-profit level to validate a nominal net-RR threshold, while the production trailing policy suppresses fixed take-profit execution and does not enforce a time exit. The realized reward distribution is therefore determined by trailing exits, not the nominal target multiple.
6. **Prior performance is not portfolio performance.** Existing historical results replay each symbol independently. They do not enforce the live account's concurrent-position limit, reserved-risk ceiling, daily loss stop, per-symbol cooldown, or shared margin. The new research workflow applies these controls after generating the individual symbol trade paths.
7. **Drawdown reporting must use the account event sequence.** The causal-filter replay sorts pooled independent-symbol trades by entry time before calling a sequential equity-curve summary. In the current 36-trade OOS sample, the preliminary shared-account reconstruction found no overlapping closed positions, so entry and exit order coincided and the reported R drawdown was unchanged. This is not guaranteed in wider universes or future windows; the new shared-account replay realizes P&L by exit timestamp and enforces account occupancy.
8. **Scalping costs are structurally material.** The current V3 assumptions are 5 bps fee + 5 bps adverse slippage per side for Futures (about 20 bps round trip) and 10 bps fee + 5 bps slippage per side for Spot (about 30 bps round trip), before any additional market impact. A 5-minute signal must demonstrate edge after these costs, not merely predict direction.

## What competitor projects contribute

- **Freqtrade:** its official lookahead-analysis perturbs strategy evaluation and compares indicator values and signal locations to expose future-data leakage. This is a validation pattern worth adopting before trusting any model or filter.
- **Jesse:** it separates raw signal significance testing from full-strategy Monte Carlo. The former tests whether entry timing contains information; the latter tests whether the completed equity curve is robust to alternative trade orders and candle paths.
- **Hummingbot:** its position executor formalizes stop-loss, take-profit, time-limit, and trailing barriers as a position lifecycle. We should test whether a time barrier improves a scalping strategy, but must not change the current exit policy without independent OOS evidence.
- **OctoBot AI Hedge Fund:** its own README labels the multi-agent hedge-fund repository work in progress and not production-ready. Its role separation is a design reference, not proof that LLM agents create trading edge.
- **CryptoTradingAgents / CryptoAgents:** these projects provide useful analyst, researcher, trader-planning, and risk-debate orchestration patterns. The inspected trader/risk nodes return LLM-generated plans or text decisions; the reviewed README does not provide a reproducible, cost-aware portfolio OOS result. They are research/reporting architectures, not evidence that adding more LLM agents fixes negative expectancy.

## External empirical evidence

- A June 2026 cryptocurrency microstructure study using more than three million minute observations reported weak short-horizon information content and found that no tested strategy survived standard exchange fees after leakage controls. This supports treating costs as a first-order hurdle, not a small backtest adjustment: https://www.frontiersin.org/journals/blockchain/articles/10.3389/fbloc.2026.1811716/full
- A May 2026 BTC walk-forward study found that naive sign-based forecasts failed after transaction costs, while cost-aware thresholds restored profitability only in selected configurations: https://papers.ssrn.com/sol3/Delivery.cfm/6795938.pdf?abstractid=6795938
- The Probability of Backtest Overfitting framework (CSCV/PBO) and Deflated Sharpe Ratio address the selection bias created by trying many variants and reporting only the best one: https://escholarship.org/uc/item/4w1110bb and https://doi.org/10.3905/jpm.2014.40.5.094

## Research sequence

1. Establish portfolio-level OOS performance using the real DEMO account constraints and the production 0.30-ATR entry-drift rule.
2. Validate entry timing independently with a detrended next-bar test and bootstrap confidence intervals; do not confuse a significant next-bar signal with a profitable full strategy.
3. Run trade-order and candle-path Monte Carlo after a portfolio replay, preserving time-series dependence where possible.
4. Segment outcomes by symbol, setup, direction, volatility regime, and market trend without selecting thresholds on the held-out OOS period.
5. Test time exits, alternative trailing behavior, and any learned ranking as isolated, pre-registered hypotheses with untouched validation data.
6. Only consider production adoption after portfolio-level OOS improvement, sufficient sample size, realistic costs, and a separate forward DEMO observation period.

## Known limitations of the first portfolio replay

The first portfolio replay uses independent per-symbol price paths and then enforces shared account constraints. It does not yet model cross-symbol correlation limits, market impact from multiple simultaneous orders, tick-level fill sequencing, or exchange maintenance-margin/liquidation. Results are research evidence, not a promise of profitability.
