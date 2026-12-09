"""JSON Lines log adapter.

Imports events from a ``.jsonl`` file into the Flight Recorder. Each line must
be one event in schema 1.x (e.g. produced by ``FileTransport`` or by an
external system that writes this format). Lines are validated by the server,
and invalid lines are reported but do not stop the import. Re-importing a file is safe
because ingestion is idempotent on ``event_id``.

Usage::

    flight-recorder-import events.jsonl --endpoint http://127.0.0.1:8000
    # API key is read from the AFR_API_KEY environment variable (never a CLI arg,
    # so it does not end up in shell history or process listings).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from flight_recorder.redaction import Redactor
from flight_recorder.transport import HttpTransport, Transport


def read_events(path: Path, redactor: Redactor | None = None
                ) -> Iterator[tuple[int, dict[str, Any] | None, str | None]]:
    """Yield (line_no, event_or_None, error). Metadata/error messages are re-redacted."""
    red = redactor or Redactor()
    with path.open(encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError as e:
                yield n, None, f"invalid JSON: {e.msg}"
                continue
            if not isinstance(ev, dict):
                yield n, None, "line is not a JSON object"
                continue
            if isinstance(ev.get("metadata"), dict):
                ev["metadata"] = red(ev["metadata"])
            if isinstance(ev.get("error_message"), str):
                ev["error_message"] = red.text(ev["error_message"])
            yield n, ev, None


def import_file(path: Path, transport: Transport, batch_size: int = 200) -> dict[str, int]:
    totals = {"lines": 0, "invalid_lines": 0, "accepted": 0, "duplicates": 0, "rejected": 0,
              "conflicts": 0, "failed_batches": 0}
    batch: list[dict[str, Any]] = []

    def send() -> None:
        res = transport.send(batch)
        if not res.ok:
            totals["failed_batches"] += 1
            print(f"batch failed: {res.detail}", file=sys.stderr)
        for k in ("accepted", "duplicates", "rejected", "conflicts"):
            totals[k] += getattr(res, k)
        batch.clear()

    for n, ev, err in read_events(path):
        totals["lines"] += 1
        if err:
            totals["invalid_lines"] += 1
            print(f"line {n}: {err}", file=sys.stderr)
            continue
        batch.append(ev)  # type: ignore[arg-type]
        if len(batch) >= batch_size:
            send()
    if batch:
        send()
    return totals


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("file", type=Path)
    p.add_argument("--endpoint", default=os.environ.get("AFR_ENDPOINT", "http://127.0.0.1:8000"))
    p.add_argument("--batch-size", type=int, default=200)
    a = p.parse_args(argv)
    key = os.environ.get("AFR_API_KEY")
    if not key:
        print("AFR_API_KEY is not set", file=sys.stderr)
        return 2
    totals = import_file(a.file, HttpTransport(a.endpoint, key), max(1, min(a.batch_size, 500)))
    print(json.dumps(totals))
    return 0 if not totals["failed_batches"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
