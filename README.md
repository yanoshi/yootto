# yootto
yootto(ヨーッと) is tiny YouTube Music unofficial uploader.

Japanese document: [README.ja.md](README.ja.md)

## Features

- Upload from local audio file (follow specifications by YouTube Music): `.flac`, `.m4a`, `.mp3`, `.ogg`, `.wma`
  - When uploaded, auto generate playlist by uploaded songs
- Upload from local playlist file (supports `.m3u`, `.m3u8`)
  - Searches YouTube Music using each local file's metadata and matches tracks to create a playlist (no local song cache required)
- Download playlist on YouTube Music to a m3u8 file (`artist name`, `album name` and `title` must be an exact match)


## Requirements

- Python 3.10 or higher

Using [ytmusicapi](https://github.com/sigma67/ytmusicapi). Thanks for [@sigma67](https://github.com/sigma67).

## Setup

### Install command:

**In posix:**

```
pip install https://github.com/yanoshi/yootto/releases/download/v0.2.0/yootto-0.2.0.tar.gz
```

**In Windows:**

```
python -m pip install https://github.com/yanoshi/yootto/releases/download/v0.2.0/yootto-0.2.0.tar.gz
```

### Setting auth:

At first time, please set browser auth config for YouTube Music (browser authentication is required for upload features).

Please see document about getting "Request headers": https://ytmusicapi.readthedocs.io/en/stable/setup/browser.html

**When using interactive interface:** please run that command and paste "Request headers" and press "Enter, Ctrl-Z, Enter" (Windows) or "Ctrl-D" (macOS/Linux).

```
yootto auth
```

**When running in shell script:** please run that command including "Request Headers".

```
yootto auth --header_raw=`cat << EOS
accept: */*
accept-encoding: gzip, deflate, br
accept-language: ja,en-US;q=0.9,en;q=0.8
authorization: SAPISIDHASH xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
content-length: 832
content-type: application/json
cookie: xxx=xxxxxx;
origin: https://music.youtube.com
referer: https://music.youtube.com
user-agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36
x-goog-authuser: 0
x-goog-visitor-id: xxxxxxxxxxxxxxxxxxxxxxx
x-origin: https://music.youtube.com
EOS
`
```

**Config file:**

Config file is generated automatically.
If you want to change setting file, please see `~/.yootto/config.json`.

Example:

```json
{
  "auth_file_path": "./headers_auth.json",
  "auto_create_playlist_format": "Upload List (%Y/%m/%d %H:%M:%S)"
}
```

NOTE: You can set the config file (`config.json`) from any path using `--conf=XXX` command line option.

## Usage

If you want to see help, please run `yootto --help`.

### Upload songs

**Single file:**

When uploading an audio file, you can set file path.

```
yootto upload music --path="hoge.mp3"
```

**Multi files:**

When uploading many audio files, you can set a directory path including audio files.

```
yootto upload music --path="/music/folder/path/"
```

There is also such an execution method.

```
cd "/music/folder/path/"
yootto upload music
```

NOTE: If you want to disable auto generated playlist, please set `--disable_create_playlist`.

### Upload playlist

You can upload a playlist from a local file. `yootto` reads metadata from each local track, searches YouTube Music, and matches the best candidate to create the playlist.

```
yootto upload playlist --path="playlist.m3u8" --title="PLAYLIST TITLE"
```

**Search scope (`--scope`):**

By default, `yootto` searches only your uploaded songs (`--scope="uploads"`). You can switch the search scope if needed:

- `uploads` (default): Search your uploaded songs only
- `library`: Search songs in your YouTube Music library
- `catalog`: Search the public YouTube Music catalog

```
yootto upload playlist --path="playlist.m3u8" --title="PLAYLIST TITLE" --scope="catalog"
```

You can also adjust the number of search candidates checked per query with `--search_limit=20`.

**When setting character encoding:**

Please use `--encoding=XXX` option. (ex: `--encoding="utf-16-le"`)

### Download playlist

You can download playlist to a m3u8 file.

```
yootto download playlist --url="https://music.youtube.com/playlist?list=xxxxxxxxxxxxxxxxxxxxxxxxxxx" --music_path="/music/dir/path/" --output_path="./hogehoge.m3u8"
```

**When setting character encoding:**

Please use `--encoding=XXX` option. (ex: `--encoding="utf-16-le"`)

## License

MIT
