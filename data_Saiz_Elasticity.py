"""
data_Saiz_Elasticity.py
=========================
Pulls Albert Saiz's (2010, QJE) metro-level housing supply elasticity index
for our 20 metros and writes data/USmetro_saiz_elasticity_2010.csv.

This is a single, TIME-INVARIANT cross-sectional measure per metro (physical
land-unavailability + regulatory stringency circa mid-2000s) -- there is no
"later vintage" to update to; see conversation history for why that's fine
(it's meant to be interacted with a time-varying boom-period indicator, not
used as a standalone time-series regressor).

Source: MIT Urban Economics Lab's public data page
(urbaneconomics.mit.edu/research/data), which hosts Saiz's own replication
Stata file (269 metros) via a public Google Drive link. No API key.

Geography: SAME legacy 1999 OMB MSA/PMSA/CMSA code system (column
`msanecma`) used by the pre-2004 Building Permits data -- reuses
CROSSWALK_LEGACY from data_Census_BuildingPermits.py directly rather than
re-deriving it. Saiz's 269-metro sample doesn't cover every PMSA component
of every CMSA (e.g. Nassau-Suffolk and Bergen-Passaic aren't in it at all),
so for CMSA-era metros that split into multiple legacy pieces, this takes a
population-weighted average of whichever pieces Saiz DOES have (weighted by
Saiz's own 2000-vintage population column), and reports what fraction of
today's full CBSA population that covers (`pop_coverage_pct`) so a metro
whose number rests on a smaller, core-only sample is visible, not silently
blended away. Coverage ranges from ~56% (Orlando, Houston) to ~95%+
(Chicago); Boston and Detroit exceed 100% because their legacy area
(Boston's NECMA, Detroit's CMSA) was geographically LARGER than today's
narrower CBSA.

Boston is a special case: its legacy PMSA code (1120, used by the permits
crosswalk) isn't in Saiz's sample at all -- only the broader NECMA-level
code (1123, Boston-Worcester-Lawrence-Lowell-Brockton) is, so that single
value is used directly (no weighting needed, already one blended entry).

Output columns:
  cbsa, metro_name, elasticity, WRLURI, unaval, n_components,
  saiz_pop_sum, pop_coverage_pct

  elasticity: Saiz's headline housing supply elasticity (higher = more
    elastic / easier to build; population-weighted across matched legacy
    components where more than one exists).
  WRLURI: Wharton Residential Land Use Regulatory Index (regulatory
    stringency sub-component), population-weighted the same way.
  unaval: share of land within ~50km of the metro center that's
    unbuildable (water/steep slope) -- the physical-geography sub-component,
    population-weighted the same way.
  n_components: how many legacy-era pieces were averaged together.
  saiz_pop_sum: total population across those matched pieces (Saiz's own
    circa-2000 population column, not current).
  pop_coverage_pct: saiz_pop_sum as a % of today's full CBSA population
    (2024 ACS) -- a transparency flag, not a correction.

Notes
-----
* No API key required -- public Google Drive download link.
* This file does NOT get broadcast across the date axis in the panel
  builders' intermediate steps; it's merged on cbsa alone (not date), so the
  same value repeats across every row for a given metro -- see
  data_construct_Housing_Panel_Data.py / _quarterly.py.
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
OUT_PATH = DATA_DIR / "USmetro_saiz_elasticity_2010.csv"

SAIZ_URL = "https://drive.google.com/uc?id=1RnTT3f6w2LHjH7iPKnXqlTTkeHeMQ8ea&export=download"

POP_PATH = DATA_DIR / "USmsa_annual_pop_income_2005_2024.csv"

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

# Same legacy (col1, col2) pairs as data_Census_BuildingPermits.py's
# CROSSWALK_LEGACY -- duplicated here (not imported) per this project's
# convention of each data script being self-contained. col2 != 9999 is the
# wanted msanecma code; col2 == 9999 means col1 itself is the code
# (standalone MSA, no PMSA split).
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
    14460: [(1122, 1120)],   # not in Saiz's sample -- overridden to NECMA 1123 below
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

# Boston's legacy PMSA code (1120) isn't in Saiz's 269-metro sample; only
# the broader NECMA code (1123, Boston-Worcester-Lawrence-Lowell-Brockton)
# is -- use that single value directly instead of the permits crosswalk's
# component list.
BOSTON_OVERRIDE_CODE = 1123


def fetch_saiz():
    print("Downloading Saiz (2010) elasticity file from MIT Urban Economics Lab...")
    r = requests.get(SAIZ_URL, timeout=60)
    r.raise_for_status()
    tmp_path = DATA_DIR / "_saiz_raw.dta"
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path.write_bytes(r.content)
    df = pd.read_stata(tmp_path)
    tmp_path.unlink()
    df["msanecma"] = df["msanecma"].astype(int)
    print(f"  {len(df)} metro rows fetched")
    return df.set_index("msanecma")


def main():
    saiz = fetch_saiz()

    pop = pd.read_csv(POP_PATH, parse_dates=["date"])
    pop_latest = pop[pop["date"] == "2024-07-01"].set_index("cbsa")["pop"]

    rows = []
    for cbsa, label in METROS.items():
        if cbsa == 14460:
            codes_wanted = {BOSTON_OVERRIDE_CODE}
        else:
            pairs = CROSSWALK_LEGACY[cbsa]
            codes_wanted = {c2 for c1, c2 in pairs if c2 != 9999} | {c1 for c1, c2 in pairs if c2 == 9999}

        matched = [c for c in codes_wanted if c in saiz.index]
        if not matched:
            print(f"  WARNING: no Saiz match for {label} (cbsa {cbsa})")
            continue
        sub = saiz.loc[matched]
        w = sub["population"]

        saiz_pop_sum = int(w.sum())
        current_pop = pop_latest.get(cbsa)
        coverage = (saiz_pop_sum / current_pop * 100) if current_pop else None

        rows.append({
            "cbsa": cbsa,
            "metro_name": label,
            "elasticity": (sub["elasticity"] * w).sum() / w.sum(),
            "WRLURI": (sub["WRLURI"] * w).sum() / w.sum(),
            "unaval": (sub["unaval"] * w).sum() / w.sum(),
            "n_components": len(matched),
            "saiz_pop_sum": saiz_pop_sum,
            "pop_coverage_pct": round(coverage, 1) if coverage is not None else None,
        })

    out = pd.DataFrame(rows)
    out.to_csv(OUT_PATH, index=False)

    print(f"\n{out.to_string(index=False)}")
    print(f"\nRows: {len(out)}  |  metros: {out['cbsa'].nunique()}")
    print(f"Saved -> {OUT_PATH}")


if __name__ == "__main__":
    main()
