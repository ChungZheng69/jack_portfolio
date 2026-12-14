-- =============================================================================
-- 05_analysis_questions.sql: ten questions a fraud ops lead would ask
-- =============================================================================
-- Each query answers one question. The comment under it gives the answer as
-- of the committed data (seed 42) and what an ops team should do about it.
-- "Fraud" means confirmed fraud: transactions with a fraud report by the
-- extract date (7 Dec 2026).
-- =============================================================================

-- Q1. Where is fraud loss coming from?
SELECT fraud_typology,
       COUNT(*)                                                AS fraud_txns,
       SUM(loss_myr)                                           AS loss_myr,
       ROUND(100.0 * SUM(loss_myr) / SUM(SUM(loss_myr)) OVER (), 1) AS pct_of_loss,
       ROUND(AVG(amount_myr), 0)                               AS avg_txn_myr
FROM fact_transactions
WHERE is_fraud
GROUP BY 1
ORDER BY loss_myr DESC;
-- ANSWER: Impersonation scams are 74% of gross loss (RM1.66M of RM2.25M) from
-- only 560 transactions: few cases, big tickets (avg RM2,962). Promo abuse is
-- the opposite: 312 transactions but 0.2% of loss. Mule cash-outs carry RM0
-- loss by design (the victim's transfer is already counted), but at
-- RM10k each they are where stolen money leaves the platform.
-- ACTION: point analyst time at scams first; treat promo abuse as a
-- marketing-cost problem, not a loss problem.

-- Q2. Is fraud going up? (monthly fraud rate in basis points)
SELECT strftime(date, '%Y-%m')                                       AS month,
       COUNT(*)                                                      AS txns,
       SUM(is_fraud::INT)                                            AS fraud_txns,
       ROUND(10000.0 * SUM(is_fraud::INT) / COUNT(*), 1)             AS fraud_rate_bps,
       SUM(loss_myr)                                                 AS loss_myr
FROM fact_transactions
GROUP BY 1
ORDER BY 1;
-- ANSWER: The rate rose from 32 bps in June to 66 bps in November, with peaks in
-- the campaign months (Aug 62 bps, Nov 66 bps). Part of the jump is promo
-- abuse during campaigns, part is more scams as volume grows.
-- CAVEAT: recent months are understated until all reports arrive (chargebacks
-- take ~3 weeks). Read the last month with care ("label maturity").

-- Q3. When does account takeover happen?
SELECT CASE WHEN txn_hour < 6 THEN '00-05' WHEN txn_hour < 12 THEN '06-11'
            WHEN txn_hour < 18 THEN '12-17' ELSE '18-23' END        AS hour_block,
       SUM((fraud_typology = 'Account takeover')::INT)               AS ato_txns,
       ROUND(100.0 * SUM((fraud_typology = 'Account takeover')::INT)
             / SUM(SUM((fraud_typology = 'Account takeover')::INT)) OVER (), 1) AS pct_of_ato,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1)            AS pct_of_all_txns
FROM fact_transactions
GROUP BY 1
ORDER BY 1;
-- ANSWER: 62% of account takeover happens between midnight and 6am, when only
-- 6% of normal transactions happen. Attackers move while the victim sleeps.
-- ACTION: the night shift needs enough people for Critical ATO alerts, and a
-- real-time hold on Critical alerts matters most at night.

-- Q4. Which rules earn their keep? (back-test over every transaction)
SELECT r.rule_label,
       COUNT(*)                                                  AS hits,
       SUM(h.is_fraud::INT)                                      AS fraud_hits,
       ROUND(100.0 * SUM(h.is_fraud::INT) / COUNT(*), 1)         AS precision_pct,
       SUM(h.loss_myr)                                           AS fraud_value_flagged_myr,
       ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM fact_rule_hits), 1) AS pct_of_all_hits
FROM fact_rule_hits AS h
JOIN dim_rule AS r USING (rule_id)
GROUP BY 1
ORDER BY precision_pct;
-- ANSWER: R01 velocity is 26% of all rule hits at 2% precision: almost all
-- bill-splitting friends. R05 first-time payee (46%) and R04 device sharing
-- (41%) are the sharpest rules. R05 alone flags RM1.7M of fraud value.
-- R03 mule fan-in looks weak (8%) but it is the only rule that catches mule
-- cash-outs; tune it, don't drop it.

