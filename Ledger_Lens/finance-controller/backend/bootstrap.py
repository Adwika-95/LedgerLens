"""Container entrypoint: seed + reconcile on first start, then serve the API.

Kept in Python (not a shell script) so it behaves the same on Windows checkouts
with CRLF line endings.
"""
import os

import uvicorn

from backend.database.db import DB_PATH
from backend.database.seed import seed_database
from backend.reconciliation.engine import run_reconciliation_batch


def main():
    if not os.path.exists(DB_PATH):
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        seed_database()
        run_reconciliation_batch()
    uvicorn.run("backend.main:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()
