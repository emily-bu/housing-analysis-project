"""
construct_Housing_Panel_Data.py
=====================
Builds housing_data.csv for the top 20 US metro regions (by 2025 population)
plus one US national aggregate row (cbsa=0, metro_name="United States"), at
ANNUAL frequency (one row per cbsa per year, anchored Jul 1).

The annual grid spans the full range hp actually has real Jul data for
(2000 through the latest year -- see ANNUAL_INDEX below), NOT just the
narrower window where pop/hhi anchors exist (2005-2024). Outside that
anchor range, `pop`/`median_hhi` are NA, same placeholder-not-fabricated
approach as the quarterly builder.

Sources
-------
  Pop/HHI: USmsa_annual_pop_income_2005_2024.csv   (raw annual anchors, no
                                                      interpolation, CBSA codes)
  hp     : raw/Metro_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv
            (Zillow ZHVI, "all homes" tier -- single-family + condo, middle
             tier 0.33-0.67 -- actual monthly series, smoothed & seasonally
             adjusted. Only the Jul 1 value of each year is kept, to line up
             with the annual pop/income anchors. Swapped from the single-
             family-only "sfr" tier per user request; same CBSA/RegionID
             crosswalk applies since Zillow uses identical RegionIDs across
             tiers)
  rent   : raw/Metro_zori_uc_sfrcondomfr_sm_month.csv  (Zillow ZORI, "all
             homes plus multifamily" -- broadest ZORI Zillow publishes.
             Smoothed but NOT seasonally adjusted (Zillow doesn't publish an
             SA variant of this broader category, unlike the single-family-
             only "sfr" ZORI series previously used here, which was SA --
             worth keeping in mind for month-to-month reads, though YoY/
             quarter-over-quarter comparisons largely cancel seasonality
             anyway). Actual monthly series from Jan 2015 onward -- only the
             Jul 1 value of each year is kept; NA before 2015, no
             interpolation/backfill)
  cpi_rent: USmetro_cpi_rent_monthly_2000_2025.csv    (BLS CPI "Rent of
             primary residence", actual monthly series -- only the Jul 1
             value of each year is kept. 13 metros + US have data from 2000;
             6 metros only from Dec 2017 (2018 CPI geographic revision);
             Orlando has no metro-specific series at all -- NA throughout,
             no interpolation/backfill; produced by data_BLS_CPI_Rent.py)
  rent_est: derived, not a raw source -- ZORI ("rent") backcast before 2015
             using the ratio of a CPI-rent trend to CPI rent at the date
             ZORI first exists, scaled onto ZORI's dollar level. Real ZORI
             is kept wherever it exists; rent_est_source ("zori_actual" /
             "cpi_backcast") marks which is which. 6 metros with no long
             CPI history of their own, plus Orlando (no CPI area at all),
             use a same-region metro's CPI trend as the proxy instead --
             see RENT_PROXY_CBSA below.
  PPI    : USppi_monthly_2000_2026.csv               (national, actual monthly
             series -- only the Jul 1 value of each year is kept; produced by
             data_BLS_PPI.py)
  Mortgage30Y: USmortgage30y_monthly_2000_2026.csv    (national, actual
             monthly series (mean of that month's weekly Freddie Mac PMMS
             readings) -- only the Jul 1 value of each year is kept;
             produced by data_FRED_Mortgage30Y.py)
  denial_rate, originations, applications, avg_loan_amount,
  loan_to_income_median, loan_to_income_p75:
             USmetro_hmda_credit_annual_2000_2006.csv (archive era, from
             manually-downloaded ICPSR files -- produced by
             data_HMDA_Credit_Archive.py)
             + USmetro_hmda_credit_annual_2007_2017.csv (from CFPB's historic
             loan-level download portal -- produced by
             data_HMDA_Credit_Historic_2007_2017.py)
             + USmetro_hmda_credit_annual_2018_2025.csv (modern era, CFPB's
             loan-level CSV endpoint -- produced by data_HMDA_Credit.py),
             concatenated. All three are filtered to the same universe
             (home purchase, owner-occupied, action_taken in [originated,
             denied]) so loan_to_income is a true loan-level median/p75
             throughout, and denial_rate is on a consistent basis across the
             full 2000-2025 span. Genuinely annual data; NA only for cbsa=0
             (US, not pulled at the national level).
  permits_1unit_units: USmetro_permits_1unit_monthly_2000_2025.csv (Census
             Building Permits Survey, single-family/1-unit only -- produced
             by data_Census_BuildingPermits.py), summed Jan-Dec for the
             calendar-year total (a flow, like HMDA originations, not a
             Jul-1 point sample). permits_geo_consistent flags years where
             the pre-2004 legacy-area-code total covers a smaller footprint
             than today's CBSA for that metro (see that script's docstring
             for which 8 of the 20 metros this affects). No US row.
  saiz_elasticity, saiz_wrluri, saiz_unaval: USmetro_saiz_elasticity_2010.csv
             (Albert Saiz's 2010 QJE housing supply elasticity index --
             produced by data_Saiz_Elasticity.py). TIME-INVARIANT -- merged
             on cbsa alone, so the same value repeats across every year for
             a metro. Meant for use as an INTERACTION term (e.g. elasticity
             x boom-period dummy), never a standalone regressor, since a
             time-invariant covariate is collinear with metro fixed effects.
             saiz_pop_coverage_pct flags metros (notably NY ~60%, Houston
             ~57%, Orlando ~56%) where Saiz's 269-metro sample only covers
             part of today's larger CBSA -- see that script's docstring. No
             US row.

Output columns
--------------
  cbsa, metro_name, date, pop, median_hhi, hp, rent, rent_est,
  rent_est_source, cpi_rent, PPI_ResConst_Goods, Mortgage30Y,
  permits_1unit_units, permits_geo_consistent,
  saiz_elasticity, saiz_wrluri, saiz_unaval, saiz_pop_coverage_pct,
  denial_rate, originations, applications, avg_loan_amount,
  loan_to_income_median, loan_to_income_p75
"""

