# USDB Downloader

[![Build](https://github.com/ngoc-quoc-huynh/usdb_downloader/actions/workflows/usdb_downloader.yml/badge.svg?branch=main)](https://github.com/ngoc-quoc-huynh/usdb_downloader/actions/workflows/usdb_downloader.yml)
[![Version](https://img.shields.io/github/v/tag/ngoc-quoc-huynh/usdb_downloader?sort=semver&label=version)](CHANGELOG.md)
[![Python](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Fngoc-quoc-huynh%2Fusdb_downloader%2Fmain%2Fpyproject.toml)](pyproject.toml)
[![License](https://img.shields.io/github/license/ngoc-quoc-huynh/usdb_downloader)](LICENSE)

Turn [USDB](https://usdb.animux.de/) song files into karaoke folders for
UltraStar Deluxe. The downloader fetches audio and video from YouTube and
keeps the original lyrics and timing.

## Start here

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
   longest. At the end, a summary lists:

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
- **Cover art** is optional. Follow the printed search link and save the image
  as `Artist - Song.jpg` in the same folder.

Run the same command after editing lyrics or timing. Unchanged media is
reused. To force a fresh download, remove `.usdb-media.sha256` from that
song’s output folder.

## Run without Docker

Install [uv](https://docs.astral.sh/uv/getting-started/installation/),
Python 3.15 or newer, and [FFmpeg](https://ffmpeg.org/) with libx265 and
MP3 encoding support. Use the same input and output folders as above.

The bundled JavaScript runtime, [Deno](https://deno.com/), is not available
for Windows on ARM or Alpine Linux. Use Docker on those systems.

```sh
uv run usdb-downloader
```

Set `INPUT_DIR` and `OUTPUT_DIR` to use different folders for local runs.

[Contributing](CONTRIBUTING.md) · [License](LICENSE)
