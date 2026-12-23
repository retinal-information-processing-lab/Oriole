"""A vec holding one DMD frame, with the LED mix of column 2 (Plerion / film.exe).

Columns of a vec line: SLM trigger, DMD frame, LED mix, shutter, marker. In Plerion's LED lists (OSS, power curves)
mix 0 is 0 V: the LEDs off, so a frame shown with mix 0 stays dark. Give the mix of the list loaded in Plerion that
lights the DMD.

    python tests/make_hold_vec.py --mix 49
    python tests/make_hold_vec.py --mix 3 --frame 0 --seconds 300 --freq 40
"""
import argparse
from pathlib import Path

VEC_DIR = Path(r"E:\VisualStim_DMD\data\binvecs\Patterned_OSS_Test\VEC")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--mix", type=int, required=True, help="LED mix (column 2) of the list loaded in Plerion")
    p.add_argument("--frame", type=int, default=0, help="DMD frame shown (default 0)")
    p.add_argument("--seconds", type=float, default=300, help="how long, s (default 300)")
    p.add_argument("--freq", type=float, default=40, help="frame rate typed in Plerion, Hz (default 40)")
    p.add_argument("--out", type=Path, help="vec path (default: VEC folder of Patterned_OSS_Test)")
    a = p.parse_args()
    n = a.seconds * a.freq
    if n < 1 or abs(n - round(n)) > 1e-9:
        raise SystemExit(f"{a.seconds} s at {a.freq} Hz is not a whole number of DMD frames")
    n = round(n)
    out = a.out or VEC_DIR / f"Hold_Frame{a.frame}_Mix{a.mix}_{a.seconds:g}s_{a.freq:g}Hz.vec"
    if out.exists():
        raise SystemExit(f"already there: {out}")
    out.write_text("\n".join([f"0 {n} 0 0 0"] + [f"0 {a.frame} {a.mix} 0 0"] * n) + "\n", newline="\n")
    print(out)


if __name__ == "__main__":
    main()
