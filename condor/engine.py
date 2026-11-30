"""Chronological, next-session execution with mark-to-market equity and an audit trail."""
from dataclasses import dataclass
from functools import cached_property
import json

import numpy as np
import pandas as pd

from condor.calendar import is_special, monthly, sessions
from condor.config import charges
from condor.selection import DIRECTIONS, LEG_NAMES, execution_prices, payoff, plausible_prices, select

EXIT_DIRECTIONS = tuple(-sign for sign in DIRECTIONS)


class Market:
    def __init__(self, cache, start, end):
        self.cache = cache
        self.start, self.end = pd.Timestamp(start), pd.Timestamp(end)
        self.days = sessions(self.start, self.end)
        self.by_day = {}
        coverage = []
        for day in self.days:
            key = day.date().isoformat()
            path = cache / f"{key}.json"
            parquet = path.with_suffix(".parquet")
            meta = json.loads(path.read_text()) if path.exists() else {}
            status = "ok" if parquet.exists() and meta.get("spot") and not meta.get("error") else "missing"
            if status == "ok":
                self.by_day[day] = Snapshot(day, parquet, meta)
            coverage.append({"date": day, "status": status, "special": is_special(day),
                             "delta": "available" if meta.get("delta") else "missing",
                             "spot": meta.get("spot"), "vix": meta.get("vix"),
                             "option_rows": meta.get("rows"),
                             "option_url": meta.get("option", {}).get("url"),
                             "option_sha256": meta.get("option", {}).get("sha256"),
                             "index_sha256": meta.get("index", {}).get("sha256"),
                             "delta_sha256": meta.get("delta", {}).get("sha256"),
                             "error": meta.get("error")})
        self.coverage = pd.DataFrame(coverage)
        self.entry_cache = {}
        self.vol = self.coverage.set_index("date").vix
        self.moves = self.coverage.set_index("date").spot.pct_change(20, fill_method=None)


@dataclass
class Snapshot:
    day: pd.Timestamp
    parquet: object
    meta: dict

    @cached_property
    def chain(self):
        return pd.read_parquet(self.parquet)

    @cached_property
    def monthly_chain(self):
        return monthly(self.chain, self.day)

    @cached_property
    def keyed(self):
        return self.chain.set_index(["expiry", "strike", "side"]).sort_index()

    def prices(self, expiry, legs, field, quantity=None):
        rows = self.keyed.reindex([(expiry, *leg.key) for leg in legs])
        values = rows[field]
        lot_matches = (rows.lot.eq([leg.lot for leg in legs]) if quantity is None
                       else quantity % rows.lot == 0)
        if not (values.gt(0) & lot_matches).all():
            return None
        if field == "close" and not rows.volume.gt(0).all():
            return None
        prices = tuple(values)
        return prices if plausible_prices(legs, prices) else None


@dataclass
class Position:
    expiry: pd.Timestamp
    entry: pd.Timestamp
    signal_day: pd.Timestamp
    scheduled_exit: pd.Timestamp
    legs: tuple
    entry_raw: tuple
    entry_fills: tuple
    credit: float
    max_loss: float
    quantity: int
    margin: float
    fees: dict
    vix: float
    move_20d: float
    mark: float = 0.0
    marked_on: pd.Timestamp | None = None
    pending: str | None = None
    trigger_day: pd.Timestamp | None = None
    trigger_pnl: float = np.nan


@dataclass
class Result:
    trades: pd.DataFrame
    equity: pd.DataFrame
    events: pd.DataFrame
    open_position: Position | None


def deadline(expiry, exit_dte):
    cutoff = expiry - pd.Timedelta(days=exit_dte)
    return sessions(cutoff - pd.Timedelta(days=10), cutoff)[-1]


def entry_ready(day, expiry, cfg):
    dte = (expiry - day).days
    if not cfg.entry_dte - cfg.entry_tolerance <= dte <= cfg.entry_dte + cfg.entry_tolerance:
        return False
    ideal = expiry - pd.Timedelta(days=cfg.entry_dte)
    window = sessions(ideal - pd.Timedelta(days=cfg.entry_tolerance),
                      ideal + pd.Timedelta(days=cfg.entry_tolerance))
    # Schedule using the published calendar only. Resolve equal distance toward the later date.
    first = min(window, key=lambda session: (abs((session - ideal).days), -session.value))
    return day >= first


