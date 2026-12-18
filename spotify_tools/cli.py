from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

from spotify_tools.auth import ROOT, get_spotify_client
from spotify_tools.dedupe import find_duplicates, format_duplicate_report
from spotify_tools.export import (
    default_filename_for_backup,
    export_backup_to_file,
    export_backups_to_directory,
    export_backups_to_single_file,
    format_backups_json,
    render_backup_text,
    resolve_export_format,
)
from spotify_tools.models import PlaylistBackup, TrackItem
from spotify_tools.spotify import (
    LIKED_SONGS_ID,
    build_backup,
    build_liked_backup,
    create_playlist_from_backup,
    extract_playlist_id,
    fetch_liked_tracks,
    fetch_playlist_items,
    is_liked_songs_ref,
    paginate_playlists,
    remove_liked_tracks,
    remove_playlist_track_positions,
    replace_playlist_tracks,
    resolve_playlist,
)
from spotify_tools.storage import get_store
from spotify_tools.sync import (
    check_playlist_liked_status,
    format_sync_report,
    sync_unliked_tracks,
)
from spotify_tools.unavailable import (
    DEFAULT_UNAVAILABLE_PLAYLIST_NAME,
    format_unavailable_report,
    get_or_create_unavailable_playlist,
    get_target_playlist_uris,
    move_unavailable_tracks,
    scan_liked_for_unavailable,
    scan_playlist_for_unavailable,
)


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

    dedupe_p = sub.add_parser(
        "dedupe",
        aliases=["deduplicate", "cleanup"],
        help="Find and remove duplicate tracks from a playlist",
    )
    dup_target = dedupe_p.add_mutually_exclusive_group(required=True)
    dup_target.add_argument("--playlist", help="Playlist ID, URL, or exact name")
    dup_target.add_argument(
        "--liked",
        "--liked-songs",
        action="store_true",
        dest="liked",
        help="Deduplicate 'Liked Songs' library",
    )
    dup_target.add_argument(
        "--all",
        action="store_true",
        help="Scan and deduplicate all playlists in your library",
    )
    dedupe_p.add_argument(
        "--strategy",
        choices=["exact", "name-artist", "fuzzy"],
        default="exact",
        help="Detection strategy: 'exact' (same Spotify ID/URI, default), 'name-artist' (same title & artist), or 'fuzzy' (normalized title ignoring remasters/edits)",
    )
    dedupe_p.add_argument(
        "--keep",
        choices=["first", "last"],
        default="first",
        help="Which duplicate to keep: 'first' (earliest added/position, default) or 'last' (most recent)",
    )
    dedupe_p.add_argument(
        "--dry-run",
        action="store_true",
        help="Find and display duplicates without making any changes",
    )
    dedupe_p.add_argument(
        "--backup",
        dest="backup",
        action="store_true",
        default=True,
        help="Create a pre-cleanup backup snapshot before removing tracks (default: true)",
    )
    dedupe_p.add_argument(
        "--no-backup",
        dest="backup",
        action="store_false",
        help="Skip creating a pre-cleanup backup",
    )
    dedupe_p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Skip interactive confirmation prompt",
    )
    dedupe_p.add_argument(
        "--owned-only",
        action="store_true",
        help="Only process playlists owned by you (when using --all)",
    )
    dedupe_p.add_argument(
        "--skip-empty",
        action="store_true",
        help="Skip empty playlists (when using --all)",
    )
    dedupe_p.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Show detailed output",
    )

    sync_liked_p = sub.add_parser(
        "sync-liked",
        aliases=["like-playlist", "save-to-liked", "like"],
        help="Ensure tracks in playlist(s) are saved in Liked Songs",
    )
    sync_target = sync_liked_p.add_mutually_exclusive_group()
    sync_target.add_argument("--playlist", help="Playlist ID, URL, or exact name")
    sync_target.add_argument("--all", action="store_true", help="Process all playlists in your library")
    sync_liked_p.add_argument("playlist_pos", nargs="?", default=None, help=argparse.SUPPRESS)

    sync_liked_vis = sync_liked_p.add_mutually_exclusive_group()
    sync_liked_vis.add_argument("--public-only", "--public", action="store_true", dest="public_only", help="Only process public playlists")
    sync_liked_vis.add_argument("--private-only", "--private", action="store_true", dest="private_only", help="Only process private playlists")

    sync_liked_p.add_argument("--owned-only", action="store_true", help="Only process playlists owned by you")
    sync_liked_p.add_argument("--skip-empty", action="store_true", help="Skip empty playlists")
    sync_liked_p.add_argument("--delay", type=float, default=0.0, help="Delay in seconds between playlists (when using --all)")
    sync_liked_p.add_argument("--dry-run", action="store_true", help="Preview tracks that would be added without making changes")
    sync_liked_p.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")
    sync_liked_p.add_argument("-v", "--verbose", action="store_true", help="Show detailed track listings")

    sync_liked_all_p = sub.add_parser(
        "sync-liked-all",
        aliases=["like-all", "save-all-to-liked"],
        help="Ensure tracks across all playlists are saved in Liked Songs",
    )
    sync_all_vis = sync_liked_all_p.add_mutually_exclusive_group()
    sync_all_vis.add_argument("--public-only", "--public", action="store_true", dest="public_only", help="Only process public playlists")
    sync_all_vis.add_argument("--private-only", "--private", action="store_true", dest="private_only", help="Only process private playlists")

    sync_liked_all_p.add_argument("--owned-only", action="store_true", help="Only process playlists owned by you")
    sync_liked_all_p.add_argument("--skip-empty", action="store_true", help="Skip empty playlists")
    sync_liked_all_p.add_argument("--delay", type=float, default=0.0, help="Delay in seconds between playlists")
    sync_liked_all_p.add_argument("--dry-run", action="store_true", help="Preview tracks that would be added without making changes")
    sync_liked_all_p.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")
    sync_liked_all_p.add_argument("-v", "--verbose", action="store_true", help="Show detailed track listings")

    unavail_p = sub.add_parser(
        "unavailable",
        aliases=["move-unavailable", "clean-unavailable", "graveyard"],
        help="Scan playlists or library for unavailable songs, move them to '🪦 Unavailable', and remove from source",
    )
    unavail_target = unavail_p.add_mutually_exclusive_group()
    unavail_target.add_argument("--playlist", help="Playlist ID, URL, or exact name")
    unavail_target.add_argument(
        "--liked",
        "--liked-songs",
        "--library",
        action="store_true",
        dest="liked",
        help="Scan your 'Liked Songs' library",
    )
    unavail_target.add_argument(
        "--all",
        action="store_true",
        help="Scan all playlists in your library",
    )
    unavail_p.add_argument("playlist_pos", nargs="?", default=None, help=argparse.SUPPRESS)
    unavail_p.add_argument(
        "--target-playlist",
        "--dest",
        default=DEFAULT_UNAVAILABLE_PLAYLIST_NAME,
        help=f"Target playlist for unavailable songs (default: '{DEFAULT_UNAVAILABLE_PLAYLIST_NAME}')",
    )
    unavail_p.add_argument(
        "--include-liked",
        action="store_true",
        help="Also scan 'Liked Songs' library (when using --all)",
    )
    unavail_p.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview unavailable tracks that would be moved without making changes",
    )
    unavail_p.add_argument(
        "--backup",
        dest="backup",
        action="store_true",
        default=True,
        help="Create a pre-cleanup backup before removing tracks (default: true)",
    )
    unavail_p.add_argument(
        "--no-backup",
        dest="backup",
        action="store_false",
        help="Skip creating a pre-cleanup backup",
    )
    unavail_p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Skip confirmation prompt",
    )
    unavail_p.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Show detailed track listings",
    )
    unavail_p.add_argument(
        "--owned-only",
        action="store_true",
        help="Only scan playlists owned by you (when using --all)",
    )
    unavail_p.add_argument(
        "--skip-empty",
        action="store_true",
        help="Skip empty playlists (when using --all)",
    )
    unavail_vis = unavail_p.add_mutually_exclusive_group()
    unavail_vis.add_argument(
        "--public-only",
        "--public",
        action="store_true",
        dest="public_only",
        help="Only scan public playlists (when using --all)",
    )
    unavail_vis.add_argument(
        "--private-only",
        "--private",
        action="store_true",
        dest="private_only",
        help="Only scan private playlists (when using --all)",
    )
    unavail_p.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="Delay in seconds between playlists (when using --all)",
    )

    export_p = sub.add_parser(
        "export",
        aliases=["export-backup", "export-backups"],
        help="Export saved backup(s) to CSV, Excel (.xlsx), Markdown (.md), or JSON",
    )
    export_target = export_p.add_mutually_exclusive_group(required=True)
    export_target.add_argument(
        "--backup",
        help="Backup ID, timestamp/filename, or JSON file path",
    )
    export_target.add_argument(
        "--playlist",
        help="Export backup(s) for a playlist (ID, URL, or name)",
    )
    export_target.add_argument(
        "--liked",
        "--liked-songs",
        action="store_true",
        dest="liked",
        help="Export backup(s) of 'Liked Songs'",
    )
    export_target.add_argument(
        "--all",
        action="store_true",
        help="Export backups across all playlists",
    )
    export_p.add_argument(
        "-f",
        "--format",
        dest="format",
        choices=["csv", "xlsx", "excel", "md", "markdown", "json"],
        default=None,
        help="Output format (auto-detected from --output extension, defaults to csv)",
    )
    export_p.add_argument(
        "-o",
        "--output",
        default=None,
        help="Output file path or directory (defaults to data/exports/; use '-' for stdout on text formats)",
    )
    export_p.add_argument(
        "--all-snapshots",
        "--history",
        action="store_true",
        dest="all_snapshots",
        help="Export all saved snapshots instead of only the latest snapshot per playlist",
    )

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
        "export": cmd_export,
        "export-backup": cmd_export,
        "export-backups": cmd_export,
        "dedupe": cmd_dedupe,
        "deduplicate": cmd_dedupe,
        "cleanup": cmd_dedupe,
        "sync-liked": cmd_sync_liked,
        "like-playlist": cmd_sync_liked,
        "save-to-liked": cmd_sync_liked,
        "like": cmd_sync_liked,
        "sync-liked-all": cmd_sync_liked_all,
        "like-all": cmd_sync_liked_all,
        "save-all-to-liked": cmd_sync_liked_all,
        "unavailable": cmd_unavailable,
        "move-unavailable": cmd_unavailable,
        "clean-unavailable": cmd_unavailable,
        "graveyard": cmd_unavailable,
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
        playlist_id, metas = _resolve_store_playlist_metas(store, target_ref)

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


