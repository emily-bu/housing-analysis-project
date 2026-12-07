"""
hmda_metro_credit.py
====================
Builds a metro-year panel of HMDA-derived credit-condition measures for use in
the 2000-2006 vs 2022-2025 housing boom comparison.

RUN THIS LOCALLY, not in a sandboxed environment -- it needs open internet
access to CFPB / FFIEC.

Output measures (one row per metro-year):
    originations          count of originated home-purchase loans
    applications          count of applications acted upon (originated + denied)
    denial_rate           denied / (originated + denied)
    loan_to_income        median of (loan_amount / applicant_income)
    hi_income_share       share of originations to applicants >120% of MSA median
    lo_income_share       share of originations to applicants <80% of MSA median
    orig_per_capita       originations / population   (needs separate pop file)

------------------------------------------------------------------------------
IMPORTANT: HMDA COMES IN THREE ERAS. There is no single source for 2000-2025.
------------------------------------------------------------------------------
  2018 - latest   "Modernized" HMDA. CFPB Data Browser + API. Includes LTV,
                  DTI, interest rate, loan term. THIS SCRIPT AUTOMATES THIS ERA.

  2007 - 2017     FFIEC archive LAR files, one flat file per year, fixed schema.
                  No LTV, no DTI, no rate. Rate spread present (2004+).
                  Manual download; loader provided below.

  2000 - 2006     FFIEC archive, older layout. Field positions differ.
                  Rate spread only from 2004. MSA definitions changed in 2003
                  (old MSA -> CBSA), so metro identity must be rebuilt from
                  county composition, not from the MSA code.
                  Manual download; see notes at bottom.

  Latest year available is roughly (current year - 1) to (current year - 2).
  As of late 2026 that means 2024 certainly, 2025 probably. NOT 2026.
------------------------------------------------------------------------------
"""

import time
import json
from pathlib import Path

import pandas as pd
import requests

OUT = Path("./out")
OUT.mkdir(exist_ok=True)
RAW = Path("./raw")
RAW.mkdir(exist_ok=True)

# ---------------------------------------------------------------------------
# 1. METRO DEFINITIONS
# ---------------------------------------------------------------------------
# Hold metros fixed by CBSA code for the modern era. For the pre-2003 era you
# must map old MSA codes to these CBSAs via county composition -- see notes.
#
# 20 large metros spanning high / low supply elasticity. Replace with your own.
METROS = {
    "35620": "New York-Newark-Jersey City, NY-NJ-PA",
    "31080": "Los Angeles-Long Beach-Anaheim, CA",
    "16980": "Chicago-Naperville-Elgin, IL-IN-WI",
    "19100": "Dallas-Fort Worth-Arlington, TX",
    "26420": "Houston-The Woodlands-Sugar Land, TX",
    "47900": "Washington-Arlington-Alexandria, DC-VA-MD-WV",
    "33100": "Miami-Fort Lauderdale-Pompano Beach, FL",
    "37980": "Philadelphia-Camden-Wilmington, PA-NJ-DE-MD",
    "12060": "Atlanta-Sandy Springs-Alpharetta, GA",
    "38060": "Phoenix-Mesa-Chandler, AZ",
    "14460": "Boston-Cambridge-Newton, MA-NH",
    "41860": "San Francisco-Oakland-Berkeley, CA",
    "40140": "Riverside-San Bernardino-Ontario, CA",
    "19820": "Detroit-Warren-Dearborn, MI",
    "42660": "Seattle-Tacoma-Bellevue, WA",
    "33460": "Minneapolis-St. Paul-Bloomington, MN-WI",
    "41740": "San Diego-Chula Vista-Carlsbad, CA",
    "45300": "Tampa-St. Petersburg-Clearwater, FL",
    "19740": "Denver-Aurora-Lakewood, CO",
    "12580": "Baltimore-Columbia-Towson, MD",
}

