# Contributing to USDB Downloader

Read the [code of conduct](CODE_OF_CONDUCT.md) and check existing issues
before opening a [bug report](.github/ISSUE_TEMPLATE/bug.yml) or
[feature request](.github/ISSUE_TEMPLATE/feature-request.yml).
Include steps to reproduce bugs and remove secrets from logs.

## Development

Create a branch from `main`. Install
[mise](https://mise.jdx.dev/installing-mise.html), which provides Python, uv
and FFmpeg. From the repository root, run

```sh
mise trust
mise install
uv sync --locked
uv run usdb-downloader --help
```

Keep changes focused. Add tests for changed behavior using temporary
directories, synthetic media and mocked downloads. Run these checks
before submitting a pull request.

```sh
uv run ruff format src/ tests/ scripts/ --check
uv run ruff check src/ tests/ scripts/
uv run pyright src/ tests/ scripts/
uv run pytest -v --tb=long
```

Describe the change and how you tested it. Mention any skipped checks.

To update a pinned tool, change its version in `mise.toml`, run `mise lock`
and commit both files. CI installs the exact versions in `mise.lock`.

## Portable builds

On Apple Silicon, install Homebrew FFmpeg and run `make portable` from the
repository root. The build uses an isolated uv environment and PyInstaller's
ad-hoc signing. No Developer ID credentials or notarization are required.
It produces `dist/usdb-downloader-macos-arm64.tar.gz` after testing the
offline commands from the extracted archive. Run **Portable macOS CLI**
manually to test the build. Only private repositories run it on
version tags and retain the artifact. It never publishes a Mac release.

### Windows releases

Run **Portable Windows CLI** manually to build a test artifact. By default,
pushing a `v*` tag also builds one. The workflow tests a running Windows
executable upgrading from the ZIP, then runs the offline commands on
synthetic songs.

Before public distribution, review all bundled licenses and arrange access
to the required corresponding sources, including those for the
[FFmpeg build](https://ffmpeg.org/legal.html). Set the repository Actions
variable `WINDOWS_RELEASES` to `true` to move the automatic build from tag
pushes to stable GitHub Releases. Publishing a release with a tag matching
`v<project version>` then builds, tests and attaches
`usdb-downloader-windows-x64.zip` once. The workflow never creates a release
or replaces an existing asset.

## Commit messages

Follow [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/) for final squashed
commits, using `type: summary` or `type(scope): summary`. Keep summaries short and imperative; add a
scope when it helps identify the concern. Use `chore(deps)` for routine dependency upgrades. Mark
breaking changes with `!` after the type or scope, or with a `BREAKING CHANGE:` footer.

## License

By contributing to usdb_downloader, you agree that your contributions will be licensed under
the [BSD-3-Clause License](LICENSE).
