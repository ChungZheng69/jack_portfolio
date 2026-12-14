"""
Rebuild everything from scratch: data -> SQL -> Power BI model files -> website data.

    python ai-reference/run_all.py              # full rebuild (~1 minute)
    python ai-reference/run_all.py --skip-data  # reuse data/raw, rerun SQL only
    python ai-reference/run_all.py --questions  # also print the 05 analysis answers

Needs: Python 3.10+, pandas, numpy, duckdb  (pip install pandas numpy duckdb)
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
SQL_STEPS = ["01_staging.sql", "02_detection_rules.sql", "03_risk_score.sql", "04_star_schema.sql"]


def show(con: duckdb.DuckDBPyConnection, title: str, query: str) -> None:
    print(f"\n{title}")
    print(con.sql(query))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-data", action="store_true", help="reuse data/raw instead of regenerating")
    ap.add_argument("--questions", action="store_true", help="print the results of sql/05")
    args = ap.parse_args()

    os.chdir(HERE)  # every SQL file uses paths relative to ai-reference/

    if not args.skip_data:
        print("== 1/4 Generating synthetic data")
        subprocess.run([sys.executable, str(HERE / "data" / "generate_data.py")], check=True)

    print("\n== 2/4 Running SQL in DuckDB")
    (HERE / "data" / "model").mkdir(parents=True, exist_ok=True)
    db = HERE / "data" / "kitapay.duckdb"
    db.unlink(missing_ok=True)
    con = duckdb.connect(str(db))
    for step in SQL_STEPS:
        t0 = time.time()
        con.execute((HERE / "sql" / step).read_text())
        print(f"  {step:<26} ok  {time.time() - t0:5.1f}s")

    print("\n== 3/4 Checks")
    show(con, "Data cleaning applied (stg_quality_log):",
         "SELECT * FROM stg_quality_log")
    show(con, "Row counts:", """
        SELECT 'fact_transactions' AS table_name, COUNT(*) AS row_count FROM fact_transactions UNION ALL
        SELECT 'fact_alerts', COUNT(*) FROM fact_alerts UNION ALL
        SELECT 'fact_cases', COUNT(*) FROM fact_cases UNION ALL
        SELECT 'fact_rule_hits', COUNT(*) FROM fact_rule_hits UNION ALL
        SELECT 'dim_user', COUNT(*) FROM dim_user UNION ALL
        SELECT 'dim_merchant', COUNT(*) FROM dim_merchant UNION ALL
        SELECT 'dim_device_link', COUNT(*) FROM dim_device_link""")
    show(con, "Fraud rate (confirmed fraud, Jun-Nov 2026):", """
        SELECT COUNT(*) AS transactions,
               SUM(is_fraud::INT) AS fraud_txns,
               ROUND(100.0 * SUM(is_fraud::INT) / COUNT(*), 2) AS fraud_rate_pct,
               ROUND(10000.0 * SUM(is_fraud::INT) / COUNT(*), 1) AS fraud_rate_bps,
               SUM(loss_myr) AS gross_loss_myr
        FROM fact_transactions""")
    show(con, "SQL back-test vs production alerts (should be almost all 'Match'):", """
        SELECT recon_status, reason, COUNT(*) AS txns
        FROM recon_backtest_vs_production GROUP BY ALL ORDER BY txns DESC""")

    # Every fact key must exist in its dimension, or Power BI shows (Blank) rows
    checks = [
        ("fact_transactions", "state", "dim_location", "state"),
        ("fact_transactions", "channel", "dim_channel", "channel"),
        ("fact_transactions", "fraud_typology", "dim_typology", "fraud_typology"),
        ("fact_transactions", "risk_band", "dim_risk_band", "risk_band"),
        ("fact_transactions", "date", "dim_date", "date"),
        ("fact_transactions", "user_id", "dim_user", "user_id"),
        ("fact_transactions", "merchant_id", "dim_merchant", "merchant_id"),
        ("fact_cases", "analyst_id", "dim_analyst", "analyst_id"),
        ("fact_rule_hits", "rule_id", "dim_rule", "rule_id"),
    ]
    bad = 0
    for fact, col, dim, key in checks:
        n = con.sql(f"SELECT COUNT(*) FROM {fact} WHERE {col} IS NULL "
                    f"OR {col} NOT IN (SELECT {key} FROM {dim})").fetchall()[0][0]
        bad += n
        if n:
            print(f"  !! {n} rows in {fact}.{col} have no match in {dim}")
    print(f"\nKey integrity: {'OK, no orphan keys' if bad == 0 else f'{bad} orphan rows'}")

    if args.questions:
        sql = (HERE / "sql" / "05_analysis_questions.sql").read_text()
        for block in re.split(r"\n-- ANSWER:.*?(?=\n\n|\n-- Q|\Z)", sql, flags=re.S):
            lines = block.strip().splitlines()
            title = next((ln for ln in lines if ln.startswith("-- Q")), None)
            body = "\n".join(ln for ln in lines if not ln.startswith("--")).strip()
            if title and body:
                show(con, title, body)
    con.close()

    print("\n== 4/4 Building website data")
    site_builder = HERE / "tools" / "build_site_data.py"
    if site_builder.exists():
        subprocess.run([sys.executable, str(site_builder)], check=True)
    else:
        print("  (tools/build_site_data.py not found, skipped)")
    print("\nDone. Power BI model files are in ai-reference/data/model/")


if __name__ == "__main__":
    main()
