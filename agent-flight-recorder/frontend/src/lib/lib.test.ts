import { describe, expect, it } from "vitest";
import { parseSse } from "./sse";
import { initialReplay, pageOffsetFor, replayReducer } from "./replay";
import { buildQuery } from "./api";
import { fmtCost, fmtDuration } from "./format";
import { filterTree, flatten } from "./tree";
import type { SpanNode } from "./types";

describe("parseSse", () => {
  it("parses complete frames and keeps the partial remainder", () => {
    const { messages, rest } = parseSse('retry: 3000\n\ndata: {"type":"hello"}\n\n: keepalive\n\ndata: {"type":"ev');
    expect(messages).toEqual([{ type: "hello" }]);
    expect(rest).toBe('data: {"type":"ev');
    const second = parseSse(rest + 'ents","count":2}\n\n');
    expect(second.messages).toEqual([{ type: "events", count: 2 }]);
    expect(second.rest).toBe("");
  });

  it("handles CRLF and ignores malformed JSON", () => {
    const { messages } = parseSse('data: not-json\r\n\r\ndata: {"type":"resync"}\r\n\r\n');
    expect(messages).toEqual([{ type: "resync" }]);
  });
});

describe("replayReducer", () => {
  const withTotal = replayReducer(initialReplay, { type: "total", total: 3 });

  it("steps forward and backward within bounds", () => {
    let s = replayReducer(withTotal, { type: "prev" });
    expect(s.index).toBe(0);
    s = replayReducer(s, { type: "next" });
    s = replayReducer(s, { type: "next" });
    s = replayReducer(s, { type: "next" });
    expect(s.index).toBe(2);
  });

  it("plays until the end and then stops", () => {
    let s = replayReducer(withTotal, { type: "play" });
    expect(s.playing).toBe(true);
    s = replayReducer(s, { type: "tick" });
    s = replayReducer(s, { type: "tick" });
    expect(s.index).toBe(2);
    s = replayReducer(s, { type: "tick" });
    expect(s.playing).toBe(false);
    expect(s.index).toBe(2);
    // Pressing play at the end restarts from the beginning.
    s = replayReducer(s, { type: "play" });
    expect(s.index).toBe(0);
  });

  it("pauses on manual navigation and clamps jumps", () => {
    let s = replayReducer(withTotal, { type: "play" });
    s = replayReducer(s, { type: "jump", index: 99 });
    expect(s).toMatchObject({ index: 2, playing: false });
    s = replayReducer(s, { type: "jump", index: -5 });
    expect(s.index).toBe(0);
  });

  it("forced jump defers clamping until the new total arrives", () => {
    let s = replayReducer(withTotal, { type: "jump", index: 10, force: true });
    expect(s.index).toBe(10);
    s = replayReducer(s, { type: "total", total: 50 });
    expect(s.index).toBe(10);
    s = replayReducer(s, { type: "total", total: 4 });
    expect(s.index).toBe(3);
  });

  it("does not play an empty sequence", () => {
    expect(replayReducer(initialReplay, { type: "play" }).playing).toBe(false);
  });

  it("computes page offsets", () => {
    expect(pageOffsetFor(0)).toBe(0);
    expect(pageOffsetFor(199)).toBe(0);
    expect(pageOffsetFor(200)).toBe(200);
  });
});

describe("helpers", () => {
  it("buildQuery skips empty values and repeats arrays", () => {
    expect(buildQuery({ a: "x", b: undefined, c: "", d: ["P", "Q"], e: false })).toBe("?a=x&d=P&d=Q&e=false");
    expect(buildQuery({})).toBe("");
  });

  it("formats costs and durations", () => {
    expect(fmtCost("0.000123")).toBe("0.000123 USD");
    expect(fmtCost("1.5", "EUR")).toBe("1.5000 EUR");
    expect(fmtCost(null)).toBe("—");
    expect(fmtDuration(250)).toBe("250 ms");
    expect(fmtDuration(65_000)).toBe("1m 5s");
  });
});

const node = (id: string, kind: string, name: string, children: SpanNode[] = []): SpanNode => ({
  span_id: id, parent_span_id: null, kind, name, tool_name: null, model_name: null, status: "completed",
  start_event_id: null, end_event_id: null, start_time: null, end_time: null, duration_ms: null,
  start_missing: false, missing: false, attempt: null, retry_of_span_id: null, error_type: null,
  error_message: null, point_event_ids: [], anomalies: [], children,
});

describe("tree filtering", () => {
  const roots = [node("r", "run", "root", [node("t", "task", "plan", [node("x", "tool_call", "git_search")]), node("m", "model_call", "llm")])];

  it("keeps ancestors of matching nodes", () => {
    const out = filterTree(roots, new Set(["tool_call"]), "");
    expect(flatten(out).map((f) => f.node.span_id)).toEqual(["r", "t", "x"]);
  });

  it("filters by text", () => {
    expect(flatten(filterTree(roots, new Set(), "llm")).map((f) => f.node.span_id)).toEqual(["r", "m"]);
  });
});
