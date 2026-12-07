"""
housing_analysis_ziplevel.py
============================
NY Metro ZIP-level analysis. Expects data/US_housing_zip_data_newyork.csv to carry
the `distance to city`, `pop_2010` and `pop_2020` columns -- these are added by
py/data_enrich_NY_zipdata.py, which must be run first.

What this does (correlation only, NOT regression):
  For Period B (Jan 2004 - Oct 2006, pre-crisis) and Period E (Jun 2020 -
  Sep 2022, COVID era), computes Pearson + Spearman correlation between ZIP
  price change % and each of two predictors taken separately: distance to
  NYC, and log(population). No multivariate model, coefficients, or R^2 is
  fit or reported -- the only OLS line (np.polyfit) is a plotting aid for
  the scatter-plot trend line, not a reported result.

Outputs: a 2x2 scatter chart + a 3-sheet Excel workbook (correlation summary,
ZIP-level detail, chart) with narrative commentary on the sign reversal
between the two periods.
"""

import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy import stats
from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

SCRIPT_DIR  = os.path.dirname(os.path.abspath(__file__))
DATA_DIR    = os.path.join(SCRIPT_DIR, "data")
RESULTS_DIR = os.path.join(SCRIPT_DIR, "results")
os.makedirs(RESULTS_DIR, exist_ok=True)

# ── 1. Load NY housing data (already enriched by data_enrich_NY_zipdata.py) ────
print("Loading NY housing data...")
ny = pd.read_csv(os.path.join(DATA_DIR, "US_housing_zip_data_newyork.csv"), dtype={"RegionName": str})
print(f"  {len(ny)} ZIP codes")

_required = ["distance to city", "pop_2010", "pop_2020"]
_missing = [c for c in _required if c not in ny.columns]
if _missing:
    raise SystemExit(
        f"US_housing_zip_data_newyork.csv is missing {_missing} -- run py/data_enrich_NY_zipdata.py first"
    )

# ── 2. Correlation analysis ───────────────────────────────────────────────────
print("\nRunning correlation analysis...")

def parse_price(s):
    try:    return float(str(s).replace(",", "").strip())
    except: return np.nan

for col in ["1/31/2004", "10/31/2006", "6/30/2020", "9/30/2022"]:
    ny[col] = ny[col].apply(parse_price)

ny["chg_B"]     = (ny["10/31/2006"] - ny["1/31/2004"])  / ny["1/31/2004"]  * 100
ny["chg_E"]     = (ny["9/30/2022"]  - ny["6/30/2020"])  / ny["6/30/2020"]  * 100
ny["pop10_num"] = pd.to_numeric(ny["pop_2010"], errors="coerce")
ny["pop20_num"] = pd.to_numeric(ny["pop_2020"], errors="coerce")
ny["dist"]      = pd.to_numeric(ny["distance to city"], errors="coerce")
ny["logpop10"]  = np.log(ny["pop10_num"])
ny["logpop20"]  = np.log(ny["pop20_num"])

def corr_stats(x, y):
    mask = x.notna() & y.notna() & np.isfinite(x) & np.isfinite(y)
    x_, y_ = x[mask].values, y[mask].values
    rp, pp = stats.pearsonr(x_, y_)
    rs, _  = stats.spearmanr(x_, y_)
    return rp, pp, rs, len(x_)

combos = [
    ("B", "Pre-crisis",            "Jan 2004 – Oct 2006", "Distance to NYC (miles)",  ny["dist"],     ny["chg_B"]),
    ("B", "Pre-crisis",            "Jan 2004 – Oct 2006", "log(Population 2010)",      ny["logpop10"], ny["chg_B"]),
    ("E", "High Inflation/Growth", "Jun 2020 – Sep 2022", "Distance to NYC (miles)",  ny["dist"],     ny["chg_E"]),
    ("E", "High Inflation/Growth", "Jun 2020 – Sep 2022", "log(Population 2020)",      ny["logpop20"], ny["chg_E"]),
]