-- Q5. What happens if we move the alert threshold? (what-if back-test)
-- Analyst hours assume the average handle time we actually observed (minutes).
WITH aht AS (SELECT AVG(handle_time_min) AS m FROM fact_cases),
     t AS (SELECT * FROM (VALUES (30), (35), (40), (50), (70)) AS v(threshold))
SELECT t.threshold,
       ROUND(COUNT(*) FILTER (WHERE f.risk_score >= t.threshold) / 183.0, 1)    AS alerts_per_day,
       ROUND(100.0 * COUNT(*) FILTER (WHERE f.risk_score >= t.threshold AND f.is_fraud)
             / NULLIF(COUNT(*) FILTER (WHERE f.risk_score >= t.threshold), 0), 1) AS precision_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE f.risk_score >= t.threshold AND f.is_fraud)
             / COUNT(*) FILTER (WHERE f.is_fraud), 1)                            AS fraud_caught_pct,
       ROUND(100.0 * SUM(f.loss_myr) FILTER (WHERE f.risk_score >= t.threshold)
             / SUM(f.loss_myr), 1)                                               AS loss_covered_pct,
       ROUND(COUNT(*) FILTER (WHERE f.risk_score >= t.threshold) * (SELECT m FROM aht) / 60 / 183.0, 1)
                                                                                 AS analyst_hours_per_day
FROM t
CROSS JOIN fact_transactions AS f
WHERE f.date < DATE '2026-12-01'
GROUP BY t.threshold
ORDER BY t.threshold;
-- ANSWER: Raising the threshold is a blunt tool. Going from 30 to 35 halves
-- alerts (54 -> 26 a day) but fraud caught falls from 81% to 39%, because a
-- scam that only trips R05 scores exactly 30. Precision barely moves.
-- See Q5b for a better option.

-- Q5b. Better option: velocity (R01) only counts when another rule also fires.
WITH x AS (
    SELECT is_fraud, loss_myr, risk_score,
           CASE WHEN rules_hit = 'R01' THEN 0 ELSE risk_score END AS score_r01_needs_partner
    FROM fact_transactions
    WHERE date < DATE '2026-12-01'
)
SELECT scenario,
       ROUND(COUNT(*) FILTER (WHERE s >= 30) / 183.0, 1)                                 AS alerts_per_day,
       ROUND(100.0 * COUNT(*) FILTER (WHERE s >= 30 AND is_fraud)
             / COUNT(*) FILTER (WHERE s >= 30), 1)                                        AS precision_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE s >= 30 AND is_fraud)
             / COUNT(*) FILTER (WHERE is_fraud), 1)                                       AS fraud_caught_pct,
       ROUND(100.0 * SUM(loss_myr) FILTER (WHERE s >= 30) / SUM(loss_myr), 1)            AS loss_covered_pct
FROM (SELECT 'Today: threshold 30' AS scenario, risk_score AS s, is_fraud, loss_myr FROM x
      UNION ALL
      SELECT 'R01 needs a partner rule', score_r01_needs_partner, is_fraud, loss_myr FROM x)
GROUP BY 1
ORDER BY 1 DESC;
-- ANSWER: Alerts drop 37% (54 -> 34 a day) and precision rises from 12.7% to
-- 20%, while fraud caught stays at 81% (R01-only alerts held just 2 frauds
-- out of 3,599). At ~8 minutes each, that frees about 2.7 analyst hours a day.
-- ACTION: this is the first rule change to propose.

-- Q6. How much scam loss slips under the R05 RM1,500 limit?
SELECT CASE WHEN amount_myr >= 1500 THEN 'RM1,500+' WHEN amount_myr >= 1000 THEN 'RM1,000-1,499'
            ELSE 'Under RM1,000' END                                AS amount_band,
       COUNT(*)                                                     AS scam_txns,
       SUM(is_alerted::INT)                                         AS alerted,
       SUM(loss_myr)                                                AS loss_myr,
       SUM(loss_myr) FILTER (WHERE NOT is_alerted)                  AS loss_not_alerted_myr
