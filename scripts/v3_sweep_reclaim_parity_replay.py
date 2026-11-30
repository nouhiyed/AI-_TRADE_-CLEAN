#!/usr/bin/env python3
"""Research-only Sweep & Reclaim replay using V3 execution and portfolio controls.

Signals use only the closed 5m candle and prior 20-bar range plus signed
aggressive taker-flow proxy. Entry is next 5m open; V3 stop distance, net-RR
validation, adverse fees/slippage, and the existing trailing exit are reused.
No production strategy or LIVE code is changed.
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import backtest_v3_2y as bt
from v3_portfolio_execution_audit import simulate_portfolio, default_profiles, breakdown_rows
from research_v3_demo_entry_alignment import demo_aligned_entry_is_valid
from core.scalping_v3 import FuturesScalpingStrategyV3

SYMBOLS = list(bt.SYMBOLS)
WARMUP = "2025-11-12T00:00:00Z"
OOS = "2025-11-16T00:00:00Z"

class SweepReclaimStrategy:
    """Drop-in research signal adapter; exits remain bt.replay_symbol's V3 exits."""
    @staticmethod
    def _signal(frame):
        if frame is None or len(frame) < 25:
            return None
        row = frame.iloc[-1]
        flow = row.get("flow3")
        if pd.isna(flow):
            return None
        prior_high = float(frame["high"].iloc[-21:-1].max())
        prior_low = float(frame["low"].iloc[-21:-1].min())
        low, high, close = float(row["low"]), float(row["high"]), float(row["close"])
        if low < prior_low and close > prior_low and float(flow) > 0.10:
            return "LONG"
        if high > prior_high and close < prior_high and float(flow) < -0.10:
            return "SHORT"
        return None

    def prefilter_5m(self, frame):
        return {"candidate": self._signal(frame) is not None}

    def analyze(self, data, costs=None):
        five = data.get("5m")
        direction = self._signal(five)
        if direction is None:
            return {"success": False, "reason": "No closed-candle sweep/reclaim"}
        close = float(five["close"].iloc[-1])
        plan = FuturesScalpingStrategyV3.plan(
            "futures", direction, five, "SWEEP_RECLAIM_5M",
            "FLOW_CONFIRMED_RECLAIM", 1.60, close
        )
        return plan

