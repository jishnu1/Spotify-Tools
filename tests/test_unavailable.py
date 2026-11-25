from __future__ import annotations

import io
import unittest
from unittest.mock import MagicMock, call, patch

from spotify_tools.cli import main
from spotify_tools.models import TrackItem
from spotify_tools.spotify import LIKED_SONGS_ID, LIKED_SONGS_NAME
from spotify_tools.unavailable import (
    DEFAULT_UNAVAILABLE_PLAYLIST_NAME,
    ScanUnavailableResult,
    find_target_playlist,
    format_unavailable_report,
    get_or_create_unavailable_playlist,
    get_target_playlist_uris,
    get_user_market,
    is_track_unavailable,
    move_unavailable_tracks,
    scan_liked_for_unavailable,
    scan_playlist_for_unavailable,
)


class TestIsTrackUnavailable(unittest.TestCase):
    def test_track_item_playable_flag(self):
        t_playable = TrackItem(0, "spotify:track:1", "1", "Song A", ["Artist"], "Album", None, False, is_playable=True)
        t_unavail = TrackItem(1, "spotify:track:2", "2", "Mango", ["Artist"], "Album", None, False, is_playable=False)
        self.assertFalse(is_track_unavailable(t_playable))
        self.assertTrue(is_track_unavailable(t_unavail))

    def test_dict_is_playable_false(self):
        item = {
            "track": {
                "id": "mango_id",
                "name": "Mango",
                "uri": "spotify:track:mango_id",
                "is_playable": False,
                "is_local": False,
            }
        }
        self.assertTrue(is_track_unavailable(item))

    def test_dict_is_playable_true(self):
        item = {
            "track": {
                "id": "song_id",
                "name": "Playable Song",
                "uri": "spotify:track:song_id",
                "is_playable": True,
                "is_local": False,
            }
        }
        self.assertFalse(is_track_unavailable(item))

    def test_dict_restrictions(self):
        item = {
            "track": {
                "id": "restricted_id",
                "name": "Restricted Track",
                "uri": "spotify:track:restricted_id",
                "restrictions": {"reason": "market"},
                "is_local": False,
            }
        }
        self.assertTrue(is_track_unavailable(item))

    def test_dict_available_markets_empty(self):
        item = {
            "track": {
                "id": "dead_id",
                "name": "Worldwide Dead Track",
                "uri": "spotify:track:dead_id",
                "available_markets": [],
                "is_local": False,
            }
        }
        self.assertTrue(is_track_unavailable(item))

    def test_dict_available_markets_with_user_market(self):
        item = {
            "track": {
                "id": "market_id",
                "name": "Foreign Track",
                "uri": "spotify:track:market_id",
                "available_markets": ["CA", "GB"],
                "is_local": False,
            }
        }
        self.assertTrue(is_track_unavailable(item, user_market="US"))
        self.assertFalse(is_track_unavailable(item, user_market="CA"))

    def test_dict_local_file_is_not_unavailable(self):
        item = {
            "track": {
                "id": None,
                "name": "My Local MP3",
                "uri": "spotify:local:...",
                "is_local": True,
            }
        }
        self.assertFalse(is_track_unavailable(item))


