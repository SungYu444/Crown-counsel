import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { JsonView, StatusBadge } from "../components/ui";
import { KeyGate } from "../App";
import { RunDetailPage } from "../pages/RunDetail";
import { Replay } from "../components/Replay";
import { setKey } from "../lib/api";
import { Gantt } from "../components/Gantt";
import type { SpanNode } from "../lib/types";

function wrap(ui: ReactNode, path = "/") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

type Handler = (url: URL, init?: RequestInit) => unknown;
function mockFetch(routes: Record<string, Handler>) {
  const calls: Array<{ url: string; headers: Record<string, string> }> = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const url = new URL(input, "http://localhost");
    calls.push({ url: url.toString(), headers: (init?.headers ?? {}) as Record<string, string> });
    const key = Object.keys(routes).find((p) => url.pathname === p);
    if (!key) return new Response(JSON.stringify({ error: { code: "not_found", message: "nope" } }), { status: 404 });
    const body = routes[key](url, init);
    if (body instanceof Response) return body;
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  return calls;
}

const ev = (i: number, type: string, extra: Record<string, unknown> = {}) => ({
  event_id: `00000000-0000-4000-8000-00000000000${i}`, schema_version: "1.0", agent_id: "a1", session_id: "s1",
  run_id: "run-1", trace_id: "t", span_id: "sp", parent_span_id: null, event_type: type, kind: "run",
  is_known_type: true, status: "info", occurred_at: `2024-01-01T00:00:0${i}Z`, ingested_at: "2024-01-01T00:00:10Z",
  sequence_number: i, producer_id: "p", name: null, duration_ms: null, error_type: null, error_message: null,
  tool_name: null, model_name: null, provider: null, input_tokens: null, output_tokens: null, cached_tokens: null,
  usage_source: null, reported_cost: null, computed_cost: null, computed_cost_currency: null, approval_id: null,
  checkpoint_id: null, attempt: null, retry_of_span_id: null, metadata: {}, position: i, ...extra,
});

beforeEach(() => {
  vi.unstubAllGlobals();
});

describe("security: untrusted content", () => {
  it("renders recorded payloads as inert text", () => {
    const payload = { note: '<img src=x onerror="alert(1)"><script>alert(2)</script>' };
    const { container } = render(<JsonView value={payload} />);
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
    expect(container.textContent).toContain("<img src=x");
  });
});

describe("StatusBadge", () => {
  it("explains that unknown is not a confirmed crash", () => {
    render(<StatusBadge status="unknown" />);
    expect(screen.getByTestId("status-badge")).toHaveAttribute("title", expect.stringContaining("not a confirmed crash"));
  });
});

describe("KeyGate", () => {
  it("rejects a key the API refuses and does not keep it", async () => {
    mockFetch({ "/api/overview": () => new Response(JSON.stringify({ error: { code: "unauthorized", message: "bad" } }), { status: 401 }) });
    const onReady = vi.fn();
    wrap(<KeyGate onReady={onReady} />);
    await userEvent.type(screen.getByLabelText("API key"), "afr_bad");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("rejected");
    expect(onReady).not.toHaveBeenCalled();
    expect(sessionStorage.getItem("afr.apiKey")).toBeNull();
  });

  it("accepts a valid key and sends it as a bearer token", async () => {
    const calls = mockFetch({ "/api/overview": () => ({}) });
    const onReady = vi.fn();
    wrap(<KeyGate onReady={onReady} />);
    await userEvent.type(screen.getByLabelText("API key"), "afr_good");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(onReady).toHaveBeenCalled());
    expect(calls[0].headers.Authorization).toBe("Bearer afr_good");
  });
});

const RUN = {
  run_id: "run-1", agent_id: "a1", session_id: "s1", trace_id: "t", name: "research", status: "failed",
  started_at: "2024-01-01T00:00:00Z", ended_at: "2024-01-01T00:00:05Z", start_missing: false,
  first_event_at: "2024-01-01T00:00:00Z", last_event_at: "2024-01-01T00:00:05Z", duration_ms: 5000,
  event_count: 6, error_count: 1, tool_call_count: 1, model_call_count: 0, input_tokens: 0, output_tokens: 0,
  cached_tokens: 0, estimated_cost: "0.000000", unpriced_model_calls: 0, terminal_event_type: "RUN_FAILED",
  terminal_event_id: null, interrupted_evidence_event_id: null, is_demo: true,
  detections: [{ id: 1, rule_id: "repeated_tool_failure", run_id: "run-1", agent_id: "a1", severity: "high", title: "git_search failed 3 times",
    explanation: "3 identical failures", suggestion: "check credentials", evidence_event_ids: ["00000000-0000-4000-8000-000000000003"],
    details: {}, detected_at: "2024-01-01T00:00:06Z", last_seen_at: "2024-01-01T00:00:06Z", suppressed_by: null }],
  approvals: [], checkpoints: [],
};

const span = (id: string, kind: string, extra: Record<string, unknown> = {}, children: unknown[] = []) => ({
  span_id: id, parent_span_id: null, kind, name: id, tool_name: null, model_name: null, status: "completed",
  start_event_id: null, end_event_id: null, start_time: "2024-01-01T00:00:00Z", end_time: "2024-01-01T00:00:05Z",
  duration_ms: 5000, start_missing: false, missing: false, attempt: null, retry_of_span_id: null, error_type: null,
  error_message: null, point_event_ids: [], anomalies: [], children, ...extra,
});

