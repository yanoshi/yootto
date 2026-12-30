"""
Live smoke tests against YouTube Music (unauthenticated) and ytmusicapi contract checks.

Run explicitly with:
    pytest -m live -v
"""

import inspect
from types import SimpleNamespace

import pytest
import ytmusicapi
from ytmusicapi import YTMusic
from ytmusicapi.enums import ResponseStatus

from yootto import core


@pytest.mark.live
class TestYTMusicApiContract:
    """Verify ytmusicapi signatures and enums that yootto relies on haven't changed."""

    def test_setup_signature(self):
        sig = inspect.signature(ytmusicapi.setup)
        assert "filepath" in sig.parameters
        assert "headers_raw" in sig.parameters

    def test_response_status_succeeded(self):
        assert ResponseStatus.SUCCEEDED == "STATUS_SUCCEEDED"

    def test_ytmusic_methods_signatures(self):
        search_sig = inspect.signature(YTMusic.search)
        assert {"query", "filter", "scope", "limit"}.issubset(search_sig.parameters)

        upload_sig = inspect.signature(YTMusic.upload_song)
        assert "filepath" in upload_sig.parameters

        uploads_sig = inspect.signature(YTMusic.get_library_upload_songs)
        assert {"limit", "order"}.issubset(uploads_sig.parameters)

        create_pl_sig = inspect.signature(YTMusic.create_playlist)
        assert {"title", "description", "privacy_status", "video_ids"}.issubset(
            create_pl_sig.parameters
        )

        get_pl_sig = inspect.signature(YTMusic.get_playlist)
        assert {"playlistId", "limit"}.issubset(get_pl_sig.parameters)


@pytest.mark.live
class TestLiveYouTubeMusic:
    """Unauthenticated live checks to catch YouTube Music schema or API breakages."""

    def test_live_catalog_search_and_metadata_match(self):
        yt = YTMusic()
        tag = SimpleNamespace(
            title="Wonderwall",
            artist="Oasis",
            album=None,
            albumartist=None,
            duration=None,
            filename="Wonderwall.mp3",
            filepath="/tmp/Wonderwall.mp3",
        )

        results = core.execute_search(yt, "Wonderwall Oasis", scope="catalog", limit=10)
        assert isinstance(results, list)
        assert len(results) > 0

        songs = [r for r in results if core.is_song_candidate(r)]
        assert len(songs) > 0, f"No song candidates parsed from live search: {results[:2]}"

        first = songs[0]
        assert first.get("videoId")
        assert first.get("title")
        assert core.extract_song_artists(first)

        matched = core.search_song_for_tag(yt, tag, scope="catalog", limit=10)
        assert matched is not None
        assert matched.get("videoId")

    def test_live_get_public_playlist_tracks_schema(self):
        yt = YTMusic()
        playlist_results = yt.search("Top 100 Songs", filter="playlists", limit=5)
        playlist_ids = [
            p["browseId"]
            for p in playlist_results
            if isinstance(p, dict) and p.get("browseId")
        ]
        assert len(playlist_ids) > 0, f"Could not discover a public playlist: {playlist_results[:2]}"

        playlist = yt.get_playlist(playlist_ids[0], limit=5)
        assert isinstance(playlist, dict)
        assert "tracks" in playlist
        assert isinstance(playlist["tracks"], list)
        assert len(playlist["tracks"]) > 0

        track = playlist["tracks"][0]
        assert track.get("title")
        # Ensure yootto's helper extractors work cleanly on real playlist track payloads
        artists = core.extract_song_artists(track)
        album = core.extract_song_album(track)
        assert isinstance(artists, list)
        assert isinstance(album, str)
