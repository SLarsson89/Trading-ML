"""Trading-ML CLI.

Examples:
    python main.py
    python main.py --symbols TSLA,AAPL --interval 1h
    python main.py --provider alpaca --interval 5m --start 2025-01-01 --end 2025-12-31
    python main.py --resume <run_id>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.optimizer.search import run_optimization
from src.utils.events import BUS
from src.utils.logger import setup as setup_logging
from src.utils.state import RunState


CONFIG_PATH = Path("config/default_config.json")


def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text())


def interactive(config: dict) -> dict:
    print("=== Trading-ML interactive setup ===")
    syms_default = ",".join(config["symbols"])
    syms_in = input(f"Symbols [{syms_default}]: ").strip() or syms_default
    config["symbols"] = [s.strip() for s in syms_in.split(",") if s.strip()]

    print(f"Provider options: yfinance, alpaca")
    prov = input(f"Provider [{config.get('provider','yfinance')}]: ").strip() or config.get("provider", "yfinance")
    config["provider"] = prov

    valid = config["valid_intervals"]
    ivl = input(f"Interval {valid} [{config['interval']}]: ").strip() or config["interval"]
    if ivl not in valid:
        print(f"invalid interval; falling back to {config['interval']}")
    else:
        config["interval"] = ivl

    start = input(f"Start date [{config['period']['start']}]: ").strip() or config["period"]["start"]
    end = input(f"End date [{config['period']['end']}]: ").strip() or config["period"]["end"]
    config["period"] = {"start": start, "end": end}

    ml_in = input("Include ML strategies? [y/N]: ").strip().lower()
    config.setdefault("ml", {})["enabled"] = ml_in == "y"

    return config


def print_top(summary: dict) -> None:
    print("\n=== Top 10 by score (qualified across all symbols) ===")
    for row in summary.get("top_by_score", []):
        m = row["aggregate_metrics"]
        print(
            f"#{row['rank']:>2}  {row['strategy']:<30}  "
            f"score={row['score']:.3f}  total_ret={m['total_return']:+.2%}  "
            f"avg_ret={m['average_return']:+.2%}  wr={m['win_rate']:.1%}"
        )
    print("\n=== Top 10 by win rate (qualified across all symbols) ===")
    for row in summary.get("top_by_win_rate", []):
        m = row["aggregate_metrics"]
        print(
            f"#{row['rank']:>2}  {row['strategy']:<20}  "
            f"ret={m['total_return']:+.2%}  wr={m['win_rate']:.1%}  "
            f"pf={m['profit_factor']:.2f}  dd={m['max_drawdown']:.1%}  "
            f"sh={m['sharpe']:.2f}  trades={m['trade_count']}  "
            f"symbols={row['symbol_count']}"
        )
    print("\n=== Top 10 by return (qualified across all symbols) ===")
    for row in summary.get("top_by_return", []):
        m = row["aggregate_metrics"]
        print(
            f"#{row['rank']:>2}  {row['strategy']:<20}  "
            f"ret={m['total_return']:+.2%}  wr={m['win_rate']:.1%}  "
            f"pf={m['profit_factor']:.2f}  dd={m['max_drawdown']:.1%}  "
            f"sh={m['sharpe']:.2f}  trades={m['trade_count']}  "
            f"symbols={row['symbol_count']}"
        )


def main(argv=None) -> int:
    setup_logging()
    parser = argparse.ArgumentParser(description="Trading-ML strategy search")
    parser.add_argument("--symbols")
    parser.add_argument("--provider", choices=["yfinance", "alpaca"])
    parser.add_argument("--interval", choices=["1m", "5m", "15m", "30m", "1h", "1d"])
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--no-ml", action="store_true")
    parser.add_argument("--ml", action="store_true")
    parser.add_argument("--max-combinations", type=int)
    parser.add_argument("--resume", metavar="RUN_ID")
    parser.add_argument("--non-interactive", action="store_true")
    args = parser.parse_args(argv)

    config = load_config()

    if args.resume:
        state = RunState(args.resume)
        if not state.data.get("config"):
            print(f"no state for run {args.resume}")
            return 1
        config = state.data["config"]
        run_id = args.resume
    else:
        run_id = None
        if args.symbols:
            config["symbols"] = [s.strip() for s in args.symbols.split(",") if s.strip()]
        if args.provider:
            config["provider"] = args.provider
        if args.interval:
            config["interval"] = args.interval
        if args.start:
            config["period"]["start"] = args.start
        if args.end:
            config["period"]["end"] = args.end
        if args.max_combinations:
            config["max_combinations"] = args.max_combinations
        if args.ml:
            config.setdefault("ml", {})["enabled"] = True
        if args.no_ml:
            config.setdefault("ml", {})["enabled"] = False

        flags_given = any([args.symbols, args.interval, args.start, args.end])
        if not flags_given and not args.non_interactive and sys.stdin.isatty():
            config = interactive(config)

    print(f"Running with: symbols={config['symbols']} provider={config['provider']} "
          f"interval={config['interval']} period={config['period']} "
          f"ml={config.get('ml', {}).get('enabled', False)}")

    # simple progress printer
    def _print_event(run_id: str, ev: dict) -> None:
        t = ev.get("type")
        if t == "progress":
            done, total = ev["done"], ev["total"]
            eta = ev.get("eta_s")
            rate = ev.get("rate_per_s", 0)
            eta_s = f"{eta:.0f}s" if eta else "-"
            pct = (done / total * 100) if total else 0
            print(f"\r  {done}/{total} ({pct:.1f}%)  {rate:.1f}/s  eta={eta_s}   ", end="")
        elif t == "status":
            print(f"\n[status] {ev.get('status')}")
        elif t == "phase":
            print(f"\n[phase] {ev.get('phase')}")
        elif t == "data_summary":
            print(f"[data] {ev['data_summary']}")

    def publish(rid: str, ev: dict) -> None:
        BUS.publish(rid, ev)
        _print_event(rid, ev)

    summary = run_optimization(config, run_id=run_id, publish=publish)
    print()
    print_top(summary)
    print(f"\nResults saved to: results/{summary['run_id']}_*.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
