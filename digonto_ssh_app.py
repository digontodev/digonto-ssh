#!/usr/bin/env python3
"""Digonto SSH - the terminal of this computer (guest mode) and SSH + SFTP to your servers, kept in an encrypted vault
on your own sync folder (account)."""
try:
    from digonto_i18n import tr as _t
except ImportError:  # pragma: no cover
    def _t(s):
        return s

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PySide6.QtCore import QEvent, QPoint, QRectF, QSettings, QSize, QThread, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QColor, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHeaderView, QKeySequenceEdit, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
                               QSpinBox, QStackedWidget, QTabBar, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget, QWidgetAction)

import digonto_frame as fr
import digonto_ui as ui
from sshkit import __version__
from sshkit.conn import Session
from sshkit.files import FilesTab
from sshkit import termtheme
from sshkit.horizon import HorizonView
from sshkit.localpty import GuestVault, LocalSession, parse_target
from sshkit.termview import DEFAULT_SHORTCUTS, SHORTCUTS, TermView
from sshkit.vault import Vault, VaultError, WrongPassword, new_host

APP_NAME = "Digonto SSH"
ERR = "#FF8FA3"          # error text on the dark look


def settings():
    return QSettings("Digonto", "SSH")


def link_path():
    from PySide6.QtCore import QStandardPaths
    d = QStandardPaths.writableLocation(QStandardPaths.AppConfigLocation) or os.path.expanduser("~/.digonto-ssh")
    return os.path.join(d, "server-link.json")


def load_link():
    import json
    try:
        with open(link_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_link(data):
    """the server login you chose to keep; only this user can read the file (permissions 600)"""
    import json
    p = link_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, p)


def vault_login_path():
    return os.path.join(os.path.dirname(link_path()), "vault-login.json")


def load_vault_login():
    """e-mail + vault password kept on this computer (only if you ticked the box)"""
    import json
    try:
        with open(vault_login_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_vault_login(data):
    import json
    p = vault_login_path()
    if not data:
        try:
            os.remove(p)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, p)


class Link:
    """the one live connection to your own server: stays open until you press Disconnect"""
    store = None
    cfg = None

    @classmethod
    def connected(cls):
        if cls.store is None or cls.store.sftp is None:
            return False
        try:
            cls.store.sftp.stat(".")
            return True
        except Exception:  # noqa: BLE001
            return False

    @classmethod
    def open(cls, cfg, email, trust):
        from sshkit.vault import SftpStore
        key_text = open(cfg["key_file"], encoding="utf-8").read() if cfg.get("key_file") else ""
        st = SftpStore(cfg["host"], cfg["port"], cfg["user"], cfg["srv_pw"], key_text, cfg.get("key_pass", ""), cfg["rdir"], email, trust)
        st._connect()               # logs in and creates the folder on the server
        cls.close()
        cls.store, cls.cfg = st, dict(cfg)
        return st

    @classmethod
    def close(cls):
        if cls.store is not None:
            cls.store.close()
        cls.store = None


class CheckThread(QThread):
    """tests the saved server login in the background (never asks questions)"""
    done = Signal(bool, str)

    def __init__(self, cfg, email, known):
        super().__init__()
        self.cfg, self.email, self.known = cfg, email, known

    def run(self):
        try:
            Link.open(self.cfg, self.email, lambda hp, fp: (self.known(hp) == fp, False))
            self.done.emit(True, "")
        except Exception as e:  # noqa: BLE001
            self.done.emit(False, str(e))


def syncdrive_guess():
    h = os.path.expanduser("~")
    for n in ("SyncDrive", "Sync Drive", "syncdrive", "Syncdrive", "Documents/SyncDrive", "Sync"):
        p = os.path.join(h, n)
        if os.path.isdir(p):
            return p
    return ""


def make_store(cfg, email, ask_trust, asker=None):
    """cfg: dict from the login form -> LocalStore, or CachedStore(SftpStore) with a copy kept on this computer"""
    from PySide6.QtCore import QStandardPaths
    from sshkit.vault import CachedStore, LocalStore, SftpStore, vault_path
    if cfg["mode"] in ("folder", "syncdrive"):
        return cfg["folder"]
    if Link.store is not None:          # the live connection made with the Connect button
        base = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation) or os.path.expanduser("~/.digonto-ssh")
        return CachedStore(Link.store, os.path.join(base, "vault-cache", os.path.basename(vault_path("", email))))
    key_text = ""
    if cfg["key_file"]:
        key_text = open(cfg["key_file"], encoding="utf-8").read()
    base = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation) or os.path.expanduser("~/.digonto-ssh")
    cache = os.path.join(base, "vault-cache", os.path.basename(vault_path("", email)))
    sf = SftpStore(cfg["host"], cfg["port"], cfg["user"], cfg["srv_pw"], key_text, cfg["key_pass"], cfg["rdir"], email, ask_trust)
    return CachedStore(sf, cache)


def _above(label, w):
    """a field with its label above it (prototype look)"""
    box = QWidget()
    v = QVBoxLayout(box)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(5)
    lab = QLabel(label)
    lab.setStyleSheet("font-size:12.5px; font-weight:600;")
    v.addWidget(lab)
    if isinstance(w, QWidget):
        w.setMinimumHeight(36)
        v.addWidget(w)
    else:
        v.addLayout(w)
    return box