def _resolve_store_playlist_metas(store, target_ref: str):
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

    return playlist_id, metas


def cmd_export(args: argparse.Namespace) -> int:
    store = get_store()
    all_snapshots = getattr(args, "all_snapshots", False)
    backups: list[PlaylistBackup] = []

    if args.backup:
        try:
            backups = [store.get(args.backup)]
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 1
    elif getattr(args, "liked", False):
        metas = store.list(LIKED_SONGS_ID)
        if not metas:
            print("No backups found for 'Liked Songs'.", file=sys.stderr)
            return 1
        selected = metas if all_snapshots else [metas[0]]
        backups = [store.get(m.backup_id) for m in selected]
    elif args.playlist:
        _, metas = _resolve_store_playlist_metas(store, args.playlist)
        if not metas:
            print(f"No backups found for playlist: {args.playlist}", file=sys.stderr)
            return 1
        selected = metas if all_snapshots else [metas[0]]
        backups = [store.get(m.backup_id) for m in selected]
    elif getattr(args, "all", False):
        metas = store.list()
        if not metas:
            print("No backups found.")
            return 0
        if all_snapshots:
            selected = metas
        else:
            seen_playlists: set[str] = set()
            selected = []
            for m in metas:
                if m.playlist_id not in seen_playlists:
                    seen_playlists.add(m.playlist_id)
                    selected.append(m)
        backups = [store.get(m.backup_id) for m in selected]

    if not backups:
        print("No backups found.")
        return 0

    raw_output = getattr(args, "output", None)
    try:
        fmt = resolve_export_format(getattr(args, "format", None), raw_output)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if raw_output == "-":
        if len(backups) == 1:
            if fmt == "xlsx":
                print(
                    "Cannot write binary XLSX output to stdout. Provide a file path with --output.",
                    file=sys.stderr,
                )
                return 1
            sys.stdout.write(render_backup_text(backups[0], fmt))
            return 0
        if fmt == "json":
            sys.stdout.write(format_backups_json(backups))
            return 0
        print(
            f"Cannot write multiple backups in '{fmt}' format to stdout. "
            "Provide a directory path with --output, or use --format json.",
            file=sys.stderr,
        )
        return 1

    default_dir = ROOT / "data" / "exports"
    out_path = Path(raw_output) if raw_output is not None else default_dir
    is_dir_target = (
        raw_output is None
        or (out_path.exists() and out_path.is_dir())
        or str(raw_output).endswith(("/", "\\"))
        or (len(backups) > 1 and out_path.suffix == "")
    )

    if len(backups) == 1:
        target_file = (
            out_path / default_filename_for_backup(backups[0], fmt)
            if is_dir_target
            else out_path
        )
        result = export_backup_to_file(backups[0], target_file, fmt=fmt)
        print(f"Exported backup {backups[0].backup_id} ({result.format})")
        print(f"Playlist: {backups[0].playlist.name} ({backups[0].playlist.id})")
        print(f"Tracks: {result.track_count}")
        print(f"File: {result.path}")
        return 0

    if is_dir_target:
        results = export_backups_to_directory(backups, out_path, fmt=fmt)
        total_tracks = sum(r.track_count for r in results)
        print(f"Exported {len(results)} backup(s) ({total_tracks} tracks) as {fmt} to {out_path}")
        for r in results:
            print(f"  - {r.path}")
        return 0

    try:
        result = export_backups_to_single_file(backups, out_path, fmt=fmt)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(
        f"Exported {result.backup_count} backup(s) ({result.track_count} tracks) "
        f"({result.format}) to {result.path}"
    )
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


