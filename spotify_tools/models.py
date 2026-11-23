from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class PlaylistInfo:
    id: str
    name: str
    description: str
    public: bool
    collaborative: bool
    owner_id: str
    snapshot_id: str

    @classmethod
    def from_spotify(cls, playlist: dict[str, Any]) -> PlaylistInfo:
        owner = playlist.get("owner") or {}
        return cls(
            id=playlist["id"],
            name=playlist.get("name") or "",
            description=playlist.get("description") or "",
            public=bool(playlist.get("public")),
            collaborative=bool(playlist.get("collaborative")),
            owner_id=owner.get("id") or "",
            snapshot_id=playlist.get("snapshot_id") or "",
        )


@dataclass
class TrackItem:
    position: int
    uri: str | None
    id: str | None
    name: str
    artists: list[str]
    album: str
    added_at: str | None
    is_local: bool
    is_playable: bool = True

    @classmethod
    def from_spotify_item(
        cls,
        item: dict[str, Any],
        position: int,
        user_market: str | None = None,
    ) -> TrackItem:
        track = item.get("item") or item.get("track") or {}
        album = track.get("album") or {}
        artists = [a.get("name") or "" for a in (track.get("artists") or [])]
        is_local = bool(track.get("is_local") or item.get("is_local"))
        uri = track.get("uri")
        if is_local or not uri or uri.startswith("spotify:local:"):
            uri = None
            is_local = True

        is_playable = True
        if is_local:
            is_playable = True
        elif track.get("is_playable") is False:
            is_playable = False
        elif track.get("restrictions"):
            is_playable = False
        elif "available_markets" in track:
            markets = track.get("available_markets")
            if isinstance(markets, list):
                if len(markets) == 0:
                    is_playable = False
                elif user_market and user_market.upper() not in [m.upper() for m in markets]:
                    is_playable = False

        return cls(
            position=position,
            uri=uri,
            id=track.get("id"),
            name=track.get("name") or "",
            artists=artists,
            album=album.get("name") or "",
            added_at=item.get("added_at"),
            is_local=is_local,
            is_playable=is_playable,
        )


@dataclass
class PlaylistBackup:
    playlist: PlaylistInfo
    tracks: list[TrackItem]
    version: int = 1
    backup_id: str = field(default_factory=lambda: str(uuid4()))
    backed_up_at: str = field(default_factory=utcnow_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlaylistBackup:
        playlist = PlaylistInfo(**data["playlist"])
        tracks = [TrackItem(**track) for track in data.get("tracks") or []]
        return cls(
            version=int(data.get("version") or 1),
            backup_id=data.get("backup_id") or str(uuid4()),
            backed_up_at=data.get("backed_up_at") or utcnow_iso(),
            playlist=playlist,
            tracks=tracks,
        )

    def restorable_uris(self) -> list[str]:
        return [t.uri for t in self.tracks if t.uri]

    def skipped_count(self) -> int:
        return sum(1 for t in self.tracks if not t.uri)
