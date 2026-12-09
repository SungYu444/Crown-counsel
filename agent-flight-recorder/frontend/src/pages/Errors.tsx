import { useState } from "react";
import { useApi, useCursorPages } from "../lib/hooks";
import { fmtTime } from "../lib/format";
import type { Detection, EventSummary } from "../lib/types";
import { AgentLink, CursorPager, Empty, ErrorBox, EventLink, Loading, RunLink, Section, Table } from "../components/ui";
import { DetectionList } from "./RunDetail";

interface ErrGroup { error_type: string | null; event_type: string; count: number; last_seen: string }

export function ErrorsPage() {
  const [errorType, setErrorType] = useState<string>("");
  const [showSuppressed, setShowSuppressed] = useState(false);
  const errs = useCursorPages<EventSummary>("/errors", { error_type: errorType || undefined, limit: 50 });
  const groups = (errs.data as unknown as { groups?: ErrGroup[] } | undefined)?.groups ?? [];
  const dets = useApi<{ items: Detection[] }>("/detections", { include_suppressed: showSuppressed, limit: 100 });

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Errors & alerts</h1>
      <Section title="Rule-based detections" actions={
        <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={showSuppressed} onChange={(e) => setShowSuppressed(e.target.checked)} /> include suppressed</label>}>
        {dets.isLoading ? <Loading /> : dets.error ? <ErrorBox error={dets.error} /> : (
          <>
            <DetectionList items={dets.data!.items} />
            {dets.data!.items.length > 0 && (
              <p className="mt-2 text-xs text-slate-500">Detections are deterministic rules over recorded events. Each cites its evidence events. Runs: {Array.from(new Set(dets.data!.items.map((d) => d.run_id))).slice(0, 10).map((r) => <span key={r} className="mr-1"><RunLink runId={r} /></span>)}</p>
            )}
          </>
        )}
      </Section>
      <Section title="Error groups">
        {groups.length === 0 ? <Empty>No errors recorded.</Empty> : (
          <div className="flex flex-wrap gap-2">
            <button className={`btn ${!errorType ? "ring-2 ring-indigo-400" : ""}`} onClick={() => setErrorType("")}>All</button>
            {groups.map((g) => (
              <button key={`${g.error_type}-${g.event_type}`} className={`btn ${errorType === g.error_type ? "ring-2 ring-indigo-400" : ""}`}
                onClick={() => g.error_type && setErrorType(g.error_type)} title={`last seen ${fmtTime(g.last_seen)}`}>
                <span className="text-rose-700">{g.error_type ?? "(no type)"}</span>
                <span className="text-xs text-slate-500">{g.event_type}</span>
                <span className="rounded bg-slate-100 px-1 text-xs">{g.count}</span>
              </button>
            ))}
          </div>
        )}
      </Section>
      <Section title="Error and warning events (newest first)">
        {errs.isLoading ? <Loading /> : errs.error ? <ErrorBox error={errs.error} /> : errs.data!.items.length === 0 ? <Empty>None.</Empty> : (
          <Table head={["When", "Event", "Agent", "Run", "Where", "Error"]} testId="errors-table">
            {errs.data!.items.map((e) => (
              <tr key={e.event_id}>
                <td className="td whitespace-nowrap">{fmtTime(e.occurred_at)}</td>
                <td className="td"><EventLink eventId={e.event_id} /><div className="text-xs text-slate-500">{e.event_type}</div></td>
                <td className="td"><AgentLink agentId={e.agent_id} /></td>
                <td className="td"><RunLink runId={e.run_id} /></td>
                <td className="td mono">{e.tool_name ?? e.model_name ?? e.name ?? "—"}</td>
                <td className="td"><span className="font-medium text-rose-700">{e.error_type ?? ""}</span>
                  <div className="max-w-md whitespace-pre-wrap break-words text-xs text-slate-700">{e.error_message ?? ""}</div></td>
              </tr>
            ))}
          </Table>
        )}
        <CursorPager hasPrev={errs.hasPrev} nextCursor={errs.data?.next_cursor} onPrev={errs.prev} onNext={errs.next} />
      </Section>
    </div>
  );
}
