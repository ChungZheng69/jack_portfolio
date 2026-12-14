# KitaPay Fraud Ops: an e-wallet fraud operations case study

> **Synthetic data generated for portfolio purposes. KitaPay is fictional.**
> No real company, customer or transaction appears anywhere in this project.
>
> This folder is an **AI-assisted reference build**: a worked example to learn from and
> rebuild. See [`LEARNING_NOTES.md`](LEARNING_NOTES.md) for the reasoning behind every
> decision and a step-by-step "rebuild it yourself" checklist.

**The question:** a fraud-operations lead at a Malaysian e-wallet opens their laptop on Monday.
Is fraud getting worse? Where is the money going? Are our rules catching it or just creating
work? Can the team keep up, and does speed matter? What should we change next quarter?

**The answer, in one pipeline:** Python simulates six months of e-wallet activity with five
fraud types and a 15-analyst case queue → DuckDB SQL cleans it, runs eight detection rules and
builds a star schema → a Power BI project (TMDL + PBIR) tells the story in five pages and a
drill-through → a static website lets anyone explore it without Power BI.

| | |
|---|---|
| **Period** | 1 Jun – 30 Nov 2026 (extract 7 Dec) |
| **Volume** | 40,543 users · 313,265 transactions · RM38.7M · 2,000 merchants |
| **Fraud** | 1,553 transactions (49.6 bps) · RM2.25M gross loss · RM1.22M net |
| **Detection** | 8 weighted rules · 9,857 alerts · 12.7% precision · 81% of fraud alerted |
| **Operations** | 9,857 cases · 15 analysts on day/night shifts · 6.6% SLA breach |
| **Stack** | Python (pandas, numpy) · DuckDB SQL · Power BI (TMDL, PBIR, DAX) · HTML/CSS/JS + ECharts |

*Screenshots: add `site/img/dashboard.png` and `site/img/powerbi-overview.png` after you open
both (placeholders for now).*

---

## Key findings

1. **Scams are the loss problem.** Impersonation scams are 74% of gross loss (RM1.66M) from only
   560 transactions. Promo abuse is frequent but 0.2% of loss: a marketing-cost problem.
2. **Fraud doubled into the campaign months.** 32 bps in June → 66 bps in November, peaking in
   the referral-drive and 11.11 months. (The last month is still maturing: late reports.)
3. **The busiest rule is noise.** R01 transfer velocity is 26% of all rule hits at 2% precision:
   mostly friends splitting bills.
4. **Raising the threshold is a blunt tool.** Moving it from 30 to 35 halves alerts (54 → 26 a
   day) but fraud caught falls from 81% to 39%. Making R01 need a partner rule instead cuts
   alerts 37%, lifts precision 12.7% → 20%, and keeps fraud caught at 81%.
5. **The queue breaks in campaign months, at night.** SLA breach goes from under 1% to 20% in
   November (22% on nights); 11% of Critical cases miss their 1-hour SLA.
6. **Speed is money.** Confirmed fraud closed within 1 hour recovered 46% of its value; 1–4
   hours 25%; after 12 hours almost nothing.
7. **Device signals matter most.** An outflow from a new device on a 90+ day account is ~19x
   riskier than one from a known device.

The full write-up for a non-technical reader is in
[`docs/executive_summary.md`](docs/executive_summary.md).

---

## How it fits together

```mermaid
flowchart LR
    subgraph P1["1 · Simulate (Python)"]
        G["generate_data.py<br/>seeded, reproducible"] --> RAW[("12 raw CSVs<br/>with deliberate mess")]
    end
    subgraph P2["2 · Detect (DuckDB SQL)"]
        S1["01 staging<br/>clean + log issues"] --> S2["02 detection rules<br/>8 rules"]
        S2 --> S3["03 risk score<br/>bands + reconciliation"]
        S3 --> S4["04 star schema"]
        S4 --> S5["05 analysis<br/>10 questions"]
    end
    subgraph P3["3 · Model + report (Power BI)"]
        TM["Semantic model<br/>TMDL, 90 measures"] --> RP["Report (PBIR)<br/>5 pages + drill-through"]
    end
    subgraph P4["4 · Share (static site)"]
        J[("kitapay.json<br/>586 KB of cubes")] --> W["index.html + app.js<br/>ECharts"]
    end
    RAW --> S1
    S4 -- "data/model/*.csv" --> TM
    S4 -- "build_site_data.py" --> J
```

One command runs steps 1, 2 and the site data: `python ai-reference/run_all.py` (about 30 s).

---

## 1 · Data: realistic, and realistically messy

`data/generate_data.py` builds users, devices, payees, merchants and transactions, then
injects five fraud typologies with known labels, plus legitimate behaviour that *looks*
risky (bill splits, new phones, password resets, travel). That look-alike behaviour is what
creates false positives, the core problem fraud ops actually faces.

