"""Oriole window: visual (DMD) on the left, the image to click spots on in the middle, holo (SLM) on the right.

Look and dark theme taken from Plerion; the holo side follows the MATLAB DHgui. Everything asked of Wavefront goes
through the driver (driver.Driver: its scripts one at a time, a generation, a Load), whatever its version (wavefront,
chosen in the Wavefront menu); the window is the driver's View. Images come from a file or from Micro-Manager
(camera.Feed).
"""
from __future__ import annotations

import datetime as _dt
import html
import math
import sys
from pathlib import Path

import numpy as np
import tifffile
from PyQt6 import QtCore, QtGui, QtWidgets

from . import autocal, camera, holo, journal, visual, wavefront
from .calibration import EPI_SIZE, VISUAL_DEFAULT, Calibration
from .config import DEFAULT_CONFIG_PATH, Config
from .driver import Driver
from .help import main_html
from .images import load_gray
from .shutter import Shutter, ShutterError
from .text import names, plural
from .theme import (ACTION_STYLE, BLOCKED_STYLE, BTN, DIM, HOLO_COLOUR, IMAGE_COLOUR, LOG_COLOURS, PANEL_BG,
                    STOP_STYLE, TEXT, VISUAL_COLOUR, WARN, apply_dark_theme)
from .widgets import (CalibrationBox, FolderEdit, ImageView, Switch, action_button, button, card, help_button,
                      icon_button, spin_box, title_label)

