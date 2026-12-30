"""Antigravity -> AJ159 APEX 128x128 dock status card renderer and async uploader."""

from __future__ import annotations

import datetime as _dt
import io
import json
import os
import shutil
import subprocess
import threading
import time
from typing import Any, Callable, Optional

from PIL import Image, ImageDraw

from .dock_screen import DockScreen, FRAME_BYTES, SCREEN_SIZE
from .live_dock import LiveDockManager, _load_font

DEFAULT_DATA_DIR = os.path.expanduser("~/.local/share/aj159-apex")

STATE_THEMES: dict[str, dict[str, Any]] = {
    "done": {
        "bg": (8, 26, 20),
        "ring": (52, 211, 153),
        "accent": (110, 231, 183),
        "title": "ГОТОВО!",
        "default_sub": "Задача завершена",
    },
    "action": {
        "bg": (30, 22, 8),
        "ring": (251, 191, 36),
        "accent": (253, 230, 138),
        "title": "ЖДУ ТЕБЯ",
        "default_sub": "Нужно действие",
    },
    "error": {
        "bg": (32, 10, 14),
        "ring": (244, 63, 94),
        "accent": (253, 164, 175),
        "title": "ОШИБКА",
        "default_sub": "Проверь лог",
    },
    "limit": {
        "bg": (24, 12, 34),
        "ring": (192, 132, 252),
        "accent": (233, 213, 255),
        "title": "МАЛО ЛИМИТОВ",
        "default_sub": "Квота / 429",
    },
}


