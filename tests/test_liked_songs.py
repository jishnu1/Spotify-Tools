from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from spotipy.exceptions import SpotifyException

from spotify_tools.cli import main
from spotify_tools.models import PlaylistBackup, PlaylistInfo, TrackItem
from spotify_tools.spotify import (
    LIKED_SONGS_ID,
    LIKED_SONGS_NAME,
    build_backup,
    build_liked_backup,
    fetch_liked_tracks,
    is_liked_songs_ref,
    resolve_playlist,
)
from spotify_tools.storage.json_store import JsonBackupStore
from spotify_tools.storage.sqlite_store import SqliteBackupStore


class TestLikedSongsDetection(unittest.TestCase):
    def test_is_liked_songs_ref(self):
        valid_refs = [
            "liked",
            "Liked",
            "LIKED",
            "liked-songs",
            "Liked-Songs",
            "liked_songs",
            "liked songs",
            "Liked Songs",
            "collection",
            "saved",
            "saved-tracks",
            "spotify:collection:tracks",
            "spotify:user:alice:collection",
            "https://open.spotify.com/collection/tracks",
            "https://open.spotify.com/collection",
        ]
        for ref in valid_refs:
            with self.subTest(ref=ref):
                self.assertTrue(is_liked_songs_ref(ref))

    def test_is_not_liked_songs_ref(self):
        invalid_refs = [
            "37i9dQZF1DXcBWIGoYBM5M",
            "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M",
            "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M",
            "My Liked List",
            "Something Else",
            "",
            None,
        ]
        for ref in invalid_refs:
            with self.subTest(ref=ref):
                self.assertFalse(is_liked_songs_ref(ref))

    def test_resolve_playlist_for_liked_songs(self):
        mock_sp = MagicMock()
        resolved = resolve_playlist(mock_sp, "liked")
        self.assertEqual(resolved["id"], LIKED_SONGS_ID)
        self.assertEqual(resolved["name"], LIKED_SONGS_NAME)
        self.assertFalse(resolved["public"])
        mock_sp.playlist.assert_not_called()


