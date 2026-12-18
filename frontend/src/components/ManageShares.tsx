import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { api, ApiError, type ServerShares } from "../api";

type Kind = "chart" | "stats" | "map";
type Feedback = string | { url: string };

function KindRow({
  title,
  description,
  live,
  busy,
  msg,
  extra,
  onCopy,
  onRevoke,
}: {
  title: string;
  description: string;
  live: boolean;
  busy: boolean;
  msg?: Feedback;
  extra?: ReactNode;
  onCopy: () => void;
  onRevoke: () => void;
}) {
  return (
    <div className="manage-shares-kind">
      <div className="manage-shares-kind-head">
        <span className="manage-shares-kind-name">{title}</span>
        {live ? (
          <span className="manage-shares-live">Live</span>
        ) : (
          <span className="muted">Off</span>
        )}
      </div>
      <p className="manage-shares-kind-desc">{description}</p>
      <div className="manage-shares-kind-actions">
        <button
          type="button"
          className="btn small"
          disabled={busy}
          onClick={onCopy}
        >
          {live ? "Copy link" : "Create link"}
        </button>
        <button
          type="button"
          className="btn small ghost"
          disabled={busy || !live}
          onClick={onRevoke}
        >
          Revoke
        </button>
        {extra}
      </div>
      {typeof msg === "object" ? (
        <label>
          Copy this link manually
          <input readOnly value={msg.url} onFocus={(event) => event.target.select()} />
        </label>
      ) : msg ? <div role="status" className="manage-shares-msg muted">{msg}</div> : null}
    </div>
  );
}

export default function ManageShares({ serverId, mapOnly = false }: { serverId: number; mapOnly?: boolean }) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const [shares, setShares] = useState<ServerShares | null>(null);
  const [includeMapRanking, setIncludeMapRanking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<Partial<Record<Kind, Feedback>>>({});
  const trigger = useRef<HTMLButtonElement>(null);
  const loadGen = useRef(0);

  const load = useCallback(async () => {
    const gen = ++loadGen.current;
    setError("");
    setShares(null);
    setMsg({});
    try {
      const data = await api.listServerShares(serverId);
      if (gen !== loadGen.current) return;
      setShares(data);
      setIncludeMapRanking(Boolean(data.stats?.include_map_ranking));
    } catch (err) {
      if (gen === loadGen.current) setError(err instanceof Error ? err.message : String(err));
    }
  }, [serverId]);

  useEffect(() => {
    if (!open) return;
    void load();
    const onDoc = (e: PointerEvent) => {
      if (e.target instanceof Element && e.target.closest("[data-manage-shares]")) return;
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      trigger.current?.focus();
    };
    document.addEventListener("pointerdown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      loadGen.current += 1;
      document.removeEventListener("pointerdown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, load]);

  const run = async (kind: Kind, action: () => Promise<Feedback>) => {
    if (busy) return;
    setBusy(true);
    setMsg({});
    try {
      const message = await action();
      setMsg({ [kind]: message });
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) await load();
      setMsg({ [kind]: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const copy = (kind: Kind) => run(kind, async () => {
    if (!shares) return "";
    // Copy an existing URL directly during the user gesture. A copy must
    // never recreate a link another operator just revoked.
    let share = shares[kind];
    if (!share) {
      if (kind === "stats") {
        const stats = await api.saveStatsShare(serverId, null, includeMapRanking);
        setShares({ ...shares, stats });
        setIncludeMapRanking(stats.include_map_ranking);
        share = stats;
      } else {
        share = await (kind === "map" ? api.createMapShare(serverId) : api.createChartShare(serverId));
        setShares({ ...shares, [kind]: share });
      }
    }
    const url = window.location.origin + share.url_path;
    try {
      await navigator.clipboard.writeText(url);
      return "Link copied";
    } catch {
      return { url };
    }
  });

  const revoke = (kind: Kind) => {
    const share = shares?.[kind];
    if (!shares || !share || !confirm("Revoke this public link? Anyone with it will lose access.")) return;
    void run(kind, async () => {
      const remove = { chart: api.deleteChartShare, stats: api.deleteStatsShare, map: api.deleteMapShare };
      await remove[kind](serverId, share.token);
      setShares({ ...shares, [kind]: null });
      if (kind === "stats") setIncludeMapRanking(false);
      return "Share revoked";
    });
  };

  const onToggleMapRanking = (checked: boolean) => {
    const statsShare = shares?.stats;
    if (!shares || !statsShare) {
      setIncludeMapRanking(checked);
      return;
    }
    void run("stats", async () => {
      const stats = await api.saveStatsShare(serverId, statsShare.token, checked);
      setShares({ ...shares, stats });
      setIncludeMapRanking(stats.include_map_ranking);
      return "Map ranking updated";
    });
  };

  return (
    <div className="manage-shares" data-manage-shares>
      <button
        type="button"
        className="btn small"
        disabled={busy && !open}
        ref={trigger}
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-controls="manage-shares-popover"
        title="Manage public share links"
        onClick={() => setOpen((v) => !v)}
      >
        {mapOnly ? "Share map" : "Share"}
      </button>
      {open ? (
        <div
          id="manage-shares-popover"
          className="manage-shares-popover"
          role="dialog"
          aria-labelledby="manage-shares-title"
        >
          <h2 id="manage-shares-title" className="manage-shares-title">
            Manage shares
          </h2>
          {error ? (
            <div className="alert error" role="alert">
              {error} <button className="btn small" onClick={load}>Try again</button>
            </div>
          ) : !shares ? (
            <div role="status">Loading shares…</div>
          ) : mapOnly && !shares.map_available ? (
            <div role="status">Map sharing is unavailable for this server.</div>
          ) : (
            <>
              {!mapOnly && (
                <KindRow
                  title="Player-count chart"
                  description="Public player counts. Player names stay private."
                  live={Boolean(shares.chart)}
                  busy={busy}
                  msg={msg.chart}
                  onCopy={() => void copy("chart")}
                  onRevoke={() => revoke("chart")}
                />
              )}
              {!mapOnly && (
                <KindRow
                  title="Stats dashboard"
                  description="Public chart and top 25, including player names and the live roster when available."
                  live={Boolean(shares.stats)}
                  busy={busy}
                  msg={msg.stats}
                  onCopy={() => void copy("stats")}
                  onRevoke={() => revoke("stats")}
                  extra={
                    shares.map_ranking_available ? (
                      <label
                        className="toggle-switch"
                        title="Include Sandstorm map popularity on the public dashboard"
                      >
                        <span className="toggle-switch-label">Map ranking</span>
                        <input
                          type="checkbox"
                          checked={includeMapRanking}
                          disabled={busy}
                          onChange={(e) => void onToggleMapRanking(e.target.checked)}
                        />
                        <span className="toggle-switch-track" aria-hidden>
                          <span className="toggle-switch-thumb" />
                        </span>
                      </label>
                    ) : null
                  }
                />
              )}
              {shares.map_available ? (
                <KindRow
                  title="Palworld map"
                  description="Public live map with player names and locations."
                  live={Boolean(shares.map)}
                  busy={busy}
                  msg={msg.map}
                  onCopy={() => void copy("map")}
                  onRevoke={() => revoke("map")}
                />
              ) : null}
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}
