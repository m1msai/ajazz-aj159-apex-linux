"""Unit tests for AJAZZ AJ159 APEX protocol encoders/decoders."""

import datetime
import unittest

from PIL import Image

from aj159.agy_dock import AgyDockSync, render_agy_card
from aj159.autoclicker import TRIGGER_HID_KEY, find_ajazz_kbd_hidraw, is_trigger_pressed_packet
from aj159.dock_screen import (
    CHUNKS_PER_FRAME,
    FRAME_BYTES,
    begin_payload,
    data_chunk_payload,
    image_to_rgb565_columns,
    time_sync_payload,
)
from aj159.hid_transport import apply_bit7
from aj159.mouse_protocol import (
    DEFAULT_BUTTON_ACTIONS,
    FLAG_POWER_SAVE,
    FLAG_RIPPLE_CORRECTION,
    PHYSICAL_BUTTONS,
    Aj159Mouse,
    MouseOption0,
    MouseOption1,
    decode_button_action,
    encode_button_action,
    encode_macro_pages,
    is_left_click_action,
)


class TestProtocol(unittest.TestCase):
    def test_bit7_known_vectors(self) -> None:
        self.assertEqual(apply_bit7([0xF1])[7], 0x0E)
        self.assertEqual(apply_bit7([0xD3])[7], 0x2C)
        self.assertEqual(apply_bit7([0x82])[7], 0x7D)

    def test_begin_payload_matches_spec(self) -> None:
        p = apply_bit7(begin_payload(0, 2, 100))
        self.assertEqual(
            list(p[:18]),
            [0xA5, 0, 2, 0x64, 0x00, 0x80, 0, 0x74, 0, 0, 0x80, 0x80, 0, 0, 0, 0, 0, 0],
        )

    def test_data_chunk_matches_spec(self) -> None:
        p0 = apply_bit7(data_chunk_payload(0, 2, 100, 0, bytes(56)))
        self.assertEqual(list(p0[:8]), [0x25, 0, 2, 0x64, 0, 0, 0x38, 0x3C])
        p_last = apply_bit7(data_chunk_payload(0, 2, 100, 585, bytes(8)))
        self.assertEqual(list(p_last[:8]), [0x25, 0, 2, 0x64, 0x49, 0x02, 0x08, 0x21])
        self.assertEqual(CHUNKS_PER_FRAME, 586)

    def test_time_sync_matches_spec(self) -> None:
        dt = datetime.datetime(2026, 11, 18, 14, 30, 5)
        p = apply_bit7(time_sync_payload(dt))
        self.assertEqual(
            list(p[:15]),
            [0x28, 0, 0, 0, 0, 0, 0, 0xD7, 0x07, 0xEA, 0x0B, 0x12, 0x0E, 0x1E, 0x05],
        )

    def test_rgb565_big_endian_column_major(self) -> None:
        im = Image.new("RGB", (128, 128), (0, 0, 0))
        im.putpixel((0, 1), (255, 0, 0))  # 2nd pixel in col 0 -> offset 2
        im.putpixel((1, 0), (0, 0, 255))  # 1st pixel in col 1 -> offset 256
        raw = image_to_rgb565_columns(im)
        self.assertEqual(len(raw), FRAME_BYTES)
        self.assertEqual(raw[2:4], bytes([0xF8, 0x00]))
        self.assertEqual(raw[256:258], bytes([0x00, 0x1F]))

    def test_option0_preserves_unknown_bytes(self) -> None:
        raw = bytearray([0xAA] * 64)
        raw[9] = 0x01
        opt = MouseOption0.from_bytes(raw)
        opt.poll_rate = 4000
        opt.set_flag(FLAG_RIPPLE_CORRECTION, True)
        opt.set_flag(FLAG_POWER_SAVE, False)
        self.assertEqual(opt.poll_rate, 4000)
        self.assertTrue(opt.has_flag(FLAG_RIPPLE_CORRECTION))
        self.assertFalse(opt.has_flag(FLAG_POWER_SAVE))
        self.assertEqual(opt.raw[20], 0xAA)
        self.assertEqual(opt.to_set_payload()[0], 0x53)

    def test_option1_dpi_xy_roundtrip(self) -> None:
        opt = MouseOption1.from_bytes(bytes(64))
        opt.set_stages(
            1,
            [
                {"dpi_x": 400, "dpi_y": 400, "color": "#ff0000"},
                {"dpi_x": 1600, "dpi_y": 1200, "color": "#00ff88"},
            ],
        )
        self.assertEqual(opt.current_stage, 1)
        stages = opt.get_stages()
        self.assertEqual(stages[0]["dpi_x"], 400)
        self.assertEqual(stages[0]["dpi_y"], 400)
        self.assertEqual(stages[1]["dpi_x"], 1600)
        self.assertEqual(stages[1]["dpi_y"], 1200)
        self.assertEqual(stages[1]["color"], "#00ff88")

    def test_button_action_roundtrip(self) -> None:
        for action in [
            {"type": "mouse", "code": 0xF0, "param": 0},
            {"type": "wheel", "direction": "up"},
            {"type": "media", "code": 0xCD},
            {"type": "dpi", "op": 4},
            {"type": "macro", "mode": 0, "index": 2},
            {"type": "disabled"},
        ]:
            enc = encode_button_action(action)
            dec = decode_button_action(enc)
            self.assertEqual(dec["type"], action["type"])

    def test_macro_page_encoding(self) -> None:
        pages = encode_macro_pages(
            0,
            [
                {"key": "A", "down": True, "delay_ms": 50},
                {"key": "A", "down": False, "delay_ms": 0},
            ],
            repeat_count=1,
        )
        self.assertEqual(len(pages), 1)
        p = apply_bit7(pages[0])
        self.assertEqual(list(p[:14]), [0x16, 0, 0, 0x05, 0x01, 0, 0, 0xE3, 0x01, 0, 0x04, 0xB2, 0x04, 0x00])

    def test_fire_action_roundtrip(self) -> None:
        # Continuous hold mode (count = 0)
        enc_hold = encode_button_action({"type": "fire", "code": 0xF0, "interval_ms": 25, "count": 0})
        self.assertEqual(list(enc_hold), [0x0B, 0xF0, 25, 0])
        dec_hold = decode_button_action(enc_hold)
        self.assertEqual(dec_hold["type"], "fire")
        self.assertEqual(dec_hold["count"], 0)
        self.assertIn("пока зажата", dec_hold["label"])

        # Fixed count mode
        enc_n = encode_button_action({"type": "fire", "code": 0xF1, "interval_ms": 15, "count": 5})
        self.assertEqual(list(enc_n), [0x0B, 0xF1, 15, 5])
        dec_n = decode_button_action(enc_n)
        self.assertEqual(dec_n["count"], 5)
        self.assertIn("5×", dec_n["label"])

    def test_default_buttons_and_lmb_check(self) -> None:
        slots = {b["slot"] for b in PHYSICAL_BUTTONS}
        self.assertEqual(slots, set(DEFAULT_BUTTON_ACTIONS.keys()))
        self.assertTrue(is_left_click_action(DEFAULT_BUTTON_ACTIONS[0]))
        self.assertFalse(is_left_click_action(DEFAULT_BUTTON_ACTIONS[1]))

    def test_anti_lockout_guard(self) -> None:
        written = []

        class FakeTx:
            is_receiver = False

            def open(self):
                return self

        m = Aj159Mouse(FakeTx())  # type: ignore[arg-type]
        m._write_cmd = lambda p: written.append(bytes(p))  # type: ignore[method-assign]

        # Only slot 0 has LMB -> changing slot 0 to RMB must fail
        m.read_buttons = lambda prof=None: [  # type: ignore[method-assign]
            {"slot": 0, "action": {"type": "mouse", "code": 0xF0, "param": 0}},
            {"slot": 1, "action": {"type": "mouse", "code": 0xF1, "param": 0}},
        ]
        with self.assertRaises(ValueError):
            m.write_button(0, {"type": "mouse", "code": 0xF1, "param": 0})
        self.assertEqual(len(written), 0)

        # If slot 3 also has LMB -> changing slot 0 to RMB is allowed
        m.read_buttons = lambda prof=None: [  # type: ignore[method-assign]
            {"slot": 0, "action": {"type": "mouse", "code": 0xF0, "param": 0}},
            {"slot": 3, "action": {"type": "mouse", "code": 0xF0, "param": 0}},
        ]
        m.write_button(0, {"type": "mouse", "code": 0xF1, "param": 0})
        self.assertEqual(len(written), 1)

    def test_debounce_min_clamp(self) -> None:
        opt = MouseOption0.from_bytes(bytes(64))
        opt.debounce_ms = 0
        self.assertEqual(opt.debounce_ms, 2)
        opt.debounce_ms = 1
        self.assertEqual(opt.debounce_ms, 2)
        opt.debounce_ms = 7
        self.assertEqual(opt.debounce_ms, 7)

    def test_macro_autoclicker_encoding_and_guard(self) -> None:
        # 20 click cycles = 40 events = 82 bytes across 2 pages
        events = [
            ev
            for _ in range(20)
            for ev in (
                {"key": 0xF0, "down": True, "delay_ms": 5},
                {"key": 0xF0, "down": False, "delay_ms": 5},
            )
        ]
        pages = encode_macro_pages(15, events, repeat_count=1)
        self.assertEqual(len(pages), 2)
        p0 = apply_bit7(pages[0])
        p1 = apply_bit7(pages[1])
        self.assertEqual(p0[0], 0x16)
        self.assertEqual(p0[1], 15)
        self.assertEqual(p0[2], 0)
        self.assertEqual(p0[3], 82)
        self.assertEqual(p0[4], 0)
        self.assertEqual(list(p0[8:14]), [0x01, 0x00, 0xF0, 0x85, 0xF0, 0x05])
        self.assertEqual(p1[2], 1)
        self.assertEqual(p1[3], 82)
        self.assertEqual(p1[4], 1)

        written = []

        class FakeTx:
            is_receiver = False

            def open(self):
                return self

        m = Aj159Mouse(FakeTx())  # type: ignore[arg-type]
        m._write_cmd = lambda pkt: written.append(bytes(pkt))  # type: ignore[method-assign]
        m.write_macro = lambda idx, ev, repeat_count=1: written.append(b"MACRO")  # type: ignore[method-assign]
        m.read_buttons = lambda prof=None: [  # type: ignore[method-assign]
            {"slot": 0, "action": {"type": "mouse", "code": 0xF0, "param": 0}},
            {"slot": 3, "action": {"type": "mouse", "code": 0xF4, "param": 0}},
        ]

        # Must block overwriting sole LMB (slot 0) before writing macro
        with self.assertRaises(ValueError):
            m.set_autoclicker(0, 0xF0, 5, mode=2)
        self.assertEqual(len(written), 0)

        # Must allow assigning autoclicker to side button (slot 3)
        m.set_autoclicker(3, 0xF0, 5, mode=2)
        self.assertEqual(written[0], b"MACRO")
        self.assertEqual(len(written), 2)

    def test_agy_card_renderer(self) -> None:
        for state in ("done", "action", "error", "limit"):
            im = render_agy_card(state, "Тест")
            self.assertEqual(im.size, (128, 128))
            self.assertEqual(im.mode, "RGB")

    def test_agy_save_and_restore_user_media(self) -> None:
        import tempfile

        uploaded = []

        class FakeDock:
            def upload_frames(self, frames, layer=0, delay_ms=0, **kwargs):
                uploaded.append((len(frames), layer, delay_ms, frames[0][:4]))

            def upload_image(self, img, layer=0, **kwargs):
                uploaded.append(("img", layer))

        class FakeLive:
            def status(self):
                return {"running": False}

            def stop(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            sync = AgyDockSync(
                FakeDock(),  # type: ignore[arg-type]
                FakeLive(),  # type: ignore[arg-type]
                data_dir=tmp,
                auto_restore_sec=0,
                start_focus_watcher=False,
            )
            fake_frame = bytes([0xF8, 0x00]) * (128 * 128)
            sync.save_user_media([fake_frame], delay_ms=0, layer=2, filename="cat.png", kind="image", preview_png=b"PNG")
            st = sync.status()
            self.assertTrue(st["has_saved_media"])
            self.assertEqual(st["saved_filename"], "cat.png")
            self.assertTrue(sync.restore_user_media())
            self.assertEqual(uploaded[-1], (1, 2, 0, bytes([0xF8, 0x00, 0xF8, 0x00])))

    def test_f24_autoclicker_trigger_decode(self) -> None:
        enc = encode_button_action({"type": "key", "modifier": 0, "key": TRIGGER_HID_KEY})
        self.assertEqual(list(enc), [0x00, 0x00, 0x73, 0x00])
        dec = decode_button_action(enc)
        self.assertEqual(dec["label"], "⚡ Автокликер (Linux)")
        # Both 8-byte [0x07, mod, k0..k5] and 9-byte [0x07, mod, 0, k0..k5] must match
        self.assertTrue(is_trigger_pressed_packet(bytes([0x07, 0x00, 0x73, 0, 0, 0, 0, 0])))
        self.assertTrue(is_trigger_pressed_packet(bytes([0x07, 0x00, 0x00, 0x73, 0, 0, 0, 0, 0])))
        self.assertFalse(is_trigger_pressed_packet(bytes([0x07, 0x00, 0x00, 0, 0, 0, 0, 0])))
        path = find_ajazz_kbd_hidraw()
        self.assertTrue(path is None or path.startswith("/dev/hidraw"))


if __name__ == "__main__":
    unittest.main()
