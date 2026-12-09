import { useState, type FormEvent } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { useApi, useCursorPages } from "../lib/hooks";
import { fmtTime } from "../lib/format";
import type { EventSummary } from "../lib/types";
import { AgentLink, CursorPager, Empty, ErrorBox, EventLink, Loading, RunLink, Section, StatusBadge, Table } from "../components/ui";
import { EventDetail } from "../components/EventDetail";

const FIELDS: Array<[string, string]> = [
  ["agent_id", "Agent"], ["run_id", "Run"], ["session_id", "Session"], ["tool_name", "Tool"],
  ["model_name", "Model"], ["status", "Status"], ["error_type", "Error type"], ["q", "Text"],
];

function toIso(local: string): string | undefined {
  if (!local) return undefined;
  const d = new Date(local);
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString();
}

export function SearchPage() {
  const [sp, setSp] = useSearchParams();
  const types = useApi<{ event_types: Array<{ type: string }> }>("/meta/event-types");
  const [draft, setDraft] = useState<Record<string, string>>(() => Object.fromEntries(sp.entries()));
  const params: Record<string, string | string[] | number | undefined> = { limit: 50 };
  for (const [k] of FIELDS) params[k] = sp.get(k) || undefined;
  params.event_type = sp.getAll("event_type").length ? sp.getAll("event_type") : undefined;
  params.since = toIso(sp.get("since") ?? "");
  params.until = toIso(sp.get("until") ?? "");
  const q = useCursorPages<EventSummary>("/events", params);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const next = new URLSearchParams();
    for (const [k, v] of Object.entries(draft)) if (v && k !== "event_type") next.set(k, v);
    if (draft.event_type) next.append("event_type", draft.event_type);
    setSp(next);
  };

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Search events</h1>
      <form onSubmit={submit} className="card grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {FIELDS.map(([k, label]) => (
          <label key={k} className="text-xs text-slate-600">{label}
            <input className="input mt-0.5 w-full" value={draft[k] ?? ""} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} />
          </label>
        ))}
        <label className="text-xs text-slate-600">Event type
          <select className="input mt-0.5 w-full" value={draft.event_type ?? ""} onChange={(e) => setDraft({ ...draft, event_type: e.target.value })}>
            <option value="">any</option>
            {(types.data?.event_types ?? []).map((t) => <option key={t.type} value={t.type}>{t.type}</option>)}
          </select>
        </label>
        <label className="text-xs text-slate-600">From
          <input type="datetime-local" className="input mt-0.5 w-full" value={draft.since ?? ""} onChange={(e) => setDraft({ ...draft, since: e.target.value })} />
        </label>
        <label className="text-xs text-slate-600">Until
          <input type="datetime-local" className="input mt-0.5 w-full" value={draft.until ?? ""} onChange={(e) => setDraft({ ...draft, until: e.target.value })} />
        </label>
        <div className="flex items-end gap-2">
          <button className="btn-primary" type="submit">Search</button>
          <button className="btn" type="button" onClick={() => { setDraft({}); setSp(new URLSearchParams()); }}>Clear</button>
        </div>
      </form>
      <p className="text-xs text-slate-500">Deterministic search over recorded events, newest ingested first. Text search matches name, tool, error type, and error message.</p>
      <Section title="Results">
        {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : q.data!.items.length === 0 ? <Empty>No events match.</Empty> : (
          <Table head={["Occurred", "Event", "Type", "Status", "Agent", "Run", "Detail"]} testId="search-results">
            {q.data!.items.map((e) => (
              <tr key={e.event_id}>
                <td className="td whitespace-nowrap">{fmtTime(e.occurred_at)}</td>
                <td className="td"><EventLink eventId={e.event_id} /></td>
                <td className="td text-xs">{e.event_type}</td>
                <td className="td"><StatusBadge status={e.status} /></td>
                <td className="td"><AgentLink agentId={e.agent_id} /></td>
                <td className="td"><RunLink runId={e.run_id} /></td>
                <td className="td mono">{e.tool_name ?? e.model_name ?? e.name ?? ""} {e.error_type && <span className="text-rose-700">{e.error_type}</span>}</td>
              </tr>
            ))}
          </Table>
        )}
        <CursorPager hasPrev={q.hasPrev} nextCursor={q.data?.next_cursor} onPrev={q.prev} onNext={q.next} />
      </Section>
    </div>
  );
}

export function EventPage() {
  const { eventId = "" } = useParams();
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Event</h1>
      <div className="card"><EventDetail eventId={eventId} /></div>
    </div>
  );
}
