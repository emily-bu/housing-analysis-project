"""
Housing Price Analysis — New York Metro
========================================
Investigates how much variation in hpi (housing prices) is explained by
population and median household income across six historical periods.

Data frequency: QUARTERLY (US_housing_panel_data_quarterly.csv). pop/hhi are
NA outside 2005-Q3 - 2024-Q3 (the ACS annual-anchor range); rows there are
excluded from regressions that need pop/hhi but still appear in hp-only
outputs (e.g. the period-stats price chart).

Two complementary models are run for each period:

  Level model : log(hpi) ~ log(pop) + log(hhi) + log(rcc)
                Coefficients are log-log elasticities.

  YoY model   : D4.log(hpi) ~ D4.log(pop) + D4.log(hhi) + D4.log(rcc)
                4-quarter (year-over-year) log-differences remove both trend
                and seasonality, providing a robustness check on the level
                model.

Also computes descriptive stats on the price-to-rent ratio (hpi / annualized
rent_est) over time -- see results/housing_analysis_price_to_rent.png. rent
uses the panel's `rent_est` column: real Zillow ZORI from 2015 onward,
backcast before 2015 for NY using NY's own BLS CPI rent-of-primary-residence
trend (NY has full CPI history back to 2000, so no proxy substitution was
needed -- see data_construct_Housing_Panel_Data_quarterly.py). The backcast
portion is an estimate, not observed rent.

Outputs
-------
  • Console tables: R², elasticities, significance, attribution
  • results/housing_analysis.png: 8-panel chart
  • results/housing_analysis_price_to_rent.png: price-to-rent ratio over time
  • results/housing_analysis_denial_rate.png: HMDA denial rate (2000-2025), NY vs. 20-metro avg
  • results/housing_analysis_rcc_lags.png: construction-cost lag diagnostics
  • results/housing_analysis_period_stats.png: period summary statistics
  • results/housing_analysis_Exhibit_DistPop_Correlation_BE.xlsx: ZIP-level correlation exhibit
"""

import os
import sys
import pandas as pd
import numpy as np

# Windows terminals default to cp1252, which can't encode the — / ≈ / • glyphs
# this script prints. Force UTF-8 on stdout when the stream supports it.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass
import statsmodels.api as sm
from scipy import stats
import matplotlib
matplotlib.use("Agg")   # non-interactive backend — saves to file, no window needed
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import matplotlib.ticker as mticker
from matplotlib.gridspec import GridSpec
from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

# ── Configuration ─────────────────────────────────────────────────────────────

# Get script directory and build paths relative to it
SCRIPT_DIR  = os.path.dirname(os.path.abspath(__file__))
RESULTS_DIR = os.path.join(SCRIPT_DIR, "results")
os.makedirs(RESULTS_DIR, exist_ok=True)
DATA_FILE = os.path.join(SCRIPT_DIR, "data", "US_housing_panel_data_quarterly.csv")

# US_housing_panel_data.csv is a 20-metro panel; this analysis is NY Metro only.
NY_CBSA = 35620   # New York-Newark-Jersey City

# Periods are non-overlapping; each quarter belongs to exactly one period.
# Boundary quarters are assigned to the period that begins there. Cutoffs are
# snapped to calendar-quarter starts (Jan/Apr/Jul/Oct) to line up with
# US_housing_panel_data_quarterly.csv -- see conversation history for the
# month->quarter snapping rationale at each boundary:
#   A/B: peak was Oct-06 (already a quarter month) -> B starts the next
#        quarter, Jan-07.
#   B/C: trough was Apr-12 (already a quarter month) -> C starts the next
#        quarter, Jul-12.
#   C/D: old boundary fell between May/Jun-20 (neither a quarter month); NY
#        hp was still flat/dipping through Aug-20, so C ends Apr-20 and D
#        starts Jul-20, the first clearly-post-inflection quarter.
#   D/E: old peak Sep-22 wasn't a quarter month; NY hp was still ~peak in
#        Jul-22 (628,871) and clearly declining by Oct-22 (625,821), so D
#        ends Jul-22 and E starts Oct-22 (already a quarter month).
# A's start (2001-01) and E's end (2025-10, the last quarter with real hp
# data) are unchanged in spirit -- pop/hhi are NA before 2005-Q3 and after
# 2024-Q3 (outside the ACS annual-anchor range) pending a later projection.
PERIODS = {
    "A": {"label": "Pre-GFC growth",        "start": "2001Q1", "end": "2006Q4"},  # peak: 2006Q4 (Oct, $472k)
    "B": {"label": "Subprime crisis",       "start": "2007Q1", "end": "2012Q2"},  # trough: 2012Q2 (Apr, $367k)
    "C": {"label": "Normal",                "start": "2012Q3", "end": "2020Q2"},
    "D": {"label": "High inflation/growth", "start": "2020Q3", "end": "2022Q3"},  # peak: 2022Q3 (Jul, $629k)
    "E": {"label": "Cooling",               "start": "2022Q4", "end": "2025Q4"},
}

COLORS = {
    "A": "#4CAF50", "B": "#F44336", "C": "#9C27B0",
    "D": "#FF9800", "E": "#607D8B",
}

def period_bounds(p):
    """Timestamps spanning the full calendar quarters of period p, for chart shading."""
    s = pd.Period(p["start"], "Q").start_time
    e = pd.Period(p["end"], "Q").end_time
    return s, e

# ── Load & prepare data ───────────────────────────────────────────────────────

df = pd.read_csv(DATA_FILE, parse_dates=["date"])
df = df[df["cbsa"] == NY_CBSA].copy()
df = df.sort_values("date").reset_index(drop=True)

# Log transforms
df["log_hpi"] = np.log(df["hp"])
df["log_pop"]  = np.log(df["pop"])
df["log_hhi"]  = np.log(df["median_hhi"])
df["ym"]       = df["date"].dt.to_period("Q")

# 4-quarter (year-over-year) log-differences (computed on the full series so
# every period quarter has a valid YoY observation, even if it relies on
# pre-period data for the lag)
df["Dlog_hpi"] = df["log_hpi"].diff(4)
df["Dlog_pop"]  = df["log_pop"].diff(4)
df["Dlog_hhi"]  = df["log_hhi"].diff(4)

df["log_rcc"]  = np.log(df["PPI_ResConst_Goods"])
df["Dlog_rcc"] = df["log_rcc"].diff(4)

# rent_est = real ZORI (2015+) backcast earlier via NY's own CPI rent trend
# (see module docstring). log_rent/Dlog_rent are descriptive-stats-only --
# NOT used in the regressions below (rent is intentionally excluded from
# the model, per request).
df["log_rent"]  = np.log(df["rent_est"])
df["Dlog_rent"] = df["log_rent"].diff(4)

# Price-to-rent ratio: hpi / annualized rent (rent_est * 12). A common
# housing-valuation gauge -- higher = more expensive relative to rents.
df["price_to_rent"] = df["hp"] / (df["rent_est"] * 12)

# Assign period label
def assign_period(ym):
    for pid, p in PERIODS.items():
        if pd.Period(p["start"], "Q") <= ym <= pd.Period(p["end"], "Q"):
            return pid
    return None

df["period"] = df["ym"].apply(assign_period)

# ── OLS helpers ───────────────────────────────────────────────────────────────

# Minimum-N floors. These were 15 (levels) / 10 (yoy) under monthly data; a
# quarter has 1/3 as many observations as a month for the same span of time,
# so the floors are scaled down accordingly (not divided by exactly 3, since
# that would leave too few residual df for a 4-parameter model -- 8 leaves 4
# residual df, enough for the smallest full-coverage period, D, at 9 quarters).
# Periods with pop/hhi = NA for much of their span (A, and the tail of E --
# see the ACS anchor-range note at the top of the file) will legitimately
# fall below these floors and return None until that gap is filled in.
MIN_N_LEVELS = 8
MIN_N_YOY    = 6

def ols_levels(sub):
    """log(hpi) ~ log(pop) + log(hhi) + log(rcc)."""
    sub = sub.dropna(subset=["log_hpi", "log_pop", "log_hhi", "log_rcc"])
    if len(sub) < MIN_N_LEVELS:
        return None
    X = sm.add_constant(sub[["log_pop", "log_hhi", "log_rcc"]])
    return sm.OLS(sub["log_hpi"], X).fit()

def ols_yoy(sub):
    """D4.log(hpi) ~ D4.log(pop) + D4.log(hhi) + D4.log(rcc)."""
    sub = sub.dropna(subset=["Dlog_hpi", "Dlog_pop", "Dlog_hhi", "Dlog_rcc"])
    if len(sub) < MIN_N_YOY:
        return None
    X = sm.add_constant(sub[["Dlog_pop", "Dlog_hhi", "Dlog_rcc"]])
    return sm.OLS(sub["Dlog_hpi"], X).fit()

def ols_levels_std(sub):
    """
    Same as ols_levels but continuous predictors are z-scored within the period.
    Coefficients are standardized betas: directly comparable in magnitude.
    Returns (model, std_pop, std_hhi, std_rcc).
    """
    sub = sub.dropna(subset=["log_hpi", "log_pop", "log_hhi", "log_rcc"])
    if len(sub) < MIN_N_LEVELS:
        return None, np.nan, np.nan, np.nan
    std_pop = sub["log_pop"].std()
    std_hhi = sub["log_hhi"].std()
    std_rcc = sub["log_rcc"].std()
    sub = sub.copy()
    sub["z_pop"] = (sub["log_pop"] - sub["log_pop"].mean()) / std_pop if std_pop > 0 else 0.0
    sub["z_hhi"] = (sub["log_hhi"] - sub["log_hhi"].mean()) / std_hhi if std_hhi > 0 else 0.0
    sub["z_rcc"] = (sub["log_rcc"] - sub["log_rcc"].mean()) / std_rcc if std_rcc > 0 else 0.0
    X = sm.add_constant(sub[["z_pop", "z_hhi", "z_rcc"]])
    model = sm.OLS(sub["log_hpi"], X).fit()
    return model, std_pop, std_hhi, std_rcc

def stars(p):
    return "***" if p < 0.01 else "**" if p < 0.05 else "*" if p < 0.1 else "   "

# ── Full-period regression (2001Q1 – 2025Q4) ──────────────────────────────────

full_df  = df[df["period"].notna()].copy()
full_lv  = ols_levels(full_df)
full_yoy = ols_yoy(full_df)

# ── Per-period regressions ────────────────────────────────────────────────────

results = []
for pid, p in PERIODS.items():
    sub = df[df["period"] == pid].copy()
    m_lv  = ols_levels(sub)
    m_yoy = ols_yoy(sub)
    if m_lv is None:
        continue

    clean = sub.dropna(subset=["log_hpi", "log_pop", "log_hhi", "log_rcc"])

    # Standardized beta regression (z-scored predictors, within period)
    m_std, std_pop, std_hhi, std_rcc = ols_levels_std(sub)
    sb_pop = m_std.params.get("z_pop", np.nan) if m_std else np.nan
    sb_hhi = m_std.params.get("z_hhi", np.nan) if m_std else np.nan
    sb_rcc = m_std.params.get("z_rcc", np.nan) if m_std else np.nan

    # Period-level attribution: how much of the total log(hpi) change is
    # accounted for by each predictor?
    first = clean.iloc[0]
    last  = clean.iloc[-1]
    d_hpi = last["log_hpi"] - first["log_hpi"]
    d_pop  = last["log_pop"]  - first["log_pop"]
    d_hhi  = last["log_hhi"]  - first["log_hhi"]
    d_rcc  = last["log_rcc"]  - first["log_rcc"]
    bp = m_lv.params.get("log_pop", np.nan)
    bh = m_lv.params.get("log_hhi", np.nan)
    br = m_lv.params.get("log_rcc", np.nan)
    attr_pop   = bp * d_pop
    attr_hhi   = bh * d_hhi
    attr_rcc   = br * d_rcc
    attr_other = d_hpi - attr_pop - attr_hhi - attr_rcc   # season shift + residual

    results.append({
        "pid":          pid,
        "label":        p["label"],
        "n":            int(m_lv.nobs),
        # Level model (raw log-log elasticities)
        "r2_lv":        m_lv.rsquared,
        "adj_r2_lv":    m_lv.rsquared_adj,
        "beta_pop":     bp,
        "t_pop":        m_lv.tvalues.get("log_pop", np.nan),
        "p_pop":        m_lv.pvalues.get("log_pop", np.nan),
        "beta_hhi":     bh,
        "t_hhi":        m_lv.tvalues.get("log_hhi", np.nan),
        "p_hhi":        m_lv.pvalues.get("log_hhi", np.nan),
        "beta_rcc":     br,
        "t_rcc":        m_lv.tvalues.get("log_rcc", np.nan),
        "p_rcc":        m_lv.pvalues.get("log_rcc", np.nan),
        # Standardized betas (z-scored predictors — directly comparable)
        "sb_pop":       sb_pop,
        "sb_hhi":       sb_hhi,
        "sb_rcc":       sb_rcc,
        # YoY model
        "r2_yoy":       m_yoy.rsquared if m_yoy else np.nan,
        "bp_yoy":       m_yoy.params.get("Dlog_pop", np.nan) if m_yoy else np.nan,
        "t_bp_yoy":     m_yoy.tvalues.get("Dlog_pop", np.nan) if m_yoy else np.nan,
        "bh_yoy":       m_yoy.params.get("Dlog_hhi", np.nan) if m_yoy else np.nan,
        "t_bh_yoy":     m_yoy.tvalues.get("Dlog_hhi", np.nan) if m_yoy else np.nan,
        "br_yoy":       m_yoy.params.get("Dlog_rcc", np.nan) if m_yoy else np.nan,
        "t_br_yoy":     m_yoy.tvalues.get("Dlog_rcc", np.nan) if m_yoy else np.nan,
        # Attribution (log-point contributions, convertible to %)
        "d_hpi":       d_hpi,
        "attr_pop":     attr_pop,
        "attr_hhi":     attr_hhi,
        "attr_rcc":     attr_rcc,
        "attr_other":   attr_other,
        # Objects kept for charts
        "_model_lv":    m_lv,
        "_clean":       clean,
    })