from pathlib import Path

import pandas as pd
import numpy as np

# data/ lives next to the py/ folder this script sits in
DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# ── Crosswalk: CBSA code  <->  Zillow RegionID ────────────────────────────────
# Top 20 metros ranked by 2025 Census-interpolated population.
# Zillow RegionIDs verified against RegionName / SizeRank in the hp file.
CROSSWALK = [
    #  cbsa   zillow_id   label (for reference only)
    (35620,  394913, "New York, NY"),
    (31080,  753899, "Los Angeles, CA"),
    (16980,  394463, "Chicago, IL"),
    (19100,  394514, "Dallas, TX"),
    (26420,  394692, "Houston, TX"),
    (33100,  394856, "Miami, FL"),
    (47900,  395209, "Washington, DC"),
    (12060,  394347, "Atlanta, GA"),
    (37980,  394974, "Philadelphia, PA"),
    (38060,  394976, "Phoenix, AZ"),
    (14460,  394404, "Boston, MA"),
    (40140,  395025, "Riverside, CA"),
    (41860,  395057, "San Francisco, CA"),
    (19820,  394532, "Detroit, MI"),
    (42660,  395078, "Seattle, WA"),
    (33460,  394865, "Minneapolis, MN"),
    (45300,  395148, "Tampa, FL"),
    (41740,  395056, "San Diego, CA"),
    (19740,  394530, "Denver, CO"),
    (36740,  394943, "Orlando, FL"),
]

# ── National (US) aggregate ──────────────────────────────────────────────────
# Zillow publishes a national "United States" row in the same zhvi file
# (RegionID 102001, RegionType "country"); pop/hhi come from the cbsa=0
# sentinel rows fetched by data_USCB_USmetro_income_population.py; PPI is
# already national with no metro dimension, so it needs no special-casing.
US_CBSA = 0
US_RID  = 102001

