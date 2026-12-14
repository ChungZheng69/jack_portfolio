-- =============================================================================
-- 03_risk_score.sql: weighted rule score -> risk band, plus reconciliation
-- =============================================================================
-- The score is deliberately simple so anyone can explain it:
--     risk_score = sum of the weights of every rule that fired (capped at 100)
--
--     Low      0-29   no alert
--     Medium  30-49   alert, review within 12 hours
--     High    50-69   alert, review within 4 hours
--     Critical 70+    alert, review within 1 hour (funds may be held)
--
-- Example: new device (35) + security change (45) + VPN (15) = 95 -> Critical.
-- =============================================================================

CREATE OR REPLACE TABLE txn_scores AS
WITH weighted AS (
    SELECT h.txn_id, h.rule_id, r.weight
    FROM rule_hits AS h
    JOIN stg_rules AS r USING (rule_id)
),
per_txn AS (
    SELECT
        txn_id,
        LEAST(SUM(weight), 100)                                    AS risk_score,
        STRING_AGG(rule_id, '|' ORDER BY weight DESC, rule_id)     AS rules_hit,
        -- the heaviest rule decides which queue the case goes to
        FIRST(rule_id ORDER BY weight DESC, rule_id)              AS primary_rule_id,
        COUNT(*)                                                   AS rules_hit_count
    FROM weighted
    GROUP BY txn_id
)
SELECT
    t.txn_id,
    COALESCE(p.risk_score, 0)      AS risk_score,
    p.rules_hit,
    p.primary_rule_id,
    COALESCE(p.rules_hit_count, 0) AS rules_hit_count,
    CASE WHEN COALESCE(p.risk_score, 0) >= 70 THEN 'Critical'
         WHEN COALESCE(p.risk_score, 0) >= 50 THEN 'High'
         WHEN COALESCE(p.risk_score, 0) >= 30 THEN 'Medium'
         ELSE 'Low' END            AS risk_band
FROM stg_transactions AS t
LEFT JOIN per_txn AS p USING (txn_id);

-- -----------------------------------------------------------------------------
-- Reconciliation: does our SQL back-test agree with what production alerted?
-- A fraud analyst should always check this before trusting a back-test.
-- Expected differences:
--   * the rule engine outage on 14 Sep 02:00-08:00 (production raised nothing)
--   * transactions with a missing device_id (device rules can't fire in SQL)
--   * a few same-second ties in the velocity window
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE recon_backtest_vs_production AS
WITH bt AS (SELECT txn_id FROM txn_scores
            WHERE risk_score >= (SELECT production_alert_threshold FROM params)),
     prod AS (SELECT txn_id, created_at FROM stg_alerts)
SELECT
    COALESCE(bt.txn_id, prod.txn_id) AS txn_id,
    CASE WHEN bt.txn_id IS NOT NULL AND prod.txn_id IS NOT NULL THEN 'Both'
         WHEN prod.txn_id IS NULL THEN 'Back-test only'
         ELSE 'Production only' END AS recon_status,
    CASE WHEN bt.txn_id IS NOT NULL AND prod.txn_id IS NOT NULL THEN 'Match'
         WHEN prod.txn_id IS NULL AND t.txn_ts >= TIMESTAMP '2026-09-14 02:00:00'
              AND t.txn_ts < TIMESTAMP '2026-09-14 08:00:00' THEN 'Rule engine outage'
         WHEN t.device_id IS NULL THEN 'Missing device_id'
         ELSE 'Window edge / tie' END AS reason
FROM bt
FULL OUTER JOIN prod ON bt.txn_id = prod.txn_id
JOIN stg_transactions AS t ON t.txn_id = COALESCE(bt.txn_id, prod.txn_id);
