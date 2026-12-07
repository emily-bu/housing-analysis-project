"""
US Housing Price Appreciation — Metro-Level ZIP Summary Stats
=============================================================
Computes per-ZIP total and annualized price appreciation over a user-defined
period, then summarises (mean, std dev, min, max, count) across metro regions.


It computes, across ~15 metros:

Per-ZIP total and annualized (CAGR) appreciation over an arbitrary user-specified 
period (CLI args: python housingprice.py 2020-01 2025-10 --csv)
Then within-metro dispersion: mean / std dev / min / max / count of ZIP-level 
appreciation per metro — i.e. how uniformly ZIPs inside each metro appreciated
Console tables for total appreciation, CAGR, and average price levels; optional 
zip_appreciation_{start}_{end}.csv + metro_summary_{start}_{end}.csv
Input: Zillow_Housing_Price_History_by_Zip_selectmetro.xlsx (a multi-metro ZIP-
level file that no v2 script reads)



USAGE (HOW YOU RUN THE SCRIPT)
-----
  python housing_metro_zip_stats.py                         # default period
  python housing_metro_zip_stats.py 2020-01 2025-10         # custom period
  python housing_metro_zip_stats.py 2020-01 2025-10 --csv  # also save CSV

INPUTS
------
  DATA_FILE  : data/Zillow_Housing_Price_History_by_Zip_selectmetro.csv
               (a .xlsx with the same layout also works; override with --data)
  start_ym   : period start as YYYY-MM  (matched to nearest month-end date)
  end_ym     : period end   as YYYY-MM

OUTPUTS
-------
  • Console table — metro-level summary statistics
  • Optional CSV   — full ZIP-level results  (--csv flag)
  • Optional CSV   — metro-level summary     (--csv flag)
"""

import sys
import argparse
import warnings
from pathlib import Path

import pandas as pd
import numpy as np

warnings.filterwarnings("ignore", category=UserWarning)

# Windows terminals default to cp1252, which can't encode the — / → / • glyphs
# this script prints. Force UTF-8 on stdout when the stream supports it.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

# ── Configuration ────────────────────────────────────────────────────────────

SCRIPT_DIR  = Path(__file__).resolve().parent
RESULTS_DIR = SCRIPT_DIR / "results"

# Zillow ZIP-level price history for the selected metros. A .csv or .xlsx with
# the same layout both work (see load_data).
DATA_FILE = SCRIPT_DIR / "data" / "Zillow_Housing_Price_History_by_Zip_selectmetro.csv"

META_COLS = [
    "RegionID", "SizeRank", "RegionName", "RegionType",
    "StateName", "State", "City", "Metro", "CountyName",
]

# ── Helpers ───────────────────────────────────────────────────────────────────

def load_data(path) -> tuple[pd.DataFrame, list]:
    """Read the Zillow price-history file (.csv or .xlsx) and return the frame
    plus the list of date columns as Timestamps.

    read_excel parses the month headers as datetimes automatically; read_csv
    leaves them as strings ("1/31/2000"), so here every non-metadata column is
    coerced to a Timestamp and the columns are renamed accordingly. Downstream
    code can then index df[<Timestamp>] the same way for both formats.
    """
    path = str(path)
    if path.lower().endswith((".xlsx", ".xls")):
        df = pd.read_excel(path)
    else:
        df = pd.read_csv(path)

    rename_map = {}
    for c in df.columns:
        if c in META_COLS:
            continue
        ts = pd.to_datetime(c, errors="coerce")
        if pd.notna(ts):
            rename_map[c] = ts
    df = df.rename(columns=rename_map)
    date_cols = list(rename_map.values())
    return df, date_cols


def nearest_date(date_cols: list, ym: str) -> pd.Timestamp:
    """Return the date column closest to the requested YYYY-MM."""
    year, month = int(ym[:4]), int(ym[5:7])
    target = pd.Timestamp(year=year, month=month, day=1)
    return min(date_cols, key=lambda d: abs(d - target))


