from __future__ import annotations

import re
import time
from typing import Any, Callable, TypeVar
from urllib.parse import urlparse

from spotipy import Spotify
from spotipy.exceptions import SpotifyException

from spotify_tools.models import PlaylistBackup, PlaylistInfo, TrackItem

T = TypeVar("T")
BATCH_SIZE = 100
PLAYLIST_ID_RE = re.compile(r"^[A-Za-z0-9]{22}$")
LIKED_SONGS_ID = "liked"
LIKED_SONGS_NAME = "Liked Songs"


def is_liked_songs_ref(value: str | None) -> bool:
    if not value or not isinstance(value, str):
        return False
    v = value.strip().casefold()
    if v in {"liked", "liked-songs", "liked_songs", "liked songs", "collection", "saved", "saved-tracks"}:
        return True
    if v == "spotify:collection:tracks" or (v.startswith("spotify:user:") and v.endswith(":collection")):
        return True
    try:
        parsed = urlparse(value.strip())
        if parsed.netloc.endswith("spotify.com"):
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) >= 1 and parts[0] == "collection":
                return True
    except Exception:
        pass
    return False


def with_retry(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    last_error: SpotifyException | None = None
    for attempt in range(6):
        try:
            return fn(*args, **kwargs)
        except SpotifyException as exc:
            last_error = exc
            if exc.http_status != 429:
                raise
            retry_after = 1
            if exc.headers and exc.headers.get("Retry-After"):
                try:
                    retry_after = int(exc.headers["Retry-After"])
                except (TypeError, ValueError):
                    retry_after = 1
            print(f"Rate limited by Spotify (HTTP 429). Retrying after {retry_after + 1}s...", flush=True)
            time.sleep(retry_after + 1)
    assert last_error is not None
    raise last_error


def extract_playlist_id(value: str) -> str | None:
    value = value.strip()
    if PLAYLIST_ID_RE.fullmatch(value):
        return value
    if value.startswith("spotify:playlist:"):
        return value.split(":")[-1]
    parsed = urlparse(value)
    if parsed.netloc.endswith("spotify.com"):
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] == "playlist":
            return parts[1].split("?")[0]
    return None


def paginate_playlists(sp: Spotify) -> list[dict[str, Any]]:
    playlists: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = with_retry(sp.current_user_playlists, limit=50, offset=offset)
        items = [item for item in (page.get("items") or []) if item and item.get("id")]
        playlists.extend(items)
        if not page.get("next"):
            break
        raw_batch = page.get("items") or []
        offset += len(raw_batch)
        if not raw_batch:
            break
    return playlists


def resolve_playlist(sp: Spotify, query: str) -> dict[str, Any]:
    if is_liked_songs_ref(query):
        return {
            "id": LIKED_SONGS_ID,
            "name": LIKED_SONGS_NAME,
            "description": "Saved library tracks",
            "public": False,
            "collaborative": False,
            "owner": {"id": ""},
            "snapshot_id": "",
        }

    playlist_id = extract_playlist_id(query)
    if playlist_id:
        return with_retry(sp.playlist, playlist_id)

    needle = query.strip().casefold()
    matches = [p for p in paginate_playlists(sp) if (p.get("name") or "").casefold() == needle]
    if len(matches) == 1:
        return with_retry(sp.playlist, matches[0]["id"])
    if len(matches) > 1:
        ids = ", ".join(p["id"] for p in matches)
        raise SystemExit(f"Multiple playlists named '{query}'. Use an ID instead: {ids}")
    raise SystemExit(f"Playlist not found: {query}")


