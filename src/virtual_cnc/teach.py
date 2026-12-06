"""Teach-in (the Teach button on F2): write the current work position into the program.

A loaded program: the coordinates of the current line are replaced by the current
position (its other words and comments stay). A new program: each Teach adds a G01
line, so a program can be taught by moving the machine in CAD, Teach, moving, Teach...
"""

from __future__ import annotations

import re

AXIS_LETTERS = ("X", "Y", "Z", "A", "B")
AXIS_WORD_RE = re.compile(r"([XYZAB])(\s*)([-+]?(?:\d+\.?\d*|\.\d+))", re.IGNORECASE)
END_RE = re.compile(r"^\s*(?:N\d+\s*)?M0?(?:2|30)\b", re.IGNORECASE)


def format_value(value: float) -> str:
    text = f"{value:.3f}"
    return "0.000" if text == "-0.000" else text


def position_words(values: dict[str, float]) -> str:
    """'X12.000 Y-3.500 Z5.000' in the order X Y Z A B."""
    return " ".join(f"{axis}{format_value(values[axis])}" for axis in AXIS_LETTERS if axis in values)


def _segments(line: str) -> list[tuple[bool, str]]:
    """The line as (is_code, text) parts: comments in ( ) and after ; are not code."""
    parts: list[tuple[bool, str]] = []
    current = ""
    in_comment = False
    for index, char in enumerate(line):
        if not in_comment and char == ";":
            parts.append((True, current))
            parts.append((False, line[index:]))
            return parts
        if not in_comment and char == "(":
            parts.append((True, current))
            current, in_comment = char, True
        elif in_comment and char == ")":
            parts.append((False, current + char))
            current, in_comment = "", False
        else:
            current += char
    parts.append((not in_comment, current))
    return parts


def substitute_coordinates(line: str, values: dict[str, float]) -> str | None:
    """The line with its axis words set to values; axes it lacks are added after its
    last word. None when the line has no axis word (nothing to replace)."""
    found: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        letter = match.group(1).upper()
        if letter not in values:
            return match.group(0)
        found.add(letter)
        return f"{match.group(1)}{format_value(values[letter])}"

    parts = [(code, AXIS_WORD_RE.sub(replace, text) if code else text) for code, text in _segments(line)]
    has_axis = any(code and AXIS_WORD_RE.search(text) for code, text in _segments(line))
    if not has_axis:
        return None
    missing = {axis: value for axis, value in values.items() if axis not in found}
    if missing:
        last = max(index for index, (code, text) in enumerate(parts) if code and text.strip())
        code, text = parts[last]
        stripped = text.rstrip()
        parts[last] = (code, f"{stripped} {position_words(missing)}{text[len(stripped):]}")
    return "".join(text for _code, text in parts)


def taught_line(values: dict[str, float], feed: float | None = None) -> str:
    """A G01 line to the position (with F when given)."""
    line = f"G01 {position_words(values)}"
    return f"{line} F{feed:g}" if feed else line


def new_program(values: dict[str, float], work_offset: str, tool: int | None,
                feed: float) -> list[str]:
    """A new taught program: header, the first G01 line, M30."""
    lines = ["(Taught program)", f"G90 G21 {work_offset}"]
    if tool:
        lines.append(f"T{tool} M6")
    return lines + [taught_line(values, feed), "M30"]


def append_line(lines: list[str], after: int | None) -> int:
    """Line number (1-based) a taught line goes to: after line `after`, else before a
    closing M2/M30, else at the end."""
    if after:
        return min(after, len(lines)) + 1
    for index in range(len(lines) - 1, -1, -1):
        if not lines[index].strip():
            continue
        return index + 1 if END_RE.match(lines[index]) else index + 2
    return 1
