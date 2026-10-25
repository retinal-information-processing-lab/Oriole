"""Small helpers for the lines of the log."""
from __future__ import annotations


def plural(count: int, word: str) -> str:
    """"1 mask", "2 masks"."""
    return f"{count} {word}{'s' if count != 1 else ''}"


def names(paths) -> str:
    """The names of ``paths``, comma separated."""
    return ", ".join(p.name for p in paths)