def fetch_playlist_items(
    sp: Spotify, playlist_id: str, market: str | None = None
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    offset = 0
    plid = sp._get_id("playlist", playlist_id)
    while True:
        kwargs: dict[str, Any] = {
            "offset": offset,
            "limit": 100,
            "additional_types": "track,episode",
        }
        if market:
            kwargs["market"] = market
        page = with_retry(
            sp._get,
            f"playlists/{plid}/items",
            **kwargs,
        )
        raw_batch = page.get("items") or []
        batch = [item for item in raw_batch if item]
        items.extend(batch)
        if not page.get("next"):
            break
        offset += len(raw_batch)
        if not raw_batch:
            break
    return items


def fetch_liked_tracks(
    sp: Spotify, market: str | None = None
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    offset = 0
    while True:
        kwargs: dict[str, Any] = {"limit": 50, "offset": offset}
        if market:
            kwargs["market"] = market
        page = with_retry(sp.current_user_saved_tracks, **kwargs)
        raw_batch = page.get("items") or []
        batch = [item for item in raw_batch if item]
        items.extend(batch)
        if not page.get("next"):
            break
        offset += len(raw_batch)
        if not raw_batch:
            break
    return items


def build_liked_backup(
    sp: Spotify, tracks: list[TrackItem] | None = None
) -> PlaylistBackup:
    owner_id = ""
    try:
        me = with_retry(sp.current_user)
        owner_id = (me.get("id") or "") if isinstance(me, dict) else ""
    except Exception:
        pass

    if tracks is None:
        raw_items = fetch_liked_tracks(sp)
        tracks = [TrackItem.from_spotify_item(item, i) for i, item in enumerate(raw_items)]
    playlist_info = PlaylistInfo(
        id=LIKED_SONGS_ID,
        name=LIKED_SONGS_NAME,
        description="Saved library tracks",
        public=False,
        collaborative=False,
        owner_id=owner_id,
        snapshot_id="",
    )
    return PlaylistBackup(playlist=playlist_info, tracks=tracks)


def build_backup(
    sp: Spotify,
    playlist_ref_or_dict: str | dict[str, Any],
    tracks: list[TrackItem] | None = None,
) -> PlaylistBackup:
    if isinstance(playlist_ref_or_dict, str) and is_liked_songs_ref(playlist_ref_or_dict):
        return build_liked_backup(sp, tracks=tracks)
    if isinstance(playlist_ref_or_dict, dict):
        playlist = playlist_ref_or_dict
    else:
        playlist = resolve_playlist(sp, playlist_ref_or_dict)
    if playlist.get("id") == LIKED_SONGS_ID:
        return build_liked_backup(sp, tracks=tracks)
    if tracks is None:
        raw_items = fetch_playlist_items(sp, playlist["id"])
        tracks = [TrackItem.from_spotify_item(item, i) for i, item in enumerate(raw_items)]
    return PlaylistBackup(playlist=PlaylistInfo.from_spotify(playlist), tracks=tracks)


def _chunks(values: list[str], size: int = BATCH_SIZE):
    for i in range(0, len(values), size):
        yield values[i : i + size]


def replace_playlist_tracks(sp: Spotify, playlist_id: str, uris: list[str]) -> None:
    plid = sp._get_id("playlist", playlist_id)
    if not uris:
        with_retry(sp._put, f"playlists/{plid}/items", payload={"uris": []})
        return
    first, rest = uris[:BATCH_SIZE], uris[BATCH_SIZE:]
    with_retry(sp._put, f"playlists/{plid}/items", payload={"uris": first})
    for chunk in _chunks(rest):
        with_retry(sp._post, f"playlists/{plid}/items", payload=chunk)


def add_playlist_tracks(sp: Spotify, playlist_id: str, uris: list[str]) -> None:
    plid = sp._get_id("playlist", playlist_id)
    for chunk in _chunks(uris):
        with_retry(sp._post, f"playlists/{plid}/items", payload=chunk)


def create_playlist_from_backup(
    sp: Spotify,
    backup: PlaylistBackup,
    name: str | None = None,
) -> dict[str, Any]:
    playlist_name = name or backup.playlist.name
    existing_names = {(p.get("name") or "") for p in paginate_playlists(sp)}
    if playlist_name in existing_names:
        playlist_name = f"{playlist_name} (restored)"
    created = with_retry(
        sp._post,
        "me/playlists",
        payload={
            "name": playlist_name,
            "public": backup.playlist.public,
            "collaborative": False,
            "description": backup.playlist.description or "",
        },
    )
    add_playlist_tracks(sp, created["id"], backup.restorable_uris())
    return created


def remove_playlist_track_positions(
    sp: Spotify,
    playlist_id: str,
    track_positions: list[tuple[str, int]],
    snapshot_id: str | None = None,
    all_tracks: list[TrackItem] | None = None,
) -> str | None:
    """Remove tracks from a Spotify playlist by position.

    Spotify's modern Web API deprecated specific position removals on the
    DELETE /playlists/{id}/tracks endpoint (returning 403 Forbidden). To
    cleanly and reliably eliminate duplicates without deleting all instances of
    a track, we reconstruct the retained track sequence and update the playlist
    via PUT/POST /playlists/{id}/items.

    Args:
        sp: Authenticated Spotipy client.
        playlist_id: ID or URL of the playlist.
        track_positions: List of (uri, position) tuples to delete.
        snapshot_id: Optional playlist snapshot ID.
        all_tracks: Optional pre-fetched list of TrackItem objects for efficiency.

    Returns:
        The latest snapshot_id from Spotify after update, or None.
    """
    if not track_positions:
        return snapshot_id

    plid = sp._get_id("playlist", playlist_id)
    if all_tracks is None:
        raw_items = fetch_playlist_items(sp, plid)
        all_tracks = [TrackItem.from_spotify_item(item, i) for i, item in enumerate(raw_items)]

    positions_to_remove = {pos for _, pos in track_positions}
    retained_uris = [
        t.uri for t in all_tracks
        if t.position not in positions_to_remove and t.uri
    ]
    replace_playlist_tracks(sp, plid, retained_uris)
    return None


def to_track_uri(track_ref: str) -> str:
    """Ensure a track identifier is formatted as a Spotify track URI."""
    track_ref = track_ref.strip()
    if track_ref.startswith("spotify:"):
        return track_ref
    if "open.spotify.com/track/" in track_ref:
        track_ref = track_ref.split("track/")[1].split("?")[0]
    return f"spotify:track:{track_ref}"


def remove_liked_tracks(sp: Spotify, track_uris_or_ids: list[str]) -> None:
    """Remove tracks from the current user's 'Liked Songs' library.

    Uses Spotify's modern DELETE /v1/me/library endpoint (up to 40 URIs per request).
    Falls back to DELETE /v1/me/tracks if needed.

    Args:
        sp: Authenticated Spotipy client.
        track_uris_or_ids: List of track URIs or IDs to remove.
    """
    valid_tracks = [t for t in track_uris_or_ids if t]
    if not valid_tracks:
        return

    uris = [to_track_uri(t) for t in valid_tracks]
    for i in range(0, len(uris), 40):
        chunk = uris[i : i + 40]
        try:
            with_retry(sp._delete, "me/library", uris=",".join(chunk))
        except SpotifyException as exc:
            if exc.http_status in (404, 403):
                legacy_ids = [u.split(":")[-1] for u in chunk]
                with_retry(sp.current_user_saved_tracks_delete, tracks=legacy_ids)
            else:
                raise


def add_liked_tracks(sp: Spotify, track_uris_or_ids: list[str]) -> None:
    """Add tracks to the current user's 'Liked Songs' library.

    Uses Spotify's modern PUT /v1/me/library endpoint (up to 40 URIs per request).
    Falls back to PUT /v1/me/tracks if needed.

    Args:
        sp: Authenticated Spotipy client.
        track_uris_or_ids: List of track URIs or IDs to add.
    """
    valid_tracks = [t for t in track_uris_or_ids if t]
    if not valid_tracks:
        return

    uris = [to_track_uri(t) for t in valid_tracks]
    for i in range(0, len(uris), 40):
        chunk = uris[i : i + 40]
        try:
            with_retry(sp._put, "me/library", uris=",".join(chunk))
        except SpotifyException as exc:
            if exc.http_status in (404, 403):
                legacy_ids = [u.split(":")[-1] for u in chunk]
                with_retry(sp.current_user_saved_tracks_add, tracks=legacy_ids)
            else:
                raise


def check_liked_tracks(sp: Spotify, track_uris_or_ids: list[str]) -> list[bool]:
    """Check if tracks are saved in the current user's 'Liked Songs' library.

    Uses Spotify's modern /v1/me/library/contains endpoint (up to 40 URIs per request).
    Falls back to /v1/me/tracks/contains if needed.

    Args:
        sp: Authenticated Spotipy client.
        track_uris_or_ids: List of track URIs or IDs to check.

    Returns:
        List of booleans corresponding to each track in the input list.
    """
    valid_tracks = [t for t in track_uris_or_ids if t]
    if not valid_tracks:
        return []

    uris = [to_track_uri(t) for t in valid_tracks]
    results: list[bool] = []
    # Spotify's me/library/contains endpoint supports up to 40 URIs per GET call
    for i in range(0, len(uris), 40):
        chunk = uris[i : i + 40]
        try:
            batch_results = with_retry(sp._get, "me/library/contains", uris=",".join(chunk))
        except SpotifyException as exc:
            if exc.http_status in (404,):
                legacy_ids = [u.split(":")[-1] for u in chunk]
                batch_results = with_retry(sp.current_user_saved_tracks_contains, tracks=legacy_ids)
            else:
                raise
        if isinstance(batch_results, list):
            results.extend(batch_results)
        else:
            results.extend([bool(b) for b in (batch_results or [])])
    return results


