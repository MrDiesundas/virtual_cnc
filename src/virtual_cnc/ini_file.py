"""Write one value into an INI file, keeping every other line and comment.

Used by cnc_settings.py and by first_start.py, which runs before cnc_settings may
be imported (it reads the folders at import)."""

from __future__ import annotations

import re
from pathlib import Path


def set_ini_value(path: Path, section: str, key: str, value: str, comment: str = "") -> None:
    """Set key = value in [section] of an INI file, keeping every other line and
    comment. A missing key goes at the end of its section, a missing section (with
    the optional comment line) at the end of the file."""
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    header = re.compile(r"^\s*\[(.+?)\]\s*$")
    entry = re.compile(rf"^\s*{re.escape(key)}\s*[=:]", re.IGNORECASE)
    in_section = False
    replaced = False
    section_end: int | None = None
    for index, line in enumerate(lines):
        match = header.match(line)
        if match:
            if in_section:
                break
            in_section = match.group(1).strip().lower() == section.lower()
            if in_section:
                section_end = index + 1
            continue
        if in_section:
            if entry.match(line):
                lines[index] = f"{key} = {value}"
                replaced = True
                break
            if line.strip():
                section_end = index + 1
    if not replaced:
        if section_end is not None:
            lines.insert(section_end, f"{key} = {value}")
        else:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ([""] if lines else []) + [f"[{section}]"]
            lines += [f"# {comment}"] if comment else []
            lines.append(f"{key} = {value}")
    path.parent.mkdir(parents=True, exist_ok=True)  # e.g. %LOCALAPPDATA%\VirtualCNC
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
