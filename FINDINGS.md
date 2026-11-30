# NIFTY Iron Condor historical results

**The data give no support for a sustainable 20–25% annual return on ₹3 lakh.** The original rules earned 3.97% annualized in the primary study and 1.58% annualized in the five-year cross-check, after modeled transaction costs and before personal income tax. The best of the eight prespecified variants reached 7.25% in the primary window. Its subsequent held-out result was negative.

## Coverage and execution

The primary study spans **1 December 2024 to 27 November 2026**. All 494 exchange sessions in that span passed data validation. The requested period had 495 sessions. NSE published the 30 November index close, but its F&O archive and the mirror checked both returned 404 for the derivatives bhavcopy. The open December condor is marked as of 27 November. [Requested-date audit](results/requested_coverage.json) · [Session-level sources and hashes](results/primary/coverage.csv)

The original rules use full-session option closes as execution references. Signals use the previous close, and TP and SL orders execute at the following close. The next-open run is a separate sensitivity. The validated public minute archive ended on 21 July 2026, and the two-year study cannot establish 3:15 PM fills or intraday TP/SL behavior. The selection used exchange delta reports where available and price-implied BSM delta otherwise. Exchange reports were acquired for 259 of the 494 sessions. Margin is a payoff-plus-exposure estimate. [Methodology](README.md) · [Minute archive audit](results/intraday_coverage.json)

## Original strategy

| Metric | Result |
| --- | ---: |
| Gross realized P&L at exchange price references | +₹35,077 |
| Net realized P&L | +₹25,032 |
| Unrealized net P&L as of 27 November | −₹848 |
| **Net P&L including open mark** | **+₹24,184** |
| **Total ROI / CAGR** | **8.06% / 3.97%** |
| Worst observed drawdown | ₹29,447 / 9.02% |
| Drawdown recovery | 71 calendar days |
| Closed trades / wins | 17 / 12 (70.6%) |
| Average win / average loss | +₹7,748 / −₹13,590 |
| Best / worst realized trade | +₹12,849 / −₹21,413 |
| TP / SL / DTE exits | 9 / 3 / 5 |
| Sharpe / Sortino / Calmar | 0.45 / 0.63 / 0.44 |
| Profit factor | 1.37 |
| Longest losing streak | 1 trade |
| Fees / modeled slippage on closed trades | ₹4,693 / ₹5,352 |
| Peak / average estimated margin while open | ₹1,10,197 / ₹90,779 |
| Mean margin utilization across all sessions | 19.3% |

The original rejected 29 candidate sessions for lack of a valid hedge combination under the strike and risk rules, six for failure of the price-based credit limit, and one for missing executable prices. These counts can include repeat attempts for an expiry. Calendar 2025 returned **7.09%**. The 2026 partial year through 27 November returned **1.74%** on its starting equity. [Daily equity](results/primary/equity.csv) · [Monthly returns](results/primary/monthly_returns.csv) · [Yearly returns](results/primary/yearly_returns.csv) · [Entry and data events](results/primary/events.csv)

The November 2026 expiry's closing stop signal showed a loss of ₹15,661 before exit costs. The next-session unwind realized a loss of ₹21,413 after fees and slippage. The study applied the observed next-session prices even when they exceeded the stop threshold. [Trade ledger](results/primary/trades.csv) · [Open position at cutoff](results/primary/open_position.json)

## Strategy comparison

| Strategy | Closed trades | Net P&L including open mark | Two-year CAGR | Five-year CAGR |
| --- | ---: | ---: | ---: | ---: |
| Original | 17 | +₹24,184 | 3.97% | 1.58% |
| B | 16 | +₹44,863 | 7.25% | 3.13% |
| C | 15 | +₹28,574 | 4.68% | 2.87% |
| D | 0 | ₹0 | 0.00% | 0.00% |
| E | 17 | +₹39,640 | 6.43% | 2.42% |
| F | 17 | +₹12,679 | 2.10% | 1.51% |
| G | 15 | +₹19,728 | 3.25% | 2.56% |
| H | 17 | −₹7,167 | −1.21% | 0.50% |

Variant D generated zero accepted orders under the delta, liquidity and payoff requirements. The original returned 5.04% annualized using the next-open execution model and 6.72% using the strict 0.15–0.17 wing band. The model-delta-only run produced 23 closed trades and 5.46% CAGR. All variants were run on the same capital. [Primary comparison](results/primary/comparison.csv) · [All trade ledgers](results/primary/all_trades.csv) · [Sensitivity grid](results/primary/sensitivity.csv)

The extended window starts on 1 December 2021. The original closed 52 trades, earned ₹24,425 including its open mark and had a 9.95% maximum drawdown. The train-then-test process selected the Original for the December 2025 to May 2026 holdout, which returned +4.97% across four closed trades. It selected B for June to 27 November 2026, which returned −7.09% across two closed trades and its open mark. Each of those tests began flat with ₹3 lakh. The eight extended holdouts had between two and five closed trades each. [Extended comparison](results/extended/comparison.csv) · [Primary walk-forward](results/primary/walk_forward.csv) · [Extended walk-forward](results/extended/walk_forward.csv)

## Uncertainty and sizing

Resampling 23 complete primary months in three-month blocks yielded annual frequencies of **16.8% for a loss**, **26.0% for at least 15%**, **13.3% for at least 20%**, and **5.8% for at least 25%**. The middle 90% of resampled annual outcomes ranged from −6.1% to +25.8%. Month-end drawdown reached 10% in 11.8% of simulations. These frequencies depend on a small historical sample and do not estimate the reliability of a future 3:15 PM strategy. Only two closed trades had entry VIX at or above 20. [Bootstrap](results/primary/bootstrap.json) · [Regimes](results/primary/regimes.csv)

Keep this in paper trading if the hurdle is 20–25%. A live validation would record simultaneous four-leg bid/ask, actual broker margin, and every TP/SL trigger and fill. If that evidence eventually supports a live pilot, keep it to one lot on the ₹3 lakh allocation and verify broker margin before placing the order. Peak estimated margin was ₹1.10 lakh for one lot and ₹2.20 lakh for two lots. At fixed ₹3 lakh, two lots increased observed drawdown to 16.54% and reached only 8.33% CAGR. At three and four lots, the capital check rejected otherwise eligible entries. Sizing to the smallest margin or increasing leverage to reach the return hurdle would make the account more sensitive to gaps and model errors. [Capital sensitivity](results/primary/sensitivity.csv)

## Verification

The unit and integration suite and GitHub Actions passed. The ledger audit independently reconciled all 17 closed trades and cash/equity accounting, then downloaded six raw NSE ZIPs again. Their SHA-256 values matched the acquisition manifest. All 24 sampled entry and exit leg price and lot checks matched the reports. [Verification output](results/primary/verification.json)
