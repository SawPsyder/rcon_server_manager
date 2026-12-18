import { useEffect, useState } from "react";
import { ApiError, type PalworldWorld } from "../api";

/** Poll one full-screen map at a time. Both routes remount on a new id or token. */
export function useMapSnapshot<T extends number | string>(
  key: T | undefined,
  fetchWorld: (key: T) => Promise<PalworldWorld>,
  refreshMs: number,
  onUnavailable?: () => void,
) {
  const [world, setWorld] = useState<PalworldWorld | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!key) return;
    let active = true;
    let timer: number | undefined;
    const load = async () => {
      let delay = refreshMs;
      try {
        const data = await fetchWorld(key);
        if (!active) return;
        setWorld(data);
        setError("");
        if (!data.enabled) delay = 60_000;
      } catch (e) {
        if (!active) return;
        setError(e instanceof Error ? e.message : String(e));
        if (e instanceof ApiError && (e.status === 404 || e.status === 403)) {
          setWorld(null);
          onUnavailable?.();
          return;
        }
        delay = e instanceof ApiError && e.status === 429 ? 60_000 : 15_000;
      }
      timer = window.setTimeout(load, delay);
    };
    void load();
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [key, fetchWorld, refreshMs, onUnavailable, attempt]);

  const retry = () => {
    setError("");
    setAttempt((value) => value + 1);
  };
  return { world, error, retry };
}
