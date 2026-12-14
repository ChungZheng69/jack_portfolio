"""Generate the KitaPay Fraud Ops Power BI report (PBIR format) and REPORT_SPEC.md.

Why generate instead of hand-editing JSON?
  * One spec (PAGES below) drives both the report files and the written
    REPORT_SPEC.md, so the two can never disagree.
  * Every visual gets the same header, slicer bar and footer, which is tedious
    and error-prone to copy by hand.
  * tools/validate_pbir.py can then check the output against Microsoft's JSON
    schemas and against the TMDL model.

Run:  python ai-reference/tools/build_report.py
Only powerbi/KitaPayFraudOps.Report/ and powerbi/REPORT_SPEC.md are written.
"""
from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]          # ai-reference/
PBI = HERE / "powerbi"
REPORT = PBI / "KitaPayFraudOps.Report"
THEME_FILE = PBI / "theme" / "kitapay-command-center.json"
THEME_NAME = "kitapay-command-center.json"
NS = uuid.UUID("6f1c7d0e-2b6a-4f3e-9a51-4b7a8c2d1e90")

SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition"
S_REPORT = f"{SCHEMA}/report/3.0.0/schema.json"
S_PAGE = f"{SCHEMA}/page/2.0.0/schema.json"
S_VISUAL = f"{SCHEMA}/visualContainer/2.2.0/schema.json"
S_PAGES = f"{SCHEMA}/pagesMetadata/1.0.0/schema.json"
S_VERSION = f"{SCHEMA}/versionMetadata/1.0.0/schema.json"
S_PBIR = "https://developer.microsoft.com/json-schemas/fabric/item/report/definitionProperties/2.0.0/schema.json"
S_PLATFORM = "https://developer.microsoft.com/json-schemas/fabric/gitIntegration/platformProperties/2.0.0/schema.json"

W, H = 1280, 720
INK, MUTED, PANEL, LINE = "#E6EDF7", "#8DA2C0", "#111D33", "#1E2E4A"
ALERT = "#FF5C5C"
FOOTER = "Synthetic data generated for portfolio purposes. KitaPay is fictional."


# --------------------------------------------------------------------------
# Small builders for the PBIR query language
# --------------------------------------------------------------------------
def M(name: str, table: str = "_Measures") -> dict:
    return {"Measure": {"Expression": {"SourceRef": {"Entity": table}}, "Property": name}}


def C(table: str, column: str) -> dict:
    return {"Column": {"Expression": {"SourceRef": {"Entity": table}}, "Property": column}}


def lit(v) -> dict:
    if isinstance(v, bool):
        s = "true" if v else "false"
    elif isinstance(v, int):
        s = f"{v}L"
    elif isinstance(v, float):
        s = f"{v:g}D"
    else:
        s = "'" + str(v).replace("'", "''") + "'"
    return {"expr": {"Literal": {"Value": s}}}


def color(hex_: str) -> dict:
    return {"solid": {"color": lit(hex_)}}


def ref(field: dict) -> tuple[str, str]:
    kind = "Measure" if "Measure" in field else "Column"
    body = field[kind]
    return body["Expression"]["SourceRef"]["Entity"], body["Property"]


def projection(field: dict, display: str | None = None) -> dict:
    entity, prop = ref(field)
    p = {"field": field, "queryRef": f"{entity}.{prop}", "nativeQueryRef": prop}
    if display:
        p["displayName"] = display
    return p


def title_obj(text: str | None) -> dict:
    if not text:
        return {"title": [{"properties": {"show": lit(False)}}]}
    return {"title": [{"properties": {"show": lit(True), "text": lit(text)}}]}


