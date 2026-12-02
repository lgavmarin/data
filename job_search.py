import json
import os
import re
import time
import pandas as pd
import gspread
from jobspy import scrape_jobs

# 1. Authenticate Google Sheets (Service Account for GitHub Actions, Colab fallback locally)
if os.environ.get("GCP_SERVICE_ACCOUNT_JSON"):
    creds_dict = json.loads(os.environ["GCP_SERVICE_ACCOUNT_JSON"])
    gc = gspread.service_account_from_dict(creds_dict)
else:
    from google.colab import auth
    from google.auth import default

    auth.authenticate_user()
    creds, _ = default()
    gc = gspread.authorize(creds)

# 2. Open existing 'Job_Tracker_Brenton' spreadsheet & configure 'Raw_Jobs' tab
SHEET_NAME = "Job_Tracker_Brenton"
try:
    spreadsheet = gc.open(SHEET_NAME)
    print(f"Opened existing spreadsheet: '{SHEET_NAME}'")
except gspread.SpreadsheetNotFound:
    spreadsheet = gc.create(SHEET_NAME)
    print(f"Created new spreadsheet: '{SHEET_NAME}'")

raw_sheet = spreadsheet.sheet1
if raw_sheet.title != "Raw_Jobs":
    raw_sheet.update_title("Raw_Jobs")

# Keep columns A:I managed by script; column J ('my score (5 max)') remains yours to edit
MANAGED_HEADERS = [
    "date_posted", "title", "company", "location",
    "min_amount", "max_amount", "site", "job_url", "status"
]
raw_sheet.update(values=[MANAGED_HEADERS], range_name="A1:I1")
if not raw_sheet.acell("J1").value:
    raw_sheet.update(values=[["my score (5 max)"]], range_name="J1")


def normalize_key(title: str, company: str) -> tuple[str, str]:
    """Normalize title and company to deduplicate identical jobs across Indeed & Glassdoor."""
    t = re.sub(r"[^a-z0-9\s]", "", str(title).lower()).strip()
    t = re.sub(r"\s+", " ", t)
    c = re.sub(r"\b(inc|ltd|llc|corp|corporation|co|incorporated|limited)\b", "", str(company).lower())
    c = re.sub(r"[^a-z0-9\s]", "", c).strip()
    c = re.sub(r"\s+", " ", c)
    return (t, c)


# Read existing URLs & (title, company) pairs so duplicates across sites are skipped
raw_records = raw_sheet.get_all_records()
existing_urls = {row.get("job_url") for row in raw_records if row.get("job_url")}
existing_title_company = {
    normalize_key(row.get("title", ""), row.get("company", ""))
    for row in raw_records
    if row.get("title") and row.get("company")
}

# 3. Targeted MedTech, Diagnostics & Life-Sciences Quality Search Queries
SEARCH_QUERIES = [
    '"Director of Quality" OR "Associate Director, Quality" OR "Associate Director of Quality"',
    '"Quality Engineering Manager" OR "Product Quality Engineering" OR "Product Quality Manager"',
    '"Quality Systems" OR "Design Assurance" OR "Design Quality"',
    '"Quality Planning" OR "Quality Strategy" OR "Quality Compliance"',
    '"Principal Quality Engineer" OR "Staff Quality Engineer"',
    '"Supplier Quality" ("Medical" OR "Device" OR "Diagnostics" OR "FDA")',
    '"Quality Assurance" ("Medical Device" OR "Diagnostics" OR "ISO 13485" OR "Combination Product")',
]

all_jobs_list = []

for q in SEARCH_QUERIES:
    print(f"Searching: {q}...")
    batch = scrape_jobs(
        site_name=["indeed", "glassdoor"],
        search_term=q,
        location="San Carlos, CA",
        distance=30,
        results_wanted=30,
        hours_old=336,
        country_indeed="USA"
    )
    if not batch.empty:
        all_jobs_list.append(batch)
    time.sleep(2)

if all_jobs_list:
    jobs = pd.concat(all_jobs_list, ignore_index=True)
    jobs = jobs.drop_duplicates(subset=["job_url"]).copy()
    jobs["_dedup_key"] = jobs.apply(lambda r: normalize_key(r.get("title", ""), r.get("company", "")), axis=1)
    jobs = jobs.sort_values(by=["site"], ascending=False).drop_duplicates(subset=["_dedup_key"]).copy()
else:
    jobs = pd.DataFrame()

