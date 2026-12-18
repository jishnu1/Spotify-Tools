from __future__ import annotations

import csv
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile

from spotify_tools.cli import main
from spotify_tools.export import (
    default_filename_for_backup,
    export_backup_to_file,
    export_backups_to_directory,
    export_backups_to_single_file,
    format_csv,
    format_json,
    format_markdown,
    resolve_export_format,
    sanitize_filename,
)
from spotify_tools.models import PlaylistBackup, PlaylistInfo, TrackItem
from spotify_tools.storage.json_store import JsonBackupStore
from spotify_tools.storage.sqlite_store import SqliteBackupStore


def _make_sample_backups() -> tuple[PlaylistBackup, PlaylistBackup, PlaylistBackup, PlaylistBackup]:
    b1_old = PlaylistBackup(
        backup_id="bk-11111111-old",
        backed_up_at="2026-10-20T03:00:00Z",
        playlist=PlaylistInfo(
            id="pl_one_1111111111111111",
            name="Roadtrip: Hits | Vol. 1?",
            description="Songs for driving\nwith friends",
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
                name='Song "One" | Live & Loud',
                artists=["Artist A", "Artist B"],
                album="Album <1>",
                added_at="2026-01-01T00:00:00Z",
                is_local=False,
            ),
            TrackItem(
                position=1,
                uri=None,
                id=None,
                name="Local\x00 Demo",
                artists=["Local Artist"],
                album="Demos",
                added_at=None,
                is_local=True,
            ),
        ],
    )

    b1_new = PlaylistBackup(
        backup_id="bk-11111111-new",
        backed_up_at="2026-10-21T03:00:00Z",
        playlist=PlaylistInfo(
            id="pl_one_1111111111111111",
            name="Roadtrip: Hits | Vol. 1?",
            description="Updated description",
            public=True,
            collaborative=False,
            snapshot_id="snap2",
            owner_id="user1",
        ),
        tracks=[
            TrackItem(
                position=0,
                uri="spotify:track:t2",
                id="t2",
                name="Track Two",
                artists=["Artist C"],
                album="Album 2",
                added_at="2026-02-01T00:00:00Z",
                is_local=False,
            ),
        ],
    )

    b2 = PlaylistBackup(
        backup_id="bk-22222222",
        backed_up_at="2026-10-20T05:00:00Z",
        playlist=PlaylistInfo(
            id="pl_two_2222222222222222",
            name="Summary",  # Intentionally collides with Excel Summary sheet
            description="",
            public=False,
            collaborative=True,
            snapshot_id="snap3",
            owner_id="user1",
        ),
        tracks=[],
    )

    b_liked = PlaylistBackup(
        backup_id="bk-liked-1111",
        backed_up_at="2026-10-22T06:00:00Z",
        playlist=PlaylistInfo(
            id="liked",
            name="Liked Songs",
            description="Saved library tracks",
            public=False,
            collaborative=False,
            snapshot_id="",
            owner_id="user1",
        ),
        tracks=[
            TrackItem(
                position=0,
                uri="spotify:track:liked1",
                id="liked1",
                name="Favorite Song",
                artists=["Fav Artist"],
                album="Fav Album",
                added_at="2026-03-01T12:00:00Z",
                is_local=False,
            ),
        ],
    )
    return b1_old, b1_new, b2, b_liked


