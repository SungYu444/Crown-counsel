// Minimal API client. The read key is kept in sessionStorage (cleared when the
// tab closes) and sent only to the same origin. It is never logged.

const KEY_STORAGE = "afr.apiKey";

/** Empty when the page and API share an origin. Set VITE_API_ORIGIN only when they do not. */
export const API_ORIGIN = (import.meta.env.VITE_API_ORIGIN ?? "").replace(/\/$/, "");

export function apiUrl(path: string): string {
  return `${API_ORIGIN}/api${path}`;
}

export function getKey(): string | null {
  return sessionStorage.getItem(KEY_STORAGE);
}

export function setKey(key: string): void {
  sessionStorage.setItem(KEY_STORAGE, key.trim());
}

export function clearKey(): void {
  sessionStorage.removeItem(KEY_STORAGE);
}

export class ApiError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export type Params = Record<string, string | number | boolean | string[] | null | undefined>;

export function buildQuery(params?: Params): string {
  if (!params) return "";
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => sp.append(k, x));
    else sp.append(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

export function authHeaders(): Record<string, string> {
  const key = getKey();
  return key ? { Authorization: `Bearer ${key}` } : {};
}

async function handle<T>(resp: Response): Promise<T> {
  if (resp.ok) return (await resp.json()) as T;
  let code = "http_error";
  let message = `${resp.status} ${resp.statusText}`;
  try {
    const body = await resp.json();
    if (body?.error) {
      code = String(body.error.code ?? code);
      message = String(body.error.message ?? message);
    }
  } catch {
    /* non-JSON error body */
  }
  throw new ApiError(resp.status, code, message);
}

export async function apiGet<T>(path: string, params?: Params, signal?: AbortSignal): Promise<T> {
  const resp = await fetch(`${apiUrl(path)}${buildQuery(params)}`, {
    headers: { Accept: "application/json", ...authHeaders() },
    signal,
  });
  return handle<T>(resp);
}

export async function apiSend<T>(
  method: "POST" | "DELETE" | "PATCH" | "PUT",
  path: string,
  body?: unknown,
): Promise<T> {
  const resp = await fetch(apiUrl(path), {
    method,
    headers: { "Content-Type": "application/json", Accept: "application/json", ...authHeaders() },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return handle<T>(resp);
}
