"""Visual (DMD) stimulation: the spots as one frame in a small dated bin, merged into a linked bin.

A spot bin ``YYYY_MM_DD_<N>Frames.bin`` (N = number of spots) holds one frame: every spot a bright disc, the
rest dark. ``<bin>.json`` describes the spots.

DMD frame coordinates: x = column, y = row (down), centre at (w/2, h/2), one pixel = ``pixel_size_um`` on the
sample (µm of the objective set: ``config.objective``). The projection swaps x and y and reverses one of them, by
objective (DMD_AXES, seen on the rig 2026-12-07): at 10x a point x µm right and y µm down of the centre on the sample
(the µm of the visual calibration) is on the frame y / pixel_size_um columns right and x / pixel_size_um rows up from
its centre; at 40x, turned 180°: as many columns left and rows down. Since the DMD set-up changed
(2026-12-07) a stored 255 is lit and 0 dark: the opposite of the lab's older bins and of binfile's rig 3 polarity, so
Oriole writes its own bytes (LIT / DARK), flipped left-right as the lab's rig 3 frames.
"""
from __future__ import annotations

import datetime as _dt
import itertools
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import autocal
from .binfile import HEADER_BYTES, BinFile, read_header
from .calibration import EPI_SIZE, Calibration
from .config import Config

RIG_ID = 3                  # MEA3, the only rig
LIT, DARK = 255, 0          # stored bytes since the DMD set-up changed (2026-12-07; before: 0 lit, 255 dark)
MAX_FRAMES = 65535          # nb_images is a uint16 in the header
MIN_DOT_PX = 8              # smaller dots are hard to see on the camera (EXTRACT BIN warns)
REFERENCE_BINNING = 2       # the calibrations are for images binned 2x2 (EPI_SIZE): their stretches are µm per such px
# How the projection lays the sample's µm on the DMD frame, by objective: DMD (column, row) offset from its centre =
# F · µm / pixel size. Seen on the rig (2026-12-07): x and y swapped, the sample's x reversed at 10x (column = y,
# row = -x); the 40x shows the 10x's dots on the opposite side of the centre: the same turned 180° (column = -y, row = x).
_TEN = np.array([[0.0, 1.0], [-1.0, 0.0]])
DMD_AXES = {10: _TEN, 40: -_TEN}
OBJECTIVES = tuple(sorted(DMD_AXES))   # the objectives the visual side can be set to (magnification)
REFERENCE_OBJECTIVE = 40    # the camera's 0.67 µm per 2x2 px (DHparams) is the 40x's; older settings are in its µm


def binning_of(shape, reported: str | None = None) -> int | None:
    """The camera binning of an image: from its size when it is the whole camera binned 1x1, 2x2, 4x4 or 8x8, else
    Micro-Manager's (``reported``: "1x1", "2x2"...); None when neither says."""
    h, w = shape[:2]
    for b in (1, 2, 4, 8):
        if (w, h) == (EPI_SIZE[0] * REFERENCE_BINNING // b, EPI_SIZE[1] * REFERENCE_BINNING // b):
            return b
    m = re.match(r"\s*(\d+)", str(reported)) if reported else None
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def at_binning(cal: Calibration, binning: int, back: bool = False) -> Calibration:
    """A calibration made for 2x2 images, for images binned ``binning`` x ``binning``: the same µm for the same place
    on the camera (its stretches scaled, its X, Y moved by the half pixel Calibration adds, a pixel's size changing).
    ``back``: the other way, from such images to 2x2."""
    f = binning / REFERENCE_BINNING
    two = Calibration(0.0, 0.0, cal.rot_deg, cal.stretch_x / f, cal.stretch_y / f) if back else cal
    dx, dy = two._linear() @ [0.5, 0.5] * (1 - f) * (-1 if back else 1)
    s = 1 / f if back else f
    return Calibration(cal.x_um + dx, cal.y_um + dy, cal.rot_deg, cal.stretch_x * s, cal.stretch_y * s)


def for_objective(cal: Calibration, pixel_size_um: float, old: int, new: int) -> tuple[Calibration, float]:
    """The visual calibration and DMD pixel size of objective ``old`` in the µm of objective ``new``: every µm scaled
    by old / new. The DMD and the camera look through the same objective, so a DMD pixel stays on the same camera
    pixels: the spots stay where they are clicked."""
    k = old / new
    return (Calibration(cal.x_um * k, cal.y_um * k, cal.rot_deg, cal.stretch_x * k, cal.stretch_y * k),
            pixel_size_um * k)


def dmd_axes(objective) -> np.ndarray:
    """F of DMD_AXES for this objective (a turn or mirror of the axes: its inverse is its transpose)."""
    try:
        return DMD_AXES[int(objective)]
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"no DMD orientation known for the {objective}x (known: "
                         f"{', '.join(f'{o}x' for o in OBJECTIVES)})") from None


