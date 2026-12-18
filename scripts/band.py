"""Talk to a WHOOP 5.0 over Bluetooth LE and save every byte it sends.

Run from the repository root, with bleak from the optional `ble` dependency group:

    uv run --group ble python scripts/band.py --help

The stages, and what each one sends, are described in `tether.band.cli`.
"""

import sys

from tether.band.cli import main

if __name__ == "__main__":
    sys.exit(main())
