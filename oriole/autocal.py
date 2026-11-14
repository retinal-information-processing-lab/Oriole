"""The automatic holo calibration's numbers (driver.Driver.calibrate shows the spots one at a time on the SLM and takes
the frames): where each spot is seen on the camera, and the calibration closest to all of them.

* Where a spot is on a frame: the centre of the circle of the spot's diameter (an ellipse in camera pixels when the
  stretches differ) collecting the most light, as the spots were found by hand on 2026-10-27. Holo spots are speckled:
  their brightest pixel wanders inside them. The background is the per-pixel median of the frames of all the spots:
  what does not move with the spot (zero order, hot pixels, camera bands) goes. Places are in the coordinates of the
  clicks: pixel (row i, column j) spans [j, j + 1) x [i, i + 1).
* The calibration: X, Y, rotation and both stretches (calibration.Calibration) closest to every spot seen, in µm
  (least squares). For a given rotation the rest is exact (a straight-line fit along x and along y), so only the
  rotation is searched, near the current one.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .calibration import Calibration
from .text import plural

MIN_SPOTS = 5               # spots in the SLM field for a calibration (and seen, for it to apply without asking)
MIN_SPREAD_UM = 30.0        # ... spread at least this much (std) across their narrowest direction
FRAMES_PER_SPOT = 3         # camera frames of each spot, all exposed after it was on the SLM
MIN_FRAMES_SEEN = 2         # ... frames where it is found, for its place to count
SEARCH_UM = 40.0            # a spot is looked for this close to where it was clicked
MIN_SNR = 10.0              # the light of its circle at least this many times the noise of such a circle
MAX_OFF_UM = 2.0            # the calibration found applies without asking when every spot is this close to it
SHEAR_WARN_UM = 0.3         # a general affine (shear) closer by this much (rms) is said
ROT_SEARCH_DEG = 30.0       # the rotation searched this far from the current one (the same transform is 180° away)
UPSAMPLE = 8                # a spot's place to 1/8 px


# ----------------------------------------------------------------------------- a spot on a frame
def _disc(rx: float, ry: float, scale: int) -> np.ndarray:
    """The part of each cell (1/scale px wide) inside an ellipse of semi-axes rx, ry px centred on the middle cell,
    4 x 4 points per cell: a smooth-edged disc to sum light with, odd-sized."""
    hx, hy = int(np.ceil(rx * scale)) + 1, int(np.ceil(ry * scale)) + 1
    sub = (np.arange(4) + 0.5) / 4 - 0.5
    xs = (np.arange(-hx, hx + 1)[:, None] + sub).ravel() / scale
    ys = (np.arange(-hy, hy + 1)[:, None] + sub).ravel() / scale
    inside = (xs[None, :] / rx) ** 2 + (ys[:, None] / ry) ** 2 <= 1
    return inside.reshape(2 * hy + 1, 4, 2 * hx + 1, 4).mean(axis=(1, 3))


def _sums(a: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """The light of ``a`` under ``kernel`` (odd-sized, symmetric) centred on each of its elements, zero outside."""
    ky, kx = kernel.shape
    size = (a.shape[0] + ky - 1, a.shape[1] + kx - 1)
    full = np.fft.irfft2(np.fft.rfft2(a, size) * np.fft.rfft2(kernel, size), size)
    return full[ky // 2:ky // 2 + a.shape[0], kx // 2:kx // 2 + a.shape[1]]


def _crop(a: np.ndarray, y0: int, x0: int, h: int, w: int) -> np.ndarray:
    """a[y0:y0 + h, x0:x0 + w], zero where it is outside ``a``."""
    out = np.zeros((h, w))
    ys, xs, ye, xe = max(y0, 0), max(x0, 0), min(y0 + h, a.shape[0]), min(x0 + w, a.shape[1])
    if ye > ys and xe > xs:
        out[ys - y0:ye - y0, xs - x0:xe - x0] = a[ys:ye, xs:xe]
    return out


def find_spot(image, guess_px, radii_px, search_px: float) -> tuple[float, float, float] | None:
    """Where the spot is on ``image`` (its background taken away): the centre (x, y) of the ellipse of semi-axes
    ``radii_px`` collecting the most light within ``search_px`` of ``guess_px``, to 1/UPSAMPLE px, in the coordinates
    of the clicks; and that light over the noise of such an ellipse. None: no spot there (fainter than MIN_SNR, or the
    brightest place on the edge of the search: the spot is further)."""
    a = np.asarray(image, dtype=np.float64)
    a = a - np.median(a)
    rx, ry = radii_px
    gx, gy = np.asarray(guess_px, dtype=float) - 0.5        # the guess in pixel indices (a pixel's centre: its index)
    pad, r = int(np.ceil(max(rx, ry))) + 2, int(np.ceil(search_px))
    x0, y0 = int(round(gx)) - r - pad, int(round(gy)) - r - pad
    window = _crop(a, y0, x0, 2 * (r + pad) + 1, 2 * (r + pad) + 1)
    kernel = _disc(rx, ry, 1)
    coarse = _sums(window, kernel)                          # the light under the ellipse centred on each pixel
    yy, xx = np.mgrid[y0:y0 + window.shape[0], x0:x0 + window.shape[1]]
    out = ((np.hypot(xx - gx, yy - gy) > search_px) | (xx < 0) | (yy < 0) | (xx >= a.shape[1])
           | (yy >= a.shape[0]))
    coarse[out] = -np.inf
    iy, ix = np.unravel_index(np.argmax(coarse), coarse.shape)
    cx, cy = int(xx[iy, ix]), int(yy[iy, ix])
    noise = 1.4826 * np.median(np.abs(a)) * np.sqrt((kernel ** 2).sum())
    snr = coarse[iy, ix] / max(noise, 1e-12)
    if snr < MIN_SNR or np.hypot(cx - gx, cy - gy) > search_px - 1:
        return None
    # to 1/UPSAMPLE px within a pixel of it: each pixel cut into UPSAMPLE x UPSAMPLE cells, the ellipse centred on each
    patch = _crop(a, cy - pad, cx - pad, 2 * pad + 1, 2 * pad + 1)
    cells = np.repeat(np.repeat(patch, UPSAMPLE, axis=0), UPSAMPLE, axis=1)
    lo, hi = (pad - 1) * UPSAMPLE, (pad + 2) * UPSAMPLE
    fine = _sums(cells, _disc(rx, ry, UPSAMPLE))[lo:hi, lo:hi]
    fy, fx = np.unravel_index(np.argmax(fine), fine.shape)
    return (float(cx - pad + (lo + fx + 0.5) / UPSAMPLE), float(cy - pad + (lo + fy + 0.5) / UPSAMPLE),
            float(snr))


# ----------------------------------------------------------------------------- the calibration closest to them
def geometry_problem(points_um, minimum: int = MIN_SPOTS) -> str | None:
    """Why these spots cannot calibrate: fewer than ``minimum``, or bunched up or in a line (less than MIN_SPREAD_UM
    across their narrowest direction); None when they can."""
    pts = np.asarray(points_um, dtype=float).reshape(-1, 2)
    if len(pts) < minimum:
        return (f"{plural(len(pts), 'spot')} in the SLM field: {minimum} at least, spread over it (its corners and "
                f"centre)")
    spread = float(np.sqrt(max(np.linalg.eigvalsh(np.cov(pts.T, bias=True))[0], 0.0)))
    if spread < MIN_SPREAD_UM:
        return (f"the spots are bunched up or in a line ({spread:.0f} µm across their narrowest direction, "
                f"{MIN_SPREAD_UM:.0f} at least): spread them over the SLM field (its corners and centre)")
    return None


def _centred(px, shape) -> np.ndarray:
    """Click coordinates -> what Calibration turns into µm: p + 0.5 - the image centre."""
    h, w = shape[:2]
    return np.asarray(px, dtype=float).reshape(-1, 2) + 0.5 - [w / 2, h / 2]


def _fit_at(th: float, q: np.ndarray, u: np.ndarray):
    """For the angle ``th`` (radians, Calibration's -rotation): the stretches and shift closest to
    u = R(th) diag(sx, sy) q + T, and the sum of the squared misses. R(th) turned back off u, each axis is a
    straight-line fit."""
    c, s = np.cos(th), np.sin(th)
    rot = np.array([[c, -s], [s, c]])
    v = u @ rot                                             # R(th)^T u, point by point
    dq, dv = q - q.mean(axis=0), v - v.mean(axis=0)
    stretch = (dq * dv).sum(axis=0) / (dq ** 2).sum(axis=0)
    shift = v.mean(axis=0) - stretch * q.mean(axis=0)       # R(th)^T T
    return stretch, shift @ rot.T, float(((dv - stretch * dq) ** 2).sum())


def fit(px, um, shape, near: Calibration) -> Calibration:
    """The calibration closest (least squares, in µm) to taking the camera points ``px`` (click coordinates, on
    images of ``shape``) to ``um``, its rotation within ROT_SEARCH_DEG of ``near``'s."""
    q, u = _centred(px, shape), np.asarray(um, dtype=float).reshape(-1, 2)
    if (np.ptp(q, axis=0) == 0).any():
        raise ValueError("the points must differ along x and along y")
    step = np.deg2rad(0.25)
    grid = np.deg2rad(-near.rot_deg) + np.arange(-np.deg2rad(ROT_SEARCH_DEG), np.deg2rad(ROT_SEARCH_DEG) + step / 2,
                                                 step)
    best = grid[int(np.argmin([_fit_at(th, q, u)[2] for th in grid]))]
    lo, hi, g = best - step, best + step, (np.sqrt(5) - 1) / 2  # then a golden-section search around the best
    a, b = hi - g * (hi - lo), lo + g * (hi - lo)
    fa, fb = _fit_at(a, q, u)[2], _fit_at(b, q, u)[2]
    for _ in range(60):
        if fa < fb:
            hi, b, fb = b, a, fa
            a = hi - g * (hi - lo)
            fa = _fit_at(a, q, u)[2]
        else:
            lo, a, fa = a, b, fb
            b = lo + g * (hi - lo)
            fb = _fit_at(b, q, u)[2]
    th = (lo + hi) / 2
    (sx, sy), (x, y), _ = _fit_at(th, q, u)
    return Calibration(float(x), float(y), float(-np.rad2deg(th)), float(sx), float(sy))


def offsets(cal: Calibration, px, um, shape) -> np.ndarray:
    """How far (µm) each camera point ``px`` falls from its ``um`` through ``cal``."""
    return np.hypot(*(cal.to_um(px, shape) - np.asarray(um, dtype=float).reshape(-1, 2)).T)


def affine_rms(px, um, shape) -> float:
    """The rms miss (µm) of the closest general affine (shear allowed): what the 5 numbers cannot follow."""
    q, u = _centred(px, shape), np.asarray(um, dtype=float).reshape(-1, 2)
    a = np.column_stack([q, np.ones(len(q))])
    coef, *_ = np.linalg.lstsq(a, u, rcond=None)
    return float(np.sqrt(((a @ coef - u) ** 2).sum(axis=1).mean()))


def describe(cal: Calibration) -> str:
    return (f"X {cal.x_um:.2f} µm, Y {cal.y_um:.2f} µm, rotation {cal.rot_deg:.2f}°, stretch {cal.stretch_x:.4f} / "
            f"{cal.stretch_y:.4f}")


# ----------------------------------------------------------------------------- a calibration's result
@dataclass
class Seen:
    """A spot of a calibration: asked at ``um`` (sent to Wavefront), clicked at ``clicked``, seen at ``px`` (the mean
    of its places on the frames where it was found; None: not seen)."""
    n: int                                  # its number on the image
    um: tuple[float, float]
    clicked: tuple[float, float]
    px: tuple[float, float] | None
    frames: int                             # frames where it was found
    spread_px: float = 0.0                  # the farthest of those places from their mean


@dataclass
class Result:
    """What a calibration found from ``spots``, placed with the calibration ``was``: ``cal`` as the window's boxes
    hold it, or None (``why``)."""
    spots: list[Seen]
    was: Calibration
    shape: tuple[int, int]
    cal: Calibration | None = None
    why: str = ""
    before: np.ndarray | None = None        # µm off, each spot seen, through ``was``
    after: np.ndarray | None = None         # ... through ``cal``
    affine: float = 0.0                     # rms µm off through the closest general affine

    @property
    def seen(self) -> list[Seen]:
        return [s for s in self.spots if s.px is not None]

    def ask(self) -> str | None:
        """Why to ask before applying ``cal``: fewer than MIN_SPOTS spots seen, or one more than MAX_OFF_UM off it;
        None: applied at once."""
        why = []
        if len(self.seen) < MIN_SPOTS:
            missed = ", ".join(f"spot {s.n}" for s in self.spots if s.px is None)
            why.append(f"only {len(self.seen)} of {len(self.spots)} spots seen"
                       + (f" (not seen: {missed})" if missed else ""))
        far = [f"spot {s.n} {d:.1f} µm" for s, d in zip(self.seen, self.after) if d > MAX_OFF_UM]
        if far:
            why.append(f"{', '.join(far)} off after the fit ({MAX_OFF_UM:.0f} µm at most)")
        return "; ".join(why) or None

    def lines(self) -> list[tuple[str, str]]:
        """The log lines, (text, level): each spot, then what was found, or why nothing was."""
        out, off = [], dict(zip([s.n for s in self.seen], zip(self.before, self.after))) if self.cal else {}
        for s in self.spots:
            if s.px is None:
                out.append((f"calibration: spot {s.n} not seen (found on {s.frames} of {FRAMES_PER_SPOT} frames): too "
                            f"faint, or more than {SEARCH_UM:.0f} µm from where it was clicked", "warn"))
                continue
            moved = f": {off[s.n][0]:.1f} → {off[s.n][1]:.1f} µm off" if s.n in off else ""
            out.append((f"calibration: spot {s.n} seen at ({s.px[0]:.1f}, {s.px[1]:.1f}) px, clicked at "
                        f"({s.clicked[0]:.1f}, {s.clicked[1]:.1f}) ({s.frames} frames, within {s.spread_px:.1f} px)"
                        f"{moved}", "info"))
        if self.cal is None:
            out.append((f"calibration: nothing found: {self.why}", "error"))
            return out
        rms = float(np.sqrt((self.after ** 2).mean()))
        out.append((f"calibration found: {describe(self.cal)}; the spots {rms:.2f} µm off (rms; "
                    f"{np.sqrt((self.before ** 2).mean()):.2f} with the calibration they were placed with), "
                    f"{self.after.max():.1f} at most", "info"))
        if self.affine < rms - SHEAR_WARN_UM:
            out.append((f"calibration: a general affine (shear allowed) would leave them {self.affine:.2f} µm off "
                        f"(rms): the camera and SLM axes are not quite square, which X, Y, rotation and stretches "
                        f"cannot follow", "warn"))
        return out


def measure(frames, spots_px, spots_um, diameter: float, cal: Calibration, numbers=None) -> Result:
    """Each spot found on its frames (``frames[k]``, those of spot k; the median of all the spots' frames taken away),
    then the calibration closest to the spots seen (``cal``: the one they were placed with, their clicks turned into
    the µm asked of Wavefront)."""
    stacks = [np.mean(np.asarray(f, dtype=np.float64), axis=0) for f in frames]
    background = np.median(stacks, axis=0)
    shape = background.shape
    radii = (diameter / 2 / abs(cal.stretch_x), diameter / 2 / abs(cal.stretch_y))
    search = SEARCH_UM / cal.px_um
    spots = []
    for k, (spot_frames, clicked, um) in enumerate(zip(frames, spots_px, spots_um)):
        found = [p[:2] for p in (find_spot(f - background, clicked, radii, search) for f in spot_frames)
                 if p is not None]
        n = numbers[k] if numbers is not None else k + 1
        clicked, um = (float(clicked[0]), float(clicked[1])), (float(um[0]), float(um[1]))
        if len(found) < MIN_FRAMES_SEEN:
            spots.append(Seen(n, um, clicked, None, len(found)))
            continue
        xy = np.mean(found, axis=0)
        spread = max(float(np.hypot(*(np.asarray(p) - xy))) for p in found)
        spots.append(Seen(n, um, clicked, (float(xy[0]), float(xy[1])), len(found), spread))
    result = Result(spots, cal, shape)
    seen = result.seen
    if len(seen) < 3:
        result.why = f"only {len(seen)} of {len(spots)} spots seen (3 at least for X, Y, rotation and stretches)"
        return result
    problem = geometry_problem([s.um for s in seen], minimum=3)
    if problem:
        result.why = f"the {len(seen)} spots seen: {problem}"
        return result
    px, um = [s.px for s in seen], [s.um for s in seen]
    result.cal = fit(px, um, shape, cal).rounded()
    result.before, result.after = offsets(cal, px, um, shape), offsets(result.cal, px, um, shape)
    result.affine = affine_rms(px, um, shape)
    return result
