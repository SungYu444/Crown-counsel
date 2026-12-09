import { useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiSend } from "../lib/api";
import { useApi } from "../lib/hooks";
import { fmtCost, fmtDuration, fmtInt, fmtTime } from "../lib/format";
import { countKinds, filterTree, flatten, spanLabel } from "../lib/tree";
import type { Detection, RunDetail, SpanNode, Tree } from "../lib/types";
import { AgentLink, DemoBadge, Empty, ErrorBox, EventLink, Loading, Section, StatusBadge, Table } from "../components/ui";
import { KindTag, SpanDetail, SpanTree } from "../components/SpanTree";
import { Gantt } from "../components/Gantt";
import { Replay } from "../components/Replay";
import { CheckpointTable } from "./Agents";
import { ApprovalsTable } from "./Approvals";

const TABS = ["Execution tree", "Timeline", "Replay", "Calls", "Errors & retries", "Approvals & checkpoints", "Alerts"] as const;
type TabName = (typeof TABS)[number];

export function DetectionList({ items }: { items: Detection[] }) {
  if (items.length === 0) return <Empty>No detections. Rules run periodically; use “Analyze now” to evaluate immediately.</Empty>;
  return (
    <ul className="space-y-3" data-testid="detections">
      {items.map((d) => (
        <li key={d.id} className={`rounded-md border p-3 ${d.suppressed_by ? "border-slate-200 opacity-60" : "border-amber-200 bg-amber-50/40"}`}>
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge status={d.severity} />
            <span className="mono rounded bg-slate-100 px-1">{d.rule_id}</span>
            <span className="font-medium">{d.title}</span>
            {d.suppressed_by && <span className="text-xs text-slate-500">(suppressed)</span>}
            <span className="ml-auto text-xs text-slate-500">detected {fmtTime(d.detected_at)}</span>
          </div>
          <p className="mt-1 text-sm"><span className="font-medium">Observed: </span>{d.explanation}</p>
          <p className="mt-1 text-sm text-slate-700"><span className="font-medium">Suggested investigation: </span>{d.suggestion}</p>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-xs">
            <span className="text-slate-500">Evidence:</span>
            {d.evidence_event_ids.slice(0, 20).map((id) => <EventLink key={id} eventId={id} />)}
            {d.evidence_event_ids.length > 20 && <span>+{d.evidence_event_ids.length - 20} more</span>}
          </div>
        </li>
      ))}
    </ul>
  );
}

function TreeTab({ tree }: { tree: Tree }) {
  const [selected, setSelected] = useState<SpanNode | null>(null);
  const [kinds, setKinds] = useState<Set<string>>(new Set());
  const [text, setText] = useState("");
  const counts = useMemo(() => countKinds(tree.roots), [tree.roots]);
  const roots = useMemo(() => filterTree(tree.roots, kinds, text), [tree.roots, kinds, text]);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {Object.entries(counts).map(([k, n]) => (
          <label key={k} className="flex items-center gap-1 text-xs">
            <input type="checkbox" checked={kinds.has(k)} onChange={(e) => {
              const next = new Set(kinds);
              if (e.target.checked) next.add(k); else next.delete(k);
              setKinds(next);
            }} />
            <KindTag kind={k} /> {n}
          </label>
        ))}
        <input className="input ml-auto w-56" placeholder="Search spans" value={text} onChange={(e) => setText(e.target.value)} aria-label="Search spans" />
      </div>
      <div className="grid gap-4 lg:grid-cols-[1fr_24rem]">
        <div className="max-h-[36rem] overflow-auto">
          {roots.length === 0 ? <Empty>No spans match.</Empty> : <SpanTree roots={roots} selected={selected?.span_id ?? null} onSelect={setSelected} />}
        </div>
        <div className="card">{selected ? <SpanDetail node={selected} /> : <div className="text-sm text-slate-500">Select a span to inspect timing, errors, and related events.</div>}</div>
      </div>
    </div>
  );
}

function TimelineTab({ tree }: { tree: Tree }) {
  const [selected, setSelected] = useState<SpanNode | null>(null);
  return (
    <div className="space-y-3">
      <Gantt roots={tree.roots} selected={selected?.span_id ?? null} onSelect={setSelected} />
      {selected && <div className="card"><SpanDetail node={selected} /></div>}
    </div>
  );
}

