"""Build the LedgerLens tables from the Kaggle "UPI Transactions 2024" CSV.

Dataset: https://www.kaggle.com/datasets/skullagos5246/upi-transactions-2024-dataset
(a 250,000-row *synthetic* UPI dataset: transaction id, timestamp, amount (INR),
merchant category, status, bank / state / device fields).

What comes from the dataset and what is simulated
  * merchant_orders   <- a seeded random sample of the CSV's *successful* rows
                         (real amount distribution, dates, merchant categories).
  * gateway_ledgers and bank_statements are SIMULATED from those orders (2% fee +
    18% GST, T+2 settlement) with a small, seeded rate of injected faults.
    No public dataset contains matched order / gateway / bank records, so the
    faults are injected on purpose, and written to ground_truth.json so the
    engine can be scored on precision and recall.

Usage (from finance-controller/):
    python -m backend.database.ingest_kaggle --csv data/upi_transactions_2024.csv --limit 5000
    python -m backend.reconciliation.engine
    python -m backend.reconciliation.eval
"""
import argparse
import csv
import json
import random
import re
import sys
import zlib
from datetime import datetime, timedelta

from backend.database.db import GROUND_TRUTH_PATH, get_connection, init_db
from backend.database.seed import compute_fees

# Header names are normalised (lower-case, non-alphanumerics -> "_") before matching,
# so "amount (INR)" and "Amount_INR" both resolve to "amount_inr".
COLUMN_ALIASES = {
    "amount": ["amount_inr", "amount", "transaction_amount", "amount_in_inr"],
    "timestamp": ["timestamp", "transaction_date", "date", "datetime", "transaction_time"],
    "txn_id": ["transaction_id", "txn_id", "transactionid", "id"],
    "category": ["merchant_category", "category", "merchant_type", "merchant"],
    "status": ["transaction_status", "status", "txn_status"],
}
REQUIRED_COLUMNS = ("amount", "timestamp")
SUCCESS_VALUES = {"success", "successful", "completed", "captured", "approved", "settled"}
DATE_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d-%m-%Y %H:%M:%S",
                "%d-%m-%Y %H:%M", "%d-%m-%Y", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y")

# Probability that any given order is faulty, by fault type. A DUPLICATE_UTR event
# flags two orders: the one that reuses a UTR and the earlier order it collides with.
FAULT_RATES = [
    ("MISSING_FROM_GATEWAY", 0.005),
    ("MISSING_FROM_BANK", 0.008),
    ("AMOUNT_MISMATCH", 0.007),
    ("DUPLICATE_UTR", 0.004),
    ("STATUS_MISMATCH", 0.006),
]
NON_CAPTURED_STATUSES = ["FAILED", "PENDING", "REFUNDED"]


class IngestError(Exception):
    """Raised with a message meant to be shown to the person running the loader."""


def _normalise(header):
    return re.sub(r"[^a-z0-9]+", "_", header.strip().lower()).strip("_")


def resolve_columns(fieldnames):
    """Map our logical fields to the CSV's actual header names."""
    by_normal = {_normalise(name): name for name in fieldnames if name}
    mapping = {}
    for logical, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in by_normal:
                mapping[logical] = by_normal[alias]
                break
    missing = [c for c in REQUIRED_COLUMNS if c not in mapping]
    if missing:
        raise IngestError(
            f"Could not find a column for: {', '.join(missing)}.\n"
            f"Columns in this CSV: {', '.join(fieldnames)}\n"
            f"Add the right header name to COLUMN_ALIASES in ingest_kaggle.py."
        )
    return mapping


def _parse_date(value):
    value = value.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def read_source_rows(csv_path):
    """Return (successful_rows, stats). Each row is (txn_id, date, amount, category)."""
    try:
        f = open(csv_path, newline="", encoding="utf-8-sig")
    except FileNotFoundError:
        raise IngestError(
            f"File not found: {csv_path}\n"
            "Download upi_transactions_2024.csv from Kaggle and put it in finance-controller/data/ "
            "(see data/README.md)."
        )
    with f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise IngestError("The CSV has no header row.")
        cols = resolve_columns(reader.fieldnames)

        total = skipped = non_success = 0
        statuses_seen = set()
        rows = []
        for n, raw in enumerate(reader, start=1):
            total += 1
            if "status" in cols:
                status = (raw.get(cols["status"]) or "").strip().lower()
                statuses_seen.add(status)
                if status not in SUCCESS_VALUES:
                    non_success += 1
                    continue
            try:
                amount = round(float(raw[cols["amount"]]), 2)
            except (TypeError, ValueError):
                skipped += 1
                continue
            when = _parse_date(raw.get(cols["timestamp"]) or "")
            if amount <= 0 or when is None:
                skipped += 1
                continue
            txn_id = (raw.get(cols["txn_id"]) or "").strip() if "txn_id" in cols else ""
            category = (raw.get(cols["category"]) or "").strip() if "category" in cols else ""
            rows.append((txn_id or f"ROW{n}", when.strftime("%Y-%m-%d"), amount, category or "UPI Payment"))

    if not rows:
        hint = f" Status values seen: {sorted(statuses_seen)}." if statuses_seen else ""
        raise IngestError(f"No usable successful rows found in {csv_path}.{hint}")
    stats = {"rows_read": total, "non_success_skipped": non_success, "unparseable_skipped": skipped,
             "usable_rows": len(rows)}
    return rows, stats


