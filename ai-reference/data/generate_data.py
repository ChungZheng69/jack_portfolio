"""
KitaPay synthetic data generator
================================

Builds six months of fictional e-wallet data for a fraud operations portfolio.
KitaPay is a made-up brand. Every person, account, device and merchant here is
synthetic. Currency is Malaysian ringgit (MYR).

Run from anywhere:
    python ai-reference/data/generate_data.py

Output: CSV files in ai-reference/data/raw/ (full data, git-ignored) and
        ai-reference/data/sample/ (first 5,000 rows of each big table, committed).

The script is seeded (SEED below), so the same code always gives the same data.

How the data is built, in order
-------------------------------
1. Reference data: states, merchants, analysts, detection rules.
2. Users, their devices and their saved payees (friends, bank accounts).
3. Normal ("legit") transactions for every user.
4. Legit behaviour that *looks* risky. This is what creates false positives:
   bill-split bursts, sellers collecting many small payments, new phones,
   password resets, rent paid to a new payee, travel abroad.
5. Five fraud typologies, injected with known labels:
   account takeover, money mules, impersonation scams, promo abuse,
   stolen-card top-ups.
6. A simulated production rule engine scores every transaction and raises
   alerts (score >= 30). It mirrors sql/02 and sql/03, so the SQL layer can
   back-test and reconcile against it.
7. A queue simulation: analysts on two shifts work the alerts as cases, which
   gives realistic backlog, handle time and SLA breaches.
8. Fraud reports: how and when each fraud became *known* (case review,
   customer complaint, chargeback...). Reports arrive late, and anything
   reported after the extract date is missing, just like real life.
9. Deliberate mess (see MESSY DATA below), then write the CSVs.

MESSY DATA (cleaned in sql/01_staging.sql)
------------------------------------------
- users.state uses mixed spellings ("KL", "W.P. Kuala Lumpur", "Pulau Pinang").
- About 0.3% of transactions.amount_myr are text like "RM1,250.00".
- About 0.4% of transactions have no channel; 0.3% have no device_id.
- alerts.created_at_utc is in UTC; everything else is Malaysia time (UTC+8).
- About 2% of alerts are duplicates (same transaction, new alert_id,
  a few seconds later).
- The rule engine was down for 6 hours on 2026-09-14: no alerts were raised.
- One analyst has no tenure recorded.
- Cases still open at the extract date have no closed_at.
- Fraud is confirmed late (days to weeks). Recent weeks look cleaner than
  they really are because some fraud has not been reported yet.
"""

from __future__ import annotations

import heapq
from pathlib import Path

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
SEED = 42
START = pd.Timestamp("2026-06-01 00:00:00")  # Malaysia time
END = pd.Timestamp("2026-12-01 00:00:00")  # exclusive: data covers Jun-Nov 2026
EXTRACT_AT = pd.Timestamp("2026-12-07 00:00:00")  # when this "snapshot" was taken
N_DAYS = (END - START).days

N_USERS = 40_000
N_MERCHANTS = 2_000
TARGET_LEGIT_TXNS = 290_000

ALERT_THRESHOLD = 30  # production threshold: score >= 30 raises an alert

OUT_DIR = Path(__file__).resolve().parent / "raw"
SAMPLE_DIR = Path(__file__).resolve().parent / "sample"

rng = np.random.default_rng(SEED)

H = 3600  # seconds in an hour
D = 86400  # seconds in a day

# Transaction types. "Outflows" move money out of a wallet to someone else
# or to a bank; most detection rules only look at those.
TOPUP_BANK, TOPUP_CARD = "TOPUP_BANK", "TOPUP_CARD"
P2P, BANK_TRANSFER, CASH_OUT = "P2P_TRANSFER", "BANK_TRANSFER", "CASH_OUT"
QR, BILL, PROMO = "MERCHANT_QR", "BILL_PAYMENT", "PROMO_CREDIT"
OUTFLOWS = {P2P, BANK_TRANSFER, CASH_OUT}

# Legit mix of transaction types (shares add up to 1)
TYPE_MIX = {
    QR: 0.37, P2P: 0.18, TOPUP_BANK: 0.15, BILL: 0.10,
    BANK_TRANSFER: 0.08, TOPUP_CARD: 0.06, CASH_OUT: 0.03, PROMO: 0.03,
}
# Lognormal amount per type: (median MYR, sigma)
AMOUNT = {
    QR: (14, 0.9), P2P: (45, 1.0), TOPUP_BANK: (100, 0.7), BILL: (85, 0.6),
    BANK_TRANSFER: (220, 0.95), TOPUP_CARD: (90, 0.7), CASH_OUT: (180, 0.8),
    PROMO: (4, 0.6),
}

# 13 states + 3 federal territories, with rough share of users
STATES = {
    "Selangor": 0.22, "Kuala Lumpur": 0.14, "Johor": 0.12, "Penang": 0.07,
    "Perak": 0.07, "Sabah": 0.06, "Sarawak": 0.07, "Kedah": 0.05,
    "Kelantan": 0.04, "Pahang": 0.04, "Negeri Sembilan": 0.035,
    "Melaka": 0.03, "Terengganu": 0.03, "Perlis": 0.008, "Putrajaya": 0.007,
    "Labuan": 0.005,
}
# Messy spellings that staging must map back to the clean names
STATE_ALIASES = {
    "Kuala Lumpur": ["KL", "W.P. Kuala Lumpur", "kuala lumpur"],
    "Penang": ["Pulau Pinang", "P. Pinang"],
    "Selangor": ["SELANGOR", "Selangor Darul Ehsan"],
    "Johor": ["Johor Bahru", "JOHOR"],
    "Melaka": ["Malacca"],
}

# Hour-of-day profiles (24 weights each)
HOURS_LEGIT = np.array([1.2, 0.7, 0.4, 0.3, 0.3, 0.5, 1.2, 2.5, 3.6, 4.0, 4.3, 4.8,
                        6.0, 5.6, 4.6, 4.4, 4.6, 5.0, 5.6, 6.2, 6.4, 6.0, 4.6, 2.6])
HOURS_NIGHT = np.array([7, 8, 8, 7, 6, 4, 2, 1, 1, 1, 1, 1,
                        1, 1, 1, 1, 1, 1, 1, 1, 2, 3, 4, 6], dtype=float)
HOURS_OFFICE = np.array([0.2, 0.1, 0.1, 0.1, 0.1, 0.2, 0.5, 1, 3, 6, 7, 7,
                         5, 6, 7, 6, 5, 3, 2, 1.5, 1, 0.8, 0.5, 0.3])
for _h in (HOURS_LEGIT, HOURS_NIGHT, HOURS_OFFICE):
    _h /= _h.sum()

# Marketing campaigns (fictional). Promo abuse clusters around them.
CAMPAIGNS = [
    ("Merdeka referral drive", pd.Timestamp("2026-08-24"), pd.Timestamp("2026-09-07")),
    ("11.11 mega sale cashback", pd.Timestamp("2026-11-04"), pd.Timestamp("2026-11-16")),
]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def lognormal(median: float, sigma: float, size: int) -> np.ndarray:
    return np.round(median * np.exp(rng.normal(0.0, sigma, size)), 2)


def pick(options: dict, size: int) -> np.ndarray:
    keys = list(options)
    p = np.array(list(options.values()), dtype=float)
    return rng.choice(keys, size=size, p=p / p.sum())


