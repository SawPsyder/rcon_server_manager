import { useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api";
import { useMapSnapshot } from "../lib/useMapSnapshot";
import PalworldWorldMap, { MapSelection } from "../components/PalworldWorldMap";
import { usePublicShare } from "../lib/usePublicShare";

// The API caches a world snapshot for five seconds across all viewers.
const SHARE_REFRESH_MS = 5_000;

export default function SharedMapPage() {
  const { token } = useParams<{ token: string }>();
  const { meta, error, missing, retry, revoke } = usePublicShare(
    token, api.publicMapMeta, "Live map"
  );
  const [selected, setSelected] = useState<MapSelection>(null);
  const { world, error: worldError, retry: retryWorld } = useMapSnapshot(
    meta ? token : undefined, api.publicMapWorld, SHARE_REFRESH_MS, revoke,
  );
  const tryAgain = meta ? retryWorld : retry;

  if (missing || (!world && (error || worldError))) {
    return (
      <div className="shared-map-page">
        <div className="card" style={{ maxWidth: 420, margin: "2rem auto" }}>
          <h1 className="shared-chart-title">Unavailable</h1>
          <p className="muted">
            {missing ? "This map link is invalid or has been revoked." : error || worldError}
          </p>
          {!missing && <button className="btn small ghost" onClick={tryAgain}>Try again</button>}
        </div>
      </div>
    );
  }

  if (!world || !meta) {
    return (
      <div className="shared-map-page shared-map-center">
        <div className="spinner" />
        <p className="muted">Loading map…</p>
      </div>
    );
  }

  const serverName = meta.server_name || "Server";
  if (!world.enabled) {
    return (
      <div className="shared-map-page">
        <div className="card" style={{ maxWidth: 480, margin: "2rem auto" }}>
          <h1 className="shared-chart-title">{serverName}</h1>
          <p className="muted">
            Live world data is not available (game-data API disabled on the server).
          </p>
          <button className="btn small ghost" onClick={tryAgain}>Try again</button>
        </div>
      </div>
    );
  }

  return (
    <div className="shared-map-page">
      <header className="shared-map-header">
        <div>
          <h1 className="shared-map-title">{serverName}</h1>
          <p className="muted shared-map-sub">Live Palworld map</p>
        </div>
        {worldError && <span role="status">Showing the last snapshot. Reconnecting…</span>}
        {world.snapshot_time && (
          <span className="muted" style={{ fontSize: "0.85rem" }}>
            Snapshot {world.snapshot_time}
          </span>
        )}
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
