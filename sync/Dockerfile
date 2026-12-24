FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PYTHONPATH=/app PATH=/app/.venv/bin:$PATH
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev
COPY app ./app
RUN useradd --system service
USER service
EXPOSE 8099
CMD ["uvicorn", "app.main:build", "--factory", "--host", "0.0.0.0", "--port", "8099", "--no-access-log"]
