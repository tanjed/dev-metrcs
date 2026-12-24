FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS app
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PYTHONPATH=/app PATH=/app/.venv/bin:$PATH
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev
COPY app ./app
RUN useradd --system service
USER service
EXPOSE 8099
CMD ["uvicorn", "app.main:build", "--factory", "--host", "0.0.0.0", "--port", "8099", "--no-access-log"]

# The AI worker also needs git and the AI packages.
FROM app AS ai
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
RUN uv sync --frozen --no-dev --group ai
RUN mkdir /cache && chown service /cache
ENV PYDANTIC_AI_NO_BANNER=1 PYDANTIC_AI_NO_VERSION_CHECK=1 AI_CACHE_DIR=/cache AI_FILES_DIR=/files
USER service
CMD ["python", "-m", "app.ai_worker"]
