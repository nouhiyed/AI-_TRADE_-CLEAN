import unittest

from scripts.v3_portfolio_execution_audit import default_profiles, simulate_portfolio


def trade(symbol, entry, exit_, net_r=-1.0, price=100.0, stop=99.0, open_end=False):
    return {
        "symbol": symbol,
        "entry_time": entry,
        "exit_time": None if open_end else exit_,
        "entry_price": price,
        "initial_stop": stop,
        "net_R": net_r,
        "is_open_at_end": open_end,
    }


BASE = {
    "risk_pct": 0.5,
    "max_concurrent": 2,
    "cooldown_min": 0,
    "max_daily_loss_pct": 3,
    "max_total_risk_pct": 2,
    "leverage": 5,
    "margin_cap_pct": 25,
}


class PortfolioReplayTests(unittest.TestCase):
    def test_concurrency_cap_rejects_overlapping_third_trade(self):
        rows = [
            trade("BTCUSDT", "2026-01-01T00:00:00Z", "2026-01-01T02:00:00Z"),
            trade("ETHUSDT", "2026-01-01T00:00:00Z", "2026-01-01T02:00:00Z"),
            trade("SOLUSDT", "2026-01-01T00:00:00Z", "2026-01-01T02:00:00Z"),
        ]
        summary, accepted, rejected = simulate_portfolio(rows, BASE, tie_break="asc")
        self.assertEqual(len(accepted), 2)
        self.assertEqual(rejected["capacity"], 1)
        self.assertEqual(summary["max_concurrent_positions"], 2)

    def test_daily_loss_limit_blocks_new_risk_after_six_half_percent_losses(self):
        rows = []
        for i in range(7):
            start = f"2026-01-01T{str(i).zfill(2)}:00:00Z"
            end = f"2026-01-01T{str(i).zfill(2)}:10:00Z"
            rows.append(trade(f"COIN{i}USDT", start, end, -1.0))
        profile = {**BASE, "max_concurrent": 1}
        summary, accepted, rejected = simulate_portfolio(rows, profile)
        self.assertEqual(len(accepted), 6)
        self.assertEqual(rejected["daily_loss"], 1)

    def test_symbol_cooldown_is_enforced_after_close(self):
        rows = [
            trade("BTCUSDT", "2026-01-01T00:00:00Z", "2026-01-01T00:05:00Z"),
            trade("BTCUSDT", "2026-01-01T00:20:00Z", "2026-01-01T00:25:00Z"),
            trade("BTCUSDT", "2026-01-01T00:40:00Z", "2026-01-01T00:45:00Z"),
        ]
        profile = {**BASE, "max_concurrent": 1, "cooldown_min": 30}
        summary, accepted, rejected = simulate_portfolio(rows, profile)
        self.assertEqual(len(accepted), 2)
        self.assertEqual(rejected["symbol_cooldown"], 1)

    def test_open_at_end_remains_unrealized_and_consumes_a_slot(self):
        rows = [
            trade("BTCUSDT", "2026-01-01T00:00:00Z", None, 0.5, open_end=True),
            trade("ETHUSDT", "2026-01-01T00:01:00Z", "2026-01-01T00:02:00Z", 1.0),
        ]
        profile = {**BASE, "max_concurrent": 1}
        summary, accepted, rejected = simulate_portfolio(rows, profile)
        self.assertEqual(summary["open_at_end"], 1)
        self.assertEqual(rejected["capacity"], 1)
        self.assertGreater(summary["unrealized_pnl_usd_at_end"], 0)


    def test_production_profile_matches_repository_defaults(self):
        profile = default_profiles()["production_default"]
        self.assertEqual(profile["max_concurrent"], 3)
        self.assertEqual(profile["risk_pct"], 0.5)
        self.assertEqual(profile["cooldown_min"], 30)
        self.assertEqual(profile["max_daily_loss_pct"], 3.0)
        self.assertEqual(profile["max_total_risk_pct"], 2.0)
        self.assertEqual(profile["leverage"], 5.0)
        self.assertEqual(profile["margin_cap_pct"], 25.0)

    def test_total_reserved_risk_is_capped_at_two_percent(self):
        rows = [
            trade("BTCUSDT", "2026-01-01T00:00:00Z", "2026-01-01T03:00:00Z"),
            trade("ETHUSDT", "2026-01-01T00:00:00Z", "2026-01-01T03:00:00Z"),
            trade("SOLUSDT", "2026-01-01T00:00:00Z", "2026-01-01T03:00:00Z"),
            trade("BNBUSDT", "2026-01-01T00:00:00Z", "2026-01-01T03:00:00Z"),
            trade("XRPUSDT", "2026-01-01T00:00:00Z", "2026-01-01T03:00:00Z"),
        ]
        profile = {**BASE, "max_concurrent": 5}
        summary, accepted, rejected = simulate_portfolio(rows, profile)
        self.assertEqual(len(accepted), 4)
        self.assertEqual(rejected["total_risk"], 1)
        self.assertLessEqual(sum(x["risk_usd"] for x in accepted), 20.0 + 1e-9)


if __name__ == "__main__":
    unittest.main()
