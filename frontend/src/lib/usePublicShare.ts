import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../api";

export function flagEnabled(params: URLSearchParams, name: string): boolean {
  const value = params.get(name)?.trim().toLowerCase();
  return value !== undefined && ["", "1", "true", "yes", "on"].includes(value);
}

export function usePlainEmbed(plain: boolean) {
  useEffect(() => {
    if (!plain) return;
    const elements = [document.documentElement, document.body];
    elements.forEach((element) => element.classList.add("shared-embed-plain"));
    return () => elements.forEach((element) => element.classList.remove("shared-embed-plain"));
  }, [plain]);
}

/** Share pages are keyed by URL. A 404 ends polling and clears the page.
 * Keep the last snapshot for temporary errors such as a rate limit. */
export function usePublicShare<T extends { server_name: string }>(
  token: string | undefined,
  fetchMeta: (token: string) => Promise<T>,
  title: string,
  refreshMs = 0,
) {
  const [meta, setMeta] = useState<T | null>(null);
  const [missing, setMissing] = useState(!token);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const retry = () => {
    setError("");
    setAttempt((value) => value + 1);
  };
  const revoke = useCallback(() => {
    setMissing(true);
    setMeta(null);
  }, []);

  useEffect(() => {
    if (!token || missing) return;
    let active = true;
    let timer: number | undefined;
    const load = async () => {
      try {
        const next = await fetchMeta(token);
        if (!active) return;
        setMeta(next);
        setError("");
      } catch (e) {
        if (!active) return;
        if (e instanceof ApiError && e.status === 404) {
          revoke();
          return;
        }
        setError(e instanceof Error ? e.message : String(e));
      }
      if (refreshMs > 0) timer = window.setTimeout(load, refreshMs);
    };
    void load();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [token, missing, attempt, fetchMeta, refreshMs, revoke]);

  useEffect(() => {
    const previous = document.title;
    document.title = missing ? "Link unavailable" : meta ? `${meta.server_name} · ${title}` : title;
    return () => { document.title = previous; };
  }, [missing, meta, title]);

  return { meta: missing ? null : meta, missing, error, retry, revoke };
}
