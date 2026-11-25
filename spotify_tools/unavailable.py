from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from spotipy import Spotify

from spotify_tools.models import TrackItem
from spotify_tools.spotify import (
    LIKED_SONGS_ID,
    LIKED_SONGS_NAME,
    add_playlist_tracks,
    extract_playlist_id,
    fetch_liked_tracks,
    fetch_playlist_items,
    is_liked_songs_ref,
    paginate_playlists,
    remove_liked_tracks,
    remove_playlist_track_positions,
    resolve_playlist,
    with_retry,
)

DEFAULT_UNAVAILABLE_PLAYLIST_NAME = "🪦 Unavailable"


@dataclass
class ScanUnavailableResult:
    """Result of scanning a playlist or library for unavailable tracks."""

    source_id: str
    source_name: str
    is_public: bool
    total_items: int
    unavailable_tracks: list[TrackItem]
    skipped_count: int
    all_tracks: list[TrackItem] = field(default_factory=list)

    @property
    def unavailable_count(self) -> int:
        return len(self.unavailable_tracks)

    @property
    def unavailable_uris(self) -> list[str]:
        return [t.uri for t in self.unavailable_tracks if t.uri]

    @property
    def unavailable_positions(self) -> list[int]:
        return [t.position for t in self.unavailable_tracks]


def is_track_unavailable(
    item_or_track: dict[str, Any] | TrackItem,
    user_market: str | None = None,
) -> bool:
    """Check if a track is unavailable in Spotify.

    A track is deemed unavailable if:
      - It is a TrackItem and is_playable is False.
      - Its is_playable flag is explicitly False.
      - It has content restrictions (e.g. market, explicit, product).
      - Its available_markets list is empty or does not include the user's market.
    Local files are considered local (not unavailable catalog tracks).
    """
    if isinstance(item_or_track, TrackItem):
        return not item_or_track.is_playable

    track = item_or_track.get("item") or item_or_track.get("track") or item_or_track
    if not track or not isinstance(track, dict):
        return False

    is_local = bool(track.get("is_local") or item_or_track.get("is_local"))
    if is_local:
        return False

    if track.get("is_playable") is False:
        return True

    if track.get("restrictions"):
        return True

    if "available_markets" in track:
        markets = track.get("available_markets")
        if isinstance(markets, list):
            if len(markets) == 0:
                return True
            if user_market and user_market.upper() not in [m.upper() for m in markets]:
                return True

    return False


def get_user_market(sp: Spotify) -> str | None:
    """Attempt to retrieve the user's ISO country code."""
    try:
        me = with_retry(sp.current_user)
        if isinstance(me, dict):
            return me.get("country")
    except Exception:
        pass
    return None


def find_target_playlist(
    sp: Spotify,
    target_name_or_id: str = DEFAULT_UNAVAILABLE_PLAYLIST_NAME,
) -> dict[str, Any] | None:
    """Find a playlist by ID or exact / case-insensitive name match."""
    pl_id = extract_playlist_id(target_name_or_id)
    if pl_id:
        try:
            return with_retry(sp.playlist, pl_id)
        except Exception:
            pass

    target_clean = target_name_or_id.strip()
    target_lower = target_clean.casefold()

    playlists = paginate_playlists(sp)
    # Prefer exact match
    for p in playlists:
        name = (p.get("name") or "").strip()
        if name == target_clean:
            return p

    # Fallback to case-insensitive match
    for p in playlists:
        name = (p.get("name") or "").strip().casefold()
        if name == target_lower:
            return p

    return None


def get_or_create_unavailable_playlist(
    sp: Spotify,
    target_name_or_id: str = DEFAULT_UNAVAILABLE_PLAYLIST_NAME,
) -> dict[str, Any]:
    """Find existing unavailable target playlist or create it if missing."""
    found = find_target_playlist(sp, target_name_or_id)
    if found:
        return found

    pl_id = extract_playlist_id(target_name_or_id)
    if pl_id:
        raise SystemExit(f"Target playlist not found by ID: {target_name_or_id}")

    # Create new private playlist
    created = with_retry(
        sp._post,
        "me/playlists",
        payload={
            "name": target_name_or_id,
            "public": False,
            "collaborative": False,
            "description": "Graveyard for unavailable Spotify tracks",
        },
    )
    return created


def get_target_playlist_uris(sp: Spotify, target_playlist_id: str) -> set[str]:
    """Fetch existing track URIs in the target playlist to prevent duplicates."""
    items = fetch_playlist_items(sp, target_playlist_id)
    uris: set[str] = set()
    for item in items:
        track = item.get("item") or item.get("track") or {}
        uri = track.get("uri")
        if uri:
            uris.add(uri)
    return uris


