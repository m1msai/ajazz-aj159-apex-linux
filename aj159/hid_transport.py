"""Direct Linux /dev/hidraw* transport via fcntl.ioctl (zero pip deps)."""

from __future__ import annotations

import fcntl
import glob
import os
import threading
import time
from dataclasses import dataclass
from typing import Optional

# Supported VID:PID pairs (receiver first, wired fallbacks included).
SUPPORTED_DEVICES: tuple[tuple[int, int, str], ...] = (
    (0x3151, 0x5007, "AJAZZ AJ159 APEX 2.4G 8K Receiver"),
    (0x3151, 0x5008, "AJAZZ AJ159 APEX Wired"),
    (0x3151, 0x4026, "AJAZZ AJ159 Wired"),
)

# Vendor feature report descriptor signature:
# Usage Page (0xFFFF), Usage (0x02), Report Count (64), Report Size (8), Feature
VENDOR_DESC_MAGIC = bytes.fromhex("06ffff0902")
FEATURE_COUNT_MAGIC = bytes.fromhex("95407508b102")

REPORT_LEN = 65  # 1-byte report ID (0x00) + 64-byte payload
PAYLOAD_LEN = 64


def _ioctl_code(direction: int, typ: str, nr: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (ord(typ) << 8) | nr


HIDIOCSFEATURE_65 = _ioctl_code(3, "H", 0x06, REPORT_LEN)
HIDIOCGFEATURE_65 = _ioctl_code(3, "H", 0x07, REPORT_LEN)


def apply_bit7(payload: bytes | bytearray) -> bytearray:
    """Pad/truncate payload to 64 bytes and write BIT7 checksum at byte 7."""
    buf = bytearray(PAYLOAD_LEN)
    n = min(len(payload), PAYLOAD_LEN)
    buf[:n] = payload[:n]
    buf[7] = (0xFF - (sum(buf[:7]) & 0xFF)) & 0xFF
    return buf


def pad_payload(payload: bytes | bytearray) -> bytearray:
    """Pad/truncate payload to 64 bytes without modifying checksum byte."""
    buf = bytearray(PAYLOAD_LEN)
    n = min(len(payload), PAYLOAD_LEN)
    buf[:n] = payload[:n]
    return buf


class DeviceError(RuntimeError):
    """Raised when the HID device is missing, inaccessible, or returns an error."""


@dataclass
class DeviceInfo:
    path: str
    vid: int
    pid: int
    name: str
    is_receiver: bool
    phys: str = ""


def _parse_uevent(uevent_path: str) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        with open(uevent_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if "=" in line:
                    k, v = line.strip().split("=", 1)
                    out[k] = v
    except OSError:
        pass
    return out


def discover_devices() -> list[DeviceInfo]:
    """Find matching AJAZZ AJ159 APEX vendor hidraw interfaces."""
    found: list[DeviceInfo] = []
    supported_map = {(v, p): label for v, p, label in SUPPORTED_DEVICES}

    for sys_path in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uevent = _parse_uevent(os.path.join(sys_path, "device", "uevent"))
        hid_id = uevent.get("HID_ID", "")
        parts = hid_id.split(":")
        if len(parts) != 3:
            continue
        try:
            vid = int(parts[1], 16)
            pid = int(parts[2], 16)
        except ValueError:
            continue

        if (vid, pid) not in supported_map:
            continue

        desc_path = os.path.join(sys_path, "device", "report_descriptor")
        try:
            with open(desc_path, "rb") as f:
                desc = f.read()
        except OSError:
            continue

        if VENDOR_DESC_MAGIC not in desc or FEATURE_COUNT_MAGIC not in desc:
            continue

        dev_node = os.path.join("/dev", os.path.basename(sys_path))
        found.append(
            DeviceInfo(
                path=dev_node,
                vid=vid,
                pid=pid,
                name=supported_map[(vid, pid)],
                is_receiver=(pid == 0x5007),
                phys=uevent.get("HID_PHYS", ""),
            )
        )

    # Prefer receiver if both receiver and wired are attached.
    found.sort(key=lambda d: (0 if d.is_receiver else 1, d.path))
    return found


class HidTransport:
    """Thread-safe /dev/hidraw* feature-report transport for AJ159 APEX."""

    def __init__(self, device_path: Optional[str] = None) -> None:
        self._explicit_path = device_path
        self._fd: Optional[int] = None
        self._info: Optional[DeviceInfo] = None
        self.lock = threading.RLock()

    @property
    def info(self) -> Optional[DeviceInfo]:
        return self._info

    @property
    def is_open(self) -> bool:
        return self._fd is not None

    def open(self) -> DeviceInfo:
        with self.lock:
            if self._fd is not None and self._info is not None:
                return self._info

            if self._explicit_path:
                devices = [d for d in discover_devices() if d.path == self._explicit_path]
                info = devices[0] if devices else DeviceInfo(
                    path=self._explicit_path,
                    vid=0x3151,
                    pid=0x5007,
                    name="AJAZZ AJ159 APEX",
                    is_receiver=True,
                )
            else:
                devices = discover_devices()
                if not devices:
                    raise DeviceError(
                        "Мышь AJAZZ AJ159 APEX (3151:5007) не найдена. "
                        "Проверь подключение ресивера/док-станции."
                    )
                info = devices[0]

            try:
                fd = os.open(info.path, os.O_RDWR)
            except PermissionError as exc:
                raise DeviceError(
                    f"Нет прав на {info.path}. Установи udev-правило: "
                    f"sudo cp udev/99-ajazz-aj159.rules /etc/udev/rules.d/ && "
                    f"sudo udevadm control --reload-rules && sudo udevadm trigger"
                ) from exc
            except OSError as exc:
                raise DeviceError(f"Не удалось открыть {info.path}: {exc}") from exc

            self._fd = fd
            self._info = info
            return info

    def close(self) -> None:
        with self.lock:
            if self._fd is not None:
                try:
                    os.close(self._fd)
                except OSError:
                    pass
                self._fd = None
                self._info = None

    def reconnect(self) -> DeviceInfo:
        with self.lock:
            self.close()
            return self.open()

    def _ensure_open(self) -> int:
        if self._fd is None:
            self.open()
        assert self._fd is not None
        return self._fd

    def send_feature(self, payload: bytes | bytearray, bit7: bool = False) -> None:
        """Send a 65-byte feature report (report ID 0x00 + 64-byte payload)."""
        with self.lock:
            fd = self._ensure_open()
            body = apply_bit7(payload) if bit7 else pad_payload(payload)
            buf = bytearray(REPORT_LEN)
            buf[0] = 0x00
            buf[1:] = body
            try:
                fcntl.ioctl(fd, HIDIOCSFEATURE_65, buf)
            except OSError as exc:
                self.close()
                raise DeviceError(f"Ошибка записи HID ({exc})") from exc

    def get_feature(self) -> bytes:
        """Read a 65-byte feature report and return the 64-byte payload."""
        with self.lock:
            fd = self._ensure_open()
            buf = bytearray(REPORT_LEN)
            buf[0] = 0x00
            try:
                fcntl.ioctl(fd, HIDIOCGFEATURE_65, buf)
            except OSError as exc:
                self.close()
                raise DeviceError(f"Ошибка чтения HID ({exc})") from exc
            return bytes(buf[1:])

    def query(self, payload: bytes | bytearray, bit7: bool = False, wait_ms: float = 0.0) -> bytes:
        """Send a feature report and immediately read the response."""
        with self.lock:
            self.send_feature(payload, bit7=bit7)
            if wait_ms > 0:
                time.sleep(wait_ms / 1000.0)
            return self.get_feature()

    def __enter__(self) -> "HidTransport":
        self.open()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
