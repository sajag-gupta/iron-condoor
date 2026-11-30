"""Deterministic delta selection and bounded-width hedge search."""
from dataclasses import dataclass
from itertools import product

import numpy as np

from condor.greeks import implied

DIRECTIONS = (-1, -1, 1, 1)
LEG_NAMES = ("short_call", "short_put", "long_call", "long_put")


@dataclass(frozen=True)
class Leg:
    side: str
    strike: float
    close: float
    lot: int
    delta: float
    delta_source: str
    iv: float

    @property
    def key(self):
        return self.strike, self.side


def execution_prices(prices, directions, cfg):
    return tuple(max(.05, price + direction * (cfg.slippage_points + price * cfg.slippage_bps / 10000))
                 for price, direction in zip(prices, directions, strict=True))


def wing_widths(legs):
    short_call, short_put, long_call, long_put = legs
    return long_call.strike - short_call.strike, short_put.strike - long_put.strike


def payoff(legs, prices):
    credit = sum(-sign * price for sign, price in zip(DIRECTIONS, prices, strict=True))
    return credit, max(wing_widths(legs)) - credit


def plausible_prices(legs, prices):
    values = prices[0] - prices[2], prices[1] - prices[3]
    maximum = max(wing_widths(legs))
    return all(-.050001 <= val <= width + .050001
               for val, width in zip(values, wing_widths(legs), strict=True)) and sum(values) <= maximum + .050001


def select(frame, spot, years, cfg):
    good = frame.loc[frame.volume.ge(cfg.min_volume) & frame.oi.ge(cfg.min_oi_lots * frame.lot)
                     & frame.close.gt(0)].copy()
    good = good.loc[(good.side.eq("CE") & good.strike.gt(spot)) |
                    (good.side.eq("PE") & good.strike.lt(spot))]
    chain = {"CE": [], "PE": []}
    for row in good.itertuples(index=False):
        iv, model_delta = implied(row.close, spot, row.strike, years, cfg.risk_free,
                                  cfg.dividend_yield, row.side == "CE")
        delta = getattr(row, "exchange_delta", np.nan)
        # Keep a single convention for the chain unless a specific contract has no exchange value.
        if cfg.greeks == "model" or not np.isfinite(delta):
            delta, source = model_delta, "BSM"
        else:
            source = "NCL"
        if np.isfinite(delta):
            chain[row.side].append(Leg(row.side, float(row.strike), float(row.close),
                                       int(row.lot), float(delta), source, float(iv)))

    shorts = {}
    for side, legs in chain.items():
        shorts[side] = [leg for leg in legs
                        if abs(abs(leg.delta) - cfg.short_delta) <= cfg.short_tolerance + 1e-10]
        if not shorts[side]:
            return None, "no_liquid_short_delta"

    def hedges(short, strike_direction):
        return [leg for leg in chain[short.side]
                if (leg.strike - short.strike) * strike_direction > 0
                and abs(leg.delta) < abs(short.delta) and leg.lot == short.lot
                and abs(abs(leg.delta) - cfg.long_delta) <= cfg.long_tolerance + 1e-10]

    short_pairs = [(sc, sp) for sc, sp in product(shorts["CE"], shorts["PE"]) if sc.lot == sp.lot]
    if not short_pairs:
        return None, "inconsistent_lots"
    best = None
    for sc, sp in short_pairs:
        short_error = abs(abs(sc.delta) - cfg.short_delta) + abs(abs(sp.delta) - cfg.short_delta)
        if best is not None and short_error > best[0][0]:
            continue
        for lc, lp in product(hedges(sc, 1), hedges(sp, -1)):
            legs = sc, sp, lc, lp
            closes = [leg.close for leg in legs]
            if not plausible_prices(legs, closes):
                continue
            credit, loss = payoff(legs, execution_prices(closes, DIRECTIONS, cfg))
            if credit <= 0 or loss <= 0 or loss > cfg.maximum_loss_multiple * credit:
                continue
            hedge_error = abs(abs(lc.delta) - cfg.long_delta) + abs(abs(lp.delta) - cfg.long_delta)
            rank = (short_error, hedge_error, loss / credit, tuple(leg.strike for leg in legs))
            if best is None or rank < best[0]:
                best = rank, legs
    return (best[1], None) if best else (None, "no_valid_hedges")
