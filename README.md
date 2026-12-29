# USDB Downloader

[![Build](https://github.com/ngoc-quoc-huynh/usdb_downloader/actions/workflows/usdb_downloader.yml/badge.svg?branch=main)](https://github.com/ngoc-quoc-huynh/usdb_downloader/actions/workflows/usdb_downloader.yml)
[![Version](https://img.shields.io/github/v/tag/ngoc-quoc-huynh/usdb_downloader?sort=semver&label=version)](CHANGELOG.md)
[![Python](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Fngoc-quoc-huynh%2Fusdb_downloader%2Fmain%2Fpyproject.toml)](pyproject.toml)
[![License](https://img.shields.io/github/license/ngoc-quoc-huynh/usdb_downloader)](LICENSE)

Turn [USDB](https://usdb.animux.de/) song files into karaoke folders for
UltraStar Deluxe. The downloader fetches audio and video from YouTube and
keeps the original lyrics and timing.

## macOS (Apple Silicon)

For private use on this Mac, install [uv](https://docs.astral.sh/uv/)
and Homebrew FFmpeg, then run these commands from the project root.

```sh
brew install ffmpeg
uv tool install . --python 3.15
usdb-downloader --check -o "$HOME/Music/Karaoke"
```

To take the CLI to another Apple Silicon Mac, run `make portable`.
Copy `dist/usdb-downloader-macos-arm64.tar.gz` to that Mac, then run
these commands from the folder containing the archive.

```sh
mkdir USDB
tar -xzf usdb-downloader-macos-arm64.tar.gz -C USDB
./USDB/usdb-downloader --check -o "$HOME/Music/Karaoke"
```

Keep the executable and its `runtime-v…` folder together. The bundle includes
Python, FFmpeg, FFprobe and Deno. PyInstaller signs it locally without an
Apple Developer account. It is not notarized. macOS may block transferred
copies. If that happens, build locally on the destination Mac.

## Portable Windows CLI (x64)

Download `usdb-downloader-windows-x64.zip` from
[Releases](https://github.com/ngoc-quoc-huynh/usdb_downloader/releases)
when available, or get the artifact from a successful **Portable Windows CLI**
run in GitHub Actions. Extract the entire ZIP into a writable folder.
Keep the EXE and its `runtime-v…` folder together. Python, FFmpeg, FFprobe
and Deno are bundled.

Open PowerShell in your song library. Set the path to the extracted EXE,
then choose the command you need. `-o .` includes the current folder and
its subfolders.

```powershell
$usdb = 'C:\Tools\USDB\usdb-downloader.exe'
```

| Task | PowerShell command |
|---|---|
| Download songs from USDB text files | `& $usdb -i 'C:\USDB' -o .` |
| Check the library quickly | `& $usdb --check -o .` |
| Check for decoding errors | `& $usdb --check --deep -o .` |
| Write missing volume tags | `& $usdb --normalize-only -o .` |
| Check for a CLI update | `& $usdb --update` |

## Update the CLI

When the portable CLI offers an update after a download, press `y` then
Enter to install it, or just Enter to skip. Check again at any time with
`./usdb-downloader --update` on Mac or this command in PowerShell.

```powershell
.\usdb-downloader.exe --update
```

The updater checks the archive against GitHub's SHA-256 digest and runs the
new executable with `--version` before switching. The old executable and runtime stay
available for rollback. You can remove both once the new version works.
Only releases with a matching platform archive qualify. Local Mac builds
are private, so rebuild from updated sources to upgrade them.

Automatic checks run during interactive downloads once per 24 hours per
output folder, tracked by `.usdb-update-check`. Cached-only runs, `--check`
and `--normalize-only` stay offline. Python and Docker installs show the
release link and leave installation to your existing tools.

## Start with Docker

1. From the project root, create the song folders.

   ```sh
   mkdir -p songs/input songs/output
   ```

2. Put your USDB `.txt` files directly in `songs/input/`. Each file needs a
   YouTube ID in its `#VIDEO` line, for example `#VIDEO:v=fWNaR-rxAic`.

3. Run the downloader with Docker Compose.

   ```sh
   docker compose run --rm --build usdb-downloader
   ```

   Progress is shown while it runs. Encoding the video usually takes the
   longest. Temporary connection and server errors during media transfer
   get up to two retries, one second apart. A missing fragment fails the
   download to avoid gaps in the song. At the end, a summary lists:

   - **Failed songs**, with the reason for each.
   - **Skipped** files, which have no valid YouTube ID.

4. Copy the finished folders from `songs/output/` into your UltraStar Deluxe
   songs directory.

## What you get

Each input file becomes one folder. For example, `Artist - Song.txt` produces
the following files.

```text
songs/output/Artist - Song/
├── Artist - Song.txt
├── Artist - Song.m4a
├── Artist - Song.mp4
└── .usdb-media.sha256
```

- **Audio** keeps the original AAC in M4A when available. Otherwise, the
  downloader creates a 192 kbps MP3.
- **Video** is a silent HEVC MP4 up to 1080p. Songs need a compatible WebM
  video stream on YouTube.
- **Cover art** is optional. The downloader keeps same-name artwork in the
  output folder, then looks beside the input text file for a matching
  `.jpg`, `.jpeg` or `.png`, then checks the audio for embedded art.
  New covers are copied unchanged (up to 8 MiB and 16 megapixels).
  If none is usable, follow the search link and save the image under
  the filename in the output song’s `#COVER` line.

Run the same command after editing lyrics or timing. Unchanged media is
reused. To force a fresh download, remove `.usdb-media.sha256` from that
song’s output folder.

## Consistent playback volume

In [UltraStar Deluxe](https://usdx.eu/docs/loudness-normalization/), set
**Tools → Options → Sound → ReplayGain** to **On**. This applies to song
audio. Menu music and sound effects have separate volume controls.

The downloader measures each M4A or MP3 once with FFmpeg and writes track
ReplayGain tags with Mutagen (included with yt-dlp). Playback targets
−18 LUFS. Tracks with high peaks may play quieter to avoid clipping.
Analysis starts as soon as the audio is ready, even if the video is
still encoding. The CLI shows this step and reports the gain in dB
after saving, or tells you when it reuses existing ReplayGain tags.
Tagging leaves the encoded audio and timing unchanged. The downloader
rejects fragmented M4As with unsafe offsets or an `mfra` seek index
before resizing tags. It also rejects ID3 and MP4 tag blocks larger
than 8 MiB plus 64 KiB to bound memory used by embedded artwork.
Existing files stay intact on failure.

For existing downloads, rerun the same command with the original input
files and output folders. Keep `.usdb-media.sha256` in place. Verified
media is reused, and tracks with valid gain and peak tags skip the scan.
Missing or mismatched cache records still trigger a fresh download.

## Check a library before karaoke

Run `uv run usdb-downloader --check` to inspect finished song folders
under the output directory offline. To check a library read-only with Docker:

```sh
docker compose run --rm --build -v "$PWD/songs/output:/app/output:ro" usdb-downloader --check
```

The check reads UTF-8 song headers and uses ffprobe to inspect main
audio, instrumental tracks and video in the same folder. It warns about
missing covers, instrumental or video issues, and missing ReplayGain
tags. Only MP3 and M4A tags are checked. Hidden subfolders and directory
symlinks are skipped. Exit status 1 means a failed check or no songs.
Warnings alone return 0.

For a slower, read-only scan, add `--deep` to `--check`. FFmpeg decodes
the main audio, instrumental and video streams one at a time without
saving media. It stops on a decoding error or after ten minutes per
stream. This can catch damaged frames that a quick check misses. Neither
check verifies lyric timing or playback in UltraStar Deluxe.

The downloader warns when two inputs share a YouTube ID. `--check`
also flags songs referencing the same audio filename in one folder.
These warnings are advisory. Duets and other variants still work.

## Normalize existing songs offline

After reviewing `--check`, run `uv run usdb-downloader --normalize-only`
or `docker compose run --rm --build usdb-downloader --normalize-only`.
This tags MP3 and M4A files in the output directory, including separate
`#INSTRUMENTAL` tracks. It needs no USDB inputs, YouTube IDs or downloads.
Shared tracks are processed once. The command keeps existing valid
tags, lyrics, artwork and videos. If M4A tags appear before the first
track, it moves them after that track so FFmpeg can read them without
another loudness scan. When a downloader cache is present, both media
hashes must match before tagging. Only changes to the main audio update
its hash. Imported songs need no cache.

## Run without Docker

Install [uv](https://docs.astral.sh/uv/getting-started/installation/),
Python 3.15 or newer, and [FFmpeg](https://ffmpeg.org/) with libx265,
MP3 encoding and [ebur128](https://ffmpeg.org/ffmpeg-filters.html#ebur128)
true-peak support. Use the same input and output folders as above.

The bundled JavaScript runtime, [Deno](https://deno.com/), is not available
for Windows on ARM or Alpine Linux. Use Docker on those systems.

```sh
uv run usdb-downloader
```

Use `-i` / `--input-dir` for USDB text files and `-o` / `--output-dir` for
the song library. Each flag overrides its environment variable (`INPUT_DIR`
or `OUTPUT_DIR`). The defaults are `./songs/input` and `./songs/output`.

```sh
uv run usdb-downloader -i "./USDB files" -o "./Karaoke"
```

To run from any folder, install once with `uv tool install .` from the
project root. Then open your song library and use `-o .` to include the
current folder and its subfolders. Offline commands ignore the input folder.

```sh
usdb-downloader --check -o .
usdb-downloader --normalize-only -o .
```