def margin_proxy(max_loss, spot, quantity, cfg):
    return max_loss + 2 * cfg.margin_elm_per_short * spot * quantity


def ledger(position, day, raw, fills, reason, cfg):
    quantity = position.quantity
    gross = sum((e - x) * -s for e, x, s in zip(position.entry_raw, raw, DIRECTIONS, strict=True)) * quantity
    after_slippage = position.credit - payoff(position.legs, fills)[0] * quantity
    exit_fees = charges(fills, EXIT_DIRECTIONS, quantity, day, cfg)
    breakdown = {f"fee_{key}": value + exit_fees[key] for key, value in position.fees.items()}
    fees = sum(breakdown.values())
    row = {
        "signal_date": position.signal_day, "entry_date": position.entry, "exit_date": day,
        "expiry": position.expiry, "scheduled_exit": position.scheduled_exit, "trigger_date": position.trigger_day,
        "entry_dte": (position.expiry - position.entry).days, "exit_dte": (position.expiry - day).days,
        "exit_reason": reason, "fill_at": cfg.fill_at, "lot_size": position.legs[0].lot, "quantity": quantity,
        "net_credit_rupees": position.credit, "max_loss_rupees": position.max_loss,
        "max_loss_to_credit": position.max_loss / position.credit, "margin_estimate": position.margin,
        "trigger_gross_pnl": position.trigger_pnl, "gross_pnl": gross, "fees": fees,
        "slippage": gross - after_slippage, "net_pnl": after_slippage - fees, **breakdown,
        "signal_india_vix": position.vix, "signal_spot_return_20_sessions": position.move_20d,
    }
    for name, leg, ep, xp, ef, xf in zip(LEG_NAMES, position.legs, position.entry_raw, raw,
                                          position.entry_fills, fills, strict=True):
        row.update({f"{name}_strike": leg.strike, f"{name}_signal_close": leg.close,
                    f"{name}_delta": leg.delta, f"{name}_delta_source": leg.delta_source,
                    f"{name}_bsm_iv": leg.iv, f"{name}_entry_reference": ep,
                    f"{name}_exit_reference": xp, f"{name}_entry_fill": ef, f"{name}_exit_fill": xf})
    return row


