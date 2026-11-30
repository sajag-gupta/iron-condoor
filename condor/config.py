"""Typed strategy, fee, and execution assumptions."""
from dataclasses import dataclass, replace
import json
from pathlib import Path

import pandas as pd


@dataclass(frozen=True)
class Config:
    capital: float
    lots: int
    entry_dte: int
    entry_tolerance: int
    exit_dte: int
    short_delta: float
    long_delta: float
    short_tolerance: float
    long_tolerance: float
    target: float
    stop: float
    maximum_loss_multiple: float
    min_volume: int
    min_oi_lots: int
    slippage_points: float
    slippage_bps: float
    brokerage: float
    stt_before_oct_2024: float
    stt_from_oct_2024: float
    stt_from_apr_2026: float
    exchange_before_oct_2024: float
    exchange_from_oct_2024: float
    exchange_from_mar_2026: float
    sebi: float
    stamp: float
    gst: float
    margin_elm_per_short: float
    risk_free: float
    dividend_yield: float
    greeks: str
    fill_at: str

    def __post_init__(self):
        if not (0 <= self.exit_dte < self.entry_dte - self.entry_tolerance and self.entry_tolerance >= 0):
            raise ValueError("Exit DTE must be below the minimum entry DTE")
        if not (0 < self.long_delta < self.short_delta < 1 and 0 < self.target <= 1 and self.stop > 0):
            raise ValueError("Invalid deltas or exit thresholds")
        if self.capital <= 0 or int(self.lots) != self.lots or self.lots < 1:
            raise ValueError("Capital must be positive and lots a positive integer")
        if self.greeks not in {"exchange", "model"}:
            raise ValueError("Use exchange or model Greeks")
        if self.fill_at not in {"open", "close"}:
            raise ValueError("Fill at the next session open or close")
        fields = vars(self)
        if any(fields[k] < 0 for k in fields if k not in {"greeks", "fill_at", "risk_free", "dividend_yield"}):
            raise ValueError("Execution and cost assumptions cannot be negative")


def load(path=None):
    filename = Path(path) if path else Path(__file__).resolve().parent.parent / "settings.json"
    return Config(**json.loads(filename.read_text()))


VARIANTS = {
    "Original": {},
    "B": {"long_delta": .15},
    "C": {"short_delta": .25, "long_delta": .15},
    "D": {"short_delta": .20, "long_delta": .10},
    "E": {"stop": .75},
    "F": {"exit_dte": 21},
    "G": {"exit_dte": 10},
    "H": {"target": .40},
}


def variations(config):
    return {name: replace(config, **values) for name, values in VARIANTS.items()}


def charges(prices, sides, quantity, day, cfg):
    if day >= pd.Timestamp("2026-04-01"):
        stt = cfg.stt_from_apr_2026
    elif day >= pd.Timestamp("2024-10-01"):
        stt = cfg.stt_from_oct_2024
    else:
        stt = cfg.stt_before_oct_2024
    if day >= pd.Timestamp("2026-03-01"):
        exchange = cfg.exchange_from_mar_2026
    elif day >= pd.Timestamp("2024-10-01"):
        exchange = cfg.exchange_from_oct_2024
    else:
        exchange = cfg.exchange_before_oct_2024
    turnover = sum(prices) * quantity
    sales = sum(p for p, side in zip(prices, sides, strict=True) if side == -1) * quantity
    brokerage = cfg.brokerage * len(prices)
    exchange_fee = turnover * exchange
    sebi = turnover * cfg.sebi
    return {"brokerage": brokerage, "exchange": exchange_fee, "sebi": sebi, "stt": sales * stt,
            "stamp": (turnover - sales) * cfg.stamp, "gst": (brokerage + exchange_fee + sebi) * cfg.gst}
