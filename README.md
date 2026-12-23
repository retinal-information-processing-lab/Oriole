# Oriole — visual & holographic stimulation spots

Click spots on a microscope image; Oriole turns them into
* **visual (DMD)** frames: a small bin to merge into a stimulus bin, and
* **holographic (SLM)** phase masks, computed by Wavefront, which Oriole drives over TCP (replaces
  the MATLAB DHgui).

Power is always 100 % (no intensity modulation). Protocols run in Plerion. Formerly named
**Aule**: the settings in `~/.aule/config.json` are picked up on first start.

## Install / run

Windows: double-click **`Oriole.vbs`** (no console window; a desktop shortcut to it works too). It
runs `Oriole.bat` hidden, which creates the `oriole` conda env from `environment.yml` on first use
(the console is then shown, as it takes a few minutes) and starts the window. Linux: `./Oriole.sh`.
By hand:

```
conda env create -f environment.yml
conda activate oriole
python -m oriole                 # the application
python -m pytest tests           # self-tests
```

The shutter needs `nidaqmx` and the NI-DAQmx driver; *Snap* / *Live* need `pyjavaz` (both in
`environment.yml`). Without them Oriole runs and logs the error. An error Oriole did not foresee is
logged in red, its details in `~/.oriole/oriole.log`, and Oriole goes on.

## The window

```
 VISUAL · DMD          image                                  HOLO · SLM
 Settings              Load image… Snap Live Update   Spot Ø   Settings
  objective 10x | 40x   Undo Clear Reset                        Wavefront IV | Wavefront V
  DMD rows / columns
  camera binning (read)
                        left click: add a spot                  Wavefront folder, state, Start
                                                                phase masks of this session … 📂 🧹
                                                                shutter device + output
 Calibration            right click on a spot: remove it      Calibration
  X  Y  rotation        (spots are numbered 1..N)              X  Y  rotation
  stretch X / Y                                                stretch X / Y
  pixel size
                                                              Calibrate with the camera
                                                              Manual
                                                               mask [n] Load   shutter Open / Close
 EXTRACT BIN                                                  GENERATE PHASE MASKS
 Merge into bin…
 Calibrate from dots
 log ──────────────────────────────────────────────────────────────────────────────
```

Every value typed is saved at once in `~/.oriole/config.json`. Every line of the log is also kept,
dated, in `~/.oriole/oriole-tcp-journal.log`. **?** at the top opens the help.

### Image and spots

**Load image…** takes an epi image binned 2×2, **672 × 512 px**, the size both calibrations are
made for. The whole camera binned otherwise (1344 × 1024 px is 1x1) works on the visual side, which
follows the binning, but not on the holo one: a red "BINNING 1x1, holo needs 2x2" banner. Any other
size: a red "WRONG IMAGE SIZE" banner. The image can also come from
Micro-Manager, which keeps the camera (its pycro-manager server on port 4827, ticked once in
*Tools → Options*):
* **Snap**: Micro-Manager's own Snap, or its current frame while its live runs;
* **Live**: Micro-Manager's live, shown here; stopping it in either stops both;
* **Update**: the image Micro-Manager's window shows, nothing taken.

An image loaded with **Load image…** during Live switches Live off, so that no live frame covers it.

Oriole never changes the camera settings; it logs them when they differ from the epi ones (2×2,
1000 ms). Images from Micro-Manager are shown with its contrast (its autostretch or range, and its
gamma), a file from its darkest to its brightest pixel: only the display, the pixel values are used
as they come.

**Left click** adds a spot, **drag** moves it, **right click** removes it. **Undo**, **Clear**,
**Reset** (back to how Oriole opens). **Spot Ø** is the diameter of every spot on the sample.

### Calibrations

One per side, typed by hand (the holo one can also be found with the camera, below). A camera pixel
`p` of a W × H image goes to

    µm = R(-rotation) · diag(stretch X, stretch Y) · (p + 0.5 - (W/2, H/2)) + (X, Y)

