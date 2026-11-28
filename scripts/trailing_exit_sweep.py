#!/usr/bin/env python3
"""Two-year trailing-stop parameter sweep using Binance public Vision archives.

Entry validation is pinned to the exact DEMO-aligned 0.30 ATR gate used by
research_v3_demo_entry_alignment.py. Every profile retains +1R activation.
"""
from __future__ import annotations
import argparse, calendar, io, json, time, zipfile
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import backtest_v3_2y as bt
from research_v3_demo_entry_alignment import demo_aligned_entry_is_valid

PROFILES = [
    ("baseline_1p5x_5bar", 1.5, 5),
    ("tight_1p0x_5bar", 1.0, 5),
    ("wide_2p0x_5bar", 2.0, 5),
    ("structure_1p5x_8bar", 1.5, 8),
]
VISION = "https://data.binance.vision"
COLS = ["open_time","open","high","low","close","volume","close_time",
        "quote_volume","trades","taker_buy_base","taker_buy_quote","ignore"]

def _archive_frame(session, url, required=True):
    for attempt in range(4):
        try:
            response = session.get(url, timeout=90)
            if response.status_code == 404 and not required:
                return None
            response.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
                csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
                if not csv_names:
                    raise RuntimeError(f"No CSV in archive: {url}")
                with zf.open(csv_names[0]) as stream:
                    frame = pd.read_csv(stream, header=None)
            if str(frame.iloc[0,0]).lower() in ("open_time", "open time"):
                frame = frame.iloc[1:].reset_index(drop=True)
            if frame.shape[1] < 7:
                raise RuntimeError(f"Unexpected Binance archive columns: {url}")
            frame = frame.iloc[:, :12]
            frame.columns = COLS[:frame.shape[1]]
            return frame[["open_time","open","high","low","close","volume","close_time"]]
        except Exception:
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)
    return None

def fetch_vision_futures(symbol, start_ms, end_ms):
    cache = Path("data/backtest_cache")
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / f"futures_{symbol}_5m.csv.gz"
    if path.exists():
        old = pd.read_csv(path)
        if len(old) and pd.to_datetime(old["open_time"], utc=True).astype("int64").max() >= end_ms - 2*86400000*1000000:
            old["open_time"] = pd.to_datetime(old["open_time"], utc=True)
            old["close_time"] = pd.to_datetime(old["close_time"], utc=True)
            return old[(bt.to_ms(old["open_time"]) >= start_ms) & (bt.to_ms(old["close_time"]) < end_ms)].reset_index(drop=True)

    session = requests.Session()
    session.headers["User-Agent"] = "AI-Trader-V3-Research/1.0"
    start = datetime.fromtimestamp(start_ms/1000, timezone.utc).replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    end = datetime.fromtimestamp(end_ms/1000, timezone.utc)
    month = start
    frames = []
    while (month.year, month.month) <= (end.year, end.month):
        if (month.year, month.month) == (end.year, end.month):
            break
        stamp = month.strftime("%Y-%m")
        url = f"{VISION}/data/futures/um/monthly/klines/{symbol}/5m/{symbol}-5m-{stamp}.zip"
        frame = _archive_frame(session, url, required=True)
        frames.append(frame)
        month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)

    # The current, incomplete month is published as daily archives.
    day = end.replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    last_complete_day = (end - timedelta(days=1)).date()
    while day.date() <= last_complete_day:
        stamp = day.strftime("%Y-%m-%d")
        url = f"{VISION}/data/futures/um/daily/klines/{symbol}/5m/{symbol}-5m-{stamp}.zip"
        frame = _archive_frame(session, url, required=False)
        if frame is not None:
            frames.append(frame)
        day += timedelta(days=1)

    if not frames:
        raise RuntimeError(f"No Binance Vision futures history for {symbol}")
    raw = pd.concat(frames, ignore_index=True)
    raw["open_time"] = pd.to_datetime(pd.to_numeric(raw["open_time"]), unit="ms", utc=True)
    raw["close_time"] = pd.to_datetime(pd.to_numeric(raw["close_time"]), unit="ms", utc=True)
    for col in ("open","high","low","close","volume"):
        raw[col] = pd.to_numeric(raw[col], errors="coerce")
    raw = raw.dropna().drop_duplicates("open_time").sort_values("open_time")
    raw = raw[(bt.to_ms(raw["open_time"]) >= start_ms) & (bt.to_ms(raw["close_time"]) < end_ms)]
    raw.to_csv(path, index=False, compression="gzip")
    print(f"  downloaded {symbol}: {len(raw):,} closed 5m candles", flush=True)
    return raw.reset_index(drop=True)

