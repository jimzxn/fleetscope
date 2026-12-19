"""Dedicated offline desktop entry point, including Explorer drops on the EXE."""

import sys
from pathlib import Path

from fleetscope.app import main

if __name__ == "__main__":
    args = sys.argv[1:]
    if args and all(Path(arg).suffix.lower() == ".txt" and not arg.startswith("-") for arg in args):
        args = ["--replay", *args]
    raise SystemExit(main(["--review-only", *args]))
