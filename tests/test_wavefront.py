import os
from pathlib import Path

import pytest

from oriole import holo, wavefront
from oriole.config import Config
from oriole.wavefront import WavefrontIV, WavefrontV, qtini, winproc
from oriole.wavefront.wf4 import program
from oriole.wavefront.wf4.program import install_problem, other_installs, prepare
from oriole.wavefront.wf4.scripts import load_script, mask_script, spot_script

DHGUI_SCRIPT = Path(__file__).resolve().parents[1] / "DHgui_20261022" / "scripts" / "test.js"
# as Wavefront (Qt 4 QSettings) writes %APPDATA%\wfdIV\wfdIV.ini: CRLF, backslashes doubled
QT_INI = ("[config]\r\nalgo\\scriptEngine=true\r\n\r\n[scriptEngine]\r\nautoload=false\r\n\r\n"
          "[mainSettings]\r\nrootPath=E:\\\\wfdIV_20241023\\\\GeneratedPhasemasks\r\n\r\n"
          "[bckgnd]\r\noffset=@Point(19 17)\r\n")


def _install(folder: Path, core=b"core") -> Path:
    folder.mkdir(parents=True)
    (folder / "wfdIV.exe").write_bytes(b"launcher")
    (folder / "wfdIVCore.dll").write_bytes(core)
    for name in ("script", "GeneratedPhasemasks"):
        (folder / name).mkdir()
    return folder


def test_versions():
    assert list(wavefront.VERSIONS) == ["IV", "V"] and WavefrontIV.READY and not WavefrontV.READY
    assert wavefront.version("IV") is WavefrontIV
    assert wavefront.version("V") is WavefrontIV and wavefront.version("nope") is WavefrontIV   # IV until V is ready
    for cls in wavefront.VERSIONS.values():             # every version's install folder kept in the config
        assert cls.ROOT_KEY in Config.__dataclass_fields__
    # its folders may be swept only in one of its installs (holo)
    assert holo.SWEEPABLE == {"generatedphasemasks": ["wfdIV.exe"], "phasemasks": [None]}
    wf = WavefrontIV(r"E:\wfdIV_20261022")
    assert wf.output_dir == Path(r"E:\wfdIV_20261022\GeneratedPhasemasks") and wf.CAN_TICK
    with pytest.raises(NotImplementedError, match="Wavefront V: how to start it not known yet"):
        WavefrontV("").start()


def test_install_problems_and_other_installs(tmp_path):
    good = _install(tmp_path / "wfdIV_20261022")
    expired = _install(tmp_path / "wfdIV_20241023", core=b"")             # the core left empty: licence expired
    bare = tmp_path / "wfdIV_bare"
    bare.mkdir()
    assert install_problem(good) is None and WavefrontIV(good).install_problem() is None
    assert "wfdIVCore.dll is missing or empty" in install_problem(expired)
    assert "Wavefront IV Errorcode 7536725.pdf" in install_problem(expired)
    assert install_problem(bare) == f"no wfdIV.exe in {bare}"
    assert other_installs(expired) == [good] and other_installs(good) == []
    assert WavefrontIV(expired).other_installs() == [good]
    fresh = tmp_path / "wfdIV_fresh"                    # just extracted from the zip: no mask folder
    fresh.mkdir()
    (fresh / "wfdIV.exe").write_bytes(b"launcher")
    (fresh / "wfdIVCore.dll").write_bytes(b"core")
    assert install_problem(fresh) == f"no GeneratedPhasemasks folder in {fresh}: make it"
    (fresh / "GeneratedPhasemasks").mkdir()
    assert install_problem(fresh) is None               # no script folder: Wavefront starts, its Tcp server ticked by hand


def test_scripts_dropped_in_the_script_folder(tmp_path):
    install = _install(tmp_path / "wfdIV_20261022")
    script_dir = program.drop_script(install, "tick();")
    assert script_dir == install / "script" and (script_dir / "test.js").read_text() == "tick();"
    assert (script_dir / "zdone.js").read_text() == "" and program.script_waiting(install)
    with pytest.raises(FileExistsError, match="still waiting"):         # not taken yet: none dropped over it
        program.drop_script(install, "again();")
    program.take_back_script(install)                                   # not taken: the folder as it was
    assert not any(script_dir.iterdir()) and not program.script_waiting(install)
    program.take_back_script(install)                                   # nothing there: nothing to do
    with pytest.raises(FileNotFoundError, match="no script folder"):
        program.drop_script(tmp_path, "tick();")


def test_tick_and_start(tmp_path, monkeypatch):
    install = _install(tmp_path / "wfdIV_20261022")
    wf = WavefrontIV(install)
    sid = wf.tick(install)                              # the script clicking Tcp server, answering with its id
    js = (install / "script" / "test.js").read_text()
    assert "tcpServerQckx" in js and f"ORIOLE DONE {sid}" in js and wf.tick_waiting(install)
    wf.take_back_tick(install)
    assert not wf.tick_waiting(install)
    ini, launched = tmp_path / "wfdIV.ini", []
    monkeypatch.setattr(program, "INI_PATH", ini)
    monkeypatch.setattr(winproc, "launch", lambda exe: launched.append(exe))
    assert wf.start() == "set in wfdIV.ini: scriptEngine/autoload, mainSettings/rootPath"
    assert launched == [install / "wfdIV.exe"] and wf.saves_in() == str(install / "GeneratedPhasemasks")
    assert wf.start() == ""                             # nothing left to set


