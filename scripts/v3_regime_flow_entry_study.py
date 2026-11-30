#!/usr/bin/env python3
"""Research-only causal entry event study for Binance Vision 5m klines.

Screens three event hypotheses with closed-candle features and forward close
returns at 3/6/12 bars. Labels are descriptive screening outcomes, not trade PnL.
"""
from __future__ import annotations
import argparse, io, zipfile
from datetime import timedelta
from pathlib import Path
import numpy as np, pandas as pd, requests

START=pd.Timestamp("2024-11-16T00:00:00Z")
BASE="https://data.binance.vision/data/futures/um"
CACHE=Path("data/backtest_cache")
SYMBOLS="BTCUSDT,ETHUSDT,BNBUSDT,SOLUSDT,XRPUSDT,ADAUSDT,DOGEUSDT,LINKUSDT".split(",")
COLS=["open_time","open","high","low","close","volume","close_time","quote_volume","trades","taker_buy_base","taker_buy_quote","ignore"]

def download(symbol,start=START,end=None):
 end=end or pd.Timestamp.now(tz="UTC");s=requests.Session();s.headers["User-Agent"]="AI-Trader-entry-research/1.0"
 cur=start.to_pydatetime().replace(day=1,hour=0,minute=0,second=0,microsecond=0);stop=end.to_pydatetime().replace(day=1);chunks=[]
 while cur<stop:
  url=f"{BASE}/monthly/klines/{symbol}/5m/{symbol}-5m-{cur.year}-{cur.month:02d}.zip";r=s.get(url,timeout=60)
  if r.status_code==200:
   with zipfile.ZipFile(io.BytesIO(r.content)) as z:
    names=[n for n in z.namelist() if n.endswith(".csv")]
    if names:chunks.append(pd.read_csv(z.open(names[0]),header=None))
  cur=(cur.replace(day=28)+timedelta(days=4)).replace(day=1)
 if not chunks:raise RuntimeError("No Binance Vision archives returned.")
 raw=pd.concat(chunks,ignore_index=True).iloc[:,:12];raw.columns=COLS
 raw=raw[["open_time","open","high","low","close","volume","close_time","quote_volume","trades","taker_buy_base","taker_buy_quote"]]
 raw["open_time"]=pd.to_numeric(raw.open_time,errors="coerce")
 for c in raw.columns[1:]:raw[c]=pd.to_numeric(raw[c],errors="coerce")
 raw=raw.dropna().copy()
 raw["open_time"]=pd.to_datetime(raw.open_time,unit="ms",utc=True);raw["close_time"]=pd.to_datetime(raw.close_time,unit="ms",utc=True)
 raw=raw.drop_duplicates("open_time").sort_values("open_time");raw=raw[(raw.open_time>=start)&(raw.close_time<end)].reset_index(drop=True)
 CACHE.mkdir(parents=True,exist_ok=True);raw.to_csv(CACHE/f"flow_{symbol}_5m.csv.gz",index=False,compression="gzip");return raw

def features(raw):
 d=raw.copy().sort_values("open_time").reset_index(drop=True)
 d["flow"]=(2*d.taker_buy_quote-d.quote_volume)/d.quote_volume.replace(0,np.nan);d["flow3"]=d.flow.rolling(3,min_periods=3).mean()
 d["ema20"]=d.close.ewm(span=20,adjust=False).mean();d["ema50"]=d.close.ewm(span=50,adjust=False).mean();d["ema200"]=d.close.ewm(span=200,adjust=False).mean()
 d["atr"]=pd.concat([(d.high-d.low),(d.high-d.close.shift()).abs(),(d.low-d.close.shift()).abs()],axis=1).max(axis=1).rolling(14).mean()
 hi=d.high.shift(1).rolling(20).max();lo=d.low.shift(1).rolling(20).min()
 d["break_long"]=(d.close>hi)&(d.close>d.ema50)&(d.ema50>d.ema200)&(d.flow3>0.10);d["break_short"]=(d.close<lo)&(d.close<d.ema50)&(d.ema50<d.ema200)&(d.flow3< -0.10)
 d["sweep_long"]=(d.low<lo)&(d.close>lo)&(d.flow3>0.10);d["sweep_short"]=(d.high>hi)&(d.close<hi)&(d.flow3< -0.10)
 d["baseline_long"]=(d.close>d.ema20)&(d.ema20>d.ema50)&(d.flow3>0);d["baseline_short"]=(d.close<d.ema20)&(d.ema20<d.ema50)&(d.flow3<0)
 return d

def events(d,symbol):
 out=[];hyp={"trend_breakout":("break_long","break_short"),"sweep_reclaim":("sweep_long","sweep_short"),"flow_trend_baseline":("baseline_long","baseline_short")}
 for name,(lc,sc) in hyp.items():
  for side,col in [(1,lc),(-1,sc)]:
   for i in np.flatnonzero(d[col].fillna(False).to_numpy()):
    if i+12>=len(d) or not np.isfinite(d.atr.iloc[i]) or d.atr.iloc[i]<=0:continue
    r=d.iloc[i];out.append({"symbol":symbol,"hypothesis":name,"side":side,"signal_time":r.open_time,"close":r.close,"atr":r.atr,"flow":r.flow,"flow3":r.flow3,"fwd3_atr":side*(d.close.iloc[i+3]-r.close)/r.atr,"fwd6_atr":side*(d.close.iloc[i+6]-r.close)/r.atr,"fwd12_atr":side*(d.close.iloc[i+12]-r.close)/r.atr})
 return out

def summarize(df):
 rows=[]
 for (h,s),g in df.groupby(["hypothesis","side"]):
  rows.append({"hypothesis":h,"side":"LONG" if s==1 else "SHORT","n":len(g),**{f"mean_{k}":round(float(g[f"fwd{k}_atr"].mean()),4) for k in (3,6,12)},**{f"median_{k}":round(float(g[f"fwd{k}_atr"].median()),4) for k in (3,6,12)},**{f"positive_{k}_pct":round(float((g[f"fwd{k}_atr"]>0).mean()*100),2) for k in (3,6,12)}})
 return pd.DataFrame(rows)

def main():
 p=argparse.ArgumentParser();p.add_argument("--symbols",default=",".join(SYMBOLS));p.add_argument("--refresh",action="store_true");p.add_argument("--out",default="data/v3_entry_flow_study");a=p.parse_args();Path(a.out).mkdir(parents=True,exist_ok=True);all=[]
 for sym in a.symbols.split(","):
  f=CACHE/f"flow_{sym}_5m.csv.gz";raw=download(sym) if a.refresh or not f.exists() else pd.read_csv(f,parse_dates=["open_time","close_time"])
  raw["open_time"]=pd.to_datetime(raw.open_time,utc=True);raw["close_time"]=pd.to_datetime(raw.close_time,utc=True);all+=events(features(raw),sym);print(sym,flush=True)
 e=pd.DataFrame(all);e.to_csv(Path(a.out)/"events.csv",index=False);summarize(e).to_csv(Path(a.out)/"summary.csv",index=False);print(summarize(e).to_string(index=False))
if __name__=="__main__":main()
