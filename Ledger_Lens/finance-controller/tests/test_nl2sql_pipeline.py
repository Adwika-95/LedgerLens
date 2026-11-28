"""The NL -> SQL -> rows pipeline with Gemini faked out, so it is deterministic and key-free."""
import backend.agent.nl2sql as nl2sql


def _fake_gemini(responses):
    """Return a generate_text replacement that yields the given responses in order."""
    queue = list(responses)
    return lambda prompt: queue.pop(0)


def test_valid_question_runs_validated_sql_and_returns_rows(reconciled_db, monkeypatch):
    monkeypatch.setattr(nl2sql, "generate_text", _fake_gemini([
        "```sql\nSELECT COUNT(*) AS n FROM reconciliation_results WHERE reconciliation_status = 'DUPLICATE_UTR';\n```",
        "Two orders share a duplicate UTR.",
    ]))
    result = nl2sql.process_finance_query("How many duplicate UTRs are there?")
    assert "error" not in result
    assert result["rows"] == [{"n": 2}]
    assert result["explanation"] == "Two orders share a duplicate UTR."


def test_destructive_sql_from_the_model_is_never_executed(reconciled_db, monkeypatch):
    monkeypatch.setattr(nl2sql, "generate_text", _fake_gemini(["DROP TABLE reconciliation_results"]))
    result = nl2sql.process_finance_query("please clean up the table")
    assert "error" in result
    # the table (and its 100 rows) must still be there
    follow_up = nl2sql.sqlite3.connect(nl2sql.DB_PATH).execute(
        "SELECT COUNT(*) FROM reconciliation_results").fetchone()[0]
    assert follow_up == 100


def test_query_against_a_disallowed_table_is_rejected(reconciled_db, monkeypatch):
    monkeypatch.setattr(nl2sql, "generate_text", _fake_gemini(["SELECT * FROM bank_statements"]))
    assert "outside the allowed schema" in nl2sql.process_finance_query("show the bank table")["error"]


def test_empty_question_short_circuits_before_calling_gemini(monkeypatch):
    def must_not_be_called(prompt):
        raise AssertionError("Gemini should not be called for an empty question")
    monkeypatch.setattr(nl2sql, "generate_text", must_not_be_called)
    assert nl2sql.process_finance_query("   ") == {"error": "Question cannot be empty."}


def test_missing_api_key_gives_a_clear_error_only_when_gemini_is_needed(monkeypatch):
    import pytest
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(nl2sql, "_client", None)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        nl2sql._get_client()
