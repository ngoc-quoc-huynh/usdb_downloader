# USDB Downloader

[![Build](https://github.com/ngoc-quoc-huynh/usdb_downloader/actions/workflows/usdb_downloader.yml/badge.svg?branch=main)](https://github.com/ngoc-quoc-huynh/usdb_downloader/actions/workflows/usdb_downloader.yml)
[![Version](https://img.shields.io/github/v/tag/ngoc-quoc-huynh/usdb_downloader?sort=semver&label=version)](CHANGELOG.md)
[![Python](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2Fngoc-quoc-huynh%2Fusdb_downloader%2Fmain%2Fpyproject.toml)](pyproject.toml)
[![License](https://img.shields.io/github/license/ngoc-quoc-huynh/usdb_downloader)](LICENSE)

Turn [USDB](https://usdb.animux.de/) song files into karaoke folders for
UltraStar Deluxe. The downloader fetches audio and video from YouTube and
keeps the original lyrics and timing.

**Already have songs?** Start with [Check and normalize a library](#check-and-normalize-a-library).
You only need the finished song folders.

## Install

Prefer to run from source? See [Local development](CONTRIBUTING.md#local-development).

### Windows x64

1. Download `usdb-downloader-windows-x64-setup.exe` from
   [Releases][releases] and run it. It needs no administrator rights.
   The file is not signed, so Windows may show a warning. To continue,
   choose **More info → Run anyway**, but only for a file you trust.
2. Open a **new** PowerShell window and check the version.

   ```powershell
   usdb-downloader --version
   ```

To remove the app, uninstall **USDB Downloader** in the Windows settings or
run this command.

```powershell
winget uninstall "USDB Downloader"
```

### macOS (Apple Silicon)

Requires macOS 15 or newer.

1. Download `usdb-downloader-macos-arm64.tar.gz` from [Releases][releases]
   and extract it into a **new folder**. Apple has not checked this
   build. The last command removes the quarantine flag, so only use it for an
   archive you trust.

   ```sh
   mkdir ~/USDB &&
     tar -xf ~/Downloads/usdb-downloader-macos-arm64.tar.gz -C ~/USDB &&
     xattr -dr com.apple.quarantine ~/USDB
   ```

   If your browser already decompressed the archive, use `.tar` instead of
   `.tar.gz`.
2. Set a shortcut. Add the line to `~/.zshrc` to keep it.

   ```sh
   alias usdb-downloader="$HOME/USDB/usdb-downloader"
   ```

[releases]: https://github.com/ngoc-quoc-huynh/usdb_downloader/releases

### Docker

Use Docker Compose on other systems, including Intel Macs and ARM Linux.
[Download the project](https://github.com/ngoc-quoc-huynh/usdb_downloader/archive/refs/heads/main.zip),
extract it and open a terminal in the folder containing `docker-compose.yml`.

Create the input and output folders.

```sh
mkdir -p songs/input songs/output
```

Put your USDB text files in `songs/input`, then run this command to
download songs into `songs/output`.

```sh
docker compose run --rm --build usdb-downloader
```

## Commands

Replace the example paths below with your own.

`-i` is the folder with your USDB text files and `-o` is your song library.
Without them, the app uses `./songs/input` and `./songs/output`. Run
`usdb-downloader --help` to see all options.

## Download songs

1. Put your USDB `.txt` files directly in the input folder. Each file needs a
   YouTube ID, such as `#VIDEO:v=fWNaR-rxAic`.
2. Choose a separate output folder, because downloads can replace files there.
   Keep your originals somewhere else.
3. Run the download.

   ```sh
   usdb-downloader -i ./USDB -o ./Karaoke
   ```

4. Copy the finished song folders into your UltraStar Deluxe songs directory.

**Covers:** to use your own, put `Song.jpg` or `Song.png` beside `Song.txt`
before downloading. If the app finds no cover, open the search link it shows and
save the image in the song folder under the name in `#COVER`.

**Changed lyrics or timing?** Edit the input file and run the download again.
The app reuses the audio and video. To download them again too, delete
`.usdb-media.sha256` from the song folder.

## Check and normalize a library

These commands work offline. Open a terminal in your song library, or replace
`.` with its path.

1. Find missing or broken media without changing your files. Add `--deep` to
   decode the full audio and video. Both modes only check that referenced
   cover files exist and are nonempty.

   ```sh
   usdb-downloader --check -o .
   ```

2. Add volume tags (ReplayGain) so songs play at a similar volume. This updates
   your M4A and MP3 files without reducing quality. New downloads already have
   the tags.

   ```sh
   usdb-downloader --normalize-only -o .
   ```

3. In [UltraStar Deluxe](https://usdx.eu/docs/loudness-normalization/),
   set **Tools → Options → Sound → ReplayGain** to **On**.

For Docker, set `library` to your library's absolute path and run these from
the project root.

```sh
library="$HOME/Music/Karaoke"
docker compose run --rm --build -v "$library:/app/output:ro" usdb-downloader --check
docker compose run --rm --build -v "$library:/app/output:rw" usdb-downloader --normalize-only
```

## Updates

The app checks for a new release once a day when you download songs. To check
yourself, run `usdb-downloader --update`.

- **Windows and macOS:** press `y` then Enter to install.
- **Docker:** download the project again. The Docker commands above rebuild
  the image.

To run the previous version without removing the update, replace `2.3.0`
with your previous version number.

- **Windows (PowerShell):** `& "$env:LOCALAPPDATA\Programs\USDB Downloader\usdb-downloader-v2.3.0.exe"`
- **macOS (Terminal):** `~/USDB/usdb-downloader-v2.3.0`

## Troubleshooting

- **"Could not verify downloaded files"** means the audio or video may have
  changed, a file may be unreadable, or the checksum record may be damaged.
  If you intentionally changed the media, delete `.usdb-media.sha256` from
  the song folder and run `--normalize-only` again.
- **Hidden folders left after a crash or forced quit:** close the app, then
  delete any `.usdb-stage-*` folders. Check that the song plays before deleting
  a `.previous-*` folder, as it may hold your original files.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) to report a bug, suggest a feature or
change the code.
