#!/usr/bin/env python3
"""Causal replay of pre-registered V3 entry filters; execution/trailing logic stays untouched."""
from __future__ import annotations
import json
from collections import defaultdict
from pathlib import Path
import sys
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_v3_2y as bt
from v3_entry_quality_diagnostics import feature_snapshot
from research_v3_demo_entry_alignment import demo_aligned_entry_is_valid
from core.scalping_v3 import FuturesScalpingStrategyV3

SPLIT = pd.Timestamp("2025-11-16T00:00:00Z")
SYMBOLS = bt.SYMBOLS

# These thresholds are fixed from first-year IS quartiles in the prior
# observational report. OOS is not used to choose or tune any threshold.
FILTERS = {
    "body_atr_le_0_251": lambda x: x["body_atr"] is not None and x["body_atr"] <= 0.251,
    "volume_ratio_le_1_121": lambda x: x["volume_ratio"] is not None and x["volume_ratio"] <= 1.121,
    "rsi_5m_ge_68_054": lambda x: x["rsi_5m"] is not None and x["rsi_5m"] >= 68.054,
    "adx_5m_ge_32_492": lambda x: x["adx_5m"] is not None and x["adx_5m"] >= 32.492,
    "htf_spread_0_208_to_0_552": lambda x: x["htf_ema_spread_pct"] is not None and 0.208 < x["htf_ema_spread_pct"] <= 0.552,
}

def stats(rows):
    return bt.summarize(rows)

