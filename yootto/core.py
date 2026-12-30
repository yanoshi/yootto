"""
yootto is tiny YouTube Music unofficial uploader.
"""

import datetime
import functools
import json
import logging
import os
import platform
import re
import time
import unicodedata
import urllib.parse
from pathlib import Path

import fire
import requests
import ytmusicapi
from tinytag import TinyTag
from tqdm import tqdm
from ytmusicapi import YTMusic
from ytmusicapi.enums import ResponseStatus

TARGET_EXT = (".flac", ".m4a", ".mp3", ".ogg", ".wma")
VALID_SEARCH_SCOPES = ("uploads", "library", "catalog")


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def load_conf(conf_path=""):
  default_conf = {
    "auth_file_path": "headers_auth.json",
    "auto_create_playlist_format": "Upload List (%Y/%m/%d %H:%M:%S)",
  }

  resolved_path = conf_path if conf_path else os.path.expanduser("~/.yootto/config.json")
  conf = default_conf.copy()

  if not os.path.exists(resolved_path):
    os.makedirs(os.path.dirname(os.path.abspath(resolved_path)), exist_ok=True)
    try:
      with open(resolved_path, "w", encoding="utf-8") as f:
        json.dump(default_conf, f, indent=2)
    except OSError as e:
      logger.warning("Could not write default config file: %s", e)
  else:
    try:
      with open(resolved_path, "r", encoding="utf-8") as f:
        loaded = json.load(f)
      if isinstance(loaded, dict):
        conf.update(loaded)
    except json.JSONDecodeError as e:
      logger.fatal("JSONDecodeError: %s", e)
    except OSError as e:
      logger.fatal("Could not read config file: %s", e)

  basedir = os.path.dirname(os.path.abspath(resolved_path))
  if not Path(conf["auth_file_path"]).is_absolute():
    conf["auth_file_path"] = os.path.join(basedir, conf["auth_file_path"])

  return conf


def normalize_text(text):
  if not text:
    return ""
  normalized = unicodedata.normalize("NFKC", str(text))
  return re.sub(r"\s+", " ", normalized).strip().casefold()


def extract_song_artists(song):
  artists = song.get("artists")
  if not artists:
    return []
  result = []
  for artist in artists:
    if isinstance(artist, dict):
      name = artist.get("name")
      if name:
        result.append(str(name))
    elif isinstance(artist, str) and artist:
      result.append(artist)
  return result


def extract_song_album(song):
  album = song.get("album")
  if isinstance(album, dict):
    return album.get("name") or ""
  if isinstance(album, str):
    return album
  return ""


def is_song_candidate(song):
  if not isinstance(song, dict):
    return False
  if not song.get("videoId"):
    return False
  result_type = song.get("resultType")
  if result_type is not None and result_type != "song":
    return False
  return True


def score_song_match(song, tag):
  """
  Score how well a YouTube Music song dictionary matches a local file's metadata tag.
  Returns an integer score (higher is better), or None if it does not match.
  """
  if not is_song_candidate(song):
    return None

  cand_title = normalize_text(song.get("title"))
  if not cand_title:
    return None

  raw_tag_title = getattr(tag, "title", None)
  raw_tag_filename = getattr(tag, "filename", None)
  tag_title = normalize_text(raw_tag_title)
  tag_filename = normalize_text(raw_tag_filename)
  tag_stem = normalize_text(Path(raw_tag_filename).stem) if raw_tag_filename else ""

  # 1. Title matching (required)
  title_match_type = None
  if tag_title and cand_title == tag_title:
    title_match_type = "title"
  elif not tag_title and cand_title in (tag_filename, tag_stem):
    title_match_type = "filename"
  elif tag_filename and cand_title == tag_filename:
    title_match_type = "filename_fallback"
  else:
    return None

  score = 100 if title_match_type == "title" else 60
  if title_match_type == "title" and song.get("title") == raw_tag_title:
    score += 10

  # 2. Artist matching
  raw_tag_artist = getattr(tag, "artist", None)
  tag_artist = normalize_text(raw_tag_artist)
  tag_albumartist = normalize_text(getattr(tag, "albumartist", None))
  raw_cand_artists = extract_song_artists(song)
  cand_artists = [a for a in (normalize_text(name) for name in raw_cand_artists) if a]

  tag_album = normalize_text(getattr(tag, "album", None))
  cand_album = normalize_text(extract_song_album(song))

  if title_match_type == "title":
    if tag_artist and cand_artists:
      cand_joined = " ".join(cand_artists)
      if tag_artist in cand_artists:
        score += 50
        if raw_tag_artist in raw_cand_artists:
          score += 5
      elif tag_albumartist and tag_albumartist in cand_artists:
        score += 40
      elif all(a in tag_artist for a in cand_artists) or tag_artist in cand_joined:
        score += 30
      else:
        return None
    elif not tag_artist and not cand_artists:
      score += 20
    elif not tag_artist and cand_artists:
      if tag_albumartist and tag_albumartist in cand_artists:
        score += 40
      else:
        score += 5
    else:
      # Local file has artist metadata, but candidate has no artist metadata.
      # Reject if both have album metadata that clearly disagrees.
      if tag_album and cand_album and tag_album != cand_album and tag_album not in cand_album and cand_album not in tag_album:
        return None
      score += 5

  # 3. Album tie-breaker
  if tag_album and cand_album:
    if tag_album == cand_album:
      score += 25
    elif tag_album in cand_album or cand_album in tag_album:
      score += 10

  # 4. Duration tie-breaker
  tag_duration = getattr(tag, "duration", None)
  cand_duration = song.get("duration_seconds")
  if tag_duration is not None and cand_duration is not None:
    try:
      diff = abs(float(tag_duration) - float(cand_duration))
      if diff <= 2.0:
        score += 15
      elif diff <= 5.0:
        score += 8
    except (TypeError, ValueError):
      pass

  return score