class LoginPanel(fr.Solid):
    """sign in to the vault, inside the main window (no separate window any more)"""
    signed_in = Signal(object)

    def __init__(self, parent=None, note="", auto=False):
        super().__init__(parent)
        self.auto = auto
        self.vault = None
        self.check = None
        s = settings()
        link = load_link()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        row = QHBoxLayout()
        card = QWidget()
        card.setMaximumWidth(500)
        card.setMinimumWidth(380)
        row.addStretch(1)
        row.addWidget(card, 3)
        row.addStretch(1)
        scroll = fr_scroll(row)
        outer.addWidget(scroll, 1)
        v = QVBoxLayout(card)
        v.setSpacing(12)
        title = QLabel(_t("Sign in to your vault"))
        title.setStyleSheet("font-size:24px; font-weight:700;")
        v.addWidget(title)
        intro = QLabel("Your servers are saved in one encrypted vault. Use the same e-mail, password and vault "
                       "location on every computer to see the same servers.")
        intro.setObjectName("dgMuted")
        intro.setWordWrap(True)
        v.addWidget(intro)
        self.note = QLabel(note)
        self.note.setStyleSheet(f"color:{ERR}")
        self.note.setWordWrap(True)
        self.note.setVisible(bool(note))
        v.addWidget(self.note)
        self.email = QLineEdit(s.value("email", ""))
        self.email.setPlaceholderText(_t("you@example.com"))
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.Password)
        v.addWidget(_above("E-mail", self.email))
        v.addWidget(_above("Vault password", self.pw))
        saved = load_vault_login()
        self.keep_pw = QCheckBox(_t("Remember my vault password on this computer"))
        self.keep_pw.setToolTip(_t("Signs in automatically next time"))
        self.keep_pw.setChecked(bool(saved.get("password")))
        if saved.get("password"):
            self.pw.setText(saved["password"])
            if saved.get("email") and not self.email.text():
                self.email.setText(saved["email"])
        self.mode = QComboBox()
        self.mode.addItem("My VPN / own server (over SSH)", "server")
        self.mode.addItem("My SyncDrive folder", "syncdrive")
        self.mode.addItem("Another folder (Dropbox ...)", "folder")
        saved_mode = s.value("mode", "server")
        self.mode.setCurrentIndex({"server": 0, "syncdrive": 1, "folder": 2}.get(saved_mode, 0))
        v.addWidget(_above("Vault location", self.mode))

        # ---- own server: connect once, stays connected until Disconnect
        self.srv_box = QWidget()
        sv = QVBoxLayout(self.srv_box)
        sv.setContentsMargins(0, 0, 0, 0)
        from PySide6.QtWidgets import QFrame
        st = QFrame()                       # "● Connected to 10.8.0.1 · folder digonto-sync      Change"
        st.setObjectName("dgStatus")
        st.setStyleSheet("#dgStatus { border:1px solid rgba(255,255,255,0.14); border-radius:8px; }")
        sh = QHBoxLayout(st)
        sh.setContentsMargins(12, 8, 12, 8)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("font-size:12.5px;")
        sh.addWidget(self.status, 1)
        self.b_change = QPushButton(_t("Change"))
        self.b_change.setFlat(True)
        self.b_change.setCursor(Qt.PointingHandCursor)
        self.b_change.setStyleSheet("/*dg-keep*/ QPushButton { border:none; background:transparent; color:#FFB347;"
                                    " text-decoration:underline; padding:0 2px; font-size:12.5px; }")
        self.b_change.clicked.connect(self.change_server)
        sh.addWidget(self.b_change)
        self._changing = False
        sv.addWidget(st)
        self.srv_fields = QWidget()
        sf = QVBoxLayout(self.srv_fields)
        sf.setContentsMargins(0, 4, 0, 0)
        sf.setSpacing(10)
        self.host = QLineEdit(s.value("host", ""))
        self.host.setPlaceholderText(_t("VPN address or IP of your server, e.g. 10.8.0.1"))
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(int(s.value("port", 22)))
        self.user = QLineEdit(s.value("user", ""))
        self.srv_pw = QLineEdit(link.get("password", ""))
        self.srv_pw.setEchoMode(QLineEdit.Password)
        self.srv_pw.setPlaceholderText(_t("server password (empty = use the key file)"))
        self.key_file = QLineEdit(s.value("key_file", ""))
        self.key_file.setPlaceholderText(_t("optional: private key file instead of a password"))
        self.rdir = QLineEdit(s.value("rdir", "digonto-sync"))
        self.rdir.setPlaceholderText(_t("folder that is created on the server"))
        self.remember = QCheckBox(_t("Stay connected on this computer (until I press Disconnect)"))
        self.remember.setChecked(True)
        r1 = QHBoxLayout()
        r1.addWidget(_above("Server (IP / name)", self.host), 3)
        r1.addWidget(_above("Port", self.port), 1)
        sf.addLayout(r1)
        r2 = QHBoxLayout()
        r2.addWidget(_above("User", self.user), 1)
        r2.addWidget(_above("Password", self.srv_pw), 1)
        sf.addLayout(r2)
        r3 = QHBoxLayout()
        r3.addWidget(_above("Key file", self.key_file), 1)
        r3.addWidget(_above("Folder on server", self.rdir), 1)
        sf.addLayout(r3)
        sf.addWidget(self.remember)
        sv.addWidget(self.srv_fields)
        self.srv_btns = QWidget()
        hb = QHBoxLayout(self.srv_btns)
        hb.setContentsMargins(0, 0, 0, 0)
        self.b_connect = QPushButton(_t("Connect"))
        self.b_connect.clicked.connect(self.do_connect)
        self.b_disconnect = QPushButton(_t("Disconnect"))
        self.b_disconnect.clicked.connect(self.do_disconnect)
        hb.addWidget(self.b_connect)
        hb.addWidget(self.b_disconnect)
        hb.addStretch()
        sv.addWidget(self.srv_btns)
        v.addWidget(self.srv_box)

        # ---- folder modes
        self.folder = QLineEdit()
        b = QPushButton(_t("Choose ..."))
        b.clicked.connect(self.pick)
        r = QHBoxLayout()
        r.addWidget(self.folder, 1)
        r.addWidget(b)
        self.folder_w = QWidget()
        self.folder_w.setLayout(r)
        self.folder_form = _above("Folder", self.folder_w)
        v.addWidget(self.folder_form)
        v.addWidget(self.keep_pw)

        self.err = QLabel("")
        self.err.setStyleSheet(f"color:{ERR}")
        self.err.setWordWrap(True)
        v.addWidget(self.err)
        h = QHBoxLayout()
        h.setSpacing(10)
        self.b_reg = QPushButton(_t("Create account"))
        self.b_reg.setMinimumHeight(40)
        self.b_reg.clicked.connect(lambda: self.go(True))
        self.b_in = QPushButton(_t("Sign in"))
        fr.primary(self.b_in)
        self.b_in.setMinimumHeight(40)
        self.b_in.clicked.connect(lambda: self.go(False))
        h.addWidget(self.b_in, 2)                # like the prototype: Sign in (sunset) wide, Create account beside it
        h.addWidget(self.b_reg, 1)
        v.addLayout(h)
        foot = QLabel("<small style='color:#9F8BB5'>The vault password cannot be reset: it is the key that encrypts your logins.</small>")
        foot.setToolTip("The server only ever stores encrypted data, and a copy stays on this computer, so a reinstalled "
                        "server just gets it back. A kept server login is stored on this computer only, in a file that "
                        "only your user can read.")
        foot.setWordWrap(True)
        v.addWidget(foot)
        self.mode.currentIndexChanged.connect(self.toggle)
        self.toggle()
        if self.auto and self.keep_pw.isChecked() and self.pw.text() and not note:
            # sign in without asking; folder modes at once, server mode as soon as the server answers
            if self.mode.currentData() != "server":
                QTimer.singleShot(0, lambda: self.go(False))
            else:
                self._auto_wait = True

    # ---- helpers
    def known_fp(self, hp):
        return settings().value("vaultkey/" + hp.replace(":", "_"), "")

    def server_cfg(self):
        pw = self.srv_pw.text() or ""
        return dict(host=self.host.text().strip(), port=self.port.value(), user=self.user.text().strip(), srv_pw=pw,
                    key_file=self.key_file.text().strip(), key_pass="", rdir=self.rdir.text().strip() or "digonto-sync")

    def change_server(self):
        self._changing = not self._changing
        self.show_state(Link.connected())

    def show_state(self, connected, text=None, error=False):
        if not connected:
            self._changing = False
        open_ = (not connected) or self._changing
        self.srv_fields.setVisible(open_)
        self.srv_btns.setVisible(open_)
        self.b_change.setVisible(connected)
        self.b_change.setText(_t("Done") if self._changing else "Change")
        self.b_connect.setEnabled(not connected)
        self.b_disconnect.setEnabled(connected)
        if connected:
            c = Link.cfg or self.server_cfg()
            self.status.setText(f"<span style='color:#3BD16F'>&#9679;</span>&nbsp; Connected to {c['host']}"
                                f" · folder {c['rdir']}")
        else:
            col = ERR if error else "#C9B6DA"
            self.status.setText(text or f"<b style='color:{col}'>&#9675; Not connected</b>: enter your server and press Connect.")
        # Sign in / Create account stay clickable: in server mode they connect first (see go)

    def toggle(self):
        m = self.mode.currentData()
        srv = m == "server"
        self.srv_box.setVisible(srv)
        self.folder_form.setVisible(not srv)
        self.err.setText("")
        s = settings()
        if m == "syncdrive":
            self.folder.setText(s.value("syncdrive_folder", "") or syncdrive_guess())
            self.folder.setPlaceholderText(_t("your SyncDrive folder"))
        elif m == "folder":
            self.folder.setText(s.value("folder", ""))
            self.folder.setPlaceholderText(_t("any synced folder, e.g. Dropbox"))
        if srv:
            if Link.connected():
                self.show_state(True)
            else:
                self.show_state(False, "<i>Checking the connection ...</i>" if self.has_saved() else None)
                self.auto_check()

    def has_saved(self):
        d = load_link()
        return bool(d.get("connected") and self.host.text().strip() and self.user.text().strip() and (d.get("password") or self.key_file.text().strip()))

    def auto_check(self):
        """when a server login was kept: test it now, in the background"""
        if not self.has_saved() or (self.check is not None and self.check.isRunning()):
            return
        cfg = self.server_cfg()
        cfg["srv_pw"] = load_link().get("password", "") or cfg["srv_pw"]
        self.check = CheckThread(cfg, self.email.text().strip(), self.known_fp)
        self.check.done.connect(self.check_done)
        self.check.start()

    def check_done(self, ok, msg):
        if self.mode.currentData() != "server":
            return
        if ok:
            self.show_state(True)
            if getattr(self, "_auto_wait", False):
                self._auto_wait = False
                self.go(False)
        else:
            self._auto_wait = False
            self.show_state(False, f"<b style='color:#FF8FA3'>&#9675; Not connected</b>: {msg[:200]}<br>Check the details and press Connect.", True)

    def do_connect(self):
        cfg = self.server_cfg()
        if not (cfg["host"] and cfg["user"]):
            self.err.setText(_t("Enter the server address and the user."))
            return False
        if not cfg["srv_pw"] and not cfg["key_file"]:
            self.err.setText(_t("Enter the server password (or choose a key file)."))
            return False
        self.err.setText("")
        self.status.setText("<i>Connecting and preparing the folder on the server ...</i>")
        self.setCursor(Qt.WaitCursor)
        QApplication.processEvents()
        try:
            Link.open(cfg, self.email.text().strip(), lambda hp, fp: self.ask_trust(hp, fp))
        except Exception as e:  # noqa: BLE001
            self.unsetCursor()
            self.show_state(False, f"<b style='color:#FF8FA3'>&#9675; Not connected</b>: {str(e)[:250]}", True)
            self.err.setText(_t("Could not connect to the server: ") + str(e)[:200])
            return False
        self.unsetCursor()
        st = settings()
        st.setValue("mode", "server")
        for k in ("host", "port", "user", "key_file", "rdir"):
            st.setValue(k, cfg[k])
        save_link({"connected": True, "password": cfg["srv_pw"] if self.remember.isChecked() else "", "remember": self.remember.isChecked()})
        self.show_state(True)
        return True

    def do_disconnect(self):
        Link.close()
        d = load_link()
        save_link({"connected": False, "password": "", "remember": d.get("remember", True)})
        self.srv_pw.setText("")
        self.show_state(False)
        self.err.setText("")

    def pick(self):
        d = QFileDialog.getExistingDirectory(self, _t("Choose your sync folder"), self.folder.text() or os.path.expanduser("~"))
        if d:
            self.folder.setText(d)

    def ask_trust(self, hp, fp):
        s = settings()
        known = s.value("vaultkey/" + hp.replace(":", "_"), "")
        if known == fp:
            return True, False
        changed = bool(known)
        q = (f"<b>WARNING: the key of {hp} has changed.</b><br>Someone may be intercepting the connection, or the server was "
             f"reinstalled.<br><tt>{fp}</tt><br><br>Trust the new key?" if changed else
             f"First connection to the vault server <b>{hp}</b>.<br>Fingerprint:<br><tt>{fp}</tt><br><br>Trust this server?")
        ok = QMessageBox.question(self, _t("Vault server key"), q, QMessageBox.Yes | QMessageBox.No,
                                  QMessageBox.No if changed else QMessageBox.Yes) == QMessageBox.Yes
        if ok:
            s.setValue("vaultkey/" + hp.replace(":", "_"), fp)
        return ok, changed

    def go(self, create):
        email, pw = self.email.text().strip(), self.pw.text()
        mode = self.mode.currentData()
        if not email or not pw:
            self.err.setText(_t("Enter your e-mail and vault password."))
            return
        if mode == "server" and not Link.connected():
            # connect first, then continue (the buttons used to stay grey until Connect was pressed)
            if self.check is not None and self.check.isRunning():
                self.check.wait(15000)
            if not Link.connected() and not self.do_connect():
                return
        cfg = dict(mode=mode, folder=self.folder.text().strip(), host=self.host.text().strip(), port=self.port.value(), user=self.user.text().strip(),
                   srv_pw=self.srv_pw.text() or pw, key_file=self.key_file.text().strip(), key_pass="", rdir=self.rdir.text().strip() or "digonto-sync")
        try:
            if mode == "server" and not Link.connected():
                raise VaultError("Press Connect first (the server is not connected).")
            if mode != "server" and not cfg["folder"]:
                raise VaultError("Choose the folder first.")
            self.setCursor(Qt.WaitCursor)
            self.err.setText(_t("Opening the vault ..."))
            QApplication.processEvents()
            where = make_store(cfg, email, self.ask_trust)
            self.vault = Vault.create(where, email, pw) if create else Vault.open(where, email, pw)
        except VaultError as e:
            self.err.setText(str(e))
            return
        except OSError as e:
            self.err.setText(f"Cannot use this location: {e}")
            return
        finally:
            self.unsetCursor()
        self.err.setText("")
        s = settings()
        s.setValue("email", email)
        s.setValue("mode", mode)
        try:
            save_vault_login({"email": email, "password": pw} if self.keep_pw.isChecked() else {})
        except OSError:
            pass
        if mode == "syncdrive":
            s.setValue("syncdrive_folder", cfg["folder"])
        elif mode == "folder":
            s.setValue("folder", cfg["folder"])
        self.signed_in.emit(self.vault)


    def reset(self, note=""):
        """show the form again (after signing out), with an optional message"""
        self.vault = None
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.err.setText("")
        self.auto = False
        if not self.keep_pw.isChecked():
            self.pw.setText("")


