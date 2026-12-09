# ADR-0004: Observability only — no execution, no authorization

Status: accepted

## Decision
The recorder has no code path that executes tools, calls models, restores
checkpoints, or changes approval decisions. Replay is a read-only walk through
stored events. Approval records are informational. Any future re-execution or
enforcement must be a separate, explicitly authorized component.