def render_agy_card(state: str, subtitle: str = "") -> Image.Image:
    """Render a crisp 128x128 Antigravity status icon card."""
    key = state if state in STATE_THEMES else "done"
    theme = STATE_THEMES[key]
    bg = theme["bg"]
    ring = theme["ring"]
    accent = theme["accent"]

    img = Image.new("RGB", (SCREEN_SIZE, SCREEN_SIZE), bg)
    draw = ImageDraw.Draw(img)

    # Outer accent border
    draw.rounded_rectangle([3, 3, SCREEN_SIZE - 4, SCREEN_SIZE - 4], radius=14, outline=ring, width=2)

    # Center icon circle
    cx, cy, r = 64, 46, 26
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=ring, width=4)

    if key == "done":
        draw.line([(cx - 12, cy + 1), (cx - 3, cy + 11), (cx + 13, cy - 10)], fill=accent, width=5, joint="curve")
    elif key == "action":
        draw.line([(cx, cy - 14), (cx, cy + 4)], fill=accent, width=5)
        draw.ellipse([cx - 3, cy + 9, cx + 3, cy + 15], fill=accent)
    elif key == "error":
        draw.line([(cx - 10, cy - 10), (cx + 10, cy + 10)], fill=accent, width=5)
        draw.line([(cx + 10, cy - 10), (cx - 10, cy + 10)], fill=accent, width=5)
    elif key == "limit":
        bolt = [
            (cx + 3, cy - 16),
            (cx - 10, cy + 2),
            (cx + 1, cy + 2),
            (cx - 3, cy + 16),
            (cx + 11, cy - 3),
            (cx - 1, cy - 3),
        ]
        draw.polygon(bolt, fill=accent)

    # Title
    f_title = _load_font(13 if key == "limit" else 16, bold=True)
    title = theme["title"]
    tb = draw.textbbox((0, 0), title, font=f_title)
    tw = tb[2] - tb[0]
    draw.text(((SCREEN_SIZE - tw) // 2, 80), title, font=f_title, fill=(248, 250, 252))

    # Subtitle
    sub = (subtitle or theme["default_sub"])[:18]
    f_sub = _load_font(10, bold=False)
    sb = draw.textbbox((0, 0), sub, font=f_sub)
    sw = sb[2] - sb[0]
    draw.text(((SCREEN_SIZE - sw) // 2, 102), sub, font=f_sub, fill=accent)

    return img


class AgyDockSync:
    """Coalescing background uploader for Antigravity status events with user media auto-restore."""

    def __init__(
        self,
        dock: DockScreen,
        live: LiveDockManager,
        on_preview: Optional[Callable[[bytes], None]] = None,
        data_dir: str = DEFAULT_DATA_DIR,
        auto_restore_sec: int = 30,
        start_focus_watcher: bool = True,
    ) -> None:
        self.dock = dock
        self.live = live
        self.on_preview = on_preview
        self.data_dir = data_dir

        self._bin_path = os.path.join(self.data_dir, "user_dock.bin")
        self._meta_path = os.path.join(self.data_dir, "user_dock.json")
        self._preview_path = os.path.join(self.data_dir, "user_dock_preview.png")

        self.enabled: bool = True
        self.layer: int = 0
        self.auto_restore_sec: int = max(0, int(auto_restore_sec))
        self.active_alert: bool = False
        self._alert_time: float = 0.0

        self.last_state: str = ""
        self.last_subtitle: str = ""
        self.last_time: str = ""
        self.last_error: str = ""

        self._lock = threading.Lock()
        self._pending: Optional[tuple[str, str, bool]] = None
        self._worker_running = False
        self._restore_timer: Optional[threading.Timer] = None

        if start_focus_watcher and os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"):
            threading.Thread(target=self._hyprland_focus_loop, daemon=True, name="aj159-agy-focus").start()

    def _read_saved_meta(self) -> Optional[dict[str, Any]]:
        if not (os.path.isfile(self._meta_path) and os.path.isfile(self._bin_path)):
            return None
        try:
            with open(self._meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
            if int(meta.get("frame_count", 0)) > 0:
                return meta
        except Exception:
            pass
        return None

    def _cancel_timer_locked(self) -> None:
        if self._restore_timer is not None:
            try:
                self._restore_timer.cancel()
            except Exception:
                pass
            self._restore_timer = None

    def _schedule_restore_locked(self) -> None:
        self._cancel_timer_locked()
        if self.auto_restore_sec <= 0:
            return
        if self._read_saved_meta() is None:
            return
        timer = threading.Timer(self.auto_restore_sec, self._on_timer_restore)
        timer.daemon = True
        self._restore_timer = timer
        timer.start()

    def _on_timer_restore(self) -> None:
        with self._lock:
            self._restore_timer = None
            should = self.active_alert
        if should:
            self.trigger_restore(force=False)

    def _hyprland_focus_loop(self) -> None:
        while True:
            time.sleep(1.5)
            with self._lock:
                should = self.active_alert and (time.monotonic() - self._alert_time) > 3.0
            if not should:
                continue
            try:
                r = subprocess.run(
                    ["hyprctl", "activewindow", "-j"],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                    check=False,
                )
                if r.returncode == 0 and r.stdout.strip():
                    info = json.loads(r.stdout)
                    cls = str(info.get("class", "")).lower()
                    title = str(info.get("title", "")).lower()
                    if "antigravity" in cls or "antigravity" in title:
                        self.trigger_restore(force=False)
            except Exception:
                pass

    def save_user_media(
        self,
        frames: list[bytes],
        delay_ms: int,
        layer: int,
        filename: str,
        kind: str,
        preview_png: bytes,
    ) -> None:
        """Persist user's uploaded dock image/GIF/video so notifications can restore it."""
        os.makedirs(self.data_dir, exist_ok=True)
        with self._lock:
            self._cancel_timer_locked()
            self.active_alert = False
            with open(self._bin_path, "wb") as f:
                for frame in frames:
                    f.write(frame)
            meta = {
                "filename": str(filename),
                "kind": str(kind),
                "frame_count": len(frames),
                "delay_ms": int(delay_ms),
                "layer": max(0, min(4, int(layer))),
            }
            with open(self._meta_path, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
            with open(self._preview_path, "wb") as f:
                f.write(preview_png)

    def load_user_media(self) -> Optional[tuple[list[bytes], dict[str, Any], bytes]]:
        meta = self._read_saved_meta()
        if meta is None:
            return None
        try:
            with open(self._bin_path, "rb") as f:
                raw = f.read()
            count = int(meta["frame_count"])
            frames = [raw[i * FRAME_BYTES : (i + 1) * FRAME_BYTES] for i in range(count)]
            if any(len(fr) != FRAME_BYTES for fr in frames):
                return None
            preview = b""
            if os.path.isfile(self._preview_path):
                with open(self._preview_path, "rb") as f:
                    preview = f.read()
            return frames, meta, preview
        except Exception:
            return None

    def status(self) -> dict[str, Any]:
        with self._lock:
            meta = self._read_saved_meta()
            return {
                "enabled": self.enabled,
                "layer": self.layer,
                "auto_restore_sec": self.auto_restore_sec,
                "active_alert": self.active_alert,
                "has_saved_media": meta is not None,
                "saved_filename": meta.get("filename", "") if meta else "",
                "saved_frame_count": int(meta.get("frame_count", 0)) if meta else 0,
                "last_state": self.last_state,
                "last_subtitle": self.last_subtitle,
                "last_time": self.last_time,
                "last_error": self.last_error,
            }

    def configure(
        self,
        enabled: Optional[bool] = None,
        layer: Optional[int] = None,
        auto_restore_sec: Optional[int] = None,
    ) -> dict[str, Any]:
        with self._lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if layer is not None:
                self.layer = max(0, min(4, int(layer)))
            if auto_restore_sec is not None:
                self.auto_restore_sec = max(0, min(3600, int(auto_restore_sec)))
        return self.status()

    def trigger(self, state: str, subtitle: str = "", force: bool = False) -> bool:
        if state == "restore":
            return self.trigger_restore(force=force)
        key = state if state in STATE_THEMES else "done"
        with self._lock:
            if not self.enabled and not force:
                return False
            self._cancel_timer_locked()
            self._pending = (key, str(subtitle or ""), force)
            if self._worker_running:
                return True
            self._worker_running = True

        threading.Thread(target=self._drain, daemon=True, name="aj159-agy-dock").start()
        return True

    def trigger_restore(self, force: bool = False) -> bool:
        with self._lock:
            self._cancel_timer_locked()
            if not self.active_alert and not force:
                return False
            self._pending = ("restore", "", force)
            if self._worker_running:
                return True
            self._worker_running = True

        threading.Thread(target=self._drain, daemon=True, name="aj159-agy-dock").start()
        return True

    def restore_user_media(self) -> bool:
        loaded = self.load_user_media()
        if loaded is None:
            with self._lock:
                self.active_alert = False
                self.last_error = "Загрузи фото/GIF во вкладке Док, чтобы оно возвращалось"
            return False

        frames, meta, preview = loaded
        if self.live.status()["running"]:
            self.live.stop()
        if preview and self.on_preview is not None:
            self.on_preview(preview)
        self.dock.upload_frames(
            frames,
            layer=int(meta.get("layer", 0)),
            delay_ms=int(meta.get("delay_ms", 0)),
            chunk_delay_ms=3.0,
            settle_ms=350.0,
        )
        with self._lock:
            self.active_alert = False
            self.last_state = "restored"
            self.last_subtitle = str(meta.get("filename", ""))[:18]
            self.last_time = _dt.datetime.now().strftime("%H:%M:%S")
            self.last_error = ""
        return True

    def _drain(self) -> None:
        while True:
            with self._lock:
                item = self._pending
                self._pending = None
                if item is None:
                    self._worker_running = False
                    return
                layer = self.layer

            state_key, subtitle, _force = item
            try:
                if state_key == "restore":
                    self.restore_user_media()
                    continue

                img = render_agy_card(state_key, subtitle)
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                if self.on_preview is not None:
                    self.on_preview(buf.getvalue())

                if self.live.status()["running"]:
                    self.live.stop()

                self.dock.upload_image(img, layer=layer, chunk_delay_ms=3.0, settle_ms=350.0)
                with self._lock:
                    self.active_alert = True
                    self._alert_time = time.monotonic()
                    self.last_state = state_key
                    self.last_subtitle = subtitle or STATE_THEMES[state_key]["default_sub"]
                    self.last_time = _dt.datetime.now().strftime("%H:%M:%S")
                    self.last_error = ""
                    self._schedule_restore_locked()
            except Exception as exc:
                with self._lock:
                    self.last_error = str(exc)
