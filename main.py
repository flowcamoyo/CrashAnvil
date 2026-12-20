"""Root entry point for the CrashAnvil desktop application."""

from __future__ import annotations

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from src.ui.launcher import main


if __name__ == "__main__":
    raise SystemExit(main())