class TestLikedSongsFetchingAndBuilding(unittest.TestCase):
    def test_fetch_liked_tracks_pagination(self):
        mock_sp = MagicMock()
        page1 = {
            "items": [
                {
                    "added_at": "2026-01-01T00:00:00Z",
                    "track": {
                        "id": "t1",
                        "name": "Track 1",
                        "uri": "spotify:track:t1",
                        "artists": [{"name": "Artist 1"}],
                        "album": {"name": "Album 1"},
                        "is_local": False,
                    },
                }
            ],
            "next": "https://api.spotify.com/v1/me/tracks?offset=50&limit=50",
        }
        page2 = {
            "items": [
                {
                    "added_at": "2026-01-02T00:00:00Z",
                    "track": {
                        "id": "t2",
                        "name": "Track 2",
                        "uri": "spotify:track:t2",
                        "artists": [{"name": "Artist 2"}],
                        "album": {"name": "Album 2"},
                        "is_local": False,
                    },
                }
            ],
            "next": None,
        }

        mock_sp.current_user_saved_tracks.side_effect = [page1, page2]

        items = fetch_liked_tracks(mock_sp)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["track"]["name"], "Track 1")
        self.assertEqual(items[1]["track"]["name"], "Track 2")
        self.assertEqual(mock_sp.current_user_saved_tracks.call_count, 2)

    def test_fetch_liked_tracks_empty(self):
        mock_sp = MagicMock()
        mock_sp.current_user_saved_tracks.return_value = {"items": [], "next": None}

        items = fetch_liked_tracks(mock_sp)
        self.assertEqual(items, [])

    def test_fetch_liked_tracks_with_rate_limit_retry(self):
        mock_sp = MagicMock()
        exc_429 = SpotifyException(
            http_status=429,
            code=-1,
            msg="Rate limit exceeded",
            headers={"Retry-After": "0"},
        )
        success_page = {
            "items": [
                {
                    "added_at": "2026-01-01T00:00:00Z",
                    "track": {
                        "id": "t1",
                        "name": "Track 1",
                        "uri": "spotify:track:t1",
                        "artists": [{"name": "Artist 1"}],
                        "album": {"name": "Album 1"},
                        "is_local": False,
                    },
                }
            ],
            "next": None,
        }
        mock_sp.current_user_saved_tracks.side_effect = [exc_429, success_page]

        with patch("time.sleep"):
            items = fetch_liked_tracks(mock_sp)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["track"]["name"], "Track 1")

    def test_build_liked_backup(self):
        mock_sp = MagicMock()
        mock_sp.current_user.return_value = {"id": "test_user_id"}
        mock_sp.current_user_saved_tracks.return_value = {
            "items": [
                {
                    "added_at": "2026-01-01T00:00:00Z",
                    "track": {
                        "id": "t1",
                        "name": "Track 1",
                        "uri": "spotify:track:t1",
                        "artists": [{"name": "Artist 1"}, {"name": "Artist 2"}],
                        "album": {"name": "Album 1"},
                        "is_local": False,
                    },
                },
                {
                    "added_at": "2026-01-02T00:00:00Z",
                    "track": {
                        "id": None,
                        "name": "Local Song",
                        "uri": "spotify:local:something",
                        "artists": [{"name": "Local Artist"}],
                        "album": {"name": "Local Album"},
                        "is_local": True,
                    },
                },
            ],
            "next": None,
        }

        backup = build_liked_backup(mock_sp)
        self.assertEqual(backup.playlist.id, LIKED_SONGS_ID)
        self.assertEqual(backup.playlist.name, LIKED_SONGS_NAME)
        self.assertFalse(backup.playlist.public)
        self.assertEqual(backup.playlist.owner_id, "test_user_id")
        self.assertEqual(len(backup.tracks), 2)
        self.assertEqual(backup.tracks[0].position, 0)
        self.assertEqual(backup.tracks[0].artists, ["Artist 1", "Artist 2"])
        self.assertEqual(backup.tracks[1].position, 1)
        self.assertTrue(backup.tracks[1].is_local)
        self.assertIsNone(backup.tracks[1].uri)
        self.assertEqual(backup.restorable_uris(), ["spotify:track:t1"])
        self.assertEqual(backup.skipped_count(), 1)

    def test_build_backup_with_liked_strings_and_dict(self):
        mock_sp = MagicMock()
        mock_sp.current_user.return_value = {"id": "test_user_id"}
        mock_sp.current_user_saved_tracks.return_value = {
            "items": [],
            "next": None,
        }

        # string "liked"
        bk1 = build_backup(mock_sp, "liked")
        self.assertEqual(bk1.playlist.id, LIKED_SONGS_ID)

        # string "Liked Songs"
        bk2 = build_backup(mock_sp, "Liked Songs")
        self.assertEqual(bk2.playlist.id, LIKED_SONGS_ID)

        # dict with id="liked"
        bk3 = build_backup(mock_sp, {"id": "liked", "name": "Liked Songs"})
        self.assertEqual(bk3.playlist.id, LIKED_SONGS_ID)


