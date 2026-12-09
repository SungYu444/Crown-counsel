import { useState } from "react";
import { useApi } from "../lib/hooks";
import { fmtDuration, fmtInt, fmtTime } from "../lib/format";
import { AgentLink, Empty, ErrorBox, EventLink, Loading, RunLink, Section, Table } from "../components/ui";

interface ToolRow { tool_name: string; calls: number; failed: number; failure_rate: number; avg_ms: number | null; p95_ms: number | null; max_ms: number | null; runs: number }
interface OpenCall { event_id: string; tool_name: string; run_id: string; agent_id: string; started_at: string }

const WINDOWS: Array<[number, string]> = [[1, "1 hour"], [24, "24 hours"], [168, "7 days"], [720, "30 days"]];

export function ToolCallsPage() {
  const [hours, setHours] = useState(168);
  const q = useApi<{ items: ToolRow[]; open_calls: OpenCall[] }>("/tool-calls", { since_hours: hours });
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-xl font-semibold">Tool calls</h1>
        <select className="input ml-auto" value={hours} onChange={(e) => setHours(Number(e.target.value))} aria-label="Time window">
          {WINDOWS.map(([h, l]) => <option key={h} value={h}>Last {l}</option>)}
        </select>
      </div>
      {q.isLoading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (
        <>
          <Section title="By tool (completed or failed calls)">
            {q.data!.items.length === 0 ? <Empty>No tool calls in this window.</Empty> : (
              <Table head={["Tool", "Calls", "Failed", "Failure rate", "Avg", "p95", "Max", "Runs"]} testId="tools-table">
                {q.data!.items.map((t) => (
                  <tr key={t.tool_name}>
                    <td className="td mono">{t.tool_name}</td>
                    <td className="td">{fmtInt(t.calls)}</td>
                    <td className={`td ${t.failed ? "text-rose-700" : ""}`}>{fmtInt(t.failed)}</td>
                    <td className="td">
                      <div className="flex items-center gap-2">
                        <div className="h-2 w-20 rounded bg-slate-100"><div className="h-2 rounded bg-rose-500" style={{ width: `${Math.round(t.failure_rate * 100)}%` }} /></div>
                        {(t.failure_rate * 100).toFixed(0)}%
                      </div>
                    </td>
                    <td className="td">{fmtDuration(t.avg_ms)}</td>
                    <td className="td">{fmtDuration(t.p95_ms)}</td>
                    <td className="td">{fmtDuration(t.max_ms)}</td>
                    <td className="td">{fmtInt(t.runs)}</td>
                  </tr>
                ))}
              </Table>
            )}
          </Section>
          <Section title="Open tool calls (started, no end event yet)">
            {q.data!.open_calls.length === 0 ? <Empty>None.</Empty> : (
              <Table head={["Started", "Tool", "Agent", "Run", "Start event"]}>
                {q.data!.open_calls.map((c) => (
                  <tr key={c.event_id}>
                    <td className="td whitespace-nowrap">{fmtTime(c.started_at)}</td>
                    <td className="td mono">{c.tool_name}</td>
                    <td className="td"><AgentLink agentId={c.agent_id} /></td>
                    <td className="td"><RunLink runId={c.run_id} /></td>
                    <td className="td"><EventLink eventId={c.event_id} /></td>
                  </tr>
                ))}
              </Table>
            )}
            <p className="mt-2 text-xs text-slate-500">An open call may still be running, or its end event may have been lost. See the run for its derived status.</p>
          </Section>
        </>
      )}
    </div>
  );
}
