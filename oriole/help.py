"""Oriole's help page (the ? at the top), with the part of the Wavefront it drives (wavefront.Wavefront.help_html)."""
from __future__ import annotations

from . import autocal, camera, driver, holo, journal, wavefront
from .calibration import EPI_SIZE
from .config import Config
from .theme import INNER_CIRCLE, NO_GO, OUTER_CIRCLE, SLM_RING, WARN


def main_html(wf: wavefront.Wavefront) -> str:
    versions = " | ".join(v.NAME + ("" if v.READY else " (not ready yet)") for v in wavefront.VERSIONS.values())
    return f"""
<h3>Spots</h3>
<p><b>Load image…</b> an epi image binned 2×2, {EPI_SIZE[0]} × {EPI_SIZE[1]} px (the whole camera binned otherwise:
the visual side follows, the holo one does not, said in red; any other size: big red warning), or take it from Micro-Manager, which keeps the camera: <b>Snap</b> is Micro-Manager's own Snap (or its
current live frame while its live runs), <b>Live</b> switches Micro-Manager's own live on and shows its frames
(stopping it in Micro-Manager stops it here too), <b>Update</b> takes the image Micro-Manager's window shows (your last
Snap there, or its live frame) without taking one. Snap and Update are always clickable: during Live they switch it
off first and give a still image. An image loaded during Live switches it off too, so that no live frame covers it. Images from Micro-Manager are shown as its Snap/Live window shows them: its
autostretch (from the darkest to the brightest pixel, but the part it leaves out) or the range set there, and its gamma,
read with the camera settings (every {camera.SETTINGS_EVERY_S:.0f} s during Live); an image loaded from a file goes from
its darkest to its brightest pixel. Only the display: spots and calibration use the camera's own values. Oriole never
changes the camera settings: set binning
{camera.EPI_BINNING} and {camera.EPI_EXPOSURE_MS:.0f} ms in Micro-Manager (the log says when they differ). Micro-Manager must
be running with Tools → Options → <i>Run pycro-manager server on port {camera.PORT}</i> ticked.<br>
<b>Left click</b> adds a spot, <b>drag</b> a spot to move it, <b>right click</b> on a spot removes it.
<b>Undo</b> / <b>Clear</b>. <b>Reset</b> goes back to how Oriole opens: no image, no spot, no SLM ring, Live off.
<b>Spot Ø</b> is the diameter of every spot on the sample (µm).</p>
<h3>Calibrations (typed by hand, one per side)</h3>
<p>µm = R(−rotation) · diag(stretch X, stretch Y) · (pixel + 0.5 − image centre) + (X, Y)<br>
Stretches are µm per camera pixel; a negative stretch mirrors. Holo default = DHparams.m
(X 5, Y −8, stretch 0.67 / −0.67). The line under the image shows the mouse in both.</p>
<h3>Holo calibration with the camera</h3>
<p>Click {autocal.MIN_SPOTS} spots or more spread over the SLM field (its corners and centre; a spot (partly) outside it
is left out), then <b>Calibrate with the camera</b>, under the holo calibration. Oriole opens the shutter and switches
Live on if they are not, has Wavefront compute each spot onto the SLM in turn (nothing saved: no mask, no folder), and
takes {autocal.FRAMES_PER_SPOT} frames of Micro-Manager's live of each, all exposed after the spot was there
({driver.SLM_SETTLE_S:.0f} s after Wavefront answered; a slow camera only makes it wait longer). A spot's place on a
frame is the centre of the circle of its diameter collecting the most light (holo spots are speckled), within
{autocal.SEARCH_UM:.0f} µm of where it was clicked, what stays from spot to spot (zero order, hot pixels) taken away.
The X, Y, rotation and stretches closest to all of them are typed in at once when {autocal.MIN_SPOTS} spots or more
were seen and each is within {autocal.MAX_OFF_UM:.0f} µm of them; otherwise Oriole asks first. The log gives each spot,
how far off it was and is. The masks made before put their spots where the old calibration said: generate them again.
<b>■ STOP CALIBRATION</b>, Live switched off, Snap, Update or Reset stop it, the calibration unchanged. The shutter
and Live are put back as they were.</p>
<h3>Visual · DMD</h3>
<p><b>EXTRACT BIN</b> writes <code>YYYY_MM_DD_&lt;N&gt;Frames.bin</code> (N spots): one frame, every spot a bright
disc of <b>Spot Ø</b> (above the image; the log gives it in DMD px) and the rest dark; a <code>.json</code> lists the spots.
Stored bytes: 255 lit, 0 dark (the DMD set-up changed on 2026-12-07; the lab's older bins are the opposite).
<b>objective</b> (Settings): the one in use. The visual µm are its (Spot Ø, the calibration's X, Y and stretches,
the DMD pixel size, under the mouse). Each objective keeps its own calibration and DMD pixel size (one never used
starts from the other's, in its µm: ×4 from 40x to 10x), so calibrate with each once. Spot Ø is real µm: at 10x,
200 µm gives the dots of 50 µm at 40x. Settings from before it are the 40x's (the camera's 0.67 µm per px); the holo
side stays for the 40x.
<b>camera binning</b> (Settings) is the image's, as Micro-Manager says it or from a file's size (1344 × 1024 px =
1x1); it is set in Micro-Manager, not here. The visual calibration is kept for 2x2 images and follows it: a spot
clicked at a place on the sample goes to the same DMD place at 1x1 or 2x2.
The DMD's x and y are swapped on the sample and one is reversed, by objective: at 10x a spot x µm right and y µm down
of the DMD centre is y / pixel size columns right and x / pixel size rows up from the frame's centre; the 40x turns
that 180° (as many columns left and rows down), as seen on the rig.<br>
<b>Merge into bin…</b> appends it to a linked bin (inputs untouched; <code>.indices.json</code> gives the
new frame number).<br>
<b>Calibrate from dots</b> sets the DMD pixel size and the visual calibration from what the camera sees. Click
4 or more spots spread over the image (not a square or a grid), Spot Ø big enough to see (50 µm = 20 DMD px),
EXTRACT BIN and play the bin on the DMD (a vec holding frame 0 with an LED mix that lights it). Snap, then press it:
Oriole finds the bin's dots on the image: of the places standing out of the camera noise (6 x at least, the uneven
background, a bright dot's halo and broad glows such as cells taken away first), those laid out as the bin's dots (one
may be missing when the bin has 4 or more: said, and then only trusted near the calibration set). It pairs them with the spots asked (every pairing tried; of those fitting as well, the one nearest the
orientation Oriole expects), and fits the pixel size, place and rotation taking each dot to where it was seen (the
stretches keep the camera's µm per px). Found and current values, and each dot asked and seen, are shown before
applying. Oriole warns when the dots are bunched up on the image (do it again: the second time they spread), too
regular, mirrored or turned from what it expects. Snapped binned 1x1, it works the same (the calibration is kept
for 2x2 images). The pixel size found is in the µm of the objective set.</p>
<h3>Holo · SLM</h3>
<p><b>Oriole TCP</b> (this version): the switch at the top of the holo Settings ({versions}) chooses the Wavefront
Oriole drives over TCP. They share the SLM: one at a time. Switching asks first, then Oriole closes the one running
(the patterns it holds are lost; it answers yes when it asks to confirm), waits for it to quit, and
{driver.SWITCH_SETTLE_S:.0f} s later starts the other; nothing can be generated or loaded meanwhile. Still running after
a while: close it by hand, Oriole waits. Clicked back while it is still closing: cancelled. Oriole opens the last one
used; if the other one runs then, it asks which to keep. Another one found running is said in red, and Generate and
Load are refused.<br>
Every script answers once Wavefront ran it (DONE, or its error), and the next one goes only then: one at a time, as
Wavefront needs (a script coming while another runs can crash it). Once Wavefront is ready Oriole pings it; while it
does not answer, Oriole pings it every {driver.PING_EVERY_S:.0f} s and the state turns green once it does.<br>
The masks of a session go to <b>phase masks of this session</b>: the first <b>GENERATE PHASE MASKS</b> asks for the
folder of the experiment (the dialog opens on {Config.experiment_drive}) and makes a <code>{holo.SESSION_FOLDER}</code>
folder in it (one already named so is used as it is); nothing is remembered between runs. Load and its 🧹 and 📂 wait
for it; <b>…</b> chooses it, or another. How the masks get there depends on the Wavefront (below).<br>
<b>Wavefront folder</b>: its install. 🧹, and the sweeps before a generation and after an abort, delete only the files
Wavefront and Oriole write, <code>Pattern&lt;n&gt;_000.*</code> and <code>Pattern_spots.json</code>: anything else is
left alone, and a folder that is not a Wavefront's own folder in its install, or a <code>{holo.SESSION_FOLDER}</code>
folder, is never swept.<br>
Under it, Wavefront's state: green, <i>TCP ✓</i>, once it answered Oriole's scripts. <b>Start</b> starts it from that
folder; Oriole does so itself when it opens (<b>start Wavefront with Oriole</b>). <b>Check</b> pings it again. Oriole
closes Wavefront only when you switch to the other one (it keeps running when Oriole closes). A Wavefront opened by
hand must run from that folder, else Generate says so and sends nothing.<br>
On the image, through the holo calibration, Wavefront's field as Wavefront draws it: its square in
<span style="color:{NO_GO}">red</span>, the image outside it hatched red (no-go zone: Wavefront cannot put a spot
there), its 20 % diffraction efficiency circle in <span style="color:{OUTER_CIRCLE}">orange</span> dashes, its 90 %
one in <span style="color:{INNER_CIRCLE}">yellow</span>, its centre cross in light grey; <b>SLM field on the image</b>
(holo Settings) shows or hides it. With spots (partly) outside the field, Generate first asks: <b>Remove spots and
generate</b> (Undo brings them back), <b>Generate anyway</b> (their masks hold no spot, or a cut one; big red
warning in the log) or <b>Cancel</b> (a right click removes a spot).<br>
<b>GENERATE PHASE MASKS</b> has Wavefront save one mask per spot, <code>Pattern1…N</code>, each script
emptying Wavefront's pattern list first (a pattern left there, made by hand or loaded, would stop every mask from
being saved), each mask checked against the spot Wavefront drew for it (<code>rawSrc.png</code>).
It is <span style="color:{WARN}">yellow</span> while Wavefront's
or the session's phase mask folder is not empty: it then warns and sweeps them only if you say so. While it runs it is
a red <b>STOP</b>.<br>
A mask's script that does not answer within {driver.MASK_WAIT_S:.0f} s is sent again (attempt 1/{driver.MAX_ATTEMPTS},
2/{driver.MAX_ATTEMPTS}…); at {driver.MAX_ATTEMPTS}/{driver.MAX_ATTEMPTS} the generation is aborted. A script that
answers with an error, or whose mask is not saved {driver.SAVE_WAIT_S:.0f} s after it answered, aborts it too. After
STOP or an abort Oriole waits {driver.ABORT_WAIT_S:.0f} s (Wavefront may still be computing), then sweeps Wavefront's
phase mask folder, again every second until it is empty: ready to generate again.<br>
<b>Manual</b>: pick a mask number and <b>Load</b> it onto the SLM (over TCP): once Wavefront answered it is loaded, and
its spot gets a <span style="color:{SLM_RING}">purple SLM ring</span> on the image (where it was clicked, from
<code>{holo.RECORD_NAME}</code>); a left click inside the ring hides it, here only (the SLM keeps its mask), and the
next click there adds a spot. <b>Open</b> / <b>Close</b> the shutter (close it before a Plerion protocol).</p>
<h3>{wf.NAME}</h3>
{wf.help_html()}
<p>Everything typed is saved in <code>~/.oriole/config.json</code>. Every line of the log is also kept, dated, in
<code>~/.oriole/{journal.PATH.name}</code>: what happened, to read again after a problem.</p>
"""
