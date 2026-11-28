# AI Finance Controller

[![CI](https://github.com/Adwika-95/LedgerLens/actions/workflows/ci.yml/badge.svg)](https://github.com/Adwika-95/LedgerLens/actions/workflows/ci.yml)

Built for Razorpay AI Builder Internship — Track 4 (AI Finance Controller).

A merchant reconciliation ledger: it closes the loop between an internal order,
what the payment gateway captured, and what actually landed in the bank
account — flags every mismatch, and lets you ask the ledger questions in
plain English.

## Why this exists (the finance-ops problem)

A merchant's order, its gateway capture, and its bank settlement are three
separate records that should agree and often don't: a payment never reaches
the bank, a UTR gets reused, a settlement is short by a few hundred rupees
after fees. Someone on a finance team currently checks this by hand across
three spreadsheets. This closes that loop automatically and tells you exactly
which records it *couldn't* resolve, instead of a dashboard that only shows
the good news.

## Architecture

```
backend/
  database/
    db.py        — schema + connection
    seed.py       — 100 synthetic B2B orders with 11 deliberately injected
                    anomalies, and the ground truth for scoring them
  reconciliation/
    engine.py     — the actual matching logic (order → gateway → bank)
    eval.py        — scores the engine against the injected ground truth
  agent/
    rules.py      — schema description, financial formulas, ops vocabulary
    validator.py  — AST-based SQL safety check + table allow-list (see "safety" below)
    nl2sql.py     — NL question -> SQL -> execute -> plain-English answer
  main.py         — FastAPI routes (incl. /api/health)
  bootstrap.py    — container entrypoint: seed + reconcile on first start, then serve
tests/            — pytest suite: validator, engine, eval, API, NL2SQL pipeline (Gemini mocked)
Dockerfile(s) + docker-compose.yml — one-command run of API + dashboard
../.github/workflows/ci.yml — lint, tests, accuracy check, frontend build, Docker smoke test

frontend/
  src/App.jsx + components/ — the dashboard
```

## Running it

**Backend** — run every command below from the repo root (not from inside `backend/`),
because the modules import each other as `backend.database.db` etc.
```bash
cd finance-controller
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r backend/requirements.txt
cp backend/.env.example backend/.env   # add your GEMINI_API_KEY
python -m backend.database.seed          # builds finance_controller.db + ground_truth.json
python -m backend.reconciliation.engine  # runs the first reconciliation batch
uvicorn backend.main:app --reload --port 8000
```

**Frontend**
```bash
cd frontend
npm install
npm run dev
```

**Everything in Docker** (API on :8000, dashboard on :8080; the SQLite file lives in a named volume)
```bash
cd finance-controller
docker compose up --build
```
`GEMINI_API_KEY` is only needed for the "Ask the ledger" box; compose reads it from
`finance-controller/.env`. Never commit this file.

**Tests and lint**
```bash
cd finance-controller
pip install -r requirements-dev.txt
pytest --cov=backend      # tests use a throwaway DB and never call Gemini
ruff check .
```

**CI** (`.github/workflows/ci.yml`) runs on every push and pull request: ruff, the pytest suite
with coverage, the reconciliation accuracy score, the frontend production build, then it builds
both Docker images, starts the stack and smoke-tests the live API.

**Score the engine's accuracy**:
```bash
python -m backend.reconciliation.eval
```
- The "explain" pass sends up to 25 rows to Gemini per question — fine for a
  demo, would need pagination/summarization for large result sets.
- Currency is INR-only; no multi-currency settlement logic.
