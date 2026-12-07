# NY Metro Housing Price Analysis — ZIP-Code Correlation Study
## Project Documentation for the ZIP-level distance/population correlation exhibit

---

> **Correction (2026-11-01)**: `build_ny_analysis.py` no longer exists as a
> standalone script — this analysis now lives inside `analysis_housing_analysis.py`
> (the main metro-panel analysis script), which both regenerates the
> enriched ZIP data via `data_enrich_NY_zipdata.py` and produces the chart
> and Excel exhibit described below. This also corrected a factual error
> throughout this document (and, until now, in the script's own Excel
> commentary): `pop_2010`/`pop_2020` are **not** full-count decennial
> census data. They are ACS 5-Year rolling-average estimates, linearly
> interpolated to Apr 2010 / Apr 2020 between the bracketing real ACS
> vintage anchors — see the corrected sections below.

## 1. Problem Statement

This script investigates whether **spatial and demographic characteristics of NY Metro ZIP codes predict relative housing price appreciation**, and whether those relationships change across different economic regimes.

Two specific questions are asked:

1. **Distance**: Do ZIP codes closer to or farther from NYC (Midtown Manhattan) appreciate faster during a given period?
2. **Population size**: Do larger or smaller ZIP codes (by Census population) appreciate faster?

These questions are tested for two contrasting periods:
- **Period B** (Pre-crisis, Jan 2004 – Oct 2006) — the mid-2000s housing boom
- **Period E** (High Inflation/Growth, Jun 2020 – Sep 2022) — the COVID-era surge

The core hypothesis is that the **sign of the correlation reverses between periods**: urban/dense areas closer to NYC may lead during a credit-driven boom, while suburban and exurban areas farther out lead during a remote-work-driven demand shock.

Beyond the analysis, the script is also a **data pipeline** — it enriches the raw Zillow ZIP-level file with distance-to-city and Census population before any analysis is run.

This script was designed as the NY Metro counterpart to a parallel SF Metro analysis (`build_sf_analysis.py`) for direct cross-metro comparison -- that script does not currently exist anywhere in this repo, so the §6 "Comparison with SF Metro" commentary below should be treated as unverified against any script actually in this project.

---

## 2. Data

### 2.1 Input Files

| File | Source | Contents |
|---|---|---|
| `data/US_housing_zip_data_newyork.csv` | Zillow | hpi (middle-tier home values) for NY Metro ZIP codes, monthly series |
| `data/nyzipdistance.csv` | Produced by `data_compute_distance_from_NYC.py` (SimpleMaps `uszips.csv` centroids) | ZIP → miles to Midtown Manhattan |
| `data/USzip_monthly_pop_income_2000_2025.csv` | Produced by `data_USCB_USzip_income_population.py` (Census 2000 Decennial + ACS 5-Year 2009–2024, linearly interpolated to monthly) | ZCTA population/income, read at 2010-04-01 and 2020-04-01 for `pop_2010`/`pop_2020` |

`pop_2010`/`pop_2020` are read from the interpolated monthly file at those two dates — **neither date is a real ACS anchor** (real anchors are Jul 1 of each ACS vintage year), so both values are linear interpolations between the two bracketing real anchors, not a genuine Census headcount. An earlier version of this pipeline (now retired) pulled real 2010 Decennial SF1 / 2020 DHC data directly; that approach was replaced by the ACS-interpolation method described above.

### 2.2 Key Variables Computed

| Variable | Description |
|---|---|
| `distance to city` | Haversine (great-circle) distance in miles from each ZIP centroid to Midtown Manhattan (40.7128°N, 74.0060°W) |
| `pop_2010` | ACS 5-Year population estimate, linearly interpolated to 2010-04-01 (not a decennial census count) |
| `pop_2020` | ACS 5-Year population estimate, linearly interpolated to 2020-04-01 (not a decennial census count) |
| `chg_B` | % price change over Period B: `(hpi_Oct2006 − hpi_Jan2004) / hpi_Jan2004 × 100` |
| `chg_E` | % price change over Period E: `(hpi_Sep2022 − hpi_Jun2020) / hpi_Jun2020 × 100` |
| `logpop10` | Natural log of the 2010 ACS-interpolated population estimate |
| `logpop20` | Natural log of the 2020 ACS-interpolated population estimate |

### 2.3 Geographic Reference Point

