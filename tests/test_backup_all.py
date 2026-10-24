from __future__ import annotations

import io
import sys
import unittest
from unittest.mock import MagicMock, patch

from spotify_tools.cli import main
from spotify_tools.models import PlaylistBackup, PlaylistInfo, TrackItem
from spotify_tools.spotify import build_backup


class TestBuildBackup(unittest.TestCase):
    def test_build_backup_with_dict(self):
        mock_sp = MagicMock()
        mock_sp._get_id.return_value = "pl123"
        mock_sp._get.return_value = {
            "items": [
                {
                    "added_at": "2026-10-20T00:00:00Z",
                    "track": {
                        "id": "t1",
                        "name": "Track One",
                        "uri": "spotify:track:t1",
                        "album": {"name": "Album One"},
                        "artists": [{"name": "Artist One"}],
                    },
                }
            ],
            "next": None,
        }

        pl_dict = {
            "id": "pl123",
            "name": "My List",
            "description": "Desc",
            "public": True,
            "collaborative": False,
            "owner": {"id": "user1"},
            "snapshot_id": "snap123",
        }

        backup = build_backup(mock_sp, pl_dict)
        self.assertEqual(backup.playlist.id, "pl123")
        self.assertEqual(backup.playlist.name, "My List")
        self.assertEqual(len(backup.tracks), 1)
        self.assertEqual(backup.tracks[0].name, "Track One")
        self.assertEqual(backup.tracks[0].uri, "spotify:track:t1")
        # Ensure resolve_playlist / sp.playlist was NOT called since dict was provided directly
        mock_sp.playlist.assert_not_called()

    def test_build_backup_with_ref_str(self):
        mock_sp = MagicMock()
        mock_sp._get_id.return_value = "1111111111111111111111"
        mock_sp.playlist.return_value = {
            "id": "1111111111111111111111",
            "name": "Ref List",
            "description": "",
            "public": False,
            "collaborative": False,
            "owner": {"id": "user1"},
            "snapshot_id": "s1",
        }
        mock_sp._get.return_value = {"items": [], "next": None}

        backup = build_backup(mock_sp, "1111111111111111111111")
        self.assertEqual(backup.playlist.id, "1111111111111111111111")
        self.assertEqual(backup.playlist.name, "Ref List")
        mock_sp.playlist.assert_called_once()


