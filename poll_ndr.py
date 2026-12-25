"""Compatibility entry point. Implementation lives in scripts.poll_ndr."""

import sys

from scripts.poll_ndr import main


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
