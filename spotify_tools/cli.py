from __future__ import annotations

import argparse
import sys
import time

from spotify_tools.auth import get_spotify_client
from spotify_tools.models import PlaylistBackup
from spotify_tools.spotify import (
    LIKED_SONGS_ID,
    build_backup,
    build_liked_backup,
    create_playlist_from_backup,
    extract_playlist_id,
    is_liked_songs_ref,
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

    playlists_p = sub.add_parser("playlists", help="List your playlists")
    pl_vis_group = playlists_p.add_mutually_exclusive_group()
    pl_vis_group.add_argument("--public-only", "--public", action="store_true", dest="public_only", help="List only public playlists")
    pl_vis_group.add_argument("--private-only", "--private", action="store_true", dest="private_only", help="List only private playlists")

    backup_p = sub.add_parser("backup", help="Save playlist snapshot(s) to JSON")
    backup_group = backup_p.add_mutually_exclusive_group(required=True)
    backup_group.add_argument("--playlist", help="Playlist ID, URL, or exact name")
    backup_group.add_argument("--all", action="store_true", help="Backup all playlists in your library")
    backup_group.add_argument("--liked", "--liked-songs", action="store_true", dest="liked", help="Backup your 'Liked Songs' library")
    backup_p.add_argument("--include-liked", action="store_true", help="Also backup 'Liked Songs' (when using --all)")
    backup_p.add_argument("--owned-only", action="store_true", help="Only backup playlists owned by you (when using --all)")
    backup_p.add_argument("--skip-empty", action="store_true", help="Skip playlists with 0 tracks (when using --all)")
    backup_p.add_argument("--delay", type=float, default=0.0, help="Delay in seconds between backups (when using --all)")
    bk_vis_group = backup_p.add_mutually_exclusive_group()
    bk_vis_group.add_argument("--public-only", "--public", action="store_true", dest="public_only", help="Only backup public playlists (when using --all)")
    bk_vis_group.add_argument("--private-only", "--private", action="store_true", dest="private_only", help="Only backup private playlists (when using --all)")

    backup_liked_p = sub.add_parser("backup-liked", aliases=["backupliked"], help="Backup your 'Liked Songs' / saved library tracks")

    backup_all_p = sub.add_parser("backup-all", aliases=["backupall"], help="Backup all playlists in your library at once")
    backup_all_p.add_argument("--include-liked", action="store_true", help="Also backup 'Liked Songs' along with your playlists")
    backup_all_p.add_argument("--owned-only", action="store_true", help="Only backup playlists owned by you")
    backup_all_p.add_argument("--skip-empty", action="store_true", help="Skip playlists with 0 tracks")
    backup_all_p.add_argument("--delay", type=float, default=0.0, help="Delay in seconds between backups")
    bkall_vis_group = backup_all_p.add_mutually_exclusive_group()
    bkall_vis_group.add_argument("--public-only", "--public", action="store_true", dest="public_only", help="Only backup public playlists")
    bkall_vis_group.add_argument("--private-only", "--private", action="store_true", dest="private_only", help="Only backup private playlists")

    backups_p = sub.add_parser("backups", help="List saved backups")
    bk_filter_group = backups_p.add_mutually_exclusive_group()
    bk_filter_group.add_argument("--playlist", help="Filter by playlist ID, URL, or name")
    bk_filter_group.add_argument("--liked", "--liked-songs", action="store_true", dest="liked", help="Filter for 'Liked Songs' backups")

    restore_p = sub.add_parser("restore", help="Restore a backup to Spotify")
    restore_p.add_argument("--backup", required=True, help="Backup ID or JSON file path")
    restore_p.add_argument("--mode", required=True, choices=("replace", "create"))
    restore_p.add_argument("--playlist", help="Target playlist ID/URL/name (replace mode)")

    delete_p = sub.add_parser("delete", aliases=["rm", "remove"], help="Delete saved backup(s)")
    del_group = delete_p.add_mutually_exclusive_group(required=True)
    del_group.add_argument("--backup", help="Backup ID, timestamp/filename, or JSON file path to delete")
    del_group.add_argument("--playlist", help="Delete all backups for a playlist (ID, URL, or name)")
    del_group.add_argument("--liked", "--liked-songs", action="store_true", dest="liked", help="Delete all backups of 'Liked Songs'")
    del_group.add_argument("--all", action="store_true", help="Delete all saved backups")
    delete_p.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")

    args = parser.parse_args(argv)
    handlers = {
        "login": cmd_login,
        "playlists": cmd_playlists,
        "backup": cmd_backup,
        "backup-liked": cmd_backup_liked,
        "backupliked": cmd_backup_liked,
        "backup-all": cmd_backup_all,
        "backupall": cmd_backup_all,
        "backups": cmd_backups,
        "restore": cmd_restore,
        "delete": cmd_delete,
        "rm": cmd_delete,
        "remove": cmd_delete,
    }
    return handlers[args.command](args)


def cmd_login(_args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    me = sp.current_user()
    print(f"Logged in as {me.get('display_name') or me['id']} ({me['id']})")
    return 0


def cmd_playlists(args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    playlists = paginate_playlists(sp)
    if not playlists:
        print("No playlists found.")
        return 0

    if getattr(args, "public_only", False):
        playlists = [p for p in playlists if bool(p.get("public"))]
    elif getattr(args, "private_only", False):
        playlists = [p for p in playlists if not bool(p.get("public"))]

    if not playlists:
        print("No matching playlists found.")
        return 0

    rows = [
        [
            playlist["id"],
            str((playlist.get("tracks") or playlist.get("items") or {}).get("total", "?")),
            "public" if playlist.get("public") else "private",
            playlist.get("name") or "",
        ]
        for playlist in playlists
    ]
    _print_table(["ID", "TRACKS", "VISIBILITY", "NAME"], rows)
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    if getattr(args, "all", False):
        return cmd_backup_all(args)
    if getattr(args, "liked", False) or is_liked_songs_ref(args.playlist):
        return cmd_backup_liked(args)
    sp = get_spotify_client()
    store = get_store()
    backup = build_backup(sp, args.playlist)
    meta = store.save(backup)
    skipped = backup.skipped_count()
    visibility = "public" if backup.playlist.public else "private"
    print(f"Saved backup {meta.backup_id}")
    print(f"Playlist: {backup.playlist.name} ({backup.playlist.id}) [{visibility}]")
    print(f"Tracks: {meta.track_count} (skipped local/unavailable: {skipped})")
    if meta.path:
        print(f"File: {meta.path}")
    return 0


def cmd_backup_liked(_args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    store = get_store()
    print("Backing up 'Liked Songs' (saved library tracks)...")
    backup = build_liked_backup(sp)
    meta = store.save(backup)
    skipped = backup.skipped_count()
    print(f"Saved backup {meta.backup_id}")
    print(f"Playlist: {backup.playlist.name} ({backup.playlist.id}) [private]")
    print(f"Tracks: {meta.track_count} (skipped local/unavailable: {skipped})")
    if meta.path:
        print(f"File: {meta.path}")
    return 0


def cmd_backup_all(args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    store = get_store()
    include_liked = getattr(args, "include_liked", False)

    print("Fetching playlists from your library...")
    playlists = paginate_playlists(sp)
    if not playlists and not include_liked:
        print("No playlists found.")
        return 0

    owned_only = getattr(args, "owned_only", False)
    if owned_only:
        me = sp.current_user()
        my_id = me.get("id")
        playlists = [p for p in playlists if (p.get("owner") or {}).get("id") == my_id]
        if not playlists and not include_liked:
            print(f"No playlists found owned by {my_id}.")
            return 0

    public_only = getattr(args, "public_only", False)
    private_only = getattr(args, "private_only", False)
    if public_only:
        playlists = [p for p in playlists if bool(p.get("public"))]
        if not playlists and not include_liked:
            print("No public playlists found.")
            return 0
    elif private_only:
        playlists = [p for p in playlists if not bool(p.get("public"))]
        if not playlists and not include_liked:
            print("No private playlists found.")
            return 0

    skip_empty = getattr(args, "skip_empty", False)
    if skip_empty:
        playlists = [
            p for p in playlists
            if (p.get("tracks") or p.get("items") or {}).get("total", 0) > 0
        ]
        if not playlists and not include_liked:
            print("No non-empty playlists found.")
            return 0

    total = len(playlists)
    filters = []
    if owned_only:
        filters.append("owned only")
    if public_only:
        filters.append("public only")
    elif private_only:
        filters.append("private only")
    filter_str = f" ({', '.join(filters)})" if filters else ""
    extra_str = " (plus Liked Songs)" if include_liked else ""
    print(f"Found {total} playlist{'s' if total != 1 else ''}{filter_str}{extra_str} to back up.\n")

    success_count = 0
    fail_count = 0
    failed_playlists: list[tuple[str, str]] = []
    delay = getattr(args, "delay", 0.0) or 0.0

    for idx, playlist in enumerate(playlists, 1):
        name = playlist.get("name") or "Untitled"
        plid = playlist.get("id", "unknown")
        visibility = "public" if playlist.get("public") else "private"
        print(f"[{idx}/{total}] Backing up \"{name}\" ({plid}) [{visibility}]...", end=" ", flush=True)

        try:
            backup = build_backup(sp, playlist)
            meta = store.save(backup)
            skipped = backup.skipped_count()
            skip_msg = f", skipped: {skipped}" if skipped else ""
            print(f"done ({meta.track_count} tracks{skip_msg})")
            success_count += 1
        except Exception as exc:
            print(f"FAILED: {exc}")
            fail_count += 1
            failed_playlists.append((name, str(exc)))

        if delay > 0 and (idx < total or include_liked):
            time.sleep(delay)

    if include_liked:
        print("Backing up \"Liked Songs\" (liked) [private]...", end=" ", flush=True)
        try:
            liked_backup = build_liked_backup(sp)
            meta = store.save(liked_backup)
            skipped = liked_backup.skipped_count()
            skip_msg = f", skipped: {skipped}" if skipped else ""
            print(f"done ({meta.track_count} tracks{skip_msg})")
            success_count += 1
        except Exception as exc:
            print(f"FAILED: {exc}")
            fail_count += 1
            failed_playlists.append(("Liked Songs", str(exc)))

    print("\n" + "=" * 50)
    print(f"Bulk backup complete: {success_count} succeeded, {fail_count} failed.")
    if failed_playlists:
        print("Failed playlists:")
        for name, err in failed_playlists:
            print(f"  - {name}: {err}")
        return 1
    return 0


def cmd_backups(args: argparse.Namespace) -> int:
    store = get_store()
    playlist_id = None
    if getattr(args, "liked", False):
        playlist_id = LIKED_SONGS_ID
    elif args.playlist:
        if is_liked_songs_ref(args.playlist):
            playlist_id = LIKED_SONGS_ID
        else:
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
    if is_liked_songs_ref(target_ref):
        print(
            "Cannot replace tracks on 'Liked Songs' directly. "
            "Specify a target playlist with --playlist <playlist_id_or_name>, "
            "or use --mode create to restore into a new playlist.",
            file=sys.stderr,
        )
        return 1

    target = resolve_playlist(sp, target_ref)
    if not _confirm_replace(backup, target):
        print("Restore cancelled.")
        return 1
    replace_playlist_tracks(sp, target["id"], uris)
    print(f"Replaced tracks on {target.get('name')} ({target['id']})")
    print(f"Restored {len(uris)} tracks (skipped {skipped})")
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    store = get_store()

    if getattr(args, "liked", False):
        playlist_id = LIKED_SONGS_ID
        metas = store.list(playlist_id)
        if not metas:
            print("No backups found for 'Liked Songs'.")
            return 0

        pl_name = metas[0].playlist_name
        if not getattr(args, "yes", False):
            prompt = f"Delete {len(metas)} backup(s) for playlist \"{pl_name}\" ({playlist_id})?"
            if not _confirm(prompt):
                print("Deletion cancelled.")
                return 0

        deleted = store.delete_all(playlist_id)
        print(f"Deleted {len(deleted)} backup(s) for playlist \"{pl_name}\" ({playlist_id}).")
        return 0

    if args.backup:
        try:
            backup = store.get(args.backup)
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 1

        if not getattr(args, "yes", False):
            prompt = f"Delete backup {backup.backup_id} for playlist \"{backup.playlist.name}\"?"
            if not _confirm(prompt):
                print("Deletion cancelled.")
                return 0

        meta = store.delete(args.backup)
        print(f"Deleted backup {meta.backup_id}")
        print(f"Playlist: {meta.playlist_name} ({meta.playlist_id})")
        if meta.path:
            print(f"File: {meta.path}")
        return 0

    if args.playlist:
        target_ref = args.playlist
        if is_liked_songs_ref(target_ref):
            playlist_id = LIKED_SONGS_ID
            metas = store.list(playlist_id)
        else:
            playlist_id = extract_playlist_id(target_ref)
            metas = store.list(playlist_id) if playlist_id else []

        if not metas:
            all_metas = store.list()
            matched_id = None
            for m in all_metas:
                if m.playlist_id == target_ref or m.playlist_name.casefold() == target_ref.casefold():
                    matched_id = m.playlist_id
                    break
            if matched_id:
                playlist_id = matched_id
                metas = store.list(playlist_id)

        if not metas:
            try:
                sp = get_spotify_client()
                resolved = resolve_playlist(sp, target_ref)
                playlist_id = resolved["id"]
                metas = store.list(playlist_id)
            except Exception:
                pass

        if not metas:
            print(f"No backups found for playlist: {target_ref}")
            return 0

        pl_name = metas[0].playlist_name
        if not getattr(args, "yes", False):
            prompt = f"Delete {len(metas)} backup(s) for playlist \"{pl_name}\" ({playlist_id})?"
            if not _confirm(prompt):
                print("Deletion cancelled.")
                return 0

        deleted = store.delete_all(playlist_id)
        print(f"Deleted {len(deleted)} backup(s) for playlist \"{pl_name}\" ({playlist_id}).")
        return 0

    if getattr(args, "all", False):
        metas = store.list()
        if not metas:
            print("No backups found.")
            return 0

        if not getattr(args, "yes", False):
            prompt = f"Delete all {len(metas)} backup(s) across all playlists?"
            if not _confirm(prompt):
                print("Deletion cancelled.")
                return 0

        deleted = store.delete_all()
        print(f"Deleted {len(deleted)} backup(s).")
        return 0

    return 0


def _confirm(prompt: str) -> bool:
    try:
        answer = input(f"{prompt} [y/N] ").strip().casefold()
        return answer in {"y", "yes"}
    except (EOFError, KeyboardInterrupt):
        return False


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
    return _confirm("Replace tracks on the target playlist anyway?")
