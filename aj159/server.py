"""Local threaded HTTP API & Web UI server for AJAZZ AJ159 APEX."""

from __future__ import annotations

import base64
import io
import json
import mimetypes
import os
import threading
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import urlparse

from .agy_dock import AgyDockSync
from .autoclicker import SoftwareAutoclicker, TRIGGER_HID_KEY
from .dock_screen import DockScreen, load_media_auto
from .hid_transport import DeviceError, HidTransport
from .live_dock import LiveDockManager, render_clock_media, render_sysmon, render_text_widget
from .mouse_protocol import Aj159Mouse

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(PROJECT_ROOT, "web")


class AppState:
    def __init__(self, device_path: Optional[str] = None) -> None:
        self.tx = HidTransport(device_path=device_path)
        self.mouse = Aj159Mouse(self.tx)
        self.dock = DockScreen(self.tx)
        self.live = LiveDockManager(self.dock, self.mouse)

        self.upload_lock = threading.Lock()
        self.upload_active = False
        self.upload_sent = 0
        self.upload_total = 0
        self.upload_error = ""
        self.upload_kind = ""
        self.upload_cancel = threading.Event()
        self.last_preview_png = b""
        self.agy = AgyDockSync(self.dock, self.live, on_preview=self._set_preview_png)
        self.autoclicker = SoftwareAutoclicker()
        self.autoclicker.restore_from_disk()

    def _set_preview_png(self, png: bytes) -> None:
        self.last_preview_png = png

    def upload_status(self) -> dict[str, Any]:
        with self.upload_lock:
            pct = (
                round(100.0 * self.upload_sent / self.upload_total, 1)
                if self.upload_total > 0
                else 0.0
            )
            return {
                "active": self.upload_active,
                "sent": self.upload_sent,
                "total": self.upload_total,
                "percent": pct,
                "kind": self.upload_kind,
                "error": self.upload_error,
            }


