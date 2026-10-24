from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from spotify_tools.models import PlaylistBackup
from spotify_tools.storage.base import BackupMeta


class JsonBackupStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def save(self, backup: PlaylistBackup) -> BackupMeta:
        playlist_dir = self.root / backup.playlist.id
        playlist_dir.mkdir(parents=True, exist_ok=True)
        stamp = _safe_stamp(backup.backed_up_at)
        path = playlist_dir / f"{stamp}.json"
        if path.exists():
            path = playlist_dir / f"{stamp}-{backup.backup_id[:8]}.json"
        path.write_text(json.dumps(backup.to_dict(), indent=2), encoding="utf-8")
        return _meta_from_backup(backup, path)

    def get(self, backup_id_or_path: str) -> PlaylistBackup:
        candidate = Path(backup_id_or_path)
        if candidate.exists() and candidate.is_file():
            return _load_file(candidate)

        for path in self._iter_files():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if data.get("backup_id") == backup_id_or_path:
                return PlaylistBackup.from_dict(data)
            if path.stem == backup_id_or_path or path.name == backup_id_or_path:
                return PlaylistBackup.from_dict(data)

        raise FileNotFoundError(f"Backup not found: {backup_id_or_path}")

    def list(self, playlist_id: str | None = None) -> list[BackupMeta]:
        metas: list[BackupMeta] = []
        files = (
            (self.root / playlist_id).glob("*.json")
            if playlist_id
            else self._iter_files()
        )
        for path in files:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                backup = PlaylistBackup.from_dict(data)
            except (OSError, json.JSONDecodeError, KeyError, TypeError):
                continue
            if playlist_id and backup.playlist.id != playlist_id:
                continue
            metas.append(_meta_from_backup(backup, path))
        metas.sort(key=lambda m: m.backed_up_at, reverse=True)
        return metas

    def delete(self, backup_id_or_path: str) -> BackupMeta:
        candidate = Path(backup_id_or_path)
        if candidate.exists() and candidate.is_file():
            backup = _load_file(candidate)
            meta = _meta_from_backup(backup, candidate)
            candidate.unlink()
            self._cleanup_dir(candidate.parent)
            return meta

        for path in self._iter_files():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if (
                data.get("backup_id") == backup_id_or_path
                or path.stem == backup_id_or_path
                or path.name == backup_id_or_path
            ):
                backup = PlaylistBackup.from_dict(data)
                meta = _meta_from_backup(backup, path)
                path.unlink()
                self._cleanup_dir(path.parent)
                return meta

        raise FileNotFoundError(f"Backup not found: {backup_id_or_path}")

    def delete_all(self, playlist_id: str | None = None) -> list[BackupMeta]:
        metas = self.list(playlist_id=playlist_id)
        for meta in metas:
            if meta.path:
                p = Path(meta.path)
                if p.exists():
                    p.unlink()
                    self._cleanup_dir(p.parent)
        return metas

    def _cleanup_dir(self, directory: Path) -> None:
        if directory != self.root and directory.exists():
            try:
                if not any(directory.iterdir()):
                    directory.rmdir()
            except OSError:
                pass

    def _iter_files(self):
        if not self.root.exists():
            return []
        return sorted(self.root.glob("*/*.json"))


def _load_file(path: Path) -> PlaylistBackup:
    return PlaylistBackup.from_dict(json.loads(path.read_text(encoding="utf-8")))


def _meta_from_backup(backup: PlaylistBackup, path: Path) -> BackupMeta:
    return BackupMeta(
        backup_id=backup.backup_id,
        playlist_id=backup.playlist.id,
        playlist_name=backup.playlist.name,
        backed_up_at=backup.backed_up_at,
        track_count=len(backup.tracks),
        path=str(path),
    )


def _safe_stamp(iso: str) -> str:
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return dt.strftime("%Y%m%dT%H%M%SZ")
    except ValueError:
        return iso.replace(":", "").replace(" ", "_")
