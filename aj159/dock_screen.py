"""128x128 TFT screen protocol for AJAZZ AJ159 APEX charging dock (3151:5007).

Commands go DIRECTLY to the receiver (NOT F6 05 routed!).
Frame format: RGB565 big-endian, column-major (x outer, y inner), 56-byte chunks.
"""

from __future__ import annotations

import datetime as _dt
import io
import os
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Callable, Optional

import numpy as np
from PIL import Image, ImageEnhance, ImageOps, ImageSequence

from .hid_transport import DeviceError, HidTransport

SCREEN_SIZE = 128
FRAME_BYTES = SCREEN_SIZE * SCREEN_SIZE * 2  # 32,768 bytes
CHUNK_SIZE = 56
CHUNKS_PER_FRAME = (FRAME_BYTES + CHUNK_SIZE - 1) // CHUNK_SIZE  # 586
MAX_FRAMES = 222

CMD_BEGIN = 0xA5
CMD_DATA = 0x25
CMD_TIME_SYNC = 0x28
CMD_VERSION = 0xAD


def fit_image(
    img: Image.Image,
    fit_mode: str = "cover",
    rotation: int = 0,
    brightness: float = 1.0,
    contrast: float = 1.0,
    bg_color: tuple[int, int, int] = (0, 0, 0),
) -> Image.Image:
    """Convert any PIL image into a 128x128 RGB image."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (*bg_color, 255))
        img = Image.alpha_composite(bg, rgba).convert("RGB")
    else:
        img = img.convert("RGB")

    if rotation % 360 != 0:
        img = img.rotate(-rotation, expand=True, fillcolor=bg_color)

    if fit_mode == "stretch":
        out = img.resize((SCREEN_SIZE, SCREEN_SIZE), Image.Resampling.LANCZOS)
    elif fit_mode == "contain":
        out = ImageOps.pad(
            img,
            (SCREEN_SIZE, SCREEN_SIZE),
            method=Image.Resampling.LANCZOS,
            color=bg_color,
        )
    else:  # "cover"
        out = ImageOps.fit(
            img,
            (SCREEN_SIZE, SCREEN_SIZE),
            method=Image.Resampling.LANCZOS,
        )

    if abs(brightness - 1.0) > 0.01:
        out = ImageEnhance.Brightness(out).enhance(max(0.1, min(3.0, brightness)))
    if abs(contrast - 1.0) > 0.01:
        out = ImageEnhance.Contrast(out).enhance(max(0.1, min(3.0, contrast)))
    return out


def image_to_rgb565_columns(img: Image.Image) -> bytes:
    """Convert a 128x128 RGB/RGBA PIL image to RGB565 big-endian, column-major."""
    if img.size != (SCREEN_SIZE, SCREEN_SIZE):
        img = fit_image(img, fit_mode="contain")
    if img.mode == "RGBA":
        bg = Image.new("RGBA", img.size, (0, 0, 0, 255))
        img = Image.alpha_composite(bg, img).convert("RGB")
    elif img.mode != "RGB":
        img = img.convert("RGB")

    arr = np.asarray(img, dtype=np.uint16)  # shape (H, W, 3) = (y, x, rgb)
    r = (arr[:, :, 0] >> 3) << 11
    g = (arr[:, :, 1] >> 2) << 5
    b = arr[:, :, 2] >> 3
    rgb565 = (r | g | b).T  # transpose to (x, y) -> column-major!
    return np.ascontiguousarray(rgb565, dtype=">u2").tobytes()


def time_sync_payload(dt: Optional[_dt.datetime] = None) -> bytearray:
    if dt is None:
        dt = _dt.datetime.now()
    p = bytearray(15)
    p[0] = CMD_TIME_SYNC
    p[8] = (dt.year >> 8) & 0xFF
    p[9] = dt.year & 0xFF
    p[10] = dt.month
    p[11] = dt.day
    p[12] = dt.hour
    p[13] = dt.minute
    p[14] = dt.second
    return p


def begin_payload(first: int, count: int, delay_ms: int) -> bytearray:
    p = bytearray(18)
    p[0] = CMD_BEGIN
    p[1] = first & 0xFF
    p[2] = count & 0xFF
    p[3] = delay_ms & 0xFF
    p[4:6] = FRAME_BYTES.to_bytes(4, "little")[:2]
    p[8:12] = bytes([0, 0, SCREEN_SIZE, SCREEN_SIZE])
    p[16:18] = FRAME_BYTES.to_bytes(4, "little")[2:4]
    return p


def data_chunk_payload(frame_idx: int, count: int, delay_ms: int, chunk_idx: int, chunk: bytes) -> bytearray:
    p = bytearray(8 + len(chunk))
    p[0] = CMD_DATA
    p[1] = frame_idx & 0xFF
    p[2] = count & 0xFF
    p[3] = delay_ms & 0xFF
    p[4] = chunk_idx & 0xFF
    p[5] = (chunk_idx >> 8) & 0xFF
    p[6] = len(chunk) & 0xFF
    p[8:] = chunk
    return p


def load_image_frames(
    source: str | bytes,
    fit_mode: str = "cover",
    rotation: int = 0,
    brightness: float = 1.0,
    contrast: float = 1.0,
) -> tuple[list[bytes], list[Image.Image], int]:
    """Load a still image (PNG/JPEG/WebP/BMP) -> (rgb565_frames, pil_previews, delay_ms=0)."""
    img = Image.open(io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source)
    fitted = fit_image(img, fit_mode=fit_mode, rotation=rotation, brightness=brightness, contrast=contrast)
    return [image_to_rgb565_columns(fitted)], [fitted], 0


def load_gif_frames(
    source: str | bytes,
    fit_mode: str = "cover",
    rotation: int = 0,
    brightness: float = 1.0,
    contrast: float = 1.0,
    max_frames: int = MAX_FRAMES,
    delay_override_ms: Optional[int] = None,
) -> tuple[list[bytes], list[Image.Image], int]:
    """Load a GIF (or animated WebP) -> (rgb565_frames, pil_previews, delay_ms)."""
    img = Image.open(io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source)
    raw_frames: list[Image.Image] = []
    delays: list[int] = []
    for frame in ImageSequence.Iterator(img):
        raw_frames.append(frame.convert("RGBA").copy())
        d = frame.info.get("duration", 100)
        delays.append(int(d) if d else 100)

    if not raw_frames:
        raise ValueError("GIF не содержит кадров")

    limit = max(1, min(MAX_FRAMES, int(max_frames)))
    if len(raw_frames) > limit:
        step = len(raw_frames) / limit
        indices = [int(i * step) for i in range(limit)]
        raw_frames = [raw_frames[i] for i in indices]
        delays = [delays[i] for i in indices]

    previews = [
        fit_image(f, fit_mode=fit_mode, rotation=rotation, brightness=brightness, contrast=contrast)
        for f in raw_frames
    ]
    rgb_frames = [image_to_rgb565_columns(p) for p in previews]

    if len(rgb_frames) == 1:
        delay_ms = 0
    elif delay_override_ms is not None and delay_override_ms > 0:
        delay_ms = max(1, min(255, int(delay_override_ms)))
    else:
        avg_delay = sum(delays) / max(1, len(delays))
        delay_ms = max(1, min(255, int(round(avg_delay))))

    return rgb_frames, previews, delay_ms


def load_video_frames(
    video_path: str,
    start_sec: float = 0.0,
    duration_sec: float = 6.0,
    fps: float = 12.0,
    fit_mode: str = "cover",
    rotation: int = 0,
    brightness: float = 1.0,
    contrast: float = 1.0,
    max_frames: int = MAX_FRAMES,
) -> tuple[list[bytes], list[Image.Image], int]:
    """Decode video via ffmpeg to 128x128 RGB565 frames (max 222 frames)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg не найден в системе")

    fps = max(1.0, min(30.0, float(fps)))
    duration_sec = max(0.2, min(60.0, float(duration_sec)))
    start_sec = max(0.0, float(start_sec))
    limit = max(1, min(MAX_FRAMES, int(max_frames)))

    if fit_mode == "stretch":
        vf = f"fps={fps},scale={SCREEN_SIZE}:{SCREEN_SIZE}"
    elif fit_mode == "contain":
        vf = (
            f"fps={fps},"
            f"scale={SCREEN_SIZE}:{SCREEN_SIZE}:force_original_aspect_ratio=decrease,"
            f"pad={SCREEN_SIZE}:{SCREEN_SIZE}:(ow-iw)/2:(oh-ih)/2:black"
        )
    else:  # cover
        vf = (
            f"fps={fps},"
            f"scale={SCREEN_SIZE}:{SCREEN_SIZE}:force_original_aspect_ratio=increase,"
            f"crop={SCREEN_SIZE}:{SCREEN_SIZE}"
        )

    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        str(start_sec),
        "-t",
        str(duration_sec),
        "-i",
        video_path,
        "-vf",
        vf,
        "-frames:v",
        str(limit),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "pipe:1",
    ]

    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="ignore").strip()
        raise RuntimeError(f"Ошибка ffmpeg: {err or 'не удалось декодировать видео'}")

    raw = proc.stdout
    frame_rgb_bytes = SCREEN_SIZE * SCREEN_SIZE * 3
    n_frames = len(raw) // frame_rgb_bytes
    if n_frames == 0:
        raise ValueError("Видео не содержит кадров в выбранном диапазоне")

    previews: list[Image.Image] = []
    rgb_frames: list[bytes] = []
    for i in range(n_frames):
        chunk = raw[i * frame_rgb_bytes : (i + 1) * frame_rgb_bytes]
        im = Image.frombytes("RGB", (SCREEN_SIZE, SCREEN_SIZE), chunk)
        if rotation % 360 != 0 or abs(brightness - 1.0) > 0.01 or abs(contrast - 1.0) > 0.01:
            im = fit_image(im, fit_mode="stretch", rotation=rotation, brightness=brightness, contrast=contrast)
        previews.append(im)
        rgb_frames.append(image_to_rgb565_columns(im))

    delay_ms = max(1, min(255, int(round(1000.0 / fps)))) if len(rgb_frames) > 1 else 0
    return rgb_frames, previews, delay_ms


