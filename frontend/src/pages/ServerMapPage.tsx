import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { useMapSnapshot } from "../lib/useMapSnapshot";
import ManageShares from "../components/ManageShares";
import PalworldWorldMap, { MapSelection } from "../components/PalworldWorldMap";

const REFRESH_IDLE_MS = 5_000;
const REFRESH_ACTIVE_MS = 1_500;

/**
 * Authenticated full-page map view (opened from the admin panel "Full screen").
 * Same-tab navigation; return via “← Server”.
 */
export default function ServerMapPage() {
  const { serverId } = useParams<{ serverId: string }>();
  const id = Number(serverId);
  const valid = Number.isSafeInteger(id) && id > 0;
  const [serverName, setServerName] = useState("Server");
  const [selected, setSelected] = useState<MapSelection>(null);
  const { world, error, retry } = useMapSnapshot(
    valid ? id : undefined,
    api.palworld.world,
    selected?.kind === "player" ? REFRESH_ACTIVE_MS : REFRESH_IDLE_MS,
  );

  useEffect(() => {
    if (!valid) return;
    let active = true;
    const previous = document.title;
    api.getServer(id).then((server) => {
      if (!active) return;
      setServerName(server.name);
      document.title = `${server.name} · Map`;
    }).catch(() => { /* The map request reports access and connection errors. */ });
    return () => {
      active = false;
      document.title = previous;
    };
  }, [id, valid]);

  if (valid && !error && !world) {
    return (
      <div className="shared-map-page shared-map-center">
        <div className="spinner" />
      </div>
    );
  }

  if (!valid || (error && !world)) {
    return (
      <div className="shared-map-page">
        <div className="card" style={{ maxWidth: 480, margin: "2rem auto" }}>
          <p className="alert error" role="alert">{valid ? error : "Invalid server"}</p>
          {valid && <button className="btn small ghost" onClick={retry}>Try again</button>}
          <Link to={valid ? `/server/${id}` : "/"} className="btn">
            Back
          </Link>
        </div>
      </div>
    );
  }

  if (!world?.enabled) {
    return (
      <div className="shared-map-page">
        <div className="card" style={{ maxWidth: 480, margin: "2rem auto" }}>
          <h1 className="shared-map-title">{serverName}</h1>
          <p className="muted">Game-data API is not enabled on this server.</p>
          <button className="btn small ghost" onClick={retry}>Try again</button>
          <Link to={`/server/${id}`} className="btn">
            Back to server
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="shared-map-page">
      <header className="shared-map-header">
        <div className="row wrap" style={{ gap: "0.75rem", alignItems: "center" }}>
          <Link to={`/server/${id}`} className="btn small ghost">
            ← Server
          </Link>
          <div>
            <h1 className="shared-map-title">{serverName}</h1>
            <p className="muted shared-map-sub">Live Palworld map</p>
          </div>
        </div>
        {error && <span role="status">Showing the last snapshot. Reconnecting…</span>}
        {world.snapshot_time && (
          <span className="muted" style={{ fontSize: "0.85rem" }}>
            Snapshot {world.snapshot_time}
          </span>
        )}
        <ManageShares serverId={id} mapOnly />
      </header>
      <div className="shared-map-body">
        <PalworldWorldMap
          world={world}
          selected={selected}
          onSelect={setSelected}
          variant="fullscreen"
        />
      </div>
    </div>
  );
}
