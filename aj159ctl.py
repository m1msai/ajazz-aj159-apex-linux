#!/usr/bin/env python3
"""CLI utility for AJAZZ AJ159 APEX (mouse settings, dock media, widgets, mirror, web UI)."""

from __future__ import annotations

import argparse
import json
import sys
import time

from aj159.dock_screen import DockScreen, load_media_auto
from aj159.hid_transport import HidTransport
from aj159.live_dock import LiveDockManager
from aj159.mouse_protocol import Aj159Mouse
from aj159.server import run_server
from aj159.tray import run_tray


def cmd_status(args: argparse.Namespace) -> None:
    with HidTransport(args.device) as tx:
        mouse = Aj159Mouse(tx)
        info = tx.info
        st = mouse.get_status()
        dangle_id = mouse.get_dangle_id() if (info and info.is_receiver) else 0
        print(f"Устройство : {info.name if info else 'AJ159'} ({info.path if info else '?'})")
        print(f"VID:PID    : 0x{info.vid:04X}:0x{info.pid:04X}" if info else "")
        if dangle_id:
            print(f"Dangle ID  : {dangle_id} (0x{dangle_id:04X})")
        print(f"Батарея    : {st.battery_percent}% ({'спит' if st.sleeping else 'активна'})")

        if st.sleeping and not args.force:
            print("Примечание : мышь спит — пошевели её, чтобы прочитать DPI/кнопки.")
            return

        data = mouse.get_full_state()
        o0 = data["option0"]
        o1 = data["option1"]
        print(f"Профиль    : {o0['profile'] + 1}")
        print(f"Опрос      : {o0['poll_rate']} Hz | Debounce: {o0['debounce_ms']} ms | LOD: {o0['lift_cutoff']}")
        print(f"Сон        : {o0['sleep_secs']} сек | Ripple: {o0['ripple_correction']} | AngleSnap: {o0['angle_snap']}")
        print(f"DPI (актив #{o1['current_stage'] + 1}):")
        for s in o1["stages"]:
            mark = "→" if s["index"] == o1["current_stage"] else " "
            print(f"  {mark} [{s['index'] + 1}] {s['dpi_x']} x {s['dpi_y']} ({s['color']})")
        print("Кнопки:")
        for b in data["buttons"]:
            print(f"  [{b['slot']:2d}] {b['label']:<16} → {b['action']['label']}")
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_sync_time(args: argparse.Namespace) -> None:
    with HidTransport(args.device) as tx:
        DockScreen(tx).sync_time()
        print("Время на док-станции синхронизировано.")


def cmd_rate(args: argparse.Namespace) -> None:
    with HidTransport(args.device) as tx:
        mouse = Aj159Mouse(tx)
        opt0 = mouse.read_option0()
        opt0.poll_rate = args.hz
        mouse.write_option0(opt0)
        print(f"Частота опроса установлена: {args.hz} Hz")


def cmd_dpi(args: argparse.Namespace) -> None:
    with HidTransport(args.device) as tx:
        mouse = Aj159Mouse(tx)
        opt0 = mouse.read_option0()
        opt1 = mouse.read_option1(opt0.profile)
        stages = opt1.get_stages()
        idx = max(0, min(len(stages) - 1, args.stage - 1))
        stages[idx]["dpi_x"] = args.value
        stages[idx]["dpi_y"] = args.value
        opt1.set_stages(idx, stages)
        mouse.write_option1(opt1, opt0.profile)
        print(f"Активная ступень #{idx + 1} установлена на {args.value} DPI")


def cmd_upload(args: argparse.Namespace) -> None:
    with open(args.file, "rb") as f:
        data = f.read()
    frames, _previews, delay_ms, kind = load_media_auto(
        data,
        args.file,
        fit_mode=args.fit,
        start_sec=args.start,
        duration_sec=args.duration,
        fps=args.fps,
        delay_override_ms=args.delay,
    )
    print(f"Подготовлено ({kind}): {len(frames)} кадров, задержка {delay_ms} ms")

    def _prog(sent: int, total: int) -> None:
        pct = 100.0 * sent / max(1, total)
        print(f"\rЗагрузка: {pct:5.1f}% ({sent}/{total})", end="", flush=True)

    with HidTransport(args.device) as tx:
        DockScreen(tx).upload_frames(
            frames,
            layer=args.layer,
            delay_ms=delay_ms,
            chunk_delay_ms=args.chunk_delay,
            progress_cb=_prog,
        )
    print("\nГотово!")