# ── Console output ─────────────────────────────────────────────────────────────

SEP  = "=" * 88
SEP2 = "-" * 88

# ── Descriptive statistics per period ────────────────────────────────────────

_DS_VARS = [
    ("hp",                 "hp (USD)",   "{:>13,.0f}"),
    ("log_hpi",            "log_hpi",    "{:>13.4f}"),
    ("pop",                "pop",        "{:>13,.0f}"),
    ("log_pop",            "log_pop",    "{:>13.4f}"),
    ("median_hhi",         "hhi (USD)",  "{:>13,.0f}"),
    ("log_hhi",            "log_hhi",    "{:>13.4f}"),
    ("PPI_ResConst_Goods", "PPI_rcc",    "{:>13.2f}"),
    ("log_rcc",            "log_rcc",    "{:>13.4f}"),
    ("rent_est",           "rent (USD)", "{:>13,.0f}"),
    ("log_rent",           "log_rent",   "{:>13.4f}"),
]
_DS_W = 13

_ds_hdr = (
    f"  {'Variable':<16}  {'N':>5}  "
    f"{'Mean':>{_DS_W}}  {'Median':>{_DS_W}}  {'Std':>{_DS_W}}  "
    f"{'Min':>{_DS_W}}  {'Max':>{_DS_W}}  {'P1':>{_DS_W}}  {'P99':>{_DS_W}}"
)
_ds_sep = "  " + "-" * (len(_ds_hdr) - 2)

print(f"\n{SEP}")
print("DESCRIPTIVE STATISTICS BY PERIOD")
print("  Raw levels (USD / count / index) and log-levels (enter regression).")
print(SEP)

for _pid, _p in PERIODS.items():
    _sub = df[df["period"] == _pid]
    print(f"\n  Period {_pid}  —  {_p['label']}  ({_p['start']} to {_p['end']})")
    print(_ds_hdr)
    print(_ds_sep)
    for _col, _label, _fmt in _DS_VARS:
        _s = _sub[_col].dropna()
        if _s.empty:
            continue
        _stats_vals = [
            _s.mean(), _s.median(), _s.std(ddof=1),
            _s.min(), _s.max(), _s.quantile(0.01), _s.quantile(0.99),
        ]
        print(
            f"  {_label:<16}  {len(_s):>5}  "
            + "  ".join(_fmt.format(v) for v in _stats_vals)
        )

# ── YoY % change descriptive statistics ──────────────────────────────────────

_DS_VARS_YOY = [
    ("Dlog_hpi",  "YoY hpi (%)",     "{:>13.2f}"),
    ("Dlog_pop",  "YoY pop (%)",     "{:>13.2f}"),
    ("Dlog_hhi",  "YoY hhi (%)",     "{:>13.2f}"),
    ("Dlog_rcc",  "YoY PPI_rcc (%)", "{:>13.2f}"),
    ("Dlog_rent", "YoY rent (%)",    "{:>13.2f}"),
]

print(f"\n{SEP}")
print("DESCRIPTIVE STATISTICS — YoY % CHANGES BY PERIOD")
print("  4-quarter log-differences × 100 ≈ year-over-year % change.")
print(SEP)

for _pid, _p in PERIODS.items():
    _sub = df[df["period"] == _pid]
    print(f"\n  Period {_pid}  —  {_p['label']}  ({_p['start']} to {_p['end']})")
    print(_ds_hdr)
    print(_ds_sep)
    for _col, _label, _fmt in _DS_VARS_YOY:
        _s = _sub[_col].dropna() * 100
        if _s.empty:
            continue
        _stats_vals = [
            _s.mean(), _s.median(), _s.std(ddof=1),
            _s.min(), _s.max(), _s.quantile(0.01), _s.quantile(0.99),
        ]
        print(
            f"  {_label:<16}  {len(_s):>5}  "
            + "  ".join(_fmt.format(v) for v in _stats_vals)
        )

print()

# ── Save descriptive stats to PNG and Excel ───────────────────────────────────

# Collect stats into a flat list for reuse in both outputs
_ds_records = []
for _pid, _p in PERIODS.items():
    _sub = df[df["period"] == _pid]
    for _col, _lbl, _fmt in _DS_VARS:
        _s = _sub[_col].dropna()
        if _s.empty:
            continue
        _ds_records.append((
            _pid, _p["label"], _lbl, _fmt, len(_s),
            _s.mean(), _s.median(), _s.std(ddof=1),
            _s.min(), _s.max(), _s.quantile(0.01), _s.quantile(0.99),
        ))

# ── PNG: one panel per period ──────────────────────────────────────────────────
_DS_COL_LABELS = ["Variable", "N", "Mean", "Median", "Std", "Min", "Max", "P1", "P99"]
_DS_COL_WIDTHS = [0.145, 0.040, 0.110, 0.110, 0.100, 0.110, 0.110, 0.110, 0.110]
_DS_FT_COLORS  = {"A": "white", "B": "white", "C": "white", "D": "black", "E": "white"}

_ds_fig, _ds_axes = plt.subplots(5, 1, figsize=(18, 23))
_ds_fig.suptitle("Descriptive Statistics by Period", fontsize=13, fontweight="bold", y=0.995)

for _i, (_pid, _p) in enumerate(PERIODS.items()):
    _ax = _ds_axes[_i]
    _ax.axis("off")

    _period_rows = [r for r in _ds_records if r[0] == _pid]
    _tdata = []
    for *_, _lbl, _fmt, _n, _mn, _md, _sd, _mi, _mx, _p1, _p99 in _period_rows:
        _tdata.append([
            _lbl,
            f"{_n:,}",
            _fmt.format(_mn).strip(),
            _fmt.format(_md).strip(),
            _fmt.format(_sd).strip(),
            _fmt.format(_mi).strip(),
            _fmt.format(_mx).strip(),
            _fmt.format(_p1).strip(),
            _fmt.format(_p99).strip(),
        ])

    _tbl = _ax.table(
        cellText=_tdata,
        colLabels=_DS_COL_LABELS,
        colWidths=_DS_COL_WIDTHS,
        loc="center",
        cellLoc="right",
    )
    _tbl.auto_set_font_size(False)
    _tbl.set_fontsize(8.5)
    _tbl.scale(1, 1.45)

    _hdr_col = COLORS[_pid]
    _txt_col = _DS_FT_COLORS[_pid]
    for _j in range(len(_DS_COL_LABELS)):
        _tbl[0, _j].set_facecolor(_hdr_col)
        _tbl[0, _j].set_text_props(color=_txt_col, fontweight="bold")
        _tbl[0, _j].set_edgecolor("white")

    for _row in range(1, len(_tdata) + 1):
        _bg = "#f2f2f2" if _row % 2 == 0 else "white"
        for _col in range(len(_DS_COL_LABELS)):
            _tbl[_row, _col].set_facecolor(_bg)
            _tbl[_row, _col].set_edgecolor("#dddddd")
        _tbl[_row, 0].set_text_props(ha="left")

    _ax.set_title(
        f"Period {_pid}  —  {_p['label']}  ({_p['start']} to {_p['end']})",
        fontsize=9, fontweight="bold", loc="left", pad=6, color=COLORS[_pid],
    )

_ds_fig.tight_layout(rect=[0, 0, 1, 0.993])
_ds_png = os.path.join(RESULTS_DIR, "housing_analysis_desc_stats.png")
_ds_fig.savefig(_ds_png, dpi=150, bbox_inches="tight")
plt.close(_ds_fig)
print(f"Descriptive stats chart saved -> {_ds_png}")

# ── PNG: YoY % changes, one panel per period ──────────────────────────────────
_ds_records_yoy = []
for _pid, _p in PERIODS.items():
    _sub = df[df["period"] == _pid]
    for _col, _lbl, _fmt in _DS_VARS_YOY:
        _s = _sub[_col].dropna() * 100
        if _s.empty:
            continue
        _ds_records_yoy.append((
            _pid, _p["label"], _lbl, _fmt, len(_s),
            _s.mean(), _s.median(), _s.std(ddof=1),
            _s.min(), _s.max(), _s.quantile(0.01), _s.quantile(0.99),
        ))

_DS_COL_LABELS_YOY = ["Variable", "N", "Mean (%)", "Median (%)", "Std (%)",
                       "Min (%)", "Max (%)", "P1 (%)", "P99 (%)"]
_DS_COL_WIDTHS_YOY = [0.175, 0.040, 0.110, 0.110, 0.100, 0.110, 0.110, 0.110, 0.110]

_ds_fig_yoy, _ds_axes_yoy = plt.subplots(5, 1, figsize=(18, 14))
_ds_fig_yoy.suptitle(
    "Descriptive Statistics — YoY % Changes by Period\n"
    "(4-quarter log-differences × 100  ≈  year-over-year % change)",
    fontsize=13, fontweight="bold", y=0.997,
)

for _i, (_pid, _p) in enumerate(PERIODS.items()):
    _ax = _ds_axes_yoy[_i]
    _ax.axis("off")

    _period_rows = [r for r in _ds_records_yoy if r[0] == _pid]
    _tdata = []
    for *_, _lbl, _fmt, _n, _mn, _md, _sd, _mi, _mx, _p1, _p99 in _period_rows:
        _tdata.append([
            _lbl, f"{_n:,}",
            _fmt.format(_mn).strip(), _fmt.format(_md).strip(),
            _fmt.format(_sd).strip(), _fmt.format(_mi).strip(),
            _fmt.format(_mx).strip(), _fmt.format(_p1).strip(),
            _fmt.format(_p99).strip(),
        ])

    _tbl = _ax.table(
        cellText=_tdata,
        colLabels=_DS_COL_LABELS_YOY,
        colWidths=_DS_COL_WIDTHS_YOY,
        loc="center",
        cellLoc="right",
    )
    _tbl.auto_set_font_size(False)
    _tbl.set_fontsize(8.5)
    _tbl.scale(1, 1.65)

    _hdr_col = COLORS[_pid]
    _txt_col = _DS_FT_COLORS[_pid]
    for _j in range(len(_DS_COL_LABELS_YOY)):
        _tbl[0, _j].set_facecolor(_hdr_col)
        _tbl[0, _j].set_text_props(color=_txt_col, fontweight="bold")
        _tbl[0, _j].set_edgecolor("white")

    for _row in range(1, len(_tdata) + 1):
        _bg = "#f2f2f2" if _row % 2 == 0 else "white"
        for _col in range(len(_DS_COL_LABELS_YOY)):
            _tbl[_row, _col].set_facecolor(_bg)
            _tbl[_row, _col].set_edgecolor("#dddddd")
        _tbl[_row, 0].set_text_props(ha="left")

    _ax.set_title(
        f"Period {_pid}  —  {_p['label']}  ({_p['start']} to {_p['end']})",
        fontsize=9, fontweight="bold", loc="left", pad=6, color=COLORS[_pid],
    )

_ds_fig_yoy.tight_layout(rect=[0, 0, 1, 0.990])
_ds_png_yoy = os.path.join(RESULTS_DIR, "housing_analysis_desc_stats_yoy.png")
_ds_fig_yoy.savefig(_ds_png_yoy, dpi=150, bbox_inches="tight")
plt.close(_ds_fig_yoy)
print(f"Descriptive stats YoY chart saved -> {_ds_png_yoy}")

# ── Excel (two sheets: levels + YoY) ──────────────────────────────────────────
_DS_PERIOD_FILLS = {
    pid: PatternFill("solid", fgColor=COLORS[pid].lstrip("#"))
    for pid in COLORS
}
_DS_XL_FT_COLORS = {"A": "FFFFFF", "B": "FFFFFF", "C": "FFFFFF", "D": "000000", "E": "FFFFFF"}
_DS_NUM_FMTS = {
    "hp (USD)": "#,##0", "pop": "#,##0", "hhi (USD)": "#,##0",
    "log_hpi": "0.0000", "log_pop": "0.0000", "log_hhi": "0.0000", "log_rcc": "0.0000",
    "PPI_rcc": "0.00",
}

_ds_wb = Workbook()
_ds_ws = _ds_wb.active
_ds_ws.title = "Descriptive Statistics"

_xl_headers = ["Period", "Label", "Variable", "N",
               "Mean", "Median", "Std", "Min", "Max", "P1", "P99"]
_ds_ws.append(_xl_headers)
for _cell in _ds_ws[1]:
    _cell.font      = Font(bold=True, color="FFFFFF", size=10)
    _cell.fill      = PatternFill("solid", fgColor="404040")
    _cell.alignment = Alignment(horizontal="center", vertical="center")

_xl_border = Border(
    bottom=Side(style="thin", color="CCCCCC"),
    right=Side(style="thin",  color="CCCCCC"),
)

for _pid, _plabel, _lbl, _, _n, _mn, _md, _sd, _mi, _mx, _p1, _p99 in _ds_records:
    _ds_ws.append([_pid, _plabel, _lbl, _n, _mn, _md, _sd, _mi, _mx, _p1, _p99])
    _r = _ds_ws.max_row
    _nfmt = _DS_NUM_FMTS.get(_lbl, "0.0000")
    for _ci in [1, 2]:
        _c = _ds_ws.cell(_r, _ci)
        _c.font      = Font(bold=True, color=_DS_XL_FT_COLORS[_pid], size=10)
        _c.fill      = _DS_PERIOD_FILLS[_pid]
        _c.alignment = Alignment(horizontal="center", vertical="center")
    _ds_ws.cell(_r, 3).alignment = Alignment(horizontal="left")
    _ds_ws.cell(_r, 4).number_format = "0"
    for _ci in range(5, 12):
        _c = _ds_ws.cell(_r, _ci)
        _c.number_format = _nfmt
        _c.alignment     = Alignment(horizontal="right")
        _c.border        = _xl_border

for _ci, _w in enumerate([8, 22, 16, 6, 14, 14, 14, 14, 14, 14, 14], 1):
    _ds_ws.column_dimensions[get_column_letter(_ci)].width = _w
_ds_ws.freeze_panes = "D2"

