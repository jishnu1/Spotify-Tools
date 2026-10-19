import os

from spotify_tools.auth import ROOT, load_env
from spotify_tools.storage.base import BackupStore
from spotify_tools.storage.json_store import JsonBackupStore


def get_store() -> BackupStore:
    load_env()
    backend = (os.getenv("STORAGE_BACKEND") or "json").lower()
    if backend == "json":
        return JsonBackupStore(ROOT / "data" / "backups")
    if backend == "sqlite":
        raise SystemExit("SQLite storage is not implemented yet. Set STORAGE_BACKEND=json.")
    raise SystemExit(f"Unknown STORAGE_BACKEND: {backend}")
