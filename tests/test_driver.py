"""The driver without the window (no Qt), driving a pretend Wavefront version: what a new version (Wavefront V) gets
by implementing wavefront.Wavefront, and nothing more."""
import json

import numpy as np
import pytest

from oriole import driver, holo
from oriole.calibration import HOLO_DEFAULT
from oriole.driver import Driver
from oriole.wavefront import Process, Wavefront
from tests.conftest import FakeLink


class Pretend(Wavefront):
    """A Wavefront on a pretend PC: running from its root, ready; its server FakeLink (a mask's script answers once the
    test saved its mask: _saved)."""
    KEY, NAME, READY = "T", "Wavefront T", True
    LAUNCHER, OUTPUT_FOLDER = "wfdIV.exe", "GeneratedPhasemasks"   # its folder swept as Wavefront IV's (holo)
    SCRIPTS_HINT = "switch its server on"
    supported = True

    def new_link(self):
        return FakeLink()

    def running(self):
        return Process(7, self.root)

    def window_open(self, pid):
        return True

    def mask_script(self, name, x_um, y_um, diameter_um):
        return f"save {name} at {x_um:.1f},{y_um:.1f} Ø {diameter_um:.1f} (saveProfile)"

    def load_script(self, png):
        return f"load {png}"


class View:
    def __init__(self):
        self.lines, self.slm, self.changes = [], [], 0

    def log(self, text, level="info"):
        self.lines.append((level, text))

    def wavefront_changed(self):
        self.changes += 1

    def masks_changed(self):
        self.changes += 1

    def slm_changed(self, spot):
        self.slm.append(spot)

    def poll_soon(self):
        pass


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(driver, "STORE_SETTLE_S", 0)
    root = tmp_path / "wfdT"
    (root / "GeneratedPhasemasks").mkdir(parents=True)
    (root / "wfdIV.exe").touch()
    session = tmp_path / "experiment" / "Phasemasks"
    session.mkdir(parents=True)
    view = View()
    d = Driver(Pretend(root), view)
    d.watch()                                           # running, ready: pinged FIRST_CHECK_S later
    d.check_at -= driver.FIRST_CHECK_S
    d.poll()
    return d, view, session


def _saved(d: Driver):
    """Wavefront saved the mask of the script sent last, then answered."""
    job = d.jobs[0]
    job.png.write_bytes(b"png")
    d.wf.link.answer(job.sid)
    d.poll()


def test_a_generation_then_a_load(setup):
    d, view, session = setup
    assert d.runs_scripts and d.status() == ("Wavefront: TCP ✓ (port 59454)", "ok")
    assert view.lines[-1] == ("info", "Wavefront T runs Oriole's scripts (port 59454)")
    spots_um = np.array([(0.0, 0.0), (10.0, -5.0)])
    d.generate([(1, 2), (3, 4)], spots_um, 10.0, HOLO_DEFAULT, ["in", "in"], d.wf.output_dir, session)
    assert d.busy and d.script_running and d.wf.link.sent[-1] == "save Pattern1 at 0.0,0.0 Ø 10.0 (saveProfile)"
    _saved(d)
    assert d.wf.link.sent[-1] == "save Pattern2 at 10.0,-5.0 Ø 10.0 (saveProfile)"
    _saved(d)
    assert not d.busy and not d.active and holo.available_masks(session) == [1, 2]
    assert view.lines[-1][1].startswith(f"2 phase masks saved in {session}")
    assert json.loads((session / holo.RECORD_NAME).read_text())["masks"][1]["x_px"] == 3

    d.load(holo.mask_png(session, "Pattern2"), "Pattern2", 2, session)
    d.poll()
    assert view.slm == [{"x_px": 3.0, "y_px": 4.0, "diameter_um": 10.0}] and view.lines[-1][1] == "SLM: Pattern2 loaded"


def test_a_version_that_cannot_tick(setup):
    """Its server not on: the ping not answered, the version cannot switch it on itself (CAN_TICK False): said, with
    its own hint, and pinged every PING_EVERY_S."""
    d, view, _ = setup
    d.wf.link.runs = False
    d.check()
    d.waiting.sent -= driver.PING_WAIT_S
    d.poll()
    assert d.runs_scripts is False and d.waiting is None
    assert view.lines[-1] == ("error", "Wavefront T does not run Oriole's scripts: switch its server on")
    assert d.status() == ("Wavefront: no answer (tick TCP server)", "error")
    d.last_ping -= driver.PING_EVERY_S
    d.watch()                                           # pinged again
    assert d.waiting.kind == "ping" and d.wf.link.sent[-1] == ""
    d.wf.link.runs = True
    d.wf.link.answer(d.waiting.sid)
    d.poll()
    assert d.runs_scripts
