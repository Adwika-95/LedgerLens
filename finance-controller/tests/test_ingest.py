import csv
import json
import random

import pytest

from backend.database.db import GROUND_TRUTH_PATH, get_connection
from backend.database.ingest_kaggle import IngestError, ingest, resolve_columns
from backend.reconciliation.engine import run_reconciliation_batch
from backend.reconciliation.eval import evaluate

# Header names copied from the Kaggle dataset's naming style: spaces, brackets, mixed case.
KAGGLE_HEADER = ["transaction id", "timestamp", "transaction type", "merchant_category", "amount (INR)",
                 "transaction_status", "sender_bank", "fraud_flag"]


def write_csv(path, n=600, failed_every=10, seed=1):
    rng = random.Random(seed)
    cats = ["Grocery", "Fuel", "Food", "Entertainment", "Shopping"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(KAGGLE_HEADER)
        for i in range(1, n + 1):
            status = "FAILED" if i % failed_every == 0 else "SUCCESS"
            w.writerow([f"TXN{i:010d}", f"2024-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d} 10:15:00",
                        "P2M", rng.choice(cats), round(rng.uniform(10, 9000), 2), status, "SBI", 0])
    return str(path)


def test_resolves_kaggle_style_headers():
    cols = resolve_columns(KAGGLE_HEADER)
    assert cols["amount"] == "amount (INR)"
    assert cols["timestamp"] == "timestamp"
    assert cols["txn_id"] == "transaction id"
    assert cols["category"] == "merchant_category"
    assert cols["status"] == "transaction_status"


def test_ingest_samples_only_successful_rows_up_to_the_limit(tmp_path):
    summary = ingest(write_csv(tmp_path / "upi.csv", n=600), limit=300, seed=7)
    assert summary["rows_read"] == 600
    assert summary["non_success_skipped"] == 60          # every 10th row is FAILED
    assert summary["orders"] == 300
    conn = get_connection()
    (n_orders,) = conn.execute("SELECT COUNT(*) FROM merchant_orders").fetchone()
    cats = {r[0] for r in conn.execute("SELECT DISTINCT product FROM merchant_orders")}
    conn.close()
    assert n_orders == 300
    assert cats <= {"Grocery", "Fuel", "Food", "Entertainment", "Shopping"}


def test_limit_larger_than_the_data_uses_every_usable_row(tmp_path):
    summary = ingest(write_csv(tmp_path / "upi.csv", n=100), limit=5000)
    assert summary["orders"] == 90


def test_engine_scores_perfectly_against_the_injected_faults(tmp_path):
    ingest(write_csv(tmp_path / "upi.csv", n=4000), limit=3000, seed=42)
    run_reconciliation_batch()
    result = evaluate()
    with open(GROUND_TRUTH_PATH) as f:
        injected = len(json.load(f))
    assert injected > 30                                  # a realistic number of faults was injected
    assert result["injected"] == injected
    assert result["recall_pct"] == 100.0
    assert result["precision_pct"] == 100.0
    assert result["wrong_reason"] == 0


def test_same_seed_gives_identical_faults_and_different_seed_does_not(tmp_path):
    src = write_csv(tmp_path / "upi.csv", n=2000)
    ingest(src, limit=1500, seed=5)
    first = open(GROUND_TRUTH_PATH).read()
    ingest(src, limit=1500, seed=5)
    assert open(GROUND_TRUTH_PATH).read() == first
    ingest(src, limit=1500, seed=6)
    assert open(GROUND_TRUTH_PATH).read() != first


def test_results_carry_product_and_date_for_analytics(tmp_path):
    ingest(write_csv(tmp_path / "upi.csv", n=300), limit=200)
    run_reconciliation_batch()
    conn = get_connection()
    row = conn.execute("SELECT product, order_date FROM reconciliation_results LIMIT 1").fetchone()
    conn.close()
    assert row["product"] and len(row["order_date"]) == 10


def test_missing_required_column_gives_a_helpful_error(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("foo,bar\n1,2\n")
    with pytest.raises(IngestError, match="Columns in this CSV: foo, bar"):
        ingest(str(bad))


def test_file_not_found_explains_where_to_get_the_dataset(tmp_path):
    with pytest.raises(IngestError, match="Kaggle"):
        ingest(str(tmp_path / "nope.csv"))


def test_csv_with_no_successful_rows_reports_the_statuses_it_saw(tmp_path):
    p = tmp_path / "all_failed.csv"
    p.write_text("timestamp,amount (INR),transaction_status\n2024-01-01 10:00:00,100,FAILED\n")
    with pytest.raises(IngestError, match="failed"):
        ingest(str(p))