FROM fact_transactions
WHERE fraud_typology = 'Impersonation scam'
GROUP BY 1
ORDER BY 1;
-- ANSWER: All 412 scam transfers of RM1,500+ were alerted; none of the 148
-- below it were. That gap is RM144k of loss (9% of scam loss).
-- ACTION: test R05 at RM1,000 for customers aged 55+, who are most targeted.

-- Q7. Are we meeting SLA, and when do we miss it?
SELECT strftime(date, '%Y-%m')                                   AS month,
       COUNT(*)                                                  AS cases,
       ROUND(100.0 * AVG(sla_breached::INT), 1)                  AS sla_breach_pct,
       ROUND(100.0 * AVG(sla_breached::INT) FILTER (WHERE opened_shift = 'Day'), 1)   AS day_breach_pct,
       ROUND(100.0 * AVG(sla_breached::INT) FILTER (WHERE opened_shift = 'Night'), 1) AS night_breach_pct,
       ROUND(MEDIAN(resolution_hours), 2)                        AS median_resolution_h
FROM fact_cases
GROUP BY 1
ORDER BY 1;
-- ANSWER: SLA is fine in quiet months (<1% breach) and breaks during
-- campaigns: 13% in September and 20% in November (night 22%). Medium cases
-- sit while Critical ones are handled first, and night shift has half the
-- people. 11% of Critical cases miss their 1-hour SLA.
-- ACTION: add temporary night cover in campaign weeks, and cut noise (Q5b).

-- Q8. Does speed matter? Recovery rate by how fast confirmed fraud was closed.
SELECT age_bucket,
       COUNT(*)                                                       AS confirmed_cases,
       SUM(amount_myr)                                                AS fraud_value_myr,
       SUM(recovered_myr)                                             AS recovered_myr,
       ROUND(100.0 * SUM(recovered_myr) / SUM(amount_myr), 1)         AS recovery_pct
FROM fact_cases
WHERE outcome = 'Confirmed fraud'
GROUP BY 1
ORDER BY 1;
-- ANSWER: Speed is money. Confirmed fraud closed within 1 hour recovered 46%
-- of its value; 1-4 hours 25%; 4-12 hours 8%; after 12 hours almost nothing.
-- This is the strongest argument for cutting false-positive noise: every
-- velocity false positive delays a real case behind it.

-- Q9. How productive is each tenure group?
SELECT a.tenure_band,
       COUNT(DISTINCT c.analyst_id)                                         AS analysts,
       COUNT(*)                                                             AS cases_closed,
       ROUND(AVG(c.handle_time_min), 1)                                     AS avg_handle_min,
       ROUND(100.0 * AVG((c.outcome = 'Insufficient info')::INT), 1)        AS insufficient_info_pct
FROM fact_cases AS c
JOIN dim_analyst AS a USING (analyst_id)
WHERE NOT c.is_open
GROUP BY 1
ORDER BY 1;
-- ANSWER: Analysts with under 6 months tenure take 21.6 min per case vs 14.7
-- for 18+ months, with a similar "insufficient info" rate. Pair new joiners
-- on the Scam & Mule queue, where handle time is longest.

-- Q10. Which accounts are riskiest: new devices, new accounts?
SELECT account_age_band,
       device_status,
       COUNT(*)                                              AS txns,
       SUM(is_fraud::INT)                                    AS fraud_txns,
       ROUND(10000.0 * SUM(is_fraud::INT) / COUNT(*), 0)     AS fraud_rate_bps
FROM fact_transactions
WHERE is_outflow
GROUP BY 1, 2
HAVING COUNT(*) >= 200
ORDER BY fraud_rate_bps DESC
LIMIT 8;
-- ANSWER: An outflow from a new device on an established account (90+ days)
-- is ~19x riskier than one from a known device: 1,164-1,198 bps vs 41-63 bps.
-- Brand-new accounts (0-6 days) are also high (815 bps): stolen-card
-- top-ups and mules. Device age is the single strongest signal in this data.
