from dataclasses import replace
from io import BytesIO
import json
from zipfile import ZipFile

import pandas as pd
import pytest

from condor.analytics import bootstrap, metrics, period_returns
from condor.calendar import monthly, sessions
from condor.config import charges, load
from condor.data import delta_report, options
from condor.engine import Market, deadline, entry_ready, run
from condor.greeks import implied, theoretical
from condor.report import publish
from condor.selection import DIRECTIONS, execution_prices, payoff, select

DAY = pd.Timestamp("2025-07-14")
EXPIRY = pd.Timestamp("2025-08-28")
NORMAL = [160., 160., 65., 65.]
GAP = [390., 25., 160., 10.]


def chain(day, close=None, opened=None):
    return pd.DataFrame({
        "date": day, "expiry": EXPIRY, "side": ["CE", "PE", "CE", "PE"],
        "strike": [25150., 24850., 25450., 24550.],
        "name": ["NIFTY25AUG25150CE", "NIFTY25AUG24850PE", "NIFTY25AUG25450CE", "NIFTY25AUG24550PE"],
        "lot": [75] * 4, "volume": [1000] * 4, "oi": [75000] * 4,
        "exchange_delta": [.30, -.30, .17, -.17],
        "close": NORMAL if close is None else close,
        "open": NORMAL if opened is None else opened,
    })


def archive(cache, overrides=None, through="2025-08-20"):
    overrides = overrides or {}
    for day in sessions("2025-07-10", through):
        date = day.date().isoformat()
        override = overrides.get(date, {})
        if override is None:
            continue
        frame = chain(day, **override)
        frame.to_parquet(cache / f"{date}.parquet", index=False)
        (cache / f"{date}.json").write_text(json.dumps({"spot": 25000, "vix": 17, "rows": 4, "delta": {}}))
    return Market(cache, "2025-07-10", through)


def test_bsm_reproduces_iv_and_signed_delta():
    for call in (True, False):
        premium, delta = theoretical(25000, 25400, .13, .065, .012, .18, call)
        iv, recovered_delta = implied(premium, 25000, 25400, .13, .065, .012, call)
        assert iv == pytest.approx(.18)
        assert recovered_delta == pytest.approx(delta)
        assert (recovered_delta > 0) == call


def test_hedge_payoff_and_liquidity():
    cfg = load()
    legs, reason = select(chain(DAY), 25000, .125, cfg)
    assert reason is None
    assert [leg.strike for leg in legs] == [25150, 24850, 25450, 24550]
    assert payoff(legs, NORMAL) == (190, 110)
    adjusted = execution_prices(NORMAL, DIRECTIONS, cfg)
    assert payoff(legs, adjusted)[0] < 190
    assert select(chain(DAY).assign(volume=[1000, 1000, 10, 1000]), 25000, .125, cfg)[1] == "no_valid_hedges"
    assert select(chain(DAY), 25000, .125, replace(cfg, maximum_loss_multiple=.1))[0] is None
    assert select(chain(DAY).assign(open=9999), 25000, .125, cfg)[0] == legs


def test_monthly_identifier_and_entry_window():
    frame = pd.concat([chain(DAY), chain(DAY).assign(name="NIFTY2582125150CE")])
    assert len(monthly(frame, DAY)) == 4
    assert entry_ready(DAY, EXPIRY, load())
    assert not entry_ready(DAY - pd.Timedelta(days=1), EXPIRY, load())
    assert deadline(pd.Timestamp("2025-12-30"), 15) == pd.Timestamp("2025-12-15")
    assert deadline(pd.Timestamp("2025-11-25"), 11) == pd.Timestamp("2025-11-14")
    assert pd.Timestamp("2026-11-24") not in sessions("2026-11-23", "2026-11-26")
    assert pd.Timestamp("2026-02-01") in sessions("2026-02-01", "2026-02-01")


def test_costs_transition_and_gst():
    cfg = load()
    b = charges(NORMAL, DIRECTIONS, 75, pd.Timestamp("2025-06-13"), cfg)
    assert b["brokerage"] == 80
    assert b["stt"] == 24
    assert b["stamp"] == pytest.approx(.2925)
    assert b["exchange"] == pytest.approx(11.991375)
    assert b["gst"] == pytest.approx(.18 * (80 + b["exchange"] + b["sebi"]))
    assert charges(NORMAL, DIRECTIONS, 75, pd.Timestamp("2026-04-01"), cfg)["stt"] == 36


