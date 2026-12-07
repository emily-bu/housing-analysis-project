"""
analysis_panel_regression.py
============================
Multi-metro panel test of whether the drivers of house-price growth differ
between the two US booms (the "driver switch" question in
documentation/Metro Housing Boom Study Working Notes.md).

Data
----
data/US_housing_panel_data.csv  (annual, Jul-1 point samples, 20 metros).
The US aggregate row (cbsa=0) is dropped. 2026 is dropped because it is a
partial year (permits are a Jan-Jul sum). Growth year t = Jul(t-1) -> Jul(t),
so the estimation sample is growth years 2001-2025.

Population and income are NOT in the main model: they come from ACS and are
NA for 2000-2004 by design, so they cannot identify anything in Boom 1. They
enter only the secondary "fundamentals" baseline, estimated on 2006-2025.

Regimes (fixed once, nationally, by calendar; never by a metro's own path)
--------------------------------------------------------------------------
  Boom1    growth years 2001-2006   (Jul 2000 -> Jul 2006)
  Bust     2007-2011
  Recovery 2012-2020                (reference regime)
  Boom2    2021-2022                (Jul 2020 -> Jul 2022; matches NY period D)
  Post     2023-2025
Robustness: Boom2 widened to 2021-2025 (the working notes' "2022-25" reading),
with Post folded into it.

Main specification (M2)
-----------------------
  y_it = a_i + sum_r d_r R_rt
             + sum_r  bC_r (Credit_it x R_rt)            credit slope in every regime
             + sum_r' bS_r'(Saiz_i  x R_r't)  r' != Recovery   (Saiz main effect is
                                                            absorbed by metro FE)
             + g * dlogP_i,t-1 + e_it
  y      = dlog(price / rent_est)   (robustness: dlog price)
  Credit = change in median loan-to-income on owner-occupied purchase loans
           (robustness: change in denial rate, pp)
  Saiz   = Saiz (2010) supply elasticity, standardized across the 20 metros
           (higher = easier to build)

The key tests are the regime contrasts bC_Boom2 - bC_Boom1 and
bS_Boom2 - bS_Boom1. Bust and Recovery slopes are the falsification check:
a credit slope that is just as large outside the booms is a trend, not a
boom mechanism.

Inference
---------
20 clusters is too few for cluster-robust SEs, so every reported p-value
comes from a wild cluster restricted (WCR) bootstrap (Cameron, Gelbach &
Miller 2008), with Webb six-point weights and the null imposed. CR1
cluster-robust SEs are shown for reference only.

Outputs
-------
  results/panel_regression_results.xlsx   all tables
  results/panel_regression_coefs.png      credit and Saiz slopes by regime
  results/panel_regression_scatter.png    boom-by-boom cross-metro scatters
  console log
"""

import os
import sys

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(SCRIPT_DIR, "data", "US_housing_panel_data.csv")
RESULTS_DIR = os.path.join(SCRIPT_DIR, "results")
os.makedirs(RESULTS_DIR, exist_ok=True)

B_REPS = 1999          # bootstrap replications per test
SEED = 20261101
LAST_YEAR = 2025       # drop partial 2026

REGIMES_BASE = {"Boom1": (2001, 2006), "Bust": (2007, 2011), "Recovery": (2012, 2020),
                "Boom2": (2021, 2022), "Post": (2023, 2025)}
REGIMES_WIDE = {"Boom1": (2001, 2006), "Bust": (2007, 2011), "Recovery": (2012, 2020),
                "Boom2": (2021, 2025)}
REF = "Recovery"

# ── Data ─────────────────────────────────────────────────────────────────────

raw = pd.read_csv(DATA_FILE, parse_dates=["date"])
raw["year"] = raw["date"].dt.year
df = raw[(raw["cbsa"] != 0) & (raw["year"] <= LAST_YEAR)].sort_values(["cbsa", "year"]).copy()
df["short"] = df["metro_name"].str.split(r"[-,]").str[0]
g = df.groupby("cbsa")