def test_settings_written_as_qsettings_every_other_line_kept(tmp_path):
    ini = tmp_path / "wfdIV.ini"
    ini.write_bytes(QT_INI.encode("latin-1"))
    assert qtini.read(ini, "mainSettings", "rootPath") == r"E:\wfdIV_20241023\GeneratedPhasemasks"
    assert qtini.read(ini, "scriptEngine", "autoload") == "false" and qtini.read(ini, "nope", "x") is None
    assert program.saves_in(ini) == r"E:\wfdIV_20241023\GeneratedPhasemasks"
    assert prepare(r"E:\wfdIV_20261022", ini) == ["scriptEngine/autoload", "mainSettings/rootPath"]  # auto-load on
    assert ini.read_bytes().decode("latin-1") == QT_INI.replace("20241023", "20261022").replace("autoload=false",
                                                                                                "autoload=true")
    before = ini.read_bytes()
    assert prepare(r"E:\wfdIV_20261022", ini) == [] and ini.read_bytes() == before     # nothing to change
    # a key or a section missing: added (a value with a comma is quoted, as QSettings does)
    assert qtini.write(ini, {("bckgnd", "workingPath"): "C:/Users/S8", ("new", "k"): 'a, "b"'}) == [
        "bckgnd/workingPath", "new/k"]
    text = ini.read_bytes().decode("latin-1")
    assert "offset=@Point(19 17)\r\nworkingPath=C:/Users/S8\r\n" in text
    assert text.endswith('\r\n\r\n[new]\r\nk="a, \\"b\\""\r\n') and qtini.read(ini, "new", "k") == 'a, "b"'
    # no settings yet (Wavefront never started on this PC): made
    fresh = tmp_path / "fresh" / "wfdIV.ini"
    assert prepare(tmp_path / "wfd", fresh) == ["scriptEngine/autoload", "mainSettings/rootPath"]
    assert qtini.read(fresh, "scriptEngine", "autoload") == "true"
    assert Path(qtini.read(fresh, "mainSettings", "rootPath")) == tmp_path / "wfd" / "GeneratedPhasemasks"


def test_mask_script_has_dhgui_layout():
    js = mask_script("Pattern56", -41.0276, 76.1798, 10)
    assert js.splitlines() == [
        "for (var id = 0; id <= 500; id++) { deleteProfile(id); }", "cleanAllBlob();", "selectTool(2);",
        'setProfileName("Pattern56");', "selectTool(2);", "setIntensity(1);", "drawSpot(-41.0276,76.1798,10.0000);",
        "proceedPhp();", "var date = new Date();", "var curDate = null;", "do { curDate = new Date(); }",
        "while(curDate-date < 1000);", "saveProfile(0);", "deleteProfile(0);"]
    assert WavefrontIV("").mask_script("Pattern56", -41.0276, 76.1798, 10, Path("anywhere")) == js
    if DHGUI_SCRIPT.exists():           # MATLAB reference (2 spots at intensity 0.5): same structure
        ref = [l for l in DHGUI_SCRIPT.read_text().splitlines() if not l.startswith(("setIntensity", "drawSpot"))]
        assert ref == [l for l in js.splitlines()[1:] if not l.startswith(("setIntensity", "drawSpot"))]


def test_spot_script_is_the_mask_script_up_to_its_computation():
    js = spot_script(-41.0276, 76.1798, 10)
    assert js.splitlines() == [
        "for (var id = 0; id <= 500; id++) { deleteProfile(id); }", "cleanAllBlob();", "selectTool(2);",
        "setIntensity(1);", "drawSpot(-41.0276,76.1798,10.0000);", "proceedPhp();"]
    assert not any(word in js for word in ("setProfileName", "saveProfile", "curDate"))     # nothing saved, no wait
    assert WavefrontIV("").spot_script(-41.0276, 76.1798, 10) == js
    with pytest.raises(NotImplementedError, match="Wavefront V: its spot script not known yet"):
        WavefrontV("").spot_script(0, 0, 10)


def test_load_script_is_plerions_with_the_list_emptied():
    assert load_script(r"E:\wfdIV\GeneratedPhasemasks\Pattern2_000.algoPhp.png") == (
        "for (var id = 0; id <= 500; id++) { deleteProfile(id); }\ncleanAllBlob();\n"
        'loadProfile("E:\\\\wfdIV\\\\GeneratedPhasemasks\\\\Pattern2_000.algoPhp.png", 2);\n')


def test_help_pages(tmp_path):
    wf = WavefrontIV(tmp_path / "wfdIV_20261022")
    assert "Tools → Script engine → Tcp server" in wf.help_html() and "blueBoxServer" in wf.help_html()
    page = wf.reinstall_html()
    assert "log.bat" in page and "Ctrl</b>, <b>A</b> and <b>R</b>" in page and str(tmp_path / "wfdIV_") in page
    assert WavefrontV("").reinstall_html() is None and "not ready yet" in WavefrontV("").help_html()


@pytest.mark.skipif(not winproc.SUPPORTED, reason="Windows only")
def test_processes_and_windows_of_this_pc():
    found = winproc.running(["wfdIV.exe", "wfdIVCore.dll"])     # whatever runs on this PC: only those, with their folder
    assert set(found) <= {"wfdiv.exe", "wfdivcore.dll"} and all(isinstance(p.pid, int) for p in found.values())
    assert not winproc.window_open(os.getpid(), program.WINDOW_TITLE)  # pytest shows no Wavefront window
