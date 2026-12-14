-- =============================================================================
-- 02_detection_rules.sql: each fraud rule as one readable query
-- =============================================================================
-- Output: rule_hits (one row per transaction per rule that fired).
--
-- These are the same 8 rules the (simulated) production engine runs. Writing
-- them in SQL lets us *back-test*: run any rule over history, measure its
-- precision, and try new thresholds before asking engineering to change it.
--
-- Pattern used in every rule:
--     SELECT txn_id, '<rule id>' FROM ... WHERE <the risky condition>
-- =============================================================================

CREATE OR REPLACE TABLE rule_hits (txn_id VARCHAR, rule_id VARCHAR);

-- Outgoing money movements: most rules only look at these
CREATE OR REPLACE TEMP VIEW outflows AS
SELECT * FROM stg_transactions WHERE is_outflow;

-- -----------------------------------------------------------------------------
-- R01 Transfer velocity: 4+ outgoing transfers by one user within 60 minutes.
-- A window function counts the user's outflows in the hour up to each one.
-- Catches: account takeover drains. Also hits: people splitting a bill.
-- -----------------------------------------------------------------------------
INSERT INTO rule_hits
SELECT txn_id, 'R01'
FROM (
    SELECT txn_id,
           COUNT(*) OVER (
               PARTITION BY user_id
               ORDER BY txn_ts
               RANGE BETWEEN INTERVAL 1 HOUR PRECEDING AND CURRENT ROW
           ) AS outflows_last_hour
    FROM outflows
)
WHERE outflows_last_hour >= 4;

-- -----------------------------------------------------------------------------
-- R02 New device + high value: RM1,000+ out within 24h of linking a new device.
-- Catches: account takeover. Also hits: someone who just bought a new phone.
-- -----------------------------------------------------------------------------
INSERT INTO rule_hits
SELECT t.txn_id, 'R02'
FROM outflows AS t
JOIN stg_user_devices AS d
  ON d.user_id = t.user_id AND d.device_id = t.device_id
WHERE t.amount_myr >= 1000
  AND t.txn_ts >= d.linked_ts
  AND t.txn_ts <  d.linked_ts + INTERVAL 24 HOUR;

-- -----------------------------------------------------------------------------
-- R03 Mule fan-in: a cash-out or bank transfer after receiving P2P money from
-- 5+ different senders in the previous 24 hours.
-- Catches: money mules. Also hits: small sellers and event organisers.
-- -----------------------------------------------------------------------------
INSERT INTO rule_hits
SELECT o.txn_id, 'R03'
FROM stg_transactions AS o
JOIN stg_transactions AS i                       -- money coming IN to this user
  ON i.payee_id = o.user_id
 AND i.txn_type = 'P2P_TRANSFER'
 AND i.txn_ts >= o.txn_ts - INTERVAL 24 HOUR
 AND i.txn_ts <  o.txn_ts
WHERE o.txn_type IN ('CASH_OUT', 'BANK_TRANSFER')
GROUP BY o.txn_id
HAVING COUNT(DISTINCT i.user_id) >= 5;

-- -----------------------------------------------------------------------------
-- R04 Device sharing on promo payout: a promo credit paid to an account whose
-- device was linked to 4+ accounts in the last 30 days.
-- Catches: promo/referral device farms. Also hits: families sharing a tablet.
-- -----------------------------------------------------------------------------
INSERT INTO rule_hits
SELECT p.txn_id, 'R04'
FROM stg_transactions AS p
JOIN stg_user_devices AS d
  ON d.device_id = p.device_id
 AND d.linked_ts >= p.txn_ts - INTERVAL 30 DAY
 AND d.linked_ts <= p.txn_ts
WHERE p.txn_type = 'PROMO_CREDIT'
GROUP BY p.txn_id
HAVING COUNT(*) >= 4;

-- -----------------------------------------------------------------------------
-- R05 First-time payee, large transfer: RM1,500+ to a payee first added in the
-- last 24 hours.
-- Catches: impersonation scams. Also hits: rent, deposits, car payments.
-- -----------------------------------------------------------------------------
INSERT INTO rule_hits
SELECT t.txn_id, 'R05'
FROM stg_transactions AS t
JOIN stg_payees AS p
  ON p.user_id = t.user_id AND p.payee_id = t.payee_id
WHERE t.txn_type IN ('P2P_TRANSFER', 'BANK_TRANSFER')
  AND t.amount_myr >= 1500
  AND t.txn_ts >= p.added_ts
  AND t.txn_ts <  p.added_ts + INTERVAL 24 HOUR;

-- -----------------------------------------------------------------------------
-- R06 Card top-up then cash-out: an outflow within 30 minutes of a card top-up
-- that covers 80%+ of it, on an account less than 7 days old.
-- ASOF JOIN finds the most recent card top-up *before* each outflow.
-- Catches: stolen cards. Also hits: new users topping up to pay a friend.
-- -----------------------------------------------------------------------------
INSERT INTO rule_hits
SELECT o.txn_id, 'R06'
FROM outflows AS o
ASOF JOIN (SELECT user_id, txn_ts AS card_ts, amount_myr AS card_amount
           FROM stg_transactions WHERE txn_type = 'TOPUP_CARD') AS c
  ON c.user_id = o.user_id AND o.txn_ts > c.card_ts
JOIN stg_users AS u ON u.user_id = o.user_id
WHERE o.txn_ts - c.card_ts <= INTERVAL 30 MINUTE
  AND c.card_amount >= 0.8 * o.amount_myr
  AND o.txn_ts - u.signup_ts < INTERVAL 7 DAY;

-- -----------------------------------------------------------------------------
-- R07 Security change then drain: RM500+ out within 2 hours of a password reset
-- or phone-number change.
-- Catches: account takeover. Also hits: users who forgot their password.
-- -----------------------------------------------------------------------------
INSERT INTO rule_hits
SELECT o.txn_id, 'R07'
FROM outflows AS o
ASOF JOIN (SELECT user_id, event_ts FROM stg_account_events
           WHERE event_type IN ('PASSWORD_RESET', 'PHONE_CHANGE')) AS e
  ON e.user_id = o.user_id AND o.txn_ts > e.event_ts
WHERE o.txn_ts - e.event_ts <= INTERVAL 2 HOUR
  AND o.amount_myr >= 500;

-- -----------------------------------------------------------------------------
-- R08 Risky network: outflow from a foreign IP, a VPN or a hosting provider.
-- A weak signal on its own (weight 15), useful when added to others.
-- -----------------------------------------------------------------------------
INSERT INTO rule_hits
SELECT txn_id, 'R08'
FROM outflows
WHERE ip_country <> 'MY' OR is_vpn OR ip_type = 'Hosting';