df["lp"] = np.log(df["hp"])
df["lpr"] = np.log(df["hp"] / df["rent_est"])
df["dlp"] = g["lp"].diff()
df["dlpr"] = g["lpr"].diff()
df["dlp_lag"] = df.groupby("cbsa")["dlp"].shift(1)
df["dLTI"] = g["loan_to_income_median"].diff()
df["dDenial"] = g["denial_rate"].diff() * 100            # percentage points
df["dlpop"] = g["pop"].transform(lambda s: np.log(s.astype(float)).diff())
df["dlhhi"] = g["median_hhi"].transform(lambda s: np.log(s.astype(float)).diff())
df["dlpermits"] = g["permits_1unit_units"].transform(lambda s: np.log(s).diff())

saiz = df.groupby("cbsa")["saiz_elasticity"].first()
df["saiz_z"] = df["cbsa"].map((saiz - saiz.mean()) / saiz.std())
cov = df.groupby("cbsa")["saiz_pop_coverage_pct"].first()
# Predetermined credit exposure (Mian & Sufi 2009 use the pre-boom denial rate
# as a subprime proxy): each metro's HMDA denial rate in 2000, standardized.
den00 = df[df["year"] == 2000].set_index("cbsa")["denial_rate"]
df["den00_z"] = df["cbsa"].map((den00 - den00.mean()) / den00.std())


def regime_of(year, regimes):
    for r, (a, b) in regimes.items():
        if a <= year <= b:
            return r
    return np.nan


# ── Estimation engine: within (metro FE) OLS + WCR bootstrap ───────────────

def demean(M, groups):
    M = np.asarray(M, float)
    out = M.copy()
    for gid in np.unique(groups):
        m = groups == gid
        out[m] -= M[m].mean(axis=0)
    return out


def cr1_vcov(X, u, groups, XtXi):
    k = X.shape[1]
    meat = np.zeros((k, k))
    G = np.unique(groups)
    for gid in G:
        m = groups == gid
        s = X[m].T @ u[m]
        meat += np.outer(s, s)
    n, nG = len(u), len(G)
    adj = nG / (nG - 1) * (n - 1) / (n - k - nG)   # FE absorbed: count them
    return adj * XtXi @ meat @ XtXi


WEBB = np.array([-np.sqrt(1.5), -1, -np.sqrt(0.5), np.sqrt(0.5), 1, np.sqrt(1.5)])


def fit(data, y, xcols, fe=("cbsa",), seed=SEED, tests=None, reps=B_REPS):
    """OLS with metro FE (and optionally year FE, via fe=("cbsa","year")).
    tests: dict name -> weight vector over xcols (linear combination = 0 null).
    Returns dict with coef table, test table, N, within R2."""
    d = data.dropna(subset=[y] + xcols).copy()
    groups = d["cbsa"].values
    Y = d[y].values.astype(float)
    X = d[xcols].values.astype(float)
    # absorb FE by (iterated) demeaning; year FE handled by alternating projections
    if fe == ("cbsa",):
        Yd, Xd = demean(Y[:, None], groups)[:, 0], demean(X, groups)
    else:
        Yd, Xd = Y.copy(), X.copy()
        yrs = d["year"].values
        for _ in range(200):
            Yd, Xd = demean(Yd[:, None], groups)[:, 0], demean(Xd, groups)
            Yd, Xd = demean(Yd[:, None], yrs)[:, 0], demean(Xd, yrs)
    keep = Xd.std(axis=0) > 1e-10
    if not keep.all():
        dropped = [c for c, k in zip(xcols, keep) if not k]
        raise ValueError(f"collinear with FE: {dropped}")
    XtXi = np.linalg.inv(Xd.T @ Xd)
    b = XtXi @ Xd.T @ Yd
    u = Yd - Xd @ b
    V = cr1_vcov(Xd, u, groups, XtXi)
    se = np.sqrt(np.diag(V))
    r2w = 1 - (u @ u) / (Yd @ Yd)

    rng = np.random.default_rng(seed)
    G = np.unique(groups)
    gidx = np.searchsorted(G, groups)

    def wcr_p(w):
        """WCR bootstrap p-value for H0: w'b = 0."""
        w = np.asarray(w, float)
        est = w @ b
        t0 = est / np.sqrt(w @ V @ w)
        # restricted estimate: b_r = b - XtXi w (w'XtXi w)^-1 w'b
        br = b - XtXi @ w * (est / (w @ XtXi @ w))
        ur = Yd - Xd @ br
        fitted_r = Xd @ br
        tb = np.empty(reps)
        for i in range(reps):
            v = WEBB[rng.integers(0, 6, len(G))][gidx]
            ys = fitted_r + ur * v
            bs = XtXi @ Xd.T @ ys
            us = ys - Xd @ bs
            Vs = cr1_vcov(Xd, us, groups, XtXi)
            tb[i] = (w @ bs) / np.sqrt(w @ Vs @ w)
        return est, np.sqrt(w @ V @ w), t0, np.mean(np.abs(tb) >= abs(t0))

    rows = []
    for j, c in enumerate(xcols):
        w = np.zeros(len(xcols)); w[j] = 1
        est, s, t, p = wcr_p(w)
        rows.append({"term": c, "coef": est, "se_CR1": s, "t": t, "p_WCR": p})
    coefs = pd.DataFrame(rows)
    trows = []
    for name, wdict in (tests or {}).items():
        w = np.array([wdict.get(c, 0.0) for c in xcols])
        est, s, t, p = wcr_p(w)
        trows.append({"test": name, "estimate": est, "se_CR1": s, "t": t, "p_WCR": p})
    return {"coefs": coefs, "tests": pd.DataFrame(trows), "N": len(d),
            "metros": len(G), "r2_within": r2w,
            "years": f"{d['year'].min()}-{d['year'].max()}"}


