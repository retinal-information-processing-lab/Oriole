import socket
import struct
import threading

import pytest

from oriole.wavefront import LinkError, WavefrontV
from oriole.wavefront.wf5.link import MAGIC, Wavefront5Link, crc16, frame, server_port


def test_crc16_is_qts_qchecksum():
    assert crc16(b"123456789") == 0x906E            # what Qt's qChecksum gives (checked with PyQt6)
    assert crc16(b"") == 0


def test_frame_as_plerion_sends_it():
    command = "blobEditorSrv.drawSpot(-10,-10,0,20)"
    data = frame(command)
    assert struct.unpack(">II", data[:8]) == (MAGIC, len(command)) and MAGIC == 0xABCDEF88
    assert data[8:-2] == command.encode() and struct.unpack(">H", data[-2:])[0] == crc16(command.encode())


def test_port_file(tmp_path):
    f = tmp_path / "tcpPort.txt"
    f.write_text("55160")                            # the port alone
    assert server_port(f) == 55160 and Wavefront5Link(f).server_port() == 55160
    for text in ("", "port"):
        f.write_text(text)
        with pytest.raises(LinkError, match="no Wavefront V server port in .*is Wavefront V running"):
            server_port(f)


def test_its_link_is_the_shared_one(tmp_path):
    """Wavefront V's frames go through the same kept connection as Wavefront IV's scripts (tcp.TcpLink)."""
    server = socket.create_server(("127.0.0.1", 0))
    port_file = tmp_path / "tcpPort.txt"
    port_file.write_text(str(server.getsockname()[1]))
    got = []

    def serve():
        conn, _ = server.accept()
        with conn:
            while len(b"".join(got)) < 2 * len(frame("x")):
                got.append(conn.recv(1024))
    threading.Thread(target=serve, daemon=True).start()

    class Draft(Wavefront5Link):                     # its answers not known yet: scripts sent as they are
        def wrap(self, js, sid):
            return js

        def decode(self, buf):
            return [], buf

    link = Draft(port_file)
    link.send("x")
    link.send("x")
    for _ in range(100):
        if len(b"".join(got)) >= 2 * len(frame("x")):
            break
        threading.Event().wait(0.01)
    assert b"".join(got) == frame("x") * 2 and link.connections == 1
    link.close()
    server.close()


def test_not_ready_yet(tmp_path):
    wf = WavefrontV(tmp_path)
    assert not wf.READY and wf.ROOT_KEY == "wfd5_root"
    with pytest.raises(NotImplementedError, match="Wavefront V: how a script answers is not known yet"):
        wf.link.send("x")
    assert wf.running() is None                      # its process not known yet: never seen running
    for call in (wf.start, lambda: wf.load_script("x.png"), lambda: wf.tick(tmp_path)):
        with pytest.raises(NotImplementedError, match="Wavefront V: .* not known yet"):
            call()
    assert "blobEditorSrv.drawSpot(1.0000,2.0000,0,10.0000)" in wf.mask_script("Pattern1", 1, 2, 10, tmp_path)
