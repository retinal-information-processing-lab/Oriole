import datetime
import json
import shutil
from dataclasses import replace

import numpy as np
import pytest

from oriole.binfile import read_header, read_raw_frame_bytes
from oriole.calibration import Calibration
from oriole.visual import (at_binning, bin_dots, bin_name, binning_of, calibrate_from_dots, dmd_px, dmd_to_um,
                           find_dots, for_objective, merge_bin, spots_frame, write_spot_bin)
from tests.conftest import EXISTING_BIN, dots_image


def test_spots_frame_is_discs_with_x_and_y_swapped_and_x_reversed(config):
    config = replace(config, objective=10)
    frame = spots_frame([(0, 0), (100, -50)], 25.0, config)      # µm from the DMD centre; 2.5 µm per px
    assert frame.shape == (672, 672) and frame.dtype == bool
    assert abs(frame.sum() - 2 * np.pi * 5 ** 2) < 16             # two discs of radius 12.5 µm = 5 px
    # sample x (100 µm = 40 px) runs up the frame's rows, sample y (-50 µm = -20 px) along its columns
    assert frame[336, 336] and frame[336 - 40, 336 - 20] and not frame[336 + 40, 336 - 20]
    assert not frame[336 - 20, 336 + 40]
    np.testing.assert_allclose(dmd_px([(100, -50)], config), [[336 - 20, 336 - 40]])
    # the 40x turns it 180°: as many columns and rows the other way
    np.testing.assert_allclose(dmd_px([(100, -50)], replace(config, objective=40)), [[336 + 20, 336 + 40]])
    assert np.array_equal(spots_frame([(0, 0), (100, -50)], 25.0, replace(config, objective=40)), frame[::-1, ::-1])
    with pytest.raises(ValueError, match="no DMD orientation known for the 20x"):
        dmd_px([(0, 0)], replace(config, objective=20))


def test_bin_name(tmp_path):
    d = datetime.date(2026, 10, 23)
    assert bin_name(12, date=d) == "2026_10_23_12Frames.bin"
    (tmp_path / "2026_10_23_12Frames.bin").touch()
    assert bin_name(12, tmp_path, d) == "2026_10_23_12Frames_2.bin"
    (tmp_path / "2026_10_23_12Frames_2.bin").touch()
    assert bin_name(12, tmp_path, d) == "2026_10_23_12Frames_3.bin"


def test_write_spot_bin(config, tmp_path):
    config = replace(config, objective=10)
    cal = Calibration(0, 0, 0, 2.5, 2.5)                        # 1 camera px = 1 DMD px, centred
    spots = [(335.5, 335.5), (375.5, 315.5)]                    # camera pixel centres (336, 336), (376, 316)
    path = write_spot_bin(tmp_path, spots, (672, 672), 25.0, cal, config)
    assert path.name == f"{datetime.date.today():%Y_%m_%d}_2Frames.bin"
    assert read_header(path) == {"xsize": 672, "ysize": 672, "nb_images": 1, "nb_bits": 8}
    raw = np.frombuffer(read_raw_frame_bytes(path, 0), np.uint8).reshape(672, 672)
    frame = np.fliplr(raw)                                      # stored flipped left-right, as the lab's rig 3 frames
    # both spots lit (stored 255 since the DMD set-up changed) at once, x and y swapped and x reversed (100, -50 µm
    # -> row 296, column 316); the rest dark (0)
    assert frame[336, 336] == 255 and frame[296, 316] == 255 and frame[376, 316] == 0 and raw[0, 0] == 0
    assert set(np.unique(frame)) == {0, 255} and (frame == 255).sum() == pytest.approx(2 * np.pi * 5 ** 2, abs=16)
    info = json.loads((tmp_path / (path.name + ".json")).read_text())
    assert [s["spot"] for s in info["spots"]] == [1, 2] and info["frames"] == {"0": "every spot bright, the rest dark"}
    assert info["stored"] == {"lit": 255, "dark": 0, "fliplr": True}
    assert info["spots"][1]["x_um"] == pytest.approx(100.0) and info["diameter_um"] == 25.0
    assert (info["spots"][1]["dmd_x"], info["spots"][1]["dmd_y"]) == pytest.approx((316.0, 296.0))
    assert info["objective"] == 10 and info["dmd_axes"] == [[0.0, 1.0], [-1.0, 0.0]]
    at40 = write_spot_bin(tmp_path, spots, (672, 672), 25.0, cal, replace(config, objective=40))
    info = json.loads((tmp_path / (at40.name + ".json")).read_text())
    assert (info["spots"][1]["dmd_x"], info["spots"][1]["dmd_y"]) == pytest.approx((356.0, 376.0))
    assert info["objective"] == 40 and info["dmd_axes"] == [[-0.0, -1.0], [1.0, -0.0]]
    with pytest.raises(ValueError):
        write_spot_bin(tmp_path, [], (672, 672), 25.0, cal, config)


