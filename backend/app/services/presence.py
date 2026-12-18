"""Track player sessions from continuous sampling.

Definitions:
- session_seconds: time in the current continuous presence window
- total_seconds: sum of all observed presence across visits
- visit_count: number of times a player was picked up after not being
  present on the previous sample (re-join / new session)

Rows are keyed by the net id exactly as the adapter emitted it - a bare
SteamID64 for Source games, a platform-prefixed id (``gdk_2535…``) for Palworld
crossplay. ``identity.parse_net_id`` decides what counts as a real identity, so
presence, moderation logs and the identity cache all agree on who is who.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy.orm import Session

from app.models import PlayerServerStats
from app.services.identity_links import load_link_map, person_key


def _remember(db: Session, identity: tuple[str, str] | None, name: str) -> None:
    """Feed identity_cache so ban lists and dossiers never re-resolve this id.

    Only Steam has a public profile URL; handing one to an Xbox or PSN id would
    point the dossier at a Steam page that does not exist.
    """
    if identity is None or not name:
        return
    platform, external_id = identity
    if not external_id or name == external_id:
        return
    try:
        from app.services.identity import remember_identity

        remember_identity(
            db,
            platform=platform,
            external_id=external_id,
            display_name=name,
            profile_url=(
                f"https://steamcommunity.com/profiles/{external_id}"
                if platform == "steam"
                else ""
            ),
            source="presence",
        )
    except Exception:  # noqa: BLE001 - never let name caching break a sample
        pass


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def format_duration(seconds: float | int) -> str:
    secs = max(0, int(seconds))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"


def update_presence(
    db: Session,
    server_id: int,
    online_players: Iterable[dict[str, Any]],
    now: datetime | None = None,
    max_tick_seconds: float = 180.0,
) -> dict[str, PlayerServerStats]:
    """
    Apply one sample of online humans to presence tables.

    online_players items need at least: steamid, name; optional ip, score.
    Returns map steam_id -> stats row for currently online players.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    from app.services.identity import MAX_NET_ID_LENGTH, parse_net_id

    current: dict[str, dict[str, Any]] = {}
    identities: dict[str, tuple[str, str]] = {}
    for p in online_players:
        net_id = str(p.get("steamid") or "").strip()
        # Rows are keyed on the raw id, so it has to fit the column. Adapters
        # emit clean ids; anything longer is parse noise, not a player.
        if not net_id or len(net_id) > MAX_NET_ID_LENGTH:
            continue
        parsed = parse_net_id(net_id)
        if parsed is None:
            # Unrecognisable ids (RCON parse noise, blanks) never become rows
            continue
        current[net_id] = p
        identities[net_id] = parsed

    # Only open sessions and returning accounts can change this tick.
    rows = (
        db.query(PlayerServerStats)
        .filter(
            PlayerServerStats.server_id == server_id,
            PlayerServerStats.session_started_at.isnot(None)
            | PlayerServerStats.steam_id.in_(current.keys()),
        )
        .all()
    )
    by_steam = {r.steam_id: r for r in rows}
    online_stats: dict[str, PlayerServerStats] = {}

    for steam, p in current.items():
        name = str(p.get("name") or "").strip() or steam
        ip = str(p.get("ip") or "").strip()
        try:
            score = int(p.get("score") or 0)
        except (TypeError, ValueError):
            score = 0

        stats = by_steam.get(steam)
        if stats is None:
            stats = PlayerServerStats(
                server_id=server_id,
                steam_id=steam,
                last_name=name,
                first_seen_at=now,
                last_seen_at=now,
                total_seconds=0,
                visit_count=1,
                session_started_at=now,
                last_ip=ip,
                last_score=score,
            )
            db.add(stats)
            by_steam[steam] = stats
            online_stats[steam] = stats
            _remember(db, identities.get(steam), name)
            continue

        last_seen = _aware(stats.last_seen_at) or now
        session_start = _aware(stats.session_started_at)

        if session_start is None:
            # New visit: seen after absence. last_seen_at still holds the end of
            # the previous session, so capture it before the update below
            # overwrites it - that value is otherwise gone for good.
            stats.previous_seen_at = stats.last_seen_at
            stats.visit_count = int(stats.visit_count or 0) + 1
            stats.session_started_at = now
        else:
            # Still (or again) in a session - accumulate time since last tick
            delta = (now - last_seen).total_seconds()
            if delta > 0:
                delta = min(delta, max_tick_seconds)
                stats.total_seconds = int(stats.total_seconds or 0) + int(delta)

        stats.last_seen_at = now
        stats.last_name = name
        if ip:
            stats.last_ip = ip
        stats.last_score = score
        online_stats[steam] = stats
        _remember(db, identities.get(steam), name)

    # Close sessions for players no longer present
    for steam, stats in by_steam.items():
        if steam in current:
            continue
        if stats.session_started_at is not None:
            # Credit final slice from last_seen to now (capped), then close
            last_seen = _aware(stats.last_seen_at) or now
            delta = (now - last_seen).total_seconds()
            if 0 < delta <= max_tick_seconds:
                stats.total_seconds = int(stats.total_seconds or 0) + int(delta)
            stats.session_started_at = None

    return online_stats


