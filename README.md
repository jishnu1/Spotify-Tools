# Spotify Tools

A CLI toolkit for backing up, managing, and restoring Spotify playlists.

> **Note:** This document currently serves as a command reference and development roadmap. It will be expanded into a full README with complete project descriptions and setup instructions.

---

## Commands to Run

Execute commands using Python's module syntax:

```bash
python -m spotify_tools <command> [options]
```

### 1. Authentication

Authenticate your Spotify account via OAuth:

```bash
python -m spotify_tools login
```

*Opens Spotify authorization in your browser and caches access tokens locally in* `.cache`*.*

---

### 2. List Playlists

List all playlists in your Spotify library:

```bash
# List all playlists
python -m spotify_tools playlists

# Filter by visibility
python -m spotify_tools playlists --public
python -m spotify_tools playlists --private
```

*Outputs a table showing Playlist ID, track count, visibility (`public` or `private`), and playlist name.*

---

### 3. Backup a Playlist

Create a timestamped JSON snapshot of a playlist's metadata and tracks:

```bash
python -m spotify_tools backup --playlist <id|url|name>
```

- `<id|url|name>`: Accepts a 22-character Spotify playlist ID, a Spotify playlist share URL, or the exact playlist name.
- Backups are stored in `data/backups/<playlist_id>/<timestamp>.json`.
- Automatically handles pagination, rate limits, and skips local/unavailable tracks.

---

### 4. Bulk Backup (All Playlists)

Backup all playlists in your Spotify library in a single command:

```bash
# Backup all playlists in your library
python -m spotify_tools backup-all

# Or using the backup command with --all
python -m spotify_tools backup --all

# Backup only public playlists (skips private playlists)
python -m spotify_tools backup-all --public-only
# (or using alias: python -m spotify_tools backup-all --public)

# Backup only private playlists
python -m spotify_tools backup-all --private-only

# Backup only playlists owned by you (skips followed playlists)
python -m spotify_tools backup-all --owned-only

# Skip empty playlists
python -m spotify_tools backup-all --skip-empty

# Optional delay (in seconds) between playlists to throttle API requests
python -m spotify_tools backup-all --delay 1.0

# Also include Liked Songs in bulk backup
python -m spotify_tools backup-all --include-liked
```

- Sequentially backs up playlists into `data/backups/<playlist_id>/<timestamp>.json`.
- Reports real-time progress, visibility status, track counts, and skipped items per playlist.
- Continues gracefully on individual playlist errors and outputs a summary of successes and failures upon completion.

---

### 5. Backup "Liked Songs" (Saved Library Tracks)

Backup your complete Spotify "Liked Songs" / saved library tracks:

```bash
# Backup Liked Songs using dedicated command
python -m spotify_tools backup-liked

# Or using alias
python -m spotify_tools backupliked

# Or using the backup command with --liked / --liked-songs
python -m spotify_tools backup --liked
python -m spotify_tools backup --liked-songs

# Or passing "liked" or "Liked Songs" to --playlist
python -m spotify_tools backup --playlist liked
python -m spotify_tools backup --playlist "Liked Songs"
```

- Fetches all saved tracks in batches of 50 via Spotify's Library API (`user-library-read` scope).
- Preserves track metadata, album information, artists, and original `added_at` timestamps.
- Automatically handles pagination, rate limits, and skips local/unavailable tracks.
- Backups are stored in `data/backups/liked/<timestamp>.json` (or in SQLite if configured).

---

### 6. List Saved Backups

Inspect your saved local backups:

```bash
# List all backups across all playlists
python -m spotify_tools backups

# Filter backups for a specific playlist
python -m spotify_tools backups --playlist <id|url|name>

# Filter backups specifically for Liked Songs
python -m spotify_tools backups --liked
python -m spotify_tools backups --playlist liked
```

*Displays a table with Backup ID, backup timestamp, track count, playlist name, ID, and file path.*

---

### 7. Restore a Playlist

Restore a playlist snapshot using its Backup ID or the path to its JSON file.

#### Mode A: Create a New Playlist (`--mode create`)

Creates a new playlist containing the tracks from the backup (works for both playlists and Liked Songs backups):

```bash
python -m spotify_tools restore --backup <backup_id|path> --mode create
```

*(If a playlist with the same name already exists in your account,* `(restored)` *is appended).*

#### Mode B: Replace an Existing Playlist (`--mode replace`)

Overwrites tracks on an existing playlist with the tracks from the backup:

```bash
# Restores into the original backed-up playlist:
python -m spotify_tools restore --backup <backup_id|path> --mode replace

# Restores into a different target playlist (requires interactive confirmation):
python -m spotify_tools restore --backup <backup_id|path> --mode replace --playlist <id|url|name>
```

