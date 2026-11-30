# Sweep & Reclaim execution-parity replay

Research-only test of the Sweep & Reclaim hypothesis after the flow-screening study.

- Signal: closed 5m sweep of prior 20-bar high/low, close back inside the range, and 3-bar signed taker-buy quote-flow proxy beyond +/-0.10.
- Entry: next 5m candle open.
- Validation: production DEMO 0.30 ATR drift allowance and net RR >= 1.5 after costs.
- Stop and exits: V3 initial 1.15 ATR stop, +1R trailing activation, existing ATR(14)*1.5 / five-candle structure trailing stop.
- Costs: existing V3 Futures fee and adverse-slippage assumptions.
- Portfolio: shared DEMO risk, margin, concurrency, daily loss and 30-minute symbol cooldown profiles.

The flow proxy is not order-book OFI. The replay retains the known independent-symbol-path limitation and does not model cross-symbol correlation, market impact, tick sequencing, or maintenance-margin liquidation. Open-at-end positions are marked to market. No production strategy, risk, trailing, DEMO ledger, or LIVE code is changed.

The OOS period begins 2025-11-16 UTC; the preceding candles are warmup only. Results must be interpreted as historical evidence, not a forecast.
