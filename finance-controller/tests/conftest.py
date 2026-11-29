"""Test setup.

The DB paths are read from the environment when backend.database.db is first
imported, so they must be set here, at conftest import time, before any test
module imports the backend. Tests never touch the real finance_controller.db.
"""
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="ledgerlens-tests-")
os.environ["LEDGERLENS_DB_PATH"] = os.path.join(_TMP, "test.db")
os.environ["LEDGERLENS_GROUND_TRUTH_PATH"] = os.path.join(_TMP, "ground_truth.json")
os.environ.pop("GEMINI_API_KEY", None)  # prove nothing here needs a real key

import pytest  # noqa: E402

from backend.database.seed import seed_database  # noqa: E402
from backend.reconciliation.engine import run_reconciliation_batch  # noqa: E402


@pytest.fixture
def seeded_db():
    """Fresh seeded database (100 orders, 11 injected anomalies), no batch run yet."""
    seed_database()


@pytest.fixture
def reconciled_db(seeded_db):
    """Seeded database after one reconciliation batch; returns the batch metrics."""
    return run_reconciliation_batch()
