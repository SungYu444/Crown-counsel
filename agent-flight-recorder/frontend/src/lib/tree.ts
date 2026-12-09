import type { SpanNode } from "./types";

export interface FlatSpan {
  node: SpanNode;
  depth: number;
}

export function flatten(roots: SpanNode[], max = Infinity): FlatSpan[] {
  const out: FlatSpan[] = [];
  const walk = (n: SpanNode, depth: number) => {
    if (out.length >= max) return;
    out.push({ node: n, depth });
    n.children.forEach((c) => walk(c, depth + 1));
  };
  roots.forEach((r) => walk(r, 0));
  return out;
}

export function spanLabel(n: SpanNode): string {
  return n.tool_name ?? n.model_name ?? n.name ?? (n.missing ? "(missing parent span)" : n.span_id);
}

export function nodeMatches(n: SpanNode, kinds: Set<string>, text: string): boolean {
  if (kinds.size && !kinds.has(n.kind)) return false;
  if (!text) return true;
  const t = text.toLowerCase();
  return [n.name, n.tool_name, n.model_name, n.error_type, n.error_message, n.span_id, n.status]
    .some((v) => v && v.toLowerCase().includes(t));
}

/** Keeps matching nodes and their ancestors so context is preserved. */
export function filterTree(roots: SpanNode[], kinds: Set<string>, text: string): SpanNode[] {
  if (!kinds.size && !text) return roots;
  const visit = (n: SpanNode): SpanNode | null => {
    const kids = n.children.map(visit).filter((c): c is SpanNode => c !== null);
    if (nodeMatches(n, kinds, text) || kids.length) return { ...n, children: kids };
    return null;
  };
  return roots.map(visit).filter((c): c is SpanNode => c !== null);
}

export function countKinds(roots: SpanNode[]): Record<string, number> {
  const out: Record<string, number> = {};
  flatten(roots).forEach(({ node }) => { out[node.kind] = (out[node.kind] ?? 0) + 1; });
  return out;
}
