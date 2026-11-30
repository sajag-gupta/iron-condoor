"""Audit the public Upstox-derived minute archive without using it as the full-period dataset."""
import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from condor.calendar import sessions

DATASET = "Pavan2pk/nse-options-intraday"
ASSETS = {
    2024: "573b6fa788dbe06cbb7f6c4a48ee2fcd259434ad05f70a1cca3e775bb5b9d934",
    2025: "33c2525b57ba442cfabeaebfc63ace63d0292e8f69474d5ea1541b75c9546972",
    2026: "bae9943b2fa99ee9c1214fb7c695b84f9f661a050a5cd04d9c5c2ffc7bc59f73",
}


def audit(directory, start, end):
    files = []
    for year, sha in ASSETS.items():
        path = directory / f"nifty_{year}.parquet"
        with path.open("rb") as raw:
            actual = hashlib.file_digest(raw, "sha256").hexdigest()
        if actual != sha:
            raise ValueError(f"Upstream data fingerprint changed for {year}: {actual}")
        parquet = pq.ParquetFile(path)
        date_column = parquet.schema.names.index("date")
        stats = [parquet.metadata.row_group(i).column(date_column).statistics
                 for i in range(parquet.num_row_groups)]
        files.append({"year": year, "sha256": actual, "rows": parquet.metadata.num_rows,
                      "earliest_date": min(item.min for item in stats),
                      "latest_date": max(item.max for item in stats)})
    latest = max(entry["latest_date"] for entry in files)
    after = sessions(pd.Timestamp(latest) + pd.Timedelta(days=1), end)
    return {"dataset": DATASET, "start_requested": start, "end_requested": end,
            "latest_bar_date_in_any_partition": latest, "expected_sessions_after_last_bar_date": len(after),
            "scope": "Overall file date bounds. Does not claim strike-level, minute or spot completeness.",
            "files": files}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--start", default="2024-12-01")
    parser.add_argument("--end", default="2026-11-30")
    args = parser.parse_args()
    print(json.dumps(audit(args.directory, args.start, args.end), indent=2))


if __name__ == "__main__":
    main()
