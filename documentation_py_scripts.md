# Data Pipeline Scripts — Documentation

## Scripts in `py/`

---

This document covers every script in `py/` that pulls, builds, or enriches the data consumed by `analysis_housing_analysis.py`. They run **once** (or whenever source data needs refreshing) and do not need to be re-run as part of normal analysis.

> **This is a full rewrite (2026-11-01).** The previous version of this document described an earlier generation of the pipeline under script names that no longer exist (`import requests.py`, `build_housing_data.py`, `housing_analysis.py`, etc.) — those were all renamed to the current `data_*`/`analysis_*` convention at some point without this doc being updated. Everything below reflects the scripts as they exist today, cross-checked directly against each script's own docstring and actual output.

The pipeline runs in three layers:

```
Layer 1 — raw metro-level pulls (independent, any order):
  data_USCB_USmetro_income_population.py   -> USmsa_annual_pop_income_2005_2024.csv
  data_BLS_PPI.py                          -> USppi_monthly_2000_2026.csv
  data_BLS_CPI_Rent.py                     -> USmetro_cpi_rent_monthly_2000_2025.csv
  data_FRED_Mortgage30Y.py                 -> USmortgage30y_monthly_2000_2026.csv
  data_HMDA_Credit_Archive.py              -> USmetro_hmda_credit_annual_2000_2006.csv
  data_HMDA_Credit_Historic_2007_2017.py   -> USmetro_hmda_credit_annual_2007_2017.csv
  data_HMDA_Credit.py                      -> USmetro_hmda_credit_annual_2018_2025.csv
  data_Census_BuildingPermits.py           -> USmetro_permits_1unit_monthly_2000_2025.csv
  data_Saiz_Elasticity.py                  -> USmetro_saiz_elasticity_2010.csv
  (+ Zillow ZHVI/ZORI raw CSVs, downloaded manually by the user into data/raw/)

Layer 2 — panel assembly (reads everything above):
  data_construct_Housing_Panel_Data.py           -> US_housing_panel_data.csv (annual)
  data_construct_Housing_Panel_Data_quarterly.py -> US_housing_panel_data_quarterly.csv

Layer 3 — analysis (reads the quarterly panel):
  analysis_housing_analysis.py -> results/*.png, results/*.xlsx

Separate, NY-ZIP-level track (not part of the metro panel above):
  data_compute_distance_from_NYC.py  -> nyzipdistance.csv
  data_USCB_USzip_income_population.py -> USzip_annual_pop_income_2000_2024.csv
                                           USzip_monthly_pop_income_2000_2025.csv
  data_enrich_NY_zipdata.py          -> enriches US_housing_zip_data_newyork.csv in place
```

---

## Layer 1 — Raw metro-level data pulls

### 1. `data_USCB_USmetro_income_population.py`

**Purpose**: Pulls metro-level (CBSA) population and median household income from the Census Bureau API.

**Source**: American Community Survey (ACS) — specifically:
- **ACS 1-Year** (`B01003_001E` population, `B19013_001E` median household income), vintages **2005–2024, skipping 2020** (no standard ACS 1-Year release that year due to COVID). Only published for geographies with population ≥ 65,000.
- **ACS 5-Year**, vintages 2009–2024, as a fallback for smaller MSAs not covered by ACS 1-Year. Where both exist for the same `(cbsa, date)`, ACS 1-Year is kept.

This is **not** Census Population Estimates Program (PEP) and **not** BEA personal income — both were considered in an earlier planning note (`Metro Housing Boom Study Working Notes.md`) but never implemented; what's actually in the pipeline today is 100% ACS.

**Why no 2000–2004 data exists**: two separate reasons, not one. First, the CBSA geographic framework itself postdates the 2000 Census (introduced by the 2003 OMB revision) — the Census 2000 API doesn't support CBSA geography at all, returning a 400 error if you ask. Second, ACS 1-Year simply doesn't publish metro-level estimates before its 2005 vintage. There is no flat-backfill or any other fabrication to cover this gap — **2000–2004 (and Jan–Jun 2005) are left genuinely absent from the raw annual output**, not approximated.

