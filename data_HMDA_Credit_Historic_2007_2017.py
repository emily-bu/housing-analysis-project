"""
data_HMDA_Credit_Historic_2007_2017.py
========================================
Fills the 2007-2017 gap between the archive-era pull (data_HMDA_Credit_Archive.py,
2000-2006, from manually-downloaded ICPSR files) and the modern-era pull
(data_HMDA_Credit.py, 2018-2025, from CFPB's aggregations API). Writes
data/USmetro_hmda_credit_annual_2007_2017.csv in the same format as both.

Source: CFPB's historic HMDA LAR download portal
(files.consumerfinance.gov/hmda-historic-loan-data/), which -- unlike the
pre-2007 FFIEC archive -- serves plain, directly-downloadable nationwide
loan-level CSVs (zipped) for 2007-2017, one "all-records" file per year
(includes denials and originations, not just originated loans). No bot
protection, no API key.

URL pattern: https://files.consumerfinance.gov/hmda-historic-loan-data/
             hmda_<year>_nationwide_all-records_labels.zip

This is a BIG pull: each year's zip is ~0.9-1.7 GB compressed, ~9-13 GB
uncompressed (one CSV per year, ~15-20M nationwide rows, bloated by several
human-readable "_name" label columns alongside the numeric codes). Each
year's zip is downloaded to data/raw/CFPB_historic/, streamed+chunk-parsed
via `unzip -p` into just our 20 metros, then DELETED (not kept -- ~12 GB
total across all 11 years is not worth retaining once the per-metro summary
is extracted; re-run this script if a re-derivation is ever needed).

Schema: this is the standard pre-2018 HMDA LAR layout (as_of_year,
action_taken, loan_purpose, owner_occupancy, loan_amount_000s,
applicant_income_000s, state_code, county_code, msamd, ...). loan_amount_000s
and applicant_income_000s are both already in THOUSANDS of dollars, same
scale as the 2000-2006 archive file's loan_amount/income -- loan_to_income
values are directly comparable across 2000-2025 without rescaling.

Geography: county-FIPS based, NOT msamd -- same reasoning as the other two
HMDA scripts (msamd is Metropolitan-Division-level for 11 of our 20 metros
and doesn't cleanly map to CBSA codes; county FIPS sidesteps this).

Output columns (matches both the archive and modern files):
  cbsa, metro_name, year, originations, denials, applications, denial_rate,
  orig_dollar_volume, avg_loan_amount, loan_to_income_median, loan_to_income_p75

Notes
-----
* Runtime: ~3-8 min per year (download, depends on connection, + streamed
  decompression/chunked parsing of 15-20M nationwide rows/year).
* If cert verification fails (TLS-inspecting proxy), install `truststore`.
"""

import subprocess
from pathlib import Path

try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

import requests
import pandas as pd

DATA_DIR    = Path(__file__).resolve().parent.parent / "data"
RAW_DIR     = DATA_DIR / "raw" / "CFPB_historic"
OUT_PATH    = DATA_DIR / "USmetro_hmda_credit_annual_2007_2017.csv"

CENSUS_DELINEATION_URL = (
    "https://www2.census.gov/programs-surveys/metro-micro/geographies/"
    "reference-files/2023/delineation-files/list1_2023.xlsx"
)

CFPB_URL_TMPL = (
    "https://files.consumerfinance.gov/hmda-historic-loan-data/"
    "hmda_{year}_nationwide_all-records_labels.zip"
)

YEARS = list(range(2007, 2018))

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

WANT_COLS = {
    "as_of_year", "action_taken", "loan_purpose", "owner_occupancy",
    "loan_amount_000s", "applicant_income_000s", "state_code", "county_code",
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


def download_year(year):
    """Stream-download one year's zip to RAW_DIR; return its path."""
    url = CFPB_URL_TMPL.format(year=year)
    zip_path = RAW_DIR / f"hmda_{year}_nationwide_all-records_labels.zip"
    if zip_path.exists():
        print(f"  {year}: zip already on disk, skipping download")
        return zip_path

    print(f"  {year}: downloading {url} ...")
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length", 0))
        done = 0
        with open(zip_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024 * 8):
                f.write(chunk)
                done += len(chunk)
        print(f"  {year}: downloaded {done / 1e9:.2f} GB"
              + (f" (expected {total / 1e9:.2f} GB)" if total else ""))
    return zip_path


def process_year(year, zip_path, fips_to_cbsa):
    """Stream-decompress + chunk-parse one year's CSV; return per-cbsa rows."""
    inner_name = f"hmda_{year}_nationwide_all-records_labels.csv"

    proc = subprocess.Popen(
        ["unzip", "-p", str(zip_path), inner_name],
        stdout=subprocess.PIPE,
    )

    frames = []
    reader = pd.read_csv(
        proc.stdout, dtype=str, chunksize=1_000_000,
        usecols=lambda c: c in WANT_COLS, on_bad_lines="skip",
    )
    n_chunks = 0
    for chunk in reader:
        n_chunks += 1
        chunk["fips"] = chunk["state_code"].fillna("").str.zfill(2) + \
                        chunk["county_code"].fillna("").str.zfill(3)
        chunk["cbsa"] = chunk["fips"].map(fips_to_cbsa)
        chunk = chunk[chunk["cbsa"].notna()]
        if chunk.empty:
            continue

        chunk["action_taken"]     = pd.to_numeric(chunk["action_taken"], errors="coerce")
        chunk["loan_purpose"]     = pd.to_numeric(chunk["loan_purpose"], errors="coerce")
        chunk["owner_occupancy"]  = pd.to_numeric(chunk["owner_occupancy"], errors="coerce")
        chunk = chunk[(chunk["loan_purpose"] == 1) & (chunk["owner_occupancy"] == 1)]
        chunk = chunk[chunk["action_taken"].isin([1, 3])]
        if chunk.empty:
            continue

        chunk["loan_amount"] = pd.to_numeric(chunk["loan_amount_000s"], errors="coerce")
        chunk["income"]      = pd.to_numeric(chunk["applicant_income_000s"], errors="coerce")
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
        lti = lti[(lti > 0) & (lti < 20)]   # trim nonsense, same rule as the other two HMDA scripts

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
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    fips_to_cbsa = fetch_cbsa_county_fips()
    print(f"  {len(fips_to_cbsa)} counties mapped across {len(METROS)} metros")

    all_rows = []
    for year in YEARS:
        print(f"Processing {year}...")
        zip_path = download_year(year)
        df = process_year(year, zip_path, fips_to_cbsa)
        all_rows.extend(summarize(df, year))
        zip_path.unlink()
        print(f"  {year}: deleted {zip_path.name} after processing")

    out = pd.DataFrame(all_rows)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT_PATH, index=False)

    print(f"\nRows: {len(out):,}  |  metros: {out['cbsa'].nunique()}  |  years: {sorted(out['year'].unique())}")
    print(out.groupby("year")[["denial_rate", "loan_to_income_median"]].mean().to_string())
    print(f"\nSaved -> {OUT_PATH}")


if __name__ == "__main__":
    main()
