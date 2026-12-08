"""Extract verified firmware resources from the official Windows SDK wheel.

Runs on Windows or Linux. The proprietary firmware is downloaded separately,
never redistributed by this repository. No Windows executable is run.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import zipfile

import pefile

WHEEL_SHA256 = "5aa1935d4c9d75e18a043939efc5ce9868842f2ef5e03ae66884f688c78f4073"
FIRMWARE = {
    "8dc3b8a0b9fdf03410c15b30e04f57701985064a": "Releases/RS4xx/FW/D4XX_FW_Image-5.14.0.0.bin",
    "55237dba5d7db20e7c218975375d05b4210e9460": "Releases/SR300/FW/SR3XX_FW_Image-3.26.1.0.bin",
    "c3940ccbb0e3045603e4aceaa2d73427f96e24bc": "Releases/TM2/FW/target/0.2.0.951/target-0.2.0.951.mvcmd",
    "ab73e5bfc520c0aa0340cada4b3e317b8fd31a4d": "Releases/L5xx/FW/L51X_FW_Image-1.5.8.1.bin",
    "9bc28aaf079b105d9a20a0bd845ea222b8754571": "Releases/L5xx/FW/L53X_FW_Image-3.5.5.1.bin",
}


def extract(wheel, output):
    data = Path(wheel).read_bytes()
    if hashlib.sha256(data).hexdigest() != WHEEL_SHA256:
        raise ValueError("Expected the official pyrealsense2 2.53.1.4623 CPython 3.10 win_amd64 wheel")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        candidates = [name for name in archive.namelist() if name.endswith("pyrealsense2.cp310-win_amd64.pyd")]
        if len(candidates) != 1:
            raise ValueError("SDK binary resource not uniquely identified")
        pe = pefile.PE(data=archive.read(candidates[0]))
    output = Path(output)
    found = {}

    def visit(node):
        for entry in node.entries:
            if hasattr(entry, "directory"):
                visit(entry.directory)
            else:
                blob = pe.get_data(entry.data.struct.OffsetToData, entry.data.struct.Size)
                digest = hashlib.sha1(blob).hexdigest()
                if digest in FIRMWARE:
                    path = output / FIRMWARE[digest]
                    path.parent.mkdir(parents=True, exist_ok=True)
                    if path.exists() and hashlib.sha1(path.read_bytes()).hexdigest() != digest:
                        raise ValueError(f"Existing firmware differs: {path}")
                    path.write_bytes(blob)
                    found[digest] = {"path": str(path), "bytes": len(blob)}

    visit(pe.DIRECTORY_ENTRY_RESOURCE)
    if set(found) != set(FIRMWARE):
        raise ValueError("Not all pinned firmware resources were found")
    return found


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("wheel", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(extract(args.wheel, args.output), indent=2))
