-- =============================================================================
-- 01_staging.sql: load the raw CSVs, fix types and clean the known mess
-- =============================================================================
-- Run from the ai-reference/ folder (run_all.py does this for you):
--     duckdb data/kitapay.duckdb < sql/01_staging.sql
--
-- Rule of thumb: staging fixes *format* problems only (types, spellings,
-- time zones, duplicates). It does not apply business logic; that starts in 02.
-- Every fix is counted in stg_quality_log so you can show what was cleaned.
-- =============================================================================

-- The date this data was extracted. Anything reported after it is unknown to us.
CREATE OR REPLACE TABLE params AS
SELECT TIMESTAMP '2026-06-01 00:00:00' AS period_start,
       TIMESTAMP '2026-12-01 00:00:00' AS period_end,      -- exclusive
       TIMESTAMP '2026-12-07 00:00:00' AS extract_at,
       30                                AS production_alert_threshold;

CREATE OR REPLACE TABLE stg_quality_log (check_name VARCHAR, rows_affected BIGINT, fix VARCHAR);

-- -----------------------------------------------------------------------------
-- Users: state names come in several spellings ("KL", "Pulau Pinang", ...)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE ref_state_alias AS
SELECT * FROM (VALUES
    ('kl', 'Kuala Lumpur'), ('w.p. kuala lumpur', 'Kuala Lumpur'), ('kuala lumpur', 'Kuala Lumpur'),
    ('pulau pinang', 'Penang'), ('p. pinang', 'Penang'), ('penang', 'Penang'),
    ('selangor darul ehsan', 'Selangor'), ('selangor', 'Selangor'),
    ('johor bahru', 'Johor'), ('johor', 'Johor'),
    ('malacca', 'Melaka'), ('melaka', 'Melaka')
) AS t(alias, state);

CREATE OR REPLACE TABLE stg_users AS
SELECT
    u.user_id,
    CAST(u.signup_ts AS TIMESTAMP)                    AS signup_ts,
    COALESCE(a.state, NULLIF(TRIM(u.state), ''), 'Unknown') AS state,
    u.age_band,
    u.kyc_tier
FROM read_csv('data/raw/users.csv', header = true) AS u
LEFT JOIN ref_state_alias AS a ON LOWER(TRIM(u.state)) = a.alias;

INSERT INTO stg_quality_log
SELECT 'users: state spelled differently', COUNT(*), 'mapped to one standard name'
FROM read_csv('data/raw/users.csv', header = true) AS u
JOIN ref_state_alias AS a ON LOWER(TRIM(u.state)) = a.alias
WHERE u.state <> a.state;
INSERT INTO stg_quality_log
SELECT 'users: state missing', COUNT(*), 'set to ''Unknown'''
FROM read_csv('data/raw/users.csv', header = true) WHERE state IS NULL;

-- -----------------------------------------------------------------------------
-- Transactions: some amounts are text like "RM1,250.00"; some channels and
-- device ids are missing.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE raw_transactions AS
SELECT * FROM read_csv('data/raw/transactions.csv', header = true,
                       types = {'amount_myr': 'VARCHAR', 'payee_id': 'VARCHAR',
                                'merchant_id': 'VARCHAR', 'device_id': 'VARCHAR'});

CREATE OR REPLACE TABLE stg_transactions AS
SELECT
    txn_id,
    CAST(txn_ts AS TIMESTAMP)                                         AS txn_ts,
    CAST(txn_ts AS DATE)                                              AS txn_date,
    user_id,
    txn_type,
    CAST(REPLACE(REPLACE(amount_myr, 'RM', ''), ',', '') AS DECIMAL(12, 2)) AS amount_myr,
    -- "Outflows" move money out of the wallet to someone else or to a bank.
    txn_type IN ('P2P_TRANSFER', 'BANK_TRANSFER', 'CASH_OUT')         AS is_outflow,
    payee_id,
    merchant_id,
    COALESCE(channel, 'Unknown')                                      AS channel,
    device_id,                                                        -- NULL = not captured
    ip_country,
    ip_type,
    CAST(is_vpn AS BOOLEAN)                                           AS is_vpn
FROM raw_transactions;

INSERT INTO stg_quality_log
SELECT 'transactions: amount stored as text (RM1,234.00)', COUNT(*), 'stripped RM and commas, cast to DECIMAL'
FROM raw_transactions WHERE amount_myr LIKE 'RM%';
INSERT INTO stg_quality_log
SELECT 'transactions: channel missing', COUNT(*), 'set to ''Unknown'''
FROM raw_transactions WHERE channel IS NULL;
INSERT INTO stg_quality_log
SELECT 'transactions: device_id missing', COUNT(*), 'kept as NULL; device rules cannot fire on these'
FROM raw_transactions WHERE device_id IS NULL;

