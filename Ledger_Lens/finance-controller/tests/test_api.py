import pytest
from fastapi.testclient import TestClient

import backend.main as main

client = TestClient(main.app)


def test_health():
    assert client.get("/api/health").json() == {"status": "ok"}


def test_summary_before_any_batch_is_empty_not_an_error(seeded_db):
    body = client.get("/api/reconciliation/summary").json()
    assert body["total_transactions"] == 0
    assert body["match_rate"] == 0


def test_run_then_summary_and_exceptions(seeded_db):
    run = client.post("/api/reconciliation/run")
    assert run.status_code == 200
    assert run.json()["exceptions"] == 11

    summary = client.get("/api/reconciliation/summary").json()
    assert summary["total_transactions"] == 100
    assert summary["matched"] == 89
    assert summary["exceptions"] == 11
    assert summary["match_rate"] == 89.0
    assert sum(item["count"] for item in summary["breakdown"]) == 11

    exceptions = client.get("/api/reconciliation/exceptions").json()["exceptions"]
    assert len(exceptions) == 11
    assert all(e["reconciliation_status"] != "MATCHED" for e in exceptions)


def test_chat_rejects_empty_and_oversized_questions():
    assert client.post("/api/chat", json={"question": ""}).status_code == 422
    assert client.post("/api/chat", json={"question": "x" * 501}).status_code == 422


def test_chat_returns_400_with_error_detail_when_query_is_rejected(monkeypatch):
    monkeypatch.setattr(main, "process_finance_query",
                        lambda q: {"error": "Only SELECT queries are allowed.", "sql": "DROP TABLE x"})
    res = client.post("/api/chat", json={"question": "drop everything"})
    assert res.status_code == 400
    assert res.json()["detail"]["error"] == "Only SELECT queries are allowed."


def test_chat_passes_through_a_successful_answer(monkeypatch):
    payload = {"sql": "SELECT 1", "columns": ["1"], "rows": [{"1": 1}], "explanation": "ok", "execution_time_ms": 0.1}
    monkeypatch.setattr(main, "process_finance_query", lambda q: payload)
    res = client.post("/api/chat", json={"question": "anything"})
    assert res.status_code == 200
    assert res.json() == payload


def test_unexpected_failure_becomes_a_500_with_error_detail(monkeypatch):
    def boom(q):
        raise RuntimeError("gemini down")
    monkeypatch.setattr(main, "process_finance_query", boom)
    res = client.post("/api/chat", json={"question": "anything"})
    assert res.status_code == 500
    assert res.json()["detail"]["error"] == "gemini down"


@pytest.mark.parametrize("origin,allowed", [("http://localhost:5173", True), ("http://evil.example", False)])
def test_cors_only_allows_configured_origins(origin, allowed):
    res = client.options("/api/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"})
    assert (res.headers.get("access-control-allow-origin") == origin) is allowed