def load_shortcuts():
    cfg = settings()
    for k, v in DEFAULT_SHORTCUTS.items():
        val = cfg.value("shortcuts/" + k, v)
        SHORTCUTS[k] = val if isinstance(val, str) and val else v


class ShortcutDialog(QDialog):
    LABELS = (("copy", "Copy selected text"), ("paste", "Paste"), ("zoom_in", "Bigger font"), ("zoom_out", "Smaller font"))

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(_t("Terminal shortcuts"))
        f = QFormLayout(self)
        f.addRow(QLabel("Click a box and press the keys you want. The same on Linux, Windows and macOS\n"
                        "(on a Mac, Ctrl means the Cmd key). Ctrl+C with nothing selected still stops a running program."))
        self.edits = {}
        for k, label in self.LABELS:
            e = QKeySequenceEdit(QKeySequence(SHORTCUTS[k]))
            e.setMaximumSequenceLength(1)
            self.edits[k] = e
            f.addRow(label, e)
        row = QHBoxLayout()
        reset = QPushButton(_t("Defaults"))
        reset.clicked.connect(lambda: [self.edits[k].setKeySequence(QKeySequence(v)) for k, v in DEFAULT_SHORTCUTS.items()])
        ok = QPushButton(_t("Save"))
        ok.setDefault(True)
        ok.clicked.connect(self.save)
        row.addWidget(reset)
        row.addStretch(1)
        row.addWidget(ok)
        f.addRow(row)

    def save(self):
        cfg = settings()
        for k, e in self.edits.items():
            t = e.keySequence().toString(QKeySequence.PortableText) or DEFAULT_SHORTCUTS[k]
            SHORTCUTS[k] = t
            cfg.setValue("shortcuts/" + k, t)
        self.accept()


class HostDialog(QDialog):
    def __init__(self, parent, host=None):
        super().__init__(parent)
        self.setWindowTitle(_t("Server"))
        self.setMinimumWidth(520)
        self.h = dict(host or new_host())
        h = self.h
        f = QFormLayout(self)
        self.name = QLineEdit(h["name"])
        self.group = QLineEdit(h["group"])
        self.group.setPlaceholderText(_t("optional, e.g. Restaurants"))
        self.host = QLineEdit(h["host"])
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(int(h["port"] or 22))
        self.user = QLineEdit(h["user"])
        self.auth = QComboBox()
        self.auth.addItems(["Password", "Private key"])
        self.auth.setCurrentIndex(1 if h["auth"] == "key" else 0)
        self.pw = QLineEdit(h["password"])
        self.pw.setEchoMode(QLineEdit.Password)
        self.key = QPlainTextEdit(h["key"])
        self.key.setPlaceholderText(_t("-----BEGIN OPENSSH PRIVATE KEY----- ..."))
        self.key.setFixedHeight(90)
        kb = QPushButton(_t("Load key file ..."))
        kb.clicked.connect(self.load_key)
        self.kp = QLineEdit(h["key_pass"])
        self.kp.setEchoMode(QLineEdit.Password)
        self.cmd = QLineEdit(h["command"])
        self.cmd.setPlaceholderText(_t("optional, runs after login, e.g. cd /var/www"))
        self.note = QLineEdit(h["note"])
        f.addRow("Name", self.name)
        f.addRow("Group", self.group)
        f.addRow("Host / IP", self.host)
        f.addRow("Port", self.port)
        f.addRow("User", self.user)
        f.addRow("Login with", self.auth)
        f.addRow("Password", self.pw)
        f.addRow("Private key", self.key)
        f.addRow("", kb)
        f.addRow("Key passphrase", self.kp)
        f.addRow("Start command", self.cmd)
        self.jump = QComboBox()
        self.jump.addItem("(none - connect directly)", "")
        me = self.h.get("id")
        for x in sorted(parent.vault.hosts(), key=lambda z: z.get("name", "").lower()):
            if x["id"] != me:
                self.jump.addItem(x.get("name") or x["host"], x["id"])
        i = self.jump.findData(self.h.get("jump", ""))
        self.jump.setCurrentIndex(max(0, i))
        f.addRow("Jump host", self.jump)
        self.fwd = QPlainTextEdit(self.h.get("forwards", ""))
        self.fwd.setFixedHeight(66)
        self.fwd.setPlaceholderText("one rule per line, for example:\nL 8080:localhost:80      (this computer :8080 -> server's localhost:80)\n"
                                    "R 9000:localhost:3000   (server :9000 -> this computer :3000)\nD 1080                  (SOCKS5 proxy on this computer :1080)")
        f.addRow("Port forwarding", self.fwd)
        f.addRow("Note", self.note)
        self.err = QLabel("")
        self.err.setStyleSheet("color:#B00020")
        f.addRow(self.err)
        r = QHBoxLayout()
        ok = QPushButton(_t("Save"))
        ok.setDefault(True)
        ok.clicked.connect(self.save)
        c = QPushButton(_t("Cancel"))
        c.clicked.connect(self.reject)
        r.addStretch()
        r.addWidget(c)
        r.addWidget(ok)
        f.addRow(r)
        self.auth.currentIndexChanged.connect(self.toggle)
        self.toggle()

    def toggle(self):
        k = self.auth.currentIndex() == 1
        self.pw.setEnabled(not k)
        self.key.setEnabled(k)
        self.kp.setEnabled(k)

    def load_key(self):
        p, _ = QFileDialog.getOpenFileName(self, _t("Private key file"), os.path.expanduser("~/.ssh"))
        if p:
            try:
                self.key.setPlainText(open(p, encoding="utf-8").read())
            except (OSError, UnicodeDecodeError) as e:
                self.err.setText(f"Cannot read this file: {e}")

    def save(self):
        if not self.host.text().strip():
            self.err.setText(_t("Enter the host name or IP address."))
            return
        try:
            from sshkit import forward
            forward.parse(self.fwd.toPlainText())
        except ValueError as e:
            self.err.setText(str(e))
            return
        h = self.h
        h.update(name=self.name.text().strip() or self.host.text().strip(), group=self.group.text().strip(),
                 host=self.host.text().strip(), port=self.port.value(), user=self.user.text().strip(),
                 auth="key" if self.auth.currentIndex() == 1 else "password", password=self.pw.text(),
                 key=self.key.toPlainText().strip() + "\n" if self.key.toPlainText().strip() else "", key_pass=self.kp.text(),
                 command=self.cmd.text().strip(), note=self.note.text().strip(),
                 jump=self.jump.currentData() or "", forwards=self.fwd.toPlainText().strip())
        self.accept()