class TestTargetPlaylistResolution(unittest.TestCase):
    def test_find_target_playlist_exact(self):
        mock_sp = MagicMock()
        mock_sp.current_user_playlists.return_value = {
            "items": [
                {"id": "pl_1", "name": "Chill Hits"},
                {"id": "pl_grav", "name": "🪦 Unavailable"},
            ],
            "next": None,
        }
        found = find_target_playlist(mock_sp, "🪦 Unavailable")
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], "pl_grav")

    def test_find_target_playlist_case_insensitive(self):
        mock_sp = MagicMock()
        mock_sp.current_user_playlists.return_value = {
            "items": [
                {"id": "pl_1", "name": "Chill Hits"},
                {"id": "pl_grav", "name": "🪦 unavailable"},
            ],
            "next": None,
        }
        found = find_target_playlist(mock_sp, "🪦 Unavailable")
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], "pl_grav")

    def test_get_or_create_existing(self):
        mock_sp = MagicMock()
        mock_sp.current_user_playlists.return_value = {
            "items": [{"id": "pl_grav", "name": "🪦 Unavailable"}],
            "next": None,
        }
        pl = get_or_create_unavailable_playlist(mock_sp, "🪦 Unavailable")
        self.assertEqual(pl["id"], "pl_grav")
        mock_sp._post.assert_not_called()

    def test_get_or_create_creates_when_missing(self):
        mock_sp = MagicMock()
        mock_sp.current_user_playlists.return_value = {
            "items": [{"id": "pl_1", "name": "Other Playlist"}],
            "next": None,
        }
        mock_sp._post.return_value = {"id": "pl_new", "name": "🪦 Unavailable"}

        pl = get_or_create_unavailable_playlist(mock_sp, "🪦 Unavailable")
        self.assertEqual(pl["id"], "pl_new")
        mock_sp._post.assert_called_once()
        self.assertEqual(mock_sp._post.call_args[0][0], "me/playlists")
        payload = mock_sp._post.call_args[1]["payload"]
        self.assertEqual(payload["name"], "🪦 Unavailable")