def compute_zip_stats(
    df: pd.DataFrame,
    date_cols: list,
    start_col: pd.Timestamp,
    end_col: pd.Timestamp,
) -> pd.DataFrame:
    """
    For every ZIP with valid start + end prices, compute:
      - total_appreciation_pct   : (end - start) / start × 100
      - annual_appreciation_pct  : CAGR over the period
      - n_years                  : length of period in years
    """
    n_years = (end_col - start_col).days / 365.25

    result = df[META_COLS].copy()
    result["zip"] = result["RegionName"].astype(str).str.zfill(5)
    result["price_start"] = df[start_col]
    result["price_end"]   = df[end_col]

    # Drop ZIPs missing either endpoint
    result = result.dropna(subset=["price_start", "price_end"])
    result = result[result["price_start"] > 0]

    result["total_appreciation_pct"] = (
        (result["price_end"] - result["price_start"]) / result["price_start"] * 100
    )
    result["annual_appreciation_pct"] = (
        (result["price_end"] / result["price_start"]) ** (1 / n_years) - 1
    ) * 100
    result["n_years"] = round(n_years, 2)

    return result


def metro_summary(zip_df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate ZIP-level stats to metro level."""
    agg = (
        zip_df.groupby("Metro")
        .agg(
            zip_count          = ("zip",                      "count"),
            mean_total_pct     = ("total_appreciation_pct",   "mean"),
            sd_total_pct       = ("total_appreciation_pct",   "std"),
            min_total_pct      = ("total_appreciation_pct",   "min"),
            max_total_pct      = ("total_appreciation_pct",   "max"),
            mean_annual_pct    = ("annual_appreciation_pct",  "mean"),
            sd_annual_pct      = ("annual_appreciation_pct",  "std"),
            min_annual_pct     = ("annual_appreciation_pct",  "min"),
            max_annual_pct     = ("annual_appreciation_pct",  "max"),
            mean_price_start   = ("price_start",              "mean"),
            mean_price_end     = ("price_end",                "mean"),
        )
        .reset_index()
        .sort_values("mean_total_pct", ascending=False)
    )
    return agg


def short_metro(name: str) -> str:
    """Shorten metro name for display."""
    mapping = {
        "Houston-The Woodlands-Sugar Land, TX":              "Houston, TX",
        "New York-Newark-Jersey City, NY-NJ-PA":             "New York, NY",
        "Austin-Round Rock-Georgetown, TX":                  "Austin, TX",
        "Los Angeles-Long Beach-Anaheim, CA":                "Los Angeles, CA",
        "Chicago-Naperville-Elgin, IL-IN-WI":                "Chicago, IL",
        "Nashville-Davidson--Murfreesboro--Franklin, TN":    "Nashville, TN",
        "Atlanta-Sandy Springs-Alpharetta, GA":              "Atlanta, GA",
        "San Francisco-Oakland-Berkeley, CA":                "San Francisco, CA",
        "Dallas-Fort Worth-Arlington, TX":                   "Dallas, TX",
        "Washington-Arlington-Alexandria, DC-VA-MD-WV":      "Washington, DC",
        "Phoenix-Mesa-Chandler, AZ":                         "Phoenix, AZ",
        "Seattle-Tacoma-Bellevue, WA":                       "Seattle, WA",
        "Miami-Fort Lauderdale-Pompano Beach, FL":           "Miami, FL",
        "Philadelphia-Camden-Wilmington, PA-NJ-DE-MD":       "Philadelphia, PA",
        "Boston-Cambridge-Newton, MA-NH":                    "Boston, MA",
    }
    return mapping.get(name, name[:35])


def print_summary(summary: pd.DataFrame, start_col, end_col, n_years: float):
    start_str = start_col.strftime("%b %Y")
    end_str   = end_col.strftime("%b %Y")

    print()
    print("=" * 100)
    print(f"  US Housing Appreciation by Metro — ZIP-Level Summary Stats")
    print(f"  Period : {start_str} → {end_str}  ({n_years:.1f} years)")
    print(f"  Metric : middle-third single-family homes (Zillow ZHVI)")
    print("=" * 100)

    # ── Total appreciation table ──────────────────────────────────────────────
    print()
    print("  TOTAL APPRECIATION (%)  —  sorted by mean (high → low)")
    print(f"  {'Metro':<25} {'ZIPs':>5}  {'Mean':>8}  {'Std Dev':>8}  {'Min':>8}  {'Max':>8}  {'Range':>8}")
    print("  " + "-" * 78)
    for _, r in summary.iterrows():
        rng = r.max_total_pct - r.min_total_pct
        print(
            f"  {short_metro(r.Metro):<25} {int(r.zip_count):>5}  "
            f"{r.mean_total_pct:>7.1f}%  {r.sd_total_pct:>7.1f}%  "
            f"{r.min_total_pct:>7.1f}%  {r.max_total_pct:>7.1f}%  {rng:>7.1f}%"
        )

    # ── Annualised appreciation table ─────────────────────────────────────────
    print()
    print("  ANNUAL APPRECIATION (CAGR %)  —  sorted by mean (high → low)")
    sorted_ann = summary.sort_values("mean_annual_pct", ascending=False)
    print(f"  {'Metro':<25} {'ZIPs':>5}  {'Mean':>8}  {'Std Dev':>8}  {'Min':>8}  {'Max':>8}")
    print("  " + "-" * 68)
    for _, r in sorted_ann.iterrows():
        print(
            f"  {short_metro(r.Metro):<25} {int(r.zip_count):>5}  "
            f"{r.mean_annual_pct:>7.2f}%  {r.sd_annual_pct:>7.2f}%  "
            f"{r.min_annual_pct:>7.2f}%  {r.max_annual_pct:>7.2f}%"
        )

    # ── Price levels ─────────────────────────────────────────────────────────
    print()
    print("  AVERAGE ZIP PRICE LEVELS")
    sorted_price = summary.sort_values("mean_price_end", ascending=False)
    print(f"  {'Metro':<25} {'ZIPs':>5}  {'Start price':>12}  {'End price':>12}  {'Change':>10}")
    print("  " + "-" * 72)
    for _, r in sorted_price.iterrows():
        chg = r.mean_price_end - r.mean_price_start
        print(
            f"  {short_metro(r.Metro):<25} {int(r.zip_count):>5}  "
            f"  ${r.mean_price_start:>10,.0f}  ${r.mean_price_end:>10,.0f}  "
            f"  +${chg:>8,.0f}"
        )

    print()
    print("=" * 100)


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Housing appreciation stats by metro/ZIP")
    parser.add_argument("start", nargs="?", default="2020-01",
                        help="Period start YYYY-MM (default: 2020-01)")
    parser.add_argument("end",   nargs="?", default="2025-10",
                        help="Period end   YYYY-MM (default: 2025-10)")
    parser.add_argument("--csv", action="store_true",
                        help="Save ZIP-level and metro-level results to CSV")
    parser.add_argument("--data", default=str(DATA_FILE),
                        help=f"Path to the Zillow price-history file, .csv or .xlsx (default: {DATA_FILE})")
    args = parser.parse_args()

    print(f"\nLoading data from: {args.data}")
    df, date_cols = load_data(args.data)
    print(f"  {len(df):,} ZIP rows  |  {len(date_cols)} monthly columns")

    start_col = nearest_date(date_cols, args.start)
    end_col   = nearest_date(date_cols, args.end)

    if start_col >= end_col:
        print("ERROR: start date must be before end date.")
        sys.exit(1)

    n_years = (end_col - start_col).days / 365.25
    print(f"  Matched period: {start_col.strftime('%b %Y')} → {end_col.strftime('%b %Y')}  ({n_years:.1f} yrs)")

    zip_df  = compute_zip_stats(df, date_cols, start_col, end_col)
    summary = metro_summary(zip_df)

    print_summary(summary, start_col, end_col, n_years)

    if args.csv:
        RESULTS_DIR.mkdir(exist_ok=True)
        zip_out   = RESULTS_DIR / f"housing_price_metro_comparison_zip_appreciation_{args.start}_{args.end}.csv"
        metro_out = RESULTS_DIR / f"housing_price_metro_comparison_metro_summary_{args.start}_{args.end}.csv"

        out_cols = [
            "Metro", "State", "City", "zip", "CountyName",
            "price_start", "price_end",
            "total_appreciation_pct", "annual_appreciation_pct", "n_years",
        ]
        zip_df[out_cols].to_csv(zip_out, index=False)
        summary.to_csv(metro_out, index=False)

        print(f"\n  ZIP-level results  → {zip_out}")
        print(f"  Metro summary      → {metro_out}")

    return zip_df, summary


if __name__ == "__main__":
    zip_df, summary = main()