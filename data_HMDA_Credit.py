"""
data_HMDA_Credit.py
====================
Pulls annual home-purchase credit-condition measures from the CFPB HMDA
Data Browser (modern era, 2018-2025 only) for the top 20 metros + writes a
tidy annual CSV to data/USmetro_hmda_credit_annual_2018_2025.csv.

Coverage limits (read before using this)
------------------------------------------------------------------------------
* Modern era only (2018+). Earlier years come from the other two HMDA
  scripts in this project: data_HMDA_Credit_Archive.py (2000-2006, from
  manually-downloaded ICPSR files) and data_HMDA_Credit_Historic_2007_2017.py
  (2007-2017, from CFPB's historic download portal).
* HMDA is filed and published ANNUALLY -- there is no monthly/quarterly
  HMDA data. When merged into the quarterly panel, the single annual value
  is broadcast across that year's 4 quarters (see the panel-builder
  scripts), not independently measured each quarter.

Loan-level CSV endpoint, not aggregations (IMPORTANT -- fixes a real bug)
------------------------------------------------------------------------------
An earlier version of this script used CFPB's *aggregations* endpoint
(`/v2/data-browser-api/view/aggregations`) with only `years` + `counties` +
`actions_taken` filters. That endpoint has NO occupancy-type filter and
wasn't given a loan_purposes filter either, so it counted ALL loan purposes
(home purchase + refinance + home improvement + ...) and ALL occupancy types
(owner-occupied + second home + investment property) -- a much broader,
higher-denial-rate population than the home-purchase + owner-occupied filter
used by both the 2000-2006 and 2007-2017 scripts. This produced a spurious
~2x jump in denial_rate between 2017 (12%) and 2018 (26%) that was a
methodology artifact, not a real credit-tightening event.

Fix: use the loan-level CSV download endpoint instead
(`/v2/data-browser-api/view/csv`), which returns real loan-level rows
(occupancy_type, loan_purpose, action_taken, loan_amount, income, ...) for a
given year + county list, filtered server-side to `loan_purposes=1` (home
purchase) to keep the download size down, then filtered client-side to
`occupancy_type == 1` (owner-occupied) and `action_taken in [1, 3]`, exactly
matching the other two scripts' universe. This also means loan_to_income
here is now a TRUE median/p75 (loan-level data), not an aggregate
approximation -- matching the archive and historic-era files, an
improvement over the old aggregations-based version.

Units: loan_amount in this CSV is already in whole dollars (not thousands,
unlike the pre-2018 LAR format used by the other two scripts); income is in
thousands, same as always. loan_amount is divided by 1000 before computing
loan_to_income so the ratio is on the same unit-free basis as 2000-2017.

Geography: county-based, NOT msamd/CBSA-code-based
------------------------------------------------------------------------------
HMDA's own "msamd" field is at the Metropolitan DIVISION level for 11 of
our 20 metros (NY, LA, Chicago, Dallas, Washington DC, Miami, Philadelphia,
Boston, San Francisco, Detroit, Seattle) -- querying by the standard CBSA
code silently returns zero rows for these. Metropolitan Division codes
also don't reliably match Census's current delineation (verified: even
after mapping DC's 3 official 2023 divisions, 2 of 3 returned zero,
undercounting DC by ~5x). Querying by each metro's constituent COUNTY
FIPS codes (pulled from the Census CBSA delineation file) sidesteps this
entirely and is used uniformly across all three HMDA scripts in this
project.

Output columns (matches the archive and historic-era files):
  cbsa, metro_name, year, originations, denials, applications, denial_rate,
  orig_dollar_volume, avg_loan_amount, loan_to_income_median, loan_to_income_p75

Notes
-----
* No API key required -- uses CFPB's public data-browser-api.
* If cert verification fails (TLS-inspecting proxy), install `truststore`.
* Runtime: ~1-2 min per metro (8 year-requests each, one per metro-year;
  each request is several MB to several tens of MB).
"""

import sys
import time
from pathlib import Path
from io import BytesIO

try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

import requests
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
OUT_PATH = DATA_DIR / "USmetro_hmda_credit_annual_2018_2025.csv"

CENSUS_DELINEATION_URL = (
    "https://www2.census.gov/programs-surveys/metro-micro/geographies/"
    "reference-files/2023/delineation-files/list1_2023.xlsx"
)

CSV_API = "https://ffiec.cfpb.gov/v2/data-browser-api/view/csv"

YEARS = list(range(2018, 2026))

# Same 20 metros used throughout this project (cbsa -> label).
METROS = {
    35620: "New York, NY",
    31080: "Los Angeles, CA",
    16980: "Chicago, IL",
    19100: "Dallas, TX",
    26420: "Houston, TX",
    33100: "Miami, FL",
    47900: "Washington, DC",
    12060: "Atlanta, GA",
    37980: "Philadelphia, PA",
    38060: "Phoenix, AZ",
    14460: "Boston, MA",
    40140: "Riverside, CA",
    41860: "San Francisco, CA",
    19820: "Detroit, MI",
    42660: "Seattle, WA",
    33460: "Minneapolis, MN",
    45300: "Tampa, FL",
    41740: "San Diego, CA",
    19740: "Denver, CO",
    36740: "Orlando, FL",
}

