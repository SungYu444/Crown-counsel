import { useState } from "react";
import { useApi } from "../lib/hooks";
import { fmtDuration, fmtTime } from "../lib/format";
import type { Approval, Checkpoint } from "../lib/types";
import { AgentLink, Empty, ErrorBox, EventLink, Loading, RunLink, Section, StatusBadge, Table } from "../components/ui";
import { CheckpointTable } from "./Agents";

export function ApprovalsTable({ items }: { items: Approval[] }) {
  if (items.length === 0) return <Empty>No approval events recorded.</Empty>;
  return (
    <Table head={["Approval", "State", "Requested action", "Agent", "Run", "Requested", "Decided", "Wait", "Evidence"]} testId="approvals-table">
      {items.map((a) => (
        <tr key={a.approval_id}>
          <td className="td mono">{a.approval_id}</td>
          <td className="td"><StatusBadge status={a.state} /></td>
          <td className="td">{a.requested_action ?? "—"}{a.request_missing && <div className="text-xs text-amber-700">request event not received</div>}</td>
          <td className="td"><AgentLink agentId={a.agent_id} /></td>
          <td className="td"><RunLink runId={a.run_id} /></td>
          <td className="td whitespace-nowrap">{fmtTime(a.requested_at)}</td>
          <td className="td whitespace-nowrap">{fmtTime(a.decided_at)}</td>
          <td className="td">{fmtDuration(a.wait_ms)}{a.state === "PENDING" && a.wait_ms != null && " (so far)"}</td>
          <td className="td">
            {a.request_event_id && <EventLink eventId={a.request_event_id} />} {a.decision_event_id && <EventLink eventId={a.decision_event_id} />}
          </td>
        </tr>
      ))}
    </Table>
  );
}

const STATES = ["", "PENDING", "APPROVED", "DENIED", "EXPIRED", "CANCELLED"];

export function ApprovalsPage() {
  const [state, setState] = useState("");
  const ap = useApi<{ items: Approval[]; note: string }>("/approvals", { state: state || undefined, limit: 100 });
  const cp = useApi<{ items: Checkpoint[] }>("/checkpoints", { limit: 100 });
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Approvals & checkpoints</h1>
      <Section title="Approval requests" actions={
        <select className="input" value={state} onChange={(e) => setState(e.target.value)} aria-label="Approval state">
          {STATES.map((s) => <option key={s} value={s}>{s || "any state"}</option>)}
        </select>}>
        <div className="mb-3 rounded-md bg-violet-50 p-2 text-xs text-violet-900">
          Read-only. The flight recorder is not an approval authority. These records reflect what agents reported;
          approving or denying must happen in the agent's own approval controls.
        </div>
        {ap.isLoading ? <Loading /> : ap.error ? <ErrorBox error={ap.error} /> : <ApprovalsTable items={ap.data!.items} />}
      </Section>
      <Section title="Checkpoints (metadata only)">
        {cp.isLoading ? <Loading /> : cp.error ? <ErrorBox error={cp.error} /> : <CheckpointTable items={cp.data!.items} />}
      </Section>
    </div>
  );
}