class SessionTab(QWidget):
    """one SSH connection: terminal, and the SFTP files beside it (SFTP button)"""
    changed = Signal()

    def __init__(self, win, host, vault=None):
        super().__init__()
        self.win, self.host = win, host
        self.vault = vault or win.vault
        self.guest = isinstance(self.vault, GuestVault)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.bar = QWidget()
        self.bar.setStyleSheet("background:#000;")
        top = QHBoxLayout(self.bar)
        top.setContentsMargins(12, 4, 8, 4)
        self.state = QLabel("")
        self.state.setStyleSheet("color:#9F8BB5; font-size:12px;")
        self.re = QPushButton(_t("Reconnect"))
        self.re.clicked.connect(self.stop_or_connect)
        self.retrying = False
        self.was_connected = False
        self.attempts = 0
        self.retry_timer = QTimer(self, singleShot=True, timeout=self.retry)
        self.re.setVisible(False)
        top.addWidget(self.state, 1)
        top.addWidget(self.re)
        v.addWidget(self.bar)
        # terminal and server files take turns in the same place (the SFTP button switches): the terminal keeps
        # its full size, so nothing in it gets cut, and the files open inside the window, not beside or on top
        self.split = QStackedWidget()
        v.addWidget(self.split, 1)
        self.files = None
        self._files_on = False
        self.files_box = fr.Solid()
        fb = QVBoxLayout(self.files_box)
        fb.setContentsMargins(10, 8, 10, 8)
        self.files_wait = QLabel(_t("Connecting ..."))
        self.files_wait.setObjectName("dgMuted")
        fb.addWidget(self.files_wait)
        self.session = self.term = None
        self.connect_now()

    def title(self):
        return self.host.get("name") or self.host["host"]

    def connect_now(self):
        """manual (re)connect: fresh terminal"""
        self.retrying = False
        self.retry_timer.stop()
        if self.session:
            self.session.close()
        if self.files is not None:
            self.files.setParent(None)
            self.files = None
            self.files_wait.setVisible(True)
        if self.term is not None:
            self.term.setParent(None)
        self.re.setVisible(False)
        self.term = TermView(Session(self.host, self.vault))
        self.split.insertWidget(0, self.term)
        if self.split.indexOf(self.files_box) < 0:
            self.split.addWidget(self.files_box)
        self.split.setCurrentWidget(self.files_box if self._files_on else self.term)
        self._start("Connecting ...")

    def _start(self, text):
        s = self.session = Session(self.host, self.vault)
        self.term.attach(s)
        s.status.connect(self.state.setText)
        s.ask_hostkey.connect(self.hostkey)
        s.connected.connect(self.on_connected)
        s.failed.connect(self.on_failed)
        s.closed.connect(self.on_closed)
        s.data.connect(self.win.terminal_busy)
        self.state.setText(text)
        cols, rows = self.term.sizes()
        s.start(cols, rows)
        self.changed.emit()

    def connected_now(self):
        return bool(self.session and self.session.alive)

    def files_shown(self):
        return self._files_on

    def show_files(self, on):
        self._files_on = bool(on)
        if on and self.connected_now():
            self.make_files()
        self.split.setCurrentWidget(self.files_box if on else self.term)
        if not on and self.term is not None:
            self.term.setFocus()
        self.changed.emit()

    # ---- the server went away (reboot, power off, network): keep trying every half second until it is back
    def lose(self, why):
        if self.retrying:
            return
        self.retrying = True
        self.attempts = 0
        self.term.screen.feed(f"\r\n\x1b[33m[{why} - reconnecting ...]\x1b[0m\r\n".encode())
        self.term.update()
        if self.files is not None:
            self.files.setParent(None)
            self.files = None
            self.files_wait.setText(_t("Reconnecting ..."))
            self.files_wait.setVisible(True)
        self.re.setText(_t("Stop trying"))
        self.re.setVisible(True)
        self.retry_timer.start(500)
        self.changed.emit()

    def retry(self):
        if not self.retrying:
            return
        self.attempts += 1
        self.state.setText(f"Server not reachable - reconnecting ... (try {self.attempts})")
        self._start(f"Server not reachable - reconnecting ... (try {self.attempts})")

    def stop_or_connect(self):
        if self.retrying:
            self.retrying = False
            self.retry_timer.stop()
            self.re.setText(_t("Reconnect"))
            self.state.setText(_t("Stopped. Press Reconnect to try again."))
        else:
            self.connect_now()

    def hostkey(self, hp, kind, fp, changed):
        keep = " (kept only until Digonto SSH closes - guest mode)" if self.guest else ""
        if changed:
            q = (f"<b>WARNING: the key of {hp} has changed.</b><br>This can mean someone is intercepting the connection, "
                 f"or the server was reinstalled.<br><br>New fingerprint ({kind}):<br><tt>{fp}</tt><br><br>Connect anyway?")
        else:
            q = (f"First connection to <b>{hp}</b>.<br>Server fingerprint ({kind}):<br><tt>{fp}</tt><br><br>"
                 f"Trust this server{keep}?")
        r = QMessageBox.question(self, _t("Server key"), q, QMessageBox.Yes | QMessageBox.No, QMessageBox.No if changed else QMessageBox.Yes)
        self.session.answer_hostkey(r == QMessageBox.Yes)

    def on_connected(self):
        if self.retrying:
            self.term.screen.feed(b"\x1b[32m[reconnected]\x1b[0m\r\n")
        self.retrying = False
        self.was_connected = True
        self.re.setText(_t("Reconnect"))
        self.re.setVisible(False)
        u = self.host.get("user")
        self.state.setText(f"Connected: {u + '@' if u else ''}{self.host['host']}")
        self.term.setFocus()
        if not self.guest:
            self.win.fill()
        if self._files_on:
            self.make_files()
        self.changed.emit()

    def make_files(self):
        """the SFTP files are built when they are first shown"""
        if self.files is not None or not self.connected_now():
            return
        self.files = FilesTab(self.session)
        self.files_wait.setVisible(False)
        self.files_box.layout().addWidget(self.files, 1)

    def on_failed(self, msg):
        fatal = msg.startswith("Login failed") or "Host key was not" in msg
        if (self.retrying or self.was_connected) and not fatal:
            if self.retrying:
                self.retry_timer.start(500)       # still down: try again in half a second
            else:
                self.lose("Connection lost")
            return
        self.retrying = False
        self.retry_timer.stop()
        self.re.setText(_t("Reconnect"))
        self.state.setText(f"<span style='color:{ERR}'>Could not connect: {msg}</span>")
        self.re.setVisible(True)
        self.files_wait.setText(_t("Not connected - press Reconnect."))
        self.changed.emit()

    def on_closed(self):
        if self.was_connected:
            self.lose("Connection lost")
        else:
            self.state.setText(_t("Session ended."))
            self.re.setVisible(True)
        self.changed.emit()

    def shutdown(self):
        self.retrying = False
        self.retry_timer.stop()
        if self.session:
            self.session.close()


class LocalTab(QWidget):
    """a terminal on this computer"""
    ended = Signal()
    changed = Signal()

    def __init__(self, win, cwd=None, command=None):
        super().__init__()
        self.win = win
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        self.session = LocalSession(cwd, command)
        self.term = TermView(self.session)
        v.addWidget(self.term)
        self.session.data.connect(self._data)
        self.session.closed.connect(self.ended.emit)
        self.session.failed.connect(self._failed)
        self._title = ""
        QTimer.singleShot(0, self._go)

    def _go(self):
        cols, rows = self.term.sizes()
        self.session.start(cols, rows)
        self.term.setFocus()

    def _data(self, _b):
        self.win.terminal_busy()
        t = self.term.screen.title
        if t != self._title:
            self._title = t
            self.changed.emit()

    def _failed(self, msg):
        self.term.screen.feed(f"\x1b[31m{msg}\x1b[0m\r\n".encode())
        self.term.update()

    def title(self):
        t = (self._title or "").strip()
        if not t:
            return "Local"
        return t if len(t) <= 28 else "…" + t[-27:]

    def connected_now(self):
        return False

    def files_shown(self):
        return False

    def cwd(self):
        return self.session.cwd_now()

    def shutdown(self):
        self.session.close()


def fr_scroll(layout):
    """a see-through scroll area around a layout (small windows can still reach everything)"""
    from PySide6.QtWidgets import QFrame, QScrollArea
    inner = QWidget()
    inner.setLayout(layout)
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setFrameShape(QFrame.NoFrame)
    sc.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
    box = QVBoxLayout()
    box.addStretch(1)
    box.addWidget(inner)
    box.addStretch(1)
    holder = QWidget()
    holder.setLayout(box)
    sc.setWidget(holder)
    return sc


# ------------------------------------------------------------------------------------------- left panels --
class GuestPanel(fr.GlassPanel):
    """guest mode: the Digonto SSH logo, the horizon animation, and Sign in"""
    sign_in = Signal()

    def __init__(self):
        super().__init__(border="right")
        self.setFixedWidth(210)
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 18, 14, 14)
        v.setSpacing(12)
        logo = QLabel()
        pm = QPixmap(os.path.join(HERE, "assets", "digonto-ssh-256.png"))
        if not pm.isNull():
            pm = pm.scaled(128, 128, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(2)
            logo.setPixmap(pm)
        logo.setAlignment(Qt.AlignCenter)
        v.addWidget(logo)
        name = QLabel(_t("Digonto SSH"))
        name.setAlignment(Qt.AlignCenter)
        name.setStyleSheet("font-weight:700; font-size:14px;")
        v.addWidget(name)
        self.horizon = HorizonView(still=fr.reduce_motion())
        v.addWidget(self.horizon, 1)
        lab = fr.section(_t("Guest mode"))
        lab.setAlignment(Qt.AlignCenter)
        v.addWidget(lab)
        hint = QLabel(_t("Nothing is saved. Sign in to keep your servers."))
        hint.setObjectName("dgMuted")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignCenter)
        hint.setStyleSheet("font-size:11px;")
        v.addWidget(hint)
        b = fr.primary(QPushButton(_t("Sign in")))
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(self.sign_in.emit)
        v.addWidget(b)


class LockedPanel(fr.GlassPanel):
    """account mode before signing in"""
    as_guest = Signal()

    def __init__(self):
        super().__init__(border="right")
        self.setFixedWidth(260)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 16, 16, 16)
        v.addWidget(fr.section(_t("Servers")))
        v.addStretch(1)
        ic = QLabel()
        ic.setPixmap(fr.stroke_icon(fr.GLYPH["lock"], 34, "#BBA6CF", 1.6).pixmap(34, 34))
        ic.setAlignment(Qt.AlignCenter)
        v.addWidget(ic)
        t = QLabel(_t("Sign in to see your saved servers"))
        t.setObjectName("dgMuted")
        t.setAlignment(Qt.AlignCenter)
        t.setWordWrap(True)
        v.addWidget(t)
        v.addStretch(1)
        b = QPushButton(_t("Work as guest instead"))
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(self.as_guest.emit)
        v.addWidget(b)