# ---------------------------------------------------------------------------
# 2. MODERN ERA (2018+) -- CFPB Data Browser API
# ---------------------------------------------------------------------------
API = "https://ffiec.cfpb.gov/v2/data-browser-api/view"

# action_taken codes: 1=originated, 2=approved not accepted, 3=denied,
#                     4=withdrawn, 5=file closed incomplete
# loan_purpose:       1=home purchase, 31=refinance, 32=cash-out refinance


def fetch_aggregation(year, msamd, **filters):
    """Hit the aggregations endpoint. Returns list of dicts."""
    params = {"years": str(year), "msamds": str(msamd)}
    params.update({k: v for k, v in filters.items()})
    r = requests.get(f"{API}/aggregations", params=params, timeout=90)
    r.raise_for_status()
    return r.json().get("aggregations", [])


def fetch_csv(year, msamd, **filters):
    """
    Pull the filtered loan-level CSV for one metro-year.

    This is the honest route for loan_to_income and the income-share measures:
    the aggregations endpoint gives you counts and sums, but a *median*
    loan-to-income ratio cannot be recovered from sums. Sums would give you
    (total loan / total income), which is a ratio of aggregates and is
    dominated by the largest loans -- not the same statistic and not robust.

    One metro-year of purchase originations is typically 20k-200k rows.
    """
    params = {"years": str(year), "msamds": str(msamd)}
    params.update(filters)
    r = requests.get(f"{API}/csv", params=params, timeout=600, stream=True)
    r.raise_for_status()
    path = RAW / f"hmda_{msamd}_{year}.csv"
    with open(path, "wb") as f:
        for chunk in r.iter_content(chunk_size=1 << 20):
            f.write(chunk)
    return path


# Columns we actually need. Requesting fewer keeps these files manageable.
MODERN_COLS = [
    "activity_year",
    "derived_msa_md",
    "action_taken",
    "loan_purpose",
    "occupancy_type",
    "loan_amount",
    "income",                 # in thousands
    "applicant_age",
    "loan_to_value_ratio",    # 2018+ only
    "debt_to_income_ratio",   # 2018+ only
    "interest_rate",          # 2018+ only
    "loan_term",
    "tract_minority_population_percent",
    "ffiec_msa_md_median_family_income",
]


def summarize_modern(path):
    """Collapse one loan-level metro-year file into the panel measures."""
    df = pd.read_csv(
        path,
        usecols=lambda c: c in MODERN_COLS,
        dtype={"derived_msa_md": str},
        low_memory=False,
    )

    # Owner-occupied home purchase only. Investor and refi loans respond to
    # different forces and mixing them makes the credit measure ambiguous.
    df = df[(df["loan_purpose"] == 1) & (df["occupancy_type"] == 1)]

    acted = df[df["action_taken"].isin([1, 3])]
    orig = df[df["action_taken"] == 1]

    # loan_amount is dollars in modern HMDA; income is THOUSANDS of dollars.
    inc = pd.to_numeric(orig["income"], errors="coerce") * 1000.0
    amt = pd.to_numeric(orig["loan_amount"], errors="coerce")
    lti = (amt / inc).replace([float("inf"), -float("inf")], pd.NA)
    lti = lti[(lti > 0) & (lti < 20)]          # trim nonsense

    msa_mfi = pd.to_numeric(
        orig["ffiec_msa_md_median_family_income"], errors="coerce"
    )
    rel_inc = inc / msa_mfi

    n_acted = len(acted)
    n_orig = len(orig)

    return {
        "activity_year": int(df["activity_year"].iloc[0]),
        "cbsa": str(df["derived_msa_md"].iloc[0]).zfill(5),
        "applications": n_acted,
        "originations": n_orig,
        "denial_rate": (n_acted - n_orig) / n_acted if n_acted else pd.NA,
        "loan_to_income": lti.median(),
        "loan_to_income_p75": lti.quantile(0.75),
        "hi_income_share": (rel_inc > 1.2).mean(),
        "lo_income_share": (rel_inc < 0.8).mean(),
        "median_ltv": pd.to_numeric(
            orig.get("loan_to_value_ratio"), errors="coerce"
        ).median(),
        "median_dti": pd.to_numeric(
            orig.get("debt_to_income_ratio"), errors="coerce"
        ).median(),
    }