def test_merge_bin(config, tmp_path):
    spot_bin = write_spot_bin(tmp_path, [(300, 300), (350, 300), (400, 300)], (672, 672), 20.0,
                              Calibration(0, 0, 0, 2.5, 2.5), config)
    linked = tmp_path / "linked.bin"
    shutil.copy(EXISTING_BIN, linked)
    out = tmp_path / "merged.bin"
    m = merge_bin(linked, spot_bin, out)
    assert read_header(out)["nb_images"] == 15 + 1 and m["n_linked_frames"] == 15
    for i in range(15):
        assert read_raw_frame_bytes(out, i) == read_raw_frame_bytes(linked, i)
    assert read_raw_frame_bytes(out, 15) == read_raw_frame_bytes(spot_bin, 0)
    assert linked.read_bytes() == EXISTING_BIN.read_bytes()
    assert m["spot_bin_frames"] == [15] and [s["spot"] for s in m["spots"]] == [1, 2, 3]
    assert json.loads((tmp_path / "merged.bin.indices.json").read_text())["spot_bin_frames"] == [15]
    with pytest.raises(ValueError, match="new file"):
        merge_bin(linked, spot_bin, linked)
    small = tmp_path / "small"
    small.mkdir()
    tiny = write_spot_bin(small, [(5, 5)], (10, 10), 5.0, Calibration(),
                          type(config)(dmd_height=64, dmd_width=80))
    with pytest.raises(ValueError, match="does not match"):
        merge_bin(linked, tiny, tmp_path / "never.bin")
    assert not (tmp_path / "never.bin").exists()


@pytest.mark.parametrize("objective", [10, 40])
def test_dmd_to_um_undoes_dmd_px(config, objective):
    config = replace(config, objective=objective)
    um = np.array([[12.5, -40.0], [-100.0, 7.5]])
    np.testing.assert_allclose(dmd_to_um(dmd_px(um, config), config), um)


ASKED = [(178, 141), (453, 129), (219, 308), (418, 324)]   # the 4 spots asked on the rig, 2026-12-07 (near a rectangle)


def _seen(true_cal: Calibration, true_pixel: float, dots, config, shape=(512, 672)):
    """Where the camera sees the dots of a bin when the real calibration and pixel size are these."""
    return true_cal.from_um(dmd_to_um(dots, replace(config, pixel_size_um=true_pixel)), shape)


@pytest.mark.parametrize("true_cal, true_pixel", [
    (Calibration(12.0, -20.0, 3.0, 0.67, 0.67), 0.63),        # pixel 4x smaller than set, shifted, turned 3°
    (Calibration(-30.0, 8.0, -2.0, 0.67, 0.67), 2.5),         # only shifted and turned
    (Calibration(5.0, 5.0, 0.0, 0.67, 0.67), 1.1)])
def test_calibrate_from_dots_finds_the_pixel_size_and_place(config, true_cal, true_pixel):
    shape, rng = (512, 672), np.random.default_rng(2)
    dots = dmd_px(config.visual.to_um(ASKED, shape), config)   # the bin of the spots asked, as extracted
    seen = _seen(true_cal, true_pixel, dots, config)
    radius = 25.0 / 0.67 * true_pixel / 2.5                     # Spot Ø 50 µm = 20 DMD px, on the camera
    fit = calibrate_from_dots(dots_image(seen, radius, rng), dots, config)
    assert fit.pixel_size_um == pytest.approx(true_pixel, rel=0.01)
    assert sorted(fit.dots) == [0, 1, 2, 3] and not fit.mirrored and not fit.ambiguous
    np.testing.assert_allclose(np.sort(fit.seen_px, axis=0), np.sort(seen, axis=0), atol=0.3)
    now = replace(config, pixel_size_um=fit.pixel_size_um)
    probe = rng.uniform([0, 0], [672, 512], (100, 2))
    np.testing.assert_allclose(dmd_px(fit.cal.to_um(probe, shape), now),
                               dmd_px(true_cal.to_um(probe, shape), replace(config, pixel_size_um=true_pixel)),
                               atol=0.5)
    assert abs(abs(fit.cal.stretch_x) - 0.67) < 0.002
    # a real pixel 4x smaller than set: the dots came out 4x closer together, which is said; so is the change
    assert any("bunched up" in p for p in fit.problems()) == (true_pixel < 1)
    assert any(f"pixel size found is {true_pixel / 2.5:.2f} x the one set" in p
               for p in fit.problems()) == (true_pixel != 2.5)
    assert fit.missing == [] and len(fit.problems()) == (true_pixel < 1) + (true_pixel != 2.5)


