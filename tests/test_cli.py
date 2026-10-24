from __future__ import annotations

import io
import unittest
from unittest.mock import MagicMock, patch

from spotify_tools.cli import main
from spotify_tools.models import PlaylistBackup, PlaylistInfo, TrackItem


class TestCLI(unittest.TestCase):
    @patch("spotify_tools.cli.get_spotify_client")
    def test_playlists_command(self, mock_get_client):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": [
                {
                    "id": "pl1",
                    "name": "My Public List",
                    "public": True,
                    "tracks": {"total": 10},
                },
                {
                    "id": "pl2",
                    "name": "My Private List",
                    "public": False,
                    "tracks": {"total": 3},
                },
            ],
            "next": None,
        }

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["playlists"])

        self.assertEqual(code, 0)
        output = stdout_buf.getvalue()
        self.assertIn("ID", output)
        self.assertIn("VISIBILITY", output)
        self.assertIn("public", output)
        self.assertIn("private", output)
        self.assertIn("My Public List", output)
        self.assertIn("My Private List", output)

    @patch("spotify_tools.cli.get_spotify_client")
    def test_playlists_filter_public_and_private(self, mock_get_client):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": [
                {
                    "id": "pl1",
                    "name": "My Public List",
                    "public": True,
                    "tracks": {"total": 10},
                },
                {
                    "id": "pl2",
                    "name": "My Private List",
                    "public": False,
                    "tracks": {"total": 3},
                },
            ],
            "next": None,
        }

        # Test --public
        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["playlists", "--public"])
        self.assertEqual(code, 0)
        out = stdout_buf.getvalue()
        self.assertIn("My Public List", out)
        self.assertNotIn("My Private List", out)

        # Test --private
        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["playlists", "--private"])
        self.assertEqual(code, 0)
        out = stdout_buf.getvalue()
        self.assertNotIn("My Public List", out)
        self.assertIn("My Private List", out)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_backup_single_playlist(self, mock_get_client, mock_get_store):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.playlist.return_value = {
            "id": "1111111111111111111111",
            "name": "Single List",
            "description": "",
            "public": True,
            "collaborative": False,
            "owner": {"id": "user1"},
            "snapshot_id": "snap",
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_store = MagicMock()
        mock_get_store.return_value = mock_store
        mock_store.save.return_value = MagicMock(
            backup_id="bk-single",
            track_count=0,
            path="data/backups/1111111111111111111111/timestamp.json",
        )

        stdout_buf = io.StringIO()
        with patch("sys.stdout", stdout_buf):
            code = main(["backup", "--playlist", "1111111111111111111111"])

        self.assertEqual(code, 0)
        output = stdout_buf.getvalue()
        self.assertIn("Saved backup bk-single", output)
        self.assertIn("Single List", output)

    def test_backup_requires_playlist_or_all(self):
        stderr_buf = io.StringIO()
        with patch("sys.stderr", stderr_buf):
            with self.assertRaises(SystemExit) as cm:
                main(["backup"])
            self.assertNotEqual(cm.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