# --------------------------------------------------------------------------
# Visual factories. Each returns a dict with the visual.json body plus a short
# "spec" entry for REPORT_SPEC.md.
# --------------------------------------------------------------------------
class Page:
    def __init__(self, name, display, question, step, story, nav_next=None, slicers=True, kind=None):
        self.name, self.display, self.question = name, display, question
        self.step, self.story, self.nav_next = step, story, nav_next
        self.kind = kind
        self.visuals: list[dict] = []
        self.spec: list[str] = []
        self.z = 0
        self._chrome(slicers)

    # ---- generic container ------------------------------------------------
    def add(self, vname, vtype, pos, *, roles=None, title=None, objects=None,
            vco=None, sort=None, sync=None, spec=None, field_params=None):
        x, y, w, h = pos
        self.z += 1
        visual = {"visualType": vtype}
        if roles:
            qs = {}
            for role, fields in roles.items():
                qs[role] = {"projections": [projection(f, d) for f, d in fields]}
            if field_params:
                for role, fp in field_params.items():
                    qs[role]["fieldParameters"] = [fp]
            visual["query"] = {"queryState": qs}
            if sort:
                f, direction = sort
                visual["query"]["sortDefinition"] = {
                    "sort": [{"field": f, "direction": direction}], "isDefaultSort": True}
        if objects:
            visual["objects"] = objects
        cont = dict(title_obj(title)) if vtype not in ("textbox", "actionButton", "shape") else {}
        if vco:
            cont.update(vco)
        if cont:
            visual["visualContainerObjects"] = cont
        if sync:
            visual["syncGroup"] = {"groupName": sync, "fieldChanges": True, "filterChanges": True}
        visual["drillFilterOtherVisuals"] = True
        body = {
            "$schema": S_VISUAL,
            "name": vname,
            "position": {"x": x, "y": y, "z": self.z * 1000, "height": h, "width": w,
                         "tabOrder": self.z * 1000},
            "visual": visual,
        }
        self.visuals.append(body)
        if spec:
            self.spec.append(spec)
        return body

    # ---- page chrome: title, subtitle, next button, slicers, footer ---------
    def _chrome(self, slicers):
        self.text("title", (16, 4, 1000, 34), self.question, size=20, bold=True)
        self.text("subtitle", (16, 40, 1000, 24), f"{self.step}  ·  {self.story}", size=10, col=MUTED)
        if self.nav_next:
            target, label = self.nav_next
            self.button("btn_next", (1110, 14, 154, 34), label,
                        {"type": lit("PageNavigation"), "navigationSection": lit(target)})
        if slicers:
            y, h = 70, 46
            self.slicer("slc_date", (16, y, 270, h), C("dim_date", "date"), "Date", "Between", "Date")
            self.slicer("slc_typology", (294, y, 190, h), C("dim_typology", "fraud_typology"), "Fraud type", "Dropdown", "Typology")
            self.slicer("slc_channel", (492, y, 170, h), C("dim_channel", "channel"), "Channel", "Dropdown", "Channel")
            self.slicer("slc_state", (670, y, 170, h), C("dim_location", "state"), "State", "Dropdown", "State")
            self.slicer("slc_band", (848, y, 170, h), C("dim_risk_band", "risk_band"), "Risk band", "Dropdown", "RiskBand")
            self.button("btn_reset", (1026, y + 6, 120, 34), "Reset filters", {"type": lit("ClearAllSlicers")})
        self.text("footer", (16, 694, 1248, 22), FOOTER, size=9, col=MUTED)

    # ---- pieces -----------------------------------------------------------
    def text(self, vname, pos, text, size=11, bold=False, col=INK):
        style = {"fontSize": f"{size}pt", "color": col}
        if bold:
            style["fontWeight"] = "bold"
        paras = [{"textRuns": [{"value": line, "textStyle": style}]} for line in text.split("\n")]
        return self.add(vname, "textbox", pos,
                        objects={"general": [{"properties": {"paragraphs": paras}}]},
                        vco={"background": [{"properties": {"show": lit(False)}}]})

    def button(self, vname, pos, label, link):
        sel = {"id": "default"}
        objs = {
            "icon": [{"properties": {"shapeType": lit("blank")}, "selector": sel}],
            "text": [{"properties": {"show": lit(True), "text": lit(label), "fontColor": color(INK),
                                     "fontSize": lit(10.0)}, "selector": sel}],
            "fill": [{"properties": {"show": lit(True), "fillColor": color(LINE)}, "selector": sel}],
        }
        return self.add(vname, "actionButton", pos, objects=objs,
                        vco={"visualLink": [{"properties": {"show": lit(True), **link}}]})

    def slicer(self, vname, pos, field, display, mode, sync, single=False):
        objs = {"data": [{"properties": {"mode": lit(mode)}}],
                "header": [{"properties": {"show": lit(True), "fontColor": color(MUTED)}}]}
        if single:
            objs["selection"] = [{"properties": {"singleSelect": lit(True)}}]
        return self.add(vname, "slicer", pos, roles={"Values": [(field, display)]},
                        objects=objs, sync=sync)

    def kpi(self, vname, pos, label, measure, delta=None, fmt_note=""):
        """A KPI tile: value card with the KPI name as title, comparison underneath."""
        x, y, w, h = pos
        value_h = h - 26 if delta else h
        self.add(f"{vname}_value", "card", (x, y, w, value_h),
                 roles={"Values": [(M(measure), label)]}, title=label,
                 objects={"labels": [{"properties": {"fontSize": lit(22.0), "color": color(INK)}}],
                          "categoryLabels": [{"properties": {"show": lit(False)}}]})
        if delta:
            self.add(f"{vname}_delta", "card", (x, y + value_h, w, 26),
                     roles={"Values": [(M(delta), "vs prior")]}, title=None,
                     objects={"labels": [{"properties": {"fontSize": lit(9.0), "color": color(MUTED)}}],
                              "categoryLabels": [{"properties": {"show": lit(False)}}]})
        self.spec.append(f"| KPI card | **{label}** | `[{measure}]`" + (f", subtitle `[{delta}]`" if delta else "") + f" | {fmt_note} |")

    def chart(self, vname, vtype, pos, title, roles, why, sort=None, objects=None, field_params=None):
        r = {role: [(f, None) if not isinstance(f, tuple) else f for f in fields] for role, fields in roles.items()}
        fields_txt = "; ".join(
            f"{role}: " + ", ".join(f"`{'[' + ref(f)[1] + ']' if 'Measure' in f else ref(f)[0] + '[' + ref(f)[1] + ']'}`"
                                     for f, _ in fs) for role, fs in r.items())
        self.add(vname, vtype, pos, roles=r, title=title, sort=sort, objects=objects,
                 field_params=field_params, spec=f"| {VTYPE_LABEL.get(vtype, vtype)} | **{title}** | {fields_txt} | {why} |")


