"""What Oriole needs from a Wavefront, whatever its version: the interface every version implements (wf4: Wavefront
IV, wf5: Wavefront V). The driver and the window only use what is here, so a version is added without touching them.

A version is one installed copy of the program, in ``root`` (its install folder, chosen in the window): its program
(found running, started, closed when the user switches to another version), its TCP link (tcp.TcpLink), its scripts
(one phase mask, a Load), and what it takes for its server to run Oriole's scripts. The texts below are its words in
the log and the window. Only one Wavefront runs at a time: they share the SLM.
"""
from __future__ import annotations

from pathlib import Path

from . import winproc
from .tcp import TcpLink
from .winproc import Process


class Wavefront:
    KEY = ""                        # in the config ("IV", "V")
    NAME = ""                       # in the log ("Wavefront IV")
    READY = False                   # can be chosen (a version not ready is shown, disabled)
    ROOT_KEY = ""                   # the Config field holding its install folder
    ROOT_TIP = ""                   # what that folder holds (tooltip)
    LAUNCHER = ""                   # in its install: what starts it (marks an install: its folders may be swept)
    PROCESS = ""                    # the executable of its process doing the work ("" : not known)
    WINDOW_TITLE = ""               # how its main window's title starts (shown: it is ready)
    EXIT_DIALOG = ""                # how the title of the dialog confirming its exit starts ("": it asks nothing)
    OUTPUT_FOLDER = ""              # in its install: where it saves the phase masks ("": in the session's folder)
    SERVER = "TCP server"           # what must be on for it to run Oriole's scripts
    SCRIPTS_HINT = ""               # how to switch that on by hand
    CAN_TICK = False                # Oriole can switch it on itself (tick)
    TICK_VIA = ""                   # ... with what: "script dropped in its script folder"
    TICK_NOT_TAKEN = ""             # ... why that may not be taken
    START_HELP = ""                 # said when it does not start
    START_TIMEOUT_S = 20.0          # started by Oriole, its process still not there after this long: it did not start
    CLOSE_WAIT_S = 15.0             # asked to close, still running after this long: closed by hand
    PING = ""                       # a script doing nothing: does it run Oriole's scripts?

    def __init__(self, root):
        self.root = Path(root)
        self.link: TcpLink = self.new_link()

    @property
    def output_dir(self) -> Path | None:
        """Its own folder, where it saves the phase masks (None: it saves them in the session's folder)."""
        return self.root / self.OUTPUT_FOLDER if self.OUTPUT_FOLDER else None

    def session_output(self, mask_dir: Path) -> Path:
        """Where it saves the masks of the session whose folder is ``mask_dir`` (moved there after, if elsewhere)."""
        return self.output_dir or Path(mask_dir)

    @property
    def supported(self) -> bool:
        """Oriole sees it run on this PC (Windows); elsewhere it is started by hand."""
        return winproc.SUPPORTED

    def _missing(self, what: str):
        return NotImplementedError(f"{self.NAME}: {what} not known yet")

    def new_link(self) -> TcpLink:
        raise self._missing("its TCP link")

    # ------------------------------------------------------------------ the program
    def running(self) -> Process | None:
        """Its process doing the work, when it runs (from whichever install)."""
        return winproc.running([self.PROCESS]).get(self.PROCESS.lower()) if self.PROCESS else None

    def window_open(self, pid: int) -> bool:
        """The process ``pid`` shows its main window: started, ready."""
        return winproc.window_open(pid, self.WINDOW_TITLE)

    def close(self, proc: Process) -> bool:
        """Ask it to close, as its window's close box does (it may ask to confirm: confirm_close). False: no window."""
        return winproc.close_window(proc.pid, self.WINDOW_TITLE)

    def confirm_close(self, proc: Process, front: bool = False) -> bool:
        """Answer yes to the dialog confirming its exit, when it shows (``front``: typed in it, brought to the front)."""
        return bool(self.EXIT_DIALOG) and winproc.confirm(proc.pid, self.EXIT_DIALOG, front)

    def install_problem(self, folder=None) -> str | None:
        """What keeps it from starting from ``folder`` (its root by default), if anything."""
        raise self._missing("its install")

    def other_installs(self) -> list[Path]:
        """The other installs next to its root that can start."""
        return []

    def start(self) -> str:
        """Start it from its root, detached (OSError if it cannot be): what was set first, said in the log."""
        raise self._missing("how to start it")

    def saves_in(self) -> str | None:
        """Where the running one saves its masks, as far as it says (None: not known)."""
        return None

    # ------------------------------------------------------------------ its scripts
    def begin_script(self, mask_dir: Path) -> str | None:
        """A script run before the masks of a generation for the session ``mask_dir`` (None: nothing to prepare)."""
        return None

    def mask_script(self, name: str, x_um: float, y_um: float, diameter_um: float, out_dir: Path) -> str:
        """Compute the phase mask ``name`` of one spot at full power, and save it (its files in ``out_dir``)."""
        raise self._missing("its mask script")

    def load_script(self, png: Path) -> str:
        """Show the saved phase mask ``png`` on the SLM."""
        raise self._missing("its Load script")

    def spot_script(self, x_um: float, y_um: float, diameter_um: float) -> str:
        """Compute the phase mask of one spot at full power and leave it on the SLM, saving nothing (the automatic
        calibration)."""
        raise self._missing("its spot script")

    def record(self, mask_dir: Path) -> dict:
        """What Pattern_spots.json says of the Wavefront that made the masks."""
        return {"wavefront": self.NAME}

    # ------------------------------------------------------------------ its server switched on by Oriole (CAN_TICK)
    def tick(self, folder) -> int:
        """Have the Wavefront running from ``folder`` switch its server on: the id of the script doing it (its answer
        comes over TCP), or OSError."""
        raise self._missing("how to switch its server on")

    def tick_waiting(self, folder) -> bool:
        """The tick is still waiting to be taken."""
        return False

    def take_back_tick(self, folder):
        """Undo a tick not taken."""

    # ------------------------------------------------------------------ help
    def help_html(self) -> str:
        """Its part of Oriole's help."""
        return f"<p>{self.NAME}: not ready yet.</p>"

    def reinstall_html(self) -> str | None:
        """How to install it again (the ? next to its folder); None: no such page."""
        return None
