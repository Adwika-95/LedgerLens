# LedgerLens: payment reconciliation with a natural-language ledger

[![CI](https://github.com/Adwika-95/LedgerLens/actions/workflows/ci.yml/badge.svg)](https://github.com/Adwika-95/LedgerLens/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue) ![FastAPI](https://img.shields.io/badge/FastAPI-009688) ![React](https://img.shields.io/badge/React-Vite-61dafb) ![Docker](https://img.shields.io/badge/docker-compose-2496ed)

Every online payment leaves three records that should agree: the merchant's **order**, the **payment gateway's
capture**, and the **bank settlement**. When they don't (a settlement that never arrived, a reused UTR, an amount
that is short after fees), someone on a finance team finds out by comparing spreadsheets by hand.

LedgerLens reconciles all three automatically, labels every mismatch with a reason, and lets you ask the
ledger questions in plain English. Built for the Razorpay AI Builder Internship (Track 4: AI Finance Controller).

## Highlights

- **Deterministic reconciliation engine** that checks each order against the gateway ledger and then the bank statement, and assigns one of six statuses with a human-readable reason.
- **Measured accuracy, not asserted.** Faults are injected on purpose and written to a ground-truth file, and `eval.py` scores the engine's precision and recall against it.
- **Safe natural-language queries.** Gemini writes the SQL; every statement is parsed into an AST and must be a single `SELECT` over an allow-listed table before it runs.
- **Scales to a Kaggle-sized dataset.** A loader builds the ledger from the 250,000-row *UPI Transactions 2024* dataset (see [Datasets](#datasets)).
- **Engineered like a service:** pytest suite, ruff, Docker Compose, and a GitHub Actions pipeline that lints, tests, builds the images and smoke-tests the running stack on every push.

## Results

Built-in demo dataset (`python -m backend.database.seed`, seed 42):

| Metric | Value |
|---|---|
| Orders / gateway rows / bank rows | 100 / 98 / 93 |
| Injected anomalies (5 categories) | 11 |
| Automated match rate | 89% |
| Precision / recall vs. injected faults | 100% / 100% |

These are scored against *synthetic, injected* faults. They show that the engine finds the failure modes it was
designed for. They are not a claim about accuracy on real merchant data.

## Architecture

```mermaid
flowchart LR
    A[Merchant orders] --> E
    B[Gateway ledger] --> E
    C[Bank statement] --> E
    E["Reconciliation engine<br/>order, then gateway, then bank"] --> R[(reconciliation_results)]
    R --> API[FastAPI]
    API --> UI[React dashboard]
    Q[Question in plain English] --> G["Gemini: question to SQL"]
    G --> V{"SQL validator<br/>AST + table allow-list"}
    V -- "single safe SELECT" --> R
    V -- "rejected" --> X["HTTP 400 with reason"]
```

### How an order is classified

| Status | Meaning |
|---|---|
| `MATCHED` | Gateway captured it, the bank settled it exactly once, and the amount equals gross minus fee minus GST |
| `MISSING_FROM_GATEWAY` | No gateway record for the order |
| `STATUS_MISMATCH` | Gateway record exists but its status is not `CAPTURED` (failed, pending, refunded) |
| `MISSING_FROM_BANK` | Captured, but no bank entry for its UTR |
| `DUPLICATE_UTR` | More than one bank entry for the same UTR |
| `AMOUNT_MISMATCH` | Bank amount differs from the expected settlement by more than ₹0.01 |

## Datasets

**Built-in demo (default).** `seed.py` generates 100 orders with 11 deliberately broken records. It is deterministic,
so CI and the tests run on identical data every time.

**Kaggle UPI dataset (scale run).** [UPI Transactions 2024](https://www.kaggle.com/datasets/skullagos5246/upi-transactions-2024-dataset)
is a 250,000-row synthetic UPI dataset (amount in INR, timestamp, merchant category, status, and more). The loader:

- samples successful transactions with a fixed seed and uses their **real amount distribution, dates and merchant categories** as the merchant orders;
- **simulates** the gateway and bank sides (2% fee, 18% GST on the fee, T+2 settlement) and injects faults at about 3% of orders.

The simulation is deliberate: no public dataset contains matched order, gateway and bank records for the same
payments, so the engine is scored on faults whose ground truth is known exactly.

## Quick start

**Docker** (API on :8000, dashboard on :8080):

```bash
cd finance-controller
docker compose up --build
```

**Local:**

```bash
cd finance-controller
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp backend/.env.example backend/.env                  # add GEMINI_API_KEY (only needed for "Ask the ledger")
python -m backend.database.seed                       # builds the demo database + ground truth
python -m backend.reconciliation.engine               # runs the first reconciliation batch
python -m backend.reconciliation.eval                 # precision / recall against the injected faults
uvicorn backend.main:app --reload --port 8000
```

```bash
cd finance-controller/frontend && npm install && npm run dev     # http://localhost:5173
```

**Kaggle-scale run:** download `upi_transactions_2024.csv` into `finance-controller/data/` (see `data/README.md`), then:

```bash
python -m backend.database.ingest_kaggle --csv data/upi_transactions_2024.csv --limit 5000
python -m backend.reconciliation.engine
python -m backend.reconciliation.eval
```

With a Kaggle-scale ledger you can ask questions such as *"Which merchant category has the most unsettled payments?"*
or *"Show amount mismatches above ₹500."*

## API

| Method | Route | Purpose |
|---|---|---|
| `POST` | `/api/reconciliation/run` | Run a fresh reconciliation batch and return its metrics |
| `GET` | `/api/reconciliation/summary` | Totals, match rate, per-status breakdown |
| `GET` | `/api/reconciliation/exceptions` | Every unmatched order with its reason |
| `POST` | `/api/chat` | Natural-language question, returns SQL, rows and a plain-English explanation (400 if the SQL is rejected) |
| `GET` | `/api/health` | Liveness probe |

Interactive docs are served at `/docs`.

## Engineering notes

- **Rules engine for the books, LLM for the questions.** Reconciliation is deterministic bookkeeping, so it is plain code that is reproducible and auditable. Gemini is used only where language varies: turning a question into SQL and explaining the result.
- **SQL safety in layers.** Each statement is parsed with `sqlglot`, must be a single `SELECT`, may reference only `reconciliation_results` (plus its own CTEs), and still passes a conservative keyword deny-list. Tests cover statement chaining, DDL/DML, `PRAGMA`/`ATTACH` and out-of-schema tables. The deny-list is deliberately blunt, so a harmless query containing a word like `update` inside a string literal is also rejected.
- **Testable without an API key.** The Gemini client is created lazily, and the NL pipeline is tested with the model mocked. Tests use a throwaway database and never touch real data.
- **Indexed lookups.** The engine does a gateway lookup by order and a bank lookup by UTR for every order, so both columns are indexed.
- **Configuration through environment variables:** database path, CORS origins, API base URL and Gemini key, so the same code runs locally, in tests and in Docker.

## Project layout

```
finance-controller/
  backend/
    database/    schema, demo seed, Kaggle loader
    reconciliation/   engine + accuracy evaluation
    agent/       schema prompt, SQL validator, NL-to-SQL pipeline
    main.py      FastAPI routes
  frontend/      React + Vite + Tailwind dashboard
  tests/         pytest: engine, validator, API, loader, NL2SQL pipeline
  docker-compose.yml
.github/workflows/ci.yml
```

## Testing and CI

```bash
cd finance-controller
pytest --cov=backend
ruff check .
```

CI (`.github/workflows/ci.yml`) runs ruff, the tests with coverage and the accuracy score; builds the frontend;
then builds both Docker images, starts the stack and smoke-tests the live API.

## Limitations and next steps

- Reconciles against the first gateway row per order, so retried payments are not modelled yet.
- One fixed schema; no upload of a merchant's own ledger format.
- No authentication on the API, so this is a portfolio project and not something to point at a real merchant database as-is.
- The "explain" step sends at most 25 rows to Gemini per question; larger results would need summarisation.
- INR only; no multi-currency settlement.
