

"""
data_USCB US metro income population.py builds a monthly population and median household income panel for every U.S. metro/micro area (CBSA), January 2000 – 
    December 2025, using the Census Bureau API.

What it does, step by step
Fetches annual anchor data from the Census API (fetch_census, key hardcoded on line 5):

ACS 1-Year (2005–2024, skipping 2020 — no COVID release) for larger MSAs (pop ≥ 65k): total population B01003_001E and median household 
    income B19013_001E, anchored to July 1 of each year.
ACS 5-Year (2009–2024) as a fallback to cover smaller MSAs not in the 1-year data.
A CBSA code → metro name lookup from ACS 5-Year 2023 (get_cbsa_names).
Deduplicates overlapping (cbsa, date) rows, preferring ACS 1-Year over 5-Year (deduplicate).

Interpolates to monthly (to_monthly): pivots to wide (dates × CBSA), reindexes onto a monthly index, does linear time interpolation 
    between annual anchors, then forward/back-fills to flat-extrapolate the endpoints (notably Jan 2000–Jun 2005 is flat-filled from the 
    first 2005 value, since Census 2000 isn't available at CBSA level — see the note on lines 19–30).

Merges population + income + metro names, rounds to integers, reorders columns.

Exports to msa_monthly_pop_income_2000_2025.csv and prints a preview plus row/MSA/date-range stats.

Notes
Line 5 contains a hardcoded Census API key committed in the source — worth moving to an environment variable.
There's a sibling file data_USCB US zipcode income population.py  that's the ZCTA/ZIP-code analogue of this.

"""

import requests
import pandas as pd
import numpy as np
import os
from pathlib import Path

# housing_price_v2/data — resolved from this script's location, not the CWD
DATA_DIR = Path(__file__).resolve().parent.parent / "data"



MY_KEY = "b6912296e11aadf113118ef747dd464cacba19af"

# Census API column name for CBSA geography
MSA_GEO = "metropolitan statistical area/micropolitan statistical area"

# ── low-level fetch ──────────────────────────────────────────────────────────

def fetch_census(url, params):
    r = requests.get(url, params=params, timeout=60)
    r.raise_for_status()
    data = r.json()
    return pd.DataFrame(data[1:], columns=data[0])


# ── NOTE: Census 2000 decennial is NOT available at the MSA/CBSA level ───────
# The current CBSA framework (metro + micro statistical areas) was introduced
# by the 2003 OMB revision, so it postdates the 2000 decennial Census API.
# The Census 2000 API only supports older geography types (state, county, tract,
# place, ZCTA) — requesting CBSA geography returns a 400 error.
#
# Alternative if a 2000 anchor is needed: pull county-level Census 2000 data
# and aggregate to CBSA using a county-to-CBSA crosswalk (e.g., from HUD or
# the Census TIGER relationship files). This is not implemented here.
#
# Without the 2000 anchor, Jan 2000 – Jun 2005 is back-filled (flat) from the
# first ACS 1-year value (Jul 2005).


# ── ACS 1-Year (2005–2024, skip 2020) ───────────────────────────────────────
# Available for MSAs with population >= 65,000.
# Covers all years 2005-2019 and 2021-2024; 2020 had no standard release (COVID).
# Anchor each vintage to July 1 of the vintage year.

ACS1_YEARS = [y for y in range(2005, 2025) if y != 2020]


def get_acs1_pop(year, api_key):
    """ACS 1-Year – total population (B01003_001E) by MSA."""
    url = f"https://api.census.gov/data/{year}/acs/acs1"
    params = {"get": "B01003_001E", "for": f"{MSA_GEO}:*", "key": api_key}
    try:
        df = fetch_census(url, params)
    except Exception as e:
        print(f"    [acs1 pop {year}] skipped: {e}")
        return None
    df.rename(columns={"B01003_001E": "pop", MSA_GEO: "cbsa"}, inplace=True)
    df["pop"] = pd.to_numeric(df["pop"], errors="coerce")
    df["date"] = pd.Timestamp(f"{year}-07-01")
    df["source"] = "acs1"
    return df[["cbsa", "date", "pop", "source"]]