def compare_online_to_file(song, tag):
  return score_song_match(song, tag) is not None


def find_best_match(candidates, tag):
  best_song = None
  best_score = None
  for song in candidates:
    score = score_song_match(song, tag)
    if score is not None and (best_score is None or score > best_score):
      best_song = song
      best_score = score
  return best_song


def build_search_queries(tag):
  """
  Build an ordered, deduplicated list of search queries from a local file's metadata tag.
  """
  title = (getattr(tag, "title", None) or "").strip()
  artist = (getattr(tag, "artist", None) or "").strip()
  albumartist = (getattr(tag, "albumartist", None) or "").strip()
  filename = (getattr(tag, "filename", None) or "").strip()
  stem = Path(filename).stem.strip() if filename else ""

  candidates = []
  if title:
    if artist:
      candidates.append(f"{title} {artist}")
    candidates.append(title)
    if albumartist and albumartist != artist:
      candidates.append(f"{title} {albumartist}")
  else:
    if stem and artist:
      candidates.append(f"{stem} {artist}")
    if stem:
      candidates.append(stem)
    if filename and filename != stem:
      candidates.append(filename)

  queries = []
  seen = set()
  for q in candidates:
    if q and q not in seen:
      queries.append(q)
      seen.add(q)
  return queries


def execute_search(ytmusic, query, scope="uploads", limit=20):
  if scope == "uploads":
    # ytmusicapi forbids passing filter when scope='uploads'
    return ytmusic.search(query, scope="uploads", limit=limit)
  if scope == "library":
    return ytmusic.search(query, filter="songs", scope="library", limit=limit)
  if scope == "catalog":
    return ytmusic.search(query, filter="songs", limit=limit)
  raise ValueError(
    "Invalid scope '{}'. Choose one of: {}".format(scope, ", ".join(VALID_SEARCH_SCOPES))
  )


def search_song_for_tag(ytmusic, tag, scope="uploads", limit=20, query_cache=None):
  queries = build_search_queries(tag)
  for query in queries:
    if query_cache is not None and query in query_cache:
      results = query_cache[query]
    else:
      results = execute_search(ytmusic, query, scope=scope, limit=limit)
      if query_cache is not None:
        query_cache[query] = results

    matched = find_best_match(results, tag)
    if matched is not None:
      return matched

  return None


def get_tag_from_file(path):
  obj = TinyTag.get(path)
  obj.filename = os.path.basename(path)
  obj.filepath = os.path.abspath(path)
  return obj


def load_playlist(playlist_path, encoding="utf_8"):
  ret = []
  basedir = os.path.dirname(os.path.abspath(playlist_path))
  try:
    with open(playlist_path, "r", encoding=encoding) as fileobj:
      for raw_line in fileobj:
        line = raw_line.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
          continue
        if not Path(line).is_absolute():
          if platform.system() == "Windows":
            line = line.replace("/", "\\")
          else:
            line = line.replace("\\", "/")
          line = os.path.join(basedir, line)
        try:
          ret.append(get_tag_from_file(line))
        except Exception as e:
          logger.warning("Could not load track '%s': %s", line, e)
  except Exception as e:
    logger.fatal("Playlist load error: %s", e)
    return []

  return ret


def get_music_file(path):
  abs_path = os.path.abspath(path)

  if os.path.isdir(abs_path):
    files = [
      str(p)
      for p in Path(abs_path).rglob("*")
      if p.is_file() and p.suffix.lower() in TARGET_EXT
    ]
    files.sort()
    return files

  return [abs_path]


