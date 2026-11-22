from __future__ import annotations

import io
import unittest
from unittest.mock import MagicMock, call, patch

from spotify_tools.cli import main
from spotify_tools.models import TrackItem
from spotify_tools.spotify import (
    LIKED_SONGS_ID,
    LIKED_SONGS_NAME,
    add_liked_tracks,
    check_liked_tracks,
)
from spotify_tools.sync import (
    SyncPlaylistResult,
    check_playlist_liked_status,
    format_sync_report,
    sync_unliked_tracks,
)


class TestAddAndCheckLikedTracks(unittest.TestCase):
    def test_add_liked_tracks_empty(self):
        mock_sp = MagicMock()
        add_liked_tracks(mock_sp, [])
        mock_sp._put.assert_not_called()

    def test_add_liked_tracks_batched(self):
        mock_sp = MagicMock()
        track_ids = [f"track_{i:03d}" for i in range(65)]
        add_liked_tracks(mock_sp, track_ids)
        self.assertEqual(mock_sp._put.call_count, 2)
        call1 = mock_sp._put.call_args_list[0]
        call2 = mock_sp._put.call_args_list[1]
        self.assertEqual(call1.args[0], "me/library")
        uris1 = call1.kwargs["uris"].split(",")
        uris2 = call2.kwargs["uris"].split(",")
        self.assertEqual(len(uris1), 40)
        self.assertEqual(len(uris2), 25)
        self.assertTrue(uris1[0].startswith("spotify:track:track_000"))

    def test_check_liked_tracks_empty(self):
        mock_sp = MagicMock()
        results = check_liked_tracks(mock_sp, [])
        self.assertEqual(results, [])
        mock_sp._get.assert_not_called()

    def test_check_liked_tracks_batched(self):
        mock_sp = MagicMock()
        mock_sp._get.side_effect = [
            [True] * 40,
            [False] * 22,
        ]
        track_ids = [f"track_{i:03d}" for i in range(62)]
        results = check_liked_tracks(mock_sp, track_ids)
        self.assertEqual(len(results), 62)
        self.assertEqual(results[:40], [True] * 40)
        self.assertEqual(results[40:], [False] * 22)
        self.assertEqual(mock_sp._get.call_count, 2)
        self.assertEqual(mock_sp._get.call_args_list[0].args[0], "me/library/contains")


