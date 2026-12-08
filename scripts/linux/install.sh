#!/usr/bin/env bash
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
project=${T265_INSTALL_DIR:-"$HOME/t265-capture"}
if [[ ${1:-} != --no-system-packages ]]; then
    sudo apt-get update
    sudo apt-get install -y --no-install-recommends build-essential cmake ninja-build git pkg-config \
        libusb-1.0-0-dev libudev-dev libssl-dev python3-venv python3-dev python3-tk
fi
if pgrep -f "^$project/venv/bin/python $project/app/t265_capture.py" >/dev/null; then
    echo 'Close the existing recorder before installing.' >&2
    exit 1
fi
mkdir -p "$project/work/downloads" "$project/app" "$project/bin" "$project/recordings"
python3 -m venv "$project/venv"
python="$project/venv/bin/python"
"$python" -m pip install -r "$repo/requirements-linux.txt" pefile==2024.8.26
wheel="$project/work/downloads/pyrealsense2-2.53.1.4623-cp310-cp310-win_amd64.whl"
if [[ ! -f "$wheel" ]]; then
    "$python" -m pip download --only-binary=:all: --platform win_amd64 --implementation cp \
        --python-version 310 --abi cp310 --no-deps --dest "$project/work/downloads" pyrealsense2==2.53.1.4623
fi
"$python" "$repo/scripts/extract_firmware.py" "$wheel" "$project/work/firmware"
export T265_INSTALL_DIR="$project"
bash "$repo/scripts/linux/build-sdk.sh"
install -m 0644 "$repo/t265_capture.py" "$repo/t265_export.py" "$repo/t265_data.py" "$project/app/"
install -m 0755 "$repo/scripts/linux/record-t265" "$project/bin/record-t265"
if [[ -f /etc/udev/rules.d/99-t265.rules ]] && ! cmp -s "$repo/udev/99-t265.rules" /etc/udev/rules.d/99-t265.rules; then
    echo 'Existing 99-t265.rules differs; inspect it before replacing.' >&2
    exit 1
fi
sudo install -m 0644 "$repo/udev/99-t265.rules" /etc/udev/rules.d/99-t265.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=03e7
sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=8087 --attr-match=idProduct=0b37
sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=8087 --attr-match=idProduct=0af3
"$python" "$repo/scripts/linux/install_desktop.py" "$project"
echo "Installed. Run: $project/bin/record-t265 --gui"