# ── Legacy CBSA codes (pre-2013 OMB delineation) ─────────────────────────────
# The 2013 OMB revision (based on the 2010 Census) renamed/renumbered some
# CBSAs. Los Angeles is the one affected metro in our top-20: through 2012 the
# Census Bureau published it as CBSA 31100 "Los Angeles-Long Beach-Santa Ana,
# CA"; from 2013 onward it's CBSA 31080 "Los Angeles-Long Beach-Anaheim, CA".
# Both codes cover the same two counties (Los Angeles + Orange), and ACS
# population is continuous across the 2012->2013 boundary (13.05M under
# 31100 in 2012 vs. 13.13M under 31080 in 2013, no discontinuity), confirming
# this is a pure rename, not a boundary change -- so pre-2013 rows filed under
# 31100 are remapped onto 31080 to extend the LA series back to 2005.
LEGACY_CBSA = {31100: 31080}

cbsa_to_rid  = {cbsa: rid  for cbsa, rid, _ in CROSSWALK}
rid_to_cbsa  = {rid: cbsa  for cbsa, rid, _ in CROSSWALK}
top20_cbsas  = [cbsa for cbsa, _, _ in CROSSWALK]
top20_rids   = [rid  for _, rid, _ in CROSSWALK]

# Fold the US aggregate into the same RegionID <-> cbsa maps so it rides
# through the melt/merge pipeline below alongside the 20 metros.
rid_to_cbsa[US_RID] = US_CBSA
cbsa_to_rid[US_CBSA] = US_RID
all_cbsas = top20_cbsas + [US_CBSA]
all_rids  = top20_rids + [US_RID]

# ── 1. hp ───────────────────────────────────────────────────────────────────

print("Loading hp (Zillow, all-homes tier)...")
zhvi_raw = pd.read_csv(
    DATA_DIR / "raw" / "Metro_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv",
)

# Keep the 20 target metros plus the US national row. Match date columns by
# their "%Y-%m-%d" format rather than by excluding known metadata column
# names (this file has no duplicated date-column block, unlike the old
# single-family-tier file, but strict format-matching is still the safer
# habit).
def _is_zhvi_date_col(c):
    try:
        pd.to_datetime(c, format="%Y-%m-%d")
        return True
    except (ValueError, TypeError):
        return False

date_cols = [c for c in zhvi_raw.columns if _is_zhvi_date_col(c)]
zhvi_sub  = zhvi_raw[zhvi_raw["RegionID"].isin(all_rids)][["RegionID"] + date_cols].copy()

# This file's price columns are already clean floats (unlike the old single-
# family-tier file, which had comma-formatted text values) -- coerce anyway
# as a cheap safety net in case that ever changes.
for _c in date_cols:
    zhvi_sub[_c] = pd.to_numeric(
        zhvi_sub[_c].astype(str).str.replace(",", "", regex=False).str.strip(),
        errors="coerce",
    )

# Melt to long format
zhvi_long = zhvi_sub.melt(id_vars="RegionID", var_name="date", value_name="hp")

# Normalize end-of-month timestamps to month-start (2000-01-31 -> 2000-01-01)
zhvi_long["date"] = pd.to_datetime(zhvi_long["date"]).dt.to_period("M").dt.to_timestamp()

# Map Zillow RegionID -> CBSA
zhvi_long["cbsa"] = zhvi_long["RegionID"].map(rid_to_cbsa)
zhvi_long = zhvi_long[["cbsa", "date", "hp"]].sort_values(["cbsa", "date"]).reset_index(drop=True)

# Keep only the Jul 1 observation of each year, to line up with the annual
# pop/income anchors below (no interpolation -- this is the real July value).
zhvi_long = zhvi_long[zhvi_long["date"].dt.month == 7].reset_index(drop=True)

