"""NSE F&O session calendar and monthly-contract identification."""
from calendar import monthrange
from functools import lru_cache
from pathlib import Path
import pandas as pd

# Holiday and special-session dates are versioned in config/calendar.csv.
CALENDAR = Path(__file__).resolve().parent.parent / "calendar.csv"


@lru_cache(maxsize=1)
def exceptions():
    return pd.read_csv(CALENDAR, comment="#", parse_dates=["date"]).set_index("date").kind


def sessions(start, end):
    days = pd.date_range(start, end)
    changes = exceptions().reindex(days)
    return days[((days.dayofweek < 5) & changes.ne("closed")) | changes.isin(["regular", "special"])]


def is_special(day):
    return exceptions().get(day) == "special"


@lru_cache(maxsize=256)
def nominal_monthly(day):
    last = day.replace(day=monthrange(day.year, day.month)[1])
    weekday = 3 if last < pd.Timestamp("2025-09-01") else 1
    nominal = last - pd.Timedelta(days=(last.weekday() - weekday) % 7)
    return sessions(nominal - pd.Timedelta(days=8), nominal)[-1]


def monthly(frame, day):
    # NSE monthly names use YYMMM before the strike, unlike YYMDD weekly names.
    named = frame.name.fillna("").astype(str).str.match(r"^NIFTY\d{2}[A-Z]{3}\d+(?:\.\d+)?(?:CE|PE)$")
    legacy = frame.name.eq("")
    named.loc[legacy] = frame.loc[legacy, "expiry"].map(nominal_monthly).eq(frame.loc[legacy, "expiry"])
    return frame.loc[named & frame.expiry.gt(day)]
