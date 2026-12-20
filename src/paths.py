from __future__ import annotations

import os
from pathlib import Path
import sys


def resource_path(*parts: str) -> Path:
    """Resolve bundled read-only resources in source and frozen builds."""
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return root.joinpath(*parts)


def writable_data_root() -> Path:
    """Return the directory for persistent app data, outside PyInstaller's temp bundle."""
    if getattr(sys, "frozen", False):
        executable_dir = Path(sys.executable).resolve().parent
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        data_root = Path(local_app_data) / "CrashAnvil" if local_app_data else None
        if data_root is None:
            return executable_dir
        if not data_root.resolve().is_relative_to(executable_dir):
            return data_root
        fallback_root = Path.home() / "AppData" / "Local" / "CrashAnvil"
        if fallback_root.resolve().is_relative_to(executable_dir):
            return fallback_root.with_name("CrashAnvilData")
        return fallback_root
    return Path(__file__).resolve().parents[1]
