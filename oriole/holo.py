"""Holographic (SLM) stimulation: Wavefront's field on the image, the phase mask files and folders, whatever the
Wavefront computing them (wavefront).

One phase mask is computed and saved per spot (DHgui GeneratePhaseMasks), under DHgui's names (what Plerion counts);
the masks of a session are moved into its Phasemasks folder, with Pattern_spots.json saying which spot each one is.
Folders are swept only through sweep(), which deletes Wavefront's and Oriole's files and nothing else.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import wavefront
from .calibration import Calibration
from .images import load_gray
from .text import names

PREFIX = "Pattern"                   # DHgui names the mask of spot n Pattern<n> (what Plerion counts)
MASK_SUFFIX = "_000.algoPhp.png"     # Wavefront saves profile <name> as <name>_000.algoPhp.png (+ siblings)
SRC_SUFFIX = "_000.rawSrc.png"       # ... and the pattern it drew for it as <name>_000.rawSrc.png
RECORD_NAME = f"{PREFIX}_spots.json"
# Wavefront's field as it draws it, in µm around its (0, 0) (measured on Wavefront IV's display, rig wfdIV_20261022):
# its 576 px canvas, a square; its diffraction efficiency circles, by %; a cross at the centre
FIELD_HALF_UM = 187.8
EFFICIENCY_RADII_UM = {90: 47.0, 80: 68.4, 70: 86.3, 60: 103.0, 50: 119.6, 40: 137.0, 30: 156.2, 20: 179.0}
CROSS_HALF_UM = 18.0


def mask_name(n: int) -> str:
    return f"{PREFIX}{n}"


# ----------------------------------------------------------------------------- Wavefront's field
def field_fit(x_um: float, y_um: float, diameter_um: float) -> str:
    """Where a spot falls in Wavefront's square: "in", "partly" (cut by its edge) or "out"."""
    far, r = max(abs(x_um), abs(y_um)), diameter_um / 2
    return "in" if far + r <= FIELD_HALF_UM else "out" if far - r >= FIELD_HALF_UM else "partly"


def field_outline() -> list[tuple[str, np.ndarray]]:
    """Wavefront's field as Wavefront draws it, (kind, polyline of (x, y) µm): its square, its 20 % ("outer") and
    90 % ("inner") diffraction efficiency circles, its centre cross."""
    h, c = FIELD_HALF_UM, CROSS_HALF_UM
    t = np.linspace(0, 2 * np.pi, 181)
    circle = np.column_stack([np.cos(t), np.sin(t)])
    return [("square", np.array([(-h, -h), (h, -h), (h, h), (-h, h), (-h, -h)])),
            ("outer", EFFICIENCY_RADII_UM[20] * circle), ("inner", EFFICIENCY_RADII_UM[90] * circle),
            ("cross", np.array([(-c, 0), (c, 0)])), ("cross", np.array([(0, -c), (0, c)]))]


# ----------------------------------------------------------------------------- files
def mask_png(output_dir, profile: str) -> Path:
    return Path(output_dir) / f"{profile}{MASK_SUFFIX}"


def natural_key(path) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", Path(path).name)]


def files_in(folder) -> list[Path]:
    """The files (not the sub-folders) of ``folder``, in natural order."""
    folder = Path(folder)
    return sorted((p for p in folder.iterdir() if p.is_file()), key=natural_key) if folder.is_dir() else []


def available_masks(output_dir) -> list[int]:
    """Numbers n of the Pattern<n>_000.algoPhp.png masks in the folder, in order."""
    rx = re.compile(rf"^{PREFIX}(\d+){re.escape(MASK_SUFFIX)}$")
    return sorted(int(m.group(1)) for p in files_in(output_dir) if (m := rx.match(p.name)))


# ----------------------------------------------------------------------------- sweeping, guarded
class UnsafeSweep(RuntimeError):
    """A folder Oriole refuses to sweep: nothing is deleted."""


SESSION_FOLDER = "Phasemasks"       # made inside the folder chosen for the experiment: the masks of the session
MASK_FILES = re.compile(rf"^({PREFIX}\d+_000\.[\w.]+|{re.escape(RECORD_NAME)})$")


