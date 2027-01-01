# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/2.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.4.0] - 2027-01-01

### Changed

- Ctrl+C now stops a running download instead of finishing the song first. The summary still lists what was done until then.
- Downloads now exit with code 1 if a song fails or the input folder is missing, and with code 130 after Ctrl+C.
- Songs are now processed in alphabetical order.
- Messages about a missing folder or a failed update check now say what is wrong and what to do.

### Added

- `--check` and `--normalize-only` now show overall progress and estimated time remaining, and list failed songs in the summary.
- Updates now show their download progress.

## [2.3.0] - 2026-12-30

### Changed

- Temporary download failures are retried up to twice. Downloads fail if any fragments are missing.
- Results for song downloads, library checks and updates are easier to read.
- Song files must now be regular files up to 8 MiB. Symbolic links are rejected.

### Added

- Ready-to-run downloads for Windows x64 and Apple Silicon Macs, with FFmpeg and Deno included. The Windows installer makes `usdb-downloader` available in every new terminal.
- New downloads get ReplayGain tags for more consistent playback volume. `--normalize-only` adds these tags to existing songs, including instrumental tracks. Enable ReplayGain in UltraStar Deluxe to use them.
- `--check` finds missing or broken audio and video without changing the library. Add `--deep` to decode all audio and video. Both modes check covers for missing or empty files only.
- `-i` and `-o` set the input and output folders.
- Cover art is now taken from an image beside the song file or from the audio, if available.
- The tool now checks for updates when you download songs. Use `--update` to check right away. The Windows and Mac downloads can install updates and keep the previous version for rollback.
- A warning when two songs use the same YouTube video.

## [2.2.0] - 2026-12-24

### Changed

- Failed songs now show what went wrong, such as a lost connection, a private video or a temporary block by YouTube.
- Videos encode faster in Docker, because all CPU cores are used.
- Audio, video and elapsed time are now shown as a tree while a song is downloading.

### Added

- Deno, which YouTube downloads need, is now installed automatically. It is not available for Windows on ARM or Alpine Linux, so use Docker there.

## [2.1.0] - 2026-12-23

### Added

- Downloads and video encoding now show their progress and estimated time remaining.
- List failed and skipped songs at the end, with the reasons.

## [2.0.0] - 2026-12-20

### Changed

- Videos are now saved as MP4 (HEVC, up to 1080p, no sound) instead of WebM.
- Audio is now saved as M4A (AAC) when available, otherwise as 192 kbps MP3.
- Songs are now processed one at a time, so only one video is encoded at once.
- Parsing songs uses less memory, and YouTube metadata is reused between audio and video downloads.

### Added

- Running the tool again keeps media that is already verified and still applies your lyrics and timing edits.
- If replacing a song fails, the tool tries to restore the old media and song file.
- If YouTube rejects a download link, the tool retries with fresh metadata.

## [1.0.0] - 2026-01-02

### Added

- Initial release of **USDB Downloader**.
- Command-line interface for batch downloading and organizing UltraStar Deluxe songs.
- Automated audio and video downloading from YouTube using `yt-dlp`.
- Automatic cover art search that shows a direct link to find suitable cover art in your browser.
