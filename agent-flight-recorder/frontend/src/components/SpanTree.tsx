import { useState } from "react";
import type { SpanNode } from "../lib/types";
import { fmtDuration } from "../lib/format";
import { spanLabel } from "../lib/tree";
import { EventLink, StatusBadge } from "./ui";

const KIND_STYLE: Record<string, string> = {
  run: "bg-indigo-100 text-indigo-800",
  task: "bg-sky-100 text-sky-800",
  tool_call: "bg-teal-100 text-teal-800",
  model_call: "bg-orange-100 text-orange-800",
  unknown: "bg-slate-100 text-slate-700",
};

export function KindTag({ kind }: { kind: string }) {
  return <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${KIND_STYLE[kind] ?? KIND_STYLE.unknown}`}>{kind.replace("_", " ")}</span>;
}

function SpanRow({ node, depth, selected, onSelect, defaultOpen }: {
  node: SpanNode; depth: number; selected: string | null; onSelect: (n: SpanNode) => void; defaultOpen: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const hasKids = node.children.length > 0;
  const isSel = selected === node.span_id;
  return (
    <li>
      <div
        className={`flex flex-wrap items-center gap-2 rounded px-1 py-1 ${isSel ? "bg-indigo-50 ring-1 ring-indigo-300" : "hover:bg-slate-50"}`}
        style={{ paddingLeft: `${depth * 16 + 4}px` }}
        data-testid="span-row"
      >
        <button
          className="w-5 text-slate-500"
          onClick={() => setOpen((v) => !v)}
          disabled={!hasKids}
          aria-label={open ? "Collapse" : "Expand"}
          aria-expanded={hasKids ? open : undefined}
        >
          {hasKids ? (open ? "▾" : "▸") : "·"}
        </button>
        <KindTag kind={node.kind} />
        <button className="text-left text-sm font-medium hover:underline" onClick={() => onSelect(node)}>
          {spanLabel(node)}
        </button>
        <StatusBadge status={node.status} />
        <span className="text-xs text-slate-500">{fmtDuration(node.duration_ms ?? node.open_for_ms)}</span>
        {node.attempt && node.attempt > 1 && <span className="rounded bg-amber-100 px-1 text-[10px] text-amber-900">attempt {node.attempt}</span>}
        {node.start_missing && <span className="rounded bg-amber-50 px-1 text-[10px] text-amber-800 ring-1 ring-amber-300">start missing</span>}
        {node.missing && <span className="rounded bg-amber-50 px-1 text-[10px] text-amber-800 ring-1 ring-amber-300">not recorded</span>}
        {node.anomalies.map((a, i) => (
          <span key={i} className="rounded bg-amber-50 px-1 text-[10px] text-amber-800 ring-1 ring-amber-300" title={a.detail}>{a.type}</span>
        ))}
        {node.error_type && <span className="text-xs text-rose-700">{node.error_type}</span>}
      </div>
      {hasKids && open && (
        <ul>
          {node.children.map((c) => (
            <SpanRow key={c.span_id} node={c} depth={depth + 1} selected={selected} onSelect={onSelect} defaultOpen={depth < 2} />
          ))}
        </ul>
      )}
    </li>
  );
}

export function SpanTree({ roots, selected, onSelect }: { roots: SpanNode[]; selected: string | null; onSelect: (n: SpanNode) => void }) {
  return (
    <ul data-testid="span-tree">
      {roots.map((r) => <SpanRow key={r.span_id} node={r} depth={0} selected={selected} onSelect={onSelect} defaultOpen />)}
    </ul>
  );
}

export function SpanDetail({ node }: { node: SpanNode }) {
  return (
    <div className="space-y-2 text-sm" data-testid="span-detail">
      <div className="flex items-center gap-2"><KindTag kind={node.kind} /><span className="font-semibold">{spanLabel(node)}</span><StatusBadge status={node.status} /></div>
      <dl className="grid grid-cols-[8rem_1fr] gap-x-2 gap-y-1">
        <dt className="text-slate-500">Span id</dt><dd className="mono break-all">{node.span_id}</dd>
        <dt className="text-slate-500">Parent span</dt><dd className="mono break-all">{node.parent_span_id ?? "—"}</dd>
        <dt className="text-slate-500">Start</dt><dd>{node.start_time ?? "—"} {node.start_event_id && <EventLink eventId={node.start_event_id} />}</dd>
        <dt className="text-slate-500">End</dt><dd>{node.end_time ?? (node.status === "running" ? "still open" : "no end event")} {node.end_event_id && <EventLink eventId={node.end_event_id} />}</dd>
        <dt className="text-slate-500">Duration</dt><dd>{fmtDuration(node.duration_ms)}{node.open_for_ms !== undefined && ` (open for ${fmtDuration(node.open_for_ms)})`}</dd>
        {node.attempt && <><dt className="text-slate-500">Attempt</dt><dd>{node.attempt}{node.retry_of_span_id && <> (retry of <span className="mono">{node.retry_of_span_id}</span>)</>}</dd></>}
        {(node.input_tokens != null || node.output_tokens != null) && <><dt className="text-slate-500">Tokens</dt><dd>{node.input_tokens ?? "?"} in / {node.output_tokens ?? "?"} out</dd></>}
        {node.error_type && <><dt className="text-slate-500">Error</dt><dd className="text-rose-700"><span className="font-medium">{node.error_type}</span>: <span className="whitespace-pre-wrap break-words">{node.error_message}</span></dd></>}
      </dl>
      {node.point_event_ids.length > 0 && (
        <div><div className="text-slate-500">Point events on this span</div>
          <div className="flex flex-wrap gap-2">{node.point_event_ids.slice(0, 50).map((id) => <EventLink key={id} eventId={id} />)}</div></div>
      )}
      {node.anomalies.length > 0 && (
        <ul className="list-disc pl-5 text-amber-800">{node.anomalies.map((a, i) => <li key={i}>{a.type}{a.detail ? `: ${a.detail}` : ""}</li>)}</ul>
      )}
    </div>
  );
}
