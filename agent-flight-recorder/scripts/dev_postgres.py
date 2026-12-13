"""Start a local PostgreSQL 16 server for development/tests without Docker.

Uses the ``pgserver`` wheel (real PostgreSQL binaries). Binds to 127.0.0.1 only.

    python scripts/dev_postgres.py            # start (or reuse) and print the URL
    python scripts/dev_postgres.py --stop
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA = ROOT / ".data" / "pg"


def start(data_dir: Path) -> str:
    import pgserver
    data_dir.mkdir(parents=True, exist_ok=True)
    srv = pgserver.get_server(str(data_dir), cleanup_mode=None)
    uri = srv.get_uri()
    # Create the application database if missing.
    out = srv.psql("SELECT 1 FROM pg_database WHERE datname='flight_recorder';")
    if "1 row" not in out:
        srv.psql("CREATE DATABASE flight_recorder;")
    parts = urlsplit(uri)
    url = urlunsplit(parts._replace(path="/flight_recorder"))
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=os.environ.get("AFR_PGDATA", str(DEFAULT_DATA)))
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--wait", action="store_true", help="keep running until interrupted")
    a = ap.parse_args()
    data = Path(a.data)
    if a.stop:
        import pgserver
        pgserver.get_server(str(data), cleanup_mode="stop").cleanup()
        print("stopped")
        return 0
    url = start(data)
    print(url)
    sys.stdout.flush()
    if a.wait:
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