# Sheet 2: YoY % changes
_ds_ws_yoy = _ds_wb.create_sheet("YoY Changes (%)")
_xl_headers_yoy = ["Period", "Label", "Variable", "N",
                   "Mean (%)", "Median (%)", "Std (%)", "Min (%)", "Max (%)", "P1 (%)", "P99 (%)"]
_ds_ws_yoy.append(_xl_headers_yoy)
for _cell in _ds_ws_yoy[1]:
    _cell.font      = Font(bold=True, color="FFFFFF", size=10)
    _cell.fill      = PatternFill("solid", fgColor="404040")
    _cell.alignment = Alignment(horizontal="center", vertical="center")

for _pid, _plabel, _lbl, _, _n, _mn, _md, _sd, _mi, _mx, _p1, _p99 in _ds_records_yoy:
    _ds_ws_yoy.append([_pid, _plabel, _lbl, _n, _mn, _md, _sd, _mi, _mx, _p1, _p99])
    _r = _ds_ws_yoy.max_row
    for _ci in [1, 2]:
        _c = _ds_ws_yoy.cell(_r, _ci)
        _c.font      = Font(bold=True, color=_DS_XL_FT_COLORS[_pid], size=10)
        _c.fill      = _DS_PERIOD_FILLS[_pid]
        _c.alignment = Alignment(horizontal="center", vertical="center")
    _ds_ws_yoy.cell(_r, 3).alignment = Alignment(horizontal="left")
    _ds_ws_yoy.cell(_r, 4).number_format = "0"
    for _ci in range(5, 12):
        _c = _ds_ws_yoy.cell(_r, _ci)
        _c.number_format = "0.00"
        _c.alignment     = Alignment(horizontal="right")
        _c.border        = _xl_border

for _ci, _w in enumerate([8, 22, 18, 6, 12, 12, 12, 12, 12, 12, 12], 1):
    _ds_ws_yoy.column_dimensions[get_column_letter(_ci)].width = _w
_ds_ws_yoy.freeze_panes = "D2"

_ds_xlsx = os.path.join(RESULTS_DIR, "housing_analysis_desc_stats.xlsx")
_ds_wb.save(_ds_xlsx)
print(f"Descriptive stats Excel  saved -> {_ds_xlsx}")

# ── Price-to-Rent Ratio Over Time ────────────────────────────────────────────
# price_to_rent = hpi / (rent_est x 12) -- years of annual rent equivalent to
# the purchase price. A common valuation gauge: rising ratio => prices
# outrunning rents (buying relatively more expensive vs. renting, a classic
# overvaluation signal); falling ratio => the reverse. The pre-2015 portion
# is computed from the CPI-backcast rent estimate, not real ZORI -- drawn
# dashed below to keep that distinction visible rather than implying it's
# observed data. rent is descriptive-only here, not part of the regression
# models above.

print(f"\n{SEP}")
print("PRICE-TO-RENT RATIO BY PERIOD -- NY Metro")
print("  price_to_rent = hpi / (rent_est x 12); higher = pricier relative to rents.")
print(SEP)
print(f"{'Per':<4} {'Label':<24} {'N':>4}  {'Start':>7}  {'End':>7}  {'Chg':>7}  {'Mean':>7}  {'Min':>7}  {'Max':>7}")
print(SEP2)
for pid, p in PERIODS.items():
    sub = df[df["period"] == pid].dropna(subset=["price_to_rent"])
    if sub.empty:
        continue
    start, end = sub["price_to_rent"].iloc[0], sub["price_to_rent"].iloc[-1]
    print(
        f"{pid:<4} {p['label']:<24} {len(sub):>4}  "
        f"{start:>7.2f}  {end:>7.2f}  {end - start:>+7.2f}  "
        f"{sub['price_to_rent'].mean():>7.2f}  {sub['price_to_rent'].min():>7.2f}  {sub['price_to_rent'].max():>7.2f}"
    )

fig_ptr, ax_ptr = plt.subplots(figsize=(14, 6))
ptr_df        = df.dropna(subset=["price_to_rent"]).sort_values("date")
actual_mask   = ptr_df["rent_est_source"] == "zori_actual"
backcast_mask = ptr_df["rent_est_source"] == "cpi_backcast"

ax_ptr.plot(ptr_df.loc[backcast_mask, "date"], ptr_df.loc[backcast_mask, "price_to_rent"],
            color="black", lw=1.6, ls="--", label="Price/Rent (rent = CPI-backcast estimate)")
ax_ptr.plot(ptr_df.loc[actual_mask, "date"], ptr_df.loc[actual_mask, "price_to_rent"],
            color="black", lw=1.8, ls="-", label="Price/Rent (rent = actual ZORI)")

ptr_min, ptr_max = ptr_df["price_to_rent"].min(), ptr_df["price_to_rent"].max()
ptr_range = ptr_max - ptr_min
ax_ptr.set_ylim(ptr_min - ptr_range * 0.08, ptr_max + ptr_range * 0.12)

for pid, p in PERIODS.items():
    s, e = period_bounds(p)
    ax_ptr.axvspan(s, e, alpha=0.12, color=COLORS[pid])
    mid = s + (e - s) / 2
    ax_ptr.text(mid, ptr_max + ptr_range * 0.03, pid,
                ha="center", va="bottom", fontsize=9, fontweight="bold", color=COLORS[pid])

ax_ptr.axvline(pd.Timestamp("2015-01-01"), color="grey", lw=0.8, ls=":")
ax_ptr.text(pd.Timestamp("2015-01-01"), ptr_min - ptr_range * 0.06, " ZORI starts",
            fontsize=7, color="grey", rotation=90, va="bottom", ha="left")

ax_ptr.set_title(
    "New York Metro — Price-to-Rent Ratio Over Time\n"
    "hpi / (rent_est × 12); dashed = pre-2015 CPI-backcast rent, solid = actual ZORI",
    fontsize=12, fontweight="bold",
)
ax_ptr.set_ylabel("Price-to-rent ratio (years of rent)")
ax_ptr.legend(fontsize=9, loc="lower right")

ptr_out = os.path.join(RESULTS_DIR, "housing_analysis_price_to_rent.png")
fig_ptr.savefig(ptr_out, dpi=150, bbox_inches="tight")
print(f"\nPrice-to-rent chart saved -> {ptr_out}")

# ── HMDA Denial Rate Over Time: NY Metro vs. 20-Metro Average ───────────────
# denial_rate is annual-only (HMDA has no monthly/quarterly cadence), so this
# is read straight from the ANNUAL panel file rather than the quarterly one
# used above -- avoids plotting 4 duplicate quarterly points per year. Full
# 2000-2025 coverage for the 20 metros, from three concatenated HMDA sources
# (2000-2006 ICPSR archive, 2007-2017 CFPB historic portal, 2018-2025 CFPB
# loan-level API), all filtered to the same home-purchase/owner-occupied
# universe -- see data_construct_Housing_Panel_Data.py's docstring. The
# "20-metro avg" excludes the cbsa=0 US-aggregate row (never pulled from
# HMDA) and is shown two ways: weighted (sum of denials / sum of applications
# across metros -- the correct way to get a true pooled rate) and unweighted
# (simple mean of each metro's own rate, treating all 20 metros equally
# regardless of size).

_hmda_annual = pd.read_csv(os.path.join(SCRIPT_DIR, "data", "US_housing_panel_data.csv"),
                            parse_dates=["date"])

_ny_hmda = _hmda_annual[_hmda_annual["cbsa"] == NY_CBSA].sort_values("date")

_metros_hmda = _hmda_annual[_hmda_annual["cbsa"] != 0].copy()   # exclude US-aggregate row (no HMDA pulled for it)
_metros_hmda["denials"] = _metros_hmda["applications"] - _metros_hmda["originations"]

_agg = _metros_hmda.groupby(_metros_hmda["date"].dt.year).agg(
    denials=("denials", "sum"),
    applications=("applications", "sum"),
    denial_rate_unw=("denial_rate", "mean"),
).reset_index().rename(columns={"date": "year"})
_agg["denial_rate_w"] = np.where(_agg["applications"] > 0, _agg["denials"] / _agg["applications"], np.nan)
_agg["date"] = pd.to_datetime(_agg["year"].astype(str) + "-07-01")

print(f"\n{SEP}")
print("HMDA DENIAL RATE -- NY Metro vs. 20-Metro Average (2000-2025)")
print(SEP)
print(f"{'Year':<6} {'NY':>8}  {'20-metro (wtd)':>15}  {'20-metro (unwtd)':>17}")
print(SEP2)
_ny_by_year = _ny_hmda.set_index(_ny_hmda["date"].dt.year)["denial_rate"]
for _, r in _agg.iterrows():
    _ny_val = _ny_by_year.get(r["year"])
    _ny_str  = f"{_ny_val*100:.1f}%"            if pd.notna(_ny_val)              else "n/a"
    _w_str   = f"{r['denial_rate_w']*100:.1f}%"   if pd.notna(r["denial_rate_w"])   else "n/a"
    _unw_str = f"{r['denial_rate_unw']*100:.1f}%" if pd.notna(r["denial_rate_unw"]) else "n/a"
    print(f"{int(r['year']):<6} {_ny_str:>8}  {_w_str:>15}  {_unw_str:>17}")

fig_dr, ax_dr = plt.subplots(figsize=(14, 6))
ax_dr.plot(_ny_hmda["date"], _ny_hmda["denial_rate"] * 100,
           color="#1976D2", lw=2.2, marker="o", ms=4, label="NY Metro")
ax_dr.plot(_agg["date"], _agg["denial_rate_w"] * 100,
           color="#333333", lw=2.0, ls="-", marker="s", ms=4, label="20-metro avg (weighted)")
ax_dr.plot(_agg["date"], _agg["denial_rate_unw"] * 100,
           color="#333333", lw=1.4, ls="--", marker="^", ms=4, label="20-metro avg (unweighted)")

dr_min = min(_ny_hmda["denial_rate"].min(), _agg["denial_rate_w"].min(), _agg["denial_rate_unw"].min()) * 100
dr_max = max(_ny_hmda["denial_rate"].max(), _agg["denial_rate_w"].max(), _agg["denial_rate_unw"].max()) * 100
dr_range = dr_max - dr_min
ax_dr.set_ylim(dr_min - dr_range * 0.1, dr_max + dr_range * 0.15)

ax_dr.set_xlim(pd.Timestamp("1999-06-01"), pd.Timestamp("2026-06-01"))
ax_dr.set_title(
    "Mortgage Denial Rate Over Time — NY Metro vs. 20-Metro Average\n"
    "denial_rate = denials / (originations + denials), home-purchase, owner-occupied loans",
    fontsize=12, fontweight="bold",
)
ax_dr.set_ylabel("Denial rate (%)")
ax_dr.yaxis.set_major_formatter(mticker.PercentFormatter(decimals=0))
ax_dr.legend(fontsize=9, loc="upper right")

dr_out = os.path.join(RESULTS_DIR, "housing_analysis_denial_rate.png")
fig_dr.savefig(dr_out, dpi=150, bbox_inches="tight")
print(f"\nDenial-rate chart saved -> {dr_out}")

# ── Full-period regression console output ─────────────────────────────────────

print(f"\n{SEP}")
print("FULL ANALYSIS PERIOD  (2001Q1 - 2025Q4)")
print("Level model:  log(hpi) ~ log(pop) + log(hhi) + log(rcc)")
print(SEP)
print(f"  R2={full_lv.rsquared:.4f}   Adj.R2={full_lv.rsquared_adj:.4f}   N={int(full_lv.nobs)}")
print(f"  beta(pop) = {full_lv.params['log_pop']:+.4f}   t={full_lv.tvalues['log_pop']:+.2f} {stars(full_lv.pvalues['log_pop'])}")
print(f"  beta(hhi) = {full_lv.params['log_hhi']:+.4f}   t={full_lv.tvalues['log_hhi']:+.2f} {stars(full_lv.pvalues['log_hhi'])}")
print(f"  beta(rcc) = {full_lv.params['log_rcc']:+.4f}   t={full_lv.tvalues['log_rcc']:+.2f} {stars(full_lv.pvalues['log_rcc'])}")
if full_yoy:
    print(f"\nYoY model:  D4.log(hpi) ~ D4.log(pop) + D4.log(hhi) + D4.log(rcc)")
    print(f"  R2={full_yoy.rsquared:.4f}   N={int(full_yoy.nobs)}")
    print(f"  beta(D.pop) = {full_yoy.params.get('Dlog_pop',np.nan):+.4f}   t={full_yoy.tvalues.get('Dlog_pop',np.nan):+.2f} {stars(full_yoy.pvalues.get('Dlog_pop',1))}")
    print(f"  beta(D.hhi) = {full_yoy.params.get('Dlog_hhi',np.nan):+.4f}   t={full_yoy.tvalues.get('Dlog_hhi',np.nan):+.2f} {stars(full_yoy.pvalues.get('Dlog_hhi',1))}")
    print(f"  beta(D.rcc) = {full_yoy.params.get('Dlog_rcc',np.nan):+.4f}   t={full_yoy.tvalues.get('Dlog_rcc',np.nan):+.2f} {stars(full_yoy.pvalues.get('Dlog_rcc',1))}")

print(f"\n{SEP}")
print("PER-PERIOD -- Level model:  log(hpi) ~ log(pop) + log(hhi) + log(rcc)")
print(SEP)
print(f"{'Per':<4} {'Label':<24} {'N':>4}  {'R2':>6}  {'AdjR2':>6}  {'b(pop)':>8}  {'t':>6}  {'b(hhi)':>8}  {'t':>6}  {'b(rcc)':>8}  {'t':>6}")
print(SEP2)
for r in results:
    print(
        f"{r['pid']:<4} {r['label']:<24} {r['n']:>4}  "
        f"{r['r2_lv']:>6.4f}  {r['adj_r2_lv']:>6.4f}  "
        f"{r['beta_pop']:>+8.3f}{stars(r['p_pop'])}  {r['t_pop']:>+6.2f}  "
        f"{r['beta_hhi']:>+8.3f}{stars(r['p_hhi'])}  {r['t_hhi']:>+6.2f}  "
        f"{r['beta_rcc']:>+8.3f}{stars(r['p_rcc'])}  {r['t_rcc']:>+6.2f}"
    )
