"""DMD pixel-size test: a 768x768 bin to image on the epi camera, hold vecs to snap each frame, and an L flash vec.

Frames (drawn in Oriole's frame coordinates: row 0 = top, column 0 = left, x = column, y = row, as visual.py;
written through Oriole's BinFile for rig 3, i.e. polarity reversed + np.fliplr, as Oriole writes its spots):

    0  dark                 everything off
    1  bright               everything on (also lights an MEA to image its electrodes as a ruler)
    2  stripes X            bars across x: on for 16 columns, off for 16 (period 32 px along DMD x)
    3  stripes Y            the same along y (period 32 px along DMD y)
    4  L                    outer corner of the L at the frame centre: long arm up (-y), short arm right (+x)

Snap frames 2 and 3 (and 0, 1, 4) on the camera, then measure with tests/measure_pixel_size.py:
DMD µm/px = stripe period on the camera (camera px) x camera µm/px / 32, for x and y separately.

Vecs (Plerion / film.exe: header "0 <lines> 0 0 0", then "0 <frame> 0 0 0" per DMD frame). The rate is typed in
Plerion, not in the vec: durations below assume --freq (default 40 Hz).

    python tests/make_pixel_size_test.py
    python tests/make_pixel_size_test.py --hold-s 300 --freq 40 --force
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from oriole.binfile import BinFile  # noqa: E402

ROOT = Path(r"E:\VisualStim_DMD\data\binvecs\Patterned_OSS_Test")
N = 768                 # frame is N x N, like the lab's other MEA3 bins
PERIOD = 32             # stripe period, DMD px (half on, half off)
L_LONG, L_SHORT, L_THICK = 200, 120, 24     # DMD px
NAMES = ["dark", "bright", f"stripesX{PERIOD}px", f"stripesY{PERIOD}px", "L"]


def frames() -> list[np.ndarray]:
    yy, xx = np.mgrid[0:N, 0:N]
    c = N // 2                                   # the frame centre is the corner between pixels c-1 and c
    lmask = np.zeros((N, N), bool)
    lmask[c - L_LONG:c, c:c + L_THICK] = True    # long arm, from the centre up
    lmask[c - L_THICK:c, c:c + L_SHORT] = True   # short arm, from the centre right
    return [np.zeros((N, N)), np.ones((N, N)),
            ((xx // (PERIOD // 2)) % 2 == 0).astype(float),
            ((yy // (PERIOD // 2)) % 2 == 0).astype(float),
            lmask.astype(float)]


def write_vec(path: Path, frame_ids: list[int]):
    path.write_text("\n".join([f"0 {len(frame_ids)} 0 0 0"] + [f"0 {f} 0 0 0" for f in frame_ids]) + "\n",
                    newline="\n")


def n_frames(seconds: float, freq: float) -> int:
    n = seconds * freq
    if n < 1 or abs(n - round(n)) > 1e-9:
        raise SystemExit(f"{seconds} s at {freq} Hz is not a whole number of DMD frames")
    return round(n)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--freq", type=float, default=40, help="DMD frame rate typed in Plerion, Hz (default 40)")
    p.add_argument("--hold-s", type=float, default=120, help="how long each hold vec shows its frame, s (default 120)")
    p.add_argument("--on-ms", type=float, default=500, help="L flash: L on, ms (default 500)")
    p.add_argument("--off-ms", type=float, default=500, help="L flash: dark, ms (default 500)")
    p.add_argument("--reps", type=int, default=20, help="L flash repetitions (default 20)")
    p.add_argument("--bin-dir", type=Path, default=ROOT / "BIN")
    p.add_argument("--vec-dir", type=Path, default=ROOT / "VEC")
    p.add_argument("--force", action="store_true", help="overwrite existing outputs")
    a = p.parse_args()

    fr = frames()
    hold = n_frames(a.hold_s, a.freq)
    on, off = n_frames(a.on_ms / 1000, a.freq), n_frames(a.off_ms / 1000, a.freq)
    bin_path = a.bin_dir / f"PixelSizeTest_{N}x{N}_{len(fr)}Frames.bin"
    vecs = {a.vec_dir / f"PixelSizeTest_F{i}_{name}_hold{a.hold_s:g}s_{a.freq:g}Hz.vec": [i] * hold
            for i, name in enumerate(NAMES)}
    vecs[a.vec_dir / f"PixelSizeTest_FlashL_{a.freq:g}Hz_on{a.on_ms:g}ms-off{a.off_ms:g}ms_{a.reps}rep.vec"] = \
        ([4] * on + [0] * off) * a.reps
    outs = [bin_path, Path(str(bin_path) + ".json"), *vecs]
    taken = [o for o in outs if o.exists()]
    if taken and not a.force:
        raise SystemExit("already there (use --force to overwrite):\n  " + "\n  ".join(map(str, taken)))

    a.bin_dir.mkdir(parents=True, exist_ok=True)
    a.vec_dir.mkdir(parents=True, exist_ok=True)
    with BinFile(str(bin_path), N, N, rig_id=3, nb_images=len(fr), mode="w") as bf:
        for f in fr:
            bf.append(f)
    info = {"bin": bin_path.name, "created": datetime.now().isoformat(timespec="seconds"), "rig_id": 3,
            "dmd_shape": [N, N], "coordinates": "Oriole frame coordinates (x = column, y = row down, centre at "
            f"({N // 2}, {N // 2}) = corner between pixels); stored bytes = fliplr(255 * (1 - frame))",
            "frames": {str(i): n for i, n in enumerate(NAMES)},
            "stripe_period_px": PERIOD,
            "L": {"corner_px": [N // 2, N // 2], "long_arm_px": L_LONG, "long_arm_direction": "-y (up)",
                  "short_arm_px": L_SHORT, "short_arm_direction": "+x (right)", "thickness_px": L_THICK},
            "vecs": {v.name: f"{len(ids)} frames ({len(ids) / a.freq:g} s at {a.freq:g} Hz)"
                     for v, ids in vecs.items()}}
    Path(str(bin_path) + ".json").write_text(json.dumps(info, indent=2))
    for v, ids in vecs.items():
        write_vec(v, ids)
    print("\n".join(map(str, outs)))


if __name__ == "__main__":
    main()