def stars(p):
    return "***" if p < 0.01 else "**" if p < 0.05 else "*" if p < 0.10 else ""


def show(title, res):
    print("\n" + "=" * 92)
    print(title)
    print(f"  N={res['N']}  metros={res['metros']}  growth years {res['years']}  "
          f"within R2={res['r2_within']:.3f}")
    print("-" * 92)
    print(f"  {'term':<28}{'coef':>10}{'CR1 se':>10}{'t':>8}{'p (WCR)':>10}")
    for _, r in res["coefs"].iterrows():
        print(f"  {r.term:<28}{r.coef:>10.4f}{r.se_CR1:>10.4f}{r.t:>8.2f}"
              f"{r.p_WCR:>10.3f} {stars(r.p_WCR)}")
    if len(res["tests"]):
        print("  Contrasts:")
        for _, r in res["tests"].iterrows():
            print(f"  {r.test:<28}{r.estimate:>10.4f}{r.se_CR1:>10.4f}{r.t:>8.2f}"
                  f"{r.p_WCR:>10.3f} {stars(r.p_WCR)}")


# ── Model builders ──────────────────────────────────────────────────────────

def build(data, regimes, credit="dLTI", year_fe=False, with_saiz=True,
          with_credit=True, momentum=True, exposure=None):
    d = data.copy()
    d["regime"] = d["year"].apply(lambda y: regime_of(y, regimes))
    names = list(regimes)
    cols = []
    if not year_fe:
        for r in names:
            if r != REF:
                d[f"R_{r}"] = (d["regime"] == r).astype(float)
                cols.append(f"R_{r}")
    if with_credit:
        for r in names:
            c = f"{credit}_x_{r}"
            d[c] = d[credit] * (d["regime"] == r)
            cols.append(c)
    if with_saiz:
        for r in names:
            if r != REF:
                c = f"saiz_x_{r}"
                d[c] = d["saiz_z"] * (d["regime"] == r)
                cols.append(c)
    if exposure:
        for r in names:
            if r != REF:
                c = f"{exposure}_x_{r}"
                d[c] = d[exposure] * (d["regime"] == r)
                cols.append(c)
    if momentum:
        cols.append("dlp_lag")
    tests = {}
    if exposure:
        tests["exposure: Boom2 - Boom1"] = {f"{exposure}_x_Boom2": 1, f"{exposure}_x_Boom1": -1}
    if with_credit:
        tests["credit: Boom2 - Boom1"] = {f"{credit}_x_Boom2": 1, f"{credit}_x_Boom1": -1}
    if with_saiz:
        tests["Saiz: Boom2 - Boom1"] = {"saiz_x_Boom2": 1, "saiz_x_Boom1": -1}
    return d, cols, tests


results = {}

# M0: fundamentals-only baseline (2006-2025, where ACS pop/income exist)
d0 = df.copy()
results["M0 fundamentals (2006-25)"] = fit(d0, "dlpr", ["dlpop", "dlhhi", "dlpermits", "dlp_lag"])
show("M0  Fundamentals only, metro FE:  dlog(P/rent) ~ dlog pop + dlog income + dlog permits + momentum",
     results["M0 fundamentals (2006-25)"])