WANT_COLS = ["action_taken", "loan_purpose", "occupancy_type", "loan_amount", "income"]


def fetch_cbsa_county_fips():
    """Download the Census CBSA delineation file and return {cbsa: [fips, ...]}."""
    print("Fetching Census CBSA delineation file...")
    r = requests.get(CENSUS_DELINEATION_URL, timeout=60)
    r.raise_for_status()
    df = pd.read_excel(pd.io.common.BytesIO(r.content), header=2)
    df["CBSA Code"] = pd.to_numeric(df["CBSA Code"], errors="coerce")
    df = df[df["CBSA Code"].isin(METROS)].copy()
    df["fips"] = (
        df["FIPS State Code"].astype(int).astype(str).str.zfill(2)
        + df["FIPS County Code"].astype(int).astype(str).str.zfill(3)
    )
    out = {}
    for cbsa, g in df.groupby("CBSA Code"):
        out[int(cbsa)] = g["fips"].tolist()
    missing = set(METROS) - set(out)
    if missing:
        print(f"  WARNING: no counties found for cbsa {missing}")
    return out


def fetch_year(year, counties_csv):
    """Download one metro-year's home-purchase loan-level rows; return a DataFrame."""
    params = {"years": str(year), "counties": counties_csv, "loan_purposes": "1"}
    r = requests.get(CSV_API, params=params, timeout=90)
    r.raise_for_status()
    df = pd.read_csv(BytesIO(r.content), usecols=WANT_COLS, low_memory=False)
    for col in ["action_taken", "occupancy_type"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ["loan_amount", "income"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df[(df["occupancy_type"] == 1) & (df["action_taken"].isin([1, 3]))]
    df["loan_amount"] = df["loan_amount"] / 1000.0   # whole dollars -> thousands, matches income's scale
    return df


def summarize(df, cbsa, year):
    orig = df[df["action_taken"] == 1]
    den  = df[df["action_taken"] == 3]
    n_orig, n_den = len(orig), len(den)
    n_app = n_orig + n_den

    lti = (orig["loan_amount"] / orig["income"]).replace([float("inf"), -float("inf")], pd.NA)
    lti = lti[(lti > 0) & (lti < 20)]   # trim nonsense, same rule as the other two HMDA scripts

    return {
        "cbsa": cbsa,
        "metro_name": METROS[cbsa],
        "year": year,
        "originations": n_orig,
        "denials": n_den,
        "applications": n_app,
        "denial_rate": (n_den / n_app) if n_app else pd.NA,
        "orig_dollar_volume": orig["loan_amount"].sum() * 1000.0,   # thousands -> dollars
        "avg_loan_amount": (orig["loan_amount"].mean() * 1000.0) if n_orig else pd.NA,
        "loan_to_income_median": lti.median(),
        "loan_to_income_p75": lti.quantile(0.75),
    }


def main():
    t_start = time.time()
    county_fips = fetch_cbsa_county_fips()
    print(f"  {len(county_fips)} metros with county lists  "
          f"({time.time() - t_start:.0f}s elapsed)", flush=True)

    rows = []
    for mi, (cbsa, label) in enumerate(METROS.items(), 1):
        counties_csv = ",".join(county_fips.get(cbsa, []))
        if not counties_csv:
            print(f"  SKIP {label}: no county list", flush=True)
            continue
        for year in YEARS:
            t0 = time.time()
            try:
                df = fetch_year(year, counties_csv)
                rows.append(summarize(df, cbsa, year))
                print(f"  [{mi}/{len(METROS)}] {label} {year}: {len(df):,} rows "
                      f"({time.time() - t0:.1f}s)  [{time.time() - t_start:.0f}s total]",
                      flush=True)
            except Exception as e:
                print(f"  [{mi}/{len(METROS)}] FAIL {label} {year}: {type(e).__name__}: {e} "
                      f"({time.time() - t0:.1f}s)", flush=True)
                continue
        # Incremental save after each metro -- so a later interruption doesn't
        # lose everything already fetched.
        pd.DataFrame(rows).to_csv(OUT_PATH, index=False)

    out = pd.DataFrame(rows)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT_PATH, index=False)

    print(f"\nRows: {len(out):,}  |  metros: {out['cbsa'].nunique()}  |  years: {sorted(out['year'].unique())}")
    print(out.groupby("year")[["denial_rate", "loan_to_income_median"]].mean().to_string())
    print(f"\nSaved -> {OUT_PATH}  ({time.time() - t_start:.0f}s total)")


if __name__ == "__main__":
    main()
