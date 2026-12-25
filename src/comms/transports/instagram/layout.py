"""How a caption, comment or DM is laid out before it is checked, previewed and sent (R-IG12).

A client's text can lose its spacing on the way here: Windows or Unicode line separators, a
line break written as the two characters ``\\n``, or blank lines that hold spaces (which
Instagram does not show as blank). ``laid_out`` repairs exactly those and never invents a blank
line. The preview shows the result, so what is approved is what is posted.
"""

from __future__ import annotations

import re

__all__ = ["laid_out", "spacing"]

_BREAKS = re.compile("\r\n|[\r\x0b\x0c\x85\u2028\u2029]")
_MANY_BLANK = re.compile(r"\n{4,}")


def laid_out(text: str) -> str:
    text = _BREAKS.sub("\n", text)
    if "\n" not in text:  # escaped twice by the client: no real break survived
        text = text.replace("\\r\\n", "\n").replace("\\n", "\n")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return _MANY_BLANK.sub("\n\n\n", text).strip("\n")


def spacing(text: str) -> tuple[int, int, str | None]:
    """``(lines, paragraphs, warning)``: ``NO_BLANK_LINES`` when a text of several lines has no
    blank line, so it will read as one block."""
    lines = [line for line in text.split("\n") if line]
    paragraphs = sum(1 for block in re.split(r"\n{2,}", text) if block)
    warning = "NO_BLANK_LINES" if len(lines) > 1 and paragraphs == 1 else None
    return len(lines), paragraphs, warning
