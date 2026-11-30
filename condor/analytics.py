"""Performance, chronological validation, and descriptive scenario analysis."""
from dataclasses import replace

import numpy as np
import pandas as pd

from condor.config import variations
from condor.engine import run


def period_returns(equity, capital, frequency="ME"):
    closes = equity.equity.resample(frequency).last().dropna()
    prior = closes.shift(1, fill_value=capital)
    return pd.DataFrame({"pnl_rupees": closes - prior, "return_pct": closes / prior - 1, "closing_equity": closes})


def recovery(equity, capital):
    deepest_date = equity.drawdown_rupees.idxmin()
    peak = equity.loc[deepest_date, "peak"]
    previous = equity.loc[:deepest_date]
    prior_peak = previous.index[previous.equity.ge(peak)]
    start = prior_peak[-1] if len(prior_peak) else equity.index[0]
    subsequent = equity.loc[deepest_date:]
    recovered = subsequent.index[subsequent.equity.ge(peak)]
    if deepest_date == start:
        return 0, True
    return ((recovered[0] if len(recovered) else equity.index[-1]) - start).days, bool(len(recovered))


def metrics(result, cfg, start, end):
    equity, trades = result.equity, result.trades
    sessions = equity.equity
    daily = sessions / sessions.shift(1, fill_value=cfg.capital) - 1
    downside = np.sqrt(np.mean(np.minimum(daily, 0) ** 2))
    years = ((pd.Timestamp(end) - pd.Timestamp(start)).days + 1) / 365.2425
    final = float(sessions.iloc[-1])
    cagr = (final / cfg.capital) ** (1 / years) - 1 if final > 0 else np.nan
    pnl = trades.net_pnl if len(trades) else pd.Series([], dtype=float)
    profits, losses = pnl[pnl.gt(0)], pnl[pnl.lt(0)]
    loss_flags = pnl.lt(0)
    streak = loss_flags.groupby((~loss_flags).cumsum()).sum().max() if len(pnl) else 0
    rec, recovered = recovery(equity, cfg.capital)
    stats = {
        "closed_trades": len(trades), "open_positions": int(result.open_position is not None),
        "gross_realized_pnl": float(trades.gross_pnl.sum()) if len(trades) else 0,
        "net_realized_pnl": float(pnl.sum()), "unrealized_net_pnl": float(equity.unrealized_net.iloc[-1]),
        "net_pnl": final - cfg.capital, "final_equity": final, "roi": final / cfg.capital - 1,
        "cagr": cagr, "max_drawdown_rupees": -equity.drawdown_rupees.min(),
        "max_drawdown_pct": -equity.drawdown_pct.min(),
        "sharpe_zero_cash_rate": np.sqrt(252) * daily.mean() / daily.std() if daily.std() > 0 else np.nan,
        "sortino_zero_cash_rate": np.sqrt(252) * daily.mean() / downside if downside > 0 else np.nan,
        "calmar": cagr / -equity.drawdown_pct.min() if equity.drawdown_pct.min() < 0 else np.nan,
        "profit_factor": profits.sum() / -losses.sum() if len(losses) else np.nan,
        "win_rate": len(profits) / len(pnl) if len(pnl) else np.nan,
        "average_win": profits.mean(), "average_loss": losses.mean(), "longest_loss_streak": int(streak),
        "best_trade": pnl.max(), "worst_trade": pnl.min(),
        "drawdown_recovery_calendar_days": rec, "drawdown_recovered": recovered,
        "average_margin_daily_estimate": equity.margin_estimate.mean(),
        "average_margin_when_open_estimate": equity.margin_estimate[equity.margin_estimate.gt(0)].mean(),
        "peak_margin_estimate": equity.margin_estimate.max(),
        "average_capital_utilisation": (equity.margin_estimate / equity.equity).mean(),
        "tp_exits": int(trades.exit_reason.eq("TP").sum()) if len(trades) else 0,
        "sl_exits": int(trades.exit_reason.eq("SL").sum()) if len(trades) else 0,
        "dte_exits": int(trades.exit_reason.eq("DTE").sum()) if len(trades) else 0,
        "fees": trades.fees.sum() if len(trades) else 0,
        "slippage": trades.slippage.sum() if len(trades) else 0,
        "transaction_costs_realized": (trades.fees + trades.slippage).sum() if len(trades) else 0,
        "stale_mark_sessions": int(equity.stale_mark.sum()),
    }
    return stats


