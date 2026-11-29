# Shared-account portfolio replay: findings (2026-11-29)

## Result

Run: [GitHub Actions 46264303300](https://github.com/nouhiyed/AI-_TRADE_-CLEAN/actions/runs/46264303300)

- OOS: 2025-11-16 through 2026-11-29 UTC; 8 Futures symbols; 36 independent-path candidate trades.
- Production-aligned shared-account replay accepted 35 trades; one candidate rejected by symbol cooldown. The account never exceeded one simultaneous open position in this sample, so concurrency, aggregate risk, daily-loss and margin ceilings did not bind.
- $1,000 initial balance; $904.12 ending balance; realized return -9.588%; realized maximum drawdown 10.0725%.
- 14 winners / 21 losers among 35 accepted; win rate 40%; profit factor 0.2027; total R -23.4869.
- No-cooldown scenario accepted all 36 and performed worse: -10.1518% return, PF 0.1926.
- 1/2/3/5 slots and reversed tie-break produced identical outcome because no overlapping positions/capacity conflict occurred. These are sensitivity checks, not independent evidence.

## Breakdown of accepted trade paths

| Setup / direction | Trades | Wins | Sum net R |
|---|---:|---:|---:|
| BREAKOUT LONG | 3 | 0 | -5.0323 |
| BREAKOUT SHORT | 7 | 4 | -1.5162 |
| PULLBACK LONG | 2 | 0 | -2.7985 |
| PULLBACK SHORT | 3 | 2 | -1.2625 |
| RANGE LONG | 9 | 4 | -4.6117 |
| RANGE SHORT | 11 | 4 | -8.2658 |

Symbol summaries (accepted sample only): BTC 1 trade +0.1038R; ADA 5 trades -1.3227R; XRP 5 trades -1.3852R; ETH 2 trades -0.3719R; BNB 3 trades -3.3675R; DOGE 5 trades -5.3592R; LINK 7 trades -4.9664R; SOL 7 trades -6.8176R. Very small counts per symbol; do not turn this into a symbol blacklist.

## Interpretation

The account-level constraints were not the source of the observed negative expectancy: in this particular sample only one candidate was blocked by cooldown and no concurrent positions were present. The loss is dominated by the individual V3 trade paths before portfolio contention can materially alter them. Long BREAKOUT and LONG PULLBACK groups are concerning but their samples (3 and 2) are too small to disable a setup. RANGE SHORT contributes the largest absolute R loss among the six groups (11 trades), but it is not a sufficient basis for a rule change.

No filter, setup, symbol, direction, trailing rule or risk control is approved for production based on these subgroup results.

## Next research gates

1. Expand the replay universe and time range, but retain the same fixed OOS split and account rules.
2. Run a causal entry-information test: feature snapshots at signal time only; forward returns across multiple horizons; include fees/slippage; report sample counts, uncertainty and null comparisons.
3. Prevent leakage: features must be computed from data available at the signal timestamp; signal must be generated on a closed candle; entry fills must use the subsequent candle/production validation.
4. Evaluate any candidate ranking/filter only with chronological walk-forward folds and a final untouched holdout. Avoid optimizing threshold cutoffs on the OOS sample.
5. Keep exit/trailing behavior frozen until a separate pre-registered exit hypothesis is tested.

## Limitations

Independent per-symbol paths combined with a shared-account gate are still not a full joint market simulation. No cross-symbol correlation, tick-level fill sequencing, market impact, funding or maintenance-margin/liquidation model is represented. Subgroup statistics are exploratory and are not proof of future performance.
