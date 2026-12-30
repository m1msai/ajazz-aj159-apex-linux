"""Zero-root Linux uinput + /dev/hidraw* software autoclicker for AJAZZ AJ159 APEX.

Trigger button on the mouse is mapped to harmless HID key F24 (0x73).
Reader thread monitors the AJAZZ keyboard HID interface (Report ID 0x07).
Clicker thread injects exact-rate mouse clicks via /dev/uinput (1..500 CPS).
"""

from __future__ import annotations

import glob
import json
import os
import select
import threading
import time
from typing import Any, Optional

import evdev
from evdev import ecodes

TRIGGER_HID_KEY = 0x73  # F24
KBD_DESC_MAGIC = bytes.fromhex("05010906a1018507")
STATE_FILE = os.path.expanduser("~/.local/share/aj159-apex/autoclicker.json")
TARGET_CODE_TO_ECODE: dict[int, int] = {
    0xF0: ecodes.BTN_LEFT,
    0xF1: ecodes.BTN_RIGHT,
    0xF2: ecodes.BTN_MIDDLE,
}


def find_ajazz_kbd_hidraw() -> Optional[str]:
    """Locate the AJAZZ keyboard HID interface (Report ID 0x07, e.g. /dev/hidraw5)."""
    for sys_path in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uevent_path = os.path.join(sys_path, "device", "uevent")
        try:
            with open(uevent_path, "r", encoding="utf-8", errors="ignore") as f:
                uevent = f.read()
        except OSError:
            continue
        if "00003151:00005007" not in uevent.upper() and "00003151:00005008" not in uevent.upper():
            continue
        desc_path = os.path.join(sys_path, "device", "report_descriptor")
        try:
            with open(desc_path, "rb") as f:
                desc = f.read()
        except OSError:
            continue
        if KBD_DESC_MAGIC in desc:
            return os.path.join("/dev", os.path.basename(sys_path))
    return None