class TestCheckPlaylistLikedStatus(unittest.TestCase):
    def _make_track_item(self, track_id: str, name: str, is_local: bool = False, is_episode: bool = False) -> dict:
        uri = f"spotify:episode:{track_id}" if is_episode else (None if is_local else f"spotify:track:{track_id}")
        return {
            "track": {
                "id": track_id if not is_local else None,
                "name": name,
                "uri": uri,
                "is_local": is_local,
                "artists": [{"name": "Artist A"}],
                "album": {"name": "Album A"},
            }
        }

    @patch("spotify_tools.sync.fetch_playlist_items")
    @patch("spotify_tools.sync.check_liked_tracks")
    def test_all_tracks_already_liked(self, mock_check, mock_fetch):
        mock_fetch.return_value = [
            self._make_track_item("t1", "Track 1"),
            self._make_track_item("t2", "Track 2"),
        ]
        mock_check.return_value = [True, True]
        mock_sp = MagicMock()

        pl_dict = {"id": "pl1", "name": "Favorites", "public": True}
        result = check_playlist_liked_status(mock_sp, pl_dict)

        self.assertEqual(result.playlist_id, "pl1")
        self.assertEqual(result.playlist_name, "Favorites")
        self.assertTrue(result.is_public)
        self.assertEqual(result.total_items, 2)
        self.assertEqual(result.unique_tracks_count, 2)
        self.assertEqual(result.already_liked_count, 2)
        self.assertEqual(result.unliked_count, 0)
        self.assertEqual(result.skipped_count, 0)

    @patch("spotify_tools.sync.fetch_playlist_items")
    @patch("spotify_tools.sync.check_liked_tracks")
    def test_some_tracks_not_liked(self, mock_check, mock_fetch):
        mock_fetch.return_value = [
            self._make_track_item("t1", "Track 1"),
            self._make_track_item("t2", "Track 2"),
            self._make_track_item("t3", "Track 3"),
        ]
        mock_check.return_value = [True, False, True]
        mock_sp = MagicMock()

        pl_dict = {"id": "pl2", "name": "Mix", "public": False}
        result = check_playlist_liked_status(mock_sp, pl_dict)

        self.assertEqual(result.total_items, 3)
        self.assertEqual(result.already_liked_count, 2)
        self.assertEqual(result.unliked_count, 1)
        self.assertEqual(result.unliked_ids, ["t2"])
        self.assertEqual(result.unliked_tracks[0].name, "Track 2")

    @patch("spotify_tools.sync.fetch_playlist_items")
    @patch("spotify_tools.sync.check_liked_tracks")
    def test_deduplicates_within_playlist(self, mock_check, mock_fetch):
        mock_fetch.return_value = [
            self._make_track_item("t1", "Track 1"),
            self._make_track_item("t2", "Track 2"),
            self._make_track_item("t1", "Track 1 Duplicate"),
        ]
        mock_check.return_value = [False, False]
        mock_sp = MagicMock()

        result = check_playlist_liked_status(mock_sp, {"id": "pl_dupes", "name": "Dupes", "public": True})

        self.assertEqual(result.total_items, 3)
        self.assertEqual(result.unique_tracks_count, 2)
        self.assertEqual(result.unliked_count, 2)
        self.assertEqual(result.unliked_ids, ["t1", "t2"])
        # check_liked_tracks should only be queried with unique track IDs
        mock_check.assert_called_once_with(mock_sp, ["t1", "t2"])

    @patch("spotify_tools.sync.fetch_playlist_items")
    @patch("spotify_tools.sync.check_liked_tracks")
    def test_skips_local_and_episodes(self, mock_check, mock_fetch):
        mock_fetch.return_value = [
            self._make_track_item("t1", "Normal Track"),
            self._make_track_item("local1", "Local File", is_local=True),
            self._make_track_item("ep1", "Podcast Episode", is_episode=True),
        ]
        mock_check.return_value = [True]
        mock_sp = MagicMock()

        result = check_playlist_liked_status(mock_sp, {"id": "pl3", "name": "Mixed Items", "public": True})

        self.assertEqual(result.total_items, 3)
        self.assertEqual(result.unique_tracks_count, 1)
        self.assertEqual(result.skipped_count, 2)
        mock_check.assert_called_once_with(mock_sp, ["t1"])

    @patch("spotify_tools.sync.fetch_liked_tracks")
    def test_liked_songs_ref_target(self, mock_fetch_liked):
        mock_fetch_liked.return_value = [
            self._make_track_item("t1", "Track 1"),
            self._make_track_item("t2", "Track 2"),
        ]
        mock_sp = MagicMock()
        known = set()

        result = check_playlist_liked_status(mock_sp, "liked", known_liked=known)

        self.assertEqual(result.playlist_id, LIKED_SONGS_ID)
        self.assertEqual(result.unliked_count, 0)
        self.assertEqual(result.already_liked_count, 2)
        self.assertEqual(known, {"t1", "t2"})

    @patch("spotify_tools.sync.fetch_playlist_items")
    @patch("spotify_tools.sync.check_liked_tracks")
    def test_uses_and_updates_known_liked_cache(self, mock_check, mock_fetch):
        mock_fetch.return_value = [
            self._make_track_item("t1", "Track 1"),
            self._make_track_item("t2", "Track 2"),
        ]
        # t1 is already in known_liked cache, so only t2 needs to be checked
        mock_check.return_value = [True]
        mock_sp = MagicMock()
        known = {"t1"}

        result = check_playlist_liked_status(mock_sp, {"id": "pl4", "name": "P4"}, known_liked=known)

        self.assertEqual(result.already_liked_count, 2)
        self.assertEqual(result.unliked_count, 0)
        mock_check.assert_called_once_with(mock_sp, ["t2"])
        self.assertEqual(known, {"t1", "t2"})


class TestSyncUnlikedTracks(unittest.TestCase):
    @patch("spotify_tools.sync.add_liked_tracks")
    def test_sync_unliked_tracks(self, mock_add):
        tracks = [
            TrackItem(0, "spotify:track:t1", "t1", "T1", ["A1"], "Alb", None, False),
            TrackItem(1, "spotify:track:t2", "t2", "T2", ["A2"], "Alb", None, False),
        ]
        mock_sp = MagicMock()
        known = set()
        count = sync_unliked_tracks(mock_sp, tracks, known_liked=known)

        self.assertEqual(count, 2)
        mock_add.assert_called_once_with(mock_sp, ["t1", "t2"])
        self.assertEqual(known, {"t1", "t2"})


