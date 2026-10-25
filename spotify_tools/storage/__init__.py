import os
from pathlib import Path

from spotify_tools.auth import ROOT, load_env
from spotify_tools.storage.base import BackupMeta, BackupStore
from spotify_tools.storage.json_store import JsonBackupStore
from spotify_tools.storage.sqlite_store import SqliteBackupStore


def get_store() -> BackupStore:
    load_env()
    backend = (os.getenv("STORAGE_BACKEND") or "json").lower()
    if backend == "json":
        return JsonBackupStore(ROOT / "data" / "backups")
    if backend == "sqlite":
        raw_path = os.getenv("SQLITE_PATH") or os.getenv("SQLITE_DB_PATH")
        if raw_path:
            db_path = (
                raw_path
                if raw_path == ":memory:"
                else (Path(raw_path) if Path(raw_path).is_absolute() else ROOT / raw_path)
            )
        else:
            db_path = ROOT / "data" / "spotify_tools.db"
        return SqliteBackupStore(db_path)
    raise SystemExit(f"Unknown STORAGE_BACKEND: {backend}")


__all__ = [
    "BackupMeta",
    "BackupStore",
    "JsonBackupStore",
    "SqliteBackupStore",
    "get_store",
]
