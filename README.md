# NIFTY Iron Condor backtester

A reproducible, free research platform for one-lot monthly NIFTY 50 iron condors. The primary study uses exchange-published daily option closes, with a separate next-open execution sensitivity. Prices are historical observations and execution prices after slippage are estimates. The backtest is denominated in INR and excludes personal income tax and interest on idle cash.

- [Research findings](FINDINGS.md)
- [Strategy comparison](results/primary/comparison.csv)
- [Original trade ledger](results/primary/trades.csv)
- [All strategy trades](results/primary/all_trades.csv)
- [Exchange data coverage](results/primary/coverage.csv)
- [Public minute-data coverage audit](results/intraday_coverage.json)

## Run locally

Python 3.12 is recommended. Run commands from the repository root.

```bash
git clone https://github.com/sajag-gupta/iron-condoor.git
cd iron-condoor
python -m venv .venv
# Linux or macOS
source .venv/bin/activate
# Windows PowerShell uses .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pytest -q
streamlit run dashboard.py
```

The dashboard opens with the committed research results. To run against a fresh historical cache, download the archive and then execute the report. The download start date includes a 45-day warm-up for lagged signals and market regime classification. The requested end date needs an F&O and an index file for every scheduled session. If the final date is unavailable, use the last verified session and retain the full requested-window coverage record.

```bash
python -m condor.data --start 2024-10-17 --end 2026-11-30 --delta
python -m condor.report --start 2024-12-01 --end 2026-11-30 --output runs/primary
# Reproduce the study through its last available session when 30 November is missing.
python -m condor.report --start 2024-12-01 --end 2026-11-27 --output runs/primary
python -m condor.data --start 2021-10-17 --end 2024-10-16
python -m condor.report --start 2021-12-01 --end 2026-11-27 --output runs/extended
```

The downloader validates ZIP/CSV format, dates, duplicate keys, option type, nonnegative prices, volume and open interest, and lot size. Source URL and SHA-256 are stored alongside each compact Parquet file. The two NSE archive hosts are tried in order, transient failures retry, and missing days return a nonzero exit code. Reconcile the published primary report against fresh raw exchange files with `python -m condor.verify results/primary`. Download reruns retain cached reports. Exchange deltas are optional per date and reported separately. Download rates, margin, all fees, slippage and strategy settings can be overridden through the CLI, dashboard or a copy of [settings.json](settings.json), as applicable. The report accepts `--config PATH`, `--cache PATH` and `--quick`. The explicit `--allow-missing` flag is intended for diagnostics. Verify the coverage file before using any such run.

## Strategy and execution

| Setting | Primary assumption |
| --- | --- |
| Starting capital | ₹3,00,000 |
| Expiries | NIFTY monthly contracts identified by the exchange instrument name, with holiday-adjusted last Thursday for pre-UDiFF archives. Current listed expiry comes from each day's archive. |
| Entry | Closest open exchange session to 45 calendar DTE in the 40–50 DTE window, with ties going to the later day. Try remaining sessions within the window after a rejection. Earliest expiry gets priority if windows overlap. |
| Short calls and puts | Nearest *feasible* OTM pair to ±0.30 delta within ±0.025 absolute delta. |
| Long calls and puts | Target ±0.17 delta. The ±0.025 absolute tolerance permits nearby strikes when the target wings fail the risk constraint. A separate sensitivity restricts wings to 0.15–0.17 exactly. |
| Liquidity | Prior-session volume of at least 100 contracts and open interest of at least 100 lots on each leg. All four execution prices must be positive, present and compatible with the payoff bounds. Closing prices require positive traded volume on all legs. |
| Construction | All contracts share the expiry and the applicable board lot. Each hedge goes farther OTM, has smaller absolute delta, and must fit the hedge band. Candidates rank by combined short-delta error, combined hedge-delta error, risk-to-credit, then strike tuple. |
| Credit and loss limits | Credit after entry slippage must be positive. Use the wider of the call and put spreads to compute worst expiry payoff. Maximum loss before statutory fees is that width minus credit, at most twice credit. Recheck at the execution reference as a minimum-credit basket assumption. |
| Profit and stop | Primary thresholds are +50% and −100% of filled initial credit, using a combined closing mark before fees. The first observed trigger queues an exit for the next session. |
| Time exit | The last session on or before 15 calendar DTE, scheduled independently of marks. An earlier queued TP or SL retains priority. |
| Exposure | At most one active condor, no adjustments, and no same-expiry re-entry. Muhurat sessions count as observed sessions and can mark or close positions. Fresh entries avoid shortened special sessions. |
| Missing prices | A missing prior-session snapshot prevents new entries. An unobservable exit queues until the next valid price; stale daily marks and unresolved expiries are visible in the audit events. An open position at the end is marked at estimated liquidation value and reported separately from the closed-trade ledger. |

### Time resolution and fill assumptions

