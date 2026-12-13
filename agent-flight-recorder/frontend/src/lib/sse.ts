// Live updates over Server-Sent Events. EventSource cannot send an
// Authorization header, so we read the stream with fetch(). Messages only say
// "something changed"; the UI refetches with normal, bounded queries.

import { useEffect, useRef, useState } from "react";
import type { QueryClient } from "@tanstack/react-query";
import { apiUrl, authHeaders } from "./api";

export type LiveStatus = "connecting" | "live" | "offline";

export interface SseMessage {
  type?: string;
  [k: string]: unknown;
}

/** Incremental SSE parser. Returns parsed data messages and the leftover buffer. */
export function parseSse(buffer: string): { messages: SseMessage[]; rest: string } {
  const messages: SseMessage[] = [];
  const normalized = buffer.replace(/\r\n/g, "\n");
  const blocks = normalized.split("\n\n");
  const rest = blocks.pop() ?? "";
  for (const block of blocks) {
    const data = block
      .split("\n")
      .filter((l) => l.startsWith("data:"))
      .map((l) => l.slice(5).trimStart())
      .join("\n");
    if (!data) continue;
    try {
      const parsed = JSON.parse(data);
      if (parsed && typeof parsed === "object") messages.push(parsed as SseMessage);
    } catch {
      /* ignore malformed frames */
    }
  }
  return { messages, rest };
}

export function useLiveUpdates(client: QueryClient, enabled: boolean, debounceMs = 1000): LiveStatus {
  const [status, setStatus] = useState<LiveStatus>("connecting");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!enabled) return;
    const ctrl = new AbortController();
    let attempt = 0;
    let stopped = false;

    const schedule = () => {
      if (timer.current) return;
      timer.current = setTimeout(() => {
        timer.current = null;
        client.invalidateQueries();
      }, debounceMs);
    };

    const connect = async () => {
      while (!stopped) {
        setStatus("connecting");
        try {
          const resp = await fetch(apiUrl("/stream"), { headers: authHeaders(), signal: ctrl.signal });
          if (!resp.ok || !resp.body) throw new Error(`stream ${resp.status}`);
          setStatus("live");
          attempt = 0;
          const reader = resp.body.getReader();
          const decoder = new TextDecoder();
          let buf = "";
          for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            buf += decoder.decode(value, { stream: true });
            if (buf.length > 1_000_000) buf = ""; // bound memory on a misbehaving stream
            const parsed = parseSse(buf);
            buf = parsed.rest;
            if (parsed.messages.some((m) => m.type !== "hello")) schedule();
          }
        } catch {
          if (stopped) return;
        }
        setStatus("offline");
        attempt += 1;
        const delay = Math.min(30_000, 1000 * 2 ** Math.min(attempt, 5));
        await new Promise((r) => setTimeout(r, delay));
      }
    };
    connect();
    return () => {
      stopped = true;
      ctrl.abort();
      if (timer.current) clearTimeout(timer.current);
      timer.current = null;
    };
  }, [client, enabled, debounceMs]);

  return status;
}
