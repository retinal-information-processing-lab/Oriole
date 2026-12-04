"""DMD orientation test: a bin with an L, to see how the microscope's mirrors turn the DMD projection.

    conda run -n oriole --no-capture-output python tools/make_l_bin.py [--out FILE.bin] [--rows R --cols C]

Frame 0: an upright L lit on black (stem on the left, foot at the bottom pointing right, the stem longer than
the foot); frame 1: its negative. Written as Oriole writes its spot bins (rig 3: polarity and left-right flip
applied on write). The frame size is the DMD rows / columns of Oriole's settings unless given.
Next to the bin, ``<bin>.png`` shows the L as Oriole means it: compare it with the camera image of the
projection to read the rotation / mirror between the two.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from oriole.config import Config          # noqa: E402
from oriole.visual import l_mask, write_l_bin   # noqa: E402


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", default="L_orientation.bin", help="bin to write (default: L_orientation.bin)")
    p.add_argument("--rows", type=int, help="DMD frame rows (default: Oriole's settings)")
    p.add_argument("--cols", type=int, help="DMD frame columns (default: Oriole's settings)")
    a = p.parse_args(argv)

    config = Config.load()
    if a.rows:
        config.dmd_height = a.rows
    if a.cols:
        config.dmd_width = a.cols
    out = write_l_bin(a.out, config)
    Image.fromarray(l_mask(config.dmd_shape).astype(np.uint8) * 255).save(str(out) + ".png")
    h, w = config.dmd_shape
    print(f"{out}: 2 frames {w} x {h} (frame 0 the L, frame 1 its negative); preview {out}.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
