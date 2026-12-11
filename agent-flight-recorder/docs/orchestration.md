# Multi-layer orchestration (Crown Counsel)

Crown Counsel is designed so **supervisor and worker agents** can share the same
telemetry plane and control bus. Full automated orchestration is not required
for v1 HQ, but the contracts below are enforced so you can add it without a
schema rewrite.

## Concepts

| Field | Where | Meaning |
|-------|--------|---------|
| `role` | registry + run metadata | `solo` \| `supervisor` \| `worker` |
| `parent_agent_id` | registry + run metadata | Worker reports to this agent |
| `parent_run_id` | run metadata / `runs.parent_run_id` | Worker's run was spawned under this run |
| `orchestration_id` | run metadata / `runs.orchestration_id` | Shared id for a multi-agent job |

A **supervisor** starts a run and chooses an `orchestration_id` (UUID). Each
**worker** run includes:

```json
{
  "metadata": {
    "orchestration_id": "orch-…",
    "parent_run_id": "supervisor-run-id",
    "parent_agent_id": "boss-agent",
    "role": "worker"
  }
}
```

The ingestion path copies these onto the `runs` projection (first non-null wins).

## Control messages

Chat `message_type` values the gateway accepts today:

* `chat` — normal conversation
* `assign` — supervisor → worker task assignment (payload in `content` / metadata)
* `cancel` — stop or withdraw work
* `escalate` — worker → supervisor (or human) escalation

Use `POST /api/chat/send` with `message_type` set. Agents receive these via
webhook or `GET /api/chat/agent/pending`.

## Floor visualization

`GET /api/registry/floor` returns workers plus an `orchestrations` list grouped
by `orchestration_id` from open runs. The Floor UI places supervisors as hubs
and workers as satellites when `parent_agent_id` is set.

## Recommended emission (SDK)

```python
with supervisor.run(task="Plan research", metadata={"orchestration_id": orch, "role": "supervisor"}):
    with worker.run(
        task="Fetch sources",
        metadata={
            "orchestration_id": orch,
            "parent_run_id": supervisor_run_id,
            "parent_agent_id": "research-boss",
            "role": "worker",
        },
    ):
        ...
```

Nested `Recorder.run()` already records `metadata.parent_run_id` when one run
starts inside another; set `orchestration_id` explicitly for cross-process work.

## Future gateway commands

Planned (same chat bus, typed payloads): richer `assign` / `cancel` / `escalate`
schemas, fan-out to worker pools, and Floor handoff animations. Do not invent
parallel control channels — extend this bus.
