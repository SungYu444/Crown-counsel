import { useApi } from "../lib/hooks";
import { fmtTime } from "../lib/format";
import { Empty, ErrorBox, JsonView, Loading, Section, Table } from "../components/ui";

interface Settings {
  thresholds: Record<string, number>;
  limits: Record<string, number>;
  retention_days: number;
  detection: { enabled: boolean; interval_s: number };
  environment: string;
}
interface Rules { rules: Array<{ rule_id: string; description: string }>; suppressions: Array<Record<string, unknown>> }
interface Pricing { items: Array<{ id: number; provider: string; model: string; currency: string; effective_from: string; input_per_mtok: string; output_per_mtok: string; cached_input_per_mtok: string | null; source: string | null }> }

export function SettingsPage() {
  const s = useApi<Settings>("/settings");
  const rules = useApi<Rules>("/rules");
  const pricing = useApi<Pricing>("/pricing");
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Settings</h1>
      <p className="text-sm text-slate-600">
        Read-only view of server configuration. Thresholds and limits are set through environment variables (see <code>.env.example</code>).
        Pricing and suppressions are changed with an admin key via the admin API or <code>afr-admin</code>; every change is audit-logged.
      </p>
      {s.isLoading ? <Loading /> : s.error ? <ErrorBox error={s.error} /> : (
        <div className="grid gap-4 lg:grid-cols-2">
          <Section title="Detection thresholds">
            <Table head={["Setting", "Value"]}>
              {Object.entries(s.data!.thresholds).map(([k, v]) => <tr key={k}><td className="td mono">{k}</td><td className="td">{String(v)}</td></tr>)}
            </Table>
          </Section>
          <Section title="Limits & retention">
            <Table head={["Setting", "Value"]}>
              {Object.entries(s.data!.limits).map(([k, v]) => <tr key={k}><td className="td mono">{k}</td><td className="td">{String(v)}</td></tr>)}
              <tr><td className="td mono">retention_days</td><td className="td">{s.data!.retention_days}</td></tr>
              <tr><td className="td mono">detection</td><td className="td">{s.data!.detection.enabled ? `every ${s.data!.detection.interval_s}s` : "disabled"}</td></tr>
              <tr><td className="td mono">environment</td><td className="td">{s.data!.environment}</td></tr>
            </Table>
          </Section>
        </div>
      )}
      <Section title="Detection rules">
        {rules.isLoading ? <Loading /> : rules.error ? <ErrorBox error={rules.error} /> : (
          <>
            <Table head={["Rule", "Description"]} testId="rules-table">
              {rules.data!.rules.map((r) => <tr key={r.rule_id}><td className="td mono">{r.rule_id}</td><td className="td">{r.description}</td></tr>)}
            </Table>
            <h3 className="mt-4 mb-2 text-sm font-semibold">Suppressions</h3>
            {rules.data!.suppressions.length === 0 ? <Empty>No suppressions.</Empty> : <JsonView value={rules.data!.suppressions} />}
          </>
        )}
      </Section>
      <Section title="Pricing registry">
        {pricing.isLoading ? <Loading /> : pricing.error ? <ErrorBox error={pricing.error} /> : pricing.data!.items.length === 0 ? (
          <Empty>No prices configured. Model calls will be counted as unpriced. Load prices with <code>afr-admin load-pricing FILE.yaml</code>.</Empty>
        ) : (
          <Table head={["Provider", "Model", "Currency", "Effective from", "Input / Mtok", "Output / Mtok", "Cached input / Mtok", "Source"]} testId="pricing-table">
            {pricing.data!.items.map((p) => (
              <tr key={p.id}>
                <td className="td">{p.provider}</td><td className="td mono">{p.model}</td><td className="td">{p.currency}</td>
                <td className="td whitespace-nowrap">{fmtTime(p.effective_from)}</td><td className="td">{p.input_per_mtok}</td>
                <td className="td">{p.output_per_mtok}</td><td className="td">{p.cached_input_per_mtok ?? "—"}</td><td className="td text-xs">{p.source ?? "—"}</td>
              </tr>
            ))}
          </Table>
        )}
      </Section>
    </div>
  );
}