function CallsTab({ tree }: { tree: Tree }) {
  const calls = flatten(tree.roots).map((f) => f.node).filter((n) => n.kind === "tool_call" || n.kind === "model_call");
  if (calls.length === 0) return <Empty>No tool or model calls.</Empty>;
  return (
    <Table head={["Kind", "Name", "Status", "Started", "Duration", "Attempt", "Tokens", "Error", "Events"]} testId="calls-table">
      {calls.map((n) => (
        <tr key={n.span_id}>
          <td className="td"><KindTag kind={n.kind} /></td>
          <td className="td mono">{spanLabel(n)}</td>
          <td className="td"><StatusBadge status={n.status} /></td>
          <td className="td whitespace-nowrap">{fmtTime(n.start_time)}</td>
          <td className="td">{fmtDuration(n.duration_ms ?? n.open_for_ms)}</td>
          <td className="td">{n.attempt ?? "—"}</td>
          <td className="td">{n.kind === "model_call" ? `${fmtInt(n.input_tokens)} / ${fmtInt(n.output_tokens)}` : ""}</td>
          <td className="td text-rose-700">{n.error_type ?? ""}</td>
          <td className="td">{n.start_event_id && <EventLink eventId={n.start_event_id} />} {n.end_event_id && <EventLink eventId={n.end_event_id} />}</td>
        </tr>
      ))}
    </Table>
  );
}

function ErrorsTab({ tree }: { tree: Tree }) {
  const failed = flatten(tree.roots).map((f) => f.node).filter((n) => n.status === "failed" || n.error_type);
  return (
    <div className="space-y-4">
      <Section title={`Failed spans (${failed.length})`}>
        {failed.length === 0 ? <Empty>No failed spans.</Empty> : (
          <Table head={["Span", "Kind", "Error", "Message", "End event"]}>
            {failed.map((n) => (
              <tr key={n.span_id}>
                <td className="td mono">{spanLabel(n)}</td>
                <td className="td"><KindTag kind={n.kind} /></td>
                <td className="td text-rose-700">{n.error_type ?? "—"}</td>
                <td className="td max-w-md whitespace-pre-wrap break-words text-xs">{n.error_message ?? ""}</td>
                <td className="td">{n.end_event_id && <EventLink eventId={n.end_event_id} />}</td>
              </tr>
            ))}
          </Table>
        )}
      </Section>
      <Section title={`Retries (${tree.retries.length})`}>
        {tree.retries.length === 0 ? <Empty>No retries recorded.</Empty> : (
          <Table head={["Span", "Name", "Attempt", "Retry of", "Status"]} testId="retries-table">
            {tree.retries.map((r) => (
              <tr key={String(r.span_id)}>
                <td className="td mono">{String(r.span_id)}</td>
                <td className="td">{String(r.name ?? "—")}</td>
                <td className="td">{String(r.attempt ?? "—")}</td>
                <td className="td mono">{String(r.retry_of_span_id ?? "—")}</td>
                <td className="td"><StatusBadge status={String(r.status)} /></td>
              </tr>
            ))}
          </Table>
        )}
      </Section>
      <Section title={`Trace anomalies (${tree.anomalies.length})`}>
        {tree.anomalies.length === 0 ? <Empty>No structural anomalies.</Empty> : (
          <ul className="list-disc pl-5 text-sm">{tree.anomalies.map((a, i) => <li key={i}><span className="font-medium">{a.type}</span> {a.span_id && <span className="mono">{a.span_id}</span>} {a.referenced_by && <>referenced by <span className="mono">{a.referenced_by}</span></>}</li>)}</ul>
        )}
      </Section>
    </div>
  );
}