class Upload(object):
  """
  Upload audio file or playlist file.
  """

  def __init__(self, conf=""):
    """
    :param conf: Config file path
    """
    self._conf_path = conf

  def _resolve_conf(self, conf=""):
    return load_conf(conf or self._conf_path)

  def music(self, path="./", disable_create_playlist=False, conf=""):
    """
    Upload audio file.

    :param path: An audio file path or directory path including audio files. (default value: "./")
    :param disable_create_playlist: Disable auto create playlist function.
    :param conf: Optional config file path override.
    """
    conf_data = self._resolve_conf(conf)

    try:
      s = requests.Session()
      s.request = functools.partial(s.request, timeout=120)
      ytmusic = YTMusic(conf_data["auth_file_path"], requests_session=s)
    except Exception as identifier:
      return "Can not connect YouTube Music API: {}".format(identifier)

    files = get_music_file(path)

    print("{} files found".format(len(files)))
    print("Start upload...")

    success_cnt, conflict_cnt, error_cnt = 0, 0, 0
    tags = []
    for f in tqdm(files):
      try:
        while True:
          ret = ytmusic.upload_song(f)
          if isinstance(ret, requests.Response) and ret.status_code == 409:
            print("Conflicted upload {}".format(f))
            conflict_cnt += 1
          elif isinstance(ret, requests.Response) and ret.status_code == 503:
            print("YouTube Music say 503...Suspending 15 sec...")
            time.sleep(15)
            continue
          elif ret == ResponseStatus.SUCCEEDED or ret == "STATUS_SUCCEEDED":
            tags.append(get_tag_from_file(f))
            success_cnt += 1
          else:
            print("Error upload {f} / {err}".format(f=f, err=ret))
            error_cnt += 1
          break
      except Exception as e:
        print("Error upload {}: {}".format(f, e))
        error_cnt += 1
        return "success: {suc} / fail: {err}".format(suc=success_cnt, err=error_cnt)

    if not disable_create_playlist and len(tags) > 0:
      all_len = len(tags)
      processed_cnt = 0
      retry_cnt = 0
      used_video_ids = set()

      while all_len > processed_cnt:
        print("waiting... ({n}/{all})".format(n=processed_cnt, all=all_len))
        time.sleep(10)
        songs = ytmusic.get_library_upload_songs(max(all_len * 2, 25), "recently_added")
        last_cnt = processed_cnt

        available_songs = [s for s in songs if s.get("videoId") not in used_video_ids]
        for t in tags:
          if hasattr(t, "video_id"):
            continue
          matched = find_best_match(available_songs, t)
          if matched is None:
            continue

          t.video_id = matched["videoId"]
          used_video_ids.add(t.video_id)
          available_songs = [s for s in available_songs if s.get("videoId") != t.video_id]
          processed_cnt += 1

        if last_cnt == processed_cnt:
          retry_cnt += 1
        else:
          retry_cnt = 0

        if retry_cnt > 30:
          logger.error("Can not get meta data for all uploaded songs. Matched %d/%d", processed_cnt, all_len)
          break

      video_ids = [t.video_id for t in tags if hasattr(t, "video_id") and t.video_id]
      if len(video_ids) > 0:
        title = datetime.datetime.now().strftime(conf_data["auto_create_playlist_format"])
        res = ytmusic.create_playlist(
          title,
          "Auto created by yootto",
          "PRIVATE",
          video_ids,
        )

        if isinstance(res, str):
          print("Playlist created: {}".format(title))
        else:
          logger.error("Failed to create auto playlist: %s", res)

    return "success: {suc} / fail: {err}".format(suc=success_cnt, err=error_cnt)

  def playlist(
    self,
    title,
    path,
    description="Created by yootto",
    encoding="utf_8",
    scope="uploads",
    search_limit=20,
    conf="",
  ):
    """
    Upload playlist file (.m3u, .m3u8) by searching YouTube Music with local file metadata.

    :param title: Playlist title
    :param path: A playlist file path
    :param description: Playlist description (default value: "Created by yootto")
    :param encoding: Character encoding used in playlist file (default value: "utf_8")
    :param scope: Search scope: "uploads" (default), "library", or "catalog"
    :param search_limit: Max number of search results fetched per query (default value: 20)
    :param conf: Optional config file path override.
    """
    normalized_scope = (scope or "catalog").lower()
    if normalized_scope not in VALID_SEARCH_SCOPES:
      return "Invalid scope '{}'. Choose one of: {}".format(
        scope, ", ".join(VALID_SEARCH_SCOPES)
      )

    conf_data = self._resolve_conf(conf)

    try:
      ytmusic = YTMusic(conf_data["auth_file_path"])
    except Exception as identifier:
      return "Can not connect YouTube Music API: {}".format(identifier)

    playlist = load_playlist(path, encoding)
    if len(playlist) == 0:
      return "Can not read playlist or playlist does not have tracks."

    print("Searching tracks (scope: {})...".format(normalized_scope))
    query_cache = {}
    video_ids = []

    for track in tqdm(playlist):
      try:
        matched = search_song_for_tag(
          ytmusic,
          track,
          scope=normalized_scope,
          limit=search_limit,
          query_cache=query_cache,
        )
      except Exception as e:
        logger.warning("Search failed for '%s': %s", track.filename, e)
        matched = None

      if matched is None:
        print(
          "Error: '{}' is not found in YouTube Music (title='{}', artist='{}')".format(
            track.filename,
            track.title or "",
            track.artist or "",
          )
        )
        continue

      video_ids.append(matched["videoId"])

    if len(video_ids) == 0:
      return "No matching songs found. Playlist was not created."

    res = ytmusic.create_playlist(
      title,
      description,
      "PRIVATE",
      video_ids,
    )
    if isinstance(res, str):
      return "Playlist created: {} ({}/{} tracks)".format(title, len(video_ids), len(playlist))

    return "Failed: {}".format(res)


