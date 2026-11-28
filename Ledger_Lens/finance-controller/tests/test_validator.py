import pytest

from backend.agent.validator import UnsafeQueryError, validate_sql


def test_accepts_plain_select():
    sql = validate_sql("SELECT order_id FROM reconciliation_results WHERE reconciliation_status = 'MATCHED'")
    assert sql.upper().startswith("SELECT")


def test_strips_markdown_fences_and_trailing_semicolon():
    sql = validate_sql("```sql\nSELECT COUNT(*) FROM reconciliation_results;\n```")
    assert ";" not in sql
    assert "reconciliation_results" in sql


def test_accepts_cte_over_allowed_table():
    sql = "WITH bad AS (SELECT * FROM reconciliation_results WHERE discrepancy > 0) SELECT COUNT(*) FROM bad"
    assert validate_sql(sql)


def test_accepts_unsupported_query_sentinel():
    assert validate_sql("SELECT 'UNSUPPORTED_QUERY' AS error;")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1; DROP TABLE reconciliation_results",
        "SELECT * FROM reconciliation_results; DELETE FROM reconciliation_results",
    ],
)
def test_rejects_statement_chaining(sql):
    with pytest.raises(UnsafeQueryError):
        validate_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE reconciliation_results",
        "DELETE FROM reconciliation_results",
        "UPDATE reconciliation_results SET discrepancy = 0",
        "INSERT INTO reconciliation_results (order_id) VALUES ('x')",
        "ALTER TABLE reconciliation_results ADD COLUMN x TEXT",
        "CREATE TABLE t (a INT)",
        "ATTACH DATABASE 'other.db' AS other",
        "PRAGMA table_info(reconciliation_results)",
    ],
)
def test_rejects_write_and_admin_statements(sql):
    with pytest.raises(UnsafeQueryError):
        validate_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM sqlite_master",
        "SELECT * FROM merchant_orders",
        "SELECT * FROM bank_statements",
        "SELECT r.order_id FROM reconciliation_results r JOIN gateway_ledgers g ON g.order_id = r.order_id",
    ],
)
def test_rejects_tables_outside_the_allowed_schema(sql):
    with pytest.raises(UnsafeQueryError, match="outside the allowed schema"):
        validate_sql(sql)


@pytest.mark.parametrize("sql", ["", "   ", ";", "```sql\n```"])
def test_rejects_empty_input(sql):
    with pytest.raises(UnsafeQueryError):
        validate_sql(sql)


def test_rejects_unparseable_sql():
    with pytest.raises(UnsafeQueryError):
        validate_sql("SELECT FROM WHERE")
