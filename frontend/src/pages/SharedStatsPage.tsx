import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import {
  api,
  ApiError,
  PublicLeaderboard,
  PublicRosterPlayer,
  PublicStatsMeta,
} from "../api";
import MapPopularityPanel from "../components/MapPopularityPanel";
import PlayerStatsChart from "../components/PlayerStatsChart";

const ROSTER_REFRESH_MS = 60_000;
const CHART_REFRESH_MS = 5 * 60_000;

/**
 * Public stats-dashboard share query options (all optional):
 *
 *   nobg=1     Transparent page / html / body background (embed-friendly)
 *   notitle=1  Hide the server name heading
 */

function flagEnabled(params: URLSearchParams, name: string): boolean {
  if (!params.has(name)) return false;
  const raw = params.get(name);
  if (raw == null || raw.trim() === "") return true;
  const v = raw.trim().toLowerCase();
  if (v === "0" || v === "false" || v === "no" || v === "off") return false;
  return v === "1" || v === "true" || v === "yes" || v === "on";
}

function extraLabel(key: string): string {
  const known: Record<string, string> = {
    level: "Level",
    ping_ms: "Ping (ms)",
    life: "Life",
  };
  return known[key] || key.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

function formatExtra(value: string | number | boolean | null | undefined): string {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (value == null || value === "") return "-";
  return String(value);
}

function rankClass(rank: number | null | undefined): string {
  if (rank === 1) return "gold";
  if (rank === 2) return "silver";
  if (rank === 3) return "bronze";
  return "";
}

export default function SharedStatsPage() {
  const { token } = useParams<{ token: string }>();
  const [searchParams] = useSearchParams();
  const [meta, setMeta] = useState<PublicStatsMeta | null>(null);
  const [roster, setRoster] = useState<PublicRosterPlayer[]>([]);
  const [board, setBoard] = useState<PublicLeaderboard | null>(null);
  const [error, setError] = useState("");
  const [missing, setMissing] = useState(false);
  const [loading, setLoading] = useState(true);

  const hideTitle =
    flagEnabled(searchParams, "notitle") || flagEnabled(searchParams, "no_title");
  const plain =
    flagEnabled(searchParams, "nobg") ||
    flagEnabled(searchParams, "no_bg") ||
    flagEnabled(searchParams, "plain");

  const pageClass = [
    "shared-chart-page",
    "shared-stats-page",
    plain ? "shared-chart-plain" : "",
    hideTitle ? "shared-chart-no-title" : "",
  ]
    .filter(Boolean)
    .join(" ");

  useEffect(() => {
    if (!plain) return;
    const root = document.documentElement;
    const body = document.body;
    root.classList.add("shared-embed-plain");
    body.classList.add("shared-embed-plain");
    return () => {
      root.classList.remove("shared-embed-plain");
      body.classList.remove("shared-embed-plain");
    };
  }, [plain]);

  const extraKeys = useMemo(() => {
    const keys: string[] = [];
    for (const p of roster) {
      for (const key of Object.keys(p.extra || {})) {
        if (!keys.includes(key)) keys.push(key);
      }
    }
    return keys;
  }, [roster]);

  const loadMeta = useCallback(async () => {
    if (!token) {
      setError("Invalid link");
      setLoading(false);
      return;
    }
    setLoading(true);
    setError("");
    try {
      const next = await api.publicStatsMeta(token);
      setMissing(false);
      setMeta(next);
      document.title = `${next.server_name || "Server"} · Stats`;
    } catch (e) {
      // Only a 404 means revoked/invalid. A 429 or a restarting backend must
      // not tell the viewer their link is dead.
      const gone = e instanceof ApiError && e.status === 404;
      setMissing(gone);
      setError(e instanceof Error ? e.message : String(e));
      setMeta((prev) => {
        if (prev) return prev;
        document.title = gone ? "Dashboard not found" : "Stats unavailable";
        return null;
      });
    } finally {
      setLoading(false);
    }
  }, [token]);

  const tablesGen = useRef(0);

  const loadTables = useCallback(async () => {
    if (!token || !meta) return;
    const gen = ++tablesGen.current;
    let failed = "";
    try {
      const boardOut = await api.publicStatsLeaderboard(token);
      if (gen !== tablesGen.current) return;
      setBoard(boardOut);
    } catch (e) {
      failed = e instanceof Error ? e.message : String(e);
    }
    if (!meta.features.structured_player_list) {
      if (gen !== tablesGen.current) return;
      setRoster((prev) => (prev.length === 0 ? prev : []));
      setError(failed);
      return;
    }
    try {
      const rosterOut = await api.publicStatsRoster(token);
      if (gen !== tablesGen.current) return;
      setRoster(rosterOut.players || []);
    } catch (e) {
      failed = failed || (e instanceof Error ? e.message : String(e));
    }
    if (gen !== tablesGen.current) return;
    setError(failed);
  }, [token, meta]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      await loadMeta();
      if (cancelled) return;
    })();
    return () => {
      cancelled = true;
    };
  }, [loadMeta]);

  useEffect(() => {
    if (!meta || !token) return;
    loadTables();
    const t = window.setInterval(loadTables, ROSTER_REFRESH_MS);
    return () => window.clearInterval(t);
  }, [meta, token, loadTables]);

  if (!token) {
    return (
      <div className={pageClass}>
        <div className="card">Invalid link</div>
      </div>
    );
  }

  if (loading) {
    return (
      <div className={pageClass}>
        <div className="center-screen" style={{ minHeight: "40vh" }}>
          <div className="spinner" />
        </div>
      </div>
    );
  }

  if (error && !meta) {
    return (
      <div className={pageClass}>
        <div className="card">
          <h1 className="shared-chart-title">Unavailable</h1>
          <p className="muted" style={{ margin: 0 }}>
            {missing
              ? "This dashboard link is invalid or has been revoked."
              : `This dashboard could not be loaded right now (${error}).`}
          </p>
          {!missing ? (
            <button
              type="button"
              className="btn small ghost"
              style={{ marginTop: "0.75rem" }}
              onClick={() => void loadMeta()}
            >
              Try again
            </button>
          ) : null}
        </div>
      </div>
    );
  }

  const showScore = Boolean(meta?.features.player_score);
  const showRoster = Boolean(meta?.features.structured_player_list);
  const showMaps = Boolean(meta?.include_map_ranking && meta?.features.map_ranking);

  return (
    <div className={pageClass}>
      <header className="shared-chart-header">
        <h1 className="shared-chart-title">{meta?.server_name || "Server"}</h1>
      </header>

      <PlayerStatsChart
        statsShareToken={token}
        refreshMs={CHART_REFRESH_MS}
      />

      {showRoster ? (
        <section className="card">
          <h2 style={{ margin: 0 }}>Online now</h2>
          <div className="table-wrap" style={{ marginTop: "0.75rem" }}>
            <table>
              <thead>
                <tr>
                  <th>Rank</th>
                  <th>Name</th>
                  {showScore ? <th>Score</th> : null}
                  {extraKeys.map((key) => (
                    <th key={key}>{extraLabel(key)}</th>
                  ))}
                  <th>Session</th>
                  <th>Total</th>
                  <th>Visits</th>
                </tr>
              </thead>
              <tbody>
                {roster.length === 0 ? (
                  <tr>
                    <td
                      colSpan={5 + (showScore ? 1 : 0) + extraKeys.length}
                      className="muted"
                    >
                      No players online
                    </td>
                  </tr>
                ) : (
                  roster.map((p, i) => (
                    <tr key={`${p.name}-${i}`}>
                      <td>
                        <span className={`rank-badge ${rankClass(p.rank)}`}>
                          {p.rank != null && (p.ranked_players ?? 0) > 0
                            ? `${p.rank}/${p.ranked_players}`
                            : "-"}
                        </span>
                      </td>
                      <td>
                        <strong>{p.name}</strong>
                      </td>
                      {showScore ? <td>{p.score}</td> : null}
                      {extraKeys.map((key) => (
                        <td key={key}>{formatExtra(p.extra?.[key])}</td>
                      ))}
                      <td>{p.session_pretty || "0s"}</td>
                      <td>{p.total_pretty || "0s"}</td>
                      <td>{p.visit_count ?? 0}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      <section className="card">
        <h2 style={{ margin: 0 }}>Top 25</h2>
        <p className="muted" style={{ margin: "0.35rem 0 0" }}>
          Playtime on this server
          {board && board.ranked_players > 0
            ? ` · ${board.ranked_players} tracked`
            : ""}
        </p>
        <div className="table-wrap" style={{ marginTop: "0.75rem" }}>
          <table>
            <thead>
              <tr>
                <th>Rank</th>
                <th>Name</th>
                <th>Playtime</th>
                <th>Visits</th>
                <th>Last seen</th>
              </tr>
            </thead>
            <tbody>
              {!board || board.players.length === 0 ? (
                <tr>
                  <td colSpan={5} className="muted">
                    No tracked players yet
                  </td>
                </tr>
              ) : (
                board.players.map((p, i) => (
                  <tr key={`${p.display_name}-${i}`}>
                    <td>
                      <span className={`rank-badge ${rankClass(p.rank)}`}>
                        {p.rank != null && p.ranked_players > 0
                          ? `${p.rank}/${p.ranked_players}`
                          : "-"}
                      </span>
                    </td>
                    <td>
                      <strong>{p.display_name}</strong>
                      {p.online ? (
                        <span className="muted" style={{ marginLeft: "0.4rem" }}>
                          online
                        </span>
                      ) : null}
                    </td>
                    <td>{p.total_pretty}</td>
                    <td>{p.visit_count}</td>
                    <td>{p.last_seen_pretty}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Map popularity moves slowly, and every public request shares one
          per-IP budget with the roster and leaderboard polls. */}
      {showMaps ? (
        <MapPopularityPanel statsShareToken={token} refreshMs={CHART_REFRESH_MS} />
      ) : null}

      {error && meta ? (
        <div className="alert error" style={{ marginTop: "0.75rem" }}>
          {error}
        </div>
      ) : null}
    </div>
  );
}
