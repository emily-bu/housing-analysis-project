"""
data_BLS_CPI_Rent.py
====================
Pulls the BLS CPI "Rent of primary residence" (item SEHA) series for the
national level and every self-representing metro among our top-20 CBSAs,
and writes a tidy monthly CSV to  data/USmetro_cpi_rent_monthly_2000_2025.csv .

Coverage (verified live against the BLS API before writing this script --
see conversation history)
----------------------------------------------------------------------------
  13 metros : full monthly history back to Jan 2000
              (New York, Los Angeles, Chicago, Dallas, Houston, Miami,
               Washington DC, Atlanta, Philadelphia, Boston, San Francisco,
               Detroit, Seattle)
  6 metros  : only from Dec 2017 onward -- these CPI areas were newly split
              out in BLS's 2018 CPI geographic-sample revision, so no data
              exists before that under the current area code
              (Phoenix, Riverside, Minneapolis, Tampa, San Diego, Denver)
  1 metro   : NO series at all -- Orlando is not a BLS "self-representing"
              CPI area, so there is no metro-specific rent series for it
              (only the broader South region or national, neither of which
               is metro-specific enough to use here)
  national  : full monthly history back to Jan 2000 (cbsa=0, matching the
              US-aggregate sentinel used elsewhere in this project)

Output columns:  cbsa, metro_name, date, cpi_rent

Notes
-----
* No BLS registration key is required. Set env var BLS_API_KEY to use the v2
  endpoint (higher daily limits, 20-year windows); otherwise the keyless v1
  endpoint is used with 10-year windows.
* If cert verification fails (TLS-inspecting proxy), install `truststore`
  (`pip install truststore`) so Python validates against the Windows cert store.
* This is a genuinely different measure from Zillow's ZORI (already in the
  panel): CPI rent tracks *repricing of the same sampled rental units over
  time* (a rent-inflation index), while ZORI is a cross-sectional *market
  rent level*. They're complementary, not substitutes.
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
OUT_PATH = DATA_DIR / "USmetro_cpi_rent_monthly_2000_2025.csv"

# BLS CPI area code -> (cbsa, metro_name). US_CBSA=0 matches the national
# aggregate sentinel used in data_construct_Housing_Panel_Data[_quarterly].py.
# Orlando (cbsa 36740) has no area code -- BLS doesn't publish a
# self-representing CPI area for it -- so it's simply absent here.
AREAS = {
    "0000": (0,     "United States"),
    "S12A": (35620, "New York, NY"),
    "S49A": (31080, "Los Angeles, CA"),
    "S23A": (16980, "Chicago, IL"),
    "S37A": (19100, "Dallas, TX"),
    "S37B": (26420, "Houston, TX"),
    "S35B": (33100, "Miami, FL"),
    "S35A": (47900, "Washington, DC"),
    "S35C": (12060, "Atlanta, GA"),
    "S12B": (37980, "Philadelphia, PA"),
    "S48A": (38060, "Phoenix, AZ"),
    "S11A": (14460, "Boston, MA"),
    "S49C": (40140, "Riverside, CA"),
    "S49B": (41860, "San Francisco, CA"),
    "S23B": (19820, "Detroit, MI"),
    "S49D": (42660, "Seattle, WA"),
    "S24A": (33460, "Minneapolis, MN"),
    "S35D": (45300, "Tampa, FL"),
    "S49E": (41740, "San Diego, CA"),
    "S48B": (19740, "Denver, CO"),
}

ITEM = "SEHA"   # Rent of primary residence
# BLS series ID = "CUUR" (CPI-U, NSA, monthly) + area code + item code
SERIES = {f"CUUR{area}{ITEM}": cbsa for area, (cbsa, _) in AREAS.items()}
METRO_NAMES = {cbsa: name for _, (cbsa, name) in AREAS.items()}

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
        cbsa = SERIES[s["seriesID"]]
        for pt in s["data"]:
            period = pt["period"]            # 'M01'..'M12'  ('M13' = annual avg, skip)
            if not period.startswith("M") or period == "M13":
                continue
            rows.append({
                "cbsa": cbsa,
                "date": pd.Timestamp(int(pt["year"]), int(period[1:]), 1),
                "cpi_rent": pd.to_numeric(pt["value"], errors="coerce"),
            })
    return rows


def main():
    mode = "v2 (key)" if API_KEY else "v1 (keyless)"
    print(f"BLS CPI Rent (SEHA) pull  |  {START_YEAR}-{END_YEAR}  |  {mode}")
    print(f"  {len(SERIES)} series: national + {len(SERIES) - 1} metros"
          f"  (Orlando has no self-representing CPI area -- not included)")

    all_rows = []
    for w0, w1 in year_windows(START_YEAR, END_YEAR, CHUNK_SIZE):
        print(f"  fetching {w0}-{w1} ...")
        all_rows.extend(fetch_window(w0, w1))

    long_df = pd.DataFrame(all_rows).drop_duplicates(subset=["cbsa", "date"])
    long_df["metro_name"] = long_df["cbsa"].map(METRO_NAMES)
    long_df = long_df[["cbsa", "metro_name", "date", "cpi_rent"]].sort_values(["cbsa", "date"])
    long_df["date"] = long_df["date"].dt.strftime("%Y-%m-%d")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    long_df.to_csv(OUT_PATH, index=False)

    print(f"\nRows: {len(long_df):,}  |  metros (incl. US): {long_df['cbsa'].nunique()}")
    for cbsa, name in METRO_NAMES.items():
        sub = long_df[long_df["cbsa"] == cbsa]
        if sub.empty:
            print(f"  {name:<20} NO DATA")
        else:
            print(f"  {name:<20} {sub['date'].min()} to {sub['date'].max()}  (n={len(sub):,})")
    print(f"\nSaved -> {OUT_PATH}")


if __name__ == "__main__":
    main()
