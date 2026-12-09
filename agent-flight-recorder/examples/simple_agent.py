"""A small *real* agent instrumented with the Flight Recorder SDK.

It inspects a local directory using real tool functions (listing files,
reading sizes, scanning for TODO markers). No LLM is needed, and no data is
synthetic. Only names, timings, and counts are recorded. File contents and
paths are not sent, because payload capture is off by default.

    set AFR_API_KEY=afr_...        (write-scoped key)
    python examples/simple_agent.py [directory]

If the backend is unreachable, the agent still completes. Events are buffered
and retried, and dropped after the retry budget (see docs/sdk.md).
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sdk"))
from flight_recorder import Recorder  # noqa: E402

SKIP = {".git", ".venv", "node_modules", "__pycache__", ".data", "dist"}

rec = Recorder(endpoint=os.environ.get("AFR_ENDPOINT", "http://127.0.0.1:8000"),
               api_key=os.environ.get("AFR_API_KEY"), agent_id="repo-inspector",
               heartbeat_interval_s=30)


@rec.traced_tool("list_files")
def list_files(root: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP]
        out.extend(Path(dirpath) / f for f in filenames)
    return out


def read_text(path: Path, attempts: int = 2) -> str | None:
    """Real read with retry metadata; unreadable/binary files fail and are recorded."""
    for attempt in range(1, attempts + 1):
        with rec.tool_call("read_file", attempt=attempt) as span:
            try:
                return path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError) as e:
                span.fail(type(e).__name__)  # error type only; no path or contents
                if isinstance(e, UnicodeDecodeError) or attempt == attempts:
                    return None
                rec.retry_scheduled(attempt=attempt + 1, delay_s=0.1, reason=type(e).__name__,
                                    tool_name="read_file")
                time.sleep(0.1)
    return None


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    with rec.run(task="Inspect directory for TODO markers") as run:
        with rec.task("discover"):
            files = [p for p in list_files(root) if p.suffix in {".py", ".ts", ".tsx", ".md"}]
            rec.heartbeat(files_found=len(files))
        todos = 0
        with rec.task("scan") as scan:
            for p in files[:200]:
                text = read_text(p)
                if text:
                    todos += text.count("TODO")
            scan.set_metadata(files_scanned=min(len(files), 200), todo_markers=todos)
        rec.checkpoint(f"scan-{run.run_id}", state_version="1",
                       storage_ref="memory://not-persisted")
        print(f"run {run.run_id}: {len(files)} files, {todos} TODO markers")
    ok = rec.shutdown(timeout_s=5)
    print("events delivered" if ok else "some events not delivered", rec.stats())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
