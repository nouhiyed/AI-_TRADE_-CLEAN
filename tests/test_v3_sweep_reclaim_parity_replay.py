import unittest
import pandas as pd
from scripts.v3_sweep_reclaim_parity_replay import SweepReclaimStrategy

class SweepReclaimSignalTests(unittest.TestCase):
    def frame(self, low, high, close, flow):
        rows=[]
        for i in range(24):
            rows.append({"high":100.0,"low":90.0,"close":95.0,"flow3":0.0})
        rows.append({"high":high,"low":low,"close":close,"flow3":flow})
        return pd.DataFrame(rows)

    def test_long_sweep_reclaim_requires_positive_flow(self):
        self.assertEqual(SweepReclaimStrategy._signal(self.frame(89,98,92,.11)),"LONG")
        self.assertIsNone(SweepReclaimStrategy._signal(self.frame(89,98,92,.09)))

    def test_short_sweep_reclaim_requires_negative_flow(self):
        self.assertEqual(SweepReclaimStrategy._signal(self.frame(92,101,98,-.11)),"SHORT")
        self.assertIsNone(SweepReclaimStrategy._signal(self.frame(92,101,98,-.09)))

    def test_close_must_reclaim_inside_prior_range(self):
        self.assertIsNone(SweepReclaimStrategy._signal(self.frame(89,98,89,.2)))
        self.assertIsNone(SweepReclaimStrategy._signal(self.frame(92,101,101,-.2)))

if __name__ == "__main__":
    unittest.main()