class TestFormatSyncReport(unittest.TestCase):
    def test_format_sync_report_empty(self):
        report = format_sync_report([], total_items=5, already_liked_count=5, playlist_name="Favorites")
        self.assertIn('All 5 track(s) in "Favorites" are already saved in Liked Songs.', report)

    def test_format_sync_report_with_tracks(self):
        tracks = [
            TrackItem(0, "spotify:track:t1", "t1", "First Song", ["Artist One"], "Album A", "2024-01-01T00:00:00Z", False),
            TrackItem(3, "spotify:track:t2", "t2", "Second Song", ["Artist Two", "Artist Three"], "Album B", "2024-02-01T00:00:00Z", False),
        ]
        report = format_sync_report(tracks, total_items=10, already_liked_count=8, playlist_name="Mix")
        self.assertIn("Tracks to add to Liked Songs (2 tracks):", report)
        self.assertIn('[1] "First Song" by Artist One', report)
        self.assertIn("[pos #1] Album: Album A | Added: 2024-01-01", report)
        self.assertIn("URI:   spotify:track:t1", report)
        self.assertIn('[2] "Second Song" by Artist Two, Artist Three', report)
        self.assertIn("[pos #4] Album: Album B | Added: 2024-02-01", report)
        self.assertIn("URI:   spotify:track:t2", report)


