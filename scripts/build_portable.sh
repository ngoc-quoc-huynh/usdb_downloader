#!/bin/sh
exec uv run --isolated --locked --no-dev --python 3.15 --with pyinstaller==6.22.3 \
    python scripts/build_portable.py