# M1: momentum + regime dummies only (how much do regimes + extrapolation explain?)
d1, c1, _ = build(df, REGIMES_BASE, with_saiz=False, with_credit=False)
results["M1 regimes + momentum"] = fit(d1, "dlpr", c1)
show("M1  Regime dummies + momentum only", results["M1 regimes + momentum"])

# M2: main specification
d2, c2, t2 = build(df, REGIMES_BASE)
results["M2 main"] = fit(d2, "dlpr", c2, tests=t2)
show("M2  MAIN: credit slope by regime + Saiz x regime + momentum, metro FE  (y = dlog P/rent)",
     results["M2 main"])

# M3: predetermined exposures only (credit exposure = 2000 denial rate, plus Saiz).
# Avoids the mechanical link between contemporaneous loan-to-income and prices.
d3, c3, t3 = build(df, REGIMES_BASE, with_credit=False, exposure="den00_z")
results["M3 predetermined exposures"] = fit(d3, "dlpr", c3, tests=t3)
show("M3  PREDETERMINED: 2000 denial rate x regime + Saiz x regime + momentum, metro FE",
     results["M3 predetermined exposures"])
print(f"  corr(2000 denial rate, Saiz) across metros = {den00.corr(saiz):+.2f}")
for nm, kw in [("M3a y = dlog price", dict(y="dlp")), ("M3b + year FE", dict(fe=("cbsa", "year"))),
               ("M3c Boom2 = 2021-25", dict(regimes=REGIMES_WIDE))]:
    rg = kw.pop("regimes", REGIMES_BASE)
    yv = kw.pop("y", "dlpr")
    dd, cc_, tt = build(df, rg, with_credit=False, exposure="den00_z", year_fe="fe" in kw)
    results[nm] = fit(dd, yv, cc_, tests=tt, **kw)
    show(nm, results[nm])

# Robustness
rob = {}
d, c, t = build(df, REGIMES_BASE)
rob["R1 y = dlog price"] = fit(d, "dlp", c, tests=t)
d, c, t = build(df, REGIMES_WIDE)
rob["R2 Boom2 = 2021-25"] = fit(d, "dlpr", c, tests=t)
d, c, t = build(df, REGIMES_BASE, credit="dDenial")
rob["R3 credit = d denial rate"] = fit(d, "dlpr", c, tests=t)
d, c, t = build(df, REGIMES_BASE, year_fe=True)
rob["R4 + year FE"] = fit(d, "dlpr", c, fe=("cbsa", "year"), tests=t)
hi_cov = cov[cov >= 65].index
d, c, t = build(df[df["cbsa"].isin(hi_cov)], REGIMES_BASE)
rob["R5 Saiz coverage >= 65%"] = fit(d, "dlpr", c, tests=t)
d, c, t = build(df, REGIMES_BASE, momentum=False)
rob["R6 no momentum term"] = fit(d, "dlpr", c, tests=t)
for k, v in rob.items():
    show(k, v)
results.update(rob)

# ── Cross-metro boom descriptives (for the scatter exhibit) ────────────────

w = df.pivot(index="year", columns="cbsa", values="hp")
lti = df.pivot(index="year", columns="cbsa", values="loan_to_income_median")
cross = pd.DataFrame({
    "metro": df.groupby("cbsa")["short"].first(),
    "boom1_dlogP": np.log(w.loc[2006] / w.loc[2000]),
    "boom2_dlogP": np.log(w.loc[2022] / w.loc[2020]),
    "boom1_dLTI": lti.loc[2006] - lti.loc[2000],
    "boom2_dLTI": lti.loc[2022] - lti.loc[2020],
    "saiz_elasticity": saiz,
    "saiz_pop_coverage_pct": cov,
})
cc = {
    "corr(boom1 growth, boom2 growth)": cross["boom1_dlogP"].corr(cross["boom2_dlogP"]),
    "corr(boom1 growth, Saiz)": cross["boom1_dlogP"].corr(cross["saiz_elasticity"]),
    "corr(boom2 growth, Saiz)": cross["boom2_dlogP"].corr(cross["saiz_elasticity"]),
    "corr(boom1 growth, boom1 dLTI)": cross["boom1_dlogP"].corr(cross["boom1_dLTI"]),
    "corr(boom2 growth, boom2 dLTI)": cross["boom2_dlogP"].corr(cross["boom2_dLTI"]),
}
print("\nCross-metro correlations (20 metros, Jul-to-Jul):")
for k, v in cc.items():
    print(f"  {k:<36}{v:+.2f}")

