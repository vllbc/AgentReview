"""Find optional helpers for apps started through macOS LaunchServices."""

import shutil
import sys
from pathlib import Path


def find_tool(name: str) -> str | None:
    """Prefer the caller's PATH, then common macOS locations without sourcing a shell."""
    found = shutil.which(name)
    if found or sys.platform != "darwin":
        return found
    for folder in (
        Path.home() / ".local/bin",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
    ):
        if binary := shutil.which(str(folder / name)):
            return binary
    return None
