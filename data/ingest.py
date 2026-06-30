"""
data/ingest.py
==============
Ledger Sleuth — Data Ingestion & Augmentation Script

Reads the original Coffee Shop Sales Excel file, generates realistic
Jul–Dec 2023 synthetic transactions, injects 5 named anomalies, and
seeds data/sales.db (SQLite).

Run once:
    python data/ingest.py

Output:
    data/sales.db  (gitignored — regenerate from source as needed)
"""

import sqlite3
import random
import datetime
import os
import sys
import math

# ── Try to import pandas/openpyxl; install hint if missing ──────────────────
try:
    import pandas as pd
    import numpy as np
except ImportError:
    sys.exit("Missing dependencies. Run: pip install pandas openpyxl numpy")

# ── Paths ────────────────────────────────────────────────────────────────────
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SCRIPT_DIR)
XLSX_PATH = os.path.join(PROJECT_ROOT, "Dataset", "Coffee Shop Sales.xlsx")
DB_PATH = os.path.join(SCRIPT_DIR, "sales.db")

random.seed(42)
np.random.seed(42)

# ── Known products from original dataset ─────────────────────────────────────
PRODUCTS = [
    # (product_id, unit_price, product_category, product_type, product_detail)
    (1,  3.00, "Coffee",              "Gourmet brewed coffee",   "Ethiopia Rg"),
    (2,  3.75, "Coffee",              "Gourmet brewed coffee",   "Ethiopia Lg"),
    (3,  3.00, "Coffee",              "Gourmet brewed coffee",   "Lir Rg"),
    (4,  3.75, "Coffee",              "Gourmet brewed coffee",   "Lir Lg"),
    (5,  2.50, "Coffee",              "Drip coffee",             "Our Old Time Diner Blend Rg"),
    (6,  3.25, "Coffee",              "Drip coffee",             "Our Old Time Diner Blend Lg"),
    (7,  3.25, "Coffee",              "Organic brewed coffee",   "Dark chocolate Rg"),
    (8,  4.00, "Coffee",              "Organic brewed coffee",   "Dark chocolate Lg"),
    (9,  3.45, "Coffee",              "Premium brewed coffee",   "Columbian Medium Roast Rg"),
    (10, 4.25, "Coffee",              "Premium brewed coffee",   "Columbian Medium Roast Lg"),
    (11, 3.75, "Coffee",              "Barista Espresso",        "Latte"),
    (12, 4.25, "Coffee",              "Barista Espresso",        "Cappuccino"),
    (13, 3.50, "Coffee",              "Barista Espresso",        "Americano"),
    (14, 4.50, "Coffee",              "Barista Espresso",        "Cortado"),

    (20, 3.00, "Tea",                 "Brewed Black tea",        "Morning Sunrise Chai Rg"),
    (21, 3.75, "Tea",                 "Brewed Black tea",        "Morning Sunrise Chai Lg"),
    (22, 3.10, "Tea",                 "Brewed Chai tea",         "Spicy Eye Opener Chai Rg"),
    (23, 3.75, "Tea",                 "Brewed Chai tea",         "Spicy Eye Opener Chai Lg"),
    (24, 2.75, "Tea",                 "Brewed Green tea",        "Serenity Green Tea Rg"),
    (25, 3.45, "Tea",                 "Brewed Green tea",        "Serenity Green Tea Lg"),
    (26, 2.75, "Tea",                 "Brewed herbal tea",       "Peppermint Rg"),
    (27, 3.45, "Tea",                 "Brewed herbal tea",       "Peppermint Lg"),

    (30, 4.50, "Drinking Chocolate",  "Hot chocolate",           "Dark chocolate Rg"),
    (31, 5.25, "Drinking Chocolate",  "Hot chocolate",           "Dark chocolate Lg"),

    (40, 2.75, "Bakery",              "Scone",                   "Chocolate Lg"),
    (41, 2.50, "Bakery",              "Pastry",                  "Croissant"),
    (42, 2.25, "Bakery",              "Biscotti",                "Chocolate"),

    (50, 8.00, "Coffee beans",        "Gourmet Beans",           "Ethiopia"),
    (51,12.00, "Coffee beans",        "Premium Beans",           "Columbian"),
    (52, 7.00, "Coffee beans",        "House blend Beans",       "House blend"),
    (53,14.00, "Coffee beans",        "Organic Beans",           "Organic"),
    (54, 5.50, "Coffee beans",        "Green beans",             "Green"),
    (55,10.00, "Coffee beans",        "Espresso Beans",          "Espresso"),

    (60, 6.00, "Loose Tea",           "Black tea",               "Earl Grey"),
    (61, 6.00, "Loose Tea",           "Chai tea",                "Masala Chai"),
    (62, 6.50, "Loose Tea",           "Green tea",               "Gunpowder"),
    (63, 5.50, "Loose Tea",           "Herbal tea",              "Chamomile"),

    (70, 9.00, "Packaged Chocolate",  "Drinking Chocolate",      "Bittersweet"),
    (71,11.00, "Packaged Chocolate",  "Organic Chocolate",       "Dark Organic"),

    (80, 0.80, "Flavours",            "Regular syrup",           "Vanilla"),
    (81, 1.00, "Flavours",            "Sugar free syrup",        "Hazelnut SF"),

    (90,14.00, "Branded",             "Clothing",                "Logo Tee"),
    (91,18.00, "Branded",             "Housewares",              "Travel Mug"),
]