def cmd_dedupe(args: argparse.Namespace) -> int:
    if getattr(args, "all", False):
        return _dedupe_all(args)
    if getattr(args, "liked", False) or is_liked_songs_ref(getattr(args, "playlist", None)):
        return _dedupe_liked(args)
    return _dedupe_playlist(args)


def _dedupe_playlist(args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    playlist = resolve_playlist(sp, args.playlist)
    if playlist.get("id") == LIKED_SONGS_ID:
        return _dedupe_liked(args)

    name = playlist.get("name") or "Untitled"
    plid = playlist["id"]
    snapshot_id = playlist.get("snapshot_id")

    print(f"Fetching playlist \"{name}\" ({plid})...")
    raw_items = fetch_playlist_items(sp, plid)
    tracks = [TrackItem.from_spotify_item(item, i) for i, item in enumerate(raw_items)]

    strategy = getattr(args, "strategy", "exact")
    keep = getattr(args, "keep", "first")
    groups = find_duplicates(tracks, strategy=strategy, keep=keep)

    if not groups:
        print(f"No duplicate tracks found in \"{name}\" ({len(tracks)} tracks).")
        return 0

    total_dupes = sum(g.duplicate_count for g in groups)
    print(format_duplicate_report(groups, len(tracks), verbose=getattr(args, "verbose", False)))

    if getattr(args, "dry_run", False):
        print(f"\nDry-run mode: no changes were made to \"{name}\".")
        return 0

    if not getattr(args, "yes", False):
        prompt = f"Remove {total_dupes} duplicate track(s) from \"{name}\"?"
        if not _confirm(prompt):
            print("Cleanup cancelled.")
            return 0

    backup_id = None
    if getattr(args, "backup", True):
        store = get_store()
        print(f"\nCreating pre-cleanup backup for \"{name}\"...")
        backup = build_backup(sp, playlist, tracks=tracks)
        meta = store.save(backup)
        backup_id = meta.backup_id
        print(f"Saved pre-cleanup backup {meta.backup_id}")
        if meta.path:
            print(f"File: {meta.path}")

    print(f"\nRemoving {total_dupes} duplicate track(s) from \"{name}\"...")
    positions_to_remove = [
        (t.uri, t.position)
        for g in groups
        for t in g.duplicates
        if t.uri
    ]
    remove_playlist_track_positions(
        sp, plid, positions_to_remove, snapshot_id=snapshot_id, all_tracks=tracks
    )
    new_total = len(tracks) - total_dupes
    print(f"Successfully removed {total_dupes} duplicate track(s). \"{name}\" now has {new_total} tracks.")

    if backup_id:
        print("\nTip: If you ever want to revert, restore your pre-cleanup backup using:")
        print(f"  python -m spotify_tools restore --backup {backup_id} --mode replace")

    return 0


def _dedupe_liked(args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    print("Fetching 'Liked Songs' library...")
    raw_items = fetch_liked_tracks(sp)
    tracks = [TrackItem.from_spotify_item(item, i) for i, item in enumerate(raw_items)]

    strategy = getattr(args, "strategy", "exact")
    keep = getattr(args, "keep", "first")
    groups = find_duplicates(tracks, strategy=strategy, keep=keep)

    if not groups:
        print(f"No duplicate tracks found in 'Liked Songs' ({len(tracks)} tracks).")
        return 0

    total_dupes = sum(g.duplicate_count for g in groups)
    print(format_duplicate_report(groups, len(tracks), verbose=getattr(args, "verbose", False)))

    if getattr(args, "dry_run", False):
        print("\nDry-run mode: no changes were made to 'Liked Songs'.")
        return 0

    if not getattr(args, "yes", False):
        prompt = f"Remove {total_dupes} duplicate track(s) from 'Liked Songs'?"
        if not _confirm(prompt):
            print("Cleanup cancelled.")
            return 0

    backup_id = None
    if getattr(args, "backup", True):
        store = get_store()
        print("\nCreating pre-cleanup backup for 'Liked Songs'...")
        backup = build_liked_backup(sp, tracks=tracks)
        meta = store.save(backup)
        backup_id = meta.backup_id
        print(f"Saved pre-cleanup backup {meta.backup_id}")
        if meta.path:
            print(f"File: {meta.path}")

    print(f"\nRemoving {total_dupes} duplicate track(s) from 'Liked Songs'...")
    uris_to_remove = [
        t.uri
        for g in groups
        for t in g.duplicates
        if t.uri
    ]
    remove_liked_tracks(sp, uris_to_remove)
    new_total = len(tracks) - total_dupes
    print(f"Successfully removed {total_dupes} duplicate track(s). 'Liked Songs' now has {new_total} tracks.")

    if backup_id:
        print("\nTip: If you ever want to revert, restore your pre-cleanup backup using:")
        print(f"  python -m spotify_tools restore --backup {backup_id} --mode replace")

    return 0


def _dedupe_all(args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    print("Fetching playlists from your library...")
    playlists = paginate_playlists(sp)
    if not playlists:
        print("No playlists found.")
        return 0

    owned_only = getattr(args, "owned_only", False)
    if owned_only:
        me = sp.current_user()
        my_id = me.get("id")
        playlists = [p for p in playlists if (p.get("owner") or {}).get("id") == my_id]

    skip_empty = getattr(args, "skip_empty", False)
    if skip_empty:
        playlists = [
            p for p in playlists
            if (p.get("tracks") or p.get("items") or {}).get("total", 0) > 0
        ]

    if not playlists:
        print("No matching playlists found.")
        return 0

    total_playlists = len(playlists)
    strategy = getattr(args, "strategy", "exact")
    keep = getattr(args, "keep", "first")
    dry_run = getattr(args, "dry_run", False)
    auto_yes = getattr(args, "yes", False)
    backup_enabled = getattr(args, "backup", True)

    print(
        f"Scanning {total_playlists} playlist{'s' if total_playlists != 1 else ''} "
        f"for duplicates (strategy: {strategy})...\n"
    )

    playlists_with_duplicates = 0
    total_duplicates_found = 0
    total_duplicates_removed = 0

    store = get_store() if backup_enabled else None

    for idx, pl in enumerate(playlists, 1):
        name = pl.get("name") or "Untitled"
        plid = pl.get("id", "unknown")
        raw_items = fetch_playlist_items(sp, plid)
        tracks = [TrackItem.from_spotify_item(item, i) for i, item in enumerate(raw_items)]
        groups = find_duplicates(tracks, strategy=strategy, keep=keep)

        if not groups:
            continue

        playlists_with_duplicates += 1
        dupe_count = sum(g.duplicate_count for g in groups)
        total_duplicates_found += dupe_count

        print("=" * 60)
        print(f"Playlist [{idx}/{total_playlists}]: \"{name}\" ({plid})")
        print(format_duplicate_report(groups, len(tracks), verbose=getattr(args, "verbose", False)))

        if dry_run:
            continue

        if not auto_yes:
            prompt = f"Remove {dupe_count} duplicate track(s) from \"{name}\"?"
            if not _confirm(prompt):
                print(f"Skipped \"{name}\".\n")
                continue

        if backup_enabled and store:
            backup = build_backup(sp, pl, tracks=tracks)
            meta = store.save(backup)
            print(f"Saved pre-cleanup backup: {meta.backup_id}")

        positions_to_remove = [
            (t.uri, t.position)
            for g in groups
            for t in g.duplicates
            if t.uri
        ]
        remove_playlist_track_positions(
            sp, plid, positions_to_remove, snapshot_id=pl.get("snapshot_id"), all_tracks=tracks
        )
        total_duplicates_removed += dupe_count
        print(f"Removed {dupe_count} duplicate track(s) from \"{name}\".\n")

    print("=" * 60)
    if dry_run:
        print(
            f"Dry run summary: Found {total_duplicates_found} duplicate track(s) across "
            f"{playlists_with_duplicates} of {total_playlists} playlist(s)."
        )
    else:
        print(
            f"Cleanup complete: Removed {total_duplicates_removed} duplicate track(s) across "
            f"{playlists_with_duplicates} playlist(s)."
        )

    return 0


def cmd_sync_liked(args: argparse.Namespace) -> int:
    is_all = getattr(args, "all", False)
    playlist_ref = getattr(args, "playlist", None) or getattr(args, "playlist_pos", None)

    if is_all and getattr(args, "playlist_pos", None):
        print("Error: Cannot specify both a playlist and --all.", file=sys.stderr)
        return 1

    if is_all:
        return cmd_sync_liked_all(args)

    if not playlist_ref:
        print(
            "Error: Specify a playlist with --playlist <id|url|name> or use --all to process all playlists.",
            file=sys.stderr,
        )
        return 1

    return _sync_liked_playlist(args, playlist_ref)


def _sync_liked_playlist(args: argparse.Namespace, playlist_ref: str) -> int:
    sp = get_spotify_client()
    public_only = getattr(args, "public_only", False)
    private_only = getattr(args, "private_only", False)

    playlist = resolve_playlist(sp, playlist_ref)
    name = playlist.get("name") or "Untitled"
    plid = playlist.get("id", "unknown")
    is_public = bool(playlist.get("public"))
    vis_str = "public" if is_public else "private"

    if public_only and not is_public:
        print(f"Playlist \"{name}\" ({plid}) is private, but --public-only was specified. Skipping.")
        return 0
    if private_only and is_public:
        print(f"Playlist \"{name}\" ({plid}) is public, but --private-only was specified. Skipping.")
        return 0

    print(f"Checking playlist \"{name}\" ({plid}) [{vis_str}]...")
    result = check_playlist_liked_status(sp, playlist)

    skipped_info = f", {result.skipped_count} local/unavailable skipped" if result.skipped_count else ""
    print(f"Playlist has {result.total_items} tracks ({result.unique_tracks_count} unique{skipped_info}).")
    print(f"  - Already saved in Liked Songs: {result.already_liked_count}")
    print(f"  - To add to Liked Songs:        {result.unliked_count}\n")

    if result.unliked_count == 0:
        print(f"All tracks in \"{name}\" are already saved in Liked Songs.")
        return 0

    print(format_sync_report(
        result.unliked_tracks,
        total_items=result.total_items,
        already_liked_count=result.already_liked_count,
        playlist_name=name,
        verbose=getattr(args, "verbose", False),
    ))

    if getattr(args, "dry_run", False):
        print(f"\nDry-run mode: {result.unliked_count} track(s) would be added to Liked Songs. No changes made.")
        return 0

    if not getattr(args, "yes", False):
        prompt = f"\nAdd {result.unliked_count} track(s) from \"{name}\" to Liked Songs?"
        if not _confirm(prompt):
            print("Cancelled. No tracks were added to Liked Songs.")
            return 0

    print(f"\nAdding {result.unliked_count} track(s) to Liked Songs...")
    added = sync_unliked_tracks(sp, result.unliked_tracks)
    print(f"Successfully added {added} track(s) to Liked Songs.")
    return 0


def cmd_sync_liked_all(args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    print("Fetching playlists from your library...")
    playlists = paginate_playlists(sp)
    if not playlists:
        print("No playlists found.")
        return 0

    owned_only = getattr(args, "owned_only", False)
    if owned_only:
        me = sp.current_user()
        my_id = me.get("id")
        playlists = [p for p in playlists if (p.get("owner") or {}).get("id") == my_id]
        if not playlists:
            print(f"No playlists found owned by {my_id}.")
            return 0

    public_only = getattr(args, "public_only", False)
    private_only = getattr(args, "private_only", False)
    if public_only:
        playlists = [p for p in playlists if bool(p.get("public"))]
        if not playlists:
            print("No public playlists found.")
            return 0
    elif private_only:
        playlists = [p for p in playlists if not bool(p.get("public"))]
        if not playlists:
            print("No private playlists found.")
            return 0

    skip_empty = getattr(args, "skip_empty", False)
    if skip_empty:
        playlists = [
            p for p in playlists
            if (p.get("tracks") or p.get("items") or {}).get("total", 0) > 0
        ]
        if not playlists:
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
    print(f"Found {total} playlist{'s' if total != 1 else ''}{filter_str} to process.\n")

    dry_run = getattr(args, "dry_run", False)
    auto_yes = getattr(args, "yes", False)
    delay = getattr(args, "delay", 0.0) or 0.0
    verbose = getattr(args, "verbose", False)

    known_liked: set[str] = set()
    total_added = 0
    playlists_with_unliked = 0
    fail_count = 0
    failed_playlists: list[tuple[str, str]] = []

    for idx, playlist in enumerate(playlists, 1):
        name = playlist.get("name") or "Untitled"
        plid = playlist.get("id", "unknown")
        visibility = "public" if playlist.get("public") else "private"
        print(f"[{idx}/{total}] Checking \"{name}\" ({plid}) [{visibility}]...", end=" ", flush=True)

        try:
            result = check_playlist_liked_status(sp, playlist, known_liked=known_liked)
            if result.unliked_count == 0:
                print(f"all tracks already in Liked Songs ({result.already_liked_count} tracks)")
            else:
                playlists_with_unliked += 1
                print(f"found {result.unliked_count} track(s) to add (already saved: {result.already_liked_count})")
                for t_idx, t in enumerate(result.unliked_tracks, 1):
                    artists = ", ".join(t.artists) if t.artists else "Unknown Artist"
                    album_str = f" | Album: {t.album}" if t.album else ""
                    print(f"    [{t_idx}] \"{t.name}\" by {artists}{album_str}")

                if dry_run:
                    total_added += result.unliked_count
                else:
                    should_add = True
                    if not auto_yes:
                        prompt = f"  Add {result.unliked_count} track(s) from \"{name}\" to Liked Songs?"
                        if not _confirm(prompt):
                            print(f"  Skipped \"{name}\".")
                            should_add = False

                    if should_add:
                        added = sync_unliked_tracks(sp, result.unliked_tracks, known_liked=known_liked)
                        total_added += added
                        print(f"  Added {added} track(s) to Liked Songs.")
        except Exception as exc:
            print(f"FAILED: {exc}")
            fail_count += 1
            failed_playlists.append((name, str(exc)))

        if delay > 0 and idx < total:
            time.sleep(delay)

    print("\n" + "=" * 50)
    action_verb = "Would add" if dry_run else "Added"
    dry_tag = " (dry run)" if dry_run else ""
    print(f"Sync complete{dry_tag}: {action_verb} {total_added} track(s) across {playlists_with_unliked} playlist(s).")
    if fail_count > 0:
        print(f"{fail_count} playlist(s) encountered errors:")
        for name, err in failed_playlists:
            print(f"  - {name}: {err}")
        return 1
    return 0


def cmd_unavailable(args: argparse.Namespace) -> int:
    is_all = getattr(args, "all", False)
    is_liked = getattr(args, "liked", False)
    playlist_ref = getattr(args, "playlist", None) or getattr(args, "playlist_pos", None)

    if is_all:
        if playlist_ref or is_liked:
            print("Error: Cannot specify both --all and a specific playlist/library.", file=sys.stderr)
            return 1
        return _unavailable_all(args)

    if is_liked:
        if playlist_ref:
            print("Error: Cannot specify both --liked and --playlist.", file=sys.stderr)
            return 1
        return _unavailable_liked(args)

    if not playlist_ref:
        print(
            "Error: Specify a playlist with --playlist <id|url|name>, use --liked for library, or use --all.",
            file=sys.stderr,
        )
        return 1

    return _unavailable_playlist(args, playlist_ref)


def _unavailable_playlist(args: argparse.Namespace, playlist_ref: str) -> int:
    sp = get_spotify_client()
    target_ref = getattr(args, "target_playlist", DEFAULT_UNAVAILABLE_PLAYLIST_NAME)
    target_pl = get_or_create_unavailable_playlist(sp, target_ref)
    target_pl_id = target_pl["id"]
    target_pl_name = target_pl.get("name") or target_ref

    source_pl = resolve_playlist(sp, playlist_ref)
    source_id = source_pl.get("id", "unknown")
    source_name = source_pl.get("name") or "Untitled"

    if source_id == target_pl_id:
        print(f"Playlist \"{source_name}\" ({source_id}) is the target unavailable playlist. Skipping.")
        return 0

    public_only = getattr(args, "public_only", False)
    private_only = getattr(args, "private_only", False)
    is_public = bool(source_pl.get("public"))
    if public_only and not is_public:
        print(f"Playlist \"{source_name}\" ({source_id}) is private, but --public-only was specified. Skipping.")
        return 0
    if private_only and is_public:
        print(f"Playlist \"{source_name}\" ({source_id}) is public, but --private-only was specified. Skipping.")
        return 0

    vis_str = "public" if is_public else "private"
    print(f"Checking playlist \"{source_name}\" ({source_id}) [{vis_str}]...")
    result = scan_playlist_for_unavailable(sp, source_pl)

    skipped_info = f", {result.skipped_count} local skipped" if result.skipped_count else ""
    playable_count = result.total_items - result.unavailable_count - result.skipped_count
    print(f"Playlist has {result.total_items} tracks ({playable_count} playable{skipped_info}).")
    print(f"  - Playable / available:             {playable_count}")
    print(f"  - Unavailable to move to graveyard: {result.unavailable_count}\n")

    if result.unavailable_count == 0:
        print(f"All tracks in \"{source_name}\" are playable / available.")
        return 0

    print(format_unavailable_report(
        result.unavailable_tracks,
        result.total_items,
        source_name,
        target_pl_name,
        verbose=getattr(args, "verbose", False),
    ))

    if getattr(args, "dry_run", False):
        print(
            f"\nDry-run mode: {result.unavailable_count} track(s) would be moved to \"{target_pl_name}\" "
            f"and removed from \"{source_name}\". No changes made."
        )
        return 0

    if not getattr(args, "yes", False):
        prompt = f"\nMove {result.unavailable_count} unavailable track(s) from \"{source_name}\" to \"{target_pl_name}\"?"
        if not _confirm(prompt):
            print("Cancelled. No changes made.")
            return 0

    if getattr(args, "backup", True):
        store = get_store()
        if store:
            print(f"\nCreating pre-cleanup backup for \"{source_name}\"...", flush=True)
            backup = build_backup(sp, source_pl, tracks=result.all_tracks)
            meta = store.save(backup)
            print(f"Saved pre-cleanup backup: {meta.backup_id}")

    existing_target_uris = get_target_playlist_uris(sp, target_pl_id)
    print(f"Moving {result.unavailable_count} track(s) to \"{target_pl_name}\"...")
    added, removed = move_unavailable_tracks(
        sp, result, target_pl_id, existing_target_uris=existing_target_uris
    )
    print(f"Successfully moved {removed} track(s) to \"{target_pl_name}\" and removed from \"{source_name}\".")
    return 0


def _unavailable_liked(args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    target_ref = getattr(args, "target_playlist", DEFAULT_UNAVAILABLE_PLAYLIST_NAME)
    target_pl = get_or_create_unavailable_playlist(sp, target_ref)
    target_pl_id = target_pl["id"]
    target_pl_name = target_pl.get("name") or target_ref

    print("Checking Liked Songs library...")
    result = scan_liked_for_unavailable(sp)

    skipped_info = f", {result.skipped_count} local skipped" if result.skipped_count else ""
    playable_count = result.total_items - result.unavailable_count - result.skipped_count
    print(f"Liked Songs library has {result.total_items} tracks ({playable_count} playable{skipped_info}).")
    print(f"  - Playable / available:             {playable_count}")
    print(f"  - Unavailable to move to graveyard: {result.unavailable_count}\n")

    if result.unavailable_count == 0:
        print("All tracks in Liked Songs are playable / available.")
        return 0

    print(format_unavailable_report(
        result.unavailable_tracks,
        result.total_items,
        "Liked Songs",
        target_pl_name,
        verbose=getattr(args, "verbose", False),
    ))

    if getattr(args, "dry_run", False):
        print(
            f"\nDry-run mode: {result.unavailable_count} track(s) would be moved to \"{target_pl_name}\" "
            f"and removed from Liked Songs. No changes made."
        )
        return 0

    if not getattr(args, "yes", False):
        prompt = f"\nMove {result.unavailable_count} unavailable track(s) from Liked Songs to \"{target_pl_name}\"?"
        if not _confirm(prompt):
            print("Cancelled. No changes made.")
            return 0

    if getattr(args, "backup", True):
        store = get_store()
        if store:
            print("\nCreating pre-cleanup backup for Liked Songs...", flush=True)
            backup = build_liked_backup(sp, tracks=result.all_tracks)
            meta = store.save(backup)
            print(f"Saved pre-cleanup backup: {meta.backup_id}")

    existing_target_uris = get_target_playlist_uris(sp, target_pl_id)
    print(f"Moving {result.unavailable_count} track(s) to \"{target_pl_name}\"...")
    added, removed = move_unavailable_tracks(
        sp, result, target_pl_id, existing_target_uris=existing_target_uris
    )
    print(f"Successfully moved {removed} track(s) to \"{target_pl_name}\" and removed from Liked Songs.")
    return 0


def _unavailable_all(args: argparse.Namespace) -> int:
    sp = get_spotify_client()
    target_ref = getattr(args, "target_playlist", DEFAULT_UNAVAILABLE_PLAYLIST_NAME)
    target_pl = get_or_create_unavailable_playlist(sp, target_ref)
    target_pl_id = target_pl["id"]
    target_pl_name = target_pl.get("name") or target_ref

    print("Fetching playlists from your library...")
    playlists = paginate_playlists(sp)
    if not playlists:
        print("No playlists found.")
        return 0

    owned_only = getattr(args, "owned_only", False)
    if owned_only:
        me = sp.current_user()
        my_id = me.get("id")
        playlists = [p for p in playlists if (p.get("owner") or {}).get("id") == my_id]
        if not playlists:
            print(f"No playlists found owned by {my_id}.")
            return 0

    public_only = getattr(args, "public_only", False)
    private_only = getattr(args, "private_only", False)
    if public_only:
        playlists = [p for p in playlists if bool(p.get("public"))]
        if not playlists:
            print("No public playlists found.")
            return 0
    elif private_only:
        playlists = [p for p in playlists if not bool(p.get("public"))]
        if not playlists:
            print("No private playlists found.")
            return 0

    skip_empty = getattr(args, "skip_empty", False)
    if skip_empty:
        playlists = [
            p for p in playlists
            if (p.get("tracks") or {}).get("total", 0) > 0
            or (p.get("items") or {}).get("total", 0) > 0
        ]
        if not playlists:
            print("No non-empty playlists found.")
            return 0

    # Ensure target playlist is not scanned
    playlists = [p for p in playlists if p.get("id") != target_pl_id]

    include_liked = getattr(args, "include_liked", False)
    total_playlists = len(playlists) + (1 if include_liked else 0)
    dry_run = getattr(args, "dry_run", False)
    auto_yes = getattr(args, "yes", False)
    backup_enabled = getattr(args, "backup", True)
    verbose = getattr(args, "verbose", False)
    delay = getattr(args, "delay", 0.0)

    store = get_store() if backup_enabled and not dry_run else None
    existing_target_uris = get_target_playlist_uris(sp, target_pl_id)

    total_moved = 0
    playlists_with_unavailable = 0
    failed_playlists: list[tuple[str, str]] = []

    filters = []
    if owned_only:
        filters.append("owned only")
    if public_only:
        filters.append("public only")
    elif private_only:
        filters.append("private only")
    filter_str = f" ({', '.join(filters)})" if filters else ""
    print(f"Found {len(playlists)} playlist{'s' if len(playlists) != 1 else ''}{filter_str} to process.")
    print(f"Destination graveyard: \"{target_pl_name}\" ({target_pl_id})\n")

    for idx, pl in enumerate(playlists, 1):
        name = pl.get("name") or "Untitled"
        plid = pl.get("id", "unknown")
        visibility = "public" if pl.get("public") else "private"
        print(f"[{idx}/{total_playlists}] Checking \"{name}\" ({plid}) [{visibility}]...", end=" ", flush=True)

        try:
            result = scan_playlist_for_unavailable(sp, pl)
            if result.unavailable_count == 0:
                print(f"all {result.total_items} track(s) are playable")
            else:
                playlists_with_unavailable += 1
                skipped_info = f", {result.skipped_count} local skipped" if result.skipped_count else ""
                print(f"found {result.unavailable_count} unavailable track(s) to move (out of {result.total_items} total{skipped_info}):")
                for t_idx, t in enumerate(result.unavailable_tracks, 1):
                    artists = ", ".join(t.artists) if t.artists else "Unknown Artist"
                    album_str = f" | Album: {t.album}" if t.album else ""
                    pos_str = f"[pos #{t.position + 1}] "
                    print(f"    [{t_idx}] {pos_str}\"{t.name}\" by {artists}{album_str}")
                    if verbose:
                        if t.added_at:
                            print(f"          Added: {t.added_at[:10]}")
                        if t.uri:
                            print(f"          URI:   {t.uri}")

                if dry_run:
                    total_moved += result.unavailable_count
                else:
                    should_move = True
                    if not auto_yes:
                        prompt = f"  Move {result.unavailable_count} unavailable track(s) from \"{name}\" to \"{target_pl_name}\"?"
                        if not _confirm(prompt):
                            print(f"  Skipped \"{name}\".")
                            should_move = False

                    if should_move:
                        if store:
                            backup = build_backup(sp, pl, tracks=result.all_tracks)
                            meta = store.save(backup)
                            print(f"  Saved pre-cleanup backup: {meta.backup_id}")

                        added, removed = move_unavailable_tracks(
                            sp, result, target_pl_id, existing_target_uris=existing_target_uris
                        )
                        total_moved += removed
                        print(f"  Moved {removed} track(s) to \"{target_pl_name}\".")
        except Exception as exc:
            print(f"FAILED: {exc}")
            failed_playlists.append((name, str(exc)))

        if delay > 0 and idx < total_playlists:
            time.sleep(delay)

    if include_liked:
        print(f"\n[{total_playlists}/{total_playlists}] Checking Liked Songs library...", end=" ", flush=True)
        try:
            result = scan_liked_for_unavailable(sp)
            if result.unavailable_count == 0:
                print(f"all {result.total_items} track(s) in Liked Songs are playable")
            else:
                playlists_with_unavailable += 1
                skipped_info = f", {result.skipped_count} local skipped" if result.skipped_count else ""
                print(f"found {result.unavailable_count} unavailable track(s) to move (out of {result.total_items} total{skipped_info}):")
                for t_idx, t in enumerate(result.unavailable_tracks, 1):
                    artists = ", ".join(t.artists) if t.artists else "Unknown Artist"
                    album_str = f" | Album: {t.album}" if t.album else ""
                    pos_str = f"[pos #{t.position + 1}] "
                    print(f"    [{t_idx}] {pos_str}\"{t.name}\" by {artists}{album_str}")
                    if verbose:
                        if t.added_at:
                            print(f"          Added: {t.added_at[:10]}")
                        if t.uri:
                            print(f"          URI:   {t.uri}")

                if dry_run:
                    total_moved += result.unavailable_count
                else:
                    should_move = True
                    if not auto_yes:
                        prompt = f"  Move {result.unavailable_count} unavailable track(s) from Liked Songs to \"{target_pl_name}\"?"
                        if not _confirm(prompt):
                            print("  Skipped Liked Songs.")
                            should_move = False

                    if should_move:
                        if store:
                            backup = build_liked_backup(sp, tracks=result.all_tracks)
                            meta = store.save(backup)
                            print(f"  Saved pre-cleanup backup: {meta.backup_id}")

                        added, removed = move_unavailable_tracks(
                            sp, result, target_pl_id, existing_target_uris=existing_target_uris
                        )
                        total_moved += removed
                        print(f"  Moved {removed} track(s) to \"{target_pl_name}\".")
        except Exception as exc:
            print(f"  FAILED Liked Songs: {exc}")
            failed_playlists.append(("Liked Songs", str(exc)))

    print("\n" + "=" * 50)
    action_verb = "Would move" if dry_run else "Moved"
    dry_tag = " (dry run)" if dry_run else ""
    print(
        f"Unavailable cleanup complete{dry_tag}: {action_verb} {total_moved} track(s) across "
        f"{playlists_with_unavailable} location(s) to \"{target_pl_name}\"."
    )
    if failed_playlists:
        print(f"{len(failed_playlists)} location(s) encountered errors:")
        for name, err in failed_playlists:
            print(f"  - {name}: {err}")
        return 1
    return 0


