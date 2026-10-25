from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import sqlite3
from typing import Generator

from spotify_tools.models import PlaylistBackup, PlaylistInfo, TrackItem
from spotify_tools.storage.base import BackupMeta


class SqliteBackupStore:
    def __init__(self, db_path: Path | str = ":memory:") -> None:
        if isinstance(db_path, str) and db_path == ":memory:":
            self.db_path: Path | str = ":memory:"
            self._mem_conn: sqlite3.Connection | None = sqlite3.connect(":memory:")
            self._mem_conn.row_factory = sqlite3.Row
            self._mem_conn.execute("PRAGMA foreign_keys = ON;")
        else:
            self.db_path = Path(db_path)
            if str(self.db_path) != ":memory:":
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._mem_conn = None
        self._init_db()

    def __enter__(self) -> SqliteBackupStore:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def close(self) -> None:
        if self._mem_conn is not None:
            self._mem_conn.close()
            self._mem_conn = None

    @contextmanager
    def _get_connection(self) -> Generator[sqlite3.Connection, None, None]:
        if self._mem_conn is not None:
            with self._mem_conn:
                yield self._mem_conn
        else:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            try:
                with conn:
                    yield conn
            finally:
                conn.close()

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS backups (
                    backup_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL DEFAULT 1,
                    backed_up_at TEXT NOT NULL,
                    playlist_id TEXT NOT NULL,
                    playlist_name TEXT NOT NULL,
                    playlist_description TEXT NOT NULL DEFAULT '',
                    playlist_public INTEGER NOT NULL DEFAULT 0,
                    playlist_collaborative INTEGER NOT NULL DEFAULT 0,
                    playlist_owner_id TEXT NOT NULL DEFAULT '',
                    playlist_snapshot_id TEXT NOT NULL DEFAULT '',
                    track_count INTEGER NOT NULL DEFAULT 0,
                    raw_json TEXT
                );

                CREATE TABLE IF NOT EXISTS tracks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    backup_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    uri TEXT,
                    track_id TEXT,
                    name TEXT NOT NULL,
                    artists TEXT NOT NULL,
                    album TEXT NOT NULL,
                    added_at TEXT,
                    is_local INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY (backup_id) REFERENCES backups(backup_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_backups_playlist_id ON backups(playlist_id);
                CREATE INDEX IF NOT EXISTS idx_backups_backed_up_at ON backups(backed_up_at);
                CREATE INDEX IF NOT EXISTS idx_tracks_backup_id ON tracks(backup_id);
                """
            )

    def save(self, backup: PlaylistBackup) -> BackupMeta:
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO backups (
                    backup_id,
                    version,
                    backed_up_at,
                    playlist_id,
                    playlist_name,
                    playlist_description,
                    playlist_public,
                    playlist_collaborative,
                    playlist_owner_id,
                    playlist_snapshot_id,
                    track_count,
                    raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    backup.backup_id,
                    backup.version,
                    backup.backed_up_at,
                    backup.playlist.id,
                    backup.playlist.name,
                    backup.playlist.description,
                    1 if backup.playlist.public else 0,
                    1 if backup.playlist.collaborative else 0,
                    backup.playlist.owner_id,
                    backup.playlist.snapshot_id,
                    len(backup.tracks),
                    json.dumps(backup.to_dict()),
                ),
            )

            conn.execute("DELETE FROM tracks WHERE backup_id = ?", (backup.backup_id,))

            track_rows = [
                (
                    backup.backup_id,
                    t.position,
                    t.uri,
                    t.id,
                    t.name,
                    json.dumps(t.artists),
                    t.album,
                    t.added_at,
                    1 if t.is_local else 0,
                )
                for t in backup.tracks
            ]
            if track_rows:
                conn.executemany(
                    """
                    INSERT INTO tracks (
                        backup_id,
                        position,
                        uri,
                        track_id,
                        name,
                        artists,
                        album,
                        added_at,
                        is_local
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    track_rows,
                )

        return _meta_from_backup(backup)

    def get(self, backup_id_or_path: str) -> PlaylistBackup:
        candidate = Path(backup_id_or_path)
        if candidate.is_file() and candidate.suffix.lower() == ".json":
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                return PlaylistBackup.from_dict(data)
            except Exception:
                pass

        with self._get_connection() as conn:
            # 1. Exact match on backup_id
            cursor = conn.execute(
                "SELECT * FROM backups WHERE backup_id = ?",
                (backup_id_or_path,),
            )
            row = cursor.fetchone()

            # 2. Exact match on backed_up_at
            if not row:
                cursor = conn.execute(
                    "SELECT * FROM backups WHERE backed_up_at = ?",
                    (backup_id_or_path,),
                )
                row = cursor.fetchone()

            # 3. Safe stamp, filename, or backup_id prefix match
            if not row:
                cursor = conn.execute("SELECT * FROM backups ORDER BY backed_up_at DESC")
                all_rows = cursor.fetchall()
                target_stem = candidate.stem if candidate.suffix.lower() == ".json" else backup_id_or_path
                for r in all_rows:
                    stamp = _safe_stamp(r["backed_up_at"])
                    if (
                        stamp == backup_id_or_path
                        or f"{stamp}.json" == backup_id_or_path
                        or stamp == target_stem
                        or r["backup_id"] == target_stem
                        or r["backup_id"].startswith(backup_id_or_path)
                    ):
                        row = r
                        break

            if not row:
                raise FileNotFoundError(f"Backup not found: {backup_id_or_path}")

            if row["raw_json"]:
                try:
                    data = json.loads(row["raw_json"])
                    return PlaylistBackup.from_dict(data)
                except Exception:
                    pass

            track_cursor = conn.execute(
                "SELECT * FROM tracks WHERE backup_id = ? ORDER BY position ASC",
                (row["backup_id"],),
            )
            track_rows = track_cursor.fetchall()
            tracks = []
            for t in track_rows:
                try:
                    artists = json.loads(t["artists"]) if t["artists"] else []
                except Exception:
                    artists = [t["artists"]] if t["artists"] else []
                tracks.append(
                    TrackItem(
                        position=t["position"],
                        uri=t["uri"],
                        id=t["track_id"],
                        name=t["name"],
                        artists=artists,
                        album=t["album"],
                        added_at=t["added_at"],
                        is_local=bool(t["is_local"]),
                    )
                )

            playlist = PlaylistInfo(
                id=row["playlist_id"],
                name=row["playlist_name"],
                description=row["playlist_description"],
                public=bool(row["playlist_public"]),
                collaborative=bool(row["playlist_collaborative"]),
                owner_id=row["playlist_owner_id"],
                snapshot_id=row["playlist_snapshot_id"],
            )

            return PlaylistBackup(
                version=row["version"],
                backup_id=row["backup_id"],
                backed_up_at=row["backed_up_at"],
                playlist=playlist,
                tracks=tracks,
            )

    def list(self, playlist_id: str | None = None) -> list[BackupMeta]:
        with self._get_connection() as conn:
            if playlist_id:
                cursor = conn.execute(
                    """
                    SELECT backup_id, playlist_id, playlist_name, backed_up_at, track_count
                    FROM backups WHERE playlist_id = ?
                    ORDER BY backed_up_at DESC
                    """,
                    (playlist_id,),
                )
            else:
                cursor = conn.execute(
                    """
                    SELECT backup_id, playlist_id, playlist_name, backed_up_at, track_count
                    FROM backups
                    ORDER BY backed_up_at DESC
                    """
                )
            rows = cursor.fetchall()
            return [
                BackupMeta(
                    backup_id=r["backup_id"],
                    playlist_id=r["playlist_id"],
                    playlist_name=r["playlist_name"],
                    backed_up_at=r["backed_up_at"],
                    track_count=r["track_count"],
                    path=None,
                )
                for r in rows
            ]

    def delete(self, backup_id_or_path: str) -> BackupMeta:
        candidate = Path(backup_id_or_path)
        backup = self.get(backup_id_or_path)
        meta = _meta_from_backup(backup)

        with self._get_connection() as conn:
            conn.execute("DELETE FROM tracks WHERE backup_id = ?", (backup.backup_id,))
            conn.execute("DELETE FROM backups WHERE backup_id = ?", (backup.backup_id,))

        if candidate.is_file() and candidate.suffix.lower() == ".json":
            try:
                candidate.unlink()
            except OSError:
                pass

        return meta

    def delete_all(self, playlist_id: str | None = None) -> list[BackupMeta]:
        metas = self.list(playlist_id=playlist_id)
        if not metas:
            return []

        with self._get_connection() as conn:
            if playlist_id:
                conn.execute(
                    "DELETE FROM tracks WHERE backup_id IN (SELECT backup_id FROM backups WHERE playlist_id = ?)",
                    (playlist_id,),
                )
                conn.execute(
                    "DELETE FROM backups WHERE playlist_id = ?",
                    (playlist_id,),
                )
            else:
                conn.execute("DELETE FROM tracks")
                conn.execute("DELETE FROM backups")

        return metas


def _meta_from_backup(backup: PlaylistBackup) -> BackupMeta:
    return BackupMeta(
        backup_id=backup.backup_id,
        playlist_id=backup.playlist.id,
        playlist_name=backup.playlist.name,
        backed_up_at=backup.backed_up_at,
        track_count=len(backup.tracks),
        path=None,
    )


def _safe_stamp(iso: str) -> str:
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return dt.strftime("%Y%m%dT%H%M%SZ")
    except ValueError:
        return iso.replace(":", "").replace(" ", "_")