print("  Significance: *** p<0.01  ** p<0.05  * p<0.1")

print(f"\n{SEP}")
print("PER-PERIOD -- Standardized betas (z-scored predictors within each period)")
print("  All predictors rescaled to mean=0, std=1 before regression.")
print("  Coefficients are directly comparable: larger absolute value = stronger influence.")
print(SEP)
print(f"{'Per':<4} {'Label':<24}  {'std.beta(pop)':>13}  {'std.beta(hhi)':>13}  {'std.beta(rcc)':>13}  {'Dominant driver':>16}")
print(SEP2)
for r in results:
    sp = r["sb_pop"]
    sh = r["sb_hhi"]
    sr = r["sb_rcc"]
    vals = {k: v for k, v in [("population", sp), ("income", sh), ("const.cost", sr)]
            if not np.isnan(v)}
    dominant = max(vals, key=lambda k: abs(vals[k])) if vals else "n/a"
    sp_s = f"{sp:>+13.4f}" if not np.isnan(sp) else "          n/a"
    sh_s = f"{sh:>+13.4f}" if not np.isnan(sh) else "          n/a"
    sr_s = f"{sr:>+13.4f}" if not np.isnan(sr) else "          n/a"
    print(f"{r['pid']:<4} {r['label']:<24}  {sp_s}  {sh_s}  {sr_s}  {dominant:>16}")
print("  Interpret: a 1-std-dev rise in predictor is associated with std.beta-unit change in log(hpi).")

print(f"\n{SEP}")
print("PER-PERIOD -- YoY model:  D4.log(hpi) ~ D4.log(pop) + D4.log(hhi) + D4.log(rcc)")
print(SEP)
print(f"{'Per':<4} {'Label':<24} {'R2':>6}  {'b(D.pop)':>9}  {'t':>6}  {'b(D.hhi)':>9}  {'t':>6}  {'b(D.rcc)':>9}  {'t':>6}")
print(SEP2)
for r in results:
    bp_s = f"{r['bp_yoy']:>+9.3f}" if not np.isnan(r['bp_yoy']) else "      n/a"
    bh_s = f"{r['bh_yoy']:>+9.3f}" if not np.isnan(r['bh_yoy']) else "      n/a"
    br_s = f"{r['br_yoy']:>+9.3f}" if not np.isnan(r['br_yoy']) else "      n/a"
    r2_s = f"{r['r2_yoy']:>6.4f}"  if not np.isnan(r['r2_yoy']) else "   n/a"
    t_br = r['t_br_yoy'] if not np.isnan(r.get('t_br_yoy', np.nan)) else float('nan')
    print(f"{r['pid']:<4} {r['label']:<24} {r2_s}  {bp_s}  {r['t_bp_yoy']:>+6.2f}  {bh_s}  {r['t_bh_yoy']:>+6.2f}  {br_s}  {t_br:>+6.2f}")

print(f"\n{SEP}")
print("ATTRIBUTION -- How much of the period's hpi price change is accounted for by each driver?")
print("  (log-point contributions; multiply by 100 for approximate % change)")
print(SEP)
print(f"{'Per':<4} {'Label':<24} {'hpi chg%':>9}  {'Pop':>8}  {'Income':>8}  {'Const.Cost':>11}  {'Other':>8}  {'Pop%':>7}  {'Inc%':>7}  {'RCC%':>7}")
print(SEP2)
for r in results:
    zhvi_pct  = r['d_hpi']    * 100
    pop_pct   = r['attr_pop']  * 100
    hhi_pct   = r['attr_hhi']  * 100
    rcc_pct   = r['attr_rcc']  * 100
    other_pct = r['attr_other'] * 100
    pop_share = pop_pct / zhvi_pct * 100 if zhvi_pct != 0 else np.nan
    hhi_share = hhi_pct / zhvi_pct * 100 if zhvi_pct != 0 else np.nan
    rcc_share = rcc_pct / zhvi_pct * 100 if zhvi_pct != 0 else np.nan
    print(
        f"{r['pid']:<4} {r['label']:<24} {zhvi_pct:>+7.1f}%"
        f"  {pop_pct:>+7.1f}%  {hhi_pct:>+7.1f}%  {rcc_pct:>+10.1f}%  {other_pct:>+7.1f}%"
        f"  {pop_share:>6.1f}%  {hhi_share:>6.1f}%  {rcc_share:>6.1f}%"
    )
print("  'Other' = regression residual (forces not captured by the three predictors).")

print(f"\n{SEP}")
print("RCC SENSITIVITY BY PERIOD — Is hpi growth sensitive to construction cost changes?")
print("  Level: beta(rcc) from log(hpi) ~ log(pop)+log(hhi)+log(rcc)")
print("  YoY:   beta(D.rcc) from D4.log(hpi) ~ D4.log(pop)+D4.log(hhi)+D4.log(rcc)")
print(SEP)
print(f"{'Per':<4} {'Label':<24}  {'Lv: b(rcc)':>11}  {'t':>6}  {'sig':>4}  {'Lv: std.b':>10}  {'YoY: b(rcc)':>12}  {'t':>6}  {'sig':>4}  {'Verdict':>24}")
print(SEP2)
for r in results:
    br    = r['beta_rcc']
    tr    = r['t_rcc']
    pr    = r['p_rcc']
    sbr   = r['sb_rcc']
    br_y  = r['br_yoy']
    tr_y  = r['t_br_yoy']
    pr_y  = r.get('p_rcc', np.nan)   # use level p as proxy if yoy missing
    pr_y_val = 2 * (1 - stats.t.cdf(abs(tr_y), df=max(r['n'] - 4, 1))) if not np.isnan(tr_y) else np.nan

    if pr < 0.01:
        verdict = "Sensitive (lv ***)"
    elif pr < 0.05:
        verdict = "Sensitive (lv **)"
    elif pr < 0.1:
        verdict = "Marginal  (lv *)"
    elif not np.isnan(pr_y_val) and pr_y_val < 0.05:
        verdict = "Sensitive (yoy **)"
    else:
        verdict = "Not significant"

    br_s  = f"{br:>+11.4f}"  if not np.isnan(br)  else "        n/a"
    sbr_s = f"{sbr:>+10.4f}" if not np.isnan(sbr) else "       n/a"
    bry_s = f"{br_y:>+12.4f}" if not np.isnan(br_y) else "         n/a"
    try_s = f"{tr_y:>+6.2f}"  if not np.isnan(tr_y) else "   n/a"
    print(
        f"{r['pid']:<4} {r['label']:<24}  {br_s}  {tr:>+6.2f}  {stars(pr):>4}  "
        f"{sbr_s}  {bry_s}  {try_s}  {stars(pr_y_val):>4}  {verdict:>24}"
    )

# ── Charts ────────────────────────────────────────────────────────────────────

dollar_fmt = mticker.FuncFormatter(lambda x, _: f"${x:,.0f}")

fig = plt.figure(figsize=(15, 24))
gs = GridSpec(5, 2, figure=fig, hspace=0.55, wspace=0.32)

# ── Panel 1: hpi time series with period shading (full width) ───────────────
ax1 = fig.add_subplot(gs[0, :])
plot_df = df.dropna(subset=["hp"])
ax1.plot(plot_df["date"], plot_df["hp"], color="black", lw=1.5, zorder=5)

ymin, ymax = plot_df["hp"].min(), plot_df["hp"].max()
yrange = ymax - ymin

for pid, p in PERIODS.items():
    s, e = period_bounds(p)
    ax1.axvspan(s, e, alpha=0.18, color=COLORS[pid])
    mid = s + (e - s) / 2
    ax1.text(mid, ymax + yrange * 0.03, pid,
             ha="center", va="bottom", fontsize=10, fontweight="bold", color=COLORS[pid])

ax1.set_ylim(ymin - yrange * 0.05, ymax + yrange * 0.12)
ax1.set_title("New York Metro — hpi with Historical Periods", fontsize=12, fontweight="bold")
ax1.set_ylabel("hpi ($)")
ax1.yaxis.set_major_formatter(dollar_fmt)
patches = [mpatches.Patch(color=COLORS[pid], alpha=0.5,
           label=f"{pid}: {PERIODS[pid]['label']}") for pid in PERIODS]
ax1.legend(handles=patches, fontsize=8, ncol=3, loc="upper left")

# ── Panel 2: R² comparison (level vs YoY) ────────────────────────────────────
ax2 = fig.add_subplot(gs[1, 0])
pids   = [r["pid"]    for r in results]
r2_lv  = [r["r2_lv"]  for r in results]
r2_yoy = [r["r2_yoy"] for r in results]
x = np.arange(len(pids))
w = 0.35
b1 = ax2.bar(x - w/2, r2_lv,  w, color=[COLORS[p] for p in pids], alpha=0.85, label="Level model")
b2 = ax2.bar(x + w/2, r2_yoy, w, color=[COLORS[p] for p in pids], alpha=0.45, hatch="//", label="YoY model")
ax2.set_xticks(x)
ax2.set_xticklabels([f"{r['pid']}\n{r['label'][:10]}" for r in results], fontsize=8)
ax2.set_ylabel("R²")
ax2.set_ylim(0, 1.15)
ax2.set_title("R²: Variation in hpi Explained\nby Population + Income", fontsize=10)
ax2.legend(fontsize=8)
for bar in b1:
    ax2.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.02,
             f"{bar.get_height():.2f}", ha="center", va="bottom", fontsize=8)
for bar in b2:
    h = bar.get_height()
    if not np.isnan(h):
        ax2.text(bar.get_x() + bar.get_width() / 2, h + 0.02,
                 f"{h:.2f}", ha="center", va="bottom", fontsize=8)

# ── Panel 3: Raw elasticities across periods ──────────────────────────────────
ax3 = fig.add_subplot(gs[1, 1])
bp_vals = [r["beta_pop"] for r in results]
bh_vals = [r["beta_hhi"] for r in results]
ax3.plot(pids, bp_vals, "o-", color="steelblue",  lw=2, ms=9, label="beta(population)")
ax3.plot(pids, bh_vals, "s-", color="darkorange", lw=2, ms=9, label="beta(income)")
ax3.axhline(0, color="grey", lw=0.8, ls="--")
for pid, bp, bh in zip(pids, bp_vals, bh_vals):
    ax3.annotate(f"{bp:+.2f}", (pid, bp), textcoords="offset points",
                 xytext=(0, 8), ha="center", fontsize=7.5, color="steelblue")
    ax3.annotate(f"{bh:+.2f}", (pid, bh), textcoords="offset points",
                 xytext=(0, -13), ha="center", fontsize=7.5, color="darkorange")
ax3.set_title("Raw Elasticities per Period\n(% hpi per 1% change in predictor)", fontsize=10)
ax3.set_ylabel("Elasticity (log-log)")
ax3.set_xlabel("Period")
ax3.legend(fontsize=9)

# ── Panel 3b: Standardized betas (3 predictors) ──────────────────────────────
ax3b = fig.add_subplot(gs[2, 1])
sb_pop = [r["sb_pop"] for r in results]
sb_hhi = [r["sb_hhi"] for r in results]
sb_rcc = [r["sb_rcc"] for r in results]
x_std  = np.arange(len(pids))
w_std  = 0.25
ax3b.bar(x_std - w_std, sb_pop, w_std, color="steelblue",  alpha=0.85, label="population")
ax3b.bar(x_std,          sb_hhi, w_std, color="darkorange", alpha=0.85, label="income")
ax3b.bar(x_std + w_std, sb_rcc, w_std, color="#8B4513",    alpha=0.85, label="const. cost")
ax3b.axhline(0, color="black", lw=0.8)
ax3b.set_xticks(x_std)
ax3b.set_xticklabels([f"{r['pid']}\n{r['label'][:10]}" for r in results], fontsize=8)
ax3b.set_ylabel("Standardized beta")
ax3b.set_title("Standardized Betas per Period\n(predictors z-scored — magnitudes comparable)", fontsize=10)
ax3b.legend(fontsize=8)
for i, (sp, sh, sr) in enumerate(zip(sb_pop, sb_hhi, sb_rcc)):
    for val, offset, col in [(sp, -w_std, "steelblue"), (sh, 0, "darkorange"), (sr, w_std, "#8B4513")]:
        if not np.isnan(val):
            ax3b.text(x_std[i] + offset, val + (0.02 if val >= 0 else -0.06),
                      f"{val:+.2f}", ha="center", fontsize=6.5, color=col)

# ── Panel 4: Attribution stacked bar (4 components) ──────────────────────────
ax4 = fig.add_subplot(gs[2, 0])
attr_pop   = [r["attr_pop"]   * 100 for r in results]
attr_hhi   = [r["attr_hhi"]   * 100 for r in results]
attr_rcc   = [r["attr_rcc"]   * 100 for r in results]
attr_other = [r["attr_other"] * 100 for r in results]
x = np.arange(len(pids))

def _stack_bars(ax, x, series_list, colors, labels):
    """Stack bars correctly even when values are negative."""
    pos_bot = np.zeros(len(x))
    neg_bot = np.zeros(len(x))
    for vals, color, label in zip(series_list, colors, labels):
        vals = np.array(vals, dtype=float)
        pos = np.where(vals >= 0, vals, 0)
        neg = np.where(vals <  0, vals, 0)
        ax.bar(x, pos, bottom=pos_bot, color=color, alpha=0.85, label=label)
        ax.bar(x, neg, bottom=neg_bot, color=color, alpha=0.85)
        pos_bot += pos
        neg_bot += neg

_stack_bars(ax4, x,
            [attr_pop, attr_hhi, attr_rcc, attr_other],
            ["steelblue", "darkorange", "#8B4513", "grey"],
            ["Population", "Income", "Const. Cost", "Other / residual"])
ax4.axhline(0, color="black", lw=0.8)
ax4.set_xticks(x)
ax4.set_xticklabels([f"{r['pid']}\n{r['label'][:10]}" for r in results], fontsize=8)
ax4.set_ylabel("Contribution (log-pts × 100 ≈ %)")
ax4.set_title("Attribution: What Drove hpi\nChange Each Period?", fontsize=10)
ax4.legend(fontsize=8)