def day_weights() -> np.ndarray:
    """Relative transaction volume for each day: weekday, payday, growth, campaigns."""
    days = pd.date_range(START, END - pd.Timedelta(days=1), freq="D")
    w = np.ones(len(days))
    w *= np.where(days.dayofweek >= 4, 1.12, 1.0)  # Fri-Sun busier
    w *= np.where(days.day >= 25, 1.22, 1.0)  # payday at month end
    w *= np.where(days.day <= 3, 1.10, 1.0)
    w *= 1 + 0.025 * (np.arange(len(days)) / 30)  # ~2.5% monthly growth
    for _, c_start, c_end in CAMPAIGNS:
        w *= np.where((days >= c_start) & (days <= c_end), 1.18, 1.0)
    return w / w.sum()


DAY_W = day_weights()
DAY_CDF = np.cumsum(DAY_W)


def sample_times(n: int, first_day: np.ndarray | int = 0, hours=HOURS_LEGIT) -> np.ndarray:
    """Seconds since START. Day follows DAY_W, but never before first_day."""
    first_day = np.broadcast_to(np.asarray(first_day), (n,))
    lo = np.where(first_day > 0, DAY_CDF[np.maximum(first_day - 1, 0)], 0.0)
    u = lo + rng.random(n) * (1 - lo)
    day = np.minimum(np.searchsorted(DAY_CDF, u), N_DAYS - 1)
    hour = rng.choice(24, size=n, p=hours)
    return day * D + hour * H + rng.integers(0, H, n)


