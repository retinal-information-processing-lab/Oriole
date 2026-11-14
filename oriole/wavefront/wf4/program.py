"""Wavefront IV as a program (Windows): its install folder, its settings, starting it, its script folder.

An install is a copy of Wavefront's zip in a folder of its own (E:\\wfdIV_<date>): its ``wfdIV.exe`` is a launcher
that runs the program itself, ``wfdIVCore.dll`` (also the process name). Its licence expires now and then: the core
then fails to start, or is left empty, and Wavefront is installed again in a new folder (the fix is in "Wavefront IV
Errorcode 7536725.pdf" on the desktop).

Every install shares the settings in %APPDATA%\\wfdIV\\wfdIV.ini (a QSettings ini file), read when Wavefront starts
and written when it starts and exits. As tried on the rig, ``[mainSettings] rootPath`` there is the folder it saves
the masks in, and ``[scriptEngine] autoload`` makes it start running the scripts dropped in its ``script`` folder (as
Plerion and Oriole's script version need): both set before Oriole starts it. Its "Tcp server", which Oriole needs, is
not remembered: Oriole ticks it with a script dropped in that folder (drop_script). Closing its window asks to
confirm (a dialog "wfdIVCore", Enter: yes; it then saves its settings): Oriole closes it only when the user switches
to another Wavefront.
"""
from __future__ import annotations

import os
from pathlib import Path

from .. import qtini, winproc

LAUNCHER = "wfdIV.exe"
CORE = "wfdIVCore.dll"
WINDOW_TITLE = "Wavefront Designer IV"      # its main window, open once it is ready
EXIT_DIALOG = "wfdIVCore"                   # the dialog confirming its exit when its window is closed (Enter: yes)
OUTPUT_FOLDER = "GeneratedPhasemasks"       # in the install: where it saves the masks (made by hand: the zip has none)
INI_PATH = Path(os.environ.get("APPDATA", Path.home())) / "wfdIV" / "wfdIV.ini"
INSTALL_ZIP = Path.home() / "Documents" / "wfdIV.ifta2D-181220.00.zip"         # what an install is made from
LICENCE_PDF = Path.home() / "Desktop" / "Wavefront IV Errorcode 7536725.pdf"   # the lab's reinstall procedure
LICENCE_HELP = 'the licence expired? Its fix is in "Wavefront IV Errorcode 7536725.pdf" on the desktop'


def install_problem(folder) -> str | None:
    """What keeps Wavefront from starting from ``folder``, if anything."""
    folder = Path(folder)
    if not (folder / LAUNCHER).is_file():
        return f"no {LAUNCHER} in {folder}"
    core = folder / CORE
    if not core.is_file() or core.stat().st_size == 0:
        return f"{CORE} is missing or empty in {folder}: {LICENCE_HELP}"
    if not (folder / OUTPUT_FOLDER).is_dir():
        return f"no {OUTPUT_FOLDER} folder in {folder}: make it"
    return None


def other_installs(folder) -> list[Path]:
    """The other Wavefront installs next to ``folder`` (wfdIV* folders) that can start."""
    folder = Path(folder)
    if not folder.parent.is_dir():
        return []
    return sorted(p for p in folder.parent.glob("wfdIV*")
                  if p.is_dir() and p.resolve() != folder.resolve() and install_problem(p) is None)


def launch(folder):
    """Start Wavefront from its install folder, detached: it outlives Oriole."""
    winproc.launch(Path(folder) / LAUNCHER)


def prepare(folder, path=None) -> list[str]:
    """Before starting Wavefront from ``folder``: scripts taken from its script folder (where Oriole ticks its Tcp
    server), masks saved in its GeneratedPhasemasks folder. What was changed in its settings."""
    return qtini.write(path or INI_PATH, {("scriptEngine", "autoload"): "true",
                                          ("mainSettings", "rootPath"): str(Path(folder) / OUTPUT_FOLDER)})


def saves_in(path=None) -> str | None:
    """The folder the running Wavefront saves its masks in (written in its settings when it starts)."""
    return qtini.read(path or INI_PATH, "mainSettings", "rootPath")


# ----------------------------------------------------------------------------- script folder
SCRIPT_DIR = "script"               # in the install: Wavefront runs test.js once an empty zdone.js follows it
SCRIPT_NAME, TRIGGER_NAME = "test.js", "zdone.js"


def drop_script(folder, js: str) -> Path:
    """Have Wavefront (started from ``folder``, in auto-load mode) run ``js``: test.js, then the empty zdone.js that
    starts it; Wavefront removes both. The script folder, or OSError (no folder, a script still waiting there)."""
    script_dir = Path(folder) / SCRIPT_DIR
    if not script_dir.is_dir():
        raise FileNotFoundError(f"no {SCRIPT_DIR} folder in {folder}")
    if (script_dir / SCRIPT_NAME).exists():
        raise FileExistsError(f"{script_dir / SCRIPT_NAME} is still waiting there")
    part = script_dir / (SCRIPT_NAME + ".part")
    part.write_text(js, encoding="utf-8")       # written whole, then renamed: never read half written
    os.replace(part, script_dir / SCRIPT_NAME)
    (script_dir / TRIGGER_NAME).write_text("")
    return script_dir


def script_waiting(folder) -> bool:
    """A script dropped in the script folder of ``folder`` is not taken yet."""
    return any((Path(folder) / SCRIPT_DIR / name).exists() for name in (SCRIPT_NAME, TRIGGER_NAME))


def take_back_script(folder):
    """Remove a script Wavefront did not take (not in auto-load mode): the folder left as it was."""
    for name in (SCRIPT_NAME, TRIGGER_NAME, SCRIPT_NAME + ".part"):
        try:
            (Path(folder) / SCRIPT_DIR / name).unlink()
        except FileNotFoundError:
            pass
