import { useApi } from "../lib/hooks";
import { fmtDuration, fmtTime } from "../lib/format";
import type { EventSummary } from "../lib/types";
import { AgentLink, ErrorBox, JsonView, Loading, RunLink, StatusBadge } from "./ui";

export function EventFields({ e }: { e: EventSummary }) {
  const rows: Array<[string, React.ReactNode]> = [
    ["Event id", <span className="mono break-all">{e.event_id}</span>],
    ["Type", <>{e.event_type}{!e.is_known_type && <span className="ml-1 text-xs text-amber-700">(unknown type, stored as-is)</span>}</>],
    ["Status", <StatusBadge status={e.status} />],
    ["Occurred", fmtTime(e.occurred_at)],
    ["Ingested", fmtTime(e.ingested_at)],
    ["Producer / seq", <span className="mono">{e.producer_id} #{e.sequence_number}</span>],
    ["Agent", <AgentLink agentId={e.agent_id} />],
    ["Run", <RunLink runId={e.run_id} n={20} />],
    ["Session", <span className="mono">{e.session_id}</span>],
    ["Trace / span", <span className="mono break-all">{e.trace_id} / {e.span_id}</span>],
    ["Parent span", <span className="mono">{e.parent_span_id ?? "—"}</span>],
    ["Schema", e.schema_version],
  ];
  if (e.name) rows.push(["Name", e.name]);
  if (e.tool_name) rows.push(["Tool", <span className="mono">{e.tool_name}</span>]);
  if (e.model_name) rows.push(["Model", <span className="mono">{e.provider ? `${e.provider}/` : ""}{e.model_name}</span>]);
  if (e.duration_ms != null) rows.push(["Duration", fmtDuration(e.duration_ms)]);
  if (e.input_tokens != null || e.output_tokens != null)
    rows.push(["Tokens", `${e.input_tokens ?? "?"} in / ${e.output_tokens ?? "?"} out${e.cached_tokens ? ` / ${e.cached_tokens} cached` : ""} (${e.usage_source ?? "unknown"})`]);
  if (e.computed_cost != null) rows.push(["Estimated cost", `${e.computed_cost} ${e.computed_cost_currency ?? ""}`]);
  if (e.reported_cost != null) rows.push(["Reported cost", e.reported_cost]);
  if (e.attempt != null) rows.push(["Attempt", `${e.attempt}${e.retry_of_span_id ? ` (retry of ${e.retry_of_span_id})` : ""}`]);
  if (e.approval_id) rows.push(["Approval id", <span className="mono">{e.approval_id}</span>]);
  if (e.checkpoint_id) rows.push(["Checkpoint id", <span className="mono">{e.checkpoint_id}</span>]);
  if (e.error_type) rows.push(["Error type", <span className="text-rose-700">{e.error_type}</span>]);
  if (e.error_message) rows.push(["Error message", <span className="whitespace-pre-wrap break-words text-rose-700">{e.error_message}</span>]);
  return (
    <div className="space-y-3" data-testid="event-fields">
      <dl className="grid grid-cols-[8rem_1fr] gap-x-2 gap-y-1 text-sm">
        {rows.map(([k, v]) => <div key={k} className="contents"><dt className="text-slate-500">{k}</dt><dd className="min-w-0">{v}</dd></div>)}
      </dl>
      <div>
        <div className="mb-1 text-xs font-medium text-slate-500">Metadata (redacted at ingestion; untrusted content, shown as text)</div>
        <JsonView value={e.metadata ?? {}} />
      </div>
    </div>
  );
}

export function EventDetail({ eventId }: { eventId: string }) {
  const q = useApi<EventSummary>(`/events/${encodeURIComponent(eventId)}`);
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;
  return <EventFields e={q.data!} />;
}
