"""Black–Scholes–Merton inversion for European NIFTY index options."""
from math import exp, log, sqrt

import numpy as np
from scipy.optimize import brentq
from scipy.special import ndtr


def theoretical(spot, strike, years, rate, dividend, volatility, call):
    forward_moneyness = log(spot / strike) + (rate - dividend) * years
    sigma_root_t = volatility * sqrt(years)
    d1 = forward_moneyness / sigma_root_t + sigma_root_t / 2
    d2 = d1 - sigma_root_t
    sign = 1 if call else -1
    discounted_spot = spot * exp(-dividend * years)
    discounted_strike = strike * exp(-rate * years)
    price = sign * (discounted_spot * ndtr(sign * d1) - discounted_strike * ndtr(sign * d2))
    return price, sign * exp(-dividend * years) * ndtr(sign * d1)


def implied(price, spot, strike, years, rate, dividend, call):
    if min(price, spot, strike, years) <= 0 or not np.isfinite([price, spot, strike, years]).all():
        return np.nan, np.nan

    def residual(volatility):
        return theoretical(spot, strike, years, rate, dividend, volatility, call)[0] - price

    low, high = .0001, 5.
    if residual(low) >= 0 or residual(high) <= 0:
        return np.nan, np.nan
    iv = brentq(residual, low, high, xtol=1e-7)
    return iv, theoretical(spot, strike, years, rate, dividend, iv, call)[1]
