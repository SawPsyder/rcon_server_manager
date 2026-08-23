"""Serialize online player lists onto player-count samples."""

from __future__ import annotations

import json
import re
from typing import Any

from app.services.identity import parse_net_id

# Harmless per-player extras that may appear on a public stats share.
# Identity-adjacent keys (account_name, steam_name, fls_id, platform) stay off.
PUBLIC_PLAYER_EXTRA_KEYS = frozenset({"level", "ping_ms", "life"})

# Dune reports a 16-hex-char FLS account id and uses it as the display name
# whenever the egg decoded no character name. ``parse_net_id`` cannot see it
# (no platform prefix, no 17-digit run), so public payloads need this shape
# too or they publish the account id as a nickname.
_ACCOUNT_ID_RE = re.compile(r"^[0-9A-Fa-f]{16}$")


def looks_like_identity(name: str) -> bool:
    """True when a display name is really an account id, not a nickname.

    The single test used by every public payload (chart tooltips, live roster,
    leaderboard) so all three redact the same set of strings.
    """
    text = (name or "").strip()
    if not text:
        return True
    if parse_net_id(text) is not None:
        return True
    return _ACCOUNT_ID_RE.fullmatch(text) is not None


def public_extra(raw: Any) -> dict[str, Any] | None:
    """Keep only allowlisted extra keys; empty/None values drop out."""
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    for key in PUBLIC_PLAYER_EXTRA_KEYS:
        value = raw.get(key)
        if value in (None, ""):
            continue
        out[key] = value
    return out or None


def _int_score(raw: Any) -> int | None:
    if raw in (None, ""):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def roster_from_player_list(player_list: list[Any] | None) -> list[dict[str, Any]]:
    """
    Compact roster for storage/API: name + optional steamid, score, extras.

    Dedupes by steamid when present, else by name. steamid stays in the stored
    JSON so a public share can join extras onto presence rows; it is stripped
    before any public response.
    """
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for p in player_list or []:
        if not isinstance(p, dict):
            continue
        name = str(p.get("name") or "").strip()
        sid = str(p.get("steamid") or p.get("steam_id") or "").strip()
        if not name and not sid:
            continue
        if sid:
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
        else:
            key = name.lower()
            if key in seen_names:
                continue
            seen_names.add(key)
        entry: dict[str, Any] = {"name": name or sid}
        if sid:
            entry["steamid"] = sid
        score = _int_score(p.get("score"))
        if score is not None:
            entry["score"] = score
        extra = public_extra(p.get("extra"))
        if extra:
            entry["extra"] = extra
        out.append(entry)
    out.sort(key=lambda e: str(e.get("name") or "").lower())
    return out


def roster_to_json(roster: list[dict[str, Any]] | None) -> str:
    try:
        return json.dumps(roster or [], ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return "[]"


def roster_from_json(raw: str | None) -> list[dict[str, Any]]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data:
        if isinstance(item, str):
            name = item.strip()
            if name:
                out.append({"name": name})
            continue
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        sid = str(item.get("steamid") or "").strip()
        if not name and not sid:
            continue
        entry: dict[str, Any] = {"name": name or sid}
        if sid:
            entry["steamid"] = sid
        score = _int_score(item.get("score"))
        if score is not None:
            entry["score"] = score
        extra = public_extra(item.get("extra"))
        if extra:
            entry["extra"] = extra
        out.append(entry)
    return out


def roster_names(roster: list[dict[str, Any]] | None) -> list[str]:
    return [r["name"] for r in (roster or []) if r.get("name")]


def roster_by_steamid(roster: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """Index a stored roster by steamid (entries without one are skipped)."""
    out: dict[str, dict[str, Any]] = {}
    for row in roster or []:
        sid = str(row.get("steamid") or "").strip()
        if sid:
            out[sid] = row
    return out