def dmd_px(spots_um, config: Config) -> np.ndarray:
    """µm on the sample relative to the DMD centre -> (x, y) DMD frame pixels (column, row), shape (N, 2), as the
    objective set lays them."""
    h, w = config.dmd_shape
    um = np.asarray(spots_um, dtype=float).reshape(-1, 2)
    return um @ dmd_axes(config.objective).T / config.pixel_size_um + [w / 2, h / 2]


def dmd_to_um(dmd_xy, config: Config) -> np.ndarray:
    """(x, y) DMD frame pixels -> µm on the sample relative to the DMD centre: dmd_px backwards."""
    h, w = config.dmd_shape
    d = (np.asarray(dmd_xy, dtype=float).reshape(-1, 2) - [w / 2, h / 2]) * config.pixel_size_um
    return d @ dmd_axes(config.objective)


def spots_frame(spots_um, diameter_um: float, config: Config) -> np.ndarray:
    """One frame, bool (rows, cols): True (bright) inside every spot's disc, False (dark) elsewhere."""
    h, w = config.dmd_shape
    yy, xx = np.mgrid[0:h, 0:w]
    r = diameter_um / 2 / config.pixel_size_um
    frame = np.zeros((h, w), dtype=bool)
    for cx, cy in dmd_px(spots_um, config):
        frame |= (xx + 0.5 - cx) ** 2 + (yy + 0.5 - cy) ** 2 <= r ** 2
    return frame


def frame_bytes(frame) -> bytes:
    """Bool frame (rows, cols), True = lit -> the bytes stored in the bin: LIT / DARK, flipped left-right."""
    return np.fliplr(np.where(np.asarray(frame, dtype=bool), LIT, DARK).astype(np.uint8)).tobytes()


def bin_name(n_spots: int, directory=None, date: _dt.date | None = None) -> str:
    """``YYYY_MM_DD_<N>Frames.bin``; a name already taken in ``directory`` gets ``_2``, ``_3``..."""
    base = f"{(date or _dt.date.today()):%Y_%m_%d}_{n_spots}Frames"
    name, k = f"{base}.bin", 2
    while directory is not None and (Path(directory) / name).exists():
        name, k = f"{base}_{k}.bin", k + 1
    return name


def _write_bin(out_bin: Path, xsize: int, ysize: int, n_total: int, write):
    """Write through a .tmp then rename, so a failed write never leaves a partial bin."""
    if n_total > MAX_FRAMES:
        raise ValueError(f"the bin would have {n_total} frames, more than {MAX_FRAMES}")
    tmp = out_bin.with_suffix(out_bin.suffix + ".tmp")
    try:
        with BinFile(str(tmp), xsize, ysize, rig_id=RIG_ID, nb_images=n_total, mode="w") as bf:
            write(bf)
            if bf.get_frame_nb() + 1 != n_total:
                raise ValueError(f"wrote {bf.get_frame_nb() + 1} frames, header says {n_total}")
        os.replace(tmp, out_bin)
    finally:
        tmp.unlink(missing_ok=True)


