# ADR-0003: Local PostgreSQL without Docker for development

Status: accepted

## Context
The development machine used to build v1 had no Docker. PostgreSQL is the
required database.

## Decision
Provide `scripts/dev_postgres.py`, which starts a real PostgreSQL 16 server
from the `pgserver` Python wheel in a local data directory bound to 127.0.0.1.
Integration tests use the same mechanism (or `AFR_TEST_DATABASE_URL` if set).
`docker-compose.yml` is provided for Docker users with the official
`postgres:16` image.

## Consequences
* No SQLite fallback: tests exercise real PostgreSQL semantics (JSONB,
  `ON CONFLICT`, partial indexes).
* The Compose file could not be executed on the build machine; this is stated
  in `docs/progress.md`.
