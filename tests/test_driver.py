"""The driver without the window (no Qt), driving a pretend Wavefront version: what a new version (Wavefront V) gets
by implementing wavefront.Wavefront, and nothing more."""
import json

import numpy as np
import pytest

from oriole import autocal, driver, holo
from oriole.calibration import HOLO_DEFAULT, Calibration
from oriole.driver import Driver
from oriole.wavefront import Process, Wavefront
from tests.conftest import FakeLink, spot_frame

SHAPE = (512, 672)
PLACED = Calibration(-1.0, -1.3, 0.0, 0.64, -0.66)            # the calibration the spots are placed with
TRUE = Calibration(0.06, -2.48, 0.5, 0.6395, -0.6355)         # where they land
CLICKED = [(154.6, 129.6), (535.6, 141.8), (212.3, 359.6), (511.3, 402.1), (337.5, 253.3)]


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

    def mask_script(self, name, x_um, y_um, diameter_um, out_dir):
        return f"save {name} at {x_um:.1f},{y_um:.1f} Ø {diameter_um:.1f} (saveProfile)"

    def load_script(self, png):
        return f"load {png}"

    def spot_script(self, x_um, y_um, diameter_um):
        return f"spot at {x_um:.1f},{y_um:.1f} Ø {diameter_um:.1f}"


class View:
    def __init__(self):
        self.lines, self.slm, self.changes, self.results = [], [], 0, []

    def calibrated(self, result):
        self.results.append(result)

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


def test_a_wavefront_saving_in_the_session_folder(setup, monkeypatch):
    """A version with no folder of its own (as Wavefront V): it saves straight into the session's folder, after a
    script preparing the generation (answered like any other); nothing to move; Pattern_spots.json says who made them."""
    d, view, session = setup
    monkeypatch.setattr(Pretend, "OUTPUT_FOLDER", "")
    monkeypatch.setattr(Pretend, "begin_script", lambda self, mask_dir: f"prepare {mask_dir.name}")
    wf = d.wf
    assert wf.output_dir is None and wf.session_output(session) == session
    d.generate([(1, 2)], np.array([(0.0, 0.0)]), 10.0, HOLO_DEFAULT, ["in"], wf.session_output(session), session)
    assert wf.link.sent[-1] == "prepare Phasemasks" and view.lines[-1] == ("info", "Wavefront: getting ready for 1 mask")
    d.poll()                                            # it answered: the mask's script, only then
    assert wf.link.sent[-1] == "save Pattern1 at 0.0,0.0 Ø 10.0 (saveProfile)" and d.jobs[0].name == "Pattern1"
    _saved(d)
    assert not d.busy and holo.available_masks(session) == [1]
    record = json.loads((session / holo.RECORD_NAME).read_text())
    assert record["wavefront"] == "Wavefront T" and record["masks"][0]["mask"] == "Pattern1_000.algoPhp.png"


def _calibrate(d: Driver, blank=()) -> np.ndarray:
    """Calibrate on CLICKED, placed with PLACED and landing where TRUE says: each spot's frames as the live gives them,
    one exposed partly before the spot was there (not counted), then FRAMES_PER_SPOT after (no spot on those of the
    spots in ``blank``). Where the spots land."""
    rng = np.random.default_rng(6)
    um = PLACED.to_um(CLICKED, SHAPE)
    land = TRUE.from_um(um, SHAPE)
    radii = (5 / abs(TRUE.stretch_x), 5 / abs(TRUE.stretch_y))
    assert d.calibrate(CLICKED, um, 10.0, PLACED)
    before = []
    for k in range(len(CLICKED)):
        assert d.wf.link.sent[-1] == f"spot at {um[k][0]:.1f},{um[k][1]:.1f} Ø 10.0" and d.calibrating.ready_at is None
        d.poll()                                        # its script answered: on the SLM, frames counted SLM_SETTLE_S on
        c = d.calibrating
        d.frame(spot_frame(before, radii, rng), c.ready_at - 0.2)
        assert c.frames[k] == []
        spot = [] if k in blank else [land[k]]
        for _ in range(autocal.FRAMES_PER_SPOT):
            d.frame(spot_frame(spot, radii, rng), c.ready_at + 0.05)
        before = spot
    return land


