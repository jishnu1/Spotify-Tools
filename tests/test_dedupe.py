from __future__ import annotations

import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from spotify_tools.cli import main
from spotify_tools.dedupe import (
    DuplicateGroup,
    find_duplicates,
    format_duplicate_report,
    get_track_key,
    normalize_artist,
    normalize_title,
)
from spotify_tools.models import PlaylistBackup, PlaylistInfo, TrackItem
from spotify_tools.spotify import (
    remove_liked_tracks,
    remove_playlist_track_positions,
)
from spotify_tools.storage.json_store import JsonBackupStore


def make_track(
    position: int,
    uri: str | None,
    name: str,
    artists: list[str],
    album: str = "Test Album",
    added_at: str = "2026-01-01T00:00:00Z",
    is_local: bool = False,
) -> TrackItem:
    return TrackItem(
        position=position,
        uri=uri,
        id=uri.split(":")[-1] if uri else None,
        name=name,
        artists=artists,
        album=album,
        added_at=added_at,
        is_local=is_local,
    )


class TestDedupeCore(unittest.TestCase):
    def test_normalize_artist(self):
        self.assertEqual(normalize_artist("The Beatles"), "the beatles")
        self.assertEqual(normalize_artist("AC/DC"), "acdc")
        self.assertEqual(normalize_artist("  P!nk  "), "pnk")
        self.assertEqual(normalize_artist(""), "")

    def test_normalize_title(self):
        self.assertEqual(normalize_title("Song", fuzzy=False), "song")
        self.assertEqual(normalize_title(" Song   Title ", fuzzy=False), "song title")

        # Fuzzy title cleaning
        self.assertEqual(
            normalize_title("Bohemian Rhapsody - 2011 Remaster", fuzzy=True),
            "bohemian rhapsody",
        )
        self.assertEqual(
            normalize_title("Bohemian Rhapsody (Remastered 2011)", fuzzy=True),
            "bohemian rhapsody",
        )
        self.assertEqual(
            normalize_title("Bohemian Rhapsody [Remastered]", fuzzy=True),
            "bohemian rhapsody",
        )
        self.assertEqual(
            normalize_title("Under Pressure (feat. David Bowie)", fuzzy=True),
            "under pressure",
        )
        self.assertEqual(
            normalize_title("Track - Radio Edit", fuzzy=True),
            "track",
        )
        self.assertEqual(
            normalize_title("Track - Single Version", fuzzy=True),
            "track",
        )
        self.assertEqual(
            normalize_title("Track (Deluxe Edition)", fuzzy=True),
            "track",
        )
        self.assertEqual(
            normalize_title("Track - Bonus Track", fuzzy=True),
            "track",
        )

    def test_get_track_key_exact(self):
        t1 = make_track(0, "spotify:track:111", "Song A", ["Artist A"])
        t_local = make_track(1, None, "Local Song", ["Artist B"], is_local=True)
        self.assertEqual(get_track_key(t1, "exact"), "spotify:track:111")
        self.assertIsNone(get_track_key(t_local, "exact"))

    def test_get_track_key_name_artist(self):
        t1 = make_track(0, "spotify:track:111", "Song A", ["Artist A"])
        self.assertEqual(get_track_key(t1, "name-artist"), "artist a - song a")

    def test_get_track_key_fuzzy(self):
        t1 = make_track(0, "spotify:track:111", "Song A (Remastered)", ["Artist A"])
        t2 = make_track(1, "spotify:track:222", "Song A - 2020 Remaster", ["Artist A"])
        self.assertEqual(get_track_key(t1, "fuzzy"), "artist a - song a")
        self.assertEqual(get_track_key(t2, "fuzzy"), "artist a - song a")

    def test_get_track_key_invalid_strategy(self):
        t1 = make_track(0, "spotify:track:111", "Song A", ["Artist A"])
        with self.assertRaises(ValueError):
            get_track_key(t1, "unsupported")

    def test_find_duplicates_exact_keep_first(self):
        tracks = [
            make_track(0, "spotify:track:aaa", "Song 1", ["Artist 1"]),
            make_track(1, "spotify:track:bbb", "Song 2", ["Artist 2"]),
            make_track(2, "spotify:track:aaa", "Song 1", ["Artist 1"]),
            make_track(3, "spotify:track:ccc", "Song 3", ["Artist 3"]),
            make_track(4, "spotify:track:aaa", "Song 1", ["Artist 1"]),
        ]
        groups = find_duplicates(tracks, strategy="exact", keep="first")
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group.kept.position, 0)
        self.assertEqual([d.position for d in group.duplicates], [2, 4])
        self.assertEqual(group.duplicate_count, 2)
        self.assertEqual(group.total_count, 3)
        self.assertEqual(group.duplicate_positions, [2, 4])
        self.assertEqual(group.duplicate_uris, ["spotify:track:aaa", "spotify:track:aaa"])

    def test_find_duplicates_exact_keep_last(self):
        tracks = [
            make_track(0, "spotify:track:aaa", "Song 1", ["Artist 1"]),
            make_track(1, "spotify:track:bbb", "Song 2", ["Artist 2"]),
            make_track(2, "spotify:track:aaa", "Song 1", ["Artist 1"]),
            make_track(3, "spotify:track:ccc", "Song 3", ["Artist 3"]),
            make_track(4, "spotify:track:aaa", "Song 1", ["Artist 1"]),
        ]
        groups = find_duplicates(tracks, strategy="exact", keep="last")
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group.kept.position, 4)
        self.assertEqual([d.position for d in group.duplicates], [0, 2])

    def test_find_duplicates_multiple_groups(self):
        tracks = [
            make_track(0, "spotify:track:aaa", "Song 1", ["Artist 1"]),
            make_track(1, "spotify:track:bbb", "Song 2", ["Artist 2"]),
            make_track(2, "spotify:track:aaa", "Song 1", ["Artist 1"]),
            make_track(3, "spotify:track:bbb", "Song 2", ["Artist 2"]),
        ]
        groups = find_duplicates(tracks, strategy="exact", keep="first")
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0].kept.position, 0)
        self.assertEqual(groups[1].kept.position, 1)

    def test_find_duplicates_name_artist_strategy(self):
        # Different URIs, same name and artist
        tracks = [
            make_track(0, "spotify:track:uri1", "Song One", ["Artist One"]),
            make_track(1, "spotify:track:uri2", "Song One", ["Artist One"]),
            make_track(2, "spotify:track:uri3", "Song Two", ["Artist One"]),
        ]
        # Under exact: no duplicates
        self.assertEqual(len(find_duplicates(tracks, strategy="exact")), 0)
        # Under name-artist: 1 duplicate found
        groups = find_duplicates(tracks, strategy="name-artist", keep="first")
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].kept.position, 0)
        self.assertEqual(groups[0].duplicates[0].position, 1)

    def test_find_duplicates_fuzzy_strategy(self):
        # Different URIs, remaster / version suffixes
        tracks = [
            make_track(0, "spotify:track:uri1", "Song One", ["Queen"]),
            make_track(1, "spotify:track:uri2", "Song One - 2011 Remaster", ["Queen"]),
            make_track(2, "spotify:track:uri3", "Song One (Radio Edit)", ["Queen"]),
        ]
        self.assertEqual(len(find_duplicates(tracks, strategy="name-artist")), 0)
        groups = find_duplicates(tracks, strategy="fuzzy", keep="first")
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0].duplicates), 2)

    def test_find_duplicates_invalid_keep(self):
        tracks = [make_track(0, "spotify:track:1", "Song", ["Artist"])]
        with self.assertRaises(ValueError):
            find_duplicates(tracks, keep="middle")

    def test_format_duplicate_report(self):
        tracks = [
            make_track(0, "spotify:track:aaa", "Song 1", ["Artist 1"], album="Album A", added_at="2026-01-01T00:00:00Z"),
            make_track(1, "spotify:track:aaa", "Song 1", ["Artist 1"], album="Album A", added_at="2026-02-01T00:00:00Z"),
        ]
        groups = find_duplicates(tracks, strategy="exact")
        report = format_duplicate_report(groups, total_tracks=len(tracks))
        self.assertIn("Found 1 duplicate track(s)", report)
        self.assertIn("Song 1", report)
        self.assertIn("Artist 1", report)
        self.assertIn("Keep:   [pos #1]", report)
        self.assertIn("Remove: [pos #2]", report)


