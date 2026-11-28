FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LEDGERLENS_DB_PATH=/data/finance_controller.db \
    LEDGERLENS_GROUND_TRUTH_PATH=/data/ground_truth.json

WORKDIR /app

# Dependencies first so this layer is cached until requirements.txt changes.
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend backend

# Run as a non-root user; /data holds the SQLite file (mounted as a volume in compose).
RUN useradd --create-home app && mkdir -p /data && chown app /data
USER app

EXPOSE 8000

# Seeds + reconciles on first start, then serves the API.
CMD ["python", "-m", "backend.bootstrap"]
