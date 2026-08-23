import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  api,
  ChartShare,
  MapShare,
  StatsShare,
} from "../api";

type Props = {
  serverId: number;
  /** Palworld map share row; other types have no /share/m/… kind. */
  mapAvailable: boolean;
  /** Stats-dashboard map-ranking toggle (Sandstorm). */
  mapRankingAvailable: boolean;
};

type Kind = "chart" | "stats" | "map";

async function copyShareUrl(urlPath: string): Promise<string> {
  const url = `${window.location.origin}${urlPath}`;
  try {
    await navigator.clipboard.writeText(url);
    return "Link copied";
  } catch {
    return url;
  }
}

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
  msg: string;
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
      {msg ? <div className="manage-shares-msg muted">{msg}</div> : null}
    </div>
  );
}

export default function ManageShares({
  serverId,
  mapAvailable,
  mapRankingAvailable,
}: Props) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [chart, setChart] = useState<ChartShare | null>(null);
  const [stats, setStats] = useState<StatsShare | null>(null);
  const [mapShare, setMapShare] = useState<MapShare | null>(null);
  const [includeMapRanking, setIncludeMapRanking] = useState(false);
  const [busy, setBusy] = useState<Kind | null>(null);
  const [msg, setMsg] = useState<Partial<Record<Kind, string>>>({});
  const loadGen = useRef(0);

  const showMap = mapAvailable;
  const showMapRanking = mapRankingAvailable;

  const load = useCallback(async () => {
    const gen = ++loadGen.current;
    setLoading(true);
    setError("");
    try {
      const data = await api.listServerShares(serverId);
      if (gen !== loadGen.current) return;
      setChart(data.chart);
      setStats(data.stats);
      setMapShare(data.map_available ? data.map : null);
      setIncludeMapRanking(Boolean(data.stats?.include_map_ranking));
    } catch (err) {
      if (gen !== loadGen.current) return;
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (gen === loadGen.current) setLoading(false);
    }
  }, [serverId]);

  useEffect(() => {
    if (!open) return;
    void load();
    return () => {
      loadGen.current += 1;
    };
  }, [open, load]);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      const t = e.target as HTMLElement | null;
      if (t?.closest?.("[data-manage-shares]")) return;
      setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const setKindMsg = (kind: Kind, text: string) => {
    setMsg((prev) => ({ ...prev, [kind]: text }));
    window.setTimeout(() => {
      setMsg((prev) => (prev[kind] === text ? { ...prev, [kind]: "" } : prev));
    }, 4000);
  };

  const onCopyChart = async () => {
    if (busy) return;
    setBusy("chart");
    try {
      const share = await api.createChartShare(serverId);
      setChart(share);
      setKindMsg("chart", await copyShareUrl(share.url_path));
    } catch (err) {
      setKindMsg("chart", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const onRevokeChart = async () => {
    if (busy || !chart) return;
    if (!confirm("Revoke the public chart link? Anyone with it will lose access.")) {
      return;
    }
    setBusy("chart");
    try {
      await api.deleteChartShare(serverId);
      setChart(null);
      setKindMsg("chart", "Share revoked");
    } catch (err) {
      setKindMsg("chart", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const onCopyStats = async () => {
    if (busy) return;
    setBusy("stats");
    try {
      const share = await api.createStatsShare(
        serverId,
        showMapRanking && includeMapRanking ? true : undefined
      );
      setStats(share);
      setIncludeMapRanking(Boolean(share.include_map_ranking));
      setKindMsg("stats", await copyShareUrl(share.url_path));
    } catch (err) {
      setKindMsg("stats", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const onRevokeStats = async () => {
    if (busy || !stats) return;
    if (
      !confirm(
        "Revoke the public dashboard link? Anyone with it will lose access."
      )
    ) {
      return;
    }
    setBusy("stats");
    try {
      await api.deleteStatsShare(serverId);
      setStats(null);
      setKindMsg("stats", "Share revoked");
    } catch (err) {
      setKindMsg("stats", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const onToggleMapRanking = async (checked: boolean) => {
    setIncludeMapRanking(checked);
    if (!stats || busy) return;
    setBusy("stats");
    try {
      const share = await api.createStatsShare(serverId, checked);
      setStats(share);
      setIncludeMapRanking(Boolean(share.include_map_ranking));
    } catch (err) {
      setIncludeMapRanking(!checked);
      setKindMsg("stats", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const onCopyMap = async () => {
    if (busy) return;
    setBusy("map");
    try {
      const share = await api.createMapShare(serverId);
      setMapShare(share);
      setKindMsg("map", await copyShareUrl(share.url_path));
    } catch (err) {
      setKindMsg("map", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  const onRevokeMap = async () => {
    if (busy || !mapShare) return;
    if (!confirm("Revoke the public map link? Anyone with it will lose access.")) {
      return;
    }
    setBusy("map");
    try {
      await api.deleteMapShare(serverId);
      setMapShare(null);
      setKindMsg("map", "Share revoked");
    } catch (err) {
      setKindMsg("map", err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="manage-shares" data-manage-shares>
      <button
        type="button"
        className="btn small"
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-controls="manage-shares-popover"
        title="Manage public share links"
        onClick={() => setOpen((v) => !v)}
      >
        Share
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
          {error ? <div className="alert error">{error}</div> : null}
          <KindRow
            title="Player-count chart"
            description="Public /share/c/… link. Counts only — no player names."
            live={Boolean(chart)}
            busy={busy === "chart" || loading}
            msg={msg.chart || ""}
            onCopy={() => void onCopyChart()}
            onRevoke={() => void onRevokeChart()}
          />
          <KindRow
            title="Stats dashboard"
            description="Public /share/s/… link. Chart, live roster, and top 25."
            live={Boolean(stats)}
            busy={busy === "stats" || loading}
            msg={msg.stats || ""}
            onCopy={() => void onCopyStats()}
            onRevoke={() => void onRevokeStats()}
            extra={
              showMapRanking ? (
                <label
                  className="toggle-switch"
                  title="Include Sandstorm map popularity on the public dashboard"
                >
                  <span className="toggle-switch-label">Map ranking</span>
                  <input
                    type="checkbox"
                    checked={includeMapRanking}
                    disabled={busy === "stats" || loading}
                    onChange={(e) => void onToggleMapRanking(e.target.checked)}
                  />
                  <span className="toggle-switch-track" aria-hidden>
                    <span className="toggle-switch-thumb" />
                  </span>
                </label>
              ) : null
            }
          />
          {showMap ? (
            <KindRow
              title="Palworld map"
              description="Public /share/m/… link. Live world overlay (no account ids)."
              live={Boolean(mapShare)}
              busy={busy === "map" || loading}
              msg={msg.map || ""}
              onCopy={() => void onCopyMap()}
              onRevoke={() => void onRevokeMap()}
            />
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
