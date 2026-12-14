"""
Write the mechanical parts of the Power BI semantic model (TMDL).

    python ai-reference/tools/build_semantic_model.py

Reads the star-schema tables from data/kitapay.duckdb (built by run_all.py) and
writes, under powerbi/KitaPayFraudOps.SemanticModel/definition/:

    database.tmdl, model.tmdl, expressions.tmdl, relationships.tmdl
    tables/<one file per data table>.tmdl

It does NOT touch the hand-written tables, which hold the actual thinking:
    tables/_Measures.tmdl              every DAX measure, with descriptions
    tables/Risk Score Threshold.tmdl   what-if parameter
    tables/Trend Metric.tmdl           field parameter

Why generate? Column lists, data types and Power Query steps are repetitive and
easy to get subtly wrong by hand. Measures are the opposite, so they stay manual.
Every id (lineageTag) is derived from the object's name, so re-running the
script gives identical files and clean git diffs.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent.parent  # ai-reference/
SM = HERE / "powerbi" / "KitaPayFraudOps.SemanticModel"
DEF = SM / "definition"
NS = uuid.UUID("6f1c2b52-5a4e-4d2b-9d7c-4b1f0e7a9c11")

HAND_WRITTEN_TABLES = ["_Measures", "Risk Score Threshold", "Trend Metric"]
DEFAULT_DATA_FOLDER = "C:\\KitaPay\\ai-reference\\data\\model\\"  # placeholder; set your own

TABLE_DESCRIPTIONS = {
    "fact_transactions": "One row per wallet transaction (Jun-Nov 2026), with its risk score and confirmed-fraud label.",
    "fact_alerts": "One row per production alert (duplicates removed). An alert is raised when risk score >= 30.",
    "fact_cases": "One row per case worked by the fraud ops team: queue, analyst, timings, SLA, outcome, recovery.",
    "fact_rule_hits": "One row per transaction per rule that fired. Used for rule-level precision.",
    "dim_date": "Calendar, marked as the model's date table.",
    "dim_user": "Wallet users. Used for the Account 360 drill-through.",
    "dim_merchant": "Merchants for QR and bill payments. 'N/A' for non-merchant transactions.",
    "dim_location": "Malaysian states and regions (the user's home state).",
    "dim_channel": "App or web.",
    "dim_typology": "Fraud type, or 'Not fraud'.",
    "dim_risk_band": "Low / Medium / High / Critical, with score range and SLA target.",
    "dim_rule": "The eight detection rules, their weights and which queue they feed.",
    "dim_analyst": "Fraud analysts, their shift and tenure.",
    "dim_device_link": "Which devices each user has linked, and how many accounts share each device.",
}

# Columns to hide from report authors: keys that should be used via a dimension
HIDE = {
    "fact_transactions": {"date", "user_id", "merchant_id", "state", "channel", "fraud_typology", "risk_band", "alert_id"},
    "fact_alerts": {"date", "user_id", "state", "channel", "fraud_typology", "risk_band", "primary_rule_id"},
    "fact_cases": {"date", "user_id", "state", "channel", "fraud_typology", "risk_band", "analyst_id", "closed_date", "alert_id"},
    "fact_rule_hits": {"date", "user_id", "state", "channel", "fraud_typology", "risk_band", "rule_id"},
    "dim_location": {"sort_order"}, "dim_channel": {"sort_order"}, "dim_typology": {"sort_order"},
    "dim_risk_band": {"sort_order"}, "dim_date": {"date_key"},
}
SORT_BY = {
    ("dim_date", "month_label"): "month_start",
    ("dim_date", "weekday_name"): "weekday_num",
    ("dim_location", "state"): "sort_order",
    ("dim_channel", "channel"): "sort_order",
    ("dim_typology", "fraud_typology"): "sort_order",
    ("dim_risk_band", "risk_band"): "sort_order",
}
MONEY = {"amount_myr", "loss_myr", "recovered_myr"}

# (from table.column, to table.column, active?)
RELATIONSHIPS = [
    *[(f, "date", "dim_date", "date", True) for f in ("fact_transactions", "fact_alerts", "fact_cases", "fact_rule_hits")],
    *[(f, "user_id", "dim_user", "user_id", True) for f in ("fact_transactions", "fact_alerts", "fact_cases", "fact_rule_hits")],
    *[(f, "state", "dim_location", "state", True) for f in ("fact_transactions", "fact_alerts", "fact_cases", "fact_rule_hits")],
    *[(f, "channel", "dim_channel", "channel", True) for f in ("fact_transactions", "fact_alerts", "fact_cases", "fact_rule_hits")],
    *[(f, "fraud_typology", "dim_typology", "fraud_typology", True) for f in ("fact_transactions", "fact_alerts", "fact_cases", "fact_rule_hits")],
    *[(f, "risk_band", "dim_risk_band", "risk_band", True) for f in ("fact_transactions", "fact_alerts", "fact_cases", "fact_rule_hits")],
    ("fact_transactions", "merchant_id", "dim_merchant", "merchant_id", True),
    ("fact_rule_hits", "rule_id", "dim_rule", "rule_id", True),
    ("fact_alerts", "primary_rule_id", "dim_rule", "rule_id", True),
    ("fact_cases", "analyst_id", "dim_analyst", "analyst_id", True),
    # Inactive: count cases by the day they were CLOSED (used with USERELATIONSHIP)
    ("fact_cases", "closed_date", "dim_date", "date", False),
    ("dim_device_link", "user_id", "dim_user", "user_id", True),
]


def tag(*parts: str) -> str:
    return str(uuid.uuid5(NS, "/".join(parts)))


def q(name: str) -> str:
    """Quote a TMDL name if it has spaces or special characters."""
    return name if name.replace("_", "").isalnum() else "'" + name.replace("'", "''") + "'"


def types_for(duck_type: str, column: str):
    """DuckDB type -> (TMDL dataType, Power Query type, formatString, summarizeBy)."""
    t = duck_type.upper()
    if t == "VARCHAR":
        return "string", "type text", None, "none"
    if t == "BOOLEAN":
        return "boolean", "type logical", None, "none"
    if t == "DATE":
        return "dateTime", "type date", "dd mmm yyyy", "none"
    if t.startswith("TIMESTAMP"):
        return "dateTime", "type datetime", "dd mmm yyyy hh:nn", "none"
    if column in MONEY:
        return "decimal", "Currency.Type", "#,0.00", "sum"
    if t.startswith("DECIMAL") or t == "DOUBLE":
        return "double", "type number", "#,0.0", "none"
    return "int64", "Int64.Type", "0", "none"


def table_tmdl(con: duckdb.DuckDBPyConnection, table: str) -> str:
    cols = con.sql(f"DESCRIBE {table}").fetchall()
    out = [f"/// {TABLE_DESCRIPTIONS[table]}", f"table {table}", f"\tlineageTag: {tag(table)}"]
    if table == "dim_date":
        out.append("\tdataCategory: Time")  # with isKey on [date] this marks it as the date table
    out.append("")
    m_types = []
    for name, duck_type, *_ in cols:
        dtype, mtype, fmt, summ = types_for(duck_type, name)
        m_types.append(f'{{"{name}", {mtype}}}')
        out.append(f"\tcolumn {q(name)}")
        out.append(f"\t\tdataType: {dtype}")
        if table == "dim_date" and name == "date":
            out.append("\t\tisKey")
        if name in HIDE.get(table, set()):
            out.append("\t\tisHidden")
        if fmt:
            out.append(f"\t\tformatString: {fmt}")
        out.append(f"\t\tlineageTag: {tag(table, name)}")
        out.append(f"\t\tsummarizeBy: {summ}")
        out.append(f"\t\tsourceColumn: {name}")
        if (table, name) in SORT_BY:
            out.append(f"\t\tsortByColumn: {SORT_BY[(table, name)]}")
        if table == "dim_location" and name == "state_for_map":
            out.append("\t\tdataCategory: StateOrProvince")
        out.append("")
        out.append("\t\tannotation SummarizationSetBy = Automatic")
        if dtype == "dateTime" and mtype == "type date":
            out.append("")
            out.append("\t\tannotation UnderlyingDateTimeDataType = Date")
        out.append("")
    m = [
        "let",
        f'    Source = Csv.Document(File.Contents(DataFolder & "{table}.csv"), '
        '[Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),',
        "    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),",
        "    // en-US culture so dates (yyyy-mm-dd) and decimals (.) parse the same on every PC",
        "    Typed = Table.TransformColumnTypes(Promoted, {",
        *[f"        {t}," for t in m_types[:-1]],
        f"        {m_types[-1]}",
        '    }, "en-US")',
        "in",
        "    Typed",
    ]
    out.append(f"\tpartition {table} = m")
    out.append("\t\tmode: import")
    out.append("\t\tsource =")
    out.extend("\t\t\t\t" + line for line in m)
    out.append("")
    out.append("\tannotation PBI_ResultType = Table")
    out.append("")
    return "\n".join(out)


def main() -> None:
    con = duckdb.connect(str(HERE / "data" / "kitapay.duckdb"), read_only=True)
    (DEF / "tables").mkdir(parents=True, exist_ok=True)
    data_tables = list(TABLE_DESCRIPTIONS)

    for t in data_tables:
        (DEF / "tables" / f"{t}.tmdl").write_text(table_tmdl(con, t), encoding="utf-8")

    (DEF / "database.tmdl").write_text("database\n\tcompatibilityLevel: 1600\n\n", encoding="utf-8")

    order = ["DataFolder", *data_tables]
    model = [
        "model Model",
        "\tculture: en-US",
        "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
        "\tsourceQueryCulture: en-US",
        "\tdataAccessOptions",
        "\t\tlegacyRedirects",
        "\t\treturnErrorValuesAsNull",
        "",
        # 0 = auto date/time OFF. Leaving it on makes Desktop add a hidden date
        # table for every date column, which bloats the model and confuses DAX.
        "annotation __PBI_TimeIntelligenceEnabled = 0",
        "",
        "annotation PBI_QueryOrder = [" + ",".join(f'"{x}"' for x in order) + "]",
        "",
        'annotation PBI_ProTooling = ["DevMode"]',
        "",
        *[f"ref table {q(t)}" for t in [*HAND_WRITTEN_TABLES, *data_tables]],
        "",
    ]
    (DEF / "model.tmdl").write_text("\n".join(model), encoding="utf-8")

    expr = [
        "/// Folder that holds the model CSVs (ai-reference/data/model/). Change it in",
        "/// Transform data > Edit parameters. It must end with a backslash.",
        f'expression DataFolder = "{DEFAULT_DATA_FOLDER}" meta [IsParameterQuery = true, Type = "Text", IsParameterQueryRequired = true]',
        f"\tlineageTag: {tag('DataFolder')}",
        "",
        "\tannotation PBI_ResultType = Text",
        "",
    ]
    (DEF / "expressions.tmdl").write_text("\n".join(expr), encoding="utf-8")

    rel = []
    for f, fc, d, dc, active in RELATIONSHIPS:
        rel.append(f"relationship {tag('rel', f, fc, d, dc)}")
        if not active:
            rel.append("\tisActive: false")
        rel.append(f"\tfromColumn: {q(f)}.{q(fc)}")
        rel.append(f"\ttoColumn: {q(d)}.{q(dc)}")
        rel.append("")
    (DEF / "relationships.tmdl").write_text("\n".join(rel), encoding="utf-8")

    missing = [t for t in HAND_WRITTEN_TABLES if not (DEF / "tables" / f"{t}.tmdl").exists()]
    print(f"Wrote {len(data_tables)} tables, {len(RELATIONSHIPS)} relationships to {DEF}")
    if missing:
        print(f"  note: hand-written tables not found yet: {missing}")


if __name__ == "__main__":
    main()
