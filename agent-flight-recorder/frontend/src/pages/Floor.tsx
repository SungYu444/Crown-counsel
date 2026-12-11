import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useApi } from "../lib/hooks";
import { ErrorBox, Loading } from "../components/ui";
import { InboxPanel } from "../components/InboxPanel";

export type FloorActivity = "idle" | "thinking" | "tool" | "waiting" | "error" | "offline";

export interface FloorWorker {
  agent_id: string;
  display_name: string;
  runtime: string;
  role: string;
  parent_agent_id: string | null;
  avatar_hue: number;
  activity: FloorActivity;
  description?: string | null;
  active_run?: {
    run_id: string;
    name: string | null;
    status: string;
    orchestration_id: string | null;
    parent_run_id: string | null;
    role?: string | null;
  } | null;
}

interface FloorData {
  workers: FloorWorker[];
  orchestrations: Array<{ orchestration_id: string; agent_ids: string[] }>;
  server_time: string;
}

function lanes(workers: FloorWorker[]) {
  return {
    supervisors: workers.filter((w) => w.role === "supervisor"),
    workers: workers.filter((w) => w.role === "worker"),
    solos: workers.filter((w) => w.role !== "supervisor" && w.role !== "worker"),
  };
}

function FloorLane({
  title,
  workers,
  selectedId,
  onSelect,
}: {
  title: string;
  workers: FloorWorker[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  if (workers.length === 0) return null;
  return (
    <section className="floor-lane" aria-label={title}>
      <h2 className="floor-lane__title">{title}</h2>
      <div className="floor-lane__row">
        {workers.map((w) => (
          <WorkerAvatar
            key={w.agent_id}
            worker={w}
            selected={selectedId === w.agent_id}
            onSelect={() => onSelect(w.agent_id)}
          />
        ))}
      </div>
    </section>
  );
}

const ACTIVITY_LABEL: Record<FloorActivity, string> = {
  idle: "idle",
  thinking: "thinking",
  tool: "using tools",
  waiting: "waiting",
  error: "error",
  offline: "offline",
};

function WorkerAvatar({
  worker,
  selected,
  onSelect,
}: {
  worker: FloorWorker;
  selected: boolean;
  onSelect: () => void;
}) {
  const activity = worker.activity || "offline";
  return (
    <button
      type="button"
      className={`floor-worker floor-worker--${activity} ${selected ? "floor-worker--selected" : ""}`}
      style={{ ["--hue" as string]: worker.avatar_hue }}
      onClick={onSelect}
      aria-label={`${worker.display_name} (${ACTIVITY_LABEL[activity]})`}
    >
      <span className="floor-worker__body" aria-hidden>
        <span className="floor-worker__head" />
        <span className="floor-worker__torso" />
        <span className="floor-worker__legs">
          <span />
          <span />
        </span>
        {activity === "tool" && <span className="floor-worker__spark" />}
        {activity === "thinking" && <span className="floor-worker__dots">···</span>}
      </span>
      <span className="floor-worker__label">
        <span className="floor-worker__name">{worker.display_name}</span>
        <span className="floor-worker__meta">
          {worker.runtime} · {ACTIVITY_LABEL[activity]}
        </span>
      </span>
    </button>
  );
}

export function FloorPage() {
  const q = useApi<FloorData>("/registry/floor", undefined, { refetchInterval: 4000 });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const grouped = useMemo(
    () => (q.data ? lanes(q.data.workers) : { supervisors: [], workers: [], solos: [] }),
    [q.data],
  );
  const selected = q.data?.workers.find((w) => w.agent_id === selectedId) ?? null;

  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;

  const workers = q.data!.workers;

  return (
    <div className="floor-page">
      <header className="floor-page__header">
        <div>
          <p className="floor-page__eyebrow">Crown Counsel</p>
          <h1 className="floor-page__title">Agent Floor</h1>
          <p className="floor-page__sub">
            Live workers across Hermes, VPS, and Cursor. Click one to chat.
          </p>
        </div>
        <div className="floor-page__actions">
          <Link className="btn" to="/inbox">Inbox</Link>
          <Link className="btn" to="/registry">Registry</Link>
          <Link className="btn" to="/overview">Ops overview</Link>
        </div>
      </header>

      <div className="floor-layout">
        <div className="floor-stage" data-testid="agent-floor">
          <div className="floor-stage__grid" aria-hidden />
          {workers.length === 0 ? (
            <div className="floor-empty">
              <p>No agents registered yet.</p>
              <Link className="btn-primary" to="/registry">Register an agent</Link>
            </div>
          ) : (
            <>
              <FloorLane title="Supervisors" workers={grouped.supervisors} selectedId={selectedId} onSelect={setSelectedId} />
              <FloorLane title="Workers" workers={grouped.workers} selectedId={selectedId} onSelect={setSelectedId} />
              <FloorLane title="Agents" workers={grouped.solos} selectedId={selectedId} onSelect={setSelectedId} />
            </>
          )}
          {(q.data!.orchestrations || []).map((o) => (
            <div key={o.orchestration_id} className="floor-orch-badge">
              orch {o.orchestration_id.slice(0, 8)} · {o.agent_ids.length} agents
            </div>
          ))}
        </div>

        <aside className="floor-side">
          {selected ? (
            <>
              <div className="floor-side__card">
                <h2>{selected.display_name}</h2>
                <p className="text-sm text-slate-600">
                  {selected.runtime} · {selected.role}
                  {selected.parent_agent_id ? ` · reports to ${selected.parent_agent_id}` : ""}
                </p>
                <p className="mt-2 text-sm">
                  Status: <strong>{ACTIVITY_LABEL[selected.activity]}</strong>
                </p>
                {selected.active_run && (
                  <p className="mt-1 text-sm">
                    Run:{" "}
                    <Link className="link" to={`/runs/${selected.active_run.run_id}`}>
                      {selected.active_run.name || selected.active_run.run_id}
                    </Link>
                  </p>
                )}
                {selected.description && (
                  <p className="mt-2 text-sm text-slate-600">{selected.description}</p>
                )}
              </div>
              <InboxPanel agentId={selected.agent_id} compact />
            </>
          ) : (
            <div className="floor-side__card">
              <h2>Pick a worker</h2>
              <p className="text-sm text-slate-600">
                {workers.length} registered. Select an avatar to open chat and run context.
              </p>
              <ul className="mt-3 space-y-1 text-sm">
                {workers.map((w) => (
                  <li key={w.agent_id}>
                    <button type="button" className="link" onClick={() => setSelectedId(w.agent_id)}>
                      {w.display_name}
                    </button>
                    <span className="text-slate-500"> · {ACTIVITY_LABEL[w.activity || "offline"]}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