print(f"  hp rows (Jul-only): {len(zhvi_long):,}  |  metros: {zhvi_long['cbsa'].nunique()}")

# ── 1b. rent (Zillow ZORI, all-homes-plus-multifamily) ──────────────────────

print("Loading rent (Zillow ZORI, all-homes-plus-multifamily)...")
zori_raw = pd.read_csv(
    DATA_DIR / "raw" / "Metro_zori_uc_sfrcondomfr_sm_month.csv",
)

# ZORI's date columns are already clean floats headed "YYYY-MM-DD" (unlike
# the zhvi file's comma-formatted "%m/%d/%Y" columns) -- match on that format.
def _is_zori_date_col(c):
    try:
        pd.to_datetime(c, format="%Y-%m-%d")
        return True
    except (ValueError, TypeError):
        return False

zori_date_cols = [c for c in zori_raw.columns if _is_zori_date_col(c)]
zori_sub = zori_raw[zori_raw["RegionID"].isin(all_rids)][["RegionID"] + zori_date_cols].copy()

zori_long = zori_sub.melt(id_vars="RegionID", var_name="date", value_name="rent")
zori_long["date"] = pd.to_datetime(zori_long["date"]).dt.to_period("M").dt.to_timestamp()
zori_long["cbsa"] = zori_long["RegionID"].map(rid_to_cbsa)
zori_long = zori_long[["cbsa", "date", "rent"]].sort_values(["cbsa", "date"]).reset_index(drop=True)

# Keep only the Jul 1 observation of each year (real value, no interpolation).
# ZORI starts Jan 2015, so rent is NA for every year before 2015.
zori_long = zori_long[zori_long["date"].dt.month == 7].reset_index(drop=True)

print(f"  rent rows (Jul-only): {len(zori_long):,}  |  metros: {zori_long['cbsa'].nunique()}"
      f"  |  range: {zori_long['date'].min().date()} to {zori_long['date'].max().date()}")

# ── 1c. cpi_rent (BLS CPI Rent of Primary Residence) ────────────────────────
# Already a tidy (cbsa, metro_name, date, cpi_rent) long file -- no melting
# needed. Orlando (36740) has no row at all here (no self-representing BLS
# CPI area); 6 other metros only start Dec 2017 -- see data_BLS_CPI_Rent.py.

print("Loading cpi_rent (BLS CPI, Rent of Primary Residence)...")
cpi_rent_long = pd.read_csv(
    DATA_DIR / "USmetro_cpi_rent_monthly_2000_2025.csv", parse_dates=["date"]
)[["cbsa", "date", "cpi_rent"]]

# Keep only the Jul 1 observation of each year (real value, no interpolation).
cpi_rent_long = cpi_rent_long[cpi_rent_long["date"].dt.month == 7].reset_index(drop=True)

print(f"  cpi_rent rows (Jul-only): {len(cpi_rent_long):,}  |  metros: {cpi_rent_long['cbsa'].nunique()}"
      f"  |  range: {cpi_rent_long['date'].min().date()} to {cpi_rent_long['date'].max().date()}")

# ── 1d. rent_est: ZORI backcast via BLS CPI rent as a proxy trend ───────────
# ZORI ("rent") only starts Jan 2015. rent_est extends it backward for each
# metro using the *ratio* of a CPI-rent-of-primary-residence trend to CPI
# rent at the first date ZORI exists, scaled onto ZORI's dollar level --
# real ZORI values are kept wherever they exist; only the pre-2015 gap (and
# any other holes) get the CPI-scaled backcast. rent_est_source records
# which is which so this is never confused with real ZORI downstream.
#
# 6 metros' own CPI rent series only starts Dec 2017 -- too late to backcast
# 2015-2017, let alone earlier -- so those use a same-region metro's CPI
# rent trend instead (confirmed with user):
#   Phoenix, Riverside, San Diego -> Los Angeles
#   Denver                        -> Seattle
#   Minneapolis                  -> Chicago
#   Tampa                        -> Miami (same pairing Orlando already uses)
# Orlando has no BLS CPI area of its own at all -> Miami (confirmed with user).
RENT_PROXY_CBSA = {
    36740: 33100,   # Orlando -> Miami
    38060: 31080,   # Phoenix -> Los Angeles
    40140: 31080,   # Riverside -> Los Angeles
    41740: 31080,   # San Diego -> Los Angeles
    19740: 42660,   # Denver -> Seattle
    33460: 16980,   # Minneapolis -> Chicago
    45300: 33100,   # Tampa -> Miami
}


