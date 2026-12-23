import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from oriole.config import Config  # noqa: E402
from oriole.wavefront import LinkError  # noqa: E402
from oriole.wavefront.wf4.link import wrap  # noqa: E402

# Lab stimulus bin (not in the repository). When absent, an equivalent synthetic bin is generated:
# 15 frames of 672x672 written for rig 3, frame 0 black, 1 white, 2 grey (128), then gratings.
_LAB_BIN = ROOT / "ReversingGrating" / "Bin_Files" / "ReversingGrating_OssStim_MEA3_12SpatialPatterns.bin"


def _synthetic_lab_bin(path: Path, seed: int) -> Path:
    from oriole.binfile import BinFile, apply_write_transform
    n, h, w = 15, 672, 672
    rng = np.random.default_rng(seed)
    with BinFile(str(path), w, h, rig_id=3, nb_images=n, mode="w") as bf:
        bf.append(apply_write_transform(np.zeros((h, w)), 3).tobytes())        # black
        bf.append(apply_write_transform(np.ones((h, w)), 3).tobytes())         # white
        bf.append(np.full((h, w), 255 - 128, np.uint8).tobytes())              # grey 128 after polarity undo
        for i in range(n - 3):
            period = int(rng.integers(8, 96))
            grating = ((np.arange(w) // period) % 2).astype(float)[None, :].repeat(h, axis=0)
            bf.append(grating if i % 2 == 0 else grating.T)
    return path


def _lab_bin_or_synthetic(lab_path: Path, name: str, seed: int) -> Path:
    if lab_path.exists() and not os.environ.get("ORIOLE_TEST_SYNTHETIC_BIN"):
        return lab_path
    cache = Path(tempfile.gettempdir()) / "oriole_tests"
    cache.mkdir(exist_ok=True)
    path = cache / name
    if not path.exists() or path.stat().st_size != 15 * 672 * 672 + 8:
        _synthetic_lab_bin(path, seed)
    return path


EXISTING_BIN = _lab_bin_or_synthetic(_LAB_BIN, "synthetic_reversing.bin", 1)


@pytest.fixture
def config():
    return Config(dmd_height=672, dmd_width=672, pixel_size_um=2.5)


def spot_frame(spots_px, radii_px, rng, shape=(512, 672), peak=60.0, noise=4.0, zero_order=None) -> np.ndarray:
    """An epi frame as the rig's camera gives it under holo spots: a background of 200 with a brighter band on the
    left and noise, each spot a disc (an ellipse of ``radii_px``, at click coordinates) of speckle, and a fixed zero
    order (x, y) if asked, brighter than the spots."""
    h, w = shape
    img = 200.0 + 6.0 * (np.arange(w) < 60)[None, :] + rng.normal(0.0, noise, shape)
    rx, ry = radii_px
    sub = (np.arange(4) + 0.5) / 4
    for x, y in spots_px:
        x0, x1 = max(int(x - rx) - 1, 0), min(int(x + rx) + 2, w)
        y0, y1 = max(int(y - ry) - 1, 0), min(int(y + ry) + 2, h)
        if x1 <= x0 or y1 <= y0:
            continue
        xs, ys = (np.arange(x0, x1)[:, None] + sub).ravel(), (np.arange(y0, y1)[:, None] + sub).ravel()
        inside = ((xs[None, :] - x) / rx) ** 2 + ((ys[:, None] - y) / ry) ** 2 <= 1
        cover = inside.reshape(y1 - y0, 4, x1 - x0, 4).mean(axis=(1, 3))
        img[y0:y1, x0:x1] += peak * cover * rng.exponential(1.0, cover.shape)
    if zero_order is not None:
        yy, xx = np.mgrid[:h, :w]
        img += 4 * peak * np.exp(-((xx + 0.5 - zero_order[0]) ** 2 + (yy + 0.5 - zero_order[1]) ** 2) / 18.0)
    return img


class FakeLink:
    """Wavefront IV's TCP server as Oriole sees it (wavefront.tcp.TcpLink): the scripts sent, in order (unwrapped),
    and their ids. A ping or a Load answers at once while ``runs`` (Tcp server ticked); a mask's script answers once the
    test has Wavefront save its mask (answer()). ``down``: not reachable."""
    PORT = 59454

    def __init__(self, port_file=None):
        self.sent, self.sids, self.queue = [], [], []
        self.down, self.runs, self.port, self.connections, self.next_id = False, True, None, 0, 100

    def script(self, js: str) -> tuple[int, str]:
        self.next_id += 1
        return self.next_id, wrap(js, self.next_id)

    def send(self, js: str) -> int:
        if self.down:
            raise LinkError(f"Wavefront IV not reachable over TCP (port {self.PORT}): refused")
        if self.port is None:
            self.port, self.connections = self.PORT, self.connections + 1
        sid, _ = self.script(js)
        self.sent.append(js)
        self.sids.append(sid)
        if self.runs and "saveProfile" not in js:
            self.answer(sid)
        return sid

    def answer(self, sid: int | None = None, error: str = ""):
        """Wavefront ran script ``sid`` (the last one sent): DONE, or ERROR with ``error``."""
        if self.runs:
            self.queue.append(("ERROR" if error else "DONE", self.sids[-1] if sid is None else sid, error))

    def answers(self):
        out, self.queue = self.queue, []
        return out

    def close(self):
        self.port = None


def dots_image(seen_px, radius_px, rng, shape=(512, 672), peak=400.0, noise=6.0, peaks=None, halo=0.0,
               glows=()) -> np.ndarray:
    """A camera image of DMD dots: soft discs of ``radius_px`` at ``seen_px`` (click coordinates), uneven in
    brightness (lighting falling off across the image; ``peaks``: each its own), on an offset with a gentle slope and
    noise. ``halo``: each dot's scattered light, a broad glow of this part of its peak; ``glows``: broad blobs
    (x, y, sigma, height) such as cells."""
    h, w = shape
    yy, xx = np.mgrid[0:h, 0:w] + 0.5
    img = 100.0 + 0.02 * xx + rng.normal(0, noise, shape)
    pts = np.asarray(seen_px, float).reshape(-1, 2)
    for (x, y), top in zip(pts, peaks if peaks is not None else [peak] * len(pts)):
        light = top * np.exp(-(((x - w * 0.4) / w) ** 2 + ((y - h * 0.6) / h) ** 2))
        r = np.hypot(xx - x, yy - y)
        img += light * 0.5 * (1 - np.tanh((r - radius_px) / 3.0)) + halo * light * np.exp(-(r / (3 * radius_px)) ** 2)
    for x, y, sigma, height in glows:
        img += height * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * sigma ** 2))
    return img