class TestSpotifyRemovalFunctions(unittest.TestCase):
    def test_remove_playlist_track_positions_empty(self):
        mock_sp = MagicMock()
        res = remove_playlist_track_positions(mock_sp, "pl1", [], snapshot_id="snap1")
        self.assertEqual(res, "snap1")
        mock_sp._put.assert_not_called()

    def test_remove_playlist_track_positions_with_all_tracks(self):
        mock_sp = MagicMock()
        mock_sp._get_id.return_value = "pl1"

        tracks = [
            make_track(0, "spotify:track:a", "Song A", ["Artist A"]),
            make_track(1, "spotify:track:b", "Song B", ["Artist B"]),
            make_track(2, "spotify:track:a", "Song A", ["Artist A"]),
        ]
        positions = [("spotify:track:a", 2)]
        remove_playlist_track_positions(mock_sp, "pl1", positions, all_tracks=tracks)

        # Retained tracks should be pos 0 and pos 1: ["spotify:track:a", "spotify:track:b"]
        mock_sp._put.assert_called_once_with(
            "playlists/pl1/items", payload={"uris": ["spotify:track:a", "spotify:track:b"]}
        )

    def test_remove_playlist_track_positions_fetches_when_none(self):
        mock_sp = MagicMock()
        mock_sp._get_id.return_value = "pl1"
        mock_sp._get.return_value = {
            "items": [
                {"track": {"id": "a", "uri": "spotify:track:a", "name": "Song A", "artists": []}},
                {"track": {"id": "b", "uri": "spotify:track:b", "name": "Song B", "artists": []}},
                {"track": {"id": "a", "uri": "spotify:track:a", "name": "Song A", "artists": []}},
            ],
            "next": None,
        }

        positions = [("spotify:track:a", 2)]
        remove_playlist_track_positions(mock_sp, "pl1", positions, all_tracks=None)

        mock_sp._put.assert_called_once_with(
            "playlists/pl1/items", payload={"uris": ["spotify:track:a", "spotify:track:b"]}
        )

    def test_remove_liked_tracks(self):
        mock_sp = MagicMock()
        uris = [f"spotify:track:{i}" for i in range(75)]
        remove_liked_tracks(mock_sp, uris)
        # Should be chunked into 40 and 35 using DELETE /me/library
        self.assertEqual(mock_sp._delete.call_count, 2)
        mock_sp._delete.assert_has_calls([
            call("me/library", uris=",".join(uris[:40])),
            call("me/library", uris=",".join(uris[40:])),
        ])

    def test_remove_liked_tracks_fallback(self):
        from spotipy.exceptions import SpotifyException
        mock_sp = MagicMock()
        mock_sp._delete.side_effect = SpotifyException(404, -1, "Not Found")
        uris = ["spotify:track:id1", "spotify:track:id2"]
        remove_liked_tracks(mock_sp, uris)
        mock_sp.current_user_saved_tracks_delete.assert_called_once_with(tracks=["id1", "id2"])


