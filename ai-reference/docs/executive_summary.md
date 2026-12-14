# KitaPay fraud operations: executive summary, June–November 2026

*For: Head of Fraud & Risk Operations. One page. Synthetic data; KitaPay is fictional.*

## Situation

Over six months KitaPay processed 313,265 transactions worth RM38.7M for 40,543 users.
1,553 of them were fraud (49.6 basis points, about 1 in 200), with **RM2.25M gross loss**.
The fraud team held or recovered RM1.03M, so **net loss was RM1.22M**.

Our eight detection rules raised 9,857 alerts. 12.7% were real fraud, and together they
caught 81% of all fraud. Fifteen analysts on day and night shifts worked every alert as a case.

## What we found

| | Finding | Evidence |
|---|---|---|
| 1 | **Scams are the loss problem.** | Impersonation scams are 74% of gross loss from 560 transactions (avg ~RM3,000 each). |
| 2 | **Fraud doubled into campaign months.** | 32 bps in June → 66 bps in November. Promo abuse and scams both rise with campaigns. |
| 3 | **One rule creates a quarter of the work for almost no fraud.** | Transfer velocity (R01): 26% of rule hits, 2% precision. Mostly friends splitting bills. |
| 4 | **The queue breaks in campaign months, especially at night.** | SLA breach under 1% in quiet months, 13% in September, 20% in November (22% at night). 11% of Critical cases miss their 1-hour SLA. |
| 5 | **Speed decides how much money comes back.** | Closed within 1 hour: 46% recovered. 1–4 hours: 25%. After 12 hours: almost nothing. |
| 6 | **Scams just under the RM1,500 limit go unseen.** | 148 scam transfers below the first-time-payee limit, about RM144k, raised no alert. |

## What we recommend

1. **Fix the velocity rule, not the threshold.** Count R01 only when another rule also fires.
   Back-test: alerts down 37% (54 → 34 a day), precision 12.7% → 20%, fraud caught unchanged at
   81%, about 2.7 analyst hours a day freed. *Raising the overall threshold instead would halve
   alerts but miss half the fraud (81% → 39% caught).*
2. **Pilot a lower first-time-payee limit (RM1,000) for customers aged 55+**, the group most
   targeted by impersonation scams. Measure extra alerts against scams caught.
3. **Add temporary night cover during campaign weeks**, sized from the November backlog.
4. **Hold Critical-alert payments in real time** where possible, since the first hour recovers
   the most money. The hours freed by action 1 go straight to faster closure.
5. **Pair analysts in their first six months on the Scam & Mule queue.** They take 21.6 minutes
   per case versus 14.7 for analysts with 18+ months.

## Decisions needed

- Approve a **two-week shadow test** of the R01 change (score but do not alert), then switch on.
- Approve the **RM1,000 pilot** for customers aged 55+.
- Confirm **campaign-week night staffing** with the BPO partner before the next campaign.

## Caveats

- November's fraud is still under-reported: chargebacks take about three weeks to arrive, so
  the latest month will rise as reports come in.
- Rule results are back-tests on past data. Real performance must be confirmed in shadow mode.
- Regulatory points are general (payment providers are expected to monitor and report
  suspicious activity) and are not legal advice.

---
*Synthetic data generated for portfolio purposes. KitaPay is fictional.*
