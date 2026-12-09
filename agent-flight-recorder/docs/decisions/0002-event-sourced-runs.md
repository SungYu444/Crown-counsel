# ADR-0002: Events are immutable; runs are an incremental projection

Status: accepted

## Decision
The `events` table is append-only and deduplicated by `event_id`
(`INSERT … ON CONFLICT DO NOTHING`). A `runs` table is updated incrementally
using only rows actually inserted, so duplicate deliveries never double count.
Derived states (run status, span status, approval status) are computed at read
time from events/projection plus configured timeouts.

## Consequences
* Re-delivering a batch is always safe.
* Changing timeouts needs no migration.
* Retention deletes events and then runs whose last event is older than the cutoff.
