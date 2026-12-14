"""Build the small JSON file the static website reads (site/data/kitapay.json).

The site never ships raw transactions. Instead it gets a handful of
pre-aggregated "cubes": counts and sums at the grain of the five global
filters (month, fraud type, channel, state, risk band) plus, for each chart,
one extra breakdown (week, hour, account age, ...). Because every number is an
additive count or sum, the browser can re-filter and re-aggregate any cube
instantly and the totals still match the SQL and Power BI.

Non-additive numbers (medians, distinct counts) are left out on purpose or,
for analyst shifts, shipped at a fixed grain and labelled in the UI.

Run by run_all.py; can also be run alone after the DuckDB file exists:
    python ai-reference/tools/build_site_data.py
"""
from __future__ import annotations

import json
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parents[1]
DB = HERE / "data" / "kitapay.duckdb"
OUT = HERE / "site" / "data" / "kitapay.json"

FILTER_DIMS = ["m", "typ", "ch", "st", "band"]
FILTER_SQL = {
    "m": "strftime(date, '%Y-%m')",
    "typ": "fraud_typology",
    "ch": "channel",
    "st": "state",
    "band": "risk_band",
}


def rows(con, sql):
    return con.sql(sql).fetchall()


def cube(con, dicts, sql, dims, measures):
    """Run an aggregate query and encode dimension values as small integers."""
    out = []
    for r in rows(con, sql):
        enc = []
        for d, v in zip(dims, r[: len(dims)]):
            if d in dicts:
                if v not in dicts[d]:
                    dicts[d].append(v)
                enc.append(dicts[d].index(v))
            else:
                enc.append(v)
        for v in r[len(dims):]:
            v = float(v or 0)
            enc.append(int(v) if v.is_integer() else round(v, 2))
        out.append(enc)
    return {"cols": dims + measures, "rows": out}


