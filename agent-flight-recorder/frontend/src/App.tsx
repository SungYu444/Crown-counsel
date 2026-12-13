import { useState, type FormEvent } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { apiGet, ApiError, clearKey, getKey, setKey } from "./lib/api";
import { useLiveUpdates } from "./lib/sse";
import { usePrefs } from "./lib/prefs";
import { FloorPage } from "./pages/Floor";
import { OverviewPage } from "./pages/Overview";
import { AgentsPage, AgentDetailPage } from "./pages/Agents";
import { SessionsPage } from "./pages/Sessions";
import { RunsPage } from "./pages/Runs";
import { RunDetailPage } from "./pages/RunDetail";
import { ToolCallsPage } from "./pages/ToolCalls";
import { ErrorsPage } from "./pages/Errors";
import { CostsPage } from "./pages/Costs";
import { ApprovalsPage } from "./pages/Approvals";
import { SearchPage, EventPage } from "./pages/Search";
import { SettingsPage } from "./pages/Settings";
import { InboxPage } from "./pages/Inbox";
import { RegistryPage } from "./pages/Registry";

const NAV: Array<[string, string]> = [
  ["/", "Floor"],
  ["/inbox", "Inbox"],
  ["/registry", "Registry"],
  ["/overview", "Ops overview"],
  ["/agents", "Agents"],
  ["/sessions", "Sessions"],
  ["/runs", "Runs"],
  ["/tools", "Tool calls"],
  ["/errors", "Errors & alerts"],
  ["/costs", "Costs"],
  ["/approvals", "Approvals & checkpoints"],
  ["/search", "Search"],
  ["/settings", "Settings"],
];

export function KeyGate({ onReady }: { onReady: () => void }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!value.trim()) return;
    setBusy(true);
    setError(null);
    setKey(value);
    try {
      await apiGet("/overview", { include_demo: false });
      onReady();
    } catch (err) {
      clearKey();
      setError(err instanceof ApiError && (err.status === 401 || err.status === 403)
        ? "This key was rejected or lacks the read scope."
        : `Could not reach the API: ${(err as Error).message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <form onSubmit={submit} className="card w-full max-w-md space-y-3">
        <h1 className="text-lg font-semibold">Crown Counsel</h1>
        <p className="text-sm text-slate-600">
          Enter an API key with <code>read</code> (and <code>chat</code> to message agents,
          <code className="ml-1">admin</code> to manage the registry). Create one with
          <code className="mx-1 rounded bg-slate-100 px-1">
            afr-admin create-key --name dashboard --scopes read,chat,admin
          </code>.
          The key is kept in this tab&apos;s session storage only.
        </p>
        <label className="block text-sm font-medium" htmlFor="api-key">API key</label>
        <input
          id="api-key"
          type="password"
          autoComplete="off"
          className="input w-full"
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
        {error && <div role="alert" className="text-sm text-rose-700">{error}</div>}
        <button className="btn-primary" type="submit" disabled={busy}>{busy ? "Checking…" : "Continue"}</button>
      </form>
    </div>
  );
}

function LiveIndicator({ status }: { status: string }) {
  const color = status === "live" ? "bg-emerald-500" : status === "connecting" ? "bg-amber-400" : "bg-slate-400";
  return (
    <span className="flex items-center gap-1 text-xs text-slate-300" data-testid="live-status" title="Server-Sent Events connection">
      <span className={`inline-block h-2 w-2 rounded-full ${color}`} /> {status}
    </span>
  );
}

function Shell({ onLogout }: { onLogout: () => void }) {
  const client = useQueryClient();
  const live = useLiveUpdates(client, true);
  const { includeDemo, setIncludeDemo } = usePrefs();
  const [menuOpen, setMenuOpen] = useState(false);

  return (
    <div className="min-h-screen md:flex">
      <aside className="bg-[#1a2e28] text-slate-100 md:min-h-screen md:w-56 md:shrink-0">
        <div className="flex items-center justify-between px-4 py-3">
          <div>
            <div className="text-sm font-bold tracking-wide">Crown Counsel</div>
            <div className="text-[10px] uppercase tracking-wider text-teal-200/80">Agent HQ</div>
            <LiveIndicator status={live} />
          </div>
          <button className="rounded px-2 py-1 text-sm ring-1 ring-slate-600 md:hidden" onClick={() => setMenuOpen((v) => !v)} aria-expanded={menuOpen} aria-label="Toggle navigation">
            Menu
          </button>
        </div>
        <nav className={`${menuOpen ? "block" : "hidden"} px-2 pb-3 md:block`}>
          {NAV.map(([to, label]) => (
            <NavLink
              key={to}
              to={to}
              end={to === "/"}
              onClick={() => setMenuOpen(false)}
              className={({ isActive }) =>
                `block rounded px-3 py-1.5 text-sm ${isActive ? "bg-teal-900/60 font-medium text-white" : "text-slate-300 hover:bg-teal-950/50"}`}
            >
              {label}
            </NavLink>
          ))}
          <div className="mt-4 border-t border-teal-900 px-3 pt-3 text-xs text-slate-300">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={includeDemo} onChange={(e) => setIncludeDemo(e.target.checked)} />
              Include demo data
            </label>
            <button className="mt-3 underline" onClick={onLogout}>Forget API key</button>
          </div>
        </nav>
      </aside>
      <main className="min-w-0 flex-1 p-4 md:p-6">
        <Routes>
          <Route path="/" element={<FloorPage />} />
          <Route path="/inbox" element={<InboxPage />} />
          <Route path="/registry" element={<RegistryPage />} />
          <Route path="/overview" element={<OverviewPage />} />
          <Route path="/agents" element={<AgentsPage />} />
          <Route path="/agents/:agentId" element={<AgentDetailPage />} />
          <Route path="/sessions" element={<SessionsPage />} />
          <Route path="/runs" element={<RunsPage />} />
          <Route path="/runs/:runId" element={<RunDetailPage />} />
          <Route path="/tools" element={<ToolCallsPage />} />
          <Route path="/errors" element={<ErrorsPage />} />
          <Route path="/costs" element={<CostsPage />} />
          <Route path="/approvals" element={<ApprovalsPage />} />
          <Route path="/search" element={<SearchPage />} />
          <Route path="/events/:eventId" element={<EventPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="*" element={<div className="text-sm">Page not found.</div>} />
        </Routes>
      </main>
    </div>
  );
}

export function App() {
  const [hasKey, setHasKey] = useState(() => !!getKey());
  const client = useQueryClient();
  if (!hasKey) return <KeyGate onReady={() => setHasKey(true)} />;
  return (
    <Shell
      onLogout={() => {
        clearKey();
        client.clear();
        setHasKey(false);
      }}
    />
  );
}
