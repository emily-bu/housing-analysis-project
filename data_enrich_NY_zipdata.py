"""
data_enrich_NY_zipdata.py
=========================
Adds three derived columns to  data/US_housing_zip_data_newyork.csv  and writes
the file back in place:

  distance to city : straight-line miles from the ZIP centroid to Midtown
                     Manhattan            (from  data/nyzipdistance.csv )
  pop_2010         : ZCTA population as of 2010-04-01
  pop_2020         : ZCTA population as of 2020-04-01
                     (both from  data/USzip_monthly_pop_income_2000_2025.csv )

All inputs are sibling CSVs already in  data/ , produced by
data_compute_distance_from_NYC.py  and  data_USCB_USzip_income_population.py .

The script is idempotent: any pre-existing copies of these columns (and older
pop_census_* columns) are dropped before the fresh values are appended.
"""

from pathlib import Path

import pandas as pd

DATA_DIR     = Path(__file__).resolve().parent.parent / "data"
ZIPDATA_CSV  = DATA_DIR / "US_housing_zip_data_newyork.csv"
DISTANCE_CSV = DATA_DIR / "nyzipdistance.csv"
ZIPPOP_CSV   = DATA_DIR / "USzip_monthly_pop_income_2000_2025.csv"

POP_2010_DATE = "2010-04-01"          # decennial census reference date
POP_2020_DATE = "2020-04-01"

DERIVED_COLS = ["distance to city", "pop_2010", "pop_2020"]
STALE_COLS   = DERIVED_COLS + ["pop_census_2010", "pop_census_2020"]


def main():
    hz = pd.read_csv(ZIPDATA_CSV, dtype={"RegionName": str})
    print(f"Loaded {ZIPDATA_CSV.name}: {hz.shape[0]} ZIPs x {hz.shape[1]} cols")
    hz = hz.drop(columns=[c for c in STALE_COLS if c in hz.columns])

    key = hz["RegionName"].str.zfill(5)          # 8701 -> 08701

    # ── distance to city ────────────────────────────────────────────────────
    dist = pd.read_csv(DISTANCE_CSV, dtype={"ZIP": str})
    dist_lookup = dist.set_index(dist["ZIP"].str.zfill(5))["Distance to NYC (miles)"]
    hz["distance to city"] = key.map(dist_lookup)
    print(f"  distance to city : {hz['distance to city'].notna().sum()}/{len(hz)} matched")

    # ── pop_2010 / pop_2020 from the monthly ZCTA population panel ───────────
    zpop = pd.read_csv(ZIPPOP_CSV, dtype={"zcta": str}, usecols=["date", "zcta", "pop"])
    for col, dt in [("pop_2010", POP_2010_DATE), ("pop_2020", POP_2020_DATE)]:
        snap = zpop.loc[zpop["date"] == dt].set_index("zcta")["pop"]
        hz[col] = key.map(snap).round().astype("Int64")
        print(f"  {col:<16} : {hz[col].notna().sum()}/{len(hz)} matched  (as of {dt})")

    hz.to_csv(ZIPDATA_CSV, index=False)
    print(f"\nSaved -> {ZIPDATA_CSV}")
    print(f"  final shape: {hz.shape}  |  appended cols: {DERIVED_COLS}")


if __name__ == "__main__":
    main()
