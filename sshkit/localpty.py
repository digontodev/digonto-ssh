"""A terminal on this computer (guest mode / the Digonto OS terminal): the user's own shell in a pseudo terminal.

Linux and macOS: pty + the shell, read through a QSocketNotifier (no polling, no thread).
Windows: ConPTY through pywinpty, read in a small thread.
Same signals as sshkit.conn.Session, so TermView works with it unchanged.
"""
import os
import sys
import threading

from PySide6.QtCore import QObject, QSocketNotifier, QTimer, Signal

WIN = sys.platform == "win32"


def default_shell():
    if WIN:
        for c in ("pwsh.exe", "powershell.exe"):
            for d in os.environ.get("PATH", "").split(os.pathsep):
                if d and os.path.isfile(os.path.join(d, c)):
                    return [c, "-NoLogo"]
        return [os.environ.get("COMSPEC", "cmd.exe")]
    sh = os.environ.get("SHELL", "")
    if not sh or not os.path.exists(sh):
        try:
            import pwd
            sh = pwd.getpwuid(os.getuid()).pw_shell
        except (KeyError, ImportError):
            sh = ""
    if not sh or not os.path.exists(sh):
        sh = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"
    return [sh, "-l"] if sys.platform == "darwin" else [sh]


class LocalSession(QObject):
    status = Signal(str)
    connected = Signal()
    failed = Signal(str)
    data = Signal(bytes)
    closed = Signal()
    ask_hostkey = Signal(str, str, str, bool)      # never used here (same signals as the SSH session)

    local = True

    def __init__(self, cwd=None, command=None):
        super().__init__()
        self.cwd = cwd if cwd and os.path.isdir(cwd) else os.path.expanduser("~")
        self.command = list(command) if command else None
        self.size = (80, 24)
        self.alive = False
        self.closing = False
        self.pid = None
        self.fd = None
        self._notifier = None
        self._proc = None
        self.title = ""

    # ---- start
    def start(self, cols=80, rows=24):
        self.size = (cols, rows)
        try:
            self._start_win() if WIN else self._start_posix()
        except Exception as e:  # noqa: BLE001
            self.alive = False
            QTimer.singleShot(0, lambda m=str(e) or type(e).__name__: self.failed.emit(f"Could not start the shell: {m}"))
            return
        self.alive = True
        QTimer.singleShot(0, self.connected.emit)

    def _env(self):
        env = dict(os.environ)
        env.update(TERM="xterm-256color", COLORTERM="truecolor", TERM_PROGRAM="Digonto SSH")
        for k in ("DIGONTO_STANDALONE", "DIGONTO_LAUNCHER", "DIGONTO_BASE", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH",
                  "PYTHONPATH", "PYTHONHOME", "_MEIPASS2", "_PYI_APPLICATION_HOME_DIR", "_PYI_PARENT_PROCESS_LEVEL",
                  "_PYI_ARCHIVE_FILE", "_PYI_LINUX_PROCESS_NAME"):
            env.pop(k, None)
        # the frozen program sets LD_LIBRARY_PATH to its own libraries: the shell must get the system's again
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env.pop("LD_LIBRARY_PATH_ORIG")
        elif getattr(sys, "frozen", False):
            env.pop("LD_LIBRARY_PATH", None)
        if sys.platform == "darwin" and "DYLD_LIBRARY_PATH_ORIG" in env:
            env["DYLD_LIBRARY_PATH"] = env.pop("DYLD_LIBRARY_PATH_ORIG")
        return env

    def _start_posix(self):
        import fcntl
        import pty
        import struct
        import termios
        argv = self.command or default_shell()
        pid, fd = pty.fork()
        if pid == 0:                                   # the child: becomes the shell
            try:
                os.chdir(self.cwd)
            except OSError:
                pass
            try:
                os.execvpe(argv[0], argv, self._env())
            except OSError as e:
                os.write(2, f"Digonto SSH: cannot start {argv[0]}: {e}\r\n".encode())
            os._exit(127)
        self.pid, self.fd = pid, fd
        fl = fcntl.fcntl(fd, fcntl.F_GETFL)
        fcntl.fcntl(fd, fcntl.F_SETFL, fl | os.O_NONBLOCK)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", self.size[1], self.size[0], 0, 0))
        self._notifier = QSocketNotifier(fd, QSocketNotifier.Read, self)
        self._notifier.activated.connect(self._read_posix)

    def _read_posix(self, *_):
        chunks = []
        try:
            while True:
                b = os.read(self.fd, 65536)
                if not b:
                    raise OSError("end")
                chunks.append(b)
                if len(chunks) >= 8:
                    break
        except BlockingIOError:
            pass
        except OSError:
            if chunks:
                self.data.emit(b"".join(chunks))
            self._ended()
            return
        if chunks:
            self.data.emit(b"".join(chunks))

    def _ended(self):
        if not self.alive and self._notifier is None:
            return
        self.alive = False
        if self._notifier is not None:
            self._notifier.setEnabled(False)
            self._notifier.deleteLater()
            self._notifier = None
        self._reap()
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
        if not self.closing:
            self.closed.emit()

    def _reap(self):
        if self.pid:
            try:
                os.waitpid(self.pid, os.WNOHANG)
            except OSError:
                pass

    # ---- Windows (ConPTY)
    def _start_win(self):
        from winpty import PtyProcess
        argv = self.command or default_shell()
        cmd = " ".join(f'"{a}"' if " " in a else a for a in argv)
        self._proc = PtyProcess.spawn(cmd, cwd=self.cwd, env=self._env(), dimensions=(self.size[1], self.size[0]))
        threading.Thread(target=self._read_win, daemon=True).start()

    def _read_win(self):
        p = self._proc
        while self.alive or p.isalive():
            try:
                s = p.read(65536)
            except EOFError:
                break
            except Exception:  # noqa: BLE001
                break
            if s:
                try:
                    self.data.emit(s.encode("utf-8", "replace") if isinstance(s, str) else s)
                except RuntimeError:
                    return
        self.alive = False
        if not self.closing:
            try:
                self.closed.emit()
            except RuntimeError:
                pass

    # ---- in / out
    def send(self, b):
        if not self.alive:
            return
        try:
            if WIN:
                self._proc.write(b.decode("utf-8", "replace"))
            else:
                view = memoryview(b)
                while view:
                    try:
                        n = os.write(self.fd, view)
                        view = view[n:]
                    except BlockingIOError:
                        import select
                        select.select([], [self.fd], [], 1.0)
        except OSError:
            pass

    def resize(self, cols, rows):
        self.size = (cols, rows)
        if not self.alive:
            return
        try:
            if WIN:
                self._proc.setwinsize(rows, cols)
            else:
                import fcntl
                import struct
                import termios
                fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    def cwd_now(self):
        """the shell's current folder (Linux), for 'new tab here'"""
        if self.pid and sys.platform.startswith("linux"):
            try:
                return os.readlink(f"/proc/{self.pid}/cwd")
            except OSError:
                pass
        return self.cwd

    def busy(self):
        """a program runs in the shell (not just the prompt)"""
        if self.fd is not None and self.pid:
            try:
                return os.tcgetpgrp(self.fd) != self.pid
            except OSError:
                return False
        return False

    def close(self):
        self.closing = True
        was = self.alive
        self.alive = False
        if WIN:
            if self._proc is not None:
                try:
                    self._proc.terminate(force=True)
                except Exception:  # noqa: BLE001
                    pass
            return
        if self._notifier is not None:
            self._notifier.setEnabled(False)
            self._notifier.deleteLater()
            self._notifier = None
        if self.pid and was:
            import signal
            try:
                os.killpg(os.getpgid(self.pid), signal.SIGHUP)
            except OSError:
                try:
                    os.kill(self.pid, signal.SIGHUP)
                except OSError:
                    pass
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
        if self.pid:
            QTimer.singleShot(300, self._reap)