def get_acs1_income(year, api_key):
    """ACS 1-Year – median household income (B19013_001E) by MSA."""
    url = f"https://api.census.gov/data/{year}/acs/acs1"
    params = {"get": "B19013_001E", "for": f"{MSA_GEO}:*", "key": api_key}
    try:
        df = fetch_census(url, params)
    except Exception as e:
        print(f"    [acs1 hhi {year}] skipped: {e}")
        return None
    df.rename(columns={"B19013_001E": "median_hhi", MSA_GEO: "cbsa"}, inplace=True)
    df["median_hhi"] = pd.to_numeric(df["median_hhi"], errors="coerce")
    df.loc[df["median_hhi"] < 0, "median_hhi"] = np.nan
    df["date"] = pd.Timestamp(f"{year}-07-01")
    df["source"] = "acs1"
    return df[["cbsa", "date", "median_hhi", "source"]]


# ── US national totals (ACS 1-Year, 2005-2024, skip 2020) ──────────────────
# Same vintages/anchor convention as the MSA series, at the national ("us")
# geography level instead of MSA. Tagged with the sentinel cbsa="0" (real
# CBSA codes are 5-digit, >=10020). The Census API returns every column as
# plain text, so cbsa is str dtype throughout this script -- keeping the
# sentinel a str too (not an int) avoids a mixed-type column, which would
# raise TypeError in this script's own sort_values(["cbsa", ...]) calls.
# "0" still round-trips to a clean int64 column once the CSV is read back
# downstream, since it looks just as numeric as any other CBSA code.

US_GEO  = "us"
US_CBSA = "0"   # sentinel for the national aggregate row


def get_acs1_us_pop(year, api_key):
    """ACS 1-Year – total US population (B01003_001E)."""
    url = f"https://api.census.gov/data/{year}/acs/acs1"
    params = {"get": "B01003_001E", "for": f"{US_GEO}:1", "key": api_key}
    try:
        df = fetch_census(url, params)
    except Exception as e:
        print(f"    [acs1 US pop {year}] skipped: {e}")
        return None
    df["cbsa"] = US_CBSA
    df.rename(columns={"B01003_001E": "pop"}, inplace=True)
    df["pop"] = pd.to_numeric(df["pop"], errors="coerce")
    df["date"] = pd.Timestamp(f"{year}-07-01")
    df["source"] = "acs1"
    return df[["cbsa", "date", "pop", "source"]]


def get_acs1_us_income(year, api_key):
    """ACS 1-Year – US median household income (B19013_001E)."""
    url = f"https://api.census.gov/data/{year}/acs/acs1"
    params = {"get": "B19013_001E", "for": f"{US_GEO}:1", "key": api_key}
    try:
        df = fetch_census(url, params)
    except Exception as e:
        print(f"    [acs1 US hhi {year}] skipped: {e}")
        return None
    df["cbsa"] = US_CBSA
    df.rename(columns={"B19013_001E": "median_hhi"}, inplace=True)
    df["median_hhi"] = pd.to_numeric(df["median_hhi"], errors="coerce")
    df.loc[df["median_hhi"] < 0, "median_hhi"] = np.nan
    df["date"] = pd.Timestamp(f"{year}-07-01")
    df["source"] = "acs1"
    return df[["cbsa", "date", "median_hhi", "source"]]


# ── ACS 5-Year (2009–2024) — fallback for smaller MSAs ──────────────────────
# Used to fill in MSAs that are too small for ACS 1-year coverage.
# Anchor each vintage to July 1 of the vintage year.

ACS5_YEARS = list(range(2009, 2025))


def get_acs5_pop(year, api_key):
    """ACS 5-Year – total population (B01003_001E) by MSA."""
    url = f"https://api.census.gov/data/{year}/acs/acs5"
    params = {"get": "B01003_001E", "for": f"{MSA_GEO}:*", "key": api_key}
    try:
        df = fetch_census(url, params)
    except Exception as e:
        print(f"    [acs5 pop {year}] skipped: {e}")
        return None
    df.rename(columns={"B01003_001E": "pop", MSA_GEO: "cbsa"}, inplace=True)
    df["pop"] = pd.to_numeric(df["pop"], errors="coerce")
    df["date"] = pd.Timestamp(f"{year}-07-01")
    df["source"] = "acs5"
    return df[["cbsa", "date", "pop", "source"]]


def get_acs5_income(year, api_key):
    """ACS 5-Year – median household income (B19013_001E) by MSA."""
    url = f"https://api.census.gov/data/{year}/acs/acs5"
    params = {"get": "B19013_001E", "for": f"{MSA_GEO}:*", "key": api_key}
    try:
        df = fetch_census(url, params)
    except Exception as e:
        print(f"    [acs5 hhi {year}] skipped: {e}")
        return None
    df.rename(columns={"B19013_001E": "median_hhi", MSA_GEO: "cbsa"}, inplace=True)
    df["median_hhi"] = pd.to_numeric(df["median_hhi"], errors="coerce")
    df.loc[df["median_hhi"] < 0, "median_hhi"] = np.nan
    df["date"] = pd.Timestamp(f"{year}-07-01")
    df["source"] = "acs5"
    return df[["cbsa", "date", "median_hhi", "source"]]