class TestBulkBackupCLI(unittest.TestCase):
    def setUp(self):
        self.playlists_mock = [
            {
                "id": "pl1",
                "name": "Favorites",
                "description": "My favorites",
                "public": True,
                "collaborative": False,
                "owner": {"id": "test_user"},
                "snapshot_id": "snap1",
                "tracks": {"total": 2},
            },
            {
                "id": "pl2",
                "name": "Rock",
                "description": "Rock list",
                "public": False,
                "collaborative": False,
                "owner": {"id": "other_user"},
                "snapshot_id": "snap2",
                "tracks": {"total": 5},
            },
            {
                "id": "pl3",
                "name": "Empty List",
                "description": "",
                "public": True,
                "collaborative": False,
                "owner": {"id": "test_user"},
                "snapshot_id": "snap3",
                "tracks": {"total": 0},
            },
        ]

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_all_subcommand_success(self, mock_get_client, mock_get_store):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": self.playlists_mock,
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_store = MagicMock()
        mock_get_store.return_value = mock_store
        mock_store.save.side_effect = lambda b: MagicMock(
            backup_id="test-bk-id", track_count=len(b.tracks), path="/path/to/backup.json"
        )

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup-all"])

        self.assertEqual(code, 0)
        output = stdout_buf.getvalue()
        self.assertIn("Found 3 playlists to back up.", output)
        self.assertIn("Bulk backup complete: 3 succeeded, 0 failed.", output)
        self.assertEqual(mock_store.save.call_count, 3)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_all_alias(self, mock_get_client, mock_get_store):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": [self.playlists_mock[0]],
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_store = MagicMock()
        mock_get_store.return_value = mock_store
        mock_store.save.return_value = MagicMock(backup_id="bk1", track_count=0, path=None)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backupall"])

        self.assertEqual(code, 0)
        self.assertEqual(mock_store.save.call_count, 1)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_flag_all(self, mock_get_client, mock_get_store):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": [self.playlists_mock[0]],
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_store = MagicMock()
        mock_get_store.return_value = mock_store
        mock_store.save.return_value = MagicMock(backup_id="bk1", track_count=0, path=None)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup", "--all"])

        self.assertEqual(code, 0)
        self.assertEqual(mock_store.save.call_count, 1)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_all_owned_only(self, mock_get_client, mock_get_store):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user.return_value = {"id": "test_user"}
        mock_sp.current_user_playlists.return_value = {
            "items": self.playlists_mock,
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_store = MagicMock()
        mock_get_store.return_value = mock_store
        mock_store.save.return_value = MagicMock(backup_id="bk1", track_count=0, path=None)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup-all", "--owned-only"])

        self.assertEqual(code, 0)
        output = stdout_buf.getvalue()
        # self.playlists_mock has 2 playlists owned by "test_user" (pl1 and pl3)
        self.assertIn("Found 2 playlists (owned only) to back up.", output)
        self.assertEqual(mock_store.save.call_count, 2)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_all_skip_empty(self, mock_get_client, mock_get_store):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": self.playlists_mock,
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_store = MagicMock()
        mock_get_store.return_value = mock_store
        mock_store.save.return_value = MagicMock(backup_id="bk1", track_count=0, path=None)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup-all", "--skip-empty"])

        self.assertEqual(code, 0)
        output = stdout_buf.getvalue()
        # pl1 (2 tracks) and pl2 (5 tracks) are non-empty, pl3 (0 tracks) skipped
        self.assertIn("Found 2 playlists to back up.", output)
        self.assertEqual(mock_store.save.call_count, 2)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_all_handles_partial_failure(self, mock_get_client, mock_get_store):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": [self.playlists_mock[0], self.playlists_mock[1]],
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x

        # First playlist fails during items fetch, second succeeds
        def mock_get(endpoint, **kwargs):
            if "pl1" in endpoint:
                raise RuntimeError("Spotify API Error on pl1")
            return {"items": [], "next": None}

        mock_sp._get.side_effect = mock_get

        mock_store = MagicMock()
        mock_get_store.return_value = mock_store
        mock_store.save.return_value = MagicMock(backup_id="bk2", track_count=0, path=None)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup-all"])

        self.assertEqual(code, 1)
        output = stdout_buf.getvalue()
        self.assertIn("Bulk backup complete: 1 succeeded, 1 failed.", output)
        self.assertIn("Failed playlists:", output)
        self.assertIn("Favorites: Spotify API Error on pl1", output)
        self.assertEqual(mock_store.save.call_count, 1)

    @patch("time.sleep")
    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_all_delay(self, mock_get_client, mock_get_store, mock_sleep):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": [self.playlists_mock[0], self.playlists_mock[1]],
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_store = MagicMock()
        mock_get_store.return_value = mock_store
        mock_store.save.return_value = MagicMock(backup_id="bk", track_count=0, path=None)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup-all", "--delay", "1.5"])

        self.assertEqual(code, 0)
        # Delay should be called between items (1 time for 2 items)
        mock_sleep.assert_called_once_with(1.5)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_all_public_only(self, mock_get_client, mock_get_store):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": self.playlists_mock,
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_store = MagicMock()
        mock_get_store.return_value = mock_store
        mock_store.save.return_value = MagicMock(backup_id="bk1", track_count=0, path=None)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup-all", "--public-only"])

        self.assertEqual(code, 0)
        output = stdout_buf.getvalue()
        self.assertIn("Found 2 playlists (public only) to back up.", output)
        self.assertEqual(mock_store.save.call_count, 2)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_all_public_alias_flag(self, mock_get_client, mock_get_store):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": self.playlists_mock,
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_store = MagicMock()
        mock_get_store.return_value = mock_store
        mock_store.save.return_value = MagicMock(backup_id="bk1", track_count=0, path=None)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup-all", "--public"])

        self.assertEqual(code, 0)
        output = stdout_buf.getvalue()
        self.assertIn("Found 2 playlists (public only) to back up.", output)
        self.assertEqual(mock_store.save.call_count, 2)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_all_private_only(self, mock_get_client, mock_get_store):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": self.playlists_mock,
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_store = MagicMock()
        mock_get_store.return_value = mock_store
        mock_store.save.return_value = MagicMock(backup_id="bk1", track_count=0, path=None)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup-all", "--private-only"])

        self.assertEqual(code, 0)
        output = stdout_buf.getvalue()
        self.assertIn("Found 1 playlist (private only) to back up.", output)
        self.assertEqual(mock_store.save.call_count, 1)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_flag_all_public(self, mock_get_client, mock_get_store):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": self.playlists_mock,
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_store = MagicMock()
        mock_get_store.return_value = mock_store
        mock_store.save.return_value = MagicMock(backup_id="bk1", track_count=0, path=None)

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup", "--all", "--public"])

        self.assertEqual(code, 0)
        output = stdout_buf.getvalue()
        self.assertIn("Found 2 playlists (public only) to back up.", output)
        self.assertEqual(mock_store.save.call_count, 2)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_all_no_playlists(self, mock_get_client, mock_get_store):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {"items": [], "next": None}

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup-all"])

        self.assertEqual(code, 0)
        self.assertIn("No playlists found.", stdout_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
