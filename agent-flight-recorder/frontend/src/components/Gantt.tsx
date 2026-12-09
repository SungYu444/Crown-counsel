import type { SpanNode } from "../lib/types";
import { fmtDuration } from "../lib/format";
import { flatten, spanLabel } from "../lib/tree";

const BAR: Record<string, string> = {
  completed: "bg-emerald-500",
  failed: "bg-rose-500",
  running: "bg-sky-500",
  interrupted: "bg-amber-500",
  unknown: "bg-slate-400",
};

const MAX_ROWS = 400;

/** Nested spans on a shared time axis. Open spans have a hatched end: running spans are
 * drawn to "now" (capped), interrupted/unknown spans only to the last observed event so
 * the chart never implies activity that was not recorded. */
export function Gantt({ roots, onSelect, selected }: { roots: SpanNode[]; onSelect: (n: SpanNode) => void; selected: string | null }) {
  const rows = flatten(roots, MAX_ROWS);
  const now = Date.now();
  const times = rows.flatMap(({ node }) => {
    const s = node.start_time ? Date.parse(node.start_time) : NaN;
    const e = node.end_time ? Date.parse(node.end_time) : NaN;
    return [s, e].filter((x) => !Number.isNaN(x));
  });
  if (times.length === 0) return <div className="text-sm text-slate-500">No timing data.</div>;
  const t0 = Math.min(...times);
  const t1Recorded = Math.max(...times);
  const hasRunning = rows.some(({ node }) => node.start_time && !node.end_time && node.status === "running");
  const t1 = hasRunning ? Math.max(t1Recorded, Math.min(now, t1Recorded + 60_000)) : t1Recorded;
  const span = Math.max(1, t1 - t0);

  return (
    <div className="overflow-x-auto" data-testid="gantt">
      <div className="mb-1 flex justify-between text-[10px] text-slate-500"><span>0</span><span>{fmtDuration(span)}</span></div>
      <div className="min-w-[640px] space-y-0.5">
        {rows.map(({ node, depth }) => {
          const s = node.start_time ? Date.parse(node.start_time) : node.end_time ? Date.parse(node.end_time) : t0;
          const e = node.end_time ? Date.parse(node.end_time) : node.status === "running" ? t1 : t1Recorded;
          const left = ((s - t0) / span) * 100;
          const width = Math.max(0.4, ((e - s) / span) * 100);
          const open = !node.end_time;
          return (
            <button
              key={node.span_id}
              onClick={() => onSelect(node)}
              className={`grid w-full grid-cols-[14rem_1fr] items-center gap-2 rounded text-left ${selected === node.span_id ? "bg-indigo-50" : "hover:bg-slate-50"}`}
              title={`${spanLabel(node)} — ${node.status} — ${fmtDuration(node.duration_ms)}`}
            >
              <span className="truncate text-xs" style={{ paddingLeft: depth * 10 }}>{spanLabel(node)}</span>
              <span className="relative block h-4">
                <span
                  className={`absolute top-0.5 h-3 rounded-sm ${BAR[node.status] ?? BAR.unknown} ${open ? "opacity-60" : ""}`}
                  style={{ left: `${left}%`, width: `${Math.min(width, 100 - left)}%`,
                           backgroundImage: open ? "repeating-linear-gradient(45deg, transparent 0 4px, rgba(255,255,255,.6) 4px 8px)" : undefined }}
                />
              </span>
            </button>
          );
        })}
      </div>
      {rows.length >= MAX_ROWS && <div className="mt-2 text-xs text-amber-700">Showing the first {MAX_ROWS} spans.</div>}
      <div className="mt-2 flex flex-wrap gap-3 text-[11px] text-slate-600">
        {Object.entries(BAR).map(([k, c]) => <span key={k} className="flex items-center gap-1"><span className={`inline-block h-2 w-3 ${c}`} />{k}</span>)}
        <span>hatched = no end event recorded (drawn to the last observed event; running spans to now)</span>
      </div>
    </div>
  );
}
