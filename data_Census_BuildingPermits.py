"""
data_Census_BuildingPermits.py
================================
Pulls single-family (1-unit) building permits authorized, monthly, by metro,
from the Census Bureau's Building Permits Survey (BPS), for our 20 metros,
2000-present. Writes data/USmetro_permits_1unit_monthly_2000_2025.csv.

Source: www2.census.gov/econ/bps/ -- free flat-file downloads, no API key.
Monthly single-month (non-cumulative) files, not the year-to-date ones:
  2000-01 through 2023-12 : "Metro (ending 2023)/ma{YY}{MM}c.txt"
  2024-01 onward          : "CBSA (beginning Jan 2024)/cbsa{YY}{MM}c.txt"
Both have the same column layout (comma-delimited, no header complications
beyond 2 header rows + 1 blank line): the "1-unit Units" count is always the
7th comma-separated field (0-indexed position 6), regardless of era.

Only single-family (1-unit structures) is pulled -- the series most
comparable to the ZHVI single-family-tier price index already in this
panel. Multi-family (2-unit/3-4 unit/5+ unit) permits are not pulled.

Geography: TWO ERAS, a real discontinuity, not just a rename
------------------------------------------------------------------------------
Jan 2004 onward: areas are coded by standard CBSA code (column index 2),
identical to the CBSA codes used everywhere else in this project -- a direct
one-row-per-metro lookup, no crosswalk needed.

2000-2003: areas use the OLDER 1999 OMB MSA/PMSA/CMSA system (column 1 = MSA
or parent-CMSA code, column 2 = PMSA code or 9999 if not split), which does
NOT align 1:1 with today's CBSA boundaries. Verified county-by-county
against the Census CBSA delineation file (see conversation / CROSSWALK_LEGACY
below for the resulting area-code lists):

  * 12 of 20 metros match their current CBSA's counties exactly (NY, LA,
    Miami, Philadelphia, Phoenix, Riverside, San Francisco, Detroit,
    Seattle, Tampa, San Diego, Orlando) -- safe to splice 2000-2003 onto
    2004+ with no discontinuity.
  * 8 metros do NOT match: the legacy-era area is geographically SMALLER
    than today's CBSA because the metro's official boundary has grown since
    1999 (not a parsing issue -- those additional counties genuinely weren't
    part of any BPS-tracked metro area back then). Mild (1-2 missing
    counties out of 10-23): Chicago, Dallas, Houston, Washington DC,
    Minneapolis. Severe: Atlanta (missing 9 of 29 current counties), Denver
    (missing 5 of 10). Boston is structurally different again -- its 1999
    definition splits counties by individual town rather than whole county,
    so it has no whole-county legacy match at all, though BPS still reports
    one aggregate "Boston, MA-NH PMSA" number covering a slightly smaller
    town-mix than today's whole-county CBSA.

Per user instruction, 2000-2003 IS included for all 20 metros using the best
available legacy-code sum, but every row carries a `geo_consistent` flag
(True from 2004 onward always; True pre-2004 only for the 12 clean-match
metros; False pre-2004 for the 8 mismatched ones) so downstream analysis can
exclude or caveat the inconsistent metro-years rather than treat 2000-2003
as directly comparable to 2004+ for those 8.

Output columns: cbsa, metro_name, date, permits_1unit_units, geo_consistent

Notes
-----
* No API key required.
* ~26 years x 12 months = ~310 small flat-file requests; a 404 means that
  month hasn't been published yet (stops the pull for that year).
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
OUT_PATH = DATA_DIR / "USmetro_permits_1unit_monthly_2000_2025.csv"

BASE_LEGACY = "https://www2.census.gov/econ/bps/Metro%20(ending%202023)/"
BASE_MODERN = "https://www2.census.gov/econ/bps/CBSA%20(beginning%20Jan%202024)/"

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

# 2000-2003 legacy (col1, col2) area-code pairs to sum per metro, verified
# against the 1999 OMB county-level definitions (99mfips.txt) and the 2023
# CBSA delineation file -- see module docstring.
CROSSWALK_LEGACY = {
    35620: [(5602, 875), (5602, 5380), (5602, 5015), (5602, 5600), (5602, 5190), (5602, 5640), (5602, 3640)],
    31080: [(4472, 4480), (4472, 5945)],
    16980: [(1602, 1600), (1602, 2960)],
    19100: [(1922, 1920), (1922, 2800)],
    26420: [(3362, 3360), (3362, 2920), (3362, 1145)],
    33100: [(4992, 5000), (4992, 2680), (8960, 9999)],
    47900: [(8872, 8840)],
    12060: [(520, 9999)],
    37980: [(6162, 6160), (6162, 9160)],
    38060: [(6200, 9999)],
    14460: [(1122, 1120)],
    40140: [(4472, 6780)],
    41860: [(7362, 7360), (7362, 5775)],
    19820: [(2162, 440), (2162, 2160)],
    42660: [(7602, 7600), (7602, 8200)],
    33460: [(5120, 9999)],
    45300: [(8280, 9999)],
    41740: [(7320, 9999)],
    19740: [(2082, 2080)],
    36740: [(5960, 9999)],
}

# Whether the pre-2004 legacy-code sum covers exactly the same counties as
# today's CBSA (True) or is a geographic undercount (False) -- see docstring.
GEO_CONSISTENT_PRE2004 = {
    35620: True, 31080: True, 16980: False, 19100: False, 26420: False,
    33100: True, 47900: False, 12060: False, 37980: True, 38060: True,
    14460: False, 40140: True, 41860: True, 19820: True, 42660: True,
    33460: False, 45300: True, 41740: True, 19740: False, 36740: True,
}

# LA's CBSA code was renamed in the 2013 OMB revision (31100 -> 31080, a pure
# rename -- identical counties, verified elsewhere in this project). BPS kept
# using 31100 in its files through 2013; this lets extract_modern() match
# either code when looking up today's cbsa=31080.
LEGACY_CBSA = {31100: 31080}

UNITS_COL = 6   # 0-indexed position of "1-unit Units" in every BPS metro file


def _fetch_file(year, month, suffix):
    """suffix: 'c' (single month) or 'y' (year-to-date cumulative through that month)."""
    yy = year % 100
    if year < 2024:
        url = BASE_LEGACY + f"ma{yy:02d}{month:02d}{suffix}.txt"
    else:
        url = BASE_MODERN + f"cbsa{yy:02d}{month:02d}{suffix}.txt"
    r = requests.get(url, timeout=30)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    lines = r.text.splitlines()
    if not lines or not lines[0].startswith("Survey"):
        return None   # blocked/malformed response (seen once for ma0606c.txt -- a WAF quirk, not a real 404)
    return [ln.split(",") for ln in lines[3:] if ln.strip()]


def _rows_to_map(rows):
    """{(col1, col2): 1-unit Units} for every parseable row."""
    m = {}
    for r in rows:
        if len(r) <= UNITS_COL:
            continue
        try:
            m[(int(r[1]), int(r[2]))] = float(r[UNITS_COL])
        except ValueError:
            continue
    return m


def fetch_month(year, month):
    """
    Fetch one month's {(col1, col2): 1-unit Units} map. Falls back to
    differencing the year-to-date ('y') files against the previous month's
    if the direct single-month ('c') file is unavailable for a reason other
    than "not yet published" (confirmed live: ma0606c.txt is blocked by a
    WAF rule specific to that exact filename -- neighboring months and the
    'y' variant for that same month both fetch fine, so this is a one-off
    quirk, not a real gap). Returns None if genuinely not yet published.
    """
    rows = _fetch_file(year, month, "c")
    if rows is not None:
        return _rows_to_map(rows)

    ytd_this = _fetch_file(year, month, "y")
    if ytd_this is None:
        return None   # genuinely not published yet

    this_map = _rows_to_map(ytd_this)
    if month == 1:
        return this_map   # January's YTD IS the standalone month

    ytd_prev = _fetch_file(year, month - 1, "y")
    if ytd_prev is None:
        return None
    prev_map = _rows_to_map(ytd_prev)
    return {k: this_map[k] - prev_map.get(k, 0.0) for k in this_map}


def extract_modern(filemap, cbsa):
    """cbsa may match either its current code or a legacy alias (see LEGACY_CBSA)."""
    codes = {cbsa} | {old for old, new in LEGACY_CBSA.items() if new == cbsa}
    for (c1, c2), val in filemap.items():
        if c2 in codes:
            return val
    return None


def extract_legacy(filemap, pairs):
    total = 0.0
    found = False
    for key, val in filemap.items():
        if key in pairs:
            total += val
            found = True
    return total if found else None


def main():
    records = []
    year = 2000
    import datetime
    this_year = datetime.date.today().year

    while year <= this_year:
        any_month_this_year = False
        for month in range(1, 13):
            filemap = fetch_month(year, month)
            if filemap is None:
                continue
            any_month_this_year = True
            date = f"{year}-{month:02d}-01"
            for cbsa, label in METROS.items():
                if year < 2004:
                    val = extract_legacy(filemap, set(CROSSWALK_LEGACY[cbsa]))
                    consistent = GEO_CONSISTENT_PRE2004[cbsa]
                else:
                    val = extract_modern(filemap, cbsa)
                    consistent = True
                records.append({
                    "cbsa": cbsa, "metro_name": label, "date": date,
                    "permits_1unit_units": val, "geo_consistent": consistent,
                })
        print(f"  {year}: {'ok' if any_month_this_year else 'no data published'}")
        if not any_month_this_year and year > 2000:
            break
        year += 1

    out = pd.DataFrame(records)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT_PATH, index=False)

    print(f"\nRows: {len(out):,}  |  metros: {out['cbsa'].nunique()}  |  "
          f"date range: {out['date'].min()} to {out['date'].max()}")
    print(f"NA permits_1unit_units: {out['permits_1unit_units'].isna().sum()}")
    print(f"geo_consistent=False rows: {(~out['geo_consistent']).sum()}")
    print(f"\nSaved -> {OUT_PATH}")


if __name__ == "__main__":
    main()