# ── Excel ─────────────────────────────────────────────────────────────────

xlsx = os.path.join(RESULTS_DIR, "panel_regression_results.xlsx")
with pd.ExcelWriter(xlsx) as xw:
    summ = []
    for k, r in results.items():
        summ.append({"model": k, "N": r["N"], "metros": r["metros"], "years": r["years"],
                     "within_R2": r["r2_within"]})
        out = r["coefs"].copy()
        if len(r["tests"]):
            out = pd.concat([out, r["tests"].rename(columns={"test": "term", "estimate": "coef"})])
        out["sig"] = out["p_WCR"].apply(stars)
        out.to_excel(xw, sheet_name=k[:31], index=False)
    pd.DataFrame(summ).to_excel(xw, sheet_name="summary", index=False)
    cross.to_excel(xw, sheet_name="cross_metro")
    pd.Series(cc, name="value").to_excel(xw, sheet_name="cross_metro_corr")
    pd.DataFrame({"note": [
        "p_WCR: wild cluster restricted bootstrap p-value, Webb weights, "
        f"{B_REPS} reps, clusters = 20 metros. se_CR1 is for reference only.",
        "Credit = change in median loan-to-income (owner-occupied purchase loans, HMDA).",
        "Saiz = Saiz (2010) elasticity standardized across the 20 metros (higher = more elastic).",
        "Regimes by growth year (Jul t-1 to Jul t): Boom1 2001-06, Bust 2007-11, Recovery 2012-20 (reference), "
        "Boom2 2021-22, Post 2023-25.",
        "Population/income are excluded from the main models because ACS data are NA for 2000-04.",
    ]}).to_excel(xw, sheet_name="notes", index=False)
print(f"\nExcel saved -> {xlsx}")

# ── Charts ────────────────────────────────────────────────────────────────

INK, MUTED, GRID = "#0b0b0b", "#52514e", "#e4e3df"
C_BOOM1, C_BOOM2, C_OTHER = "#2a78d6", "#eb6834", "#8a8984"
REG_COLOR = {"Boom1": C_BOOM1, "Boom2": C_BOOM2}
plt.rcParams.update({"font.size": 10, "axes.edgecolor": MUTED, "axes.labelcolor": INK,
                     "xtick.color": MUTED, "ytick.color": MUTED, "axes.spines.top": False,
                     "axes.spines.right": False})


def ci_from_p(coef, p):
    """95% interval implied by the bootstrap p-value (symmetric, normal approx)."""
    from scipy.stats import norm
    p = min(max(p, 1 / (B_REPS + 1)), 0.9999)
    z = norm.ppf(1 - p / 2)
    half = 1.96 * abs(coef) / z if z > 0 else np.nan
    return coef - half, coef + half