class SoftwareAutoclicker:
    """Thread-safe uinput click injector driven by F24 trigger on AJAZZ hidraw keyboard."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._trigger_event = threading.Event()
        self._reader_thread: Optional[threading.Thread] = None
        self._clicker_thread: Optional[threading.Thread] = None

        self._enabled = False
        self._clicking = False
        self._slot: Optional[int] = None
        self._cps = 100
        self._target_code = 0xF0
        self._mode = "hold"  # "hold" or "toggle"
        self._hidraw_path: Optional[str] = None
        self._clicks_sent = 0
        self._last_error = ""

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "active_clicking": self._clicking,
                "slot": self._slot,
                "cps": self._cps,
                "target_code": self._target_code,
                "mode": self._mode,
                "hidraw_path": self._hidraw_path,
                "clicks_sent": self._clicks_sent,
                "last_error": self._last_error,
            }

    def _save_state(self, enabled: bool) -> None:
        try:
            os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
            with self._lock:
                data = {
                    "enabled": bool(enabled),
                    "slot": self._slot,
                    "cps": self._cps,
                    "target_code": self._target_code,
                    "mode": self._mode,
                }
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def restore_from_disk(self) -> bool:
        """Auto-resume autoclicker on startup if it was previously enabled."""
        if not os.path.isfile(STATE_FILE):
            return False
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not data.get("enabled") or data.get("slot") is None:
                return False
            self.start(
                slot=int(data["slot"]),
                cps=int(data.get("cps", 100)),
                target_code=int(data.get("target_code", 0xF0)),
                mode=str(data.get("mode", "hold")),
            )
            return True
        except Exception:
            return False

    def start(
        self,
        slot: int,
        cps: int = 100,
        target_code: int = 0xF0,
        mode: str = "hold",
    ) -> dict[str, Any]:
        self.stop(persist=False)

        hid_path = find_ajazz_kbd_hidraw()
        if not hid_path:
            raise RuntimeError("Не найден клавиатурный HID-интерфейс AJAZZ (hidraw5)")

        cps = max(1, min(500, int(cps)))
        if target_code not in TARGET_CODE_TO_ECODE:
            target_code = 0xF0
        mode_str = "toggle" if mode == "toggle" else "hold"

        self._stop_event = threading.Event()
        self._trigger_event = threading.Event()

        with self._lock:
            self._enabled = True
            self._clicking = False
            self._slot = int(slot)
            self._cps = cps
            self._target_code = int(target_code)
            self._mode = mode_str
            self._hidraw_path = hid_path
            self._clicks_sent = 0
            self._last_error = ""

        self._save_state(True)

        self._reader_thread = threading.Thread(
            target=self._reader_loop,
            args=(hid_path, mode_str, self._stop_event, self._trigger_event),
            daemon=True,
            name="aj159-ac-reader",
        )
        self._clicker_thread = threading.Thread(
            target=self._clicker_loop,
            args=(cps, TARGET_CODE_TO_ECODE[target_code], self._stop_event, self._trigger_event),
            daemon=True,
            name="aj159-ac-clicker",
        )
        self._reader_thread.start()
        self._clicker_thread.start()
        return self.status()

    def stop(self, persist: bool = True) -> dict[str, Any]:
        self._stop_event.set()
        self._trigger_event.clear()
        rt = self._reader_thread
        ct = self._clicker_thread
        self._reader_thread = None
        self._clicker_thread = None
        if rt is not None and rt.is_alive():
            rt.join(timeout=1.5)
        if ct is not None and ct.is_alive():
            ct.join(timeout=1.5)
        with self._lock:
            self._enabled = False
            self._clicking = False
        if persist:
            self._save_state(False)
        return self.status()

    def _reader_loop(
        self,
        hid_path: str,
        mode: str,
        stop: threading.Event,
        trigger: threading.Event,
    ) -> None:
        fd: Optional[int] = None
        prev_pressed = False
        toggle_on = False
        try:
            fd = os.open(hid_path, os.O_RDONLY | os.O_NONBLOCK)
            while not stop.is_set():
                rlist, _, _ = select.select([fd], [], [], 0.1)
                if not rlist:
                    continue
                try:
                    pkt = os.read(fd, 64)
                except BlockingIOError:
                    continue
                if not pkt or pkt[0] != 0x07 or len(pkt) < 8:
                    continue
                pressed = TRIGGER_HID_KEY in pkt[2 : len(pkt)]
                if mode == "toggle":
                    if pressed and not prev_pressed:
                        toggle_on = not toggle_on
                        if toggle_on:
                            trigger.set()
                        else:
                            trigger.clear()
                        with self._lock:
                            self._clicking = toggle_on
                else:
                    if pressed != prev_pressed:
                        if pressed:
                            trigger.set()
                        else:
                            trigger.clear()
                        with self._lock:
                            self._clicking = pressed
                prev_pressed = pressed
        except Exception as exc:
            with self._lock:
                self._last_error = f"HID reader: {exc}"
        finally:
            trigger.clear()
            with self._lock:
                self._clicking = False
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def _clicker_loop(
        self,
        cps: int,
        btn_ecode: int,
        stop: threading.Event,
        trigger: threading.Event,
    ) -> None:
        ui: Optional[evdev.UInput] = None
        half_period = 0.5 / float(max(1, cps))
        btn_down = False
        try:
            ui = evdev.UInput(
                {
                    ecodes.EV_KEY: [ecodes.BTN_LEFT, ecodes.BTN_RIGHT, ecodes.BTN_MIDDLE],
                    ecodes.EV_REL: [ecodes.REL_X, ecodes.REL_Y],
                },
                name="AJAZZ AJ159 Autoclicker",
            )
            while not stop.is_set():
                if not trigger.wait(timeout=0.05):
                    continue
                next_t = time.perf_counter()
                while trigger.is_set() and not stop.is_set():
                    ui.write(ecodes.EV_KEY, btn_ecode, 1)
                    ui.syn()
                    btn_down = True
                    next_t += half_period
                    rem = next_t - time.perf_counter()
                    if rem > 0.0015:
                        time.sleep(rem - 0.0008)
                    while time.perf_counter() < next_t and not stop.is_set() and trigger.is_set():
                        pass

                    ui.write(ecodes.EV_KEY, btn_ecode, 0)
                    ui.syn()
                    btn_down = False
                    with self._lock:
                        self._clicks_sent += 1
                    next_t += half_period
                    rem = next_t - time.perf_counter()
                    if rem > 0.0015:
                        time.sleep(rem - 0.0008)
                    while time.perf_counter() < next_t and not stop.is_set() and trigger.is_set():
                        pass
        except Exception as exc:
            with self._lock:
                self._last_error = f"uinput: {exc}"
        finally:
            if ui is not None:
                if btn_down:
                    try:
                        ui.write(ecodes.EV_KEY, btn_ecode, 0)
                        ui.syn()
                    except Exception:
                        pass
                try:
                    ui.close()
                except Exception:
                    pass

    def test_burst(self, duration_sec: float = 1.0, cps: int = 100) -> int:
        """Fire a short safe burst of clicks to verify uinput injection."""
        duration_sec = max(0.1, min(3.0, float(duration_sec)))
        cps = max(1, min(500, int(cps)))

        with self._lock:
            running = self._enabled and self._clicker_thread is not None and self._clicker_thread.is_alive()
            before = self._clicks_sent

        if running:
            self._trigger_event.set()
            with self._lock:
                self._clicking = True
            try:
                time.sleep(duration_sec)
            finally:
                self._trigger_event.clear()
                with self._lock:
                    self._clicking = False
                    after = self._clicks_sent
            return max(0, after - before)

        # Standalone temporary UInput burst
        ui = evdev.UInput(
            {
                ecodes.EV_KEY: [ecodes.BTN_LEFT, ecodes.BTN_RIGHT, ecodes.BTN_MIDDLE],
                ecodes.EV_REL: [ecodes.REL_X, ecodes.REL_Y],
            },
            name="AJAZZ AJ159 Autoclicker Test",
        )
        time.sleep(0.35)  # Give KWin/libinput time to register the virtual mouse
        half_period = 0.5 / float(cps)
        count = 0
        btn_down = False
        end_t = time.perf_counter() + duration_sec
        next_t = time.perf_counter()
        try:
            while time.perf_counter() < end_t:
                ui.write(ecodes.EV_KEY, ecodes.BTN_LEFT, 1)
                ui.syn()
                btn_down = True
                next_t += half_period
                rem = next_t - time.perf_counter()
                if rem > 0.0015:
                    time.sleep(rem - 0.0008)
                while time.perf_counter() < next_t:
                    pass
                ui.write(ecodes.EV_KEY, ecodes.BTN_LEFT, 0)
                ui.syn()
                btn_down = False
                count += 1
                next_t += half_period
                rem = next_t - time.perf_counter()
                if rem > 0.0015:
                    time.sleep(rem - 0.0008)
                while time.perf_counter() < next_t:
                    pass
        finally:
            if btn_down:
                ui.write(ecodes.EV_KEY, ecodes.BTN_LEFT, 0)
                ui.syn()
            ui.close()
        return count


def is_trigger_pressed_packet(pkt: bytes) -> bool:
    """Return True if a Report ID 0x07 HID packet has TRIGGER_HID_KEY (F24) pressed."""
    return bool(pkt) and pkt[0] == 0x07 and len(pkt) >= 8 and (TRIGGER_HID_KEY in pkt[2 : len(pkt)])


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="Standalone AJ159 uinput autoclicker test")
    p.add_argument("--test", type=int, default=100, help="CPS for test burst")
    p.add_argument("--sec", type=float, default=1.5, help="Duration in seconds")
    args = p.parse_args()
    ac = SoftwareAutoclicker()
    sent = ac.test_burst(duration_sec=args.sec, cps=args.test)
    print(f"Sent {sent} clicks in {args.sec:.2f}s (~{sent / max(0.01, args.sec):.1f} CPS)")