NYC center is fixed at **40.7128°N, 74.0060°W** (Midtown Manhattan). All distances are straight-line (crow-flies), not driving or transit time.

---

## 3. Methodology

### 3.1 Data Pipeline (`data_enrich_NY_zipdata.py`)

This script enriches the raw Zillow ZIP file before any analysis is run:

1. **Haversine distance**: looked up from `data/nyzipdistance.csv` (produced separately by `data_compute_distance_from_NYC.py`), matched on ZIP.

2. **`pop_2010`**: read from `data/USzip_monthly_pop_income_2000_2025.csv` (the ACS-interpolated monthly ZCTA panel — see §2.1) at the row dated 2010-04-01, matched on ZCTA.

3. **`pop_2020`**: same file, same lookup, at 2020-04-01.

4. **Enriched CSV**: all three columns are appended and `US_housing_zip_data_newyork.csv` is overwritten in-place. The script is idempotent — any pre-existing copies of these columns (including older `pop_census_*` columns from the retired decennial-based approach) are dropped before the fresh values are appended.

### 3.2 Correlation Analysis (Step 6)

Four combinations of (period × predictor) are tested:

| # | Period | Predictor | Population source |
|---|---|---|---|
| 1 | B (2004–2006) | Distance to NYC (miles) | N/A |
| 2 | B (2004–2006) | log(Population) | ACS 5-Year estimate, interpolated to Apr 2010 |
| 3 | E (2020–2022) | Distance to NYC (miles) | N/A |
| 4 | E (2020–2022) | log(Population) | ACS 5-Year estimate, interpolated to Apr 2020 |

For each combination, the script computes:
- **Pearson r**: linear correlation coefficient; sensitive to outlier ZIPs
- **Pearson p-value**: two-sided significance test
- **Spearman r**: rank-based correlation; robust to outliers and non-linearity
- **n**: number of ZIP codes with valid data for both variables

Significance is flagged at three levels: `***` p < 0.001, `**` p < 0.01, `*` p < 0.05.

Population is log-transformed before computing correlations, consistent with the assumption that population effects scale proportionally rather than linearly.

### 3.3 Visualization (Step 7)

A 2×2 scatter-plot figure is produced with:
- Rows corresponding to periods (B top, E bottom)
- Columns corresponding to predictors (distance left, log-population right)
- An OLS trend line overlaid on each panel
- Pearson r, Spearman r, and n annotated in each panel

### 3.4 Excel Workbook (Step 8)

A three-exhibit Excel file is generated:

| Exhibit | Contents |
|---|---|
| Exhibit 1 – Correlation Summary | Formatted table of all four correlation results with significance and methodology notes |
| Exhibit 2 – ZIP Detail | Full ZIP-code-level data table sorted by distance to NYC, with price changes for both periods |
| Exhibit 3 – Chart | Scatter-plot image embedded alongside written commentary |

Each exhibit includes pre-written commentary interpreting findings in the context of the NY Metro housing market.

---

## 4. Assumptions

| Assumption | Description |
|---|---|
| **ZCTA ≈ ZIP code** | Census data uses ZCTAs (ZIP Code Tabulation Areas), which approximate but do not exactly match USPS ZIP codes. Matches are made on the 5-digit code; a small number of mismatches or no-matches are expected. |
| **Single reference point** | NYC is treated as a single-center city with Midtown Manhattan as the reference. This ignores secondary employment nodes (Downtown Brooklyn, Jersey City, Stamford) that may independently anchor demand in certain sub-regions. |
| **Straight-line distance** | Haversine distance does not account for geographic barriers, commuting time, or transit access. A ZIP 30 miles away by highway may be more connected to NYC than a 20-mile ZIP separated by water or mountains. |
| **Log-linearity of population** | Population is log-transformed before correlation, assuming that price effects scale with proportional, not absolute, population differences. |
| **Period endpoints as representative prices** | `chg_B` and `chg_E` are computed from single-month hpi snapshots at period boundaries. hpi is a smoothed index, so noise is limited, but single-month figures may not perfectly represent peak/trough values. |
| **Exogeneity of predictors** | Distance and population are treated as fixed characteristics that predict appreciation. Reverse causality (appreciation attracting or repelling residents) is not modeled. |
| **Population vintage matching** | The 2010-interpolated population estimate is used for Period B (2004–2006) and the 2020-interpolated estimate for Period E (2020–2022). Neither is contemporaneous with the full period, and neither is a decennial census count -- both are ACS 5-Year rolling-average estimates interpolated to those two dates, carrying whatever sampling uncertainty the underlying ACS estimate has (unlike a full-count census). |
| **ZIP-level homogeneity** | Each ZIP is treated as a single unit. Internal heterogeneity within ZIPs (e.g., a large outer-borough ZIP spanning very different neighborhoods) is not accounted for. |

