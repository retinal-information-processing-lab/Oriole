"""Wavefront IV (wfdIV, Qt 4, 2018), driven over TCP: its program (program), its TCP server (link), its scripts
(scripts). Everything here was found on the rig, by trying it and reading its script plugin: seen, not documented,
so any change to what goes over TCP is tried on the rig again.
"""
from __future__ import annotations

import datetime as _dt
import html
from pathlib import Path

from ..base import Wavefront
from . import link, program, scripts


class WavefrontIV(Wavefront):
    KEY = "IV"
    NAME = "Wavefront IV"
    READY = True
    ROOT_KEY = "wfd_root"
    ROOT_TIP = f"the Wavefront IV install: {program.LAUNCHER} and {program.OUTPUT_FOLDER}\\"
    LAUNCHER = program.LAUNCHER
    PROCESS = program.CORE
    WINDOW_TITLE = program.WINDOW_TITLE
    EXIT_DIALOG = program.EXIT_DIALOG
    OUTPUT_FOLDER = program.OUTPUT_FOLDER
    SERVER = "Tcp server"
    SCRIPTS_HINT = 'tick "Tools → Script engine → Tcp server" in Wavefront IV'
    CAN_TICK = True
    TICK_VIA = "script dropped in its script folder"
    TICK_NOT_TAKEN = "not in auto-load mode"
    START_HELP = program.LICENCE_HELP

    def new_link(self) -> link.Wavefront4Link:
        return link.Wavefront4Link()

    # ------------------------------------------------------------------ the program
    def install_problem(self, folder=None) -> str | None:
        return program.install_problem(folder or self.root)

    def other_installs(self) -> list[Path]:
        return program.other_installs(self.root)

    def start(self) -> str:
        """In auto-load mode (where Oriole ticks its Tcp server once it is ready) and saving masks in its
        GeneratedPhasemasks (both in its settings), then started."""
        changed = program.prepare(self.root)
        program.launch(self.root)
        return f"set in {program.INI_PATH.name}: {', '.join(changed)}" if changed else ""

    def saves_in(self) -> str | None:
        return program.saves_in()

    # ------------------------------------------------------------------ its scripts
    def mask_script(self, name: str, x_um: float, y_um: float, diameter_um: float, out_dir: Path) -> str:
        """Saved in its GeneratedPhasemasks (``out_dir``): no script command sets where."""
        return scripts.mask_script(name, x_um, y_um, diameter_um)

    def load_script(self, png) -> str:
        return scripts.load_script(png)

    def spot_script(self, x_um: float, y_um: float, diameter_um: float) -> str:
        return scripts.spot_script(x_um, y_um, diameter_um)

    # ------------------------------------------------------------------ its Tcp server, ticked by Oriole
    def tick(self, folder) -> int:
        """The script clicking Tcp server, dropped in its script folder: run if Wavefront is in auto-load mode, as it
        starts; its answer comes over TCP like any other."""
        sid, js = self.link.script(scripts.TICK_JS)
        program.drop_script(folder, js)
        return sid

    def tick_waiting(self, folder) -> bool:
        return program.script_waiting(folder)

    def take_back_tick(self, folder):
        program.take_back_script(folder)

    # ------------------------------------------------------------------ help
    def help_html(self) -> str:
        return f"""
<p>The <b>Wavefront folder</b> is the Wavefront IV install (<code>{program.LAUNCHER}</code>); after a new install (its
licence expired: the <b>?</b> next to it says how), pick its folder. Oriole finds the port of its TCP server by itself
(Wavefront writes it in <code>%TEMP%\\{link.PORT_FILE.name}</code> at every start) and sends every script on one
connection, made again when Wavefront restarts. Wavefront runs them only with <b>Tools → Script engine → Tcp server</b>
ticked, which it does not remember: once it is ready Oriole pings it, and if it does not answer, Oriole ticks Tcp server
itself with a one-line script dropped in its <code>{program.SCRIPT_DIR}</code> folder (Wavefront starts in auto-load
mode, which Start sets); <b>Check</b> ticks it again if it does not answer. If that cannot be done, tick it by hand.<br>
<b>Start</b> starts it in auto-load mode and saving its masks in its <code>{program.OUTPUT_FOLDER}</code> (set in its
settings, <code>%APPDATA%\\wfdIV\\{program.INI_PATH.name}</code>): no script command sets where it saves, so Oriole
moves the checked masks into the session's folder once a generation is done (a folder changed meanwhile applies to the
next generation). Opened by hand, it must run from the Wavefront folder and save its masks in its
<code>{program.OUTPUT_FOLDER}</code> (after a reinstall it may still save them in the old one): otherwise Generate says
so and sends nothing (close it and press Start). Closing it asks to confirm (<i>{program.EXIT_DIALOG}</i>): when you
switch to another Wavefront, Oriole answers yes.</p>
"""

    def reinstall_html(self) -> str:
        """How to install Wavefront IV again when its licence expired: the procedure on the desktop, step by step."""
        new = self.root.parent / f"wfdIV_{_dt.date.today():%Y%m%d}"

        def a(path: Path, text: str) -> str:
            if not path.exists():
                return f"{text} (not found on this PC: {html.escape(str(path))})"
            return f'<a href="{path.as_uri()}">{text}</a>'
        return f"""
<h3>When Wavefront IV breaks</h3>
<p>Its licence expires now and then: Wavefront does not start any more (<i>Failed to launch WfdIVCore, error code
7536725</i>), or its <code>{program.CORE}</code> is left empty (Oriole says so in red). Install it again in a new
folder, as in {a(program.LICENCE_PDF, "the procedure on the desktop")}:</p>
<ol>
<li><b>Extract the zip</b> <code>{html.escape(program.INSTALL_ZIP.name)}</code>
({a(program.INSTALL_ZIP.parent, "its folder")}), then rename the <code>wfdIV</code> folder it holds after
today, next to the others: <code>{html.escape(str(new))}</code>.</li>
<li><b>Make the folders</b> <code>{program.SCRIPT_DIR}</code> and <code>{program.OUTPUT_FOLDER}</code> in it (the zip has
neither; Oriole TCP needs <code>{program.OUTPUT_FOLDER}</code>, and <code>{program.SCRIPT_DIR}</code> to tick its Tcp
server; Plerion and Oriole's script version use it too).</li>
<li><b>Make the log file</b>: double-click <code>log.bat</code> in it. It writes the file <code>log</code> (a small box
says "log": OK).</li>
<li><b>Licence</b>: drag the file <code>log</code> onto <code>{program.LAUNCHER}</code>. A window asks for a user and a
password: click in the password box, then press <b>Ctrl</b>, <b>A</b> and <b>R</b> together. Wavefront starts:
close it (it asks to confirm), as it still saves its masks in the old folder.</li>
<li><b>In Oriole</b>: pick the new folder as the Wavefront folder (<b>…</b>), then press <b>Start</b>. Oriole starts
Wavefront from it, saving the masks in its <code>{program.OUTPUT_FOLDER}</code>, and ticks its Tcp server.</li>
</ol>
<p>Still not starting: Vincent De Sars (Vincent.de-sars@inserm.fr), as the procedure says. The masks made before stay
in the old folder's <code>{program.OUTPUT_FOLDER}</code>.</p>
"""