def load_symbol(symbol, cache_dir, start, end):
    path = Path(cache_dir) / f"flow_{symbol}_5m.csv.gz"
    if not path.exists():
        raise FileNotFoundError(f"Missing flow cache: {path}")
    raw = pd.read_csv(path, parse_dates=["open_time", "close_time"])
    raw["open_time"] = pd.to_datetime(raw["open_time"], utc=True)
    raw["close_time"] = pd.to_datetime(raw["close_time"], utc=True)
    for col in ("open","high","low","close","volume","quote_volume","taker_buy_quote"):
        raw[col] = pd.to_numeric(raw[col], errors="coerce")
    raw = raw.dropna(subset=["open_time","open","high","low","close","volume","quote_volume","taker_buy_quote"])
    raw = raw.sort_values("open_time").drop_duplicates("open_time")
    raw = raw[(raw.open_time >= pd.Timestamp(start)) & (raw.close_time < pd.Timestamp(end))].copy()
    raw["flow"] = (2.0 * raw["taker_buy_quote"] - raw["quote_volume"]) / raw["quote_volume"].replace(0, np.nan)
    raw["flow3"] = raw["flow"].rolling(3, min_periods=3).mean()
    return raw.reset_index(drop=True)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--symbols", default=",".join(SYMBOLS))
    p.add_argument("--cache-dir", default="data/backtest_cache")
    p.add_argument("--start", default=WARMUP)
    p.add_argument("--oos-start", default=OOS)
    p.add_argument("--initial-balance", type=float, default=1000.0)
    p.add_argument("--out", default="data/v3_sweep_reclaim_parity")
    a=p.parse_args()
    symbols=[s.strip().upper() for s in a.symbols.split(",") if s.strip()]
    start_ms=int(pd.Timestamp(a.start).timestamp()*1000)
    split_ms=int(pd.Timestamp(a.oos_start).timestamp()*1000)
    end=pd.Timestamp.now(tz="UTC")
    end_ms=int(end.timestamp()*1000)
    original_strategy=bt.FuturesScalpingStrategyV3
    original_validator=bt.entry_is_valid
    bt.FuturesScalpingStrategyV3=SweepReclaimStrategy
    bt.entry_is_valid=demo_aligned_entry_is_valid
    candidates=[]; metadata=[]
    try:
        for symbol in symbols:
            print(f"[SWEEP PARITY] {symbol}", flush=True)
            raw=load_symbol(symbol,a.cache_dir,a.start,end.isoformat())
            if len(raw)<5000: raise RuntimeError(f"Insufficient candles for {symbol}: {len(raw)}")
            trades,meta=bt.replay_symbol("futures",symbol,raw)
            metadata.append(meta)
            for t in trades:
                if int(pd.Timestamp(t["entry_time"]).timestamp()*1000)>=split_ms:
                    candidates.append({**t,"is_open_at_end":False})
            open_row=meta.get("open_at_end")
            if open_row and int(pd.Timestamp(open_row["entry_time"]).timestamp()*1000)>=split_ms:
                candidates.append({
                    "market":"futures","symbol":symbol,"direction":open_row["direction"],
                    "setup":"SWEEP_RECLAIM_5M","entry_time":open_row["entry_time"],
                    "entry_price":open_row["entry_price"],
                    "initial_stop":open_row["initial_stop"],"exit_time":None,
                    "net_R":open_row["unrealized_net_R"],
                    "exit_reason":"OPEN_AT_END_MARK_TO_MARKET","is_open_at_end":True
                })
            print(f"  closed_oos={sum(1 for t in trades if int(pd.Timestamp(t['entry_time']).timestamp()*1000)>=split_ms)}",flush=True)
    finally:
        bt.FuturesScalpingStrategyV3=original_strategy
        bt.entry_is_valid=original_validator

    candidates.sort(key=lambda x:(x["entry_time"],x["symbol"]))
    closed=[x for x in candidates if not x["is_open_at_end"]]
    independent=bt.summarize(sorted(closed,key=lambda x:(x["exit_time"],x["symbol"])))
    summaries=[];accepted_by={}
    for name,profile in default_profiles().items():
        tie="desc" if name=="production_default_reverse_tie" else "asc"
        summary,accepted,rejected=simulate_portfolio(candidates,profile,a.initial_balance,tie)
        summary["scenario"]=name
        summaries.append(summary);accepted_by[name]=accepted

    out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(summaries).to_csv(out/"portfolio_scenario_summary.csv",index=False)
    pd.DataFrame(candidates).to_csv(out/"independent_candidates.csv",index=False)
    for name,rows in accepted_by.items():
        pd.DataFrame(rows).to_csv(out/f"accepted_{name}.csv",index=False)
        pd.DataFrame(breakdown_rows(rows,["symbol","direction"])).to_csv(out/f"breakdown_{name}.csv",index=False)
    report={
        "experiment":"Sweep & Reclaim signed-taker-flow entry hypothesis under V3 Futures execution parity",
        "period":{"warmup_start":a.start,"oos_start":a.oos_start,"end_utc":end.isoformat(),"symbols":symbols},
        "signal":"Closed 5m candle sweeps prior 20-bar high/low, closes back inside, and 3-bar signed taker-buy quote-flow proxy exceeds +/-0.10.",
        "flow_proxy":"(2*taker_buy_quote - quote_volume)/quote_volume; this is not order-book OFI.",
        "entry":"Next 5m candle open; exact production DEMO drift validation max(0.30*ATR, planned*0.0002); net RR >= 1.5 after fees/slippage.",
        "risk_and_exits":"Reuses V3 initial stop (1.15 ATR), existing +1R activation and ATR(14)*1.5/five-candle structure trailing, fee/slippage assumptions, and shared DEMO portfolio constraints.",
        "independent_symbol_reference":independent,
        "portfolio_scenarios":summaries,
        "metadata":metadata,
        "limitations":[
            "Signals use no higher-timeframe trend filter, matching the original sweep hypothesis.",
            "Independent symbol price paths are gated by a shared account model; cross-symbol correlation, tick sequencing, market impact and liquidation are not modeled.",
            "OHLC intrabar ordering follows the existing V3 replay convention.",
            "This is historical research, not evidence of future profitability."
        ],
        "safety":"Research-only. No production strategy, risk settings, trailing behavior, DEMO ledger, or LIVE permission changed."
    }
    (out/"report.json").write_text(json.dumps(report,indent=2,default=str))
    print(json.dumps({"independent":independent,"portfolio":summaries},indent=2),flush=True)

if __name__=="__main__": main()