def load_media_auto(
    data: bytes,
    filename: str,
    fit_mode: str = "cover",
    rotation: int = 0,
    brightness: float = 1.0,
    contrast: float = 1.0,
    start_sec: float = 0.0,
    duration_sec: float = 6.0,
    fps: float = 12.0,
    max_frames: int = MAX_FRAMES,
    delay_override_ms: Optional[int] = None,
) -> tuple[list[bytes], list[Image.Image], int, str]:
    """Auto-detect photo / GIF / video from filename & bytes."""
    ext = os.path.splitext(filename.lower())[1]
    video_exts = {".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v"}
    if ext in video_exts:
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tf:
            tf.write(data)
            tmp_path = tf.name
        try:
            frames, previews, delay_ms = load_video_frames(
                tmp_path,
                start_sec=start_sec,
                duration_sec=duration_sec,
                fps=fps,
                fit_mode=fit_mode,
                rotation=rotation,
                brightness=brightness,
                contrast=contrast,
                max_frames=max_frames,
            )
            return frames, previews, delay_ms, "video"
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    if ext == ".gif":
        frames, previews, delay_ms = load_gif_frames(
            data,
            fit_mode=fit_mode,
            rotation=rotation,
            brightness=brightness,
            contrast=contrast,
            max_frames=max_frames,
            delay_override_ms=delay_override_ms,
        )
        return frames, previews, delay_ms, "gif"

    # Try WebP animated vs static image
    try:
        im = Image.open(io.BytesIO(data))
        if getattr(im, "is_animated", False):
            frames, previews, delay_ms = load_gif_frames(
                data,
                fit_mode=fit_mode,
                rotation=rotation,
                brightness=brightness,
                contrast=contrast,
                max_frames=max_frames,
                delay_override_ms=delay_override_ms,
            )
            return frames, previews, delay_ms, "gif"
    except Exception:
        pass

    frames, previews, delay_ms = load_image_frames(
        data,
        fit_mode=fit_mode,
        rotation=rotation,
        brightness=brightness,
        contrast=contrast,
    )
    return frames, previews, delay_ms, "image"