# ── Panel 5: YoY hpi vs YoY income time series ──────────────────────────────
ax5 = fig.add_subplot(gs[2, 1])
yoy_df = df.dropna(subset=["Dlog_hpi", "Dlog_hhi"])
ax5.plot(yoy_df["date"], yoy_df["Dlog_hpi"] * 100, color="black",     lw=1.3, label="hpi YoY %")
ax5.plot(yoy_df["date"], yoy_df["Dlog_hhi"]  * 100, color="darkorange", lw=1.1, ls="--", label="Income YoY %")
ax5.plot(yoy_df["date"], yoy_df["Dlog_pop"]  * 100, color="steelblue",  lw=1.1, ls=":",  label="Population YoY %")
ax5.axhline(0, color="grey", lw=0.7)
for pid, p in PERIODS.items():
    s, e = period_bounds(p)
    ax5.axvspan(s, e, alpha=0.1, color=COLORS[pid])
ax5.set_title("Year-over-Year % Changes\nhpi vs Income vs Population", fontsize=10)
ax5.set_ylabel("YoY % change")
ax5.legend(fontsize=8)

# ── Panels 6–11: Actual vs Fitted per period ──────────────────────────────────
period_axes_positions = [(3, 0), (3, 1), (4, 0), (4, 1)]
# We have 6 periods but 4 slots in remaining rows — split across two rows of 3
# Rebuild layout: use an extra gs row
# Actual layout: 5 rows × 2 cols; periods go rows 3–4 (4 panels) + overflow
# Rearrange: put 3 periods per row across rows 3 and 4 (each 2 cols), so we need
# to reassign gs. Simplest: limit to 4 period subplots and pick the 4 most interesting.
# Better: give each pair its own row. 6 periods = 3 rows of 2 — rows 3, 4 already in
# the 5-row gs. We need one more row. Reconstruct the figure with 6 rows.
plt.close()

fig = plt.figure(figsize=(15, 28))
gs = GridSpec(6, 2, figure=fig, hspace=0.55, wspace=0.32)

# Recreate panels 1–5 in new figure
ax1 = fig.add_subplot(gs[0, :])
ax1.plot(plot_df["date"], plot_df["hp"], color="black", lw=1.5, zorder=5)
for pid, p in PERIODS.items():
    s, e = period_bounds(p)
    ax1.axvspan(s, e, alpha=0.18, color=COLORS[pid])
    mid = s + (e - s) / 2
    ax1.text(mid, ymax + yrange * 0.03, pid,
             ha="center", va="bottom", fontsize=10, fontweight="bold", color=COLORS[pid])
ax1.set_ylim(ymin - yrange * 0.05, ymax + yrange * 0.12)
ax1.set_title("New York Metro — hpi with Historical Periods", fontsize=12, fontweight="bold")
ax1.set_ylabel("hpi ($)")
ax1.yaxis.set_major_formatter(dollar_fmt)
ax1.legend(handles=patches, fontsize=8, ncol=3, loc="upper left")

ax2 = fig.add_subplot(gs[1, 0])
b1 = ax2.bar(x - w/2, r2_lv,  w, color=[COLORS[p] for p in pids], alpha=0.85, label="Level model")
b2 = ax2.bar(x + w/2, r2_yoy, w, color=[COLORS[p] for p in pids], alpha=0.45, hatch="//", label="YoY model")
ax2.set_xticks(x)
ax2.set_xticklabels([f"{r['pid']}\n{r['label'][:10]}" for r in results], fontsize=8)
ax2.set_ylabel("R²")
ax2.set_ylim(0, 1.15)
ax2.set_title("R²: Variation in hpi Explained\nby Pop + Income + Const. Cost", fontsize=10)
ax2.legend(fontsize=8)
for bar in b1:
    ax2.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.02,
             f"{bar.get_height():.2f}", ha="center", va="bottom", fontsize=8)
for bar in b2:
    h = bar.get_height()
    if not np.isnan(h):
        ax2.text(bar.get_x() + bar.get_width() / 2, h + 0.02,
                 f"{h:.2f}", ha="center", va="bottom", fontsize=8)

ax3 = fig.add_subplot(gs[1, 1])
br_vals = [r["beta_rcc"] for r in results]
ax3.plot(pids, bp_vals, "o-", color="steelblue",  lw=2, ms=9, label="b(population)")
ax3.plot(pids, bh_vals, "s-", color="darkorange", lw=2, ms=9, label="b(income)")
ax3.plot(pids, br_vals, "^-", color="#8B4513",    lw=2, ms=9, label="b(const. cost)")
ax3.axhline(0, color="grey", lw=0.8, ls="--")
for pid, bp, bh, br in zip(pids, bp_vals, bh_vals, br_vals):
    ax3.annotate(f"{bp:+.2f}", (pid, bp), textcoords="offset points",
                 xytext=(0, 8), ha="center", fontsize=7, color="steelblue")
    ax3.annotate(f"{bh:+.2f}", (pid, bh), textcoords="offset points",
                 xytext=(0, -13), ha="center", fontsize=7, color="darkorange")
    ax3.annotate(f"{br:+.2f}", (pid, br), textcoords="offset points",
                 xytext=(8, 0), ha="left", fontsize=7, color="#8B4513")
ax3.set_title("Elasticities per Period\n(% hpi change per 1% change in predictor)", fontsize=10)
ax3.set_ylabel("Elasticity (log-log)")
ax3.set_xlabel("Period")
ax3.legend(fontsize=8)

ax4 = fig.add_subplot(gs[2, 0])
_stack_bars(ax4, x,
            [attr_pop, attr_hhi, attr_rcc, attr_other],
            ["steelblue", "darkorange", "#8B4513", "grey"],
            ["Population", "Income", "Const. Cost", "Other / residual"])
ax4.axhline(0, color="black", lw=0.8)
ax4.set_xticks(x)
ax4.set_xticklabels([f"{r['pid']}\n{r['label'][:10]}" for r in results], fontsize=8)
ax4.set_ylabel("Contribution (log-pts × 100 ≈ %)")
ax4.set_title("Attribution: What Drove hpi\nChange Each Period?", fontsize=10)
ax4.legend(fontsize=8)

ax5 = fig.add_subplot(gs[2, 1])
ax5.plot(yoy_df["date"], yoy_df["Dlog_hpi"] * 100, color="black",     lw=1.3, label="hpi YoY %")
ax5.plot(yoy_df["date"], yoy_df["Dlog_hhi"]  * 100, color="darkorange", lw=1.1, ls="--", label="Income YoY %")
ax5.plot(yoy_df["date"], yoy_df["Dlog_pop"]  * 100, color="steelblue",  lw=1.1, ls=":",  label="Population YoY %")
ax5.axhline(0, color="grey", lw=0.7)
for pid, p in PERIODS.items():
    s, e = period_bounds(p)
    ax5.axvspan(s, e, alpha=0.1, color=COLORS[pid])
ax5.set_title("Year-over-Year % Changes\nhpi vs Income vs Population", fontsize=10)
ax5.set_ylabel("YoY % change")
ax5.legend(fontsize=8)

# Actual vs Fitted for each of the 6 periods
for i, r in enumerate(results):
    row = 3 + i // 2
    col = i % 2
    ax = fig.add_subplot(gs[row, col])
    sub    = r["_clean"]
    fitted = r["_model_lv"].fittedvalues
    ax.plot(sub["date"].values, np.exp(sub["log_hpi"].values),
            color="black", lw=1.3, label="Actual")
    ax.plot(sub["date"].values, np.exp(fitted.values),
            color=COLORS[r["pid"]], lw=2.0, ls="--", label="Fitted")
    ax.set_title(
        f"Period {r['pid']}: {r['label']}\n"
        f"R²={r['r2_lv']:.3f}  b(pop)={r['beta_pop']:+.2f}  b(hhi)={r['beta_hhi']:+.2f}  b(rcc)={r['beta_rcc']:+.2f}{stars(r['p_rcc'])}",
        fontsize=8
    )
    ax.set_ylabel("hpi ($)")
    ax.yaxis.set_major_formatter(dollar_fmt)
    ax.tick_params(axis="x", labelrotation=25, labelsize=7)
    ax.legend(fontsize=7)

fig.suptitle(
    "New York Metro — Housing Price Analysis\n"
    "Impact of Population, Household Income & Construction Cost on hpi",
    fontsize=14, fontweight="bold", y=0.995
)

out_path = os.path.join(RESULTS_DIR, "housing_analysis.png")
plt.savefig(out_path, dpi=150, bbox_inches="tight")
print(f"\nChart saved -> {out_path}")

# ── Construction-cost lag analysis ────────────────────────────────────────────
#
# Three diagnostics to identify the RCC → hpi transmission lag:
#   1. CCF  — raw cross-correlation at each horizon (visual starting point)
#   2. AIC/BIC sweep — single-lag OLS, best fit criterion picks k*
#   3. PDL  — degree-2 Almon polynomial over lags 0-4 quarters, recovers the
#             full transmission curve without multicollinearity from stacked
#             lags
#
# All regressions are full-period (2001Q1–2025Q4) to maximise power.
# Apply the chosen k* as a fixed single lag in the per-period models.

MAX_LAG = 6    # quarters — covers 0 to 1.5 years (~ the old 18-month window)
K_PDL   = 5    # PDL window: lags 0–4 quarters (~ the old 0–12 month window)
D_PDL   = 2    # polynomial degree

# 1. Cross-correlation: corr(D4 log RCC_t,  D4 log hpi_{t+k})
#    Positive k → RCC leads hpi by k quarters (what we expect)
rcc_both = df.dropna(subset=["Dlog_hpi", "Dlog_rcc"])
n_ccf    = len(rcc_both)
ci_ccf   = 1.96 / np.sqrt(n_ccf)
cc = np.array([
    rcc_both["Dlog_rcc"].corr(rcc_both["Dlog_hpi"].shift(-k))
    for k in range(MAX_LAG + 1)
])

# 2. Single-lag AIC/BIC sweep — YoY (differenced) model on full sample
#    Using D4 log(RCC).shift(k) avoids shared-trend confounding that distorts
#    lag selection in the log-level spec.
full_sw   = df[df["period"].notna()].copy()
lag_sweep = []
for k in range(MAX_LAG + 1):
    full_sw["_dlag"] = full_sw["Dlog_rcc"].shift(k)
    sub = full_sw.dropna(subset=["Dlog_hpi", "Dlog_pop", "Dlog_hhi", "_dlag"])
    X   = sm.add_constant(sub[["Dlog_pop", "Dlog_hhi", "_dlag"]])
    m   = sm.OLS(sub["Dlog_hpi"], X).fit()
    lag_sweep.append({
        "k": k, "aic": m.aic, "bic": m.bic,
        "beta": m.params["_dlag"], "t": m.tvalues["_dlag"],
        "p": m.pvalues["_dlag"],   "r2": m.rsquared,
    })

k_aic = min(lag_sweep, key=lambda r: r["aic"])["k"]
k_bic = min(lag_sweep, key=lambda r: r["bic"])["k"]

# 3. Polynomial distributed lag — YoY model (degree-2 Almon, lags 0–K_PDL-1)
lags_arr = np.arange(K_PDL)
Z_almon  = np.column_stack([lags_arr**d for d in range(D_PDL + 1)])

pdl_df = df[df["period"].notna()].copy()
for k in range(K_PDL):
    pdl_df[f"_rl{k}"] = pdl_df["Dlog_rcc"].shift(k)

pdl_sub = pdl_df.dropna(
    subset=[f"_rl{k}" for k in range(K_PDL)] + ["Dlog_hpi", "Dlog_pop", "Dlog_hhi"]
).copy()

X_rcc   = pdl_sub[[f"_rl{k}" for k in range(K_PDL)]].values
X_almon = X_rcc @ Z_almon
a_cols  = [f"_al{d}" for d in range(D_PDL + 1)]
for d, col in enumerate(a_cols):
    pdl_sub[col] = X_almon[:, d]

X_pdl       = sm.add_constant(pdl_sub[["Dlog_pop", "Dlog_hhi"] + a_cols])
m_pdl       = sm.OLS(pdl_sub["Dlog_hpi"], X_pdl).fit()
theta       = np.array([m_pdl.params[c] for c in a_cols])
lag_profile = Z_almon @ theta   # implied beta for each lag 0..K_PDL-1

# ── Console: lag sweep table ──────────────────────────────────────────────────

print(f"\n{SEP}")
print("CONSTRUCTION COST LAG ANALYSIS  (PPI Residential Construction Goods)")
print("  YoY model: D4.log(hpi) ~ D4.log(pop) + D4.log(hhi) + D4.log(RCC)[t-k]")
print(f"  Full analysis period; single-lag spec swept k = 0..{MAX_LAG} quarters")
print(SEP)
print(f"  {'k':>3}  {'CCF':>7}  {'AIC':>10}  {'BIC':>10}  {'b(RCC)':>8}  {'t':>6}  {'':>4}  {'R2':>6}")
print(SEP2)
for i, r in enumerate(lag_sweep):
    flags = ("<- AIC " if r["k"] == k_aic else "") + ("<- BIC" if r["k"] == k_bic else "")
    print(
        f"  {r['k']:>3}  {cc[i]:>+7.4f}  {r['aic']:>10.1f}  {r['bic']:>10.1f}"
        f"  {r['beta']:>+8.4f}  {r['t']:>+6.2f}  {stars(r['p']):>4}  {r['r2']:>6.4f}"
        + (f"   {flags.strip()}" if flags.strip() else "")
    )
print(f"\n  Best lag by AIC: {k_aic} quarters   Best lag by BIC: {k_bic} quarters")
print(f"  CCF 95% CI: +/-{ci_ccf:.4f}  (n={n_ccf})")
print(f"\n  Polynomial DL (degree {D_PDL}, lags 0-{K_PDL-1}):  "
      f"AIC={m_pdl.aic:.1f}  BIC={m_pdl.bic:.1f}  R2={m_pdl.rsquared:.4f}")