class Download(object):
  """
  Download playlist file.
  """

  def __init__(self, conf=""):
    """
    :param conf: Config file path
    """
    self._conf_path = conf

  def _resolve_conf(self, conf=""):
    return load_conf(conf or self._conf_path)

  def playlist(self, url, music_path, output_path, encoding="utf_8", conf=""):
    """
    Download playlist (output to m3u8 playlist file)

    :param url: Playlist url (ex: https://music.youtube.com/playlist?list=xxxxxxxxxxxxxxxxxxxxxxxxxxx)
    :param music_path: A music folder path (ex: /music/dir/path/)
    :param output_path: Output playlist file path (ex: hogehoge.m3u8)
    :param encoding: Character encoding used in playlist file (default value: "utf_8")
    :param conf: Optional config file path override.
    """
    conf_data = self._resolve_conf(conf)

    try:
      ytmusic = YTMusic(conf_data["auth_file_path"])
    except Exception as identifier:
      return "Can not connect YouTube Music API: {}".format(identifier)

    parsed = urllib.parse.urlparse(url)
    query = urllib.parse.parse_qs(parsed.query)
    if "list" not in query:
      return "Can not parse url"

    songs = ytmusic.get_playlist(query["list"][0], limit=None)["tracks"]
    files = get_music_file(music_path)

    print("Scan files...")
    tags = {}
    for f in tqdm(files):
      try:
        t = get_tag_from_file(f)

        artist = t.artist if t.artist else "-"
        album = t.album if t.album else "-"
        title = t.title if t.title else t.filename

        if artist not in tags:
          tags[artist] = {}
        if album not in tags[artist]:
          tags[artist][album] = {}

        if title in tags[artist][album] and (tags[artist][album][title].duration or 0) > (t.duration or 0):
          continue

        tags[artist][album][title] = t

      except Exception as e:
        print("Error get music tag: {} ({})".format(f, e))

    print("Write playlist...")
    try:
      with open(output_path, "w", encoding=encoding) as fstr:
        for s in tqdm(songs):
          artists = extract_song_artists(s)
          artist = artists[0] if artists else "-"
          album = extract_song_album(s) or "-"
          title = s.get("title") or "-"

          if artist in tags and album in tags[artist] and title in tags[artist][album]:
            fstr.write(tags[artist][album][title].filepath + "\n")
          else:
            print("Cannot find: {at} / {al} / {tl}".format(at=artist, al=album, tl=title))
    except OSError as e:
      return "Cannot write playlist file...: {}".format(e)

    return "Success: {}".format(output_path)


class Pipeline(object):
  def __init__(self):
    self.upload = Upload()
    self.download = Download()

  def auth(self, header_raw="", conf=""):
    """
    Create browser auth file.

    :param header_raw: If you don't want interactive interface, please set this.
    :param conf: Config file path
    """
    conf_data = load_conf(conf)

    if header_raw != "":
      ytmusicapi.setup(filepath=conf_data["auth_file_path"], headers_raw=header_raw)
    else:
      print("How to get request header -> https://ytmusicapi.readthedocs.io/en/stable/setup/browser.html")
      ytmusicapi.setup(filepath=conf_data["auth_file_path"])

    return "{path} is saved.".format(path=conf_data["auth_file_path"])


def main():
  fire.Fire(Pipeline())


if __name__ == "__main__":
  main()