def write_spot_bin(directory, spots_px, image_shape, diameter_um: float, cal: Calibration,
                   config: Config, binning: int | None = None) -> Path:
    """Write the spot bin (one frame: all the spots bright, the rest dark) and its .json in ``directory``."""
    if not len(spots_px):
        raise ValueError("no spot")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    spots_um = cal.to_um(spots_px, image_shape)
    frame = spots_frame(spots_um, diameter_um, config)
    out = directory / bin_name(len(spots_um), directory)
    h, w = config.dmd_shape
    _write_bin(out, w, h, 1, lambda bf: bf.append(frame_bytes(frame)))
    centres = dmd_px(spots_um, config)
    info = {"bin": out.name, "created": _dt.datetime.now().isoformat(timespec="seconds"),
            "rig_id": RIG_ID, "dmd_shape": [h, w], "dmd_pixel_um": config.pixel_size_um, "objective": config.objective,
            "dmd_axes": dmd_axes(config.objective).tolist(),        # DMD (column, row) offset = F · µm / pixel
            "stored": {"lit": LIT, "dark": DARK, "fliplr": True},
            "frames": {"0": "every spot bright, the rest dark"},
            "diameter_um": diameter_um, "calibration": cal.to_dict(), "image_shape": list(image_shape[:2]),
            "camera_binning": binning,
            "spots": [{"spot": k + 1, "x_px": float(p[0]), "y_px": float(p[1]),
                       "x_um": float(u[0]), "y_um": float(u[1]), "dmd_x": float(d[0]), "dmd_y": float(d[1])}
                      for k, (p, u, d) in enumerate(zip(np.asarray(spots_px, float), spots_um, centres))]}
    Path(str(out) + ".json").write_text(json.dumps(info, indent=2))
    return out


def _copy_frames(path, header: dict, bf: BinFile):
    frame_bytes = header["xsize"] * header["ysize"]
    with open(path, "rb") as src:
        src.seek(HEADER_BYTES)
        for _ in range(header["nb_images"]):
            chunk = src.read(frame_bytes)
            if len(chunk) != frame_bytes:
                raise ValueError(f"{Path(path).name} is truncated")
            bf.append(chunk)


def merge_bin(linked_bin, spot_bin, out_bin) -> dict:
    """``out_bin`` = linked bin frames then spot bin frames, all byte for byte (inputs untouched).

    Writes ``<out_bin>.indices.json`` with the spot bin's frame numbers in the merged bin (and, for an older spot
    bin of spot/negative pairs, each spot's ``pos_idx``/``neg_idx`` there).
    """
    linked_bin, spot_bin, out_bin = Path(linked_bin), Path(spot_bin), Path(out_bin)
    if out_bin.resolve() in (linked_bin.resolve(), spot_bin.resolve()):
        raise ValueError("the merged bin must be a new file (inputs are never modified)")
    h0, h1 = read_header(linked_bin), read_header(spot_bin)
    if (h0["xsize"], h0["ysize"]) != (h1["xsize"], h1["ysize"]):
        raise ValueError(f"frame size {h1['xsize']}x{h1['ysize']} of {spot_bin.name} does not match "
                         f"{h0['xsize']}x{h0['ysize']} of {linked_bin.name}")
    if h0["nb_bits"] != 8 or h1["nb_bits"] != 8:
        raise ValueError("only 8-bit bins can be merged")
    n0 = h0["nb_images"]

    def write(bf):              # byte copies: no rig transform
        _copy_frames(linked_bin, h0, bf)
        _copy_frames(spot_bin, h1, bf)

    _write_bin(out_bin, h0["xsize"], h0["ysize"], n0 + h1["nb_images"], write)
    side = Path(str(spot_bin) + ".json")
    spots = json.loads(side.read_text())["spots"] if side.exists() else []
    mapping = {"output_bin": str(out_bin), "linked_bin": str(linked_bin), "spot_bin": str(spot_bin),
               "n_linked_frames": n0, "n_total_frames": n0 + h1["nb_images"],
               "spot_bin_frames": list(range(n0, n0 + h1["nb_images"])),
               "spots": [{k: v + n0 if k.endswith("_idx") else v for k, v in s.items()} for s in spots]}
    Path(str(out_bin) + ".indices.json").write_text(json.dumps(mapping, indent=2))
    return mapping


