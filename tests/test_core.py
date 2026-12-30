import json
import unicodedata
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import requests
from ytmusicapi.enums import ResponseStatus

from yootto import core


def make_tag(
    title=None,
    artist=None,
    album=None,
    albumartist=None,
    duration=None,
    filename="track.mp3",
    filepath="/music/track.mp3",
):
    return SimpleNamespace(
        title=title,
        artist=artist,
        album=album,
        albumartist=albumartist,
        duration=duration,
        filename=filename,
        filepath=filepath,
    )


class TestLoadConf:
    def test_creates_default_config_when_missing(self, tmp_path):
        conf_file = tmp_path / "subdir" / "config.json"
        conf = core.load_conf(str(conf_file))

        assert conf_file.exists()
        assert conf["auth_file_path"] == str(tmp_path / "subdir" / "headers_auth.json")
        assert conf["auto_create_playlist_format"] == "Upload List (%Y/%m/%d %H:%M:%S)"
        assert "online_catalog_cache_file_path" not in conf

    def test_reads_existing_config_without_overwriting_and_ignores_legacy_keys(self, tmp_path):
        conf_file = tmp_path / "config.json"
        original = {
            "auth_file_path": "my_auth.json",
            "online_catalog_cache_file_path": "old_cache.json",
            "auto_create_playlist_format": "Custom %Y",
        }
        conf_file.write_text(json.dumps(original), encoding="utf-8")

        conf = core.load_conf(str(conf_file))
        assert conf["auth_file_path"] == str(tmp_path / "my_auth.json")
        assert conf["auto_create_playlist_format"] == "Custom %Y"
        # Original file content should remain intact
        assert json.loads(conf_file.read_text(encoding="utf-8")) == original


class TestMetadataMatching:
    def test_normalize_text_handles_nfkc_and_nfd(self):
        nfd = unicodedata.normalize("NFD", "がっこう　ＡＢＣ")
        assert core.normalize_text(nfd) == "がっこう abc"

    def test_ignores_non_song_results(self):
        tag = make_tag(title="Coldplay", artist="Coldplay")
        artist_result = {"resultType": "artist", "title": "Coldplay", "browseId": "UC123"}
        album_result = {"resultType": "album", "title": "Coldplay", "videoId": "vid1"}
        no_vid = {"resultType": "song", "title": "Coldplay"}

        assert core.score_song_match(artist_result, tag) is None
        assert core.score_song_match(album_result, tag) is None
        assert core.score_song_match(no_vid, tag) is None

    def test_rejects_different_artist_with_same_title(self):
        tag = make_tag(title="Hello", artist="Adele")
        wrong_song = {
            "resultType": "song",
            "videoId": "wrong1",
            "title": "Hello",
            "artists": [{"name": "Lionel Richie"}],
        }
        assert core.score_song_match(wrong_song, tag) is None

    def test_disambiguates_same_title_and_artist_by_album_and_duration(self):
        tag = make_tag(
            title="Lemon",
            artist="米津玄師",
            album="STRAY SHEEP",
            duration=256.2,
        )
        single_ver = {
            "resultType": "song",
            "videoId": "vid_single",
            "title": "Lemon",
            "artists": [{"name": "米津玄師"}],
            "album": {"name": "Lemon"},
            "duration_seconds": 256,
        }
        album_ver = {
            "resultType": "song",
            "videoId": "vid_album",
            "title": "Lemon",
            "artists": [{"name": "米津玄師"}],
            "album": {"name": "STRAY SHEEP"},
            "duration_seconds": 256,
        }
        live_ver = {
            "resultType": "song",
            "videoId": "vid_live",
            "title": "Lemon",
            "artists": [{"name": "米津玄師"}],
            "album": {"name": "STRAY SHEEP"},
            "duration_seconds": 310,
        }

        best = core.find_best_match([single_ver, live_ver, album_ver], tag)
        assert best is not None
        assert best["videoId"] == "vid_album"

    def test_matches_multi_artist_and_string_album(self):
        tag = make_tag(
            title="Song X",
            artist="Artist A feat. Artist B",
            album="My Album",
        )
        cand = {
            "resultType": "song",
            "videoId": "vid_multi",
            "title": "song x",
            "artists": [{"name": "Artist A"}, {"name": "Artist B"}],
            "album": "My Album",
        }
        assert core.score_song_match(cand, tag) is not None

    def test_matches_untagged_file_by_stem_or_filename(self):
        tag = make_tag(title=None, artist=None, filename="01_demo_track.flac")
        cand = {
            "resultType": "song",
            "videoId": "vid_untagged",
            "title": "01_demo_track",
        }
        assert core.score_song_match(cand, tag) is not None

    def test_matches_when_candidate_has_no_artists_and_album_matches(self):
        tag = make_tag(title="Track 1", artist="Artist A", album="Album A")
        cand_same_album = {
            "resultType": "song",
            "videoId": "vid_ok",
            "title": "Track 1",
            "album": {"name": "Album A"},
        }
        cand_diff_album = {
            "resultType": "song",
            "videoId": "vid_bad",
            "title": "Track 1",
            "album": {"name": "Totally Different Album"},
        }
        assert core.score_song_match(cand_same_album, tag) is not None
        assert core.score_song_match(cand_diff_album, tag) is None


