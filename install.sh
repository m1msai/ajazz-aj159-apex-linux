#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "[1/4] Installing system dependencies..."
if command -v pacman >/dev/null 2>&1; then
  sudo pacman -S --needed --noconfirm \
    python python-pillow python-numpy python-psutil python-pyqt5 python-evdev \
    ffmpeg libnotify flock 2>/dev/null || \
  sudo pacman -S --needed \
    python python-pillow python-numpy python-psutil python-pyqt5 python-evdev \
    ffmpeg libnotify
elif command -v apt-get >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y \
    python3 python3-pil python3-numpy python3-psutil python3-pyqt5 python3-evdev \
    ffmpeg libnotify-bin util-linux
elif command -v dnf >/dev/null 2>&1; then
  sudo dnf install -y \
    python3 python3-pillow python3-numpy python3-psutil python3-qt5 python3-evdev \
    ffmpeg libnotify util-linux
else
  echo "Unknown package manager. Please install Python 3 + Pillow, NumPy, psutil, PyQt5, evdev, ffmpeg, libnotify manually."
fi

echo "[2/4] Setting executable permissions..."
chmod +x run.sh run-tray.sh aj159ctl.py install.sh hooks/agy_dock_hook.py

echo "[3/4] Installing udev rules (hidraw + uinput without sudo)..."
sudo cp "$SCRIPT_DIR/99-ajazz-aj159.rules" /etc/udev/rules.d/99-ajazz-aj159.rules
sudo udevadm control --reload-rules
sudo udevadm trigger

echo "[4/4] Installing desktop autostart entry..."
mkdir -p "$HOME/.config/autostart"
cat > "$HOME/.config/autostart/ajazz-aj159-apex.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=AJAZZ AJ159 APEX Driver
Comment=AJAZZ AJ159 APEX Linux Driver, Battery Tray & Dock Auto Clock Sync
Exec=${SCRIPT_DIR}/run-tray.sh
Icon=input-mouse
Terminal=false
Categories=Utility;HardwareSettings;
X-KDE-autostart-after=panel
EOF

echo ""
echo "Done. Replug your AJ159 APEX receiver if needed, then run:"
echo "  ./run.sh"