# ----------------------------------------------------------------------------- calibration from the dots of a spot bin
MIN_CAL_DOTS = 3            # dots in the bin, at least (the pixel size, place and rotation need 2; the 3rd checks)
MAX_CAL_DOTS = 8            # at most (every way of pairing the dots seen with the bin's is tried)
DOT_SNR = 6.0               # a dot stands this many times the camera noise at least, the background taken away
BAND_HW = 3.0               # ... the background: the light blurred over this many dot half-widths
MAX_CANDIDATES = 40         # the places standing out looked at for the bin's dots, the brightest first
MATCH_TOL = 0.06            # a dot found within this part of the bin's size on the image of where it should be
HOLD_PART = 0.025           # ... and held when the fit on the dots found puts it this near (or 3/4 half-width)
MAX_MISSING = 1             # dots of the bin that may be missing (too dim, off the image) when it has 4 or more...
SCALE_SLACK = 1.35          # ... the fit on the others then near the calibration set: pixel size within this factor
FIT_SLACK = 3.0             # pairings missing up to this many times the best (or half a DMD px) fit as well
AMBIGUOUS_PX = 1.0          # ... and two of them matter when they put spots this far apart (DMD px)
MIN_SPREAD_PX = 30.0        # dots seen bunched up closer than this (camera px, narrowest direction): unsure far away
TURN_WARN_DEG = 20.0        # the orientation found this far from the one Oriole expects is said