print(f"  Implied lag-k coefficients:")
for k, b in enumerate(lag_profile):
    bar = "#" * max(0, int(abs(b) * 600))
    print(f"    lag {k:>2}: {b:>+8.5f}  {'+'if b >= 0 else '-'}{bar}")

# ── RCC lag diagnostic chart ──────────────────────────────────────────────────

rcc_color = "#8B4513"
fig_rcc   = plt.figure(figsize=(16, 11))
gs_rcc    = GridSpec(2, 3, figure=fig_rcc, hspace=0.52, wspace=0.38)

# — Panel A: indexed time series (full top row) —
ax_a = fig_rcc.add_subplot(gs_rcc[0, :])

plot_rcc  = df.dropna(subset=["PPI_ResConst_Goods", "hp"])
base_mask = plot_rcc["date"] == pd.Timestamp("2001-01-01")
base_ppi  = plot_rcc.loc[base_mask, "PPI_ResConst_Goods"].iloc[0]
base_z    = plot_rcc.loc[base_mask, "hp"].iloc[0]

ax_a.plot(plot_rcc["date"], plot_rcc["PPI_ResConst_Goods"] / base_ppi  * 100,
          color=rcc_color, lw=1.6, label="PPI Res. Construction (Jan 2001 = 100)")
ax_a_r = ax_a.twinx()
ax_a_r.plot(plot_rcc["date"], plot_rcc["hp"] / base_z * 100,
            color="black", lw=1.3, ls="--", label="hpi (Jan 2001 = 100)")
for pid, p in PERIODS.items():
    s, e = period_bounds(p)
    ax_a.axvspan(s, e, alpha=0.1, color=COLORS[pid])
ax_a.set_title("Residential Construction Cost PPI vs hpi — Indexed to Jan 2001 = 100",
               fontsize=10, fontweight="bold")
ax_a.set_ylabel("PPI index (Jan 2001 = 100)", color=rcc_color)
ax_a_r.set_ylabel("hpi index (Jan 2001 = 100)", color="black")
h1, l1 = ax_a.get_legend_handles_labels()
h2, l2 = ax_a_r.get_legend_handles_labels()
ax_a.legend(h1 + h2, l1 + l2, fontsize=8, loc="upper left")

# — Panel B: CCF —
ax_b    = fig_rcc.add_subplot(gs_rcc[1, 0])
lags_x  = np.arange(MAX_LAG + 1)
bar_col = [rcc_color if abs(c) > ci_ccf else "lightgrey" for c in cc]
ax_b.bar(lags_x, cc, color=bar_col, edgecolor="white", linewidth=0.5)
ax_b.axhline( ci_ccf, color="navy", lw=1.1, ls="--", label=f"95% CI (±{ci_ccf:.3f})")
ax_b.axhline(-ci_ccf, color="navy", lw=1.1, ls="--")
ax_b.axhline(0,       color="black", lw=0.7)
peak_k = int(np.argmax(cc))
ax_b.annotate(
    f"peak k={peak_k}",
    xy=(peak_k, cc[peak_k]),
    xytext=(min(peak_k + 2, MAX_LAG - 1), cc[peak_k] + 0.04),
    fontsize=7.5, arrowprops=dict(arrowstyle="->", lw=0.8),
)
ax_b.set_xlabel("Lag k (quarters) — RCC leads hpi by k quarters")
ax_b.set_ylabel("Correlation")
ax_b.set_title("Cross-Correlation\nD4 log RCC_t  →  D4 log hpi_{t+k}", fontsize=9)
ax_b.legend(fontsize=7.5)
ax_b.set_xticks(lags_x)

# — Panel C: AIC/BIC vs lag —
ax_c    = fig_rcc.add_subplot(gs_rcc[1, 1])
ks      = [r["k"]   for r in lag_sweep]
aic_arr = [r["aic"] for r in lag_sweep]
bic_arr = [r["bic"] for r in lag_sweep]
ax_c.plot(ks, aic_arr, "o-", color="steelblue",  lw=2, ms=5, label="AIC")
ax_c.plot(ks, bic_arr, "s-", color="darkorange", lw=2, ms=5, label="BIC")
ax_c.axvline(k_aic, color="steelblue",  lw=1.2, ls=":", label=f"AIC min  k={k_aic}")
ax_c.axvline(k_bic, color="darkorange", lw=1.2, ls=":", label=f"BIC min  k={k_bic}")
ax_c.set_xlabel("Lag k (quarters)")
ax_c.set_ylabel("Information criterion")
ax_c.set_title("AIC / BIC by Single Lag\nD4.log(hpi) ~ D4.log(pop) + D4.log(hhi) + D4.log(RCC)[t-k]",
               fontsize=9)
ax_c.legend(fontsize=7.5)
ax_c.set_xticks(ks)

# — Panel D: PDL lag profile —
ax_d     = fig_rcc.add_subplot(gs_rcc[1, 2])
lags_pdl = np.arange(K_PDL)
ax_d.bar(lags_pdl, lag_profile,
         color=[rcc_color if b >= 0 else "tomato" for b in lag_profile],
         alpha=0.85, edgecolor="white")
ax_d.axhline(0, color="black", lw=0.7)
ax_d.set_xlabel("Lag k (quarters)")
ax_d.set_ylabel("Implied β (log-log)")
ax_d.set_title(
    f"PDL Transmission Profile\n(degree-{D_PDL} Almon polynomial, lags 0–{K_PDL - 1})",
    fontsize=9,
)
ax_d.set_xticks(lags_pdl)
for k, b in enumerate(lag_profile):
    offset = 0.0005 if b >= 0 else -0.001
    va     = "bottom" if b >= 0 else "top"
    ax_d.text(k, b + offset, f"{b:+.3f}", ha="center", va=va, fontsize=6.5, rotation=90)

fig_rcc.suptitle(
    "Residential Construction Cost — Lag Structure Diagnostics\n"
    "PPI Res. Construction Goods  →  NY Metro hpi",
    fontsize=13, fontweight="bold",
)

rcc_out = os.path.join(RESULTS_DIR, "housing_analysis_rcc_lags.png")
fig_rcc.savefig(rcc_out, dpi=150, bbox_inches="tight")
print(f"RCC lag chart saved -> {rcc_out}")

# ── Period Summary Statistics Exhibit ─────────────────────────────────────────
#
# For each period, compute:
#   • Duration (quarters)
#   • Start / end hpi levels
#   • CAGR  — compound annual growth rate using start-to-end prices
#   • Non-overlapping annual returns anchored at period start (same compounding
#     logic as CAGR): each window is 4 quarters; the last window is < 4 quarters
#     and is annualized via (P_end/P_k)^(4/remaining) - 1.
#     Mean / SD / Min / Max of these annual returns are fully consistent with CAGR.
#   • Min / Max hpi level
# Output: console table + housing_analysis_period_stats.png

def nonoverlap_annual_rets(prices):
    """
    Non-overlapping annualized returns, anchored at prices[0].
    Advances in 4-quarter steps; last window annualized for its actual length.
    Returns a numpy array of annualized % returns.
    """
    n = len(prices)
    rets = []
    t = 0
    while t < n - 1:
        next_t = min(t + 4, n - 1)
        quarters = next_t - t
        rets.append(((prices[next_t] / prices[t]) ** (4 / quarters) - 1) * 100)
        t = next_t
    return np.array(rets)

period_stats = []
for pid, p in PERIODS.items():
    sub = df[df["period"] == pid].dropna(subset=["hp"]).copy()
    if len(sub) < 2:
        continue

    hpi_start = sub["hp"].iloc[0]
    hpi_end   = sub["hp"].iloc[-1]
    n_quarters = len(sub)
    cagr       = (hpi_end / hpi_start) ** (4 / n_quarters) - 1

    ann_rets = nonoverlap_annual_rets(sub["hp"].values)

    period_stats.append({
        "pid":        pid,
        "label":      p["label"],
        "start":      p["start"],
        "end":        p["end"],
        "quarters":   n_quarters,
        "n_ann":      len(ann_rets),          # number of annual windows
        "hpi_start": hpi_start,
        "hpi_end":   hpi_end,
        "cagr":       cagr * 100,
        "hpi_min":   sub["hp"].min(),
        "hpi_max":   sub["hp"].max(),
        "ann_mean":   ann_rets.mean()                               if len(ann_rets) else np.nan,
        "ann_sd":     ann_rets.std(ddof=1)                          if len(ann_rets) >= 2 else np.nan,
        "ann_min":    ann_rets.min()                                if len(ann_rets) else np.nan,
        "ann_max":    ann_rets.max()                                if len(ann_rets) else np.nan,
    })

# ── Console table ─────────────────────────────────────────────────────────────

print(f"\n{SEP}")
print("PERIOD SUMMARY STATISTICS — NY Metro hpi")
print("  All growth-rate stats use non-overlapping annual windows anchored at period")
print("  start (same compounding as CAGR): (P_end/P_start)^(4/quarters) - 1 per window.")
print("  Mean Ann% ~= CAGR by construction; SD/Min/Max measure year-to-year variability.")
print(SEP)
hdr = (
    f"{'Per':<4} {'Label':<24} {'Qtr':>3} {'Yrs':>4}  "
    f"{'Start $':>9}  {'End $':>9}  "
    f"{'CAGR%':>7}  "
    f"{'Min $':>9}  {'Max $':>9}  "
    f"{'Mean Ann%':>10}  {'SD Ann%':>8}  {'Min Ann%':>9}  {'Max Ann%':>9}"
)
print(hdr)
print(SEP2)
for s in period_stats:
    print(
        f"{s['pid']:<4} {s['label']:<24} {s['quarters']:>3} {s['n_ann']:>4}  "
        f"{s['hpi_start']:>9,.0f}  {s['hpi_end']:>9,.0f}  "
        f"{s['cagr']:>+7.2f}%  "
        f"{s['hpi_min']:>9,.0f}  {s['hpi_max']:>9,.0f}  "
        f"{s['ann_mean']:>+10.2f}  {s['ann_sd']:>8.2f}  "
        f"{s['ann_min']:>+9.2f}  {s['ann_max']:>+9.2f}"
    )

# ── Summary stats chart ───────────────────────────────────────────────────────

ps_pids   = [s["pid"]   for s in period_stats]
ps_labels = [f"{s['pid']}\n{s['label'][:12]}" for s in period_stats]
ps_colors = [COLORS[s["pid"]] for s in period_stats]
x_ps      = np.arange(len(period_stats))

fig_ps, axes_ps = plt.subplots(2, 2, figsize=(15, 11))
fig_ps.suptitle(
    "NY Metro hpi — Period Summary Statistics\n"
    "Growth rates, volatility, and price ranges across the six historical periods",
    fontsize=13, fontweight="bold",
)

# Panel 1: CAGR
ax_p1 = axes_ps[0, 0]
cagr_vals = [s["cagr"] for s in period_stats]
bars_p1 = ax_p1.bar(x_ps, cagr_vals, color=ps_colors, alpha=0.85, edgecolor="white", linewidth=0.8)
ax_p1.axhline(0, color="black", lw=0.9)
ax_p1.set_xticks(x_ps)
ax_p1.set_xticklabels(ps_labels, fontsize=8)
ax_p1.set_ylabel("Annualized Growth Rate (%)")
ax_p1.set_title("Annualized CAGR per Period\n(compound: start-to-end price)", fontsize=10)
for bar, val in zip(bars_p1, cagr_vals):
    offset = 0.12 if val >= 0 else -0.35
    ax_p1.text(bar.get_x() + bar.get_width() / 2,
               val + offset, f"{val:+.1f}%",
               ha="center", va="bottom" if val >= 0 else "top",
               fontsize=8.5, fontweight="bold")

# Panel 2: Mean Ann% vs CAGR (should be near-identical) + SD
ax_p2 = axes_ps[0, 1]
ann_mean_vals = [s["ann_mean"] for s in period_stats]
ann_sd_vals   = [s["ann_sd"]   for s in period_stats]
w2 = 0.35
ax_p2.bar(x_ps - w2/2, ann_mean_vals, w2, color=ps_colors, alpha=0.85,
          edgecolor="white", linewidth=0.8, label="Mean Ann%")
ax_p2.bar(x_ps + w2/2, ann_sd_vals,   w2, color=ps_colors, alpha=0.45,
          hatch="//", edgecolor="grey",  linewidth=0.8, label="SD of Ann%")
ax_p2.axhline(0, color="black", lw=0.9)
ax_p2.set_xticks(x_ps)
ax_p2.set_xticklabels(ps_labels, fontsize=8)
ax_p2.set_ylabel("Annual % return")
ax_p2.set_title("Mean vs SD of Annual Returns\n(non-overlapping windows; same basis as CAGR)", fontsize=10)
ax_p2.legend(fontsize=8)
for i, (m, s_val) in enumerate(zip(ann_mean_vals, ann_sd_vals)):
    ax_p2.text(x_ps[i] - w2/2, m + (0.1 if m >= 0 else -0.5),
               f"{m:+.1f}", ha="center", fontsize=7, color="black")
    if not np.isnan(s_val):
        ax_p2.text(x_ps[i] + w2/2, s_val + 0.1,
                   f"{s_val:.1f}", ha="center", fontsize=7, color="grey")

# Panel 3: hpi Min/Max range (floating bar)
ax_p3 = axes_ps[1, 0]
for i, s in enumerate(period_stats):
    col = COLORS[s["pid"]]
    # floating bar from min to max
    ax_p3.bar(i, s["hpi_max"] - s["hpi_min"], bottom=s["hpi_min"],
              color=col, alpha=0.55, edgecolor=col, linewidth=1.2)
    # start and end dots
    ax_p3.plot(i, s["hpi_start"], "o", color=col, ms=8, zorder=5, label="_nolegend_")
    ax_p3.plot(i, s["hpi_end"],   "s", color=col, ms=8, zorder=5, markeredgecolor="black",
               markeredgewidth=0.8, label="_nolegend_")
    ax_p3.text(i, s["hpi_max"] + 4000, f"${s['hpi_max']:,.0f}",
               ha="center", va="bottom", fontsize=6.5, color=col)
    ax_p3.text(i, s["hpi_min"] - 6000, f"${s['hpi_min']:,.0f}",
               ha="center", va="top",    fontsize=6.5, color=col)

