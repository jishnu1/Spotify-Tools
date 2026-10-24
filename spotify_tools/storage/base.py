from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from spotify_tools.models import PlaylistBackup


@dataclass
class BackupMeta:
    backup_id: str
    playlist_id: str
    playlist_name: str
    backed_up_at: str
    track_count: int
    path: str | None = None


class BackupStore(Protocol):
    def save(self, backup: PlaylistBackup) -> BackupMeta:
        ...

    def get(self, backup_id_or_path: str) -> PlaylistBackup:
        ...

    def list(self, playlist_id: str | None = None) -> list[BackupMeta]:
        ...

    def delete(self, backup_id_or_path: str) -> BackupMeta:
        ...

    def delete_all(self, playlist_id: str | None = None) -> list[BackupMeta]:
        ...
