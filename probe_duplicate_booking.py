"""Compatibility entry point. Implementation lives in scripts.probe_duplicate_booking."""

import sys

from scripts.probe_duplicate_booking import main


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
