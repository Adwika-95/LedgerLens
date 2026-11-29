from backend.database.db import get_connection, init_db
from backend.reconciliation.engine import run_reconciliation_batch


def test_seeded_batch_counts(reconciled_db):
    m = reconciled_db
    assert m["total_processed"] == 100
    assert m["matched"] == 89
    assert m["exceptions"] == 11
    assert m["match_rate_percentage"] == 89.0


def test_each_exception_category_is_counted(reconciled_db):
    m = reconciled_db
    assert m["missing_from_gateway"] == 2
    assert m["missing_from_bank"] == 3
    assert m["amount_mismatch"] == 2
    assert m["duplicate_utr"] == 2  # the original order AND the order that reused its UTR
    assert m["status_mismatch"] == 2
    assert (
        m["missing_from_gateway"] + m["missing_from_bank"] + m["amount_mismatch"]
        + m["duplicate_utr"] + m["status_mismatch"] == m["exceptions"]
    )


def test_amount_mismatch_reports_the_shortfall(reconciled_db):
    conn = get_connection()
    row = conn.execute(
        "SELECT reconciliation_status, discrepancy FROM reconciliation_results WHERE order_id = 'ORD_0053'"
    ).fetchone()
    conn.close()
    assert row["reconciliation_status"] == "AMOUNT_MISMATCH"
    assert row["discrepancy"] == 182.00


def test_rerunning_a_batch_does_not_duplicate_results(reconciled_db):
    first = run_reconciliation_batch()
    second = run_reconciliation_batch()
    assert first["exceptions"] == second["exceptions"] == 11
    conn = get_connection()
    (count,) = conn.execute("SELECT COUNT(*) FROM reconciliation_results").fetchone()
    conn.close()
    assert count == 100


# ---- hand-built edge cases (tiny databases, no seed) ----------------------

def _insert_order(conn, order_id="ORD_X", amount=1000.0):
    conn.execute("INSERT INTO merchant_orders VALUES (?,?,?,?,?,?,?)",
                 (order_id, "2026-08-01", "CUST_1", "Test", amount, "INR", "PAID"))


def _insert_gateway(conn, order_id="ORD_X", utr="UTR_X", net=950.0, status="CAPTURED"):
    conn.execute("INSERT INTO gateway_ledgers VALUES (?,?,?,?,?,?,?,?,?)",
                 (f"PAY_{order_id}", order_id, utr, "2026-08-01", 1000.0, 40.0, 10.0, net, status))


def _insert_bank(conn, utr="UTR_X", amount=950.0, tx_id="BANK_1"):
    conn.execute("INSERT INTO bank_statements VALUES (?,?,?,?,?,?)",
                 (tx_id, utr, "2026-08-03", amount, "REF", "CREDITED"))


def _status_of(order_id="ORD_X"):
    conn = get_connection()
    row = conn.execute(
        "SELECT reconciliation_status FROM reconciliation_results WHERE order_id = ?", (order_id,)
    ).fetchone()
    conn.close()
    return row["reconciliation_status"]


def _run_with(setup):
    init_db()
    conn = get_connection()
    setup(conn)
    conn.commit()
    conn.close()
    return run_reconciliation_batch()


def test_empty_database_has_zero_match_rate_and_no_crash():
    m = _run_with(lambda conn: None)
    assert m["total_processed"] == 0
    assert m["match_rate_percentage"] == 0


def test_sub_paisa_difference_still_matches():
    def setup(conn):
        _insert_order(conn); _insert_gateway(conn, net=950.0); _insert_bank(conn, amount=949.995)
    _run_with(setup)
    assert _status_of() == "MATCHED"


def test_one_rupee_shortfall_is_flagged():
    def setup(conn):
        _insert_order(conn); _insert_gateway(conn, net=950.0); _insert_bank(conn, amount=949.0)
    _run_with(setup)
    assert _status_of() == "AMOUNT_MISMATCH"


def test_non_captured_gateway_payment_is_a_status_mismatch():
    def setup(conn):
        _insert_order(conn); _insert_gateway(conn, status="REFUNDED")
    _run_with(setup)
    assert _status_of() == "STATUS_MISMATCH"


def test_two_bank_rows_for_one_utr_is_a_duplicate():
    def setup(conn):
        _insert_order(conn); _insert_gateway(conn)
        _insert_bank(conn, tx_id="BANK_1"); _insert_bank(conn, tx_id="BANK_2")
    _run_with(setup)
    assert _status_of() == "DUPLICATE_UTR"