# ── collect all annual anchor points ────────────────────────────────────────

# ── CBSA code → metro name lookup ───────────────────────────────────────────

def get_cbsa_names(api_key):
    """
    Fetch a CBSA FIPS code → metro name mapping from ACS 5-Year 2023.
    NAME is the full Census-assigned label, e.g.
    'New York-Newark-Jersey City, NY-NJ-PA Metro Division'.
    This includes both metropolitan and micropolitan statistical areas.
    CBSAs dissolved or renamed before 2023 will have no name (NaN).
    """
    url = "https://api.census.gov/data/2023/acs/acs5"
    params = {"get": "NAME", "for": f"{MSA_GEO}:*", "key": api_key}
    try:
        df = fetch_census(url, params)
    except Exception as e:
        print(f"  [cbsa names] skipped: {e}")
        return pd.DataFrame(columns=["cbsa", "metro_name"])
    df.rename(columns={"NAME": "metro_name", MSA_GEO: "cbsa"}, inplace=True)
    return df[["cbsa", "metro_name"]]


# ── merge ACS 1-year and 5-year, preferring 1-year ──────────────────────────
# For any (cbsa, date) pair where both acs1 and acs5 exist, keep acs1.

def deduplicate(long_df):
    """
    For duplicate (cbsa, date) rows, keep the row with the preferred source.
    Priority: acs1 > acs5
    """
    priority = {"acs1": 0, "acs5": 1}
    long_df = long_df.copy()
    long_df["_rank"] = long_df["source"].map(priority)
    long_df.sort_values("_rank", inplace=True)
    long_df.drop_duplicates(subset=["cbsa", "date"], keep="first", inplace=True)
    long_df.drop(columns=["_rank", "source"], inplace=True)
    return long_df


# ── collect all annual anchor points ────────────────────────────────────────

pop_frames = []
hhi_frames = []

print("=== ACS 1-Year population (2005–2024, skip 2020) ===")
for yr in ACS1_YEARS:
    print(f"  fetching acs1 pop {yr}...")
    df = get_acs1_pop(yr, MY_KEY)
    if df is not None:
        pop_frames.append(df)

print("\n=== ACS 5-Year population (2009–2024, fallback for small MSAs) ===")
for yr in ACS5_YEARS:
    print(f"  fetching acs5 pop {yr}...")
    df = get_acs5_pop(yr, MY_KEY)
    if df is not None:
        pop_frames.append(df)

print("\n=== ACS 1-Year household income (2005–2024, skip 2020) ===")
for yr in ACS1_YEARS:
    print(f"  fetching acs1 hhi {yr}...")
    df = get_acs1_income(yr, MY_KEY)
    if df is not None:
        hhi_frames.append(df)

print("\n=== ACS 5-Year household income (2009–2024, fallback for small MSAs) ===")
for yr in ACS5_YEARS:
    print(f"  fetching acs5 hhi {yr}...")
    df = get_acs5_income(yr, MY_KEY)
    if df is not None:
        hhi_frames.append(df)

print("\n=== ACS 1-Year US national population (2005–2024, skip 2020) ===")
for yr in ACS1_YEARS:
    print(f"  fetching acs1 US pop {yr}...")
    df = get_acs1_us_pop(yr, MY_KEY)
    if df is not None:
        pop_frames.append(df)

print("\n=== ACS 1-Year US national household income (2005–2024, skip 2020) ===")
for yr in ACS1_YEARS:
    print(f"  fetching acs1 US hhi {yr}...")
    df = get_acs1_us_income(yr, MY_KEY)
    if df is not None:
        hhi_frames.append(df)

pop_long = deduplicate(pd.concat(pop_frames, ignore_index=True))
hhi_long = deduplicate(pd.concat(hhi_frames, ignore_index=True))

print("\n=== Fetching CBSA names ===")
cbsa_names = get_cbsa_names(MY_KEY)
# cbsa=0 is the US-national sentinel, not a real CBSA code -- the ACS5-2023
# name lookup has no row for it, so add the label directly. get_cbsa_names()
# returns cbsa as text (straight from the API), so match that dtype before
# concatenating -- fixed up to numeric together with the rest of "cbsa" below.
cbsa_names = pd.concat(
    [cbsa_names, pd.DataFrame([{"cbsa": "0", "metro_name": "United States"}])],
    ignore_index=True,
)


