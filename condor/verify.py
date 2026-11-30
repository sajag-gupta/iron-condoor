"""Independently reconcile the ledger and check a sample against fresh raw NSE files."""
import argparse
import csv
import hashlib
from io import BytesIO, TextIOWrapper
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
import requests

from condor.selection import LEG_NAMES


def raw_contracts(blob):
    with ZipFile(BytesIO(blob)) as archive:
        csv_file = next(name for name in archive.namelist() if name.lower().endswith(".csv"))
        with archive.open(csv_file) as source:
            rows = csv.DictReader(TextIOWrapper(source, encoding="utf-8-sig"))
            return {(row["FininstrmActlXpryDt"] or row["XpryDt"], float(row["StrkPric"]), row["OptnTp"]):
                    (float(row["OpnPric"]), float(row["ClsPric"]), int(row["NewBrdLotQty"]))
                    for row in rows if row["TckrSymb"] == "NIFTY" and row["FinInstrmTp"] == "IDO"}


def verify(folder):
    trades = pd.read_csv(folder / "trades.csv")
    coverage = pd.read_csv(folder / "coverage.csv").set_index("date")
    equity = pd.read_csv(folder / "equity.csv")
    metadata = json.loads((folder / "run.json").read_text())
    cfg = metadata["settings"]
    if trades.empty or coverage.status.ne("ok").any():
        raise ValueError("Verification requires executed trades and complete study-period coverage")
    leg_signs = np.array([1, 1, -1, -1])

    def columns(suffix):
        return trades[[f"{name}_{suffix}" for name in LEG_NAMES]].to_numpy()

    qty = trades.quantity.to_numpy()
    credit = columns("entry_fill") @ leg_signs
    width = np.maximum(trades.long_call_strike - trades.short_call_strike,
                       trades.short_put_strike - trades.long_put_strike)
    np.testing.assert_allclose(trades.net_credit_rupees, credit * qty, atol=.00001)
    np.testing.assert_allclose(trades.max_loss_rupees, (width - credit) * qty, atol=.00001)
    np.testing.assert_allclose(trades.gross_pnl, ((columns("entry_reference") - columns("exit_reference")) @ leg_signs) * qty,
                               atol=.00001)
    np.testing.assert_allclose(trades.net_pnl, trades.gross_pnl - trades.fees - trades.slippage, atol=.00001)
    np.testing.assert_allclose(equity.cash_closed.iloc[-1] - cfg["capital"], trades.net_pnl.sum(), atol=.00001)
    np.testing.assert_allclose(equity.equity, equity.cash_closed + equity.unrealized_net, atol=.00001)
    if not (trades.signal_date.lt(trades.entry_date).all()
            and trades.entry_dte.between(cfg["entry_dte"] - cfg["entry_tolerance"],
                                         cfg["entry_dte"] + cfg["entry_tolerance"]).all()
            and trades.max_loss_to_credit.le(cfg["maximum_loss_multiple"] + 1e-10).all()
            and trades.expiry.is_unique
            and trades.entry_date.iloc[1:].ge(trades.exit_date.shift(1).iloc[1:]).all()):
        raise ValueError("Lag, DTE, risk or exposure constraint violated")

    sampled = trades.iloc[sorted(set([0, len(trades) // 2, len(trades) - 1]))]
    fetched = {}
    checked = 0
    for trade in sampled.to_dict("records"):
        for action in ("entry", "exit"):
            date = trade[f"{action}_date"]
            if date not in fetched:
                source = coverage.loc[date]
                resp = requests.get(source.option_url, timeout=(8, 30))
                resp.raise_for_status()
                if hashlib.sha256(resp.content).hexdigest() != source.option_sha256:
                    raise ValueError(f"Raw archive fingerprint mismatch on {date}")
                fetched[date] = raw_contracts(resp.content)
            for i, name in enumerate(LEG_NAMES):
                side = "CE" if i % 2 == 0 else "PE"
                key = (trade["expiry"], trade[f"{name}_strike"], side)
                raw_open, raw_close, lot = fetched[date][key]
                expected = raw_close if cfg["fill_at"] == "close" else raw_open
                if not np.isclose(expected, trade[f"{name}_{action}_reference"]) or trade["quantity"] % lot:
                    raise ValueError(f"Leg audit failed for {key} on {date}")
                checked += 1
    return {"independently_reconciled_trades": len(trades), "fresh_raw_zip_files_compared": len(fetched),
            "raw_price_and_lot_checks": checked, "sampled_expiries": sampled.expiry.tolist(),
            "verified": ["source SHA-256", "raw contract prices and lot size", "entry DTE and signal lag",
                         "payoff bounds", "gross and net P&L", "cash/equity", "single-position constraint"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.report), indent=2))


if __name__ == "__main__":
    main()
