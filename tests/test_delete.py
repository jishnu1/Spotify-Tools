from __future__ import annotations

import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from spotify_tools.cli import main
from spotify_tools.models import PlaylistBackup, PlaylistInfo, TrackItem
from spotify_tools.storage.json_store import JsonBackupStore


class TestDelete(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.root = Path(self.temp_dir)
        self.store = JsonBackupStore(self.root)

        self.backup1 = PlaylistBackup(
            backup_id="bk-11111111",
            backed_up_at="2026-10-20T03:00:00Z",
            playlist=PlaylistInfo(
                id="pl_one_1111111111111111",
                name="Playlist One",
                description="desc 1",
                public=True,
                collaborative=False,
                snapshot_id="snap1",
                owner_id="user1",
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

        self.backup2 = PlaylistBackup(
            backup_id="bk-22222222",
            backed_up_at="2026-10-20T04:00:00Z",
            playlist=PlaylistInfo(
                id="pl_one_1111111111111111",
                name="Playlist One",
                description="desc 1",
                public=True,
                collaborative=False,
                snapshot_id="snap1",
                owner_id="user1",
            ),
            tracks=[],
        )

        self.backup3 = PlaylistBackup(
            backup_id="bk-33333333",
            backed_up_at="2026-10-20T05:00:00Z",
            playlist=PlaylistInfo(
                id="pl_two_2222222222222222",
                name="Playlist Two",
                description="desc 2",
                public=False,
                collaborative=False,
                snapshot_id="snap2",
                owner_id="user1",
            ),
            tracks=[],
        )

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_json_store_delete_single(self):
        meta1 = self.store.save(self.backup1)
        meta2 = self.store.save(self.backup2)

        self.assertTrue(Path(meta1.path).exists())
        self.assertTrue(Path(meta2.path).exists())

        # Delete backup1 by ID
        deleted = self.store.delete("bk-11111111")
        self.assertEqual(deleted.backup_id, "bk-11111111")
        self.assertFalse(Path(meta1.path).exists())
        self.assertTrue(Path(meta2.path).exists())

        # Parent directory still exists because backup2 remains
        self.assertTrue(Path(meta1.path).parent.exists())

        # Delete backup2 by path
        deleted2 = self.store.delete(meta2.path)
        self.assertEqual(deleted2.backup_id, "bk-22222222")
        self.assertFalse(Path(meta2.path).exists())

        # Parent directory cleaned up now that it's empty
        self.assertFalse(Path(meta1.path).parent.exists())

    def test_json_store_delete_not_found(self):
        with self.assertRaises(FileNotFoundError):
            self.store.delete("non_existent_id")

    def test_json_store_delete_all_for_playlist(self):
        self.store.save(self.backup1)
        self.store.save(self.backup2)
        meta3 = self.store.save(self.backup3)

        deleted = self.store.delete_all(playlist_id="pl_one_1111111111111111")
        self.assertEqual(len(deleted), 2)
        self.assertEqual(len(self.store.list()), 1)
        self.assertTrue(Path(meta3.path).exists())

    def test_json_store_delete_all_total(self):
        self.store.save(self.backup1)
        self.store.save(self.backup3)

        deleted = self.store.delete_all()
        self.assertEqual(len(deleted), 2)
        self.assertEqual(len(self.store.list()), 0)

    @patch("spotify_tools.cli.get_store")
    def test_cli_delete_backup_with_yes(self, mock_get_store):
        mock_get_store.return_value = self.store
        self.store.save(self.backup1)

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["delete", "--backup", "bk-11111111", "-y"])

        self.assertEqual(code, 0)
        self.assertIn("Deleted backup bk-11111111", buf.getvalue())
        self.assertEqual(len(self.store.list()), 0)

    @patch("spotify_tools.cli.get_store")
    def test_cli_delete_backup_prompt_cancel(self, mock_get_store):
        mock_get_store.return_value = self.store
        self.store.save(self.backup1)

        buf = io.StringIO()
        with patch("sys.stdout", buf), patch("builtins.input", return_value="n"):
            code = main(["delete", "--backup", "bk-11111111"])

        self.assertEqual(code, 0)
        self.assertIn("Deletion cancelled", buf.getvalue())
        self.assertEqual(len(self.store.list()), 1)

    @patch("spotify_tools.cli.get_store")
    def test_cli_delete_backup_prompt_confirm(self, mock_get_store):
        mock_get_store.return_value = self.store
        self.store.save(self.backup1)

        buf = io.StringIO()
        with patch("sys.stdout", buf), patch("builtins.input", return_value="y"):
            code = main(["delete", "--backup", "bk-11111111"])

        self.assertEqual(code, 0)
        self.assertIn("Deleted backup bk-11111111", buf.getvalue())
        self.assertEqual(len(self.store.list()), 0)

    @patch("spotify_tools.cli.get_store")
    def test_cli_delete_missing_backup(self, mock_get_store):
        mock_get_store.return_value = self.store

        err_buf = io.StringIO()
        with patch("sys.stderr", err_buf):
            code = main(["delete", "--backup", "missing_id", "-y"])

        self.assertEqual(code, 1)
        self.assertIn("Backup not found", err_buf.getvalue())

    @patch("spotify_tools.cli.get_store")
    def test_cli_delete_playlist(self, mock_get_store):
        mock_get_store.return_value = self.store
        self.store.save(self.backup1)
        self.store.save(self.backup2)
        self.store.save(self.backup3)

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["delete", "--playlist", "Playlist One", "-y"])

        self.assertEqual(code, 0)
        self.assertIn("Deleted 2 backup(s)", buf.getvalue())
        self.assertEqual(len(self.store.list()), 1)

    @patch("spotify_tools.cli.get_store")
    def test_cli_delete_all(self, mock_get_store):
        mock_get_store.return_value = self.store
        self.store.save(self.backup1)
        self.store.save(self.backup3)

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["rm", "--all", "-y"])

        self.assertEqual(code, 0)
        self.assertIn("Deleted 2 backup(s)", buf.getvalue())
        self.assertEqual(len(self.store.list()), 0)


if __name__ == "__main__":
    unittest.main()
