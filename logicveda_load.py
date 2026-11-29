"""
LogicVeda monthly operations loader
Place this script in the same Documents folder as:
logicveda_monthly_operations_2026_10.csv

Run from Command Prompt:
    py logicveda_load.py

Demo validation rules:
- record_id and client_name must not be blank
- hours_worked must be zero or greater
- project_status must be Completed or In Progress
Rows that fail a rule are written to monthly_rejects with a reason_code.
"""

from pathlib import Path
import pandas as pd
import duckdb

BASE_DIR = Path(__file__).resolve().parent
CSV_FILE = BASE_DIR / "logicveda_monthly_operations_2026_10.csv"
DB_FILE = BASE_DIR / "logicveda_monthly.duckdb"

if not CSV_FILE.exists():
    raise FileNotFoundError(
        f"Cannot find {CSV_FILE.name}. Put the CSV file in the same folder as this script."
    )

# Read the monthly source file.
df = pd.read_csv(CSV_FILE)

print("\nFIRST FIVE ROWS")
print(df.head().to_string(index=False))

print("\nCOLUMN NAMES")
print(df.columns.tolist())

rows_read = len(df)

# Apply explicit demo validation rules and record why a row is set aside.
required_columns = [
    "record_id", "client_name", "service_line", "report_month",
    "hours_worked", "project_status", "revenue_inr"
]
missing_columns = [c for c in required_columns if c not in df.columns]
if missing_columns:
    raise ValueError(f"Required columns missing from CSV: {missing_columns}")

df["hours_worked"] = pd.to_numeric(df["hours_worked"], errors="coerce")
df["revenue_inr"] = pd.to_numeric(df["revenue_inr"], errors="coerce")

def rejection_reason(row):
    reasons = []
    if pd.isna(row["record_id"]) or str(row["record_id"]).strip() == "":
        reasons.append("MISSING_RECORD_ID")
    if pd.isna(row["client_name"]) or str(row["client_name"]).strip() == "":
        reasons.append("MISSING_CLIENT_NAME")
    if pd.isna(row["hours_worked"]):
        reasons.append("INVALID_HOURS_WORKED")
    elif row["hours_worked"] < 0:
        reasons.append("NEGATIVE_HOURS_WORKED")
    if pd.isna(row["revenue_inr"]) or row["revenue_inr"] < 0:
        reasons.append("INVALID_REVENUE")
    if str(row["project_status"]).strip() not in {"Completed", "In Progress"}:
        reasons.append("INVALID_PROJECT_STATUS")
    return "|".join(reasons)

df["reason_code"] = df.apply(rejection_reason, axis=1)
rejects = df[df["reason_code"] != ""].copy()
valid = df[df["reason_code"] == ""].drop(columns=["reason_code"]).copy()

rows_set_aside = len(rejects)

# Create/update DuckDB tables and write a run-log entry.
con = duckdb.connect(str(DB_FILE))
try:
    con.register("valid_month_df", valid)
    con.register("rejects_df", rejects)

    # One SQL command loads all validated rows into the monthly table.
    con.execute("""
        CREATE OR REPLACE TABLE monthly_data AS
        SELECT * FROM valid_month_df
    """)

    con.execute("""
        CREATE TABLE IF NOT EXISTS monthly_rejects (
            record_id VARCHAR,
            client_name VARCHAR,
            service_line VARCHAR,
            report_month VARCHAR,
            hours_worked DOUBLE,
            project_status VARCHAR,
            revenue_inr DOUBLE,
            reason_code VARCHAR
        )
    """)
    con.execute("DELETE FROM monthly_rejects WHERE report_month = '2026-10'")
    con.execute("""
        INSERT INTO monthly_rejects
        SELECT * FROM rejects_df
    """)

    con.execute("""
        CREATE TABLE IF NOT EXISTS run_log (
            filename VARCHAR,
            report_month VARCHAR,
            rows_read INTEGER,
            rows_loaded INTEGER,
            rows_set_aside INTEGER,
            run_timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Keep one run-log row for this file if the script is run again.
    con.execute(
        "DELETE FROM run_log WHERE filename = ?",
        [CSV_FILE.name]
    )
    rows_loaded = con.execute(
        "SELECT COUNT(*) FROM monthly_data"
    ).fetchone()[0]

    con.execute("""
        INSERT INTO run_log
            (filename, report_month, rows_read, rows_loaded, rows_set_aside)
        VALUES (?, ?, ?, ?, ?)
    """, [
        CSV_FILE.name, "2026-10", rows_read, rows_loaded, rows_set_aside
    ])

    check = rows_read == rows_loaded + rows_set_aside
    print("\nLOAD SUMMARY")
    print(f"Rows read:       {rows_read}")
    print(f"Rows loaded:     {rows_loaded}")
    print(f"Rows set aside:  {rows_set_aside}")
    print(f"Reconciliation:  {rows_read} = {rows_loaded} + {rows_set_aside}")
    print(f"Check passed:    {check}")

    print("\nRUN LOG")
    print(con.execute("SELECT * FROM run_log").df().to_string(index=False))

    print("\nSET-ASIDE ROWS AND REASONS")
    print(con.execute("""
        SELECT record_id, client_name, reason_code
        FROM monthly_rejects
        ORDER BY record_id
    """).df().to_string(index=False))

    if not check:
        raise RuntimeError("Row-count reconciliation failed. Review the output.")
finally:
    con.close()

print(f"\nSUCCESS. DuckDB database saved as: {DB_FILE.name}")