def _sweepable() -> dict[str, list[str | None]]:
    """The only folders a sweep may touch, by lower-case name (the only files it may delete there: MASK_FILES, what
    Wavefront and Oriole write): each Wavefront's own folder, which must lie in its install (its launcher next to it),
    and the session folder (None: anywhere)."""
    folders: dict[str, list[str | None]] = {}
    for v in wavefront.VERSIONS.values():
        if v.OUTPUT_FOLDER and v.LAUNCHER:
            folders.setdefault(v.OUTPUT_FOLDER.lower(), []).append(v.LAUNCHER)
    folders[SESSION_FOLDER.lower()] = [None]
    return folders


SWEEPABLE = _sweepable()
_FOLDER_NAMES = " or ".join(dict.fromkeys([v.OUTPUT_FOLDER for v in wavefront.VERSIONS.values() if v.OUTPUT_FOLDER]
                                          + [SESSION_FOLDER]))


def sweep_rule(folder) -> re.Pattern:
    """The files a sweep may delete in ``folder``. UnsafeSweep unless ``folder`` is an existing GeneratedPhasemasks
    folder of a Wavefront install (or another Wavefront's), or a Phasemasks folder, and not a drive root nor a link."""
    p = Path(folder)
    launchers = SWEEPABLE.get(p.name.lower())
    if not p.is_dir():
        raise UnsafeSweep(f"{p} is not an existing folder")
    if launchers is None:
        raise UnsafeSweep(f"{p} is not a {_FOLDER_NAMES} folder")
    if os.path.ismount(p) or p.parent == p:
        raise UnsafeSweep(f"{p} is a drive root")
    if p.is_symlink() or getattr(os.path, "isjunction", lambda _: False)(p):
        raise UnsafeSweep(f"{p} is a link to another folder")
    if None not in launchers and not any((p.parent / name).is_file() for name in launchers):
        raise UnsafeSweep(f"{p} is not in a Wavefront install (no {' or '.join(launchers)} next to it)")
    return MASK_FILES


def _plain_files(folder) -> list[Path]:
    """The files right inside ``folder``, links and sub-folders left out, in natural order."""
    with os.scandir(folder) as entries:
        return sorted((Path(e.path) for e in entries if e.is_file(follow_symlinks=False)), key=natural_key)


def oriole_files(folder) -> list[Path]:
    """The files of ``folder`` a sweep would delete (Wavefront's and Oriole's); none in a folder it may not sweep."""
    try:
        rule = sweep_rule(folder)
    except UnsafeSweep:
        return []
    return [p for p in _plain_files(folder) if rule.match(p.name)]


@dataclass
class Swept:
    swept: list[str]                # names deleted
    left: list[Path]                # Wavefront's or Oriole's files still there (in use, or written again at once)
    foreign: list[Path]             # anything else: never deleted


def sweep(*folders) -> Swept:
    """Delete Wavefront's and Oriole's files in ``folders`` (SWEEPABLE), and nothing else: only files right inside,
    never a sub-folder. Every folder is checked first (sweep_rule): one refused and nothing at all is deleted."""
    rules = [(folder, sweep_rule(folder)) for folder in folders]
    done = Swept([], [], [])
    for folder, rule in rules:
        for p in _plain_files(folder):
            if not rule.match(p.name):
                done.foreign.append(p)
                continue
            try:
                p.unlink()
                done.swept.append(p.name)
            except OSError:
                pass
    done.left = [p for folder, rule in rules for p in _plain_files(folder) if rule.match(p.name)]
    return done


def sweep_logged(log, *folders, report: bool = True) -> Swept | None:
    """sweep, said in the log ``log(text, level)``: a refused folder (nothing deleted) in red, and None; ``report``:
    the files left alone (not Wavefront's nor Oriole's) too."""
    try:
        done = sweep(*folders)
    except UnsafeSweep as e:
        log(f"refused to sweep: {e}; nothing deleted", "error")
        return None
    if done.foreign and report:
        log(f"left alone (not Oriole's or Wavefront's): {names(done.foreign)}", "warn")
    return done