class TestSearchAlgorithm:
    def test_build_search_queries_with_full_metadata(self):
        tag = make_tag(title="Wonderwall", artist="Oasis", albumartist="Various Artists")
        assert core.build_search_queries(tag) == [
            "Wonderwall Oasis",
            "Wonderwall",
            "Wonderwall Various Artists",
        ]

    def test_build_search_queries_untagged_file(self):
        tag = make_tag(title="", artist=None, filename="my_song.mp3")
        assert core.build_search_queries(tag) == ["my_song", "my_song.mp3"]

    def test_execute_search_scopes(self):
        yt = MagicMock()
        yt.search.return_value = []

        core.execute_search(yt, "q1", scope="uploads", limit=15)
        yt.search.assert_called_with("q1", scope="uploads", limit=15)

        core.execute_search(yt, "q2", scope="library", limit=10)
        yt.search.assert_called_with("q2", filter="songs", scope="library", limit=10)

        core.execute_search(yt, "q3", scope="catalog", limit=20)
        yt.search.assert_called_with("q3", filter="songs", limit=20)

        with pytest.raises(ValueError):
            core.execute_search(yt, "q4", scope="invalid")

    def test_search_song_for_tag_falls_back_to_title_only(self):
        yt = MagicMock()
        tag = make_tag(title="Blue", artist="Artist A")
        yt.search.side_effect = [
            [],  # "Blue Artist A" returns nothing
            [
                {
                    "resultType": "song",
                    "videoId": "vid_blue",
                    "title": "Blue",
                    "artists": [{"name": "Artist A"}],
                }
            ],
        ]

        matched = core.search_song_for_tag(yt, tag, scope="uploads", limit=20)
        assert matched is not None
        assert matched["videoId"] == "vid_blue"
        assert yt.search.call_count == 2
        yt.search.assert_any_call("Blue Artist A", scope="uploads", limit=20)
        yt.search.assert_any_call("Blue", scope="uploads", limit=20)

    def test_search_song_for_tag_uses_in_memory_query_cache(self):
        yt = MagicMock()
        tag = make_tag(title="Blue", artist="Artist A")
        yt.search.return_value = [
            {
                "resultType": "song",
                "videoId": "vid_blue",
                "title": "Blue",
                "artists": [{"name": "Artist A"}],
            }
        ]
        qcache = {}
        m1 = core.search_song_for_tag(yt, tag, scope="uploads", query_cache=qcache)
        m2 = core.search_song_for_tag(yt, tag, scope="uploads", query_cache=qcache)
        assert m1["videoId"] == "vid_blue"
        assert m2["videoId"] == "vid_blue"
        assert yt.search.call_count == 1


