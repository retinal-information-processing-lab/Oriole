"""Wavefront V, probed on the rig before Oriole drives it (and again after an update of Wavefront V).

    conda run -n oriole --no-capture-output python tools/probe_wfdv.py [--root FOLDER] [--out FOLDER] [--keep-open]

Run with the rig free: Wavefront IV closed (the probe refuses otherwise), no experiment. The probe starts Wavefront V
(or uses the one running), talks to its TCP server, computes one test spot (shown on the SLM a moment), saves it in a
table ``oriole_probe`` of its profile database and exports it into ``--out``, then removes that table and closes
Wavefront V if it started it. Its profile database is copied into ``--out`` first. Nothing else is written.

What it reports (terminal, and ``report.json`` in ``--out``): its processes and window, the time to start, what its
server answers (raw bytes and decodings), its script objects, two clients at once, the profile commands, the exported
files (size, grey levels, the spot drawn) next to a Wavefront IV mask, and how it closes.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from oriole.wavefront import winproc  # noqa: E402
from oriole.wavefront.wf5.link import MAGIC, PORT_FILE, crc16, frame  # noqa: E402

DEFAULT_ROOT = Path(r"E:\WavefrontV\wfdV-260323-b407e2c")
DB = PORT_FILE.parent / "dataBases" / "0-0-0-profile.db"
IV_MASKS = [Path(r"E:\wfdIV_20261022\GeneratedPhasemasks"), Path(r"E:\wfdIV_20261022\GeneratedPhasemasks - Copy"),
            Path(r"E:\wfdIV_20241023\GeneratedPhasemasks")]       # a Wavefront IV mask to compare with (read only)
TABLE = "oriole_probe"
GLOBALS = ["mainSrv", "blobEditorSrv", "profileBufferSrv", "shapingAlgoLogic", "hardwareSrv", "extraSrv",
           "blueBoxSrv", "excitationFieldAnalyserSrv", "imageJLoaderSrv", "wfdVTcpServer", "tcpServer", "server",
           "WfdVSrv", "print", "console", "Qt"]
report: dict = {}


def say(*parts):
    print(*parts, flush=True)


def tasks() -> dict[int, str]:
    """{pid: image name} of the running processes (tasklist)."""
    out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True).stdout
    return {int(row[1]): row[0] for row in csv.reader(io.StringIO(out)) if len(row) > 1 and row[1].isdigit()}


# ----------------------------------------------------------------------------- answers
def decodings(buf: bytes) -> dict:
    """What the bytes Wavefront sent may say, under each framing it may use."""
    d: dict = {"bytes": len(buf), "hex": buf[:200].hex(" ")}
    if not buf:
        return d
    frames, b = [], buf                                             # its own framing: magic, length, data, CRC-16
    while len(b) >= 10 and struct.unpack(">I", b[:4])[0] == MAGIC:
        n = struct.unpack(">I", b[4:8])[0]
        if len(b) < 10 + n:
            break
        data = b[8:8 + n]
        frames.append({"text": data.decode("utf-8", "replace"), "crc ok": struct.unpack(">H", b[8 + n:10 + n])[0]
                       == crc16(data)})
        b = b[10 + n:]
    if frames:
        d["wfdV frames"], d["wfdV rest"] = frames, len(b)
    strings, b = [], buf                                            # QDataStream QString / QByteArray
    while len(b) >= 4:
        n = struct.unpack(">I", b[:4])[0]
        if n == 0xFFFFFFFF or len(b) < 4 + n:
            break
        strings.append({"utf16be": b[4:4 + n].decode("utf-16-be", "replace"),
                        "utf8": b[4:4 + n].decode("utf-8", "replace")})
        b = b[4 + n:]
    if strings and not b:
        d["length-prefixed"] = strings
    d["utf8"] = buf.decode("utf-8", "replace")[:400]
    return d


class Client:
    def __init__(self, port: int):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.sock.setblocking(False)

    def read(self, wait: float, quiet: float = 0.4) -> bytes:
        """What comes within ``wait`` s, done ``quiet`` s after the last bytes."""
        got, end, last = b"", time.time() + wait, None
        while time.time() < end and not (last and time.time() - last > quiet):
            try:
                data = self.sock.recv(65536)
                if not data:
                    got += b"<closed>"
                    break
                got, last = got + data, time.time()
            except BlockingIOError:
                time.sleep(0.02)
            except OSError as e:
                got += f"<{e}>".encode()
                break
        return got

    def ask(self, command: str, wait: float = 1.5) -> dict:
        self.read(0.05)                                             # nothing left from before
        self.sock.sendall(frame(command))
        t = time.time()
        got = self.read(wait)
        return {"command": command, "after_s": round(time.time() - t, 2), **decodings(got)}

    def close(self):
        self.sock.close()


def show(title: str, answer: dict):
    say(f"  {title}: {answer['bytes']} bytes" + (f"  utf8={answer['utf8']!r}" if answer["bytes"] else ""))
    for key in ("wfdV frames", "length-prefixed"):
        if key in answer:
            say(f"    {key}: {answer[key]}")


def answered(answer: dict) -> str | None:
    """The text of an answer, under the framing that reads it whole."""
    if answer.get("wfdV frames") and not answer.get("wfdV rest"):
        return "".join(f["text"] for f in answer["wfdV frames"])
    if answer.get("length-prefixed"):
        return "".join(s["utf16be"] for s in answer["length-prefixed"])
    return answer["utf8"] if answer["bytes"] else None


def db_tables() -> list[str]:
    try:
        con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
        try:
            return [r[0] for r in con.execute("select name from sqlite_master where type = 'table'")]
        finally:
            con.close()
    except sqlite3.Error as e:
        return [f"<{e}>"]


# ----------------------------------------------------------------------------- images
def image_facts(path: Path) -> dict:
    facts = {"file": path.name, "bytes": path.stat().st_size}
    try:
        import imageio.v2 as imageio
        import numpy as np
        img = np.asarray(imageio.imread(path))
        facts.update(shape=list(img.shape), dtype=str(img.dtype), min=float(img.min()), max=float(img.max()),
                     levels=int(len(np.unique(img))))
        grey = img if img.ndim == 2 else img[..., :3].mean(axis=-1)
        bright = grey > (grey.max() + grey.min()) / 2
        if 0 < bright.sum() < bright.size / 4:                     # a disc: where, in pixels from the centre (y up)
            ys, xs = np.nonzero(bright)
            h, w = grey.shape
            facts["disc"] = {"px": int(bright.sum()), "x_px": float(xs.mean() + 0.5 - w / 2),
                             "y_px_up": float(h / 2 - ys.mean() - 0.5)}
    except Exception as e:  # noqa: BLE001
        facts["error"] = str(e)
    return facts


# ----------------------------------------------------------------------------- the probe
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--out", type=Path, default=Path(tempfile.gettempdir()) / "oriole_probe_wfdv")
    ap.add_argument("--keep-open", action="store_true")
    args = ap.parse_args()
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    exports = out / "exports"
    shutil.rmtree(exports, ignore_errors=True)
    exports.mkdir()

    if winproc.running(["wfdIVCore.dll"]):
        sys.exit("Wavefront IV is running: close it first (one Wavefront at a time on the SLM)")
    if DB.exists():
        shutil.copy2(DB, out / f"{DB.name}.before-probe")
        say(f"profile database copied to {out / (DB.name + '.before-probe')}")
    report["db tables before"] = db_tables()

    # 1. the program
    before = tasks()
    running = winproc.running(["wfdV.exe"]).get("wfdv.exe")
    started_here = running is None
    port_mtime = PORT_FILE.stat().st_mtime if PORT_FILE.exists() else 0.0
    t0 = time.time()
    if started_here:
        say(f"starting {args.root / 'wfdV.exe'}")
        winproc.launch(args.root / "wfdV.exe")
    window_at = port_at = None
    while time.time() - t0 < 180:
        proc = winproc.running(["wfdV.exe"]).get("wfdv.exe")
        if proc and window_at is None and winproc.window_titles(proc.pid):
            window_at = time.time() - t0
        if port_at is None and PORT_FILE.exists() and (not started_here or PORT_FILE.stat().st_mtime > port_mtime):
            port_at = time.time() - t0
        if window_at is not None and port_at is not None:
            break
        time.sleep(0.25)
    time.sleep(3)                                                   # let it settle (its window may change title)
    proc = winproc.running(["wfdV.exe"]).get("wfdv.exe")
    if proc is None:
        sys.exit("Wavefront V did not start (no wfdV.exe process)")
    new = {pid: name for pid, name in tasks().items() if pid not in before}
    report["program"] = {"started by the probe": started_here, "pid": proc.pid, "folder": str(proc.folder),
                         "window after s": window_at, "port file after s": port_at,
                         "new processes": new, "titles": {pid: winproc.window_titles(pid) for pid in new} or
                         {proc.pid: winproc.window_titles(proc.pid)}}
    say("program:", json.dumps(report["program"], indent=1))
    port = int(PORT_FILE.read_text().split()[0])
    report["port"] = port

    # 2. what its server answers
    a = Client(port)
    answers = {}
    for key, command in [("1+1", "1+1"), ("string", '"probe-x"'), ("wait|", "mainSrv.wait(10)|"),
                         ("error", "noSuchFunction()"), ("globals", " + ',' + ".join(f'"{g}:" + typeof {g}'
                                                                                     for g in GLOBALS)),
                         ("own names", "Object.getOwnPropertyNames(this).join(',')"),
                         ("same 1", '"same"'), ("same 2", '"same"'),
                         ("multi-line", "var a = 2;\nvar b = 3;\na * b"),
                         ("function", '(function () { return "ORIOLE DONE 1"; })()'),
                         ("throw", '(function () { try { noSuch(); return "ok"; } catch (e) { return "ERROR " + e; } })()')]:
        answers[key] = a.ask(command)
        show(key, answers[key])
    a.sock.sendall(frame('"first"') + frame('"second"'))           # two at once
    answers["two at once"] = {"command": "two at once", **decodings(a.read(2.0))}
    show("two at once", answers["two at once"])
    report["answers"] = answers
    replies = any(v["bytes"] for v in answers.values())
    report["it answers"] = replies

    # 3. two clients at once
    b = Client(port)
    second = b.ask("3+3")
    report["second client"] = {"on b": second, "on a": decodings(a.read(0.5))}
    show("second client (b)", second)
    b.close()

    # 4. profiles: a test spot computed, saved in its own table, found again by name, loaded onto the SLM
    def run(key: str, script: str, wait: float = 15.0) -> str | None:
        answer = a.ask(script, wait)
        report.setdefault("profiles", {})[key] = answer
        show(key, answer)
        return answered(answer)

    select = (f'var T = "{TABLE}"; var t = profileBufferSrv.tables.indexOf(T); '
              'if (t < 0) { profileBufferSrv.createTable(T); t = profileBufferSrv.tables.indexOf(T); } '
              'profileBufferSrv.currentTableIndex = t; ')
    find = ('var row = -1; for (var i = 0; i < profileBufferSrv.profileDb.count; i++) '
            '{ if (profileBufferSrv.profileDb.get(i).profileName == "ProbeA") row = i; } ')
    t = time.time()
    run("compute and save", select + 'blobEditorSrv.deleteBlob(-1); blobEditorSrv.drawSpot(30, 20, 0, 10); '
        'var ok = shapingAlgoLogic.proceedFullShapingAlgo(false); profileBufferSrv.loadProfileFromInput(); '
        'profileBufferSrv.profileName = "ProbeA"; var saved = profileBufferSrv.saveCurrentProfile(); '
        + find + '[t, ok, saved, profileBufferSrv.profileDb.count, row].join(",")', wait=60)
    report["compute and save s"] = round(time.time() - t, 2)
    report["db tables after save"] = db_tables()
    run("load onto the SLM", select + find + 'var l = profileBufferSrv.loadProfile(row); '
        'var s = shapingAlgoLogic.sendPhpToSlmFromProfilesBuffer(); [row, l, s].join(",")')

    # 5. exports, next to a Wavefront IV mask
    folder = exports.as_posix()
    for role in ("discretizedSlmPhs", "blobPattern", "pupilPhs"):
        for kind in range(4):
            run(f"export {role} {kind}", select + find + f'profileBufferSrv.exportArray(row, "{folder}", {kind}, '
                f'"{role}", "probe_{role}_{kind}"); profileBufferSrv.exportedFilename()', wait=5)
    report["exported"] = [image_facts(p) if p.suffix.lower() in (".png", ".tif", ".tiff", ".bmp")
                          else {"file": p.name, "bytes": p.stat().st_size} for p in sorted(exports.iterdir())]
    iv = next((p for d in IV_MASKS if d.is_dir() for p in sorted(d.glob("Pattern*_000.algoPhp.png"))), None)
    report["wavefront IV mask"] = image_facts(iv) if iv else "none found (read only)"
    if iv and iv.with_name(iv.name.replace("algoPhp", "slm")).exists():   # what it sends to the SLM
        report["wavefront IV slm"] = image_facts(iv.with_name(iv.name.replace("algoPhp", "slm")))
    iv_src = Path(__file__).resolve().parents[1] / "tests" / "data" / "Pattern9_000.rawSrc.png"
    report["wavefront IV drawn spot"] = image_facts(iv_src) if iv_src.exists() else None
    say("exported:", json.dumps(report["exported"], indent=1))
    say("wavefront IV mask:", json.dumps(report["wavefront IV mask"], indent=1))

    # cleanup: its profiles removed, the table deleted (as its own Delete table does)
    run("cleanup", select + 'while (profileBufferSrv.profileDb.count) { profileBufferSrv.removeProfile(0); } '
        'profileBufferSrv.deleteTable(T); blobEditorSrv.deleteBlob(-1); profileBufferSrv.tables.join(",")')
    report["db tables after cleanup"] = db_tables()
    a.close()

    # 6. how it closes
    if started_here and not args.keep_open:
        main_titles = winproc.window_titles(proc.pid)
        report["close"] = {"titles before": main_titles}
        title = main_titles[0] if main_titles else ""
        t = time.time()
        winproc.close_window(proc.pid, title)
        dialogs, confirmed = [], []
        while time.time() - t < 30 and winproc.running(["wfdV.exe"]).get("wfdv.exe"):
            titles = [x for x in winproc.window_titles(proc.pid) if x != title]
            for x in titles:
                if x not in dialogs:
                    dialogs.append(x)
                    time.sleep(0.5)
                    confirmed.append({"dialog": x, "posted Enter": winproc.confirm(proc.pid, x)})
                elif time.time() - t > 6 and not any(c.get("front") for c in confirmed):
                    confirmed.append({"dialog": x, "front": True, "typed Enter": winproc.confirm(proc.pid, x, True)})
            time.sleep(0.25)
        report["close"].update(dialogs=dialogs, confirmed=confirmed, exited=not winproc.running(["wfdV.exe"]),
                               after_s=round(time.time() - t, 2))
        say("close:", json.dumps(report["close"], indent=1))
    report["db tables at the end"] = db_tables()
    (out / "report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    say(f"\nreport: {out / 'report.json'}")


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    main()
