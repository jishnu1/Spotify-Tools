from __future__ import annotations

import argparse
import sys

from spotify_tools.auth import get_spotify_client
from spotify_tools.models import PlaylistBackup
from spotify_tools.spotify import (
    build_backup,
    create_playlist_from_backup,
    paginate_playlists,
    replace_playlist_tracks,
    resolve_playlist,
)
from spotify_tools.storage import get_store


def main(argv: list[str] | None = None) -> int:
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if sys.stderr and hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(prog="spotify_tools", description="Backup and restore Spotify playlists")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("login", help="Authenticate with Spotify")
    sub.add_parser("playlists", help="List your playlists")

    backup_p = sub.add_parser("backup", help="Save a playlist snapshot to JSON")
    backup_p.add_argument("--playlist", required=True, help="Playlist ID, URL, or exact name")

    backups_p = sub.add_parser("backups", help="List saved backups")
    backups_p.add_argument("--playlist", help="Filter by playlist ID, URL, or name")

    restore_p = sub.add_parser("restore", help="Restore a backup to Spotify")
    restore_p.add_argument("--backup", required=True, help="Backup ID or JSON file path")
    restore_p.add_argument("--mode", required=True, choices=("replace", "create"))
    restore_p.add_argument("--playlist", help="Target playlist ID/URL/name (replace mode)")

    args = parser.parse_args(argv)
    handlers = {
        "login": cmd_login,
        "playlists": cmd_playlists,
        "backup": cmd_backup,
        "backups": cmd_backups,
        "restore": cmd_restore,
    }
    return handlers[args.command](args)


def cmd_login(_args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    me = sp.current_user()
    print(f"Logged in as {me.get('display_name') or me['id']} ({me['id']})")
    return 0


def cmd_playlists(_args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    playlists = paginate_playlists(sp)
    if not playlists:
        print("No playlists found.")
        return 0
    rows = [
        [
            playlist["id"],
            str((playlist.get("tracks") or playlist.get("items") or {}).get("total", "?")),
            playlist.get("name") or "",
        ]
        for playlist in playlists
    ]
    _print_table(["ID", "TRACKS", "NAME"], rows)
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    store = get_store()
    backup = build_backup(sp, args.playlist)
    meta = store.save(backup)
    skipped = backup.skipped_count()
    print(f"Saved backup {meta.backup_id}")
    print(f"Playlist: {backup.playlist.name} ({backup.playlist.id})")
    print(f"Tracks: {meta.track_count} (skipped local/unavailable: {skipped})")
    if meta.path:
        print(f"File: {meta.path}")
    return 0


def cmd_backups(args: argparse.Namespace) -> int:
    store = get_store()
    playlist_id = None
    if args.playlist:
        sp = get_spotify_client()
        playlist_id = resolve_playlist(sp, args.playlist)["id"]
    metas = store.list(playlist_id)
    if not metas:
        print("No backups found.")
        return 0
    rows = [
        [
            meta.backup_id,
            meta.backed_up_at,
            str(meta.track_count),
            meta.playlist_name,
            meta.playlist_id,
            meta.path or "",
        ]
        for meta in metas
    ]
    _print_table(
        ["BACKUP_ID", "BACKED_UP_AT", "TRACKS", "PLAYLIST_NAME", "PLAYLIST_ID", "PATH"],
        rows,
    )
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    store = get_store()
    try:
        backup = store.get(args.backup)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    sp = get_spotify_client()
    uris = backup.restorable_uris()
    skipped = backup.skipped_count()

    if args.mode == "create":
        created = create_playlist_from_backup(sp, backup)
        print(f"Created playlist {created.get('name')} ({created['id']})")
        print(f"Restored {len(uris)} tracks (skipped {skipped})")
        return 0

    target_ref = args.playlist or backup.playlist.id
    target = resolve_playlist(sp, target_ref)
    if not _confirm_replace(backup, target):
        print("Restore cancelled.")
        return 1
    replace_playlist_tracks(sp, target["id"], uris)
    print(f"Replaced tracks on {target.get('name')} ({target['id']})")
    print(f"Restored {len(uris)} tracks (skipped {skipped})")
    return 0


def _print_table(headers: list[str], rows: list[list[str]]) -> None:
    widths = [len(header) for header in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    print("  ".join(header.ljust(widths[i]) for i, header in enumerate(headers)))
    for row in rows:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))


def _confirm_replace(backup: PlaylistBackup, target: dict) -> bool:
    if target["id"] == backup.playlist.id and (target.get("name") or "") == backup.playlist.name:
        return True
    print("Restore target does not match the backed-up playlist:")
    print(f"  backup: {backup.playlist.name} ({backup.playlist.id})")
    print(f"  target: {target.get('name')} ({target['id']})")
    answer = input("Replace tracks on the target playlist anyway? [y/N] ").strip().casefold()
    return answer in {"y", "yes"}
