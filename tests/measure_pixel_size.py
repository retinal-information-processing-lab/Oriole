"""Measure the DMD pixel size on the sample from camera snaps of PixelSizeTest_768x768_5Frames.bin.

Snap on the epi camera (same objective, binning and focus as the experiment) while the hold vecs of
tests/make_pixel_size_test.py play: frame 2 (stripes X) and frame 3 (stripes Y) at least; frame 0 (dark), 1 (bright)
and 4 (L) give the orientation and where the DMD centre lands; an MEA lit by frame 1 can serve as the camera's ruler.

    the stripe period on the camera (camera px) is 32 DMD px  ->  DMD µm/px = period x camera µm/px / 32

The camera µm/px comes from, in this order: --ruler (two image points a known distance apart), --mea with
--mea-pitch-um (the electrode lattice, found by autocorrelation), else --cam-um-px (default 0.67: DHparams.m, 2x2).
Prints the results and saves a picture of what was found (--out).

    python tests/measure_pixel_size.py --sx F2.tif --sy F3.tif --dark F0.tif --bright F1.tif --l F4.tif
    python tests/measure_pixel_size.py --sx F2.tif --sy F3.tif --mea mea.tif --mea-pitch-um 60
    python tests/measure_pixel_size.py --sx F2.tif --sy F3.tif --ruler 102 80 598 84 300
"""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi
from scipy import optimize

BIN_JSON = Path(r"E:\VisualStim_DMD\data\binvecs\Patterned_OSS_Test\BIN\PixelSizeTest_768x768_5Frames.bin.json")
CAM_UM_PX = 0.67        # DHparams.m, epi camera binned 2x2


# ---------------------------------------------------------------- images
def load(path) -> np.ndarray:
    path = Path(path)
    if path.suffix.lower() in (".tif", ".tiff"):
        import tifffile
        a = tifffile.imread(path)
    else:
        import imageio.v3 as iio
        a = iio.imread(path)
    a = np.asarray(a, dtype=float)
    if a.ndim == 3:
        a = a[..., :3].mean(-1) if a.shape[-1] in (3, 4) else a.mean(0)
    if a.ndim != 2:
        raise SystemExit(f"{path}: not a 2-D image (shape {a.shape})")
    top = a.max()
    if top in (255, 4095, 16383, 65535) and (a == top).sum() > 5e-4 * a.size:
        print(f"WARNING {path.name}: {(a == top).sum()} pixels at {top:.0f}, saturated? Lower the exposure.")
    return a


def normalise(img, dark=None, bright=None) -> np.ndarray:
    a = img - (dark if dark is not None else 0)
    if bright is not None:
        b = bright - (dark if dark is not None else 0)
        a = a / np.maximum(b, 0.05 * np.percentile(b, 99))
    return a


# ---------------------------------------------------------------- stripes
def _prep(a):
    a = a - a.mean()
    return a * np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1]))


def _amp(a, f):
    """|DFT| of ``a`` at the continuous frequency f = (fx, fy), cycles per camera pixel."""
    h, w = a.shape
    return abs(np.exp(-2j * np.pi * f[1] * np.arange(h)) @ a @ np.exp(-2j * np.pi * f[0] * np.arange(w)))


def _refine(a, f0, step):
    amp0 = _amp(a, f0) or 1.0
    res = optimize.minimize(lambda f: -_amp(a, f) / amp0, f0, method="Nelder-Mead",
                            options={"initial_simplex": [f0, f0 + [step, 0], f0 + [0, step]],
                                     "xatol": 1e-10, "fatol": 1e-12, "maxiter": 4000})
    return res.x