def times_in_window(n: int, t0: float, t1: float, hours=HOURS_LEGIT) -> np.ndarray:
    """n times between t0 and t1 seconds, biased to the hour profile."""
    days0, days1 = int(t0 // D), max(int(t1 // D), int(t0 // D))
    day = rng.integers(days0, days1 + 1, n)
    hour = rng.choice(24, size=n, p=hours)
    t = day * D + hour * H + rng.integers(0, H, n)
    return np.clip(t, t0, t1 - 1)


# Rows we collect as we go; turned into DataFrames at the end
TXN_ROWS: list[pd.DataFrame] = []
EVENTS: list[dict] = []
USER_DEVICES: list[dict] = []
DEVICES: list[dict] = []
PAYEES: list[dict] = []
USERS_EXTRA: list[dict] = []
HOUSEHOLDS: list[tuple] = []

_device_seq = [0]


def new_device(kind: str = "Phone", os_name: str | None = None, first_seen: float = 0) -> str:
    _device_seq[0] += 1
    did = f"D{_device_seq[0]:06d}"
    if os_name is None:
        os_name = rng.choice(["Android", "iOS"], p=[0.68, 0.32])
    DEVICES.append({"device_id": did, "device_os": os_name, "device_class": kind,
                    "is_emulator": kind == "Emulator", "first_seen_s": first_seen})
    return did


def link_device(user_id: str, device_id: str, t: float) -> None:
    USER_DEVICES.append({"user_id": user_id, "device_id": device_id, "linked_s": t})


def add_txns(**cols) -> None:
    """Append a batch of transactions. Missing columns get defaults."""
    n = len(cols["t"])
    defaults = {
        "merchant_id": None, "payee_id": None, "channel": "App", "ip_country": "MY",
        "ip_type": "Mobile", "is_vpn": False, "fraud_typology": None,
        "fraud_group": None, "loss_myr": 0.0,
    }
    for k, v in defaults.items():
        cols.setdefault(k, v)
    TXN_ROWS.append(pd.DataFrame({k: (v if np.ndim(v) else [v] * n) for k, v in cols.items()}))


# ---------------------------------------------------------------------------
# 1. Reference data
# ---------------------------------------------------------------------------
def build_merchants() -> pd.DataFrame:
    categories = {
        "Food & Beverage": 0.30, "Groceries": 0.15, "Convenience Store": 0.12,
        "Transport & Parking": 0.10, "Retail & Fashion": 0.10, "Petrol": 0.07,
        "Online Marketplace": 0.06, "Entertainment": 0.04,
        "Utilities": 0.03, "Telco": 0.03,
    }
    cat = pick(categories, N_MERCHANTS)
    m = pd.DataFrame({
        "merchant_id": [f"M{i:05d}" for i in range(1, N_MERCHANTS + 1)],
        "merchant_category": cat,
        "merchant_state": pick(STATES, N_MERCHANTS),
        "onboarded_date": (pd.Timestamp("2022-01-01")
                           + pd.to_timedelta(rng.integers(0, 1500, N_MERCHANTS), "D")).date,
    })
    m["merchant_name"] = [f"{c.split(' ')[0]} Merchant {i:04d}"
                          for i, c in enumerate(m["merchant_category"], 1)]
    # Popularity is very uneven (a few big chains take most QR payments)
    m["popularity"] = rng.zipf(1.6, N_MERCHANTS).clip(1, 400).astype(float)
    # A few merchants collude with promo abusers (self-dealing to unlock cashback)
    m["is_colluding"] = False
    m.loc[rng.choice(m.index[m["merchant_category"] == "Convenience Store"], 6, replace=False),
          "is_colluding"] = True
    return m


def build_analysts() -> pd.DataFrame:
    a = pd.DataFrame({
        "analyst_id": [f"A{i:02d}" for i in range(1, 16)],
        "analyst_name": [f"Analyst {i:02d}" for i in range(1, 16)],
        "shift": ["Day"] * 10 + ["Night"] * 5,
        "tenure_months": rng.integers(2, 48, 15).astype(float),
        # 4-on / 4-off rota: which day of the 8-day cycle each person starts on
        "rota_offset": [0, 0, 0, 0, 0, 4, 4, 4, 4, 4, 0, 0, 4, 4, 0],
    })
    a.loc[a["analyst_id"] == "A07", "tenure_months"] = np.nan  # messy: missing tenure
    return a


RULES = pd.DataFrame([
    ("R01", "Transfer velocity", "4 or more outgoing transfers by one user within 60 minutes",
     30, "count >= 4 in 60 min", "Account takeover / mule"),
    ("R02", "New device + high value", "Outgoing transfer of RM1,000+ within 24 hours of linking a new device",
     35, "amount >= 1000 and device age < 24h", "Account takeover"),
    ("R03", "Mule fan-in", "Cash-out or bank transfer after receiving P2P from 5+ different senders in the previous 24 hours",
     40, "distinct senders >= 5 in 24h", "Money mule"),
    ("R04", "Device sharing on promo payout", "Promo credit paid to an account on a device linked to 4+ accounts in the last 30 days",
     30, "accounts on device >= 4 in 30 days", "Promo abuse"),
    ("R05", "First-time payee, large transfer", "Transfer of RM1,500+ to a payee first added in the last 24 hours",
     30, "amount >= 1500 and payee age < 24h", "Impersonation scam"),
    ("R06", "Card top-up then cash-out", "Outgoing transfer within 30 min of a card top-up covering 80%+ of it, on an account under 7 days old",
     45, "top-up >= 80% of amount, gap <= 30 min, account age < 7 days", "Stolen card"),
    ("R07", "Security change then drain", "Outgoing transfer of RM500+ within 2 hours of a password reset or phone-number change",
     45, "amount >= 500 and security change < 2h before", "Account takeover"),
    ("R08", "Risky network", "Outgoing transfer from a foreign IP, VPN or hosting network",
     15, "ip_country != MY or VPN or hosting IP", "Any"),
], columns=["rule_id", "rule_name", "logic_description", "weight", "threshold", "target_typology"])
RULES["active_from"] = "2026-01-01"


# ---------------------------------------------------------------------------
# 2. Users, devices, payees
# ---------------------------------------------------------------------------
def build_users() -> pd.DataFrame:
    n = N_USERS
    # Most users joined before the period; ~20% join during it
    before = rng.random(n) < 0.8
    signup_s = np.where(
        before,
        -rng.integers(30 * D, 3 * 365 * D, n),  # 1 month to 3 years before START
        sample_times(n, 0),
    ).astype(float)
    u = pd.DataFrame({
        "user_id": [f"U{i:06d}" for i in range(1, n + 1)],
        "signup_s": signup_s,
        "state": pick(STATES, n),
        "age_band": pick({"18-24": 0.22, "25-34": 0.31, "35-44": 0.21, "45-54": 0.13,
                          "55-64": 0.09, "65+": 0.04}, n),
        "kyc_tier": pick({"Basic": 0.30, "Standard": 0.45, "Full": 0.25}, n),
        "segment": "Regular",
    })
    # Activity level: most people use the wallet a little, some a lot
    u["activity"] = rng.lognormal(0, 0.9, n)
    return u


def build_devices_and_payees(users: pd.DataFrame) -> None:
    """One phone per user, some shared family devices, and saved payees."""
    for uid, s in zip(users["user_id"], users["signup_s"]):
        did = new_device(first_seen=s)
        link_device(uid, did, s)
    # Family members who also log in on someone else's phone (2-3 accounts per device)
    fam = rng.choice(len(users), 900, replace=False)
    ud = pd.DataFrame(USER_DEVICES)
    for i in fam[:450]:
        j = fam[450 + (i % 450)]
        link_device(users["user_id"].iat[j], ud["device_id"].iat[i],
                    max(users["signup_s"].iat[i], users["signup_s"].iat[j]) + D)
    # A few households set up 4-5 accounts on one new tablet within days:
    # legit, but this looks like a device farm to rule R04.
    for _ in range(45):
        members = rng.choice(len(users), rng.integers(4, 6), replace=False)
        t0 = float(rng.integers(0, (N_DAYS - 20) * D))
        did = new_device("Tablet", first_seen=t0)
        for k, m in enumerate(members):
            link_device(users["user_id"].iat[m], did, t0 + k * rng.integers(1, 4) * D)
        users.loc[members, "segment"] = "Shared-tablet household"
        HOUSEHOLDS.append((users["user_id"].to_numpy()[members], did, t0))


# ---------------------------------------------------------------------------
# 3. Legit transactions
# ---------------------------------------------------------------------------
def build_legit(users: pd.DataFrame, merchants: pd.DataFrame) -> dict:
    n_users = len(users)
    first_day = np.clip((users["signup_s"].to_numpy() // D).astype(int), 0, N_DAYS - 1)
    active_frac = (N_DAYS - first_day) / N_DAYS
    lam = users["activity"].to_numpy() * active_frac
    lam *= TARGET_LEGIT_TXNS * 0.93 / lam.sum()  # leave room for the special behaviours
    counts = rng.poisson(lam)
    uidx = np.repeat(np.arange(n_users), counts)
    n = len(uidx)
    t = sample_times(n, first_day[uidx])
    # Never before signup (signup can be mid-day)
    t = np.maximum(t, users["signup_s"].to_numpy()[uidx] + 600)
    ttype = pick(TYPE_MIX, n)
    amount = np.zeros(n)
    for k, (med, sig) in AMOUNT.items():
        m = ttype == k
        amount[m] = lognormal(med, sig, m.sum())
    amount = np.clip(amount, 1, 30_000)

    uid = users["user_id"].to_numpy()
    # Each user has 8 "friends" they send money to again and again
    friends = rng.integers(0, n_users, (n_users, 8))
    payee = np.full(n, None, dtype=object)
    merchant = np.full(n, None, dtype=object)

    m_p2p = ttype == P2P
    known = rng.random(n) < 0.86
    f_choice = friends[uidx, rng.integers(0, 8, n)]
    rand_user = rng.integers(0, n_users, n)
    payee[m_p2p] = uid[np.where(known, f_choice, rand_user)[m_p2p]]

    m_bank = ttype == BANK_TRANSFER
    regular = rng.random(n) < 0.85
    bank_slot = rng.integers(1, 3, n)
    payee[m_bank & regular] = [f"B{u[1:]}-{s}" for u, s in
                               zip(uid[uidx[m_bank & regular]], bank_slot[m_bank & regular])]
    new_bank = m_bank & ~regular
    payee[new_bank] = [f"X{v:07d}" for v in rng.integers(0, 9_999_999, new_bank.sum())]
    # Rent, deposits, car payments: big transfers to a new payee (false positives for R05)
    big = new_bank & (rng.random(n) < 0.20)
    amount[big] = lognormal(2600, 0.45, big.sum())

    m_out = ttype == CASH_OUT
    payee[m_out] = [f"B{u[1:]}-0" for u in uid[uidx[m_out]]]  # own bank account

    pop = merchants["popularity"].to_numpy()
    billers = merchants.index[merchants["merchant_category"].isin(["Utilities", "Telco"])].to_numpy()
    shops = merchants.index[~merchants["merchant_category"].isin(["Utilities", "Telco"])].to_numpy()
    m_qr, m_bill = ttype == QR, ttype == BILL
    merchant[m_qr] = merchants["merchant_id"].to_numpy()[
        rng.choice(shops, m_qr.sum(), p=pop[shops] / pop[shops].sum())]
    merchant[m_bill] = merchants["merchant_id"].to_numpy()[rng.choice(billers, m_bill.sum())]

    # Device: each user's own phone (first link)
    ud = pd.DataFrame(USER_DEVICES).drop_duplicates("user_id")
    dev_of = dict(zip(ud["user_id"], ud["device_id"]))
    device = np.array([dev_of[x] for x in uid[uidx]], dtype=object)

    add_txns(t=t, user_id=uid[uidx], txn_type=ttype, amount=amount, payee_id=payee,
             merchant_id=merchant, device_id=device,
             channel=np.where(rng.random(n) < 0.12, "Web", "App"),
             ip_type=np.where(rng.random(n) < 0.55, "Mobile", "Residential"),
             is_vpn=rng.random(n) < 0.012)

    # Saved payees: friends and own/regular bank accounts were added before the period
    pre = []
    for i in range(n_users):
        s = users["signup_s"].iat[i]
        added = min(s + D, 0.0) if s < 0 else s + rng.integers(1, 5) * D
        for f in set(friends[i]):
            pre.append((uid[i], uid[f], "WALLET", added))
        for slot in (0, 1, 2):
            pre.append((uid[i], f"B{uid[i][1:]}-{slot}", "BANK", added))
    PAYEES.extend({"user_id": a, "payee_id": b, "payee_type": c, "added_s": d}
                  for a, b, c, d in pre)
    return {"friends": friends, "dev_of": dev_of,
            "merchant_ids": merchants["merchant_id"].to_numpy()[shops]}


# ---------------------------------------------------------------------------
# 4. Legit behaviour that looks risky (creates false positives)
# ---------------------------------------------------------------------------
def build_risky_legit(users: pd.DataFrame, ctx: dict) -> None:
    uid = users["user_id"].to_numpy()
    n_users = len(users)
    friends, dev_of = ctx["friends"], ctx["dev_of"]
    established = np.where(users["signup_s"].to_numpy() < 0)[0]

    # a) Bill-split bursts: 4-7 P2P transfers to friends within ~30 min (R01)
    for i in rng.choice(established, 950, replace=False):
        for _ in range(rng.integers(1, 3)):
            t0 = float(sample_times(1)[0])
            k = rng.integers(4, 8)
            add_txns(t=t0 + np.sort(rng.integers(0, 1800, k)), user_id=uid[i], txn_type=P2P,
                     amount=lognormal(35, 0.6, k), payee_id=uid[friends[i, rng.integers(0, 8, k)]],
                     device_id=dev_of[uid[i]])

    # b) Small sellers / event organisers: many people pay them, then they cash out (R03)
    for i in rng.choice(established, 420, replace=False):
        for _ in range(rng.integers(2, 5)):
            t_cash = float(sample_times(1, hours=HOURS_LEGIT)[0])
            k = rng.integers(5, 11)
            senders = rng.choice(n_users, k, replace=False)
            t_in = t_cash - rng.integers(600, 20 * H, k)
            amt = lognormal(40, 0.5, k)
            add_txns(t=t_in, user_id=uid[senders], txn_type=P2P, amount=amt,
                     payee_id=uid[i], device_id=[dev_of[x] for x in uid[senders]])
            PAYEES.extend({"user_id": s, "payee_id": uid[i], "payee_type": "WALLET",
                           "added_s": tt - 30} for s, tt in zip(uid[senders], t_in))
            add_txns(t=[t_cash], user_id=uid[i], txn_type=CASH_OUT,
                     amount=[round(amt.sum() * rng.uniform(0.6, 1.0), 2)],
                     payee_id=f"B{uid[i][1:]}-0", device_id=dev_of[uid[i]])

    # c) New phone: link a new device; some make a big transfer that day (R02)
    for i in rng.choice(established, 5200, replace=False):
        t0 = float(sample_times(1)[0])
        did = new_device(first_seen=t0)
        link_device(uid[i], did, t0)
        EVENTS.append({"user_id": uid[i], "event_s": t0, "event_type": "NEW_DEVICE_LOGIN"})
        if rng.random() < 0.15:  # forgot password on the new phone
            EVENTS.append({"user_id": uid[i], "event_s": t0 + 120, "event_type": "PASSWORD_RESET"})
        k = rng.integers(1, 4)
        tt = t0 + np.sort(rng.integers(300, 3 * D, k))
        amt = lognormal(160, 1.0, k)
        if rng.random() < 0.28:
            amt[0] = lognormal(1700, 0.4, 1)[0]
        add_txns(t=tt, user_id=uid[i], txn_type=rng.choice([BANK_TRANSFER, CASH_OUT], k),
                 amount=amt, payee_id=f"B{uid[i][1:]}-1", device_id=did)

    # d) Password resets: some then move money soon after (R07)
    for i in rng.choice(established, 2600, replace=False):
        t0 = float(sample_times(1)[0])
        EVENTS.append({"user_id": uid[i], "event_s": t0,
                       "event_type": rng.choice(["PASSWORD_RESET", "PHONE_CHANGE"], p=[0.8, 0.2])})
        if rng.random() < 0.40:
            add_txns(t=[t0 + rng.integers(120, 2 * H)], user_id=uid[i],
                     txn_type=rng.choice([BANK_TRANSFER, CASH_OUT]),
                     amount=lognormal(900, 0.6, 1), payee_id=f"B{uid[i][1:]}-0",
                     device_id=dev_of[uid[i]])

    # e) Travellers: a week of transactions from abroad (R08)
    for i in rng.choice(established, 1500, replace=False):
        t0 = float(sample_times(1)[0])
        k = rng.integers(3, 10)
        ttype = rng.choice([QR, CASH_OUT], k, p=[0.75, 0.25])
        add_txns(t=np.sort(t0 + rng.integers(0, 7 * D, k)), user_id=uid[i], txn_type=ttype,
                 amount=lognormal(60, 0.8, k),
                 payee_id=np.where(ttype == CASH_OUT, f"B{uid[i][1:]}-0", None),
                 merchant_id=np.where(ttype == QR, ctx["merchant_ids"][rng.integers(0, 1500, k)], None),
                 device_id=dev_of[uid[i]],
                 ip_country=rng.choice(["SG", "TH", "ID", "JP", "GB", "AU"]), ip_type="Mobile")

    # g) Shared-tablet households pay and receive cashback on the tablet (R04)
    for members, did, t0 in HOUSEHOLDS:
        for m in members:
            k = rng.integers(2, 6)
            tt = np.sort(t0 + 4 * D + rng.integers(0, 25 * D, k))
            ttype = np.where(rng.random(k) < 0.5, PROMO, QR)
            add_txns(t=tt, user_id=m, txn_type=ttype,
                     amount=np.where(ttype == PROMO, lognormal(5, 0.5, k), lognormal(25, 0.7, k)),
                     merchant_id=np.where(ttype == QR, ctx["merchant_ids"][rng.integers(0, 1500, k)], None),
                     device_id=did, ip_type="Residential")

    # f) Brand-new legit users who top up by card and quickly send money (R06)
    new_users = np.where((users["signup_s"].to_numpy() > 0)
                         & (users["signup_s"].to_numpy() < (N_DAYS - 7) * D))[0]
    for i in rng.choice(new_users, 1100, replace=False):
        t0 = users["signup_s"].iat[i] + rng.integers(H, 5 * D)
        amt = lognormal(220, 0.6, 1)[0]
        add_txns(t=[t0, t0 + rng.integers(120, 1700)], user_id=uid[i],
                 txn_type=[TOPUP_CARD, P2P],
                 amount=[amt, round(amt * rng.uniform(0.85, 1.0), 2)],
                 payee_id=[None, uid[friends[i, 0]]], device_id=dev_of[uid[i]])


# ---------------------------------------------------------------------------
# 5. Fraud typologies
# ---------------------------------------------------------------------------
def build_fraud(users: pd.DataFrame, merchants: pd.DataFrame, ctx: dict) -> None:
    uid = users["user_id"].to_numpy()
    dev_of = ctx["dev_of"]
    established = np.where(users["signup_s"].to_numpy() < -90 * D)[0]
    taken = set()

    def choose(pool, k, weights=None):
        pool = np.array([p for p in pool if p not in taken])
        p = None if weights is None else weights[pool] / weights[pool].sum()
        out = rng.choice(pool, k, replace=False, p=p)
        taken.update(out.tolist())
        return out

    next_user = [N_USERS]

    def new_fraud_user(t_signup: float, segment: str, kyc="Basic", state=None) -> str:
        next_user[0] += 1
        u = f"U{next_user[0]:06d}"
        USERS_EXTRA.append({"user_id": u, "signup_s": t_signup,
                            "state": state or pick(STATES, 1)[0],
                            "age_band": pick({"18-24": 0.45, "25-34": 0.4, "35-44": 0.15}, 1)[0],
                            "kyc_tier": kyc, "segment": segment, "activity": 0.0})
        return u

    group = [0]

    def next_group(prefix):
        group[0] += 1
        return f"{prefix}-{group[0]:04d}"

    # --- Money mule accounts -------------------------------------------------
    # Recruited accounts that receive victims' money from many people and cash
    # it out fast. A handler often runs them from his own phone (new device).
    mules = []
    for _ in range(42):
        t_sign = float(rng.integers(-60 * D, (N_DAYS - 40) * D))
        m = new_fraud_user(t_sign, "Mule", kyc=rng.choice(["Basic", "Standard"], p=[0.6, 0.4]),
                           state=rng.choice(["Selangor", "Kuala Lumpur", "Johor"]))
        own = new_device(first_seen=t_sign)
        link_device(m, own, t_sign)
        PAYEES.append({"user_id": m, "payee_id": f"B{m[1:]}-0", "payee_type": "BANK", "added_s": t_sign})
        mules.append({"user_id": m, "device": own, "active_from": max(t_sign + 3 * D, 0.0)})

    # --- Impersonation scams --------------------------------------------------
    # A caller pretends to be a bank, police or courier. The victim, often
    # older, sends a large first-time transfer during office hours.
    age_w = users["age_band"].map({"18-24": 0.4, "25-34": 0.6, "35-44": 0.9, "45-54": 1.5,
                                   "55-64": 2.6, "65+": 3.2}).to_numpy()
    scam_victims = list(choose(established, 560, age_w))
    wave_info = []
    for mule in mules:
        for _ in range(rng.integers(1, 3)):
            if mule["active_from"] + D >= (N_DAYS - 3) * D:
                continue
            gid = next_group("MULE")
            k = rng.integers(5, 9)
            victims = [scam_victims.pop() for _ in range(min(k, len(scam_victims)))]
            # Scam calls happen in office hours; the mule cashes out soon after the last transfer
            t_start = float(times_in_window(1, mule["active_from"] + D, (N_DAYS - 2) * D,
                                            hours=HOURS_OFFICE)[0])
            t_in = t_start + np.sort(rng.integers(0, 8 * H, len(victims)))
            t_cash = float(t_in.max() + rng.integers(20 * 60, 3 * H))
            amt = np.where(rng.random(len(victims)) < 0.7, lognormal(3200, 0.5, len(victims)),
                           lognormal(900, 0.4, len(victims)))
            vids = uid[victims]
            add_txns(t=t_in, user_id=vids, txn_type=P2P, amount=amt, payee_id=mule["user_id"],
                     device_id=[dev_of[v] for v in vids], fraud_typology="Impersonation scam",
                     fraud_group=gid, loss_myr=amt)
            PAYEES.extend({"user_id": v, "payee_id": mule["user_id"], "payee_type": "WALLET",
                           "added_s": tt - rng.integers(60, 1200)} for v, tt in zip(vids, t_in))
            wave_info.append((mule, t_cash, float(amt.sum()), gid))
    # Remaining victims pay straight to an outside bank account (no mule on our side)
    for v in scam_victims[:150]:
        t = float(sample_times(1, hours=HOURS_OFFICE)[0])
        amt = lognormal(2800, 0.55, 1)
        payee = f"X{rng.integers(0, 9_999_999):07d}"
        PAYEES.append({"user_id": uid[v], "payee_id": payee, "payee_type": "BANK", "added_s": t - 300})
        add_txns(t=[t], user_id=uid[v], txn_type=BANK_TRANSFER, amount=amt, payee_id=payee,
                 device_id=dev_of[uid[v]], fraud_typology="Impersonation scam",
                 fraud_group=next_group("SCAM"), loss_myr=amt)

    # Mule cash-outs: handler logs in from his own device and drains to banks.
    # Loss is 0 here because the victim's transfer already counts as the loss.
    handler_devices = [new_device(os_name="Android") for _ in range(12)]
    for mule, t_cash, total, gid in wave_info:
        hdev = handler_devices[rng.integers(0, len(handler_devices))]
        if rng.random() < 0.65:
            link_device(mule["user_id"], hdev, t_cash - rng.integers(600, 6 * H))
            dev = hdev
        else:
            dev = mule["device"]
        k = rng.integers(1, 3)
        parts = total * rng.dirichlet(np.ones(k)) * rng.uniform(0.9, 0.99)
        add_txns(t=t_cash + np.sort(rng.integers(0, 40 * 60, k)), user_id=mule["user_id"],
                 txn_type=rng.choice([CASH_OUT, BANK_TRANSFER], k, p=[0.6, 0.4]),
                 amount=np.round(parts, 2), payee_id=f"B{mule['user_id'][1:]}-0", device_id=dev,
                 is_vpn=rng.random(k) < 0.3, fraud_typology="Money mule", fraud_group=gid,
                 loss_myr=0.0)

    # --- Account takeover ----------------------------------------------------
    # Credentials phished, password reset late at night, new device (often
    # abroad or on a VPN), then several fast transfers out.
    for v in choose(established, 125):
        gid = next_group("ATO")
        t0 = float(sample_times(1, hours=HOURS_NIGHT)[0])
        EVENTS.append({"user_id": uid[v], "event_s": t0, "event_type": "PASSWORD_RESET"})
        did = new_device(os_name="Android", first_seen=t0 + 60)
        link_device(uid[v], did, t0 + 60)
        EVENTS.append({"user_id": uid[v], "event_s": t0 + 60, "event_type": "NEW_DEVICE_LOGIN"})
        k = rng.integers(2, 6)
        tt = t0 + 300 + np.sort(rng.integers(0, 75 * 60, k))
        amt = np.round(lognormal(850, 0.6, k), 2)
        to_mule = rng.random(k) < 0.45
        payee = np.where(to_mule, rng.choice([m["user_id"] for m in mules], k),
                         [f"X{x:07d}" for x in rng.integers(0, 9_999_999, k)])
        foreign = rng.random() < 0.55
        add_txns(t=tt, user_id=uid[v], txn_type=np.where(to_mule, P2P, BANK_TRANSFER),
                 amount=amt, payee_id=payee, device_id=did,
                 ip_country=rng.choice(["ID", "PH", "VN", "KH"]) if foreign else "MY",
                 ip_type="Hosting" if rng.random() < 0.4 else "Mobile",
                 is_vpn=(not foreign) and rng.random() < 0.6,
                 fraud_typology="Account takeover", fraud_group=gid, loss_myr=amt)
        PAYEES.extend({"user_id": uid[v], "payee_id": p, "payee_type": "WALLET" if p[0] == "U" else "BANK",
                       "added_s": t - 30} for p, t in zip(payee, tt))

    # --- Promo / referral abuse ---------------------------------------------
    # Device farms (emulators on a hosting network) open many accounts with
    # one referral code during campaigns, make one tiny payment at a colluding
    # shop to unlock the bonus, then move the bonus to a collector account.
    colluders = merchants.loc[merchants["is_colluding"], "merchant_id"].to_numpy()
    for f in range(26):
        gid = next_group("PROMO")
        name, c0, c1 = CAMPAIGNS[f % 2] if rng.random() < 0.8 else ("off-campaign", START, END)
        t_lo = (c0 - START).total_seconds()
        t_hi = (c1 - START).total_seconds()
        farm_t = float(times_in_window(1, t_lo, t_hi - 2 * D, hours=HOURS_NIGHT)[0])
        devs = [new_device("Emulator", "Android", farm_t) for _ in range(rng.integers(1, 3))]
        collector = new_fraud_user(farm_t - 5 * D, "Promo farm")
        link_device(collector, devs[0], farm_t - 5 * D)
        for j in range(rng.integers(8, 17)):
            ts = farm_t + j * rng.integers(1200, 4 * H)
            acct = new_fraud_user(ts, "Promo farm")
            dev = devs[j % len(devs)]
            link_device(acct, dev, ts)
            topup = float(rng.choice([10.0, 20.0]))
            bonus = float(rng.choice([12.0, 15.0, 18.0]))
            add_txns(t=[ts + 300, ts + 900, ts + 1500, ts + 2400], user_id=acct,
                     txn_type=[TOPUP_BANK, QR, PROMO, P2P],
                     amount=[topup, topup, bonus, bonus + topup * 0.5],
                     payee_id=[None, None, None, collector],
                     merchant_id=[None, rng.choice(colluders), None, None],
                     device_id=dev, ip_type="Hosting", is_vpn=rng.random() < 0.5,
                     fraud_typology=[None, None, "Promo abuse", None],
                     fraud_group=gid, loss_myr=[0.0, 0.0, bonus, 0.0])
            PAYEES.append({"user_id": acct, "payee_id": collector, "payee_type": "WALLET",
                           "added_s": ts + 2000})

    # --- Stolen card top-ups --------------------------------------------------
    # A fresh account tops up with a stolen card, then sends it out within
    # minutes before the cardholder notices. The chargeback lands on KitaPay.
    for _ in range(160):
        gid = next_group("CARD")
        t0 = float(sample_times(1)[0])
        t_sign = t0 - float(rng.integers(H, 4 * D))
        acct = new_fraud_user(t_sign, "Stolen-card account")
        dev = new_device(first_seen=t_sign + 60)
        link_device(acct, dev, t_sign + 60)
        amt = float(lognormal(900, 0.55, 1)[0])
        out = round(amt * rng.uniform(0.9, 1.0), 2)
        payee = f"X{rng.integers(0, 9_999_999):07d}"
        PAYEES.append({"user_id": acct, "payee_id": payee, "payee_type": "BANK", "added_s": t0 + 60})
        add_txns(t=[t0, t0 + rng.integers(180, 1500)], user_id=acct,
                 txn_type=[TOPUP_CARD, rng.choice([BANK_TRANSFER, CASH_OUT], p=[0.7, 0.3])],
                 amount=[amt, out], payee_id=[None, payee], device_id=dev,
                 is_vpn=rng.random() < 0.35,
                 fraud_typology=[None, "Stolen card top-up"], fraud_group=gid,
                 loss_myr=[0.0, out])


# ---------------------------------------------------------------------------
# 6. Production rule engine (mirrors sql/02_detection_rules.sql)
# ---------------------------------------------------------------------------
def score_transactions(tx: pd.DataFrame, users: pd.DataFrame, user_devices: pd.DataFrame,
                       payees: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """Return one row per (txn_id, rule_id) hit. Times are seconds since START."""
    out = tx["txn_type"].isin(OUTFLOWS).to_numpy()
    t = tx["t"].to_numpy()
    hits = {}

    # R01 velocity: outgoing transfers by the same user in the last 60 minutes
    o = tx.loc[out, ["user_id", "t"]].copy()
    o["k"] = o["user_id"].str[1:].astype(np.int64) * 10**9 + o["t"].astype(np.int64)
    o = o.sort_values("k")
    keys = o["k"].to_numpy()
    cnt = np.arange(len(keys)) - np.searchsorted(keys, keys - 3600, side="left") + 1
    # rows with an identical key count each other too
    hits["R01"] = o.index[cnt >= 4]

    # R02 new device + high value
    link = user_devices.groupby(["user_id", "device_id"], as_index=False)["linked_s"].min()
    j = tx[["user_id", "device_id", "t", "amount"]].reset_index().merge(
        link, on=["user_id", "device_id"], how="left").set_index("index")
    age = j["t"] - j["linked_s"]
    hits["R02"] = j.index[out[j.index] & (j["amount"] >= 1000) & (age >= 0) & (age < D)]

    # R03 mule fan-in: distinct P2P senders to this user in the 24h before
    inbound = tx.loc[tx["txn_type"] == P2P, ["payee_id", "user_id", "t"]].sort_values("t")
    by_rcv = {k: (g["t"].to_numpy(), g["user_id"].to_numpy()) for k, g in inbound.groupby("payee_id")}
    cand = tx.index[tx["txn_type"].isin([CASH_OUT, BANK_TRANSFER])]
    r03 = []
    for i, u, tt in zip(cand, tx.loc[cand, "user_id"], tx.loc[cand, "t"]):
        if u in by_rcv:
            ts, snd = by_rcv[u]
            a, b = np.searchsorted(ts, tt - D, "left"), np.searchsorted(ts, tt, "left")
            if b - a >= 5 and len(set(snd[a:b])) >= 5:
                r03.append(i)
    hits["R03"] = pd.Index(r03)

    # R04 device sharing on promo payout: accounts linked to the device in 30 days
    promo = tx.index[tx["txn_type"] == PROMO]
    dl = {k: np.sort(g["linked_s"].to_numpy()) for k, g in link.groupby("device_id")}
    r04 = []
    for i, d, tt in zip(promo, tx.loc[promo, "device_id"], tx.loc[promo, "t"]):
        if d in dl:
            ls = dl[d]
            if np.searchsorted(ls, tt, "right") - np.searchsorted(ls, tt - 30 * D, "left") >= 4:
                r04.append(i)
    hits["R04"] = pd.Index(r04)

    # R05 first-time payee, large transfer (payee added in last 24h)
    pay = payees.groupby(["user_id", "payee_id"], as_index=False)["added_s"].min()
    j = tx.loc[tx["txn_type"].isin([P2P, BANK_TRANSFER]), ["user_id", "payee_id", "t", "amount"]] \
        .reset_index().merge(pay, on=["user_id", "payee_id"], how="left").set_index("index")
    page = j["t"] - j["added_s"]
    hits["R05"] = j.index[(j["amount"] >= 1500) & (page >= 0) & (page < D)]

    # R06 card top-up then outgoing transfer within 30 min, account < 7 days old
    cards = tx.loc[tx["txn_type"] == TOPUP_CARD, ["user_id", "t", "amount"]] \
        .rename(columns={"t": "t_card", "amount": "card_amt"}).sort_values("t_card")
    o = tx.loc[out, ["user_id", "t", "amount"]].reset_index().sort_values("t")
    m = pd.merge_asof(o, cards, left_on="t", right_on="t_card", by="user_id",
                      direction="backward", tolerance=1800, allow_exact_matches=False)
    signup = users.set_index("user_id")["signup_s"]
    acct_age = m["t"] - m["user_id"].map(signup)
    hits["R06"] = pd.Index(m.loc[m["t_card"].notna() & (m["card_amt"] >= 0.8 * m["amount"])
                                 & (acct_age < 7 * D), "index"])

    # R07 security change then drain (2h)
    sec = events.loc[events["event_type"].isin(["PASSWORD_RESET", "PHONE_CHANGE"]),
                     ["user_id", "event_s"]].sort_values("event_s")
    m = pd.merge_asof(o, sec, left_on="t", right_on="event_s", by="user_id",
                      direction="backward", tolerance=7200, allow_exact_matches=False)
    hits["R07"] = pd.Index(m.loc[m["event_s"].notna() & (m["amount"] >= 500), "index"])

    # R08 risky network
    hits["R08"] = tx.index[out & ((tx["ip_country"] != "MY") | tx["is_vpn"]
                                  | (tx["ip_type"] == "Hosting")).to_numpy()]

    rows = [pd.DataFrame({"row": idx, "rule_id": r}) for r, idx in hits.items()]
    return pd.concat(rows, ignore_index=True)


# ---------------------------------------------------------------------------
# 7. Analyst queue simulation
# ---------------------------------------------------------------------------
QUEUE_OF_RULE = {
    "R07": "Account Security", "R02": "Account Security", "R08": "Account Security",
    "R03": "Scam & Mule", "R05": "Scam & Mule", "R04": "Promo Abuse",
    "R06": "Card Fraud", "R01": "Velocity Review",
}
HANDLE_MIN = {"Account Security": 16, "Scam & Mule": 24, "Promo Abuse": 9,
              "Card Fraud": 14, "Velocity Review": 7}
SLA_HOURS = {"Critical": 1, "High": 4, "Medium": 12}
FRAUD_SHARE_OF_TIME = 0.22  # analysts spend most of their shift on other T&S queues


def band(score):
    return np.select([score >= 70, score >= 50, score >= 30], ["Critical", "High", "Medium"], "Low")


def simulate_cases(alerts: pd.DataFrame, analysts: pd.DataFrame, truth: pd.Series) -> pd.DataFrame:
    """Work alerts hour by hour. Highest priority first, then oldest."""
    pri_rank = {"Critical": 0, "High": 1, "Medium": 2}
    a = alerts.sort_values("created_s").reset_index(drop=True)
    tenure = analysts["tenure_months"].fillna(analysts["tenure_months"].median())
    speed = np.where(tenure < 6, 1.35, np.where(tenure < 18, 1.1, 0.95))  # new analysts are slower
    queue, cases, ptr, busy_until, debt = [], [], 0, {}, {}
    hours = int((EXTRACT_AT - START).total_seconds() // H) + 1
    for h in range(hours):
        h_end = (h + 1) * H
        while ptr < len(a) and a.at[ptr, "created_s"] < h_end:
            r = a.iloc[ptr]
            heapq.heappush(queue, (pri_rank[r["risk_band"]], r["created_s"], ptr))
            ptr += 1
        day, hour = divmod(h, 24)
        shift = "Day" if 7 <= hour < 19 else "Night"
        shift_day = day if hour >= 7 else day - 1  # night shift belongs to the day it started
        on = analysts.index[(analysts["shift"] == shift)
                            & (((shift_day + analysts["rota_offset"]) % 8) < 4)]
        # Each on-shift analyst has a time budget for the fraud queue this hour.
        # Whoever is free first takes the next case (highest priority, oldest).
        # Minutes overrun last hour are paid back from this hour's budget.
        free = [(max(h * H + float(rng.integers(0, 600)), busy_until.get(ai, 0.0)), ai,
                 60 * FRAUD_SHARE_OF_TIME * rng.uniform(0.8, 1.1) + debt.pop(ai, 0.0)) for ai in on]
        heapq.heapify(free)
        while free and queue:
            clock, ai, budget = heapq.heappop(free)
            if budget <= 0 or clock >= h_end:
                if budget < 0:
                    debt[ai] = budget
                continue
            _, created, idx = queue[0]
            if created > clock:  # nothing waiting yet: wait for the next alert
                heapq.heappush(free, (created, ai, budget))
                continue
            heapq.heappop(queue)
            r = a.iloc[idx]
            q = QUEUE_OF_RULE[r["primary_rule_id"]]
            ht = float(np.clip(rng.lognormal(np.log(HANDLE_MIN[q] * speed[ai]), 0.45), 2, 120))
            end = clock + ht * 60
            busy_until[ai] = end
            cases.append((idx, analysts.at[ai, "analyst_id"], clock, end, ht, q))
            heapq.heappush(free, (end, ai, budget - ht))
    done = pd.DataFrame(cases, columns=["idx", "analyst_id", "assigned_s", "closed_s",
                                        "handle_time_min", "queue"])
    c = a.reset_index().rename(columns={"index": "idx"}).merge(done, on="idx", how="left")
    c["queue"] = c["queue"].fillna(c["primary_rule_id"].map(QUEUE_OF_RULE))
    # Cases not finished by the extract date stay open
    open_ = c["closed_s"] > (EXTRACT_AT - START).total_seconds()
    c.loc[open_, ["closed_s", "handle_time_min"]] = np.nan
    c.loc[open_ & (c["assigned_s"] > (EXTRACT_AT - START).total_seconds()), ["assigned_s", "analyst_id"]] = np.nan

    is_fraud = c["row"].map(truth).fillna(False).to_numpy(bool)
    u = rng.random(len(c))
    outcome = np.where(is_fraud, np.where(u < 0.92, "Confirmed fraud", "Insufficient info"),
                       np.where(u < 0.89, "False positive", "Insufficient info"))
    outcome = np.where(c["closed_s"].isna(), None, outcome)
    c["outcome"] = outcome
    return c


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)

    merchants = build_merchants()
    analysts = build_analysts()
    users = build_users()
    build_devices_and_payees(users)
    ctx = build_legit(users, merchants)
    build_risky_legit(users, ctx)
    build_fraud(users, merchants, ctx)
    users = pd.concat([users, pd.DataFrame(USERS_EXTRA)], ignore_index=True)

    # ---- transactions ----
    tx = pd.concat(TXN_ROWS, ignore_index=True)
    tx = tx[(tx["t"] >= 0) & (tx["t"] < N_DAYS * D)]
    tx = tx.sort_values(["t", "user_id"], kind="stable").reset_index(drop=True)
    tx["txn_id"] = [f"T{i:07d}" for i in range(1, len(tx) + 1)]
    tx["is_fraud"] = tx["fraud_typology"].notna()

    # Payees first seen during the period get added just before first use
    pay = pd.DataFrame(PAYEES)
    pairs = tx.loc[tx["txn_type"].isin([P2P, BANK_TRANSFER, CASH_OUT]), ["user_id", "payee_id", "t"]] \
        .groupby(["user_id", "payee_id"], as_index=False)["t"].min()
    pairs = pairs.merge(pay[["user_id", "payee_id"]].drop_duplicates(), how="left",
                        on=["user_id", "payee_id"], indicator=True)
    missing = pairs[pairs["_merge"] == "left_only"]
    pay = pd.concat([pay, pd.DataFrame({
        "user_id": missing["user_id"], "payee_id": missing["payee_id"],
        "payee_type": np.where(missing["payee_id"].str[0] == "U", "WALLET", "BANK"),
        "added_s": missing["t"] - rng.integers(20, 300, len(missing))})], ignore_index=True)
    pay = pay.sort_values("added_s").drop_duplicates(["user_id", "payee_id"])

    user_devices = pd.DataFrame(USER_DEVICES).sort_values("linked_s") \
        .drop_duplicates(["user_id", "device_id"])
    events = pd.DataFrame(EVENTS)
    devices = pd.DataFrame(DEVICES)

    # ---- production scoring and alerts ----
    hits = score_transactions(tx, users, user_devices, pay, events)
    w = RULES.set_index("rule_id")["weight"]
    hits["weight"] = hits["rule_id"].map(w)
    score = hits.groupby("row")["weight"].sum().clip(upper=100)
    rules_hit = hits.sort_values(["row", "weight"], ascending=[True, False]) \
        .groupby("row")["rule_id"].agg("|".join)
    primary = hits.sort_values(["row", "weight", "rule_id"], ascending=[True, False, True]) \
        .groupby("row")["rule_id"].first()
    al = pd.DataFrame({"row": score.index, "risk_score": score.values})
    al = al[al["risk_score"] >= ALERT_THRESHOLD].copy()
    al["rules_hit"] = al["row"].map(rules_hit)
    al["primary_rule_id"] = al["row"].map(primary)
    al["risk_band"] = band(al["risk_score"].to_numpy())
    al["created_s"] = tx.loc[al["row"], "t"].to_numpy() + rng.integers(1, 90, len(al))
    # Messy: rule engine outage on 14 Sep 02:00-08:00, no alerts raised
    out0 = (pd.Timestamp("2026-09-14 02:00") - START).total_seconds()
    al = al[~((al["created_s"] >= out0) & (al["created_s"] < out0 + 6 * H))]
    al = al.sort_values("created_s").reset_index(drop=True)
    al["alert_id"] = [f"AL{i:06d}" for i in range(1, len(al) + 1)]

    cases = simulate_cases(al, analysts, tx["is_fraud"])

    # Recovery: Critical alerts are held in real time; otherwise the chance of
    # getting money back falls the longer the case takes.
    c_fraud = cases["outcome"] == "Confirmed fraud"
    row_t = tx["t"].to_numpy()[cases["row"]]
    hrs = (cases["closed_s"] - row_t) / H
    typ = tx["fraud_typology"].to_numpy()[cases["row"]]
    amt = tx["amount"].to_numpy()[cases["row"]]
    held = c_fraud & (cases["risk_band"] == "Critical") & (rng.random(len(cases)) < 0.55)
    p_rec = 0.55 * np.exp(-hrs.fillna(999) / 4)
    recovered = np.where(held, amt, np.where(c_fraud & (rng.random(len(cases)) < p_rec),
                                             amt * rng.uniform(0.3, 0.9, len(cases)), 0.0))
    cases["recovered_myr"] = np.round(recovered, 2)
    action_by_typ = {"Account takeover": "Secure account", "Impersonation scam": "Freeze & recall funds",
                     "Money mule": "Block account", "Promo abuse": "Block & claw back promo",
                     "Stolen card top-up": "Block account"}
    cases["action"] = np.select(
        [cases["outcome"] == "Confirmed fraud", cases["outcome"] == "False positive",
         cases["outcome"] == "Insufficient info"],
        [pd.Series(typ).map(action_by_typ).fillna("Block account").to_numpy(), "Release", "Monitor"],
        None)

    # ---- fraud reports: when each fraud became known ----
    alert_row = dict(zip(cases["row"], cases.index))
    rep = []
    delays = {"Account takeover": (1.5, "Customer complaint"), "Impersonation scam": (3, "Customer complaint"),
              "Money mule": (9, "Bank notification"), "Promo abuse": (12, "Promo audit"),
              "Stolen card top-up": (21, "Chargeback")}
    for i in np.where(tx["is_fraud"])[0]:
        typ_i = tx.at[i, "fraud_typology"]
        ci = alert_row.get(i)
        if ci is not None and cases.at[ci, "outcome"] == "Confirmed fraud":
            ts, src = cases.at[ci, "closed_s"], "Case review"
        else:
            med, src = delays[typ_i]
            ts = tx.at[i, "t"] + rng.lognormal(np.log(med), 0.6) * D
        rep.append((tx.at[i, "txn_id"], typ_i, ts, src, tx.at[i, "loss_myr"], tx.at[i, "fraud_group"]))
    reports = pd.DataFrame(rep, columns=["txn_id", "fraud_typology", "reported_s", "report_source",
                                         "loss_myr", "fraud_group_id"])
    cutoff = (EXTRACT_AT - START).total_seconds()
    reports = reports[reports["reported_s"] <= cutoff]

    # ---- messy data + write ----
    def ts(sec):
        return (START + pd.to_timedelta(pd.Series(sec), unit="s")).dt.floor("s")

    tx_out = pd.DataFrame({
        "txn_id": tx["txn_id"], "txn_ts": ts(tx["t"]).to_numpy(), "user_id": tx["user_id"],
        "txn_type": tx["txn_type"], "amount_myr": tx["amount"].round(2).map("{:.2f}".format),
        "payee_id": tx["payee_id"], "merchant_id": tx["merchant_id"], "channel": tx["channel"],
        "device_id": tx["device_id"], "ip_country": tx["ip_country"], "ip_type": tx["ip_type"],
        "is_vpn": tx["is_vpn"].astype(bool),
    })
    messy = rng.random(len(tx_out)) < 0.003
    tx_out.loc[messy, "amount_myr"] = tx.loc[messy, "amount"].map("RM{:,.2f}".format)
    tx_out.loc[rng.random(len(tx_out)) < 0.004, "channel"] = None
    tx_out.loc[rng.random(len(tx_out)) < 0.003, "device_id"] = None

    u_out = users[["user_id", "signup_s", "state", "age_band", "kyc_tier"]].copy()
    u_out.insert(1, "signup_ts", ts(u_out.pop("signup_s")).to_numpy())
    for clean, aliases in STATE_ALIASES.items():
        m = (u_out["state"] == clean) & (rng.random(len(u_out)) < 0.25)
        u_out.loc[m, "state"] = rng.choice(aliases, m.sum())
    u_out.loc[rng.random(len(u_out)) < 0.004, "state"] = None

    al_out = al.merge(tx[["txn_id", "user_id"]], left_on="row", right_index=True)
    dup = al_out.sample(frac=0.02, random_state=SEED).copy()
    dup["created_s"] += rng.integers(1, 15, len(dup))
    dup["alert_id"] = [f"AL{9_00000 + i:06d}" for i in range(len(dup))]
    al_out = pd.concat([al_out, dup]).sort_values("created_s")
    al_write = pd.DataFrame({
        "alert_id": al_out["alert_id"], "txn_id": al_out["txn_id"], "user_id": al_out["user_id"],
        "created_at_utc": (ts(al_out["created_s"]) - pd.Timedelta(hours=8))
        .dt.strftime("%Y-%m-%dT%H:%M:%SZ").to_numpy(),
        "risk_score": al_out["risk_score"].astype(int), "risk_band": al_out["risk_band"],
        "rules_hit": al_out["rules_hit"], "primary_rule_id": al_out["primary_rule_id"],
    })

    c_out = pd.DataFrame({
        "case_id": [f"C{i:06d}" for i in range(1, len(cases) + 1)],
        "alert_id": cases["alert_id"], "queue": cases["queue"], "priority": cases["risk_band"],
        "sla_target_hours": cases["risk_band"].map(SLA_HOURS),
        "analyst_id": cases["analyst_id"],
        "opened_at": ts(cases["created_s"]).to_numpy(),
        "assigned_at": ts(cases["assigned_s"]).to_numpy(),
        "closed_at": ts(cases["closed_s"]).to_numpy(),
        "handle_time_min": cases["handle_time_min"].round(1),
        "outcome": cases["outcome"], "action": cases["action"],
        "recovered_myr": np.where(cases["closed_s"].isna(), np.nan, cases["recovered_myr"]),
    })

    files = {
        "users": u_out,
        "merchants": merchants.drop(columns=["popularity", "is_colluding"])
        [["merchant_id", "merchant_name", "merchant_category", "merchant_state", "onboarded_date"]],
        "devices": devices.assign(first_seen_ts=ts(devices.pop("first_seen_s")).to_numpy()),
        "user_devices": user_devices.assign(linked_ts=ts(user_devices.pop("linked_s")).to_numpy()),
        "payees": pay.assign(added_ts=ts(pay.pop("added_s")).to_numpy()),
        "account_events": events.assign(event_ts=ts(events.pop("event_s")).to_numpy())
        .sort_values("event_ts").reset_index(drop=True)
        .pipe(lambda e: e.assign(event_id=[f"E{i:06d}" for i in range(1, len(e) + 1)]))
        [["event_id", "user_id", "event_ts", "event_type"]],
        "transactions": tx_out,
        "rules": RULES,
        "alerts": al_write,
        "analysts": analysts.drop(columns=["rota_offset"]),
        "cases": c_out,
        "fraud_reports": reports.assign(reported_ts=ts(reports.pop("reported_s")).to_numpy())
        [["txn_id", "fraud_typology", "reported_ts", "report_source", "loss_myr", "fraud_group_id"]],
    }
    for name, df in files.items():
        df.to_csv(OUT_DIR / f"{name}.csv", index=False)
        df.head(5000).to_csv(SAMPLE_DIR / f"{name}.csv", index=False)

    # ---- summary ----
    n_fraud = int(tx["is_fraud"].sum())
    print(f"Users            {len(users):>9,}")
    print(f"Merchants        {len(merchants):>9,}")
    print(f"Transactions     {len(tx):>9,}")
    print(f"Fraud txns       {n_fraud:>9,}  ({n_fraud / len(tx):.2%} of transactions)")
    print(tx.loc[tx["is_fraud"], "fraud_typology"].value_counts().to_string())
    print(f"Alerts           {len(al_write):>9,}  (incl. {len(dup)} duplicates)")
    print(f"Cases            {len(c_out):>9,}  open at extract: {int(c_out['closed_at'].isna().sum())}")
    print(f"Fraud reports    {len(reports):>9,}  (of {n_fraud} fraud txns; rest not yet reported)")
    print(f"Wrote CSVs to {OUT_DIR}")


if __name__ == "__main__":
    main()
