from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from spotify_tools.cli import main
from spotify_tools.models import PlaylistBackup, PlaylistInfo, TrackItem
from spotify_tools.storage import get_store
from spotify_tools.storage.sqlite_store import SqliteBackupStore


class TestSqliteBackupStore(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = Path(self.temp_dir) / "subfolder" / "test.db"
        self.store = SqliteBackupStore(self.db_path)

        self.backup1 = PlaylistBackup(
            backup_id="bk-11111111-aaaa",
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
                    artists=["Artist 1", "Featured Artist"],
                    album="Album 1",
                    added_at="2026-01-01T00:00:00Z",
                    is_local=False,
                ),
                TrackItem(
                    position=1,
                    uri=None,
                    id=None,
                    name="Local Track",
                    artists=["Artist 2"],
                    album="Album 2",
                    added_at="2026-01-02T00:00:00Z",
                    is_local=True,
                ),
            ],
        )

        self.backup2 = PlaylistBackup(
            backup_id="bk-22222222-bbbb",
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
            backup_id="bk-33333333-cccc",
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
        self.store.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_in_memory_store(self):
        with SqliteBackupStore(":memory:") as mem_store:
            meta = mem_store.save(self.backup1)
            self.assertEqual(meta.backup_id, self.backup1.backup_id)
            loaded = mem_store.get(self.backup1.backup_id)
            self.assertEqual(loaded.playlist.name, "Playlist One")
            self.assertEqual(len(loaded.tracks), 2)

    def test_save_and_get(self):
        meta = self.store.save(self.backup1)
        self.assertEqual(meta.backup_id, "bk-11111111-aaaa")
        self.assertEqual(meta.playlist_id, "pl_one_1111111111111111")
        self.assertEqual(meta.playlist_name, "Playlist One")
        self.assertEqual(meta.backed_up_at, "2026-10-20T03:00:00Z")
        self.assertEqual(meta.track_count, 2)
        self.assertIsNone(meta.path)

        # Get by exact backup_id
        loaded = self.store.get("bk-11111111-aaaa")
        self.assertEqual(loaded.backup_id, "bk-11111111-aaaa")
        self.assertEqual(loaded.playlist.id, "pl_one_1111111111111111")
        self.assertEqual(loaded.playlist.name, "Playlist One")
        self.assertEqual(loaded.playlist.public, True)
        self.assertEqual(len(loaded.tracks), 2)
        self.assertEqual(loaded.tracks[0].artists, ["Artist 1", "Featured Artist"])
        self.assertEqual(loaded.tracks[1].is_local, True)
        self.assertIsNone(loaded.tracks[1].uri)

    def test_get_by_timestamp_and_prefix(self):
        self.store.save(self.backup1)

        # By exact backed_up_at
        loaded = self.store.get("2026-10-20T03:00:00Z")
        self.assertEqual(loaded.backup_id, "bk-11111111-aaaa")

        # By safe stamp
        loaded_stamp = self.store.get("20261020T030000Z")
        self.assertEqual(loaded_stamp.backup_id, "bk-11111111-aaaa")

        # By prefix of backup_id
        loaded_prefix = self.store.get("bk-11111111")
        self.assertEqual(loaded_prefix.backup_id, "bk-11111111-aaaa")

    def test_get_from_json_file(self):
        json_file = Path(self.temp_dir) / "test_backup.json"
        json_file.write_text(json.dumps(self.backup1.to_dict()), encoding="utf-8")

        loaded = self.store.get(str(json_file))
        self.assertEqual(loaded.backup_id, self.backup1.backup_id)

    def test_get_not_found(self):
        with self.assertRaises(FileNotFoundError):
            self.store.get("nonexistent-backup-id")

    def test_reconstruct_from_tables_when_raw_json_null(self):
        self.store.save(self.backup1)

        # Set raw_json to NULL in database
        with self.store._get_connection() as conn:
            conn.execute("UPDATE backups SET raw_json = NULL WHERE backup_id = ?", (self.backup1.backup_id,))

        loaded = self.store.get(self.backup1.backup_id)
        self.assertEqual(loaded.backup_id, self.backup1.backup_id)
        self.assertEqual(loaded.playlist.name, "Playlist One")
        self.assertEqual(len(loaded.tracks), 2)
        self.assertEqual(loaded.tracks[0].name, "Track 1")
        self.assertEqual(loaded.tracks[0].artists, ["Artist 1", "Featured Artist"])
        self.assertEqual(loaded.tracks[1].name, "Local Track")
        self.assertTrue(loaded.tracks[1].is_local)

    def test_replace_existing_backup(self):
        self.store.save(self.backup1)

        # Update backup1 with fewer tracks
        modified = PlaylistBackup(
            backup_id=self.backup1.backup_id,
            backed_up_at=self.backup1.backed_up_at,
            playlist=self.backup1.playlist,
            tracks=[self.backup1.tracks[0]],
        )
        meta = self.store.save(modified)
        self.assertEqual(meta.track_count, 1)

        loaded = self.store.get(self.backup1.backup_id)
        self.assertEqual(len(loaded.tracks), 1)

    def test_list_backups(self):
        self.store.save(self.backup1)
        self.store.save(self.backup2)
        self.store.save(self.backup3)

        # All backups sorted newest first (backup3, backup2, backup1)
        all_backups = self.store.list()
        self.assertEqual(len(all_backups), 3)
        self.assertEqual([b.backup_id for b in all_backups], [
            "bk-33333333-cccc",
            "bk-22222222-bbbb",
            "bk-11111111-aaaa",
        ])

        # Filter by playlist_id
        pl1_backups = self.store.list("pl_one_1111111111111111")
        self.assertEqual(len(pl1_backups), 2)
        self.assertEqual([b.backup_id for b in pl1_backups], [
            "bk-22222222-bbbb",
            "bk-11111111-aaaa",
        ])

        # Nonexistent playlist
        empty = self.store.list("nonexistent_playlist")
        self.assertEqual(empty, [])

    def test_delete_single(self):
        self.store.save(self.backup1)
        self.store.save(self.backup2)

        deleted = self.store.delete("bk-11111111-aaaa")
        self.assertEqual(deleted.backup_id, "bk-11111111-aaaa")

        remaining = self.store.list()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0].backup_id, "bk-22222222-bbbb")

        # Verify cascade deletion from tracks table
        with self.store._get_connection() as conn:
            cursor = conn.execute("SELECT COUNT(*) FROM tracks WHERE backup_id = ?", ("bk-11111111-aaaa",))
            self.assertEqual(cursor.fetchone()[0], 0)

    def test_delete_not_found(self):
        with self.assertRaises(FileNotFoundError):
            self.store.delete("nonexistent_id")

    def test_delete_all_by_playlist(self):
        self.store.save(self.backup1)
        self.store.save(self.backup2)
        self.store.save(self.backup3)

        deleted = self.store.delete_all("pl_one_1111111111111111")
        self.assertEqual(len(deleted), 2)

        remaining = self.store.list()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0].backup_id, "bk-33333333-cccc")

    def test_delete_all_entire_store(self):
        self.store.save(self.backup1)
        self.store.save(self.backup2)
        self.store.save(self.backup3)

        deleted = self.store.delete_all()
        self.assertEqual(len(deleted), 3)
        self.assertEqual(self.store.list(), [])

    def test_delete_all_empty(self):
        deleted = self.store.delete_all()
        self.assertEqual(deleted, [])


