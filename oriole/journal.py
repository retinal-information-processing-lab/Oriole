"""What happened, kept on disk next to the config: every line of the log, dated (the journal, to read again after a
problem on the rig), and the tracebacks of internal errors."""
from __future__ import annotations

import datetime as _dt
import os
import traceback

from .config import DEFAULT_CONFIG_PATH

PATH = DEFAULT_CONFIG_PATH.parent / "oriole-tcp-journal.log"      # every line of the log, dated (this version)
MAX_BYTES = 5_000_000           # a journal this big is started again when Oriole opens (the old one kept as .old)
ERRORS_PATH = DEFAULT_CONFIG_PATH.parent / "oriole.log"         # tracebacks of internal errors


def start(title: str):
    """A line where this run starts; a journal grown too big kept aside as .old."""
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        if PATH.exists() and PATH.stat().st_size > MAX_BYTES:
            os.replace(PATH, PATH.with_name(PATH.name + ".old"))
        with open(PATH, "a", encoding="utf-8") as f:
            f.write(f"\n{_dt.datetime.now():%Y-%m-%d %H:%M:%S}  ----- {title} opens\n")
    except OSError:
        pass


def write(when: _dt.datetime, level: str, text: str):
    try:
        with open(PATH, "a", encoding="utf-8") as f:
            f.write(f"{when:%Y-%m-%d %H:%M:%S}  {level:5}  {text}\n")
    except OSError:
        pass


def write_error(kind, value, tb):
    """The traceback of an exception no slot caught, in ERRORS_PATH."""
    try:
        ERRORS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(ERRORS_PATH, "a", encoding="utf-8") as f:
            f.write(f"{_dt.datetime.now():%Y-%m-%d %H:%M:%S}\n{''.join(traceback.format_exception(kind, value, tb))}")
    except OSError:
        pass
