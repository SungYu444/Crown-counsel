import { useSearchParams } from "react-router-dom";
import { InboxPanel } from "../components/InboxPanel";

export function InboxPage() {
  const [params] = useSearchParams();
  const agentId = params.get("agent") || undefined;
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">Inbox</h1>
        <p className="text-sm text-slate-600">
          Talk to any registered agent from one place. Agents poll or receive webhooks via the Control Gateway.
        </p>
      </div>
      <InboxPanel agentId={agentId} />
    </div>
  );
}
