"""Download and validate NSE reports. Keep raw-source fingerprints and compact daily caches."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
import json
import logging
from pathlib import Path
import time
from urllib.parse import quote, urlencode
from zipfile import BadZipFile, ZipFile

import numpy as np
import pandas as pd
import requests

LOG = logging.getLogger(__name__)
HOSTS = ("https://nsearchives.nseindia.com", "https://archives.nseindia.com")
FIELDS = {
    "TradDt": "date", "TckrSymb": "symbol", "XpryDt": "listed_expiry",
    "FininstrmActlXpryDt": "expiry", "StrkPric": "strike", "OptnTp": "side",
    "FinInstrmNm": "name", "OpnPric": "open", "ClsPric": "close",
    "TtlTradgVol": "volume", "OpnIntrst": "oi", "NewBrdLotQty": "lot",
}
LEGACY = {
    "TIMESTAMP": "date", "SYMBOL": "symbol", "EXPIRY_DT": "expiry",
    "STRIKE_PR": "strike", "OPTION_TYP": "side", "OPEN": "open",
    "CLOSE": "close", "CONTRACTS": "volume", "OPEN_INT": "oi",
}


def option_urls(day):
    if day >= pd.Timestamp("2024-07-08"):
        path = f"/content/fo/BhavCopy_NSE_FO_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"
    else:
        month = day.strftime("%b").upper()
        path = f"/content/historical/DERIVATIVES/{day:%Y}/{month}/fo{day:%d}{month}{day:%Y}bhav.csv.zip"
    yield from (host + path for host in HOSTS)


def fetch(urls, parse):
    errors = []
    for url in urls:
        for attempt in range(2):
            try:
                response = requests.get(url, timeout=(8, 25), headers={"User-Agent": "Mozilla/5.0"})
                response.raise_for_status()
                data = parse(response.content)
                return data, {"url": url, "sha256": hashlib.sha256(response.content).hexdigest()}
            except (requests.RequestException, ValueError, KeyError, OSError, BadZipFile) as exc:
                errors.append(f"{url} [{str(exc)[:220]}]")
                if isinstance(exc, requests.HTTPError) and exc.response.status_code in (403, 404):
                    break
                if attempt == 0:
                    time.sleep(0.75)
    raise ValueError(" | ".join(errors))


def options(raw, day):
    with ZipFile(BytesIO(raw)) as archive:
        filenames = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if len(filenames) != 1:
            raise ValueError("Expected exactly one bhavcopy CSV")
        with archive.open(filenames[0]) as source:
            raw_frame = pd.read_csv(source, low_memory=False)
    if "TradDt" in raw_frame:
        frame = raw_frame.loc[raw_frame["FinInstrmTp"].eq("IDO")].rename(columns=FIELDS)
        frame = frame[list(FIELDS.values())]
        frame = frame.assign(expiry=frame["expiry"].fillna(frame["listed_expiry"]))
        frame = frame.drop(columns="listed_expiry")
    else:
        frame = raw_frame.loc[raw_frame["INSTRUMENT"].eq("OPTIDX")].rename(columns=LEGACY)
        frame = frame[list(LEGACY.values())].copy()
        frame["name"] = ""
        # NSE legacy bhavcopy lacks lot size. This optional era uses expiry-specific circular rules.
        frame["lot"] = 50
        if day >= pd.Timestamp("2024-04-26"):
            frame["lot"] = 25
    frame = frame.loc[frame.symbol.eq("NIFTY") & frame.side.isin(["CE", "PE"])].copy()
    for col in ("date", "expiry"):
        frame[col] = pd.to_datetime(frame[col], format="mixed", errors="raise")
    for col in ("strike", "open", "close", "volume", "oi", "lot"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    if (frame.empty or not frame.date.eq(day).all() or frame.expiry.isna().any()
            or frame.duplicated(["expiry", "strike", "side"]).any()
            or not (frame.lot.gt(0) & frame.lot.mod(1).eq(0)).all()):
        raise ValueError("Invalid date, expiry, lot size, or duplicate options in bhavcopy")
    numeric = frame[["strike", "open", "close", "volume", "oi"]]
    if not np.isfinite(numeric).all().all() or numeric.lt(0).any().any():
        raise ValueError("Missing or invalid option price, strike, volume or open interest")
    return frame.drop(columns="symbol")


def index_report(raw, day):
    frame = pd.read_csv(BytesIO(raw))
    valid = frame.loc[frame["Index Name"].str.strip().str.casefold().isin(["nifty 50", "india vix"])]
    plausible = {day.strftime("%d-%m-%Y"), day.strftime("%m-%d-%Y")}
    if valid.empty or not valid["Index Date"].str.strip().isin(plausible).all():
        raise ValueError("Index report date mismatch")
    values = valid.set_index(valid["Index Name"].str.strip().str.casefold())
    spot = float(values.loc["nifty 50", "Closing Index Value"])
    if not np.isfinite(spot) or spot <= 0:
        raise ValueError("Invalid NIFTY close")
    return {"spot": spot, "vix": pd.to_numeric(values["Closing Index Value"].get("india vix"), errors="coerce")}


def delta_url(day):
    params = {
        "archives": json.dumps([{"name": "F&O-NCL Contract Delta (csv)", "type": "archives",
                                 "category": "derivatives", "section": "equity"}], separators=(",", ":")),
        "date": day.strftime("%d-%b-%Y"), "type": "equity", "mode": "single",
    }
    return "https://www.nseindia.com/api/reports?" + urlencode(params, quote_via=quote)


def delta_report(raw, day):
    frame = pd.read_csv(BytesIO(raw)).rename(columns={
        "Expiry day": "expiry", "Strike Price": "strike", "Option Type": "side", "Delta Factor": "exchange_delta",
    })
    frame = frame.loc[frame.Symbol.eq("NIFTY") & frame.side.isin(["CE", "PE"])].copy()
    if frame.empty or not pd.to_datetime(frame.Date, format="%d-%m-%Y").eq(day).all():
        raise ValueError("Delta report lacks NIFTY rows for requested session")
    frame.expiry = pd.to_datetime(frame.expiry, format="%d-%m-%Y")
    frame.strike = pd.to_numeric(frame.strike)
    frame.exchange_delta = pd.to_numeric(frame.exchange_delta)
    # NCL reports may encode puts as absolute sensitivity.
    frame.loc[frame.side.eq("PE"), "exchange_delta"] = -frame.exchange_delta.abs()
    keys = ["expiry", "strike", "side"]
    if frame.duplicated(keys).any() or not frame.exchange_delta.abs().le(1).all():
        raise ValueError("Invalid or duplicate NCL delta keys")
    return frame[keys + ["exchange_delta"]]


def atomic(path, write):
    temp = path.with_suffix(path.suffix + ".tmp")
    write(temp)
    temp.replace(path)


def acquire_day(cache, day, get_delta=False):
    key = day.date().isoformat()
    target = cache / f"{key}.parquet"
    manifest = cache / f"{key}.json"
    meta = json.loads(manifest.read_text()) if manifest.exists() else {"date": key}
    if target.exists() and meta.get("spot") and (not get_delta or meta.get("delta")):
        return meta
    try:
        if target.exists() and meta.get("option"):
            frame = pd.read_parquet(target)
        else:
            frame, meta["option"] = fetch(option_urls(day), lambda raw: options(raw, day))
        if not meta.get("spot"):
            idx_path = f"/content/indices/ind_close_all_{day:%d%m%Y}.csv"
            benchmark, meta["index"] = fetch((host + idx_path for host in HOSTS),
                                             lambda raw: index_report(raw, day))
            meta.update(benchmark)
        if get_delta and not meta.get("delta"):
            try:
                delta, meta["delta"] = fetch([delta_url(day)], lambda raw: delta_report(raw, day))
                frame = frame.drop(columns="exchange_delta", errors="ignore").merge(
                    delta, on=["expiry", "strike", "side"], how="left", validate="one_to_one")
                meta.pop("delta_error", None)
            except ValueError as exc:
                meta["delta_error"] = str(exc)
        meta["rows"] = len(frame)
        meta.pop("error", None)
        atomic(target, lambda temp: frame.to_parquet(temp, index=False))
    except (ValueError, KeyError) as exc:
        meta["error"] = str(exc)
        LOG.warning("%s unavailable: %s", key, exc)
    atomic(manifest, lambda temp: temp.write_text(json.dumps(meta, default=float)))
    return meta


def acquire(cache, days, workers=10, get_delta=False):
    cache.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda day: acquire_day(cache, day, get_delta), days))


def main():
    from condor.calendar import sessions

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2024-12-01")
    parser.add_argument("--end", default="2026-11-30")
    parser.add_argument("--cache", type=Path, default=Path("data/nse"))
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--delta", action="store_true", help="Also acquire the NCL contract delta report")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    metadata = acquire(args.cache, sessions(args.start, args.end), args.workers, args.delta)
    missing = [item["date"] for item in metadata if "error" in item]
    missing_delta = [item["date"] for item in metadata if "delta" not in item] if args.delta else []
    print(json.dumps({"expected": len(metadata), "missing": missing, "missing_delta": missing_delta}))
    if missing:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
