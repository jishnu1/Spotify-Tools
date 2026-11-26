import os
from pathlib import Path

from dotenv import load_dotenv
from spotipy import Spotify
from spotipy.oauth2 import SpotifyOAuth

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SCOPES = (
    "playlist-read-private playlist-read-collaborative "
    "playlist-modify-public playlist-modify-private "
    "user-library-read user-library-modify"
)


def load_env() -> None:
    load_dotenv(ROOT / ".env")


def oauth_manager() -> SpotifyOAuth:
    load_env()
    client_id = os.getenv("CLIENT_ID") or os.getenv("SPOTIPY_CLIENT_ID")
    client_secret = os.getenv("CLIENT_SECRET") or os.getenv("SPOTIPY_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise SystemExit("Set CLIENT_ID and CLIENT_SECRET in .env")
    if client_id == client_secret:
        raise SystemExit(
            "CLIENT_SECRET in .env is the same as CLIENT_ID. "
            "Copy the Client secret from the Spotify Developer Dashboard "
            "(not the Client ID)."
        )

    redirect_uri = os.getenv("REDIRECT_URI", "http://127.0.0.1:3000")
    scope = os.getenv("SCOPE") or DEFAULT_SCOPES

    return SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        scope=scope,
        cache_path=str(ROOT / ".cache"),
        open_browser=True,
        show_dialog=False,
        requests_timeout=30,
    )


def get_spotify_client() -> Spotify:
    return Spotify(auth_manager=oauth_manager(), requests_timeout=30, status_retries=0)
