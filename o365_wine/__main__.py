"""Module entrypoint for `python3 -m o365_wine`."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
