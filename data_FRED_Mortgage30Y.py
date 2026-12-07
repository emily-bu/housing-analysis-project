"""
data_FRED_Mortgage30Y.py
=========================
Pulls the Freddie Mac Primary Mortgage Market Survey (PMMS) 30-Year Fixed
Rate Mortgage Average (FRED series MORTGAGE30US, weekly, NSA), averages it
to monthly, and writes a tidy CSV to
data/USmortgage30y_monthly_2000_2026.csv .

This is a national series (no metro dimension), like PPI -- it broadcasts
to every cbsa row (including the US aggregate) when merged onto the panel
by `date` alone.

Output columns:  date, Mortgage30Y

Notes
-----
* No API key required -- uses FRED's public `fredgraph.csv` download
  endpoint (the same one the interactive FRED graph UI uses), not the
  authenticated FRED API.
* Source data is weekly (Thursdays); monthly values here are the simple
  mean of that month's weekly observations, not a specific weekly reading.
* If cert verification fails (TLS-inspecting proxy), install `truststore`
  (`pip install truststore`) so Python validates against the Windows cert store.
"""

from pathlib import Path

try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

import requests
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
OUT_PATH = DATA_DIR / "USmortgage30y_monthly_2000_2026.csv"

FRED_URL    = "https://fred.stlouisfed.org/graph/fredgraph.csv"
SERIES_ID   = "MORTGAGE30US"
START_DATE  = "2000-01-01"
END_DATE    = "2026-12-31"   # comfortably past "today"; FRED just returns what exists


def main():
    print(f"FRED pull  |  {SERIES_ID}  |  {START_DATE} to present (weekly -> monthly mean)")

    params = {"id": SERIES_ID, "cosd": START_DATE, "coed": END_DATE}
    r = requests.get(FRED_URL, params=params, timeout=60)
    r.raise_for_status()

    weekly = pd.read_csv(pd.io.common.StringIO(r.text))
    weekly.columns = ["date", "Mortgage30Y"]
    weekly["date"] = pd.to_datetime(weekly["date"])
    weekly["Mortgage30Y"] = pd.to_numeric(weekly["Mortgage30Y"], errors="coerce")
    weekly = weekly.dropna(subset=["Mortgage30Y"])
    print(f"  weekly rows: {len(weekly):,}  |  range: {weekly['date'].min().date()} to {weekly['date'].max().date()}")

    monthly = (
        weekly.set_index("date")["Mortgage30Y"]
              .resample("MS").mean()
              .reset_index()
    )
    monthly["date"] = monthly["date"].dt.strftime("%Y-%m-%d")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    monthly.to_csv(OUT_PATH, index=False)

    print("\n" + monthly.tail(6).to_string(index=False))
    print(f"\nRows: {len(monthly):,}  |  range: {monthly['date'].iloc[0]} to {monthly['date'].iloc[-1]}")
    print(f"Saved -> {OUT_PATH}")


if __name__ == "__main__":
    main()