def test_a_calibration_one_spot_at_a_time(setup):
    d, view, session = setup
    sent = len(d.wf.link.sent)
    _calibrate(d)
    assert len(d.wf.link.sent) == sent + 5 and not d.busy and not d.active
    assert view.slm[-1] == {"x_px": 337.5, "y_px": 253.3, "diameter_um": 10.0}     # the last spot on the SLM, ringed
    assert not any(session.iterdir()) and not any(d.wf.output_dir.iterdir())        # nothing saved
    result = view.results[-1]
    cal = result.cal
    assert abs(cal.x_um - TRUE.x_um) < 0.3 and abs(cal.y_um - TRUE.y_um) < 0.3 and abs(cal.rot_deg - 0.5) < 0.15
    assert abs(cal.stretch_x - TRUE.stretch_x) < 0.003 and abs(cal.stretch_y - TRUE.stretch_y) < 0.003
    assert result.ask() is None and view.lines[-1][1].startswith("calibration found: X ")
    texts = [text for _, text in view.lines]
    assert ("calibration: 5 spots shown one at a time on the SLM (computed, nothing saved), 3 frames of "
            "Micro-Manager's live each") in texts
    assert "calibration: spot 3 (3 of 5) at (-79.8, -70.0) µm onto the SLM" in texts

    # a spot never seen: found from the 4 others, asked before applying
    _calibrate(d, blank={2})
    assert view.results[-1].ask() == "only 4 of 5 spots seen (not seen: spot 3)"
    # three never seen: nothing found
    _calibrate(d, blank={0, 2, 4})
    assert view.results[-1] is None
    assert view.lines[-1] == ("error", "calibration: nothing found: only 2 of 5 spots seen (3 at least for X, Y, "
                                       "rotation and stretches)")


def test_a_calibration_stops_without_changing_anything(setup):
    d, view, _ = setup
    um = PLACED.to_um(CLICKED, SHAPE)
    stopped = "calibration stopped, the holo calibration unchanged"

    # its script failing in Wavefront
    d.wf.link.runs = False
    d.calibrate(CLICKED, um, 10.0, PLACED)
    d.wf.link.runs = True
    d.wf.link.answer(error="Error: proceedPhp")
    d.poll()
    assert view.lines[-1] == ("error", f"Wavefront: the script of spot 1 failed (Error: proceedPhp): {stopped}")
    assert view.results == [None] and not d.busy

    # not answered in time
    d.wf.link.runs = False
    d.calibrate(CLICKED, um, 10.0, PLACED)
    d.waiting.sent -= driver.MASK_WAIT_S
    d.poll()
    assert view.lines[-1] == ("error", f"Wavefront did not answer the script of spot 1 within 10 s (switch its server "
                                       f"on?): {stopped}")
    assert view.results == [None, None] and d.runs_scripts is False
    d.wf.link.runs = True
    d.check()
    d.poll()

    # no frame counted for FRAME_WAIT_S (the shutter, Live...)
    d.calibrate(CLICKED, um, 10.0, PLACED, numbers=[2, 3, 5, 6, 8])
    d.poll()
    d.calibrating.waited_from -= driver.FRAME_WAIT_S + driver.SLM_SETTLE_S + 1
    d.poll()
    assert view.lines[-1] == ("error", f"no frame of Micro-Manager's live counted for spot 2 within 15 s (Live on? the "
                                       f"camera stuck? its exposure too long?): {stopped}")

    # frames of the wrong size; STOP
    d.calibrate(CLICKED, um, 10.0, PLACED)
    d.frame(np.zeros((1024, 1344), np.uint16), 0.0)
    assert view.lines[-1] == ("error", f"Micro-Manager's frames are 1344 x 1024 px, not 672 x 512: bin them 2x2 in "
                                       f"Micro-Manager: {stopped}")
    assert not d.calibrate(CLICKED, um, 10.0, PLACED)      # its spot's script not answered yet: one at a time
    assert view.lines[-1] == ("warn", "not now: Wavefront is running Oriole's last script")
    d.poll()
    d.calibrate(CLICKED, um, 10.0, PLACED)
    d.poll()
    d.stop()
    assert view.lines[-1] == ("warn", f"STOP pressed: {stopped}") and not d.busy and view.results[-1] is None
    assert len(view.results) == 5

    # a version whose spot script is not known yet: refused
    d.wf.spot_script = lambda *a: (_ for _ in ()).throw(NotImplementedError("Wavefront T: its spot script not known"))
    assert not d.calibrate(CLICKED, um, 10.0, PLACED)
    assert view.lines[-1] == ("error", f"cannot calibrate: Wavefront T: its spot script not known: {stopped}")