def scan_playlist_for_unavailable(
    sp: Spotify,
    playlist_ref_or_dict: str | dict[str, Any],
    user_market: str | None = None,
) -> ScanUnavailableResult:
    """Scan a playlist for unavailable tracks."""
    if isinstance(playlist_ref_or_dict, str):
        if is_liked_songs_ref(playlist_ref_or_dict):
            return scan_liked_for_unavailable(sp, user_market=user_market)
        playlist = resolve_playlist(sp, playlist_ref_or_dict)
    else:
        playlist = playlist_ref_or_dict

    plid = playlist.get("id", "")
    plname = playlist.get("name") or "Untitled"
    is_public = bool(playlist.get("public"))

    if plid == LIKED_SONGS_ID:
        return scan_liked_for_unavailable(sp, user_market=user_market)

    user_market = user_market or get_user_market(sp)
    market_param = user_market or "from_token"

    raw_items = fetch_playlist_items(sp, plid, market=market_param)
    tracks = [
        TrackItem.from_spotify_item(item, i, user_market=user_market)
        for i, item in enumerate(raw_items)
    ]

    unavailable_tracks: list[TrackItem] = []
    skipped_count = 0
    for t in tracks:
        if t.is_local:
            skipped_count += 1
        elif not t.is_playable:
            unavailable_tracks.append(t)

    return ScanUnavailableResult(
        source_id=plid,
        source_name=plname,
        is_public=is_public,
        total_items=len(tracks),
        unavailable_tracks=unavailable_tracks,
        skipped_count=skipped_count,
        all_tracks=tracks,
    )


def scan_liked_for_unavailable(
    sp: Spotify,
    user_market: str | None = None,
) -> ScanUnavailableResult:
    """Scan saved library tracks (Liked Songs) for unavailable tracks."""
    user_market = user_market or get_user_market(sp)
    market_param = user_market or "from_token"

    raw_items = fetch_liked_tracks(sp, market=market_param)
    tracks = [
        TrackItem.from_spotify_item(item, i, user_market=user_market)
        for i, item in enumerate(raw_items)
    ]

    unavailable_tracks: list[TrackItem] = []
    skipped_count = 0
    for t in tracks:
        if t.is_local:
            skipped_count += 1
        elif not t.is_playable:
            unavailable_tracks.append(t)

    return ScanUnavailableResult(
        source_id=LIKED_SONGS_ID,
        source_name=LIKED_SONGS_NAME,
        is_public=False,
        total_items=len(tracks),
        unavailable_tracks=unavailable_tracks,
        skipped_count=skipped_count,
        all_tracks=tracks,
    )


def format_unavailable_report(
    unavailable_tracks: list[TrackItem],
    total_items: int,
    source_name: str,
    target_name: str = DEFAULT_UNAVAILABLE_PLAYLIST_NAME,
    verbose: bool = False,
) -> str:
    """Format unavailable tracks into a human-readable summary report."""
    if not unavailable_tracks:
        return f"All {total_items} track(s) in \"{source_name}\" are playable / available."

    lines: list[str] = [
        f"Unavailable tracks to move to \"{target_name}\" from \"{source_name}\" ({len(unavailable_tracks)} tracks):\n"
    ]

    for idx, track in enumerate(unavailable_tracks, 1):
        artists_str = ", ".join(track.artists) if track.artists else "Unknown Artist"
        lines.append(f"  [{idx}] \"{track.name}\" by {artists_str}")

        added_str = f" | Added: {track.added_at[:10]}" if track.added_at else ""
        album_str = f"Album: {track.album}" if track.album else ""
        pos_str = f"[pos #{track.position + 1}] "
        meta_str = f"      {pos_str}{album_str}{added_str}".rstrip()
        if meta_str.strip():
            lines.append(meta_str)

        if track.uri:
            lines.append(f"      URI:   {track.uri}")

        lines.append("")

    return "\n".join(lines).rstrip()


def move_unavailable_tracks(
    sp: Spotify,
    result: ScanUnavailableResult,
    target_playlist_id: str,
    existing_target_uris: set[str] | None = None,
) -> tuple[int, int]:
    """Move unavailable tracks to the target playlist and remove from the source.

    Args:
        sp: Authenticated Spotipy client.
        result: ScanUnavailableResult containing source info and tracks to move.
        target_playlist_id: ID of the destination graveyard playlist.
        existing_target_uris: Optional set of URIs already in the target playlist
            to avoid duplicate entries in the graveyard.

    Returns:
        tuple (added_to_target_count, removed_from_source_count)
    """
    valid_uris = [t.uri for t in result.unavailable_tracks if t.uri]
    if existing_target_uris is not None:
        uris_to_add = [u for u in valid_uris if u not in existing_target_uris]
    else:
        uris_to_add = valid_uris

    if uris_to_add:
        add_playlist_tracks(sp, target_playlist_id, uris_to_add)
        if existing_target_uris is not None:
            existing_target_uris.update(uris_to_add)

    # Remove from source
    if result.source_id == LIKED_SONGS_ID:
        tracks_to_remove = [t.uri or t.id for t in result.unavailable_tracks if (t.uri or t.id)]
        if tracks_to_remove:
            remove_liked_tracks(sp, tracks_to_remove)
        removed_count = len(tracks_to_remove)
    else:
        positions_to_remove = [(t.uri or "", t.position) for t in result.unavailable_tracks]
        remove_playlist_track_positions(
            sp,
            result.source_id,
            positions_to_remove,
            all_tracks=result.all_tracks or None,
        )
        removed_count = len(result.unavailable_tracks)

    return len(uris_to_add), removed_count
