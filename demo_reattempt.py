"""Compatibility entry point. Implementation lives in scripts.demo_reattempt."""

import sys

from scripts.demo_reattempt import main


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
