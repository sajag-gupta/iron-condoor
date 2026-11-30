"""Streamlit workspace for existing reports and reproducible historical runs."""
from dataclasses import replace
import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from condor.analytics import bootstrap, metrics, period_returns
from condor.config import load, variations
from condor.engine import Market, run

ROOT = Path(__file__).resolve().parent
PUBLISHED = ROOT / "results" / "primary"
METADATA = PUBLISHED / "run.json"
PUBLISHED_RUN = json.loads(METADATA.read_text()) if METADATA.exists() else {}

st.set_page_config(page_title="NIFTY Iron Condor Research", page_icon="📈", layout="wide")
st.title("NIFTY Iron Condor Research")
st.caption("Monthly NIFTY 50 options · NSE end-of-day history · INR")
st.info("Signals use the prior close. NSE daily OHLC cannot identify 3:15 PM fills or intraday exits. "
        "Margin and slippage are estimates.")


@st.cache_data(show_spinner=False)
def table(folder, name):
    try:
        return pd.read_csv(folder / f"{name}.csv")
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return pd.DataFrame()


def csv_download(name, frame):
    st.download_button(f"Download {name}", frame.to_csv(index=False).encode(), f"{name}.csv", "text/csv")


with st.sidebar:
    st.header("Historical run")
    cfg = load()
    saved = variations(cfg)
    strategy = st.selectbox("Strategy", saved.keys())
    cfg = saved[strategy]
    start = st.date_input("Start date", pd.Timestamp(PUBLISHED_RUN.get("start", "2024-12-01")))
    end = st.date_input("End date", pd.Timestamp(PUBLISHED_RUN.get("end", "2026-11-30")))
    capital = st.number_input("Starting capital (₹)", min_value=1000, value=int(cfg.capital), step=10000)
    lots = st.number_input("Lots per position", min_value=1, max_value=30, value=cfg.lots)
    with st.expander("Strategy and fills", expanded=True):
        entry = st.slider("Entry DTE", 25, 65, cfg.entry_dte)
        exit_dte = st.slider("Exit DTE", 1, 24, cfg.exit_dte)
        short = st.slider("Short absolute delta", .10, .60, cfg.short_delta, .01)
        long = st.slider("Long absolute delta", .03, .45, cfg.long_delta, .01)
        target = st.slider("Profit target (% of credit)", 10, 100, int(100 * cfg.target)) / 100
        stop = st.slider("Stop (% of credit)", 25, 200, int(100 * cfg.stop)) / 100
        slippage = st.number_input("Minimum slippage per leg (points)", min_value=0., value=cfg.slippage_points)
        fill = st.selectbox("Execution reference", ["close", "open"])
        greeks = st.selectbox("Delta source preference", ["exchange", "model"])
    cache_path = st.text_input("Cache directory", "data/nse")
    execute = st.button("Run backtest", type="primary")

if execute:
    try:
        selected = replace(cfg, capital=capital, lots=lots, entry_dte=entry, exit_dte=exit_dte,
                           short_delta=short, long_delta=long, target=target, stop=stop,
                           slippage_points=slippage, fill_at=fill, greeks=greeks)
        first, last = pd.Timestamp(start), pd.Timestamp(end)
        if last < first:
            raise ValueError("End date must follow the start date.")
        with st.spinner("Validating sessions and running the backtest…"):
            market = Market(ROOT / cache_path, first - pd.Timedelta(days=45), last)
            coverage = market.coverage.loc[market.coverage.date.between(first, last)]
            if coverage.status.ne("ok").any():
                missing = coverage.loc[coverage.status.ne("ok"), "date"].dt.strftime("%Y-%m-%d")
                raise ValueError(f"Missing {len(missing)} exchange sessions. First missing date is {missing.iloc[0]}. "
                                 "Download the selected range before running.")
            result = run(market, selected, first, last)
            monthly = period_returns(result.equity, selected.capital)
            st.session_state.custom = {
                "comparison": pd.DataFrame([{"strategy": strategy, **metrics(result, selected, first, last)}]),
                "equity": result.equity.reset_index(), "trades": result.trades, "coverage": coverage,
                "monthly_returns": monthly.reset_index(names="month_end"),
                "bootstrap": bootstrap(monthly[(monthly.index.to_period("M").start_time >= first) &
                                               (monthly.index <= last)], selected.capital),
                "label": f"Custom run · {strategy} · {start} to {end}",
            }
    except (ValueError, OSError) as exc:
        st.error(str(exc))

custom = st.session_state.get("custom")
if custom and st.button("Restore published results"):
    del st.session_state.custom
    st.rerun()

if custom:
    def read(name):
        return custom.get(name, pd.DataFrame())
    details = custom["bootstrap"]
    st.subheader(custom["label"])
