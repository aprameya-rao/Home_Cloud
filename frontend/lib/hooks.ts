"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api";

export interface AsyncState<T> {
  data: T | undefined;
  error: unknown;
  loading: boolean;
  /** Re-run the loader now. */
  reload: () => void;
}

/** How long one load may take before it is abandoned and shown as an error. */
export const REQUEST_TIMEOUT_MS = 15_000;

/**
 * Load data with a cancellable async loader. Optionally re-polls every
 * `intervalMs` while the page is visible. Previous data is kept while
 * refreshing so the UI does not flicker during polling.
 *
 * A poll tick is skipped while the previous request is still in flight (so a
 * slow endpoint still completes and refreshes), and every request is aborted
 * after REQUEST_TIMEOUT_MS, which surfaces as `error` (with `data` kept).
 * `reload()` and dependency changes always start a fresh request.
 */
export function useAsync<T>(
  loader: (signal: AbortSignal) => Promise<T>,
  deps: readonly unknown[],
  intervalMs?: number,
): AsyncState<T> {
  const [data, setData] = useState<T | undefined>(undefined);
  const [error, setError] = useState<unknown>(undefined);
  const [loading, setLoading] = useState(true);
  const loaderRef = useRef(loader);
  const reloadRef = useRef<() => void>(() => {});

  useEffect(() => {
    loaderRef.current = loader;
  });

  const reload = useCallback(() => reloadRef.current(), []);

  // Reset when the identity of what we load changes (e.g. folder path).
  const depsKey = JSON.stringify(deps);
  const [prevKey, setPrevKey] = useState(depsKey);
  if (prevKey !== depsKey) {
    setPrevKey(depsKey);
    setData(undefined);
    setError(undefined);
    setLoading(true);
  }

  useEffect(() => {
    let current: AbortController | null = null;
    let disposed = false;

    const load = (force: boolean) => {
      if (current) {
        if (!force) return; // a request is still running: skip this poll tick
        current.abort();
      }
      const ctrl = new AbortController();
      current = ctrl;
      const isCurrent = () => !disposed && current === ctrl;
      const timer = window.setTimeout(() => {
        if (!isCurrent()) return;
        // Give up on this request; the next poll tick (or reload) starts a new one.
        current = null;
        ctrl.abort();
        setError(new ApiError(0, "The HomeCloud server is taking too long to respond."));
        setLoading(false);
      }, REQUEST_TIMEOUT_MS);
      loaderRef
        .current(ctrl.signal)
        .then((d) => {
          if (!isCurrent() || ctrl.signal.aborted) return;
          setData(d);
          setError(undefined);
          setLoading(false);
        })
        .catch((e: unknown) => {
          if (!isCurrent() || ctrl.signal.aborted) return;
          setError(e);
          setLoading(false);
        })
        .finally(() => {
          window.clearTimeout(timer);
          if (current === ctrl) current = null;
        });
    };

    reloadRef.current = () => load(true);
    load(true);

    const poll = () => {
      if (document.visibilityState === "visible") load(false);
    };
    const id = intervalMs ? window.setInterval(poll, intervalMs) : undefined;
    if (intervalMs) document.addEventListener("visibilitychange", poll);
    return () => {
      disposed = true;
      current?.abort();
      if (id !== undefined) window.clearInterval(id);
      if (intervalMs) document.removeEventListener("visibilitychange", poll);
    };
  }, [depsKey, intervalMs]);

  return { data, error, loading, reload };
}

/** Current time, updated every `ms` milliseconds (for "5 s ago" labels). */
export function useNow(ms = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(id);
  }, [ms]);
  return now;
}
