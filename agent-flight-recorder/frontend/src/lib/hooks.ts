import { useState } from "react";
import { useQuery, keepPreviousData } from "@tanstack/react-query";
import { apiGet, type Params } from "./api";
import type { Page } from "./types";

export function useApi<T>(path: string | null, params?: Params, opts?: { refetchInterval?: number }) {
  return useQuery<T>({
    queryKey: [path, params],
    queryFn: ({ signal }) => apiGet<T>(path as string, params, signal),
    enabled: path !== null,
    placeholderData: keepPreviousData,
    refetchInterval: opts?.refetchInterval,
  });
}

/** Cursor pagination: keeps a stack of cursors so the user can go back. */
export function useCursorPages<T>(path: string, params: Params) {
  const [stack, setStack] = useState<(string | null)[]>([null]);
  const cursor = stack[stack.length - 1];
  const key = JSON.stringify(params);
  const [lastKey, setLastKey] = useState(key);
  if (key !== lastKey) {
    setLastKey(key);
    setStack([null]);
  }
  const q = useApi<Page<T>>(path, { ...params, cursor: cursor ?? undefined });
  return {
    ...q,
    hasPrev: stack.length > 1,
    prev: () => setStack((s) => (s.length > 1 ? s.slice(0, -1) : s)),
    next: (c: string) => setStack((s) => [...s, c]),
  };
}