class GuestVault:
    """guest mode: nothing is saved. Server fingerprints are kept only while the program runs."""

    path = "(guest mode - nothing saved)"
    email = ""

    def __init__(self):
        self._known = {}
        self.data = {"hosts": {}}

    def known(self, hp):
        return self._known.get(hp, "")

    def trust(self, hp, fp):
        self._known[hp] = fp

    def known_all(self):
        return sorted(self._known.items())

    def hosts(self):
        return []


def parse_target(text):
    """'user@host:port' / 'host' / 'ssh user@host -p 2222' -> dict(user, host, port) or None"""
    t = (text or "").strip()
    if t.startswith("ssh "):
        parts = t.split()[1:]
        port = 22
        target = ""
        i = 0
        while i < len(parts):
            if parts[i] == "-p" and i + 1 < len(parts):
                port = parts[i + 1]
                i += 2
                continue
            if not parts[i].startswith("-"):
                target = parts[i]
            i += 1
        t = f"{target}:{port}" if target else ""
    if not t:
        return None
    user = ""
    if "@" in t:
        user, t = t.rsplit("@", 1)
    host, port = t, 22
    if t.startswith("["):                       # [ipv6]:port
        end = t.find("]")
        host = t[1:end]
        rest = t[end + 1:]
        if rest.startswith(":") and rest[1:].isdigit():
            port = int(rest[1:])
    elif t.count(":") == 1:
        h, p = t.split(":")
        if p.isdigit():
            host, port = h, int(p)
    try:
        port = int(port)
    except (TypeError, ValueError):
        return None
    if not host or not (0 < port < 65536):
        return None
    return {"user": user, "host": host, "port": port}