def test_calibrate_from_dots_says_a_mirror(config):
    shape, rng = (512, 672), np.random.default_rng(3)
    asked = ASKED + [(330, 220)]
    dots = dmd_px(config.visual.to_um(asked, shape), config)
    true_cal = Calibration(0.0, 0.0, 0.0, -0.67, 0.67)       # x mirrored compared with what Oriole expects
    seen = _seen(true_cal, 2.5, dots, config)
    fit = calibrate_from_dots(dots_image(seen, 10.0, rng), dots, config)
    assert fit.mirrored and any("mirror" in p for p in fit.problems())
    probe = rng.uniform([0, 0], [672, 512], (50, 2))
    np.testing.assert_allclose(dmd_px(fit.cal.to_um(probe, shape), config),
                               dmd_px(true_cal.to_um(probe, shape), config), atol=0.5)


def test_calibrate_from_dots_refuses(config):
    shape, rng = (512, 672), np.random.default_rng(4)
    dots = dmd_px(config.visual.to_um(ASKED, shape), config)
    seen = _seen(Calibration(), 2.5, dots, config)
    one_off = calibrate_from_dots(dots_image(seen[:3], 10.0, rng), dots, config)     # one dot not lit: the others
    assert one_off.missing == [3] and one_off.pixel_size_um == pytest.approx(2.5, rel=0.01)
    assert any("dot 4 of the bin not found on the image" in p for p in one_off.problems())
    with pytest.raises(ValueError, match=r"2 of the bin's 4 dots found on the image where its pattern.*3 needed"):
        calibrate_from_dots(dots_image(seen[:2], 10.0, rng), dots, config)    # two not lit
    with pytest.raises(ValueError, match="0 of the bin's 4 dots found"):
        calibrate_from_dots(dots_image([], 10.0, rng), dots, config)          # the bin not on the DMD
    # one dot missing and the fit on the others far from the calibration set: not trusted
    far = _seen(Calibration(), 1.0, dots, config)
    with pytest.raises(ValueError, match=r"only 3 of the bin's 4 dots match its pattern.*pixel size 0.40 x"):
        calibrate_from_dots(dots_image(far[:3], 4.0, rng), dots, config)
    assert calibrate_from_dots(dots_image(far, 4.0, rng), dots, config).pixel_size_um == pytest.approx(1.0, rel=0.02)
    with pytest.raises(ValueError, match="3 to 8"):
        calibrate_from_dots(dots_image(seen, 10.0, rng), dots[:2], config)


def test_binning():
    assert [binning_of(s) for s in ((512, 672), (1024, 1344), (256, 336), (500, 600))] == [2, 1, 4, None]
    assert binning_of((512, 672), "1x1") == 2           # the size first: an image taken before Micro-Manager changed
    assert binning_of((500, 600), "1x1") == 1 and binning_of((500, 600), "") is None
    cal = Calibration(10.0, -5.0, 3.0, 0.67, -0.69)
    one = at_binning(cal, 1)
    assert (one.stretch_x, one.stretch_y, one.rot_deg) == pytest.approx((0.335, -0.345, 3.0))
    p2 = np.array([(0.0, 0.0), (100.0, 200.0), (600.5, 30.25)])     # 2x2 px; the same places binned 1x1 and 4x4
    np.testing.assert_allclose(one.to_um(p2 * 2, (1024, 1344)), cal.to_um(p2, (512, 672)), atol=1e-9)
    np.testing.assert_allclose(at_binning(cal, 4).to_um(p2 / 2, (256, 336)), cal.to_um(p2, (512, 672)), atol=1e-9)
    back = at_binning(one, 1, back=True)
    assert back.to_dict() == pytest.approx(cal.to_dict())


def test_for_objective(config):
    """40x -> 10x: every µm 4 times bigger, the same DMD place for every camera px."""
    cal40 = Calibration(1.15, -9.04, 0.42, 0.6709, -0.6709)
    cal10, pixel10 = for_objective(cal40, 0.737, 40, 10)
    assert pixel10 == pytest.approx(2.948)
    assert cal10.to_dict() == pytest.approx(Calibration(4.6, -36.16, 0.42, 2.6836, -2.6836).to_dict())
    probe = np.random.default_rng(7).uniform([0, 0], [672, 512], (50, 2))
    np.testing.assert_allclose(dmd_px(cal10.to_um(probe, (512, 672)), replace(config, pixel_size_um=pixel10)),
                               dmd_px(cal40.to_um(probe, (512, 672)), replace(config, pixel_size_um=0.737)))
    back, pixel = for_objective(cal10, pixel10, 10, 40)
    assert back.to_dict() == pytest.approx(cal40.to_dict()) and pixel == pytest.approx(0.737)