def _blur(a: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur (FFT, the image padded with its edges)."""
    pad = int(np.ceil(4 * sigma))
    b = np.pad(a, pad, mode="edge")
    fy, fx = np.fft.fftfreq(b.shape[0])[:, None], np.fft.rfftfreq(b.shape[1])[None, :]
    g = np.exp(-2 * (np.pi * sigma) ** 2 * (fx ** 2 + fy ** 2))
    return np.fft.irfft2(np.fft.rfft2(b) * g, b.shape)[pad:pad + a.shape[0], pad:pad + a.shape[1]]


def _dot_candidates(image) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """The places of a camera image standing out of its noise as dots (bright on dark), brightest first: their
    pixels (x, y) and light (as many times the noise), the image without hot pixels and background, and the dots'
    half-width (px, from the brightest). The light is taken band-passed: the uneven background, a bright dot's halo
    and broad glows (cells) gone."""
    a = np.asarray(image, dtype=np.float32)
    a = np.median(np.lib.stride_tricks.sliding_window_view(np.pad(a, 1, mode="edge"), (3, 3)), axis=(-2, -1))
    a = a.astype(float) - np.median(a)                     # hot pixels gone (3 x 3 median), the background taken away
    yy, xx = np.indices(a.shape)
    sm = _blur(a, 1.5)
    y0, x0 = np.unravel_index(np.argmax(sm), sm.shape)
    peak = sm[y0, x0]
    if peak <= 0:
        raise ValueError("no dot on the image")
    r = np.hypot(xx - x0, yy - y0).astype(int).ravel()     # the brightest dot's size: where the mean light at that
    prof = np.bincount(r, sm.ravel()) / np.maximum(np.bincount(r), 1)      # distance falls below half its peak
    below = np.nonzero(prof < peak / 2)[0]
    hw = float(max(below[0] if len(below) else 1, 1.5))
    work = _blur(a, max(1.0, hw / 2)) - _blur(a, BAND_HW * hw)
    noise = 1.4826 * float(np.median(np.abs(work - np.median(work))))
    noise = max(noise, 1e-6 * float(np.abs(work).max()), 1e-12)
    picks, snr = [], []
    while len(picks) < MAX_CANDIDATES:
        y, x = np.unravel_index(np.argmax(work), work.shape)
        if not work[y, x] >= DOT_SNR * noise:
            break
        picks.append((x, y))
        snr.append(float(work[y, x] / noise))
        work[np.hypot(xx - x, yy - y) <= max(2.5 * hw, 4.0)] = -np.inf
    return np.array(picks, dtype=float).reshape(-1, 2), np.array(snr), a, hw


def _centres(a: np.ndarray, picks, hw: float) -> np.ndarray:
    """The light-weighted centre around each pick, its local background (median of a ring around it) taken away; in
    the coordinates of the clicks (a pixel's centre at its index + 0.5)."""
    yy, xx = np.indices(a.shape)
    centres = []
    for x, y in picks:
        cx, cy = float(x), float(y)
        for _ in range(3):
            d = np.hypot(xx - cx, yy - cy)
            ring = a[(d > 2 * hw) & (d <= 3 * hw + 2)]
            inside = d <= 1.5 * hw + 1
            w = np.clip(a[inside] - (np.median(ring) if ring.size else 0.0), 0, None)
            if w.sum() <= 0:
                break
            cx, cy = float((w * xx[inside]).sum() / w.sum()), float((w * yy[inside]).sum() / w.sum())
        centres.append((cx + 0.5, cy + 0.5))
    return np.array(centres).reshape(-1, 2)


def find_dots(image, n: int) -> tuple[np.ndarray, float]:
    """The ``n`` brightest dots of a camera image (bright on dark): their centres (n, 2), brightest first, in the
    coordinates of the clicks (a pixel's centre at its index + 0.5), and their half-width (px). ValueError when fewer
    than ``n`` stand out of the noise."""
    picks, _, a, hw = _dot_candidates(image)
    if len(picks) < n:
        raise ValueError(f"{len(picks)} dots stand out of the camera noise on the image, {n} wanted")
    return _centres(a, picks[:n], hw), hw


def _settle(z: np.ndarray, zc: np.ndarray, snr: np.ndarray, sel: list[int], hw: float, extent: float) -> list[int]:
    """A pairing of the pattern's dots (``z``, complex DMD px, mirrored or not) with candidates (``zc``, complex camera
    px; ``sel``: one per dot, -1: none) held only where the similarity fitted on them puts each dot within reach of its
    candidate: the worst dropped while one is off, then each dot left looked for again there."""
    sel = [c if c >= 0 and sel.count(c) == 1 else -1 for c in sel]     # a candidate for one dot only
    for again in (True, False):
        while True:
            got = [d for d in range(len(z)) if sel[d] >= 0]
            if len(got) < 2:
                return sel
            cz, cc = z[got], zc[[sel[d] for d in got]]
            k = (np.conj(cz - cz.mean()) * (cc - cc.mean())).sum() / (np.abs(cz - cz.mean()) ** 2).sum()
            b = cc.mean() - k * cz.mean()
            reach = max(0.75 * hw, HOLD_PART * abs(k) * extent)
            off = np.abs(k * cz + b - cc)
            if off.max() <= reach:
                break
            sel[got[int(np.argmax(off))]] = -1
        if not again:
            return sel
        pred = k * z + b
        for d in range(len(z)):                             # dots left: the brightest candidate free within reach
            if sel[d] < 0:
                near = [c for c in np.nonzero(np.abs(zc - pred[d]) <= reach)[0] if c not in sel]
                if near:
                    sel[d] = int(max(near, key=lambda c: snr[c]))
    return sel


def _pattern_match(cands: np.ndarray, snr: np.ndarray, pattern: np.ndarray, hw: float) -> list[int]:
    """For each dot of ``pattern`` (DMD px), the candidate (camera px) it falls on, -1: none, under the similarity
    (turned, scaled, shifted, mirrored or not) holding the most dots, then the brightest ones (_settle)."""
    n, m = len(pattern), len(cands)
    zp, zc = pattern[:, 0] + 1j * pattern[:, 1], cands[:, 0] + 1j * cands[:, 1]
    gap = np.abs(zp[:, None] - zp[None, :])
    extent, nearest = gap.max(), np.min(gap + np.diag(np.full(n, np.inf)))
    pairs = sorted(((gap[a, b], a, b) for a in range(n) for b in range(a + 1, n)), reverse=True)
    bases = []                                              # pairs of dots far apart, no dot in two: with MAX_MISSING
    for _, a, b in pairs:                                   # dots missing, one pair at least is all there
        if len(bases) <= (MAX_MISSING if n > MIN_CAL_DOTS else 0) and not {a, b} & {d for e in bases for d in e}:
            bases.append((a, b))
    p, q = np.nonzero(~np.eye(m, dtype=bool))               # each pins a similarity on every ordered pair of candidates
    best, best_key = [-1] * n, (0, -np.inf)
    for (i, j), mirror in itertools.product(bases, (False, True)):
        z = np.conj(zp) if mirror else zp
        k = (zc[q] - zc[p]) / (z[j] - z[i])                 # pattern -> camera: k z + b
        pred = k[:, None] * z[None, :] + (zc[p] - k * z[i])[:, None]
        tol = np.minimum(np.maximum(2 * hw, MATCH_TOL * np.abs(k) * extent), 0.45 * np.abs(k) * nearest)
        score = np.where(np.abs(pred[:, :, None] - zc[None, None, :]) <= tol[:, None, None], np.log(snr), -np.inf)
        pick, top = np.argmax(score, axis=2), np.max(score, axis=2)
        loose = (top > -np.inf).sum(axis=1)
        for h in np.argsort(-(loose + 1e-3 * np.where(top > -np.inf, top, 0).sum(axis=1))):
            if loose[h] < best_key[0]:
                break                                       # held dots never outnumber the loose ones
            sel = _settle(z, zc, snr, [int(c) if t > -np.inf else -1 for c, t in zip(pick[h], top[h])], hw, extent)
            key = (sum(c >= 0 for c in sel), float(sum(np.log(snr[c]) for c in sel if c >= 0)))
            if key > best_key:
                best, best_key = sel, key
    return best


def find_bin_dots(image, dots_dmd) -> tuple[np.ndarray, float]:
    """The dots of a spot bin on a camera image of it: of the places standing out of the camera noise, those its
    ``dots_dmd`` (DMD px) fall on under one similarity (turned, scaled, shifted, mirrored or not), the brightest such;
    their centres (click coordinates) and half-width (px). When the bin has more than MIN_CAL_DOTS dots, MAX_MISSING
    of them may not be found (too dim, off the image). ValueError when fewer are found."""
    pattern = np.asarray(dots_dmd, dtype=float).reshape(-1, 2)
    n = len(pattern)
    need = n - (MAX_MISSING if n > MIN_CAL_DOTS else 0)
    picks, snr, a, hw = _dot_candidates(image)
    sel = _pattern_match(picks, snr, pattern, hw) if len(picks) >= 2 else [0] * len(picks) + [-1] * (n - len(picks))
    found = [c for c in sel if c >= 0]
    if len(found) < need:
        where = ", ".join(f"({picks[c][0] + 0.5:.0f}, {picks[c][1] + 0.5:.0f})" for c in found)
        raise ValueError(f"{len(found)} of the bin's {n} dots found on the image where its pattern puts them"
                         + (f" (at {where} px)" if found else "") + f", {need} needed (a dot: {DOT_SNR:g} x the "
                         f"camera noise at least): snap it while the bin is on the DMD, the dots big enough (Spot Ø), "
                         f"apart and on the image")
    return _centres(a, picks[found], hw), hw


def _similarity(q: np.ndarray, d: np.ndarray):
    """Least squares d = A q + b, A a rotation times a scale, mirrored or not: [(A, b, sum of squared misses)]."""
    out = []
    zd = d[:, 0] + 1j * d[:, 1]
    for mirror in (False, True):
        zq = q[:, 0] + 1j * (-q[:, 1] if mirror else q[:, 1])
        cq, cd = zq - zq.mean(), zd - zd.mean()
        k = (np.conj(cq) * cd).sum() / (np.abs(cq) ** 2).sum()
        b = zd.mean() - k * zq.mean()
        A = np.array([[k.real, -k.imag], [k.imag, k.real]]) @ np.diag([1.0, -1.0 if mirror else 1.0])
        out.append((A, np.array([b.real, b.imag]), float((np.abs(k * zq + b - zd) ** 2).sum())))
    return out


def _turn(A: np.ndarray, expected: np.ndarray) -> tuple[bool, float]:
    """How A's orientation differs from expected's: (mirrored, angle in degrees)."""
    m = A @ np.linalg.inv(expected)
    if np.linalg.det(m) < 0:
        return True, 180.0
    return False, float(abs(np.degrees(np.arctan2(m[1, 0], m[0, 0]))))


@dataclass
class DotFit:
    pixel_size_um: float    # the DMD pixel size on the sample, as the camera's µm per px (the stretches) say
    cal: Calibration        # the visual calibration going with it
    seen_px: np.ndarray     # where the dots were found on the image (click coordinates)
    dots: list[int]         # for each dot found, the bin's dot it is (0-based, the order of the .json)
    miss_px: np.ndarray     # how far each dot found falls from its bin dot through the fit, DMD px
    ambiguous: bool         # another pairing as close and as near the expected orientation puts spots elsewhere
    spread_px: float        # how spread the dots found are across their narrowest direction (std, camera px)
    mirrored: bool          # the orientation found is the mirror of the one Oriole expects (DMD_AXES)
    turned_deg: float       # ... or turned this much from it
    missing: list[int] | None = None   # the bin's dots not found on the image (0-based)
    scale_change: float = 1.0   # the pixel size found / the one set

    def problems(self) -> list[str]:
        out = []
        if self.missing:
            out.append(f"dot {', '.join(str(d + 1) for d in self.missing)} of the bin not found on the image (too dim "
                       f"or off it): the calibration comes from the others")
        if self.ambiguous:
            out.append("another pairing of the dots fits almost as well: extract the dots in an irregular pattern")
        if self.spread_px < MIN_SPREAD_PX:
            out.append(f"the dots are bunched up or in a line on the image ({self.spread_px:.0f} px across their "
                       f"narrowest direction, {MIN_SPREAD_PX:.0f} at least): far from them the calibration is unsure")
        if self.mirrored:
            out.append("the image of the DMD is the mirror of what Oriole expects (its x flip and x/y swap): the "
                       "calibration found makes up for it with a negative stretch")
        elif self.turned_deg > TURN_WARN_DEG:
            out.append(f"the image of the DMD is turned {self.turned_deg:.0f}° from what Oriole expects")
        if not 1 / SCALE_SLACK <= self.scale_change <= SCALE_SLACK:
            out.append(f"the pixel size found is {self.scale_change:.2f} x the one set: check that each dot was seen "
                       f"where it is on the image")
        return out


def calibrate_from_dots(image, dots_dmd, config: Config, cal: Calibration | None = None) -> DotFit:
    """The DMD pixel size and visual calibration from a camera image of a spot bin on the DMD: its ``dots_dmd``
    ((x, y) frame pixels, its .json) found on the image (find_bin_dots), paired with them (every pairing tried;
    of those fitting as well, the one nearest the orientation Oriole expects), then the pixel size, place and rotation
    taking each dot to where it was seen. The stretches keep their size (the camera's µm per px). ``cal``: the
    current visual calibration for this image's binning (default: config's, for 2x2 images); the one found is for the
    same binning."""
    dots = np.asarray(dots_dmd, dtype=float).reshape(-1, 2)
    n = len(dots)
    if not MIN_CAL_DOTS <= n <= MAX_CAL_DOTS:
        raise ValueError(f"the bin has {n} dots: {MIN_CAL_DOTS} to {MAX_CAL_DOTS} for a calibration")
    shape = np.asarray(image).shape
    seen, _ = find_bin_dots(image, dots)
    q = autocal._centred(seen, shape)
    cur = cal or config.visual
    s_cam = (abs(cur.stretch_x) + abs(cur.stretch_y)) / 2
    f = dmd_axes(config.objective)
    expected = f @ cur._linear() / config.pixel_size_um     # camera px -> DMD px, as Oriole stands
    fits = []
    for perm in itertools.permutations(range(n), len(seen)):
        for A, b, sq in _similarity(q, dots[list(perm)]):
            fits.append((sq, list(perm), A, b) + _turn(A, expected))
    fits.sort(key=lambda t: t[0])
    best_rms = np.sqrt(fits[0][0] / n)
    good = [t for t in fits if np.sqrt(t[0] / n) <= FIT_SLACK * max(best_rms, 0.5)]
    good.sort(key=lambda t: (t[4], t[5], t[0]))             # not mirrored first, then the least turned
    _, perm, A, b, mirrored, turned = good[0]
    h, w = shape[:2]
    probe = np.mgrid[0:w:9j, 0:h:9j].reshape(2, -1).T + 0.5 - [w / 2, h / 2]
    ambiguous = any(t[4] == mirrored and abs(t[5] - turned) < TURN_WARN_DEG
                    and np.hypot(*(probe @ (t[2] - A).T + (t[3] - b)).T).max() > AMBIGUOUS_PX for t in good[1:])
    k = float(np.sqrt(abs(np.linalg.det(A))))              # DMD px per camera px
    pixel = round(s_cam / k, 3)                             # as the pixel size box holds it; the stretches take the rest
    m = f.T @ A / k
    sx = k * pixel * (-1.0 if np.linalg.det(m) < 0 else 1.0)
    r = m @ np.diag([np.sign(sx), 1.0])                     # = R(-rot)
    rot = -float(np.degrees(np.arctan2(r[1, 0], r[0, 0])))
    dh, dw = config.dmd_shape
    t = f.T @ (b - [dw / 2, dh / 2]) * pixel
    cal = Calibration(float(t[0]), float(t[1]), rot, float(sx), float(k * pixel))
    miss = np.hypot(*(q @ A.T + b - dots[perm]).T)
    spread = float(np.sqrt(max(np.linalg.eigvalsh(np.cov(seen.T, bias=True))[0], 0.0)))
    missing = [d for d in range(n) if d not in perm]
    change = pixel / config.pixel_size_um
    if missing and (mirrored or turned > TURN_WARN_DEG or not 1 / SCALE_SLACK <= change <= SCALE_SLACK):
        raise ValueError(f"only {len(seen)} of the bin's {n} dots match its pattern on the image, and far from the "
                         f"calibration set (pixel size {change:.2f} x, turned {turned:.0f}°"
                         f"{', mirrored' if mirrored else ''}): not trusted. Snap it again with every dot visible (Spot "
                         f"Ø big enough, on the image)")
    return DotFit(pixel, cal, seen, perm, miss, bool(ambiguous), spread, bool(mirrored), float(turned), missing,
                  change)


def bin_dots(spot_bin, config: Config, binning: int | None = None) -> tuple[list, list]:
    """The dots of a spot bin, from its .json: their (x, y) DMD frame pixels, and the (x, y) camera px they were
    asked at (in px of images binned ``binning``, when given)."""
    side = Path(str(spot_bin) + ".json")
    if not side.exists():
        raise ValueError(f"{side.name} not found")
    info = json.loads(side.read_text())
    spots = info.get("spots", [])
    if not spots or "dmd_x" not in spots[0]:
        raise ValueError(f"{Path(spot_bin).name} was made by an older Oriole (no DMD places in its .json): "
                         f"extract it again")
    if list(info.get("dmd_shape", [])) != list(config.dmd_shape):
        raise ValueError(f"{Path(spot_bin).name} is {info.get('dmd_shape')} rows x columns, the DMD settings "
                         f"{list(config.dmd_shape)}")
    was = info.get("camera_binning") or binning_of(info.get("image_shape") or (0, 0))
    k = was / binning if was and binning else 1.0
    return [(s["dmd_x"], s["dmd_y"]) for s in spots], [(s["x_px"] * k, s["y_px"] * k) for s in spots]