# Build product lookup
PRODUCT_DICT = {p[0]: p for p in PRODUCTS}

# Weights for product selection (higher = more frequent)
PRODUCT_WEIGHTS = {
    1: 6, 2: 4, 3: 5, 4: 3, 5: 8, 6: 6, 7: 4, 8: 3,   # Coffee brewed
    9: 4, 10: 3, 11: 10, 12: 8, 13: 7, 14: 4,            # Espresso
    20: 4, 21: 3, 22: 5, 23: 4, 24: 3, 25: 2,             # Tea brewed
    26: 3, 27: 2,
    30: 4, 31: 3,                                          # Drinking Choc
    40: 5, 41: 6, 42: 4,                                   # Bakery
    50: 2, 51: 1, 52: 2, 53: 1, 54: 1, 55: 1,             # Coffee beans
    60: 1, 61: 1, 62: 1, 63: 1,                            # Loose Tea
    70: 1, 71: 1,                                          # Packaged Choc
    80: 3, 81: 2,                                          # Flavours
    90: 0.3, 91: 0.3,                                      # Branded
}

PRODUCT_IDS = list(PRODUCT_WEIGHTS.keys())
PRODUCT_W_VALUES = [PRODUCT_WEIGHTS[pid] for pid in PRODUCT_IDS]

STORES = [
    (3, "Astoria"),
    (5, "Lower Manhattan"),
    (8, "Hell's Kitchen"),
]

# ── Time-of-day distribution ──────────────────────────────────────────────────
def random_time():
    """Return a realistic transaction time weighted toward morning rush."""
    r = random.random()
    if r < 0.40:   hour = random.randint(7, 9)
    elif r < 0.65: hour = random.randint(10, 12)
    elif r < 0.85: hour = random.randint(13, 15)
    elif r < 0.95: hour = random.randint(16, 18)
    else:          hour = random.choice([6, 19, 20])
    minute = random.randint(0, 59)
    second = random.randint(0, 59)
    return datetime.time(hour, minute, second)

# ── Seasonal revenue multiplier (monthly) ────────────────────────────────────
# Calibrated so total Jul-Dec ≈ matches plan targets
MONTHLY_MULTIPLIER = {
    7:  1.035,   # July  ~$172K
    8:  1.115,   # August ~$185K (summer peak)
    9:  0.950,   # September
    10: 0.855,   # October
    11: 0.830,   # November
    12: 0.930,   # December (holiday)
}

def day_of_week_factor(dt: datetime.date) -> float:
    """Weekdays slightly busier than weekends (office crowd)."""
    return 1.15 if dt.weekday() < 5 else 0.85

def daily_target_txns(dt: datetime.date) -> int:
    """Target transaction count for a given date."""
    month_factor = MONTHLY_MULTIPLIER.get(dt.month, 1.0)
    dow_factor   = day_of_week_factor(dt)
    # Base: ~270 txns/day across all stores combined (≈149K / 181 days)
    base = 824
    count = int(base * month_factor * dow_factor * random.uniform(0.88, 1.12))
    return max(count, 50)