---

## 5. Outputs

### Files Written

| Output | Path | Description |
|---|---|---|
| Enriched CSV | `data/US_housing_zip_data_newyork.csv` | Original Zillow data with `distance to city`, `pop_2010`, `pop_2020` appended (overwrites input) |
| Scatter chart | `results/housing_analysis_dist_pop_BE.png` | 2×2 scatter-plot figure |
| Excel workbook | `results/housing_analysis_Exhibit_DistPop_Correlation_BE.xlsx` | Three-exhibit formatted workbook |

### Console Output

- Match rates for distance and population lookups
- Correlation table: Pearson r, p-value, Spearman r, significance, and n for all four combinations

---

## 6. Preliminary Results and Conclusions

> **Note**: The hardcoded commentary in the script records the actual results from the data as run. The values below are drawn from that commentary.

### Sign Reversal Across Periods

The central finding is that the direction of both correlations **reverses between Period B and Period E**:

- **Period B (Pre-crisis, 2004–2006)**: The correlation between distance and appreciation is **negative** (Pearson r ≈ −0.19) — ZIP codes closer to NYC appreciated modestly faster. The population correlation is **positive** (r ≈ +0.26 for log-population) — larger, denser ZIPs outperformed. This reflects the classic urban-core premium: the mid-2000s boom was driven by easy credit and high urban employment, concentrating demand in established inner-suburban and city-adjacent markets.

- **Period E (COVID surge, 2020–2022)**: Both correlations **invert sharply**. ZIP codes **farther** from NYC appreciated far more (r ≈ +0.70 — nearly 4× stronger in magnitude than Period B), and **smaller-population** ZIPs outperformed (r ≈ −0.53 for log-population). Remote work freed buyers from commuting constraints, redirecting demand toward space, affordability, and lower-density suburbs and exurbs.

### Why Period E Correlations Are Stronger

The COVID-era spatial shock was more uniform and powerful than the pre-crisis boom. In Period B, appreciation was noisy across ZIPs — some distant ZIPs saw anomalously high gains, weakening the linear distance signal (Spearman −0.39 vs Pearson −0.19, indicating outlier distortion). In Period E, the suburban flight was broad and consistent, producing a tight, nearly linear gradient with distance (Spearman ≈ Pearson ≈ 0.68–0.70).

### Comparison with SF Metro

The NY Metro Period E distance correlation (r ≈ +0.70) is expected to be **stronger** than SF Metro's equivalent. The Bay Area has multiple independent employment nodes (SF, Oakland, Silicon Valley), so suburban demand was distributed across several poles rather than radiating outward from one dominant core. NY Metro's single-center structure (NYC) produces a cleaner, steeper spatial gradient.

### Statistical Reliability

All four correlations are highly significant (p < 0.001, n > 750). The large sample size means even modest correlations are statistically distinguishable from zero, so practical magnitude (the size of r) matters more than p-values for interpretation.

### Key Caveats

1. **No regression controls**: The correlations are unconditional — no other factors (housing stock type, income levels, school quality, inventory) are held constant. The observed relationships may partially reflect confounders correlated with both distance and price change.
2. **Crow-flies distance limitation**: ZIPs with similar Haversine distances can have very different effective connectivity to NYC depending on transit access (Metro-North, LIRR, NJ Transit). A commuter rail ZIP 50 miles out may behave more like an inner suburb than a 30-mile ZIP with no direct transit link.
3. **Only two periods analyzed**: Extending to all six historical periods would reveal whether the sign reversal is a one-time COVID phenomenon or a repeating pattern tied to macro regime changes.
4. **ZCTA matching gaps**: ZIPs that cannot be matched to Census ZCTAs or the SimpleMaps coordinate database are silently dropped, which may introduce selection bias if unmatched ZIPs are systematically different.
5. **Pooling all periods would obscure the finding**: A model trained on the full 2001–2025 sample would find near-zero net correlations for both predictors, masking the structurally opposite dynamics operating in each sub-period.
