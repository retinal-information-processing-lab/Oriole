"""Wavefront V (wfdV, idv-photonics), driven over TCP: not ready yet (listed in the Wavefront menu, disabled).

Known (Plerion's pythonToWfdVTcpCom.py): its port file and its message format (link). To make it ready, found on the
rig and filled in here, as Wavefront IV is in wf4 (the driver and the window need nothing more):
1. its answers (link: wrap, decode, parse): what proves a script ran, and when it ended;
2. its program: process and window names, install folder (LAUNCHER, running, window_open, install_problem, start), and
   where it saves the masks (OUTPUT_FOLDER, saves_in);
3. its scripts: mask_script (a draft below, from Plerion's demo) and load_script; the names of the files it saves
   (Oriole's are DHgui's, Pattern<n>_000.algoPhp.png and its rawSrc.png: holo);
4. whether its server must be switched on (CAN_TICK, tick...);
5. its field as it draws it (holo.FIELD_HALF_UM, EFFICIENCY_RADII_UM), its help (help_html);
6. its install folder in the config (ROOT_KEY: Config.wfd5_root), then READY = True.
"""
from __future__ import annotations

from pathlib import Path

from ..base import Wavefront
from . import link


class WavefrontV(Wavefront):
    KEY = "V"
    NAME = "Wavefront V"
    READY = False
    ROOT_KEY = "wfd5_root"
    ROOT_TIP = "the Wavefront V install"

    def new_link(self) -> link.Wavefront5Link:
        return link.Wavefront5Link()

    def mask_script(self, name: str, x_um: float, y_um: float, diameter_um: float, out_dir: Path) -> str:
        """A draft, never run: Plerion's demo commands (spots cleared, one drawn at z = 0, its phase computed
        synchronously, saved under ``name``)."""
        return "\n".join(["blobEditorSrv.deleteBlob(-1)",
                          f"blobEditorSrv.drawSpot({x_um:.4f},{y_um:.4f},0,{diameter_um:.4f})",
                          "shapingAlgoLogic.proceedFullShapingAlgo()|",
                          f"profileBufferSrv.profileName = '{name}'",
                          "profileBufferSrv.saveCurrentProfile()"])
