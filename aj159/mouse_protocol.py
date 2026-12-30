"""AJAZZ AJ159 APEX mouse protocol (verified on 3151:5007 hardware)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from .hid_transport import DeviceError, HidTransport

# Commands
CMD_GET_DANGLE_ID = 0xF1
CMD_RECEIVER_SELECT = 0xF6
CMD_RECEIVER_STATUS = 0xF7
CMD_RECEIVER_READ = 0xFC
CMD_GET_BATTERY = 0x82
CMD_SET_OPTION0 = 0x53
CMD_GET_OPTION0 = 0xD3
CMD_SET_OPTION1 = 0x54
CMD_GET_OPTION1 = 0xD4
CMD_SET_KEY = 0x50
CMD_GET_KEYS = 0xD0
CMD_SET_MACRO = 0x16
CMD_GET_MACRO = 0x96

MAX_PROFILES = 4
MAX_DPI_STAGES = 8
MIN_DPI = 50
MAX_DPI = 30000
BUTTON_SLOTS = 16

POLL_RATE_TO_CODE: dict[int, int] = {
    125: 0x08,
    250: 0x04,
    500: 0x02,
    1000: 0x01,
    2000: 0x84,
    4000: 0x82,
    8000: 0x81,
}
CODE_TO_POLL_RATE: dict[int, int] = {v: k for k, v in POLL_RATE_TO_CODE.items()}

# Option0 offsets
O0_PROFILE = 8
O0_RATE = 9
O0_DEBOUNCE = 10
O0_FLAGS = 12
O0_DOUBLE_CLICK = 14
O0_SLEEP = 40  # u16 LE at O0_SLEEP + 4 == 44
O0_LIFT_CUTOFF = 52
O0_ANGLE_SNAP = 53

# Option0 flags (u16 LE at offset 12)
FLAG_LIGHT_OFF = 1 << 0
FLAG_WHEEL_LIGHT_OFF = 1 << 1
FLAG_RIPPLE_CORRECTION = 1 << 2
FLAG_LED_SELECT = 1 << 3
FLAG_POWER_SAVE = 1 << 4

# Physical button slots on AJ159 APEX
PHYSICAL_BUTTONS: list[dict[str, Any]] = [
    {"slot": 0, "label": "ЛКМ (Left)", "default": "left"},
    {"slot": 1, "label": "ПКМ (Right)", "default": "right"},
    {"slot": 2, "label": "СКМ (Middle)", "default": "middle"},
    {"slot": 4, "label": "Назад (Side 1)", "default": "back"},
    {"slot": 3, "label": "Вперёд (Side 2)", "default": "forward"},
    {"slot": 5, "label": "Кнопка DPI", "default": "dpi_loop"},
    {"slot": 14, "label": "Колесо вверх", "default": "wheel_up"},
    {"slot": 15, "label": "Колесо вниз", "default": "wheel_down"},
]

DEFAULT_BUTTON_ACTIONS: dict[int, dict[str, Any]] = {
    0: {"type": "mouse", "code": 0xF0, "param": 0},
    1: {"type": "mouse", "code": 0xF1, "param": 0},
    2: {"type": "mouse", "code": 0xF2, "param": 0},
    3: {"type": "mouse", "code": 0xF4, "param": 0},
    4: {"type": "mouse", "code": 0xF3, "param": 0},
    5: {"type": "dpi", "op": 0},
    14: {"type": "wheel", "direction": "up"},
    15: {"type": "wheel", "direction": "down"},
}


def is_left_click_action(action: dict[str, Any]) -> bool:
    """Return True iff action is standard Left Mouse Button click (0xF0)."""
    return action.get("type") == "mouse" and int(action.get("code", -1)) == 0xF0

MEDIA_CODES: dict[int, str] = {
    0xCD: "Play / Pause",
    0xB5: "След. трек",
    0xB6: "Пред. трек",
    0xB7: "Стоп",
    0xE2: "Mute",
    0xE9: "Громкость +",
    0xEA: "Громкость -",
}

MOUSE_CODES: dict[int, str] = {
    0xF0: "ЛКМ",
    0xF1: "ПКМ",
    0xF2: "СКМ",
    0xF3: "Назад",
    0xF4: "Вперёд",
    0xF5: "Колесо",
}

DPI_OPS: dict[int, str] = {
    0: "DPI Loop",
    1: "DPI +",
    2: "DPI -",
    4: "Sniper",
}

# Common HID keyboard usage codes for button remapping & macros
KEY_USAGES: dict[str, int] = {
    **{chr(ord("A") + i): 0x04 + i for i in range(26)},
    **{str(i): (0x27 if i == 0 else 0x1D + i) for i in range(10)},
    "Enter": 0x28,
    "Esc": 0x29,
    "Backspace": 0x2A,
    "Tab": 0x2B,
    "Space": 0x2C,
    "-": 0x2D,
    "=": 0x2E,
    "[": 0x2F,
    "]": 0x30,
    "\\": 0x31,
    ";": 0x33,
    "'": 0x34,
    "`": 0x35,
    ",": 0x36,
    ".": 0x37,
    "/": 0x38,
    "CapsLock": 0x39,
    **{f"F{i}": 0x39 + i for i in range(1, 13)},
    "PrintScreen": 0x46,
    "Insert": 0x49,
    "Home": 0x4A,
    "PageUp": 0x4B,
    "Delete": 0x4C,
    "End": 0x4D,
    "PageDown": 0x4E,
    "Right": 0x4F,
    "Left": 0x50,
    "Down": 0x51,
    "Up": 0x52,
    "F24": 0x73,
}
USAGE_TO_KEY: dict[int, str] = {v: k for k, v in KEY_USAGES.items()}

MODIFIER_MAP: dict[str, int] = {
    "none": 0x00,
    "ctrl": 0xE0,
    "shift": 0xE1,
    "alt": 0xE2,
    "win": 0xE3,
}


@dataclass
class ReceiverStatus:
    battery_percent: int
    sleeping: bool
    ready: bool
    raw: bytes = b""

    def to_dict(self) -> dict[str, Any]:
        return {
            "battery_percent": self.battery_percent,
            "sleeping": self.sleeping,
            "ready": self.ready,
            "raw_hex": self.raw[:8].hex(" "),
        }


@dataclass
class MouseOption0:
    """General mouse settings block (GET 0xD3 / SET 0x53), preserves unknown bytes."""

    raw: bytearray

    @classmethod
    def from_bytes(cls, data: bytes | bytearray) -> "MouseOption0":
        buf = bytearray(64)
        n = min(len(data), 64)
        buf[:n] = data[:n]
        return cls(raw=buf)

    @property
    def profile(self) -> int:
        return int(self.raw[O0_PROFILE])

    @profile.setter
    def profile(self, val: int) -> None:
        self.raw[O0_PROFILE] = max(0, min(MAX_PROFILES - 1, int(val)))

    @property
    def poll_rate(self) -> int:
        return CODE_TO_POLL_RATE.get(self.raw[O0_RATE], 1000)

    @poll_rate.setter
    def poll_rate(self, hz: int) -> None:
        code = POLL_RATE_TO_CODE.get(int(hz))
        if code is None:
            raise ValueError(f"Unsupported polling rate: {hz}")
        self.raw[O0_RATE] = code

    @property
    def debounce_ms(self) -> int:
        return int(self.raw[O0_DEBOUNCE])

    @debounce_ms.setter
    def debounce_ms(self, ms: int) -> None:
        self.raw[O0_DEBOUNCE] = max(2, min(30, int(ms)))

    @property
    def double_click(self) -> int:
        return int(self.raw[O0_DOUBLE_CLICK])

    @double_click.setter
    def double_click(self, val: int) -> None:
        self.raw[O0_DOUBLE_CLICK] = max(1, min(255, int(val)))

    @property
    def flags(self) -> int:
        return int.from_bytes(self.raw[O0_FLAGS : O0_FLAGS + 2], "little")

    @flags.setter
    def flags(self, val: int) -> None:
        self.raw[O0_FLAGS : O0_FLAGS + 2] = (int(val) & 0xFFFF).to_bytes(2, "little")

    def has_flag(self, mask: int) -> bool:
        return bool(self.flags & mask)

    def set_flag(self, mask: int, enabled: bool) -> None:
        self.flags = (self.flags | mask) if enabled else (self.flags & ~mask)

    @property
    def sleep_secs(self) -> int:
        return int.from_bytes(self.raw[O0_SLEEP + 4 : O0_SLEEP + 6], "little")

    @sleep_secs.setter
    def sleep_secs(self, secs: int) -> None:
        self.raw[O0_SLEEP + 4 : O0_SLEEP + 6] = max(0, min(65535, int(secs))).to_bytes(2, "little")

    @property
    def lift_cutoff(self) -> int:
        return int(self.raw[O0_LIFT_CUTOFF])

    @lift_cutoff.setter
    def lift_cutoff(self, val: int) -> None:
        self.raw[O0_LIFT_CUTOFF] = max(0, min(2, int(val)))

    @property
    def angle_snap(self) -> bool:
        return self.raw[O0_ANGLE_SNAP] != 0

    @angle_snap.setter
    def angle_snap(self, enabled: bool) -> None:
        self.raw[O0_ANGLE_SNAP] = 1 if enabled else 0

    def to_set_payload(self) -> bytearray:
        buf = bytearray(self.raw)
        buf[0] = CMD_SET_OPTION0
        return buf

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile,
            "poll_rate": self.poll_rate,
            "debounce_ms": self.debounce_ms,
            "double_click": self.double_click,
            "sleep_secs": self.sleep_secs,
            "lift_cutoff": self.lift_cutoff,
            "angle_snap": self.angle_snap,
            "ripple_correction": self.has_flag(FLAG_RIPPLE_CORRECTION),
            "power_save": self.has_flag(FLAG_POWER_SAVE),
            "light_off": self.has_flag(FLAG_LIGHT_OFF),
            "wheel_light_off": self.has_flag(FLAG_WHEEL_LIGHT_OFF),
            "raw_hex": self.raw.hex(" "),
        }

    def apply_dict(self, data: dict[str, Any]) -> None:
        if "profile" in data:
            self.profile = int(data["profile"])
        if "poll_rate" in data:
            self.poll_rate = int(data["poll_rate"])
        if "debounce_ms" in data:
            self.debounce_ms = int(data["debounce_ms"])
        if "double_click" in data:
            self.double_click = int(data["double_click"])
        if "sleep_secs" in data:
            self.sleep_secs = int(data["sleep_secs"])
        if "lift_cutoff" in data:
            self.lift_cutoff = int(data["lift_cutoff"])
        if "angle_snap" in data:
            self.angle_snap = bool(data["angle_snap"])
        if "ripple_correction" in data:
            self.set_flag(FLAG_RIPPLE_CORRECTION, bool(data["ripple_correction"]))
        if "power_save" in data:
            self.set_flag(FLAG_POWER_SAVE, bool(data["power_save"]))
        if "light_off" in data:
            self.set_flag(FLAG_LIGHT_OFF, bool(data["light_off"]))
        if "wheel_light_off" in data:
            self.set_flag(FLAG_WHEEL_LIGHT_OFF, bool(data["wheel_light_off"]))


@dataclass
class MouseOption1:
    """DPI stages block (GET 0xD4 / SET 0x54), preserves unknown bytes and X/Y tables."""

    raw: bytearray

    @classmethod
    def from_bytes(cls, data: bytes | bytearray) -> "MouseOption1":
        buf = bytearray(64)
        n = min(len(data), 64)
        buf[:n] = data[:n]
        return cls(raw=buf)

    @property
    def current_stage(self) -> int:
        return int(self.raw[2])

    @property
    def stage_count(self) -> int:
        return max(1, min(MAX_DPI_STAGES, int(self.raw[3])))

    def get_stages(self) -> list[dict[str, Any]]:
        stages: list[dict[str, Any]] = []
        for i in range(self.stage_count):
            dx = int.from_bytes(self.raw[8 + 2 * i : 10 + 2 * i], "little")
            dy = int.from_bytes(self.raw[24 + 2 * i : 26 + 2 * i], "little")
            co = 40 + 3 * i
            r, g, b = self.raw[co], self.raw[co + 1], self.raw[co + 2]
            stages.append(
                {
                    "index": i,
                    "dpi_x": dx,
                    "dpi_y": dy if dy > 0 else dx,
                    "color": f"#{r:02x}{g:02x}{b:02x}",
                }
            )
        return stages

    def set_stages(
        self,
        current_stage: int,
        stages: list[dict[str, Any]],
    ) -> None:
        if not stages:
            raise ValueError("Need at least 1 DPI stage")
        n = min(len(stages), MAX_DPI_STAGES)
        self.raw[2] = max(0, min(n - 1, int(current_stage)))
        self.raw[3] = n
        for i in range(n):
            st = stages[i]
            dx = max(MIN_DPI, min(MAX_DPI, int(st.get("dpi_x", st.get("dpi", 800)))))
            dy = max(MIN_DPI, min(MAX_DPI, int(st.get("dpi_y", dx))))
            self.raw[8 + 2 * i : 10 + 2 * i] = dx.to_bytes(2, "little")
            self.raw[24 + 2 * i : 26 + 2 * i] = dy.to_bytes(2, "little")
            color = str(st.get("color", "")).lstrip("#")
            if len(color) == 6:
                try:
                    co = 40 + 3 * i
                    self.raw[co] = int(color[0:2], 16)
                    self.raw[co + 1] = int(color[2:4], 16)
                    self.raw[co + 2] = int(color[4:6], 16)
                except ValueError:
                    pass

    def to_set_payload(self, profile: int) -> bytearray:
        buf = bytearray(self.raw)
        buf[0] = CMD_SET_OPTION1
        buf[1] = max(0, min(MAX_PROFILES - 1, int(profile)))
        return buf

    def to_dict(self) -> dict[str, Any]:
        return {
            "current_stage": self.current_stage,
            "stage_count": self.stage_count,
            "stages": self.get_stages(),
            "raw_hex": self.raw.hex(" "),
        }


def decode_button_action(raw4: bytes | bytearray) -> dict[str, Any]:
    """Decode a 4-byte button slot action into a UI-friendly dictionary."""
    b0, b1, b2, b3 = raw4[0], raw4[1], raw4[2], raw4[3]
    hex_str = bytes(raw4).hex(" ")

    if (b0, b1, b2, b3) == (0, 0, 0, 0):
        return {"type": "disabled", "label": "Отключено", "raw_hex": hex_str}

    if b0 == 0x01 and b1 == 0x00:
        if b2 == 0xF5:
            direction = "up" if b3 == 0x01 else "down"
            return {
                "type": "wheel",
                "direction": direction,
                "label": "Колесо вверх" if direction == "up" else "Колесо вниз",
                "raw_hex": hex_str,
            }
        return {
            "type": "mouse",
            "code": b2,
            "param": b3,
            "label": MOUSE_CODES.get(b2, f"Mouse 0x{b2:02X}"),
            "raw_hex": hex_str,
        }

    if b0 == 0x00 and b2 != 0:
        if b1 == 0x00 and b2 == 0x73:
            return {
                "type": "key",
                "modifier": b1,
                "modifier_name": "none",
                "key": b2,
                "key_name": "F24",
                "label": "⚡ Автокликер (Linux)",
                "raw_hex": hex_str,
            }
        mod_name = next((k for k, v in MODIFIER_MAP.items() if v == b1), "none")
        key_name = USAGE_TO_KEY.get(b2, f"0x{b2:02X}")
        label = key_name if mod_name == "none" else f"{mod_name.capitalize()}+{key_name}"
        return {
            "type": "key",
            "modifier": b1,
            "modifier_name": mod_name,
            "key": b2,
            "key_name": key_name,
            "label": label,
            "raw_hex": hex_str,
        }

    if b0 == 0x03 and b1 == 0x00:
        code = int.from_bytes([b2, b3], "little")
        return {
            "type": "media",
            "code": code,
            "label": MEDIA_CODES.get(code, f"Media 0x{code:03X}"),
            "raw_hex": hex_str,
        }

    if b0 == 0x14 and b1 == 0x00:
        return {
            "type": "dpi",
            "op": b2,
            "label": DPI_OPS.get(b2, f"DPI op {b2}"),
            "raw_hex": hex_str,
        }

    if b0 == 0x0B:
        btn_name = MOUSE_CODES.get(b1, f"0x{b1:02X}")
        interval = max(1, b2)
        cps_val = 500.0 / interval
        cps_str = f"{cps_val:.1f}" if cps_val < 10 else str(round(cps_val))
        if b3 == 0:
            label = f"Автокликер: {btn_name} (~{cps_str} КПС, пока зажата)"
        else:
            label = f"Автокликер: {btn_name} ({b3}×, ~{cps_str} КПС)"
        return {
            "type": "fire",
            "code": b1,
            "interval_ms": b2,
            "count": b3,
            "label": label,
            "raw_hex": hex_str,
        }

    if b0 == 0x09 and b3 == 0:
        if b2 == 15:
            mode_lbl = "пока зажата" if b1 == 2 else ("вкл/выкл" if b1 == 1 else "повтор")
            return {
                "type": "macro",
                "mode": b1,
                "index": b2,
                "label": f"⚡ Автокликер ({mode_lbl})",
                "raw_hex": hex_str,
            }
        return {
            "type": "macro",
            "mode": b1,
            "index": b2,
            "label": f"Макрос #{b2 + 1}",
            "raw_hex": hex_str,
        }

    return {"type": "raw", "raw_hex": hex_str, "label": f"RAW [{hex_str}]"}


def encode_button_action(action: dict[str, Any]) -> bytes:
    """Encode a UI action dict into 4 bytes for SET 0x50."""
    t = action.get("type", "disabled")
    if t == "disabled":
        return b"\x00\x00\x00\x00"
    if t == "mouse":
        return bytes([0x01, 0x00, int(action["code"]) & 0xFF, int(action.get("param", 0)) & 0xFF])
    if t == "wheel":
        param = 0x01 if action.get("direction", "up") == "up" else 0xFF
        return bytes([0x01, 0x00, 0xF5, param])
    if t == "key":
        mod = action.get("modifier")
        if mod is None:
            mod = MODIFIER_MAP.get(str(action.get("modifier_name", "none")).lower(), 0)
        key = action.get("key")
        if key is None:
            key = KEY_USAGES.get(str(action.get("key_name", "A")), 0x04)
        return bytes([0x00, int(mod) & 0xFF, int(key) & 0xFF, 0x00])
    if t == "media":
        code = int(action["code"]) & 0xFFFF
        return bytes([0x03, 0x00, code & 0xFF, (code >> 8) & 0xFF])
    if t == "dpi":
        return bytes([0x14, 0x00, int(action.get("op", 0)) & 0xFF, 0x00])
    if t == "fire":
        code = int(action.get("code", 0xF0)) & 0xFF
        if code not in (0xF0, 0xF1, 0xF2, 0xF3, 0xF4):
            code = 0xF0
        return bytes([
            0x0B,
            code,
            max(1, min(255, int(action.get("interval_ms", 25)))),
            max(0, min(255, int(action.get("count", 3)))),
        ])
    if t == "macro":
        return bytes([
            0x09,
            max(0, min(2, int(action.get("mode", 0)))),
            max(0, min(15, int(action.get("index", 0)))),
            0x00,
        ])
    if t == "raw":
        parts = str(action["raw_hex"]).replace(",", " ").split()
        raw = bytes(int(p, 16) for p in parts[:4])
        if len(raw) != 4:
            raise ValueError("RAW action must be 4 hex bytes")
        return raw
    raise ValueError(f"Unknown button action type: {t}")


def encode_macro_pages(index: int, events: list[dict[str, Any]], repeat_count: int = 1) -> list[bytearray]:
    """Encode onboard RY macro pages (CMD 0x16, 56 bytes per page).

    Each event: {"key": "A" | int, "down": bool, "delay_ms": int}
    """
    stream = bytearray()
    stream.extend(max(1, min(65535, int(repeat_count))).to_bytes(2, "little"))
    for ev in events:
        key = ev.get("key", 0x04)
        usage = KEY_USAGES.get(key, 0x04) if isinstance(key, str) else int(key)
        usage &= 0xFF
        down = bool(ev.get("down", True))
        delay = max(0, min(65535, int(ev.get("delay_ms", 20))))
        if 1 <= delay <= 127:
            flag_delay = (0x80 if down else 0x00) | delay
            stream.append(usage)
            stream.append(flag_delay)
        else:
            # Extended delay encoding matches PeriCore's RY macro format (delay == 0 or > 127)
            stream.append(usage)
            stream.append(0x80 if down else 0x00)
            stream.extend(delay.to_bytes(2, "little"))

    last_nz = 0
    for i in range(len(stream) - 1, -1, -1):
        if stream[i] != 0:
            last_nz = i
            break
    total_len = (last_nz + 1) & 0xFF

    pages: list[bytearray] = []
    chunk_size = 56
    total_pages = max(1, (len(stream) + chunk_size - 1) // chunk_size)
    for p_idx in range(total_pages):
        chunk = stream[p_idx * chunk_size : (p_idx + 1) * chunk_size]
        is_last = 1 if p_idx == total_pages - 1 else 0
        payload = bytearray(64)
        payload[0] = CMD_SET_MACRO
        payload[1] = max(0, min(19, int(index)))
        payload[2] = p_idx
        payload[3] = total_len
        payload[4] = is_last
        payload[8 : 8 + len(chunk)] = chunk
        pages.append(payload)
    return pages


class Aj159Mouse:
    """High-level interface for AJAZZ AJ159 APEX mouse settings."""

    def __init__(self, transport: HidTransport) -> None:
        self.tx = transport
        self._last_profile = 0

    def get_status(self) -> ReceiverStatus:
        """Read receiver F7 status (battery, awake, ready)."""
        info = self.tx.open()
        if not info.is_receiver:
            r = self.tx.query([CMD_GET_BATTERY], bit7=True)
            pct = int(r[1]) if r[0] == CMD_GET_BATTERY and 0 <= r[1] <= 100 else 0
            return ReceiverStatus(battery_percent=pct, sleeping=False, ready=True, raw=r)

        r = self.tx.query([CMD_RECEIVER_STATUS], bit7=False)
        battery = int(r[2]) if 1 <= r[2] <= 100 else 0
        sleeping = r[4] != 0
        ready = (r[4] == 0) and (r[5] == 1)
        return ReceiverStatus(battery_percent=battery, sleeping=sleeping, ready=ready, raw=r)

    def get_dangle_id(self) -> int:
        r = self.tx.query([CMD_GET_DANGLE_ID], bit7=True)
        if r[0] == CMD_GET_DANGLE_ID:
            return int.from_bytes(r[1:3], "little")
        return 0

    def _wait_ready(self, timeout_s: float = 2.0) -> ReceiverStatus:
        deadline = time.monotonic() + timeout_s
        last = None
        while time.monotonic() < deadline:
            st = self.get_status()
            last = st
            if st.ready:
                time.sleep(0.001)
                return st
            time.sleep(0.05)
        raw = last.raw[:7].hex(" ") if last else "none"
        raise DeviceError(
            f"Мышь спит или занята — пошевели мышкой и повтори (status: {raw})"
        )

    def _receiver_send(self, payload: bytes | bytearray) -> None:
        self._wait_ready()
        self.tx.send_feature([CMD_RECEIVER_SELECT, 0x05], bit7=False)
        time.sleep(0.010)
        self.tx.send_feature(payload, bit7=True)
        time.sleep(0.005)

    def _query_cmd(self, payload: bytes | bytearray) -> bytes:
        with self.tx.lock:
            info = self.tx.open()
            if not info.is_receiver:
                return self.tx.query(payload, bit7=True, wait_ms=5.0)
            self._receiver_send(payload)
            self._wait_ready()
            time.sleep(0.010)
            self.tx.send_feature([CMD_RECEIVER_READ], bit7=False)
            return self.tx.get_feature()

    def _write_cmd(self, payload: bytes | bytearray) -> None:
        with self.tx.lock:
            info = self.tx.open()
            if not info.is_receiver:
                self.tx.send_feature(payload, bit7=True)
                time.sleep(0.005)
                return
            self._receiver_send(payload)
            self._wait_ready()

    def read_option0(self) -> MouseOption0:
        r = self._query_cmd([CMD_GET_OPTION0])
        if r[0] != CMD_GET_OPTION0:
            raise DeviceError(f"Unexpected D3 echo: 0x{r[0]:02X}")
        opt = MouseOption0.from_bytes(r)
        if 0 <= opt.profile < MAX_PROFILES:
            self._last_profile = opt.profile
        return opt

    def write_option0(self, opt: MouseOption0) -> None:
        self._write_cmd(opt.to_set_payload())
        self._last_profile = opt.profile

    def read_option1(self, profile: int | None = None) -> MouseOption1:
        prof = self._last_profile if profile is None else int(profile)
        r = self._query_cmd([CMD_GET_OPTION1, prof])
        if r[0] != CMD_GET_OPTION1:
            raise DeviceError(f"Unexpected D4 echo: 0x{r[0]:02X}")
        return MouseOption1.from_bytes(r)

    def write_option1(self, opt: MouseOption1, profile: int | None = None) -> None:
        prof = self._last_profile if profile is None else int(profile)
        self._write_cmd(opt.to_set_payload(prof))

    def read_buttons(self, profile: int | None = None) -> list[dict[str, Any]]:
        prof = self._last_profile if profile is None else int(profile)
        r = self._query_cmd([CMD_GET_KEYS, prof])
        slots = [decode_button_action(r[i * 4 : i * 4 + 4]) for i in range(BUTTON_SLOTS)]
        physical = []
        for meta in PHYSICAL_BUTTONS:
            idx = meta["slot"]
            entry = dict(meta)
            entry["action"] = slots[idx]
            default_act = DEFAULT_BUTTON_ACTIONS.get(idx)
            if default_act is not None:
                entry["default_action"] = dict(default_act)
            physical.append(entry)
        return physical

    def write_button(
        self,
        slot: int,
        action: dict[str, Any],
        profile: int | None = None,
        allow_no_lmb: bool = False,
    ) -> None:
        prof = self._last_profile if profile is None else int(profile)
        slot_i = max(0, min(BUTTON_SLOTS - 1, int(slot)))

        if not allow_no_lmb and not is_left_click_action(action):
            current = self.read_buttons(prof)
            has_other_lmb = any(
                b["slot"] != slot_i and is_left_click_action(b["action"])
                for b in current
            )
            if not has_other_lmb:
                raise ValueError(
                    "Защита от блокировки: нельзя убрать последнюю ЛКМ! "
                    "Сначала назначь ЛКМ на другую кнопку."
                )

        raw4 = encode_button_action(action)
        payload = bytearray(64)
        payload[0] = CMD_SET_KEY
        payload[1] = prof
        payload[2] = slot_i
        payload[8:12] = raw4
        self._write_cmd(payload)

    def reset_button(self, slot: int, profile: int | None = None) -> dict[str, Any]:
        slot_i = int(slot)
        default_action = DEFAULT_BUTTON_ACTIONS.get(slot_i)
        if default_action is None:
            raise ValueError(f"Нет действия по умолчанию для слота {slot_i}")
        self.write_button(slot_i, default_action, profile=profile, allow_no_lmb=(slot_i == 0))
        return dict(default_action)

    def reset_all_buttons(self, profile: int | None = None) -> None:
        prof = self._last_profile if profile is None else int(profile)
        # Restore slot 0 (LMB) first so the anti-lockout guard always stays satisfied.
        for slot_i in sorted(DEFAULT_BUTTON_ACTIONS.keys()):
            action = DEFAULT_BUTTON_ACTIONS[slot_i]
            self.write_button(slot_i, action, profile=prof, allow_no_lmb=True)

    def read_macro(self, index: int, pages: int = 2) -> bytes:
        out = bytearray()
        for p_idx in range(pages):
            r = self._query_cmd([CMD_GET_MACRO, max(0, min(19, int(index))), p_idx])
            out.extend(r[:56])
        return bytes(out)

    def write_macro(self, index: int, events: list[dict[str, Any]], repeat_count: int = 1) -> None:
        pages = encode_macro_pages(index, events, repeat_count=repeat_count)
        for p in pages:
            self._write_cmd(p)
        time.sleep(0.5)

    def set_autoclicker(
        self,
        slot: int,
        target_code: int = 0xF0,
        interval_ms: int = 5,
        mode: int = 2,
        macro_slot: int = 0,
        engine: str = "macro",
        profile: int | None = None,
    ) -> None:
        """Configure a high-speed hardware autoclicker.

        engine="macro": packs 20 click cycles (40 events, 82 bytes) into onboard macro slot 15
                        to avoid firmware inter-loop restart pauses on WhileHeld macros.
        engine="fire":  uses native Rapid Fire (0x0B) button action.
        """
        prof = self._last_profile if profile is None else int(profile)
        slot_i = max(0, min(BUTTON_SLOTS - 1, int(slot)))

        # Enforce LMB anti-lockout guard before writing anything
        current = self.read_buttons(prof)
        has_other_lmb = any(
            b["slot"] != slot_i and is_left_click_action(b["action"])
            for b in current
        )
        if not has_other_lmb:
            raise ValueError(
                "Защита от блокировки: нельзя убрать последнюю ЛКМ! "
                "Сначала назначь ЛКМ на другую кнопку."
            )

        code = int(target_code) & 0xFF
        if code not in (0xF0, 0xF1, 0xF2):
            code = 0xF0

        if engine == "fire":
            action = {
                "type": "fire",
                "code": code,
                "interval_ms": max(1, min(255, int(interval_ms))),
                "count": 255,
            }
            self.write_button(slot_i, action, profile=prof)
            return

        action = {"type": "macro", "mode": max(1, min(2, int(mode))), "index": int(macro_slot)}
        delay = max(1, min(127, int(interval_ms)))
        events = [
            ev
            for _ in range(20)
            for ev in (
                {"key": code, "down": True, "delay_ms": delay},
                {"key": code, "down": False, "delay_ms": delay},
            )
        ]
        self.write_macro(macro_slot, events, repeat_count=1)
        self.write_button(slot_i, action, profile=prof)

    def get_full_state(self) -> dict[str, Any]:
        with self.tx.lock:
            status = self.get_status()
            opt0 = self.read_option0()
            opt1 = self.read_option1(opt0.profile)
            buttons = self.read_buttons(opt0.profile)
            return {
                "status": status.to_dict(),
                "option0": opt0.to_dict(),
                "option1": opt1.to_dict(),
                "buttons": buttons,
                "meta": {
                    "poll_rates": list(POLL_RATE_TO_CODE.keys()),
                    "media_codes": [{"code": k, "label": v} for k, v in MEDIA_CODES.items()],
                    "mouse_codes": [{"code": k, "label": v} for k, v in MOUSE_CODES.items()],
                    "dpi_ops": [{"op": k, "label": v} for k, v in DPI_OPS.items()],
                    "key_names": list(KEY_USAGES.keys()),
                },
            }
