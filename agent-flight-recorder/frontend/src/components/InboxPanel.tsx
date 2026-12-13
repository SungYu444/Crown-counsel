import { FormEvent, useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiGet, apiSend, ApiError } from "../lib/api";
import { fmtTime } from "../lib/format";

interface ChatMessage {
  id: string;
  thread_id: string;
  agent_id: string;
  direction: string;
  role: string;
  content: string;
  message_type: string;
  delivery_status: string;
  created_at: string;
}

interface Thread {
  id: string;
  agent_id: string;
  title: string | null;
  preview?: string | null;
  last_message_at?: string | null;
}

export function InboxPanel({
  agentId,
  compact = false,
}: {
  agentId?: string;
  compact?: boolean;
}) {
  const client = useQueryClient();
  const [threadId, setThreadId] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);

  const threadsQ = useQuery({
    queryKey: ["chat-threads", agentId ?? "all"],
    queryFn: () =>
      apiGet<{ threads: Thread[] }>("/chat/threads", agentId ? { agent_id: agentId } : undefined),
  });

  useEffect(() => {
    const threads = threadsQ.data?.threads ?? [];
    if (!threadId && threads.length > 0) {
      const match = agentId
        ? threads.find((t) => t.agent_id === agentId) ?? threads[0]
        : threads[0];
      setThreadId(match.id);
    }
  }, [threadsQ.data, threadId, agentId]);

  const messagesQ = useQuery({
    queryKey: ["chat-messages", threadId],
    enabled: !!threadId,
    queryFn: () =>
      apiGet<{ messages: ChatMessage[] }>(`/chat/threads/${threadId}/messages`),
    refetchInterval: 4000,
  });

  const send = useMutation({
    mutationFn: async () => {
      if (!agentId && !threadId) throw new Error("Pick an agent first");
      const targetAgent =
        agentId ||
        threadsQ.data?.threads.find((t) => t.id === threadId)?.agent_id;
      if (!targetAgent) throw new Error("No agent selected");
      return apiSend<{ thread_id: string; message: ChatMessage }>("POST", "/chat/send", {
        agent_id: targetAgent,
        content: text.trim(),
        thread_id: threadId,
        message_type: "chat",
      });
    },
    onSuccess: (data) => {
      setText("");
      setError(null);
      setThreadId(data.thread_id);
      client.invalidateQueries({ queryKey: ["chat-threads"] });
      client.invalidateQueries({ queryKey: ["chat-messages"] });
    },
    onError: (err) => {
      setError(err instanceof ApiError ? err.message : (err as Error).message);
    },
  });

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!text.trim() || send.isPending) return;
    send.mutate();
  };

  const messages = messagesQ.data?.messages ?? [];
  const threads = threadsQ.data?.threads ?? [];

  return (
    <div className={`inbox-panel ${compact ? "inbox-panel--compact" : ""}`}>
      {!compact && (
        <div className="inbox-panel__threads">
          <h3 className="text-sm font-semibold">Threads</h3>
          {threads.length === 0 ? (
            <p className="text-xs text-slate-500">No conversations yet.</p>
          ) : (
            <ul className="space-y-1">
              {threads.map((t) => (
                <li key={t.id}>
                  <button
                    type="button"
                    className={`inbox-thread ${threadId === t.id ? "inbox-thread--active" : ""}`}
                    onClick={() => setThreadId(t.id)}
                  >
                    <span className="font-medium">{t.agent_id}</span>
                    <span className="block truncate text-xs text-slate-500">
                      {t.preview || t.title || "—"}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div className="inbox-panel__chat">
        <div className="inbox-panel__messages" data-testid="chat-messages">
          {!threadId && messages.length === 0 ? (
            <p className="text-sm text-slate-500">
              {agentId
                ? "Say hello — a thread will be created."
                : "Select a thread or open an agent from the Floor."}
            </p>
          ) : (
            messages.map((m) => (
              <div
                key={m.id}
                className={`chat-bubble chat-bubble--${m.direction}`}
              >
                <div className="chat-bubble__meta">
                  {m.role} · {fmtTime(m.created_at)}
                  {m.direction === "outbound" ? ` · ${m.delivery_status}` : ""}
                </div>
                <div className="chat-bubble__body">{m.content}</div>
              </div>
            ))
          )}
        </div>
        <form className="inbox-panel__compose" onSubmit={onSubmit}>
          <input
            className="input flex-1"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={agentId ? `Message ${agentId}…` : "Message…"}
            disabled={!agentId && !threadId}
          />
          <button className="btn-primary" type="submit" disabled={send.isPending || !text.trim()}>
            {send.isPending ? "Sending…" : "Send"}
          </button>
        </form>
        {error && (
          <p className="mt-1 text-xs text-rose-700" role="alert">
            {error}
            {error.toLowerCase().includes("chat") || error.toLowerCase().includes("scope")
              ? " — dashboard key needs the chat scope."
              : ""}
          </p>
        )}
      </div>
    </div>
  );
}
