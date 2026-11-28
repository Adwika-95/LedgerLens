import os
import sqlite3
from contextlib import closing

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.agent.nl2sql import process_finance_query
from backend.database.db import DB_PATH
from backend.reconciliation.engine import run_reconciliation_batch

app = FastAPI(title="AI Finance Controller API")

# Comma-separated list, e.g. CORS_ORIGINS="http://localhost:8080,http://localhost:5173"
_DEFAULT_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"
ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("CORS_ORIGINS", _DEFAULT_ORIGINS).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)


@app.get("/api/health")
def health():
    """Liveness probe used by Docker Compose and CI."""
    return {"status": "ok"}


@app.post("/api/reconciliation/run")
def trigger_reconciliation():
    """Runs a fresh reconciliation batch over the current merchant_orders /
    gateway_ledgers / bank_statements tables."""
    try:
        return run_reconciliation_batch()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/reconciliation/summary")
def get_summary():
    try:
        with closing(get_db_connection()) as conn:
            cur = conn.cursor()

            cur.execute("SELECT COUNT(*) as total FROM reconciliation_results")
            total = cur.fetchone()["total"]

            cur.execute("SELECT COUNT(*) as matched FROM reconciliation_results WHERE reconciliation_status = 'MATCHED'")
            matched = cur.fetchone()["matched"]

            cur.execute("""
                SELECT reconciliation_status, COUNT(*) as count
                FROM reconciliation_results
                WHERE reconciliation_status != 'MATCHED'
                GROUP BY reconciliation_status
            """)
            breakdown = [dict(row) for row in cur.fetchall()]

            cur.execute("SELECT MAX(processed_at) as last_run FROM reconciliation_results")
            last_run_row = cur.fetchone()
            last_run = last_run_row["last_run"] if last_run_row else None

        exceptions = total - matched
        match_rate = round((matched / total) * 100, 2) if total > 0 else 0

        return {
            "total_transactions": total,
            "matched": matched,
            "exceptions": exceptions,
            "match_rate": match_rate,
            "breakdown": breakdown,
            "last_run": last_run,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/reconciliation/exceptions")
def get_exceptions():
    try:
        with closing(get_db_connection()) as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT order_id, utr, expected_settlement, actual_bank_amount,
                       discrepancy, reconciliation_status, exception_reason
                FROM reconciliation_results
                WHERE reconciliation_status != 'MATCHED'
                ORDER BY order_id
            """)
            return {"exceptions": [dict(row) for row in cur.fetchall()]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/chat")
def chat(request: ChatRequest):
    """NL question -> validated SQL -> rows + explanation.

    Rejected/invalid queries come back as HTTP 400 with {"error", "sql"} in
    `detail`, which is the shape the React client reads.
    """
    try:
        result = process_finance_query(request.question)
        if result.get("error"):
            raise HTTPException(status_code=400, detail=result)
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail={"error": str(e)})