**Outputs** — two files, used differently downstream:
| File | Content | Used by |
|---|---|---|
| `USmsa_annual_pop_income_2005_2024.csv` | Raw annual anchor points only (one row per cbsa per ACS vintage, Jul 1 of that year) — **no interpolation** | Both panel builders (Layer 2) — this is the real, current input |
| `USmsa_monthly_pop_income_2000_2025.csv` | The same anchors linearly interpolated to monthly, then flat-extrapolated (ffill/bfill) to cover Jan 2000 – Dec 2025 | **Not read by either panel builder** — legacy output, kept for reference only |

The quarterly panel builder (Layer 2) does its *own* interpolation directly from the raw annual file (linear between consecutive real anchors, no flat extrapolation at the edges) rather than consuming this monthly file — see that script's docstring.

**Prerequisites**: Census API key (hardcoded as `MY_KEY` near the top of the script — a known rough edge, not pulled from an environment variable). Run with `python data_USCB_USmetro_income_population.py`.

---

### 2. `data_BLS_PPI.py`

**Purpose**: Pulls national Producer Price Index series from the BLS public API — this project uses it as a proxy for residential construction cost.

**Series pulled** (NSA = not seasonally adjusted, SA = seasonally adjusted):
| BLS series ID | Output column | What it is |
|---|---|---|
| `WPUIP2311001` | `PPI_ResConst_Goods` | Net inputs to residential construction, goods (Jun 1986=100) — **the one actually used in the panel**; BLS publishes no SA version of this series |
| `WPUFD49207` / `WPSFD49207` | `PPI_FinishedGoods` / `_SA` | Legacy headline PPI, finished goods |
| `WPUFD4` / `WPSFD4` | `PPI_FinalDemand` / `_SA` | Current headline PPI, final demand (series starts Nov 2009) |

**Output**: `USppi_monthly_2000_2026.csv` — `date` + the 5 columns above.

**Prerequisites**: none required (keyless v1 endpoint works, 10-year request windows); set `BLS_API_KEY` env var to use the v2 endpoint for larger windows and higher daily limits.

---

### 3. `data_BLS_CPI_Rent.py`