TITLE = "Oriole TCP"        # this version (branch tcp): a Wavefront menu, the session's phase mask folder
TONES = {"dim": DIM, "warn": WARN, "error": LOG_COLOURS["error"], "ok": LOG_COLOURS["info"]}    # driver.status()


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, config: Config, config_path=DEFAULT_CONFIG_PATH):
        super().__init__()
        self.config = config
        self.config_path = config_path
        self.image: np.ndarray | None = None
        self.image_source = ""
        self.binning: int | None = None                 # the camera binning of the image (visual.binning_of)
        self.mm_look: camera.Look | None = None         # how Micro-Manager's window shows its images (camera.Feed)
        self.frames_wanted = True                       # False after Reset, until Snap, Update or Live
        self.spots: list[tuple[float, float]] = []      # camera px
        self.undo_stack: list[list[tuple[float, float]]] = []
        self.dragging: int | None = None                # spot being dragged
        self.dialogs: dict[str, QtWidgets.QDialog] = {}   # help pages, by title
        self.last_spot_bin: Path | None = None
        self.slm_spot: dict | None = None               # where the mask loaded on the SLM was clicked
        self.calibration_put_back = (False, False)      # what a calibration changed: shutter opened, Live switched on
        self.shutter = Shutter(config.nidaq_device, config.shutter_ao)
        self.mask_dir: Path | None = None               # this session's Phasemasks folder, chosen at every start
        self.wavefronts = {key: cls(getattr(config, cls.ROOT_KEY)) for key, cls in wavefront.VERSIONS.items()}
        self.wf = self.wavefronts[wavefront.version(config.wavefront).KEY]     # the last one used (if ready)
        config.wavefront = self.wf.KEY
        self.driver = Driver(self.wf, self, [w for w in self.wavefronts.values() if w is not self.wf])
        self._keep_other_objectives()                   # before a calibration with this one changes its values
        self.feed = camera.Feed(parent=self)
        self.feed.frame.connect(self._on_frame)
        self.feed.look.connect(self._on_look)
        self.feed.note.connect(self.log)
        self.feed.ended.connect(self._on_camera_ended)
        self.timer = QtCore.QTimer(self)                # the driver's poll, while it has something to do
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.poll)
        self.wf_timer = QtCore.QTimer(self)             # Wavefront's state, every second
        self.wf_timer.setInterval(1000)
        self.wf_timer.timeout.connect(self.driver.watch)
        self.setWindowTitle(TITLE)
        self.resize(1500, 900)
        journal.start(TITLE)
        self._build()
        self.redraw_spots()
        self.refresh_masks()
        self.log("Oriole ready: load an image, click spots (drag to move, right-click removes; ? for help).")
        if config.load_error:
            self.log(config.load_error, "error")
        if self.wf.supported:
            self.driver.watch()
            self.wf_timer.start()
            other = self.driver.other
            if other is not None and self.driver.folder is None:
                QtCore.QTimer.singleShot(0, lambda: self._other_running_at_start(other))
            elif config.start_wavefront and self.driver.folder is None:
                QtCore.QTimer.singleShot(0, self.driver.start)

    # ------------------------------------------------------------------ layout
    def _build(self):
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        root = QtWidgets.QVBoxLayout(central)
        cols = QtWidgets.QHBoxLayout()
        cols.setSpacing(10)
        root.addLayout(cols, stretch=1)
        cols.addWidget(card(self._build_visual(), "visualCard", VISUAL_COLOUR, 290))
        cols.addWidget(card(self._build_image(), "imageCard", IMAGE_COLOUR), stretch=1)
        cols.addWidget(card(self._build_holo(), "holoCard", HOLO_COLOUR, 290))
        self.log_view = QtWidgets.QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(1000)
        self.log_view.setFixedHeight(130)
        self.log_view.setFont(QtGui.QFont("Consolas", 9))
        self.log_view.setStyleSheet("background: #0A0A0A; color: #00FF00; border: none;")
        root.addWidget(self.log_view)
        self.watcher = QtCore.QFileSystemWatcher(self)        # mask list and button follow the folders
        self.watcher.directoryChanged.connect(lambda _: self.refresh_masks())
        self._watch_folders()

    def _on_wavefront_switch(self, key: str):
        """The Wavefront switch clicked: switch to that one, after a confirmation (Oriole closes the one running, then
        starts it), and only while Wavefront is free; clicked back while the last one is still closing: cancelled."""
        d = self.driver
        if d.switching is not None and d.switching.old.KEY == key:
            if d.cancel_switch():
                self._use(d.wf)
            else:
                self.log(f"too late to cancel: {d.switching.old.NAME} is closed, {d.wf.NAME} starts", "warn")
            return
        if d.busy or d.script_running:
            self.log(f"not now: {self._busy_reason()}", "warn")
            return
        new, old = self.wavefronts[key], self.wf
        if not new.supported:
            text, button = f"Oriole drives {new.NAME} instead of {old.NAME} (started by hand).", f"Use {new.NAME}"
        elif old.running() is not None:
            text = (f"Oriole closes {old.NAME} (the patterns it holds are lost; if it asks to confirm its exit, Oriole "
                    f"answers yes), waits for it to quit, then starts {new.NAME}. It takes a little while, and nothing "
                    f"can be sent to Wavefront meanwhile.")
            button = f"Close {old.NAME}, start {new.NAME}"
        else:
            text, button = f"{old.NAME} is not running: Oriole starts {new.NAME}.", f"Start {new.NAME}"
        if self._choose(f"Switch to {new.NAME}", text, {"switch": button}) is None:
            self.log(f"still {old.NAME}")
            return
        self.config.wavefront = key
        self.save_config()
        d.switch(new)
        self._use(new)

    def _other_running_at_start(self, other: wavefront.Wavefront):
        """Oriole opens on the last Wavefront used, and another one runs: use that one, or close it and start the
        last one; Cancel: neither (said in red)."""
        choices = {"use": f"Use {other.NAME}"} if other.READY else {}
        choices["switch"] = f"Close {other.NAME}, start {self.wf.NAME}"
        choice = self._choose("Another Wavefront is running",
                              f"{other.NAME} is running, and Oriole was last used with {self.wf.NAME}. Only one "
                              f"Wavefront at a time drives the SLM.", choices)
        if choice == "use":
            self.config.wavefront = other.KEY
            self.save_config()
            self.driver.adopt(other)
            self._use(other)
        elif choice == "switch":
            self.driver.switch(self.wf, old=other)

    def _use(self, wf: wavefront.Wavefront):
        """The window shows the Wavefront driven now: the switch, its folder, its help."""
        self.wf = wf
        self.wf_switch.set_current(wf.KEY)
        self._show_wavefront_folder()
        self._watch_folders()
        self.refresh_masks()
        self.wavefront_changed()
        if wf.supported and not self.wf_timer.isActive():
            self.wf_timer.start()

    def _busy_reason(self) -> str:
        d = self.driver
        if d.switching is not None:
            return f"switching to {d.wf.NAME}"
        if d.calibrating is not None:
            return "calibrating (■ STOP CALIBRATION stops it)"
        if d.busy:
            return "Wavefront is computing masks"
        return "Wavefront is running Oriole's last script"

    def _build_visual(self) -> QtWidgets.QVBoxLayout:
        col = QtWidgets.QVBoxLayout()
        col.addWidget(title_label("VISUAL · DMD", VISUAL_COLOUR))
        dmd = QtWidgets.QGroupBox("Settings")
        form = QtWidgets.QFormLayout(dmd)
        self.spin_rows = spin_box(self.config.dmd_height, 8, 4096, " px", slot=self._on_dmd)
        self.spin_cols = spin_box(self.config.dmd_width, 8, 4096, " px", slot=self._on_dmd)
        self.spin_dmd_px = spin_box(self.config.pixel_size_um, 0.01, 100, " µm", 3, slot=self._on_dmd)
        self.spin_dmd_px.setToolTip("Size of one DMD pixel on the sample (Calibrate from dots sets it)")
        self.combo_objective = QtWidgets.QComboBox()
        for mag in sorted(set(visual.OBJECTIVES) | {int(self.config.objective)}):
            self.combo_objective.addItem(f"{mag}x", mag)
        self.combo_objective.setCurrentIndex(self.combo_objective.findData(int(self.config.objective)))
        self.combo_objective.setToolTip("The objective in use: the visual µm (Spot Ø, the calibration, the DMD pixel "
                                        "size, under the mouse) are its. Changing it scales them, the DMD dots staying "
                                        "where they are on the image. The holo side stays for the 40x")
        self.combo_objective.currentIndexChanged.connect(self._on_objective)
        form.addRow("objective", self.combo_objective)
        form.addRow("rows", self.spin_rows)
        form.addRow("columns", self.spin_cols)
        self.lbl_binning = QtWidgets.QLabel("no image")
        self.lbl_binning.setToolTip("The camera binning of the image shown, set in Micro-Manager (not here): said by "
                                    "Micro-Manager, or by a file's size (1344 x 1024 px = 1x1, 672 x 512 = 2x2). The "
                                    "visual calibration is kept for 2x2 images and follows it")
        form.addRow("camera binning", self.lbl_binning)
        col.addWidget(dmd)
        self.visual_box = CalibrationBox(self.config.visual)
        self.visual_box.changed.connect(self._on_calibration)
        self.visual_box.layout().addRow("pixel size", self.spin_dmd_px)     # with what Calibrate from dots sets
        col.addWidget(self.visual_box)
        col.addStretch(1)
        self.btn_extract = action_button("EXTRACT BIN", self.extract)
        self.btn_merge = button("Merge into bin…", self.merge)
        self.btn_cal_dots = button("Calibrate from dots", self.calibrate_visual,
                                   "With the spot bin extracted last on the DMD and snapped: finds its dots on the "
                                   "image (the brightest), compares them with where they were asked, and sets the DMD "
                                   "pixel size and the visual calibration")
        col.addWidget(self.btn_extract)
        col.addWidget(self.btn_merge)
        col.addWidget(self.btn_cal_dots)
        return col

    def _build_image(self) -> QtWidgets.QVBoxLayout:
        col = QtWidgets.QVBoxLayout()
        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(button("Load image…", self.load_image_dialog))
        mm = f"(its server on port {camera.PORT}; the camera settings are Micro-Manager's)"
        self.btn_snap = button("Snap", self.snap, f"Micro-Manager's Snap {mm}")
        self.btn_live = button("Live", lambda: None, f"Micro-Manager's live, shown here {mm}",
                               "QPushButton:checked { background: #8B1A1A; color: white; }")
        self.btn_live.setCheckable(True)
        self.btn_live.toggled.connect(self._on_live)
        self.btn_update = button("Update", self.update_from_micro_manager,
                                 f"The image Micro-Manager shows (your last Snap there, or its live frame): nothing "
                                 f"taken {mm}")
        for btn in (self.btn_snap, self.btn_live, self.btn_update):
            bar.addWidget(btn)
        bar.addWidget(QtWidgets.QLabel("  Spot Ø"))
        self.spin_diam = spin_box(self.config.spot_diameter_um, 0.5, 2000, " µm", 1, slot=self._on_diameter)
        self.spin_diam.setMaximumWidth(90)
        bar.addWidget(self.spin_diam)
        bar.addWidget(button("Undo", self.undo))
        bar.addWidget(button("Clear", self.clear))
        self.btn_reset = button("Reset", self.reset_image, "Back to how Oriole opens: no image, no spot, no SLM ring "
                                                           "(Live off)")
        bar.addWidget(self.btn_reset)
        bar.addStretch(1)
        self.lbl_count = QtWidgets.QLabel()
        bar.addWidget(self.lbl_count)
        self.btn_help = help_button(self.show_help, "Help")
        bar.addWidget(self.btn_help)
        col.addLayout(bar)
        self.view = ImageView()
        self.view.vb.clicked.connect(self._on_click)
        self.view.vb.dragged.connect(self._on_drag)
        self.view.mouseMoved.connect(self._on_mouse)
        self.view.slmClicked.connect(self._hide_slm_ring)
        self.view.show_placeholder()
        col.addWidget(self.view, stretch=1)
        self.lbl_mouse = QtWidgets.QLabel(" ")
        self.lbl_mouse.setStyleSheet(f"color: {DIM};")
        col.addWidget(self.lbl_mouse)
        return col

    def _build_holo(self) -> QtWidgets.QVBoxLayout:
        col = QtWidgets.QVBoxLayout()
        col.addWidget(title_label("HOLO · SLM", HOLO_COLOUR))
        setup = QtWidgets.QGroupBox("Settings")
        box = QtWidgets.QVBoxLayout(setup)
        self.wf_switch = Switch({key: wf.NAME for key, wf in self.wavefronts.items()}, self.wf.KEY, HOLO_COLOUR,
                                {key: "not ready yet" for key, wf in self.wavefronts.items() if not wf.READY})
        self.wf_switch.setToolTip("the Wavefront Oriole drives over TCP: switching closes the one running, then starts "
                                  "the other (asks first)")
        self.wf_switch.chosen.connect(self._on_wavefront_switch)
        box.addWidget(self.wf_switch)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Wavefront folder"))
        row.addStretch(1)
        self.btn_reinstall_help = help_button(self.show_reinstall_help, "Wavefront broken (licence expired)? How to "
                                                                        "install it again", 20)
        row.addWidget(self.btn_reinstall_help)
        box.addLayout(row)
        self.edit_wfd_root = FolderEdit("")
        self.edit_wfd_root.changed.connect(self._on_wavefront_root)
        box.addWidget(self.edit_wfd_root)
        row = QtWidgets.QHBoxLayout()
        self.lbl_wavefront = QtWidgets.QLabel()
        self.lbl_wavefront.setWordWrap(True)
        self.btn_wavefront = button("Start", self.start_or_check_wavefront)
        self.btn_wavefront.setFixedWidth(60)
        row.addWidget(self.lbl_wavefront, stretch=1)
        row.addWidget(self.btn_wavefront)
        box.addLayout(row)
        self.btn_choose_masks = button("…", self.choose_mask_folder, "Choose the folder of this experiment: the "
                                                                     "masks go to the Phasemasks folder made in it",
                                       "padding: 4px 0;")
        self.btn_choose_masks.setFixedWidth(30)
        self.btn_open_masks = icon_button("📂", self.open_mask_folder, "Open it in the file explorer")
        self.btn_sweep_masks = icon_button("🧹", self.sweep_mask_folder, "Sweep the phase mask folder clean (asks "
                                                                         "first)")
        self.lbl_output_dir = self._folder_row(box, "phase masks of this session", self.btn_choose_masks,
                                               self.btn_open_masks, self.btn_sweep_masks)
        self.lbl_output_dir.setPlaceholderText("not set: … chooses the experiment folder")
        self._show_mask_folder()
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("shutter"))
        self.edit_device = QtWidgets.QLineEdit(self.config.nidaq_device)
        self.edit_device.editingFinished.connect(self._on_shutter_output)
        self.spin_ao = spin_box(self.config.shutter_ao, 0, 31, slot=self._on_shutter_output)
        self.spin_ao.setPrefix("ao")
        row.addWidget(self.edit_device, stretch=1)
        row.addWidget(self.spin_ao)
        box.addLayout(row)
        self.chk_start_wavefront = QtWidgets.QCheckBox("start Wavefront with Oriole")
        self.chk_start_wavefront.setToolTip("when Oriole opens and Wavefront is not running, start it")
        self.chk_start_wavefront.setChecked(self.config.start_wavefront)
        self.chk_start_wavefront.toggled.connect(self._on_start_wavefront)
        box.addWidget(self.chk_start_wavefront)
        self.chk_slm_field = QtWidgets.QCheckBox("SLM field on the image")
        self.chk_slm_field.setToolTip("Wavefront's square, the no-go zone outside it, its 20 % and 90 % power circles "
                                      "and its centre")
        self.chk_slm_field.setChecked(self.config.show_slm_field)
        self.chk_slm_field.toggled.connect(self._on_slm_field)
        box.addWidget(self.chk_slm_field)
        col.addWidget(setup)
        self.lbl_image_warning = QtWidgets.QLabel()
        self.lbl_image_warning.setWordWrap(True)
        self.lbl_image_warning.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.lbl_image_warning.setStyleSheet("background: #B00000; color: white; font: bold 14pt 'Segoe UI';"
                                             "padding: 8px; border-radius: 4px;")
        self.lbl_image_warning.hide()
        col.addWidget(self.lbl_image_warning)
        self.holo_box = CalibrationBox(self.config.holo)
        self.holo_box.changed.connect(self._on_calibration)
        col.addWidget(self.holo_box)
        self.btn_calibrate = button("Calibrate with the camera", self.calibrate)
        col.addWidget(self.btn_calibrate)
        manual = QtWidgets.QGroupBox("Manual")
        grid = QtWidgets.QGridLayout(manual)
        grid.addWidget(QtWidgets.QLabel("mask"), 0, 0)
        self.combo_mask = QtWidgets.QComboBox()
        self.combo_mask.setToolTip("Pattern<n> masks found in the phase mask folder")
        grid.addWidget(self.combo_mask, 0, 1)
        self.btn_load_mask = button("Load", self.load_selected_mask)
        grid.addWidget(self.btn_load_mask, 0, 2)
        self.lbl_shutter = QtWidgets.QLabel()
        self.lbl_shutter.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(self.lbl_shutter, 1, 0, 1, 3)
        self.btn_open = button("Open", self.open_shutter)
        self.btn_close = button("Close", self.close_shutter)
        shutter_row = QtWidgets.QHBoxLayout()
        shutter_row.addWidget(self.btn_open)
        shutter_row.addWidget(self.btn_close)
        grid.addLayout(shutter_row, 2, 0, 1, 3)
        col.addWidget(manual)
        col.addStretch(1)
        self.btn_generate = action_button("GENERATE PHASE MASKS",
                                          lambda: self.driver.stop() if self.driver.generation else self.generate())
        col.addWidget(self.btn_generate)
        self._show_wavefront_folder()
        self._show_shutter()
        self.wavefront_changed()
        return col

    @staticmethod
    def _folder_row(box: QtWidgets.QVBoxLayout, label: str, *buttons) -> QtWidgets.QLineEdit:
        """Read-only path of a folder, followed by its buttons."""
        box.addWidget(QtWidgets.QLabel(label))
        row = QtWidgets.QHBoxLayout()
        path = QtWidgets.QLineEdit()
        path.setReadOnly(True)
        path.setStyleSheet("color: #9A9A9A;")
        row.addWidget(path, stretch=1)
        for btn in buttons:
            row.addWidget(btn)
        box.addLayout(row)
        return path

    def _show_wavefront_folder(self):
        """The install folder of the Wavefront driven, and its reinstall help (when it has one)."""
        self.edit_wfd_root.set_folder(getattr(self.config, self.wf.ROOT_KEY))
        self.edit_wfd_root.setToolTip(self.wf.ROOT_TIP)
        self.btn_reinstall_help.setVisible(self.wf.reinstall_html() is not None)

    def _show_mask_folder(self):
        masks = "" if self.mask_dir is None else str(self.mask_dir)
        self.lbl_output_dir.setText(masks)              # cursor at the end: the sub-folder name stays visible
        self.lbl_output_dir.setToolTip(masks)
        for btn in (self.btn_open_masks, self.btn_sweep_masks):
            btn.setEnabled(self.mask_dir is not None)

    def choose_mask_folder(self):
        """The folder of this experiment, asked by the first Generate of a session or by … (the dialog opens on the
        experiment drive): its Phasemasks folder, made if needed, holds this session's masks."""
        if self.driver.busy:
            self.log(f"not now: {self._busy_reason()}", "warn")
            return
        start = str(self.mask_dir.parent) if self.mask_dir else self.config.experiment_drive
        chosen = QtWidgets.QFileDialog.getExistingDirectory(
            self, f"Folder of this experiment (its {holo.SESSION_FOLDER} folder will hold the phase masks)", start)
        if chosen:
            self.set_mask_folder(chosen)
        elif self.mask_dir is None:
            self.log("no phase mask folder chosen: nothing generated (Load and the mask broom wait for one too)",
                     "warn")

    def set_mask_folder(self, chosen):
        chosen = Path(chosen)
        folder = chosen if chosen.name.lower() == holo.SESSION_FOLDER.lower() else chosen / holo.SESSION_FOLDER
        try:
            folder.mkdir(exist_ok=True)
        except OSError as e:
            self.log(f"cannot make {folder}: {e}", "error")
            return
        self.mask_dir = folder
        masks = holo.available_masks(folder)
        self.log(f"phase masks of this session: {folder}" + (f" (already {plural(len(masks), 'mask')} there)" if masks
                                                             else ""))
        self._show_mask_folder()
        self._watch_folders()
        self.refresh_masks()

    def show_help(self):
        self._show_page("Oriole help", main_html(self.wf), (620, 640))

    def show_reinstall_help(self):
        page = self.wf.reinstall_html()
        if page:
            self._show_page(f"Installing {self.wf.NAME} again", page, (620, 520))

    def _show_page(self, title: str, page: str, size: tuple[int, int]):
        """A help page in a window of its own (kept open beside the main one); its links open in Windows."""
        dialog = self.dialogs.get(title)
        if dialog is None:
            dialog = self.dialogs[title] = QtWidgets.QDialog(self)
            dialog.setWindowTitle(title)
            dialog.resize(*size)
            layout = QtWidgets.QVBoxLayout(dialog)
            text = QtWidgets.QTextBrowser()
            text.setOpenExternalLinks(True)
            text.setStyleSheet(f"background: {PANEL_BG}; color: {TEXT}; border: none; font: 10pt 'Segoe UI';")
            layout.addWidget(text)
            layout.addWidget(button("Close", dialog.close))
        dialog.findChild(QtWidgets.QTextBrowser).setHtml(page)
        dialog.show()
        dialog.raise_()

    def log(self, text: str, level: str = "info"):
        """A line in the log, and in the journal (what happened, read again after a problem on the rig)."""
        now = _dt.datetime.now()
        big = "; font-size: 14pt; font-weight: bold" if level == "alarm" else ""
        self.log_view.appendHtml(f'<span style="color:{LOG_COLOURS[level]}{big}">'
                                 f'{now:%H:%M:%S}  {html.escape(text)}</span>')
        journal.write(now, level, text)

    def internal_error(self, kind, value, tb):
        """An exception no slot caught (sys.excepthook): logged, its traceback in journal.ERRORS_PATH, Oriole goes on
        (PyQt would abort it)."""
        journal.write_error(kind, value, tb)
        self.log(f"internal error ({kind.__name__}: {value}), details in {journal.ERRORS_PATH}; Oriole goes on",
                 "error")

    def _choose(self, title: str, text: str, choices: dict[str, str]) -> str | None:
        """A warning with a button per choice ({key: label}) and Cancel, the default: the key clicked, or None."""
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Icon.Warning, title, text, parent=self)
        buttons = {box.addButton(label, QtWidgets.QMessageBox.ButtonRole.AcceptRole): key
                   for key, label in choices.items()}
        box.setDefaultButton(box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel))
        box.exec()
        return buttons.get(box.clickedButton())

    def save_config(self):
        self.config.save(self.config_path)

    # ------------------------------------------------------------------ image + spots
    def load_image_dialog(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Microscope image", self.config.last_dir or str(Path.home()),
            "Images (*.tif *.tiff *.png *.jpg *.jpeg *.bmp);;All files (*)")
        if not path:
            return
        try:
            image = load_gray(path)
        except Exception as e:  # noqa: BLE001
            self.log(f"cannot load {path}: {e}", "error")
            return
        self.config.last_dir = str(Path(path).parent)
        self.btn_live.setChecked(False)                 # its next frame would cover the file at once
        self.frames_wanted = False                      # nor a frame still on its way: Snap, Update or Live again
        self.set_image(image, path)

    def set_image(self, image: np.ndarray, source: str = "", announce: bool = True, look: camera.Look | None = None,
                  binning: str | None = None):
        """Show a camera image (a file, or from Micro-Manager, shown as its window shows it: ``look``; ``binning``:
        its camera binning as Micro-Manager says it). ``announce``: log it and check its size (live frames do so only
        when their size changes)."""
        image = np.asarray(image, dtype=np.float32)
        resized = self.image is None or image.shape != self.image.shape
        self.image, self.image_source = image, source
        self._set_binning(image.shape, binning)
        self.view.set_image(image, fit=resized, look=look)
        if resized:
            self.redraw_field()
            self.redraw_spots()
        if not (announce or resized):
            return
        h, w = image.shape
        self.log(f"image {Path(source).name or 'set'}: {w} x {h} px")
        if (w, h) == EPI_SIZE:
            self.lbl_image_warning.hide()
            return
        ew, eh = EPI_SIZE
        b = visual.binning_of(image.shape)              # the whole camera, binned otherwise
        if b is not None:
            self.lbl_image_warning.setText(f"BINNING {b}x{b}\nholo needs 2x2")
            self.lbl_image_warning.show()
            self.log(f"camera binning {b}x{b} ({w} x {h} px): the visual side follows it (DMD spots, Calibrate from "
                     f"dots), but the holo calibration is made for {ew} x {eh} images (2x2), so holo spots and "
                     f"everything generated from this image would be wrong. Bin it 2x2 in Micro-Manager for holo.",
                     "warn")
            return
        self.lbl_image_warning.setText(f"WRONG IMAGE SIZE\n{w} × {h} px")
        self.lbl_image_warning.show()
        self.log(f"WRONG IMAGE SIZE: {w} x {h} px instead of {ew} x {eh}. It is not the whole camera ({2 * ew} x "
                 f"{2 * eh} px unbinned, {ew} x {eh} binned 2x2): a region of interest, or a turned image? Take the "
                 f"whole camera binned 2x2 and load it again: both calibrations are made for whole camera images, so "
                 f"spot positions, sizes and everything extracted or generated from this image would be wrong.",
                 "error")

    def _set_binning(self, shape, reported: str | None):
        """The camera binning of the image: from its size, else as Micro-Manager says it (``reported``); shown in the
        visual Settings, not set there."""
        self.binning = visual.binning_of(shape, reported)
        said = visual.binning_of((0, 0), reported)     # Micro-Manager's alone (no whole camera image is 0 x 0)
        if self.binning is None:
            self.lbl_binning.setText("unknown: taken as 2x2")
        else:
            how = "Micro-Manager" if said == self.binning else "image size"
            self.lbl_binning.setText(f"{self.binning}x{self.binning} ({how})")

    def visual_cal(self):
        """The visual calibration for the image shown: the one kept (for 2x2 images) scaled to its camera binning."""
        return visual.at_binning(self.config.visual, self.binning or visual.REFERENCE_BINNING)

    def snap(self):
        self._still_image(self.feed.snap)

    def update_from_micro_manager(self):
        self._still_image(self.feed.show)

    def _still_image(self, request):
        """Snap or Update: a still image, so Oriole's Live goes off first (as Micro-Manager's Snap stops its live);
        asked while Micro-Manager is busy, it comes right after."""
        self.frames_wanted = True
        self.btn_live.setChecked(False)
        request()

    def _on_live(self, on: bool):
        if on:
            self.frames_wanted = True
        self.feed.set_live(on)
        self.log("Micro-Manager live: on" if on else "Micro-Manager live: off")
        if not on:                                      # Live off, Snap, Update, Reset, the camera lost
            self.driver.stop_calibration("Live switched off")

    def _on_frame(self, image, kind: str, exposed_after: float = 0.0):
        if not self.frames_wanted:                      # still on its way when Reset was pressed
            return
        source = {"snap": "Micro-Manager snap", "shown": "Micro-Manager's image"}.get(kind, "Micro-Manager live")
        self.set_image(image, source, announce=source != self.image_source or kind != "live", look=self.mm_look,
                       binning=self.feed.binning)
        if kind == "live":
            self.driver.frame(image, exposed_after)     # counted by a calibration running

    def _on_look(self, look: camera.Look):
        """Micro-Manager's window shows its images otherwise (contrast, gamma): its image here too."""
        self.mm_look = look
        if self.image is not None and self.image_source.startswith("Micro-Manager"):
            self.view.set_image(self.image, fit=False, look=look)

    def _on_camera_ended(self, message: str, level: str):
        self.log(message, level)
        self.btn_live.setChecked(False)

    def reset_image(self):
        """Back to how Oriole opens: no image (the camera target), no spot, no Undo, no SLM ring, Live off."""
        self.btn_live.setChecked(False)
        self.frames_wanted = False
        self.image, self.image_source, self.binning = None, "", None
        self.lbl_binning.setText("no image")
        self.spots, self.undo_stack, self.dragging, self.slm_spot = [], [], None, None
        self.view.show_placeholder()
        self.view.unsetCursor()
        self.redraw_field()
        self.redraw_spots()
        self.lbl_image_warning.hide()
        self.lbl_mouse.setText(" ")
        self.log("reset: no image, no spot")

    def _on_click(self, x: float, y: float, right: bool):
        if self.image is None:
            self.log("load an image first", "warn")
            return
        h, w = self.image.shape
        k = self._spot_at(x, y) if right else None
        if k is not None:
            self._edit_spots([p for i, p in enumerate(self.spots) if i != k])
        elif not right and 0 <= x < w and 0 <= y < h:
            self._edit_spots(self.spots + [(x, y)])

    def _hide_slm_ring(self):
        """A left click inside the SLM ring hides it, here only (the SLM keeps its mask): the next click there adds a
        spot."""
        if self.slm_spot is None:
            return
        self.slm_spot = None
        self.redraw_spots()
        self.log("SLM ring hidden: the SLM still holds its mask")

    def _spot_at(self, x: float, y: float) -> int | None:
        """Index of the spot under (x, y), if any."""
        if not self.spots:
            return None
        d = np.hypot(*(np.asarray(self.spots) - [x, y]).T)
        k = int(d.argmin())
        return k if d[k] <= max(self.diameter_px() / 2, 5) else None

    def _on_drag(self, x: float, y: float, phase: int):
        """Drag a spot with the left button; dragging elsewhere does nothing (the view is fixed)."""
        if self.image is None:
            return
        if phase == 0:
            self.dragging = self._spot_at(x, y)
            if self.dragging is not None:
                self._push_undo()
            return
        if self.dragging is None:
            return
        h, w = self.image.shape
        self.spots[self.dragging] = (min(max(x, 0.0), w - 1e-3), min(max(y, 0.0), h - 1e-3))
        self.redraw_spots()
        if phase == 2:
            self.dragging = None

    def _push_undo(self):
        self.undo_stack.append(list(self.spots))
        del self.undo_stack[:-50]

    def _edit_spots(self, spots):
        """New spots, the old ones kept for Undo."""
        self._push_undo()
        self.spots = spots
        self.redraw_spots()

    def undo(self):
        if self.undo_stack:
            self.spots = self.undo_stack.pop()
            self.redraw_spots()

    def clear(self):
        if self.spots:
            self._edit_spots([])

    def diameter_px(self, diameter_um: float | None = None) -> float:
        k = visual.REFERENCE_OBJECTIVE / self.config.objective     # µm of this objective per 40x µm (holo's)
        px_um = (self.config.visual.px_um / k + self.config.holo.px_um) / 2 * k     # for 2x2 images
        px_um *= (self.binning or visual.REFERENCE_BINNING) / visual.REFERENCE_BINNING
        return (self.spin_diam.value() if diameter_um is None else diameter_um) / max(px_um, 1e-6)

    def redraw_spots(self):
        self.view.set_spots(self.spots, self.diameter_px())
        s = self.slm_spot
        self.view.set_slm_spot(None if s is None else (s["x_px"], s["y_px"]),
                               0.0 if s is None else self.diameter_px(s["diameter_um"]))
        self.lbl_count.setText(f"{plural(len(self.spots), 'spot')}  ")

    def redraw_field(self):
        """Wavefront's field on the image, through the holo calibration: its square in red, the image outside it
        hatched red (no-go zone), its 20 % efficiency circle in orange dashes, its 90 % one in yellow, its centre
        cross in light grey."""
        if self.image is None or not self.config.show_slm_field:
            self.view.set_field(None)
            return
        cal, shape = self.config.holo, self.image.shape
        self.view.set_field([(kind, cal.from_um(pts, shape)) for kind, pts in holo.field_outline()])

    def _on_mouse(self, x: float, y: float):
        if self.image is None:
            return
        over_spot = self.dragging is not None or self._spot_at(x, y) is not None
        self.view.setCursor(QtCore.Qt.CursorShape.OpenHandCursor if over_spot else QtCore.Qt.CursorShape.CrossCursor)
        vx, vy = self.visual_cal().to_um([(x, y)], self.image.shape)[0]
        hx, hy = self.config.holo.to_um([(x, y)], self.image.shape)[0]
        self.lbl_mouse.setText(f"x {x:.0f}  y {y:.0f} px    |    visual {vx:.1f}, {vy:.1f} µm    |    "
                               f"holo {hx:.1f}, {hy:.1f} µm")

    def _have_spots(self) -> bool:
        if self.image is None or not self.spots:
            self.log("load an image and click at least one spot first", "warn")
            return False
        return True

    # ------------------------------------------------------------------ visual
    def extract(self):
        if not self._have_spots():
            return
        directory = QtWidgets.QFileDialog.getExistingDirectory(self, "Folder for the spot bin",
                                                               self.config.last_dir or str(Path.home()))
        if not directory:
            return
        cal = self.visual_cal()
        try:
            path = visual.write_spot_bin(directory, self.spots, self.image.shape, self.spin_diam.value(),
                                         cal, self.config, binning=self.binning)
        except Exception as e:  # noqa: BLE001
            self.log(f"extract failed: {e}", "error")
            return
        self.config.last_dir = directory
        self.last_spot_bin = path
        self.save_config()
        dot_px = self.spin_diam.value() / self.config.pixel_size_um
        self.log(f"wrote {path} (1 frame: the {plural(len(self.spots), 'spot')} bright, {dot_px:.0f} DMD px wide "
                 f"({self.spin_diam.value():g} µm), the rest dark)")
        if dot_px < visual.MIN_DOT_PX:
            self.log(f"dots of {dot_px:.0f} DMD px are hard to see on the camera: Spot Ø "
                     f"{visual.MIN_DOT_PX * self.config.pixel_size_um:g} µm or more to calibrate", "warn")
        h, w = self.config.dmd_shape
        centres = visual.dmd_px(cal.to_um(self.spots, self.image.shape), self.config)
        outside = [k + 1 for k, (cx, cy) in enumerate(centres) if not (0 <= cx < w and 0 <= cy < h)]
        if outside:
            self.log(f"spots outside the DMD frame: {', '.join(map(str, outside))}", "warn")

    def calibrate_visual(self):
        """The DMD pixel size and visual calibration from the image of a spot bin on the DMD: its dots found on the
        image (the brightest), compared with where they were asked."""
        if self.image is None:
            self.log("snap the image of the spot bin on the DMD first", "warn")
            return
        spot_bin = self.last_spot_bin
        if spot_bin is None or not spot_bin.exists():
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Spot bin on the DMD",
                                                            self.config.last_dir or str(Path.home()),
                                                            "Bin files (*.bin)")
            if not path:
                return
            spot_bin = Path(path)
        kept: Path | None = Path(self.config_path).parent / "visual_calibration_last.tif"   # to look at it after
        try:
            kept.parent.mkdir(parents=True, exist_ok=True)
            tifffile.imwrite(kept, self.image.astype(np.float32))
        except OSError:
            kept = None
        b = self.binning or visual.REFERENCE_BINNING
        try:
            dots, asked = visual.bin_dots(spot_bin, self.config, b)
            fit = visual.calibrate_from_dots(self.image, dots, self.config, cal=self.visual_cal())
        except ValueError as e:
            self.log(f"visual calibration not done: {e}" + (f" (the image is kept in {kept})" if kept else ""),
                     "error")
            return
        new = visual.at_binning(fit.cal, b, back=True)         # kept for 2x2 images, as the box shows it
        was, was_px = self.config.visual, self.config.pixel_size_um
        pairs = "; ".join(f"dot {d + 1} asked at ({asked[d][0]:.0f}, {asked[d][1]:.0f}), seen at ({x:.0f}, {y:.0f}) "
                          f"px, {m:.1f} DMD px off after" for (x, y), d, m in zip(fit.seen_px, fit.dots, fit.miss_px))
        problems = fit.problems()
        warn = "".join(f"\n\n{p[0].upper()}{p[1:]}." for p in problems)
        found = f"pixel size {fit.pixel_size_um:.3f} µm ({self.config.objective}x), {autocal.describe(new)}"
        now = f"pixel size {was_px:.3f} µm ({self.config.objective}x), {autocal.describe(was)}"
        lines = pairs.replace("; ", "\n")
        if b != visual.REFERENCE_BINNING:
            lines = f"Image binned {b}x{b}: the stretches are kept for 2x2 images, as the box shows them.\n\n{lines}"
        if self._choose("Visual calibration from the dots", f"Found: {found}\nNow: {now}\n\n{lines}{warn}",
                        {"apply": "Apply it", "keep": "Keep the old one"}) != "apply":
            self.log("visual calibration kept as it was", "warn")
            return
        self.spin_dmd_px.setValue(fit.pixel_size_um)
        self.visual_box.set_calibration(new)
        self.log(f"visual calibration set from {spot_bin.name}: {found} (was {now}); {pairs}. Bins extracted before "
                 f"put their spots where the old one said: extract them again" + "".join(f"; {p}" for p in problems),
                 "warn" if problems else "info")

    def merge(self):
        start = self.config.linked_bin or self.config.last_dir or str(Path.home())
        linked, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Linked bin (frames kept first)", start,
                                                          "Bin files (*.bin)")
        if not linked:
            return
        spot_bin = self.last_spot_bin
        if spot_bin is None or not spot_bin.exists():
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Spot bin", self.config.last_dir or start,
                                                            "Bin files (*.bin)")
            if not path:
                return
            spot_bin = Path(path)
        linked = Path(linked)
        default = linked.with_name(f"{linked.stem}_{spot_bin.stem}.bin")
        out, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Merged bin", str(default), "Bin files (*.bin)")
        if not out:
            return
        try:
            m = visual.merge_bin(linked, spot_bin, out)
        except Exception as e:  # noqa: BLE001
            self.log(f"merge failed: {e}", "error")
            return
        self.config.linked_bin = str(linked)
        self.save_config()
        frames = m["spot_bin_frames"]
        where = f"frame {frames[0]}" if len(frames) == 1 else f"frames {frames[0]}-{frames[-1]}"
        self.log(f"wrote {out}: {m['n_linked_frames']} linked + {plural(len(frames), 'spot frame')}, "
                 f"the spots at {where} (in .indices.json)")


    # ------------------------------------------------------------------ holo: Wavefront (the driver's View)
    def wavefront_changed(self):
        """Wavefront's state, under its folder, and its Start / Check button."""
        text, tone = self.driver.status()
        self.lbl_wavefront.setText(text)
        self.lbl_wavefront.setStyleSheet(f"color: {TONES[tone]}; font-weight: bold;")
        stopped = self.driver.folder is None
        self.btn_wavefront.setText("Start" if stopped else "Check")
        self.btn_wavefront.setEnabled(self.wf.supported and self.driver.switching is None
                                      and not (self.driver.started and stopped))
        self.btn_wavefront.setToolTip(f"start {self.wf.NAME} from the Wavefront folder" if stopped
                                      else f"ping {self.wf.NAME}: does it run Oriole's scripts? (if not, its "
                                           f"{self.wf.SERVER} ticked again)")

    def masks_changed(self):
        self.refresh_masks()

    def slm_changed(self, spot: dict | None):
        self.slm_spot = spot
        self.redraw_spots()

    def poll_soon(self):
        if not self.timer.isActive():
            self.timer.start()

    def poll(self):
        """Every 100 ms while the driver has something to do: its poll; the cleanup's seconds counted down."""
        self.driver.poll()
        if self.driver.cleanup is not None:
            self._show_generate()
        if not self.driver.active:
            self.timer.stop()

    def start_or_check_wavefront(self):
        if self.driver.folder is None:
            self.driver.start()
        else:
            self.driver.check()

    # ------------------------------------------------------------------ holo: folders
    def sweep_mask_folder(self):
        if self.driver.switching is not None or self.driver.calibrating is not None:
            self.log(f"not now: {self._busy_reason()}", "warn")
            return
        if self.driver.busy:
            self.log("not now: Wavefront is saving masks in that folder", "warn")
            return
        if self.mask_dir is None:
            self.log("no phase mask folder yet: … chooses it", "warn")
            return
        folder = self.mask_dir
        try:
            holo.sweep_rule(folder)
        except holo.UnsafeSweep as e:
            self.log(f"refused to sweep: {e}; nothing deleted", "error")
            return
        files = holo.oriole_files(folder)
        if not files:
            self.log("🧹 phase mask folder already clean")
            return
        if self._choose("Sweep the phase mask folder",
                        f"Delete the {len(files)} files ({len(holo.available_masks(folder))} masks, dated "
                        f"{holo.file_dates(files)}) in\n{folder}?", {"delete": "Delete them"}) is None:
            return
        done = holo.sweep_logged(self.log, folder)
        if done is None:
            return
        self.log(f"🧹 phase mask folder swept clean ({plural(len(done.swept), 'file')})")
        if done.left:
            self.log(f"cannot empty {folder}: {names(done.left)} left (in use?)", "error")
        self.refresh_masks()

    def open_mask_folder(self):
        folder = self.mask_dir
        if folder is None:
            self.log("no phase mask folder yet: … chooses it", "warn")
            return
        if not folder.is_dir():
            self.log(f"folder not found: {folder}", "warn")
            return
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(folder)))

    def _watch_folders(self):
        if self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        for folder in (self.wf.output_dir, self.mask_dir):
            if folder is not None and Path(folder).is_dir():
                self.watcher.addPath(str(folder))

    def refresh_masks(self):
        """Mask numbers found in the session's phase mask folder, and the buttons."""
        current = self.combo_mask.currentText()
        self.combo_mask.clear()
        if self.mask_dir is not None:
            self.combo_mask.addItems([str(n) for n in holo.available_masks(self.mask_dir)])
        self.combo_mask.setCurrentText(current)         # kept when still there
        self._show_generate()

    def _show_generate(self):
        """Load, Calibrate (its STOP while it runs), and the Generate button: STOP while generating, locked while
        cleaning up after an abort (the seconds counted down), storing the masks or calibrating, yellow while
        Wavefront's or the session's phase mask folder holds masks."""
        d = self.driver
        calibrating = d.calibrating is not None
        self.btn_load_mask.setEnabled(self.combo_mask.count() > 0 and not d.busy)
        self.btn_generate.setEnabled(d.cleanup is None and d.storing is None and d.switching is None
                                     and not calibrating)
        self.btn_calibrate.setEnabled(calibrating or not d.busy)
        if calibrating:
            text, style, tip = "■ STOP CALIBRATION", STOP_STYLE, "stop the calibration: the holo calibration unchanged"
        else:
            text, style, tip = "Calibrate with the camera", "", (
                f"Show the spots one at a time on the SLM (computed, nothing saved), find each on Micro-Manager's live "
                f"and type in the holo calibration closest to them all: {autocal.MIN_SPOTS} spots at least, spread "
                f"over the SLM field (its corners and centre). The shutter is opened and Live switched on meanwhile.")
        self.btn_calibrate.setText(text)
        if self.btn_calibrate.styleSheet() != style:
            self.btn_calibrate.setStyleSheet(style)
        self.btn_calibrate.setToolTip(tip)
        if d.cleanup is not None:
            left = d.cleanup_left()
            state = (f"CLEANING UP IN {math.ceil(left)} s" if left > 0 else "CLEANING UP…", STOP_STYLE,
                     "waiting for Wavefront to finish before sweeping")
        elif d.storing is not None:
            state = ("SAVING THE MASKS…", STOP_STYLE, "moving them into the phase mask folder of this session")
        elif d.generation is not None:
            state = ("■ STOP", STOP_STYLE, "stop the generation (Wavefront's phase mask folder is emptied after it)")
        elif any(holo.oriole_files(folder) for folder in (self.wf.output_dir, self.mask_dir) if folder is not None):
            state = ("GENERATE PHASE MASKS", BLOCKED_STYLE, "a phase mask folder holds masks: Generate asks to sweep it")
        elif self.mask_dir is None:                     # green: the folder of the experiment is asked on the press
            state = ("GENERATE PHASE MASKS", ACTION_STYLE, "asks first for the folder of this experiment: its "
                                                           f"{holo.SESSION_FOLDER} folder will hold the masks")
        else:
            state = ("GENERATE PHASE MASKS", ACTION_STYLE, "")
        text, style, tip = state
        self.btn_generate.setText(text)
        if self.btn_generate.styleSheet() != style:
            self.btn_generate.setStyleSheet(style)
        self.btn_generate.setToolTip(tip)

    # ------------------------------------------------------------------ holo: generate
    def generate(self):
        """The checks and questions before a generation (Wavefront, the folders, the field), then the driver's."""
        d = self.driver
        if d.switching is not None or d.calibrating is not None:
            self.log(f"not now: {self._busy_reason()}", "warn")
            return
        if d.busy:
            self.log("Wavefront is still computing the previous masks", "warn")
            return
        if not self._have_spots() or d.problem(saving=True) or not d.free():
            return
        if self.mask_dir is None:
            self.choose_mask_folder()
            if self.mask_dir is None:
                return
        out_dir, mask_dir = self.wf.session_output(self.mask_dir), self.mask_dir
        if not out_dir.is_dir():
            self.log(f"Wavefront's phase mask folder not found: {out_dir}", "error")
            return
        try:                                            # swept before and after: refused now rather than then
            for folder in (out_dir, mask_dir):
                holo.sweep_rule(folder)
        except holo.UnsafeSweep as e:
            self.log(f"not generating: {e}", "error")
            return
        fits = self._field_fits()                       # asked before anything is swept: Cancel deletes nothing
        if fits is None or not self._sweep_before_generating(out_dir, mask_dir):
            return
        cal = self.config.holo
        self.slm_spot = None                            # Wavefront computes on the SLM: no longer the loaded mask
        self.redraw_spots()
        d.generate(list(self.spots), cal.to_um(self.spots, self.image.shape), self.spin_diam.value(), cal, fits,
                   out_dir, mask_dir)

    def _sweep_before_generating(self, out_dir: Path, mask_dir: Path) -> bool:
        """Wavefront's phase mask folder and the session's must hold no mask: a warning says what is left and sweeps
        it if you say so."""
        left = []
        folders = {mask_dir: "phase mask folder of this session"}       # Wavefront's own first, when it has one
        folders = {out_dir: "Wavefront's phase mask folder", **folders} if out_dir != mask_dir else folders
        for folder, what in folders.items():
            found = holo.oriole_files(folder)
            if found:
                left.append(f"{what}: {plural(len(found), 'file')} "
                            f"({plural(len(holo.available_masks(folder)), 'mask')}), dated {holo.file_dates(found)}")
        if not left:
            return True
        self.log(f"phase mask folders not empty: {'; '.join(left)}", "warn")
        if self._choose("Phase mask folders not empty",
                        "These phase mask folders are not empty:\n\n" + "\n".join(f"• {line}" for line in left) +
                        "\n\nSweep them and generate?", {"sweep": "Sweep and generate"}) is None:
            self.log("not generating: the phase mask folders must be empty", "warn")
            return False
        done = holo.sweep_logged(self.log, *folders)
        if done is None:
            return False
        if done.left:                                   # in use, or written again at once: Wavefront still busy
            self.log(f"not generating: {names(done.left)} still in the phase mask folders after the sweep (in use, "
                     f"or Wavefront still saving?)", "error")
            return False
        self.log(f"🧹 phase mask folders swept ({plural(len(done.swept), 'file')})")
        return True

    def _field_fits(self) -> list[str] | None:
        """Where each spot falls in Wavefront's field (holo.field_fit). Spots (partly) outside: a warning lists them,
        to remove them, generate anyway (a big red line in the log) or cancel (None)."""
        d = self.spin_diam.value()
        spots_um = self.config.holo.to_um(self.spots, self.image.shape)
        fits = [holo.field_fit(x, y, d) for x, y in spots_um]
        outside = [k for k, fit in enumerate(fits) if fit != "in"]
        if not outside:
            return fits
        off = [f"spot {k + 1}{' partly' if fits[k] == 'partly' else ''} at ({spots_um[k][0]:.1f}, "
               f"{spots_um[k][1]:.1f}) µm" for k in outside]
        field = f"(Wavefront: ±{holo.FIELD_HALF_UM} µm)"
        choice = self._choose(
            "Spots outside the SLM field",
            f"Outside the SLM field {field}:\n\n" + "\n".join(f"• {s}" for s in off) +
            "\n\nTheir masks would hold no spot, or a cut one. A right click on a spot removes it; Remove spots "
            "removes them all (Undo brings them back) and generates the others.",
            {"remove": "Remove spots and generate", "anyway": "Generate anyway"})
        if choice is None:
            self.log(f"not generating: {', '.join(off)} outside the SLM field (a right click on a spot removes it)",
                     "warn")
            return None
        if choice == "anyway":
            self.log(f"⚠ OUTSIDE THE SLM FIELD {field}: {', '.join(off)}. Their masks hold no spot or a cut one; "
                     f"generating anyway", "alarm")
            return fits
        self._edit_spots([p for k, p in enumerate(self.spots) if k not in outside])
        self.log(f"removed {', '.join(f'spot {k + 1}' for k in outside)}: outside the SLM field (Undo brings them "
                 f"back)", "warn")
        if not self.spots:
            self.log("not generating: no spot left in the SLM field", "warn")
            return None
        return ["in"] * len(self.spots)

    # ------------------------------------------------------------------ holo: calibration with the camera
    def calibrate(self):
        """Calibrate, or STOP it: the spots in the SLM field shown one at a time on the SLM (computed, nothing saved),
        each found on Micro-Manager's live, the holo calibration closest to them all typed in (driver.calibrate,
        autocal, calibrated); the shutter opened and Live switched on meanwhile, both put back after."""
        d = self.driver
        if d.calibrating is not None:
            d.stop_calibration("STOP pressed")
            return
        if d.busy:
            self.log(f"not now: {self._busy_reason()}", "warn")
            return
        if not self._have_spots():
            return
        cal, diameter = self.config.holo, self.spin_diam.value()
        spots_um = cal.to_um(self.spots, self.image.shape)
        inside = [k for k, (x, y) in enumerate(spots_um) if holo.field_fit(x, y, diameter) == "in"]
        if len(inside) < len(self.spots):
            out = [f"spot {k + 1}" for k in range(len(self.spots)) if k not in inside]
            self.log(f"left out of the calibration, (partly) outside the SLM field: {', '.join(out)}", "warn")
        problem = autocal.geometry_problem(spots_um[inside])
        if problem:
            self.log(f"not calibrating: {problem}", "warn")
            return
        if not d.calibrate([self.spots[k] for k in inside], spots_um[inside], diameter, cal, [k + 1 for k in inside]):
            return
        self.calibration_put_back = (not self.shutter.is_open, not self.btn_live.isChecked())
        if not self.shutter.is_open:
            self.open_shutter()
            if not self.shutter.is_open:
                d.stop_calibration("the shutter did not open")
                return
        if not self.btn_live.isChecked():
            self.btn_live.setChecked(True)

    def calibrated(self, result: autocal.Result | None):
        """A calibration ended (the driver's View): the shutter and Live put back as they were; what it found typed in
        the holo Calibration box, at once when it is close to every spot (autocal.Result.ask), else if you say so."""
        close, live_off = self.calibration_put_back
        self.calibration_put_back = (False, False)
        if live_off and self.btn_live.isChecked():
            self.btn_live.setChecked(False)
        if close and self.shutter.is_open:
            self.close_shutter()
        if result is None:
            return
        was = self.config.holo
        why = result.ask()
        if why is not None and self._choose(
                "Calibration found, not for every spot",
                f"{why[0].upper()}{why[1:]}.\n\nFound: {autocal.describe(result.cal)}\nNow: {autocal.describe(was)}",
                {"apply": "Apply it anyway", "keep": "Keep the old one"}) != "apply":
            self.log(f"holo calibration kept as it was ({why})", "warn")
            return
        self.holo_box.set_calibration(result.cal)
        self.log(f"holo calibration set: {autocal.describe(result.cal)} (was {autocal.describe(was)}); the masks made "
                 f"before put their spots where the old one said: generate them again")

    # ------------------------------------------------------------------ holo: manual
    def load_selected_mask(self):
        if self.mask_dir is None or not self.combo_mask.currentText():
            self.log(f"no {holo.PREFIX}<n> mask in the phase mask folder of this session", "warn")
            return
        if self.driver.busy:
            self.log(f"not now: {self._busy_reason()}", "warn")
            return
        n = int(self.combo_mask.currentText())
        name = holo.mask_name(n)
        png = holo.mask_png(self.mask_dir, name)
        if not png.is_file():                           # deleted since the list was made
            self.log(f"{name} not loaded: {png} not found", "error")
            self.refresh_masks()
            return
        self.driver.load(png, name, n, self.mask_dir)

    def open_shutter(self):
        try:
            self.shutter.open()
            self.log(f"shutter OPEN ({self.shutter.channel})", "warn")
        except ShutterError as e:
            self.log(str(e), "error")
        self._show_shutter()

    def close_shutter(self):
        try:
            self.shutter.close()
            self.log("shutter closed")
        except ShutterError as e:
            self.log(str(e), "error")
        self._apply_shutter_output()
        self._show_shutter()

    def _apply_shutter_output(self):
        """The shutter output of the settings; an open shutter keeps its own until closed."""
        if not self.shutter.is_open:
            self.shutter = Shutter(self.config.nidaq_device, self.config.shutter_ao)

    def _show_shutter(self):
        if self.shutter.is_open:
            self.lbl_shutter.setText("Shutter OPEN")
            self.lbl_shutter.setStyleSheet("background: #FF4400; color: white; font-weight: bold; padding: 4px;")
        else:
            self.lbl_shutter.setText("Shutter closed")
            self.lbl_shutter.setStyleSheet(f"background: {BTN}; color: {TEXT}; padding: 4px;")

    # ------------------------------------------------------------------ settings / exit
    def _on_dmd(self, *_):
        self.config.dmd_height, self.config.dmd_width = self.spin_rows.value(), self.spin_cols.value()
        self.config.pixel_size_um = self.spin_dmd_px.value()
        self.save_config()

    def _keep_other_objectives(self):
        """Every other objective's visual calibration and DMD pixel size kept as they are now; one never used: the
        ones in use, in its µm. Calibrating with one objective then leaves the others' alone."""
        kept = self.config.other_objectives
        for o in visual.OBJECTIVES:
            if o != int(self.config.objective) and not isinstance(kept.get(str(o)), dict):
                cal, pixel = visual.for_objective(self.config.visual, self.config.pixel_size_um,
                                                  int(self.config.objective), o)
                kept[str(o)] = {"visual_cal": cal.to_dict(), "pixel_size_um": round(pixel, 3)}

    def _on_objective(self, *_):
        """Another objective: its own visual calibration and DMD pixel size (as left), its DMD axes (visual.DMD_AXES);
        Spot Ø kept, so the dots of the next bins are that size with this objective."""
        old, new = int(self.config.objective), int(self.combo_objective.currentData())
        if new == old:
            return
        self._keep_other_objectives()
        kept = self.config.other_objectives
        mine = kept.pop(str(new), None)
        kept[str(old)] = {"visual_cal": self.config.visual.to_dict(), "pixel_size_um": self.config.pixel_size_um}
        try:
            cal, pixel = Calibration.from_dict(mine["visual_cal"], VISUAL_DEFAULT), float(mine["pixel_size_um"])
        except (AttributeError, KeyError, TypeError, ValueError):     # a settings file typed by hand
            cal, pixel = visual.for_objective(self.config.visual, self.config.pixel_size_um, old, new)
        self.config.objective = new
        self.spin_dmd_px.setValue(pixel)
        self.visual_box.set_calibration(cal)            # saves the settings
        holo_too = new == visual.REFERENCE_OBJECTIVE
        self.log(f"objective {new}x (was {old}x): its own visual calibration and DMD pixel size ({pixel:.3f} µm), the "
                 f"{old}x's kept; the DMD axes as the {new}x lays them. Spot Ø {self.spin_diam.value():g} µm is now "
                 f"{self.spin_diam.value() / pixel:.0f} DMD px" +
                 ("" if holo_too else f". The holo side stays for the {visual.REFERENCE_OBJECTIVE}x"),
                 "info" if holo_too else "warn")

    def _on_diameter(self, value: float):
        self.config.spot_diameter_um = value
        self.save_config()
        self.redraw_spots()

    def _on_calibration(self):
        self.config.visual_cal = self.visual_box.calibration().to_dict()
        self.config.holo_cal = self.holo_box.calibration().to_dict()
        self.save_config()
        self.redraw_spots()
        self.redraw_field()

    def _on_slm_field(self, show: bool):
        self.config.show_slm_field = show
        self.save_config()
        self.redraw_field()

    def _on_start_wavefront(self, on: bool):
        self.config.start_wavefront = on
        self.save_config()

    def _on_wavefront_root(self, root: str):
        if root == getattr(self.config, self.wf.ROOT_KEY):     # the field left without a change: nothing to check
            return
        setattr(self.config, self.wf.ROOT_KEY, root)
        self.save_config()
        self.wf.root = Path(root)
        folder = self.wf.output_dir or self.wf.root
        if not folder.is_dir():
            self.log(f"folder not found: {folder}", "warn")
        self._watch_folders()
        self.refresh_masks()
        self.driver.recheck()                           # its folders checked again

    def _on_shutter_output(self, *_):
        self.config.nidaq_device = self.edit_device.text().strip() or "Dev1"
        self.config.shutter_ao = self.spin_ao.value()
        self.save_config()
        if self.shutter.is_open:
            self.log("the new shutter output applies once the shutter is closed", "warn")
        self._apply_shutter_output()

    def closeEvent(self, ev):
        self.feed.live = False                          # its thread waited for at the end
        self.wf_timer.stop()
        self.driver.close()                             # a generation stopped, swept or stored now; a tick taken back
        if self.shutter.is_open:
            self.close_shutter()
        self.timer.stop()
        self.save_config()
        self.feed.close()                               # Micro-Manager's live off if Oriole had switched it on
        super().closeEvent(ev)


def run(config: Config | None = None, config_path=DEFAULT_CONFIG_PATH) -> int:
    QtCore.QLocale.setDefault(QtCore.QLocale.c())      # decimal point in every number box, as in DHparams.m
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    apply_dark_theme(app)
    win = MainWindow(config or Config.load(config_path), config_path)
    sys.excepthook = win.internal_error
    win.show()
    return app.exec()