| Typology | How it shows up | Signal a rule can use |
|---|---|---|
| Impersonation scam | Victim (often 55+) sends a large transfer to a new payee in office hours | First-time payee, large amount |
| Account takeover | Password reset, new device, foreign IP, drains at night | Security change then outflow |
| Money mule | Many senders pay one account, which cashes out fast | Fan-in, then cash-out |
| Promo abuse | Emulators and shared devices farm campaign credits | Many accounts per device |
| Stolen-card top-up | New account tops up by card and moves money out within minutes | Card top-up then outflow |

Fraud is *reported* late (account takeover ~1.5 days, chargebacks ~3 weeks), so the newest
weeks look cleaner than they are. That "label maturity" caveat is called out wherever trends
are shown.

**Deliberate data issues, all fixed and logged in `sql/01_staging.sql`:**

| Issue | Rows | Fix |
|---|---:|---|
| State spelled several ways ("KL", "W.P. Kuala Lumpur") | 5,802 | Mapped to one name |
| State missing | 157 | Set to "Unknown" |
| Amount stored as text ("RM1,234.00") | 883 | Stripped and cast to decimal |
| Channel missing | 1,264 | Set to "Unknown" |
| Device ID missing | 928 | Kept as NULL (device rules cannot fire) |
| Duplicate alerts | 197 | Kept the earliest per transaction |
| Alert timestamps in UTC | 10,054 | Converted to Malaysia time (+8h) |
| Analyst tenure missing | 1 | Shown as "Unknown" tenure |

Plus a six-hour rule-engine outage on 14 Sep 2026, which the reconciliation finds.

---

## 2 · Detection: eight rules, one score

Each rule is plain SQL (window functions, `ASOF` joins, self-joins) in
`sql/02_detection_rules.sql`. Each adds a weight; the sum, capped at 100, is the risk score.

| Rule | Logic (short) | Weight | Queue |
|---|---|---:|---|
| R01 Transfer velocity | 4+ outflows in 60 minutes | 30 | Velocity Review |
| R02 New device + high value | RM1,000+ within 24h of linking a device | 35 | Account Security |
| R03 Mule fan-in | 5+ distinct senders in 24h, then cash-out | 40 | Scam & Mule |
| R04 Device sharing on promo | Promo credit on a device used by 4+ accounts | 30 | Promo Abuse |
| R05 First-time payee, large | RM1,500+ to a payee added <24h ago | 30 | Scam & Mule |
| R06 Card top-up then cash-out | Card top-up funds an outflow within 30 min, account <7 days | 45 | Card Fraud |
| R07 Security change then drain | Password/phone change, then RM500+ out within 2h | 45 | Account Security |
| R08 Risky network | Foreign IP, VPN or hosting IP | 15 | Account Security |

| Score | Band | SLA |
|---|---|---|
| 0–29 | Low | no alert |
| 30–49 | Medium | 12 hours |
| 50–69 | High | 4 hours |
| 70–100 | Critical | 1 hour |

**Reconciliation.** `sql/03_risk_score.sql` re-scores every transaction and compares it with
the alerts production actually raised: 9,854 match, 3 production-only alerts are explained by
missing device IDs, and 2 back-test-only alerts fall in the outage window. Being able to
explain every mismatch is the point.

---

## 3 · Star schema

```mermaid
erDiagram
    dim_date ||--o{ fact_transactions : date
    dim_date ||--o{ fact_alerts : date
    dim_date ||--o{ fact_cases : "date (active), closed_date (inactive)"
    dim_date ||--o{ fact_rule_hits : date
    dim_user ||--o{ fact_transactions : user_id
    dim_user ||--o{ fact_cases : user_id
    dim_user ||--o{ dim_device_link : user_id
    dim_typology ||--o{ fact_transactions : fraud_typology
    dim_typology ||--o{ fact_cases : fraud_typology
    dim_location ||--o{ fact_transactions : state
    dim_channel ||--o{ fact_transactions : channel
    dim_risk_band ||--o{ fact_transactions : risk_band
    dim_risk_band ||--o{ fact_cases : risk_band
    dim_rule ||--o{ fact_rule_hits : rule_id
    dim_rule ||--o{ fact_alerts : primary_rule_id
    dim_analyst ||--o{ fact_cases : analyst_id
    dim_merchant ||--o{ fact_transactions : merchant_id
```

Four facts at different grains (transaction, alert, case, rule hit) share conformed
dimensions, so one slicer filters all of them. Every fact also relates to `dim_user`,
`dim_location`, `dim_channel`, `dim_typology` and `dim_risk_band`; the diagram shows the main
links only.

---

## 4 · Power BI report

Saved as a **Power BI Project** (`powerbi/KitaPayFraudOps.pbip`): the model in TMDL, the
report in PBIR. Everything is text, so it diffs and reviews like code. Open it with
[`powerbi/HOW_TO_OPEN.md`](powerbi/HOW_TO_OPEN.md); the full page-by-page blueprint is
[`powerbi/REPORT_SPEC.md`](powerbi/REPORT_SPEC.md).