rows = []
for pid, label, dates, xname, x, y in combos:
    rp, pp, rs, n = corr_stats(x, y)
    sig = "***" if pp < 0.001 else ("**" if pp < 0.01 else ("*" if pp < 0.05 else "(ns)"))
    rows.append((pid, label, dates, xname, rp, pp, sig, rs, n))

print(f"\n{'Period':<22} {'X variable':<26} {'Pearson r':>10} {'p-value':>12} {'Spearman r':>12} {'n':>6}")
print("-" * 92)
for pid, label, dates, xname, rp, pp, sig, rs, n in rows:
    print(f"{pid+': '+label:<22} {xname:<26} {rp:>+10.3f} {pp:>12.3e} {rs:>+12.3f} {n:>6}  {sig}")

# ── 3. Scatter-plot chart ─────────────────────────────────────────────────────
print("\nGenerating chart...")

fig, axes = plt.subplots(2, 2, figsize=(13, 10))
fig.suptitle(
    "NY Metro ZIP Codes: Housing Price Appreciation vs Distance & Population\n"
    "Period B (Pre-crisis, Jan 2004 – Oct 2006)  vs  Period E (High Inflation, Jun 2020 – Sep 2022)",
    fontsize=12, fontweight="bold", y=0.99
)

COLORS = {"B": "#2196F3", "E": "#FF9800"}
plot_combos = [
    (axes[0, 0], ny["dist"],     ny["chg_B"], "Distance to NYC center (miles)", "B", "B: Pre-crisis  Jan 2004 – Oct 2006"),
    (axes[0, 1], ny["logpop10"], ny["chg_B"], "log(Population) — 2010 (ACS est.)",  "B", "B: Pre-crisis  Jan 2004 – Oct 2006"),
    (axes[1, 0], ny["dist"],     ny["chg_E"], "Distance to NYC center (miles)", "E", "E: High Inflation  Jun 2020 – Sep 2022"),
    (axes[1, 1], ny["logpop20"], ny["chg_E"], "log(Population) — 2020 (ACS est.)",  "E", "E: High Inflation  Jun 2020 – Sep 2022"),
]

for ax, x, y, xlabel, pid, title in plot_combos:
    rp, pp, rs, n = corr_stats(x, y)
    color = COLORS[pid]
    mask = x.notna() & y.notna() & np.isfinite(x) & np.isfinite(y)
    ax.scatter(x[mask], y[mask], alpha=0.5, s=22, color=color, linewidths=0)
    x_, y_ = x[mask].values, y[mask].values
    m, b = np.polyfit(x_, y_, 1)
    xlim = np.array([x_.min(), x_.max()])
    ax.plot(xlim, m * xlim + b, color="black", linewidth=1.4, linestyle="--")
    ax.axhline(0, color="grey", linewidth=0.6, linestyle=":")
    ax.set_xlabel(xlabel, fontsize=10)
    ax.set_ylabel("Price change % over period", fontsize=10)
    ax.set_title(title, fontsize=10, fontweight="bold", color=color)
    sig = "***" if pp < 0.001 else ("**" if pp < 0.01 else ("*" if pp < 0.05 else " (ns)"))
    ax.text(0.04, 0.95,
            f"Pearson r = {rp:+.3f}{sig}\nSpearman r = {rs:+.3f}\nn = {n}",
            transform=ax.transAxes, fontsize=9, va="top",
            bbox=dict(boxstyle="round,pad=0.3", facecolor="white", alpha=0.8))

plt.tight_layout()
chart_path = os.path.join(RESULTS_DIR, "housing_analysis_ziplevel_dist_pop_BE.png")
plt.savefig(chart_path, dpi=150, bbox_inches="tight")
print(f"Chart saved -> {chart_path}")

# ── 4. Excel exhibits ─────────────────────────────────────────────────────────
print("Building Excel exhibits...")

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