def stripe_frequency(img, min_period=4.0):
    """Main stripe frequency (fx, fy) in cycles per camera px (sign arbitrary), and the period in each quadrant."""
    h, w = img.shape
    a, pad = _prep(img), 4
    spec = np.abs(np.fft.rfft2(a, s=(pad * h, pad * w)))
    fy, fx = np.fft.fftfreq(pad * h)[:, None], np.fft.rfftfreq(pad * w)[None, :]
    fr = np.hypot(fx, fy)
    spec[(fr < 3 / min(h, w)) | (fr > 1 / min_period)] = 0
    iy, ix = np.unravel_index(np.argmax(spec), spec.shape)
    step = 1 / (pad * max(h, w))
    f = _refine(a, np.array([fx[0, ix], fy[iy, 0]]), step)
    quads = [_refine(_prep(img[r:r + h // 2, c:c + w // 2]), f, step)
             for r in (0, h // 2) for c in (0, w // 2)]
    return f, [1 / np.hypot(*q) for q in quads]


# ---------------------------------------------------------------- L
def otsu(v) -> float:
    hist, edges = np.histogram(v, 512)
    mids = (edges[:-1] + edges[1:]) / 2
    w0 = np.cumsum(hist)
    w1 = w0[-1] - w0
    m0 = np.cumsum(hist * mids) / np.maximum(w0, 1)
    m1 = ((hist * mids).sum() - np.cumsum(hist * mids)) / np.maximum(w1, 1)
    return float(mids[np.argmax(w0 * w1 * (m0 - m1) ** 2)])


def _skew(v):
    return float(((v - v.mean()) ** 3).mean())


def _edge(v, a, b, a_rng, b_rng, rising):
    """Where the pixels with b in b_rng cross half-way between dark and lit along a, within a_rng (camera px).
    rising: lit towards higher a. None when too few pixels."""
    sel = (b >= b_rng[0]) & (b <= b_rng[1]) & (a >= a_rng[0]) & (a <= a_rng[1])
    if sel.sum() < 50:
        return None
    bins = np.arange(a_rng[0], a_rng[1] + 0.25, 0.25)
    idx = np.digitize(a[sel], bins) - 1
    n = np.bincount(idx, minlength=len(bins))
    ok = n > 0
    x = bins[ok] + 0.125
    prof = ndi.uniform_filter1d(np.bincount(idx, v[sel], minlength=len(bins))[ok] / n[ok], 3)
    if not rising:
        x, prof = x[::-1], prof[::-1]
    k = max(3, len(prof) // 6)
    half = (np.median(prof[:k]) + np.median(prof[-k:])) / 2
    i = int(np.argmax(prof >= half))
    if i == 0 or prof[i] == prof[i - 1]:
        return None
    return float(x[i - 1] + (half - prof[i - 1]) / (prof[i] - prof[i - 1]) * (x[i] - x[i - 1]))


def l_geometry(img, ux, uy, kx, ky, L):
    """Signs of the camera directions of DMD +x and +y, the camera point of the L's outer corner (= DMD centre)
    and the L's extents along x and y in camera px. The L: long arm from the corner to -y, short arm to +x.
    kx, ky: camera px per DMD px along x, y. Edges at the 50 % crossing of the intensity across them."""
    m = ndi.binary_opening(img > otsu(img.ravel()))
    lab, n = ndi.label(m)
    if not n:
        return None
    k = int(np.argmax(ndi.sum(m, lab, range(1, n + 1)))) + 1
    blob = lab == k
    ys, xs = np.nonzero(blob)
    r = np.c_[xs + 0.5, ys + 0.5]
    a, b = r @ ux, r @ uy
    if _skew(a) < 0:            # along +x the mass sits at the corner (low) end: long tail to +x
        ux, a = -ux, -a
    if _skew(b) > 0:            # along +y the mass sits at the corner (high) end: long tail to -y
        uy, b = -uy, -b
    a0, a1, b0, b1 = a.min(), a.max(), b.min(), b.max()          # rough edges (pixel centres)
    yy, xx = np.mgrid[0:img.shape[0], 0:img.shape[1]]
    P = np.c_[xx.ravel() + 0.5, yy.ravel() + 0.5]
    A, Bc, v = P @ ux, P @ uy, img.ravel()
    tx, ty = L["thickness_px"] * kx, L["thickness_px"] * ky
    e_x0 = _edge(v, A, Bc, (a0 - tx / 2, a0 + tx / 2), (b1 - 0.9 * L["long_arm_px"] * ky, b1 - 1.5 * ty), True)
    e_y1 = _edge(v, Bc, A, (b1 - ty / 2, b1 + ty / 2), (a0 + 1.5 * tx, a0 + 0.9 * L["short_arm_px"] * kx), False)
    e_x1 = _edge(v, A, Bc, (a1 - tx / 2, a1 + tx / 2), (b1 - 0.8 * ty, b1 - 0.2 * ty), False)
    e_y0 = _edge(v, Bc, A, (b0 - ty / 2, b0 + ty / 2), (a0 + 0.2 * tx, a0 + 0.8 * tx), True)
    a0, b1 = (e_x0 if e_x0 is not None else a0 - .5), (e_y1 if e_y1 is not None else b1 + .5)
    a1, b0 = (e_x1 if e_x1 is not None else a1 + .5), (e_y0 if e_y0 is not None else b0 - .5)
    corner = np.linalg.solve(np.array([ux, uy]), [a0, b1])
    cut = bool(blob[0].any() or blob[-1].any() or blob[:, 0].any() or blob[:, -1].any())
    return {"ux": ux, "uy": uy, "corner": corner, "ext_x": a1 - a0, "ext_y": b1 - b0, "blob": blob, "cut": cut,
            "subpixel": e_x0 is not None and e_y1 is not None}


# ---------------------------------------------------------------- MEA lattice
def lattice(img):
    """Electrode lattice vectors (camera px, columns) from the autocorrelation, and the AC peaks used."""
    h, w = img.shape
    a = img - ndi.gaussian_filter(img, min(h, w) / 20)
    a = a * np.outer(np.hanning(h), np.hanning(w))
    ac = np.fft.fftshift(np.fft.irfft2(np.abs(np.fft.rfft2(a, s=(2 * h, 2 * w))) ** 2, s=(2 * h, 2 * w)))
    ac /= ac.max()
    yy, xx = np.mgrid[-h:h, -w:w]
    rr = np.hypot(xx, yy)
    prof = ndi.mean(ac, labels=rr.astype(int), index=np.arange(min(h, w) // 2))
    rmin = next((i for i in range(2, len(prof) - 1) if prof[i] <= prof[i - 1] and prof[i] <= prof[i + 1]), 3)
    pk = (ac == ndi.maximum_filter(ac, size=5)) & (rr > rmin) & (rr < min(h, w) / 2)
    ys, xs = np.nonzero(pk)
    if len(ys) < 2:
        return None, None, ac

    def sub(y, x):              # parabolic sub-pixel peak
        c = ac[y, x]
        dx = (ac[y, x - 1] - ac[y, x + 1]) / (2 * (ac[y, x - 1] - 2 * c + ac[y, x + 1]) or 1)
        dy = (ac[y - 1, x] - ac[y + 1, x]) / (2 * (ac[y - 1, x] - 2 * c + ac[y + 1, x]) or 1)
        return np.array([x - w + dx, y - h + dy])

    vals = ac[ys, xs]
    order = np.argsort(-vals)
    v = [sub(ys[i], xs[i]) for i in order]
    v1 = v[0]
    v2 = next((u for u in v[1:] if abs(u @ v1) / (np.hypot(*u) * np.hypot(*v1)) < 0.5), None)
    if v2 is None:
        return None, None, ac
    B = np.c_[v1, v2]
    pts, ns = [], []
    for i, u in zip(order, v):
        if vals[i] < 0.2 * vals[order[0]] or np.hypot(*u) > 4 * max(np.hypot(*v1), np.hypot(*v2)):
            continue
        nn = np.round(np.linalg.solve(B, u))
        if nn.any() and np.hypot(*(B @ nn - u)) < 0.15 * np.hypot(*v1):
            pts.append(u)
            ns.append(nn)
    B = np.linalg.lstsq(np.array(ns), np.array(pts), rcond=None)[0].T
    return B, np.array(pts), ac


# ---------------------------------------------------------------- Oriole's visual calibration
def oriole_calibration(A, corner, s, shape):
    """Oriole's model, µm = R(-rot) diag(stretch_x, stretch_y) (p + 0.5 - image centre) + (x, y), then
    DMD px = µm / s + frame centre, fitted to the measured camera -> DMD mapping (A: camera px per DMD px)."""
    h, w = shape
    M = s * np.linalg.inv(A)
    T = M @ (np.array([w / 2, h / 2]) - corner)
    th = np.radians(np.arange(-180, 180, 0.005))
    c, sn = np.cos(th), np.sin(th)
    d01 = c * M[0, 1] + sn * M[1, 1]                # R(-th) M, off-diagonal terms
    d10 = -sn * M[0, 0] + c * M[1, 0]
    t = th[np.argmin(d01 ** 2 + d10 ** 2)]
    D = np.array([[np.cos(t), np.sin(t)], [-np.sin(t), np.cos(t)]]) @ M
    sx, sy = D[0, 0], D[1, 1]
    if abs(t) > np.pi / 2:                          # same matrix with |rotation| <= 90°
        t, sx, sy = t - np.sign(t) * np.pi, -sx, -sy
    resid = np.hypot(D[0, 1], D[1, 0]) / np.mean(np.abs([sx, sy]))
    return {"x_um": float(T[0]), "y_um": float(T[1]), "rot_deg": float(-np.degrees(t)),
            "stretch_x": float(sx), "stretch_y": float(sy)}, float(resid)


def axis_name(v) -> str:
    """The camera axis a direction of unknown sign lies along."""
    ang = (np.degrees(np.arctan2(v[1], v[0])) + 90) % 180 - 90
    return f"{'horizontal' if abs(ang) < 45 else 'vertical'} axis ({ang:+.2f}°)"


def compass(v) -> str:
    ang = np.degrees(np.arctan2(v[1], v[0]))       # camera image: 0 = right, +90 = down
    name = {0: "right", 90: "down", 180: "left", -180: "left", -90: "up"}[int(round(ang / 90)) * 90]
    return f"{name} ({ang:+.2f}°)"


# ---------------------------------------------------------------- main
def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--sx", required=True, help="snap of frame 2 (stripes along DMD x)")
    p.add_argument("--sy", required=True, help="snap of frame 3 (stripes along DMD y)")
    p.add_argument("--dark", help="snap of frame 0 (dark)")
    p.add_argument("--bright", help="snap of frame 1 (bright)")
    p.add_argument("--l", help="snap of frame 4 (L): orientation and DMD centre")
    p.add_argument("--cam-um-px", type=float, default=CAM_UM_PX, help=f"camera µm/px (default {CAM_UM_PX})")
    p.add_argument("--mea", help="image of an MEA's electrodes (e.g. lit by frame 1), for the camera µm/px")
    p.add_argument("--mea-pitch-um", type=float, help="electrode pitch, µm (array size / (electrodes per row - 1))")
    p.add_argument("--ruler", type=float, nargs=5, metavar=("X1", "Y1", "X2", "Y2", "UM"),
                   help="two image points (px) a known distance (µm) apart, for the camera µm/px")
    p.add_argument("--bin-json", type=Path, default=BIN_JSON, help="the test bin's .json (stripe period, L)")
    p.add_argument("--out", type=Path, help="picture of what was found (default: next to --sx)")
    a = p.parse_args()

    info = json.loads(a.bin_json.read_text())
    period = info["stripe_period_px"]
    dmd_h, dmd_w = info["dmd_shape"]
    L = info["L"]

    imgs = {k: load(getattr(a, k)) for k in ("sx", "sy", "dark", "bright", "l") if getattr(a, k)}
    shapes = {v.shape for v in imgs.values()}
    if len(shapes) != 1:
        raise SystemExit(f"the snaps differ in size: {shapes}")
    shape = shapes.pop()
    dark, bright = imgs.get("dark"), imgs.get("bright")
    lines = []
    say = lambda s="": (print(s), lines.append(s))     # noqa: E731

    # camera scale
    B = pts = ac = None
    if a.ruler:
        x1, y1, x2, y2, um = a.ruler
        cam, cam_src = um / np.hypot(x2 - x1, y2 - y1), f"ruler: {um:g} µm over {np.hypot(x2 - x1, y2 - y1):.2f} px"
    elif a.mea:
        if not a.mea_pitch_um:
            raise SystemExit("--mea needs --mea-pitch-um")
        B, pts, ac = lattice(load(a.mea))
        if B is None:
            raise SystemExit("no electrode lattice found in the MEA image: use --ruler instead")
        l1, l2 = np.hypot(*B[:, 0]), np.hypot(*B[:, 1])
        cam = a.mea_pitch_um / ((l1 + l2) / 2)
        ang = np.degrees(np.arccos(abs(B[:, 0] @ B[:, 1]) / (l1 * l2)))
        cam_src = (f"MEA lattice: {l1:.2f} and {l2:.2f} px ({a.mea_pitch_um:g} µm pitch, {len(pts)} peaks, "
                   f"{ang:.1f}° apart)")
    else:
        cam, cam_src = a.cam_um_px, "given (--cam-um-px)"
    say(f"camera            {cam:.4f} µm/px   [{cam_src}]")

    # stripes
    res = {}
    for key, axis in (("sx", "x"), ("sy", "y")):
        img = normalise(imgs[key], dark, bright)
        f, quads = stripe_frequency(img)
        per = 1 / np.hypot(*f)
        res[axis] = {"f": f, "period": per, "u": f / np.hypot(*f), "k": per / period, "um": per * cam / period,
                     "img": img}
        say(f"stripes {axis}         period {per:.3f} camera px (quadrants {min(quads):.3f}..{max(quads):.3f}), "
            f"along the camera's {axis_name(f)}  ->  DMD {axis} pixel = {per * cam / period:.4f} µm")
    sx_um, sy_um = res["x"]["um"], res["y"]["um"]
    s = (sx_um + sy_um) / 2
    axes_angle = np.degrees(np.arccos(abs(res["x"]["u"] @ res["y"]["u"])))
    say(f"DMD pixel         {s:.4f} µm (x/y = {sx_um / sy_um:.4f}); DMD x and y axes {axes_angle:.2f}° apart "
        f"on the camera")
    say(f"DMD frame         {dmd_w} x {dmd_h} px = {dmd_w * sx_um:.1f} x {dmd_h * sy_um:.1f} µm; camera field "
        f"{shape[1] * cam:.1f} x {shape[0] * cam:.1f} µm")

    # L: orientation and centre
    geo = None
    if "l" in imgs:
        geo = l_geometry(normalise(imgs["l"], dark, bright), res["x"]["u"], res["y"]["u"], res["x"]["k"],
                         res["y"]["k"], L)
    if geo:
        ux, uy = geo["ux"], geo["uy"]
        det = ux[0] * uy[1] - ux[1] * uy[0]
        say(f"orientation       DMD +x -> camera {compass(ux)}, DMD +y -> camera {compass(uy)}: "
            + ("rotation only, no mirror" if det > 0 else "MIRRORED (and rotated)"))
        say(f"DMD centre        camera ({geo['corner'][0]:.2f}, {geo['corner'][1]:.2f}) px; image centre "
            f"({shape[1] / 2:.1f}, {shape[0] / 2:.1f})" + ("" if geo["subpixel"] else "   (rough: corner edges not "
                                                          "measurable, ±1 px)"))
        say(f"L arms (check)    x {geo['ext_x']:.1f} camera px = {L['short_arm_px']} DMD px -> "
            f"{geo['ext_x'] * cam / L['short_arm_px']:.4f} µm/px;  y {geo['ext_y']:.1f} camera px = "
            f"{L['long_arm_px']} DMD px -> {geo['ext_y'] * cam / L['long_arm_px']:.4f} µm/px"
            + ("   (L cut by the image edge: ignore)" if geo["cut"] else ""))
        A = np.c_[ux * res["x"]["k"], uy * res["y"]["k"]]
        cal, resid = oriole_calibration(A, geo["corner"], s, shape)
        say(f"Oriole visual     pixel_size_um {s:.4f}, dmd {dmd_w} x {dmd_h}: X {cal['x_um']:.2f} µm, "
            f"Y {cal['y_um']:.2f} µm, rotation {cal['rot_deg']:.2f}°, stretch {cal['stretch_x']:.4f} / "
            f"{cal['stretch_y']:.4f} (fit residual {100 * resid:.2f} %)")
    elif "l" in imgs:
        say("L                 not found")
    else:
        say("L                 no snap (--l): axes known up to their sign, no DMD centre")

    # picture
    out = a.out or Path(a.sx).with_name("pixel_size_report.png")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    n = 3 + (ac is not None)
    fig, axs = plt.subplots(1, n, figsize=(5.2 * n, 6.4))
    for ax, axis in zip(axs, ("x", "y")):
        r = res[axis]
        ax.imshow(r["img"], cmap="gray")
        c = np.array([shape[1] / 2, shape[0] / 2])
        u = geo["u" + axis] if geo else r["u"]
        ax.annotate("", c + u * 5 * r["period"], c, arrowprops={"arrowstyle": "->", "color": "r", "lw": 2})
        ax.set_title(f"stripes {axis}: {r['period']:.2f} px -> {r['um']:.4f} µm/px\narrow: 5 periods along DMD "
                     f"+{axis}" + ("" if geo else " (sign unknown without the L)"), fontsize=9)
    ax = axs[2]
    if geo:
        ax.imshow(normalise(imgs["l"], dark, bright), cmap="gray")
        ax.contour(geo["blob"], [0.5], colors="y", linewidths=0.8)
        c = geo["corner"]
        for u, k, col, lab in ((geo["ux"], res["x"]["k"], "r", "+x"), (geo["uy"], res["y"]["k"], "c", "+y")):
            e = c + u * k * 100
            ax.annotate("", e, c, arrowprops={"arrowstyle": "->", "color": col, "lw": 2})
            ax.text(*e, lab, color=col, fontsize=12)
        ax.plot(*c, "m+", ms=14, mew=2)
        ax.set_title("L: DMD centre (+) and DMD axes (100 px)")
    else:
        ax.axis("off")
    if ac is not None:
        ax = axs[3]
        h, w = shape
        ax.imshow(ac[h // 2:3 * h // 2, w // 2:3 * w // 2], cmap="magma", extent=(-w / 2, w / 2, h / 2, -h / 2))
        ax.plot(pts[:, 0], pts[:, 1], "c+", ms=10)
        for v in B.T:
            ax.annotate("", v, (0, 0), arrowprops={"arrowstyle": "->", "color": "w", "lw": 2})
        ax.set_title("MEA autocorrelation: lattice")
    fig.suptitle("\n".join(lines), fontsize=7.5, family="monospace", ha="left", x=0.01, y=0.99)
    fig.tight_layout(rect=(0, 0.01, 1, 0.80))
    fig.savefig(out, dpi=110)
    print(f"\npicture: {out}")


if __name__ == "__main__":
    main()
