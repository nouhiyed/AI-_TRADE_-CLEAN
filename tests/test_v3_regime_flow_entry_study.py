import unittest
import pandas as pd
import numpy as np
from scripts.v3_regime_flow_entry_study import features, events, summarize

class FlowStudyTests(unittest.TestCase):
 def fixture(self,n=260):
  c=np.linspace(100,150,n);o=c-0.1;h=c+0.4;l=c-0.4
  q=np.full(n,1000.);buy=np.full(n,550.)
  return pd.DataFrame({"open_time":pd.date_range("2025-01-01",periods=n,freq="5min",tz="UTC"),"open":o,"high":h,"low":l,"close":c,"volume":q/150,"quote_volume":q,"trades":100,"taker_buy_base":buy/150,"taker_buy_quote":buy,"close_time":pd.date_range("2025-01-01",periods=n,freq="5min",tz="UTC")+pd.Timedelta(minutes=5)})
 def test_flow_and_indicators_are_causal(self):
  d=features(self.fixture());self.assertAlmostEqual(d.flow.iloc[20],0.1,places=5);self.assertTrue(np.isnan(d.atr.iloc[0]))
  truncated=features(self.fixture().iloc[:200]);full=features(self.fixture())
  self.assertAlmostEqual(float(truncated.close.iloc[-1]),float(full.close.iloc[199]))
  self.assertAlmostEqual(float(truncated.ema50.iloc[-1]),float(full.ema50.iloc[199]),places=10)
 def test_event_labels_require_future_rows(self):
  d=features(self.fixture());e=events(d,"TEST")
  self.assertTrue(all(x["signal_time"]<d.open_time.iloc[-12] for x in e))
 def test_summary_empty(self):
  self.assertTrue(summarize(pd.DataFrame(columns=["hypothesis","side","fwd3_atr","fwd6_atr","fwd12_atr"])).empty)
if __name__=="__main__":unittest.main()
