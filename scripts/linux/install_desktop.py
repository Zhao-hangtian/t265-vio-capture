import argparse
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("prefix", type=Path)
args = parser.parse_args()
prefix = args.prefix.resolve()
if any(c in str(prefix) for c in ['"', '\n', '\r']):
    raise ValueError("Installation path contains unsupported desktop-entry characters")
target = Path.home() / ".local/share/applications/t265-recorder.desktop"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(
    "[Desktop Entry]\nType=Application\nName=T265 双目与 IMU 录制\n"
    "Comment=原始双目鱼眼与 IMU，同步预览和离线导出\n"
    f'Exec="{prefix / "bin/record-t265"}" --gui\n'
    "Icon=camera-photo\nTerminal=false\nCategories=AudioVideo;Utility;\nStartupNotify=false\n",
    encoding="utf-8",
)
print(target)
