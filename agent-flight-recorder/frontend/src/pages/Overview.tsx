import { Link } from "react-router-dom";
import { useApi } from "../lib/hooks";
import { usePrefs } from "../lib/prefs";
import { fmtCost, fmtDuration, fmtInt, fmtTime } from "../lib/format";
import type { Approval, EventSummary } from "../lib/types";
import { AgentLink, Empty, ErrorBox, EventLink, Loading, RunLink, Section, Stat, Table } from "../components/ui";

interface Overview {
  runs: { total: number; active: number; completed: number; failed: number; interrupted: number; unknown: number };
  agents: { total: number; active: number };
  tokens: { input: number; output: number; cached: number };
  estimated_cost: string;
  unpriced_model_calls: number;
  cost_note: string;
  recent_errors: EventSummary[];
  pending_approvals: Approval[];
  pending_approval_count: number;
  open_detections: number;
}

export function OverviewPage() {
  const { includeDemo } = usePrefs();
  const q = useApi<Overview>("/overview", { include_demo: includeDemo });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;
  const d = q.data!;
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Overview</h1>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4" data-testid="overview-stats">
        <Stat label="Active agents" value={fmtInt(d.agents.active)} hint={`${fmtInt(d.agents.total)} known`} />
        <Stat label="Active runs" value={fmtInt(d.runs.active)} tone="text-sky-700" />
        <Stat label="Completed runs" value={fmtInt(d.runs.completed)} tone="text-emerald-700" />
        <Stat label="Failed runs" value={fmtInt(d.runs.failed)} tone="text-rose-700" />
        <Stat label="Interrupted / unknown" value={`${fmtInt(d.runs.interrupted)} / ${fmtInt(d.runs.unknown)}`}
          hint="Unknown = no terminal event and no recent activity (not a confirmed crash)" />
        <Stat label="Pending approvals" value={fmtInt(d.pending_approval_count)} tone="text-violet-700" />
        <Stat label="Tokens (in / out)" value={`${fmtInt(d.tokens.input)} / ${fmtInt(d.tokens.output)}`}
          hint={d.tokens.cached ? `${fmtInt(d.tokens.cached)} cached` : undefined} />
        <Stat label="Estimated cost" value={fmtCost(d.estimated_cost)}
          hint={`Estimate, not a bill. ${d.unpriced_model_calls} model calls unpriced.`} />
      </div>
      {d.open_detections > 0 && (
        <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm">
          {d.open_detections} open detection(s). <Link className="link" to="/errors">Review alerts →</Link>
        </div>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Recent errors">
          {d.recent_errors.length === 0 ? <Empty>No errors recorded.</Empty> : (
            <Table head={["When", "Event", "Agent", "Error", "Run"]}>
              {d.recent_errors.map((e) => (
                <tr key={e.event_id}>
                  <td className="td whitespace-nowrap">{fmtTime(e.occurred_at)}</td>
                  <td className="td"><EventLink eventId={e.event_id} /><div className="text-xs text-slate-500">{e.event_type}</div></td>
                  <td className="td"><AgentLink agentId={e.agent_id} /></td>
                  <td className="td"><span className="font-medium">{e.error_type ?? "—"}</span>
                    <div className="max-w-xs truncate text-xs text-slate-600" title={e.error_message ?? ""}>{e.error_message}</div></td>
                  <td className="td"><RunLink runId={e.run_id} /></td>
                </tr>
              ))}
            </Table>
          )}
        </Section>
        <Section title="Pending approvals (informational)">
          {d.pending_approvals.length === 0 ? <Empty>No pending approvals.</Empty> : (
            <Table head={["Approval", "Action", "Agent", "Waiting", "Run"]}>
              {d.pending_approvals.map((a) => (
                <tr key={a.approval_id}>
                  <td className="td mono">{a.approval_id}</td>
                  <td className="td">{a.requested_action ?? "—"}</td>
                  <td className="td"><AgentLink agentId={a.agent_id} /></td>
                  <td className="td">{fmtDuration(a.wait_ms)}</td>
                  <td className="td"><RunLink runId={a.run_id} /></td>
                </tr>
              ))}
            </Table>
          )}
          <p className="mt-2 text-xs text-slate-500">The recorder only observes approvals. Decisions are made by the agent's own approval controls.</p>
        </Section>
      </div>
    </div>
  );
}