# ── Main synthetic generation ─────────────────────────────────────────────────
def generate_synthetic_rows(start_date: datetime.date,
                            end_date: datetime.date,
                            start_txn_id: int) -> list[dict]:
    rows = []
    txn_id = start_txn_id
    current = start_date

    while current <= end_date:
        n_txns = daily_target_txns(current)
        # Distribute across stores with slight per-store variance
        store_weights = [1.0 + random.uniform(-0.05, 0.05) for _ in STORES]
        sw_total = sum(store_weights)
        store_counts = [max(1, int(n_txns * w / sw_total)) for w in store_weights]

        for (store_id, store_location), count in zip(STORES, store_counts):
            for _ in range(count):
                pid = random.choices(PRODUCT_IDS, weights=PRODUCT_W_VALUES, k=1)[0]
                prod = PRODUCT_DICT[pid]
                qty = random.choices([1, 2, 3], weights=[70, 25, 5], k=1)[0]
                rows.append({
                    "transaction_id":   txn_id,
                    "transaction_date": datetime.datetime.combine(current, datetime.datetime.min.time()),
                    "transaction_time": random_time(),
                    "transaction_qty":  qty,
                    "store_id":         store_id,
                    "store_location":   store_location,
                    "product_id":       prod[0],
                    "unit_price":       prod[1],
                    "product_category": prod[2],
                    "product_type":     prod[3],
                    "product_detail":   prod[4],
                })
                txn_id += 1

        current += datetime.timedelta(days=1)

    return rows

# ── Anomaly Injectors ─────────────────────────────────────────────────────────

def inject_anomaly_1_hk_equipment_failure(rows: list[dict]) -> list[dict]:
    """
    ANOMALY 1: Hell's Kitchen Equipment Failure
    Aug 11–17, 2023: HK revenue drops 58%. Remove ~58% of HK transactions.
    """
    anomaly_start = datetime.date(2023, 8, 11)
    anomaly_end   = datetime.date(2023, 8, 17)
    kept = []
    removed = 0
    for r in rows:
        d = r["transaction_date"].date() if hasattr(r["transaction_date"], "date") else r["transaction_date"]
        if r["store_id"] == 8 and anomaly_start <= d <= anomaly_end:
            if random.random() < 0.58:   # drop 58%
                removed += 1
                continue
        kept.append(r)
    print(f"  [Anomaly 1] HK Equipment Failure: removed {removed} transactions (Aug 11-17)")
    return kept

def inject_anomaly_2_lm_power_outage(rows: list[dict]) -> list[dict]:
    """
    ANOMALY 2: Lower Manhattan Power Outage
    Oct 14–16, 2023: LM has ZERO transactions.
    Oct 17–20: LM has +25% compensatory spike.
    """
    outage_start  = datetime.date(2023, 10, 14)
    outage_end    = datetime.date(2023, 10, 16)
    rebound_start = datetime.date(2023, 10, 17)
    rebound_end   = datetime.date(2023, 10, 20)

    # Remove outage rows
    kept = []
    removed = 0
    for r in rows:
        d = r["transaction_date"].date() if hasattr(r["transaction_date"], "date") else r["transaction_date"]
        if r["store_id"] == 5 and outage_start <= d <= outage_end:
            removed += 1
            continue
        kept.append(r)
    print(f"  [Anomaly 2] LM Power Outage: removed {removed} transactions (Oct 14-16)")

    # Add rebound rows (25% extra for LM Oct 17-20)
    # Find existing LM rows in rebound period and duplicate 25% of them
    rebound_rows = [r for r in kept
                    if r["store_id"] == 5
                    and rebound_start <= (r["transaction_date"].date() if hasattr(r["transaction_date"], "date") else r["transaction_date"]) <= rebound_end]
    extra_count = int(len(rebound_rows) * 0.25)
    next_id = max(r["transaction_id"] for r in kept) + 1
    extra_rows = []
    for r in random.sample(rebound_rows, min(extra_count, len(rebound_rows))):
        new_r = r.copy()
        new_r["transaction_id"] = next_id
        new_r["transaction_time"] = random_time()
        extra_rows.append(new_r)
        next_id += 1
    print(f"  [Anomaly 2] LM Rebound: added {len(extra_rows)} extra transactions (Oct 17-20)")
    return kept + extra_rows

