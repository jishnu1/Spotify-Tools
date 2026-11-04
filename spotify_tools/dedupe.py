from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from spotify_tools.models import TrackItem


@dataclass
class DuplicateGroup:
    """Represents a group of duplicate tracks identified in a playlist."""

    key: str
    kept: TrackItem
    duplicates: list[TrackItem]
    strategy: str

    @property
    def total_count(self) -> int:
        return 1 + len(self.duplicates)

    @property
    def duplicate_count(self) -> int:
        return len(self.duplicates)

    @property
    def duplicate_positions(self) -> list[int]:
        return [t.position for t in self.duplicates]

    @property
    def duplicate_uris(self) -> list[str]:
        return [t.uri for t in self.duplicates if t.uri]


def normalize_artist(artist: str) -> str:
    """Normalize artist name for fuzzy comparison."""
    if not artist:
        return ""
    a = artist.casefold().strip()
    a = re.sub(r"[^\w\s]", "", a)
    return re.sub(r"\s+", " ", a).strip()


def normalize_title(title: str, fuzzy: bool = True) -> str:
    """Normalize track title for comparison.
    
    If fuzzy=True, strips extraneous descriptors such as '(Remastered)',
    ' - 2011 Remaster', '(feat. ...)', ' - Radio Edit', etc.
    """
    if not title:
        return ""
    t = title.casefold().strip()
    if not fuzzy:
        # Standard clean: lowercase and normalize whitespace
        return re.sub(r"\s+", " ", t).strip()

    # 1. Remove feat / ft / featuring tags
    t = re.sub(
        r"[\(\[\-]\s*(feat|ft|featuring|with)\.?\s+[^)\]\-]+[\)\]]?",
        "",
        t,
        flags=re.IGNORECASE,
    )

    # 2. Remove remaster / version / mix / bonus tags
    patterns = [
        r"[\(\[\-]\s*(\d{4}\s+)?remaster(ed)?(\s+\d{4})?[\)\]]?",
        r"[\(\[\-]\s*(radio\s+edit|single\s+version|single\s+edit|album\s+version|original\s+mix|bonus\s+track|deluxe\s+edition|deluxe|mono|stereo)[\)\]]?",
        r"[\(\[\-]\s*\d{4}\s+(remaster|mix)[\)\]]?",
    ]
    for pattern in patterns:
        t = re.sub(pattern, "", t, flags=re.IGNORECASE)

    # 3. Remove punctuation except word characters and whitespace
    t = re.sub(r"[^\w\s]", "", t)
    return re.sub(r"\s+", " ", t).strip()


def get_track_key(track: TrackItem, strategy: str = "exact") -> str | None:
    """Generate a comparison key for a track according to the specified strategy.
    
    Strategies:
      - 'exact': Matches identical Spotify track URI/ID. Local tracks (no URI) return None.
      - 'name-artist': Matches lowercased primary artist and exact track title.
      - 'fuzzy': Matches normalized primary artist and clean title (stripping remaster/version tags).
    """
    if strategy == "exact":
        if track.is_local or not track.uri:
            return None
        return track.uri.strip()

    primary_artist = track.artists[0] if track.artists else ""

    if strategy == "name-artist":
        norm_artist = primary_artist.casefold().strip()
        norm_title = normalize_title(track.name, fuzzy=False)
        if not norm_title:
            return None
        return f"{norm_artist} - {norm_title}"

    if strategy == "fuzzy":
        norm_artist = normalize_artist(primary_artist)
        norm_title = normalize_title(track.name, fuzzy=True)
        if not norm_title:
            return None
        return f"{norm_artist} - {norm_title}"

    raise ValueError(
        f"Unknown deduplication strategy: {strategy!r}. "
        "Allowed values: 'exact', 'name-artist', 'fuzzy'."
    )


def find_duplicates(
    tracks: Sequence[TrackItem],
    strategy: str = "exact",
    keep: str = "first",
) -> list[DuplicateGroup]:
    """Identify duplicate tracks in a playlist.
    
    Args:
        tracks: Sequence of TrackItem objects.
        strategy: 'exact', 'name-artist', or 'fuzzy'.
        keep: 'first' (preserve earliest position / added date) or
              'last' (preserve latest position / added date).

    Returns:
        List of DuplicateGroup objects for groups with 2 or more tracks.
    """
    if keep not in {"first", "last"}:
        raise ValueError(f"Invalid keep option: {keep!r}. Allowed values: 'first', 'last'.")

    # Group tracks by key
    groups_dict: dict[str, list[TrackItem]] = {}
    for track in tracks:
        key = get_track_key(track, strategy=strategy)
        if key is None:
            continue
        groups_dict.setdefault(key, []).append(track)

    duplicate_groups: list[DuplicateGroup] = []
    for key, group_tracks in groups_dict.items():
        if len(group_tracks) <= 1:
            continue

        if keep == "first":
            kept = group_tracks[0]
            duplicates = group_tracks[1:]
        else:  # keep == "last"
            kept = group_tracks[-1]
            duplicates = group_tracks[:-1]

        duplicate_groups.append(
            DuplicateGroup(
                key=key,
                kept=kept,
                duplicates=duplicates,
                strategy=strategy,
            )
        )

    # Sort groups by the position of their kept track
    duplicate_groups.sort(key=lambda g: g.kept.position)
    return duplicate_groups


def format_duplicate_report(
    groups: list[DuplicateGroup],
    total_tracks: int,
    verbose: bool = False,
) -> str:
    """Format duplicate tracks into a human-readable summary report."""
    total_dupes = sum(g.duplicate_count for g in groups)
    unique_tracks = total_tracks - total_dupes

    lines: list[str] = [
        f"Found {total_dupes} duplicate track(s) across {len(groups)} group(s) "
        f"({total_tracks} tracks -> {unique_tracks} unique tracks):\n"
    ]

    for idx, group in enumerate(groups, 1):
        artists_str = ", ".join(group.kept.artists) if group.kept.artists else "Unknown Artist"
        lines.append(f"  [{idx}] \"{group.kept.name}\" by {artists_str}")

        added_str = f" (Added: {group.kept.added_at[:10]})" if group.kept.added_at else ""
        album_str = f" Album: {group.kept.album}" if group.kept.album else ""
        lines.append(
            f"      Keep:   [pos #{group.kept.position + 1}] URI: {group.kept.uri or 'local'}{album_str}{added_str}"
        )

        for dupe in group.duplicates:
            d_added = f" (Added: {dupe.added_at[:10]})" if dupe.added_at else ""
            d_album = f" Album: {dupe.album}" if dupe.album else ""
            lines.append(
                f"      Remove: [pos #{dupe.position + 1}] URI: {dupe.uri or 'local'}{d_album}{d_added}"
            )
        lines.append("")

    return "\n".join(lines).rstrip()