the DHgui transform: stretches in µm per camera pixel, a negative stretch mirrors. Holo default:
`DHparams.m` (X 5, Y -8, stretch 0.67 / -0.67). Visual µm are relative to the DMD frame centre and
divided by the DMD pixel size. The line under the image shows where the mouse falls in both.

### Visual · DMD

**EXTRACT BIN** writes `YYYY_MM_DD_<N>Frames.bin` (N spots) for MEA3: one frame, every spot a
bright disc of **Spot Ø** (above the image; the log gives it in DMD px) and the rest dark; `<bin>.json` lists
the spots. Stored bytes: 255 lit, 0 dark (the DMD set-up changed on 2026-12-07; the lab's older bins
are the opposite). **objective** (visual *Settings*) is the one in use: the visual µm are its (Spot Ø,
the calibration's X, Y and stretches, the DMD pixel size, the µm under the mouse). Each objective
keeps its own calibration and DMD pixel size (one never used starts from the other's, in its µm: ×4
from 40x to 10x), so calibrate with each once. Spot Ø is real µm: at 10x, 200 µm gives the dots of
50 µm at 40x. Settings from before it are the 40x's (the camera's 0.67 µm per px); the holo side
stays for the 40x.
**camera binning** (visual *Settings*, read only) is the image's binning, as
Micro-Manager says it or from a file's size; it is set in Micro-Manager. The visual calibration is
kept for 2x2 images and follows it, so a spot clicked at one place on the sample goes to the same DMD
place at 1x1 or 2x2. The DMD's x and y are swapped on the sample and one is reversed, by objective
(`visual.DMD_AXES`, as seen on the rig): at 10x a spot x µm right and y µm down of the DMD centre is
y / pixel size columns right and x / pixel size rows up from the frame's centre; the 40x turns that
180° (as many columns left and rows down). **Merge into bin…**
appends it to a linked bin (inputs untouched; `<merged>.indices.json` gives the new frame number).