| Page | The question it answers |
|---|---|
| 1 Overview | Is fraud getting worse, and what is it costing us? |
| 2 Patterns | Where, when and how is fraud happening? |
| 3 Detection | Which rules earn their alerts, and where should the threshold sit? |
| 4 Operations | Is the queue under control, and does speed save money? |
| 5 Actions | What should we change next quarter? |
| Account 360 (drill-through) | What did this account do, and why was it flagged? |

Techniques worth noting:

- **Every KPI card has a comparison**: the last N days vs the N days before, built with
  `DATESBETWEEN` windows that adapt to the slicer.
- **Threshold what-if**: a 0–100 parameter drives back-tested alerts, precision, recall, loss
  covered and analyst hours, each shown next to today's value at 30.
- **Inactive relationship** (`USERELATIONSHIP`) to count cases on the day they *closed*.
- **As-of backlog**: open cases at the end of the selected period.
- **Field parameter** to switch the trend chart between six metrics.
- **Measure-driven colour** for rule precision, and a **dynamic headline** sentence.
- **Typology-safe rates**: a fraud-type filter narrows the fraud counted, not the population.
- Generated and validated by script: `tools/build_semantic_model.py`, `tools/build_report.py`
  and `tools/validate_pbir.py` (checks against Microsoft's published JSON schemas and every
  field and DAX reference against the model).

---

## 5 · Website

`site/` is plain HTML, CSS and JavaScript with ECharts. It reads `site/data/kitapay.json`:
pre-aggregated counts at the grain of the filters, never raw transactions. Global filters,
click-a-bar cross-filtering, the threshold slider, a sortable rule scorecard and a table view
for every chart. Totals match the SQL and Power BI exactly.

Run it: see [`site/HOW_TO_RUN.md`](site/HOW_TO_RUN.md) (one `python -m http.server` command).

---

## Recommendations

1. **Make R01 velocity need a partner rule.** −37% alerts, precision 12.7% → 20%, recall
   unchanged, ~2.7 analyst hours a day back.
2. **Close the sub-RM1,500 scam gap.** 148 scam transfers (RM144k, 9% of scam loss) sat under
   the R05 limit. Test RM1,000 for customers aged 55+.
3. **Staff for campaigns and nights.** Temporary night cover in campaign weeks.
4. **Treat speed as money.** Prioritise Critical cases for real-time holds; noise reduction
   (action 1) moves real cases up the queue.
5. **Coach new joiners.** Under-6-month analysts take 21.6 min per case vs 14.7 for 18+ months.
6. **Protect device data.** The strongest signal; the only production misses had no device ID.

## Limitations and what I would do next

- **Synthetic data.** Patterns were designed to be realistic, but the effect sizes are the
  simulation's, not a real market's. The method is the deliverable.
- **Back-test, not experiment.** A real rule change would run in shadow mode first and be
  measured on new fraud, not on the data it was tuned on.
- **Label maturity.** Recent fraud is under-reported; a production version would show
  "matured" rates (e.g. only transactions older than 30 days) alongside raw ones.
- **Regulation** is mentioned only in general terms (for example, that payment providers are
  expected to monitor and report suspicious activity). Nothing here is legal advice or a
  claim about a specific rule.
- Next: a weekly rule-performance snapshot table, alert-to-case funnel by queue, and cost per
  alert to turn analyst hours into ringgit.

---

## Repository map

```
ai-reference/
├── run_all.py                     one command: data → SQL → checks → site data
├── data/
│   ├── generate_data.py           seeded synthetic data generator
│   └── sample/                    5,000-row sample of every raw table (full data is rebuilt)
├── sql/
│   ├── 01_staging.sql             clean + quality log
│   ├── 02_detection_rules.sql     8 rules → rule_hits
│   ├── 03_risk_score.sql          score, bands, reconciliation
│   ├── 04_star_schema.sql         dims + facts, exported for Power BI
│   └── 05_analysis_questions.sql  10 business questions with written answers
├── powerbi/
│   ├── KitaPayFraudOps.pbip       open this in Power BI Desktop
│   ├── KitaPayFraudOps.SemanticModel/   TMDL model (90 measures)
│   ├── KitaPayFraudOps.Report/          PBIR report
│   ├── theme/                     shared colour theme (also used by the site)
│   ├── REPORT_SPEC.md             page-by-page blueprint
│   └── HOW_TO_OPEN.md
├── site/                          static website + HOW_TO_RUN.md
├── tools/                         generators and validator for the Power BI and site files
├── docs/executive_summary.md      one-page summary for a non-technical reader
└── LEARNING_NOTES.md              why, how, DAX walkthrough, rebuild checklist, interview prep
```

## Run everything

```bash
pip install pandas numpy duckdb
```

```bash
python ai-reference/run_all.py --questions
```

```bash
python -m http.server 8000 --directory ai-reference/site
```

Then open <http://localhost:8000>, and open `ai-reference/powerbi/KitaPayFraudOps.pbip` in
Power BI Desktop (see `HOW_TO_OPEN.md`).

---
*Synthetic data generated for portfolio purposes. KitaPay is fictional.*