---

### 8. Delete Saved Backup(s)

Delete one or more saved local backups:

```bash
# Delete a specific backup by Backup ID, timestamp/filename, or file path
python -m spotify_tools delete --backup <backup_id|filename|path>

# Delete all backups for a specific playlist
python -m spotify_tools delete --playlist <id|url|name>

# Delete all backups for Liked Songs
python -m spotify_tools delete --liked
python -m spotify_tools delete --playlist liked

# Delete all backups across all playlists
python -m spotify_tools delete --all

# Skip interactive confirmation prompt
python -m spotify_tools delete --backup <backup_id> -y

# Aliases: 'rm' and 'remove' work identically
python -m spotify_tools rm --backup <backup_id>
```

---

### 9. Playlist Deduplication and Cleanup

Find and remove duplicate tracks from playlists or your Liked Songs library:

```bash
# Find and preview duplicates without modifying the playlist (Dry Run)
python -m spotify_tools dedupe --playlist <id|url|name> --dry-run

# Deduplicate a playlist (prompts for confirmation and creates pre-cleanup backup)
python -m spotify_tools dedupe --playlist <id|url|name>

# Skip confirmation prompt
python -m spotify_tools dedupe --playlist <id|url|name> -y

# Skip creating a pre-cleanup backup
python -m spotify_tools dedupe --playlist <id|url|name> --no-backup

# Choose deduplication strategy:
# - 'exact' (default): Identical Spotify track URI/ID (safest)
# - 'name-artist': Identical track name and primary artist (different releases)
# - 'fuzzy': Matches titles ignoring remaster/edit tags (e.g., "Song - 2011 Remaster")
python -m spotify_tools dedupe --playlist <id|url|name> --strategy exact
python -m spotify_tools dedupe --playlist <id|url|name> --strategy name-artist
python -m spotify_tools dedupe --playlist <id|url|name> --strategy fuzzy

# Choose which duplicate to keep:
# - 'first' (default): Keep earliest occurrence (preserves original add date)
# - 'last': Keep most recent occurrence
python -m spotify_tools dedupe --playlist <id|url|name> --keep first
python -m spotify_tools dedupe --playlist <id|url|name> --keep last

# Deduplicate "Liked Songs" library
python -m spotify_tools dedupe --liked --strategy fuzzy --dry-run
python -m spotify_tools dedupe --liked --strategy fuzzy -y

# Scan and deduplicate all playlists across your library
python -m spotify_tools dedupe --all --dry-run
python -m spotify_tools dedupe --all --owned-only -y

# Aliases: 'deduplicate' and 'cleanup' work identically
python -m spotify_tools deduplicate --playlist <id|url|name>
python -m spotify_tools cleanup --playlist <id|url|name>
```

- **In-place Descending Removal**: Deletes duplicates in descending position order to preserve the original `added_at` timestamps, collaborator info, and playlist order for all kept tracks. When deduplicating "Liked Songs", uses Spotify's modern `DELETE /v1/me/library` endpoint.
- **Pre-Cleanup Backup Safeguard**: Automatically creates a backup snapshot before modifying the playlist or Liked Songs library so you can restore at any time using `python -m spotify_tools restore --backup <backup_id> --mode replace`. Reuses already-scanned tracks in memory to create the snapshot instantly without redundant network calls.

---

### 10. Sync Playlist Tracks to "Liked Songs"

Go through a playlist and ensure all of its songs are saved in your Spotify "Liked Songs" library, adding any missing tracks:

```bash
# Check and add missing tracks from a playlist to Liked Songs
python -m spotify_tools sync-liked --playlist <id|url|name>

# Preview tracks that would be added without making any changes (Dry Run)
python -m spotify_tools sync-liked --playlist <id|url|name> --dry-run

# Show verbose track listing of missing songs
python -m spotify_tools sync-liked --playlist <id|url|name> -v

# Skip interactive confirmation prompt
python -m spotify_tools sync-liked --playlist <id|url|name> -y

# Sync all playlists in your library at once
python -m spotify_tools sync-liked --all
# (or using dedicated command: python -m spotify_tools sync-liked-all)

# Sync only public playlists
python -m spotify_tools sync-liked --all --public
python -m spotify_tools sync-liked-all --public-only

# Sync only private playlists
python -m spotify_tools sync-liked --all --private
python -m spotify_tools sync-liked-all --private-only

# Sync only playlists owned by you
python -m spotify_tools sync-liked --all --owned-only

# Skip empty playlists
python -m spotify_tools sync-liked --all --skip-empty

# Optional delay (in seconds) between playlists to throttle API requests
python -m spotify_tools sync-liked --all --delay 1.0

# Aliases: 'like-playlist', 'save-to-liked', 'like', 'like-all', and 'save-all-to-liked' work identically
python -m spotify_tools like-playlist --playlist <id|url|name>
python -m spotify_tools like <id|url|name>
python -m spotify_tools like-all --public -y
```

