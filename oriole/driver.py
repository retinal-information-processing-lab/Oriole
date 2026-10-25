"""Oriole driving Wavefront, whatever its version (wavefront.Wavefront): the state machine behind the holo side, without
Qt (the window is a View).

* The program: seen every second (watch), started (start), checked (problem: running, from the Wavefront folder, saving
  where Oriole waits for the masks).
* Its scripts, one at a time: every script answers once it ran (wavefront.tcp), and none is sent before the last one
  answered or never will (a script coming while another runs crashed Wavefront IV). A ping (a script doing nothing) says
  whether Wavefront runs Oriole's scripts; when it does not, Oriole switches its server on itself if the version can
  (tick), then pings it every PING_EVERY_S until it does.
* A generation: one mask per spot, each script sent again when it does not answer in time (MAX_ATTEMPTS sends in all),
  each mask checked against the spot Wavefront drew; once all are saved they are moved into the session's folder.
  After STOP or an abort nothing more is sent, and Wavefront's folder is swept once it is done (cleanup).
* A Load: one mask onto the SLM, loaded once its script answered.

poll() reads the answers and moves things on; the window calls it every 100 ms while ``active``.
"""
from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np

from . import holo
from .calibration import Calibration
from .text import names, plural
from .wavefront import LinkError, Wavefront

MASK_WAIT_S = 10.0          # a mask's script not answered this long after it was sent: sent again
MAX_ATTEMPTS = 3            # sends of the same mask before giving up
SAVE_WAIT_S = 3.0           # its script answered, its mask file still not there this long after: not saved
ABORT_WAIT_S = 2.0          # after an abort Wavefront may still be computing: sweep only after this long
MAX_SWEEPS = 10             # sweeps of Wavefront's phase mask folder after an abort, while a file is left
STORE_SETTLE_S = 1.0        # masks moved to the session folder this long after the last one is saved
STORE_WAIT_S = 10.0         # ... and again while one of their files is in use, this long at most
FIRST_CHECK_S = 2.0         # Wavefront ready (its window open): pinged this long after
PING_WAIT_S = 2.0           # a ping not answered this long: Wavefront does not run scripts (its server not on)
PING_EVERY_S = 3.0          # ... pinged again this often until it does
TICK_WAIT_S = 5.0           # the tick of its server not answered this long: not taken
LOAD_WAIT_S = 5.0           # a Load not answered this long: not done
START_TIMEOUT_S = 20.0      # Wavefront started by Oriole, its program still not running after this long


class View(Protocol):
    """What the driver shows, in the window."""

    def log(self, text: str, level: str = "info"): ...

    def wavefront_changed(self):
        """Wavefront's state changed: status() to show again."""

    def masks_changed(self):
        """A generation started or ended, its masks stored, its cleanup done: the mask list and buttons to show again."""

    def slm_changed(self, spot: dict | None):
        """The mask on the SLM: where its spot was clicked (holo.recorded_spot), or None (not known)."""

    def poll_soon(self):
        """poll() wanted every 100 ms, while ``active``."""


def same_folder(a, b) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


@dataclass
class Job:
    """The script of a phase mask for Wavefront to compute and save: ``png`` its file, for spot ``spot``."""
    name: str                               # Pattern<n>
    js: str
    png: Path
    spot: int = 0
    attempt: int = 1                        # sends so far
    sid: int | None = None                  # the id of its last send (its answer)
    sent: float = 0.0                       # time.time() of the last send
    answered: float | None = None           # time.time() its script answered DONE: Wavefront ran it whole


@dataclass
class Generation:
    """The masks being made, from these spots. Both folders are fixed when it starts: a folder changed in the
    settings meanwhile applies to the next one."""
    spots_px: list[tuple[float, float]]
    spots_um: np.ndarray
    diameter: float
    cal: Calibration
    fits: list[str]                         # holo.field_fit of each spot
    out_dir: Path                           # Wavefront's own folder, where it saves them
    mask_dir: Path                          # the session's Phasemasks, where they are moved once all are saved
    jobs: list[Job] = field(default_factory=list)   # the masks not saved yet, the first one sent to Wavefront


