# 安装与离线构建

## 固定 SDK

使用 librealsense v2.53.1，提交 `23b0904ba126e87327bc2908c1a5f79342eae867`。较新 SDK 已移除 T265 支持，不要直接升级 pyrealsense2。

Windows 使用官方 CPython 3.10 x64 wheel。Ubuntu 26.04 ARM64 使用系统 Python 3.14 的独立 venv 原生编译，采用 RSUSB 用户态后端，无需修改内核或安装 DKMS。

兼容补丁只调整构建和 Python 包装：现代 pybind11、显式 iostream 头文件、属性 getter 的 keep_alive 声明，以及可验证的离线固件路径。固件版本、传感器时间戳和 SDK 采集逻辑不变。

## 下载与代理

安装脚本尊重 `HTTP_PROXY`、`HTTPS_PROXY` 和 pip 的 `PIP_INDEX_URL`。不要把包含凭据的代理 URL 写进仓库。

可以从连接相机的 Linux 主机访问本机代理，例如在本机开一个仅绑定远端回环的 SSH 转发：

```bash
ssh -N -R 127.0.0.1:17890:127.0.0.1:7890 user@camera-host
# 在远端的本次安装 shell 中设置
export HTTP_PROXY=http://127.0.0.1:17890
export HTTPS_PROXY=http://127.0.0.1:17890
```

是否可用取决于本机代理和网络路线。软件安装后采集不依赖代理。退出 SSH 转发即可撤销，不应为此公开代理监听端口。

源码下载慢时，可在网络可用的机器取得固定版本源码，再复制到 Linux，设置：

```bash
export T265_SDK_SOURCE_DIR=/path/to/librealsense-2.53.1
export T265_INSTALL_DIR=$HOME/t265-capture
bash scripts/linux/install.sh
```

Git checkout 会核对 HEAD。使用无 `.git` 的源码包时，调用者需要核对其固定版本来源。脚本不删除已有源码、SDK、录制目录或失败下载。

## 旧固件域名失效

SDK 的旧下载域名可能不可解析。安装器从 PyPI 下载：

```text
pyrealsense2-2.53.1.4623-cp310-cp310-win_amd64.whl
SHA-256: 5aa1935d4c9d75e18a043939efc5ce9868842f2ef5e03ae66884f688c78f4073
```

`scripts/extract_firmware.py` 用 pefile 只读取 PE 资源，不执行 Windows 代码，并逐个核对 SDK 源码固定的固件 SHA-1。T265 固件是 `target-0.2.0.951.mvcmd`，校验值 `c3940ccbb0e3045603e4aceaa2d73427f96e24bc`。

这是本地使用厂商提供的资源，不表示本仓库获得了固件再分发许可。固件、wheel、SDK 动态库均被 `.gitignore` 排除。

## USB 与桌面

优先使用 USB 3 数据线和端口。某些连接在 USB 2.1 下也能通过短录；这不代表所有 Hub、共享带宽或长时录制都稳定。用 `lsusb -t` 和 `sdk/bin/rs-enumerate-devices` 查看实际链路，再检查录制报告。

Linux 安装器只安装 T265 USB ID 对应的 udev 规则，允许普通用户访问。若已有同名规则且内容不同，会停止覆盖，请先检查。

GUI 使用 Tk，需要可用的桌面 DISPLAY；Wayland 桌面通常通过 XWayland 显示。在纯 SSH 会话中优先使用 `--seconds` 命令行采集；桌面会话中通过应用菜单或 `record-t265 --gui` 启动。

默认 Linux 前缀中的 SDK 库 RPATH 固定到该前缀，安装后不要单独移动 venv 或 sdk；更换前缀应重新构建。不要在录制程序运行时覆盖应用或 SDK。