def test_calibrate_from_dots_on_a_1x1_image(config):
    """A camera binned 1x1: the calibration for it (at_binning) finds the same pixel size and, back to 2x2, the same
    calibration as a 2x2 image."""
    shape, rng = (512, 672), np.random.default_rng(6)
    true_cal = Calibration(12.0, -20.0, 3.0, 0.67, 0.67)
    dots = dmd_px(config.visual.to_um(ASKED, shape), config)
    seen = np.asarray(_seen(true_cal, 1.1, dots, config)) * 2          # the same places, in 1x1 px
    fit = calibrate_from_dots(dots_image(seen, 25.0, rng, shape=(1024, 1344)), dots, config,
                              cal=at_binning(config.visual, 1))
    assert fit.pixel_size_um == pytest.approx(1.1, rel=0.01)
    assert fit.problems() == ["the pixel size found is 0.44 x the one set: check that each dot was seen where it is "
                              "on the image"]
    found = at_binning(fit.cal, 1, back=True)
    probe = rng.uniform([0, 0], [672, 512], (100, 2))
    now = replace(config, pixel_size_um=fit.pixel_size_um)
    np.testing.assert_allclose(dmd_px(found.to_um(probe, shape), now),
                               dmd_px(true_cal.to_um(probe, shape), replace(config, pixel_size_um=1.1)), atol=0.5)
    assert found.stretch_x == pytest.approx(0.67, abs=0.002)


def test_calibrate_from_dots_sees_dim_dots(config):
    """As on the rig (2026-12-23): one dot 40 times brighter than the dimmest, with a halo, and cells glowing brighter
    than the dimmest dot: every dot found, from its pattern."""
    shape, rng = (512, 672), np.random.default_rng(8)
    asked = ASKED + [(330, 60)]
    dots = dmd_px(config.visual.to_um(asked, shape), config)
    true_cal = Calibration(-14.0, 22.0, -3.0, 0.67, 0.67)
    seen = _seen(true_cal, 2.6, dots, config)
    glows = [(300, 330, 35, 160.0), (520, 260, 50, 120.0), (120, 420, 30, 140.0), (560, 420, 9, 400.0)]   # a cell
    img = dots_image(seen, 12.0, rng, peaks=[4000, 900, 600, 250, 100], halo=0.3, glows=glows)
    brightest, _ = find_dots(img, 5)                            # the 5 brightest places: not all dots
    near = np.hypot(*(brightest[:, None, :] - np.asarray(seen)[None, :, :]).transpose(2, 0, 1)).min(axis=1)
    assert (near > 20).any()
    fit = calibrate_from_dots(img, dots, config)
    assert fit.missing == [] and sorted(fit.dots) == [0, 1, 2, 3, 4]
    assert fit.pixel_size_um == pytest.approx(2.6, rel=0.01) and fit.miss_px.max() < 0.5
    np.testing.assert_allclose(np.sort(fit.seen_px, axis=0), np.sort(seen, axis=0), atol=1.5)   # on glows' slopes


def test_find_dots(config):
    rng = np.random.default_rng(5)
    seen = [(100.3, 80.7), (500.1, 400.4), (300.0, 250.0)]
    img = dots_image(seen, 8.0, rng)
    img[50, 600] = img[400, 30] = 65535                         # hot pixels are not dots
    found, hw = find_dots(img, 3)
    np.testing.assert_allclose(np.sort(found, axis=0), np.sort(seen, axis=0), atol=0.2)
    assert 6 <= hw <= 10


def test_bin_dots(config, tmp_path):
    config = replace(config, objective=10)
    path = write_spot_bin(tmp_path, [(335.5, 335.5), (375.5, 315.5)], (672, 672), 25.0,
                          Calibration(0, 0, 0, 2.5, 2.5), config)
    dots, asked = bin_dots(path, config)
    np.testing.assert_allclose(dots, [(336, 336), (316, 296)])
    np.testing.assert_allclose(asked, [(335.5, 335.5), (375.5, 315.5)])
    one = write_spot_bin(tmp_path, [(100.0, 50.0)] * 3, (512, 672), 25.0, Calibration(), config, binning=2)
    assert json.loads(one.with_name(one.name + ".json").read_text())["camera_binning"] == 2
    assert bin_dots(one, config, 1)[1] == [(200.0, 100.0)] * 3     # asked on a 2x2 image, seen on a 1x1 one
    old = tmp_path / "old.bin"
    old.write_bytes(b"")
    (tmp_path / "old.bin.json").write_text(json.dumps({"spots": [{"spot": 1, "pos_idx": 0, "neg_idx": 1}]}))
    with pytest.raises(ValueError, match="older Oriole"):
        bin_dots(old, config)
    with pytest.raises(ValueError, match="rows x columns"):
        bin_dots(path, type(config)(dmd_height=768, dmd_width=768))
