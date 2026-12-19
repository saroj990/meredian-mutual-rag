# Stage 1: build the React app
FROM node:20-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# Stage 2: Python API, serving the React build
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/app/data \
    STATIC_DIR=/app/web/dist \
    PYTHONPATH=/app/api
WORKDIR /app

# Install dependencies first, so code changes don't reinstall them.
COPY api/pyproject.toml api/pyproject.toml
RUN mkdir -p api/claims_assistant api/mock_claims_api \
    && touch api/claims_assistant/__init__.py api/mock_claims_api/__init__.py \
    && pip install --no-cache-dir "./api[test]" \
    && rm -rf api/claims_assistant api/mock_claims_api

COPY api/ api/
COPY --from=web /web/dist /app/web/dist

EXPOSE 8000
CMD ["uvicorn", "claims_assistant.main:app", "--host", "0.0.0.0", "--port", "8000"]
