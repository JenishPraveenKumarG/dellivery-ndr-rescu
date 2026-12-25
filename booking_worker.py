"""Compatibility entry point. Implementation lives in app.worker.recovery."""

import sys

from app.worker.recovery import main


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
