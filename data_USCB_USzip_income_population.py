import requests
import pandas as pd
import numpy as np
import os
from pathlib import Path

# housing_price_v2/data — resolved from this script's location, not the CWD
DATA_DIR = Path(__file__).resolve().parent.parent / "data"

MY_KEY = "b6912296e11aadf113118ef747dd464cacba19af"

# ── low-level fetch ──────────────────────────────────────────────────────────

def fetch_census(url, params):
    r = requests.get(url, params=params, timeout=60)
    r.raise_for_status()
    data = r.json()
    return pd.DataFrame(data[1:], columns=data[0])


# ── Census 2000 decennial (SF1/SF3) ─────────────────────────────────────────

def get_decennial_2000_pop(api_key):
    """Census 2000 SF1 – total population by ZCTA (P001001)."""
    url = "https://api.census.gov/data/2000/dec/sf1"
    params = {"get": "P001001", "for": "zip code tabulation area:*", "key": api_key}
    df = fetch_census(url, params)
    df.rename(columns={"P001001": "pop", "zip code tabulation area": "zcta"}, inplace=True)
    df["pop"] = pd.to_numeric(df["pop"], errors="coerce")
    # Census 2000 reference date: April 1, 2000
    df["date"] = pd.Timestamp("2000-04-01")
    return df[["zcta", "date", "pop"]]


def get_decennial_2000_income(api_key):
    """Census 2000 SF3 – median household income by ZCTA (P053001, in 1999 dollars)."""
    url = "https://api.census.gov/data/2000/dec/sf3"
    params = {"get": "P053001", "for": "zip code tabulation area:*", "key": api_key}
    df = fetch_census(url, params)
    df.rename(columns={"P053001": "median_hhi", "zip code tabulation area": "zcta"}, inplace=True)
    df["median_hhi"] = pd.to_numeric(df["median_hhi"], errors="coerce")
    df.loc[df["median_hhi"] < 0, "median_hhi"] = np.nan
    df["date"] = pd.Timestamp("2000-04-01")
    return df[["zcta", "date", "median_hhi"]]


# ── ACS 5-Year (2009–2024) ───────────────────────────────────────────────────
# ACS 5-year ZCTA data is available from vintage 2009 onward.
# Vintage 2020 was released with COVID caveats; we include it but handle errors.
# Anchor each vintage to July 1 of the vintage year (midpoint convention).

ACS_YEARS = list(range(2009, 2025))   # 2009 … 2024


def get_acs5_pop(year, api_key):
    """ACS 5-Year – total population (B01003_001E) by ZCTA."""
    url = f"https://api.census.gov/data/{year}/acs/acs5"
    params = {"get": "B01003_001E", "for": "zip code tabulation area:*", "key": api_key}
    try:
        df = fetch_census(url, params)
    except Exception as e:
        print(f"    [pop {year}] skipped: {e}")
        return None
    df.rename(columns={"B01003_001E": "pop", "zip code tabulation area": "zcta"}, inplace=True)
    df["pop"] = pd.to_numeric(df["pop"], errors="coerce")
    df["date"] = pd.Timestamp(f"{year}-07-01")
    return df[["zcta", "date", "pop"]]


def get_acs5_income(year, api_key):
    """ACS 5-Year – median household income (B19013_001E) by ZCTA."""
    url = f"https://api.census.gov/data/{year}/acs/acs5"
    params = {"get": "B19013_001E", "for": "zip code tabulation area:*", "key": api_key}
    try:
        df = fetch_census(url, params)
    except Exception as e:
        print(f"    [hhi {year}] skipped: {e}")
        return None
    df.rename(columns={"B19013_001E": "median_hhi", "zip code tabulation area": "zcta"}, inplace=True)
    df["median_hhi"] = pd.to_numeric(df["median_hhi"], errors="coerce")
    df.loc[df["median_hhi"] < 0, "median_hhi"] = np.nan   # Census error codes (e.g. -666666666)
    df["date"] = pd.Timestamp(f"{year}-07-01")
    return df[["zcta", "date", "median_hhi"]]


# ── collect all annual anchor points ────────────────────────────────────────

print("=== Census 2000 decennial ===")
pop_frames  = [get_decennial_2000_pop(MY_KEY)]
hhi_frames  = [get_decennial_2000_income(MY_KEY)]

print("\n=== ACS 5-Year population (2009–2024) ===")
for yr in ACS_YEARS:
    print(f"  fetching pop {yr}...")
    df = get_acs5_pop(yr, MY_KEY)
    if df is not None:
        pop_frames.append(df)