def session_is_current(row: PlayerServerStats, sample_at: datetime | None) -> bool:
    """An unreachable server gets a sample but no presence update.

    The collector timestamps both writes together. Allow one second for
    timestamp precision and accept more recent on-demand status updates.
    """
    if row.session_started_at is None:
        return False
    latest = _aware(sample_at)
    seen = _aware(row.last_seen_at)
    return latest is None or (seen is not None and seen >= latest - timedelta(seconds=1))


def competition_ranks(scored: list[tuple[str, int]]) -> dict[str, int]:
    """Competition ranking 1,2,2,4 on (key, score desc, key asc)."""
    ordered = sorted(scored, key=lambda x: (-x[1], x[0]))
    ranks: dict[str, int] = {}
    prev_score: int | None = None
    prev_rank = 0
    for index, (key, score) in enumerate(ordered, start=1):
        if prev_score is None or score != prev_score:
            prev_rank = index
            prev_score = score
        ranks[key] = prev_rank
    return ranks


@dataclass
class Playtime:
    seconds: int = 0
    visits: int = 0
    rank: int = 0


def server_playtime(db: Session, server_id: int) -> tuple[dict[str, Playtime], int]:
    """Per-account lookup of person-level totals and rank, like the Top 25."""
    from app.services.identity import parse_net_id

    links = load_link_map(db)
    people: dict[str, Playtime] = {}
    accounts: dict[str, Playtime] = {}
    rows = db.query(
        PlayerServerStats.steam_id, PlayerServerStats.total_seconds, PlayerServerStats.visit_count
    ).filter(PlayerServerStats.server_id == server_id)
    for net_id, seconds, visits in rows.yield_per(1000):
        identity = parse_net_id(net_id)
        if not identity:
            continue
        key = person_key(*identity, links)
        person = people.setdefault(key, Playtime())
        person.seconds += seconds
        person.visits += visits
        accounts[net_id] = person
    for key, rank in competition_ranks([(k, p.seconds) for k, p in people.items()]).items():
        people[key].rank = rank
    return accounts, len(people)