def inject_anomaly_3_coffee_bean_price_hike(rows: list[dict]) -> list[dict]:
    """
    ANOMALY 3: Coffee Bean Price Hike
    From Sep 1, 2023: unit_price for Coffee beans +35%.
    transaction_qty for Coffee beans -28% (remove 28% of bean transactions).
    """
    hike_start = datetime.date(2023, 9, 1)
    kept = []
    removed = 0
    for r in rows:
        d = r["transaction_date"].date() if hasattr(r["transaction_date"], "date") else r["transaction_date"]
        if r["product_category"] == "Coffee beans" and d >= hike_start:
            # Price hike
            r = r.copy()
            r["unit_price"] = round(r["unit_price"] * 1.35, 2)
            # Volume drop: remove 28%
            if random.random() < 0.28:
                removed += 1
                continue
        kept.append(r)
    print(f"  [Anomaly 3] Coffee Bean Price Hike: removed {removed} bean transactions + raised prices (Sep 1+)")
    return kept

def inject_anomaly_4_bakery_bulk_orders(rows: list[dict], start_txn_id: int) -> tuple[list[dict], int]:
    """
    ANOMALY 4: Bakery Midnight Bulk Orders
    28 occurrences Jul–Aug 2023, Astoria store only, qty 18–30, time 22:00–05:00.
    """
    bulk_rows = []
    txn_id = start_txn_id
    bakery_products = [p for p in PRODUCTS if p[2] == "Bakery"]
    target_dates = []

    # Generate 28 random dates in Jul-Aug 2023
    jul_aug_dates = [datetime.date(2023, 7, 1) + datetime.timedelta(days=i) for i in range(62)]
    target_dates = random.sample(jul_aug_dates, 28)

    for d in target_dates:
        prod = random.choice(bakery_products)
        qty = random.randint(18, 30)
        hour = random.choice([22, 23, 0, 1, 2, 3, 4])
        dt = datetime.datetime.combine(d, datetime.datetime.min.time())
        bulk_rows.append({
            "transaction_id":   txn_id,
            "transaction_date": dt,
            "transaction_time": datetime.time(hour, random.randint(0,59), random.randint(0,59)),
            "transaction_qty":  qty,
            "store_id":         3,    # Astoria
            "store_location":   "Astoria",
            "product_id":       prod[0],
            "unit_price":       prod[1],
            "product_category": prod[2],
            "product_type":     prod[3],
            "product_detail":   prod[4],
        })
        txn_id += 1

    print(f"  [Anomaly 4] Bakery Bulk Orders: injected {len(bulk_rows)} late-night bulk transactions (Jul-Aug)")
    return rows + bulk_rows, txn_id

def inject_anomaly_5_holiday_gift_surge(rows: list[dict]) -> list[dict]:
    """
    ANOMALY 5: November Gift Season Surge
    Nov 18–25, 2023: Packaged Chocolate + Coffee beans qty * 2.85x for all stores.
    (Achieved by duplicating existing rows in that category/period.)
    """
    surge_start = datetime.date(2023, 11, 18)
    surge_end   = datetime.date(2023, 11, 25)
    surge_cats  = {"Packaged Chocolate", "Coffee beans"}

    surge_candidates = [r for r in rows
                        if r["product_category"] in surge_cats
                        and surge_start <= (r["transaction_date"].date() if hasattr(r["transaction_date"], "date") else r["transaction_date"]) <= surge_end]

    extra_count = int(len(surge_candidates) * 1.85)   # 2.85x total = original + 1.85x extra
    next_id = max(r["transaction_id"] for r in rows) + 1
    extra_rows = []
    for r in random.choices(surge_candidates, k=extra_count):
        new_r = r.copy()
        new_r["transaction_id"] = next_id
        new_r["transaction_time"] = random_time()
        new_r["transaction_qty"] = random.randint(1, 3)
        extra_rows.append(new_r)
        next_id += 1

    print(f"  [Anomaly 5] Holiday Gift Surge: added {len(extra_rows)} extra Packaged Choc/Coffee Beans txns (Nov 18-25)")
    return rows + extra_rows

