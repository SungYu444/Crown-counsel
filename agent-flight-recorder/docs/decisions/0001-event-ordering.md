# ADR-0001: Event ordering uses producer sequence numbers, not timestamps

Status: accepted

## Context
Agents may run on hosts with skewed clocks, events are batched and retried,
and delivery is out of order. Timestamps alone cannot order events.

## Decision
Each SDK instance has a random `producer_id` and a lock-protected monotonically
increasing `sequence_number`, counted per (producer, run) from 0. Order within a run = order by
(producer first-seen timestamp, producer_id, sequence_number). Ingestion order
(`ingest_seq`) is stored but never used as execution order.

## Consequences
* Single-producer runs have an exact order.
* Multi-producer runs (restarts) are merged heuristically and flagged.
* Sequence gaps are surfaced as possible event loss.
