#!/usr/bin/env bash
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
project=${T265_INSTALL_DIR:-"$HOME/t265-capture"}
source_dir=${T265_SDK_SOURCE_DIR:-"$project/src/librealsense-official"}
python="$project/venv/bin/python"
jobs=${T265_BUILD_JOBS:-4}
sdk_commit=23b0904ba126e87327bc2908c1a5f79342eae867

if [[ ! -f "$source_dir/CMakeLists.txt" ]]; then
    mkdir -p "$(dirname -- "$source_dir")"
    git -c http.version=HTTP/1.1 clone --depth 1 --branch v2.53.1 --filter=blob:none --sparse \
        https://github.com/realsenseai/librealsense.git "$source_dir"
    git -C "$source_dir" -c http.version=HTTP/1.1 sparse-checkout set \
        CMake include src third-party common wrappers tools config
fi
if [[ -d "$source_dir/.git" ]]; then
    [[ "$(git -C "$source_dir" rev-parse HEAD)" == "$sdk_commit" ]] || {
        echo 'SDK source must be the pinned v2.53.1 commit' >&2; exit 1;
    }
else
    echo "Using supplied SDK source directory: $source_dir (verify v2.53.1 provenance)"
fi
cd "$source_dir"
sed -i 's/\r$//' wrappers/python/CMakeLists.txt CMake/connectivity_check.cmake \
    wrappers/python/pyrs_device.cpp wrappers/python/pyrs_frame.cpp
apply_once() {
    local marker=$1 file=$2 patch=$3
    if ! grep -Fq "$marker" "$file"; then
        git apply --recount --check "$repo/patches/$patch"
        git apply --recount "$repo/patches/$patch"
    fi
}
apply_once 'find_package(pybind11 CONFIG REQUIRED)' wrappers/python/CMakeLists.txt modern-pybind.patch
apply_once 'Using offline firmware files' CMake/connectivity_check.cmake offline-firmware.patch
apply_once '#include <iostream>' wrappers/python/pyrs_device.cpp gcc15-include.patch
apply_once '"data", py::cpp_function(get_frame_data' wrappers/python/pyrs_frame.cpp pybind-property.patch

pybind_dir=$("$python" -m pybind11 --cmakedir)
cmake -S "$source_dir" -B "$project/build" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
    -DCMAKE_INSTALL_PREFIX="$project/sdk" \
    -DCMAKE_INSTALL_RPATH="$project/sdk/lib" -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON \
    -DBUILD_WITH_TM2=ON -DFORCE_RSUSB_BACKEND=ON \
    -DBUILD_EXAMPLES=OFF -DBUILD_GRAPHICAL_EXAMPLES=OFF -DBUILD_GLSL_EXTENSIONS=OFF \
    -DBUILD_TOOLS=ON -DBUILD_UNIT_TESTS=OFF -DBUILD_NETWORK_DEVICE=OFF \
    -DIMPORT_DEPTH_CAM_FW=ON -DCHECK_FOR_UPDATES=OFF \
    -DREALSENSE_FIRMWARE_URL="file://$project/work/firmware" \
    -DBUILD_PYTHON_BINDINGS=ON -DPYBIND11_FINDPYTHON=ON \
    -Dpybind11_DIR="$pybind_dir" -DPython_EXECUTABLE="$python" -DPYTHON_EXECUTABLE="$python"
cmake --build "$project/build" --target pyrealsense2 rs-enumerate-devices --parallel "$jobs"
mkdir -p "$project/sdk/lib" "$project/sdk/bin" "$project/work/python-wheel/pyrealsense2"
cp -a "$project/build"/librealsense2.so* "$project/sdk/lib/"
cp "$project/build/tools/enumerate-devices/rs-enumerate-devices" "$project/sdk/bin/"
cp "$project/build/wrappers/python/"pyrealsense2*.so "$project/work/python-wheel/pyrealsense2/"
cp "$repo/scripts/sdk-package/__init__.py" "$project/work/python-wheel/pyrealsense2/__init__.py"
cp "$repo/scripts/sdk-package/setup.py" "$project/work/python-wheel/setup.py"
"$python" -m pip install --no-build-isolation --no-deps "$project/work/python-wheel"
"$python" -c 'import pyrealsense2; from importlib.metadata import version; print("SDK_IMPORT_OK", version("pyrealsense2"))'
