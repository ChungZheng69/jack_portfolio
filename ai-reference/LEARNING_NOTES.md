# Learning notes: KitaPay Fraud Ops reference build

These notes are the mentor's half of the project. The rest of `ai-reference/` shows *what*
was built; this file explains *why*, walks through the DAX that matters, and gives you a
plan to rebuild it in your own hands, which is the version you should show employers.

Contents

1. [Why each decision was made](#1-why-each-decision-was-made)
2. [What is new compared with a basic T&S dashboard](#2-what-is-new-compared-with-a-basic-ts-dashboard)
3. [The 10 key DAX measures, line by line](#3-the-10-key-dax-measures-line-by-line)
4. [SQL patterns worth stealing](#4-sql-patterns-worth-stealing)
5. [Rebuild it yourself: checklist](#5-rebuild-it-yourself-checklist)
6. [Eight interview questions (KL fintech) with answer outlines](#6-eight-interview-questions-kl-fintech-with-answer-outlines)
7. [Glossary](#7-glossary)
8. [Five-minute interview demo script](#8-five-minute-interview-demo-script)

---

## 1. Why each decision was made

| Decision | Why | What was rejected, and why |
|---|---|---|
| **Simulate the data** instead of using a public dataset | Public fraud datasets are card-only, anonymised columns (V1…V28) with no devices, payees, cases or analysts. Fraud *ops* needs queues, SLAs and late labels. | Kaggle card data: no ops story, and every recruiter has seen it. |
| **Five typologies with legit look-alikes** | False positives come from normal people doing odd things (bill splits, new phones). Without look-alikes every rule looks perfect and there is nothing to analyse. | Random noise labels: unrealistic and unexplainable. |
| **Deliberately messy data, logged** | Real extracts are messy. Showing *how* you cleaned it (and counting it) is a stronger signal than clean data. | Hiding the cleaning: wastes the most "real job" part of the work. |
| **Seeded generator** | Same seed → same numbers everywhere (SQL, Power BI, site, docs). Reviewers can reproduce it. | Unseeded runs: numbers in the README would drift. |
| **DuckDB** for SQL | Runs anywhere with `pip install`, reads CSV directly, supports modern SQL (`QUALIFY`, `ASOF JOIN`). Same SQL style as BigQuery/Snowflake, which KL fintechs use. | SQL Server/Postgres: needs a server; SQLite: weak window and date support. |
| **Weighted rules, not ML** | Fraud ops analysts own rules, thresholds and queues. A weighted score is explainable line by line to a manager, an auditor or a customer. | A model: black box, and the role you are targeting tunes rules more than it trains models. |
| **Back-test + reconciliation** | "My SQL says X, production says Y, and here is why for every mismatch" is exactly what a risk ops analyst does weekly. | Trusting one source: you cannot tell bugs from fraud. |
| **Star schema, four facts** | Transactions, alerts, cases and rule hits have different grains. Shared dimensions let one slicer filter all four correctly. | One flat table: double counting and slow, fragile DAX. |
| **PBIP with TMDL + PBIR** | Text files diff in Git, so the model is reviewable like code. It also shows you can work the way BI teams are moving. | `.pbix`: a binary blob no one can review on GitHub. |
| **Comparisons on every KPI** | A number without context is not a KPI. "RM2.25M" means nothing; "▲ 19.9% vs last month" starts a conversation. | Bare cards: the most common weakness in junior dashboards. |
| **Threshold what-if** | Lets the audience *feel* the precision/recall trade-off instead of being told about it. | A static table of thresholds: correct but forgettable. |
| **Story pages, each answering one question** | Executives read pages as a story: overview → why → what we catch → can we cope → what to do. | Pages by data source ("Transactions", "Cases"): makes the reader do the analysis. |
| **Static website** | Recruiters will not install Power BI. A link they can click in 10 seconds gets seen. | Publish-to-web from Power BI: needs a licence and exposes data publicly. |
| **Pre-aggregated JSON, not raw rows** | 586 KB instead of 75 MB; loads instantly; no row-level data leaves the pipeline. | Shipping transactions: slow and a bad privacy habit even with fake data. |
| **Typology-safe rates** | Filtering to "scams" and seeing a 100% fraud rate is a classic dashboard bug. The denominator should stay "all transactions". | Default DAX behaviour: technically correct, practically misleading. |
| **No dual-axis charts** | Two y-scales let the chart say anything. Separate charts or one shared % axis are honest. | Column + line combos: popular, but readers misjudge them. |

---

## 2. What is new compared with a basic T&S dashboard

A typical Trust & Safety dashboard counts tickets, AHT and SLA by queue. This project keeps
all of that (it is your strength) and adds the risk layer on top:

| Basic T&S dashboard | This project adds |
|---|---|
| Volume of tickets/cases | Value at risk in ringgit: gross loss, recovered, **net loss** |
| SLA % and AHT | SLA by **risk band** (Critical 1h vs Medium 12h) and by shift; AHT by tenure |
| QA pass rate | **Precision / false-positive rate** per rule: QA for the detection logic itself |
| Cases closed | **Recovery vs time to close**: proving speed is worth money |
| Single flat table | **Star schema** with four facts and an inactive relationship |
| Month filter | **Prior-period comparison** on every KPI, rolling 7-day trends, as-of backlog |
| Static thresholds | **What-if parameter** that back-tests every threshold live |
| Charts | **Narrative**: each page asks a question; a dynamic headline; recommendations tied to numbers |
| Manual clicks | **Drill-through** from any account to an Account 360 page |
| Excel export | **SQL detection rules** with a reconciliation against production |

In an interview, say it this way: *"I took the ops metrics I already run every day (queues,
SLA, AHT, QA) and connected them to money and detection quality."*

---

## 3. The 10 key DAX measures, line by line

All measures live in `powerbi/KitaPayFraudOps.SemanticModel/definition/tables/_Measures.tmdl`,
each with a description you can see by hovering in Power BI.

### 1. Fraud Rate (bps): a ratio that survives filters

```dax
Fraud Rate (bps) =
    DIVIDE ( [Fraud Txn], CALCULATE ( [Total Txn], REMOVEFILTERS ( dim_typology ) ) ) * 10000
```

1. `[Fraud Txn]` counts fraud transactions in the current filter context (it is
   `CALCULATE ( COUNTROWS ( fact_transactions ), fact_transactions[is_fraud] = TRUE () )`).
2. `CALCULATE ( [Total Txn], REMOVEFILTERS ( dim_typology ) )` counts *all* transactions, but
   ignores any fraud-type filter. Without this, selecting "Impersonation scam" would divide
   scams by scams = 100%.
3. `DIVIDE` returns BLANK instead of an error when the denominator is 0.
4. `* 10000` turns a fraction into basis points: 0.0050 → 50 bps. Fraud rates are tiny, and
   "50 bps" is easier to say and compare than "0.50%".

### 2. Cases Closed: counting on a different date

```dax
Cases Closed =
    CALCULATE (
        COUNTROWS ( fact_cases ),
        USERELATIONSHIP ( fact_cases[closed_date], dim_date[date] ),
        fact_cases[is_open] = FALSE ()
    )
```

1. `fact_cases` has two dates: when the case opened (active relationship to `dim_date`) and
   when it closed (an **inactive** relationship; a table can only have one active path).
2. `USERELATIONSHIP` switches to the closed-date path *for this measure only*, so a date
   slicer now means "closed in this period".
3. `fact_cases[is_open] = FALSE ()` excludes open cases, which have no closed date.
4. Put Cases Opened and Cases Closed side by side and the gap is your backlog growth.

### 3. Backlog (Open Cases): an as-of snapshot

```dax
Backlog (Open Cases) =
    VAR _end = MIN ( MAX ( dim_date[date] ), [_Last Data Date] )
    RETURN
        CALCULATE (
            COUNTROWS ( fact_cases ),
            REMOVEFILTERS ( dim_date ),
            FILTER (
                fact_cases,
                fact_cases[date] <= _end
                    && ( ISBLANK ( fact_cases[closed_date] ) || fact_cases[closed_date] > _end )
            )
        )
```

1. `VAR _end`: the last day in the current selection, capped at the last day with data (the
   date table runs a week past it to the extract date).
2. `REMOVEFILTERS ( dim_date )`: a backlog on 30 Nov must include cases opened in October,
   so the date slicer's own filter is removed first.
3. `FILTER ( fact_cases, ... )` keeps cases opened on or before `_end` that were not yet
   closed at `_end` (still open, or closed later).
4. Result: "how many cases were sitting in the queue at the end of that day". Put it on a
   line chart by date and you see the backlog build up in campaign weeks.

### 4. _Cmp End and _Cmp Days: the comparison window helpers

```dax
_Cmp End = MIN ( MAX ( dim_date[date] ), [_Last Data Date] )

_Cmp Days =
    VAR _start = MAX ( MIN ( dim_date[date] ), [_First Data Date] )
    VAR _end = [_Cmp End]
    VAR _days = INT ( _end - _start ) + 1
    RETURN IF ( _start - _days >= [_First Data Date], _days, 30 )
```

1. `_Cmp End` is where the current window ends: the end of the selection, but never past
   real data.
2. `_start` is where the selection begins, never before real data.
3. `_days` is the selection's length in days (dates subtract to a number of days).
4. The `IF` asks: is there a full window of the same length *before* the selection? If yes,
   compare the whole selection with that earlier window. If not (e.g. the whole six months is
   selected), fall back to "last 30 days vs the 30 before". This is why the KPI subtitles
   always have something to compare.
5. Both are hidden helpers (`isHidden`), used by every "vs PP" measure. Writing the logic once
   keeps the KPIs consistent.

### 5. Fraud Loss vs PP %: the period-over-period pattern

```dax
Fraud Loss vs PP % =
    VAR _days = [_Cmp Days]
    VAR _end = [_Cmp End]
    VAR _cur = CALCULATE ( [Fraud Loss (MYR)], DATESBETWEEN ( dim_date[date], _end - _days + 1, _end ) )
    VAR _prev = CALCULATE ( [Fraud Loss (MYR)], DATESBETWEEN ( dim_date[date], _end - 2 * _days + 1, _end - _days ) )
    RETURN DIVIDE ( _cur - _prev, _prev )
```

1. Read the two helpers once into variables (each is evaluated once, so it is also faster).
2. `_cur`: loss in the window that ends at `_end` and is `_days` long. `DATESBETWEEN` replaces
   the date filter with exactly that range.
3. `_prev`: the same length, immediately before.
4. `DIVIDE ( _cur - _prev, _prev )`: relative change, BLANK if there was no prior loss.
5. The same five lines, with a different base measure, give every other "vs PP" measure.
   For percentages (precision, SLA breach) the result is `( _cur - _prev ) * 100` in
   **percentage points**, because "SLA breach up 50%" and "up 5 points" mean very different
   things.

### 6. Fraud Loss Delta Text: a KPI subtitle with direction

```dax
Fraud Loss Delta Text =
    VAR _d = [Fraud Loss vs PP %]
    RETURN IF ( ISBLANK ( _d ), "no prior period",
        FORMAT ( _d, "▲ 0.0%;▼ 0.0%;● 0.0%" ) & "  " & [Comparison Label] )
```

1. `FORMAT` with three sections separated by `;` formats positive, negative and zero
   differently. Here each section starts with its own arrow, so no `IF` is needed.
2. The minus sign disappears in the negative section, because the ▼ already says it.
3. `[Comparison Label]` appends "last 30d vs prior 30d", so the reader knows what is compared.
4. Put this measure in a small card under the KPI card. Text measures cannot be colour-coded
   by value directly; the arrow does that job, and the KPI title says whether up is good.

### 7. Fraud Rate Rolling 7D (bps): smoothing daily noise

```dax
Fraud Rate Rolling 7D (bps) =
    CALCULATE ( [Fraud Rate (bps)], DATESINPERIOD ( dim_date[date], MAX ( dim_date[date] ), -7, DAY ) )
```

1. On a daily line chart, each point has one date in context. `MAX ( dim_date[date] )` is that
   date.
2. `DATESINPERIOD ( ..., -7, DAY )` returns the 7 days ending on it.
3. `CALCULATE` re-evaluates the fraud rate over those 7 days. Because the rate is a ratio of
   sums, this is the correct weighted 7-day rate, not an average of daily rates (which would
   over-weight quiet days).
4. This only works because `dim_date` is a proper date table (one row per day, marked as a
   date table in the model).

### 8. Fraud Caught @ Threshold and Precision @ Threshold: the what-if

```dax
Risk Score Threshold Value = SELECTEDVALUE ( 'Risk Score Threshold'[Risk Score Threshold], 30 )

Fraud Caught @ Threshold =
    VAR _t = [Risk Score Threshold Value]
    RETURN CALCULATE ( COUNTROWS ( fact_transactions ),
                       fact_transactions[risk_score] >= _t,
                       fact_transactions[is_fraud] = TRUE () )

Precision @ Threshold =
    DIVIDE ( [Fraud Caught @ Threshold], CALCULATE ( [Alerts @ Threshold], REMOVEFILTERS ( dim_typology ) ) )
```

1. `'Risk Score Threshold'` is a disconnected table of 0, 5, …, 100 (`GENERATESERIES`). It has
   no relationship, so selecting a value filters nothing by itself.
2. `SELECTEDVALUE ( ..., 30 )` reads the slicer, and defaults to production's 30 when nothing
   or several values are selected.
3. `Fraud Caught @ Threshold` counts fraud transactions whose score would have crossed `_t`.
   `Alerts @ Threshold` is the same without the fraud condition.
4. Precision = caught ÷ alerts; Recall = caught ÷ all fraud. Showing both next to "today (30)"
   makes the trade-off obvious: at 35 alerts halve but recall drops from 81% to 39%.
5. Why store `_t` in a variable first? Inside `CALCULATE`, a measure reference used in a
   filter would be evaluated in the wrong context; the variable fixes its value up front.

### 9. Cases per Analyst per Shift: a BPO number done properly

```dax
Analyst Shifts Worked =
    CALCULATE (
        COUNTROWS ( SUMMARIZE ( fact_cases, fact_cases[analyst_id], fact_cases[work_shift_date] ) ),
        NOT ISBLANK ( fact_cases[work_shift_date] )
    )

Cases per Analyst per Shift =
    DIVIDE ( CALCULATE ( [Cases Opened], NOT ISBLANK ( fact_cases[work_shift_date] ) ), [Analyst Shifts Worked] )
```

1. "Per analyst per shift" needs the number of **analyst-shifts**: each distinct pair of
   (analyst, shift date).
2. `SUMMARIZE ( fact_cases, analyst_id, work_shift_date )` builds a table of those distinct
   pairs; `COUNTROWS` counts them.
3. `work_shift_date` is the shift's start date, so a night shift that runs past midnight
   still counts once (the SQL assigns times before 07:00 to the previous day).
4. Unassigned cases have no shift date and are excluded from both sides of the division.
5. A naive `[Cases] / DISTINCTCOUNT ( analyst_id )` gives cases per analyst for the whole
   period, which grows with the date range and is meaningless for staffing.

### 10. Rule Share of Hits %: "of the whole queue"

```dax
Rule Share of Hits % =
    DIVIDE ( [Rule Hits], CALCULATE ( [Rule Hits], REMOVEFILTERS ( dim_rule ) ) )
```

1. In the rule table, each row filters `dim_rule` to one rule, so `[Rule Hits]` is that
   rule's hits.
2. `REMOVEFILTERS ( dim_rule )` removes only the rule filter, keeping date, state and other
   slicers. The denominator is "all rule hits in this selection".
3. This is the measure that exposes R01: 26% of all hits at 2% precision. Pair "share of
   work" with "precision" and the noisy rule is obvious.

**Two more worth reading:** `Exec Headline` uses `TOPN` and string concatenation to write a
sentence that updates with every filter, and `Rule Precision Color` returns a hex colour that
the precision bars use through *Format › Colour › fx › Field value*.

---

## 4. SQL patterns worth stealing

| Pattern | Where | What it does |
|---|---|---|
| `QUALIFY ROW_NUMBER() OVER (...) = 1` | `01_staging.sql` (alerts) | De-duplicates without a subquery |
| `COUNT(*) OVER (PARTITION BY user_id ORDER BY txn_ts RANGE BETWEEN INTERVAL 1 HOUR PRECEDING AND CURRENT ROW)` | `02` R01 | Velocity: events in a sliding time window |
| `ASOF JOIN ... ON a.user_id = b.user_id AND a.txn_ts >= b.event_ts` | `02` R06, R07 | "Most recent event before this transaction" without a correlated subquery |
| Self-join with `COUNT(DISTINCT sender)` | `02` R03 | Fan-in: many senders to one receiver |
| `FIRST(rule_id ORDER BY weight DESC)` | `03` | Pick the primary rule per transaction |
| `FULL OUTER JOIN` + `CASE` reason | `03` reconciliation | Explain every mismatch between two systems |

---

## 5. Rebuild it yourself: checklist

The goal is a version that is genuinely yours: your own SQL, your own DAX, your own words.
Use this folder as the answer key, not as the submission. Plan for **3–4 weekends**.

**Week 1: data and SQL**
- [ ] Read `data/generate_data.py` top to bottom. Change the seed, one typology's volume and one
      legit behaviour; rerun and see what moves.
- [ ] Write `01_staging.sql` yourself from the MESSY DATA list. Compare your quality log with mine.
- [ ] Write rules R01, R05 and R07 yourself. Check your hit counts match `rule_hits`.
- [ ] Write the reconciliation and explain each mismatch in one sentence.
- [ ] Answer three of the questions in `05_analysis_questions.sql` before reading my answers.

**Week 2: model**
- [ ] In Power BI Desktop, build the star schema from `data/model/*.csv` with **Get data**, not
      by opening my project. Mark `dim_date` as the date table; turn off auto date/time.
- [ ] Create the relationships, including the inactive `closed_date` one.
- [ ] Write the 10 measures in section 3 from memory, then check against mine.
- [ ] Add the threshold parameter (**Modeling › New parameter › Numeric range**).

**Week 3: report**
- [ ] Sketch the five pages on paper first: the question, three to five visuals, the takeaway.
- [ ] Build them with the theme in `powerbi/theme/`. Every KPI card gets a comparison.
- [ ] Add the drill-through page and test it from two different pages.
- [ ] Sync slicers (**View › Sync slicers**), add a reset button and page navigation.
- [ ] Save as **.pbip**, commit, and look at the diff: that is what reviewers will read.

**Week 4: tell the story**
- [ ] Write your own executive summary in under 300 words.
- [ ] Record a 5-minute walkthrough using the demo script in section 8.
- [ ] Put the website on your portfolio and link the repo.
- [ ] Rehearse the interview questions below out loud.

**Make it yours (pick at least one)**
- [ ] A rule I did not write (e.g. dormant account suddenly active).
- [ ] A "matured fraud rate" that only counts transactions older than 30 days.
- [ ] Cost per alert in ringgit (analyst hourly cost × handle time).
- [ ] A QA view: a 5% sample of closed cases re-reviewed, with an agreement rate (your T&S QA
      experience applied to fraud).

---

## 6. Eight interview questions (KL fintech) with answer outlines

Use the STAR shape loosely: context, what you did, the number, what you would do next.

**1. "Walk me through this project in two minutes."**
- Problem: e-wallet fraud ops needs to know where loss comes from, whether rules work, whether
  the team can cope.
- Built: simulated data with real-world mess → SQL rules and a reconciliation → star schema →
  Power BI story → website.
- One insight with a number: the busiest rule is 26% of the queue at 2% precision; fixing it
  cuts alerts 37% without losing fraud.
- Close: what you would do with real data (shadow test, matured labels).

**2. "How would you reduce false positives without missing more fraud?"**
- Measure per rule: share of hits and precision. Find the noisy, high-volume rule.
- Change the rule, not the global threshold: the threshold is blunt (35 halves alerts but
  recall drops 81% → 39%).
- Make it conditional (R01 only with a partner rule), back-test precision *and* recall.
- Shadow mode for two weeks, then switch; monitor weekly.

**3. "What would you put on a fraud operations dashboard?"**
- Outcome: gross loss, net loss, fraud rate (bps), recovery.
- Detection: alerts per day, precision, recall, per-rule performance.
- Operations: backlog, SLA breach by risk band, AHT, cases per analyst per shift.
- Every KPI with a comparison; every page answering one question.
- Keep regulatory reporting points general unless you know the firm's obligations.

**4. "Fraud labels arrive late. How does that affect your analysis?"**
- Chargebacks take weeks; customer reports take days. Recent periods look cleaner.
- Show a matured view (only transactions older than N days) next to the raw view.
- Be careful with rule tuning on recent data; annotate the last month as provisional.

**5. "Explain precision and recall to a non-technical manager. Which matters more?"**
- Precision: of the alerts we raise, how many are real. Recall: of the real fraud, how much we
  catch.
- For scams with big tickets, recall usually matters more (one miss is RM3,000), but precision
  sets the workload and SLA. It is a trade-off you manage with capacity numbers, not a
  single target.

**6. "Alerts doubled overnight. How do you investigate?"**
- Is it real or data? Duplicates, a rule deployment, an outage catch-up, a timezone shift.
- Break down by rule, channel, state, hour: one rule or everything?
- Check business context: a campaign launch, a payday, a new feature.
- Reconcile production alerts against a back-test; triage the queue by risk band meanwhile.

**7. "How would you spot money mule accounts?"**
- Fan-in: many distinct senders in a short window, then a fast cash-out or bank transfer.
- Supporting signals: young account, device shared with other accounts, inbound from known
  scam victims, round amounts.
- Network view: link accounts by device and payee; mules cluster.
- Mule cash-outs carry little direct loss, but they are where stolen money leaves the platform.

**8. "You come from Trust & Safety at a BPO. Why fraud, and what transfers?"**
- Queues, SLA, AHT, QA calibration and shift planning are exactly how fraud ops runs.
- QA on content decisions ≈ measuring false positives on fraud decisions.
- This project shows the added layer: money, detection logic, SQL and data modelling.
- Close with what you want to learn next: rule tuning in production, network analysis.

---

## 7. Glossary

| Term | Meaning |
|---|---|
| **bps** | Basis points: 1 bps = 0.01%. 50 bps = 0.5% = 1 in 200. |
| **Precision** | Share of alerts that were real fraud. |
| **Recall** | Share of all fraud that raised an alert. |
| **False positive** | An alert on a legitimate transaction. |
| **SLA** | Service level: the time allowed to close a case (here 1h / 4h / 12h by risk band). |
| **AHT** | Average handle time: analyst minutes per case. |
| **ATO** | Account takeover: a criminal gets into a real customer's account. |
| **Money mule** | An account used to receive and move stolen money on. |
| **Chargeback** | A card payment reversed by the cardholder's bank, often weeks later. |
| **Back-test** | Running new rules over past data to see what they would have caught. |
| **Shadow mode** | Running a rule in production without acting on it, to measure it safely. |
| **Label maturity** | How complete fraud labels are for a period, given reports arrive late. |

---

## 8. Five-minute interview demo script

Open the website first (it loads instantly), and have Power BI ready in a second window.

| Time | Show | Say |
|---|---|---|
| 0:00–0:40 | Website landing section | "KitaPay is a fictional Malaysian e-wallet. I simulated six months of data, 313k transactions, five fraud types and a 15-analyst queue, to answer the questions a fraud-ops lead asks on Monday morning." |
| 0:40–1:30 | Step 1 Overview: KPI cards, headline, loss by type | "Fraud cost RM2.25M gross, RM1.22M net. Every KPI has a comparison; November is worse than October. Scams are 74% of loss from just 560 transactions." Click **Impersonation scam** to show the whole page filter. |
| 1:30–2:15 | Step 2 Patterns: hour, device | "Account takeover happens between midnight and 6am. A new device on an old account is about 19 times riskier than a known one: the strongest signal in the data." |
| 2:15–3:15 | Step 3 Detection: rule table, slider 30 → 35 | Sort by precision. "R01 velocity is a quarter of the queue at 2% precision: friends splitting bills. If I raise the threshold to 35, alerts halve but we catch 39% of fraud instead of 81%. Better: make R01 need a partner rule; back-test says 37% fewer alerts, same fraud caught." |
| 3:15–4:00 | Step 4 Operations: SLA by month and shift, recovery by speed | "This is my BPO world: SLA breaks in campaign months, worst at night. And speed is money: closed within an hour recovers 46%, after 12 hours almost nothing." |
| 4:00–4:40 | Power BI: Account 360 drill-through, then the model view | Right-click an account → Drill through. "Star schema, four facts, 90 documented measures, saved as text so it is reviewable in Git." |
| 4:40–5:00 | Step 5 Actions | "Three asks: shadow-test the R01 change, pilot a lower payee limit for 55+, add campaign-week night cover. Caveat: this is synthetic data and a back-test; in a real team I would shadow-test first." |

Tips: rehearse with a timer; if the interviewer interrupts with a question, answer it and skip
ahead rather than finishing every step. Be upfront that the data is synthetic and that the
build used AI assistance as a reference, then show which parts you rebuilt yourself.

---
*Synthetic data generated for portfolio purposes. KitaPay is fictional.*