def _decide_faults(n, rng):
    """One fault type (or None) per order. Returns (plan, utr_reusers)."""
    plan = [None] * n
    reusers = set()
    for i in range(n):
        roll, acc, kind = rng.random(), 0.0, None
        for fault, rate in FAULT_RATES:
            acc += rate
            if roll < acc:
                kind = fault
                break
        if kind == "DUPLICATE_UTR":
            if i == 0 or plan[i - 1] is not None:
                kind = None  # needs a clean earlier order to collide with
            else:
                plan[i - 1] = "DUPLICATE_UTR"
                reusers.add(i)
        plan[i] = kind
    return plan, reusers


def simulate_settlement(orders, rng):
    """Create gateway + bank rows for the orders, injecting faults. Returns (gateway, bank, truth)."""
    plan, reusers = _decide_faults(len(orders), rng)
    gateway, bank, truth, utrs = [], [], {}, {}

    for i, (order_id, order_date, _cust, _product, amount, _cur, _status) in enumerate(orders):
        kind = plan[i]
        if kind:
            truth[order_id] = kind
        if kind == "MISSING_FROM_GATEWAY":
            continue

        utr = utrs[i - 1] if i in reusers else f"UTR_{order_date[:4]}_{i + 1:06d}"
        utrs[i] = utr
        fee, tax, net = compute_fees(amount)
        gw_status = rng.choice(NON_CAPTURED_STATUSES) if kind == "STATUS_MISMATCH" else "CAPTURED"
        gateway.append((f"PAY_{i + 1:06d}", order_id, utr, order_date, amount, fee, tax, net, gw_status))

        if kind in ("MISSING_FROM_BANK", "STATUS_MISMATCH"):
            continue  # never reached settlement

        bank_amount = net
        if kind == "AMOUNT_MISMATCH":
            bank_amount = round(net - max(1.0, round(amount * rng.uniform(0.01, 0.10), 2)), 2)
        settle = (datetime.strptime(order_date, "%Y-%m-%d") + timedelta(days=2)).strftime("%Y-%m-%d")
        bank.append((f"BANK_{i + 1:06d}", utr, settle, bank_amount, f"REF_SETTLE_{i + 1:06d}", "CREDITED"))
    return gateway, bank, truth


def ingest(csv_path, limit=5000, seed=42):
    if limit <= 0:
        raise IngestError("--limit must be a positive number.")
    rows, stats = read_source_rows(csv_path)
    rng = random.Random(seed)
    chosen = rng.sample(rows, limit) if len(rows) > limit else list(rows)
    chosen.sort(key=lambda r: (r[1], r[0]))

    orders = []
    for i, (txn_id, order_date, amount, category) in enumerate(chosen, start=1):
        customer = f"CUST_{zlib.crc32(txn_id.encode()) % 100000:05d}"
        orders.append((f"ORD_{i:06d}", order_date, customer, category, amount, "INR", "PAID"))

    gateway, bank, truth = simulate_settlement(orders, rng)

    init_db()
    conn = get_connection()
    conn.executemany("INSERT INTO merchant_orders VALUES (?,?,?,?,?,?,?)", orders)
    conn.executemany("INSERT INTO gateway_ledgers VALUES (?,?,?,?,?,?,?,?,?)", gateway)
    conn.executemany("INSERT INTO bank_statements VALUES (?,?,?,?,?,?)", bank)
    conn.commit()
    conn.close()

    with open(GROUND_TRUTH_PATH, "w") as f:
        json.dump(truth, f, indent=2)

    summary = {**stats, "orders": len(orders), "gateway_rows": len(gateway), "bank_rows": len(bank),
               "injected_anomalies": len(truth), "seed": seed}
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description="Load a Kaggle UPI transactions CSV into LedgerLens.")
    parser.add_argument("--csv", required=True, help="path to upi_transactions_2024.csv")
    parser.add_argument("--limit", type=int, default=5000, help="orders to sample (default 5000)")
    parser.add_argument("--seed", type=int, default=42, help="random seed (default 42)")
    args = parser.parse_args(argv)
    try:
        s = ingest(args.csv, args.limit, args.seed)
    except IngestError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print(f"Read {s['rows_read']:,} rows ({s['non_success_skipped']:,} non-successful and "
          f"{s['unparseable_skipped']:,} unusable skipped) -> {s['usable_rows']:,} usable.")
    print(f"Sampled {s['orders']:,} orders (seed {s['seed']}); simulated {s['gateway_rows']:,} gateway "
          f"rows and {s['bank_rows']:,} bank rows with {s['injected_anomalies']} injected anomalies.")
    print(f"Ground truth written to {GROUND_TRUTH_PATH}")
    print("Next: python -m backend.reconciliation.engine && python -m backend.reconciliation.eval")
    return 0


if __name__ == "__main__":
    sys.exit(main())
