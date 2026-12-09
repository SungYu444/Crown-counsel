import { useEffect, useMemo, useReducer, useState } from "react";
import { apiGet } from "../lib/api";
import { useApi } from "../lib/hooks";
import { fmtDuration, fmtTime } from "../lib/format";
import { initialReplay, pageOffsetFor, REPLAY_PAGE, replayReducer } from "../lib/replay";
import type { EventSummary, Gap, Timeline } from "../lib/types";
import { EventFields } from "./EventDetail";
import { ErrorBox, Loading, StatusBadge } from "./ui";

const SPEEDS = [250, 500, 1000, 2000];

/** Moves through the recorded sequence only. Nothing is re-executed. */
export function Replay({ runId, eventTypes }: { runId: string; eventTypes: string[] }) {
  const [state, dispatch] = useReducer(replayReducer, initialReplay);
  const [typeFilter, setTypeFilter] = useState<string[]>([]);
  const [speed, setSpeed] = useState(1000);
  const [jumpText, setJumpText] = useState("");
  const [jumpError, setJumpError] = useState<string | null>(null);

  const offset = pageOffsetFor(state.index);
  const q = useApi<Timeline>(`/runs/${encodeURIComponent(runId)}/timeline`, {
    offset, limit: REPLAY_PAGE, event_type: typeFilter.length ? typeFilter : undefined,
  });

  const total = q.data?.total ?? 0;
  useEffect(() => { if (q.data) dispatch({ type: "total", total: q.data.total }); }, [q.data]);

  const changeFilter = (next: string[], index = 0) => {
    setTypeFilter(next);
    dispatch({ type: "jump", index, force: true });
  };

  useEffect(() => {
    if (!state.playing) return;
    const t = setInterval(() => dispatch({ type: "tick" }), speed);
    return () => clearInterval(t);
  }, [state.playing, speed]);

  const items = q.data?.items ?? [];
  const current: EventSummary | undefined = q.data && !q.isPlaceholderData && q.data.offset === offset ? items[state.index - offset] : undefined;
  const gapsAfter = useMemo(() => {
    const m = new Map<string, Gap>();
    (q.data?.gaps ?? []).forEach((g) => m.set(g.after_event_id, g));
    return m;
  }, [q.data?.gaps]);
  const prevEvent = state.index - offset > 0 ? items[state.index - offset - 1] : undefined;
  const sincePrev = current && prevEvent ? Date.parse(current.occurred_at) - Date.parse(prevEvent.occurred_at) : null;

  const jump = async () => {
    setJumpError(null);
    const t = jumpText.trim();
    if (!t) return;
    if (/^\d+$/.test(t)) {
      dispatch({ type: "jump", index: Number(t) - 1 });
      return;
    }
    // Treat as an event id: find its position in the unfiltered order.
    try {
      const r = await apiGet<Timeline>(`/runs/${encodeURIComponent(runId)}/timeline`, { q: t, limit: 5 });
      const hit = r.items.find((e) => e.event_id === t);
      if (!hit || hit.position === undefined) { setJumpError("Event not found in this run."); return; }
      changeFilter([], hit.position);
    } catch (e) {
      setJumpError((e as Error).message);
    }
  };

  return (
    <div className="space-y-3" data-testid="replay">
      <div className="rounded-md bg-sky-50 p-2 text-xs text-sky-900">
        Read-only replay of recorded events. Tools are not re-executed, model calls are not re-run, and no external action is repeated.
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <button className="btn" onClick={() => dispatch({ type: "prev" })} disabled={state.index <= 0} aria-label="Step backward">◀ Step</button>
        {state.playing
          ? <button className="btn-primary" onClick={() => dispatch({ type: "pause" })}>❚❚ Pause</button>
          : <button className="btn-primary" onClick={() => dispatch({ type: "play" })} disabled={total === 0}>▶ Play</button>}
        <button className="btn" onClick={() => dispatch({ type: "next" })} disabled={state.index >= total - 1} aria-label="Step forward">Step ▶</button>
        <select className="input" value={speed} onChange={(e) => setSpeed(Number(e.target.value))} aria-label="Playback interval">
          {SPEEDS.map((s) => <option key={s} value={s}>{s} ms / event</option>)}
        </select>
        <span className="text-sm" data-testid="replay-position">Event {total ? state.index + 1 : 0} of {total}</span>
        <input className="input w-56" placeholder="Jump: position or event id" value={jumpText}
          onChange={(e) => setJumpText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && jump()} aria-label="Jump to event" />
        <button className="btn" onClick={jump}>Jump</button>
        {jumpError && <span className="text-xs text-rose-700">{jumpError}</span>}
      </div>
      <input type="range" className="w-full" min={0} max={Math.max(0, total - 1)} value={state.index}
        onChange={(e) => dispatch({ type: "jump", index: Number(e.target.value) })} aria-label="Replay position" />
      <details className="text-sm">
        <summary className="cursor-pointer text-slate-600">Filter by event type {typeFilter.length ? `(${typeFilter.length})` : ""}</summary>
        <div className="mt-2 flex flex-wrap gap-2">
          {eventTypes.map((t) => (
            <label key={t} className="flex items-center gap-1 text-xs">
              <input type="checkbox" checked={typeFilter.includes(t)}
                onChange={(e) => changeFilter(e.target.checked ? [...typeFilter, t] : typeFilter.filter((x) => x !== t))} />
              {t}
            </label>
          ))}
        </div>
      </details>
      {q.data?.truncated && <div className="text-xs text-amber-700">This run exceeds the reconstruction limit; later events are not shown.</div>}
      {(q.data?.gaps.length ?? 0) > 0 && <div className="text-xs text-amber-700">{q.data!.gaps.length} sequence gap(s) detected: some events were never received. Gaps are shown, not filled in.</div>}
      {q.error && <ErrorBox error={q.error} />}
      <div className="grid gap-3 lg:grid-cols-[22rem_1fr]">
        <ol className="max-h-[32rem] overflow-auto rounded border border-slate-200 text-xs" data-testid="replay-list">
          {items.map((e, i) => {
            const idx = offset + i;
            const gap = gapsAfter.get(e.event_id);
            return (
              <li key={e.event_id}>
                <button
                  className={`flex w-full items-center gap-2 px-2 py-1 text-left ${idx === state.index ? "bg-indigo-100 font-semibold" : idx < state.index ? "text-slate-500" : ""} hover:bg-slate-50`}
                  onClick={() => dispatch({ type: "jump", index: idx })}
                >
                  <span className="w-8 text-right text-slate-400">{idx + 1}</span>
                  <span className="truncate">{e.event_type}</span>
                  <span className="ml-auto truncate text-slate-500">{e.tool_name ?? e.model_name ?? e.name ?? ""}</span>
                </button>
                {gap && <div className="bg-amber-50 px-2 py-0.5 text-amber-800" data-testid="replay-gap">⚠ gap: {gap.missing_count} event(s) missing from producer {gap.producer_id ?? "?"}</div>}
              </li>
            );
          })}
        </ol>
        <div className="card min-w-0">
          {q.isLoading || q.isPlaceholderData ? <Loading /> : !current ? <div className="text-sm text-slate-500">No events.</div> : (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-semibold" data-testid="replay-current-type">{current.event_type}</span>
                <StatusBadge status={current.status} />
                <span className="text-xs text-slate-500">{fmtTime(current.occurred_at)}</span>
                {sincePrev !== null && <span className="text-xs text-slate-500">+{fmtDuration(sincePrev)} since previous</span>}
              </div>
              <EventFields e={current} />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