def build_modern(years=range(2018, 2026)):
    rows = []
    for year in years:
        for msamd in METROS:
            try:
                p = RAW / f"hmda_{msamd}_{year}.csv"
                if not p.exists():
                    print(f"  downloading {msamd} {year} ...", flush=True)
                    fetch_csv(year, msamd, actions_taken="1,3", loan_purposes="1")
                    time.sleep(1.0)          # be polite to CFPB
                rows.append(summarize_modern(p))
                print(f"  ok {METROS[msamd][:28]:30s} {year}", flush=True)
            except Exception as e:
                print(f"  FAIL {msamd} {year}: {type(e).__name__}: {e}")
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "hmda_modern_2018plus.csv", index=False)
    return out


# ---------------------------------------------------------------------------
# 3. ARCHIVE ERA (2000-2017) -- manual download, then load here
# ---------------------------------------------------------------------------
# Download from:  https://www.ffiec.gov/hmda/hmdaproducts.htm
#                 (LAR files, one zip per year, ~1-3 GB uncompressed)
# Also available as a bulk mirror on the CFPB site for 2007-2017.
#
# The 2000-2006 and 2007-2017 layouts BOTH report:
#     as_of_year, msa_md, action_taken, loan_purpose, owner_occupancy,
#     loan_amount_000s, applicant_income_000s, hud_median_family_income
# which is everything you need for loan_to_income, denial_rate, and the
# income-share measures. NOT reported: LTV, DTI, interest rate.
#
# NOTE THE UNIT CHANGE: in archive HMDA, loan_amount is in THOUSANDS.
# In modern HMDA (2018+) it is in DOLLARS. Getting this wrong produces a
# 1000x break in your loan_to_income series exactly at 2018 -- which would
# look like a dramatic change in lending standards and be entirely an artifact.

ARCHIVE_COLS = {
    "as_of_year": "activity_year",
    "msamd": "cbsa",
    "action_taken": "action_taken",
    "loan_purpose": "loan_purpose",
    "owner_occupancy": "occupancy_type",
    "loan_amount_000s": "loan_amount_000s",
    "applicant_income_000s": "income_000s",
    "hud_median_family_income": "msa_mfi",
}


