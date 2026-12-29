# Contributing to usdb_downloader

Thank you for your interest in contributing to usdb_downloader! We welcome community contributions to help improve
the package.

## General Guidelines

1. **Read the [code of conduct](CODE_OF_CONDUCT.md)**
    - Familiarize yourself with our expectations for community behavior.
2. **Search existing issues**:
    - Before creating a new issue, check for existing issues to avoid duplicates and keep our issues
      focused.
3. **Be respectful and constructive**:
    - Maintain a positive and respectful tone in all communications. Constructive feedback is essential for a healthy
      community.

## Creating a Pull Request

Before creating a pull request, please follow these steps:

1. **Fork the repository**: Create your own fork and clone it to your local machine.
2. **Create your branch**: Start your new branch from main (e.g., `git checkout -b feature/your-feature`).
3. **Install dependencies**: Ensure all dependencies are installed and up to date.
4. **Add tests**: If you’ve fixed a bug or added new functionality, please include tests.
5. **Run tests**: Ensure the test suite passes before submitting your PR.
6. **Format and analyze your code**: Use tools like `make fix_style` to format your code and check for issues.
7. **Create the pull request**: Submit your PR and include a detailed description of the changes made.
8. **Verify status checks**: Ensure all status checks are passing before finalizing your PR.

## Report a bug

When reporting a bug, please use the provided [template](.github/ISSUE_TEMPLATE/bug.yml) to ensure that
all necessary information is included. This template is designed to guide you through providing the details needed to
understand and address the issue effectively.

- **Application version**: Specify the version of the affected application where you encountered the bug. This helps us understand
  if the issue is version-specific.
- **Description**: Give a clear and detailed description of the bug. The more specific you are, the easier it will be
  for us to understand the issue.
- **Steps to reproduce**: List the steps you took when you encountered the bug. This should be a clear, step-by-step
  process to help us replicate the issue.
- **Expected behavior**: Describe what you expected to happen when you followed the steps above. This helps clarify the
  discrepancy between expected and actual behavior.
- **Additional information**: Provide any other context or information that might be relevant. This could include error
  logs, console output, or conditions under which the bug does not occur.

## Request a feature

When requesting a feature, please use the provided [template](.github/ISSUE_TEMPLATE/feature-request.yml) to ensure
that all necessary information is included. This template is designed to guide you in articulating your suggestion
clearly and effectively.

- **Clearly articulate your request**: Provide a clear and concise description of your request, including how it would
  improve the package.
- **Explain use cases**: Share specific scenarios where your request would be useful.
- **Be open to feedback**: Encourage discussion and be willing to refine your r.

## Portable builds

On Apple Silicon, install Homebrew FFmpeg and run `make portable` from the
repository root. The build uses an isolated uv environment and PyInstaller's
ad-hoc signing. No Developer ID credentials or notarization are required.
It produces `dist/usdb-downloader-macos-arm64.tar.gz` after testing the
upgrade and offline commands. The **Portable macOS CLI** workflow can
test the build manually. Only private repositories run it on version tags
and retain the artifact. It never publishes a Mac release.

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

---

By following these guidelines and utilizing the provided templates, you contribute to a more organized and efficient
process for our community. Your insights and contributions are invaluable in helping us improve the package and create a
better experience for all users. Thank you for your support and dedication!

## License

By contributing to usdb_downloader, you agree that your contributions will be licensed under
the [BSD-3-Clause License](LICENSE).