class TestScanAndMoveUnavailable(unittest.TestCase):
    def test_scan_playlist_for_unavailable(self):
        mock_sp = MagicMock()
        mock_sp._get_id.return_value = "pl2_id"
        mock_sp.current_user.return_value = {"country": "US"}

        # Simulate Playlist-2 containing:
        # [0] "Mango" (unavailable)
        # [1] "Playable Song" (playable)
        # [2] "Local Track" (local)
        mock_sp._get.return_value = {
            "items": [
                {
                    "track": {
                        "id": "mango_id",
                        "name": "Mango",
                        "uri": "spotify:track:mango_id",
                        "artists": [{"name": "Peach"}],
                        "album": {"name": "Fruit Bowl"},
                        "is_playable": False,
                        "is_local": False,
                    },
                    "added_at": "2024-01-01T00:00:00Z",
                },
                {
                    "track": {
                        "id": "playable_id",
                        "name": "Playable Song",
                        "uri": "spotify:track:playable_id",
                        "artists": [{"name": "Pop Star"}],
                        "album": {"name": "Hits"},
                        "is_playable": True,
                        "is_local": False,
                    },
                    "added_at": "2024-01-02T00:00:00Z",
                },
                {
                    "track": {
                        "id": None,
                        "name": "Local Track",
                        "uri": "spotify:local:...",
                        "is_local": True,
                    },
                    "added_at": "2024-01-03T00:00:00Z",
                },
            ],
            "next": None,
        }

        playlist_dict = {"id": "pl2_id", "name": "Playlist-2", "public": True}
        result = scan_playlist_for_unavailable(mock_sp, playlist_dict)

        self.assertEqual(result.source_id, "pl2_id")
        self.assertEqual(result.source_name, "Playlist-2")
        self.assertEqual(result.total_items, 3)
        self.assertEqual(result.unavailable_count, 1)
        self.assertEqual(result.skipped_count, 1)
        self.assertEqual(result.unavailable_tracks[0].name, "Mango")
        self.assertEqual(result.unavailable_tracks[0].uri, "spotify:track:mango_id")
        self.assertEqual(result.unavailable_tracks[0].position, 0)

    def test_scan_liked_for_unavailable(self):
        mock_sp = MagicMock()
        mock_sp.current_user.return_value = {"country": "US"}
        mock_sp.current_user_saved_tracks.return_value = {
            "items": [
                {
                    "track": {
                        "id": "mango_id",
                        "name": "Mango",
                        "uri": "spotify:track:mango_id",
                        "artists": [{"name": "Peach"}],
                        "album": {"name": "Fruit Bowl"},
                        "is_playable": False,
                        "is_local": False,
                    },
                    "added_at": "2024-01-01T00:00:00Z",
                },
                {
                    "track": {
                        "id": "good_id",
                        "name": "Good Song",
                        "uri": "spotify:track:good_id",
                        "artists": [{"name": "Artist"}],
                        "album": {"name": "Album"},
                        "is_playable": True,
                        "is_local": False,
                    },
                    "added_at": "2024-01-02T00:00:00Z",
                },
            ],
            "next": None,
        }

        result = scan_liked_for_unavailable(mock_sp)
        self.assertEqual(result.source_id, LIKED_SONGS_ID)
        self.assertEqual(result.source_name, LIKED_SONGS_NAME)
        self.assertEqual(result.unavailable_count, 1)
        self.assertEqual(result.unavailable_tracks[0].name, "Mango")

    def test_move_unavailable_tracks_from_playlist(self):
        mock_sp = MagicMock()
        mock_sp._get_id.side_effect = lambda _, x: x

        # Source tracks in Playlist-2
        all_tracks = [
            TrackItem(0, "spotify:track:mango", "mango", "Mango", ["Peach"], "Alb", None, False, is_playable=False),
            TrackItem(1, "spotify:track:song2", "song2", "Song 2", ["Artist"], "Alb", None, False, is_playable=True),
        ]

        result = ScanUnavailableResult(
            source_id="pl2_id",
            source_name="Playlist-2",
            is_public=True,
            total_items=2,
            unavailable_tracks=[all_tracks[0]],
            skipped_count=0,
            all_tracks=all_tracks,
        )

        with patch("spotify_tools.unavailable.fetch_playlist_items") as mock_fetch:
            mock_fetch.return_value = [
                {"track": {"uri": "spotify:track:mango"}},
                {"track": {"uri": "spotify:track:song2"}},
            ]
            added, removed = move_unavailable_tracks(
                mock_sp, result, target_playlist_id="target_grav_id", existing_target_uris=set()
            )

        self.assertEqual(added, 1)
        self.assertEqual(removed, 1)

        # Added to target playlist
        mock_sp._post.assert_called_with("playlists/target_grav_id/items", payload=["spotify:track:mango"])
        # Removed from Playlist-2 (replaced with remaining track: song2)
        mock_sp._put.assert_called_with("playlists/pl2_id/items", payload={"uris": ["spotify:track:song2"]})

    def test_move_unavailable_tracks_avoids_target_duplicates(self):
        mock_sp = MagicMock()
        mock_sp._get_id.side_effect = lambda _, x: x

        unavail = TrackItem(0, "spotify:track:mango", "mango", "Mango", ["Peach"], "Alb", None, False, is_playable=False)
        result = ScanUnavailableResult(
            source_id="pl2_id",
            source_name="Playlist-2",
            is_public=True,
            total_items=1,
            unavailable_tracks=[unavail],
            skipped_count=0,
            all_tracks=[unavail],
        )

        existing_uris = {"spotify:track:mango"}
        added, removed = move_unavailable_tracks(
            mock_sp, result, target_playlist_id="target_grav_id", existing_target_uris=existing_uris
        )

        # Because already in target, added is 0, but still removed from Playlist-2
        self.assertEqual(added, 0)
        self.assertEqual(removed, 1)
        # Did not post to target
        mock_sp._post.assert_not_called()
        # Playlist-2 became empty
        mock_sp._put.assert_called_with("playlists/pl2_id/items", payload={"uris": []})

    def test_move_unavailable_tracks_from_liked_songs(self):
        mock_sp = MagicMock()
        unavail = TrackItem(0, "spotify:track:mango", "mango", "Mango", ["Peach"], "Alb", None, False, is_playable=False)
        result = ScanUnavailableResult(
            source_id=LIKED_SONGS_ID,
            source_name=LIKED_SONGS_NAME,
            is_public=False,
            total_items=1,
            unavailable_tracks=[unavail],
            skipped_count=0,
        )

        with patch("spotify_tools.unavailable.remove_liked_tracks") as mock_remove_liked:
            added, removed = move_unavailable_tracks(
                mock_sp, result, target_playlist_id="target_grav_id", existing_target_uris=set()
            )
            mock_remove_liked.assert_called_once_with(mock_sp, ["spotify:track:mango"])

        self.assertEqual(added, 1)
        self.assertEqual(removed, 1)

    def test_move_unavailable_tracks_from_liked_songs_delete_api(self):
        mock_sp = MagicMock()
        unavail = TrackItem(0, "spotify:track:mango", "mango", "Mango", ["Peach"], "Alb", None, False, is_playable=False)
        result = ScanUnavailableResult(
            source_id=LIKED_SONGS_ID,
            source_name=LIKED_SONGS_NAME,
            is_public=False,
            total_items=1,
            unavailable_tracks=[unavail],
            skipped_count=0,
        )

        added, removed = move_unavailable_tracks(
            mock_sp, result, target_playlist_id="target_grav_id", existing_target_uris=set()
        )
        self.assertEqual(added, 1)
        self.assertEqual(removed, 1)
        # Verifies DELETE /me/library is called with the track URI
        mock_sp._delete.assert_called_once_with("me/library", uris="spotify:track:mango")


