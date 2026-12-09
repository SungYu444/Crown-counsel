import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "../lib/api";
import { shortId } from "../lib/format";

const STATUS_STYLES: Record<string, string> = {
  running: "bg-sky-100 text-sky-800 ring-sky-300",
  completed: "bg-emerald-100 text-emerald-800 ring-emerald-300",
  ok: "bg-emerald-100 text-emerald-800 ring-emerald-300",
  failed: "bg-rose-100 text-rose-800 ring-rose-300",
  error: "bg-rose-100 text-rose-800 ring-rose-300",
  interrupted: "bg-amber-100 text-amber-900 ring-amber-300",
  unknown: "bg-slate-100 text-slate-700 ring-slate-300",
  info: "bg-slate-100 text-slate-700 ring-slate-300",
  warning: "bg-amber-100 text-amber-900 ring-amber-300",
  pending: "bg-violet-100 text-violet-800 ring-violet-300",
  approved: "bg-emerald-100 text-emerald-800 ring-emerald-300",
  denied: "bg-rose-100 text-rose-800 ring-rose-300",
  expired: "bg-slate-200 text-slate-700 ring-slate-300",
  cancelled: "bg-slate-200 text-slate-700 ring-slate-300",
  critical: "bg-rose-600 text-white ring-rose-700",
  high: "bg-rose-100 text-rose-800 ring-rose-300",
  medium: "bg-amber-100 text-amber-900 ring-amber-300",
  low: "bg-slate-100 text-slate-700 ring-slate-300",
};

const STATUS_HINT: Record<string, string> = {
  unknown: "No terminal event and no recent activity. This is not a confirmed crash.",
  interrupted: "Evidence shows the run was interrupted (for example the agent restarted).",
  running: "Recent activity was observed and no terminal event has been recorded.",
};

export function StatusBadge({ status }: { status?: string | null }) {
  const s = (status ?? "unknown").toLowerCase();
  return (
    <span
      title={STATUS_HINT[s]}
      data-testid="status-badge"
      className={`inline-block rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${STATUS_STYLES[s] ?? STATUS_STYLES.unknown}`}
    >
      {s}
    </span>
  );
}

export function DemoBadge({ show = true }: { show?: boolean }) {
  if (!show) return null;
  return (
    <span
      title="Synthetic demonstration data. Not real execution history."
      className="ml-1 inline-block rounded bg-fuchsia-100 px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-fuchsia-800 ring-1 ring-fuchsia-300"
    >
      demo
    </span>
  );
}

export function Stat({ label, value, hint, tone }: { label: string; value: ReactNode; hint?: string; tone?: string }) {
  return (
    <div className="card" title={hint}>
      <div className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</div>
      <div className={`mt-1 text-2xl font-semibold ${tone ?? ""}`}>{value}</div>
      {hint && <div className="mt-1 text-xs text-slate-500">{hint}</div>}
    </div>
  );
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return <div className="p-4 text-sm text-slate-500" role="status">{what}…</div>;
}

export function ErrorBox({ error }: { error: unknown }) {
  const msg = error instanceof ApiError ? `${error.code}: ${error.message}` : String((error as Error)?.message ?? error);
  return (
    <div role="alert" className="rounded-md border border-rose-300 bg-rose-50 p-3 text-sm text-rose-800">
      {msg}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="p-4 text-sm text-slate-500">{children}</div>;
}

export function Section({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="card">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-semibold">{title}</h2>
        {actions}
      </div>
      {children}
    </section>
  );
}

/** Recorded content is untrusted: always rendered as text, never as HTML. */
export function JsonView({ value, max = 20_000 }: { value: unknown; max?: number }) {
  let text = "";
  try {
    text = JSON.stringify(value, null, 2) ?? "";
  } catch {
    text = String(value);
  }
  if (text.length > max) text = `${text.slice(0, max)}\n… (truncated for display)`;
  return (
    <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-all rounded bg-slate-900 p-3 text-xs text-slate-100">
      {text}
    </pre>
  );
}

export function RunLink({ runId, n = 10 }: { runId: string; n?: number }) {
  return (
    <Link className="link mono" to={`/runs/${encodeURIComponent(runId)}`} title={runId}>
      {shortId(runId, n)}
    </Link>
  );
}

export function AgentLink({ agentId }: { agentId: string }) {
  return (
    <Link className="link" to={`/agents/${encodeURIComponent(agentId)}`}>
      {agentId}
    </Link>
  );
}

export function EventLink({ eventId, n = 8 }: { eventId: string; n?: number }) {
  return (
    <Link className="link mono" to={`/events/${encodeURIComponent(eventId)}`} title={eventId}>
      {shortId(eventId, n)}
    </Link>
  );
}

export function Table({ head, children, testId }: { head: string[]; children: ReactNode; testId?: string }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-200" data-testid={testId}>
        <thead>
          <tr>{head.map((h) => <th key={h} className="th">{h}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-slate-100">{children}</tbody>
      </table>
    </div>
  );
}

export function CursorPager({ hasPrev, nextCursor, onPrev, onNext }: {
  hasPrev: boolean; nextCursor?: string | null; onPrev: () => void; onNext: (c: string) => void;
}) {
  return (
    <div className="mt-3 flex items-center justify-end gap-2">
      <button className="btn" disabled={!hasPrev} onClick={onPrev}>← Newer</button>
      <button className="btn" disabled={!nextCursor} onClick={() => nextCursor && onNext(nextCursor)}>Older →</button>
    </div>
  );
}