def build_rent_estimate(rent_df, cpi_rent_df, cbsas):
    """
    rent_df: (cbsa, date, rent) -- real ZORI, NA before 2015.
    cpi_rent_df: (cbsa, date, cpi_rent) -- real BLS CPI rent of primary
    residence, using RENT_PROXY_CBSA's substitute where a metro's own
    series doesn't reach far back enough (or doesn't exist at all).
    Returns (cbsa, date, rent_est, rent_est_source).
    """
    cpi_wide = cpi_rent_df.pivot_table(index="date", columns="cbsa", values="cpi_rent", aggfunc="mean")

    frames = []
    for cbsa in cbsas:
        proxy = RENT_PROXY_CBSA.get(cbsa, cbsa)
        if proxy not in cpi_wide.columns:
            print(f"  [rent_est] cbsa={cbsa}: no CPI rent proxy data at all -- skipped")
            continue

        r = rent_df[rent_df["cbsa"] == cbsa].set_index("date")["rent"]
        c = cpi_wide[proxy].rename("cpi_proxy")
        merged = pd.concat([r, c], axis=1)

        anchor_candidates = merged.index[merged["rent"].notna() & merged["cpi_proxy"].notna()]
        if len(anchor_candidates) == 0:
            print(f"  [rent_est] cbsa={cbsa}: ZORI and proxy CPI rent never overlap -- skipped")
            continue
        anchor = anchor_candidates.min()
        scale = merged.loc[anchor, "rent"] / merged.loc[anchor, "cpi_proxy"]

        est    = merged["rent"].copy()
        source = pd.Series(pd.NA, index=est.index, dtype="object")
        source[est.notna()] = "zori_actual"

        fill_mask = est.isna() & merged["cpi_proxy"].notna()
        est.loc[fill_mask]    = merged.loc[fill_mask, "cpi_proxy"] * scale
        source.loc[fill_mask] = "cpi_backcast"

        frames.append(pd.DataFrame({
            "cbsa": cbsa, "date": est.index,
            "rent_est": est.values, "rent_est_source": source.values,
        }))

    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(
        columns=["cbsa", "date", "rent_est", "rent_est_source"]
    )


print("\nBuilding rent_est (ZORI backcast via CPI-rent proxy trend)...")
rent_est_long = build_rent_estimate(zori_long, cpi_rent_long, all_cbsas)
print(f"  rent_est rows: {len(rent_est_long):,}  |  "
      f"backcast (cpi_backcast): {(rent_est_long['rent_est_source'] == 'cpi_backcast').sum():,}  |  "
      f"actual (zori_actual): {(rent_est_long['rent_est_source'] == 'zori_actual').sum():,}")

# ── 2. Population & household income (raw annual anchors) ───────────────────

print("Loading population / income (raw annual anchors)...")
pop_raw = pd.read_csv(DATA_DIR / "USmsa_annual_pop_income_2005_2024.csv", parse_dates=["date"])

# Fold pre-2013 legacy CBSA codes (e.g. LA's old 31100) onto their current
# code so the pre/post-2013 series joins into one continuous per-metro run.
pop_raw["cbsa"] = pop_raw["cbsa"].replace(LEGACY_CBSA)

