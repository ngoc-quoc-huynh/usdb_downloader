# Contributing to USDB Downloader

Read the [code of conduct](CODE_OF_CONDUCT.md) and check existing issues
before [reporting a bug or requesting a feature](https://github.com/ngoc-quoc-huynh/usdb_downloader/issues/new/choose).
Include steps to reproduce bugs and remove secrets from logs.

## Local development

These steps work on Apple Silicon Macs and x64 Linux.

1. Clone the repository and open the project folder.

   ```sh
   git clone https://github.com/ngoc-quoc-huynh/usdb_downloader.git
   cd usdb_downloader
   ```

2. Install [mise](https://mise.jdx.dev/installing-mise.html) and
   [activate it in your shell](https://mise.jdx.dev/getting-started.html).
3. Review [`mise.toml`](mise.toml), then install Python, uv and FFmpeg.

   ```sh
   mise trust
   mise install
   uv run --locked usdb-downloader --help
   ```

Run the [README examples](README.md#download-songs) from the project root.
Prefix each command with `uv run --locked` and use your library's full path instead
of `.`. After pulling updates, run `mise install` again.

Local Make targets and CI use `uv run --locked` to sync dependencies from
`uv.lock` automatically. If you change dependencies in `pyproject.toml`, run
`uv lock` and commit the updated lockfile with your changes.

## Make a change

1. Create a branch from `main` and keep the change focused.
2. Add tests for changed behavior. Use temporary directories, synthetic media
   and mocked downloads.
3. Run the same checks as CI. This checks formatting, lint and types, then
   runs the tests without changing your code.

   ```sh
   make check
   ```

   Use `make fix_style` to apply formatting and simple lint fixes.

4. Open a pull request. Describe the change, how you tested it and any checks
   you skipped.

To update a pinned tool, change its version in `mise.toml`, run `mise lock`
and commit both files. CI installs the exact versions in `mise.lock`.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/)
for final squashed commits: `type: summary` or `type(scope): summary`.

- Keep the summary short and imperative.
- Use `chore(deps)` for routine dependency updates.
- Mark breaking changes with `!` or a `BREAKING CHANGE:` footer.

## License

By contributing to usdb_downloader, you agree that your contributions will be
licensed under the [BSD-3-Clause License](LICENSE).

## Releases (maintainers)

1. Update the version in `pyproject.toml` and `src/usdb_downloader/__init__.py`.
   Run `uv lock`, add the changes to [CHANGELOG.md](CHANGELOG.md) and commit.
2. Push a tag that matches the version, in the form `vX.Y.Z`. GitHub runs
   `make check` on the tagged commit while it builds and tests the Windows
   installer and Mac archive. It creates a draft with both downloads only
   if all checks and builds pass and the changelog has an entry for the tag.
3. Make sure you can provide the source code that the bundled licenses
   require, including for [FFmpeg](https://ffmpeg.org/legal.html) and its
   libraries.
4. On GitHub, open the draft under **Releases**, check the notes and publish it.

To test the builds without a release, open **Actions → Release → Run
workflow** on GitHub and download the files from the run's **Artifacts**.

On an Apple Silicon Mac or Windows x64, run `make portable` to build and
test the download locally. The script needs `sh` and the mise tools. On Windows,
it also needs [Inno Setup 6](https://jrsoftware.org/isinfo.php), and you
can run `sh scripts/build_portable.sh` from Git Bash.
The tested file appears in `dist/`. Only CI tests a full Windows install
and uninstall, because that test replaces your user `PATH`.

The Mac download bundles Jellyfin's FFmpeg and the Windows installer Gyan's, both
pinned in `mise.toml`. When you change one, also update the library licenses in
`scripts/ffmpeg-notices.txt`.
