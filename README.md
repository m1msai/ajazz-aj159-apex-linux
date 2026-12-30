# AJAZZ AJ159 APEX — Linux Control Utility

**Languages:** [English](#english) | [Русский](#русский)

Native Linux driver, battery tray daemon, `uinput` autoclicker, and 128×128 TFT charging dock studio for the **AJAZZ AJ159 APEX** (`3151:5007` 2.4G 8K receiver / wired) — no Wine, no Electron, no proprietary cloud services.

---

<a id="english"></a>
## English

### Features
- **Full AJ159 APEX support on Linux** (CachyOS / Arch / Debian / Fedora, Wayland & X11) via direct `/dev/hidraw*` `ioctl` feature reports (`0x00` report ID + 64-byte payload, `BIT7` checksum).
- **Sensor & performance tuning**: polling rate `125 – 8000 Hz`, 1–8 DPI stages (`50 – 30 000`, independent X/Y + RGB indicator), LOD, idle sleep timer, Ripple Control, Angle Snapping, Power Save, and a **safe Debounce floor (`>= 2 ms`)** so clicks never get swallowed.
- **System tray battery indicator (PyQt5)**: crisp dynamic percentage badge, low-battery `notify-send` alerts (`<= 15%`), and **automatic dock RTC clock sync** on startup, reconnect, resume from suspend, and hourly.
- **Hardware button remapper + anti-lockout**:
  - Interactive SVG schematic of the AJ159 APEX synced with every button row.
  - **LMB anti-lockout guard** (backend + frontend): blocks removing or overwriting the last Left Click (`0xF0`).
  - **Any-button hover reset**: hover any reset button and press *any* mouse button (LMB, RMB, MMB, side) to restore its factory default — even if you accidentally broke your LMB mapping.
  - Onboard macro uploader (`0x16`).
- **Zero-root high-speed autoclicker (`1 – 500 CPS`)**: binds a mouse button to harmless `F24` (`0x73`), monitors `/dev/hidraw*` with zero polling overhead, and injects precise `BTN_LEFT`/`BTN_RIGHT`/`BTN_MIDDLE` events via `/dev/uinput`.
- **128×128 TFT dock studio (RGB565 BE column-major)**:
  - Upload photos (`PNG/JPG/WebP`), animated `GIF`, or video (`MP4/WebM/MKV` via `ffmpeg`, up to 222 frames) with fit, rotation, brightness, and contrast controls.
  - Built-in live widgets (`CPU/RAM/Temp`, clock + `playerctl` media, custom banner) and custom bash/Python scripts (`stdout`, JSON bars, or PNG via `$AJAZZ_OUT_IMG`).
  - **3rd Monitor (Wayland Screen Mirror)** using `spectacle` (KDE) or `grim` (Hyprland/wlroots).
  - **Antigravity lifecycle hook sync** (`done` / `action` / `error` / `limit`) with automatic restore of your saved dock image/GIF.

### Quick Install (2 commands)
```bash
git clone https://github.com/m1msai/ajazz-aj159-apex-linux.git
cd ajazz-aj159-apex-linux && ./install.sh
```
`install.sh` installs system packages (`pacman`/`apt`/`dnf`), copies `99-ajazz-aj159.rules` to `/etc/udev/rules.d/` (no `sudo` needed for `hidraw` or `uinput`), sets permissions, and registers desktop autostart.

### Manual Dependencies
- **Arch / CachyOS**:
  ```bash
  sudo pacman -S python python-pillow python-numpy python-psutil python-pyqt5 python-evdev ffmpeg libnotify
  ```
- **Ubuntu / Debian**:
  ```bash
  sudo apt install python3 python3-pil python3-numpy python3-psutil python3-pyqt5 python3-evdev ffmpeg libnotify-bin util-linux
  ```
- **Fedora**:
  ```bash
  sudo dnf install python3 python3-pillow python3-numpy python3-psutil python3-qt5 python3-evdev ffmpeg libnotify util-linux
  ```
- **udev rules (work without `sudo`)**:
  ```bash
  sudo cp 99-ajazz-aj159.rules /etc/udev/rules.d/
  sudo udevadm control --reload-rules && sudo udevadm trigger
  ```
  Replug the USB receiver after applying rules.

### Usage
- **Tray + Web UI** (`http://127.0.0.1:15900`):
  ```bash
  ./run.sh
  ```
- **CLI**:
  ```bash
  python3 aj159ctl.py status
  python3 aj159ctl.py sync-time
  python3 aj159ctl.py rate 4000
  python3 aj159ctl.py dpi 1600 --stage 2
  python3 aj159ctl.py upload clip.mp4 --fps 12 --duration 5
  python3 aj159ctl.py widget sysmon --interval 5
  python3 aj159ctl.py mirror --region 0,0,640,640
  ```
- **Standalone autoclicker test**:
  ```bash
  python3 -m aj159.autoclicker --test 100 --sec 1.0
  ```

### Notes on High-CPS Clicking on Linux
`libinput` applies a software button debounce filter (~25 ms) by default on Linux. If hardware-level Rapid Fire (`0x0B`) or onboard macros feel capped around 10–20 CPS, use the built-in **`uinput` autoclicker** — it injects events cleanly at 1–500 CPS.

### Project Structure
```text
aj159/
  hid_transport.py   # Direct /dev/hidraw* ioctl transport & BIT7 checksum
  mouse_protocol.py  # Option0/1, DPI, buttons, anti-lockout, macros
  dock_screen.py     # 128x128 RGB565 BE column-major encoder & uploader
  live_dock.py       # Widgets, custom script runner & Wayland capture
  agy_dock.py        # Antigravity status cards & saved media auto-restore
  autoclicker.py     # Zero-root /dev/uinput + F24 trigger autoclicker
  server.py          # Local threaded HTTP API & static file server
  tray.py            # PyQt5 battery tray icon & auto clock sync
web/                 # Industrial dark hardware Web UI (HTML/CSS/JS)
hooks/               # Antigravity lifecycle hook script
tests/               # Unit tests (python3 -m unittest discover -s tests)
99-ajazz-aj159.rules # udev rules for hidraw & uinput
install.sh           # One-step installer
```

### Tests
```bash
python3 -m unittest discover -s tests -v
```

### License
[MIT](LICENSE)

---

<a id="русский"></a>
## Русский

Нативный драйвер, виджет батареи в системном трее, `uinput`-автокликер и студия управления экраном док-станции 128×128 TFT для **AJAZZ AJ159 APEX** (`3151:5007` 2.4G 8K / проводной режим) под Linux — без Wine, Electron и облачных сервисов.

### Возможности
- **Полная поддержка AJAZZ AJ159 APEX на Linux** (CachyOS / Arch / Debian / Fedora, Wayland и X11) напрямую через `/dev/hidraw*` (`ioctl`).
- **Сенсор и тайминги**: частота опроса `125 – 8000 Hz`, 1–8 ступеней DPI (`50 – 30 000`, X/Y + RGB), LOD, автосон, Ripple Control, Angle Snapping, Power Save и **защита Debounce (минимум `2 мс`)**.
- **Батарея в системном трее (PyQt5)**: цветной индикатор процента, уведомления `notify-send` при заряде `<= 15%` и **авто-синхронизация часов дока** при запуске, подключении, выходе из сна и каждый час.
- **Аппаратный ремап кнопок с защитой от блокировки**:
  - Интерактивная векторная схема мыши AJ159 APEX, синхронизированная со списком кнопок.
  - **Защита от снятия последней ЛКМ** (на фронтенде и бэкенде).
  - **Сброс по любой кнопке мыши при наведении** (ЛКМ / ПКМ / СКМ / боковые).
  - Запись макросов в память мыши (`0x16`).
- **Автокликер без root (`1 – 500 КПС`)**: триггер на безопасную клавишу `F24` (`0x73`) через `/dev/hidraw*` и точная инъекция кликов через `/dev/uinput`.
- **Студия док-станции (128×128 RGB565 BE column-major)**:
  - Загрузка фото (`PNG/JPG/WebP`), `GIF` и видео (`MP4/WebM/MKV` через `ffmpeg`, до 222 кадров).
  - Живые виджеты (`CPU/RAM/Temp`, часы + `playerctl`, баннер) и запуск bash/Python-скриптов.
  - **3-й монитор** (зеркало Wayland через `spectacle` / `grim`).
  - **Синхронизация с Antigravity** (`Готово` / `Жду тебя` / `Ошибка` / `Лимиты`) с авто-возвратом твоей картинки.

### Быстрая установка (2 команды)
```bash
git clone https://github.com/m1msai/ajazz-aj159-apex-linux.git
cd ajazz-aj159-apex-linux && ./install.sh
```
Для `fish`:
```fish
git clone https://github.com/m1msai/ajazz-aj159-apex-linux.git; and cd ajazz-aj159-apex-linux; and ./install.sh
```

Скрипт поставит зависимости, установит `99-ajazz-aj159.rules` в `/etc/udev/rules.d/` (работа без `sudo`), выставит права и создаст автозапуск.

### Запуск
```bash
./run.sh
```
Web UI откроется по адресу `http://127.0.0.1:15900`.

### Примеры CLI
```bash
python3 aj159ctl.py status
python3 aj159ctl.py sync-time
python3 aj159ctl.py rate 4000
python3 aj159ctl.py dpi 1600 --stage 2
python3 aj159ctl.py upload clip.mp4 --fps 12 --duration 5
python3 aj159ctl.py widget sysmon --interval 5
python3 aj159ctl.py mirror --region 0,0,640,640
```

### Лицензия
[MIT](LICENSE)