-- -----------------------------------------------------------------------------
-- Fraud reports: how and when fraud became known. Only reports received by the
-- extract date exist. A transaction is "confirmed fraud" if it has a report.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE stg_fraud_reports AS
SELECT
    txn_id,
    fraud_typology,
    CAST(reported_ts AS TIMESTAMP)   AS reported_ts,
    report_source,
    CAST(loss_myr AS DECIMAL(12, 2)) AS loss_myr,   -- 0 for mule cash-outs (victim's transfer is the loss)
    fraud_group_id
FROM read_csv('data/raw/fraud_reports.csv', header = true)
WHERE CAST(reported_ts AS TIMESTAMP) <= (SELECT extract_at FROM params);

-- -----------------------------------------------------------------------------
-- Alerts: created_at is in UTC (everything else is Malaysia time, UTC+8), and
-- about 2% are duplicates of the same transaction a few seconds apart.
-- -----------------------------------------------------------------------------
-- Read the timestamp as text so DuckDB doesn't guess a time zone for us.
CREATE OR REPLACE TABLE raw_alerts AS
SELECT * FROM read_csv('data/raw/alerts.csv', header = true, types = {'created_at_utc': 'VARCHAR'});

CREATE OR REPLACE TABLE stg_alerts AS
SELECT
    alert_id,
    txn_id,
    user_id,
    -- '2026-06-01T02:00:00Z' -> 2026-06-01 10:00:00 Malaysia time
    CAST(REPLACE(REPLACE(created_at_utc, 'T', ' '), 'Z', '') AS TIMESTAMP) + INTERVAL 8 HOUR AS created_at,
    risk_score,
    risk_band,
    rules_hit,
    primary_rule_id
FROM raw_alerts
-- keep the first alert per transaction, drop the duplicates
QUALIFY ROW_NUMBER() OVER (PARTITION BY txn_id ORDER BY created_at_utc, alert_id) = 1;

INSERT INTO stg_quality_log
SELECT 'alerts: duplicate alert for the same transaction', (SELECT COUNT(*) FROM raw_alerts) - COUNT(*),
       'kept the earliest alert per transaction'
FROM stg_alerts;
INSERT INTO stg_quality_log
VALUES ('alerts: timestamps in UTC', (SELECT COUNT(*) FROM raw_alerts), 'converted to Malaysia time (+8h)');

-- -----------------------------------------------------------------------------
-- Cases: open cases have no closed_at; unassigned ones have no analyst.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE stg_cases AS
SELECT
    case_id,
    alert_id,
    queue,
    priority,
    sla_target_hours,
    analyst_id,
    CAST(opened_at AS TIMESTAMP)   AS opened_at,
    CAST(assigned_at AS TIMESTAMP) AS assigned_at,
    CAST(closed_at AS TIMESTAMP)   AS closed_at,
    handle_time_min,
    outcome,
    action,
    COALESCE(recovered_myr, 0)     AS recovered_myr
FROM read_csv('data/raw/cases.csv', header = true,
              types = {'analyst_id': 'VARCHAR', 'closed_at': 'VARCHAR', 'assigned_at': 'VARCHAR',
                       'outcome': 'VARCHAR', 'action': 'VARCHAR'});

INSERT INTO stg_quality_log
SELECT 'cases: still open at extract (no closed_at)', COUNT(*), 'kept; counted in backlog'
FROM stg_cases WHERE closed_at IS NULL;

-- -----------------------------------------------------------------------------
-- Smaller tables: types only
-- -----------------------------------------------------------------------------
CREATE OR REPLACE TABLE stg_merchants AS
SELECT merchant_id, merchant_name, merchant_category, merchant_state,
       CAST(onboarded_date AS DATE) AS onboarded_date
FROM read_csv('data/raw/merchants.csv', header = true);

CREATE OR REPLACE TABLE stg_devices AS
SELECT device_id, device_os, device_class, CAST(is_emulator AS BOOLEAN) AS is_emulator,
       CAST(first_seen_ts AS TIMESTAMP) AS first_seen_ts
FROM read_csv('data/raw/devices.csv', header = true);

-- A user can link the same device more than once; the first link is what counts.
CREATE OR REPLACE TABLE stg_user_devices AS
SELECT user_id, device_id, MIN(CAST(linked_ts AS TIMESTAMP)) AS linked_ts
FROM read_csv('data/raw/user_devices.csv', header = true)
GROUP BY ALL;

CREATE OR REPLACE TABLE stg_payees AS
SELECT user_id, payee_id, payee_type, MIN(CAST(added_ts AS TIMESTAMP)) AS added_ts
FROM read_csv('data/raw/payees.csv', header = true)
GROUP BY ALL;

CREATE OR REPLACE TABLE stg_account_events AS
SELECT event_id, user_id, CAST(event_ts AS TIMESTAMP) AS event_ts, event_type
FROM read_csv('data/raw/account_events.csv', header = true);

CREATE OR REPLACE TABLE stg_rules AS
SELECT * FROM read_csv('data/raw/rules.csv', header = true);

CREATE OR REPLACE TABLE stg_analysts AS
SELECT analyst_id, analyst_name, shift, tenure_months
FROM read_csv('data/raw/analysts.csv', header = true);

INSERT INTO stg_quality_log
SELECT 'analysts: tenure missing', COUNT(*), 'kept as NULL; shown as ''Unknown'' tenure band'
FROM stg_analysts WHERE tenure_months IS NULL;
