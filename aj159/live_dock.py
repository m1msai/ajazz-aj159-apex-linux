"""Live widgets, custom script runner, and Wayland screen mirror for the AJ159 APEX dock."""

from __future__ import annotations

import datetime as _dt
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Optional

import psutil
from PIL import Image, ImageDraw, ImageFont

from .dock_screen import DockScreen, SCREEN_SIZE, fit_image, image_to_rgb565_columns
from .mouse_protocol import Aj159Mouse


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/Adwaita/AdwaitaSans-Regular.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/TTF/DejaVuSans.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/noto/NotoSans-Regular.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _hex_to_rgb(color: str, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    c = str(color or "").strip().lstrip("#")
    if len(c) == 6:
        try:
            return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
        except ValueError:
            pass
    return fallback


def _get_cpu_temp() -> Optional[float]:
    try:
        temps = psutil.sensors_temperatures()
    except Exception:
        return None
    if not temps:
        return None
    for key in ("coretemp", "k10temp", "zenpower", "acpitz", "cpu_thermal"):
        entries = temps.get(key)
        if entries:
            return float(entries[0].current)
    for entries in temps.values():
        if entries:
            return float(entries[0].current)
    return None


def _get_media_info() -> tuple[str, str]:
    playerctl = shutil.which("playerctl")
    if not playerctl:
        return ("", "")
    try:
        r = subprocess.run(
            [playerctl, "metadata", "--format", "{{artist}}|||{{title}}"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if r.returncode == 0 and "|||" in r.stdout:
            artist, title = r.stdout.strip().split("|||", 1)
            return (artist.strip(), title.strip())
    except Exception:
        pass
    return ("", "")


def _draw_bar(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    w: int,
    h: int,
    pct: float,
    fg: tuple[int, int, int],
    bg: tuple[int, int, int] = (32, 36, 48),
) -> None:
    pct = max(0.0, min(100.0, float(pct)))
    draw.rounded_rectangle([x, y, x + w, y + h], radius=3, fill=bg)
    fill_w = int(round(w * pct / 100.0))
    if fill_w > 2:
        draw.rounded_rectangle([x, y, x + fill_w, y + h], radius=3, fill=fg)


def render_sysmon(battery_pct: Optional[int] = None) -> Image.Image:
    """Render sleek 128x128 system monitor widget."""
    img = Image.new("RGB", (SCREEN_SIZE, SCREEN_SIZE), (10, 12, 18))
    draw = ImageDraw.Draw(img)

    f_time = _load_font(16, bold=True)
    f_lbl = _load_font(11, bold=True)
    f_val = _load_font(11, bold=False)

    now = _dt.datetime.now().strftime("%H:%M")
    cpu = psutil.cpu_percent(interval=None)
    ram = psutil.virtual_memory().percent
    temp = _get_cpu_temp()

    # Header bar
    draw.rectangle([0, 0, SCREEN_SIZE, 24], fill=(20, 25, 38))
    draw.text((8, 3), now, font=f_time, fill=(240, 244, 255))
    if battery_pct is not None and battery_pct > 0:
        b_col = (52, 211, 153) if battery_pct > 35 else (251, 191, 36) if battery_pct > 15 else (248, 113, 113)
        draw.text((84, 5), f"{battery_pct}%", font=f_lbl, fill=b_col)

    # CPU
    draw.text((8, 31), "CPU", font=f_lbl, fill=(96, 165, 250))
    draw.text((86, 31), f"{cpu:4.0f}%", font=f_val, fill=(230, 236, 250))
    _draw_bar(draw, 8, 46, 112, 8, cpu, (59, 130, 246))

    # RAM
    draw.text((8, 60), "RAM", font=f_lbl, fill=(167, 139, 250))
    draw.text((86, 60), f"{ram:4.0f}%", font=f_val, fill=(230, 236, 250))
    _draw_bar(draw, 8, 75, 112, 8, ram, (139, 92, 246))

    # Temp
    if temp is not None:
        t_col = (52, 211, 153) if temp < 65 else (251, 191, 36) if temp < 80 else (248, 113, 113)
        draw.text((8, 91), "TEMP", font=f_lbl, fill=t_col)
        draw.text((84, 91), f"{temp:.0f}°C", font=f_val, fill=(240, 244, 255))
        _draw_bar(draw, 8, 106, 112, 8, min(100.0, temp), t_col)
    else:
        net = psutil.net_io_counters()
        draw.text((8, 94), "RX/TX MB", font=f_lbl, fill=(52, 211, 153))
        draw.text(
            (8, 109),
            f"{net.bytes_recv / 1e6:.0f} / {net.bytes_sent / 1e6:.0f}",
            font=f_val,
            fill=(220, 230, 245),
        )

    return img


def render_clock_media(battery_pct: Optional[int] = None) -> Image.Image:
    """Render large digital clock, date, and current track."""
    img = Image.new("RGB", (SCREEN_SIZE, SCREEN_SIZE), (9, 11, 16))
    draw = ImageDraw.Draw(img)

    f_clock = _load_font(34, bold=True)
    f_date = _load_font(12, bold=False)
    f_media = _load_font(11, bold=True)
    f_sub = _load_font(10, bold=False)

    now = _dt.datetime.now()
    time_str = now.strftime("%H:%M")
    date_str = now.strftime("%d.%m.%Y")

    draw.text((10, 14), time_str, font=f_clock, fill=(0, 229, 255))
    draw.text((12, 56), date_str, font=f_date, fill=(148, 163, 184))
    if battery_pct is not None and battery_pct > 0:
        draw.text((90, 56), f"⚡{battery_pct}%", font=f_date, fill=(52, 211, 153))

    draw.line([10, 78, 118, 78], fill=(38, 46, 66), width=1)

    artist, title = _get_media_info()
    if title:
        draw.text((10, 86), title[:18], font=f_media, fill=(241, 245, 249))
        draw.text((10, 104), artist[:20], font=f_sub, fill=(148, 163, 184))
    else:
        draw.text((10, 92), "AJ159 APEX", font=f_media, fill=(100, 116, 139))
        draw.text((10, 108), "Linux Studio", font=f_sub, fill=(71, 85, 105))

    return img


def render_text_widget(
    title: str = "",
    lines: Optional[list[str]] = None,
    bars: Optional[list[dict[str, Any]]] = None,
    bg_hex: str = "#0b0e14",
    fg_hex: str = "#e2e8f0",
    accent_hex: str = "#38bdf8",
    font_size: int = 13,
) -> Image.Image:
    """Render arbitrary text lines and optional progress bars onto 128x128."""
    bg = _hex_to_rgb(bg_hex, (11, 14, 20))
    fg = _hex_to_rgb(fg_hex, (226, 232, 240))
    accent = _hex_to_rgb(accent_hex, (56, 189, 248))

    img = Image.new("RGB", (SCREEN_SIZE, SCREEN_SIZE), bg)
    draw = ImageDraw.Draw(img)

    y = 6
    if title:
        f_title = _load_font(13, bold=True)
        draw.rectangle([0, 0, SCREEN_SIZE, 24], fill=(min(255, bg[0] + 14), min(255, bg[1] + 18), min(255, bg[2] + 28)))
        draw.text((8, 5), str(title)[:16], font=f_title, fill=accent)
        y = 30

    f_body = _load_font(max(9, min(28, int(font_size))), bold=False)
    for line in (lines or [])[:8]:
        if y > SCREEN_SIZE - 12:
            break
        draw.text((8, y), str(line)[:22], font=f_body, fill=fg)
        y += max(12, int(font_size) + 3)

    if bars:
        f_small = _load_font(10, bold=True)
        for b in bars[:3]:
            if y > SCREEN_SIZE - 18:
                break
            lbl = str(b.get("label", ""))[:10]
            pct = float(b.get("value", 0))
            col = _hex_to_rgb(str(b.get("color", accent_hex)), accent)
            if lbl:
                draw.text((8, y), f"{lbl} {pct:.0f}%", font=f_small, fill=fg)
                y += 12
            _draw_bar(draw, 8, y, 112, 7, pct, col)
            y += 12

    return img


def capture_wayland_screen(region: Optional[dict[str, int]] = None, fit_mode: str = "contain") -> Image.Image:
    """Capture desktop frame on KDE Wayland (spectacle) or wlroots/Hyprland (grim)."""
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tmp_path = tf.name

        spectacle = shutil.which("spectacle")
        grim = shutil.which("grim")
        is_hypr = bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"))

        if is_hypr and grim:
            cmd = [grim]
            if region and region.get("w", 0) > 0 and region.get("h", 0) > 0:
                geom = f"{region['x']},{region['y']} {region['w']}x{region['h']}"
                cmd.extend(["-g", geom])
            cmd.append(tmp_path)
            r = subprocess.run(cmd, capture_output=True, timeout=4.0, check=False)
            if r.returncode != 0:
                raise RuntimeError(f"grim failed: {r.stderr.decode('utf-8', 'ignore').strip()}")
            img = Image.open(tmp_path).convert("RGB")
        elif spectacle:
            cmd = [spectacle, "-b", "-n", "-o", tmp_path]
            r = subprocess.run(cmd, capture_output=True, timeout=5.0, check=False)
            if r.returncode != 0:
                raise RuntimeError(f"spectacle failed: {r.stderr.decode('utf-8', 'ignore').strip()}")
            img = Image.open(tmp_path).convert("RGB")
            if region and region.get("w", 0) > 0 and region.get("h", 0) > 0:
                x = max(0, int(region.get("x", 0)))
                y = max(0, int(region.get("y", 0)))
                w = max(1, int(region["w"]))
                h = max(1, int(region["h"]))
                img = img.crop((x, y, min(img.width, x + w), min(img.height, y + h)))
        elif grim:
            r = subprocess.run([grim, tmp_path], capture_output=True, timeout=4.0, check=False)
            if r.returncode != 0:
                raise RuntimeError(f"grim failed: {r.stderr.decode('utf-8', 'ignore').strip()}")
            img = Image.open(tmp_path).convert("RGB")
            if region and region.get("w", 0) > 0 and region.get("h", 0) > 0:
                x = max(0, int(region.get("x", 0)))
                y = max(0, int(region.get("y", 0)))
                w = max(1, int(region["w"]))
                h = max(1, int(region["h"]))
                img = img.crop((x, y, min(img.width, x + w), min(img.height, y + h)))
        else:
            raise RuntimeError("Не найдена утилита захвата экрана (spectacle или grim)")

        return fit_image(img, fit_mode=fit_mode)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


class LiveDockManager:
    """Runs one background live mode (widget, script, or screen mirror) at a time."""

    def __init__(self, dock: DockScreen, mouse: Aj159Mouse) -> None:
        self.dock = dock
        self.mouse = mouse
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._mode: Optional[str] = None
        self._last_error: str = ""
        self._frames_sent: int = 0
        self._fps: float = 0.0
        self._last_preview_png: bytes = b""
        self._config: dict[str, Any] = {}

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
            return {
                "running": running,
                "mode": self._mode if running else None,
                "frames_sent": self._frames_sent,
                "fps": round(self._fps, 2),
                "last_error": self._last_error,
                "config": self._config,
            }

    def get_preview_png(self) -> bytes:
        with self._lock:
            return self._last_preview_png

    def _set_preview(self, img: Image.Image) -> None:
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        with self._lock:
            self._last_preview_png = buf.getvalue()

    def stop(self) -> None:
        with self._lock:
            thread = self._thread
            self._stop_event.set()
            self._thread = None
            self._mode = None
            self._fps = 0.0
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)

    def start(self, mode: str, config: Optional[dict[str, Any]] = None) -> None:
        self.stop()
        cfg = dict(config or {})
        self._stop_event = threading.Event()
        with self._lock:
            self._mode = mode
            self._config = cfg
            self._last_error = ""
            self._frames_sent = 0
            self._fps = 0.0
            self._thread = threading.Thread(
                target=self._run_loop,
                args=(mode, cfg, self._stop_event),
                daemon=True,
                name=f"aj159-live-{mode}",
            )
            self._thread.start()

    def _safe_battery(self) -> Optional[int]:
        try:
            st = self.mouse.get_status()
            return st.battery_percent if st.battery_percent > 0 else None
        except Exception:
            return None

    def _render_script(self, cfg: dict[str, Any]) -> Image.Image:
        cmd = str(cfg.get("command", "")).strip()
        if not cmd:
            return render_text_widget("SCRIPT", ["Команда пуста"])
        script_mode = cfg.get("script_mode", "text")  # "text" or "image"
        env = os.environ.copy()
        tmp_img_path = None
        if script_mode == "image":
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                tmp_img_path = tf.name
            env["AJAZZ_OUT_IMG"] = tmp_img_path

        try:
            timeout = max(1.0, min(15.0, float(cfg.get("timeout_sec", 4.0))))
            r = subprocess.run(
                ["bash", "-c", cmd, "aj159-script", tmp_img_path or ""],
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                check=False,
            )
            if script_mode == "image" and tmp_img_path and os.path.exists(tmp_img_path) and os.path.getsize(tmp_img_path) > 0:
                im = Image.open(tmp_img_path)
                return fit_image(im, fit_mode=str(cfg.get("fit_mode", "cover")))

            out = (r.stdout or "").strip()
            if not out and r.stderr:
                out = "ERR: " + r.stderr.strip()[:60]
            # Support structured JSON output from user scripts!
            if out.startswith("{"):
                try:
                    data = json.loads(out)
                    return render_text_widget(
                        title=str(data.get("title", "")),
                        lines=[str(x) for x in data.get("lines", [])],
                        bars=data.get("bars"),
                        bg_hex=str(data.get("bg", "#0b0e14")),
                        fg_hex=str(data.get("fg", "#e2e8f0")),
                        accent_hex=str(data.get("accent", "#38bdf8")),
                        font_size=int(data.get("font_size", 12)),
                    )
                except Exception:
                    pass
            lines = out.splitlines()[:8] if out else ["(пустой вывод)"]
            return render_text_widget(
                title=str(cfg.get("title", "SCRIPT")),
                lines=lines,
                bg_hex=str(cfg.get("bg", "#0b0e14")),
                fg_hex=str(cfg.get("fg", "#e2e8f0")),
                accent_hex=str(cfg.get("accent", "#38bdf8")),
                font_size=int(cfg.get("font_size", 12)),
            )
        finally:
            if tmp_img_path and os.path.exists(tmp_img_path):
                try:
                    os.unlink(tmp_img_path)
                except OSError:
                    pass

    def _run_loop(self, mode: str, cfg: dict[str, Any], stop: threading.Event) -> None:
        layer = max(0, min(4, int(cfg.get("layer", 0))))
        if mode == "screen_mirror":
            interval = max(0.0, float(cfg.get("interval_sec", 0.2)))
            chunk_delay_ms = max(0.5, min(5.0, float(cfg.get("chunk_delay_ms", 1.0))))
            settle_ms = 20.0
        else:
            interval = max(1.0, min(3600.0, float(cfg.get("interval_sec", 5.0))))
            chunk_delay_ms = max(1.0, min(5.0, float(cfg.get("chunk_delay_ms", 2.0))))
            settle_ms = 120.0

        # Prime psutil cpu_percent
        if mode == "sysmon":
            psutil.cpu_percent(interval=None)

        while not stop.is_set():
            t0 = time.monotonic()
            try:
                if mode == "sysmon":
                    img = render_sysmon(self._safe_battery())
                elif mode == "clock_media":
                    img = render_clock_media(self._safe_battery())
                elif mode == "text":
                    lines = str(cfg.get("text", "AJ159 APEX")).splitlines()
                    img = render_text_widget(
                        title=str(cfg.get("title", "")),
                        lines=lines,
                        bg_hex=str(cfg.get("bg", "#0b0e14")),
                        fg_hex=str(cfg.get("fg", "#e2e8f0")),
                        accent_hex=str(cfg.get("accent", "#38bdf8")),
                        font_size=int(cfg.get("font_size", 14)),
                    )
                elif mode == "script":
                    img = self._render_script(cfg)
                elif mode == "screen_mirror":
                    region = cfg.get("region")
                    if not isinstance(region, dict):
                        region = None
                    img = capture_wayland_screen(
                        region=region,
                        fit_mode=str(cfg.get("fit_mode", "contain")),
                    )
                else:
                    raise ValueError(f"Неизвестный режим: {mode}")

                self._set_preview(img)
                if stop.is_set():
                    break

                # Upload single frame to dock layer
                self.dock.upload_image(
                    img,
                    layer=layer,
                    chunk_delay_ms=chunk_delay_ms,
                    settle_ms=settle_ms,
                    cancel_event=stop,
                )

                dt = max(0.001, time.monotonic() - t0)
                with self._lock:
                    self._frames_sent += 1
                    self._fps = (1.0 / dt) if self._frames_sent == 1 else (self._fps * 0.7 + (1.0 / dt) * 0.3)
                    self._last_error = ""

                # For static text mode, send once unless refresh requested
                if mode == "text" and not cfg.get("loop", False):
                    break

            except InterruptedError:
                break
            except Exception as exc:
                with self._lock:
                    self._last_error = str(exc)
                if stop.wait(1.5):
                    break
                continue

            elapsed = time.monotonic() - t0
            wait_s = max(0.0, interval - elapsed)
            if wait_s > 0 and stop.wait(wait_s):
                break
