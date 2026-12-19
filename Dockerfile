FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
RUN useradd --create-home --uid 1000 openmes

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install .

USER openmes
EXPOSE 8000

# Apply migrations, then serve. Run behind a reverse proxy (TLS) in production.
CMD ["sh", "-c", "openmes db upgrade && uvicorn openmes.web.main:create_app --factory --host 0.0.0.0 --port 8000 --proxy-headers"]