const TREE = {
  ordering: { method: "producer_sequence", multi_producer: false, gaps: [], truncated: false },
  events: [], span_count: 3, retries: [], anomalies: [],
  roots: [span("root", "run", { status: "failed" }, [
    span("search", "tool_call", { tool_name: "git_search", status: "failed", error_type: "AuthError", error_message: "<b>denied</b>" }),
    span("open-tool", "tool_call", { tool_name: "slow_tool", status: "interrupted", end_time: null, duration_ms: null,
      anomalies: [{ type: "never_completed", detail: "run ended while span was open" }] }),
  ])],
};

describe("RunDetailPage", () => {
  it("renders nested spans, incomplete spans, demo label, and evidence-backed detections", async () => {
    setKey("k");
    mockFetch({
      "/api/runs/run-1": () => RUN,
      "/api/runs/run-1/tree": () => TREE,
      "/api/meta/event-types": () => ({ event_types: [] }),
    });
    wrap(<Routes><Route path="/runs/:runId" element={<RunDetailPage />} /></Routes>, "/runs/run-1");
    const tree = await screen.findByTestId("span-tree");
    expect(within(tree).getByText("git_search")).toBeInTheDocument();
    expect(within(tree).getByText("never_completed")).toBeInTheDocument();
    expect(screen.getByText("demo")).toBeInTheDocument();

    await userEvent.click(within(tree).getByText("git_search"));
    const detail = screen.getByTestId("span-detail");
    expect(detail).toHaveTextContent("AuthError");
    expect(detail.querySelector("b")).toBeNull(); // error text is not interpreted as HTML

    await userEvent.click(screen.getByRole("tab", { name: /Alerts/ }));
    const dets = screen.getByTestId("detections");
    expect(dets).toHaveTextContent("repeated_tool_failure");
    expect(within(dets).getByRole("link", { name: /00000000/ })).toHaveAttribute("href", "/events/00000000-0000-4000-8000-000000000003");
  });
});

describe("Replay", () => {
  it("steps through recorded events without calling anything but the read-only timeline", async () => {
    setKey("k");
    const items = [ev(0, "RUN_STARTED"), ev(1, "TOOL_CALL_STARTED", { tool_name: "git_search" }), ev(2, "TOOL_CALL_FAILED", { tool_name: "git_search", error_type: "AuthError" }), ev(5, "RUN_FAILED")];
    const calls = mockFetch({
      "/api/runs/run-1/timeline": () => ({
        run_id: "run-1", status: "failed", total: items.length, offset: 0, items, multi_producer: false, truncated: false,
        gaps: [{ producer_id: "p", after_sequence: 2, before_sequence: 5, missing_count: 2, after_event_id: items[2].event_id, before_event_id: items[3].event_id }],
      }),
    });
    wrap(<Replay runId="run-1" eventTypes={["RUN_STARTED"]} />);
    expect(await screen.findByTestId("replay-current-type")).toHaveTextContent("RUN_STARTED");
    expect(screen.getByTestId("replay-position")).toHaveTextContent("Event 1 of 4");

    await userEvent.click(screen.getByRole("button", { name: "Step forward" }));
    await userEvent.click(screen.getByRole("button", { name: "Step forward" }));
    expect(screen.getByTestId("replay-current-type")).toHaveTextContent("TOOL_CALL_FAILED");
    await userEvent.click(screen.getByRole("button", { name: "Step backward" }));
    expect(screen.getByTestId("replay-current-type")).toHaveTextContent("TOOL_CALL_STARTED");

    expect(screen.getByTestId("replay-gap")).toHaveTextContent("2 event(s) missing");

    await userEvent.type(screen.getByLabelText("Jump to event"), "4{enter}");
    expect(screen.getByTestId("replay-current-type")).toHaveTextContent("RUN_FAILED");

    // Replay is read-only: only GET timeline requests were made.
    for (const c of calls) expect(new URL(c.url).pathname).toBe("/api/runs/run-1/timeline");
  });
});

describe("Gantt", () => {
  const node = (id: string, status: string, start: string, end: string | null, children: unknown[] = []) => ({
    span_id: id, parent_span_id: null, kind: "tool_call", name: id, tool_name: null, model_name: null, status,
    start_event_id: null, end_event_id: null, start_time: start, end_time: end, duration_ms: null,
    start_missing: false, missing: false, attempt: null, retry_of_span_id: null, error_type: null,
    error_message: null, input_tokens: null, output_tokens: null, cost: null, point_event_ids: [],
    anomalies: [], children, open_for_ms: null,
  });

  it("does not extend interrupted open spans beyond the last observed event", () => {
    const roots = [node("root", "interrupted", "2024-01-01T00:00:00Z", null, [
      node("done", "completed", "2024-01-01T00:00:00Z", "2024-01-01T00:00:10Z"),
    ])] as unknown as SpanNode[];
    render(<Gantt roots={roots} onSelect={() => {}} selected={null} />);
    // Axis ends at the last recorded time (10 s), not at "now".
    expect(screen.getByTestId("gantt")).toHaveTextContent("10.0 s");
  });
});
