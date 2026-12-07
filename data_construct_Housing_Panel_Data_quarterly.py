"""
data_construct_Housing_Panel_Data_quarterly.py
===============================================
Builds US_housing_panel_data_quarterly.csv for the top 20 US metro regions
plus one US national aggregate row (cbsa=0, metro_name="United States"), at
QUARTERLY frequency (1/1, 4/1, 7/1, 10/1 of each year).

The quarterly grid spans the full range hp/PPI actually cover (2000-Q1
through the latest quarter both have real data for -- see QUARTERLY_INDEX
below), NOT just the narrower window where pop/hhi anchors exist. Outside
the pop/hhi anchor range (2005-Q3 - 2024-Q3), `pop`/`median_hhi` are left
as NA rather than extrapolated/flat-filled -- a placeholder to be replaced
later with a real projection/extrapolation, not fabricated data.

Sources
-------
  Pop/HHI: USmsa_annual_pop_income_2005_2024.csv   (raw annual anchors,
             anchored Jul 1) -- linearly interpolated between consecutive
             annual anchors (constant-trend assumption) to fill 1/1, 4/1,
             10/1; left as NA before the first anchor (2005-07-01) or after
             the last (2024-07-01) -- no extrapolation.
  hp     : raw/Metro_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv
             (Zillow ZHVI, "all homes" tier -- single-family + condo, middle
             tier 0.33-0.67 -- actual monthly series, smoothed & seasonally
             adjusted -- the real 1/1, 4/1, 7/1, 10/1 observation is used
             directly, no interpolation. Swapped from the single-family-
             only "sfr" tier per user request; same CBSA/RegionID crosswalk
             applies since Zillow uses identical RegionIDs across tiers)
  rent   : raw/Metro_zori_uc_sfrcondomfr_sm_month.csv  (Zillow ZORI, "all
             homes plus multifamily" -- broadest ZORI Zillow publishes.
             Smoothed but NOT seasonally adjusted (Zillow doesn't publish an
             SA variant of this broader category, unlike the single-family-
             only "sfr" ZORI series previously used here, which was SA).
             Actual monthly series from Jan 2015 onward -- the real
             quarter-start observation is used directly; NA before 2015, no
             backfill)
  cpi_rent: USmetro_cpi_rent_monthly_2000_2025.csv    (BLS CPI "Rent of
             primary residence", actual monthly series -- the real quarter-
             start observation is used directly. 13 metros + US have data
             from 2000; 6 metros only from Dec 2017 (2018 CPI geographic
             revision); Orlando has no metro-specific series at all -- NA
             throughout, no interpolation/backfill; produced by
             data_BLS_CPI_Rent.py)
  rent_est: derived, not a raw source -- ZORI ("rent") backcast before 2015
             using the ratio of a CPI-rent trend to CPI rent at the date
             ZORI first exists, scaled onto ZORI's dollar level. Real ZORI
             is kept wherever it exists; rent_est_source ("zori_actual" /
             "cpi_backcast") marks which is which. 6 metros with no long
             CPI history of their own, plus Orlando (no CPI area at all),
             use a same-region metro's CPI trend as the proxy instead --
             see RENT_PROXY_CBSA below.
  PPI    : USppi_monthly_2000_2026.csv               (national, actual
             monthly series -- the real 1/1, 4/1, 7/1, 10/1 observation is
             used directly; produced by data_BLS_PPI.py)
  Mortgage30Y: USmortgage30y_monthly_2000_2026.csv    (national, actual
             monthly series (mean of that month's weekly Freddie Mac PMMS
             readings) -- the real quarter-start observation is used
             directly; produced by data_FRED_Mortgage30Y.py)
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
             denied]) so loan_to_income/denial_rate are consistent across
             the full span. Genuinely annual data, broadcast across all 4
             quarters of the matching year (HMDA has no sub-annual
             frequency -- one annual value repeated, not 4 independent
             quarterly readings). NA only for cbsa=0 (US, not pulled
             nationally).
  permits_1unit_units: USmetro_permits_1unit_monthly_2000_2025.csv (Census
             Building Permits Survey, single-family/1-unit only -- produced
             by data_Census_BuildingPermits.py), summed over each calendar
             quarter's 3 months for a real quarterly total (a flow, unlike
             HMDA this is genuinely sub-annual, not broadcast). permits_geo_
             consistent flags quarters where the pre-2004 legacy-area-code
             total covers a smaller footprint than today's CBSA for that
             metro (see that script's docstring for which 8 of the 20
             metros this affects). No US row.
  saiz_elasticity, saiz_wrluri, saiz_unaval: USmetro_saiz_elasticity_2010.csv
             (Albert Saiz's 2010 QJE housing supply elasticity index --
             produced by data_Saiz_Elasticity.py). TIME-INVARIANT -- merged
             on cbsa alone, so the same value repeats across every quarter
             for a metro. Meant for use as an INTERACTION term (e.g.
             elasticity x boom-period dummy), never a standalone regressor,
             since a time-invariant covariate is collinear with metro fixed
             effects. saiz_pop_coverage_pct flags metros (notably NY ~60%,
             Houston ~57%, Orlando ~56%) where Saiz's 269-metro sample only
             covers part of today's larger CBSA -- see that script's
             docstring. No US row.

Output columns
--------------
  cbsa, metro_name, date, pop, median_hhi, hp, rent, rent_est,
  rent_est_source, cpi_rent, PPI_ResConst_Goods, Mortgage30Y,
  denial_rate, originations, applications, avg_loan_amount,
  loan_to_income_median, loan_to_income_p75, permits_1unit_units,
  permits_geo_consistent, saiz_elasticity, saiz_wrluri, saiz_unaval,
  saiz_pop_coverage_pct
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
# See data_construct_Housing_Panel_Data.py for the full explanation. Through
# 2012, Los Angeles was published as CBSA 31100 ("...Santa Ana, CA"); from
# 2013 onward it's CBSA 31080 ("...Anaheim, CA"). Same two counties, ACS
# population is continuous across the boundary -- a pure rename.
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

# ── 1. hp (actual monthly values, sampled at calendar-quarter starts) ───────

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

# Keep only the real calendar-quarter-start observations (Jan/Apr/Jul/Oct) --
# actual monthly data, no interpolation.
zhvi_long = zhvi_long[zhvi_long["date"].dt.month.isin([1, 4, 7, 10])].reset_index(drop=True)

print(f"  hp rows (quarterly): {len(zhvi_long):,}  |  metros: {zhvi_long['cbsa'].nunique()}")
print(f"  hp range: {zhvi_long['date'].min().date()} to {zhvi_long['date'].max().date()}")

# ── 1b. rent (Zillow ZORI, all-homes-plus-multifamily, calendar-quarter starts) ─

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

# Keep only the real calendar-quarter-start observations (actual monthly
# value, not interpolated). ZORI starts Jan 2015, so rent is NA before that.
zori_long = zori_long[zori_long["date"].dt.month.isin([1, 4, 7, 10])].reset_index(drop=True)

print(f"  rent rows (quarterly): {len(zori_long):,}  |  metros: {zori_long['cbsa'].nunique()}"
      f"  |  range: {zori_long['date'].min().date()} to {zori_long['date'].max().date()}")

# ── 1c. cpi_rent (BLS CPI Rent of Primary Residence) ────────────────────────
# Already a tidy (cbsa, metro_name, date, cpi_rent) long file -- no melting
# needed. Orlando (36740) has no row at all here (no self-representing BLS
# CPI area); 6 other metros only start Dec 2017 -- see data_BLS_CPI_Rent.py.

print("Loading cpi_rent (BLS CPI, Rent of Primary Residence)...")
cpi_rent_long = pd.read_csv(
    DATA_DIR / "USmetro_cpi_rent_monthly_2000_2025.csv", parse_dates=["date"]
)[["cbsa", "date", "cpi_rent"]]

# Keep only the real calendar-quarter-start observations (actual monthly
# value, not interpolated).
cpi_rent_long = cpi_rent_long[cpi_rent_long["date"].dt.month.isin([1, 4, 7, 10])].reset_index(drop=True)

print(f"  cpi_rent rows (quarterly): {len(cpi_rent_long):,}  |  metros: {cpi_rent_long['cbsa'].nunique()}"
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

# ── 2. PPI (national, no metro dimension) ────────────────────────────────────

print("Loading PPI...")
PPI_COLS = ["PPI_ResConst_Goods"]
ppi = pd.read_csv(DATA_DIR / "USppi_monthly_2000_2026.csv", parse_dates=["date"])
ppi["date"] = ppi["date"].dt.to_period("M").dt.to_timestamp()

# Keep only the real calendar-quarter-start observations (actual monthly
# value, not interpolated/averaged).
ppi = ppi[ppi["date"].dt.month.isin([1, 4, 7, 10])][["date"] + PPI_COLS]
print(f"  PPI rows (quarterly): {len(ppi):,}  |  range: {ppi['date'].min().date()} to {ppi['date'].max().date()}")

# ── 2b. 30-year mortgage rate (national, no metro dimension) ────────────────

print("Loading Mortgage30Y...")
MORTGAGE_COLS = ["Mortgage30Y"]
mortgage = pd.read_csv(DATA_DIR / "USmortgage30y_monthly_2000_2026.csv", parse_dates=["date"])
mortgage["date"] = mortgage["date"].dt.to_period("M").dt.to_timestamp()

# Keep only the real calendar-quarter-start observations (real monthly-
# average value, not further interpolated/averaged).
mortgage = mortgage[mortgage["date"].dt.month.isin([1, 4, 7, 10])][["date"] + MORTGAGE_COLS]
print(f"  Mortgage30Y rows (quarterly): {len(mortgage):,}  |  "
      f"range: {mortgage['date'].min().date()} to {mortgage['date'].max().date()}")

# ── 2c. HMDA credit conditions (2000-2025, no US row) ────────────────────────
# Genuinely annual (HMDA has no sub-annual frequency) -- the single annual
# value is broadcast across that year's 4 quarters, not independently
# measured each quarter. Three eras concatenated, all filtered to the same
# home-purchase/owner-occupied universe -- see data_HMDA_Credit_Archive.py /
# data_HMDA_Credit_Historic_2007_2017.py / data_HMDA_Credit.py. NA only for
# cbsa=0 (US, not pulled nationally).

print("Loading HMDA credit conditions...")
HMDA_COLS = ["originations", "applications", "denial_rate", "avg_loan_amount",
             "loan_to_income_median", "loan_to_income_p75"]
hmda_archive  = pd.read_csv(DATA_DIR / "USmetro_hmda_credit_annual_2000_2006.csv")
hmda_historic = pd.read_csv(DATA_DIR / "USmetro_hmda_credit_annual_2007_2017.csv")
hmda_modern   = pd.read_csv(DATA_DIR / "USmetro_hmda_credit_annual_2018_2025.csv")
hmda_annual = pd.concat([hmda_archive, hmda_historic, hmda_modern], ignore_index=True)

hmda_long = []
for q_month in [1, 4, 7, 10]:
    tmp = hmda_annual.copy()
    tmp["date"] = pd.to_datetime(
        tmp["year"].astype(str) + "-" + str(q_month).zfill(2) + "-01"
    )
    hmda_long.append(tmp[["cbsa", "date"] + HMDA_COLS])
hmda = pd.concat(hmda_long, ignore_index=True)
print(f"  HMDA rows (broadcast to quarters): {len(hmda):,}  |  metros: {hmda['cbsa'].nunique()}"
      f"  |  years: {sorted(hmda_annual['year'].unique())}")

# ── 2d. Building permits (single-family, monthly -> real quarterly sum) ────
# Unlike HMDA, permits is genuinely monthly, so each quarter's value is a
# real sum of that quarter's 3 months (a flow), not a broadcast annual
# total. permits_geo_consistent is False for a quarter if any of its 3
# months used a geographically-smaller pre-2004 legacy-area-code total
# instead of today's CBSA -- see data_Census_BuildingPermits.py's docstring
# for which 8 of the 20 metros this affects. No US row.

print("Loading building permits (single-family)...")
permits_raw = pd.read_csv(DATA_DIR / "USmetro_permits_1unit_monthly_2000_2025.csv", parse_dates=["date"])
permits_raw["quarter"] = permits_raw["date"].dt.to_period("Q")
permits = (
    permits_raw.groupby(["cbsa", "quarter"])
    .agg(permits_1unit_units=("permits_1unit_units", "sum"),
         permits_geo_consistent=("geo_consistent", "all"))
    .reset_index()
)
permits["date"] = permits["quarter"].dt.start_time
permits = permits[["cbsa", "date", "permits_1unit_units", "permits_geo_consistent"]]
print(f"  Permits rows (real quarterly sums): {len(permits):,}  |  metros: {permits['cbsa'].nunique()}")

# ── 2e. Saiz (2010) housing supply elasticity (time-invariant, no date) ────
# A single cross-sectional value per metro -- merged on cbsa alone, so the
# same number repeats across every quarter's row for that metro. Meant to
# be used as an INTERACTION term (e.g. elasticity x boom-period dummy),
# never as a standalone regressor, since a time-invariant covariate is
# collinear with metro fixed effects -- see data_Saiz_Elasticity.py's
# docstring for the legacy-area crosswalk and the pop_coverage_pct caveat.
# No US row.

print("Loading Saiz (2010) elasticity...")
saiz = pd.read_csv(DATA_DIR / "USmetro_saiz_elasticity_2010.csv")
saiz = saiz[["cbsa", "elasticity", "WRLURI", "unaval", "pop_coverage_pct"]].rename(
    columns={"elasticity": "saiz_elasticity", "WRLURI": "saiz_wrluri",
             "unaval": "saiz_unaval", "pop_coverage_pct": "saiz_pop_coverage_pct"}
)
print(f"  Saiz rows: {len(saiz):,}  |  metros: {saiz['cbsa'].nunique()}")

# ── 3. Population & household income (annual anchors, interpolated) ────────

print("Loading population / income (raw annual anchors)...")
pop_annual = pd.read_csv(DATA_DIR / "USmsa_annual_pop_income_2005_2024.csv", parse_dates=["date"])

# Fold pre-2013 legacy CBSA codes (e.g. LA's old 31100) onto their current
# code so the pre/post-2013 series joins into one continuous per-metro run.
pop_annual["cbsa"] = pop_annual["cbsa"].replace(LEGACY_CBSA)

pop_annual = pop_annual[pop_annual["cbsa"].isin(all_cbsas)][
    ["cbsa", "metro_name", "date", "pop", "median_hhi"]
].copy().sort_values(["cbsa", "date"]).reset_index(drop=True)

# Legacy-code rows carry no metro_name (the name lookup only covers current
# codes), so fill from the same cbsa's post-2013 name.
pop_annual["metro_name"] = pop_annual.groupby("cbsa")["metro_name"].transform(lambda s: s.ffill().bfill())

print(f"  Annual pop rows: {len(pop_annual):,}  |  metros: {pop_annual['cbsa'].nunique()}")
print(f"  Annual pop anchor range: {pop_annual['date'].min().date()} to {pop_annual['date'].max().date()}")

# ── 4. Full quarterly grid ────────────────────────────────────────────────────
# Span the full range hp/PPI actually have real data for -- 2000-Q1 (both
# start Jan 2000) through the latest quarter both hp and PPI cover. This is
# deliberately WIDER than the pop/hhi anchor range (2005-Q3 - 2024-Q3) and
# the archive HMDA range (2000-2006); quarters outside those ranges get the
# respective column = NA (see annual_to_quarterly below / the HMDA section),
# not extrapolated. (2000-Q1 start chosen so archive-era HMDA's earliest
# year, 2000, has a row to land on -- previously this started 2001-Q1 and
# silently dropped HMDA 2000 entirely; see conversation history.)
grid_end = min(zhvi_long["date"].max(), ppi["date"].max()).to_period("Q").start_time
QUARTERLY_INDEX = pd.date_range("2000-01-01", grid_end, freq="QS")
print(f"\nQuarterly grid: {QUARTERLY_INDEX.min().date()} to {QUARTERLY_INDEX.max().date()}"
      f"  ({len(QUARTERLY_INDEX)} quarters)")


def annual_to_quarterly(long_df, value_col):
    """
    Linearly interpolate (constant-trend assumption) an annual (cbsa, date,
    value_col) series onto QUARTERLY_INDEX. Only fills quarters strictly
    between two known annual anchors -- no extrapolation before the first
    anchor or after the last, so quarters outside a cbsa's own anchor range
    come back as NaN.
    """
    wide = long_df.pivot_table(index="date", columns="cbsa", values=value_col, aggfunc="mean")
    wide.index = pd.DatetimeIndex(wide.index)
    wide.sort_index(inplace=True)

    all_dates = wide.index.union(QUARTERLY_INDEX)
    wide = wide.reindex(all_dates)

    # Linear interpolation between known annual anchors only (no ffill/bfill,
    # so nothing outside the anchored range gets fabricated).
    wide = wide.interpolate(method="time", limit_area="inside")

    wide = wide.reindex(QUARTERLY_INDEX)
    wide.index.name = "date"
    wide.reset_index(inplace=True)
    long_out = wide.melt(id_vars="date", var_name="cbsa", value_name=value_col)
    return long_out


print("\n=== Interpolating population to quarterly (constant trend between annual anchors) ===")
pop_q = annual_to_quarterly(pop_annual, "pop")

print("=== Interpolating household income to quarterly (constant trend between annual anchors) ===")
hhi_q = annual_to_quarterly(pop_annual, "median_hhi")

pop_sub = pd.merge(pop_q, hhi_q, on=["cbsa", "date"], how="outer")
pop_sub["pop"] = pop_sub["pop"].round(0).astype("Int64")
pop_sub["median_hhi"] = pop_sub["median_hhi"].round(0).astype("Int64")

print(f"  Quarterly pop rows: {len(pop_sub):,}  |  metros: {pop_sub['cbsa'].nunique()}"
      f"  |  non-null pop: {pop_sub['pop'].notna().sum():,}")

# ── 5. Assemble the full (cbsa x quarter) scaffold ───────────────────────────
# Guarantees one row per metro per quarter across the whole 2000-Q1+ grid, so
# quarters outside the pop/hhi anchor range still appear with pop/hhi = NA
# (a placeholder to fill in later) rather than being silently dropped.

print("\nBuilding full (cbsa x quarter) scaffold...")
scaffold = pd.MultiIndex.from_product(
    [all_cbsas, QUARTERLY_INDEX], names=["cbsa", "date"]
).to_frame(index=False)

metro_name_map = pop_annual.drop_duplicates("cbsa").set_index("cbsa")["metro_name"]
scaffold["metro_name"] = scaffold["cbsa"].map(metro_name_map)

# ── 6. Merge ──────────────────────────────────────────────────────────────────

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
out = out[["cbsa", "metro_name", "date", "pop", "median_hhi", "hp", "rent", "rent_est",
           "rent_est_source", "cpi_rent", "PPI_ResConst_Goods", "Mortgage30Y",
           "originations", "applications", "denial_rate", "avg_loan_amount",
           "loan_to_income_median", "loan_to_income_p75",
           "permits_1unit_units", "permits_geo_consistent",
           "saiz_elasticity", "saiz_wrluri", "saiz_unaval", "saiz_pop_coverage_pct"]]
out = out.sort_values(["cbsa", "date"]).reset_index(drop=True)

# ── 5. Diagnostics ───────────────────────────────────────────────────────────

print(f"\nOutput shape: {out.shape}")
print(f"Metros     : {out['cbsa'].nunique()}  (20 metros + 1 US national aggregate, cbsa=0)")
print(f"Date range : {out['date'].min().date()} to {out['date'].max().date()}")
print(f"hp coverage (non-null) : {out['hp'].notna().sum():,} / {len(out):,}")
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
      f"{(out['permits_geo_consistent'] == False).sum()} metro-quarters flagged geo-inconsistent pre-2004)")
print(f"saiz_elasticity coverage (non-null): {out['saiz_elasticity'].notna().sum():,} / {len(out):,}"
      f"  (time-invariant per metro, broadcast across all quarters; no US row)")
print(f"pop coverage (non-null): {out['pop'].notna().sum():,} / {len(out):,}"
      f"  (NA outside the 2005-Q3 - 2024-Q3 anchor range, by design)")
print()

# Show one row per metro at the latest date (note: GroupBy.last() takes the
# last non-null value per column independently, so select the actual last
# row per group explicitly to keep pop/date in sync).
summary = (
    out.dropna(subset=["hp"])
       .sort_values("date")
       .groupby("cbsa")[["metro_name","date","pop","hp"]].tail(1)
       .sort_values("hp", ascending=False)
)
print("Latest hp per metro:")
print(summary[["metro_name","date","pop","hp"]].to_string(index=False))

# ── 7. Save ───────────────────────────────────────────────────────────────────

out_path = DATA_DIR / "US_housing_panel_data_quarterly.csv"
out.to_csv(out_path, index=False, date_format="%Y-%m-%d")
print(f"\nSaved -> {out_path}")
print(f"Rows: {len(out):,}  |  Columns: {list(out.columns)}")