**Purpose**: Pulls BLS CPI "Rent of primary residence" (item `SEHA`) — a genuinely different measure from Zillow's ZORI (CPI rent tracks *repricing of the same sampled units over time*, i.e. a rent-inflation index; ZORI is a cross-sectional *market rent level*). Used as the trend source for backcasting `rent_est` before ZORI's 2015 start (see `data_construct_Housing_Panel_Data.py`'s rent-backcast section below).

**Coverage** (verified live against the BLS API, not assumed):
- **13 metros + national**: full history back to Jan 2000 — New York, Los Angeles, Chicago, Dallas, Houston, Miami, Washington DC, Atlanta, Philadelphia, Boston, San Francisco, Detroit, Seattle.
- **6 metros**: only from **Dec 2017** — these CPI areas were newly split out in BLS's 2018 geographic-sample revision — Phoenix, Riverside, Minneapolis, Tampa, San Diego, Denver.
- **Orlando**: no BLS CPI area at all, under any code.

**Output**: `USmetro_cpi_rent_monthly_2000_2025.csv` — `cbsa, metro_name, date, cpi_rent`.

**Prerequisites**: same as `data_BLS_PPI.py` (no key required; optional `BLS_API_KEY`).

---

### 4. `data_FRED_Mortgage30Y.py`

**Purpose**: Pulls the Freddie Mac PMMS 30-year fixed mortgage rate (FRED series `MORTGAGE30US`) via FRED's public `fredgraph.csv` download endpoint (not the authenticated FRED API — no key needed).

**Processing**: weekly readings (Thursdays) averaged to a monthly mean — not a specific weekly snapshot.

**Output**: `USmortgage30y_monthly_2000_2026.csv` — `date, Mortgage30Y`. National series, no metro dimension (broadcast across every cbsa row by date in the panel builders).

---

### 5–7. HMDA credit-condition scripts (three eras, one source problem each)

HMDA has no single continuous data source spanning 2000–2025, so this project uses three separate scripts, one per era, all filtered to the **same universe** (home-purchase loans, owner-occupied, `action_taken` in {originated, denied}) so `denial_rate` and `loan_to_income` are comparable across the full span — this consistency was not automatic and required a real bug fix (see script 7 below).

#### `data_HMDA_Credit_Archive.py` — 2000–2006

- **Source**: manually-downloaded ICPSR deposit (DOI 10.3886/E151921V1), a harmonized version of the original FFIEC flat files, covering 1981–2006. The user downloaded this manually (FFIEC's own pre-2007 archive is bot-protected and not reachable by a script); this script processes the already-downloaded zips from `data/raw/ICPSR/ICPSR_151921-V1.0/`.
- **Decompression quirk**: the 2003–2006 zips use Deflate64 (compression method 9), which Python's stdlib `zipfile` cannot handle — the script shells out to system `unzip -p` to stream-decompress instead.
- **Geography**: county-FIPS based, not `msamd` (HMDA's own MSA/MD field is Metropolitan-Division-level for 11 of the 20 metros and doesn't map to CBSA cleanly — verified empirically).
- **`loan_to_income`**: a **true** loan-level median/p75 (the archive has genuine loan-level records).
- **Output**: `USmetro_hmda_credit_annual_2000_2006.csv`.

#### `data_HMDA_Credit_Historic_2007_2017.py` — 2007–2017

- **Source**: CFPB's historic HMDA LAR download portal (`files.consumerfinance.gov/hmda-historic-loan-data/`) — unlike the pre-2007 archive, this is directly downloadable, no bot-wall. One `all-records` (includes denials, not just originations) nationwide file per year, ~1–1.7 GB compressed each.
- Same county-FIPS geography approach and true loan-level median as the archive script.
- **Output**: `USmetro_hmda_credit_annual_2007_2017.csv`.

#### `data_HMDA_Credit.py` — 2018–2025 (modern era)

- **Source**: CFPB's **loan-level CSV download endpoint** (`/v2/data-browser-api/view/csv`), queried per metro-year with a county list and `loan_purposes=1` filter.
- **Important fixed bug**: an earlier version of this script used CFPB's *aggregations* endpoint instead, which has no occupancy-type filter and wasn't given a loan-purposes filter either — it silently counted all loan purposes (incl. refinance) and all occupancy types (incl. investment property), producing a spurious ~2x jump in `denial_rate` right at the 2017→2018 boundary when compared to the other two eras. Switching to the loan-level CSV endpoint with explicit `loan_purposes=1` + client-side `occupancy_type==1` filtering fixed this, and as a side benefit now gives a **true** loan-level median `loan_to_income` for the modern era too (the old aggregations-based version could only approximate it).
- **Output**: `USmetro_hmda_credit_annual_2018_2025.csv`.

All three share output columns: `cbsa, metro_name, year, originations, denials, applications, denial_rate, orig_dollar_volume, avg_loan_amount, loan_to_income_median, loan_to_income_p75`.

---

### 8. `data_Census_BuildingPermits.py`

**Purpose**: Pulls single-family (1-unit) building permits authorized, monthly, for the 20 metros, from Census's Building Permits Survey (BPS) — the metro-level supply-side proxy. (Actual "new construction" / housing starts data, as distinct from permits, is **not** available below the national/4-region level — Census's New Residential Construction survey is sample-based and the sample isn't large enough per metro; this was checked directly against Census documentation before deciding permits was the right proxy.)

**Source**: `www2.census.gov/econ/bps/` — free flat files, no API key.

**Two real discontinuities, both handled explicitly**:
1. **Area-code system change at Jan 2004**: before 2004, BPS used the older 1999 OMB MSA/PMSA/CMSA code system, which doesn't align 1:1 with today's CBSA boundaries. Verified county-by-county: 12 of 20 metros match their current CBSA exactly (safe to splice); 8 don't, because the metro's official boundary has grown since 1999 (mild for Chicago/Dallas/Houston/Washington DC/Minneapolis, substantial for Atlanta and Denver, structurally different for Boston). Every row carries a `geo_consistent` flag so this is visible rather than silently blended.
2. **LA's CBSA code rename** (31100→31080 in the 2013 OMB revision, a pure rename with identical counties) — handled via the same `LEGACY_CBSA` remap used elsewhere in this project.

**One-off access quirk**: a single file, `ma0606c.txt` (June 2006), is blocked by a WAF rule specific to that exact filename — confirmed via live retries that neighboring months and the year-to-date variant of the same month both fetch fine. The script falls back to differencing two year-to-date files when this happens.

**Output**: `USmetro_permits_1unit_monthly_2000_2025.csv` — `cbsa, metro_name, date, permits_1unit_units, geo_consistent`.

---

### 9. `data_Saiz_Elasticity.py`

**Purpose**: Pulls Albert Saiz's (2010, *QJE*) metro-level housing supply elasticity index — a **time-invariant** cross-sectional measure (physical land-unavailability + regulatory stringency circa mid-2000s) meant to be used only as an **interaction term** (e.g. `elasticity × boom-period dummy`), never a standalone regressor, since a time-invariant covariate is collinear with metro fixed effects.

**Source**: MIT Urban Economics Lab's public data page, which hosts Saiz's own replication Stata file (269 metros) via a public Google Drive link.

**Crosswalk**: reuses the same legacy 1999 OMB area-code system (and the same `CROSSWALK_LEGACY` mapping) as the Building Permits script. Where a current CBSA splits into multiple legacy pieces, this population-weights across whichever pieces Saiz's 269-metro sample actually covers (he didn't cover every PMSA component of every CMSA), and reports what fraction of today's full CBSA population that represents (`pop_coverage_pct`, ranging ~56%–121% across the 20 metros) rather than silently blending incomplete coverage away.

**Output**: `USmetro_saiz_elasticity_2010.csv` — `cbsa, metro_name, elasticity, WRLURI, unaval, n_components, saiz_pop_sum, pop_coverage_pct`.

---

### Zillow ZHVI / ZORI (not a script — manually downloaded raw files)

These are not pulled by any script in this repo; the user downloads them directly from Zillow Research and places them in `data/raw/`:

| File | Content |
|---|---|
| `Metro_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv` | ZHVI, "all homes" tier (single-family + condo), middle tier 0.33–0.67, smoothed & seasonally adjusted — **the `hp` series currently used** |
| `Metro_zori_uc_sfrcondomfr_sm_month.csv` | ZORI, "all homes plus multifamily," smoothed but **not** seasonally adjusted — **the `rent` series currently used** |

Both were swapped in from an earlier single-family-only tier (`Metro_zhvi_uc_sfr_tier...` / `Metro_zori_uc_sfr_sm_sa_month.csv`) per user request; those older files are still present in `data/raw/` but no longer read by the panel builders.

---

## Layer 2 — Panel assembly

### 10. `data_construct_Housing_Panel_Data.py` (annual)

Builds `US_housing_panel_data.csv` — one row per `(cbsa, year)` for the 20 metros + a US national aggregate (`cbsa=0`), anchored to Jul 1 of each year. The annual grid spans the full range `hp` has real July data for (2000 through the latest year), not just the narrower 2005–2024 window where pop/hhi anchors exist — outside that anchor range, `pop`/`median_hhi` are genuinely `NaN`, not fabricated.

Reads every Layer-1 output described above, merges them on `(cbsa, date)` where the source is metro-and-date-specific, on `date` alone where the source is national (PPI, Mortgage30Y — broadcast across every metro), and on `cbsa` alone for Saiz (time-invariant, broadcast across every year).

**Flow variables get a calendar-year sum, not a point sample**: `permits_1unit_units` is summed Jan–Dec (like HMDA's `originations`/`applications`, which are already annual totals) rather than sampled at Jul 1 like the level variables (`hp`, `rent`, `PPI_ResConst_Goods`, `Mortgage30Y`).

**`rent_est`**: not a raw source — see the dedicated section below.

**Output columns**: `cbsa, metro_name, date, pop, median_hhi, hp, rent, rent_est, rent_est_source, cpi_rent, PPI_ResConst_Goods, Mortgage30Y, permits_1unit_units, permits_geo_consistent, saiz_elasticity, saiz_wrluri, saiz_unaval, saiz_pop_coverage_pct, denial_rate, originations, applications, avg_loan_amount, loan_to_income_median, loan_to_income_p75`.

### 11. `data_construct_Housing_Panel_Data_quarterly.py`

Same sources, same structure, at quarterly frequency (1/1, 4/1, 7/1, 10/1). Key differences from the annual builder:

- **Pop/HHI**: linearly interpolated between consecutive real annual anchors (a constant-trend assumption within each year) to fill the 3 non-July quarters — left as `NaN` before the first anchor (2005-Q3) or after the last (2024-Q3), no extrapolation.
- **Level variables** (`hp`, `rent`, `cpi_rent`, PPI, Mortgage30Y): the real 1/1, 4/1, 7/1, 10/1 monthly observation is used directly — no interpolation, genuinely observed data.
- **HMDA**: still annual-only at the source, so the single annual value is broadcast across all 4 quarters of that year (not 4 independent readings).
- **Permits**: genuinely monthly at the source, so each quarter gets a *real* sum of its 3 months — not broadcast.
- **Saiz elasticity**: time-invariant, broadcast across every quarter for a metro, same as the annual builder.

**Output columns**: same list as the annual builder, with `date` at quarterly resolution.

---

## `rent_est` — ZORI backcast via BLS CPI proxy (shared logic, both panel builders)

Zillow's ZORI (`rent`) only starts January 2015. `rent_est` extends it backward for every metro using a BLS CPI "Rent of primary residence" trend, scaled onto ZORI's dollar level:

1. Find the first date both real ZORI and CPI rent exist for that metro (in practice, Jan 2015).
2. `scale = ZORI[anchor] / CPI_rent[anchor]`.
3. Wherever ZORI is missing, `rent_est = CPI_rent[date] * scale`.
4. Wherever real ZORI exists, `rent_est` is just that value, unchanged.

Every row also carries `rent_est_source` (`"zori_actual"` or `"cpi_backcast"`) so the two are never silently blended without a way to tell them apart.

**7 metros need a proxy region's CPI trend instead of their own** (own CPI either starts too late, Dec 2017, or doesn't exist at all):

| Metro | Proxy used | Why |
|---|---|---|
| Orlando, FL | Miami, FL | No BLS CPI area exists for Orlando at all |
| Phoenix, AZ | Los Angeles, CA | Own CPI only from Dec 2017 |
| Riverside, CA | Los Angeles, CA | Own CPI only from Dec 2017; same state, LA-linked |
| San Diego, CA | Los Angeles, CA | Own CPI only from Dec 2017; same state |
| Denver, CO | Seattle, WA | Own CPI only from Dec 2017; comparable Western growth market |
| Minneapolis, MN | Chicago, IL | Own CPI only from Dec 2017; nearest large Midwest market |
| Tampa, FL | Miami, FL | Own CPI only from Dec 2017; same state |

These pairings were proposed and confirmed with the user in conversation, not derived from a formal similarity metric.

**Caveat**: the pre-2015 (or pre-2018, for the 7 proxied metros) portion of `rent_est` is a scaled trend estimate, not observed rent. Filter on `rent_est_source == "zori_actual"` to restrict to real ZORI only.

---

## NY-ZIP-level track (separate from the metro panel)

### 12. `data_compute_distance_from_NYC.py`

Computes straight-line (Haversine) distance in miles from each NY-metro ZIP to Midtown Manhattan (40.7128, -74.0060). Inputs: `uszips.csv` (SimpleMaps free basic edition — ZIP centroids) and `nyzipdata.csv` (a Zillow-style export supplying the ZIP list via its `RegionName` column). Output: `nyzipdistance.csv`.

### 13. `data_USCB_USzip_income_population.py`

ZIP-code-level (ZCTA) counterpart to the metro pop/income script. **Sources**: Census 2000 Decennial SF1/SF3 (`P001001` population, `P053001` income, in 1999 dollars) at ZCTA geography — available here because ZCTA, unlike CBSA, is a geography the 2000 Census API does support — plus ACS 5-Year, 2009–2024 (ACS ZCTA data doesn't exist before that vintage; there's a genuine 2001–2008 gap). Outputs the same two-tier pattern as the metro script: `USzip_annual_pop_income_2000_2024.csv` (raw anchors, no interpolation) and `USzip_monthly_pop_income_2000_2025.csv` (interpolated + flat-extrapolated monthly).

### 14. `data_enrich_NY_zipdata.py`

Adds three derived columns to `US_housing_zip_data_newyork.csv` in place: `distance to city` (from script 12's output), and `pop_2010`/`pop_2020` (read from script 13's **interpolated monthly** file at 2010-04-01 / 2020-04-01 — note this means these two population figures are ACS-vintage-interpolated estimates near those dates, not genuine decennial census counts, a different approach than an earlier version of this pipeline which pulled real 2010/2020 Decennial data directly).

---

## Superseded / reference files

### `data_hmda_metro_credit.py`

The original HMDA research script shared by the user early in this project as a starting reference/template. **Not actually run** — superseded by the three dedicated era-specific scripts (5–7 above), which handle the real-world complications (geography mismatches, compression quirks, API endpoint bugs) this template didn't anticipate. Kept in `py/` for reference only.

---

## Summary table

| Script | Output | Source | API key needed |
|---|---|---|---|
| `data_USCB_USmetro_income_population.py` | `USmsa_annual_pop_income_2005_2024.csv` | Census ACS | Yes |
| `data_BLS_PPI.py` | `USppi_monthly_2000_2026.csv` | BLS | No (optional) |
| `data_BLS_CPI_Rent.py` | `USmetro_cpi_rent_monthly_2000_2025.csv` | BLS | No (optional) |
| `data_FRED_Mortgage30Y.py` | `USmortgage30y_monthly_2000_2026.csv` | FRED | No |
| `data_HMDA_Credit_Archive.py` | `USmetro_hmda_credit_annual_2000_2006.csv` | ICPSR (manual download) | No |
| `data_HMDA_Credit_Historic_2007_2017.py` | `USmetro_hmda_credit_annual_2007_2017.csv` | CFPB historic portal | No |
| `data_HMDA_Credit.py` | `USmetro_hmda_credit_annual_2018_2025.csv` | CFPB loan-level API | No |
| `data_Census_BuildingPermits.py` | `USmetro_permits_1unit_monthly_2000_2025.csv` | Census BPS | No |
| `data_Saiz_Elasticity.py` | `USmetro_saiz_elasticity_2010.csv` | MIT Urban Econ Lab | No |
| `data_construct_Housing_Panel_Data.py` | `US_housing_panel_data.csv` | (all of the above + raw Zillow files) | — |
| `data_construct_Housing_Panel_Data_quarterly.py` | `US_housing_panel_data_quarterly.csv` | (all of the above + raw Zillow files) | — |
| `data_compute_distance_from_NYC.py` | `nyzipdistance.csv` | SimpleMaps `uszips.csv` | No |
| `data_USCB_USzip_income_population.py` | `USzip_annual_pop_income_2000_2024.csv` + monthly variant | Census decennial + ACS | Yes |
| `data_enrich_NY_zipdata.py` | enriches `US_housing_zip_data_newyork.csv` in place | scripts 12 + 13's outputs | No |
| `data_hmda_metro_credit.py` | — (not run) | — | — |
