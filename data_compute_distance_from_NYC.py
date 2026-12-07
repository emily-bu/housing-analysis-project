# -*- coding: utf-8 -*-
"""
Created on Sun Jan 18 12:53:41 2026

@author: yishe

computer distance from NYC.py computes the straight-line (great-circle) distance from each ZIP code in a list to downtown NYC and 
    writes the results to a CSV.

Step by step
haversine(lat1, lon1, lat2, lon2) (lines 13–19): returns the great-circle distance in miles between two lat/lon points 
    (Earth radius 3958.8 mi).

Target (line 22): NYC center, hardcoded as 40.7128, -74.0060.

Inputs (lines 25–30):

uszips.csv — full US ZIP database from simplemaps.com, used as a lookup (columns zip, lat, lng, city, state_id).
nyzipdata.csv — the batch of ZIPs to process; the RegionName column (Zillow-style naming) supplies the list.
Loop (lines 34–47): for each ZIP, look it up in uszips.csv, grab its lat/lon/city/state, compute the haversine 
    distance to NYC, and collect ZIP, City, State, Distance to NYC (miles) (rounded to 2 decimals). ZIPs not found 
    in uszips.csv are silently skipped.

Output (lines 50–54): prints the result DataFrame and saves it to nyzipdistance.csv.

Notes
int(zip_code) drops leading zeros — fine here since NY-area ZIPs start with 1, but it would mismatch Northeast ZIPs like 07922.
Distance is as-the-crow-flies from a single point, not driving distance or distance to the metro boundary.
Pandas dependency is minor — the loop with df[df['zip'] == ...] is an O(n²)-ish scan, but fine for a few hundred ZIPs.

uszips.csv — downloaded from the internet
Source: downloaded from simplemaps.com (US Zip Codes Database, "basic" edition v1.92) 
nyzipdata.csv
From how it's used (line 30: nyzips['RegionName']), it was a Zillow-style export — RegionName is the column Zillow 
    uses for ZIP codes in its ZHVI files — most likely a filtered list of NY-area ZIP codes the user created or 
    downloaded from Zillow research data. 



"""

import pandas as pd
import numpy as np
from math import radians, sin, cos, sqrt, atan2
from pathlib import Path

# Paths resolved from this script's location, not the CWD
REPO_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_DIR / "data"
USZIPS_CSV = DATA_DIR / "raw" / "census_data" / "zip_data" / "simplemaps_uszips_basicv1.92" / "uszips.csv"
ZIP_ZHVI_CSV = DATA_DIR / "raw" / "Zip_zhvi_uc_sfr_tier_0.33_0.67_sm_sa_month.csv"
TARGET_METRO = "New York-Newark-Jersey City"

# Haversine function for distance in miles
def haversine(lat1, lon1, lat2, lon2):
    R = 3958.8  # Earth's radius in miles
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2)**2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2)**2
    c = 2 * atan2(sqrt(a), sqrt(1 - a))
    return R * c

# Target point: NYC center (lat, lon)
target_lat, target_lon = 40.7128, -74.0060

# Load ZIP lat/lon lookup (simplemaps.com/data/us-zips)
df = pd.read_csv(USZIPS_CSV)  # columns: 'zip', 'lat', 'lng', 'city', 'state_id'

# Batch of ZIP codes: RegionName of every Zillow zip-level row in the NYC metro
nyzips = pd.read_csv(ZIP_ZHVI_CSV, dtype={'RegionName': str})
nyzips = nyzips[nyzips['Metro'].astype(str).str.startswith(TARGET_METRO)]
zip_batch = nyzips['RegionName']

# Filter and calculate
results = []
for zip_code in zip_batch:
    row = df[df['zip'] == int(zip_code)]  # Match ZIP
    if not row.empty:
        zip_lat = row['lat'].iloc[0]
        zip_lon = row['lng'].iloc[0]
        city = row['city'].iloc[0]
        state = row['state_id'].iloc[0]
        dist = haversine(zip_lat, zip_lon, target_lat, target_lon)
        results.append({
            'ZIP': zip_code,
            'City': city,
            'State': state,
            'Distance to NYC (miles)': round(dist, 2)
        })

# Output as DataFrame
result_df = pd.DataFrame(results)
print(result_df)

output_file = DATA_DIR / 'nyzipdistance.csv'
result_df.to_csv(output_file, index=False)