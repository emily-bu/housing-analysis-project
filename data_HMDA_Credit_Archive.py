"""
data_HMDA_Credit_Archive.py
=============================
Processes the 2000-2006 archive-era HMDA LAR files (ICPSR deposit
10.3886/E151921V1, a cleaned/harmonized version of the original FFIEC flat
files -- see conversation history for how these were obtained) into the
same per-metro-year credit-condition measures as data_HMDA_Credit.py's
modern-era (2018+) pull, and writes data/USmetro_hmda_credit_annual_2000_2006.csv.

Unlike the modern-era script (which uses CFPB's aggregations API and
therefore can't recover a true median), this one has the actual loan-level
archive files on disk, so loan_to_income here IS a true median (and p75),
not an aggregate approximation.

Input
-----
  data/raw/ICPSR/ICPSR_151921-V1.0/HMDA_LAR_<year>.zip for year in 2000-2006.
  Each zip contains one pipe-delimited HMDA_LAR_<year>.txt, ~1.4-1.9 GB
  uncompressed. These use zip compression method 9 (Deflate64), which
  Python's stdlib `zipfile` cannot decompress -- this script shells out to
  the system `unzip -p` (streamed, nothing extracted to disk) instead.

Schema note: the harmonized files have TWO column layouts across 2000-2006:
  2000-2003 (23 cols): "occupancy_type", no race/ethnicity/rate_spread detail
  2004-2006 (37 cols): "occupancy" (renamed), plus race/ethnicity/rate_spread
  detail added (not used here). Columns are selected by name per-year and
  "occupancy" is renamed to "occupancy_type" for a uniform frame.

Geography: same county-FIPS approach as data_HMDA_Credit.py (NOT msamd --
even where msamd is populated in these files, it's subject to the exact
same Metropolitan-Division-vs-CBSA mismatch verified earlier for the modern
era, so county FIPS is used uniformly for both eras instead).

Units: loan_amount and income are both reported in THOUSANDS of dollars in
archive-era HMDA (unlike modern HMDA, which is dollars for loan_amount and
thousands for income) -- loan_to_income = loan_amount / income is unit-free
either way, but do NOT compare the raw loan_amount/income columns here
directly against the modern-era file without rescaling.

Output columns (matches data_HMDA_Credit.py's modern-era file, plus
loan_to_income_median/p75 which the modern file doesn't have):
  cbsa, metro_name, year, originations, denials, applications, denial_rate,
  orig_dollar_volume, avg_loan_amount, loan_to_income_median, loan_to_income_p75

Notes
-----
* No API key / internet required for the LAR processing itself; the county
  crosswalk still needs one request to the public Census delineation file.
* Runtime: ~1-3 min per year (streamed decompression + chunked parsing of
  15-20M nationwide rows/year, filtered down to our 20 metros' counties).
"""

import subprocess
from pathlib import Path
from io import StringIO

try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

import requests
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
ICPSR_DIR = DATA_DIR / "raw" / "ICPSR" / "ICPSR_151921-V1.0"
OUT_PATH = DATA_DIR / "USmetro_hmda_credit_annual_2000_2006.csv"

CENSUS_DELINEATION_URL = (
    "https://www2.census.gov/programs-surveys/metro-micro/geographies/"
    "reference-files/2023/delineation-files/list1_2023.xlsx"
)

YEARS = list(range(2000, 2007))

# Same 20 metros used throughout this project.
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

# Columns we need, under either schema variant.
WANT_COLS = {
    "activity_year", "action_taken", "loan_purpose",
    "occupancy_type", "occupancy",   # one or the other exists per year
    "loan_amount", "income", "state_code", "county_code",
}


def fetch_cbsa_county_fips():
    """Download the Census CBSA delineation file; return {fips_str: cbsa}."""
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
    return dict(zip(df["fips"], df["CBSA Code"].astype(int)))


