-- =============================================================================
-- 04_star_schema.sql: facts and dimensions for Power BI, exported as CSV
-- =============================================================================
-- Star schema = a few tall "fact" tables of events (transactions, alerts, cases,
-- rule hits) surrounded by small "dimension" tables you slice by (date, user,
-- state, channel...). Each fact holds the keys of the dimensions it needs, so
-- one slicer on a dimension filters every fact that is related to it.
--
-- Shared dimensions (dim_date, dim_location, dim_channel, dim_typology,
-- dim_risk_band) connect to *every* fact. That's what makes the synced slicers
-- on every report page work.
--
-- Output: data/model/*.csv (run from the ai-reference/ folder)
-- =============================================================================

-- ---------------------------------------------------------------------------
-- Dimensions
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE dim_date AS
WITH d AS (
    SELECT CAST(range AS DATE) AS date
    FROM range(DATE '2026-06-01', DATE '2026-12-08', INTERVAL 1 DAY)
)
SELECT
    date,
    CAST(strftime(date, '%Y%m%d') AS INT)                         AS date_key,
    year(date)                                                    AS year,
    month(date)                                                   AS month_num,
    strftime(date, '%b %Y')                                       AS month_label,   -- "Jun 2026"
    CAST(date_trunc('month', date) AS DATE)                       AS month_start,
    CAST(date_trunc('week', date) AS DATE)                        AS week_start,    -- Monday
    isodow(date)                                                  AS weekday_num,   -- 1 = Mon
    strftime(date, '%a')                                          AS weekday_name,
    isodow(date) >= 6                                             AS is_weekend,
    day(date)                                                     AS day_of_month,
    day(date) >= 25                                               AS is_payday_window,
    CASE WHEN date BETWEEN DATE '2026-08-24' AND DATE '2026-09-07' THEN 'Merdeka referral drive'
         WHEN date BETWEEN DATE '2026-11-04' AND DATE '2026-11-16' THEN '11.11 mega sale cashback'
         ELSE 'No campaign' END                                   AS campaign,
    date < DATE '2026-12-01'                                      AS in_reporting_period
FROM d;

CREATE OR REPLACE TABLE dim_location AS
SELECT state, region, state || ', Malaysia' AS state_for_map, sort_order
FROM (VALUES
    ('Selangor', 'Central', 1), ('Kuala Lumpur', 'Central', 2), ('Putrajaya', 'Central', 3),
    ('Penang', 'Northern', 4), ('Perak', 'Northern', 5), ('Kedah', 'Northern', 6), ('Perlis', 'Northern', 7),
    ('Johor', 'Southern', 8), ('Melaka', 'Southern', 9), ('Negeri Sembilan', 'Southern', 10),
    ('Kelantan', 'East Coast', 11), ('Terengganu', 'East Coast', 12), ('Pahang', 'East Coast', 13),
    ('Sabah', 'East Malaysia', 14), ('Sarawak', 'East Malaysia', 15), ('Labuan', 'East Malaysia', 16),
    ('Unknown', 'Unknown', 99)
) AS t(state, region, sort_order);

CREATE OR REPLACE TABLE dim_channel AS
SELECT * FROM (VALUES ('App', 1), ('Web', 2), ('Unknown', 3)) AS t(channel, sort_order);

CREATE OR REPLACE TABLE dim_typology AS
SELECT * FROM (VALUES
    ('Not fraud', 'Normal customer activity, or fraud not reported yet', 'n/a', 0),
    ('Impersonation scam', 'Caller pretends to be a bank, police or courier; victim sends money', 'Large transfer to a first-time payee', 1),
    ('Account takeover', 'Criminal gets into a real account and drains it', 'Password reset + new device + fast transfers', 2),
    ('Stolen card top-up', 'Wallet topped up with a stolen card, then cashed out', 'Card top-up followed by an outflow within minutes', 3),
    ('Money mule', 'Account that receives and passes on stolen money', 'Many inbound senders, then a fast cash-out', 4),
    ('Promo abuse', 'Device farms create accounts to collect referral/cashback bonuses', 'Many new accounts on one device', 5)
) AS t(fraud_typology, description, typical_signal, sort_order);

CREATE OR REPLACE TABLE dim_risk_band AS
SELECT * FROM (VALUES
    ('Low', 0, 29, NULL, 1), ('Medium', 30, 49, 12, 2), ('High', 50, 69, 4, 3), ('Critical', 70, 100, 1, 4)
) AS t(risk_band, min_score, max_score, sla_target_hours, sort_order);

CREATE OR REPLACE TABLE dim_rule AS
SELECT r.rule_id, r.rule_name, r.rule_id || ' ' || r.rule_name AS rule_label,
       r.logic_description, r.weight, r.threshold, r.target_typology,
       CASE r.rule_id WHEN 'R01' THEN 'Velocity Review' WHEN 'R04' THEN 'Promo Abuse'
                      WHEN 'R06' THEN 'Card Fraud' WHEN 'R03' THEN 'Scam & Mule'
                      WHEN 'R05' THEN 'Scam & Mule' ELSE 'Account Security' END AS queue
FROM stg_rules AS r;

CREATE OR REPLACE TABLE dim_analyst AS
SELECT analyst_id, analyst_name, shift, tenure_months,
       CASE WHEN tenure_months IS NULL THEN 'Unknown'
            WHEN tenure_months < 6 THEN '0-5 months'
            WHEN tenure_months < 18 THEN '6-17 months'
            ELSE '18+ months' END AS tenure_band
FROM stg_analysts
UNION ALL
SELECT 'Unassigned', 'Unassigned', 'n/a', NULL, 'Unknown';

CREATE OR REPLACE TABLE dim_merchant AS
SELECT merchant_id, merchant_name, merchant_category, merchant_state FROM stg_merchants
UNION ALL
SELECT 'N/A', 'No merchant', 'Not a merchant payment', 'Unknown';

CREATE OR REPLACE TABLE dim_user AS
SELECT
    u.user_id,
    CAST(u.signup_ts AS DATE)  AS signup_date,
    u.state,
    u.age_band,
    u.kyc_tier,
    u.signup_ts >= (SELECT period_start FROM params) AS joined_in_period,
    COALESCE(d.devices_linked, 0) AS devices_linked
FROM stg_users AS u
LEFT JOIN (SELECT user_id, COUNT(*) AS devices_linked FROM stg_user_devices GROUP BY 1) AS d USING (user_id);

-- Linked devices, for the Account 360 drill-through page
CREATE OR REPLACE TABLE dim_device_link AS
SELECT ud.user_id, ud.device_id, ud.linked_ts, d.device_os, d.device_class, d.is_emulator,
       COUNT(*) OVER (PARTITION BY ud.device_id) AS accounts_on_device
FROM stg_user_devices AS ud
LEFT JOIN stg_devices AS d USING (device_id);

-- ---------------------------------------------------------------------------
-- Facts
-- ---------------------------------------------------------------------------
CREATE OR REPLACE TABLE fact_transactions AS
SELECT
    t.txn_id,
    t.txn_date                                         AS date,
    t.txn_ts,
    hour(t.txn_ts)                                     AS txn_hour,
    t.user_id,
    COALESCE(t.merchant_id, 'N/A')                     AS merchant_id,
    u.state,
    t.channel,
    t.txn_type,
    t.amount_myr,
    t.is_outflow,
    t.payee_id,
    t.device_id,
    CASE WHEN t.device_id IS NULL THEN 'Not captured'
         WHEN t.txn_ts < ud.linked_ts + INTERVAL 24 HOUR THEN 'New device (<24h)'
         ELSE 'Known device' END                       AS device_status,
    CASE WHEN t.ip_country <> 'MY' THEN 'Foreign IP'
         WHEN t.ip_type = 'Hosting' THEN 'Hosting IP'
         WHEN t.is_vpn THEN 'VPN'
         ELSE 'Malaysian mobile/home' END              AS network_type,
    date_diff('day', u.signup_ts, t.txn_ts)            AS account_age_days,
    CASE WHEN date_diff('day', u.signup_ts, t.txn_ts) < 7 THEN '1. 0-6 days'
         WHEN date_diff('day', u.signup_ts, t.txn_ts) < 30 THEN '2. 7-29 days'
         WHEN date_diff('day', u.signup_ts, t.txn_ts) < 90 THEN '3. 30-89 days'
         WHEN date_diff('day', u.signup_ts, t.txn_ts) < 365 THEN '4. 90-364 days'
         ELSE '5. 1 year+' END                         AS account_age_band,
    s.risk_score,
    s.risk_band,
    s.rules_hit,
    s.primary_rule_id,
    a.alert_id IS NOT NULL                             AS is_alerted,
    a.alert_id,
    COALESCE(f.fraud_typology, 'Not fraud')            AS fraud_typology,
    f.txn_id IS NOT NULL                               AS is_fraud,
    COALESCE(f.loss_myr, 0)                            AS loss_myr,
    CAST(f.reported_ts AS DATE)                        AS reported_date,
    date_diff('day', t.txn_ts, f.reported_ts)          AS days_to_report,
    f.report_source,
    COALESCE(c.recovered_myr, 0)                       AS recovered_myr
FROM stg_transactions AS t
JOIN stg_users AS u USING (user_id)
JOIN txn_scores AS s USING (txn_id)
LEFT JOIN stg_user_devices AS ud ON ud.user_id = t.user_id AND ud.device_id = t.device_id
LEFT JOIN stg_alerts AS a USING (txn_id)
LEFT JOIN stg_cases AS c ON c.alert_id = a.alert_id
LEFT JOIN stg_fraud_reports AS f USING (txn_id);

CREATE OR REPLACE TABLE fact_alerts AS
SELECT
    a.alert_id,
    a.txn_id,
    a.user_id,
    CAST(a.created_at AS DATE)  AS date,
    a.created_at,
    hour(a.created_at)          AS alert_hour,
    a.risk_score,
    a.risk_band,
    a.primary_rule_id,
    a.rules_hit,
    t.state,
    t.channel,
    t.amount_myr,
    t.fraud_typology,
    t.is_fraud,
    t.loss_myr
FROM stg_alerts AS a
JOIN fact_transactions AS t USING (txn_id);

CREATE OR REPLACE TABLE fact_cases AS
WITH c AS (
    SELECT
        c.*,
        CASE WHEN c.closed_at IS NULL
             THEN date_diff('second', c.opened_at, (SELECT extract_at FROM params)) / 3600.0
             ELSE date_diff('second', c.opened_at, c.closed_at) / 3600.0 END AS age_hours
    FROM stg_cases AS c
)
SELECT
    c.case_id,
    c.alert_id,
    a.txn_id,
    a.user_id,
    c.queue,
    c.priority                                      AS risk_band,
    COALESCE(c.analyst_id, 'Unassigned')            AS analyst_id,
    CAST(c.opened_at AS DATE)                       AS date,          -- opened date
    c.opened_at,
    c.assigned_at,
    c.closed_at,
    CAST(c.closed_at AS DATE)                       AS closed_date,
    CASE WHEN hour(c.opened_at) BETWEEN 7 AND 18 THEN 'Day' ELSE 'Night' END AS opened_shift,
    -- The shift that worked the case. A night shift runs 19:00-07:00, so work done
    -- after midnight belongs to the shift that started the evening before.
    CASE WHEN c.assigned_at IS NULL THEN NULL
         WHEN hour(c.assigned_at) BETWEEN 7 AND 18 THEN 'Day' ELSE 'Night' END AS work_shift,
    CASE WHEN c.assigned_at IS NULL THEN NULL
         WHEN hour(c.assigned_at) < 7 THEN CAST(c.assigned_at AS DATE) - 1
         ELSE CAST(c.assigned_at AS DATE) END     AS work_shift_date,
    c.handle_time_min,
    ROUND(c.age_hours, 2)                           AS resolution_hours,  -- or age so far, if open
    c.sla_target_hours,
    c.age_hours > c.sla_target_hours                AS sla_breached,
    c.closed_at IS NULL                             AS is_open,
    CASE WHEN c.age_hours < 1 THEN '1. <1h' WHEN c.age_hours < 4 THEN '2. 1-4h'
         WHEN c.age_hours < 12 THEN '3. 4-12h' WHEN c.age_hours < 24 THEN '4. 12-24h'
         WHEN c.age_hours < 72 THEN '5. 1-3 days' ELSE '6. 3+ days' END AS age_bucket,
    COALESCE(c.outcome, 'Open')                     AS outcome,
    COALESCE(c.action, 'Pending')                   AS action,
    c.recovered_myr,
    t.state,
    t.channel,
    t.amount_myr,
    t.fraud_typology,
    t.is_fraud,
    t.loss_myr
FROM c
JOIN stg_alerts AS a USING (alert_id)
JOIN fact_transactions AS t ON t.txn_id = a.txn_id;

-- One row per transaction per rule that fired, for rule performance
CREATE OR REPLACE TABLE fact_rule_hits AS
SELECT
    h.txn_id,
    h.rule_id,
    t.date,
    t.user_id,
    t.state,
    t.channel,
    t.risk_score,
    t.risk_band,
    t.amount_myr,
    t.fraud_typology,
    t.is_fraud,
    t.loss_myr,
    t.is_alerted
FROM rule_hits AS h
JOIN fact_transactions AS t USING (txn_id);

-- ---------------------------------------------------------------------------
-- Export for Power BI
-- ---------------------------------------------------------------------------
COPY dim_date          TO 'data/model/dim_date.csv'          (HEADER);
COPY dim_location      TO 'data/model/dim_location.csv'      (HEADER);
COPY dim_channel       TO 'data/model/dim_channel.csv'       (HEADER);
COPY dim_typology      TO 'data/model/dim_typology.csv'      (HEADER);
COPY dim_risk_band     TO 'data/model/dim_risk_band.csv'     (HEADER);
COPY dim_rule          TO 'data/model/dim_rule.csv'          (HEADER);
COPY dim_analyst       TO 'data/model/dim_analyst.csv'       (HEADER);
COPY dim_merchant      TO 'data/model/dim_merchant.csv'      (HEADER);
COPY dim_user          TO 'data/model/dim_user.csv'          (HEADER);
COPY dim_device_link   TO 'data/model/dim_device_link.csv'   (HEADER);
COPY fact_transactions TO 'data/model/fact_transactions.csv' (HEADER);
COPY fact_alerts       TO 'data/model/fact_alerts.csv'       (HEADER);
COPY fact_cases        TO 'data/model/fact_cases.csv'        (HEADER);
COPY fact_rule_hits    TO 'data/model/fact_rule_hits.csv'    (HEADER);
