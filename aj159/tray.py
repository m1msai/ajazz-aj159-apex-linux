"""System tray battery indicator, auto clock sync & embedded Web UI server for AJAZZ AJ159 APEX."""

from __future__ import annotations

import shutil
import signal
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from typing import Optional

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QAction, QApplication, QMenu, QSystemTrayIcon

from .server import AppState, _make_handler

POLL_INTERVAL_MS = 15_000
AUTO_SYNC_INTERVAL_S = 3600.0
SUSPEND_DRIFT_THRESHOLD_S = 15.0
LOW_BATTERY_THRESHOLD = 15
LOW_BATTERY_RESET = 25


class _ReusableHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def _notify(title: str, body: str, urgency: str = "normal") -> None:
    exe = shutil.which("notify-send")
    if not exe:
        return
    try:
        subprocess.Popen(
            [exe, "-u", urgency, "-a", "AJAZZ AJ159 APEX", title, body],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass


def render_tray_icon(
    percent: Optional[int],
    connected: bool,
    sleeping: bool,
) -> QIcon:
    """Render a crisp 64x64 rounded badge icon showing battery percentage."""
    size = 64
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)

    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    if not connected or percent is None or percent <= 0:
        ring = QColor("#64748b")
        text_col = QColor("#94a3b8")
        label = "--"
    elif percent <= LOW_BATTERY_THRESHOLD:
        ring = QColor("#f43f5e")
        text_col = QColor("#ffe4e6")
        label = str(percent)
    elif percent <= 35:
        ring = QColor("#fbbf24")
        text_col = QColor("#fef3c7")
        label = str(percent)
    else:
        ring = QColor("#34d399")
        text_col = QColor("#ecfdf5")
        label = str(percent)

    if sleeping and connected:
        ring = QColor(ring.red(), ring.green(), ring.blue(), 170)

    # Dark rounded background
    p.setBrush(QColor(15, 20, 32, 235))
    p.setPen(QPen(ring, 5))
    p.drawRoundedRect(4, 4, size - 8, size - 8, 16, 16)

    # Center bold percentage text
    font_size = 22 if len(label) >= 3 else 27
    font = QFont("Sans Serif", font_size, QFont.Bold)
    font.setPixelSize(font_size)
    p.setFont(font)
    p.setPen(text_col)
    p.drawText(pix.rect(), Qt.AlignCenter, label)

    # Small sleep dot indicator (top-right corner)
    if connected and sleeping:
        p.setBrush(QColor("#38bdf8"))
        p.setPen(Qt.NoPen)
        p.drawEllipse(size - 16, 6, 10, 10)

    p.end()
    return QIcon(pix)


class _TrayBridge(QObject):
    state_updated = pyqtSignal(dict)
    sync_done = pyqtSignal(bool, str)