def run(market, cfg, start=None, end=None):
    start = pd.Timestamp(start) if start is not None else market.start
    end = pd.Timestamp(end) if end is not None else market.end
    days = market.days[(market.days >= start) & (market.days <= end)]
    if not len(days) or start < market.start or end > market.end:
        raise ValueError("Backtest period is outside loaded market coverage")
    trades, marks, events = [], [], []
    def event(day, status, expiry=None):
        events.append({"date": day, "expiry": expiry, "status": status})

    closed_cash = cfg.capital
    position = None
    traded = set()
    prior_index = market.days.get_loc(days[0]) - 1
    previous = market.days[prior_index] if prior_index >= 0 else None
    for day in days:
        snapshot = market.by_day.get(day)
        prior = market.by_day.get(previous)
        previous = day
        if snapshot is None:
            event(day, "missing_session")
        if position:
            if day > position.expiry:
                event(day, "expired_unresolved", position.expiry)
            due = day >= position.scheduled_exit
            if snapshot and (position.pending or due):
                raw = snapshot.prices(position.expiry, position.legs, cfg.fill_at, position.quantity)
                if raw is not None and day <= position.expiry:
                    fills = execution_prices(raw, EXIT_DIRECTIONS, cfg)
                    row = ledger(position, day, raw, fills, position.pending or "DTE", cfg)
                    trades.append(row)
                    closed_cash += row["net_pnl"]
                    position = None
                else:
                    event(day, "exit_execution_price_missing", position.expiry)
        if not position and snapshot and prior and not is_special(day):
            expiries = prior.monthly_chain.expiry.unique()
            candidates = sorted(pd.Timestamp(x) for x in expiries if pd.Timestamp(x) not in traded
                                and entry_ready(day, pd.Timestamp(x), cfg))
            if candidates:
                expiry = candidates[0]
                selection_key = (prior.day, expiry, cfg.short_delta, cfg.long_delta, cfg.short_tolerance,
                                 cfg.long_tolerance, cfg.min_volume, cfg.min_oi_lots, cfg.risk_free,
                                 cfg.dividend_yield, cfg.greeks, cfg.slippage_points,
                                 cfg.slippage_bps, cfg.maximum_loss_multiple)
                if selection_key not in market.entry_cache:
                    chain = prior.monthly_chain.loc[prior.monthly_chain.expiry.eq(expiry)]
                    market.entry_cache[selection_key] = select(
                        chain, prior.meta["spot"], (expiry - prior.day).days / 365, cfg)
                legs, rejection = market.entry_cache[selection_key]
                if legs:
                    raw = snapshot.prices(expiry, legs, cfg.fill_at)
                    if raw is None:
                        rejection = "entry_execution_price_missing"
                    else:
                        fills = execution_prices(raw, DIRECTIONS, cfg)
                        credit, loss = payoff(legs, fills)
                        if credit <= 0 or loss <= 0 or loss > cfg.maximum_loss_multiple * credit:
                            rejection = "entry_credit_limit"
                        else:
                            qty = legs[0].lot * cfg.lots
                            fees = charges(fills, DIRECTIONS, qty, day, cfg)
                            margin = margin_proxy(loss * qty, prior.meta["spot"], qty, cfg)
                            if margin + sum(fees.values()) > closed_cash:
                                rejection = "insufficient_capital"
                            else:
                                position = Position(expiry, day, prior.day, deadline(expiry, cfg.exit_dte), legs,
                                                    raw, fills, credit * qty, loss * qty, qty, margin, fees,
                                                    float(prior.meta["vix"]), market.moves.get(prior.day, np.nan),
                                                    mark=credit * qty, marked_on=None)
                                traded.add(expiry)
                                event(day, "entry", expiry)
                if rejection:
                    event(day, rejection, expiry)
        if position and snapshot:
            raw_mark = snapshot.prices(position.expiry, position.legs, "close", position.quantity)
            if raw_mark is not None:
                position.mark = payoff(position.legs, raw_mark)[0] * position.quantity
                position.marked_on = day
                gross_mark_pnl = position.credit - position.mark
                liquidate = execution_prices(raw_mark, EXIT_DIRECTIONS, cfg)
                equity_pnl = (position.credit - payoff(position.legs, liquidate)[0] * position.quantity
                              - sum(charges(liquidate, EXIT_DIRECTIONS, position.quantity, day, cfg).values())
                              - sum(position.fees.values()))
                if not position.pending and (day != position.entry or cfg.fill_at == "open"):
                    if gross_mark_pnl <= -cfg.stop * position.credit:
                        position.pending = "SL"
                    elif gross_mark_pnl >= cfg.target * position.credit:
                        position.pending = "TP"
                    if position.pending:
                        position.trigger_day, position.trigger_pnl = day, gross_mark_pnl
            else:
                event(day, "close_mark_missing", position.expiry)
        if not position:
            equity_pnl = 0.0
        elif position.marked_on is None:
            equity_pnl = -sum(position.fees.values())
        marks.append({"date": day, "equity": closed_cash + equity_pnl, "cash_closed": closed_cash,
                      "unrealized_net": equity_pnl, "margin_estimate": position.margin if position else 0,
                      "stale_mark": bool(position and position.marked_on != day)})
    frame = pd.DataFrame(marks).set_index("date")
    frame["peak"] = frame.equity.cummax().clip(lower=cfg.capital)
    frame["drawdown_rupees"] = frame.equity - frame.peak
    frame["drawdown_pct"] = frame.equity / frame.peak - 1
    return Result(pd.DataFrame(trades), frame, pd.DataFrame(events, columns=["date", "expiry", "status"]),
                  position)
