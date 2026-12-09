import { Link, useSearchParams } from "react-router-dom";
import { useCursorPages } from "../lib/hooks";
import { usePrefs } from "../lib/prefs";
import { fmtCost, fmtDuration, fmtInt, fmtTime } from "../lib/format";
import type { Run } from "../lib/types";
import { AgentLink, CursorPager, DemoBadge, Empty, ErrorBox, Loading, RunLink, Section, StatusBadge, Table } from "../components/ui";

const STATUSES = ["", "running", "completed", "failed", "interrupted", "unknown"];

export function RunsTable({ runs }: { runs: Run[] }) {
  if (runs.length === 0) return <Empty>No runs match.</Empty>;
  return (
    <Table head={["Run", "Agent", "Name", "Status", "Started", "Duration", "Tools", "Models", "Errors", "Est. cost"]} testId="runs-table">
      {runs.map((r) => (
        <tr key={r.run_id}>
          <td className="td"><RunLink runId={r.run_id} /><DemoBadge show={r.is_demo} /></td>
          <td className="td"><AgentLink agentId={r.agent_id} /></td>
          <td className="td max-w-[14rem] truncate" title={r.name ?? ""}>
            {r.name ? <Link className="link" to={`/runs/${encodeURIComponent(r.run_id)}`}>{r.name}</Link> : "—"}
          </td>
          <td className="td"><StatusBadge status={r.status} /></td>
          <td className="td whitespace-nowrap">
            {r.start_missing ? <span className="text-amber-700" title="RUN_STARTED was never received">start missing</span> : fmtTime(r.started_at)}
          </td>
          <td className="td">{fmtDuration(r.duration_ms)}</td>
          <td className="td">{fmtInt(r.tool_call_count)}</td>
          <td className="td">{fmtInt(r.model_call_count)}</td>
          <td className={`td ${r.error_count ? "text-rose-700" : ""}`}>{fmtInt(r.error_count)}</td>
          <td className="td">{fmtCost(r.estimated_cost)}</td>
        </tr>
      ))}
    </Table>
  );
}

export function RunsPage() {
  const [sp, setSp] = useSearchParams();
  const { includeDemo } = usePrefs();
  const filters = {
    agent_id: sp.get("agent_id") ?? undefined,
    session_id: sp.get("session_id") ?? undefined,
    status: sp.get("status") ?? undefined,
    include_demo: includeDemo,
    limit: 50,
  };
  const q = useCursorPages<Run>("/runs", filters);
  const set = (k: string, v: string) => {
    const next = new URLSearchParams(sp);
    if (v) next.set(k, v);
    else next.delete(k);
    setSp(next);
  };
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Runs</h1>
      <div className="flex flex-wrap gap-2">
        <input className="input" placeholder="Agent id" defaultValue={filters.agent_id}
          onKeyDown={(e) => e.key === "Enter" && set("agent_id", (e.target as HTMLInputElement).value)} />
        <input className="input" placeholder="Session id" defaultValue={filters.session_id}
          onKeyDown={(e) => e.key === "Enter" && set("session_id", (e.target as HTMLInputElement).value)} />
        <select className="input" value={filters.status ?? ""} onChange={(e) => set("status", e.target.value)} aria-label="Status filter">
          {STATUSES.map((s) => <option key={s} value={s}>{s || "any status"}</option>)}
        </select>
      </div>
      <Section title="Runs (newest first)">
        {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : <RunsTable runs={q.data!.items} />}
        <CursorPager hasPrev={q.hasPrev} nextCursor={q.data?.next_cursor} onPrev={q.prev} onNext={q.next} />
      </Section>
    </div>
  );
}
