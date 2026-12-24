# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/2.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