def summarize(rows):
    if not rows:
        return {"trades":0,"wins":0,"win_rate_pct":0.0,"net_R":0.0,
                "average_R":None,"profit_factor":None,"max_drawdown_R":0.0}
    return bt.summarize(rows)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--symbols", default=",".join(bt.SYMBOLS))
    ap.add_argument("--start", default=bt.START_UTC)
    ap.add_argument("--out", default="data/trailing_exit_sweep")
    args=ap.parse_args()
    start_ms=int(pd.Timestamp(args.start).timestamp()*1000)
    end_ms=int(pd.Timestamp.now(tz="UTC").timestamp()*1000)
    symbols=[x.strip().upper() for x in args.symbols.split(",") if x.strip()]
    original_trailing=bt.calculate_trailing_stop
    original_validator=bt.entry_is_valid
    all_rows=[]; all_trades=[]
    try:
        bt.fetch_5m = lambda market,symbol,s,e: fetch_vision_futures(symbol,s,e)
        bt.entry_is_valid = demo_aligned_entry_is_valid
        for name,mult,swing in PROFILES:
            def configured(frame,direction,previous_stop,best_price,current_price,
                           atr_period=14,atr_multiple=mult,swing_lookback=swing):
                return original_trailing(frame,direction,previous_stop,best_price,current_price,
                    atr_period=atr_period,atr_multiple=mult,swing_lookback=swing)
            bt.calculate_trailing_stop=configured
            rows=[]; trades=[]
            print(f"\nPROFILE {name}: trailing retained; +1R activation; DEMO 0.30 ATR entry gate",flush=True)
            for symbol in symbols:
                raw=bt.fetch_5m("futures",symbol,start_ms,end_ms)
                result,meta=bt.replay_symbol("futures",symbol,raw)
                for t in result:
                    t["profile"]=name
                    t["period"]="OOS" if pd.Timestamp(t["entry_time"])>=pd.Timestamp("2025-11-16T00:00:00Z") else "IS"
                trades.extend(result)
                stats=summarize(result)
                rows.append({"profile":name,"symbol":symbol,**stats,"open_at_end":bool(meta["open_at_end"])})
                print(f"  {symbol}: {len(result)} trades, {stats['net_R']}R",flush=True)
            trades.sort(key=lambda x:(x["exit_time"],x["symbol"]))
            for period in ("IS","OOS"):
                part=[t for t in trades if t["period"]==period]
                rows.append({"profile":name,"symbol":"ALL","period":period,**summarize(part)})
            rows.append({"profile":name,"symbol":"ALL","period":"TOTAL",**summarize(trades)})
            all_rows.extend(rows); all_trades.extend(trades)
    finally:
        bt.calculate_trailing_stop=original_trailing
        bt.entry_is_valid=original_validator
    out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(all_rows).to_csv(out/"profile_summary.csv",index=False)
    pd.DataFrame(all_trades).to_csv(out/"all_trades.csv",index=False)
    report={
      "purpose":"Compare trailing exit parameter robustness without removing trailing.",
      "immutable_entry":"V3 signals and entry timing unchanged; exact DEMO-aligned max(0.30*ATR, 0.02% price) drift gate; fees/slippage and initial stop unchanged.",
      "trailing_policy":"Every profile retains +1R activation, ATR/structure trailing, monotonic tightening and cost-aware break-even floor. No fixed-TP or no-trailing profile.",
      "profiles":[{"name":n,"atr_multiple":m,"swing_lookback":s,"activation_initial_R":1.0} for n,m,s in PROFILES],
      "results":all_rows,
      "acceptance_rule":"Candidate must be positive net_R and PF>1 in OOS with adequate trade count and no material drawdown worsening; otherwise reject all profiles and redesign entries while retaining trailing.",
      "limitations":["Per-symbol sequential replay; no shared-account concurrency or capital contention.","Historical research is not proof of future profitability."]
    }
    (out/"report.json").write_text(json.dumps(report,indent=2,default=str))
    print("\nSAVED",out,flush=True)
if __name__=="__main__": main()
