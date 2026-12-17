# Single-container read-only cloud demo image for Render / Railway / Fly.io
# Builds the React/TypeScript SPA and serves it together with FastAPI on $PORT.

FROM node:22-slim AS frontend-builder
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --legacy-peer-deps
COPY frontend/ ./
# Same-origin API calls; land directly on the CoinGecko Long-Tail Execution Guard.
ENV VITE_API_URL=""
ENV VITE_DEFAULT_ROUTE="execution-guard"
ENV VITE_ENABLE_EXECUTION_AUDIT="1"
RUN npm run build

FROM python:3.12-slim AS runtime
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=demo \
    SOLANA_TRADING_ENABLED=0 \
    SOLANA_TRADE_PIPELINE_V2=0 \
    SOLANA_PREPARE_ENABLED=0 \
    SOLANA_SUBMIT_ENABLED=0 \
    SOLANA_RECONCILE_ENABLED=0 \
    PRICE_ALERT_MONITOR_ENABLED=0 \
    EXECUTION_AUDIT_ENABLED=1 \
    TRADING_DEV_AUTH_BYPASS_SIGNATURE=0 \
    SERVE_STATIC_FRONTEND_DIR=/app/static_frontend \
    USER_PROFILE_DB_PATH=/tmp/noa_demo_profiles.db \
    USER_PROFILE_SKIP_JSON_MIGRATE=1

RUN pip install --no-cache-dir "uv==0.10.12"

COPY pyproject.toml uv.lock README.md LICENSE MANIFEST.in ./
COPY hello_agents ./hello_agents
RUN uv pip install --system --no-cache ".[trading-api]"

COPY --from=frontend-builder /build/frontend/dist /app/static_frontend

RUN useradd --create-home --shell /bin/bash appuser && \
    chown -R appuser:appuser /app
USER appuser

EXPOSE 8000
CMD ["sh", "-c", "uvicorn hello_agents.api.app:create_app --factory --host 0.0.0.0 --port ${PORT:-8000}"]