class ServersPanel(fr.GlassPanel):
    """signed in: your servers (search, groups), known hosts, add server, the account"""

    def __init__(self, win):
        super().__init__(border="right")
        self.win = win
        self.setFixedWidth(270)
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 12, 12, 12)
        v.setSpacing(8)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)       # no thin white base line beside the tabs (macOS draws one)
        v.addWidget(self.tabs, 1)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 8, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText(_t("Search servers ..."))
        self.search.addAction(fr.stroke_icon(fr.GLYPH["search"], 16, "#BBA6CF"), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(win.fill)
        lv.addWidget(self.search)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(2)                 # name | IP (right), like the prototype
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(0)
        self.tree.setItemsExpandable(False)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.setIconSize(QSize(14, 14))
        self.tree.setStyleSheet("/*dg-keep*/ QTreeWidget { background: transparent; border: 0; outline: 0; font-size: 13px; }"
                                " QTreeWidget::item { padding: 7px 4px; color: #F3EAF7; }"
                                " QTreeWidget::item:selected { background: rgba(255,179,71,0.16); color: #FFD08A; }"
                                " QTreeWidget::item:hover:!selected { background: rgba(255,255,255,0.06); }"
                                " QTreeWidget::item:selected:first { border-top-left-radius: 8px; border-bottom-left-radius: 8px; }"
                                " QTreeWidget::item:selected:last { border-top-right-radius: 8px; border-bottom-right-radius: 8px; }")
        self.tree.itemDoubleClicked.connect(lambda it, _c: win.connect_item(it))
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.context)
        lv.addWidget(self.tree, 1)
        row = QHBoxLayout()
        add = QPushButton(_t("  Add server"))
        add.setIcon(fr.stroke_icon(fr.GLYPH["plus"], 16))
        add.setCursor(Qt.PointingHandCursor)
        add.clicked.connect(win.add)
        row.addWidget(add, 1)
        ed = fr.tool_button(fr.stroke_icon(fr.GLYPH["pen"], 16), "Edit the selected server")
        ed.clicked.connect(win.edit)
        de = fr.tool_button(fr.stroke_icon(fr.GLYPH["trash"], 16), "Delete the selected server")
        de.clicked.connect(win.delete)
        row.addWidget(ed)
        row.addWidget(de)
        lv.addLayout(row)
        self.tabs.addTab(left, _t("Servers"))
        known_tab = QWidget()
        kv = QVBoxLayout(known_tab)
        kv.setContentsMargins(0, 8, 0, 0)
        kl = QLabel(_t("Servers you trusted. Remove one and you are asked to trust it again the next time you connect."))
        kl.setWordWrap(True)
        kl.setObjectName("dgMuted")
        kv.addWidget(kl)
        self.known = QTreeWidget()
        self.known.setRootIsDecorated(False)
        self.known.setHeaderLabels([_t("Server (host:port)"), "Fingerprint"])
        self.known.setSelectionMode(QTreeWidget.ExtendedSelection)
        self.known.setColumnWidth(0, 140)
        kv.addWidget(self.known, 1)
        kb = QPushButton(_t("Remove selected"))
        kb.clicked.connect(win.forget_known)
        kv.addWidget(kb)
        self.tabs.addTab(known_tab, _t("Known hosts"))
        # the account chip
        chip = QWidget()
        chip.setStyleSheet("QWidget#chip { background: rgba(255,255,255,0.06); border-radius: 10px; }")
        chip.setObjectName("chip")
        chip.setAttribute(Qt.WA_StyledBackground, True)
        ch = QHBoxLayout(chip)
        ch.setContentsMargins(10, 8, 6, 8)
        self.avatar = QLabel("")
        self.avatar.setFixedSize(30, 30)
        self.avatar.setAlignment(Qt.AlignCenter)
        self.avatar.setStyleSheet(f"border-radius:15px; font-weight:700; color:{fr.INK};"
                                  f"background:qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 {fr.PINK}, stop:1 {fr.SUN});")
        ch.addWidget(self.avatar)
        cv = QVBoxLayout()
        cv.setSpacing(0)
        self.who = QLabel("")
        self.who.setStyleSheet("font-size:12px; font-weight:600;")
        self.sync = QLabel("")
        self.sync.setStyleSheet("font-size:11px; color:#BBA6CF;")
        self.who.setMinimumWidth(10)
        self.sync.setMinimumWidth(10)
        cv.addWidget(self.who)
        cv.addWidget(self.sync)
        ch.addLayout(cv, 1)
        self.acc = fr.tool_button(fr.stroke_icon(fr.GLYPH["user"], 16), "Account: password, sync file, sign out")
        self.acc.clicked.connect(lambda: win.account_menu(self.acc))
        ch.addWidget(self.acc)
        out = fr.tool_button(fr.stroke_icon(fr.GLYPH["signout"], 16), "Sign out")
        out.clicked.connect(lambda: win.sign_out(""))
        ch.addWidget(out)
        v.addWidget(chip)

    def context(self, pos):
        it = self.tree.itemAt(pos)
        if it is None or not it.data(0, Qt.UserRole):
            return
        self.tree.setCurrentItem(it)
        m = QMenu(self)
        m.addAction(_t("Connect"), lambda: self.win.connect_item(it))
        m.addAction(_t("Edit ..."), self.win.edit)
        m.addSeparator()
        m.addAction(_t("Delete ..."), self.win.delete)
        m.exec(self.tree.viewport().mapToGlobal(pos))


# -------------------------------------------------------------------------------------- the start choice --
class Choice(QPushButton):
    """a big choice button: icon, title, one line of text"""

    def __init__(self, glyph, title, text, main=False):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setObjectName("dgChoice")
        self.setMinimumHeight(92)
        h = QHBoxLayout(self)
        h.setContentsMargins(18, 14, 18, 14)
        h.setSpacing(16)
        ic = QLabel()
        ic.setFixedSize(48, 48)
        ic.setAlignment(Qt.AlignCenter)
        col = fr.INK if main else fr.AMBER
        ic.setPixmap(fr.stroke_icon(fr.GLYPH[glyph], 26, col).pixmap(26, 26))
        ic.setStyleSheet("border-radius:12px; background:" + ("rgba(42,18,65,0.14)" if main else "rgba(255,179,71,0.16)") + ";")
        h.addWidget(ic)
        v = QVBoxLayout()
        v.setSpacing(3)
        t = QLabel(title)
        t.setStyleSheet(f"font-size:16px; font-weight:{700 if main else 600}; color:{fr.INK if main else fr.TEXT};")
        d = QLabel(text)
        d.setWordWrap(True)
        d.setStyleSheet(f"font-size:13px; color:{'#3A1A52' if main else '#D9C8E6'};")
        for x in (ic, t, d):
            x.setAttribute(Qt.WA_TransparentForMouseEvents)
        v.addWidget(t)
        v.addWidget(d)
        h.addLayout(v, 1)
        if main:
            self.setStyleSheet(f"QPushButton {{ min-height: 92px; padding: 0; border-radius: 16px; border: 1px solid {fr.PINK}; text-align: left;"
                               f"background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 {fr.PINK}, stop:1 {fr.SUN}); }}"
                               "QPushButton:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #FF86A1, stop:1 #FFC273); }")
        else:
            self.setStyleSheet("QPushButton { min-height: 92px; padding: 0; border-radius: 16px; border: 1px solid rgba(255,255,255,0.16);"
                               "background: rgba(255,255,255,0.08); text-align: left; }"
                               "QPushButton:hover { background: rgba(255,255,255,0.13); }")