def format_ago(dt: datetime | None, now: datetime) -> str:
    """Human-friendly elapsed-time label, with no "are they here now" judgement.

    Kept separate from :func:`format_last_seen` because a *past* visit that
    ended 30 seconds ago is "just now", never "Online".
    """
    if dt is None:
        return "-"
    dt = _aware(dt)
    if dt is None:
        return "-"
    delta = (now - dt).total_seconds()
    if delta < 0:
        delta = 0
    if delta < 90:
        return "just now"
    if delta < 3600:
        mins = int(delta // 60)
        return f"{mins}m ago"
    if delta < 86400:
        hours = int(delta // 3600)
        return f"{hours}h ago"
    days = int(delta // 86400)
    if days < 14:
        return f"{days}d ago"
    return dt.strftime("%Y-%m-%d %H:%M")


def format_last_seen(dt: datetime | None, now: datetime) -> str:
    """Human-friendly last-seen label."""
    if dt is None:
        return "-"
    dt = _aware(dt)
    if dt is None:
        return "-"
    # Online right now if seen within ~2 sample intervals
    delta = (now - dt).total_seconds()
    if delta < 0:
        delta = 0
    if delta < 90:
        return "Online"
    if delta < 3600:
        mins = int(delta // 60)
        return f"{mins}m ago" if mins > 0 else "just now"
    if delta < 86400:
        hours = int(delta // 3600)
        return f"{hours}h ago"
    days = int(delta // 86400)
    if days < 14:
        return f"{days}d ago"
    return dt.strftime("%Y-%m-%d %H:%M")


def enrich_player_list(
    db: Session,
    server_id: int,
    player_list: list[dict[str, Any]],
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Attach session/total/visit/rank/last_seen stats to a raw player list."""
    if not player_list:
        return []
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    totals, ranked_players = server_playtime(db, server_id)

    steam_ids = [
        str(p.get("steamid") or "").strip()
        for p in player_list
        if str(p.get("steamid") or "").strip()
    ]
    if not steam_ids:
        return [
            {
                **p,
                "steamid": p.get("steamid") or "",
                "ip": p.get("ip") or "",
                "session_seconds": 0,
                "session_pretty": "0s",
                "total_seconds": 0,
                "total_pretty": "0s",
                "visit_count": 0,
                "rank": None,
                "ranked_players": ranked_players,
                "last_seen_at": None,
                "last_seen_pretty": "-",
                "previous_seen_at": None,
                "previous_seen_pretty": "-",
            }
            for p in player_list
        ]

    rows = (
        db.query(PlayerServerStats)
        .filter(
            PlayerServerStats.server_id == server_id,
            PlayerServerStats.steam_id.in_(steam_ids),
        )
        .all()
    )
    by_steam = {r.steam_id: r for r in rows}

    out: list[dict[str, Any]] = []
    for p in player_list:
        steam = str(p.get("steamid") or "").strip()
        stats = by_steam.get(steam)
        session_seconds = 0
        total_seconds = 0
        visit_count = 0
        person = totals.get(steam)
        rank = person.rank if person else None
        last_seen_at: datetime | None = None
        last_seen_pretty = "-"
        previous_seen_at: datetime | None = None
        # Every row here is someone online, so "when were they last here before
        # now" is the only reading of last-seen that carries information.
        previous_seen_pretty = "-"
        if stats:
            total_seconds = person.seconds if person else int(stats.total_seconds or 0)
            visit_count = person.visits if person else int(stats.visit_count or 0)
            start = _aware(stats.session_started_at)
            if start is not None:
                session_seconds = max(0, int((now - start).total_seconds()))
            last_seen_at = _aware(stats.last_seen_at)
            if start is not None:
                last_seen_pretty = "Online"
            else:
                last_seen_pretty = format_last_seen(last_seen_at, now)
            previous_seen_at = _aware(stats.previous_seen_at)
            if previous_seen_at is not None:
                previous_seen_pretty = format_ago(previous_seen_at, now)
            elif int(stats.visit_count or 0) <= 1:
                # Never seen leaving and coming back - this is their first visit
                previous_seen_pretty = "First visit"
        out.append(
            {
                **p,
                "steamid": steam,
                "ip": p.get("ip") or (stats.last_ip if stats else "") or "",
                "session_seconds": session_seconds,
                "session_pretty": format_duration(session_seconds),
                "total_seconds": total_seconds,
                "total_pretty": format_duration(total_seconds),
                "visit_count": visit_count,
                "rank": rank,
                "ranked_players": ranked_players,
                "last_seen_at": last_seen_at.isoformat() if last_seen_at else None,
                "last_seen_pretty": last_seen_pretty,
                "previous_seen_at": (
                    previous_seen_at.isoformat() if previous_seen_at else None
                ),
                "previous_seen_pretty": previous_seen_pretty,
            }
        )
    return out

