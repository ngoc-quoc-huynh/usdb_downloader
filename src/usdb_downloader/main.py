import argparse
import asyncio
import logging
import os
from importlib.metadata import version
from pathlib import Path
from typing import Final

from rich.logging import RichHandler

from usdb_downloader import library
from usdb_downloader.app import App
from usdb_downloader.console import Console, safe_text

logger = logging.getLogger(__name__)

_app_version: Final[str] = version("usdb-downloader")


class _TerminalFormatter(logging.Formatter):
    def formatMessage(self, record: logging.LogRecord) -> str:
        return safe_text(super().formatMessage(record))


def _setup_logging(verbose: bool) -> None:
    if verbose:
        handler = RichHandler()
        handler.setFormatter(_TerminalFormatter(datefmt="[%X]"))
        logging.basicConfig(
            level=logging.INFO,
            handlers=[handler],
        )
    else:
        logging.disable(logging.CRITICAL)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download USDB songs by default. Use -o . for the current folder."
    )
    parser.add_argument(
        "-i",
        "--input-dir",
        default=os.getenv("INPUT_DIR", "./songs/input"),
        metavar="DIR",
        help="USDB text files (INPUT_DIR or ./songs/input)",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        default=os.getenv("OUTPUT_DIR", "./songs/output"),
        metavar="DIR",
        help="Song library (OUTPUT_DIR or ./songs/output)",
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--check",
        action="store_true",
        help="Check songs offline without changing files",
    )
    parser.add_argument(
        "--deep",
        action="store_true",
        help="With --check, fully decode audio and video (slower)",
    )
    modes.add_argument(
        "--normalize-only",
        action="store_true",
        help="Add or repair ReplayGain tags offline",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable verbose logging",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {_app_version}",
        help="Show version information",
    )

    args = parser.parse_args()
    if args.deep and not args.check:
        parser.error("--deep requires --check")
    if not args.output_dir:
        parser.error("Empty output directory. Use '.' for the current directory.")
    if not (args.check or args.normalize_only) and not args.input_dir:
        parser.error("Empty input directory. Use '.' for the current directory.")
    args.output_dir = Path(args.output_dir)
    args.input_dir = Path(args.input_dir)
    return args


def main() -> None:
    args = _parse_args()
    _setup_logging(args.verbose)
    local = args.check or args.normalize_only
    console = Console(local or not args.verbose)

    try:
        if local:
            raise SystemExit(
                library.run(
                    args.output_dir,
                    console,
                    normalize=args.normalize_only,
                    deep=args.deep,
                )
            )
        console.print_header(
            input_dir=args.input_dir,
            output_dir=args.output_dir,
            app_version=_app_version,
        )
        asyncio.run(
            App(
                input_dir=args.input_dir,
                output_dir=args.output_dir,
                console=console,
            ).run()
        )
    except KeyboardInterrupt:
        console.print_interrupt()
        logger.info("Interrupted by user")
        if local:
            raise SystemExit(130) from None
    except Exception as e:
        console.print_failure(f"Application failed: {e}")
        logger.exception("Application failed")
        raise


if __name__ == "__main__":
    main()