print("\n=== ACS 5-Year household income (2009–2024) ===")
for yr in ACS_YEARS:
    print(f"  fetching hhi {yr}...")
    df = get_acs5_income(yr, MY_KEY)
    if df is not None:
        hhi_frames.append(df)

pop_long = pd.concat(pop_frames, ignore_index=True)
hhi_long = pd.concat(hhi_frames, ignore_index=True)


# ── export raw annual anchor points (no interpolation) ──────────────────────
# One row per zcta per Census/ACS vintage actually released: 2000 decennial
# (Apr 1, 2000) + ACS 5-Year 2009-2024 (anchored Jul 1 of each vintage year).
# No monthly filling/interpolation/extrapolation is applied here.

print("\n=== Exporting raw annual (non-interpolated) series ===")
annual_out = pd.merge(pop_long, hhi_long, on=["zcta", "date"], how="outer")
annual_out.sort_values(["zcta", "date"], inplace=True)
annual_out["pop"] = annual_out["pop"].round(0).astype("Int64")
annual_out["median_hhi"] = annual_out["median_hhi"].round(0).astype("Int64")

annual_out_path = DATA_DIR / "USzip_annual_pop_income_2000_2024.csv"
annual_out.to_csv(annual_out_path, index=False)
print(f"Rows : {len(annual_out):,}  |  ZCTAs: {annual_out['zcta'].nunique():,}")
print(f"Saved -> {annual_out_path}")


# ── vectorized interpolation to monthly ─────────────────────────────────────
#
# Strategy:
#   1. Pivot each metric to a wide table: rows = anchor dates, cols = zcta
#   2. Union the anchor dates with the full monthly index
#   3. Interpolate by time (linear between anchor points)
#   4. Forward-fill / back-fill to cover the endpoints
#   5. Select only the month-start dates (Jan 2000 – Dec 2025)
#   6. Melt back to long format

MONTHLY_INDEX = pd.date_range("2000-01-01", "2025-12-01", freq="MS")


def to_monthly(long_df, value_col):
    """
    Convert a long DataFrame with (zcta, date, value_col) anchor points to a
    monthly long DataFrame covering Jan 2000 – Dec 2025 using time interpolation.
    """
    # Pivot: rows = anchor dates, columns = zcta values
    wide = long_df.pivot_table(index="date", columns="zcta", values=value_col, aggfunc="mean")
    wide.index = pd.DatetimeIndex(wide.index)
    wide.sort_index(inplace=True)

    # Include monthly index dates alongside anchor dates so interpolation
    # covers the full range even where anchors don't land on month starts
    all_dates = wide.index.union(MONTHLY_INDEX)
    wide = wide.reindex(all_dates)

    # Linear interpolation between known anchor points (by elapsed time)
    wide = wide.interpolate(method="time", limit_area="inside")

    # Flat extrapolation outside the range of known data
    wide = wide.ffill().bfill()

    # Keep only month-start rows
    wide = wide.reindex(MONTHLY_INDEX)

    # Melt back to long format
    wide.index.name = "date"
    wide.reset_index(inplace=True)
    long_out = wide.melt(id_vars="date", var_name="zcta", value_name=value_col)
    return long_out


print("\n=== Interpolating population to monthly ===")
pop_monthly = to_monthly(pop_long, "pop")

print("=== Interpolating household income to monthly ===")
hhi_monthly = to_monthly(hhi_long, "median_hhi")

# ── merge and export ─────────────────────────────────────────────────────────

print("\n=== Merging and exporting ===")
monthly_out = pd.merge(pop_monthly, hhi_monthly, on=["date", "zcta"], how="outer")
monthly_out.sort_values(["zcta", "date"], inplace=True)
monthly_out["pop"] = monthly_out["pop"].round(0).astype("Int64")
monthly_out["median_hhi"] = monthly_out["median_hhi"].round(0).astype("Int64")

print(monthly_out.head(24).to_string())
print(f"\nRows : {len(monthly_out):,}")
print(f"ZCTAs: {monthly_out['zcta'].nunique():,}")
print(f"Date range: {monthly_out['date'].min().date()} -> {monthly_out['date'].max().date()}")

print(os.getcwd())
out_path = DATA_DIR / "USzip_monthly_pop_income_2000_2025.csv"
monthly_out.to_csv(out_path, index=False)
print(f"\nSaved -> {out_path}")
