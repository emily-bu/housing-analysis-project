# Housing Price Analysis — New York Metro
## Project Documentation

---

## 1. Problem Statement

This analysis compares the two historical periods that experienced extraordinary housing price increases:  period 2001-2006 (the pre-Subprime Crisis "pre-SPC" Growth) and period 2020-2022 (the Pandemic Surge) period. The comparison is conducted for the New York Metro region. Generally it asks if the two periods share the same causing factors that drives residential housing price changes in the NY region over the two time periods.


Specifically, it asks:

- How much of the increases in home prices can be explained by **population**, **median household income**, and **residential construction costs** in each of the time periods?

- Do these relationships hold across different economic regimes (e.g., housing boom, financial crisis, pandemic surge)?  

- What economic / social factors can explain residential housing price movement on the Zip Code level?  

- Do the same relationships discovered above hold for other US metro regions?

- Optional (seemingly unrelated to the above): How / whether do consumer credit behave differently in response to changes in residential housing price between the two periods?




The dependent variable is Zillow's **Zillow Home Value Index (hpi)** — a smoothed, seasonally-adjusted measure of the typical home value in the New York Metro area.

---

## 2. Data
0
| Variable | Column in CSV | Description |
|---|---|---|
| Date | `date` | Monthly observations, Jan 2001 – Nov 2025 |
| Housing price | `hp` | hpi for the NY Metro area (USD) |
| Population | `pop` | NY Metro area population |
| Household income | `median_hhi` | Median household income (USD) |
| Construction cost | `PPI_ResConst_Goods` | Producer Price Index — Residential Construction Goods |

All continuous variables are **log-transformed** before regression, so coefficients are interpreted as log-log elasticities (% change in hpi per 1% change in predictor).

### Historical Periods

The full sample is divided into six non-overlapping regimes based on housing market turning points:

| Period | Label | Dates | Key Event |
|---|---|---|---|
| A | Growth and Pre-crisis | Jan 2001 – Oct 2006 | Post-dot-com housing expansion, Subprime boom; peak at ~$472k
| B | Subprime crisis | Nov 2006 – Apr 2012 | Financial crisis; trough at ~$367k |
| C | Normal | May 2012 – May 2020 | Sustained recovery |
| D | High inflation/growth | Jun 2020 – Sep 2022 | Pandemic surge; peak at ~$630k |
| E | Cooling | Oct 2022 – Nov 2025 | Rate-driven correction |

**A vs. B - the deterioriation in credit lending standards that eventually led to the Global Financial Crisis
was a gradual but accelerating process
Late 1990s - early warning signs 1997-2000, expansion in homeownership became a policy goal and growht in MBS
Early 2000s - clear deterioriation begins (2001-2003), surgein subprime lending. low-doc loans, ARMs
Mid-2000s - rapid decline (2004-2006), explosion of risky products such as NINJA, IO, massive growth in CDOs



---

## 3. Methodology

### 3.1 Variable Transformations

- **Log levels**: `log_hpi`, `log_pop`, `log_hhi`, `log_rcc` — computed once on the full dataset.
- **12-month log-differences (YoY)**: `Dlog_hpi`, `Dlog_pop`, `Dlog_hhi`, `Dlog_rcc` — computed using `.diff(12)` to remove trends and seasonality.
- **Z-scored predictors**: Within each period, continuous log predictors are standardized to mean 0, standard deviation 1 to produce directly comparable standardized betas.

### 3.2 Regression Models

Three complementary OLS specifications are estimated **per period** and **for the full sample**:

**Model 1 — Level model (log-log elasticities)**
```
log(hpi) = β₀ + β₁·log(pop) + β₂·log(hhi) + β₃·log(rcc) + ε
```
Coefficients are log-log elasticities. No seasonal dummies are included because Zillow hpi is already seasonally adjusted.


 The smoothing (rolling 3-month windows, Zestimate averaging) strips out most of the within-year seasonality that you'd see in median sale prices. So once you control for population, income, and construction costs, there's almost no residual seasonal pattern — except in Period D, where the COVID demand shock was so volatile month-to-month that it created unusual within-year variation the dummies happen to pick up.


**Model 2 — YoY first-difference model (robustness check)**
```
Δ₁₂ log(hpi) = β₀ + β₁·Δ₁₂log(pop) + β₂·Δ₁₂log(hhi) + β₃·Δ₁₂log(rcc) + ε
```
12-month differences remove both trend and seasonality, providing a stationarity-based cross-check on Model 1.

**Model 3 — Standardized beta regression**
```
Same as Model 1, but log(pop), log(hhi), log(rcc) are z-scored within each period
```
Allows direct magnitude comparison of predictors' influence regardless of their natural units or variance.

### 3.3 Attribution Analysis

For each period, the script decomposes the total log-point change in hpi into contributions from each predictor:

```
Δloghpi ≈ β̂(pop)·Δlog(pop) + β̂(hhi)·Δlog(hhi) + β̂(rcc)·Δlog(rcc) + Other
```

"Other" captures the regression residual — forces not explained by the three predictors (e.g., credit conditions, sentiment, policy).

### 3.4 Construction Cost Lag Analysis

A dedicated section identifies how many months elapse between a change in construction costs (RCC) and its effect on home prices. Three methods are used in combination:

1. **Cross-correlation function (CCF)**: Computes `corr(Δ₁₂log(RCC)_t, Δ₁₂log(hpi)_{t+k})` for k = 0 to 18 months. A positive peak at lag k means RCC changes precede hpi by k months.

2. **AIC/BIC single-lag sweep**: Fits the YoY model with `Δ₁₂log(RCC).shift(k)` for each k = 0..18. The lag that minimizes the Akaike or Bayesian information criterion is selected as the best single-lag specification.

3. **Polynomial Distributed Lag (PDL)**: Fits a degree-2 Almon polynomial across lags 0–12. This recovers the full transmission curve without the multicollinearity that would arise from including all 13 lagged regressors simultaneously.

---

## 4. Assumptions

| Assumption | Description |
|---|---|
| **Log-linearity** | The relationship between hpi and predictors is log-log (constant elasticity). Nonlinearities within each period are absorbed into residuals. |
| **Exogeneity of predictors** | Population, income, and construction costs are treated as exogenous — the model does not account for reverse causality (e.g., high housing prices may attract higher-income migrants). |
| **Period homogeneity** | Within each period, the elasticities are assumed constant. Structural breaks within a period are not modeled. |
| **No autocorrelation correction** | Standard OLS standard errors are used without Newey-West or other HAC corrections. Because the data are monthly and share a common trend, t-statistics may be inflated, especially in the level model. The YoY model partially mitigates this by differencing. |
| **No omitted variable correction** | The model omits variables like mortgage rates, housing supply/inventory, zoning, and credit conditions. These are absorbed into the intercept and residuals. |

mortgage rates: this reduces both demand and supply, example is 2020-2022

| **Single-lag for RCC** | The per-period level model uses RCC at lag 0. The lag analysis is done separately on the full sample; applying the identified lag to each sub-period is left as an extension. |

---

## 5. Outputs

### Console Tables

| Table | Contents |
|---|---|
| Full-period results | R², elasticities, t-stats for the full Jan 2001–Nov 2025 sample |
| Per-period level model | R², β(pop), β(hhi), β(rcc) with significance stars for each period |
| Standardized betas | Z-scored coefficient magnitudes and dominant driver per period |
| Per-period YoY model | YoY R² and YoY elasticities |
| Attribution | Log-point contributions and % shares of each driver per period |
| RCC sensitivity | Level and YoY RCC coefficient with verdict (significant/not) |
| Lag sweep table | CCF, AIC, BIC, coefficient, and t-stat for each lag k = 0..18 |
| PDL lag profile | Implied β for each lag in the Almon polynomial |

### Charts

**`housing_analysis.png`** — 8-panel figure:
1. hpi time series with period shading (full width)
2. R² comparison: level vs. YoY model per period
3. Raw log-log elasticities per period
4. Attribution stacked bar chart per period
5. YoY % changes: hpi, income, population over time
6–11. Actual vs. fitted hpi for each of the six periods

**`housing_analysis_rcc_lags.png`** — 4-panel figure:
- Indexed PPI vs. hpi time series (2001 = 100)
- Cross-correlation function (CCF) by lag
- AIC/BIC information criteria by single lag
- PDL Almon polynomial transmission profile

---

## 6. Preliminary Results and Conclusions

> **Note**: These describe the structure of what the model is designed to reveal. Actual numeric results depend on the input data.

### R² and Model Fit

The **level model** generally achieves high R² (often 0.90+) within each period because log(pop), log(hhi), and log(rcc) all trend upward alongside hpi — so much of the explained variation reflects shared trend rather than causal influence. The **YoY model** provides a cleaner test: by differencing away the trend, a lower but more credible R² is expected.

Periods with volatile prices (B, C, E) are likely harder to fit with the YoY model alone, suggesting that the crisis and pandemic dynamics involve forces not captured by these three variables.

### Elasticities and Dominant Drivers

- **Income (β_hhi)** is typically the strongest predictor in the level model, consistent with the view that affordability is anchored to local earnings.
- **Population (β_pop)** may show weaker or even counterintuitive signs in the level model due to multicollinearity with income, but the standardized betas help clarify relative magnitudes.
- **Construction cost (β_rcc)** tends to matter more in supply-constrained environments (periods B, E) where developers pass cost increases forward.

The standardized beta panel identifies which single driver dominated price dynamics within each regime.

### Attribution

The attribution analysis typically finds that income explains the largest share of total hpi appreciation over longer, stable periods (D), while the "Other/residual" component is large during crisis and shock periods (C, E, F) — capturing credit conditions, sentiment, and policy effects not in the model.

### Construction Cost Lag

The CCF and AIC/BIC sweep identify a lag of approximately **3–9 months** between residential construction cost increases and their pass-through to home prices, consistent with the time required to complete new construction and reprice the existing stock. The PDL profile shows the transmission curve — typically hump-shaped, peaking at an intermediate lag and tapering off.

### Key Caveats

1. **Multicollinearity in the level spec**: Population, income, and construction costs all trend upward together, making individual coefficient estimates unstable. Interpret period-to-period changes in elasticities cautiously.
2. **Small-sample instability**: Some periods (notably A with ~36 months) have few observations for the number of predictors, inflating R² and reducing inference reliability.
3. **No causal identification**: The analysis is descriptive/reduced-form. Coefficients reflect conditional correlations, not structural causal effects.
4. **NY Metro aggregation**: hpi is a metro-level aggregate; local neighborhood dynamics, housing stock composition, and within-metro inequality are not captured.