class TestDedupeCLI(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.root = Path(self.temp_dir)
        self.store = JsonBackupStore(self.root)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    @patch("spotify_tools.cli.get_spotify_client")
    def test_dedupe_no_duplicates_found(self, mock_get_client):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.playlist.return_value = {
            "id": "1111111111111111111111",
            "name": "Clean Playlist",
            "snapshot_id": "s1",
        }
        mock_sp._get_id.return_value = "1111111111111111111111"
        mock_sp._get.return_value = {
            "items": [
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Track 1", "artists": [{"name": "A1"}]}},
                {"track": {"id": "t2", "uri": "spotify:track:t2", "name": "Track 2", "artists": [{"name": "A2"}]}},
            ],
            "next": None,
        }

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["dedupe", "--playlist", "1111111111111111111111"])

        self.assertEqual(code, 0)
        self.assertIn("No duplicate tracks found in \"Clean Playlist\"", buf.getvalue())
        mock_sp.playlist_remove_specific_occurrences_of_items.assert_not_called()

    @patch("spotify_tools.cli.get_spotify_client")
    def test_dedupe_dry_run(self, mock_get_client):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.playlist.return_value = {
            "id": "1111111111111111111111",
            "name": "Dupe Playlist",
            "snapshot_id": "s1",
        }
        mock_sp._get_id.return_value = "1111111111111111111111"
        mock_sp._get.return_value = {
            "items": [
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Track 1", "artists": [{"name": "A1"}]}},
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Track 1", "artists": [{"name": "A1"}]}},
            ],
            "next": None,
        }

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["dedupe", "--playlist", "1111111111111111111111", "--dry-run"])

        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("Found 1 duplicate track(s)", out)
        self.assertIn("Dry-run mode: no changes were made", out)
        mock_sp.playlist_remove_specific_occurrences_of_items.assert_not_called()

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_dedupe_confirmed_with_backup(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": [{"id": "1111111111111111111111", "name": "Dupe Playlist"}],
            "next": None,
        }
        mock_sp.playlist.return_value = {
            "id": "1111111111111111111111",
            "name": "Dupe Playlist",
            "description": "desc",
            "public": True,
            "collaborative": False,
            "owner": {"id": "user1"},
            "snapshot_id": "s1",
        }
        mock_sp._get_id.return_value = "1111111111111111111111"
        mock_sp._get.return_value = {
            "items": [
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Track 1", "artists": [{"name": "A1"}]}},
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Track 1", "artists": [{"name": "A1"}]}},
            ],
            "next": None,
        }
        mock_sp.playlist_remove_specific_occurrences_of_items.return_value = {"snapshot_id": "s2"}

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            # Test resolve by exact playlist name
            code = main(["dedupe", "--playlist", "Dupe Playlist", "-y"])

        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("Found 1 duplicate track(s)", out)
        self.assertIn("Saved pre-cleanup backup", out)
        self.assertIn("Successfully removed 1 duplicate track(s)", out)
        self.assertIn("restore --backup", out)

        # Confirm a backup was saved to the store
        saved = self.store.list("1111111111111111111111")
        self.assertEqual(len(saved), 1)
        mock_sp._put.assert_called_once()

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_dedupe_no_backup_flag(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.playlist.return_value = {
            "id": "1111111111111111111111",
            "name": "Dupe Playlist",
            "snapshot_id": "s1",
        }
        mock_sp._get_id.return_value = "1111111111111111111111"
        mock_sp._get.return_value = {
            "items": [
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Track 1", "artists": [{"name": "A1"}]}},
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Track 1", "artists": [{"name": "A1"}]}},
            ],
            "next": None,
        }

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["dedupe", "--playlist", "1111111111111111111111", "--no-backup", "-y"])

        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertNotIn("Saved pre-cleanup backup", out)
        self.assertIn("Successfully removed 1 duplicate track(s)", out)
        self.assertEqual(len(self.store.list()), 0)

    @patch("spotify_tools.cli.get_spotify_client")
    def test_dedupe_prompt_cancel(self, mock_get_client):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.playlist.return_value = {
            "id": "1111111111111111111111",
            "name": "Dupe Playlist",
            "snapshot_id": "s1",
        }
        mock_sp._get_id.return_value = "1111111111111111111111"
        mock_sp._get.return_value = {
            "items": [
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Track 1", "artists": [{"name": "A1"}]}},
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Track 1", "artists": [{"name": "A1"}]}},
            ],
            "next": None,
        }

        buf = io.StringIO()
        with patch("sys.stdout", buf), patch("builtins.input", return_value="n"):
            code = main(["dedupe", "--playlist", "1111111111111111111111"])

        self.assertEqual(code, 0)
        self.assertIn("Cleanup cancelled", buf.getvalue())
        mock_sp._put.assert_not_called()

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_dedupe_liked_songs(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user.return_value = {"id": "my_user"}
        mock_sp.current_user_saved_tracks.return_value = {
            "items": [
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Song A", "artists": [{"name": "Artist 1"}]}},
                {"track": {"id": "t2", "uri": "spotify:track:t2", "name": "Song A - Remaster", "artists": [{"name": "Artist 1"}]}},
            ],
            "next": None,
        }

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["dedupe", "--liked", "--strategy", "fuzzy", "-y"])

        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("Found 1 duplicate track(s)", out)
        self.assertIn("Successfully removed 1 duplicate track(s)", out)
        mock_sp._delete.assert_called_once_with("me/library", uris="spotify:track:t2")

    @patch("spotify_tools.cli.get_spotify_client")
    def test_dedupe_all_dry_run(self, mock_get_client):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": [
                {"id": "pl1", "name": "List 1", "tracks": {"total": 2}},
                {"id": "pl2", "name": "List 2", "tracks": {"total": 2}},
            ],
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        # pl1 has dupe, pl2 is clean
        mock_sp._get.side_effect = [
            {
                "items": [
                    {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "T1", "artists": [{"name": "A"}]}},
                    {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "T1", "artists": [{"name": "A"}]}},
                ],
                "next": None,
            },
            {
                "items": [
                    {"track": {"id": "t2", "uri": "spotify:track:t2", "name": "T2", "artists": [{"name": "B"}]}},
                ],
                "next": None,
            },
        ]

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["dedupe", "--all", "--dry-run"])

        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("Scanning 2 playlists for duplicates", out)
        self.assertIn("Dry run summary: Found 1 duplicate track(s) across 1 of 2 playlist(s)", out)
        mock_sp._put.assert_not_called()

    @patch("spotify_tools.cli.get_spotify_client")
    def test_dedupe_aliases(self, mock_get_client):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.playlist.return_value = {
            "id": "1111111111111111111111",
            "name": "Clean List",
            "snapshot_id": "s1",
        }
        mock_sp._get_id.return_value = "1111111111111111111111"
        mock_sp._get.return_value = {"items": [], "next": None}

        # Test 'deduplicate' with 22-char ID
        with patch("sys.stdout", io.StringIO()):
            code1 = main(["deduplicate", "--playlist", "1111111111111111111111"])
        self.assertEqual(code1, 0)

        # Test 'cleanup' with 22-char ID
        with patch("sys.stdout", io.StringIO()):
            code2 = main(["cleanup", "--playlist", "1111111111111111111111"])
        self.assertEqual(code2, 0)

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_dedupe_all_with_removal_and_backup(self, mock_get_client, mock_get_store):
        mock_get_store.return_value = self.store
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_playlists.return_value = {
            "items": [
                {
                    "id": "pl1",
                    "name": "List 1",
                    "tracks": {"total": 2},
                    "snapshot_id": "snap_pl1",
                    "description": "",
                    "public": True,
                    "collaborative": False,
                    "owner": {"id": "user1"},
                },
            ],
            "next": None,
        }
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {
            "items": [
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "T1", "artists": [{"name": "A"}]}},
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "T1", "artists": [{"name": "A"}]}},
            ],
            "next": None,
        }

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["dedupe", "--all", "-y"])

        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("Found 1 duplicate track(s)", out)
        self.assertIn("Saved pre-cleanup backup", out)
        self.assertIn("Removed 1 duplicate track(s)", out)
        mock_sp._put.assert_called_once()

    @patch("spotify_tools.cli.get_spotify_client")
    def test_dedupe_liked_no_duplicates(self, mock_get_client):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_saved_tracks.return_value = {
            "items": [
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Song 1", "artists": [{"name": "A"}]}},
                {"track": {"id": "t2", "uri": "spotify:track:t2", "name": "Song 2", "artists": [{"name": "B"}]}},
            ],
            "next": None,
        }

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["dedupe", "--liked"])

        self.assertEqual(code, 0)
        self.assertIn("No duplicate tracks found in 'Liked Songs'", buf.getvalue())
        mock_sp.current_user_saved_tracks_delete.assert_not_called()

    @patch("spotify_tools.cli.get_spotify_client")
    def test_dedupe_liked_dry_run(self, mock_get_client):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_saved_tracks.return_value = {
            "items": [
                {"track": {"id": "t1", "uri": "spotify:track:t1", "name": "Song 1", "artists": [{"name": "A"}]}},
                {"track": {"id": "t2", "uri": "spotify:track:t2", "name": "Song 1 (Remastered)", "artists": [{"name": "A"}]}},
            ],
            "next": None,
        }

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["dedupe", "--liked", "--strategy", "fuzzy", "--dry-run"])

        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("Found 1 duplicate track(s)", out)
        self.assertIn("Dry-run mode: no changes were made to 'Liked Songs'", out)
        mock_sp.current_user_saved_tracks_delete.assert_not_called()

    @patch("spotify_tools.cli.get_spotify_client")
    def test_dedupe_playlist_liked_alias(self, mock_get_client):
        mock_sp = MagicMock()
        mock_get_client.return_value = mock_sp
        mock_sp.current_user_saved_tracks.return_value = {
            "items": [],
            "next": None,
        }

        buf = io.StringIO()
        with patch("sys.stdout", buf):
            code = main(["dedupe", "--playlist", "liked"])

        self.assertEqual(code, 0)
        self.assertIn("No duplicate tracks found in 'Liked Songs'", buf.getvalue())

