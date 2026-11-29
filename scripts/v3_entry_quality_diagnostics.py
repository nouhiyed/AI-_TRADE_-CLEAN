#!/usr/bin/env python3
"""V3 entry-quality diagnostics. Observational only: never changes live strategy rules.

Replays the existing V3 entry engine with DEMO-aligned entry validation and
retained trailing exits. Captures successful candidate features, links them to
realized trades, and reports IS-derived feature buckets separately on OOS.
"""
from __future__ import annotations
import json
from collections import Counter
from pathlib import Path
import sys
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_v3_2y as bt
from research_v3_demo_entry_alignment import demo_aligned_entry_is_valid
from core.scalping_v3 import FuturesScalpingStrategyV3

SPLIT = pd.Timestamp("2025-11-16T00:00:00Z")
FEATURES = ["adx_5m", "adx_15m", "rsi_5m", "volume_ratio",
            "body_atr", "close_location", "ema9_extension_atr",
            "atr_pct", "htf_ema_spread_pct"]

def feature_snapshot(data, plan, symbol):
    five, fifteen, hourly = data["5m"], data["15m"], data["1h"]
    v = FuturesScalpingStrategyV3.value
    shape = FuturesScalpingStrategyV3.candle_shape(five)
    atr = v(five, "ATR")
    close = v(five, "close")
    ema9 = v(five, "EMA_9")
    e21 = v(fifteen, "EMA_21")
    e50 = v(fifteen, "EMA_50")
    return {
        "signal_time": pd.Timestamp(five["open_time"].iloc[-1]).isoformat(),
        "symbol": symbol,
        "setup": str(plan.get("setup", "")),
        "direction": str(plan.get("direction", "")),
        "adx_5m": v(five, "ADX"),
        "adx_15m": v(fifteen, "ADX"),
        "rsi_5m": v(five, "RSI"),
        "volume_ratio": FuturesScalpingStrategyV3.volume_ratio(five),
        "body_atr": abs(v(five, "close") - v(five, "open")) / atr if atr else None,
        "close_location": shape["close_location"] if shape else None,
        "ema9_extension_atr": ((close - ema9) / atr if plan.get("direction") == "LONG"
                               else (ema9 - close) / atr) if atr and ema9 is not None else None,
        "atr_pct": atr / close * 100 if atr and close else None,
        "htf_ema_spread_pct": (e21 / e50 - 1) * 100 if e21 and e50 else None,
    }

def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default=",".join(bt.SYMBOLS))
    ap.add_argument("--out", default="data/v3_entry_diagnostics")
    args = ap.parse_args()

    candidates, reasons = [], Counter()
    active_symbol = None
    original_analyze = FuturesScalpingStrategyV3.analyze
    original_validator = bt.entry_is_valid

    def observed_analyze(self, data, costs=None):
        result = original_analyze(self, data, costs)
        if result.get("success") is True:
            candidates.append(feature_snapshot(data, result, active_symbol))
        else:
            reasons[result.get("reason", "unknown")] += 1
        return result

    def validator(plan, direction, market, entry):
        return demo_aligned_entry_is_valid(plan, direction, market, entry)

    FuturesScalpingStrategyV3.analyze = observed_analyze
    bt.entry_is_valid = validator
    all_trades, metadata = [], []
    try:
        start_ms = int(pd.Timestamp(bt.START_UTC).timestamp() * 1000)
        end_ms = int(pd.Timestamp.now(tz="UTC").timestamp() * 1000)
        for symbol in [x.strip().upper() for x in args.symbols.split(",") if x.strip()]:
            active_symbol = symbol
            print(f"[V3 ENTRY DIAGNOSTICS] {symbol}", flush=True)
            raw = bt.fetch_5m("futures", symbol, start_ms, end_ms)
            trades, meta = bt.replay_symbol("futures", symbol, raw)
            all_trades.extend(trades)
            metadata.append(meta)
    finally:
        FuturesScalpingStrategyV3.analyze = original_analyze
        bt.entry_is_valid = original_validator

    # A replay can have at most one open position per symbol. Match each realized
    # trade to the signal on the immediately preceding closed 5m candle.
    by_signal = {(x["symbol"], pd.Timestamp(x["signal_time"]).isoformat()): x for x in candidates}
    linked = []
    for trade in all_trades:
        signal_time = (pd.Timestamp(trade["entry_time"]) - pd.Timedelta(minutes=5)).isoformat()
        feature = by_signal.get((trade["symbol"], signal_time))
        if feature:
            linked.append({**feature, **trade,
                           "period": "OOS" if pd.Timestamp(trade["entry_time"]) >= SPLIT else "IS"})

    frame = pd.DataFrame(linked)
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    frame.to_csv(out / "trade_features.csv", index=False)
    pd.DataFrame([{"reason": k, "count": v} for k, v in reasons.most_common()]).to_csv(
        out / "candidate_rejections.csv", index=False)

    summaries = []
    if not frame.empty:
        for period in ("IS", "OOS"):
            part = frame[frame.period == period]
            for setup, group in part.groupby("setup"):
                row = {"period": period, "setup": setup, **bt.summarize(group.to_dict("records"))}
                summaries.append(row)
        # Thresholds are learned only from IS. OOS buckets use those fixed cut points.
        ins = frame[frame.period == "IS"]
        oos = frame[frame.period == "OOS"]
        for feature in FEATURES:
            train = pd.to_numeric(ins[feature], errors="coerce").dropna()
            if len(train) < 20:
                continue
            cuts = sorted(set(float(train.quantile(q)) for q in (.25, .50, .75)))
            if len(cuts) < 2:
                continue
            for period, part in (("IS", ins), ("OOS", oos)):
                vals = pd.to_numeric(part[feature], errors="coerce")
                labels = pd.cut(vals, [-np.inf, *cuts, np.inf], include_lowest=True)
                for label, group in part.assign(bucket=labels).groupby("bucket", observed=False):
                    if len(group) < 5:
                        continue
                    summaries.append({
                        "period": period, "dimension": feature, "bucket": str(label),
                        **bt.summarize(group.to_dict("records")),
                    })
    pd.DataFrame(summaries).to_csv(out / "feature_bucket_summary.csv", index=False)
    report = {
        "purpose": "Observational diagnostics of V3 Futures entry quality; no strategy rule changed.",
        "data": {"symbols": args.symbols.split(","), "start": bt.START_UTC,
                 "oos_start": SPLIT.isoformat(), "candidate_plans": len(candidates),
                 "realized_trades": len(all_trades), "linked_trades": len(linked)},
        "entry_validation": "DEMO-aligned max(0.30*ATR, 0.02% planned price), net RR >= 1.5 after fees/slippage.",
        "exit_policy": "Existing initial stop and +1R activated ATR/structure trailing retained unchanged.",
        "features": FEATURES,
        "rejection_reasons": dict(reasons),
        "limitations": [
            "Feature buckets describe trades actually taken by the existing strategy; they are not counterfactual results for skipped trades.",
            "Do not select a filter from these tables alone. Any candidate filter must be replayed causally with position occupancy and then tested on untouched data.",
            "Per-symbol independent replay does not model shared-account concurrency or capital contention.",
        ],
    }
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps(report["data"], indent=2), flush=True)
    print("Saved diagnostics:", out, flush=True)

if __name__ == "__main__":
    main()
