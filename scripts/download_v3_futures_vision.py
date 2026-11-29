#!/usr/bin/env python3
"""Populate backtest cache from Binance public Vision archives (not API endpoints)."""
import calendar, io, zipfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
import pandas as pd, requests

START = pd.Timestamp("2024-11-16T00:00:00Z")
END = pd.Timestamp.now(tz="UTC")
CACHE = Path("data/backtest_cache")
BASE = "https://data.binance.vision/data/futures/um"

def month_iter(start, end):
    cur = start.to_pydatetime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    stop = end.to_pydatetime().replace(day=1)
    while cur < stop:
        yield cur.year, cur.month
        cur = (cur.replace(day=28) + timedelta(days=4)).replace(day=1)

def archive(session, url):
    r=session.get(url,timeout=60)
    if r.status_code == 404: return None
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        csv=[n for n in z.namelist() if n.endswith(".csv")]
        if not csv: return None
        return pd.read_csv(z.open(csv[0]),header=None)

def main():
    session=requests.Session(); session.headers["User-Agent"]="AI-Trader-research-data/1.0"
    cols=["open_time","open","high","low","close","volume","close_time","quote_volume","trades","taker_buy_base","taker_buy_quote","ignore"]
    for symbol in "BTCUSDT,ETHUSDT,BNBUSDT,SOLUSDT,XRPUSDT,ADAUSDT,DOGEUSDT,LINKUSDT".split(","):
        print("Download archives:",symbol,flush=True)
        chunks=[]
        for y,m in month_iter(START,END):
            url=f"{BASE}/monthly/klines/{symbol}/5m/{symbol}-5m-{y}-{m:02d}.zip"
            try:
                df=archive(session,url)
                if df is not None: chunks.append(df)
            except Exception as e: print("monthly archive issue",url,str(e),flush=True)
        # Current month is supplemented with daily files for up to yesterday.
        today=END.date()
        first=today.replace(day=1)
        day=first
        while day < today:
            url=f"{BASE}/daily/klines/{symbol}/5m/{symbol}-5m-{day.isoformat()}.zip"
            try:
                df=archive(session,url)
                if df is not None: chunks.append(df)
            except Exception as e: print("daily archive issue",url,str(e),flush=True)
            day += timedelta(days=1)
        if not chunks: raise RuntimeError(f"No archive data for {symbol}")
        raw=pd.concat(chunks,ignore_index=True)
        if raw.shape[1] < 6: raise RuntimeError(f"Malformed archive CSV for {symbol}: {raw.shape}")
        raw=raw.iloc[:,:12]
        if raw.shape[1] == 12: raw.columns=cols
        else: raw.columns=cols[:raw.shape[1]]
        raw=raw[["open_time","open","high","low","close","volume","close_time"]]
        raw["open_time"]=pd.to_datetime(pd.to_numeric(raw.open_time,errors="coerce"),unit="ms",utc=True)
        raw["close_time"]=pd.to_datetime(pd.to_numeric(raw.close_time,errors="coerce"),unit="ms",utc=True)
        for c in ["open","high","low","close","volume"]: raw[c]=pd.to_numeric(raw[c],errors="coerce")
        raw=raw.dropna().drop_duplicates("open_time").sort_values("open_time")
        raw=raw[(raw.open_time>=START)&(raw.close_time<END)].reset_index(drop=True)
        if len(raw)<10000: raise RuntimeError(f"Archive coverage too low for {symbol}: {len(raw)}")
        CACHE.mkdir(parents=True,exist_ok=True)
        raw.to_csv(CACHE/f"futures_{symbol}_5m.csv.gz",index=False,compression="gzip")
        print(symbol,len(raw),raw.open_time.iloc[0],raw.open_time.iloc[-1],flush=True)
if __name__=="__main__": main()