class StartChoice(QWidget):
    """the popup over the window: Work as guest / Work with account (+ remember)"""
    chosen = Signal(str, bool)

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, False)
        parent.installEventFilter(self)
        self.card = QWidget(self)
        self.card.setFixedWidth(520)
        v = QVBoxLayout(self.card)
        v.setContentsMargins(32, 28, 32, 26)
        v.setSpacing(14)
        logo = QLabel()
        pm = QPixmap(os.path.join(HERE, "assets", "digonto-ssh-128.png"))
        if not pm.isNull():
            pm = pm.scaled(112, 112, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(2)
            logo.setPixmap(pm)
        logo.setAlignment(Qt.AlignCenter)
        v.addWidget(logo)
        t = QLabel(_t("How do you want to work?"))
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("font-size:22px; font-weight:700;")
        v.addWidget(t)
        s = QLabel(_t("You can switch at any time from the left panel."))
        s.setAlignment(Qt.AlignCenter)
        s.setStyleSheet("font-size:13px; color:#D9C8E6;")
        v.addWidget(s)
        v.addSpacing(4)
        g = Choice("terminal", "Work as guest",
                   "Plain terminal right now. No login, nothing saved. Open new tabs and connect to any IP.")
        a = Choice("user", "Work with account",
                   "Your saved servers from the encrypted vault (own server, SyncDrive or Dropbox).", main=True)
        v.addWidget(g)
        v.addWidget(a)
        self.remember = QCheckBox(_t("Remember my choice and don't ask again"))
        self.remember.setStyleSheet("color:#D9C8E6;")
        v.addWidget(self.remember)
        g.clicked.connect(lambda: self.chosen.emit("guest", self.remember.isChecked()))
        a.clicked.connect(lambda: self.chosen.emit("account", self.remember.isChecked()))
        self.card.adjustSize()

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Resize:
            self.setGeometry(obj.rect())
        return False

    def showEvent(self, e):
        super().showEvent(e)
        self.setGeometry(self.parentWidget().rect())
        self._place()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place()

    def _place(self):
        self.card.adjustSize()
        self.card.move((self.width() - self.card.width()) // 2, max(10, (self.height() - self.card.height()) // 2))

    def paintEvent(self, _):
        from PySide6.QtGui import QPainterPath
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(10, 6, 30, 120))
        r = QRectF(self.card.geometry()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 20, 20)
        p.fillPath(path, QColor(40, 22, 64))          # fully solid: nothing behind shows through
        p.setPen(QPen(QColor(255, 255, 255, 46), 1))
        p.drawPath(path)


# ------------------------------------------------------------------------------------------- the window --
class Main(QMainWindow):
    def __init__(self, opts):
        super().__init__()
        self.opts = opts
        self.vault = None
        self.guest_vault = GuestVault()
        self.mode = None
        self.setWindowTitle(APP_NAME)
        self.icon = ui.app_icon(HERE, "digonto-ssh")
        self.setWindowIcon(self.icon)
        ui.fit_window(self, 1240, 780)

        body = QWidget()
        bh = QHBoxLayout(body)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.setSpacing(0)
        self.left = QStackedWidget()
        self.guest_panel = GuestPanel()
        self.guest_panel.sign_in.connect(lambda: self.set_mode("account"))
        self.locked_panel = LockedPanel()
        self.locked_panel.as_guest.connect(lambda: self.set_mode("guest"))
        self.servers = ServersPanel(self)
        for w in (self.guest_panel, self.locked_panel, self.servers):
            self.left.addWidget(w)
        self.left.currentChanged.connect(lambda *_: self.left.setFixedWidth(self.left.currentWidget().width()))
        bh.addWidget(self.left)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)
        tool = self.tool = fr.GlassPanel(border="bottom")
        tool.setFixedHeight(48)
        th = QHBoxLayout(tool)
        th.setContentsMargins(10, 0, 10, 0)
        th.setSpacing(0)                            # the + sits right after the last tab, like one more tab
        self.bar = QTabBar()
        self.bar.setObjectName("dgTerms")
        self.bar.setProperty("dg_tab_top", 10)      # the tabs start 10 px down (margin-top): the x keeps its gap
        self.bar.setDrawBase(False)
        self.bar.setExpanding(False)
        self.bar.setTabsClosable(False)             # our own x in the tab's top-right corner (CornerClose)
        self.bar.setMovable(True)
        self.bar.setElideMode(Qt.ElideMiddle)
        self.bar.setFocusPolicy(Qt.NoFocus)
        fr.snug_tabs(self.bar)
        self.bar.setStyleSheet(
            "QTabBar#dgTerms::tab { margin-top: 10px; margin-right: 4px; padding: 1px 2px 1px 12px; min-width: 60px; max-width: 220px;"
            " border: 1px solid rgba(255,255,255,0.20); border-bottom: 0;"
            " border-top-left-radius: 8px; border-top-right-radius: 8px; }"
            "QTabBar#dgTerms::tab:selected { background: #000000; color: #F3EAF7; border-color: rgba(255,255,255,0.26); }")
        self.bar.currentChanged.connect(self._tab_changed)
        self.bar.tabCloseRequested.connect(self.close_tab)
        th.addWidget(self.bar, 0, Qt.AlignBottom)
        self.plus = fr.new_tab_button(self.plus_menu, "New tab: local terminal or connect to a server")
        th.addWidget(self.plus, 0, Qt.AlignBottom)
        th.addSpacing(0)
        th.addStretch(1)
        self.sftp = fr.tool_button(fr.stroke_icon(fr.GLYPH["folder"], 16, fr.AMBER_LIGHT), "Files on the server (SFTP)", " SFTP")
        self.sftp.setCheckable(True)
        self.sftp.clicked.connect(self.toggle_sftp)
        th.addWidget(self.sftp)
        th.addSpacing(6)
        self.gear = fr.gear_button("Settings")
        self.gear.clicked.connect(self.gear_menu)
        th.addWidget(self.gear)
        rv.addWidget(tool)

        self.right = QStackedWidget()
        self.pages = QStackedWidget()               # one page per tab (terminals: solid black)
        self.empty = self._empty_page()
        self.login = None                           # made when it is first needed (it may sign in on its own)
        self.right.addWidget(self.pages)
        self.right.addWidget(self.empty)
        self.right.currentChanged.connect(lambda *_: self.tool.setVisible(self.right.currentWidget() is not self.login))
        rv.addWidget(self.right, 1)
        bh.addWidget(right, 1)
        self.body = body
        self.setCentralWidget(body)
        self.frame = fr.Frame(self, APP_NAME, self.icon, menus_elsewhere=True)   # all commands are in the gear too
        self._menus()
        self._shortcuts()

        self.timer = QTimer(self, interval=15000, timeout=self.poll)
        self.chooser = None
        start = opts.get("mode")
        if not start:
            start = settings().value("start_mode", "ask")
        if start not in ("guest", "account"):
            self.set_mode("guest", open_tab=False)
            self.ask_start()
        else:
            self.set_mode(start)

    # ---- pieces
    def _empty_page(self):
        w = fr.Solid()
        v = QVBoxLayout(w)
        v.addStretch(1)
        ic = QLabel()
        ic.setPixmap(fr.stroke_icon(fr.GLYPH["server"], 44, "#8F7AA8", 1.4).pixmap(44, 44))
        ic.setAlignment(Qt.AlignCenter)
        v.addWidget(ic)
        t = QLabel(_t("Double-click a server on the left to connect"))
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("font-size:16px; font-weight:600;")
        v.addWidget(t)
        s = QLabel(_t("or press + for a local terminal or a quick connection to any address"))
        s.setAlignment(Qt.AlignCenter)
        s.setObjectName("dgMuted")
        v.addWidget(s)
        row = QHBoxLayout()
        row.addStretch(1)
        a = fr.primary(QPushButton(_t("Add server")))
        a.clicked.connect(self.add)
        b = QPushButton(_t("Local terminal"))
        b.clicked.connect(lambda: self.new_local())
        row.addWidget(a)
        row.addWidget(b)
        row.addStretch(1)
        v.addSpacing(10)
        v.addLayout(row)
        v.addStretch(2)
        return w

    def _menus(self):
        mb = self.menuBar()
        f = mb.addMenu(_t("File"))
        f.addAction(_t("New Tab"), lambda: self.new_local(), QKeySequence("Ctrl+Shift+T"))
        f.addAction(_t("New Window"), self.new_window, QKeySequence("Ctrl+Shift+N"))
        f.addAction(_t("Connect to Server ..."), self.quick_dialog)
        self.act_add = f.addAction(_t("Add Server ..."), self.add)
        f.addSeparator()
        f.addAction(_t("Close Tab"), lambda: self.close_tab(self.bar.currentIndex()), QKeySequence("Ctrl+Shift+W"))
        f.addAction(_t("Quit"), self.close, QKeySequence.Quit)
        e = mb.addMenu(_t("Edit"))
        e.addAction(_t("Copy"), lambda: self._term() and self._term().copy())
        e.addAction(_t("Paste"), lambda: self._term() and self._term().paste())
        e.addSeparator()
        e.addAction(_t("Terminal Shortcuts ..."), lambda: ShortcutDialog(self).exec())
        v = mb.addMenu(_t("View"))
        v.addAction(_t("Bigger Text"), lambda: self._term() and self._term().zoom(1))
        v.addAction(_t("Smaller Text"), lambda: self._term() and self._term().zoom(-1))
        v.addSeparator()
        v.addAction(_t("Terminal Colours and Font ..."), self.terminal_settings)
        v.addAction(_t("Files on the Server (SFTP)"), lambda: (self.sftp.isEnabled() and self.sftp.click()))
        h = mb.addMenu(_t("Help"))
        h.addAction(_t("About Digonto SSH"), self.about)
        for menu in (f, e, v, h):                   # shortcuts also work when the menus live in the top bar
            for a in menu.actions():
                if not a.shortcut().isEmpty():
                    self.addAction(a)

    def _shortcuts(self):
        for seq, fn in (("Ctrl+PgDown", lambda: self._step(1)), ("Ctrl+PgUp", lambda: self._step(-1))):
            QShortcut(QKeySequence(seq), self, activated=fn)

    def _step(self, d):
        n = self.bar.count()
        if n:
            self.bar.setCurrentIndex((self.bar.currentIndex() + d) % n)

    def _term(self):
        w = self.current_tab()
        return getattr(w, "term", None)

    # ---- modes
    def set_mode(self, mode, open_tab=True):
        self.mode = mode
        if mode == "guest":
            self.frame.set_subtitle("·  Guest")
            self.left.setCurrentWidget(self.guest_panel)
            self.act_add.setEnabled(False)
            if self.bar.count() == 0 and open_tab:
                self.new_local(self.opts.get("cwd"), self.opts.get("command"))
            self._show_right()
        else:
            self.frame.set_subtitle("·  Account")
            self.act_add.setEnabled(self.vault is not None)
            if self.vault is None:
                self._ensure_login()
                self.left.setCurrentWidget(self.locked_panel)
                self.right.setCurrentWidget(self.login)
            else:
                self.left.setCurrentWidget(self.servers)
                self._show_right()
        self.left.setFixedWidth(self.left.currentWidget().width())
        self._update_buttons()
        self.guest_panel.horizon.sync()

    def _ensure_login(self):
        if self.login is None:
            self.login = LoginPanel(auto=True)
            self.login.signed_in.connect(self.signed_in)
            self.right.addWidget(self.login)

    def _show_right(self):
        if self.mode == "account" and self.vault is None:
            self.right.setCurrentWidget(self.login)
        elif self.bar.count():
            self.right.setCurrentWidget(self.pages)
        else:
            self.right.setCurrentWidget(self.empty)

    def ask_start(self):
        self.chooser = StartChoice(self.body)
        self.chooser.setGeometry(self.body.rect())
        # the empty page's text must not show through the card (the glass window is see-through on macOS)
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        fx = QGraphicsOpacityEffect(self.right)
        fx.setOpacity(0.0)
        self.right.setGraphicsEffect(fx)
        self.chooser.chosen.connect(self.start_chosen)
        self.chooser.show()
        self.chooser.raise_()

    def start_chosen(self, mode, remember):
        if self.chooser is None:                 # a second click (double-click) on the start card: already chosen
            return
        if remember:
            settings().setValue("start_mode", mode)
        self.chooser.hide()
        self.chooser.deleteLater()
        self.chooser = None
        self.right.setGraphicsEffect(None)
        self.set_mode(mode)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.chooser is not None:
            self.chooser.setGeometry(self.body.rect())

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() in (QEvent.ActivationChange, QEvent.WindowStateChange):
            self.guest_panel.horizon.sync()

    def terminal_busy(self, *_):
        if self.mode == "guest":
            self.guest_panel.horizon.poke_busy()

    # ---- sign in / out
    def signed_in(self, vault):
        self.vault = vault
        self.servers.search.clear()
        self.fill()
        self.timer.start()
        self.set_mode("account")

    def sign_out(self, note=""):
        self.timer.stop()
        for i in range(self.bar.count() - 1, -1, -1):
            w = self.bar.tabData(i)
            if isinstance(w, SessionTab) and not w.guest:
                self.close_tab(i, keep_open=True)
        self.vault = None
        self._ensure_login()
        self.login.reset(note)
        self.set_mode("account")

    # ---- tabs
    def current_tab(self):
        i = self.bar.currentIndex()
        return self.bar.tabData(i) if i >= 0 else None

    def add_tab(self, w, title):
        self.pages.addWidget(w)
        i = self.bar.addTab(title)
        self.bar.setTabData(i, w)
        self.bar.setTabButton(i, QTabBar.RightSide, fr.CornerClose(lambda _=False, w=w: self.close_tab(self._index_of(w))))
        self.bar.setTabToolTip(i, title)
        self.bar.setTabIcon(i, self._tab_icon(w))
        w.changed.connect(lambda w=w: self._tab_updated(w))
        self.bar.setCurrentIndex(i)
        self.pages.setCurrentWidget(w)
        self._show_right()
        self._update_buttons()
        return w

    def _index_of(self, w):
        for i in range(self.bar.count()):
            if self.bar.tabData(i) is w:
                return i
        return -1

    def _tab_icon(self, w):
        """like the prototype: >_ for a local terminal, a green dot for a connected server (grey when not)"""
        if isinstance(w, LocalTab):
            return fr.stroke_icon("M5 8l4 4-4 4M12 17h7", 14, fr.AMBER, 2.0)
        on = w.connected_now() if hasattr(w, "connected_now") else False
        pm = QPixmap(28, 28)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#3BD16F" if on else "#7E6F96"))
        p.drawEllipse(9, 9, 10, 10)
        p.end()
        pm.setDevicePixelRatio(2)
        return QIcon(pm)

    def _tab_updated(self, w):
        i = self._index_of(w)
        if i >= 0:
            self.bar.setTabText(i, w.title())
            self.bar.setTabIcon(i, self._tab_icon(w))
        if isinstance(w, SessionTab) and self.vault is not None:
            on = w.connected_now()
            if getattr(w, "_dg_live", None) != on:       # only when the connection state changes
                w._dg_live = on
                self.fill()
        if w is self.current_tab():
            self._update_buttons()

    def _tab_changed(self, i):
        w = self.bar.tabData(i) if i >= 0 else None
        if w is not None:
            self.pages.setCurrentWidget(w)
            t = getattr(w, "term", None)
            if t is not None:
                QTimer.singleShot(0, t.setFocus)
        self._update_buttons()

    def _update_buttons(self):
        w = self.current_tab()
        ssh = isinstance(w, SessionTab)
        self.sftp.setEnabled(ssh and w.connected_now())
        self.sftp.setChecked(bool(ssh and w.files_shown()))
        self.sftp.setToolTip(_t("Files on the server (SFTP)") if ssh else "SFTP works in SSH tabs (connect to a server with +)")

    def toggle_sftp(self, on):
        w = self.current_tab()
        if isinstance(w, SessionTab):
            w.show_files(on)
        self._update_buttons()

    def close_tab(self, i, keep_open=False):
        if i < 0 or i >= self.bar.count():
            return
        w = self.bar.tabData(i)
        if w is not None:
            w.shutdown()
            self.pages.removeWidget(w)
            w.deleteLater()
        self.bar.removeTab(i)
        if self.bar.count() == 0 and self.mode == "guest" and not keep_open:
            self.close()                    # like a terminal: the last tab closed = the window closes
            return
        self._show_right()
        self._update_buttons()

    def new_local(self, cwd=None, command=None):
        if cwd is None:
            cur = self.current_tab()
            cwd = cur.cwd() if isinstance(cur, LocalTab) else None
        t = LocalTab(self, cwd, command)
        t.ended.connect(lambda t=t: self.close_tab(self._index_of(t)))
        return self.add_tab(t, "Local")

    def new_window(self):
        args = ["--guest"] if self.mode == "guest" else ["--account"]
        relaunch(args)

    def plus_menu(self):
        m = QMenu(self)
        m.addAction(fr.stroke_icon(fr.GLYPH["terminal"], 16, fr.AMBER), "Local terminal\tCtrl+Shift+T", lambda: self.new_local())
        m.addSeparator()
        box = QWidget()
        bv = QVBoxLayout(box)
        bv.setContentsMargins(10, 6, 10, 8)
        lab = QLabel(_t("Connect to server"))
        lab.setStyleSheet("font-size:12px; font-weight:600; color:#C9B6DA;")
        bv.addWidget(lab)
        row = QHBoxLayout()
        ed = QLineEdit()
        ed.setPlaceholderText(_t("user@host:port"))
        ed.setMinimumWidth(230)
        go = fr.primary(QPushButton(_t("Connect")))
        row.addWidget(ed, 1)
        row.addWidget(go)
        bv.addLayout(row)
        note = QLabel(_t("Password or key is asked next.") + (" Nothing is saved in guest mode." if self.mode == "guest" else ""))
        note.setStyleSheet("font-size:11px; color:#8F7AA8;")
        bv.addWidget(note)
        wa = QWidgetAction(m)
        wa.setDefaultWidget(box)
        m.addAction(wa)

        def run():
            text = ed.text()
            m.close()
            QTimer.singleShot(0, lambda: self.quick_connect(text))
        go.clicked.connect(run)
        ed.returnPressed.connect(run)
        if self.vault is not None and self.servers.tree.currentItem() is not None and self.current():
            m.addSeparator()
            h = self.current()
            m.addAction(fr.stroke_icon(fr.GLYPH["server"], 16), f"Open {h['name']}",
                        lambda: self.connect_item(self.servers.tree.currentItem()))
        QTimer.singleShot(0, ed.setFocus)
        m.exec(self.plus.mapToGlobal(self.plus.rect().bottomLeft()))

    def quick_dialog(self):
        text, ok = QInputDialog.getText(self, _t("Connect to server"), "Address (user@host:port):")
        if ok:
            self.quick_connect(text)

    def quick_connect(self, text):
        t = parse_target(text)
        if t is None:
            if (text or "").strip():
                QMessageBox.warning(self, APP_NAME, "Write the address like  user@host  or  user@host:2222")
            return
        if not t["user"]:
            u, ok = QInputDialog.getText(self, _t("Connect to server"), f"User name on {t['host']}:")
            if not ok or not u.strip():
                return
            t["user"] = u.strip()
        pw, ok = QInputDialog.getText(self, _t("Connect to server"),
                                      f"Password for {t['user']}@{t['host']}\n(leave empty to use your SSH key / agent):",
                                      QLineEdit.Password)
        if not ok:
            return
        vault = self.vault if (self.mode == "account" and self.vault is not None) else self.guest_vault
        h = new_host(name=f"{t['user']}@{t['host']}", host=t["host"], port=t["port"], user=t["user"],
                     auth="password", password=pw)
        tab = SessionTab(self, h, vault)
        self.add_tab(tab, tab.title())

    # ---- hosts (account)
    def fill(self, *_):
        if self.vault is None:
            return
        tree, known = self.servers.tree, self.servers.known
        q = self.servers.search.text().strip().lower()
        tree.clear()
        groups = {}
        live = set()                                  # servers with a connected tab: green dot
        for i in range(self.bar.count()):
            t = self.bar.tabData(i)
            if isinstance(t, SessionTab) and t.connected_now():
                live.add(t.host.get("id"))
        for h in self.vault.hosts():
            if q and q not in (h["name"] + h["host"] + h["group"] + h["user"]).lower():
                continue
            g = h.get("group") or ""
            parent = tree.invisibleRootItem()
            if g:
                if g not in groups:
                    groups[g] = QTreeWidgetItem([g.upper()])
                    groups[g].setFlags(Qt.ItemIsEnabled)
                    f = groups[g].font(0)
                    f.setPointSizeF(f.pointSizeF() * 0.85)
                    f.setBold(True)
                    groups[g].setFont(0, f)
                    groups[g].setForeground(0, QColor("#BBA6CF"))
                    tree.addTopLevelItem(groups[g])
                    groups[g].setFirstColumnSpanned(True)
                parent = groups[g]
            it = QTreeWidgetItem([h["name"], h["host"]])
            it.setToolTip(0, f"{h['user']}@{h['host']}:{h['port']}" if h["user"] else f"{h['host']}:{h['port']}")
            it.setIcon(0, self._dot(h["id"] in live))
            it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            it.setForeground(1, QColor("#BBA6CF"))
            f1 = it.font(1)
            f1.setPointSizeF(f1.pointSizeF() * 0.85)
            it.setFont(1, f1)
            it.setData(0, Qt.UserRole, h["id"])
            parent.addChild(it)
        tree.expandAll()
        known.clear()
        for hp, fp in self.vault.known_all():
            known.addTopLevelItem(QTreeWidgetItem([hp, fp]))
        self.servers.tabs.setTabText(1, f"Known hosts ({known.topLevelItemCount()})")
        n = len(self.vault.data["hosts"])
        self.servers.avatar.setText((self.vault.email[:1] or "?").upper())
        who = self.vault.email or "Signed in"
        self.servers.who.setText(_t("Signed in"))
        self.servers.who.setToolTip(f"{who}\nVault: {self.vault.path}")
        self.servers.sync.setText(_t("Vault synced"))
        self.servers.sync.setToolTip(f"{n} server{'s' if n != 1 else ''} in the vault")

    def _dot(self, on):
        pm = QPixmap(28, 28)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#3BD16F" if on else "#7E6F96"))
        p.drawEllipse(8, 8, 12, 12)
        p.end()
        pm.setDevicePixelRatio(2)
        return QIcon(pm)

    def current(self, item=None):
        if self.vault is None:
            return None
        it = item or self.servers.tree.currentItem()
        hid = it.data(0, Qt.UserRole) if it else None
        return self.vault.data["hosts"].get(hid) if hid else None

    def save_guard(self, fn):
        try:
            fn()
            return True
        except WrongPassword:
            self.sign_out("The password was changed on another computer. Please sign in again.")
        except (VaultError, OSError) as e:
            QMessageBox.critical(self, APP_NAME, f"Could not save to the sync folder.\n\n{e}")
        return False

    def add(self):
        if self.vault is None:
            self.set_mode("account")
            return
        d = HostDialog(self)
        if d.exec() == QDialog.Accepted:
            self.save_guard(lambda: self.vault.put(d.h))
            self.fill()

    def edit(self):
        h = self.current()
        if not h:
            return
        d = HostDialog(self, h)
        if d.exec() == QDialog.Accepted:
            self.save_guard(lambda: self.vault.put(d.h))
            self.fill()

    def delete(self):
        h = self.current()
        if h and QMessageBox.question(self, APP_NAME, f"Delete '{h['name']}' on all your computers?") == QMessageBox.Yes:
            self.save_guard(lambda: self.vault.delete(h["id"]))
            self.fill()

    def forget_known(self):
        items = self.servers.known.selectedItems()
        if not items:
            QMessageBox.information(self, APP_NAME, "Select one or more servers first.")
            return
        if QMessageBox.question(self, APP_NAME, f"Remove {len(items)} server(s) from known hosts on all your computers?") != QMessageBox.Yes:
            return
        self.save_guard(lambda: [self.vault.forget(i.text(0)) for i in items])
        self.fill()

    def connect_item(self, item):
        h = self.current(item)
        if not h:
            return
        tab = SessionTab(self, h, self.vault)
        self.add_tab(tab, tab.title())

    # ---- sync + account
    def poll(self):
        if self.vault is None:
            return
        try:
            if self.vault.changed_on_disk() and self.vault.refresh():
                self.fill()
        except WrongPassword:
            self.sign_out("The password was changed on another computer. Please sign in again.")
        except Exception:  # noqa: BLE001
            pass

    def gear_menu(self):
        m = QMenu(self)
        m.addAction(_t("Terminal colours and font ..."), self.terminal_settings)
        m.addAction(_t("Terminal shortcuts ..."), lambda: ShortcutDialog(self).exec())
        st = m.addMenu(_t("When Digonto SSH starts"))
        cur = settings().value("start_mode", "ask")
        for key, label in (("ask", "Ask me"), ("guest", "Work as guest"), ("account", "Work with account")):
            a = st.addAction(label, lambda k=key: settings().setValue("start_mode", k))
            a.setCheckable(True)
            a.setChecked(cur == key)
        m.addSeparator()
        if self.mode == "guest":
            m.addAction(_t("Sign in to your account ..."), lambda: self.set_mode("account"))
        else:
            m.addAction(_t("Work as guest"), lambda: self.set_mode("guest"))
        if self.vault is not None:
            m.addAction(_t("Account ..."), lambda: self.account_menu(self.gear))
        m.addSeparator()
        m.addAction(_t("About Digonto SSH"), self.about)
        m.exec(self.gear.mapToGlobal(self.gear.rect().bottomRight()) - QPoint(m.sizeHint().width(), 0))

    def terminal_settings(self):
        from sshkit.termsettings import TermSettingsDialog
        d = TermSettingsDialog(self)
        if d.exec() != QDialog.Accepted:
            return
        _name, fam, pt = d.result_choice
        for i in range(self.bar.count()):
            w = self.bar.tabData(i)
            t = getattr(w, "term", None)
            if t is not None:
                t.set_font(fam, pt)
                t.update()

    def account_menu(self, anchor=None):
        if self.vault is None:
            return
        m = QMenu(self)
        a1 = m.addAction(_t("Change password ..."))
        a3 = m.addAction(_t("Show sync file location"))
        m.addSeparator()
        a2 = m.addAction(_t("Sign out"))
        r = m.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()) if anchor else self.cursor().pos())
        if r == a1:
            p, ok = QInputDialog.getText(self, _t("Change password"), "New password (min. 8 characters)\nUse it on your other computers next time:",
                                         QLineEdit.Password)
            if ok:
                try:
                    self.vault.change_password(p)
                    QMessageBox.information(self, APP_NAME, "Password changed. Other computers must sign in again with the new password.")
                except VaultError as e:
                    QMessageBox.warning(self, APP_NAME, str(e))
        elif r == a2:
            self.sign_out("")
        elif r == a3:
            QMessageBox.information(self, APP_NAME, self.vault.path)

    def about(self):
        fr.about_window(
            self, APP_NAME, __version__,
            "<p>SSH terminal, SFTP files and the terminal of this computer - for Digonto OS, Ubuntu, Debian, macOS and Windows.</p>"
            "<p><b>Guest mode:</b> a plain terminal and quick connections to any address. Nothing is saved; server "
            "fingerprints are kept only until the program closes.</p>"
            "<p><b>Account:</b> your servers, passwords and keys are saved in one encrypted file (AES-256-GCM, key from your "
            "password with scrypt) in the folder you chose, for example your SyncDrive. The same e-mail, password and folder "
            "on another computer shows the same servers. Nothing is sent to any server of ours.</p>"
            "<p>Built with: Qt for Python (PySide6-Essentials), Paramiko (SSH/SFTP) and cryptography - all locked with SHA-256 hashes.</p>"
            "<p>Also included: mouse in terminal programs (hold Shift to select text instead), port forwarding (L/R/D) and jump hosts.</p>", self.icon)

    def closeEvent(self, e):
        for i in range(self.bar.count()):
            w = self.bar.tabData(i)
            if w is not None:
                w.shutdown()
        super().closeEvent(e)
        ui.force_exit_soon()