export function RunDetailPage() {
  const { runId = "" } = useParams();
  const [tab, setTab] = useState<TabName>("Execution tree");
  const qc = useQueryClient();
  const enc = encodeURIComponent(runId);
  const run = useApi<RunDetail>(`/runs/${enc}`);
  const tree = useApi<Tree>(`/runs/${enc}/tree`);
  const types = useApi<{ event_types: Array<{ type: string }> }>("/meta/event-types");
  const analyze = useMutation({
    mutationFn: () => apiSend<{ new_detections: number }>("POST", `/runs/${enc}/analyze`),
    onSuccess: () => qc.invalidateQueries({ queryKey: [`/runs/${enc}`] }),
  });

  if (run.isLoading) return <Loading />;
  if (run.error) return <ErrorBox error={run.error} />;
  const r = run.data!;
  const openDetections = r.detections.filter((d) => !d.suppressed_by).length;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-xl font-semibold">Run {r.name ? `“${r.name}”` : ""}</h1>
        <StatusBadge status={r.status} />
        <DemoBadge show={r.is_demo} />
        <span className="mono text-slate-500">{r.run_id}</span>
      </div>
      {r.status === "unknown" && <div className="rounded-md border border-slate-300 bg-slate-50 p-2 text-sm">No terminal event and no recent activity. The agent may still be working, may have crashed, or events may have been lost. This is not a confirmed crash.</div>}
      {r.status === "interrupted" && r.interrupted_evidence_event_id && <div className="rounded-md border border-amber-300 bg-amber-50 p-2 text-sm">Marked interrupted based on evidence event <EventLink eventId={r.interrupted_evidence_event_id} />.</div>}
      {r.start_missing && <div className="rounded-md border border-amber-300 bg-amber-50 p-2 text-sm">RUN_STARTED was never received; the start time shown is the earliest recorded event.</div>}
      <div className="grid grid-cols-2 gap-3 text-sm md:grid-cols-4 lg:grid-cols-6">
        <div className="card"><div className="text-xs text-slate-500">Agent</div><AgentLink agentId={r.agent_id} /></div>
        <div className="card"><div className="text-xs text-slate-500">Started</div>{fmtTime(r.started_at ?? r.first_event_at)}</div>
        <div className="card"><div className="text-xs text-slate-500">Duration</div>{fmtDuration(r.duration_ms)}</div>
        <div className="card"><div className="text-xs text-slate-500">Events / errors</div>{fmtInt(r.event_count)} / <span className={r.error_count ? "text-rose-700" : ""}>{fmtInt(r.error_count)}</span></div>
        <div className="card"><div className="text-xs text-slate-500">Tool / model calls</div>{fmtInt(r.tool_call_count)} / {fmtInt(r.model_call_count)}</div>
        <div className="card" title="Estimated from the pricing registry. Not a billed amount."><div className="text-xs text-slate-500">Tokens · est. cost</div>{fmtInt(r.input_tokens + r.output_tokens)} · {fmtCost(r.estimated_cost)}{r.unpriced_model_calls > 0 && <div className="text-xs text-amber-700">{r.unpriced_model_calls} unpriced</div>}</div>
      </div>
      <div className="text-xs text-slate-500">Session <span className="mono">{r.session_id}</span> · Trace <span className="mono">{r.trace_id}</span></div>

      <div className="flex flex-wrap gap-1 border-b border-slate-200" role="tablist">
        {TABS.map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${tab === t ? "border-indigo-600 font-medium text-indigo-700" : "border-transparent text-slate-600 hover:text-slate-900"}`}>
            {t}{t === "Alerts" && openDetections ? ` (${openDetections})` : ""}{t === "Approvals & checkpoints" && r.approvals.length ? ` (${r.approvals.length})` : ""}
          </button>
        ))}
      </div>

      {tree.error && tab !== "Alerts" && tab !== "Approvals & checkpoints" && <ErrorBox error={tree.error} />}
      {tree.data?.ordering.truncated && <div className="text-xs text-amber-700">This run exceeds the reconstruction limit; the tree is partial.</div>}
      {tree.data && tree.data.ordering.gaps.length > 0 && tab !== "Replay" && (
        <div className="text-xs text-amber-700">{tree.data.ordering.gaps.length} sequence gap(s): some events from this run were never received.</div>
      )}

      <div role="tabpanel">
        {tab === "Execution tree" && (tree.data ? <TreeTab tree={tree.data} /> : <Loading />)}
        {tab === "Timeline" && (tree.data ? <TimelineTab tree={tree.data} /> : <Loading />)}
        {tab === "Replay" && <Replay runId={runId} eventTypes={(types.data?.event_types ?? []).map((t) => t.type)} />}
        {tab === "Calls" && (tree.data ? <CallsTab tree={tree.data} /> : <Loading />)}
        {tab === "Errors & retries" && (tree.data ? <ErrorsTab tree={tree.data} /> : <Loading />)}
        {tab === "Approvals & checkpoints" && (
          <div className="space-y-4">
            <Section title="Approvals (informational)"><ApprovalsTable items={r.approvals} /></Section>
            <Section title="Checkpoints"><CheckpointTable items={r.checkpoints} /></Section>
          </div>
        )}
        {tab === "Alerts" && (
          <Section title="Detections" actions={
            <button className="btn" onClick={() => analyze.mutate()} disabled={analyze.isPending}>
              {analyze.isPending ? "Analyzing…" : "Analyze now"}
            </button>}>
            {analyze.data && <div className="mb-2 text-xs text-slate-600">{analyze.data.new_detections} new detection(s).</div>}
            {analyze.error && <ErrorBox error={analyze.error} />}
            <DetectionList items={r.detections} />
          </Section>
        )}
      </div>
    </div>
  );
}