- **Smart Caching & Batching**: Checks and saves tracks using Spotify's modern `/v1/me/library` endpoints in 40-item URI chunks, minimizing API round trips. Tracks are cached across playlists in bulk operations to avoid redundant queries.
- **Deduplication & Local Track Safeguards**: Automatically deduplicates tracks within playlists and skips local/unavailable tracks and podcast episodes that cannot be saved to Liked Songs.
- **Dry-run & Confirmation**: Previews unliked tracks and prompts for confirmation before adding unless `--dry-run` or `-y` is provided.

---

### 11. Move Unavailable Songs to Graveyard Playlist ('🪦 Unavailable')

Scan your playlists or Liked Songs library for tracks that have become unavailable (greyed out / unplayable due to licensing changes or market restrictions), move them into a dedicated graveyard playlist (default: `'🪦 Unavailable'`), and remove them from their original locations:

```bash
# Scan a specific playlist and move unavailable songs to '🪦 Unavailable'
python -m spotify_tools unavailable --playlist <id|url|name>

# Preview unavailable songs without making changes (Dry Run)
python -m spotify_tools unavailable --playlist <id|url|name> --dry-run

# Show verbose track listing (includes added dates and Spotify URIs)
python -m spotify_tools unavailable --playlist <id|url|name> -v

# Skip interactive confirmation prompt
python -m spotify_tools unavailable --playlist <id|url|name> -y

# Skip creating a pre-cleanup backup snapshot (backup is enabled by default)
python -m spotify_tools unavailable --playlist <id|url|name> --no-backup

# Specify a custom target graveyard playlist (default: '🪦 Unavailable')
python -m spotify_tools unavailable --playlist <id|url|name> --target-playlist "Dead Songs"

# Scan "Liked Songs" library for unavailable tracks
python -m spotify_tools unavailable --liked
python -m spotify_tools unavailable --liked --dry-run

# Scan all playlists across your library
python -m spotify_tools unavailable --all

# Scan all playlists AND Liked Songs library
python -m spotify_tools unavailable --all --include-liked

# Filter to only scan public playlists
python -m spotify_tools unavailable --all --public
python -m spotify_tools unavailable --all --public-only
python -m spotify_tools unavailable --playlist <id|url|name> --public-only

# Filter to only scan private playlists
python -m spotify_tools unavailable --all --private
python -m spotify_tools unavailable --all --private-only

# Only scan playlists owned by you
python -m spotify_tools unavailable --all --owned-only

# Skip empty playlists
python -m spotify_tools unavailable --all --skip-empty

# Optional delay (in seconds) between playlists to throttle API requests
python -m spotify_tools unavailable --all --delay 1.0

# Aliases: 'move-unavailable', 'clean-unavailable', and 'graveyard' work identically
python -m spotify_tools move-unavailable --playlist "Playlist-2"
python -m spotify_tools clean-unavailable --all --public -y
python -m spotify_tools graveyard --liked
```

- **Modern Library API Integration**: Removes unavailable tracks from your Liked Songs library using Spotify's modern `DELETE /v1/me/library` endpoint with URI batching (up to 40 per request) and automatic legacy fallback.
- **Accurate Availability Detection**: Evaluates Spotify's `is_playable` status, region/market `restrictions`, and market availability against your Spotify account country while preserving local files.
- **Graveyard Target Protection**: Non-destructively archives unavailable tracks into `'🪦 Unavailable'` before removing them from the source, automatically avoids duplicate accumulation in the graveyard, and skips scanning the graveyard playlist itself.
- **Pre-Cleanup Backup Safeguard**: Automatically creates a backup snapshot of modified playlists or Liked Songs before removing tracks (enabled by default; skip with `--no-backup`), allowing full recovery at any time with `restore`. Reuses already-scanned tracks in memory to create the snapshot instantly without duplicate API requests.
- **Dry-Run & Confirmation Prompts**: Preview any unavailable tracks without modifying playlists or library using `--dry-run`; interactive confirmation (`[y/N]`) is required before modifying unless `-y` is provided.
- **Live Track Logging**: Clearly prints each affected track with position number, title, artist, album, and Spotify URI (`-v`) before prompting for confirmation.

---

### 12. Export Backups to File