else:
    def read(name):
        return table(PUBLISHED, name)
    if PUBLISHED_RUN:
        st.subheader(f"Published study · {PUBLISHED_RUN['start']} to {PUBLISHED_RUN['end']}")
    detail_path = PUBLISHED / "bootstrap.json"
    details = json.loads(detail_path.read_text()) if detail_path.exists() else {}

summary = read("comparison")
if summary.empty:
    st.warning("Run a backtest with a populated NSE cache to see results.")
    st.stop()

original = summary.iloc[0]
cards = st.columns(5)
cards[0].metric("Net P&L", f"₹{original.net_pnl:,.0f}")
cards[1].metric("CAGR", f"{original.cagr:.2%}")
cards[2].metric("Max drawdown", f"{original.max_drawdown_pct:.2%}")
cards[3].metric("Closed trades", f"{original.closed_trades:.0f}")
cards[4].metric("Peak estimated margin", f"₹{original.peak_margin_estimate:,.0f}")

overview, compare, ledger, risk, quality = st.tabs(["Performance", "Strategies", "Trade ledger", "Risk", "Data coverage"])
with overview:
    equity = read("equity")
    if not equity.empty:
        st.plotly_chart(px.line(equity, x="date", y="equity", labels={"equity": "Equity (₹)"}))
        st.plotly_chart(px.area(equity, x="date", y="drawdown_pct", labels={"drawdown_pct": "Drawdown"}).update_yaxes(tickformat=".1%"))
    months = read("monthly_returns")
    if not months.empty:
        dt = pd.to_datetime(months.month_end)
        grid = months.assign(year=dt.dt.year, month=dt.dt.month).pivot(index="year", columns="month", values="return_pct")
        fig = px.imshow(grid, color_continuous_scale="RdYlGn", color_continuous_midpoint=0,
                        labels={"color": "Monthly return"}, aspect="auto", text_auto=".1%")
        fig.update_coloraxes(colorbar_tickformat=".0%")
        st.plotly_chart(fig)

with compare:
    cols = ["strategy", "closed_trades", "net_pnl", "roi", "cagr", "max_drawdown_pct", "win_rate",
            "profit_factor", "tp_exits", "sl_exits", "dte_exits"]
    st.dataframe(summary[cols], hide_index=True)
    csv_download("strategy_comparison", summary)
    walk = read("walk_forward")
    if not walk.empty:
        st.subheader("Chronological validation")
        st.dataframe(walk, hide_index=True)

with ledger:
    trades = read("trades")
    all_trades = read("all_trades")
    if not all_trades.empty:
        strategy_filter = st.selectbox("Ledger strategy", all_trades.strategy.unique())
        trades = all_trades.loc[all_trades.strategy.eq(strategy_filter)].reset_index(drop=True)
    if not trades.empty:
        st.dataframe(trades, hide_index=True)
        index = st.selectbox("Inspect trade", trades.index, format_func=lambda i: f"{i + 1}. {trades.loc[i, 'entry_date']}")
        st.dataframe(trades.loc[index].astype(str).rename("Value").to_frame())
        csv_download("trade_ledger", trades)
    else:
        st.write("No closed trades in this run.")

with risk:
    st.subheader("Historical bootstrap")
    st.caption("Three-month blocks. Simulated frequencies describe resamples of the observed history.")
    if details:
        fields = ["p_annual_loss", "p_annual_ge_15pct", "p_annual_ge_20pct", "p_annual_ge_25pct"]
        risk_cards = st.columns(4)
        for box, metric, label in zip(risk_cards, fields, ["Annual loss", "At least 15%", "At least 20%", "At least 25%"]):
            box.metric(label, f"{details[metric]:.1%}")
        st.json(details)
    else:
        st.write("At least 18 complete months are required for the bootstrap.")
    for name, title in [("regimes", "Market regimes"), ("sensitivity", "Parameter and capital sensitivity")]:
        frame = read(name)
        if not frame.empty:
            st.subheader(title)
            st.dataframe(frame, hide_index=True)

with quality:
    coverage = read("coverage")
    status_file = ROOT / "results" / "requested_coverage.json"
    if not custom and status_file.exists():
        status = json.loads(status_file.read_text())
        if status["missing_sessions"]:
            dates = ", ".join(x["date"] for x in status["missing_sessions"])
            st.warning(f"Requested window: {status['verified_sessions']}/{status['expected_sessions']} sessions. Missing NSE F&O: {dates}.")
    if not coverage.empty:
        metrics_boxes = st.columns(3)
        metrics_boxes[0].metric("Expected sessions", len(coverage))
        metrics_boxes[1].metric("Validated sessions", int(coverage.status.eq("ok").sum()))
        metrics_boxes[2].metric("NCL delta reports", int(coverage.delta.eq("available").sum()))
        st.dataframe(coverage, hide_index=True)
        csv_download("data_coverage", coverage)
