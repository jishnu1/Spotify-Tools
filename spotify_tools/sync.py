from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from spotipy import Spotify

from spotify_tools.models import TrackItem
from spotify_tools.spotify import (
    LIKED_SONGS_ID,
    LIKED_SONGS_NAME,
    add_liked_tracks,
    check_liked_tracks,
    fetch_liked_tracks,
    fetch_playlist_items,
    is_liked_songs_ref,
    resolve_playlist,
)


@dataclass
class SyncPlaylistResult:
    """Result of checking a playlist against Liked Songs."""

    playlist_id: str
    playlist_name: str
    is_public: bool
    total_items: int
    unique_tracks_count: int
    already_liked_count: int
    unliked_tracks: list[TrackItem]
    skipped_count: int

    @property
    def unliked_count(self) -> int:
        return len(self.unliked_tracks)

    @property
    def unliked_ids(self) -> list[str]:
        return [t.id for t in self.unliked_tracks if t.id]

    @property
    def unliked_uris(self) -> list[str]:
        return [t.uri for t in self.unliked_tracks if t.uri]


def check_playlist_liked_status(
    sp: Spotify,
    playlist_ref_or_dict: str | dict[str, Any],
    known_liked: set[str] | None = None,
) -> SyncPlaylistResult:
    """Check which tracks from a playlist are missing from the user's Liked Songs library.

    Args:
        sp: Authenticated Spotipy client.
        playlist_ref_or_dict: Playlist ID, URL, name, or resolved dict.
        known_liked: Optional set of track IDs known to already be liked (updated in-place).

    Returns:
        SyncPlaylistResult with detailed breakdown of tracks.
    """
    if isinstance(playlist_ref_or_dict, str):
        if is_liked_songs_ref(playlist_ref_or_dict):
            playlist = {
                "id": LIKED_SONGS_ID,
                "name": LIKED_SONGS_NAME,
                "public": False,
            }
        else:
            playlist = resolve_playlist(sp, playlist_ref_or_dict)
    else:
        playlist = playlist_ref_or_dict

    plid = playlist.get("id", "")
    plname = playlist.get("name") or "Untitled"
    is_public = bool(playlist.get("public"))

    if plid == LIKED_SONGS_ID:
        raw_items = fetch_liked_tracks(sp)
        tracks = [TrackItem.from_spotify_item(item, i) for i, item in enumerate(raw_items)]
        unique_ids = {t.id for t in tracks if t.id}
        if known_liked is not None:
            known_liked.update(unique_ids)
        return SyncPlaylistResult(
            playlist_id=LIKED_SONGS_ID,
            playlist_name=LIKED_SONGS_NAME,
            is_public=False,
            total_items=len(tracks),
            unique_tracks_count=len(unique_ids),
            already_liked_count=len(unique_ids),
            unliked_tracks=[],
            skipped_count=sum(1 for t in tracks if not t.id),
        )

    raw_items = fetch_playlist_items(sp, plid)
    tracks = [TrackItem.from_spotify_item(item, i) for i, item in enumerate(raw_items)]

    valid_tracks: list[TrackItem] = []
    skipped_count = 0
    for t in tracks:
        if t.is_local or not t.id:
            skipped_count += 1
        elif t.uri and not t.uri.startswith("spotify:track:"):
            skipped_count += 1
        else:
            valid_tracks.append(t)

    unique_tracks: dict[str, TrackItem] = {}
    for t in valid_tracks:
        assert t.id is not None
        if t.id not in unique_tracks:
            unique_tracks[t.id] = t

    ids_to_check: list[str] = []
    already_liked_count = 0
    unliked_tracks: list[TrackItem] = []

    for tid, t in unique_tracks.items():
        if known_liked is not None and tid in known_liked:
            already_liked_count += 1
        else:
            ids_to_check.append(tid)

    if ids_to_check:
        results = check_liked_tracks(sp, ids_to_check)
        for tid, is_liked in zip(ids_to_check, results):
            if is_liked:
                already_liked_count += 1
                if known_liked is not None:
                    known_liked.add(tid)
            else:
                unliked_tracks.append(unique_tracks[tid])

    return SyncPlaylistResult(
        playlist_id=plid,
        playlist_name=plname,
        is_public=is_public,
        total_items=len(tracks),
        unique_tracks_count=len(unique_tracks),
        already_liked_count=already_liked_count,
        unliked_tracks=unliked_tracks,
        skipped_count=skipped_count,
    )


def sync_unliked_tracks(
    sp: Spotify,
    unliked_tracks: list[TrackItem],
    known_liked: set[str] | None = None,
) -> int:
    """Add unliked tracks to Liked Songs.

    Args:
        sp: Authenticated Spotipy client.
        unliked_tracks: List of TrackItem objects to add.
        known_liked: Optional set of known liked track IDs to update in-place.

    Returns:
        Number of tracks added.
    """
    ids = [t.id for t in unliked_tracks if t.id]
    if not ids:
        return 0
    add_liked_tracks(sp, ids)
    if known_liked is not None:
        known_liked.update(ids)
    return len(ids)


def format_sync_report(
    unliked_tracks: list[TrackItem],
    total_items: int,
    already_liked_count: int,
    playlist_name: str,
    verbose: bool = False,
) -> str:
    """Format unliked tracks into a human-readable summary report (similar to dedupe)."""
    if not unliked_tracks:
        return f"All {total_items} track(s) in \"{playlist_name}\" are already saved in Liked Songs."

    lines: list[str] = [
        f"Tracks to add to Liked Songs ({len(unliked_tracks)} tracks):\n"
    ]

    for idx, track in enumerate(unliked_tracks, 1):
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