def bootstrap(monthly, capital, simulations=25000, seed=230, block=3):
    # Fixed lot sizing makes sampled cash P&L additive. Monthly blocks keep adjacent months together.
    changes = monthly.pnl_rupees.to_numpy() / capital
    if len(changes) < 18:
        return {}
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, len(changes) - block + 1, (simulations, int(np.ceil(12 / block))))
    offsets = (starts[:, :, None] + np.arange(block)).reshape(simulations, -1)[:, :12]
    paths = np.column_stack([np.ones(simulations), 1 + changes[offsets].cumsum(axis=1)])
    returns = paths[:, -1] - 1
    peaks = np.maximum.accumulate(paths, axis=1)
    dd = (1 - paths / peaks).max(axis=1)
    return {"simulations": simulations, "observed_months": len(changes), "block_months": block,
            "p_annual_loss": np.mean(returns < 0), "p_annual_ge_15pct": np.mean(returns >= .15),
            "p_annual_ge_20pct": np.mean(returns >= .20), "p_annual_ge_25pct": np.mean(returns >= .25),
            "annual_roi_p05": np.quantile(returns, .05), "annual_roi_median": np.median(returns),
            "annual_roi_p95": np.quantile(returns, .95), "p_month_end_dd_ge_5pct": np.mean(dd >= .05),
            "p_month_end_dd_ge_10pct": np.mean(dd >= .10), "month_end_dd_p95": np.quantile(dd, .95)}


def regimes(trades):
    if trades.empty:
        return pd.DataFrame()
    data = trades.assign(
        volatility=np.select([trades.signal_india_vix.ge(20), trades.signal_india_vix.lt(20)],
                             ["VIX ≥ 20", "VIX < 20"], default="unknown"),
        trend=np.select([trades.signal_spot_return_20_sessions.abs().ge(.04),
                         trades.signal_spot_return_20_sessions.abs().lt(.04)],
                        ["20-session move ≥ 4%", "20-session move < 4%"], default="unknown"),
    )
    grouped = [data.groupby(key).net_pnl.agg(["count", "sum", "mean"]).rename_axis("regime").reset_index()
               .assign(factor=key) for key in ("volatility", "trend")]
    return pd.concat(grouped, ignore_index=True)


def comparison(market, cfg, start, end):
    result = {}
    for name, config in variations(cfg).items():
        execution = run(market, config, start, end)
        result[name] = (execution, metrics(execution, config, start, end))
    return result


def validation(market, cfg, start, end):
    # Calendar anchored, disjoint six-month validation windows. Each window trains on its preceding 12 months.
    reports = []
    cutoff = start + pd.DateOffset(months=12)
    while cutoff + pd.DateOffset(months=6) - pd.Timedelta(days=4) <= end:
        train_start = cutoff - pd.DateOffset(months=12)
        train_end = cutoff - pd.Timedelta(days=1)
        scheduled_test_end = cutoff + pd.DateOffset(months=6) - pd.Timedelta(days=1)
        test_end = min(scheduled_test_end, end)
        train = comparison(market, cfg, train_start, train_end)
        test = comparison(market, cfg, cutoff, test_end)
        eligible = {name: stats for name, (_, stats) in train.items() if stats["closed_trades"] >= 6}
        chosen = max(eligible, key=lambda name: eligible[name]["roi"]) if eligible else None
        for name, (_, stats) in test.items():
            reports.append({"train_start": train_start, "train_end": train_end, "test_start": cutoff,
                            "test_end": test_end, "test_end_truncated": test_end < scheduled_test_end, "strategy": name, "selected_on_train": name == chosen,
                            "train_roi": train[name][1]["roi"], "test_roi": stats["roi"],
                            "test_net_pnl": stats["net_pnl"], "test_closed_trades": stats["closed_trades"]})
        cutoff += pd.DateOffset(months=6)
    return pd.DataFrame(reports)


def sensitivities(market, cfg, start, end):
    changes = {
        "entry_40_dte": {"entry_dte": 40}, "entry_50_dte": {"entry_dte": 50},
        "exit_10_dte": {"exit_dte": 10}, "exit_21_dte": {"exit_dte": 21},
        "short_delta_25": {"short_delta": .25}, "short_delta_35": {"short_delta": .35},
        "strict_long_delta_15_to_17": {"long_delta": .16, "long_tolerance": .01},
        "long_delta_15": {"long_delta": .15}, "long_delta_19": {"long_delta": .19},
        "target_40pct": {"target": .40}, "target_60pct": {"target": .60},
        "stop_75pct": {"stop": .75}, "stop_125pct": {"stop": 1.25},
        "no_slippage": {"slippage_points": 0., "slippage_bps": 0.},
        "double_slippage": {"slippage_points": 2 * cfg.slippage_points, "slippage_bps": 2 * cfg.slippage_bps},
        "next_open_execution": {"fill_at": "open"},
        "model_delta_only": {"greeks": "model"},
        "lots_2": {"lots": 2}, "lots_3": {"lots": 3}, "lots_4": {"lots": 4},
    }
    outcomes = []
    for name, updates in changes.items():
        scenario = replace(cfg, **updates)
        report = run(market, scenario, start, end)
        outcomes.append({"scenario": name, **metrics(report, scenario, start, end),
                         "capital_rejections": int(report.events.status.eq("insufficient_capital").sum())})
    return pd.DataFrame(outcomes)