class Aj159TrayApp:
    """Unified tray icon + embedded HTTP Web UI server sharing a single AppState."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 15900,
        device_path: Optional[str] = None,
        auto_sync: bool = True,
    ) -> None:
        self.host = host
        self.port = port
        self.url = f"http://{host}:{port}"
        self.auto_sync_enabled = auto_sync

        self.state = AppState(device_path=device_path)
        self.server = _ReusableHTTPServer((host, port), _make_handler(self.state))
        self._server_thread = threading.Thread(
            target=self.server.serve_forever,
            daemon=True,
            name="aj159-http",
        )

        self.app = QApplication(sys.argv)
        self.app.setQuitOnLastWindowClosed(False)
        self.app.setApplicationName("AJAZZ AJ159 APEX")

        self.bridge = _TrayBridge()
        self.bridge.state_updated.connect(self._on_state_updated)
        self.bridge.sync_done.connect(self._on_sync_done)

        # Polling / auto-sync tracking
        self._poll_busy = False
        self._was_connected = False
        self._last_wall = time.time()
        self._last_mono = time.monotonic()
        self._last_sync_mono = 0.0
        self._low_bat_notified = False

        # Tray setup
        self.tray = QSystemTrayIcon(render_tray_icon(None, False, False), self.app)
        self.tray.setToolTip("AJAZZ AJ159 APEX · Подключение…")
        self.tray.activated.connect(self._on_activated)

        menu = QMenu()
        self.act_status = QAction("AJ159 APEX · Подключение…", menu)
        self.act_status.setEnabled(False)
        menu.addAction(self.act_status)
        menu.addSeparator()

        self.act_open = QAction("Открыть AJ159 Studio", menu)
        self.act_open.triggered.connect(self._open_web_ui)
        menu.addAction(self.act_open)

        self.act_sync = QAction("Синхронизировать часы дока", menu)
        self.act_sync.triggered.connect(self._manual_sync_time)
        menu.addAction(self.act_sync)

        self.act_restore = QAction("↩ Вернуть мою картинку", menu)
        self.act_restore.triggered.connect(lambda: self.state.agy.trigger_restore(force=True))
        menu.addAction(self.act_restore)

        self.act_auto_sync = QAction("Авто-синк часов", menu)
        self.act_auto_sync.setCheckable(True)
        self.act_auto_sync.setChecked(self.auto_sync_enabled)
        self.act_auto_sync.toggled.connect(self._toggle_auto_sync)
        menu.addAction(self.act_auto_sync)

        menu.addSeparator()
        self.act_quit = QAction("Выход", menu)
        self.act_quit.triggered.connect(self.quit)
        menu.addAction(self.act_quit)

        self.tray.setContextMenu(menu)
        self.tray.show()

        self.timer = QTimer()
        self.timer.timeout.connect(self._trigger_poll)

        self._shutting_down = False

    def _open_web_ui(self) -> None:
        exe = shutil.which("xdg-open")
        if exe:
            subprocess.Popen(
                [exe, self.url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.Trigger:
            self._open_web_ui()

    def _toggle_auto_sync(self, checked: bool) -> None:
        self.auto_sync_enabled = checked

    def _manual_sync_time(self) -> None:
        def _worker() -> None:
            try:
                self.state.dock.sync_time()
                self._last_sync_mono = time.monotonic()
                self.bridge.sync_done.emit(True, "Часы док-станции синхронизированы")
            except Exception as exc:
                self.bridge.sync_done.emit(False, str(exc))

        threading.Thread(target=_worker, daemon=True, name="aj159-sync").start()

    def _on_sync_done(self, ok: bool, msg: str) -> None:
        if ok:
            _notify("AJAZZ AJ159 APEX", msg, urgency="normal")
        else:
            _notify("AJAZZ AJ159 APEX — Ошибка", msg, urgency="critical")

    def _trigger_poll(self) -> None:
        if self._poll_busy or self._shutting_down:
            return
        self._poll_busy = True
        threading.Thread(target=self._poll_worker, daemon=True, name="aj159-poll").start()

    def _poll_worker(self) -> None:
        try:
            # Skip HID polling while uploading or streaming live frames to dock
            if self.state.upload_status()["active"] or self.state.live.status()["running"]:
                return

            now_wall = time.time()
            now_mono = time.monotonic()
            wall_dt = now_wall - self._last_wall
            mono_dt = now_mono - self._last_mono
            woke_from_suspend = abs(wall_dt - mono_dt) > SUSPEND_DRIFT_THRESHOLD_S
            self._last_wall = now_wall
            self._last_mono = now_mono

            connected = False
            battery: Optional[int] = None
            sleeping = False
            err = ""
            synced = False

            try:
                st = self.state.mouse.get_status()
                connected = True
                battery = st.battery_percent if st.battery_percent > 0 else None
                sleeping = st.sleeping

                # Auto clock sync: on startup/reconnect, after suspend wake, or hourly
                need_sync = False
                if self.auto_sync_enabled:
                    if not self._was_connected:
                        need_sync = True
                    elif woke_from_suspend:
                        need_sync = True
                    elif (now_mono - self._last_sync_mono) >= AUTO_SYNC_INTERVAL_S:
                        need_sync = True

                if need_sync:
                    try:
                        self.state.dock.sync_time()
                        self._last_sync_mono = now_mono
                        synced = True
                    except Exception:
                        pass

                self._was_connected = True
            except Exception as exc:
                self._was_connected = False
                err = str(exc)

            # Low-battery notification logic
            if connected and battery is not None:
                if battery <= LOW_BATTERY_THRESHOLD and not self._low_bat_notified:
                    self._low_bat_notified = True
                    _notify(
                        "Низкий заряд мыши",
                        f"Осталось {battery}% — поставь AJ159 APEX на док-станцию",
                        urgency="critical",
                    )
                elif battery >= LOW_BATTERY_RESET:
                    self._low_bat_notified = False

            self.bridge.state_updated.emit(
                {
                    "connected": connected,
                    "battery": battery,
                    "sleeping": sleeping,
                    "error": err,
                    "synced": synced,
                }
            )
        finally:
            self._poll_busy = False

    def _on_state_updated(self, info: dict) -> None:
        connected = bool(info.get("connected"))
        battery = info.get("battery")
        sleeping = bool(info.get("sleeping"))

        self.tray.setIcon(render_tray_icon(battery, connected, sleeping))
        if not connected:
            txt = "AJ159 APEX · не подключена"
            self.act_status.setText(txt)
            self.tray.setToolTip(txt)
        else:
            state_lbl = "спит" if sleeping else "активна"
            bat_lbl = f"{battery}%" if battery is not None else "—"
            txt = f"AJ159 APEX · {bat_lbl} ({state_lbl})"
            self.act_status.setText(txt)
            self.tray.setToolTip(f"{txt}\nЛКМ — открыть {self.url}")

    def run(self) -> int:
        self._server_thread.start()
        print(f"AJAZZ AJ159 APEX Tray + Web UI запущен: {self.url}", flush=True)

        # Allow SIGINT/SIGTERM to quit Qt cleanly
        signal.signal(signal.SIGINT, lambda *_: self.quit())
        signal.signal(signal.SIGTERM, lambda *_: self.quit())
        # Keep Python signal handlers responsive inside Qt event loop
        sig_timer = QTimer()
        sig_timer.timeout.connect(lambda: None)
        sig_timer.start(500)

        QTimer.singleShot(800, self._trigger_poll)
        self.timer.start(POLL_INTERVAL_MS)
        return self.app.exec_()

    def quit(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self.timer.stop()
        try:
            self.server.shutdown()
        except Exception:
            pass
        try:
            self.state.autoclicker.stop()
            self.state.live.stop()
            self.state.tx.close()
            self.server.server_close()
        except Exception:
            pass
        self.tray.hide()
        self.app.quit()


def run_tray(
    host: str = "127.0.0.1",
    port: int = 15900,
    device_path: Optional[str] = None,
    auto_sync: bool = True,
) -> int:
    return Aj159TrayApp(
        host=host,
        port=port,
        device_path=device_path,
        auto_sync=auto_sync,
    ).run()
