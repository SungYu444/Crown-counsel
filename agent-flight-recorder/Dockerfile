# AI Agent Flight Recorder: single image (API + built dashboard).
# NOTE: this Dockerfile and docker-compose.yml were written without Docker
# available on the development machine and have NOT been built or run.
# The verified local path is documented in README.md ("Quick start").

FROM node:24-alpine AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app/backend
COPY backend/pyproject.toml ./
COPY backend/app ./app
COPY backend/alembic ./alembic
COPY backend/alembic.ini ./
RUN pip install . && useradd --system --uid 10001 afr
COPY --from=frontend /src/frontend/dist /app/frontend-dist
ENV AFR_FRONTEND_DIST=/app/frontend-dist
USER afr
EXPOSE 8000
# 0.0.0.0 is the container's own interface; docker-compose publishes it on
# 127.0.0.1 only. Migrations run before the server starts.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers"]