The full requested date range lacks verified free minute coverage. Neither 3:15 PM execution nor intraday threshold order can be inferred from daily leg OHLC. Strike selection and liquidity use the preceding session's data. After conditioning on the previous close, entries and queued exits use the next session's actual close as a reference. The open sensitivity uses the next session's reported opening prices. Opening and closing prints across legs may have different timestamps. A four-leg marketable basket with a credit limit is a simulation assumption. OPRA-style quoted spread, order-book depth, atomic fills and failed or partially filled orders are unobserved. The selected contract does not change based on the execution-session prices. No leg highs/lows are combined and no exit is booked at the trigger threshold. Overnight gaps and the additional session delay can materially change P&L.

When available the selector uses NSE Clearing Contract Delta factors, with puts made negative. BSM implied volatility and delta invert each observed prior close with European exercise, NIFTY spot, ACT/365, a 6.5% risk-free input and 1.2% dividend yield. These are configurable fixed model assumptions. The NCL/BSM source and BSM implied volatility are stored per leg. A model-only sensitivity tests dependence on changes in Greek-source coverage. UDiFF provides each contract's board lot directly, including expiry-specific differences. Legacy lot changes follow NSE/FAOP/61415. Before July 2024, the parser does not infer lot size from reported OI.

### Costs and capital

Modelled fills move 0.50 points plus 5 bps per leg against the trade. Costs include ₹20 brokerage per order, exchange charges including IPFT from October 2024 (pre-October broker rate is approximate), SEBI turnover charges, buy-side stamp duty, sell-side premium STT, and GST on brokerage, exchange and SEBI charges. The sell-side STT rate rises from 0.10% to 0.15% on 1 April 2026. The simulator uses continuous rupee estimates and broker contract notes may round or pass through charges differently.

Used margin is estimated as maximum payoff loss plus 2% of NIFTY notional per short leg. This is an illustrative portfolio proxy based in part on NSE Clearing's ELM schedule. Actual SPAN, broker funding policy, intraday margins, and margin on individual legs can differ. It is frozen per trade, uses the prior NIFTY close, and gates new orders against realized cash plus the required entry fees. Capital and performance are measured against the full ₹3 lakh. One through four lots are tested at the same starting capital, including capital rejections.

## Reports

`comparison.csv` includes the original rules and variants B–H as specified. `trades.csv` includes entry/exit dates and references, four strikes, their delta sources, commissions and taxes, estimated slippage, credits, trigger and realized P&L. `events.csv` records rejections and data exceptions. `equity.csv` has daily net liquidation equity, drawdown and margin. `monthly_returns.csv` and `yearly_returns.csv` use actual period-ending equity; first and last calendar years can be partial. CAGR uses ACT/365.2425. Sharpe and Sortino use a zero cash benchmark and 252 sessions per year. Drawdown duration refers to the maximum rupee drawdown and reports whether equity recovered.

The 12-month training and following six-month test windows step forward six months. Variant selection uses only the training window, and is suppressed if no candidate closes at least six trades. Each window is restarted with its own cash and a flat position. Resampling uses three-month blocks of fixed-lot historical P&L and a fixed random seed. Bootstraps estimate the distribution *conditional on the observed monthly sample* and use month-end drawdowns. High volatility is India VIX ≥20 before the trade. Trend is absolute NIFTY move ≥4% over the previous 20 sessions. The strategy comparison and one-variable perturbations are descriptive and do not establish a tradable optimum.

## Sources

- [NSE derivatives reports and NCL deltas](https://www.nseindia.com/all-reports-derivatives)
- [NSE archive](https://nsearchives.nseindia.com/) and [annual derivatives holidays](https://www.nseindia.com/api/holiday-master?type=trading)
- [2024 lot revision](https://nsearchives.nseindia.com/content/circulars/FAOP61415.pdf) and [November 2024 lot revision](https://nsearchives.nseindia.com/content/circulars/FAOP64625.pdf)
- [2025 expiry day revision](https://nsearchives.nseindia.com/content/circulars/FAOP68747.pdf)
- [NSE premium STT](https://www.nseindia.in/static/products-services/equity-derivatives-securities-transaction-tax), [NSE transaction charge and IPFT schedules](https://nsearchives.nseindia.com/content/circulars/FA73061.pdf), and [NCL margin FAQ](https://www.nseclearing.in/sites/default/files/2025-08/NCL%20-%20FAQ%20RISK%20MANAGEMENT.pdf)
- [Upstox-derived public minute archive](https://huggingface.co/datasets/Pavan2pk/nse-options-intraday) and [TradeMarkk public minute archive](https://huggingface.co/datasets/thetrademarkk/india-index-options-1m). The first archive was downloaded and checked against its published file fingerprints. The second archive's public partition inventory lacks the final months of the requested range.

Raw files and local caches are excluded from Git. Historical market prices are sourced at runtime. Use the provider's terms for downloading and redistributing data.
