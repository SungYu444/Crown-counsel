import { Link } from "react-router-dom";
import { useApi } from "../lib/hooks";
import { usePrefs } from "../lib/prefs";
import { fmtCost, fmtInt, fmtTime, shortId } from "../lib/format";
import { AgentLink, DemoBadge, Empty, ErrorBox, Loading, Section, Table } from "../components/ui";

interface SessionRow {
  session_id: string;
  runs: number;
  agents: string[];
  first_event_at: string | null;
  last_event_at: string | null;
  errors: number;
  estimated_cost: string;
  is_demo: boolean;
}

export function SessionsPage() {
  const { includeDemo } = usePrefs();
  const q = useApi<{ items: SessionRow[] }>("/sessions", { limit: 200 });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;
  const items = q.data!.items.filter((s) => includeDemo || !s.is_demo);
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Sessions</h1>
      <Section title={`${items.length} recent session(s)`}>
        {items.length === 0 ? <Empty>No sessions.</Empty> : (
          <Table head={["Session", "Agents", "Runs", "Errors", "Est. cost", "First event", "Last event"]}>
            {items.map((s) => (
              <tr key={s.session_id}>
                <td className="td">
                  <Link className="link mono" to={`/runs?session_id=${encodeURIComponent(s.session_id)}`} title={s.session_id}>
                    {shortId(s.session_id, 14)}
                  </Link>
                  <DemoBadge show={s.is_demo} />
                </td>
                <td className="td">{s.agents.map((a) => <div key={a}><AgentLink agentId={a} /></div>)}</td>
                <td className="td">{fmtInt(s.runs)}</td>
                <td className="td">{fmtInt(s.errors)}</td>
                <td className="td">{fmtCost(s.estimated_cost)}</td>
                <td className="td whitespace-nowrap">{fmtTime(s.first_event_at)}</td>
                <td className="td whitespace-nowrap">{fmtTime(s.last_event_at)}</td>
              </tr>
            ))}
          </Table>
        )}
      </Section>
    </div>
  );
}
