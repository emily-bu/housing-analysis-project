"""
data_BLS_PPI.py
===============
Pulls U.S. Producer Price Index series from the BLS public API and writes a
tidy monthly CSV to  data/USppi_monthly_2000_2026.csv .

Series
------
  Not seasonally adjusted (NSA):
    WPUFD49207   -> PPI_FinishedGoods   Final demand: finished goods, 1982=100
                                        (legacy headline PPI, full history)
    WPUFD4       -> PPI_FinalDemand     Final demand (headline PPI since 2014;
                                        series data starts Nov 2009)
    WPUIP2311001 -> PPI_ResConst_Goods  Inputs to industries: net inputs to
                                        residential construction, goods (Jun 1986=100)

  Seasonally adjusted (SA):
    WPSFD49207   -> PPI_FinishedGoods_SA
    WPSFD4       -> PPI_FinalDemand_SA
    (BLS publishes NO seasonally adjusted version of WPUIP2311001, so there is
     no PPI_ResConst_Goods_SA column.)

Output columns:  date,
  PPI_FinishedGoods, PPI_FinishedGoods_SA,
  PPI_FinalDemand,   PPI_FinalDemand_SA,
  PPI_ResConst_Goods

Notes
-----
* No BLS registration key is required.  Set env var BLS_API_KEY to use the v2
  endpoint (higher daily limits, 20-year windows); otherwise the keyless v1
  endpoint is used with 10-year windows.
* If cert verification fails (TLS-inspecting proxy), install `truststore`
  (`pip install truststore`) so Python validates against the Windows cert store.
"""

import os
from datetime import datetime
from pathlib import Path

try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

import requests
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
OUT_PATH = DATA_DIR / "USppi_monthly_2000_2026.csv"

# BLS series id  ->  output column name   (NSA and SA paired; no SA release for
# the residential-construction-goods special index)
SERIES = {
    "WPUFD49207":   "PPI_FinishedGoods",
    "WPSFD49207":   "PPI_FinishedGoods_SA",
    "WPUFD4":       "PPI_FinalDemand",
    "WPSFD4":       "PPI_FinalDemand_SA",
    "WPUIP2311001": "PPI_ResConst_Goods",
}

START_YEAR = 2000
END_YEAR   = datetime.now().year

API_KEY = os.environ.get("BLS_API_KEY")
if API_KEY:
    BASE_URL   = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
    CHUNK_SIZE = 20          # v2 allows 20 years per request
else:
    BASE_URL   = "https://api.bls.gov/publicAPI/v1/timeseries/data/"
    CHUNK_SIZE = 10          # v1 allows 10 years per request


def year_windows(start, end, size):
    y = start
    while y <= end:
        yield y, min(y + size - 1, end)
        y += size


def fetch_window(start, end):
    """POST one (start, end) window for all series; return a list of row dicts."""
    payload = {"seriesid": list(SERIES), "startyear": str(start), "endyear": str(end)}
    if API_KEY:
        payload["registrationkey"] = API_KEY

    r = requests.post(BASE_URL, json=payload, timeout=60)
    r.raise_for_status()
    d = r.json()
    if d.get("status") != "REQUEST_SUCCEEDED":
        raise RuntimeError(f"BLS API: {d.get('status')} {d.get('message')}")

    rows = []
    for s in d["Results"]["series"]:
        col = SERIES[s["seriesID"]]
        for pt in s["data"]:
            period = pt["period"]            # 'M01'..'M12'  ('M13' = annual avg, skip)
            if not period.startswith("M") or period == "M13":
                continue
            rows.append({
                "date":  pd.Timestamp(int(pt["year"]), int(period[1:]), 1),
                "series": col,
                "value": pd.to_numeric(pt["value"], errors="coerce"),
            })
    return rows


def main():
    mode = "v2 (key)" if API_KEY else "v1 (keyless)"
    print(f"BLS PPI pull  |  {START_YEAR}-{END_YEAR}  |  {mode}")

    all_rows = []
    for w0, w1 in year_windows(START_YEAR, END_YEAR, CHUNK_SIZE):
        print(f"  fetching {w0}-{w1} ...")
        all_rows.extend(fetch_window(w0, w1))

    long_df = pd.DataFrame(all_rows).drop_duplicates(subset=["date", "series"])
    wide = (long_df.pivot(index="date", columns="series", values="value")
                   .reindex(columns=list(SERIES.values()))
                   .sort_index()
                   .reset_index())
    wide["date"] = wide["date"].dt.strftime("%Y-%m-%d")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    wide.to_csv(OUT_PATH, index=False)

    print("\n" + wide.tail(6).to_string(index=False))
    print(f"\nRows: {len(wide):,}  |  range: {wide['date'].iloc[0]} to {wide['date'].iloc[-1]}")
    for c in SERIES.values():
        print(f"  {c:<20} non-null: {wide[c].notna().sum():,}")
    print(f"\nSaved -> {OUT_PATH}")


if __name__ == "__main__":
    main()