# ── export raw annual anchor points (no interpolation) ──────────────────────
# One row per cbsa per ACS vintage actually released: ACS 1-Year (2005-2024,
# skipping 2020) where available, else ACS 5-Year (2009-2024), anchored Jul 1
# of each vintage year. No monthly filling/interpolation/extrapolation.

print("\n=== Exporting raw annual (non-interpolated) series ===")
annual_out = pd.merge(pop_long, hhi_long, on=["cbsa", "date"], how="outer")
annual_out = pd.merge(annual_out, cbsa_names, on="cbsa", how="left")
annual_out.sort_values(["cbsa", "date"], inplace=True)
annual_out["pop"] = annual_out["pop"].round(0).astype("Int64")
annual_out["median_hhi"] = annual_out["median_hhi"].round(0).astype("Int64")
annual_out = annual_out[["cbsa", "metro_name", "date", "pop", "median_hhi"]]

annual_out_path = DATA_DIR / "USmsa_annual_pop_income_2005_2024.csv"
annual_out.to_csv(annual_out_path, index=False)
print(f"Rows : {len(annual_out):,}  |  MSAs: {annual_out['cbsa'].nunique():,}")
print(f"Saved -> {annual_out_path}")


# ── vectorized interpolation to monthly ─────────────────────────────────────
#
# Strategy:
#   1. Pivot each metric to a wide table: rows = anchor dates, cols = cbsa
#   2. Union anchor dates with the full monthly index
#   3. Interpolate by time (linear between anchor points)
#   4. Forward-fill / back-fill to cover endpoints
#   5. Select only month-start dates (Jan 2000 – Dec 2025)
#   6. Melt back to long format

MONTHLY_INDEX = pd.date_range("2000-01-01", "2025-12-01", freq="MS")


def to_monthly(long_df, value_col):
    """
    Convert a long DataFrame with (cbsa, date, value_col) anchor points to a
    monthly long DataFrame covering Jan 2000 – Dec 2025 using time interpolation.
    """
    wide = long_df.pivot_table(index="date", columns="cbsa", values=value_col, aggfunc="mean")
    wide.index = pd.DatetimeIndex(wide.index)
    wide.sort_index(inplace=True)

    # Union anchor dates with monthly index so interpolation spans full range
    all_dates = wide.index.union(MONTHLY_INDEX)
    wide = wide.reindex(all_dates)

    # Linear interpolation between known anchor points
    wide = wide.interpolate(method="time", limit_area="inside")

    # Flat extrapolation outside the range of known data
    wide = wide.ffill().bfill()

    # Keep only month-start rows
    wide = wide.reindex(MONTHLY_INDEX)

    # Melt back to long format
    wide.index.name = "date"
    wide.reset_index(inplace=True)
    long_out = wide.melt(id_vars="date", var_name="cbsa", value_name=value_col)
    return long_out


print("\n=== Interpolating population to monthly ===")
pop_monthly = to_monthly(pop_long, "pop")

print("=== Interpolating household income to monthly ===")
hhi_monthly = to_monthly(hhi_long, "median_hhi")


# ── merge and export ─────────────────────────────────────────────────────────

print("\n=== Merging and exporting ===")
monthly_out = pd.merge(pop_monthly, hhi_monthly, on=["date", "cbsa"], how="outer")
monthly_out = pd.merge(monthly_out, cbsa_names, on="cbsa", how="left")
monthly_out.sort_values(["cbsa", "date"], inplace=True)
monthly_out["pop"] = monthly_out["pop"].round(0).astype("Int64")
monthly_out["median_hhi"] = monthly_out["median_hhi"].round(0).astype("Int64")

# Reorder columns: cbsa, metro_name first
cols = ["cbsa", "metro_name", "date", "pop", "median_hhi"]
monthly_out = monthly_out[cols]

print(monthly_out.head(24).to_string())
print(f"\nRows : {len(monthly_out):,}")
print(f"MSAs : {monthly_out['cbsa'].nunique():,}")
print(f"Date range: {monthly_out['date'].min().date()} -> {monthly_out['date'].max().date()}")

print(os.getcwd())
out_path = DATA_DIR / "USmsa_monthly_pop_income_2000_2025.csv"
monthly_out.to_csv(out_path, index=False)
print(f"\nSaved -> {out_path}")
