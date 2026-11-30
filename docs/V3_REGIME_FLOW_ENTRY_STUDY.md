# V3 Regime + Flow Entry Study (research-only)

This branch adds a screening study; it does not modify production strategy, risk,
trailing stop, or live execution.

## Hypotheses (closed 5m bars only)
- **Trend breakout**: 20-bar prior extreme breakout, aligned EMA50/EMA200 trend, and 3-bar signed taker-flow confirmation (> 0.10 magnitude).
- **Sweep/reclaim**: sweep of prior 20-bar range extreme and close back inside; signed flow confirmation. It is deliberately regime-agnostic in this first screen.
- **Flow + trend baseline**: EMA20/EMA50 alignment and signed 3-bar flow.

Signed taker flow is approximated from Binance kline fields as
(2*taker_buy_quote - quote_volume)/quote_volume. This is a trade-flow proxy, not
order-book OFI.

The script reports forward close-to-close returns in ATR units at 3/6/12 bars.
These are **screening labels, not realized strategy returns**: no stop/target
simulation, portfolio constraints, fees, slippage or entry-validator modeling.
The overlapping labels are dependent. Results must not be treated as proof,
p-values, or profitability, and the screen is not an optimization exercise.

## Run
```bash
python scripts/v3_regime_flow_entry_study.py --refresh
```
It downloads public Binance Vision 5m Futures klines preserving quote volume,
trade count and taker-buy quote, and writes events/summary CSV files.

## Required follow-up before any strategy adoption
1. Chronological walk-forward with locked final holdout and overlapping-label purging/embargo.
2. Compare against existing V3 signals on identical time/symbol observations.
3. Replay entry at next-bar open, fees/slippage, drift gate, existing trailing exits, and shared-account RiskManager.
4. Cluster-aware uncertainty estimates and multiple-testing correction.
5. Future DEMO validation. No change to production rules from this screen alone.