def main() -> None:
    con = duckdb.connect(str(DB), read_only=True)

    # Dimension dictionaries in display order (filters and legends use this order).
    dicts = {
        "m": [r[0] for r in rows(con, "SELECT DISTINCT strftime(date,'%Y-%m') FROM fact_transactions ORDER BY 1")],
        "typ": [r[0] for r in rows(con, "SELECT fraud_typology FROM dim_typology ORDER BY sort_order")],
        "ch": [r[0] for r in rows(con, "SELECT channel FROM dim_channel ORDER BY sort_order")],
        "st": [r[0] for r in rows(con, "SELECT state FROM dim_location ORDER BY sort_order")],
        "band": [r[0] for r in rows(con, "SELECT risk_band FROM dim_risk_band ORDER BY sort_order")],
        "wk": [], "hour": list(range(24)),
        "age": [r[0] for r in rows(con, "SELECT DISTINCT account_age_band FROM fact_transactions ORDER BY 1")],
        "dev": ["Known device", "New device (<24h)", "Not captured"],
        "rule": [r[0] for r in rows(con, "SELECT rule_id FROM dim_rule ORDER BY rule_id")],
        "shift": ["Day", "Night"],
        "speed": [r[0] for r in rows(con, "SELECT DISTINCT age_bucket FROM fact_cases ORDER BY 1")],
        "tenure": ["0-5 months", "6-17 months", "18+ months", "Unknown"],
        "queue": [r[0] for r in rows(con, "SELECT DISTINCT queue FROM dim_rule ORDER BY 1")],
    }
    dicts["wk"] = [str(r[0]) for r in rows(con, "SELECT DISTINCT date_trunc('week', date)::DATE FROM fact_transactions ORDER BY 1")]
    F = ", ".join(f"{FILTER_SQL[d]} AS {d}" for d in FILTER_DIMS)
    G = ", ".join(str(i + 1) for i in range(len(FILTER_DIMS)))

    cubes = {}
    # Weekly volume, fraud, loss and production alerts. Weeks are split at month
    # edges (the month is part of the key) so month filters stay exact.
    cubes["week"] = cube(con, dicts, f"""
        WITH t AS (
            SELECT {F}, date_trunc('week', date)::DATE::VARCHAR AS wk,
                   COUNT(*) AS txns, SUM(amount_myr) AS value, SUM(is_fraud::INT) AS fraud,
                   SUM(loss_myr) AS loss, SUM(recovered_myr) AS recovered, 0 AS alerts, 0 AS tp
            FROM fact_transactions GROUP BY {G}, 6
            UNION ALL
            SELECT {F}, date_trunc('week', date)::DATE::VARCHAR, 0, 0, 0, 0, 0,
                   COUNT(*), SUM(is_fraud::INT)
            FROM fact_alerts GROUP BY {G}, 6
        )
        SELECT m, typ, ch, st, band, wk, SUM(txns), SUM(value), SUM(fraud), SUM(loss),
               SUM(recovered), SUM(alerts), SUM(tp)
        FROM t GROUP BY ALL ORDER BY ALL""",
        FILTER_DIMS + ["wk"], ["txns", "value", "fraud", "loss", "recovered", "alerts", "tp"])

    for name, expr in [("hour", "txn_hour"), ("age", "account_age_band"), ("dev", "device_status")]:
        cubes[name] = cube(con, dicts, f"""
            SELECT {F}, {expr}, COUNT(*), SUM(is_fraud::INT)
            FROM fact_transactions GROUP BY ALL ORDER BY ALL""",
            FILTER_DIMS + [name], ["txns", "fraud"])

    # Back-test by risk score: the threshold slider sums rows with score >= t.
    cubes["score"] = cube(con, dicts, f"""
        SELECT {F}, risk_score, COUNT(*), SUM(is_fraud::INT), SUM(loss_myr)
        FROM fact_transactions GROUP BY ALL ORDER BY ALL""",
        FILTER_DIMS + ["score"], ["txns", "fraud", "loss"])

    cubes["rule"] = cube(con, dicts, f"""
        SELECT {F}, rule_id, COUNT(*), SUM(is_fraud::INT), SUM(loss_myr)
        FROM fact_rule_hits GROUP BY ALL ORDER BY ALL""",
        FILTER_DIMS + ["rule"], ["hits", "fraud_hits", "loss"])

    cubes["cases"] = cube(con, dicts, f"""
        SELECT {", ".join(f"{FILTER_SQL[d].replace('date', 'c.date') if d == 'm' else 'c.' + FILTER_SQL[d]} AS {d}" for d in FILTER_DIMS)},
               c.opened_shift, c.age_bucket, COALESCE(a.tenure_band, 'Unknown'), c.queue,
               COUNT(*), SUM(c.sla_breached::INT), SUM(c.handle_time_min), SUM(c.resolution_hours),
               SUM(CASE WHEN c.outcome = 'Confirmed fraud' THEN c.amount_myr END),
               SUM(CASE WHEN c.outcome = 'Confirmed fraud' THEN c.recovered_myr END)
        FROM fact_cases c LEFT JOIN dim_analyst a USING (analyst_id)
        GROUP BY ALL ORDER BY ALL""",
        FILTER_DIMS + ["shift", "speed", "tenure", "queue"],
        ["cases", "breached", "handle_min", "resolution_h", "confirmed_value", "recovered"])

    # Analyst shifts are a distinct count, so they ship at month x tenure only.
    cubes["shifts"] = cube(con, dicts, """
        SELECT strftime(c.date, '%Y-%m'), COALESCE(a.tenure_band, 'Unknown'),
               COUNT(DISTINCT (c.analyst_id, c.work_shift_date))
        FROM fact_cases c LEFT JOIN dim_analyst a USING (analyst_id)
        WHERE c.work_shift_date IS NOT NULL GROUP BY ALL ORDER BY ALL""",
        ["m", "tenure"], ["analyst_shifts"])

    days = {m: n for m, n in rows(con, """
        SELECT strftime(date,'%Y-%m'), COUNT(DISTINCT date) FROM fact_transactions GROUP BY 1 ORDER BY 1""")}
    rules = [dict(zip(["id", "label", "queue", "weight", "logic", "target"], r)) for r in rows(con, """
        SELECT rule_id, rule_label, queue, weight, logic_description, target_typology FROM dim_rule ORDER BY rule_id""")]
    typologies = [dict(zip(["name", "description", "signal"], r)) for r in rows(con, """
        SELECT fraud_typology, description, typical_signal FROM dim_typology ORDER BY sort_order""")]

    doc = {
        "meta": {
            "title": "KitaPay Fraud Ops",
            "period": [dicts["m"][0], dicts["m"][-1]],
            "production_threshold": rows(con, "SELECT production_alert_threshold FROM params")[0][0],
            "days_per_month": days,
            "footer": "Synthetic data generated for portfolio purposes. KitaPay is fictional.",
        },
        "dims": dicts,
        "rules": rules,
        "typologies": typologies,
        "cubes": cubes,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False)
    OUT.write_text(text, encoding="utf-8")
    sizes = ", ".join(f"{k} {len(v['rows']):,}" for k, v in cubes.items())
    print(f"Site data: {OUT.relative_to(HERE.parent)} ({len(text) / 1024:.0f} KB; rows: {sizes})")
    assert len(text) < 5 * 1024 * 1024, "site JSON must stay under 5 MB"


if __name__ == "__main__":
    main()
