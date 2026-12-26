"""The line between BMO's parts and his Supervisor (Windows Lite step 2, 2026-12-23; WINDOWS_LITE_PLAN_2026-12-22.md).

On Linux it is what it always was: a Unix socket only this user can open (SUPERVISOR_SOCKET_PATH). Python on Windows
has no Unix sockets, so there the Supervisor listens on a port of this PC only (127.0.0.1) and writes "tcp PORT TOKEN"
in the same place, a file only this user can read; every request starts with the token, and one without it gets no
answer, so another account on the PC can't steer BMO. BEMO_SUPERVISOR_LINK=tcp uses the Windows way on Linux, for
tests. The messages are the same either way: one JSON line each way.
"""
from __future__ import annotations

import hmac
import logging
import os
import secrets
import socket
import socketserver
import sys
from pathlib import Path


def use_tcp(env=None) -> bool:
    env = os.environ if env is None else env
    return str(env.get("BEMO_SUPERVISOR_LINK", "")).strip().lower() == "tcp" or not hasattr(socket, "AF_UNIX")


class _Threaded(socketserver.ThreadingMixIn):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        """A part of BMO gone mid-request (his face closing, WinError 10054) is one line in the Supervisor's log, not
        socketserver's traceback in his start log (the Windows test, 2026-12-25); anything else as before."""
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            logging.getLogger("bemo-supervisor").info("Supervisor client went away mid-request (%s)",
                                                      type(error).__name__)
            return
        super().handle_error(request, client_address)


def _write_private(path: Path, text: str) -> None:
    """The file, readable by this user only, put in place whole."""
    tmp = path.with_name(path.name + ".part")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as file:
        file.write(text)
    os.replace(tmp, path)


def serve(path, handler_class, env=None) -> socketserver.BaseServer:
    """A threaded server for `path` running handler_class (a StreamRequestHandler) for each request; the caller
    starts serve_forever. On Linux a user-only Unix socket; the Windows way a port of this PC with a token."""
    path = Path(path)
    if use_tcp(env):
        token = secrets.token_hex(32).encode("ascii")

        class Checked(handler_class):
            def handle(self):
                given = self.rfile.readline(256).strip()
                if not hmac.compare_digest(given, token):
                    return  # not one of BMO's parts: no answer at all
                super().handle()

        class Server(_Threaded, socketserver.TCPServer):
            pass

        server = Server(("127.0.0.1", 0), Checked)
        _write_private(path, f"tcp {server.server_address[1]} {token.decode('ascii')}\n")
        return server

    class UnixServer(_Threaded, socketserver.UnixStreamServer):
        pass

    server = UnixServer(str(path), handler_class)
    os.chmod(path, 0o600)
    return server


def connect(path, timeout: float) -> socket.socket:
    """A connected socket to the Supervisor at `path`, either way; OSError when it isn't there."""
    path = Path(path)
    text = ""
    if path.is_file():  # the Windows way leaves a small file; a Unix socket isn't one
        try:
            text = path.read_text(encoding="ascii")
        except (OSError, UnicodeError):
            text = ""
    if text.startswith("tcp "):
        try:
            _, port, token = text.split()
            port_number = int(port)
        except ValueError as exc:
            raise OSError(f"The Supervisor's link file is damaged: {path}") from exc
        sock = socket.create_connection(("127.0.0.1", port_number), timeout=timeout)
        try:
            sock.sendall(token.encode("ascii") + b"\n")
        except OSError:
            sock.close()
            raise
        return sock
    if not hasattr(socket, "AF_UNIX"):
        raise FileNotFoundError(f"No Supervisor at {path}")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(str(path))
    except OSError:
        sock.close()
        raise
    return sock