class TestUnavailableCLI(unittest.TestCase):
    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_unavailable_dry_run_playlist(self, mock_client):
        mock_sp = MagicMock()
        mock_client.return_value = mock_sp

        # Target playlist '🪦 Unavailable' exists
        mock_sp.current_user_playlists.return_value = {
            "items": [
                {"id": "grav_id", "name": "🪦 Unavailable"},
                {"id": "pl2_id", "name": "Playlist-2"},
            ],
            "next": None,
        }
        mock_sp.playlist.return_value = {"id": "pl2_id", "name": "Playlist-2"}
        mock_sp._get_id.side_effect = lambda _, x: x

        # Mango is unavailable in Playlist-2
        def mock_get(url, *args, **kwargs):
            if "grav_id" in url:
                return {"items": [], "next": None}
            return {
                "items": [
                    {
                        "track": {
                            "id": "mango_id",
                            "name": "Mango",
                            "uri": "spotify:track:mango_id",
                            "artists": [{"name": "Peach"}],
                            "album": {"name": "Fruit"},
                            "is_playable": False,
                            "is_local": False,
                        },
                        "added_at": "2024-01-01T00:00:00Z",
                    }
                ],
                "next": None,
            }

        mock_sp._get.side_effect = mock_get

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["unavailable", "--playlist", "Playlist-2", "--dry-run"])

        self.assertEqual(code, 0)
        output = mock_out.getvalue()
        self.assertIn("Unavailable tracks to move to \"🪦 Unavailable\"", output)
        self.assertIn("\"Mango\" by Peach", output)
        self.assertIn("Dry-run mode: 1 track(s) would be moved", output)
        # No mutations
        mock_sp._post.assert_not_called()
        mock_sp._put.assert_not_called()

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_unavailable_move_playlist(self, mock_client, mock_get_store):
        mock_sp = MagicMock()
        mock_client.return_value = mock_sp
        mock_store = MagicMock()
        mock_get_store.return_value = mock_store

        # Target playlist '🪦 Unavailable' exists
        mock_sp.current_user_playlists.return_value = {
            "items": [
                {"id": "grav_id", "name": "🪦 Unavailable"},
                {"id": "pl2_id", "name": "Playlist-2"},
            ],
            "next": None,
        }
        mock_sp.playlist.return_value = {"id": "pl2_id", "name": "Playlist-2"}
        mock_sp._get_id.side_effect = lambda _, x: x

        # Mango is unavailable in Playlist-2
        def mock_get(url, *args, **kwargs):
            if "grav_id" in url:
                return {"items": [], "next": None}
            return {
                "items": [
                    {
                        "track": {
                            "id": "mango_id",
                            "name": "Mango",
                            "uri": "spotify:track:mango_id",
                            "artists": [{"name": "Peach"}],
                            "album": {"name": "Fruit"},
                            "is_playable": False,
                            "is_local": False,
                        },
                        "added_at": "2024-01-01T00:00:00Z",
                    }
                ],
                "next": None,
            }

        mock_sp._get.side_effect = mock_get

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["unavailable", "--playlist", "Playlist-2", "-y"])

        self.assertEqual(code, 0)
        output = mock_out.getvalue()
        self.assertIn("Successfully moved 1 track(s) to \"🪦 Unavailable\" and removed from \"Playlist-2\".", output)
        mock_sp._post.assert_called_with("playlists/grav_id/items", payload=["spotify:track:mango_id"])
        mock_sp._put.assert_called_with("playlists/pl2_id/items", payload={"uris": []})

    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_unavailable_all_skips_graveyard(self, mock_client):
        mock_sp = MagicMock()
        mock_client.return_value = mock_sp

        mock_sp.current_user_playlists.return_value = {
            "items": [
                {"id": "grav_id", "name": "🪦 Unavailable"},
                {"id": "pl1_id", "name": "Playlist 1"},
            ],
            "next": None,
        }
        mock_sp.playlist.side_effect = lambda plid: {"id": plid, "name": f"Name {plid}"}
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp._get.return_value = {"items": [], "next": None}

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["unavailable", "--all", "-y"])

        self.assertEqual(code, 0)
        output = mock_out.getvalue()
        # Should scan Playlist 1 and NOT scan 🪦 Unavailable
        self.assertIn("Checking \"Playlist 1\"", output)
        self.assertNotIn("Checking \"🪦 Unavailable\"", output)

    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_unavailable_all_track_logging(self, mock_client):
        mock_sp = MagicMock()
        mock_client.return_value = mock_sp

        mock_sp.current_user_playlists.return_value = {
            "items": [
                {"id": "grav_id", "name": "🪦 Unavailable"},
                {"id": "pl2_id", "name": "Playlist-2", "public": True},
            ],
            "next": None,
        }
        mock_sp.playlist.side_effect = lambda plid: {"id": plid, "name": "Playlist-2", "public": True}
        mock_sp._get_id.side_effect = lambda _, x: x

        def mock_get(url, *args, **kwargs):
            if "grav_id" in url:
                return {"items": [], "next": None}
            return {
                "items": [
                    {
                        "track": {
                            "id": "mango_id",
                            "name": "Mango",
                            "uri": "spotify:track:mango_id",
                            "artists": [{"name": "Peach"}],
                            "album": {"name": "Fruit Bowl"},
                            "is_playable": False,
                            "is_local": False,
                        },
                        "added_at": "2024-01-01T00:00:00Z",
                    }
                ],
                "next": None,
            }

        mock_sp._get.side_effect = mock_get

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["unavailable", "--all", "--dry-run"])

        self.assertEqual(code, 0)
        output = mock_out.getvalue()
        self.assertIn("found 1 unavailable track(s) to move", output)
        self.assertIn("[1] [pos #1] \"Mango\" by Peach | Album: Fruit Bowl", output)

    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_unavailable_target_itself_ref(self, mock_client):
        mock_sp = MagicMock()
        mock_client.return_value = mock_sp

        mock_sp.current_user_playlists.return_value = {
            "items": [{"id": "grav_id", "name": "🪦 Unavailable"}],
            "next": None,
        }
        mock_sp.playlist.return_value = {"id": "grav_id", "name": "🪦 Unavailable"}

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["unavailable", "--playlist", "🪦 Unavailable"])

        self.assertEqual(code, 0)
        output = mock_out.getvalue()
        self.assertIn("is the target unavailable playlist. Skipping.", output)

    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_unavailable_liked_dry_run(self, mock_client):
        mock_sp = MagicMock()
        mock_client.return_value = mock_sp

        mock_sp.current_user.return_value = {"id": "test_user", "country": "US"}
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp.current_user_playlists.return_value = {
            "items": [{"id": "grav_id", "name": "🪦 Unavailable"}],
            "next": None,
        }
        mock_sp.playlist.return_value = {"id": "grav_id", "name": "🪦 Unavailable"}
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_sp.current_user_saved_tracks.return_value = {
            "items": [
                {
                    "track": {
                        "id": "unavail_liked_id",
                        "name": "Dead Song",
                        "uri": "spotify:track:unavail_liked_id",
                        "artists": [{"name": "Ghost"}],
                        "album": {"name": "Haunt"},
                        "is_playable": False,
                        "is_local": False,
                    },
                    "added_at": "2024-01-01T00:00:00Z",
                },
                {
                    "track": {
                        "id": "good_liked_id",
                        "name": "Alive Song",
                        "uri": "spotify:track:good_liked_id",
                        "artists": [{"name": "Living"}],
                        "album": {"name": "Life"},
                        "is_playable": True,
                        "is_local": False,
                    },
                    "added_at": "2024-01-02T00:00:00Z",
                },
            ],
            "next": None,
        }

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["unavailable", "--liked", "--dry-run"])

        self.assertEqual(code, 0)
        output = mock_out.getvalue()
        self.assertIn("Checking Liked Songs library...", output)
        self.assertIn("Unavailable to move to graveyard: 1", output)
        self.assertIn("Dead Song", output)
        self.assertIn("Dry-run mode: 1 track(s) would be moved", output)
        mock_sp._delete.assert_not_called()

    @patch("spotify_tools.cli.get_store")
    @patch("spotify_tools.cli.get_spotify_client")
    def test_cli_unavailable_liked_move_with_delete_library_api(self, mock_client, mock_get_store):
        mock_sp = MagicMock()
        mock_client.return_value = mock_sp

        mock_store = MagicMock()
        mock_store.save.return_value = MagicMock(backup_id="bk_liked_test")
        mock_get_store.return_value = mock_store

        mock_sp.current_user.return_value = {"id": "test_user", "country": "US"}
        mock_sp._get_id.side_effect = lambda _, x: x
        mock_sp.current_user_playlists.return_value = {
            "items": [{"id": "grav_id", "name": "🪦 Unavailable"}],
            "next": None,
        }
        mock_sp.playlist.return_value = {"id": "grav_id", "name": "🪦 Unavailable"}
        mock_sp._get.return_value = {"items": [], "next": None}

        mock_sp.current_user_saved_tracks.return_value = {
            "items": [
                {
                    "track": {
                        "id": "unavail_liked_id",
                        "name": "Dead Song",
                        "uri": "spotify:track:unavail_liked_id",
                        "artists": [{"name": "Ghost"}],
                        "album": {"name": "Haunt"},
                        "is_playable": False,
                        "is_local": False,
                    },
                    "added_at": "2024-01-01T00:00:00Z",
                },
            ],
            "next": None,
        }

        with patch("sys.stdout", new_callable=io.StringIO) as mock_out:
            code = main(["unavailable", "--liked", "-y"])

        self.assertEqual(code, 0)
        output = mock_out.getvalue()
        self.assertIn("Successfully moved 1 track(s) to \"🪦 Unavailable\" and removed from Liked Songs.", output)

        # Added to graveyard
        mock_sp._post.assert_called_with("playlists/grav_id/items", payload=["spotify:track:unavail_liked_id"])
        # Removed from user library via DELETE /me/library
        mock_sp._delete.assert_called_once_with("me/library", uris="spotify:track:unavail_liked_id")
        # Ensure backup reused the already-scanned tracks without a duplicate scan
        mock_sp.current_user_saved_tracks.assert_called_once()

    def test_to_track_uri_formats(self):
        from spotify_tools.spotify import to_track_uri
        self.assertEqual(to_track_uri("4iV5W9uYEdYUVa79Axb7Rh"), "spotify:track:4iV5W9uYEdYUVa79Axb7Rh")
        self.assertEqual(to_track_uri("spotify:track:4iV5W9uYEdYUVa79Axb7Rh"), "spotify:track:4iV5W9uYEdYUVa79Axb7Rh")
        self.assertEqual(to_track_uri("spotify:episode:1234567890"), "spotify:episode:1234567890")
        self.assertEqual(
            to_track_uri("https://open.spotify.com/track/4iV5W9uYEdYUVa79Axb7Rh?si=abc123xyz"),
            "spotify:track:4iV5W9uYEdYUVa79Axb7Rh",
        )


if __name__ == "__main__":
    unittest.main()