class TestUploadPlaylist:
    def test_upload_playlist_searches_and_creates_playlist(self, tmp_path):
        conf_file = tmp_path / "config.json"
        conf_file.write_text(json.dumps({"auth_file_path": "auth.json"}), encoding="utf-8")

        tracks = [
            make_tag(title="Song 1", artist="Artist 1", filename="1.mp3"),
            make_tag(title="Missing Song", artist="Nobody", filename="2.mp3"),
            make_tag(title="Song 2", artist="Artist 2", filename="3.mp3"),
        ]

        mock_yt = MagicMock()

        def fake_search(query, **kwargs):
            if "Song 1" in query:
                return [{"resultType": "song", "videoId": "v1", "title": "Song 1", "artists": [{"name": "Artist 1"}]}]
            if "Song 2" in query:
                return [{"resultType": "song", "videoId": "v2", "title": "Song 2", "artists": [{"name": "Artist 2"}]}]
            return []

        mock_yt.search.side_effect = fake_search
        mock_yt.create_playlist.return_value = "PL_CREATED_ID"

        with patch("yootto.core.YTMusic", return_value=mock_yt), patch(
            "yootto.core.load_playlist", return_value=tracks
        ):
            uploader = core.Upload(conf=str(conf_file))
            result = uploader.playlist(title="My List", path="dummy.m3u8", scope="uploads")

        assert "Playlist created: My List (2/3 tracks)" == result
        mock_yt.create_playlist.assert_called_once_with(
            "My List", "Created by yootto", "PRIVATE", ["v1", "v2"]
        )

    def test_upload_playlist_does_not_create_empty_playlist(self, tmp_path):
        conf_file = tmp_path / "config.json"
        conf_file.write_text(json.dumps({"auth_file_path": "auth.json"}), encoding="utf-8")

        mock_yt = MagicMock()
        mock_yt.search.return_value = []

        with patch("yootto.core.YTMusic", return_value=mock_yt), patch(
            "yootto.core.load_playlist", return_value=[make_tag(title="Nope", artist="None")]
        ):
            uploader = core.Upload(conf=str(conf_file))
            result = uploader.playlist(title="Empty", path="dummy.m3u8")

        assert "not created" in result
        mock_yt.create_playlist.assert_not_called()

    def test_upload_playlist_invalid_scope(self, tmp_path):
        conf_file = tmp_path / "config.json"
        conf_file.write_text(json.dumps({"auth_file_path": "auth.json"}), encoding="utf-8")

        uploader = core.Upload(conf=str(conf_file))
        result = uploader.playlist(title="Test", path="dummy.m3u8", scope="invalid")
        assert "Invalid scope" in result


class TestUploadMusicAndAuth:
    def test_upload_music_handles_response_status_succeeded(self, tmp_path):
        conf_file = tmp_path / "config.json"
        conf_file.write_text(json.dumps({"auth_file_path": "auth.json"}), encoding="utf-8")
        song1 = tmp_path / "a.mp3"
        song2 = tmp_path / "b.mp3"
        song1.write_bytes(b"fake")
        song2.write_bytes(b"fake")

        conflict_resp = requests.Response()
        conflict_resp.status_code = 409

        mock_yt = MagicMock()
        mock_yt.upload_song.side_effect = [ResponseStatus.SUCCEEDED, conflict_resp]

        with patch("yootto.core.YTMusic", return_value=mock_yt), patch(
            "yootto.core.get_tag_from_file", return_value=make_tag(title="A", artist="Art")
        ):
            uploader = core.Upload(conf=str(conf_file))
            result = uploader.music(path=str(tmp_path), disable_create_playlist=True)

        assert result == "success: 1 / fail: 0"
        mock_yt.get_library_upload_songs.assert_not_called()
        mock_yt.create_playlist.assert_not_called()

    def test_upload_music_creates_auto_playlist(self, tmp_path):
        conf_file = tmp_path / "config.json"
        conf_file.write_text(json.dumps({"auth_file_path": "auth.json"}), encoding="utf-8")
        song1 = tmp_path / "a.mp3"
        song2 = tmp_path / "b.mp3"
        song1.write_bytes(b"fake")
        song2.write_bytes(b"fake")

        mock_yt = MagicMock()
        mock_yt.upload_song.side_effect = [ResponseStatus.SUCCEEDED, ResponseStatus.SUCCEEDED]
        mock_yt.get_library_upload_songs.return_value = [
            {"videoId": "v_a", "title": "Song A", "artists": [{"name": "Art"}]},
            {"videoId": "v_b", "title": "Song B", "artists": [{"name": "Art"}]},
        ]
        mock_yt.create_playlist.return_value = "PL_AUTO"

        tags_by_path = {
            str(song1): make_tag(title="Song A", artist="Art", filename="a.mp3"),
            str(song2): make_tag(title="Song B", artist="Art", filename="b.mp3"),
        }

        with patch("yootto.core.YTMusic", return_value=mock_yt), patch(
            "yootto.core.get_tag_from_file", side_effect=lambda p: tags_by_path[p]
        ), patch("yootto.core.time.sleep"):
            uploader = core.Upload(conf=str(conf_file))
            result = uploader.music(path=str(tmp_path), disable_create_playlist=False)

        assert result == "success: 2 / fail: 0"
        mock_yt.create_playlist.assert_called_once()
        args = mock_yt.create_playlist.call_args[0]
        assert args[3] == ["v_a", "v_b"]

    def test_pipeline_auth_uses_headers_raw_and_has_no_caching(self, tmp_path):
        conf_file = tmp_path / "config.json"
        conf_file.write_text(json.dumps({"auth_file_path": "headers_auth.json"}), encoding="utf-8")

        pipeline = core.Pipeline()
        assert not hasattr(pipeline, "caching")

        with patch("yootto.core.ytmusicapi.setup") as mock_setup:
            res = pipeline.auth(header_raw="cookie: test=1", conf=str(conf_file))

        mock_setup.assert_called_once_with(
            filepath=str(tmp_path / "headers_auth.json"),
            headers_raw="cookie: test=1",
        )
        assert "is saved." in res


