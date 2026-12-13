import { FormEvent, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { apiGet, apiSend, ApiError } from "../lib/api";
import { Empty, ErrorBox, Loading, Section, Table } from "../components/ui";
import { fmtTime } from "../lib/format";

interface RegAgent {
  agent_id: string;
  display_name: string;
  runtime: string;
  role: string;
  parent_agent_id: string | null;
  status: string;
  activity?: string;
  description?: string | null;
  last_heartbeat_at?: string | null;
  last_activity_at?: string | null;
}

const RUNTIMES = ["hermes", "vps", "cursor", "custom", "echo"] as const;
const ROLES = ["solo", "supervisor", "worker"] as const;

export function RegistryPage() {
  const client = useQueryClient();
  const q = useQuery({
    queryKey: ["registry-agents"],
    queryFn: () => apiGet<{ agents: RegAgent[]; count: number }>("/registry/agents"),
  });
  const [form, setForm] = useState({
    agent_id: "",
    display_name: "",
    runtime: "hermes",
    role: "solo",
    parent_agent_id: "",
    description: "",
    webhook_url: "",
  });
  const [error, setError] = useState<string | null>(null);

  const create = useMutation({
    mutationFn: () =>
      apiSend("POST", "/registry/agents", {
        agent_id: form.agent_id.trim(),
        display_name: form.display_name.trim() || form.agent_id.trim(),
        runtime: form.runtime,
        role: form.role,
        parent_agent_id: form.parent_agent_id.trim() || null,
        description: form.description.trim() || null,
        connector_config: form.webhook_url.trim()
          ? { webhook_url: form.webhook_url.trim() }
          : {},
      }),
    onSuccess: () => {
      setError(null);
      setForm((f) => ({ ...f, agent_id: "", display_name: "", description: "", webhook_url: "" }));
      client.invalidateQueries({ queryKey: ["registry-agents"] });
      client.invalidateQueries({ queryKey: ["/registry/floor"] });
    },
    onError: (err) => {
      setError(err instanceof ApiError ? err.message : (err as Error).message);
    },
  });

  const remove = useMutation({
    mutationFn: (id: string) => apiSend("DELETE", `/registry/agents/${id}`),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["registry-agents"] });
      client.invalidateQueries({ queryKey: ["/registry/floor"] });
    },
  });

  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;

  const agents = q.data!.agents;

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!form.agent_id.trim()) return;
    create.mutate();
  };

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">Agent Registry</h1>
        <p className="text-sm text-slate-600">
          Register Hermes, VPS, Cursor, and custom agents so they appear on the Floor and in the Inbox.
          Creating agents requires an API key with the <code>admin</code> scope.
        </p>
      </div>

      <Section title="Registered agents">
        {agents.length === 0 ? (
          <Empty>No agents registered yet.</Empty>
        ) : (
          <Table head={["Agent", "Runtime", "Role", "Parent", "Activity", "Last seen", ""]}>
            {agents.map((a) => (
              <tr key={a.agent_id}>
                <td className="td">
                  <div className="font-medium">{a.display_name}</div>
                  <div className="mono text-slate-500">{a.agent_id}</div>
                </td>
                <td className="td">{a.runtime}</td>
                <td className="td">{a.role}</td>
                <td className="td mono">{a.parent_agent_id ?? "—"}</td>
                <td className="td">{a.activity ?? a.status}</td>
                <td className="td whitespace-nowrap">
                  {fmtTime(a.last_activity_at || a.last_heartbeat_at || null)}
                </td>
                <td className="td space-x-2">
                  <Link className="link" to={`/?agent=${encodeURIComponent(a.agent_id)}`}>Floor</Link>
                  <Link className="link" to={`/inbox?agent=${encodeURIComponent(a.agent_id)}`}>Chat</Link>
                  <button
                    type="button"
                    className="link text-rose-700"
                    onClick={() => {
                      if (confirm(`Unregister ${a.agent_id}?`)) remove.mutate(a.agent_id);
                    }}
                  >
                    Remove
                  </button>
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Section>

      <Section title="Register agent">
        <form className="grid max-w-2xl gap-3 md:grid-cols-2" onSubmit={onSubmit}>
          <label className="text-sm">
            Agent ID
            <input
              className="input mt-1 w-full"
              value={form.agent_id}
              onChange={(e) => setForm({ ...form, agent_id: e.target.value })}
              required
              placeholder="hermes-vps"
            />
          </label>
          <label className="text-sm">
            Display name
            <input
              className="input mt-1 w-full"
              value={form.display_name}
              onChange={(e) => setForm({ ...form, display_name: e.target.value })}
              placeholder="Hermes"
            />
          </label>
          <label className="text-sm">
            Runtime
            <select
              className="input mt-1 w-full"
              value={form.runtime}
              onChange={(e) => setForm({ ...form, runtime: e.target.value })}
            >
              {RUNTIMES.map((r) => (
                <option key={r} value={r}>{r}</option>
              ))}
            </select>
          </label>
          <label className="text-sm">
            Role
            <select
              className="input mt-1 w-full"
              value={form.role}
              onChange={(e) => setForm({ ...form, role: e.target.value })}
            >
              {ROLES.map((r) => (
                <option key={r} value={r}>{r}</option>
              ))}
            </select>
          </label>
          <label className="text-sm">
            Parent agent ID (workers)
            <input
              className="input mt-1 w-full"
              value={form.parent_agent_id}
              onChange={(e) => setForm({ ...form, parent_agent_id: e.target.value })}
              placeholder="optional"
            />
          </label>
          <label className="text-sm">
            Webhook URL (optional)
            <input
              className="input mt-1 w-full"
              value={form.webhook_url}
              onChange={(e) => setForm({ ...form, webhook_url: e.target.value })}
              placeholder="Leave blank. Hermes polls for messages."
            />
          </label>
          <label className="text-sm md:col-span-2">
            Description
            <input
              className="input mt-1 w-full"
              value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })}
            />
          </label>
          {error && <div className="md:col-span-2 text-sm text-rose-700" role="alert">{error}</div>}
          <p className="md:col-span-2 text-xs text-slate-500">
            Hermes does not need a webhook. Leave that box empty, then run the bridge on the VPS. It will poll Crown Counsel and post replies back.
          </p>
          <div className="md:col-span-2">
            <button className="btn-primary" type="submit" disabled={create.isPending}>
              {create.isPending ? "Saving…" : "Register"}
            </button>
          </div>
        </form>
      </Section>
    </div>
  );
}