class TestExportModule(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.b1_old, self.b1_new, self.b2, self.b_liked = _make_sample_backups()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_resolve_export_format(self):
        self.assertEqual(resolve_export_format("csv"), "csv")
        self.assertEqual(resolve_export_format("EXCEL"), "xlsx")
        self.assertEqual(resolve_export_format("markdown"), "md")
        self.assertEqual(resolve_export_format("json"), "json")
        self.assertEqual(resolve_export_format(None, "out.csv"), "csv")
        self.assertEqual(resolve_export_format(None, "out.xlsx"), "xlsx")
        self.assertEqual(resolve_export_format(None, "out.md"), "md")
        self.assertEqual(resolve_export_format(None, "out.markdown"), "md")
        self.assertEqual(resolve_export_format(None, "out.json"), "json")
        self.assertEqual(resolve_export_format(None, "-"), "csv")
        self.assertEqual(resolve_export_format(None, None), "csv")
        with self.assertRaises(ValueError):
            resolve_export_format("pdf")

    def test_sanitize_filename(self):
        self.assertEqual(sanitize_filename('A<>:"/\\|?*B. '), "A_________B")
        self.assertEqual(sanitize_filename("..."), "playlist")
        self.assertEqual(sanitize_filename("x" * 120, max_length=20), "x" * 20)
        filename = default_filename_for_backup(self.b1_old, "md")
        self.assertTrue(filename.endswith("_20261020T030000Z.md"))
        self.assertNotIn(":", filename)
        self.assertNotIn("|", filename)
        self.assertNotIn("?", filename)

    def test_format_csv(self):
        csv_text = format_csv(self.b1_old)
        rows = list(csv.reader(io.StringIO(csv_text)))
        self.assertEqual(
            rows[0],
            ["Position", "Title", "Artists", "Album", "Added At", "Track ID", "URI", "Local"],
        )
        self.assertEqual(rows[1][0], "1")
        self.assertEqual(rows[1][1], 'Song "One" | Live & Loud')
        self.assertEqual(rows[1][2], "Artist A, Artist B")
        self.assertEqual(rows[1][7], "false")
        self.assertEqual(rows[2][0], "2")
        self.assertEqual(rows[2][7], "true")

    def test_format_markdown(self):
        md_text = format_markdown(self.b1_old)
        self.assertIn("# Roadtrip: Hits | Vol. 1?", md_text)
        self.assertIn("**Playlist ID:** `pl_one_1111111111111111`", md_text)
        self.assertIn("**Backup ID:** `bk-11111111-old`", md_text)
        self.assertIn("| # | Title | Artists | Album | Added At | URI | Local |", md_text)
        self.assertIn(r'Song "One" \| Live & Loud', md_text)
        self.assertIn("| No |", md_text)
        self.assertIn("| Yes |", md_text)

        empty_md = format_markdown(self.b2)
        self.assertIn("Private (Collaborative)", empty_md)
        self.assertIn("*No tracks in this backup.*", empty_md)

    def test_format_json_roundtrip(self):
        raw = format_json(self.b1_old)
        parsed = PlaylistBackup.from_dict(json.loads(raw))
        self.assertEqual(parsed.backup_id, self.b1_old.backup_id)
        self.assertEqual(parsed.playlist.name, self.b1_old.playlist.name)
        self.assertEqual(len(parsed.tracks), 2)
        self.assertEqual(parsed.tracks[0].artists, ["Artist A", "Artist B"])

    def test_export_single_xlsx_structure(self):
        out_path = self.temp_dir / "single.xlsx"
        result = export_backup_to_file(self.b1_old, out_path)
        self.assertEqual(result.format, "xlsx")
        self.assertEqual(result.track_count, 2)
        self.assertTrue(out_path.exists())

        with zipfile.ZipFile(out_path, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("[Content_Types].xml", names)
            self.assertIn("_rels/.rels", names)
            self.assertIn("xl/workbook.xml", names)
            self.assertIn("xl/_rels/workbook.xml.rels", names)
            self.assertIn("xl/styles.xml", names)
            self.assertIn("xl/worksheets/sheet1.xml", names)
            self.assertIn("xl/worksheets/sheet2.xml", names)

            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            ns = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            sheet_names = [s.attrib["name"] for s in wb_root.findall(".//main:sheet", ns)]
            self.assertEqual(sheet_names, ["Tracks", "Backup Info"])

            sheet1_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
            # Control char \x00 must be stripped and XML entities properly escaped
            self.assertNotIn("\x00", sheet1_xml)
            sheet1_root = ET.fromstring(sheet1_xml)
            text_values = [
                el.text or ""
                for el in sheet1_root.findall(".//main:t", ns)
            ]
            self.assertIn('Song "One" | Live & Loud', text_values)
            self.assertIn("Album <1>", text_values)
            self.assertIn("Local Demo", text_values)

    def test_export_multi_xlsx_workbook(self):
        out_path = self.temp_dir / "multi.xlsx"
        result = export_backups_to_single_file([self.b1_old, self.b1_new, self.b2], out_path)
        self.assertEqual(result.backup_count, 3)
        self.assertEqual(result.track_count, 3)

        with zipfile.ZipFile(out_path, "r") as zf:
            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            ns = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            sheet_names = [s.attrib["name"] for s in wb_root.findall(".//main:sheet", ns)]
            self.assertEqual(len(sheet_names), 4)
            self.assertEqual(sheet_names[0], "Summary")
            # Sheet names must be <= 31 chars and unique (case-insensitive)
            for name in sheet_names:
                self.assertLessEqual(len(name), 31)
            self.assertEqual(len({n.casefold() for n in sheet_names}), 4)

    def test_export_directory_collision_disambiguation(self):
        dup = PlaylistBackup(
            backup_id="bk-dup-99999999",
            backed_up_at=self.b1_new.backed_up_at,
            playlist=self.b1_new.playlist,
            tracks=self.b1_new.tracks,
        )
        results = export_backups_to_directory([self.b1_new, dup], self.temp_dir, "csv")
        self.assertEqual(len(results), 2)
        self.assertNotEqual(results[0].path, results[1].path)
        self.assertTrue(all(r.path.exists() for r in results))


class TestExportCLI(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp())
        self.store = JsonBackupStore(self.temp_dir / "backups")
        self.b1_old, self.b1_new, self.b2, self.b_liked = _make_sample_backups()
        self.store.save(self.b1_old)
        self.store.save(self.b1_new)
        self.store.save(self.b2)
        self.store.save(self.b_liked)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    @patch("spotify_tools.cli.get_store")
    def test_cli_export_single_backup_formats(self, mock_get_store):
        mock_get_store.return_value = self.store

        for ext in ("csv", "md", "xlsx", "json"):
            out_file = self.temp_dir / "exports" / f"out.{ext}"
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                code = main(["export", "--backup", "bk-11111111-new", "-o", str(out_file)])
            self.assertEqual(code, 0)
            self.assertTrue(out_file.exists())
            self.assertIn("Exported backup bk-11111111-new", buf.getvalue())

    @patch("spotify_tools.cli.get_store")
    def test_cli_export_stdout(self, mock_get_store):
        mock_get_store.return_value = self.store

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["export", "--backup", "bk-11111111-new", "-f", "md", "-o", "-"])
        self.assertEqual(code, 0)
        self.assertIn("# Roadtrip: Hits | Vol. 1?", buf.getvalue())

        err = io.StringIO()
        with patch("sys.stderr", err):
            code = main(["export", "--backup", "bk-11111111-new", "-f", "xlsx", "-o", "-"])
        self.assertEqual(code, 1)
        self.assertIn("Cannot write binary XLSX", err.getvalue())

    @patch("spotify_tools.cli.get_store")
    def test_cli_export_playlist_defaults_to_latest_and_default_dir(self, mock_get_store):
        mock_get_store.return_value = self.store

        with patch("spotify_tools.cli.ROOT", self.temp_dir):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                code = main(["export", "--playlist", "Roadtrip: Hits | Vol. 1?", "-f", "csv"])
        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("bk-11111111-new", out)
        export_files = list((self.temp_dir / "data" / "exports").glob("*.csv"))
        self.assertEqual(len(export_files), 1)

    @patch("spotify_tools.cli.get_store")
    def test_cli_export_playlist_all_snapshots(self, mock_get_store):
        mock_get_store.return_value = self.store
        out_dir = self.temp_dir / "snapshots_out"

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(
                [
                    "export-backup",
                    "--playlist",
                    "pl_one_1111111111111111",
                    "--all-snapshots",
                    "-f",
                    "md",
                    "-o",
                    str(out_dir),
                ]
            )
        self.assertEqual(code, 0)
        self.assertIn("Exported 2 backup(s)", buf.getvalue())
        self.assertEqual(len(list(out_dir.glob("*.md"))), 2)

    @patch("spotify_tools.cli.get_store")
    def test_cli_export_liked_and_all(self, mock_get_store):
        mock_get_store.return_value = self.store

        liked_out = self.temp_dir / "liked.csv"
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["export", "--liked", "-o", str(liked_out)])
        self.assertEqual(code, 0)
        self.assertIn("Favorite Song", liked_out.read_text(encoding="utf-8"))

        all_dir = self.temp_dir / "all_csv"
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["export-backups", "--all", "-f", "csv", "-o", str(all_dir)])
        self.assertEqual(code, 0)
        # 3 distinct playlists (b1 latest, b2, liked)
        self.assertEqual(len(list(all_dir.glob("*.csv"))), 3)

        all_xlsx = self.temp_dir / "all_library.xlsx"
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["export", "--all", "-o", str(all_xlsx)])
        self.assertEqual(code, 0)
        self.assertTrue(all_xlsx.exists())

    @patch("spotify_tools.cli.get_store")
    def test_cli_export_sqlite_backend(self, mock_get_store):
        db_path = self.temp_dir / "test.db"
        with SqliteBackupStore(db_path) as sql_store:
            sql_store.save(self.b1_new)
            sql_store.save(self.b_liked)
            mock_get_store.return_value = sql_store

            out_json = self.temp_dir / "from_sqlite.json"
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                code = main(["export", "--all", "-o", str(out_json)])
            self.assertEqual(code, 0)
            loaded = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(len(loaded), 2)

    @patch("spotify_tools.cli.get_store")
    def test_cli_export_errors(self, mock_get_store):
        mock_get_store.return_value = self.store

        err = io.StringIO()
        with patch("sys.stderr", err):
            code = main(["export", "--backup", "does-not-exist"])
        self.assertEqual(code, 1)
        self.assertIn("Backup not found", err.getvalue())

        err = io.StringIO()
        with patch("sys.stderr", err):
            code = main(["export", "--all", "-o", str(self.temp_dir / "bad.csv")])
        self.assertEqual(code, 1)
        self.assertIn("not supported", err.getvalue())


if __name__ == "__main__":
    unittest.main()
