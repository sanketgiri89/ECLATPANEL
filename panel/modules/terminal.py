"""Browser SSH terminal over WebSocket (root shell via PTY)."""
import os
import json
import threading

from urllib.parse import urlparse

from flask import session, request

import core


def init(app):
    from flask_sock import Sock
    sock = Sock(app)

    @sock.route("/ws/terminal")
    def terminal(ws):
        origin = request.headers.get("Origin", "")
        if not session.get("uid") or (origin and urlparse(origin).netloc != request.host):
            ws.close()
            return
        core.oplog("terminal_open", session.get("username", ""))
        if core.DEMO:
            demo_shell(ws)
        else:
            pty_shell(ws)


def demo_shell(ws):
    ws.send("\r\n\x1b[32mEclatrecon Panel terminal (demo mode - commands are not executed)\x1b[0m\r\n$ ")
    line = ""
    while True:
        msg = json.loads(ws.receive())
        if msg.get("t") != "i":
            continue
        for ch in msg.get("d", ""):
            if ch in "\r\n":
                ws.send(f"\r\n[demo] {line}\r\n$ " if line else "\r\n$ ")
                line = ""
            elif ch == "\x7f":
                if line:
                    line = line[:-1]
                    ws.send("\b \b")
            else:
                line += ch
                ws.send(ch)


def pty_shell(ws):
    env = dict(os.environ, TERM="xterm-256color")
    pty_run(ws, ["bash", "-l"], "/root" if os.path.isdir("/root") else "/", env)


def pty_run(ws, argv, cwd, env):
    """Run argv in a pseudo-terminal and connect it to the WebSocket until either side closes."""
    import pty
    import fcntl
    import struct
    import termios
    import select
    import signal

    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.chdir(cwd)
            os.execvpe(argv[0], argv, env)
        finally:
            os._exit(127)

    alive = {"v": True}

    def reader():
        while alive["v"]:
            try:
                r, _, _ = select.select([fd], [], [], 0.5)
                if fd in r:
                    data = os.read(fd, 65536)
                    if not data:
                        break
                    ws.send(data.decode("utf-8", errors="replace"))
            except (OSError, Exception):  # noqa: BLE001
                break
        alive["v"] = False
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=reader, daemon=True).start()
    try:
        while alive["v"]:
            raw = ws.receive()
            if raw is None:
                break
            msg = json.loads(raw)
            if msg.get("t") == "i":
                os.write(fd, msg.get("d", "").encode())
            elif msg.get("t") == "r":
                rows, cols = int(msg.get("r", 24)), int(msg.get("c", 80))
                fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    except Exception:  # noqa: BLE001
        pass
    finally:
        alive["v"] = False
        try:
            os.kill(pid, signal.SIGHUP)
            os.waitpid(pid, 0)
        except OSError:
            pass
        os.close(fd)
