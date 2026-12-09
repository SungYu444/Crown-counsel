export function fmtTime(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString(undefined, {
    year: "numeric", month: "short", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
}

export function fmtDuration(ms?: number | null): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(s < 10 ? 2 : 1)} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${Math.round(s % 60)}s`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}

export function fmtInt(n?: number | null): string {
  if (n === null || n === undefined) return "—";
  return Math.round(n).toLocaleString();
}

/** Costs arrive as fixed-point decimal strings; never do float arithmetic on display. */
export function fmtCost(v?: string | number | null, currency = "USD"): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = typeof v === "number" ? v : Number(v);
  if (Number.isNaN(n)) return "—";
  const digits = n !== 0 && Math.abs(n) < 0.01 ? 6 : 4;
  return `${n.toFixed(digits)} ${currency}`;
}

export function shortId(id?: string | null, n = 8): string {
  if (!id) return "—";
  return id.length > n + 2 ? `${id.slice(0, n)}…` : id;
}

export function truncate(s: unknown, n = 300): string {
  const str = typeof s === "string" ? s : JSON.stringify(s);
  if (str === undefined) return "";
  return str.length > n ? `${str.slice(0, n)}…` : str;
}