Export saved backups (from either JSON or SQLite storage) to **CSV**, **Excel (`.xlsx`)**, **Markdown table (`.md`)**, or **JSON (`.json`)**:

```bash
# Export a specific backup (format auto-detected from --output extension)
python -m spotify_tools export --backup <backup_id|filename|path> -o playlist.csv
python -m spotify_tools export --backup <backup_id|filename|path> -o playlist.xlsx
python -m spotify_tools export --backup <backup_id|filename|path> -o playlist.md
python -m spotify_tools export --backup <backup_id|filename|path> -o playlist.json

# Export the latest backup for a playlist (defaults to data/exports/<name>_<timestamp>.<ext>)
python -m spotify_tools export --playlist <id|url|name> --format csv
python -m spotify_tools export --playlist <id|url|name> --format excel -o exports/
python -m spotify_tools export --playlist <id|url|name> --format markdown -o -

# Export all historical snapshots for a playlist into a directory
python -m spotify_tools export --playlist <id|url|name> --all-snapshots -f csv -o exports/

# Export Liked Songs backup
python -m spotify_tools export --liked --format md -o liked_songs.md

# Export the latest backup of every playlist to a directory or a multi-sheet Excel workbook
python -m spotify_tools export --all --format csv -o exports/
python -m spotify_tools export --all -o library_backups.xlsx
python -m spotify_tools export --all -o library_backups.json

# Aliases: 'export-backup' and 'export-backups' work identically
python -m spotify_tools export-backups --all --format md -o exports/
```

- **Zero External Dependencies**: Generates CSV, Markdown tables, JSON, and valid multi-sheet `.xlsx` Excel workbooks using Python's standard library.
- **Auto-Format Detection**: Infers format from `--output` extension (`.csv`, `.xlsx`, `.md`/`.markdown`, `.json`), or accepts `-f` / `--format` (`csv`, `xlsx`/`excel`, `md`/`markdown`, `json`).
- **Offline-First Resolution**: Resolves `--backup`, `--playlist`, `--liked`, and `--all` directly from your local backup store without requiring Spotify API access when backups exist locally.

---

## Implementation Checklist

### Core Features

- [x] Spotify OAuth 2.0 authorization with automatic token refresh (`auth.py`)
- [x] Paginated playlist listing (`playlists` command)
- [x] Full snapshot backup of playlist metadata and tracks to JSON (`backup` command)
- [x] API rate-limit exponential backoff retry handler (`429` retry handling)
- [x] Batch playlist modification handling (100 tracks per API chunk)
- [x] Backup listing with optional playlist filtering (`backups` command)
- [x] Playlist restoration to a new playlist (`restore --mode create`)
- [x] Playlist restoration replacing existing playlist tracks (`restore --mode replace`)
- [x] Safeguard prompt when replacing tracks on mismatched target playlists
- [x] Bulk backup command (backup all user playlists at once)
- [x] Delete saved backup(s) command (`delete` / `rm` / `remove`)
- [x] Backup "Liked Songs" / saved library tracks (`backup-liked` / `backup --liked`)
- [ ] Backup diff tool (compare snapshots to view added / removed tracks over time)
- [x] Playlist deduplication and cleanup tool (find and remove duplicate tracks)
- [x] Sync playlist tracks to Liked Songs library (`sync-liked` / `like-playlist` / `like-all`)
- [x] Scan and move unavailable tracks to graveyard playlist (`unavailable` / `move-unavailable` / `graveyard`)
- [ ] Incremental synchronization (sync tracks without wiping the destination playlist)

### Storage & Export

- [x] JSON file-based backup storage (`JsonBackupStore`)
- [x] Abstract storage interface (`BackupStore` protocol) for backend extensibility
- [x] SQLite database storage backend (`SqliteBackupStore`)
- [x] Export backups to CSV, Excel, or Markdown table
- [ ] Import playlists from external file formats (CSV, M3U, plain text track lists)

### CLI & Usability

- [x] Subcommand-based CLI interface (`spotify_tools`)
- [ ] Interactive terminal selection (FZF or arrow-key picker for playlists and backups)
- [ ] Progress indicators / progress bar (`rich` or `tqdm`) for large playlists
- [ ] Dry-run option (`--dry-run`) for restore operations
- [ ] Automated / scheduled periodic backups (cron or background task integration)

### Documentation & Packaging

- [ ] Step-by-step Spotify Developer Dashboard setup guide (Client ID, Secret, Redirect URI)
- [ ] Configuration guide for `.env` file
- [ ] Project packaging (`pyproject.toml` or `setup.py`) for `pip install -e .`
- [ ] Test suite with unit and integration tests (`pytest`)
- [ ] Final comprehensive README with architecture overview and troubleshooting guide