def _make_handler(state: AppState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            # Quiet polling logs
            if "/api/status" in self.path or "/api/dock/live/preview.png" in self.path:
                return
            super().log_message(fmt, *args)

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(self, data: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/api/status":
                connected = False
                device_info = None
                battery = None
                sleeping = None
                dangle_id = None
                err = ""
                try:
                    info = state.tx.open()
                    device_info = {
                        "path": info.path,
                        "vid": f"0x{info.vid:04X}",
                        "pid": f"0x{info.pid:04X}",
                        "name": info.name,
                        "is_receiver": info.is_receiver,
                    }
                    connected = True
                    # Avoid interrupting active upload
                    if not state.upload_status()["active"] and not state.live.status()["running"]:
                        st = state.mouse.get_status()
                        battery = st.battery_percent
                        sleeping = st.sleeping
                except Exception as exc:
                    err = str(exc)
                self._send_json(
                    {
                        "connected": connected,
                        "device": device_info,
                        "battery_percent": battery,
                        "sleeping": sleeping,
                        "dangle_id": dangle_id,
                        "error": err,
                        "live": state.live.status(),
                        "upload": state.upload_status(),
                        "agy": state.agy.status(),
                        "autoclicker": state.autoclicker.status(),
                    }
                )
                return

            if path == "/api/mouse":
                try:
                    data = state.mouse.get_full_state()
                    self._send_json(data)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=500)
                return

            if path == "/api/dock/live/preview.png":
                png = state.live.get_preview_png() or state.last_preview_png
                if not png:
                    img = render_sysmon(None)
                    buf = io.BytesIO()
                    img.save(buf, format="PNG")
                    png = buf.getvalue()
                self._send_bytes(png, "image/png")
                return

            # Static files
            rel = "index.html" if path == "/" else path.lstrip("/")
            full = os.path.normpath(os.path.join(WEB_DIR, rel))
            if not full.startswith(WEB_DIR) or not os.path.isfile(full):
                self._send_json({"error": "Not found"}, status=404)
                return
            mime, _ = mimetypes.guess_type(full)
            with open(full, "rb") as f:
                self._send_bytes(f.read(), mime or "application/octet-stream")

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                body = self._read_json()

                if path == "/api/mouse/option0":
                    with state.tx.lock:
                        opt0 = state.mouse.read_option0()
                        opt0.apply_dict(body)
                        state.mouse.write_option0(opt0)
                    self._send_json({"ok": True, "option0": opt0.to_dict()})
                    return

                if path == "/api/mouse/dpi":
                    with state.tx.lock:
                        opt0 = state.mouse.read_option0()
                        profile = int(body.get("profile", opt0.profile))
                        opt1 = state.mouse.read_option1(profile)
                        stages = body.get("stages", opt1.get_stages())
                        cur = int(body.get("current_stage", opt1.current_stage))
                        opt1.set_stages(cur, stages)
                        state.mouse.write_option1(opt1, profile)
                    self._send_json({"ok": True, "option1": opt1.to_dict()})
                    return

                if path == "/api/mouse/button":
                    slot = int(body["slot"])
                    action = body["action"]
                    profile = body.get("profile")
                    state.mouse.write_button(slot, action, profile=profile)
                    self._send_json({"ok": True})
                    return

                if path == "/api/mouse/button/reset":
                    profile = body.get("profile")
                    if body.get("all"):
                        state.mouse.reset_all_buttons(profile=profile)
                        self._send_json({"ok": True, "reset": "all"})
                    else:
                        slot = int(body["slot"])
                        action = state.mouse.reset_button(slot, profile=profile)
                        self._send_json({"ok": True, "slot": slot, "action": action})
                    return

                if path == "/api/mouse/macro":
                    index = int(body.get("index", 0))
                    events = list(body.get("events", []))
                    repeat = int(body.get("repeat_count", 1))
                    state.mouse.write_macro(index, events, repeat_count=repeat)
                    self._send_json({"ok": True})
                    return

                if path == "/api/mouse/autoclicker":
                    slot = int(body["slot"])
                    target_code = int(body.get("target_code", 0xF0))
                    mode = int(body.get("mode", 2))
                    engine = str(body.get("engine", "linux"))
                    interval_ms = int(body.get("interval_ms", 5))
                    cps = int(body.get("cps", round(500 / max(1, interval_ms))))
                    if engine == "linux":
                        state.mouse.write_button(
                            slot,
                            {"type": "key", "modifier": 0, "key": TRIGGER_HID_KEY},
                            profile=body.get("profile"),
                        )
                        ac_status = state.autoclicker.start(
                            slot=slot,
                            cps=cps,
                            target_code=target_code,
                            mode="toggle" if mode == 1 else "hold",
                        )
                        self._send_json({"ok": True, "autoclicker": ac_status})
                    else:
                        state.autoclicker.stop()
                        state.mouse.set_autoclicker(
                            slot=slot,
                            target_code=target_code,
                            interval_ms=interval_ms,
                            mode=mode,
                            engine=engine,
                            profile=body.get("profile"),
                        )
                        self._send_json({"ok": True, "autoclicker": state.autoclicker.status()})
                    return

                if path == "/api/mouse/autoclicker/stop":
                    prev_slot = state.autoclicker.status().get("slot")
                    ac_status = state.autoclicker.stop()
                    if body.get("reset_slot", True) and prev_slot is not None:
                        try:
                            state.mouse.reset_button(int(prev_slot))
                        except Exception:
                            pass
                    self._send_json({"ok": True, "autoclicker": ac_status})
                    return

                if path == "/api/mouse/autoclicker/test":
                    dur = float(body.get("duration_sec", 1.0))
                    cps = int(body.get("cps", 100))
                    sent = state.autoclicker.test_burst(duration_sec=dur, cps=cps)
                    self._send_json({"ok": True, "clicks_sent": sent, "autoclicker": state.autoclicker.status()})
                    return

                if path == "/api/dock/sync-time":
                    state.dock.sync_time()
                    self._send_json({"ok": True})
                    return

                if path == "/api/dock/cancel":
                    state.upload_cancel.set()
                    self._send_json({"ok": True})
                    return

                if path == "/api/dock/upload-media":
                    if state.upload_status()["active"]:
                        self._send_json({"error": "Загрузка уже выполняется"}, status=409)
                        return
                    filename = str(body.get("filename", "image.png"))
                    b64 = str(body.get("data_base64", ""))
                    if "," in b64 and b64.startswith("data:"):
                        b64 = b64.split(",", 1)[1]
                    raw_bytes = base64.b64decode(b64)
                    fit_mode = str(body.get("fit_mode", "cover"))
                    rotation = int(body.get("rotation", 0))
                    brightness = float(body.get("brightness", 1.0))
                    contrast = float(body.get("contrast", 1.0))
                    start_sec = float(body.get("start_sec", 0.0))
                    duration_sec = float(body.get("duration_sec", 6.0))
                    fps = float(body.get("fps", 12.0))
                    layer = int(body.get("layer", 0))
                    delay_override = body.get("delay_ms")
                    delay_override_ms = int(delay_override) if delay_override else None
                    chunk_delay_ms = float(body.get("chunk_delay_ms", 2.5))

                    # Stop any live mode before manual upload
                    state.live.stop()

                    frames, previews, delay_ms, kind = load_media_auto(
                        raw_bytes,
                        filename,
                        fit_mode=fit_mode,
                        rotation=rotation,
                        brightness=brightness,
                        contrast=contrast,
                        start_sec=start_sec,
                        duration_sec=duration_sec,
                        fps=fps,
                        delay_override_ms=delay_override_ms,
                    )

                    # Save preview PNG of first frame
                    pbuf = io.BytesIO()
                    previews[0].save(pbuf, format="PNG")
                    preview_png = pbuf.getvalue()
                    state.last_preview_png = preview_png
                    state.agy.save_user_media(frames, delay_ms, layer, filename, kind, preview_png)

                    state.upload_cancel.clear()
                    with state.upload_lock:
                        state.upload_active = True
                        state.upload_sent = 0
                        state.upload_total = len(frames) * 586
                        state.upload_error = ""
                        state.upload_kind = kind

                    def _worker() -> None:
                        try:
                            def _prog(sent: int, total: int) -> None:
                                with state.upload_lock:
                                    state.upload_sent = sent
                                    state.upload_total = total

                            state.dock.upload_frames(
                                frames,
                                layer=layer,
                                delay_ms=delay_ms,
                                chunk_delay_ms=chunk_delay_ms,
                                progress_cb=_prog,
                                cancel_event=state.upload_cancel,
                            )
                        except InterruptedError:
                            with state.upload_lock:
                                state.upload_error = "Отменено пользователем"
                        except Exception as exc:
                            with state.upload_lock:
                                state.upload_error = str(exc)
                        finally:
                            with state.upload_lock:
                                state.upload_active = False

                    threading.Thread(target=_worker, daemon=True, name="aj159-upload").start()
                    self._send_json(
                        {
                            "ok": True,
                            "kind": kind,
                            "frame_count": len(frames),
                            "delay_ms": delay_ms,
                            "preview_data_url": "data:image/png;base64," + base64.b64encode(pbuf.getvalue()).decode("ascii"),
                        }
                    )
                    return

                if path == "/api/dock/live/start":
                    mode = str(body.get("mode", "sysmon"))
                    cfg = dict(body.get("config", {}))
                    state.upload_cancel.set()
                    state.live.start(mode, cfg)
                    self._send_json({"ok": True, "live": state.live.status()})
                    return

                if path == "/api/dock/live/stop":
                    state.live.stop()
                    self._send_json({"ok": True, "live": state.live.status()})
                    return

                if path == "/api/dock/agy-event":
                    ev_state = str(body.get("state", "done"))
                    subtitle = str(body.get("subtitle", ""))
                    force = bool(body.get("force", False))
                    queued = state.agy.trigger(ev_state, subtitle=subtitle, force=force)
                    self._send_json({"ok": True, "queued": queued, "agy": state.agy.status()})
                    return

                if path == "/api/dock/agy-config":
                    enabled = body.get("enabled")
                    layer = body.get("layer")
                    auto_restore_sec = body.get("auto_restore_sec")
                    st = state.agy.configure(
                        enabled=bool(enabled) if enabled is not None else None,
                        layer=int(layer) if layer is not None else None,
                        auto_restore_sec=int(auto_restore_sec) if auto_restore_sec is not None else None,
                    )
                    self._send_json({"ok": True, "agy": st})
                    return

                self._send_json({"error": "Not found"}, status=404)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=400)
            except DeviceError as exc:
                self._send_json({"error": str(exc)}, status=503)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"error": str(exc)}, status=500)

    return Handler


def run_server(host: str = "127.0.0.1", port: int = 15900, device_path: Optional[str] = None) -> None:
    state = AppState(device_path=device_path)
    server = ThreadingHTTPServer((host, port), _make_handler(state))
    print(f"AJAZZ AJ159 APEX Studio запущен: http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановка...")
    finally:
        state.autoclicker.stop()
        state.live.stop()
        state.tx.close()
        server.server_close()
