import { useState } from "react";
import { useApi } from "../lib/hooks";
import { usePrefs } from "../lib/prefs";
import { fmtCost, fmtInt } from "../lib/format";
import type { CostRow } from "../lib/types";
import { AgentLink, Empty, ErrorBox, Loading, RunLink, Section, Table } from "../components/ui";

interface Costs {
  window_days: number;
  is_estimate: boolean;
  currencies: string[];
  note: string;
  by_agent: Array<CostRow & { agent_id: string }>;
  by_model: Array<CostRow & { provider: string | null; model_name: string | null }>;
  by_run: Array<CostRow & { run_id: string; agent_id: string }>;
  by_day: Array<CostRow & { day: string }>;
}

/** Simple dependency-free SVG bar chart. Values are plain numbers derived from decimal strings. */
export function BarChart({ data, label, format, color = "#4f46e5" }: {
  data: Array<{ x: string; y: number }>; label: string; format: (v: number) => string; color?: string;
}) {
  if (data.length === 0) return <Empty>No data.</Empty>;
  const w = 640, h = 160, pad = 24;
  const max = Math.max(...data.map((d) => d.y), 0) || 1;
  const bw = (w - pad * 2) / data.length;
  return (
    <figure>
      <svg viewBox={`0 0 ${w} ${h + 20}`} className="w-full" role="img" aria-label={label}>
        <line x1={pad} y1={h} x2={w - pad} y2={h} stroke="#cbd5e1" />
        {data.map((d, i) => {
          const bh = (d.y / max) * (h - pad);
          return (
            <g key={d.x}>
              <rect x={pad + i * bw + 1} y={h - bh} width={Math.max(1, bw - 2)} height={bh} fill={color}>
                <title>{`${d.x}: ${format(d.y)}`}</title>
              </rect>
              {(data.length <= 14 || i % Math.ceil(data.length / 10) === 0) && (
                <text x={pad + i * bw + bw / 2} y={h + 14} fontSize="9" textAnchor="middle" fill="#64748b">{d.x.slice(5, 10)}</text>
              )}
            </g>
          );
        })}
        <text x={pad} y={12} fontSize="10" fill="#64748b">max {format(max)}</text>
      </svg>
      <figcaption className="text-xs text-slate-500">{label}</figcaption>
    </figure>
  );
}

function UsageSource({ r }: { r: CostRow }) {
  const s = r.usage_source;
  return <span className="text-xs text-slate-600" title="provider-reported / locally estimated / unknown">{s.provider_reported} / {s.estimated} / {s.unknown}</span>;
}

export function CostsPage() {
  const { includeDemo } = usePrefs();
  const [days, setDays] = useState(30);
  const q = useApi<Costs>("/costs", { since_days: days, include_demo: includeDemo });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;
  const d = q.data!;
  const cur = d.currencies.length === 1 ? d.currencies[0] : d.currencies.length ? d.currencies.join("+") : "USD";
  const total = d.by_day.reduce((acc, r) => acc + Number(r.estimated_cost), 0);
  const unpriced = d.by_day.reduce((acc, r) => acc + r.unpriced_calls, 0);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-xl font-semibold">Costs (estimated)</h1>
        <select className="input ml-auto" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Window">
          {[1, 7, 30, 90, 365].map((n) => <option key={n} value={n}>Last {n} day(s)</option>)}
        </select>
      </div>
      <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm" data-testid="cost-note">
        <strong>Estimates only.</strong> {d.note} {d.currencies.length > 1 && "Multiple currencies are present and are not converted."}
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <div className="card"><div className="text-xs text-slate-500">Estimated total</div><div className="text-2xl font-semibold">{fmtCost(total, cur)}</div></div>
        <div className="card"><div className="text-xs text-slate-500">Unpriced model calls</div><div className="text-2xl font-semibold">{fmtInt(unpriced)}</div></div>
        <div className="card"><div className="text-xs text-slate-500">Input tokens</div><div className="text-2xl font-semibold">{fmtInt(d.by_day.reduce((a, r) => a + r.input_tokens, 0))}</div></div>
        <div className="card"><div className="text-xs text-slate-500">Output tokens</div><div className="text-2xl font-semibold">{fmtInt(d.by_day.reduce((a, r) => a + r.output_tokens, 0))}</div></div>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Estimated cost over time">
          <BarChart label="Estimated cost per day" data={d.by_day.map((r) => ({ x: r.day, y: Number(r.estimated_cost) }))} format={(v) => fmtCost(v, cur)} />
        </Section>
        <Section title="Token usage trend">
          <BarChart label="Input + output tokens per day" color="#0d9488" data={d.by_day.map((r) => ({ x: r.day, y: r.input_tokens + r.output_tokens }))} format={(v) => fmtInt(v)} />
        </Section>
      </div>
      <Section title="By model">
        {d.by_model.length === 0 ? <Empty>No model calls.</Empty> : (
          <Table head={["Provider / model", "Calls", "Input", "Output", "Cached", "Est. cost", "Unpriced", "Usage source (reported/est./unknown)"]} testId="cost-by-model">
            {d.by_model.map((r) => (
              <tr key={`${r.provider}/${r.model_name}`}>
                <td className="td mono">{r.provider ?? "?"}/{r.model_name ?? "?"}</td>
                <td className="td">{fmtInt(r.calls)}</td><td className="td">{fmtInt(r.input_tokens)}</td><td className="td">{fmtInt(r.output_tokens)}</td><td className="td">{fmtInt(r.cached_tokens)}</td>
                <td className="td">{fmtCost(r.estimated_cost, cur)}</td><td className="td">{fmtInt(r.unpriced_calls)}</td><td className="td"><UsageSource r={r} /></td>
              </tr>
            ))}
          </Table>
        )}
      </Section>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="By agent">
          {d.by_agent.length === 0 ? <Empty>No data.</Empty> : (
            <Table head={["Agent", "Calls", "Tokens", "Est. cost", "Unpriced"]}>
              {d.by_agent.map((r) => (
                <tr key={r.agent_id}><td className="td"><AgentLink agentId={r.agent_id} /></td><td className="td">{fmtInt(r.calls)}</td>
                  <td className="td">{fmtInt(r.input_tokens + r.output_tokens)}</td><td className="td">{fmtCost(r.estimated_cost, cur)}</td><td className="td">{fmtInt(r.unpriced_calls)}</td></tr>
              ))}
            </Table>
          )}
        </Section>
        <Section title="Top runs by estimated cost">
          {d.by_run.length === 0 ? <Empty>No data.</Empty> : (
            <Table head={["Run", "Agent", "Calls", "Tokens", "Est. cost"]}>
              {d.by_run.map((r) => (
                <tr key={r.run_id}><td className="td"><RunLink runId={r.run_id} /></td><td className="td"><AgentLink agentId={r.agent_id} /></td><td className="td">{fmtInt(r.calls)}</td>
                  <td className="td">{fmtInt(r.input_tokens + r.output_tokens)}</td><td className="td">{fmtCost(r.estimated_cost, cur)}</td></tr>
              ))}
            </Table>
          )}
        </Section>
      </div>
    </div>
  );
}
