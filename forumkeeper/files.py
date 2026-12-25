"""Writing files so that a crash, a power cut or a virus scanner cannot leave half a file behind."""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path


def write(path: Path, content: str | bytes) -> None:
    """Writes under another name first, so there is always either the old file or the new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    with open(part, "wb") as f:
        f.write(content.encode("utf-8") if isinstance(content, str) else content)
        f.flush()
        os.fsync(f.fileno())
    replace(part, path)


def copy(source: Path, path: Path) -> None:
    """Like write, for a file that is here already and may be too big to hold in memory."""
    part = path.with_name(path.name + ".part")
    with open(source, "rb") as old, open(part, "wb") as new:
        shutil.copyfileobj(old, new)
        new.flush()
        os.fsync(new.fileno())
    replace(part, path)


def replace(part: Path, path: Path) -> None:
    for wait in (0.05, 0.1, 0.2, 0.4, 0.8, 1.6, 0):
        try:
            os.replace(part, path)
            return
        except PermissionError:         # a virus scanner or a sync program is looking at the file
            if not wait:
                raise
            time.sleep(wait)


def mark_as_foreign(path: Path) -> None:
    """Tells Windows that a file came from the internet, as browsers do, so that it asks before it runs one."""
    if os.name == "nt":
        try:
            with open(f"{path}:Zone.Identifier", "w") as f:
                f.write("[ZoneTransfer]\nZoneId=3\n")
        except OSError:             # a disk that cannot keep such notes, like most USB sticks
            pass


def clean(name: str, longest: int) -> str:
    """A name that Windows, macOS and Linux accept."""
    name = re.sub(r'[\x00-\x1f\x7f-\x9f<>:"/\\|?*\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff\ud800-\udfff]', " ", name)
    return " ".join(name.split())[:longest].strip(" .")
