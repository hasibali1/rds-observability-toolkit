"""Allow ``python -m rds_observability``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
