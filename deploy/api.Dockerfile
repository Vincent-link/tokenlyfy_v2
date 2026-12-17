FROM ghcr.io/astral-sh/uv:0.10.12 AS uv

FROM rust:1.85-slim-bookworm AS rust-verifier

WORKDIR /build
COPY --from=uv /uv /uvx /bin/
COPY rust/noa_tx_verifier ./rust/noa_tx_verifier
RUN uv run --python 3.12 --with maturin maturin build \
    --manifest-path rust/noa_tx_verifier/Cargo.toml \
    --release \
    --out /wheels

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    HOME=/home/tokenlyfy \
    TMPDIR=/tmp \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app
COPY --from=uv /uv /uvx /bin/
COPY --from=rust-verifier /wheels /tmp/wheels
COPY pyproject.toml uv.lock README.md LICENSE alembic.ini ./
COPY hello_agents ./hello_agents
COPY migrations ./migrations
RUN uv sync --frozen --no-dev --extra trading-api --no-editable \
    && uv pip install --python /app/.venv/bin/python --no-deps /tmp/wheels/*.whl \
    && /app/.venv/bin/python -c "import noa_tx_verifier" \
    && rm -rf /tmp/wheels

RUN groupadd --gid 10001 tokenlyfy \
    && useradd --create-home --uid 10001 --gid 10001 --shell /usr/sbin/nologin tokenlyfy \
    && install -d -o 10001 -g 10001 /app/memory_data
USER 10001:10001

ENV UVICORN_WORKERS=1 \
    REQUIRE_NATIVE_RUST=1
EXPOSE 8000
STOPSIGNAL SIGTERM
CMD ["sh", "-c", "exec uvicorn hello_agents.api.app:create_app --factory --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS:-1}"]