pop_sub = pop_raw[pop_raw["cbsa"].isin(all_cbsas)][
    ["cbsa", "metro_name", "date", "pop", "median_hhi"]
].copy().sort_values(["cbsa", "date"]).reset_index(drop=True)
# Nullable Int64 (not plain int64), so merging onto the wider annual scaffold
# below introduces real pandas NA rather than upcasting to float (19940274.0).
pop_sub["pop"] = pop_sub["pop"].astype("Int64")
pop_sub["median_hhi"] = pop_sub["median_hhi"].astype("Int64")

# Legacy-code rows carry no metro_name (the name lookup only covers current
# codes), so fill from the same cbsa's post-2013 name.
pop_sub["metro_name"] = pop_sub.groupby("cbsa")["metro_name"].transform(lambda s: s.ffill().bfill())

print(f"  Pop rows: {len(pop_sub):,}  |  metros: {pop_sub['cbsa'].nunique()}")

# ── 3. PPI (national, no metro dimension) ────────────────────────────────────

print("Loading PPI...")
PPI_COLS = ["PPI_ResConst_Goods"]
ppi = pd.read_csv(DATA_DIR / "USppi_monthly_2000_2026.csv", parse_dates=["date"])
ppi["date"] = ppi["date"].dt.to_period("M").dt.to_timestamp()

# Keep only the Jul 1 observation of each year, to line up with the annual
# pop/income anchors (real July value, not interpolated/averaged).
ppi = ppi[ppi["date"].dt.month == 7][["date"] + PPI_COLS]
print(f"  PPI rows (Jul-only): {len(ppi):,}  |  range: {ppi['date'].min().date()} to {ppi['date'].max().date()}")

# ── 3b. 30-year mortgage rate (national, no metro dimension) ────────────────

print("Loading Mortgage30Y...")
MORTGAGE_COLS = ["Mortgage30Y"]
mortgage = pd.read_csv(DATA_DIR / "USmortgage30y_monthly_2000_2026.csv", parse_dates=["date"])
mortgage["date"] = mortgage["date"].dt.to_period("M").dt.to_timestamp()

# Keep only the Jul 1 observation of each year (real monthly-average value,
# not further interpolated/averaged).
mortgage = mortgage[mortgage["date"].dt.month == 7][["date"] + MORTGAGE_COLS]
print(f"  Mortgage30Y rows (Jul-only): {len(mortgage):,}  |  "
      f"range: {mortgage['date'].min().date()} to {mortgage['date'].max().date()}")

# ── 3c. HMDA credit conditions (2000-2025, no US row) ────────────────────────
# Genuinely annual (HMDA has no sub-annual frequency); matched by year, not
# by exact date, since the panel's date is always Jul 1. Three eras,
# concatenated, all filtered to the same home-purchase/owner-occupied universe
# so loan_to_income and denial_rate are consistent throughout -- see each
# script's docstring. NA only for cbsa=0 (US, not pulled nationally).

print("Loading HMDA credit conditions...")
HMDA_COLS = ["originations", "applications", "denial_rate", "avg_loan_amount",
             "loan_to_income_median", "loan_to_income_p75"]
hmda_archive  = pd.read_csv(DATA_DIR / "USmetro_hmda_credit_annual_2000_2006.csv")
hmda_historic = pd.read_csv(DATA_DIR / "USmetro_hmda_credit_annual_2007_2017.csv")
hmda_modern   = pd.read_csv(DATA_DIR / "USmetro_hmda_credit_annual_2018_2025.csv")
hmda = pd.concat([hmda_archive, hmda_historic, hmda_modern], ignore_index=True)
hmda["date"] = pd.to_datetime(hmda["year"].astype(str) + "-07-01")
hmda = hmda[["cbsa", "date"] + HMDA_COLS]
print(f"  HMDA rows: {len(hmda):,}  |  metros: {hmda['cbsa'].nunique()}"
      f"  |  years: {sorted(hmda['date'].dt.year.unique())}")