@dataclass
class Waiting:
    """A ping, a Load or the tick of Wavefront's server, not answered yet."""
    kind: str                               # "ping", "load" or "tick"
    sid: int
    sent: float
    say: bool = False                       # ping: its answer logged
    name: str = ""                          # load: the mask
    n: int = 0
    folder: Path | None = None              # load: the mask's folder; tick: the install


@dataclass
class Cleanup:
    """After an abort: Wavefront's folder swept at ``at`` (it may still be computing), then every second while a file
    is left."""
    at: float
    out_dir: Path
    fix: str = ""
    level: str = "error"
    sweeps: int = 0
    swept: list[str] = field(default_factory=list)


@dataclass
class Storing:
    """A generation done: its masks moved into the session's folder at ``at``, again while a file is in use."""
    generation: Generation
    at: float
    until: float


class Driver:
    def __init__(self, wf: Wavefront, view: View):
        self.wf = wf
        self.view = view
        self.log = view.log
        self._forget()
        self.started: float | None = None           # when Oriole started it, until it is ready
        self.generation: Generation | None = None   # the masks being generated
        self.cleanup: Cleanup | None = None         # after an abort
        self.storing: Storing | None = None         # a generation done, its masks moved into the session folder

    def _forget(self):
        """Nothing known of a running Wavefront (Oriole opens, or another Wavefront is chosen)."""
        self.pid: int | None = None                 # its process: another one, another server and tick
        self.folder: Path | None = None             # install the running Wavefront started from
        self.ready = False                          # its window is open
        self.check_at: float | None = None          # its first ping, due then
        self.port: int | None = None                # the port it was last reached on
        self.reachable: bool | None = None          # its server reached (None: not tried yet)
        self.runs_scripts: bool | None = None       # it runs Oriole's scripts: they answer (None: not tried yet)
        self.waiting: Waiting | None = None         # a ping, a Load or the tick, not answered yet
        self.tick_tried = False                     # Oriole tried to switch this Wavefront's server on
        self.last_ping = 0.0                        # time.time() of the last ping

    def use(self, wf: Wavefront):
        """Drive another Wavefront (another version chosen): nothing running, nothing waited for."""
        self.close()
        self.wf = wf
        self._forget()
        self.started = None
        self.view.wavefront_changed()

    # ------------------------------------------------------------------ state
    @property
    def busy(self) -> bool:
        """A generation running, its masks being stored, or its cleanup: the phase mask folders are Wavefront's."""
        return self.generation is not None or self.cleanup is not None or self.storing is not None

    @property
    def script_running(self) -> bool:
        """A script sent to Wavefront has not answered yet: nothing else is sent meanwhile."""
        return self.waiting is not None or bool(self.generation and self.generation.jobs[0].answered is None)

    @property
    def jobs(self) -> list[Job]:
        return self.generation.jobs if self.generation is not None else []

    @property
    def active(self) -> bool:
        """Something for poll() to do."""
        return (self.generation is not None or self.waiting is not None or self.cleanup is not None
                or self.storing is not None or self.check_at is not None)

    def cleanup_left(self) -> float:
        """Seconds before the next sweep of the cleanup."""
        return self.cleanup.at - time.time() if self.cleanup is not None else 0.0

    def status(self) -> tuple[str, str]:
        """The line under the Wavefront folder: its text, and its tone ("dim", "warn", "error" or "ok")."""
        if not self.wf.supported:
            return "Wavefront: started by hand (not Windows)", "dim"
        if self.folder is None:
            return ("Wavefront: starting…", "warn") if self.started else ("Wavefront: not running", "dim")
        if not same_folder(self.folder, self.wf.root):
            return f"Wavefront: another install ({self.folder.name})", "error"
        if not self.ready:
            return "Wavefront: starting…", "warn"
        if self.reachable is False:
            return "Wavefront: TCP server not reachable", "error"
        if self.waiting is not None and self.waiting.kind == "tick":
            return f"Wavefront: ticking its {self.wf.SERVER}…", "warn"
        if self.runs_scripts:
            return f"Wavefront: TCP ✓ (port {self.port})", "ok"
        if self.runs_scripts is False:
            return f"Wavefront: no answer (tick {self.wf.SERVER})", "error"
        return "Wavefront: running", "warn"                         # pinged in a moment

    # ------------------------------------------------------------------ the program
    def start(self):
        """Start Wavefront from the Wavefront folder (wf.start: set first so that Oriole can tick its server once it is
        ready, and saving masks where Oriole reads them)."""
        wf = self.wf
        proc = wf.running()
        if proc is not None:
            self.log(f"{wf.NAME} is already running (from {proc.folder})")
            return
        problem = wf.install_problem()
        if problem:
            others = wf.other_installs()
            hint = f"; other installs: {', '.join(map(str, others))} (pick one as the Wavefront folder)" if others else ""
            self.log(f"cannot start {wf.NAME}: {problem}{hint}", "error")
            return
        try:
            done = wf.start()
        except OSError as e:
            self.log(f"cannot start {wf.NAME} from {wf.root}: {e}", "error")
            return
        self.started = time.time()
        tick = f"; Oriole ticks its {wf.SERVER} once it is ready" if wf.CAN_TICK else ""
        self.log(f"starting {wf.NAME} from {wf.root}{'; ' + done if done else ''}{tick}")
        self.view.wavefront_changed()

    def check(self):
        """Ping Wavefront: answered, it runs Oriole's scripts. Not answered: Oriole ticks its server again."""
        if self.problem():
            return
        if self.script_running or self.busy:
            self.log("not now: Wavefront is running Oriole's last script", "warn")
            return
        self.tick_tried = False
        self.ping(say=True)

    def watch(self):
        """Every second: is Wavefront running, from which install, ready. Once it is: pinged (FIRST_CHECK_S later,
        then every PING_EVERY_S while it does not answer), and said when it does not start."""
        wf = self.wf
        proc = wf.running()
        pid = proc.pid if proc else None
        if pid != self.pid:                         # closed, or another one started: a new port, a new tick
            if self.waiting is not None and self.waiting.kind != "load":
                self._drop_waiting()
            self.pid, self.port, self.reachable, self.runs_scripts, self.tick_tried = pid, None, None, None, False
            self.ready, self.check_at = False, None     # a new one already showing its window: checked as just ready
            wf.link.close()
        folder = (proc.folder or wf.root) if proc else None         # its folder unknown: taken as ours
        ready = proc is not None and wf.window_open(proc.pid)
        if ready and not self.ready:                # just ready (or seen for the first time)
            why = self._mismatch(folder, saving=True)
            if why:
                self.log(why, "error")
            elif self.runs_scripts is None:
                self.check_at = time.time() + FIRST_CHECK_S
                self.view.poll_soon()
        if ready:
            self.started = None
        elif self.started is not None and proc is None and time.time() - self.started > START_TIMEOUT_S:
            self.started = None
            self.log(f"{wf.NAME} did not start (see its own message): {wf.START_HELP}", "error")
        self.folder, self.ready = folder, ready
        if (ready and self.runs_scripts is False and self.check_at is None
                and time.time() - self.last_ping >= PING_EVERY_S):
            self.ping()
        self.view.wavefront_changed()

    def recheck(self):
        """The Wavefront folder changed: the running Wavefront seen again as just ready, its folders checked again."""
        if self.wf.supported:
            self.ready = False
            self.watch()

    def problem(self, saving: bool = False) -> str | None:
        """Why Wavefront cannot take Oriole's scripts now, logged: not running, or from another install; ``saving``
        (a generation): or saving its masks where Oriole does not wait for them."""
        if not self.wf.supported:
            return None
        proc = self.wf.running()
        if proc is None:
            why = f"{self.wf.NAME} is not running: press Start (holo Settings)"
        else:
            why = self._mismatch(proc.folder or self.wf.root, saving)
        if why:
            self.log(why, "error")
        return why

    def _mismatch(self, folder: Path, saving: bool) -> str | None:
        """The Wavefront running from ``folder`` is not the one of the Wavefront folder; ``saving``: or it saves its
        masks elsewhere than in that folder's own (started by hand with the settings of another install)."""
        wf = self.wf
        if not same_folder(folder, wf.root):
            return (f"{wf.NAME} runs from {folder}, not from the Wavefront folder {wf.root}: close it and press Start, "
                    f"or pick {folder} as the Wavefront folder")
        saved_in = wf.saves_in() if saving else None
        if saved_in and not same_folder(saved_in, wf.output_dir):
            return (f"{wf.NAME} saves its masks in {saved_in}, not in {wf.output_dir}: close it and press Start "
                    f"(Oriole sets where it saves them)")
        return None

    # ------------------------------------------------------------------ its scripts, one at a time
    def free(self) -> bool:
        """Wavefront can take a script now: none running, and it answers (not known yet: the script's answer will
        tell). Why not, logged."""
        if self.script_running:
            self.log("not now: Wavefront is running Oriole's last script", "warn")
            return False
        if self.runs_scripts is False:
            self.log(f"{self.wf.NAME} does not run Oriole's scripts: {self.wf.SCRIPTS_HINT} (Oriole checks every "
                     f"{PING_EVERY_S:.0f} s; the state turns green once it does)", "error")
            return False
        return True

    def _send(self, js: str) -> tuple[int | None, str | None]:
        """Send a script over TCP: its id, or why it could not be. Its answer is read by poll()."""
        link = self.wf.link
        made = link.connections
        try:
            sid, error = link.send(js), None
        except LinkError as e:
            sid, error = None, str(e)
        if link.connections != made:
            self.log(f"connected to {self.wf.NAME}'s TCP server (port {link.port})")
        reachable = sid is not None
        port = link.port if reachable else self.port
        if (reachable, port) != (self.reachable, self.port):
            self.reachable, self.port = reachable, port
            self.view.wavefront_changed()
        if sid is not None:
            self.view.poll_soon()
        return sid, error

    def _answering(self, yes: bool):
        """Wavefront answered a script (it runs them), or did not in time."""
        if yes != self.runs_scripts:
            self.runs_scripts = yes
            self.view.wavefront_changed()

    def ping(self, say: bool = False):
        """A script doing nothing, to know whether Wavefront runs Oriole's scripts; ``say``: its answer logged."""
        if self.script_running or self.busy:
            return
        self.last_ping = time.time()
        was_reachable = self.reachable is not False
        sid, error = self._send(self.wf.PING)
        if error:
            if say or was_reachable:                # said once, not at every ping
                self.log(error, "error")
            return
        self.waiting = Waiting("ping", sid, time.time(), say=say)

    def _tick(self):
        """Have Wavefront switch its server on (wf.tick); its answer comes over TCP like any other."""
        wf = self.wf
        self.tick_tried = True
        folder = self.folder or wf.root
        try:
            sid = wf.tick(folder)
        except OSError as e:
            self.log(f"{wf.NAME} does not run Oriole's scripts, and Oriole cannot tick its {wf.SERVER} ({e}): "
                     f"{wf.SCRIPTS_HINT}", "error")
            return
        self.log(f"{wf.NAME} does not run Oriole's scripts yet: Oriole ticks its {wf.SERVER} (a {wf.TICK_VIA})")
        self.waiting = Waiting("tick", sid, time.time(), folder=folder)
        self.view.poll_soon()
        self.view.wavefront_changed()

    def _drop_waiting(self):
        """Forget the script waiting for its answer; a tick not taken undone."""
        w, self.waiting = self.waiting, None
        if w is not None and w.kind == "tick":
            try:
                self.wf.take_back_tick(w.folder)
            except OSError:
                pass

    def poll(self):
        """The first ping when due; Wavefront's answers; what waits for an answer too long; the generation, its masks
        stored, or its cleanup."""
        if self.check_at is not None and time.time() >= self.check_at:
            self.check_at = None
            if self.ready and self.runs_scripts is None:
                self.ping(say=True)
        for kind, sid, error in self.wf.link.answers():
            self._on_answer(kind, sid, error)
        if self.waiting is not None:
            self._waiting_too_long()
        if self.cleanup is not None:
            self._clean_up()
        elif self.storing is not None:
            self._store()
        elif self.generation is not None:
            self._check_job()

    def _on_answer(self, kind: str, sid: int, error: str):
        """An answer from Wavefront: to the ping, Load or tick waiting, or to the mask being computed. Any other is
        late (a script sent again since, or a generation stopped): nothing to do."""
        w = self.waiting
        if w is not None and w.sid == sid:
            self.waiting = None
            self._answering(True)
            if w.kind == "load":
                self._loaded(w, kind, error)
            elif w.kind == "tick":
                self.log(f"{self.wf.SERVER} ticked by Oriole: {self.wf.NAME} runs Oriole's scripts (port {self.port})")
            elif w.say:
                self.log(f"{self.wf.NAME} runs Oriole's scripts (port {self.port})")
            self.view.wavefront_changed()
        elif self.jobs and self.jobs[0].sid == sid and self.jobs[0].answered is None:
            self._answering(True)
            job = self.jobs[0]
            if kind == "ERROR":
                self._abort(f"Wavefront: the {job.name} script failed ({error})", self._restart_fix())
            else:
                job.answered = time.time()

    def _waiting_too_long(self):
        """The ping, Load or tick waiting got no answer in time."""
        w, wf = self.waiting, self.wf
        limit = {"ping": PING_WAIT_S, "tick": TICK_WAIT_S, "load": LOAD_WAIT_S}[w.kind]
        if time.time() - w.sent < limit:
            return
        taken = w.kind != "tick" or not wf.tick_waiting(w.folder)
        self._drop_waiting()
        self._answering(False)
        if w.kind == "load":
            self.view.slm_changed(None)             # not known to be loaded: what the SLM shows is unknown
            self.log(f"{w.name} not loaded: Wavefront did not answer within {LOAD_WAIT_S:.0f} s "
                     f"({wf.SCRIPTS_HINT}?)", "error")
        elif w.kind == "tick":
            why = (f"it did not take the {wf.TICK_VIA} ({wf.TICK_NOT_TAKEN})" if not taken
                   else f"it took the {wf.TICK_VIA}, but did not answer")
            self.log(f"Oriole could not tick {wf.NAME}'s {wf.SERVER}: {why}. {wf.SCRIPTS_HINT} (Oriole checks every "
                     f"{PING_EVERY_S:.0f} s)", "error")
        elif not self.tick_tried and wf.CAN_TICK and wf.supported:
            self._tick()
        elif w.say:
            self.log(f"{wf.NAME} does not run Oriole's scripts: {wf.SCRIPTS_HINT}", "error")
        self.view.wavefront_changed()

    # ------------------------------------------------------------------ a generation
    def generate(self, spots_px, spots_um, diameter: float, cal: Calibration, fits: list[str], out_dir: Path,
                 mask_dir: Path):
        """Have Wavefront save one mask per spot in ``out_dir``, moved into ``mask_dir`` once all are saved. The
        window has checked everything first (problem, free, the folders, the field)."""
        mask_names = [holo.mask_name(k + 1) for k in range(len(spots_um))]
        jobs = [Job(name, self.wf.mask_script(name, x, y, diameter), holo.mask_png(out_dir, name), k)
                for k, (name, (x, y)) in enumerate(zip(mask_names, spots_um))]
        self.generation = Generation(list(spots_px), spots_um, diameter, cal, fits, Path(out_dir), Path(mask_dir), jobs)
        self.view.masks_changed()                   # Generate becomes STOP, Load is disabled
        self._send_job()

    def stop(self):
        if self.generation is not None:
            self._abort("STOP pressed", level="warn")

    def _restart_fix(self) -> str:
        return f"restart {self.wf.NAME} and generate again"

    def _send_job(self):
        """Send the first mask's script; the generation is aborted if it cannot be."""
        job = self.jobs[0]
        sid, error = self._send(job.js)
        if error:
            self._abort(f"cannot send the {job.name} script: {error}", self._restart_fix())
            return
        job.sid, job.sent, job.answered = sid, time.time(), None
        again = f", attempt {job.attempt}/{MAX_ATTEMPTS}" if job.attempt > 1 else ""
        self.log(f"Wavefront: computing {job.name} ({job.spot + 1} of {len(self.generation.spots_px)}{again})")

    def _check_job(self):
        """The mask being computed: answered and saved, the next one; not answered in time, sent again."""
        job, now = self.jobs[0], time.time()
        if job.answered is None:
            if now - job.sent >= MASK_WAIT_S:
                self._retry(f"Wavefront did not run the {job.name} script within {MASK_WAIT_S:.0f} s")
            return
        if not holo.mask_saved(job.png, job.sent):
            if now - job.answered >= SAVE_WAIT_S:
                self._abort(f"Wavefront ran the {job.name} script but did not save {job.png.name}", self._restart_fix())
            return
        if self._holds_its_spot(job):
            self._next_job()

    def _holds_its_spot(self, job: Job) -> bool:
        """The spot Wavefront drew for the mask is the one asked for, else the generation is aborted. Nothing drawn:
        a big red line only. A spot (partly) outside the field was said at Generate: its mask is not checked."""
        g = self.generation
        if g.fits[job.spot] != "in":
            return True
        (x, y), d = g.spots_um[job.spot], g.diameter
        drawn = holo.drawn_spot(g.out_dir, job.name, d)
        if drawn is None:
            return True
        if math.isnan(drawn[0]):
            self.log(f"⚠ {job.name} HOLDS NO SPOT: Wavefront drew nothing for spot {job.spot + 1} at ({x:.1f}, "
                     f"{y:.1f}) µm (outside its field?)", "alarm")
            return True
        if holo.off_spot(drawn, x, y, d):
            self._abort(f"{job.name} holds a spot drawn at ({drawn[0]:.1f}, {drawn[1]:.1f}) µm, not at ({x:.1f}, "
                        f"{y:.1f}) µm (spot {job.spot + 1})", self._restart_fix())
            return False
        return True

    def _next_job(self):
        self.jobs.pop(0)
        if self.jobs:
            self._send_job()
            return
        g, self.generation = self.generation, None
        now = time.time()                           # Wavefront writes a mask's 6 files in the same second
        self.storing = Storing(g, now + STORE_SETTLE_S, now + STORE_WAIT_S)
        self.view.masks_changed()
        self._store()

    def _store(self, final: bool = False):
        """Move the generation's masks from Wavefront's folder into the session's phase mask folder, then write their
        record there; a file still in use is moved at a later poll, STORE_WAIT_S at most (``final``: now or never)."""
        s, now = self.storing, time.time()
        if now < s.at and not final:
            return
        g = s.generation
        _, left = holo.store_masks(g.out_dir, g.mask_dir, [holo.mask_name(k + 1) for k in range(len(g.spots_px))])
        if left and now < s.until and not final:
            return
        self.storing = None
        if left:
            self.log(f"could not move {names(left)} into {g.mask_dir} (in use?): they are still in {g.out_dir}",
                     "error")
        rec = holo.write_spot_record(g.mask_dir, g.spots_px, g.spots_um, g.diameter, g.cal)
        self.log(f"{plural(len(g.spots_px), 'phase mask')} saved in {g.mask_dir} (spot i = {holo.PREFIX}i, each "
                 f"checked against its drawn spot; {rec.name})")
        self.view.masks_changed()

    def _retry(self, problem: str):
        """Send the mask's script again (a new script, as Wavefront ignores one identical to the last), MAX_ATTEMPTS
        sends in all; then abort the generation: Wavefront does not run the scripts (pinged again until it does)."""
        job = self.jobs[0]
        problem += f" (attempt {job.attempt}/{MAX_ATTEMPTS})"
        if job.attempt < MAX_ATTEMPTS:
            self.log(f"{problem}: sending it again", "warn")
            job.attempt += 1
            self._send_job()
            return
        self._answering(False)
        self._abort(problem, f"{self.wf.NAME} did not answer: {self.wf.SCRIPTS_HINT} if it is not (the state turns "
                             f"green once it runs Oriole's scripts), then generate again")

    def _abort(self, reason: str, fix: str = "", level: str = "error"):
        """Send nothing more; ABORT_WAIT_S later (Wavefront may still be computing) _clean_up sweeps its folder."""
        self.cleanup = Cleanup(time.time() + ABORT_WAIT_S, self.generation.out_dir, fix, level)
        self.generation = None
        self.log(f"{reason}: generation aborted; cleaning up in {ABORT_WAIT_S:.0f} s, Wavefront may still be "
                 f"computing", level)
        self.view.masks_changed()
        self.view.poll_soon()

    def _clean_up(self, wait: bool = True):
        """Back to the normal state: Wavefront's phase mask folder empty (it was when the generation started),
        Generate ready. Swept at cleanup.at, then every second while a file is left (Wavefront still saving, a file
        still open), MAX_SWEEPS sweeps at most."""
        c = self.cleanup
        if wait and c.at > time.time():             # the window counts the seconds down
            return
        done = holo.sweep_logged(self.log, c.out_dir, report=c.sweeps == 0)
        if done is None:                            # refused (logged): nothing more to do
            self.cleanup = None
            self.view.masks_changed()
            return
        c.swept += done.swept
        c.sweeps += 1
        if done.left and wait and c.sweeps < MAX_SWEEPS:
            c.at = time.time() + 1                  # not empty yet: again in 1 s
            return
        self.cleanup = None
        fix = f"; {c.fix}" if c.fix else ""
        if done.left:
            self.log(f"cleanup after the abort incomplete: {names(done.left)} still in Wavefront's phase mask folder "
                     f"after {plural(c.sweeps, 'sweep')}: the next Generate asks to sweep them{fix}", "error")
        else:
            again = f" ({c.sweeps} sweeps)" if c.sweeps > 1 else ""
            files = f": {', '.join(c.swept)}" if c.swept else ""
            self.log(f"cleaned up after the abort{again}: Wavefront's phase mask folder emptied "
                     f"({plural(len(c.swept), 'file')}{files}){fix}", c.level)
        self.view.masks_changed()

    # ------------------------------------------------------------------ a Load
    def load(self, png: Path, name: str, n: int, folder: Path):
        """Show the mask ``png`` (Pattern<n> of ``folder``) on the SLM: loaded once its script answered."""
        if self.problem() or not self.free():
            return
        sid, error = self._send(self.wf.load_script(png))
        if error:
            self.view.slm_changed(None)             # not loaded: what the SLM shows is unknown
            self.log(f"{name} not loaded: {error}", "error")
            return
        self.log(f"SLM: loading {name}")
        self.waiting = Waiting("load", sid, time.time(), name=name, n=n, folder=folder)

    def _loaded(self, w: Waiting, kind: str, error: str):
        """A Load answered: done, its spot ringed on the image (where it was clicked); failed, said."""
        if kind == "ERROR":
            self.view.slm_changed(None)
            self.log(f"{w.name} not loaded: Wavefront's script failed ({error})", "error")
            return
        spot = holo.recorded_spot(w.folder, w.n)
        self.view.slm_changed(spot)
        self.log(f"SLM: {w.name} loaded")
        if spot is None:
            self.log(f"{w.name} is not in an up to date {holo.RECORD_NAME}: its spot cannot be shown on the image",
                     "warn")

    # ------------------------------------------------------------------ the end
    def close(self):
        """Oriole closes (or drives another Wavefront): a generation aborted, its cleanup or its storing done now, a
        tick not taken undone, the connection closed."""
        self.check_at = None
        if self.generation is not None:
            self._abort("window closed", level="warn")
        if self.cleanup is not None:
            self._clean_up(wait=False)
        if self.storing is not None:
            self._store(final=True)
        self._drop_waiting()
        self.wf.link.close()