def main():
    import argparse
    ap=argparse.ArgumentParser()
    ap.add_argument("--symbols",default=",".join(SYMBOLS))
    ap.add_argument("--out",default="data/v3_causal_filter_replay")
    args=ap.parse_args()
    symbols=[s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    # Thresholds are frozen from IS; replay OOS plus four warm-up days only.
    bt.START_UTC="2025-11-12T00:00:00+00:00"
    start_ms=int(pd.Timestamp(bt.START_UTC).timestamp()*1000)
    end_ms=int(pd.Timestamp.now(tz="UTC").timestamp()*1000)

    original_analyze=FuturesScalpingStrategyV3.analyze
    original_build=bt.build_indicators
    original_validator=bt.entry_is_valid
    active_symbol=None
    cached_indicators=None
    rows=[]
    veto_counts=defaultdict(int)
    meta_rows=[]

    def cached_build(raw, market):
        # The same completed-candle indicator frames are reused for each
        # scenario; replay state/position occupancy is reset on every run.
        return tuple(x.copy() if x is not None else None for x in cached_indicators)

    def run_scenario(name, predicate):
        nonlocal active_symbol
        scenario=[]
        def filtered_analyze(self,data,costs=None):
            plan=original_analyze(self,data,costs)
            if plan.get("success") is True and predicate is not None:
                features=feature_snapshot(data,plan,active_symbol)
                if not predicate(features):
                    veto_counts[name]+=1
                    return {**plan,"success":False,"reason":"research_filter:"+name}
            return plan
        FuturesScalpingStrategyV3.analyze=filtered_analyze
        try:
            for symbol in symbols:
                active_symbol=symbol
                raw=bt.fetch_5m("futures",symbol,start_ms,end_ms)
                trades,meta=bt.replay_symbol("futures",symbol,raw)
                scenario.extend(trades)
                if name=="baseline":
                    meta_rows.append(meta)
        finally:
            FuturesScalpingStrategyV3.analyze=original_analyze
        scenario.sort(key=lambda t:(t["entry_time"],t["symbol"]))
        for period,subset in (
            ("IS",[t for t in scenario if pd.Timestamp(t["entry_time"])<SPLIT]),
            ("OOS",[t for t in scenario if pd.Timestamp(t["entry_time"])>=SPLIT]),
            ("ALL",scenario),
        ):
            rows.append({"scenario":name,"period":period,**stats(subset)})
        return scenario

    all_results={}
    try:
        # Match the DEMO 0.30-ATR entry drift and net-RR validation used in PR #49.
        bt.entry_is_valid=demo_aligned_entry_is_valid
        for symbol in symbols:
            active_symbol=symbol
            raw=bt.fetch_5m("futures",symbol,start_ms,end_ms)
            cached_indicators=original_build(raw,"futures")
            bt.build_indicators=cached_build
            print(f"[CAUSAL REPLAY] {symbol}: cached indicators prepared",flush=True)
            # Run all scenarios for one symbol at a time to avoid retaining
            # multiple full indicator histories in memory.
            symbol_results={}
            for name,predicate in [("baseline",None),*FILTERS.items()]:
                def one_symbol_run():
                    def filtered_analyze(self,data,costs=None):
                        plan=original_analyze(self,data,costs)
                        if plan.get("success") is True and predicate is not None:
                            features=feature_snapshot(data,plan,active_symbol)
                            if not predicate(features):
                                veto_counts[name]+=1
                                return {**plan,"success":False,"reason":"research_filter:"+name}
                        return plan
                    FuturesScalpingStrategyV3.analyze=filtered_analyze
                    try:
                        trades,meta=bt.replay_symbol("futures",symbol,raw)
                        return trades,meta
                    finally:
                        FuturesScalpingStrategyV3.analyze=original_analyze
                trades,meta=one_symbol_run()
                symbol_results[name]=trades
                if name=="baseline": meta_rows.append(meta)
                print(f"  {name}: {len(trades)} trades",flush=True)
            for name,trades in symbol_results.items():
                all_results.setdefault(name,[]).extend(trades)
    finally:
        FuturesScalpingStrategyV3.analyze=original_analyze
        bt.build_indicators=original_build
        bt.entry_is_valid=original_validator

    # Summarize pooled per-symbol sequential replay (not shared-account portfolio).
    rows=[]
    for name,trades in all_results.items():
        trades.sort(key=lambda t:(t["entry_time"],t["symbol"]))
        for period,subset in (
            ("WARMUP",[t for t in trades if pd.Timestamp(t["entry_time"])<SPLIT]),
            ("OOS",[t for t in trades if pd.Timestamp(t["entry_time"])>=SPLIT]),
        ):
            rows.append({"scenario":name,"period":period,**stats(subset)})
    baseline_oos=next(x for x in rows if x["scenario"]=="baseline" and x["period"]=="OOS")
    for row in rows:
        base=baseline_oos if row["period"]=="OOS" else None
        if base and row["scenario"]!="baseline":
            row["delta_net_R_vs_baseline"]=round(row["net_R"]-base["net_R"],3)
            row["delta_trades_vs_baseline"]=row["trades"]-base["trades"]
        else:
            row["delta_net_R_vs_baseline"]=0.0 if row["scenario"]=="baseline" else None
            row["delta_trades_vs_baseline"]=0 if row["scenario"]=="baseline" else None

    out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(rows).to_csv(out/"scenario_summary.csv",index=False)
    for name,trades in all_results.items():
        pd.DataFrame(trades).to_csv(out/f"trades_{name}.csv",index=False)
    (out/"report.json").write_text(json.dumps({
        "purpose":"Causal replay of fixed entry-filter hypotheses; no live strategy changes.",
        "symbols":symbols,"warmup_start":bt.START_UTC,"oos_start":SPLIT.isoformat(),
        "threshold_source":"Pre-existing first-year IS quartiles from observational diagnostics; no OOS tuning.",
        "evaluation_window":"OOS only; four pre-OOS days are replayed for indicator warm-up and any position crossing the split.",
        "baseline_trade_count":len(all_results["baseline"]),
        "scenario_trade_counts":{k:len(v) for k,v in all_results.items()},
        "filter_candidate_veto_counts":dict(veto_counts),
        "exit_policy":"Unmodified existing initial stop and +1R activated ATR/structure trailing.",
        "execution":"Same next-5m-open entry, DEMO-aligned validation, fee and slippage model.",
        "limitations":[
            "Each symbol is replayed independently; shared-account concurrency, capital contention and global risk caps are not simulated.",
            "This tests only pre-registered one-factor filters, not all possible filters or combined rules.",
            "No strategy rule is changed; no LIVE execution is enabled."
        ],
        "interpretation":"A filter is not eligible for adoption unless it improves untouched OOS net_R and drawdown with adequate trade count, then passes a separate portfolio-level replay."
    },indent=2,default=str))
    print(pd.DataFrame(rows).to_string(index=False),flush=True)
    print("Saved causal replay:",out,flush=True)

if __name__=="__main__": main()