class DockScreen:
    """Direct controller for the AJ159 APEX 128x128 dock screen."""

    def __init__(self, transport: HidTransport) -> None:
        self.tx = transport

    def sync_time(self, dt: Optional[_dt.datetime] = None) -> None:
        """Synchronize the dock RTC clock using CMD 0x28 (BIT7)."""
        with self.tx.lock:
            self.tx.send_feature(time_sync_payload(dt), bit7=True)
            time.sleep(0.02)

    def _begin(self, first: int, count: int, delay_ms: int, retries: int = 10) -> None:
        payload = begin_payload(first, count, delay_ms)
        for _ in range(retries + 1):
            self.tx.send_feature(payload, bit7=True)
            time.sleep(0.10)
            reply = self.tx.get_feature()
            if reply[1] == 1:
                return
            time.sleep(0.08)
        raise DeviceError(
            "Экран док-станции не ответил готовностью (A5). "
            "Проверь, что не запущен другой драйвер."
        )

    def upload_frames(
        self,
        frames: list[bytes],
        layer: int = 0,
        delay_ms: int = 0,
        chunk_delay_ms: float = 2.5,
        settle_ms: float = 350.0,
        progress_cb: Optional[Callable[[int, int], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        """Upload 1..222 RGB565 BE column-major frames to the dock screen."""
        count = len(frames)
        if count == 0 or count > MAX_FRAMES:
            raise ValueError(f"Поддерживается от 1 до {MAX_FRAMES} кадров (получено {count})")

        still = count == 1
        layer = max(0, min(4, int(layer)))
        first = layer if still else 0
        delay = 0 if still else max(1, min(255, int(delay_ms or 100)))
        total_chunks = sum((len(f) + CHUNK_SIZE - 1) // CHUNK_SIZE for f in frames)
        sent = 0
        chunk_sleep = max(0.0, float(chunk_delay_ms) / 1000.0)

        with self.tx.lock:
            self._begin(first, count, delay)
            time.sleep(0.08)
            for idx, frame_bytes in enumerate(frames):
                f_slot = layer if still else idx
                c_idx = 0
                for offset in range(0, len(frame_bytes), CHUNK_SIZE):
                    if cancel_event is not None and cancel_event.is_set():
                        raise InterruptedError("Загрузка отменена")
                    chunk = frame_bytes[offset : offset + CHUNK_SIZE]
                    if chunk_sleep > 0:
                        time.sleep(chunk_sleep)
                    self.tx.send_feature(
                        data_chunk_payload(f_slot, count, delay, c_idx, chunk),
                        bit7=True,
                    )
                    c_idx += 1
                    sent += 1
                    if progress_cb is not None and (sent % 8 == 0 or sent == total_chunks):
                        progress_cb(sent, total_chunks)
            if settle_ms > 0:
                time.sleep(settle_ms / 1000.0)

    def upload_image(
        self,
        img: Image.Image,
        layer: int = 0,
        chunk_delay_ms: float = 2.0,
        settle_ms: float = 200.0,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        raw = image_to_rgb565_columns(img)
        self.upload_frames(
            [raw],
            layer=layer,
            delay_ms=0,
            chunk_delay_ms=chunk_delay_ms,
            settle_ms=settle_ms,
            cancel_event=cancel_event,
        )