def summarize_archive(path, year):
    """
    Collapse one archive-era LAR file (all metros) into panel rows.
    Column names vary slightly by vintage -- inspect the header first and
    adjust ARCHIVE_COLS if a KeyError fires.
    """
    usecols = list(ARCHIVE_COLS.keys())
    chunks = pd.read_csv(
        path, usecols=lambda c: c in usecols, dtype=str,
        chunksize=1_000_000, low_memory=False,
    )

    keep = []
    for ch in chunks:
        ch = ch.rename(columns=ARCHIVE_COLS)
        ch["cbsa"] = ch["cbsa"].str.zfill(5)
        ch = ch[ch["cbsa"].isin(METROS)]
        keep.append(ch)
    df = pd.concat(keep, ignore_index=True)

    for c in ["action_taken", "loan_purpose", "occupancy_type"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df[(df["loan_purpose"] == 1) & (df["occupancy_type"] == 1)]

    rows = []
    for cbsa, g in df.groupby("cbsa"):
        acted = g[g["action_taken"].isin([1, 3])]
        orig = g[g["action_taken"] == 1]

        # BOTH in thousands here -- ratio is unit-free, but scale to dollars
        # for the income-share comparison against msa_mfi (also thousands).
        inc_k = pd.to_numeric(orig["income_000s"], errors="coerce")
        amt_k = pd.to_numeric(orig["loan_amount_000s"], errors="coerce")
        lti = (amt_k / inc_k).replace([float("inf"), -float("inf")], pd.NA)
        lti = lti[(lti > 0) & (lti < 20)]

        mfi_k = pd.to_numeric(orig["msa_mfi"], errors="coerce")
        rel_inc = inc_k / mfi_k

        n_acted, n_orig = len(acted), len(orig)
        rows.append({
            "activity_year": year,
            "cbsa": cbsa,
            "applications": n_acted,
            "originations": n_orig,
            "denial_rate": (n_acted - n_orig) / n_acted if n_acted else pd.NA,
            "loan_to_income": lti.median(),
            "loan_to_income_p75": lti.quantile(0.75),
            "hi_income_share": (rel_inc > 1.2).mean(),
            "lo_income_share": (rel_inc < 0.8).mean(),
            "median_ltv": pd.NA,     # not reported pre-2018
            "median_dti": pd.NA,     # not reported pre-2018
        })
    return pd.DataFrame(rows)


def build_archive(files):
    """files: dict of {year: path_to_LAR_csv}"""
    out = pd.concat(
        [summarize_archive(p, y) for y, p in sorted(files.items())],
        ignore_index=True,
    )
    out.to_csv(OUT / "hmda_archive_2000_2017.csv", index=False)
    return out


# ---------------------------------------------------------------------------
# 4. STITCH + SANITY CHECKS
# ---------------------------------------------------------------------------
def stitch_and_check(modern, archive):
    panel = pd.concat([archive, modern], ignore_index=True)
    panel = panel.sort_values(["cbsa", "activity_year"]).reset_index(drop=True)
    panel["metro_name"] = panel["cbsa"].map(METROS)
    panel["orig_growth"] = panel.groupby("cbsa")["originations"].pct_change()
    panel.to_csv(OUT / "hmda_metro_panel.csv", index=False)

    print("\n=== SANITY CHECKS ===")

    # (a) the 2018 unit-break check. This is the one that will bite you.
    a = panel[panel.activity_year.between(2015, 2017)]["loan_to_income"].median()
    b = panel[panel.activity_year.between(2018, 2020)]["loan_to_income"].median()
    print(f"median LTI 2015-17: {a:.3f}   2018-20: {b:.3f}   ratio: {b/a:.3f}")
    if not (0.7 < b / a < 1.4):
        print("  *** DISCONTINUITY AT 2018 -- check loan_amount units ***")

    # (b) balanced panel?
    counts = panel.groupby("cbsa").size()
    print(f"\nyears per metro: min={counts.min()} max={counts.max()}")
    if counts.nunique() > 1:
        print("  *** UNBALANCED -- interaction terms will be hard to read ***")
        print(counts[counts < counts.max()])

    # (c) does the credit story actually differ across the two booms?
    for label, yrs in [("boom1 2000-06", range(2000, 2007)),
                       ("normal 2012-19", range(2012, 2020)),
                       ("boom2 2022-25", range(2022, 2026))]:
        sub = panel[panel.activity_year.isin(yrs)]
        if len(sub):
            print(f"\n{label}:  LTI={sub.loan_to_income.median():.3f}  "
                  f"denial={sub.denial_rate.median():.3f}  "
                  f"orig_growth={sub.orig_growth.median():.3f}")

    return panel


if __name__ == "__main__":
    print("Modern era (2018+) from CFPB API:")
    modern = build_modern(years=range(2018, 2026))

    print("\nArchive era: download LAR files from")
    print("  https://www.ffiec.gov/hmda/hmdaproducts.htm")
    print("then call build_archive({2000: 'raw/lar2000.csv', ...})")

    # archive = build_archive({y: f"raw/lar{y}.csv" for y in range(2000, 2018)})
    # panel = stitch_and_check(modern, archive)