# ── Database writer ───────────────────────────────────────────────────────────
def write_to_db(original_df: pd.DataFrame, synthetic_rows: list[dict], db_path: str):
    print(f"\nWriting to {db_path} ...")

    # Convert synthetic rows to DataFrame
    synth_df = pd.DataFrame(synthetic_rows)

    # Normalize date columns in original_df
    original_df["transaction_date"] = pd.to_datetime(original_df["transaction_date"])

    # Normalize transaction_time: convert time objects to string HH:MM:SS
    def time_to_str(t):
        if isinstance(t, datetime.time):
            return t.strftime("%H:%M:%S")
        if isinstance(t, str):
            return t
        return str(t) if t else "00:00:00"

    original_df["transaction_time"] = original_df["transaction_time"].apply(time_to_str)
    synth_df["transaction_time"]    = synth_df["transaction_time"].apply(time_to_str)

    # Combine
    combined = pd.concat([original_df, synth_df], ignore_index=True)
    combined["transaction_date"] = pd.to_datetime(combined["transaction_date"]).dt.strftime("%Y-%m-%d")

    # Sort by date then id
    combined = combined.sort_values(["transaction_date", "transaction_id"]).reset_index(drop=True)

    print(f"  Total rows: {len(combined):,}")

    # Write to SQLite
    conn = sqlite3.connect(db_path)
    combined.to_sql("transactions", conn, if_exists="replace", index=False)

    # Create performance indexes
    conn.execute("CREATE INDEX IF NOT EXISTS idx_date     ON transactions(transaction_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_store    ON transactions(store_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_category ON transactions(product_category)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_product  ON transactions(product_id)")
    conn.commit()

    # Verify
    row_count = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    date_range = conn.execute("SELECT MIN(transaction_date), MAX(transaction_date) FROM transactions").fetchone()
    stores = conn.execute("SELECT DISTINCT store_location FROM transactions ORDER BY 1").fetchall()
    monthly = conn.execute("""
        SELECT strftime('%Y-%m', transaction_date) as month,
               ROUND(SUM(unit_price * transaction_qty), 0) as revenue
        FROM transactions
        GROUP BY month ORDER BY month
    """).fetchall()
    conn.close()

    print("\n[OK] Database written successfully!")
    print(f"   Rows:       {row_count:,}")
    print(f"   Date range: {date_range[0]} to {date_range[1]}")
    print(f"   Stores:     {[s[0] for s in stores]}")
    print("\n   Monthly Revenue:")
    for month, rev in monthly:
        print(f"     {month}: USD {rev:,.0f}")

# ── Entrypoint ────────────────────────────────────────────────────────────────
def main():
    print("=" * 60)
    print("Ledger Sleuth - Data Ingestion & Augmentation")
    print("=" * 60)

    # 1. Load original data
    print(f"\n[1/5] Loading original dataset from:\n  {XLSX_PATH}")
    if not os.path.exists(XLSX_PATH):
        sys.exit(f"ERROR: Dataset not found at {XLSX_PATH}")
    original_df = pd.read_excel(XLSX_PATH, engine="openpyxl")
    print(f"  Loaded {len(original_df):,} rows (Jan–Jun 2023)")

    # 2. Generate synthetic Jul–Dec 2023 transactions
    print("\n[2/5] Generating synthetic Jul–Dec 2023 transactions ...")
    start_date  = datetime.date(2023, 7, 1)
    end_date    = datetime.date(2023, 12, 31)
    start_txn_id = int(original_df["transaction_id"].max()) + 1
    synthetic_rows = generate_synthetic_rows(start_date, end_date, start_txn_id)
    print(f"  Generated {len(synthetic_rows):,} synthetic transactions")

    # Update start_txn_id for anomalies that add rows
    next_txn_id = max(r["transaction_id"] for r in synthetic_rows) + 1

    # 3. Inject anomalies
    print("\n[3/5] Injecting anomalies ...")
    synthetic_rows = inject_anomaly_1_hk_equipment_failure(synthetic_rows)
    synthetic_rows = inject_anomaly_2_lm_power_outage(synthetic_rows)
    synthetic_rows = inject_anomaly_3_coffee_bean_price_hike(synthetic_rows)
    synthetic_rows, next_txn_id = inject_anomaly_4_bakery_bulk_orders(synthetic_rows, next_txn_id)
    synthetic_rows = inject_anomaly_5_holiday_gift_surge(synthetic_rows)
    print(f"  Final synthetic row count: {len(synthetic_rows):,}")

    # 4. Ensure data directory exists
    print("\n[4/5] Preparing output directory ...")
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
        print(f"  Removed existing {DB_PATH}")

    # 5. Write to SQLite
    print("\n[5/5] Writing to SQLite database ...")
    write_to_db(original_df, synthetic_rows, DB_PATH)

if __name__ == "__main__":
    main()