# 4. High-Signal Pre-Filter Tuned to Your '5' Matches
if not jobs.empty:
    initial_count = len(jobs)

    EXCLUDE_TITLE_REGEX = (
        r"\b(?:junior|jr\.?|intern|internship|technician|tech|inspector|coordinator|specialist|"
        r"entry[- ]level|co-op|software qa|qa automation|sdet|selenium|cypress|playwright|"
        r"service desk|it quality|data quality|autonomous|cmm|cyclotron|beverage|"
        r"game|gaming|food|restaurant|hospitality|construction|retail|sales|recruiter|"
        r"nurse|physician|medical director|security|people operations|enterprise risk|"
        r"consumer banking|aerospace|power|battery|ups|document control|"
        r"quality control|clinical development|non-clinical)\b"
    )
    not_excluded_title = ~jobs["title"].str.contains(EXCLUDE_TITLE_REGEX, case=False, na=False, regex=True)

    EXCLUDE_COMPANY_REGEX = (
        r"\b(?:sanmina|valley services|kairos power|bloom energy|honeywell|google|spacex|"
        r"crowe|central garden|hively|wing|safeway|flex|lam research|form energy|"
        r"nvidia|juul|stanford university)\b"
    )
    not_excluded_company = ~jobs["company"].str.contains(EXCLUDE_COMPANY_REGEX, case=False, na=False, regex=True)

    EXCLUDE_LOCATION_REGEX = r"\b(?:richmond|berkeley|oakland|emeryville|alameda|pleasanton|livermore|santa rosa|marin)\b"
    is_remote_or_hybrid = (
        jobs["location"].str.contains(r"\b(?:remote|hybrid)\b", case=False, na=False, regex=True)
        | jobs["title"].str.contains(r"\b(?:remote|hybrid)\b", case=False, na=False, regex=True)
    )
    good_commute = is_remote_or_hybrid | ~jobs["location"].str.contains(EXCLUDE_LOCATION_REGEX, case=False, na=False, regex=True)

    REQUIRE_ROLE_REGEX = (
        r"\b(?:quality|qms|design assurance|design quality|regulatory|compliance|"
        r"capa|supplier quality)\b"
    )
    has_quality_focus = jobs["title"].str.contains(REQUIRE_ROLE_REGEX, case=False, na=False, regex=True)

    REQUIRE_LEVEL_REGEX = (
        r"\b(?:director|associate director|vp|vice president|head|manager|mgr|"
        r"principal|staff|senior|sr\.?|lead)\b"
    )
    has_senior_level = jobs["title"].str.contains(REQUIRE_LEVEL_REGEX, case=False, na=False, regex=True)

    desc_series = jobs["description"].fillna("").str.strip()
    MEDTECH_DESC_REGEX = (
        r"\b(?:medical device|medical devices|medtech|iso 13485|21 cfr|qmsr|510\(k\)|pma|"
        r"iso 14971|eu mdr|mdr|ivd|in vitro|diagnostic|diagnostics|surgical|catheter|"
        r"biocompatibility|sterilization|iec 62304|fda|design control|design controls|"
        r"combination product|combination products|biologics|pharma|pharmaceutical)\b"
    )
    has_medtech_desc = (desc_series == "") | desc_series.str.contains(MEDTECH_DESC_REGEX, case=False, na=False, regex=True)

    max_sal = pd.to_numeric(jobs["max_amount"], errors="coerce")
    meets_salary = max_sal.isna() | (max_sal >= 160000) | ((max_sal >= 80) & (max_sal <= 350))

    candidates = jobs[
        not_excluded_title
        & not_excluded_company
        & good_commute
        & has_quality_focus
        & has_senior_level
        & has_medtech_desc
        & meets_salary
    ].copy()
    print(f"Scraped {initial_count} unique jobs -> {len(candidates)} passed pre-filters.")

    is_new_url = ~candidates["job_url"].isin(existing_urls)
    is_new_role = ~candidates["_dedup_key"].isin(existing_title_company)
    new_candidates = candidates[is_new_url & is_new_role].copy()

    if not new_candidates.empty:
        new_candidates["date_posted"] = pd.to_datetime(
            new_candidates["date_posted"], errors="coerce"
        ).dt.strftime("%Y-%m-%d").fillna("")

        new_candidates = new_candidates.sort_values(by=["date_posted"], ascending=False)

        raw_to_save = new_candidates.copy()
        raw_to_save["status"] = "New"
        raw_to_save = raw_to_save.reindex(columns=MANAGED_HEADERS).fillna("").astype(str)

        raw_sheet.insert_rows(
            raw_to_save.values.tolist(),
            row=2,
            value_input_option="USER_ENTERED"
        )
        print(f"Inserted {len(new_candidates)} new jobs at the top of 'Raw_Jobs'.")
    else:
        print("No brand-new jobs found beyond what is already in 'Raw_Jobs'.")

    total_rows = len(raw_sheet.get_all_values())
    if total_rows > 2:
        raw_sheet.sort((1, "des"), range=f"A2:J{total_rows}")
        print("Sorted 'Raw_Jobs' by date_posted (newest first).")

    print(f"\nDone! Open your spreadsheet: {spreadsheet.url}")
else:
    print("No jobs returned from search.")
