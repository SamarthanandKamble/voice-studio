import { useCallback, useEffect, useState } from "react";

/** Loads something now and again every few seconds, while the page is visible. */
export function usePolled<T>(load: () => Promise<T>, everyMs: number) {
  const [value, setValue] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setValue(await load());
      setError(null);
    } catch (problem) {
      setError((problem as Error).message);
    }
  }, [load]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh();
    }, everyMs);
    return () => window.clearInterval(timer);
  }, [refresh, everyMs]);

  return { value, error, refresh };
}

/** Runs an action, and holds on to the reason if it fails. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (problem) {
      setError((problem as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}
