"""Permet `python3 -m vigie.dashboard`."""

import sys

from .app import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[:1]))
