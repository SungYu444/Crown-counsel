import { useParams } from "react-router-dom";
import { useApi } from "../lib/hooks";
import { usePrefs } from "../lib/prefs";
import { fmtCost, fmtDuration, fmtInt, fmtTime } from "../lib/format";
import type { Checkpoint, Run } from "../lib/types";
import { AgentLink, DemoBadge, Empty, ErrorBox, EventLink, Loading, Section, Table } from "../components/ui";
import { RunsTable } from "./Runs";

interface AgentRow {
  agent_id: string;
  runs: number;
  active_runs: number;
  failed_runs: number;
  errors: number;
  tokens: number;
  estimated_cost: string;
  last_seen: string | null;
  is_demo: boolean;
}

export function AgentsPage() {
  const { includeDemo } = usePrefs();
  const q = useApi<{ items: AgentRow[] }>("/agents", { limit: 200 });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;
  const items = q.data!.items.filter((a) => includeDemo || !a.is_demo);
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Agents</h1>
      <Section title={`${items.length} agent(s)`}>
        {items.length === 0 ? <Empty>No agents have reported events yet.</Empty> : (
          <Table head={["Agent", "Runs", "Active", "Failed", "Errors", "Tokens", "Est. cost", "Last seen"]} testId="agents-table">
            {items.map((a) => (
              <tr key={a.agent_id}>
                <td className="td"><AgentLink agentId={a.agent_id} /><DemoBadge show={a.is_demo} /></td>
                <td className="td">{fmtInt(a.runs)}</td>
                <td className="td">{fmtInt(a.active_runs)}</td>
                <td className="td">{fmtInt(a.failed_runs)}</td>
                <td className="td">{fmtInt(a.errors)}</td>
                <td className="td">{fmtInt(a.tokens)}</td>
                <td className="td">{fmtCost(a.estimated_cost)}</td>
                <td className="td whitespace-nowrap">{fmtTime(a.last_seen)}</td>
              </tr>
            ))}
          </Table>
        )}
      </Section>
    </div>
  );
}

interface AgentDetail {
  agent_id: string;
  runs: Run[];
  tools: Array<{ tool_name: string; calls: number; failed: number; avg_ms: number | null }>;
  lifecycle: Array<{ event_id: string; event_type: string; occurred_at: string; producer_id: string }>;
}

export function AgentDetailPage() {
  const { agentId = "" } = useParams();
  const q = useApi<AgentDetail>(`/agents/${encodeURIComponent(agentId)}`);
  const cps = useApi<{ items: Checkpoint[] }>("/checkpoints", { agent_id: agentId, limit: 20 });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;
  const d = q.data!;
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Agent: {d.agent_id}<DemoBadge show={d.runs.some((r) => r.is_demo)} /></h1>
      <Section title="Recent runs"><RunsTable runs={d.runs} /></Section>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Tools used">
          {d.tools.length === 0 ? <Empty>No tool calls.</Empty> : (
            <Table head={["Tool", "Calls", "Failed", "Avg duration"]}>
              {d.tools.map((t) => (
                <tr key={t.tool_name}>
                  <td className="td mono">{t.tool_name}</td>
                  <td className="td">{fmtInt(t.calls)}</td>
                  <td className={`td ${t.failed ? "text-rose-700" : ""}`}>{fmtInt(t.failed)}</td>
                  <td className="td">{fmtDuration(t.avg_ms)}</td>
                </tr>
              ))}
            </Table>
          )}
        </Section>
        <Section title="Lifecycle events">
          {d.lifecycle.length === 0 ? <Empty>No AGENT_STARTED / AGENT_STOPPED events.</Empty> : (
            <Table head={["When", "Event", "Producer"]}>
              {d.lifecycle.map((e) => (
                <tr key={e.event_id}>
                  <td className="td whitespace-nowrap">{fmtTime(e.occurred_at)}</td>
                  <td className="td"><EventLink eventId={e.event_id} /> <span className="text-xs">{e.event_type}</span></td>
                  <td className="td mono">{e.producer_id}</td>
                </tr>
              ))}
            </Table>
          )}
        </Section>
      </div>
      <Section title="Checkpoints">
        <CheckpointTable items={cps.data?.items ?? []} />
      </Section>
      <p className="text-xs text-slate-500">Agent: <AgentLink agentId={d.agent_id} /></p>
    </div>
  );
}

export function CheckpointTable({ items }: { items: Checkpoint[] }) {
  if (items.length === 0) return <Empty>No checkpoints recorded.</Empty>;
  return (
    <>
      <Table head={["Checkpoint", "Created", "Run", "State version", "Storage ref", "Integrity hash", "Restorable"]} testId="checkpoints-table">
        {items.map((c) => (
          <tr key={c.event_id}>
            <td className="td mono">{c.checkpoint_id}</td>
            <td className="td whitespace-nowrap">{fmtTime(c.created_at)}</td>
            <td className="td mono">{c.run_id.slice(0, 10)}</td>
            <td className="td">{c.state_version ?? "—"}</td>
            <td className="td mono max-w-[16rem] truncate" title={c.storage_ref ?? ""}>{c.storage_ref ?? "—"}</td>
            <td className="td mono max-w-[10rem] truncate" title={c.integrity_hash ?? ""}>{c.integrity_hash ?? "—"}</td>
            <td className="td text-xs text-slate-600" title={c.restore_note}>not claimed</td>
          </tr>
        ))}
      </Table>
      <p className="mt-2 text-xs text-slate-500">{items[0].restore_note}</p>
    </>
  );
}