VTYPE_LABEL = {
    "lineChart": "Line chart", "clusteredBarChart": "Bar chart", "clusteredColumnChart": "Column chart",
    "columnChart": "Stacked column", "lineClusteredColumnComboChart": "Column + line combo",
    "tableEx": "Table", "pivotTable": "Matrix", "card": "Card", "slicer": "Slicer",
}

# --------------------------------------------------------------------------
# The report: five story pages, one drill-through page, one recommendations page
# --------------------------------------------------------------------------
PAGE_IDS = ["p01_overview", "p02_patterns", "p03_detection", "p04_ops", "p05_recommendations", "p06_account360"]


def build_pages() -> list[Page]:
    pages = []

    # 1 ------------------------------------------------------------------
    p = Page("p01_overview", "1 Overview", "Is fraud getting worse, and what is it costing us?",
             "Step 1 of 5 · Overview", "Start here: the size of the problem and the direction it is moving.",
             nav_next=("p02_patterns", "Next: Patterns  →"))
    kpis = [("Payment value", "Total Value (MYR)", "Total Value Delta Text", "Scale of the business. Up is good."),
            ("Fraud rate (bps)", "Fraud Rate (bps)", "Fraud Rate Delta Text", "Fraud per 10,000 transactions. Up is bad."),
            ("Gross fraud loss", "Fraud Loss (MYR)", "Fraud Loss Delta Text", "Before any money is held or recovered. Up is bad."),
            ("Net loss", "Net Loss (MYR)", "Net Loss Delta Text", "What fraud actually cost. Up is bad."),
            ("Alert precision", "Alert Precision", "Alert Precision Delta Text", "Share of alerts that were fraud. Up is good."),
            ("SLA breach", "SLA Breach %", "SLA Breach Delta Text", "Cases that missed their SLA. Up is bad.")]
    for i, (label, m, d, note) in enumerate(kpis):
        p.kpi(f"kpi{i + 1}", (16 + i * 210, 124, 200, 90), label, m, d, note)
    p.add("headline", "card", (16, 222, 1248, 58), roles={"Values": [(M("Exec Headline"), "Headline")]},
          title=None, objects={"labels": [{"properties": {"fontSize": lit(13.0), "color": color(INK)}}],
                               "categoryLabels": [{"properties": {"show": lit(False)}}],
                               "wordWrap": [{"properties": {"show": lit(True)}}]},
          spec="| Card | **Exec headline** | `[Exec Headline]` | One dynamic sentence that changes with every filter. |")
    p.slicer("slc_trend_metric", (16, 288, 620, 50), C("Trend Metric", "Trend Metric"), "Trend metric", "Basic", None, single=True)
    p.spec.append("| Slicer | **Trend metric** | `'Trend Metric'[Trend Metric]` (field parameter, single select) | Lets one chart answer six questions. |")
    p.chart("trend", "lineChart", (16, 342, 620, 342), "Weekly trend of the selected metric",
            {"Category": [C("dim_date", "week_start")], "Y": [M("Fraud Rate (bps)")]},
            "Field-parameter chart: switch metric without a second visual.",
            field_params={"Y": {"parameterExpr": C("Trend Metric", "Trend Metric"), "index": 0, "length": 1}})
    p.chart("loss_by_type", "clusteredBarChart", (644, 288, 304, 396), "Gross loss by fraud type",
            {"Category": [C("dim_typology", "fraud_typology")], "Y": [M("Fraud Loss (MYR)")]},
            "Scams are three-quarters of loss.", sort=(M("Fraud Loss (MYR)"), "Descending"))
    p.chart("loss_by_month", "clusteredColumnChart", (956, 288, 308, 396), "Loss vs money held or recovered",
            {"Category": [C("dim_date", "month_label")], "Y": [M("Fraud Loss (MYR)"), M("Loss Prevented (MYR)")]},
            "Shows whether recovery keeps up as loss grows.", sort=(C("dim_date", "month_label"), "Ascending"))
    pages.append(p)

    # 2 ------------------------------------------------------------------
    p = Page("p02_patterns", "2 Patterns", "Where, when and how is fraud happening?",
             "Step 2 of 5 · Patterns", "The signals behind the numbers: time of day, account age, device, month.",
             nav_next=("p03_detection", "Next: Detection  →"))
    p.chart("rate_by_hour", "clusteredColumnChart", (16, 124, 620, 270), "Fraud rate (bps) by hour of day",
            {"Category": [C("fact_transactions", "txn_hour")], "Y": [M("Fraud Rate (bps)")]},
            "Account takeover clusters 00:00-05:59 while customers sleep.", sort=(C("fact_transactions", "txn_hour"), "Ascending"))
    p.chart("rate_by_age", "clusteredBarChart", (644, 124, 304, 270), "Fraud rate (bps) by account age",
            {"Category": [C("fact_transactions", "account_age_band")], "Y": [M("Fraud Rate (bps)")]},
            "Brand-new accounts: stolen-card top-ups and mules.", sort=(C("fact_transactions", "account_age_band"), "Ascending"))
    p.chart("rate_by_device", "clusteredBarChart", (956, 124, 308, 270), "Fraud rate (bps) by device status",
            {"Category": [C("fact_transactions", "device_status")], "Y": [M("Fraud Rate (bps)")]},
            "New device on an old account is the strongest single signal.", sort=(M("Fraud Rate (bps)"), "Descending"))
    p.chart("type_by_month", "columnChart", (16, 402, 620, 282), "Fraud transactions by month and type",
            {"Category": [C("dim_date", "month_label")], "Y": [M("Fraud Txn")], "Series": [C("dim_typology", "fraud_typology")]},
            "Campaign months (Aug, Nov) bring promo abuse spikes.", sort=(C("dim_date", "month_label"), "Ascending"))
    p.chart("top_accounts", "tableEx", (644, 402, 620, 282),
            "Accounts with the most fraud value (right-click a row > Drill through > Account 360)",
            {"Values": [(C("dim_user", "user_id"), "Account"), (C("dim_user", "age_band"), "Age band"),
                        (C("dim_user", "kyc_tier"), "KYC tier"), (M("Fraud Txn"), "Fraud txns"),
                        (M("Fraud Value (MYR)"), "Fraud value"), (M("Highest Risk Score"), "Max score")]},
            "Starting point for the Account 360 drill-through.", sort=(M("Fraud Value (MYR)"), "Descending"))
    pages.append(p)

    # 3 ------------------------------------------------------------------
    p = Page("p03_detection", "3 Detection", "Which rules earn their alerts, and where should the threshold sit?",
             "Step 3 of 5 · Detection", "Back-test of all 8 rules over every transaction, plus a threshold what-if.",
             nav_next=("p04_ops", "Next: Operations  →"))
    p.slicer("slc_threshold", (16, 124, 220, 90), C("Risk Score Threshold", "Risk Score Threshold"),
             "What-if alert threshold", "Dropdown", None, single=True)
    p.spec.append("| Slicer | **What-if alert threshold** | `'Risk Score Threshold'[Risk Score Threshold]` (0-100, step 5, single select) | Drives every `@ Threshold` measure; production is 30. |")
    wif = [("Alerts per day", "Alerts per Day @ Threshold", "Alerts per Day Baseline Text"),
           ("Precision", "Precision @ Threshold", "Precision Baseline Text"),
           ("Fraud caught (recall)", "Recall @ Threshold", "Recall Baseline Text"),
           ("Loss covered", "Loss Covered % @ Threshold", "Loss Covered Baseline Text"),
           ("Analyst hours / day", "Analyst Hours per Day @ Threshold", "Analyst Hours Baseline Text")]
    for i, (label, m, d) in enumerate(wif):
        p.kpi(f"wif{i + 1}", (244 + i * 205, 124, 197, 90), label, m, d, "Compared with the production threshold of 30.")
    prec_color = {"dataPoint": [{"properties": {"fill": {"solid": {"color": {"expr": M("Rule Precision Color")}}}},
                                 "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}]}}]}
    p.chart("rule_table", "tableEx", (16, 222, 740, 462), "Rule scorecard (back-test)",
            {"Values": [(C("dim_rule", "rule_label"), "Rule"), (C("dim_rule", "queue"), "Queue"),
                        (M("Rule Hits"), "Hits"), (M("Rule Share of Hits %"), "Share of hits"),
                        (M("Rule Precision"), "Precision"), (M("Rule FP Rate"), "False-positive rate"),
                        (M("Rule Fraud Loss Flagged (MYR)"), "Fraud value flagged")]},
            "Sortable: R01 velocity is a quarter of hits at ~2% precision.", sort=(M("Rule Hits"), "Descending"))
    p.chart("rule_precision", "clusteredBarChart", (764, 222, 500, 230), "Precision by rule (red < 15%, amber < 40%)",
            {"Category": [C("dim_rule", "rule_label")], "Y": [M("Rule Precision")]},
            "Bar colour comes from the [Rule Precision Color] measure.", sort=(M("Rule Precision"), "Descending"),
            objects=prec_color)
    p.chart("alerts_month", "lineClusteredColumnComboChart", (764, 460, 500, 224), "Alerts (columns) and precision (line) by month",
            {"Category": [C("dim_date", "month_label")], "Y": [M("Alerts")], "Y2": [M("Alert Precision")]},
            "Volume up, precision flat: noise, not better detection.", sort=(C("dim_date", "month_label"), "Ascending"))
    pages.append(p)

    # 4 ------------------------------------------------------------------
    p = Page("p04_ops", "4 Operations", "Is the queue under control, and does speed save money?",
             "Step 4 of 5 · Operations", "Cases, SLA, handle time and recovery: the BPO view of fraud work.",
             nav_next=("p05_recommendations", "Next: Actions  →"))
    ops = [("Cases opened", "Cases Opened", "Cases Opened Delta Text", "Workload. Read it with SLA breach."),
           ("SLA breach", "SLA Breach %", "SLA Breach Delta Text", "Up is bad."),
           ("Avg handle time (min)", "Avg Handle Time (min)", "Avg Handle Time Delta Text", "Minutes of analyst work per case. Up is bad."),
           ("Cases / analyst / shift", "Cases per Analyst per Shift", "Cases per Analyst Delta Text", "BPO productivity number."),
           ("Case recovery", "Case Recovery Rate %", "Case Recovery Delta Text", "Share of confirmed-fraud value held or recalled. Up is good.")]
    for i, (label, m, d, note) in enumerate(ops):
        p.kpi(f"ops{i + 1}", (16 + i * 210, 124, 200, 90), label, m, d, note)
    p.kpi("ops6", (1066, 124, 198, 90), "Open backlog", "Backlog (Open Cases)", None,
          "Snapshot at the extract date, so it has no prior-period comparison.")
    p.chart("sla_month", "lineClusteredColumnComboChart", (16, 222, 620, 226), "Cases (columns) and SLA breach % (line) by month",
            {"Category": [C("dim_date", "month_label")], "Y": [M("Cases Opened")], "Y2": [M("SLA Breach %")]},
            "SLA breaks in campaign months, worst on nights.", sort=(C("dim_date", "month_label"), "Ascending"))
    p.chart("sla_band_shift", "clusteredColumnChart", (644, 222, 620, 226), "SLA breach % by risk band and shift",
            {"Category": [C("dim_risk_band", "risk_band")], "Y": [M("SLA Breach %")], "Series": [C("fact_cases", "opened_shift")]},
            "Night shift has half the people.", sort=(C("dim_risk_band", "risk_band"), "Ascending"))
    p.chart("recovery_speed", "clusteredColumnChart", (16, 456, 410, 228), "Recovery % by time to close (confirmed fraud)",
            {"Category": [C("fact_cases", "age_bucket")], "Y": [M("Case Recovery Rate %")]},
            "Under 1 hour recovers ~46%; after 12 hours almost nothing.", sort=(C("fact_cases", "age_bucket"), "Ascending"))
    p.chart("tenure", "pivotTable", (434, 456, 830, 228), "Productivity by analyst tenure",
            {"Rows": [(C("dim_analyst", "tenure_band"), "Tenure")],
             "Values": [(M("Cases Opened"), "Cases"), (M("Avg Handle Time (min)"), "AHT (min)"),
                        (M("Cases per Analyst per Shift"), "Cases / shift"), (M("SLA Breach %"), "SLA breach")]},
            "New joiners take ~50% longer per case: a coaching target.")
    pages.append(p)

    # 5 ------------------------------------------------------------------
    p = Page("p05_recommendations", "5 Actions", "What should we change next quarter?",
             "Step 5 of 5 · Recommendations", "Each action is tied to a number on an earlier page. Figures are for the full Jun-Nov period.",
             nav_next=("p01_overview", "Back to start  ↺"), slicers=False)
    recs = [
        ("1. Make velocity (R01) need a partner rule",
         "R01 is 26% of rule hits at ~2% precision. Counting it only when another rule fires cuts alerts 54 → 34 a day, "
         "lifts precision 12.7% → 20%, keeps fraud caught at ~81% and frees ~2.7 analyst hours a day. "
         "Raising the global threshold to 35 instead would drop fraud caught to 39%."),
        ("2. Close the sub-RM1,500 scam gap",
         "No scam transfer under the R05 limit was alerted: 148 transfers, about RM144k (9% of scam loss). "
         "Test R05 at RM1,000 for customers aged 55+."),
        ("3. Staff for campaigns and nights",
         "SLA breach is under 1% in quiet months but 13% in September and 20% in November (22% on nights). "
         "Add temporary night cover in campaign weeks."),
        ("4. Treat speed as money",
         "Confirmed fraud closed within 1 hour recovered ~46% of its value; 1-4 hours ~25%; after 12 hours almost nothing. "
         "Every false positive removed (action 1) moves a real case up the queue."),
        ("5. Coach new joiners on the longest queue",
         "Analysts under 6 months average 21.6 min per case vs 14.7 for 18+ months. Pair them on Scam & Mule cases."),
        ("6. Keep device signals at the centre",
         "An outflow from a new device on a 90+ day account is ~19x riskier than from a known device. "
         "Protect the device-link data feed: 3 missed alerts in the reconciliation came from missing device IDs."),
    ]
    for i, (head, body) in enumerate(recs):
        col, row = i % 3, i // 3
        p.text(f"rec{i + 1}", (16 + col * 418, 124 + row * 196, 406, 186), f"{head}\n{body}", size=11)
        p.visuals[-1]["visual"]["objects"]["general"][0]["properties"]["paragraphs"][0]["textRuns"][0]["textStyle"].update(
            {"fontWeight": "bold", "fontSize": "13pt"})
        p.visuals[-1]["visual"]["visualContainerObjects"] = {
            "background": [{"properties": {"show": lit(True), "color": color(PANEL)}}],
            "border": [{"properties": {"show": lit(True), "color": color(LINE)}}]}
        p.spec.append(f"| Text box | **{head}** | static text | {body} |")
    p.add("headline", "card", (16, 522, 1248, 60), roles={"Values": [(M("Exec Headline"), "Headline")]},
          title="Live headline for the current selection",
          objects={"labels": [{"properties": {"fontSize": lit(12.0), "color": color(INK)}}],
                   "categoryLabels": [{"properties": {"show": lit(False)}}],
                   "wordWrap": [{"properties": {"show": lit(True)}}]},
          spec="| Card | **Live headline** | `[Exec Headline]` | Reminds the reader the numbers above are full-period. |")
    p.text("caveat", (16, 590, 1248, 96),
           "Caveats: the last month is understated until late fraud reports arrive (chargebacks take ~3 weeks). "
           "Rule results are a back-test on synthetic data; a real change would go through a shadow-mode test first. "
           "Any regulatory point in this project is general, not legal advice.", size=10, col=MUTED)
    pages.append(p)

    # Drill-through ------------------------------------------------------
    p = Page("p06_account360", "Account 360", "What did this account do, and why was it flagged?",
             "Drill-through", "Reached by right-clicking any account and choosing Drill through > Account 360.",
             slicers=False, kind="drillthrough")
    p.button("btn_back", (1110, 14, 154, 34), "←  Back", {"type": lit("Back")})
    p.add("header", "card", (16, 74, 1248, 44), roles={"Values": [(M("Account Header"), "Account")]}, title=None,
          objects={"labels": [{"properties": {"fontSize": lit(14.0), "color": color(INK)}}],
                   "categoryLabels": [{"properties": {"show": lit(False)}}]},
          spec="| Card | **Account header** | `[Account Header]` | Who the account is: id, state, age band, KYC tier, signup date. |")
    a360 = [("Money out", "Money Out (MYR)"), ("Highest risk score", "Highest Risk Score"),
            ("Devices linked", "Devices Linked"), ("Max accounts on one device", "Max Accounts on a Device"),
            ("Fraud value", "Fraud Value (MYR)"), ("Alerts", "Alerts")]
    for i, (label, m) in enumerate(a360):
        p.kpi(f"a{i + 1}", (16 + i * 210, 124, 200, 70), label, m, None, "Single-account context, so no period comparison.")
    p.chart("timeline", "tableEx", (16, 202, 1248, 290), "Transaction timeline",
            {"Values": [(C("fact_transactions", "txn_ts"), "Time"), (C("fact_transactions", "txn_type"), "Type"),
                        (C("fact_transactions", "amount_myr"), "Amount"), (C("fact_transactions", "channel"), "Channel"),
                        (C("fact_transactions", "device_status"), "Device"), (C("fact_transactions", "network_type"), "Network"),
                        (C("fact_transactions", "risk_score"), "Score"), (C("fact_transactions", "rules_hit"), "Rules"),
                        (C("fact_transactions", "fraud_typology"), "Label")]},
            "Every transaction in time order, with the rules that fired.", sort=(C("fact_transactions", "txn_ts"), "Ascending"))
    p.chart("devices", "tableEx", (16, 500, 520, 186), "Devices on this account",
            {"Values": [(C("dim_device_link", "device_id"), "Device"), (C("dim_device_link", "device_class"), "Class"),
                        (C("dim_device_link", "is_emulator"), "Emulator"), (C("dim_device_link", "accounts_on_device"), "Accounts on device"),
                        (C("dim_device_link", "linked_ts"), "Linked")]},
            "Shared or emulated devices point to farms and mule handlers.", sort=(C("dim_device_link", "linked_ts"), "Ascending"))
    p.chart("cases", "tableEx", (544, 500, 720, 186), "Cases and outcomes",
            {"Values": [(C("fact_cases", "case_id"), "Case"), (C("fact_cases", "queue"), "Queue"),
                        (C("fact_cases", "risk_band"), "Band"), (C("fact_cases", "analyst_id"), "Analyst"),
                        (C("fact_cases", "resolution_hours"), "Hours"), (C("fact_cases", "outcome"), "Outcome"),
                        (C("fact_cases", "action"), "Action")]},
            "What the team decided and how fast.", sort=(C("fact_cases", "case_id"), "Ascending"))
    pages.append(p)
    return pages


# --------------------------------------------------------------------------
# Writers
# --------------------------------------------------------------------------
def dump(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
        f.write("\n")


def page_json(p: Page) -> dict:
    body = {"$schema": S_PAGE, "name": p.name, "displayName": p.display,
            "displayOption": "FitToPage", "height": H, "width": W}
    if p.kind == "drillthrough":
        flt = "dt_account"
        body["filterConfig"] = {"filters": [{"name": flt, "field": C("dim_user", "user_id"),
                                             "type": "Categorical", "howCreated": "Drillthrough"}]}
        body["pageBinding"] = {"name": "binding_account360", "type": "Drillthrough",
                               "parameters": [{"name": "param_account", "boundFilter": flt,
                                               "fieldExpr": C("dim_user", "user_id")}]}
        body["type"] = "Drillthrough"
        body["visibility"] = "HiddenInViewMode"
    return body


def write_report(pages: list[Page]) -> None:
    definition = REPORT / "definition"
    if definition.exists():
        shutil.rmtree(definition)          # generated folder: always rebuilt from the spec
    dump(REPORT / "definition.pbir", {"$schema": S_PBIR, "version": "4.0",
                                      "datasetReference": {"byPath": {"path": "../KitaPayFraudOps.SemanticModel"}}})
    dump(REPORT / ".platform", {"$schema": S_PLATFORM,
                                "metadata": {"type": "Report", "displayName": "KitaPayFraudOps"},
                                "config": {"version": "2.0", "logicalId": str(uuid.uuid5(NS, "report"))}})
    res = REPORT / "StaticResources" / "RegisteredResources"
    res.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(THEME_FILE, res / THEME_NAME)
    dump(definition / "version.json", {"$schema": S_VERSION, "version": "2.0.0"})
    dump(definition / "report.json", {
        "$schema": S_REPORT,
        "themeCollection": {"customTheme": {
            "name": THEME_NAME,
            "reportVersionAtImport": {"visual": "2.2.0", "report": "3.0.0", "page": "2.0.0"},
            "type": "RegisteredResources"}},
        "resourcePackages": [{"name": "RegisteredResources", "type": "RegisteredResources",
                              "items": [{"name": THEME_NAME, "path": THEME_NAME, "type": "CustomTheme"}]}],
        "settings": {"useStylableVisualContainerHeader": True, "defaultDrillFilterOtherVisuals": True,
                     "allowChangeFilterTypes": True, "useEnhancedTooltips": True},
    })
    dump(definition / "pages" / "pages.json", {"$schema": S_PAGES, "pageOrder": [p.name for p in pages],
                                               "activePageName": pages[0].name})
    for p in pages:
        dump(definition / "pages" / p.name / "page.json", page_json(p))
        for v in p.visuals:
            dump(definition / "pages" / p.name / "visuals" / v["name"] / "visual.json", v)


def write_spec(pages: list[Page]) -> None:
    out = [
        "# KitaPay Fraud Ops: report specification",
        "",
        "Generated by `tools/build_report.py` from the same spec that writes the PBIR files, so this",
        "document always matches the report. If the PBIR report will not open in your version of",
        "Power BI Desktop, this is the blueprint to rebuild it by hand on top of the semantic model.",
        "",
        "**Canvas:** 1280 × 720, theme `powerbi/theme/kitapay-command-center.json`.",
        "",
        "**On every story page:** title = the question the page answers; subtitle = story step;",
        "a synced slicer bar (Date, Fraud type, Channel, State, Risk band; sync groups `Date`,",
        "`Typology`, `Channel`, `State`, `RiskBand`); a **Reset filters** button (action: *Clear all",
        "slicers*); a **Next** button (action: *Page navigation*); and the footer:",
        f"*{FOOTER}*",
        "",
        "**KPI cards** always carry a comparison underneath: the last N days vs the N days before",
        "(N = the selected period if the prior window has data, else 30). Arrows are ▲ up / ▼ down;",
        "the card says whether up is good.",
        "",
    ]
    for p in pages:
        out += [f"## {p.display}: {p.question}", "", f"*{p.step}. {p.story}*", ""]
        if p.kind == "drillthrough":
            out += ["Page type: **Drill-through** on `dim_user[user_id]`, hidden in view mode, with a Back button.", ""]
        out += ["| Visual | Title | Fields | Why it is here |", "|---|---|---|---|"] + p.spec + [""]
    out += [
        "## Optional manual polish in Desktop",
        "",
        "These are left out of the generated files on purpose: they are easy in Desktop and",
        "fragile to hand-write.",
        "",
        "1. **Bookmarks** (View > Bookmarks): on page 3, save *Threshold 30 (today)* and",
        "   *Threshold 35 (blunt)* with the threshold slicer set to each value; add two buttons.",
        "2. **Tooltip page**: a 320 × 240 page with fraud rate, loss and top rule for a typology,",
        "   set as the report-page tooltip on the *Gross loss by fraud type* bar chart.",
        "3. **Map**: a filled map of fraud rate by `dim_location[state_for_map]` if map visuals",
        "   are enabled in your tenant (they are off by default in some organisations).",
        "4. **Conditional formatting** on the rule scorecard Precision column: Format > Cell",
        "   elements > Background colour > Field value > `[Rule Precision Color]`.",
        "",
    ]
    (PBI / "REPORT_SPEC.md").write_text("\n".join(out), encoding="utf-8", newline="\n")


def main() -> None:
    pages = build_pages()
    names = [p.name for p in pages]
    assert names == PAGE_IDS, names
    write_report(pages)
    write_spec(pages)
    n = sum(len(p.visuals) for p in pages)
    print(f"Wrote {len(pages)} pages, {n} visuals to {REPORT.relative_to(HERE.parent)}")
    print(f"Wrote {(PBI / 'REPORT_SPEC.md').relative_to(HERE.parent)}")


if __name__ == "__main__":
    main()