def process_year(year, fips_to_cbsa):
    """Stream-decompress + chunk-parse one archive year; return per-cbsa rows."""
    zip_path = ICPSR_DIR / f"HMDA_LAR_{year}.zip"
    inner_name = f"HMDA_LAR_{year}.txt"

    proc = subprocess.Popen(
        ["unzip", "-p", str(zip_path), inner_name],
        stdout=subprocess.PIPE,
    )

    frames = []
    reader = pd.read_csv(
        proc.stdout, sep="|", dtype=str, chunksize=1_000_000,
        usecols=lambda c: c in WANT_COLS, on_bad_lines="skip",
    )
    n_chunks = 0
    for chunk in reader:
        n_chunks += 1
        if "occupancy" in chunk.columns and "occupancy_type" not in chunk.columns:
            chunk = chunk.rename(columns={"occupancy": "occupancy_type"})

        chunk["fips"] = chunk["state_code"].fillna("").str.zfill(2) + \
                        chunk["county_code"].fillna("").str.zfill(3)
        chunk["cbsa"] = chunk["fips"].map(fips_to_cbsa)
        chunk = chunk[chunk["cbsa"].notna()]
        if chunk.empty:
            continue

        chunk["action_taken"]  = pd.to_numeric(chunk["action_taken"], errors="coerce")
        chunk["loan_purpose"]  = pd.to_numeric(chunk["loan_purpose"], errors="coerce")
        chunk["occupancy_type"] = pd.to_numeric(chunk["occupancy_type"], errors="coerce")
        chunk = chunk[(chunk["loan_purpose"] == 1) & (chunk["occupancy_type"] == 1)]
        chunk = chunk[chunk["action_taken"].isin([1, 3])]
        if chunk.empty:
            continue

        chunk["loan_amount"] = pd.to_numeric(chunk["loan_amount"], errors="coerce")
        chunk["income"]      = pd.to_numeric(chunk["income"], errors="coerce")
        frames.append(chunk[["cbsa", "action_taken", "loan_amount", "income"]].copy())

    proc.stdout.close()
    proc.wait()

    if not frames:
        return pd.DataFrame(columns=["cbsa", "action_taken", "loan_amount", "income"])
    print(f"  {year}: {n_chunks} chunks read, {sum(len(f) for f in frames):,} rows kept "
          f"(home-purchase, owner-occ, our 20 metros)")
    return pd.concat(frames, ignore_index=True)


def summarize(df, year):
    rows = []
    for cbsa, g in df.groupby("cbsa"):
        orig = g[g["action_taken"] == 1]
        den  = g[g["action_taken"] == 3]
        n_orig, n_den = len(orig), len(den)
        n_app = n_orig + n_den

        lti = (orig["loan_amount"] / orig["income"]).replace([float("inf"), -float("inf")], pd.NA)
        lti = lti[(lti > 0) & (lti < 20)]   # trim nonsense, same rule as modern script

        rows.append({
            "cbsa": int(cbsa),
            "metro_name": METROS[int(cbsa)],
            "year": year,
            "originations": n_orig,
            "denials": n_den,
            "applications": n_app,
            "denial_rate": (n_den / n_app) if n_app else pd.NA,
            "orig_dollar_volume": orig["loan_amount"].sum() * 1000.0,   # thousands -> dollars
            "avg_loan_amount": (orig["loan_amount"].mean() * 1000.0) if n_orig else pd.NA,
            "loan_to_income_median": lti.median(),
            "loan_to_income_p75": lti.quantile(0.75),
        })
    return rows


def main():
    fips_to_cbsa = fetch_cbsa_county_fips()
    print(f"  {len(fips_to_cbsa)} counties mapped across {len(METROS)} metros")

    all_rows = []
    for year in YEARS:
        print(f"Processing {year}...")
        df = process_year(year, fips_to_cbsa)
        all_rows.extend(summarize(df, year))

    out = pd.DataFrame(all_rows)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT_PATH, index=False)

    print(f"\nRows: {len(out):,}  |  metros: {out['cbsa'].nunique()}  |  years: {sorted(out['year'].unique())}")
    print(out.groupby("year")[["denial_rate", "loan_to_income_median"]].mean().to_string())
    print(f"\nSaved -> {OUT_PATH}")


if __name__ == "__main__":
    main()