class TestLikedSongsCLI(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.root = Path(self.temp_dir)
        self.store = JsonBackupStore(self.root)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_backup_liked_subcommand(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user.return_value = {"id": "user123"}
        mock_sp.current_user_saved_tracks.return_value = {
            "items": [
                {
                    "added_at": "2026-03-01T00:00:00Z",
                    "track": {
                        "id": "trk1",
                        "name": "Saved Song",
                        "uri": "spotify:track:trk1",
                        "artists": [{"name": "Singer"}],
                        "album": {"name": "Record"},
                        "is_local": False,
                    },
                }
            ],
            "next": None,
        }

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup-liked"])

        self.assertEqual(code, 0)
        output = stdout_buf.getvalue()
        self.assertIn("Backing up 'Liked Songs'", output)
        self.assertIn("Playlist: Liked Songs (liked) [private]", output)
        self.assertIn("Tracks: 1", output)

        metas = self.store.list("liked")
        self.assertEqual(len(metas), 1)
        self.assertEqual(metas[0].playlist_name, "Liked Songs")
        self.assertEqual(metas[0].track_count, 1)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_backup_liked_flag(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user.return_value = {"id": "user123"}
        mock_sp.current_user_saved_tracks.return_value = {
            "items": [],
            "next": None,
        }

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup", "--liked"])

        self.assertEqual(code, 0)
        self.assertIn("Backing up 'Liked Songs'", stdout_buf.getvalue())
        self.assertEqual(len(self.store.list("liked")), 1)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_backup_playlist_liked_flag(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user.return_value = {"id": "user123"}
        mock_sp.current_user_saved_tracks.return_value = {
            "items": [],
            "next": None,
        }

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup", "--playlist", "liked"])

        self.assertEqual(code, 0)
        self.assertIn("Backing up 'Liked Songs'", stdout_buf.getvalue())
        self.assertEqual(len(self.store.list("liked")), 1)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_backup_all_include_liked(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user.return_value = {"id": "user123"}
        mock_sp.current_user_playlists.return_value = {
            "items": [
                {
                    "id": "pl1",
                    "name": "Playlist 1",
                    "description": "",
                    "public": True,
                    "collaborative": False,
                    "owner": {"id": "user123"},
                    "snapshot_id": "s1",
                    "tracks": {"total": 1},
                }
            ],
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}
        mock_sp.current_user_saved_tracks.return_value = {
            "items": [
                {
                    "added_at": "2026-01-01T00:00:00Z",
                    "track": {
                        "id": "t1",
                        "name": "Saved 1",
                        "uri": "spotify:track:t1",
                        "artists": [{"name": "A1"}],
                        "album": {"name": "Alb1"},
                        "is_local": False,
                    },
                }
            ],
            "next": None,
        }

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup-all", "--include-liked"])

        self.assertEqual(code, 0)
        output = stdout_buf.getvalue()
        self.assertIn("plus Liked Songs", output)
        self.assertIn('Backing up "Playlist 1"', output)
        self.assertIn('Backing up "Liked Songs"', output)
        self.assertIn("Bulk backup complete: 2 succeeded, 0 failed.", output)

        all_backups = self.store.list()
        self.assertEqual(len(all_backups), 2)
        liked_backups = self.store.list("liked")
        self.assertEqual(len(liked_backups), 1)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_backups_filter_liked(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        liked_bk = PlaylistBackup(
            backup_id="bk-liked-1",
            backed_up_at="2026-10-25T10:00:00Z",
            playlist=PlaylistInfo(
                id=LIKED_SONGS_ID,
                name=LIKED_SONGS_NAME,
                description="",
                public=False,
                collaborative=False,
                snapshot_id="",
                owner_id="u1",
            ),
            tracks=[],
        )
        other_bk = PlaylistBackup(
            backup_id="bk-other-1",
            backed_up_at="2026-10-25T11:00:00Z",
            playlist=PlaylistInfo(
                id="other_pl_id",
                name="Other List",
                description="",
                public=True,
                collaborative=False,
                snapshot_id="s1",
                owner_id="u1",
            ),
            tracks=[],
        )
        self.store.save(liked_bk)
        self.store.save(other_bk)

        # Test backups --liked
        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backups", "--liked"])
        self.assertEqual(code, 0)
        out = stdout_buf.getvalue()
        self.assertIn("Liked Songs", out)
        self.assertNotIn("Other List", out)

        # Test backups --playlist liked
        stdout_buf2 = io.StringIO()
        with patch("sys.stdout", stdout_buf2):
            code = main(["backups", "--playlist", "liked"])
        self.assertEqual(code, 0)
        out2 = stdout_buf2.getvalue()
        self.assertIn("Liked Songs", out2)
        self.assertNotIn("Other List", out2)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_backup_all_include_liked_when_playlists_empty(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user.return_value = {"id": "user123"}
        mock_sp.current_user_playlists.return_value = {"items": [], "next": None}
        mock_sp.current_user_saved_tracks.return_value = {
            "items": [
                {
                    "added_at": "2026-01-01T00:00:00Z",
                    "track": {
                        "id": "t1",
                        "name": "Saved 1",
                        "uri": "spotify:track:t1",
                        "artists": [{"name": "A1"}],
                        "album": {"name": "Alb1"},
                        "is_local": False,
                    },
                }
            ],
            "next": None,
        }

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup", "--all", "--include-liked"])

        self.assertEqual(code, 0)
        output = stdout_buf.getvalue()
        self.assertIn("Found 0 playlists (plus Liked Songs) to back up.", output)
        self.assertIn('Backing up "Liked Songs"', output)
        self.assertIn("Bulk backup complete: 1 succeeded, 0 failed.", output)
        self.assertEqual(len(self.store.list("liked")), 1)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_backup_liked_songs_alias_flag(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user.return_value = {"id": "user123"}
        mock_sp.current_user_saved_tracks.return_value = {"items": [], "next": None}

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup", "--liked-songs"])

        self.assertEqual(code, 0)
        self.assertIn("Backing up 'Liked Songs'", stdout_buf.getvalue())
        self.assertEqual(len(self.store.list("liked")), 1)

    @patch("spotify_tools.cli.get_store")
    def test_cli_delete_liked_prompt_cancel_and_confirm(self, mock_get_store):
        mock_get_store.return_value = self.store
        liked_bk = PlaylistBackup(
            backup_id="bk-liked-prompt",
            backed_up_at="2026-10-25T10:00:00Z",
            playlist=PlaylistInfo(
                id=LIKED_SONGS_ID,
                name=LIKED_SONGS_NAME,
                description="",
                public=False,
                collaborative=False,
                snapshot_id="",
                owner_id="u1",
            ),
            tracks=[],
        )
        self.store.save(liked_bk)

        # Cancel deletion
        stdout_buf_cancel = io.StringIO()
        with patch("sys.stdout", stdout_buf_cancel), patch("builtins.input", return_value="n"):
            code = main(["delete", "--liked"])
        self.assertEqual(code, 0)
        self.assertIn("Deletion cancelled", stdout_buf_cancel.getvalue())
        self.assertEqual(len(self.store.list("liked")), 1)

        # Confirm deletion
        stdout_buf_confirm = io.StringIO()
        with patch("sys.stdout", stdout_buf_confirm), patch("builtins.input", return_value="y"):
            code = main(["delete", "--liked"])
        self.assertEqual(code, 0)
        self.assertIn("Deleted 1 backup(s) for playlist \"Liked Songs\" (liked).", stdout_buf_confirm.getvalue())
        self.assertEqual(len(self.store.list("liked")), 0)

    @patch("spotify_tools.cli.get_store")
    def test_cli_delete_liked_when_empty(self, mock_get_store):
        mock_get_store.return_value = self.store
        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["delete", "--liked", "-y"])
        self.assertEqual(code, 0)
        self.assertIn("No backups found for 'Liked Songs'.", stdout_buf.getvalue())

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_restore_liked_replace_mode_into_target_playlist(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.playlist.return_value = {
            "id": "1111111111111111111111",
            "name": "Target List",
            "public": True,
            "collaborative": False,
            "owner": {"id": "user1"},
            "snapshot_id": "snap_target",
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp.current_user_playlists.return_value = {"items": [], "next": None}

        liked_bk = PlaylistBackup(
            backup_id="bk-liked-replace-target",
            backed_up_at="2026-10-25T10:00:00Z",
            playlist=PlaylistInfo(
                id=LIKED_SONGS_ID,
                name=LIKED_SONGS_NAME,
                description="",
                public=False,
                collaborative=False,
                snapshot_id="",
                owner_id="u1",
            ),
            tracks=[
                TrackItem(
                    position=0,
                    uri="spotify:track:t1",
                    id="t1",
                    name="Track 1",
                    artists=["Artist 1"],
                    album="Album 1",
                    added_at="2026-01-01T00:00:00Z",
                    is_local=False,
                )
            ],
        )
        self.store.save(liked_bk)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf), patch("builtins.input", return_value="y"):
            code = main([
                "restore",
                "--backup",
                "bk-liked-replace-target",
                "--mode",
                "replace",
                "--playlist",
                "1111111111111111111111",
            ])

        self.assertEqual(code, 0)
        out = stdout_buf.getvalue()
        self.assertIn("Replaced tracks on Target List (1111111111111111111111)", out)
        self.assertIn("Restored 1 tracks", out)
        mock_sp._put.assert_called_once_with("playlists/1111111111111111111111/items", payload={"uris": ["spotify:track:t1"]})

    @patch("spotify_tools.cli.get_store")
    def test_cli_delete_liked_with_yes(self, mock_get_store):
        mock_get_store.return_value = self.store
        liked_bk = PlaylistBackup(
            backup_id="bk-liked-del",
            backed_up_at="2026-10-25T10:00:00Z",
            playlist=PlaylistInfo(
                id=LIKED_SONGS_ID,
                name=LIKED_SONGS_NAME,
                description="",
                public=False,
                collaborative=False,
                snapshot_id="",
                owner_id="u1",
            ),
            tracks=[],
        )
        self.store.save(liked_bk)
        self.assertEqual(len(self.store.list("liked")), 1)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["delete", "--liked", "-y"])
        self.assertEqual(code, 0)
        self.assertIn("Deleted 1 backup(s) for playlist \"Liked Songs\" (liked).", stdout_buf.getvalue())
        self.assertEqual(len(self.store.list("liked")), 0)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_restore_liked_create_mode(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {"items": [], "next": None}
        mock_sp._post.return_value = {"id": "new_restored_pl_id", "name": "Liked Songs"}
        mock_sp._get_id.side_effect = lambda _, x: x

        liked_bk = PlaylistBackup(
            backup_id="bk-liked-restore",
            backed_up_at="2026-10-25T10:00:00Z",
            playlist=PlaylistInfo(
                id=LIKED_SONGS_ID,
                name=LIKED_SONGS_NAME,
                description="Saved library tracks",
                public=False,
                collaborative=False,
                snapshot_id="",
                owner_id="u1",
            ),
            tracks=[
                TrackItem(
                    position=0,
                    uri="spotify:track:t1",
                    id="t1",
                    name="Track 1",
                    artists=["Artist 1"],
                    album="Album 1",
                    added_at="2026-01-01T00:00:00Z",
                    is_local=False,
                )
            ],
        )
        self.store.save(liked_bk)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["restore", "--backup", "bk-liked-restore", "--mode", "create"])

        self.assertEqual(code, 0)
        out = stdout_buf.getvalue()
        self.assertIn("Created playlist Liked Songs (new_restored_pl_id)", out)
        self.assertIn("Restored 1 tracks", out)

    @patch("spotify_tools.cli.get_store")
    def test_cli_restore_liked_replace_mode_error_without_target(self, mock_get_store):
        mock_get_store.return_value = self.store
        liked_bk = PlaylistBackup(
            backup_id="bk-liked-replace",
            backed_up_at="2026-10-25T10:00:00Z",
            playlist=PlaylistInfo(
                id=LIKED_SONGS_ID,
                name=LIKED_SONGS_NAME,
                description="",
                public=False,
                collaborative=False,
                snapshot_id="",
                owner_id="u1",
            ),
            tracks=[],
        )
        self.store.save(liked_bk)

        stderr_buf = io.StringIO()
        with patch("sys.stderr", stderr_buf):
            code = main(["restore", "--backup", "bk-liked-replace", "--mode", "replace"])

        self.assertEqual(code, 1)
        self.assertIn("Cannot replace tracks on 'Liked Songs' directly", stderr_buf.getvalue())


class TestLikedSongsStorageBackends(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.json_store = JsonBackupStore(Path(self.temp_dir) / "json")
        self.sqlite_store = SqliteBackupStore(Path(self.temp_dir) / "test.db")

        self.liked_backup = PlaylistBackup(
            backup_id="bk-liked-backend-test",
            backed_up_at="2026-10-30T15:00:00Z",
            playlist=PlaylistInfo(
                id=LIKED_SONGS_ID,
                name=LIKED_SONGS_NAME,
                description="Saved library tracks",
                public=False,
                collaborative=False,
                snapshot_id="",
                owner_id="test_user",
            ),
            tracks=[
                TrackItem(
                    position=0,
                    uri="spotify:track:t1",
                    id="t1",
                    name="Song 1",
                    artists=["Artist A"],
                    album="Album A",
                    added_at="2026-02-01T00:00:00Z",
                    is_local=False,
                ),
                TrackItem(
                    position=1,
                    uri=None,
                    id=None,
                    name="Local 2",
                    artists=["Artist B"],
                    album="Album B",
                    added_at="2026-02-02T00:00:00Z",
                    is_local=True,
                ),
            ],
        )

    def tearDown(self):
        self.sqlite_store.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_json_store_liked_backup(self):
        meta = self.json_store.save(self.liked_backup)
        self.assertEqual(meta.playlist_id, LIKED_SONGS_ID)
        self.assertEqual(meta.playlist_name, LIKED_SONGS_NAME)
        self.assertEqual(meta.track_count, 2)
        self.assertTrue(Path(meta.path).exists())
        self.assertEqual(Path(meta.path).parent.name, "liked")

        loaded = self.json_store.get(self.liked_backup.backup_id)
        self.assertEqual(loaded.playlist.name, LIKED_SONGS_NAME)
        self.assertEqual(len(loaded.tracks), 2)
        self.assertEqual(loaded.tracks[0].name, "Song 1")
        self.assertTrue(loaded.tracks[1].is_local)

        # list by "liked"
        metas = self.json_store.list("liked")
        self.assertEqual(len(metas), 1)

        # delete
        deleted = self.json_store.delete(self.liked_backup.backup_id)
        self.assertEqual(deleted.backup_id, self.liked_backup.backup_id)
        self.assertEqual(len(self.json_store.list("liked")), 0)

    def test_sqlite_store_liked_backup(self):
        meta = self.sqlite_store.save(self.liked_backup)
        self.assertEqual(meta.playlist_id, LIKED_SONGS_ID)
        self.assertEqual(meta.playlist_name, LIKED_SONGS_NAME)
        self.assertEqual(meta.track_count, 2)

        loaded = self.sqlite_store.get(self.liked_backup.backup_id)
        self.assertEqual(loaded.playlist.name, LIKED_SONGS_NAME)
        self.assertEqual(len(loaded.tracks), 2)
        self.assertEqual(loaded.tracks[0].name, "Song 1")
        self.assertTrue(loaded.tracks[1].is_local)

        # list by "liked"
        metas = self.sqlite_store.list("liked")
        self.assertEqual(len(metas), 1)

        # delete
        deleted = self.sqlite_store.delete(self.liked_backup.backup_id)
        self.assertEqual(deleted.backup_id, self.liked_backup.backup_id)
        self.assertEqual(len(self.sqlite_store.list("liked")), 0)


if __name__ == "__main__":
    unittest.main()