ax_p3.set_xticks(x_ps)
ax_p3.set_xticklabels(ps_labels, fontsize=8)
ax_p3.yaxis.set_major_formatter(dollar_fmt)
ax_p3.set_ylabel("hpi ($)")
ax_p3.set_title("hpi Price Range per Period\n(bar = min–max range; circle = start, square = end)", fontsize=10)

# Panel 4: Annual return min / max range (floating bar)
ax_p4 = axes_ps[1, 1]
for i, s in enumerate(period_stats):
    col = COLORS[s["pid"]]
    lo, hi = s["ann_min"], s["ann_max"]
    ax_p4.bar(i, hi - lo, bottom=lo, color=col, alpha=0.55, edgecolor=col, linewidth=1.2)
    ax_p4.plot(i, s["ann_mean"], "D", color=col, ms=7, zorder=5,
               markeredgecolor="black", markeredgewidth=0.8)
    ax_p4.text(i, hi + 0.2, f"{hi:+.1f}%", ha="center", va="bottom", fontsize=6.5, color=col)
    ax_p4.text(i, lo - 0.2, f"{lo:+.1f}%", ha="center", va="top",    fontsize=6.5, color=col)

ax_p4.axhline(0, color="black", lw=0.9)
ax_p4.set_xticks(x_ps)
ax_p4.set_xticklabels(ps_labels, fontsize=8)
ax_p4.set_ylabel("Annual % return")
ax_p4.set_title("Annual Return Range per Period\n(non-overlapping windows; bar = min–max; diamond = mean)", fontsize=10)

# Period color legend (shared across panels)
legend_patches = [
    mpatches.Patch(color=COLORS[s["pid"]], alpha=0.7,
                   label=f"{s['pid']}: {s['label']}  ({s['start']} – {s['end']})")
    for s in period_stats
]
fig_ps.legend(handles=legend_patches, fontsize=8, ncol=2,
              loc="lower center", bbox_to_anchor=(0.5, -0.02))

plt.tight_layout(rect=[0, 0.06, 1, 1])

ps_out = os.path.join(RESULTS_DIR, "housing_analysis_period_stats.png")
fig_ps.savefig(ps_out, dpi=150, bbox_inches="tight")
print(f"Period stats chart saved -> {ps_out}")

# ── Growth-rate comparison: hpi vs pop vs hhi vs rcc, by period ──────────────
#
# Same non-overlapping-annual-window methodology as the hpi-only table above
# (nonoverlap_annual_rets), applied independently to each of the four series.
# pop/hhi windows are computed only over the quarters where that series is
# non-null (see the ACS anchor-range note at the top of the file), which can
# be a narrower span than the period's nominal start/end -- the "Date range
# used" column makes that explicit rather than silently averaging over NA.

GROWTH_VARS = [
    ("hp",                 "HPI",          "black"),
    ("pop",                "Population",   "steelblue"),
    ("median_hhi",         "Income",       "darkorange"),
    ("PPI_ResConst_Goods", "Constr. Cost", rcc_color),
]

def variable_period_stats(period_df, col):
    """Non-overlapping annualized growth stats for one variable within one period."""
    s = period_df[["date", col]].dropna(subset=[col]).sort_values("date")
    vals = s[col].values
    if len(vals) < 2:
        return None
    n = len(vals)
    cagr = (vals[-1] / vals[0]) ** (4 / n) - 1
    ann_rets = nonoverlap_annual_rets(vals)
    return {
        "n": n,
        "date_start": s["date"].iloc[0],
        "date_end":   s["date"].iloc[-1],
        "cagr":       cagr * 100,
        "ann_mean":   ann_rets.mean()      if len(ann_rets)     else np.nan,
        "ann_sd":     ann_rets.std(ddof=1) if len(ann_rets) >= 2 else np.nan,
        "ann_min":    ann_rets.min()       if len(ann_rets)     else np.nan,
        "ann_max":    ann_rets.max()       if len(ann_rets)     else np.nan,
    }

growth_stats = []
for pid, p in PERIODS.items():
    period_df = df[df["period"] == pid]
    for col, vlabel, vcolor in GROWTH_VARS:
        st = variable_period_stats(period_df, col)
        if st is None:
            continue
        growth_stats.append({
            "pid": pid, "period_label": p["label"],
            "var": col, "var_label": vlabel, "color": vcolor,
            **st,
        })

print(f"\n{SEP}")
print("GROWTH RATE SUMMARY BY PERIOD -- hpi, Population, Income, Construction Cost")
print("  Same non-overlapping-annual-window method as the hpi CAGR table above,")
print("  applied to each variable independently. 'Date range used' may be narrower")
print("  than the period's nominal span where pop/hhi are NA (see note at top of file).")
print(SEP)
hdr3 = (
    f"{'Per':<4} {'Variable':<13} {'N':>3}  {'Date range used':<23} "
    f"{'CAGR%':>7}  {'Mean Ann%':>10}  {'SD Ann%':>8}  {'Min Ann%':>9}  {'Max Ann%':>9}"
)
print(hdr3)
print(SEP2)
for g in growth_stats:
    dr = f"{g['date_start'].strftime('%Y-%m')} to {g['date_end'].strftime('%Y-%m')}"
    print(
        f"{g['pid']:<4} {g['var_label']:<13} {g['n']:>3}  {dr:<23} "
        f"{g['cagr']:>+7.2f}%  {g['ann_mean']:>+10.2f}  {g['ann_sd']:>8.2f}  "
        f"{g['ann_min']:>+9.2f}  {g['ann_max']:>+9.2f}"
    )

# ── Growth-rate comparison chart ─────────────────────────────────────────────
# Panel A: hpi/pop/hhi/rcc indexed together on one time series (period shaded).
# Panel B: mean annualized growth % by period, grouped by variable, +/- SD --
#          the period_stats-style bar+SD look, extended to all four series.

BASE_DATE = pd.Timestamp("2005-07-01")   # first quarter all four series co-exist

fig_gc, (ax_ts, ax_bar) = plt.subplots(2, 1, figsize=(15, 12),
                                         gridspec_kw={"height_ratios": [1, 1.15]})
fig_gc.suptitle(
    "NY Metro — hpi, Population, Income & Construction Cost: Growth Comparison by Period",
    fontsize=13, fontweight="bold",
)

for col, vlabel, vcolor in GROWTH_VARS:
    s = df[["date", col]].dropna(subset=[col]).sort_values("date")
    base_row = s.loc[s["date"] == BASE_DATE]
    if base_row.empty:
        continue
    base_val = base_row[col].iloc[0]
    ax_ts.plot(s["date"], s[col] / base_val * 100, color=vcolor, lw=1.6, label=vlabel)

for pid, p in PERIODS.items():
    s_, e_ = period_bounds(p)
    ax_ts.axvspan(s_, e_, alpha=0.08, color=COLORS[pid])
ax_ts.axhline(100, color="grey", lw=0.7, ls=":")
ax_ts.set_title(
    f"Indexed to {BASE_DATE.strftime('%Y-%m')} = 100 (first quarter pop/hhi data exist)\n"
    "Lines for pop/hhi start at the base date; hpi/rcc extend back to 2001Q1.",
    fontsize=10,
)
ax_ts.set_ylabel("Index (base = 100)")
ax_ts.legend(fontsize=8, ncol=4, loc="upper left")

pids_order = list(PERIODS.keys())
x_gc = np.arange(len(pids_order))
n_vars = len(GROWTH_VARS)
bw = 0.8 / n_vars
for i, (col, vlabel, vcolor) in enumerate(GROWTH_VARS):
    means, sds = [], []
    for pid in pids_order:
        rec = next((g for g in growth_stats if g["pid"] == pid and g["var"] == col), None)
        means.append(rec["ann_mean"] if rec else np.nan)
        sds.append(rec["ann_sd"] if rec else np.nan)
    offset = (i - (n_vars - 1) / 2) * bw
    ax_bar.bar(x_gc + offset, means, bw, yerr=sds, capsize=3,
               color=vcolor, alpha=0.85, label=vlabel,
               error_kw={"lw": 1, "ecolor": "black"})

ax_bar.axhline(0, color="black", lw=0.9)
ax_bar.set_xticks(x_gc)
ax_bar.set_xticklabels([f"{pid}\n{PERIODS[pid]['label'][:14]}" for pid in pids_order], fontsize=8)
ax_bar.set_ylabel("Mean annualized growth % (± SD)")
ax_bar.set_title("Mean Annual Growth Rate by Period, per Variable\n"
                  "(non-overlapping annual windows; error bars = SD across windows)", fontsize=10)
ax_bar.legend(fontsize=8, ncol=4)

plt.tight_layout()
gc_out = os.path.join(RESULTS_DIR, "housing_analysis_growth_comparison.png")
fig_gc.savefig(gc_out, dpi=150, bbox_inches="tight")
print(f"\nGrowth comparison chart saved -> {gc_out}")

# ── Exhibit: ZIP-level Distance/Population Correlation ────────────────────────

ZIP_DATA = os.path.join(SCRIPT_DIR, "data", "US_housing_zip_data_newyork.csv")
hz = pd.read_csv(ZIP_DATA, dtype={"RegionName": str})

def _parse_price(s):
    try:
        return float(str(s).replace(",", "").strip())
    except Exception:
        return np.nan

for col in ["1/31/2004", "10/31/2006", "6/30/2020", "9/30/2022"]:
    hz[col] = hz[col].apply(_parse_price)

hz["chg_B"]     = (hz["10/31/2006"] - hz["1/31/2004"]) / hz["1/31/2004"] * 100
hz["chg_E"]     = (hz["9/30/2022"]  - hz["6/30/2020"]) / hz["6/30/2020"] * 100
hz["pop10_num"] = pd.to_numeric(hz["pop_2010"], errors="coerce")
hz["pop20_num"] = hz["pop_2020"].apply(_parse_price)
hz["dist"]      = pd.to_numeric(hz["distance to city"], errors="coerce")
hz["logpop10"]  = np.log(hz["pop10_num"])
hz["logpop20"]  = np.log(hz["pop20_num"])

def _corr_stats(x, y):
    mask = x.notna() & y.notna() & np.isfinite(x) & np.isfinite(y)
    x_, y_ = x[mask].values, y[mask].values
    rp, pp = stats.pearsonr(x_, y_)
    rs, _  = stats.spearmanr(x_, y_)
    return rp, pp, rs, len(x_)

combos = [
    ("B", "Pre-crisis",            "Jan 2004 – Oct 2006", "Distance to NYC (miles)", hz["dist"],     hz["chg_B"]),
    ("B", "Pre-crisis",            "Jan 2004 – Oct 2006", "log(Population 2010)",    hz["logpop10"], hz["chg_B"]),
    ("E", "High Inflation/Growth", "Jun 2020 – Sep 2022", "Distance to NYC (miles)", hz["dist"],     hz["chg_E"]),
    ("E", "High Inflation/Growth", "Jun 2020 – Sep 2022", "log(Population 2020)",    hz["logpop20"], hz["chg_E"]),
]

corr_rows = []
for pid, label, dates, xname, x, y in combos:
    rp, pp, rs, n = _corr_stats(x, y)
    sig = "***" if pp < 0.001 else ("**" if pp < 0.01 else ("*" if pp < 0.05 else ""))
    corr_rows.append((pid, label, dates, xname, rp, pp, sig, rs, n))

zip_detail = hz.loc[
    (hz["chg_B"].notna() | hz["chg_E"].notna()) & hz["dist"].notna(),
    ["RegionName", "City", "CountyName", "chg_B", "chg_E", "dist", "pop10_num", "pop20_num"]
].copy()
zip_detail.columns = [
    "ZIP Code", "City", "County",
    "Price Chg % (Period B)", "Price Chg % (Period E)",
    "Distance to NYC (mi)", "Population 2010", "Population 2020",
]
zip_detail = zip_detail.sort_values("Distance to NYC (mi)").reset_index(drop=True)