class TestCLISyncLiked(unittest.TestCase):
    @patch("spotify_tools.cli.get_spotify_client")
    def test_sync_liked_no_args_error(self, mock_get_sp):
        stderr = io.StringIO()
        with patch("sys.stderr", stderr):
            code = main(["sync-liked"])
        self.assertNotEqual(code, 0)
        self.assertIn("Specify a playlist with --playlist", stderr.getvalue())

    @patch("spotify_tools.cli.get_spotify_client")
    def test_sync_liked_both_playlist_and_all_error(self, mock_get_sp):
        stderr = io.StringIO()
        with patch("sys.stderr", stderr):
            code = main(["sync-liked", "Rock", "--all"])
        self.assertNotEqual(code, 0)
        self.assertIn("Cannot specify both a playlist and --all", stderr.getvalue())

    @patch("spotify_tools.cli.get_spotify_client")
    @patch("spotify_tools.cli.resolve_playlist")
    @patch("spotify_tools.cli.check_playlist_liked_status")
    def test_sync_liked_single_already_liked(self, mock_status, mock_resolve, mock_get_sp):
        mock_resolve.return_value = {"id": "p1", "name": "Rock Classics", "public": True}
        mock_status.return_value = SyncPlaylistResult(
            playlist_id="p1",
            playlist_name="Rock Classics",
            is_public=True,
            total_items=10,
            unique_tracks_count=10,
            already_liked_count=10,
            unliked_tracks=[],
            skipped_count=0,
        )
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            code = main(["sync-liked", "--playlist", "p1"])

        self.assertEqual(code, 0)
        out = stdout.getvalue()
        self.assertIn("Checking playlist \"Rock Classics\"", out)
        self.assertIn("Already saved in Liked Songs: 10", out)
        self.assertIn("All tracks in \"Rock Classics\" are already saved in Liked Songs.", out)

    @patch("spotify_tools.cli.get_spotify_client")
    @patch("spotify_tools.cli.resolve_playlist")
    @patch("spotify_tools.cli.check_playlist_liked_status")
    def test_sync_liked_single_dry_run(self, mock_status, mock_resolve, mock_get_sp):
        mock_resolve.return_value = {"id": "p1", "name": "Indie", "public": True}
        unliked = [
            TrackItem(0, "spotify:track:t1", "t1", "Song 1", ["Band A"], "Alb", None, False),
            TrackItem(1, "spotify:track:t2", "t2", "Song 2", ["Band B"], "Alb", None, False),
        ]
        mock_status.return_value = SyncPlaylistResult(
            playlist_id="p1",
            playlist_name="Indie",
            is_public=True,
            total_items=5,
            unique_tracks_count=5,
            already_liked_count=3,
            unliked_tracks=unliked,
            skipped_count=0,
        )
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            code = main(["like-playlist", "--playlist", "Indie", "--dry-run", "-v"])

        self.assertEqual(code, 0)
        out = stdout.getvalue()
        self.assertIn("Dry-run mode: 2 track(s) would be added to Liked Songs.", out)
        self.assertIn('"Song 1" by Band A', out)
        self.assertIn('"Song 2" by Band B', out)
        self.assertIn("URI:   spotify:track:t1", out)

    @patch("spotify_tools.cli.get_spotify_client")
    @patch("spotify_tools.cli.resolve_playlist")
    @patch("spotify_tools.cli.check_playlist_liked_status")
    @patch("spotify_tools.cli.sync_unliked_tracks")
    def test_sync_liked_single_auto_yes(self, mock_sync, mock_status, mock_resolve, mock_get_sp):
        mock_resolve.return_value = {"id": "p1", "name": "Jazz", "public": False}
        unliked = [TrackItem(0, "spotify:track:t1", "t1", "Jazz Track", ["Artist"], "Alb", None, False)]
        mock_status.return_value = SyncPlaylistResult(
            playlist_id="p1",
            playlist_name="Jazz",
            is_public=False,
            total_items=1,
            unique_tracks_count=1,
            already_liked_count=0,
            unliked_tracks=unliked,
            skipped_count=0,
        )
        mock_sync.return_value = 1
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            code = main(["sync-liked", "--playlist", "Jazz", "-y"])

        self.assertEqual(code, 0)
        out = stdout.getvalue()
        self.assertIn("Successfully added 1 track(s) to Liked Songs.", out)
        mock_sync.assert_called_once()

    @patch("spotify_tools.cli.get_spotify_client")
    @patch("spotify_tools.cli.resolve_playlist")
    def test_sync_liked_single_visibility_mismatch(self, mock_resolve, mock_get_sp):
        # Playlist is private, but user passed --public
        mock_resolve.return_value = {"id": "p_priv", "name": "Secret Jams", "public": False}
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            code = main(["sync-liked", "--playlist", "p_priv", "--public"])

        self.assertEqual(code, 0)
        out = stdout.getvalue()
        self.assertIn("is private, but --public-only was specified. Skipping.", out)

        # Playlist is public, but user passed --private
        mock_resolve.return_value = {"id": "p_pub", "name": "Public Hits", "public": True}
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            code = main(["sync-liked", "--playlist", "p_pub", "--private"])

        self.assertEqual(code, 0)
        out = stdout.getvalue()
        self.assertIn("is public, but --private-only was specified. Skipping.", out)

    @patch("spotify_tools.cli.get_spotify_client")
    @patch("spotify_tools.cli.resolve_playlist")
    @patch("spotify_tools.cli.check_playlist_liked_status")
    @patch("spotify_tools.cli._confirm")
    def test_sync_liked_single_interactive_cancel(self, mock_confirm, mock_status, mock_resolve, mock_get_sp):
        mock_resolve.return_value = {"id": "p1", "name": "Rock", "public": True}
        unliked = [TrackItem(0, "spotify:track:t1", "t1", "Song", ["Artist"], "Alb", None, False)]
        mock_status.return_value = SyncPlaylistResult(
            playlist_id="p1",
            playlist_name="Rock",
            is_public=True,
            total_items=1,
            unique_tracks_count=1,
            already_liked_count=0,
            unliked_tracks=unliked,
            skipped_count=0,
        )
        mock_confirm.return_value = False
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            code = main(["sync-liked", "--playlist", "Rock"])

        self.assertEqual(code, 0)
        out = stdout.getvalue()
        self.assertIn("Cancelled. No tracks were added to Liked Songs.", out)

    @patch("spotify_tools.cli.get_spotify_client")
    @patch("spotify_tools.cli.resolve_playlist")
    @patch("spotify_tools.cli.check_playlist_liked_status")
    def test_sync_liked_positional_arg(self, mock_status, mock_resolve, mock_get_sp):
        mock_resolve.return_value = {"id": "p1", "name": "Chill", "public": True}
        mock_status.return_value = SyncPlaylistResult(
            playlist_id="p1",
            playlist_name="Chill",
            is_public=True,
            total_items=0,
            unique_tracks_count=0,
            already_liked_count=0,
            unliked_tracks=[],
            skipped_count=0,
        )
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            code = main(["like", "Chill"])

        self.assertEqual(code, 0)
        mock_resolve.assert_called_once_with(mock_get_sp.return_value, "Chill")


