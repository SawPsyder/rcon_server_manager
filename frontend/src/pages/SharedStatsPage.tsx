import { useEffect, useMemo, useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import {
  api,
  ApiError,
  PublicLeaderboard,
  PublicRosterPlayer,
} from "../api";
import MapPopularityPanel from "../components/MapPopularityPanel";
import { flagEnabled, usePlainEmbed, usePublicShare } from "../lib/usePublicShare";
import PlayerStatsChart from "../components/PlayerStatsChart";

const ROSTER_REFRESH_MS = 60_000;
const CHART_REFRESH_MS = 5 * 60_000;

/**
 * Public stats-dashboard share query options (all optional):
 *
 *   nobg=1     Transparent page / html / body background (embed-friendly)
 *   notitle=1  Hide the server name heading
 */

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
  const { meta, error, missing, retry, revoke } = usePublicShare(
    token, api.publicStatsMeta, "Stats", ROSTER_REFRESH_MS
  );
  const [roster, setRoster] = useState<PublicRosterPlayer[] | null>(null);
  const [board, setBoard] = useState<PublicLeaderboard | null>(null);
  const [tableError, setTableError] = useState("");
  const page = useRef<HTMLDivElement>(null);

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

  usePlainEmbed(plain);

  useEffect(() => {
    const element = page.current;
    if (!element || window.parent === window) return;
    let targetOrigin = "*";
    if (document.referrer) {
      const origin = new URL(document.referrer).origin;
      if (origin !== "null") targetOrigin = origin;
    }
    // scrollHeight on the document is at least the iframe height, so it
    // cannot shrink after players leave or a shorter range is selected.
    let lastHeight = 0;
    const observer = new ResizeObserver(() => {
      const height = Math.ceil(element.getBoundingClientRect().height);
      if (height === lastHeight || !height) return;
      lastHeight = height;
      window.parent.postMessage({ type: "rcon:stats:resize", height }, targetOrigin);
    });
    observer.observe(element, { box: "border-box" });
    return () => observer.disconnect();
  }, []);

  const extraKeys = useMemo(() => {
    const keys: string[] = [];
    for (const p of roster ?? []) {
      for (const key of Object.keys(p.extra || {})) {
        if (!keys.includes(key)) keys.push(key);
      }
    }
    return keys;
  }, [roster]);

  // Refresh the tables with each successful metadata poll. This also picks
  // up permission changes such as disabling the map ranking on a live link.
  useEffect(() => {
    if (!token || !meta) return;
    let active = true;
    const load = async () => {
      const [leaders, online] = await Promise.allSettled([
        api.publicStatsLeaderboard(token),
        meta.features.structured_player_list ? api.publicStatsRoster(token) : null,
      ]);
      if (!active) return;
      let failed = "";
      for (const result of [leaders, online]) {
        if (result.status !== "rejected") continue;
        const reason = result.reason;
        if (reason instanceof ApiError && reason.status === 404) {
          revoke();
          return;
        }
        failed = reason instanceof Error ? reason.message : String(reason);
      }
      if (leaders.status === "fulfilled") setBoard(leaders.value);
      if (online.status === "fulfilled") setRoster(online.value?.players ?? []);
      setTableError(failed);
    };
    void load();
    return () => { active = false; };
  }, [meta, token, revoke]);

  if (!token) {
    return (
      <div ref={page} className={pageClass}>
        <div className="card">Invalid link</div>
      </div>
    );
  }

  if (!meta && !missing && !error) {
    return (
      <div ref={page} className={pageClass}>
        <div className="center-screen" style={{ minHeight: "8rem" }}>
          <div className="spinner" />
        </div>
      </div>
    );
  }

  if (!meta) {
    return (
      <div ref={page} className={pageClass}>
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
              onClick={retry}
            >
              Try again
            </button>
          ) : null}
        </div>
      </div>
    );
  }

  const showScore = Boolean(meta.features.player_score);
  const showRoster = Boolean(meta.features.structured_player_list);
  const showMaps = Boolean(meta.include_map_ranking && meta.features.map_ranking);

  return (
    <div ref={page} className={pageClass}>
      <header className="shared-chart-header">
        <h1 className="shared-chart-title">{meta.server_name || "Server"}</h1>
      </header>

      <PlayerStatsChart
        statsShareToken={token}
        onRevoked={revoke}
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
                {!roster?.length ? (
                  <tr>
                    <td
                      colSpan={5 + (showScore ? 1 : 0) + extraKeys.length}
                      className="muted"
                    >
                      {roster ? "No players online" : tableError ? "Roster unavailable" : "Loading players…"}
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
                    {board ? "No tracked players yet" : tableError ? "Leaderboard unavailable" : "Loading leaderboard…"}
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

      {error || tableError ? (
        <div className="alert error" style={{ marginTop: "0.75rem" }}>
          Could not refresh the dashboard. {error || tableError}
        </div>
      ) : null}
    </div>
  );
}