COMMENTARY = {
    "ex1_headline": (
        "Key Finding: The direction of both correlations reverses completely between Period B and Period E, "
        "revealing a structural shift in where housing demand was concentrated across the NY Metro area."
    ),
    "ex1_bullets": [
        ("Period B — Urban Gravity (2004–2006)",
         "In the pre-crisis boom, ZIP codes closer to NYC and with larger populations appreciated faster. "
         "A 1-mile increase in distance was associated with modestly lower price gains (Pearson r = −0.19), "
         "while denser/larger ZIPs outperformed (r = +0.26 for log-population). This reflects the classic "
         "urban-core premium: demand was concentrated in established inner-suburban and city-adjacent markets, "
         "consistent with the 2004–2006 boom being driven by easy credit and high urban employment."),
        ("Period E — COVID Suburban Flight (2020–2022)",
         "The pattern inverts sharply. ZIP codes farther from NYC surged dramatically more (r = +0.70 vs −0.19 "
         "for distance — nearly 4× stronger in magnitude), and smaller-population ZIPs outperformed larger ones "
         "(r = −0.53 for log-population). Remote work freed buyers from commuting constraints, compressing demand "
         "for urban density and redirecting it toward space, affordability, and lower-density suburbs and exurbs."),
        ("Why Period E correlations are stronger",
         "The COVID-era spatial shock was more uniform and powerful than the pre-crisis boom. In Period B, "
         "appreciation was noisy across ZIPs — some distant ZIPs saw anomalously high gains, weakening the "
         "linear distance signal (Spearman −0.39 vs Pearson −0.19). In Period E, the suburban flight was broad "
         "and consistent across the metro, producing a tight, nearly linear gradient with distance (Spearman ≈ Pearson ≈ 0.68–0.70)."),
        ("Statistical note",
         "All four correlations are highly significant (p < 0.001, n > 750). Both Pearson (linear) and "
         "Spearman (rank-based) coefficients are reported; when they agree closely, the relationship is "
         "well-described by a monotone trend without heavy outlier distortion."),
    ],
    "ex2_headline": (
        "How to read this table: Each row is one NY Metro ZIP code, sorted from closest to farthest from NYC. "
        "Comparing the two price-change columns directly shows the reversal at the ZIP level — "
        "ZIPs near the top (urban core) generally show higher Period B gains; ZIPs near the bottom "
        "(distant suburbs/exurbs) generally show higher Period E gains."
    ),
    "ex2_bullets": [
        ("Missing values",
         "Blank cells in the price-change columns indicate ZIPs where Zillow had insufficient transaction "
         "data to publish hpi for that period. This is more common for Period B (fewer ZIPs covered in 2004) "
         "than Period E."),
        ("Population interpretation",
         "Population 2010 is the appropriate benchmark for Period B appreciation; Population 2020 is used for "
         "Period E. Both are ACS 5-Year rolling-average estimates linearly interpolated to Apr 2010 / Apr 2020 "
         "between the bracketing real ACS vintage anchors (not full-count decennial census enumeration -- see "
         "data_enrich_NY_zipdata.py / data_USCB_USzip_income_population.py)."),
        ("Distance measure",
         "Distance to NYC is measured from each ZIP code's centroid to Midtown Manhattan (in miles). "
         "It is a straight-line (crow-flies) distance, not a driving or transit time measure."),
    ],
    "ex3_headline": (
        "The four scatter plots below visualise the correlations in Exhibit 1. Each dot is one ZIP code. "
        "The dashed line is the OLS best-fit trend. The sign and steepness of the trend line captures "
        "the direction and strength of the correlation."
    ),
    "ex3_bullets": [
        ("Top row — Period B (blue)",
         "The left plot shows a mild negative slope with distance (closer ZIPs appreciated more, but with "
         "considerable scatter). The right plot shows a mild positive slope with log-population (larger ZIPs "
         "appreciated slightly more). Both signals are present but weak — the pre-crisis boom was broadly "
         "distributed with no single dominant spatial driver."),
        ("Bottom row — Period E (orange)",
         "The relationships are dramatically cleaner. The left plot shows a steep positive slope — farther "
         "ZIPs appreciated far more — with a tight band of dots confirming the consistency of the effect. "
         "The right plot shows a clear negative slope: smaller-population ZIPs outperformed. "
         "The contrast in slope steepness and scatter between Period B and E is the core visual message."),
        ("Implication for housing analysis",
         "The spatial structure of appreciation is not stable over time. Distance and population size are "
         "significant predictors of relative price performance, but their sign and magnitude depend on the "
         "macro regime (credit-driven boom vs. remote-work-driven demand shock). Models that pool across "
         "periods without allowing these relationships to vary will misattribute drivers."),
    ],
}

# ── Excel style helpers ───────────────────────────────────────────────────────
_BLUE_DARK  = "1F4E79"
_BLUE_MID   = "2E75B6"
_BLUE_LIGHT = "D6E4F0"
_ORANGE_L   = "FCE4D6"
_ROW_ALT    = "F0F6FC"

def _font(bold=False, size=10, color="000000", italic=False):
    return Font(name="Calibri", bold=bold, size=size, color=color, italic=italic)

def _fill(hex_color):
    return PatternFill("solid", fgColor=hex_color)

def _thin_border():
    s = Side(style="thin")
    return Border(left=s, right=s, top=s, bottom=s)

def _medium_top_border():
    return Border(left=Side(style="thin"), right=Side(style="thin"),
                  top=Side(style="medium"), bottom=Side(style="thin"))

def _align(h="center", wrap=True):
    return Alignment(horizontal=h, vertical="center", wrap_text=wrap)

def _write_commentary(ws, start_row, ncols, headline, bullets,
                      headline_fill="E8F0FE", bullet_title_color="1F4E79",
                      col_span_label=2, col_span_body=None):
    if col_span_body is None:
        col_span_body = ncols - col_span_label
    last_col  = get_column_letter(ncols)
    label_end = get_column_letter(col_span_label)

    ws.merge_cells(f"A{start_row}:{last_col}{start_row}")
    c = ws[f"A{start_row}"]
    c.value     = "Commentary & Key Takeaways"
    c.font      = _font(bold=True, size=11, color="FFFFFF")
    c.fill      = _fill("2E75B6")
    c.alignment = _align(h="left")
    ws.row_dimensions[start_row].height = 20
    start_row += 1

    ws.merge_cells(f"A{start_row}:{last_col}{start_row}")
    c = ws[f"A{start_row}"]
    c.value     = headline
    c.font      = _font(bold=True, size=10, color="1F4E79")
    c.fill      = _fill(headline_fill)
    c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[start_row].height = 42
    start_row += 1

    for title, body in bullets:
        ws.merge_cells(f"A{start_row}:{label_end}{start_row}")
        tc = ws[f"A{start_row}"]
        tc.value     = f"▸  {title}"
        tc.font      = _font(bold=True, size=10, color=bullet_title_color)
        tc.fill      = _fill(headline_fill)
        tc.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)

        body_start = get_column_letter(col_span_label + 1)
        ws.merge_cells(f"{body_start}{start_row}:{last_col}{start_row}")
        bc = ws[f"{body_start}{start_row}"]
        bc.value     = body
        bc.font      = _font(size=10)
        bc.fill      = _fill("FFFFFF")
        bc.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)

        ws.row_dimensions[start_row].height = max(45, min(90, len(body) // 3))
        start_row += 1

    return start_row

# ── Build workbook ────────────────────────────────────────────────────────────
wb = Workbook()

# Sheet 1 — Correlation summary
ws1 = wb.active
ws1.title = "Exhibit 1 – Correlation Summary"

ws1.merge_cells("A1:J1")
ws1["A1"] = "Exhibit 1: Correlation of Housing Price Appreciation with Distance to City & Population Size"
ws1["A1"].font      = _font(bold=True, size=14, color="FFFFFF")
ws1["A1"].fill      = _fill(_BLUE_DARK)
ws1["A1"].alignment = _align()
ws1.row_dimensions[1].height = 30

ws1.merge_cells("A2:J2")
ws1["A2"] = (
    "NY Metro ZIP Codes  |  Zillow hpi (single-family + condo, middle tier)  |  "
    "Period B: Pre-crisis (Jan 2004 – Oct 2006)  vs  Period E: High Inflation/Growth (Jun 2020 – Sep 2022)"
)
ws1["A2"].font      = _font(italic=True, size=10, color=_BLUE_DARK)
ws1["A2"].fill      = _fill(_BLUE_LIGHT)
ws1["A2"].alignment = _align()
ws1.row_dimensions[2].height = 22
ws1.row_dimensions[3].height = 6

headers    = ["Period", "Label", "Date Range", "X Variable",
              "Pearson r", "Pearson p-value", "Sig.", "Spearman r", "Spearman p-value", "n"]
col_widths = [8, 22, 22, 26, 12, 17, 6, 12, 18, 7]
for ci, (txt, w) in enumerate(zip(headers, col_widths), 1):
    cell = ws1.cell(row=4, column=ci, value=txt)
    cell.font      = _font(bold=True, size=10, color="FFFFFF")
    cell.fill      = _fill(_BLUE_MID)
    cell.alignment = _align()
    cell.border    = _thin_border()
    ws1.column_dimensions[get_column_letter(ci)].width = w
ws1.row_dimensions[4].height = 30

period_fill_map = {"B": _fill(_BLUE_LIGHT), "E": _fill(_ORANGE_L)}
period_color    = {"B": _BLUE_DARK,         "E": "C55A11"}

for row_i, (pid, label, dates, xname, rp, pp, sig, rs, n) in enumerate(corr_rows, 5):
    row_data = [pid, label, dates, xname, rp, pp, sig, rs, pp, n]
    for ci, val in enumerate(row_data, 1):
        cell = ws1.cell(row=row_i, column=ci, value=val)
        cell.fill   = period_fill_map[pid]
        cell.border = _thin_border()
        if ci == 1:
            cell.font      = _font(bold=True, size=12, color=period_color[pid])
            cell.alignment = _align()
        elif ci in (5, 8):
            cell.value         = rp if ci == 5 else rs
            cell.number_format = "+0.000;-0.000"
            cell.alignment     = _align()
            r_val = rp if ci == 5 else rs
            cell.font = _font(bold=True, size=10, color=("1F4E79" if r_val >= 0 else "C00000"))
        elif ci in (6, 9):
            cell.value         = pp
            cell.number_format = "0.000E+00"
            cell.alignment     = _align()
            cell.font          = _font(size=9)
        elif ci == 7:
            cell.font      = _font(bold=True, size=10, color="C00000")
            cell.alignment = _align()
        elif ci == 10:
            cell.value     = n
            cell.alignment = _align()
            cell.font      = _font(size=10)
        else:
            cell.alignment = _align(h="left")
            cell.font      = _font(size=10)
    ws1.row_dimensions[row_i].height = 22

for ci in range(1, 11):
    ws1.cell(row=7, column=ci).border = _medium_top_border()

ws1.row_dimensions[9].height = 6
ws1.merge_cells("A10:J10")
ws1["A10"] = (
    "Notes:  *** p < 0.001.  "
    "Pearson r measures linear correlation; Spearman r is rank-based and robust to outliers.  "
    "Population source: ACS 5-Year estimate interpolated to Apr 2010 (Period B) / Apr 2020 (Period E), "
    "not decennial census.  "
    "Price change = (hpi_end − hpi_start) / hpi_start × 100.  "
    "Positive distance correlation = suburbs outperformed; negative = urban core outperformed."
)
ws1["A10"].font      = _font(italic=True, size=8, color="595959")
ws1["A10"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
ws1.row_dimensions[10].height = 42

ws1.row_dimensions[11].height = 8
_write_commentary(ws1, start_row=12, ncols=10,
                  headline=COMMENTARY["ex1_headline"],
                  bullets=COMMENTARY["ex1_bullets"],
                  col_span_label=3)

# Sheet 2 — ZIP-level detail
ws2 = wb.create_sheet("Exhibit 2 – ZIP Detail")

ws2.merge_cells("A1:H1")
ws2["A1"] = "Exhibit 2: ZIP-Code-Level Data — Price Appreciation, Distance & Population"
ws2["A1"].font      = _font(bold=True, size=14, color="FFFFFF")
ws2["A1"].fill      = _fill(_BLUE_DARK)
ws2["A1"].alignment = _align()
ws2.row_dimensions[1].height = 30

ws2.merge_cells("A2:H2")
ws2["A2"] = (
    "NY Metro ZIP Codes  |  "
    "Period B price change: Jan 2004 – Oct 2006  |  "
    "Period E price change: Jun 2020 – Sep 2022  |  "
    "Sorted by distance to NYC (ascending)"
)
ws2["A2"].font      = _font(italic=True, size=10, color=_BLUE_DARK)
ws2["A2"].fill      = _fill(_BLUE_LIGHT)
ws2["A2"].alignment = _align()
ws2.row_dimensions[2].height = 22
ws2.row_dimensions[3].height = 6

det_headers = list(zip_detail.columns)
det_widths  = [10, 18, 20, 22, 22, 21, 16, 16]
for ci, (txt, w) in enumerate(zip(det_headers, det_widths), 1):
    cell = ws2.cell(row=4, column=ci, value=txt)
    cell.font      = _font(bold=True, size=10, color="FFFFFF")
    cell.fill      = _fill(_BLUE_MID)
    cell.alignment = _align()
    cell.border    = _thin_border()
    ws2.column_dimensions[get_column_letter(ci)].width = w
ws2.row_dimensions[4].height = 30

for row_i, row_s in enumerate(zip_detail.itertuples(index=False), 5):
    row_fill = _fill(_ROW_ALT) if row_i % 2 == 0 else _fill("FFFFFF")
    for ci, val in enumerate(row_s, 1):
        cell = ws2.cell(row=row_i, column=ci, value=val)
        cell.fill   = row_fill
        cell.border = _thin_border()
        cell.font   = _font(size=10)
        if ci in (4, 5):
            if pd.notna(val):
                cell.value         = val / 100
                cell.number_format = "+0.0%;-0.0%"
                cell.font = _font(bold=True, size=10,
                                  color=("1F4E79" if val >= 0 else "C00000"))
            cell.alignment = _align()
        elif ci == 6:
            cell.number_format = "0.0"
            cell.alignment     = _align()
        elif ci in (7, 8):
            cell.number_format = "#,##0"
            cell.alignment     = _align()
        elif ci == 1:
            cell.alignment = _align()
        else:
            cell.alignment = _align(h="left")
    ws2.row_dimensions[row_i].height = 15

ws2.freeze_panes = "A5"

next_row = 5 + len(zip_detail) + 2
ws2.row_dimensions[next_row - 1].height = 8
_write_commentary(ws2, start_row=next_row, ncols=8,
                  headline=COMMENTARY["ex2_headline"],
                  bullets=COMMENTARY["ex2_bullets"],
                  col_span_label=2)

# Sheet 3 — Chart
ws3 = wb.create_sheet("Exhibit 3 – Chart")

ws3.merge_cells("A1:R1")
ws3["A1"] = "Exhibit 3: Scatter Plots — Housing Price Appreciation vs Distance to NYC & Population (Periods B and E)"
ws3["A1"].font      = _font(bold=True, size=14, color="FFFFFF")
ws3["A1"].fill      = _fill(_BLUE_DARK)
ws3["A1"].alignment = _align()
ws3.row_dimensions[1].height = 30

next_row = _write_commentary(ws3, start_row=3, ncols=16,
                              headline=COMMENTARY["ex3_headline"],
                              bullets=COMMENTARY["ex3_bullets"],
                              col_span_label=3)
ws3.row_dimensions[next_row].height = 10

img_path = os.path.join(RESULTS_DIR, "housing_analysis_dist_pop_BE.png")
if os.path.exists(img_path):
    img = XLImage(img_path)
    img.anchor = f"A{next_row + 1}"
    ws3.add_image(img)
else:
    ws3.merge_cells(f"A{next_row + 1}:R{next_row + 1}")
    ws3[f"A{next_row + 1}"] = f"[Chart image not found: {img_path}]"

xl_out = os.path.join(RESULTS_DIR, "housing_analysis_Exhibit_DistPop_Correlation_BE.xlsx")
wb.save(xl_out)
print(f"Exhibit workbook saved -> {xl_out}")