# ── 3d. Building permits (single-family, monthly -> calendar-year sum) ──────
# permits_1unit_units is a flow (count authorized that month), so the annual
# figure is the full calendar-year SUM (Jan-Dec), not a Jul-1 point sample
# like the level variables above -- matches how HMDA's originations/
# applications are already annual totals. No US row (not pulled nationally).
# permits_geo_consistent is False for a year if ANY of its 12 months used a
# geographically-smaller pre-2004 legacy-area-code total instead of today's
# CBSA -- see data_Census_BuildingPermits.py's docstring for which 8 of the
# 20 metros this affects (mildly for 5, substantially for Atlanta/Denver/
# Boston) and why it isn't a simple rename like the LA 31100/31080 fix.

print("Loading building permits (single-family)...")
permits_raw = pd.read_csv(DATA_DIR / "USmetro_permits_1unit_monthly_2000_2025.csv", parse_dates=["date"])
permits = (
    permits_raw.groupby(["cbsa", permits_raw["date"].dt.year])
    .agg(permits_1unit_units=("permits_1unit_units", "sum"),
         permits_geo_consistent=("geo_consistent", "all"))
    .reset_index()
    .rename(columns={"date": "year"})
)
permits["date"] = pd.to_datetime(permits["year"].astype(str) + "-07-01")
permits = permits[["cbsa", "date", "permits_1unit_units", "permits_geo_consistent"]]
print(f"  Permits rows: {len(permits):,}  |  metros: {permits['cbsa'].nunique()}"
      f"  |  years: {permits['date'].dt.year.min()}-{permits['date'].dt.year.max()}")

# ── 3e. Saiz (2010) housing supply elasticity (time-invariant, no date) ─────
# A single cross-sectional value per metro -- merged on cbsa alone, so the
# same number repeats across every year's row for that metro. Meant to be
# used as an INTERACTION term (e.g. elasticity x boom-period dummy), never
# as a standalone regressor, since a time-invariant covariate is collinear
# with metro fixed effects -- see data_Saiz_Elasticity.py's docstring for
# the legacy-area crosswalk and the pop_coverage_pct caveat. No US row.

print("Loading Saiz (2010) elasticity...")
saiz = pd.read_csv(DATA_DIR / "USmetro_saiz_elasticity_2010.csv")
saiz = saiz[["cbsa", "elasticity", "WRLURI", "unaval", "pop_coverage_pct"]].rename(
    columns={"elasticity": "saiz_elasticity", "WRLURI": "saiz_wrluri",
             "unaval": "saiz_unaval", "pop_coverage_pct": "saiz_pop_coverage_pct"}
)
print(f"  Saiz rows: {len(saiz):,}  |  metros: {saiz['cbsa'].nunique()}")

# ── 3f. Full annual (cbsa x year) scaffold ───────────────────────────────────
# Spans the full range hp actually has real Jul data for (2000 through the
# latest year), NOT just the narrower window where pop/hhi anchors exist
# (2005-2024). Mirrors the quarterly builder's approach -- previously this
# file's scaffold WAS pop_sub itself, so hp/PPI/Mortgage30Y/HMDA rows outside
# 2005-2024 were silently dropped even though real data existed for them
# (notably all of archive-era HMDA 2000-2004, and the latest Jul-2025 hp
# point) -- see conversation history.

annual_end_year = zhvi_long["date"].max().year
ANNUAL_INDEX = pd.to_datetime([f"{y}-07-01" for y in range(2000, annual_end_year + 1)])

print(f"\nAnnual grid: {ANNUAL_INDEX.min().date()} to {ANNUAL_INDEX.max().date()}  ({len(ANNUAL_INDEX)} years)")

scaffold = pd.MultiIndex.from_product(
    [all_cbsas, ANNUAL_INDEX], names=["cbsa", "date"]
).to_frame(index=False)
metro_name_map = pop_sub.drop_duplicates("cbsa").set_index("cbsa")["metro_name"]
scaffold["metro_name"] = scaffold["cbsa"].map(metro_name_map)

