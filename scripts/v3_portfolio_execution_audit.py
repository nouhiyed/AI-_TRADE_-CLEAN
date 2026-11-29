#!/usr/bin/env python3
"""Shared-account portfolio replay for V3 Futures.

The per-symbol strategy replay remains unchanged. This layer applies the
production DEMO account constraints to the combined, time-ordered candidates:
3 concurrent positions, 0.5% requested risk, 2% aggregate reserved risk,
3% daily loss stop, 30-minute symbol cooldown, 25% per-position margin cap,
and 5x Futures leverage. It uses the exact 0.30-ATR DEMO entry validator.

This is research-only. It does not alter strategy signals, exits, or LIVE.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_v3_2y as bt
from research_v3_demo_entry_alignment import demo_aligned_entry_is_valid
from core.autopilot import DEFAULTS as AUTOPILOT_DEFAULTS
from core.risk_manager import RiskManager

OOS_START = pd.Timestamp("2025-11-16T00:00:00Z")
WARMUP_START = "2025-11-12T00:00:00+00:00"
SYMBOLS = list(bt.SYMBOLS)


def _ms(value):
    return int(pd.Timestamp(value).timestamp() * 1000)


def _day(value_ms):
    return datetime.fromtimestamp(value_ms / 1000, tz=timezone.utc).date().isoformat()


def _portfolio_summary(accepted, rejected, balance, initial_balance,
                       open_positions, max_open, equity_curve):
    closed = [x for x in accepted if not x["is_open_at_end"]]
    pnls = [float(x["pnl_usd"]) for x in closed]
    gains = sum(x for x in pnls if x > 0)
    losses = -sum(x for x in pnls if x < 0)
    peak = initial_balance
    max_dd = 0.0
    for value in equity_curve:
        peak = max(peak, value)
        if peak > 0:
            max_dd = max(max_dd, (peak - value) / peak * 100.0)
    unrealized = sum(float(x["pnl_usd"]) for x in open_positions)
    mtm_equity = balance + unrealized
    return {
        "candidate_trades": len(accepted) + sum(rejected.values()),
        "accepted_trades": len(accepted),
        "closed_trades": len(closed),
        "open_at_end": len(open_positions),
        "wins": sum(1 for x in pnls if x > 0),
        "losses": sum(1 for x in pnls if x <= 0),
        "win_rate_pct": round(100 * sum(1 for x in pnls if x > 0) / len(pnls), 2) if pnls else 0.0,
        "profit_factor": round(gains / losses, 4) if losses > 0 else None,
        "sum_trade_R_closed": round(sum(float(x["net_R"]) for x in closed), 4),
        "risk_weighted_R_closed": round(sum(pnls) / sum(float(x["risk_usd"]) for x in closed), 4) if closed and sum(float(x["risk_usd"]) for x in closed) else None,
        "realized_pnl_usd": round(balance - initial_balance, 4),
        "unrealized_pnl_usd_at_end": round(unrealized, 4),
        "ending_balance_usd": round(balance, 4),
        "ending_equity_mtm_usd": round(mtm_equity, 4),
        "return_pct_mtm": round((mtm_equity / initial_balance - 1) * 100, 4),
        "max_realized_drawdown_pct": round(max_dd, 4),
        "max_concurrent_positions": max_open,
        "rejected_capacity": rejected["capacity"],
        "rejected_symbol_cooldown": rejected["symbol_cooldown"],
        "rejected_daily_loss": rejected["daily_loss"],
        "rejected_total_risk": rejected["total_risk"],
        "rejected_margin": rejected["margin"],
        "rejected_invalid": rejected["invalid"],
    }


def simulate_portfolio(candidates, profile, initial_balance=1000.0, tie_break="asc"):
    """Apply account-level risk and capital constraints to independent trade paths."""
    balance = float(initial_balance)
    reserved_margin = 0.0
    reserved_risk = 0.0
    open_positions = []
    accepted = []
    rejected = Counter()
    last_entry_by_symbol = {}
    max_open = 0
    equity_curve = [balance]
    daily_key = None
    daily_loss = 0.0

    max_concurrent = int(profile["max_concurrent"])
    risk_pct = float(profile["risk_pct"])
    max_total_risk_pct = float(profile["max_total_risk_pct"])
    max_daily_loss_pct = float(profile["max_daily_loss_pct"])
    cooldown_ms = int(float(profile["cooldown_min"]) * 60_000)
    leverage = float(profile["leverage"])
    margin_cap_pct = float(profile["margin_cap_pct"])

    def roll_day(timestamp_ms):
        nonlocal daily_key, daily_loss
        key = _day(timestamp_ms)
        if key != daily_key:
            daily_key = key
            daily_loss = 0.0

    def settle(position):
        nonlocal balance, reserved_margin, reserved_risk, daily_loss
        roll_day(position["exit_ms"])
        pnl = float(position["risk_usd"]) * float(position["net_R"])
        balance += pnl
        if pnl < 0:
            daily_loss += -pnl
        reserved_margin = max(0.0, reserved_margin - float(position["margin_usd"]))
        reserved_risk = max(0.0, reserved_risk - float(position["risk_usd"]))
        position["pnl_usd"] = pnl
        equity_curve.append(balance)

    def release_until(timestamp_ms):
        nonlocal open_positions
        due = [p for p in open_positions
               if p["exit_ms"] is not None and p["exit_ms"] <= timestamp_ms]
        due.sort(key=lambda p: (p["exit_ms"], p["symbol"]))
        for position in due:
            settle(position)
            open_positions.remove(position)

    valid = []
    for source in candidates:
        try:
            row = dict(source)
            row["entry_ms"] = _ms(row["entry_time"])
            row["exit_ms"] = None if row.get("is_open_at_end") else _ms(row["exit_time"])
            row["symbol"] = str(row["symbol"]).upper()
            row["net_R"] = float(row["net_R"])
            row["entry_price"] = float(row["entry_price"])
            row["initial_stop"] = float(row["initial_stop"])
            if (not np.isfinite(row["net_R"]) or row["entry_price"] <= 0
                    or row["initial_stop"] <= 0 or row["entry_ms"] <= 0):
                rejected["invalid"] += 1
                continue
            valid.append(row)
        except (KeyError, TypeError, ValueError, OverflowError):
            rejected["invalid"] += 1

    valid.sort(key=lambda x: x["entry_ms"])
    ordered = []
    for _, same_time in groupby(valid, key=lambda x: x["entry_ms"]):
        group = list(same_time)
        group.sort(key=lambda x: x["symbol"], reverse=(tie_break == "desc"))
        ordered.extend(group)

    for candidate in ordered:
        release_until(candidate["entry_ms"])
        roll_day(candidate["entry_ms"])
        symbol = candidate["symbol"]

        if any(p["symbol"] == symbol for p in open_positions):
            rejected["symbol_cooldown"] += 1
            continue
        previous_entry = last_entry_by_symbol.get(symbol)
        if previous_entry is not None and candidate["entry_ms"] - previous_entry < cooldown_ms:
            rejected["symbol_cooldown"] += 1
            continue
        if len(open_positions) >= max_concurrent:
            rejected["capacity"] += 1
            continue

        # Match RiskManager.reserve_trade(): the 3% ceiling is recomputed from current balance.
        daily_cap = balance * max_daily_loss_pct / 100.0
        remaining_daily = daily_cap - daily_loss
        total_risk_cap = balance * max_total_risk_pct / 100.0
        remaining_total = total_risk_cap - reserved_risk
        if remaining_daily <= 0:
            rejected["daily_loss"] += 1
            continue
        if remaining_total <= 0:
            rejected["total_risk"] += 1
            continue

        stop_distance_rate = abs(candidate["entry_price"] - candidate["initial_stop"]) / candidate["entry_price"]
        if not np.isfinite(stop_distance_rate) or stop_distance_rate <= 0:
            rejected["invalid"] += 1
            continue

        risk_usd = min(balance * risk_pct / 100.0, remaining_total, remaining_daily)
        if risk_usd <= 0:
            rejected["total_risk"] += 1
            continue

        requested_margin = risk_usd / stop_distance_rate / leverage
        available_balance = balance - reserved_margin
        per_trade_margin_cap = max(0.0, min(available_balance, balance * margin_cap_pct / 100.0))
        margin_usd = requested_margin
        if margin_usd > per_trade_margin_cap:
            margin_usd = per_trade_margin_cap
            risk_usd = margin_usd * leverage * stop_distance_rate
        if margin_usd <= 0 or risk_usd <= 0:
            rejected["margin"] += 1
            continue

        position = {
            **candidate,
            "risk_usd": risk_usd,
            "margin_usd": margin_usd,
            "pnl_usd": None if candidate["is_open_at_end"] else risk_usd * candidate["net_R"],
            "portfolio_tie_break": tie_break,
        }
        accepted.append(position)
        open_positions.append(position)
        reserved_margin += margin_usd
        reserved_risk += risk_usd
        last_entry_by_symbol[symbol] = candidate["entry_ms"]
        max_open = max(max_open, len(open_positions))

    # Realize every completed position in chronological exit order. Positions
    # still open at the data boundary remain open and are marked to market.
    completed = [p for p in open_positions if p["exit_ms"] is not None]
    completed.sort(key=lambda p: (p["exit_ms"], p["symbol"]))
    for position in completed:
        settle(position)
        open_positions.remove(position)

    for position in open_positions:
        position["pnl_usd"] = float(position["risk_usd"]) * float(position["net_R"])

    summary = _portfolio_summary(
        accepted, rejected, balance, initial_balance, open_positions,
        max_open, equity_curve,
    )
    summary["rejected_total"] = int(sum(rejected.values()))
    summary["risk_pct"] = risk_pct
    summary["max_total_risk_pct"] = max_total_risk_pct
    summary["max_daily_loss_pct"] = max_daily_loss_pct
    summary["cooldown_min"] = float(profile["cooldown_min"])
    summary["leverage"] = leverage
    summary["margin_cap_pct"] = margin_cap_pct
    summary["tie_break"] = tie_break
    return summary, accepted, dict(rejected)


def breakdown_rows(rows, keys):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(str(row.get(key, "")) for key in keys)].append(row)
    output = []
    for key, group in sorted(groups.items()):
        closed = [x for x in group if not x["is_open_at_end"]]
        pnls = [float(x["pnl_usd"]) for x in closed]
        gains = sum(x for x in pnls if x > 0)
        losses = -sum(x for x in pnls if x < 0)
        item = dict(zip(keys, key))
        item.update({
            "accepted": len(group),
            "closed": len(closed),
            "open_at_end": len(group) - len(closed),
            "wins": sum(1 for x in pnls if x > 0),
            "win_rate_pct": round(100 * sum(1 for x in pnls if x > 0) / len(pnls), 2) if pnls else 0.0,
            "net_pnl_usd": round(sum(pnls), 4),
            "profit_factor": round(gains / losses, 4) if losses > 0 else None,
            "sum_trade_R": round(sum(float(x["net_R"]) for x in closed), 4),
        })
        output.append(item)
    return output


def default_profiles():
    risk_defaults = RiskManager.__init__.__defaults__ or ()
    daily_loss_default = float(risk_defaults[-2]) if len(risk_defaults) >= 2 else 3.0
    total_risk_default = float(risk_defaults[-1]) if len(risk_defaults) >= 1 else 2.0
    common = {
        "risk_pct": float(AUTOPILOT_DEFAULTS["risk_pct"]),
        "max_concurrent": int(AUTOPILOT_DEFAULTS["max_concurrent"]),
        "cooldown_min": float(AUTOPILOT_DEFAULTS["cooldown_min"]),
        "max_daily_loss_pct": daily_loss_default,
        "max_total_risk_pct": total_risk_default,
        "leverage": 5.0,
        "margin_cap_pct": 25.0,
    }
    return {
        "production_default": dict(common),
        "production_default_reverse_tie": dict(common),
        "one_slot": {**common, "max_concurrent": 1},
        "two_slots": {**common, "max_concurrent": 2},
        "five_slots": {**common, "max_concurrent": 5},
        "no_cooldown": {**common, "cooldown_min": 0.0},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default=",".join(SYMBOLS))
    parser.add_argument("--start", default=WARMUP_START)
    parser.add_argument("--oos-start", default=OOS_START.isoformat())
    parser.add_argument("--initial-balance", type=float, default=1000.0)
    parser.add_argument("--out", default="data/v3_portfolio_execution_audit")
    args = parser.parse_args()

    symbols = [x.strip().upper() for x in args.symbols.split(",") if x.strip()]
    bt.START_UTC = args.start
    start_ms = _ms(args.start)
    end_ms = int(pd.Timestamp.now(tz="UTC").timestamp() * 1000)
    split_ms = _ms(args.oos_start)

    original_validator = bt.entry_is_valid
    bt.entry_is_valid = demo_aligned_entry_is_valid
    candidates = []
    metadata = []
    try:
        for symbol in symbols:
            print("[PORTFOLIO REPLAY] futures " + symbol, flush=True)
            raw = bt.fetch_5m("futures", symbol, start_ms, end_ms)
            trades, meta = bt.replay_symbol("futures", symbol, raw)
            metadata.append(meta)
            for trade in trades:
                if _ms(trade["entry_time"]) >= split_ms:
                    candidates.append({**trade, "is_open_at_end": False})
            open_row = meta.get("open_at_end")
            if open_row and _ms(open_row["entry_time"]) >= split_ms:
                candidates.append({
                    "market": "futures",
                    "symbol": symbol,
                    "direction": open_row["direction"],
                    "setup": open_row.get("setup", "OPEN_AT_END"),
                    "entry_time": open_row["entry_time"],
                    "entry_price": open_row["entry_price"],
                    "initial_stop": open_row.get("initial_stop", open_row["stop_price"]),
                    "exit_time": None,
                    "net_R": open_row["unrealized_net_R"],
                    "exit_reason": "OPEN_AT_END_MARK_TO_MARKET",
                    "is_open_at_end": True,
                })
            print("  closed_oos=" + str(sum(1 for t in trades if _ms(t["entry_time"]) >= split_ms))
                  + " open_at_end=" + str(bool(open_row)), flush=True)
    finally:
        bt.entry_is_valid = original_validator

    candidates.sort(key=lambda x: (x["entry_time"], x["symbol"]))
    closed_candidates = [x for x in candidates if not x["is_open_at_end"]]
    closed_candidates.sort(key=lambda x: (x["exit_time"], x["symbol"]))
    independent = bt.summarize(closed_candidates)
    profiles = default_profiles()
    summaries = []
    all_results = {}
    for name, profile in profiles.items():
        tie = "desc" if name == "production_default_reverse_tie" else "asc"
        summary, accepted, rejected = simulate_portfolio(
            candidates, profile, initial_balance=args.initial_balance, tie_break=tie)
        summary["scenario"] = name
        summaries.append(summary)
        all_results[name] = accepted

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(summaries).to_csv(out / "portfolio_scenario_summary.csv", index=False)
    pd.DataFrame(candidates).to_csv(out / "independent_symbol_candidates.csv", index=False)
    for name, rows in all_results.items():
        pd.DataFrame(rows).to_csv(out / ("accepted_" + name + ".csv"), index=False)
        pd.DataFrame(breakdown_rows(rows, ["symbol", "setup", "direction"])).to_csv(
            out / ("breakdown_" + name + ".csv"), index=False)
    (out / "symbol_replay_metadata.json").write_text(json.dumps(metadata, indent=2, default=str))

    report = {
        "purpose": "Apply real shared-account DEMO constraints to independently generated V3 Futures trade paths.",
        "period": {
            "warmup_start": args.start,
            "oos_start": args.oos_start,
            "end_utc": pd.Timestamp.now(tz="UTC").isoformat(),
            "symbols": symbols,
        },
        "entry_validation": "Exact production DEMO drift rule: max(0.30*ATR, planned_entry*0.0002), plus net RR >= 1.5 after fees/slippage.",
        "exit_policy": "Unmodified existing initial stop and +1R activated ATR/structure trailing; no fixed take-profit or time exit.",
        "production_constraints_source": {
            "autopilot_defaults": AUTOPILOT_DEFAULTS,
            "risk_manager_defaults": {
                "max_daily_loss_pct": profiles["production_default"]["max_daily_loss_pct"],
                "max_total_risk_pct": profiles["production_default"]["max_total_risk_pct"],
            },
            "margin_cap_pct": 25.0,
            "futures_leverage": 5.0,
        },
        "independent_symbol_reference": independent,
        "portfolio_scenarios": summaries,
        "verified_system_findings": [
            {"finding": "Futures and Spot agents assign a fixed 75.0 confidence to every successful V3 plan and 0.0 to every rejected plan; the Autopilot default minimum is 60.0.", "files": ["agents/futures/agent.py", "agents/spot/agent.py", "core/autopilot.py"]},
            {"finding": "LearningEngine uses a 150-trade sample threshold and evaluate() exits without action while random_baseline_compared is false; runtime learning is currently observational only.", "files": ["core/learning.py"]},
            {"finding": "The production WebSocket execution gate allows 0.30 ATR drift, while the base two-year backtest validator allows 0.10 ATR; research diagnostics override it to the production 0.30 ATR rule.", "files": ["core/autopilot.py", "scripts/backtest_v3_2y.py", "scripts/research_v3_demo_entry_alignment.py"]},
            {"finding": "The Binance universe selector hard-caps each market at 30 symbols, although README describes a 250-symbol universe.", "files": ["core/binance_market_data.py", "core/market_scanner.py", "README.md"]},
            {"finding": "The V3 plan calculates a fixed target for net-RR validation, but production trailing mode suppresses fixed take-profit execution and has no elapsed-time exit; the realized exit distribution therefore differs from the nominal target ratio.", "files": ["core/scalping_v3.py", "core/trailing_stop.py", "core/coordinator.py"]}
        ],
        "limitations": [
            "Signals and individual trade paths are generated independently per symbol; the portfolio layer then applies concurrency, risk, margin and cooldown constraints.",
            "No cross-symbol correlation cap or shared order-book market-impact model is simulated.",
            "The OHLC trailing replay retains the existing intrabar ordering convention; it is not tick-level execution data.",
            "Maintenance-margin/liquidation mechanics are not modeled; the strategy stop is assumed to execute with the existing adverse slippage model.",
            "Unrealized positions at the end of the sample are marked to market and not counted as closed trades.",
            "This is an OOS historical DEMO research test, not evidence of future profitability.",
        ],
        "safety": "Research-only. No production strategy, trailing-stop rule, or LIVE execution was changed.",
    }
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str))
    print(pd.DataFrame(summaries).to_string(index=False), flush=True)
    print("Saved portfolio execution audit:", out, flush=True)


if __name__ == "__main__":
    main()
