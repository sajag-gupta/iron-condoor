"""Run the audited research suite and publish reproducible result tables."""
import argparse
import json
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from condor.analytics import bootstrap, comparison, period_returns, regimes, sensitivities, validation
from condor.config import load
from condor.engine import Market


def publish(market, cfg, output, start, end, allow_missing=False, extended=True):
    output.mkdir(parents=True, exist_ok=True)
    coverage = market.coverage.loc[market.coverage.date.between(start, end)]
    coverage.to_csv(output / "coverage.csv", index=False)
    missing = coverage.loc[coverage.status.ne("ok"), "date"].dt.strftime("%Y-%m-%d").tolist()
    if missing and not allow_missing:
        raise ValueError(f"Missing exchange sessions: {missing}. Check coverage.csv before reporting metrics.")
    description = {"start": str(start.date()), "end": str(end.date()),
                   "coverage_start_including_warmup": str(market.start.date()),
                   "expected_sessions": len(coverage), "missing_sessions": missing,
                   "ncl_report_sessions": int(coverage.delta.eq("available").sum()),
                   "execution_model": f"prior close signal, next {cfg.fill_at} execution (NSE EOD OHLC)",
                   "settings": asdict(cfg)}
    (output / "run.json").write_text(json.dumps(description, indent=2) + "\n")
    suite = comparison(market, cfg, start, end)
    pd.DataFrame([{"strategy": name, **stats} for name, (_, stats) in suite.items()]).to_csv(
        output / "comparison.csv", index=False)
    ledgers = [execution.trades.assign(strategy=name) for name, (execution, _) in suite.items()
               if not execution.trades.empty]
    all_trades = pd.DataFrame([row for ledger in ledgers for row in ledger.to_dict("records")])
    if not ledgers:
        all_trades = pd.DataFrame(columns=["strategy", "entry_date", "exit_date", "net_pnl"])
    all_trades.to_csv(output / "all_trades.csv", index=False)
    original = suite["Original"][0]
    original.trades.to_csv(output / "trades.csv", index=False)
    original.events.to_csv(output / "events.csv", index=False)
    original.equity.to_csv(output / "equity.csv")
    months = period_returns(original.equity, cfg.capital)
    months.to_csv(output / "monthly_returns.csv", index_label="month_end")
    period_returns(original.equity, cfg.capital, "YE").to_csv(output / "yearly_returns.csv", index_label="year_end")
    regimes(original.trades).to_csv(output / "regimes.csv", index=False)
    full_months = months.loc[(months.index.to_period("M").start_time >= start) & (months.index <= end)]
    (output / "bootstrap.json").write_text(json.dumps(bootstrap(full_months, cfg.capital), indent=2) + "\n")
    if original.open_position:
        (output / "open_position.json").write_text(json.dumps(asdict(original.open_position), default=str, indent=2))
    elif (output / "open_position.json").exists():
        (output / "open_position.json").unlink()
    if extended:
        validation(market, cfg, start, end).to_csv(output / "walk_forward.csv", index=False)
        sensitivities(market, cfg, start, end).to_csv(output / "sensitivity.csv", index=False)
    return suite


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2024-12-01")
    parser.add_argument("--end", default="2026-11-30")
    parser.add_argument("--cache", type=Path, default=Path("data/nse"))
    parser.add_argument("--output", type=Path, default=Path("runs/primary"))
    parser.add_argument("--config", type=Path)
    parser.add_argument("--allow-missing", action="store_true")
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    start, end = pd.Timestamp(args.start), pd.Timestamp(args.end)
    market = Market(args.cache, start - pd.Timedelta(days=45), end)
    suite = publish(market, load(args.config), args.output, start, end, args.allow_missing, not args.quick)
    print(pd.DataFrame([{"strategy": name, "trades": s["closed_trades"], "net": s["net_pnl"],
                         "cagr": s["cagr"]} for name, (_, s) in suite.items()]).to_string(index=False))


if __name__ == "__main__":
    main()