def test_dte_exit_cash_and_ledger(tmp_path):
    market = archive(tmp_path)
    cfg = load()
    test = run(market, cfg)
    row = test.trades.iloc[0]
    assert row.entry_date == DAY
    assert row.signal_date < DAY
    assert row.exit_date == pd.Timestamp("2025-08-13")
    assert row.exit_reason == "DTE"
    assert len(test.trades) == 1
    assert row.net_pnl == pytest.approx(row.gross_pnl - row.slippage - row.fees)
    assert test.equity.equity.iloc[-1] == pytest.approx(cfg.capital + row.net_pnl)
    assert row.margin_estimate > row.max_loss_rupees
    assert metrics(test, cfg, market.start, market.end)["closed_trades"] == 1


def test_next_open_gap_through_stop(tmp_path):
    # A 250-point closing debit breaches the stop; the following open costs 285 points.
    entry = [140., 140., 80., 80.]
    trigger = [420., 25., 180., 15.]
    next_open = [460., 25., 185., 15.]
    market = archive(tmp_path, {"2025-07-11": {"close": entry},
                                "2025-07-14": {"opened": entry, "close": entry},
                                "2025-07-15": {"close": trigger},
                                "2025-07-16": {"opened": next_open, "close": GAP}})
    cfg = replace(load(), fill_at="open")
    test = run(market, cfg)
    trade = test.trades.iloc[0]
    assert trade.exit_reason == "SL"
    assert trade.trigger_date == pd.Timestamp("2025-07-15")
    assert trade.exit_date == pd.Timestamp("2025-07-16")
    assert trade.net_pnl < trade.trigger_gross_pnl
    assert trade.net_pnl < -trade.net_credit_rupees


def test_next_close_tp_and_no_reentry(tmp_path):
    market = archive(tmp_path, {"2025-07-15": {"close": [70, 70, 30, 30]},
                                "2025-07-16": {"close": [100, 100, 40, 40]}})
    trades = run(market, load()).trades
    assert len(trades) == 1
    assert trades.iloc[0].exit_reason == "TP"
    assert trades.iloc[0].exit_date == pd.Timestamp("2025-07-16")
    assert trades.iloc[0].short_call_exit_reference == 100


def test_missing_session_rolls_exit_and_summary_refuses_gap(tmp_path):
    market = archive(tmp_path, {"2025-08-13": None})
    cfg = load()
    result = run(market, cfg)
    assert result.equity.loc["2025-08-13"].stale_mark
    assert result.trades.iloc[0].exit_date == pd.Timestamp("2025-08-14")
    assert result.trades.iloc[0].exit_reason == "DTE"
    with pytest.raises(ValueError, match="Missing exchange sessions"):
        publish(market, cfg, tmp_path / "report", market.start, market.end)


def test_margin_enforced(tmp_path):
    market = archive(tmp_path)
    result = run(market, replace(load(), capital=10000))
    assert result.trades.empty
    assert result.events.status.eq("insufficient_capital").any()
    assert result.equity.equity.eq(10000).all()


def test_zero_volume_close_cannot_override_model(tmp_path):
    market = archive(tmp_path)
    snapshot = market.by_day[DAY]
    snapshot.chain.loc[:, "volume"] = 0
    legs, _ = select(chain(DAY), 25000, .12, load())
    assert snapshot.prices(EXPIRY, legs, "close") is None
    assert snapshot.prices(EXPIRY, legs, "open") == tuple(NORMAL)


def test_parser_and_delta_metadata():
    raw = BytesIO()
    csv = (
        "TradDt,TckrSymb,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,FinInstrmNm,"
        "OpnPric,ClsPric,TtlTradgVol,OpnIntrst,NewBrdLotQty,FinInstrmTp\n"
        "2025-07-14,NIFTY,2025-08-28,2025-08-28,24850,PE,NIFTY25AUG24850PE,1,2,20,750,75,IDO\n"
    )
    with ZipFile(raw, "w") as zip_file:
        zip_file.writestr("test.csv", csv)
    assert options(raw.getvalue(), DAY).lot.item() == 75
    with pytest.raises(ValueError, match="Invalid date"):
        options(raw.getvalue(), DAY + pd.Timedelta(days=1))
    delta = b"Date,Symbol,Expiry day,Strike Price,Option Type,Delta Factor\n14-07-2025,NIFTY,28-08-2025,24850,PE,0.30\n"
    assert delta_report(delta, DAY).exchange_delta.item() == -.30


def test_bootstrap_and_month_pnl():
    equity = pd.DataFrame({"equity": 300000 + pd.Series(range(1, 25)).to_numpy() * 1000},
                          index=pd.date_range("2024-01-31", periods=24, freq="ME"))
    months = period_returns(equity, 300000)
    stats = bootstrap(months, 300000, simulations=50)
    assert stats["p_annual_loss"] == 0
    assert stats["annual_roi_median"] == pytest.approx(.04)
