"""The automatic calibration's numbers (autocal), on frames made as the rig's camera gives them: speckled spots,
noise, a camera band, a zero order."""
import numpy as np
import pytest

from oriole import autocal
from oriole.calibration import Calibration
from tests.conftest import spot_frame

SHAPE = (512, 672)
TRUE = Calibration(0.06, -2.48, 0.5, 0.6395, -0.6355)       # 27/10 by hand, in click coordinates
PLACED = Calibration(-1.0, -1.3, 0.0, 0.64, -0.66)            # the one the spots were placed with
CLICKED = [(154.6, 129.6), (535.6, 141.8), (212.3, 359.6), (511.3, 402.1), (337.5, 253.3)]    # 27/10's five
R_PX = 5 / 0.64                                               # a 10 µm spot


def _radii(cal: Calibration, diameter: float = 10.0):
    return diameter / 2 / abs(cal.stretch_x), diameter / 2 / abs(cal.stretch_y)


@pytest.mark.parametrize("x, y", [(300.0, 200.0), (300.37, 200.81), (151.62, 123.25), (532.9, 134.5)])
def test_a_speckled_spot_found_to_a_fraction_of_a_pixel(x, y):
    rng = np.random.default_rng(int(x * 100 + y))
    img = spot_frame([(x, y)], (R_PX, R_PX), rng)
    found = autocal.find_spot(img, (x + 6.0, y - 4.0), (R_PX, R_PX), 60.0)     # looked for from a little off
    assert found is not None and np.hypot(found[0] - x, found[1] - y) < 0.3 and found[2] > 50


def test_no_spot_is_none():
    rng = np.random.default_rng(1)
    assert autocal.find_spot(spot_frame([], (R_PX, R_PX), rng), (300.0, 200.0), (R_PX, R_PX), 60.0) is None
    img = spot_frame([(300.0, 200.0)], (R_PX, R_PX), rng, peak=0.3)                # far too faint
    assert autocal.find_spot(img, (300.0, 200.0), (R_PX, R_PX), 60.0) is None
    img = spot_frame([(300.0, 200.0)], (R_PX, R_PX), rng)                          # further than the search
    assert autocal.find_spot(img, (380.0, 200.0), (R_PX, R_PX), 60.0) is None
    assert autocal.find_spot(img, (340.0, 200.0), (R_PX, R_PX), 60.0) is not None  # within it


@pytest.mark.parametrize("rot", [0.5, 7.0, -12.0])
def test_fit_finds_the_calibration_back(rot):
    true = Calibration(TRUE.x_um, TRUE.y_um, rot, TRUE.stretch_x, TRUE.stretch_y)
    um = true.to_um(CLICKED, SHAPE)
    exact = autocal.fit(CLICKED, um, SHAPE, near=PLACED)
    assert np.allclose([exact.x_um, exact.y_um, exact.rot_deg, exact.stretch_x, exact.stretch_y],
                       [true.x_um, true.y_um, rot, true.stretch_x, true.stretch_y], atol=1e-6)
    noisy = um + np.random.default_rng(2).normal(0.0, 0.2, um.shape)          # 0.2 µm off each
    cal = autocal.fit(CLICKED, noisy, SHAPE, near=PLACED)
    assert abs(cal.x_um - true.x_um) < 0.3 and abs(cal.y_um - true.y_um) < 0.3 and abs(cal.rot_deg - rot) < 0.15
    assert abs(cal.stretch_x - true.stretch_x) < 0.004 and abs(cal.stretch_y - true.stretch_y) < 0.004
    assert cal.stretch_y < 0                                                     # still the mirror, not 180° away
    assert autocal.offsets(exact, CLICKED, um, SHAPE).max() < 1e-6


def test_spots_too_few_bunched_or_in_a_line():
    um = PLACED.to_um(CLICKED, SHAPE)
    assert autocal.geometry_problem(um) is None
    assert autocal.geometry_problem(um[:4]) == ("4 spots in the SLM field: 5 at least, spread over it (its corners "
                                                "and centre)")
    line = [(x, 0.5 * x) for x in (-100.0, -50.0, 0.0, 50.0, 100.0)]
    assert "bunched up or in a line (0 µm" in autocal.geometry_problem(line)
    bunch = [(x, y) for x in (0.0, 10.0) for y in (0.0, 10.0)] + [(5.0, 5.0)]
    assert "bunched up or in a line (4 µm" in autocal.geometry_problem(bunch)


def test_a_shear_is_said():
    um = TRUE.to_um(CLICKED, SHAPE)
    sheared = um + 0.03 * um[:, ::-1] * [1, 0]                                   # x leans with y: 3 % shear
    assert autocal.affine_rms(CLICKED, sheared, SHAPE) < 1e-6
    cal = autocal.fit(CLICKED, sheared, SHAPE, near=PLACED)
    assert np.sqrt((autocal.offsets(cal, CLICKED, sheared, SHAPE) ** 2).mean()) > autocal.SHEAR_WARN_UM


def _frames(spots_px, rng, blank=(), zero_order=(336.0, 256.0)):
    """FRAMES_PER_SPOT frames of each spot alone (none for those in ``blank``), with the same zero order."""
    return [[spot_frame([] if k in blank else [xy], _radii(TRUE), rng, zero_order=zero_order)
             for _ in range(autocal.FRAMES_PER_SPOT)] for k, xy in enumerate(spots_px)]


def test_measure_five_spots_under_a_brighter_zero_order():
    rng = np.random.default_rng(3)
    um = PLACED.to_um(CLICKED, SHAPE)                       # what Wavefront was asked: the clicks through PLACED
    seen_at = TRUE.from_um(um, SHAPE)                       # where they land
    result = autocal.measure(_frames(seen_at, rng), CLICKED, um, 10.0, PLACED)
    cal = result.cal
    assert abs(cal.x_um - TRUE.x_um) < 0.3 and abs(cal.y_um - TRUE.y_um) < 0.3 and abs(cal.rot_deg - 0.5) < 0.15
    assert abs(cal.stretch_x - TRUE.stretch_x) < 0.003 and abs(cal.stretch_y - TRUE.stretch_y) < 0.003
    assert cal == cal.rounded() and result.ask() is None and result.after.max() < 0.5 < result.before.max()
    assert all(np.hypot(s.px[0] - x, s.px[1] - y) < 0.3 for s, (x, y) in zip(result.spots, seen_at))
    lines = result.lines()
    assert [level for _, level in lines] == ["info"] * 6 and lines[-1][0].startswith("calibration found: X ")
    assert lines[0][0].startswith("calibration: spot 1 seen at (") and " µm off" in lines[0][0]


def test_measure_with_spots_not_seen():
    rng = np.random.default_rng(4)
    um = PLACED.to_um(CLICKED, SHAPE)
    seen_at = TRUE.from_um(um, SHAPE)
    one = autocal.measure(_frames(seen_at, rng, blank={2}), CLICKED, um, 10.0, PLACED, numbers=[1, 2, 4, 6, 7])
    assert one.cal is not None and one.ask() == "only 4 of 5 spots seen (not seen: spot 4)"
    assert ("calibration: spot 4 not seen (found on 0 of 3 frames): too faint, or more than 40 µm from where it was "
            "clicked", "warn") in one.lines()
    three = autocal.measure(_frames(seen_at, rng, blank={0, 1, 2}), CLICKED, um, 10.0, PLACED)
    assert three.cal is None and three.why == "only 2 of 5 spots seen (3 at least for X, Y, rotation and stretches)"
    assert three.lines()[-1] == (f"calibration: nothing found: {three.why}", "error")