def cmd_widget(args: argparse.Namespace) -> None:
    with HidTransport(args.device) as tx:
        mouse = Aj159Mouse(tx)
        dock = DockScreen(tx)
        mgr = LiveDockManager(dock, mouse)
        cfg = {"interval_sec": args.interval, "layer": args.layer}
        if args.mode == "script":
            if not args.command:
                sys.exit("Для режима script укажи --command")
            cfg["command"] = args.command
            cfg["script_mode"] = args.script_mode
        mgr.start(args.mode, cfg)
        print(f"Виджет '{args.mode}' запущен (Ctrl+C для остановки)")
        try:
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            mgr.stop()
            print("\nОстановлено.")


def cmd_mirror(args: argparse.Namespace) -> None:
    with HidTransport(args.device) as tx:
        mouse = Aj159Mouse(tx)
        dock = DockScreen(tx)
        mgr = LiveDockManager(dock, mouse)
        region = None
        if args.region:
            x, y, w, h = [int(v) for v in args.region.split(",")]
            region = {"x": x, "y": y, "w": w, "h": h}
        mgr.start(
            "screen_mirror",
            {
                "interval_sec": args.interval,
                "fit_mode": args.fit,
                "region": region,
                "layer": 0,
                "chunk_delay_ms": 1.0,
            },
        )
        print("3-й монитор запущен (Ctrl+C для остановки)")
        try:
            while True:
                st = mgr.status()
                print(f"\rFPS: {st['fps']:.2f} | Кадров: {st['frames_sent']} {st['last_error']}", end="", flush=True)
                time.sleep(1.0)
        except KeyboardInterrupt:
            mgr.stop()
            print("\nОстановлено.")


def cmd_web(args: argparse.Namespace) -> None:
    run_server(host=args.host, port=args.port, device_path=args.device)


def cmd_tray(args: argparse.Namespace) -> None:
    sys.exit(
        run_tray(
            host=args.host,
            port=args.port,
            device_path=args.device,
            auto_sync=not args.no_auto_sync,
        )
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="AJAZZ AJ159 APEX Linux Driver & Dock Studio")
    p.add_argument("--device", help="Явный путь к /dev/hidrawX", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("status", help="Показать статус мыши, DPI и кнопок")
    s.add_argument("--force", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("sync-time", help="Синхронизировать часы на док-станции")
    s.set_defaults(func=cmd_sync_time)

    s = sub.add_parser("rate", help="Установить частоту опроса (125..8000 Hz)")
    s.add_argument("hz", type=int, choices=[125, 250, 500, 1000, 2000, 4000, 8000])
    s.set_defaults(func=cmd_rate)

    s = sub.add_parser("dpi", help="Установить DPI и сделать ступень активной")
    s.add_argument("value", type=int)
    s.add_argument("--stage", type=int, default=1)
    s.set_defaults(func=cmd_dpi)

    s = sub.add_parser("upload", help="Загрузить фото, GIF или видео на док-станцию")
    s.add_argument("file")
    s.add_argument("--fit", choices=["cover", "contain", "stretch"], default="cover")
    s.add_argument("--layer", type=int, default=0)
    s.add_argument("--start", type=float, default=0.0)
    s.add_argument("--duration", type=float, default=6.0)
    s.add_argument("--fps", type=float, default=12.0)
    s.add_argument("--delay", type=int, default=None)
    s.add_argument("--chunk-delay", type=float, default=2.5)
    s.set_defaults(func=cmd_upload)

    s = sub.add_parser("widget", help="Запустить живой виджет или свой скрипт")
    s.add_argument("mode", choices=["sysmon", "clock_media", "script"])
    s.add_argument("--command", default="")
    s.add_argument("--script-mode", choices=["text", "image"], default="text")
    s.add_argument("--interval", type=float, default=5.0)
    s.add_argument("--layer", type=int, default=0)
    s.set_defaults(func=cmd_widget)

    s = sub.add_parser("mirror", help="Режим 3-го монитора (зеркало Wayland)")
    s.add_argument("--fit", choices=["contain", "cover", "stretch"], default="contain")
    s.add_argument("--interval", type=float, default=0.3)
    s.add_argument("--region", default="", help="x,y,w,h")
    s.set_defaults(func=cmd_mirror)

    s = sub.add_parser("web", help="Запустить локальный Web UI")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=15900)
    s.set_defaults(func=cmd_web)

    s = sub.add_parser("tray", help="Запустить иконку батареи в трее + авто-синк часов + Web UI")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=15900)
    s.add_argument("--no-auto-sync", action="store_true", help="Отключить авто-синхронизацию часов")
    s.set_defaults(func=cmd_tray)

    return p


if __name__ == "__main__":
    args = build_parser().parse_args()
    args.func(args)