m2 = results["M2 main"]["coefs"].set_index("term")
m3 = results["M3 predetermined exposures"]["coefs"].set_index("term")
non_ref = [r for r in REGIMES_BASE if r != REF]
panels = [
    (m3, "saiz_x_", non_ref, 1.0, "A. Supply elasticity (+1 SD Saiz)",
     "Model M3, relative to Recovery"),
    (m3, "den00_z_x_", non_ref, 1.0, "B. Pre-boom credit exposure (+1 SD 2000 denial rate)",
     "Model M3, relative to Recovery"),
    (m2, "dLTI_x_", list(REGIMES_BASE), 0.1, "C. Contemporaneous credit (+0.1 loan-to-income)",
     "Model M2; positive in nearly every regime"),
]
fig, axes = plt.subplots(1, 3, figsize=(15, 4.6), sharey=False)
for ax, (m, prefix, names, scale, title, sub) in zip(axes, panels):
    for i, r in enumerate(names[::-1]):
        row = m.loc[prefix + r]
        lo, hi = ci_from_p(row.coef, row.p_WCR)
        lo, hi, c = lo * scale * 100, hi * scale * 100, row.coef * scale * 100
        col = REG_COLOR.get(r, C_OTHER)
        ax.plot([lo, hi], [i, i], color=col, lw=2, solid_capstyle="round")
        ax.plot(c, i, "o", ms=8, color=col, mec="white", mew=2, zorder=3)
        ax.annotate(f"{c:+.1f} (p={row.p_WCR:.2f})", (c, i), xytext=(0, 9),
                    textcoords="offset points", ha="center", fontsize=8, color=MUTED)
    ax.axvline(0, color=MUTED, lw=1)
    ax.set_yticks(range(len(names)))
    ax.set_yticklabels(names[::-1])
    ax.set_ylim(-0.6, len(names) - 0.3)
    ax.set_title(f"{title}\n{sub}", fontsize=9.5, loc="left", color=INK)
    ax.set_xlabel("pp effect on annual price-to-rent growth", fontsize=9)
    ax.grid(axis="x", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
fig.suptitle("Drivers of metro price-to-rent growth by regime (20 metros, growth years 2002-2025, metro FE). "
             "Bars: approx. 95% intervals implied by wild cluster bootstrap p-values",
             fontsize=10.5, x=0.01, ha="left", color=INK)
fig.tight_layout()
coef_png = os.path.join(RESULTS_DIR, "panel_regression_coefs.png")
fig.savefig(coef_png, dpi=200, bbox_inches="tight")
print(f"Coefficient chart saved -> {coef_png}")

fig, axes = plt.subplots(1, 3, figsize=(15, 4.8))
pairs = [
    (axes[0], "boom1_dlogP", "boom2_dlogP", "Boom 1 price growth (log pts, Jul 2000-Jul 2006)",
     "Boom 2 price growth (log pts, Jul 2020-Jul 2022)", "Different metros led each boom", None),
    (axes[1], "saiz_elasticity", "boom1_dlogP", "Saiz supply elasticity (higher = easier to build)",
     "Price growth (log pts)", "Supply constraints vs growth", "boom2_dlogP"),
    (axes[2], "boom1_dLTI", "boom1_dlogP", "Change in median loan-to-income over the boom",
     "Price growth (log pts)", "Credit expansion vs growth", None),
]
for ax, xc, yc, xl, yl, title, yc2 in pairs:
    if xc == "boom1_dLTI":
        ax.scatter(cross["boom1_dLTI"], cross["boom1_dlogP"], s=60, color=C_BOOM1, ec="white", lw=1.5,
                   label=f"Boom 1 (r = {cc['corr(boom1 growth, boom1 dLTI)']:+.2f})", zorder=3)
        ax.scatter(cross["boom2_dLTI"], cross["boom2_dlogP"], s=60, color=C_BOOM2, ec="white", lw=1.5,
                   label=f"Boom 2 (r = {cc['corr(boom2 growth, boom2 dLTI)']:+.2f})", zorder=3)
        ax.legend(frameon=False, fontsize=8)
    elif yc2:
        ax.scatter(cross[xc], cross[yc], s=60, color=C_BOOM1, ec="white", lw=1.5,
                   label=f"Boom 1 (r = {cc['corr(boom1 growth, Saiz)']:+.2f})", zorder=3)
        ax.scatter(cross[xc], cross[yc2], s=60, color=C_BOOM2, ec="white", lw=1.5,
                   label=f"Boom 2 (r = {cc['corr(boom2 growth, Saiz)']:+.2f})", zorder=3)
        ax.legend(frameon=False, fontsize=8)
    else:
        ax.scatter(cross[xc], cross[yc], s=60, color=C_OTHER, ec="white", lw=1.5, zorder=3)
        for _, r in cross.iterrows():
            ax.annotate(r.metro, (r[xc], r[yc]), fontsize=7, color=MUTED,
                        xytext=(4, 3), textcoords="offset points")
        ax.text(0.02, 0.97, f"r = {cc['corr(boom1 growth, boom2 growth)']:+.2f}", transform=ax.transAxes,
                va="top", fontsize=9, color=INK)
    ax.set_xlabel(xl, fontsize=9)
    ax.set_ylabel(yl, fontsize=9)
    ax.set_title(title, fontsize=10, loc="left", color=INK)
    ax.grid(color=GRID, lw=0.8)
    ax.set_axisbelow(True)
fig.tight_layout()
sc_png = os.path.join(RESULTS_DIR, "panel_regression_scatter.png")
fig.savefig(sc_png, dpi=200, bbox_inches="tight")
print(f"Scatter chart saved -> {sc_png}")