**Calibrate from dots** sets the DMD pixel size and the visual calibration from what the camera
sees. Click 4 or more spots spread over the image (not a square or a grid), Spot Ø big enough to see
(50 µm = 20 DMD px), **EXTRACT BIN** and play the bin on the DMD (a vec holding frame 0 with an LED
mix that lights it). Snap, then press **Calibrate from dots**: Oriole finds the bin's dots on the
image: of the places standing out of the camera noise (6 x at least, the uneven background, a
bright dot's halo and broad glows such as cells taken away first), those laid out as the bin's dots,
however uneven their light (one may be missing when the bin has 4 or more: said, and then only
trusted near the calibration set). It pairs them with the spots asked (every pairing tried; of those fitting as well, the one nearest the
orientation Oriole expects), and fits the pixel size, place and rotation taking each dot to where it
was seen (the stretches keep the camera's µm per px). Found and current values, and each dot asked
and seen, are shown before applying. Oriole warns when the dots are bunched up on the image (do it
again: the second time they spread), too regular, mirrored or turned from what it expects. Snapped
binned 1x1 it works the same (the calibration found is kept for 2x2 images). The pixel size found is
in the µm of the objective set.

### Holo · SLM

**Wavefront.** The switch at the top of the holo *Settings* chooses the Wavefront Oriole drives:
Wavefront IV, or Wavefront V (not ready yet). They share the SLM, so one runs at a time: switching
asks first, closes the one running, then starts the other. **Wavefront folder** is its install
(after a licence expiry it is installed again in a new folder; the **?** next to it gives the
procedure). **Start**, or *start Wavefront with Oriole*, starts it from there; Oriole then ticks its
*Tcp server* itself. The line under the folder gives its state, green (*TCP ✓*) once it answered.

**Phase masks of this session.** The first Generate asks for the folder of the experiment and makes
a `Phasemasks` folder in it. Wavefront IV saves in its own `GeneratedPhasemasks`; Oriole moves the
masks into the session's folder once all are saved, with `Pattern_spots.json` (which spot each mask
is). Plerion still reads masks from `GeneratedPhasemasks`.

**GENERATE PHASE MASKS** makes one mask per spot, `Pattern1…N` (DHgui's names). Wavefront's field is
drawn on the image (its square, its 20 % and 90 % efficiency circles); spots outside it are asked
about first. Each mask is checked against the spot Wavefront drew (`rawSrc.png`): one more than half
a diameter away (3 µm at least) aborts the generation. A mask not saved within 10 s is sent again,
3 times at most. The button is a red STOP while it runs, and yellow while a phase mask folder is not
empty (it then asks to sweep it). After STOP or an abort, Wavefront's folder is swept once it is
done.

**Manual.** **Load** puts a mask on the SLM; its spot gets a purple ring on the image (a left click
inside hides it, the SLM keeping its mask). **Open** / **Close** drive the shutter (NI-DAQ,
`Dev1/ao0` by default); close it before a Plerion protocol.

**Calibrate with the camera.** With 5 spots or more spread over the SLM field, Oriole shows each
spot on the SLM in turn (computed by Wavefront, nothing saved), takes 3 frames of Micro-Manager's
live exposed after it was there, finds the spot on them (the circle of its diameter collecting the
most light) and fits X, Y, rotation and stretches to all of them. The result is typed in at once
when the spots are all seen within 2 µm of it, otherwise Oriole asks. The shutter and Live are
opened and switched on meanwhile, then put back. Masks made before were placed with the old
calibration: generate them again.

**Brooms** (🧹, and the sweeps around a generation) delete only Wavefront's and Oriole's files
(`Pattern<n>_000.*`, `Pattern_spots.json`), only in a `Phasemasks` folder or in the
`GeneratedPhasemasks` of a Wavefront install, never in a drive root, through a link or in a
sub-folder.

## Wavefront IV over TCP

Not documented by Wavefront: found on the rig, so any change here is tried on the rig again.
* Its server opens at every start on a new port, written to `%TEMP%\blueBoxServer`.
* A message is a Qt `QDataStream` `QByteArray`: its length (4 bytes, big-endian), then the
  JavaScript.
* A message identical to the previous one is ignored: every script carries an id of its own.
* It can answer through its server's `broadcastMessage`: every script ends with `ORIOLE DONE <id>`
  or `ORIOLE ERROR <id> <error>`.
* One script at a time, on one kept connection: a script arriving on a second connection while one
  ran crashed it.
* *Tools → Script engine → Tcp server* is not remembered: Oriole ticks it with a one-line script
  dropped in its `script` folder (auto-load mode, set by Start).
* Every script first empties the pattern list (`deleteProfile` 0 to 500): a pattern left there
  stops `saveProfile(0)` from saving.

## Layout

```
oriole/
  gui.py          the window (the driver's View)
  driver.py       the holo state machine, without Qt: Wavefront watched, its scripts one at a time,
                  generation, Load, calibration with the camera
  wavefront/      the Wavefront programs, one package per version (base.py: the interface; tcp.py:
                  the shared link; wf4: Wavefront IV; wf5: Wavefront V, not ready yet)
  autocal.py      calibration with the camera: a spot found on a frame, the fit
  calibration.py  the 5-number calibration
  camera.py       Snap / Live from Micro-Manager (pycro-manager server, pyjavaz)
  holo.py         Wavefront's field, mask files and checks, folder sweeps, spot record
  visual.py       spots -> DMD frames, spot bin, merge into a linked bin
  shutter.py      NI-DAQ shutter
  binfile.py      lab bin reader / writer
  config.py       settings and calibrations (~/.oriole/config.json)
  journal.py      the log kept on disk
  widgets.py, theme.py, help.py, images.py, text.py
tests/            pytest (Wavefront, Micro-Manager and NI-DAQ simulated)
tools/            probe_wfdv.py: Wavefront V probed on the rig
```