class TestSqliteStorageConfigAndCLI(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = Path(self.temp_dir) / "test.db"

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    @patch("spotify_tools.storage.load_env")
    @patch.dict("os.environ", {"STORAGE_BACKEND": "sqlite", "SQLITE_PATH": ":memory:"})
    def test_get_store_sqlite_memory(self, _mock_load_env):
        store = get_store()
        self.assertIsInstance(store, SqliteBackupStore)
        self.assertEqual(store.db_path, ":memory:")
        store.close()

    @patch("spotify_tools.storage.load_env")
    def test_get_store_sqlite_file(self, _mock_load_env):
        with patch.dict("os.environ", {"STORAGE_BACKEND": "sqlite", "SQLITE_PATH": str(self.db_path)}):
            store = get_store()
            self.assertIsInstance(store, SqliteBackupStore)
            self.assertEqual(store.db_path, self.db_path)
            store.close()

    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_backup_and_backups_with_sqlite(self, mock_get_client):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.playlist.return_value = {
            "id": "1111111111111111111111",
            "name": "SQLite List",
            "description": "testing",
            "public": True,
            "collaborative": False,
            "owner": {"id": "user1"},
            "snapshot_id": "snap_sql",
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {
            "items": [
                {
                    "item": {
                        "id": "t1",
                        "name": "Song 1",
                        "uri": "spotify:track:t1",
                        "album": {"name": "Album 1"},
                        "artists": [{"name": "Artist 1"}],
                    },
                    "added_at": "2026-01-01T00:00:00Z",
                }
            ],
            "next": None,
        }

        store = SqliteBackupStore(self.db_path)
        with patch("spotify_tools.cli.get_store", return_value=store):
            stdout_buf = io.StringIO()
            with patch("sys.stdout", stdout_buf):
                code = main(["backup", "--playlist", "1111111111111111111111"])
            self.assertEqual(code, 0)
            output = stdout_buf.getvalue()
            self.assertIn("Saved backup", output)
            self.assertIn("SQLite List", output)

            # List backups
            stdout_buf_list = io.StringIO()
            with patch("sys.stdout", stdout_buf_list):
                code = main(["backups"])
            self.assertEqual(code, 0)
            list_output = stdout_buf_list.getvalue()
            self.assertIn("SQLite List", list_output)
            self.assertIn("1111111111111111111111", list_output)

            # Delete backup with -y
            metas = store.list()
            self.assertEqual(len(metas), 1)
            b_id = metas[0].backup_id

            stdout_buf_del = io.StringIO()
            with patch("sys.stdout", stdout_buf_del):
                code = main(["delete", "--backup", b_id, "-y"])
            self.assertEqual(code, 0)
            self.assertIn(f"Deleted backup {b_id}", stdout_buf_del.getvalue())
            self.assertEqual(len(store.list()), 0)

        store.close()