def store_masks(source, dest, names) -> tuple[list[str], list[Path]]:
    """Move every file of the masks ``names`` (<name>_000.*) from ``source`` to ``dest``, replacing what is there:
    the names moved, and the files left (still in use)."""
    moved, left = [], []
    for name in names:
        for p in sorted(Path(source).glob(f"{name}_000.*"), key=natural_key):
            target = Path(dest) / p.name
            try:
                try:
                    os.replace(p, target)
                except OSError:                     # another drive: copied, then removed
                    shutil.copy2(p, target)
                    p.unlink()
                moved.append(p.name)
            except OSError:
                left.append(p)
    return moved, left


def file_dates(paths) -> str:
    """Modification dates of ``paths``: 'YYYY MM DD', or 'YYYY MM DD – YYYY MM DD' when they differ."""
    dates = sorted(f"{_dt.date.fromtimestamp(Path(p).stat().st_mtime):%Y %m %d}" for p in paths)
    return "" if not dates else dates[0] if dates[0] == dates[-1] else f"{dates[0]} – {dates[-1]}"


def mask_saved(png, since: float) -> bool:
    """The mask file exists, is not empty and was written after ``since`` (a time.time())."""
    try:
        st = Path(png).stat()
    except OSError:
        return False
    return st.st_size > 0 and st.st_mtime >= since - 1


def drawn_spot(output_dir, profile: str) -> tuple[float, float] | None:
    """Centre (x, y) µm of what Wavefront drew for ``profile``; (nan, nan) when nothing is drawn, None when there
    is no ``rawSrc.png`` to check.

    rawSrc.png is the drawn pattern, white on black, with (0, 0) µm at the image centre and y up; the image is
    Wavefront's field (FIELD_HALF_UM each side; a 10 µm disc is drawn 7.65-7.78 px in radius there). Not from the
    disc's own area: a disc a few pixels across has up to 10 % more or fewer pixels than its π r², which put a
    5 µm spot 128 µm from the centre 7 µm off.
    """
    try:
        img = load_gray(Path(output_dir) / f"{profile}{SRC_SUFFIX}")
    except Exception:  # noqa: BLE001
        return None
    ys, xs = np.nonzero(img > img.max() / 2) if img.max() > 0 else ((), ())
    if len(xs) == 0:
        return float("nan"), float("nan")
    h, w = img.shape
    return (float((xs.mean() + 0.5 - w / 2) * 2 * FIELD_HALF_UM / w),
            float((h / 2 - ys.mean() - 0.5) * 2 * FIELD_HALF_UM / h))


def off_spot(drawn, x_um: float, y_um: float, diameter_um: float) -> bool:
    """A drawn spot (or nothing drawn) more than half a diameter, 3 µm at least, from (x_um, y_um)."""
    return not np.hypot(drawn[0] - x_um, drawn[1] - y_um) <= max(3.0, diameter_um / 2)


def write_spot_record(output_dir, spots_px, spots_um, diameter_um: float, cal: Calibration,
                      extra: dict | None = None) -> Path:
    """``Pattern_spots.json`` next to the masks: which spot each Pattern<n> mask is (``extra``: what made them)."""
    path = Path(output_dir) / RECORD_NAME
    d = {"created": _dt.datetime.now().isoformat(timespec="seconds"), **(extra or {}), "diameter_um": diameter_um,
         "calibration": cal.to_dict(),
         "masks": [{"mask": mask_png(output_dir, mask_name(k + 1)).name, "x_px": float(p[0]),
                    "y_px": float(p[1]), "x_um": float(u[0]), "y_um": float(u[1])}
                   for k, (p, u) in enumerate(zip(spots_px, spots_um))]}
    path.write_text(json.dumps(d, indent=2))
    return path


def recorded_spot(output_dir, n: int) -> dict | None:
    """Where the spot of mask Pattern<n> was clicked (x_px, y_px, diameter_um), from ``Pattern_spots.json``.

    None without a record for it, or when the mask is newer than the record (made again since, e.g. by DHgui).
    """
    record, png = Path(output_dir) / RECORD_NAME, mask_png(output_dir, mask_name(n))
    try:
        if png.stat().st_mtime > record.stat().st_mtime + 1:
            return None
        d = json.loads(record.read_text())
        spot = next(m for m in d["masks"] if m["mask"] == png.name)
        return {"x_px": float(spot["x_px"]), "y_px": float(spot["y_px"]), "diameter_um": float(d["diameter_um"])}
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None