# ── 4. Merge ──────────────────────────────────────────────────────────────────

print("Merging...")
out = pd.merge(scaffold, pop_sub[["cbsa", "date", "pop", "median_hhi"]], on=["cbsa", "date"], how="left")
out = pd.merge(out, zhvi_long, on=["cbsa", "date"], how="left")
out = pd.merge(out, zori_long, on=["cbsa", "date"], how="left")
out = pd.merge(out, cpi_rent_long, on=["cbsa", "date"], how="left")
out = pd.merge(out, rent_est_long, on=["cbsa", "date"], how="left")
out = pd.merge(out, ppi, on="date", how="left")
out = pd.merge(out, mortgage, on="date", how="left")
out = pd.merge(out, hmda, on=["cbsa", "date"], how="left")
out = pd.merge(out, permits, on=["cbsa", "date"], how="left")
out = pd.merge(out, saiz, on="cbsa", how="left")
out = out.sort_values(["cbsa", "date"]).reset_index(drop=True)

# ── 5. Diagnostics ───────────────────────────────────────────────────────────

print(f"\nOutput shape: {out.shape}")
print(f"Metros     : {out['cbsa'].nunique()}  (20 metros + 1 US national aggregate, cbsa=0)")
print(f"Date range : {out['date'].min().date()} to {out['date'].max().date()}")
print(f"hp coverage (non-null): {out['hp'].notna().sum():,} / {len(out):,}")
print(f"pop coverage (non-null): {out['pop'].notna().sum():,} / {len(out):,}"
      f"  (NA outside the 2005-2024 anchor range, by design)")
print(f"rent coverage (non-null): {out['rent'].notna().sum():,} / {len(out):,}  (ZORI starts 2015)")
print(f"rent_est coverage (non-null): {out['rent_est'].notna().sum():,} / {len(out):,}"
      f"  (actual: {(out['rent_est_source'] == 'zori_actual').sum():,}, "
      f"backcast: {(out['rent_est_source'] == 'cpi_backcast').sum():,})")
print(f"cpi_rent coverage (non-null): {out['cpi_rent'].notna().sum():,} / {len(out):,}"
      f"  (Orlando has no series; 6 metros only from 2017)")
print(f"Mortgage30Y coverage (non-null): {out['Mortgage30Y'].notna().sum():,} / {len(out):,}")
print(f"denial_rate coverage (non-null): {out['denial_rate'].notna().sum():,} / {len(out):,}"
      f"  (full 2000-2025 for the 20 metros; no US row)")
print(f"loan_to_income_median coverage (non-null): {out['loan_to_income_median'].notna().sum():,} / {len(out):,}"
      f"  (full 2000-2025 -- all three HMDA eras give true loan-level medians)")
print(f"permits_1unit_units coverage (non-null): {out['permits_1unit_units'].notna().sum():,} / {len(out):,}"
      f"  (full 2000-2025 for the 20 metros; no US row; "
      f"{(out['permits_geo_consistent'] == False).sum()} metro-years flagged geo-inconsistent pre-2004)")
print(f"saiz_elasticity coverage (non-null): {out['saiz_elasticity'].notna().sum():,} / {len(out):,}"
      f"  (time-invariant per metro, broadcast across all years; no US row)")
print()

# Show one row per metro with latest hp
summary = (
    out.dropna(subset=["hp"])
       .groupby("cbsa")[["metro_name","date","pop","hp"]].last()
       .reset_index()
       .sort_values("pop", ascending=False)
)
print("Latest hp per metro:")
print(summary[["cbsa","metro_name","date","pop","hp"]].to_string(index=False))

# ── 6. Save ───────────────────────────────────────────────────────────────────

out_path = DATA_DIR / "US_housing_panel_data.csv"
out.to_csv(out_path, index=False, date_format="%Y-%m-%d")
print(f"\nSaved -> {out_path}")
print(f"Rows: {len(out):,}  |  Columns: {list(out.columns)}")