class TestCLISyncLikedAll(unittest.TestCase):
    @patch("spotify_tools.cli.get_spotify_client")
    @patch("spotify_tools.cli.paginate_playlists")
    def test_sync_liked_all_no_playlists(self, mock_paginate, mock_get_sp):
        mock_paginate.return_value = []
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            code = main(["sync-liked-all"])
        self.assertEqual(code, 0)
        self.assertIn("No playlists found.", stdout.getvalue())

    @patch("spotify_tools.cli.get_spotify_client")
    @patch("spotify_tools.cli.paginate_playlists")
    @patch("spotify_tools.cli.check_playlist_liked_status")
    @patch("spotify_tools.cli.sync_unliked_tracks")
    def test_sync_liked_all_public_filter(self, mock_sync, mock_status, mock_paginate, mock_get_sp):
        mock_paginate.return_value = [
            {"id": "p_pub", "name": "Public List", "public": True, "tracks": {"total": 5}},
            {"id": "p_priv", "name": "Private List", "public": False, "tracks": {"total": 5}},
        ]
        mock_status.return_value = SyncPlaylistResult(
            playlist_id="p_pub",
            playlist_name="Public List",
            is_public=True,
            total_items=5,
            unique_tracks_count=5,
            already_liked_count=5,
            unliked_tracks=[],
            skipped_count=0,
        )
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            code = main(["sync-liked", "--all", "--public"])

        self.assertEqual(code, 0)
        out = stdout.getvalue()
        self.assertIn("Found 1 playlist (public only) to process.", out)
        self.assertIn("all tracks already in Liked Songs", out)
        self.assertIn("Sync complete: Added 0 track(s) across 0 playlist(s).", out)

    @patch("spotify_tools.cli.get_spotify_client")
    @patch("spotify_tools.cli.paginate_playlists")
    @patch("spotify_tools.cli.check_playlist_liked_status")
    @patch("spotify_tools.cli.sync_unliked_tracks")
    def test_sync_liked_all_private_filter(self, mock_sync, mock_status, mock_paginate, mock_get_sp):
        mock_paginate.return_value = [
            {"id": "p_pub", "name": "Public List", "public": True, "tracks": {"total": 5}},
            {"id": "p_priv", "name": "Private List", "public": False, "tracks": {"total": 5}},
        ]
        unliked = [TrackItem(0, "spotify:track:t1", "t1", "Song", ["Artist"], "Alb", None, False)]
        mock_status.return_value = SyncPlaylistResult(
            playlist_id="p_priv",
            playlist_name="Private List",
            is_public=False,
            total_items=5,
            unique_tracks_count=5,
            already_liked_count=4,
            unliked_tracks=unliked,
            skipped_count=0,
        )
        mock_sync.return_value = 1
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            code = main(["like-all", "--private", "-y"])

        self.assertEqual(code, 0)
        out = stdout.getvalue()
        self.assertIn("Found 1 playlist (private only) to process.", out)
        self.assertIn("Added 1 track(s) to Liked Songs.", out)
        self.assertIn("Sync complete: Added 1 track(s) across 1 playlist(s).", out)

    @patch("spotify_tools.cli.get_spotify_client")
    @patch("spotify_tools.cli.paginate_playlists")
    @patch("spotify_tools.cli.check_playlist_liked_status")
    def test_sync_liked_all_dry_run(self, mock_status, mock_paginate, mock_get_sp):
        mock_paginate.return_value = [
            {"id": "p1", "name": "List 1", "public": True, "tracks": {"total": 3}},
        ]
        unliked = [
            TrackItem(0, "spotify:track:t1", "t1", "Song 1", ["Artist"], "Alb", None, False),
            TrackItem(1, "spotify:track:t2", "t2", "Song 2", ["Artist"], "Alb", None, False),
        ]
        mock_status.return_value = SyncPlaylistResult(
            playlist_id="p1",
            playlist_name="List 1",
            is_public=True,
            total_items=3,
            unique_tracks_count=3,
            already_liked_count=1,
            unliked_tracks=unliked,
            skipped_count=0,
        )
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            code = main(["sync-liked-all", "--dry-run"])

        self.assertEqual(code, 0)
        out = stdout.getvalue()
        self.assertIn("Sync complete (dry run): Would add 2 track(s) across 1 playlist(s).", out)

    @patch("spotify_tools.cli.get_spotify_client")
    @patch("spotify_tools.cli.paginate_playlists")
    @patch("spotify_tools.cli.check_playlist_liked_status")
    def test_sync_liked_all_partial_failure(self, mock_status, mock_paginate, mock_get_sp):
        mock_paginate.return_value = [
            {"id": "p1", "name": "Faulty Playlist", "public": True, "tracks": {"total": 3}},
            {"id": "p2", "name": "Good Playlist", "public": True, "tracks": {"total": 2}},
        ]
        mock_status.side_effect = [
            RuntimeError("API Failure"),
            SyncPlaylistResult("p2", "Good Playlist", True, 2, 2, 2, [], 0),
        ]
        stdout = io.StringIO()
        with patch("sys.stdout", stdout):
            code = main(["sync-liked-all", "-y"])

        self.assertEqual(code, 1)
        out = stdout.getvalue()
        self.assertIn("FAILED: API Failure", out)
        self.assertIn("1 playlist(s) encountered errors:", out)
        self.assertIn("Faulty Playlist: API Failure", out)


if __name__ == "__main__":
    unittest.main()