class TestFileAndPlaylistHelpers:
    def test_get_music_file_handles_brackets_and_case(self, tmp_path):
        album_dir = tmp_path / "[2026] Best Album"
        album_dir.mkdir()
        f1 = album_dir / "01.MP3"
        f2 = album_dir / "02.flac"
        f3 = album_dir / "cover.jpg"
        for f in (f1, f2, f3):
            f.write_bytes(b"data")

        files = core.get_music_file(str(album_dir))
        assert files == sorted([str(f1), str(f2)])

    def test_load_playlist_handles_bom_blank_lines_crlf_and_comments(self, tmp_path):
        pl = tmp_path / "test.m3u8"
        pl.write_text(
            "\ufeff#EXTM3U\r\n\r\ntrack1.mp3\r\n# comment\r\nmissing.mp3\r\ntrack2.flac\r\n",
            encoding="utf-8",
        )

        def fake_tag(path):
            if path.endswith("missing.mp3"):
                raise FileNotFoundError(path)
            return make_tag(title=path, filename=path)

        with patch("yootto.core.get_tag_from_file", side_effect=fake_tag):
            tracks = core.load_playlist(str(pl), "utf-8")

        assert len(tracks) == 2
        assert tracks[0].title.endswith("track1.mp3")
        assert tracks[1].title.endswith("track2.flac")

    def test_download_playlist_uses_limit_none_and_handles_missing_tags(self, tmp_path):
        conf_file = tmp_path / "config.json"
        conf_file.write_text(json.dumps({"auth_file_path": "auth.json"}), encoding="utf-8")
        music_dir = tmp_path / "music"
        music_dir.mkdir()
        song_file = music_dir / "song.mp3"
        song_file.write_bytes(b"fake")
        out_file = tmp_path / "out.m3u8"

        mock_yt = MagicMock()
        mock_yt.get_playlist.return_value = {
            "tracks": [
                {
                    "title": "My Track",
                    "artists": [{"name": "My Artist"}],
                    "album": {"name": "My Album"},
                }
            ]
        }

        with patch("yootto.core.YTMusic", return_value=mock_yt), patch(
            "yootto.core.get_tag_from_file",
            return_value=make_tag(
                title="My Track",
                artist="My Artist",
                album="My Album",
                duration=None,
                filename="song.mp3",
                filepath=str(song_file),
            ),
        ):
            downloader = core.Download(conf=str(conf_file))
            res = downloader.playlist(
                url="https://music.youtube.com/playlist?list=PL123",
                music_path=str(music_dir),
                output_path=str(out_file),
            )

        assert res == f"Success: {out_file}"
        mock_yt.get_playlist.assert_called_once_with("PL123", limit=None)
        assert out_file.read_text(encoding="utf-8").strip() == str(song_file)