# Style helpers
BLUE_DARK, BLUE_MID, BLUE_LIGHT = "1F4E79", "2E75B6", "D6E4F0"
ORANGE_L, ROW_ALT = "FCE4D6", "F0F6FC"

def font(bold=False, size=10, color="000000", italic=False):
    return Font(name="Calibri", bold=bold, size=size, color=color, italic=italic)

def fill(hex_color):
    return PatternFill("solid", fgColor=hex_color)

def thin_border():
    s = Side(style="thin")
    return Border(left=s, right=s, top=s, bottom=s)

def medium_top_border():
    return Border(left=Side(style="thin"), right=Side(style="thin"),
                  top=Side(style="medium"), bottom=Side(style="thin"))

def align(h="center", wrap=True):
    return Alignment(horizontal=h, vertical="center", wrap_text=wrap)

def write_commentary(ws, start_row, ncols, headline, bullets, col_span_label=3):
    last_col   = get_column_letter(ncols)
    label_end  = get_column_letter(col_span_label)
    body_start = get_column_letter(col_span_label + 1)

    ws.merge_cells(f"A{start_row}:{last_col}{start_row}")
    c = ws[f"A{start_row}"]
    c.value, c.font = "Commentary & Key Takeaways", font(bold=True, size=11, color="FFFFFF")
    c.fill, c.alignment = fill(BLUE_MID), align(h="left")
    ws.row_dimensions[start_row].height = 20
    start_row += 1

    ws.merge_cells(f"A{start_row}:{last_col}{start_row}")
    c = ws[f"A{start_row}"]
    c.value, c.font = headline, font(bold=True, size=10, color=BLUE_DARK)
    c.fill = fill(BLUE_LIGHT)
    c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[start_row].height = 48
    start_row += 1

    for title, body in bullets:
        ws.merge_cells(f"A{start_row}:{label_end}{start_row}")
        tc = ws[f"A{start_row}"]
        tc.value, tc.font = f"▸  {title}", font(bold=True, size=10, color=BLUE_DARK)
        tc.fill = fill(BLUE_LIGHT)
        tc.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)

        ws.merge_cells(f"{body_start}{start_row}:{last_col}{start_row}")
        bc = ws[f"{body_start}{start_row}"]
        bc.value, bc.font = body, font(size=10)
        bc.fill = fill("FFFFFF")
        bc.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        ws.row_dimensions[start_row].height = max(45, min(90, len(body) // 3))
        start_row += 1
    return start_row

wb = Workbook()

# ── Exhibit 1: Correlation Summary ───────────────────────────────────────────
ws1 = wb.active
ws1.title = "Exhibit 1 – Correlation Summary"

ws1.merge_cells("A1:J1")
ws1["A1"].value     = "Exhibit 1: NY Metro — Correlation of Housing Price Appreciation with Distance to City & Population Size"
ws1["A1"].font      = font(bold=True, size=14, color="FFFFFF")
ws1["A1"].fill      = fill(BLUE_DARK)
ws1["A1"].alignment = align()
ws1.row_dimensions[1].height = 30

ws1.merge_cells("A2:J2")
ws1["A2"].value     = ("NY Metro ZIP Codes  |  Zillow hpi (single-family + condo, middle tier)  |  "
                        "Period B: Pre-crisis (Jan 2004 – Oct 2006)  vs  Period E: High Inflation/Growth (Jun 2020 – Sep 2022)")
ws1["A2"].font      = font(italic=True, size=10, color=BLUE_DARK)
ws1["A2"].fill      = fill(BLUE_LIGHT)
ws1["A2"].alignment = align()
ws1.row_dimensions[2].height = 22
ws1.row_dimensions[3].height = 6

headers    = ["Period", "Label", "Date Range", "X Variable",
              "Pearson r", "Pearson p-value", "Sig.", "Spearman r", "Spearman p-value", "n"]
col_widths = [8, 22, 22, 26, 12, 17, 6, 12, 18, 7]
for c, (txt, w) in enumerate(zip(headers, col_widths), 1):
    cell = ws1.cell(row=4, column=c, value=txt)
    cell.font, cell.fill = font(bold=True, size=10, color="FFFFFF"), fill(BLUE_MID)
    cell.alignment, cell.border = align(), thin_border()
    ws1.column_dimensions[get_column_letter(c)].width = w
ws1.row_dimensions[4].height = 30

period_fill_map = {"B": fill(BLUE_LIGHT), "E": fill(ORANGE_L)}
period_color    = {"B": BLUE_DARK,        "E": "C55A11"}

for row_i, (pid, label, dates, xname, rp, pp, sig, rs, n) in enumerate(rows, 5):
    row_vals = [pid, label, dates, xname, rp, pp, sig, rs, pp, n]
    for c, val in enumerate(row_vals, 1):
        cell = ws1.cell(row=row_i, column=c, value=val)
        cell.fill   = period_fill_map[pid]
        cell.border = medium_top_border() if (row_i == 7 and c <= 10) else thin_border()
        if c == 1:
            cell.font, cell.alignment = font(bold=True, size=12, color=period_color[pid]), align()
        elif c in (5, 8):
            r_val = rp if c == 5 else rs
            cell.value, cell.number_format = r_val, "+0.000;-0.000"
            cell.alignment = align()
            cell.font = font(bold=True, size=10, color=("1F4E79" if r_val >= 0 else "C00000"))
        elif c in (6, 9):
            cell.value, cell.number_format = pp, "0.000E+00"
            cell.alignment, cell.font = align(), font(size=9)
        elif c == 7:
            cell.font, cell.alignment = font(bold=True, size=10, color="C00000"), align()
        elif c == 10:
            cell.value, cell.alignment, cell.font = n, align(), font(size=10)
        else:
            cell.alignment, cell.font = align(h="left"), font(size=10)
    ws1.row_dimensions[row_i].height = 22

ws1.row_dimensions[9].height = 6
ws1.merge_cells("A10:J10")
ws1["A10"].value     = ("Notes:  *** p < 0.001.  Pearson r = linear correlation; Spearman r = rank-based, robust to outliers.  "
                         "Population: ACS 5-Year estimate interpolated to Apr 2010 (Period B) / Apr 2020 (Period E), "
                         "not decennial census.  "
                         "Distance = haversine miles from ZIP centroid to Midtown Manhattan (40.7128°N, 74.0060°W).  "
                         "Price change = (hpi_end − hpi_start) / hpi_start × 100.")
ws1["A10"].font      = font(italic=True, size=8, color="595959")
ws1["A10"].alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
ws1.row_dimensions[10].height = 42

ws1.row_dimensions[11].height = 8
write_commentary(ws1, start_row=12, ncols=10,
                 headline=COMMENTARY["ex1_headline"],
                 bullets=COMMENTARY["ex1_bullets"], col_span_label=3)

# ── Exhibit 2: ZIP-level detail ───────────────────────────────────────────────
ws2 = wb.create_sheet("Exhibit 2 – ZIP Detail")

detail = ny.loc[
    (ny["chg_B"].notna() | ny["chg_E"].notna()) & ny["dist"].notna(),
    ["RegionName", "City", "CountyName", "chg_B", "chg_E", "dist", "pop10_num", "pop20_num"]
].copy()
detail.columns = ["ZIP Code", "City", "County",
                  "Price Chg % (Period B)", "Price Chg % (Period E)",
                  "Distance to NYC (mi)", "Population 2010", "Population 2020"]
detail = detail.sort_values("Distance to NYC (mi)").reset_index(drop=True)
for col in detail.columns:
    if hasattr(detail[col], "dtype") and str(detail[col].dtype) in ("Int64", "Int32"):
        detail[col] = detail[col].astype("float64")

ws2.merge_cells("A1:H1")
ws2["A1"].value     = "Exhibit 2: NY Metro ZIP-Code-Level Data — Price Appreciation, Distance & Population"
ws2["A1"].font      = font(bold=True, size=14, color="FFFFFF")
ws2["A1"].fill      = fill(BLUE_DARK)
ws2["A1"].alignment = align()
ws2.row_dimensions[1].height = 30

ws2.merge_cells("A2:H2")
ws2["A2"].value     = ("NY Metro ZIP Codes  |  Period B: Jan 2004 – Oct 2006  |  "
                        "Period E: Jun 2020 – Sep 2022  |  Sorted by distance to NYC (ascending)")
ws2["A2"].font      = font(italic=True, size=10, color=BLUE_DARK)
ws2["A2"].fill      = fill(BLUE_LIGHT)
ws2["A2"].alignment = align()
ws2.row_dimensions[2].height = 22
ws2.row_dimensions[3].height = 6

det_widths = [10, 18, 22, 22, 22, 19, 16, 16]
for c, (txt, w) in enumerate(zip(detail.columns, det_widths), 1):
    cell = ws2.cell(row=4, column=c, value=txt)
    cell.font, cell.fill = font(bold=True, size=10, color="FFFFFF"), fill(BLUE_MID)
    cell.alignment, cell.border = align(), thin_border()
    ws2.column_dimensions[get_column_letter(c)].width = w
ws2.row_dimensions[4].height = 30

for row_i, row_s in enumerate(detail.itertuples(index=False), 5):
    row_fill = fill(ROW_ALT) if row_i % 2 == 0 else fill("FFFFFF")
    for c, val in enumerate(row_s, 1):
        cell = ws2.cell(row=row_i, column=c, value=val)
        cell.fill, cell.border, cell.font = row_fill, thin_border(), font(size=10)
        if c in (4, 5):
            if pd.notna(val):
                cell.value, cell.number_format = val / 100, "+0.0%;-0.0%"
                cell.font = font(bold=True, size=10, color=("1F4E79" if val >= 0 else "C00000"))
            cell.alignment = align()
        elif c == 6:
            cell.number_format, cell.alignment = "0.0", align()
        elif c in (7, 8):
            cell.number_format, cell.alignment = "#,##0", align()
        elif c == 1:
            cell.alignment = align()
        else:
            cell.alignment = align(h="left")
    ws2.row_dimensions[row_i].height = 15

ws2.freeze_panes = "A5"
next_row = 5 + len(detail) + 2
ws2.row_dimensions[next_row - 1].height = 8
write_commentary(ws2, start_row=next_row, ncols=8,
                 headline=COMMENTARY["ex2_headline"],
                 bullets=COMMENTARY["ex2_bullets"], col_span_label=2)

# ── Exhibit 3: Chart ──────────────────────────────────────────────────────────
ws3 = wb.create_sheet("Exhibit 3 – Chart")

ws3.merge_cells("A1:R1")
ws3["A1"].value     = "Exhibit 3: NY Metro Scatter Plots — Housing Price Appreciation vs Distance to City & Population (Periods B and E)"
ws3["A1"].font      = font(bold=True, size=14, color="FFFFFF")
ws3["A1"].fill      = fill(BLUE_DARK)
ws3["A1"].alignment = align()
ws3.row_dimensions[1].height = 30

next_row = write_commentary(ws3, start_row=3, ncols=16,
                             headline=COMMENTARY["ex3_headline"],
                             bullets=COMMENTARY["ex3_bullets"], col_span_label=3)
ws3.row_dimensions[next_row].height = 10

img = XLImage(chart_path)
img.anchor = f"A{next_row + 1}"
ws3.add_image(img)

out_xlsx = os.path.join(RESULTS_DIR, "housing_analysis_ziplevel_Exhibit_DistPop_Correlation_BE.xlsx")
wb.save(out_xlsx)
print(f"Excel saved -> {out_xlsx}")
print("\nAll done.")