def relaunch(args):
    """start one more window (a new process, like a new terminal window)"""
    from PySide6.QtCore import QProcess
    if os.environ.get("DIGONTO_STANDALONE") and os.environ.get("DIGONTO_LAUNCHER"):
        QProcess.startDetached(os.environ["DIGONTO_LAUNCHER"], ["--app", "digonto-ssh"] + list(args))
    else:
        QProcess.startDetached(sys.executable, [os.path.abspath(__file__)] + args)


def parse_args(argv):
    """digonto-ssh [--guest|--account] [--working-directory DIR] [-e COMMAND ...]  (also works as x-terminal-emulator)"""
    o = {"mode": None, "cwd": None, "command": None}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--guest", "--terminal", "--local"):
            o["mode"] = "guest"
        elif a == "--account":
            o["mode"] = "account"
        elif a.startswith("--working-directory=") or a.startswith("--dir="):
            o["cwd"] = a.split("=", 1)[1]
        elif a in ("--working-directory", "--dir", "--cwd", "-w") and i + 1 < len(argv):
            o["cwd"] = argv[i + 1]
            i += 1
        elif a in ("-e", "-x", "--command", "--"):
            rest = argv[i + 1:]
            if a == "-e" and len(rest) == 1 and " " in rest[0]:
                import shlex
                rest = shlex.split(rest[0])
            o["command"] = rest or None
            o["mode"] = o["mode"] or "guest"
            break
        elif a in ("-T", "--title", "-t") and i + 1 < len(argv):
            i += 1                                  # accepted like other terminals, the title comes from the shell
        elif not a.startswith("-") and os.path.isdir(a):
            o["cwd"] = a
            o["mode"] = o["mode"] or "guest"
        i += 1
    if o["cwd"]:
        o["cwd"] = os.path.abspath(os.path.expanduser(o["cwd"]))
        o["mode"] = o["mode"] or "guest"
    return o


def main():
    if "--version" in sys.argv:
        print(__version__)
        return
    opts = parse_args(sys.argv[1:])
    ui.mac_app_name(APP_NAME)
    app = QApplication(sys.argv[:1])
    q, ab = QMessageBox.question, QMessageBox.about
    ui.setup_app(app, APP_NAME, "digonto-ssh", ui.app_icon(HERE, "digonto-ssh"), theme=False)
    QMessageBox.question, QMessageBox.about = q, ab        # the plain dark dialogs of this look
    fr.apply_theme(app)
    load_shortcuts()
    termtheme.load_saved()
    w = Main(opts)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
