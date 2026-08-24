FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY hello_agents ./hello_agents
RUN python -m pip install ".[trading-api]"

RUN useradd --create-home --uid 10001 tokenlyfy \
    && mkdir -p /app/memory_data \
    && chown -R tokenlyfy:tokenlyfy /app
USER tokenlyfy

EXPOSE 8000
CMD ["uvicorn", "hello_agents.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
