# T265 VIO Capture

RealSense T265 原始双目鱼眼 + IMU 跨系统采集工具，面向 vSLAM、VIO 和自研 SDE+VIO 数据采集。

同一套 Python 程序提供 GUI、并排双目预览、命令行录制、出厂标定导出，以及经过读回核验的标准 ROS1 bag。当前采集驱动针对 **T265**；其他鱼眼设备需各自的采集驱动和真实标定。

## 已验证环境

| 平台 | Python / SDK | 实测范围 |
|---|---|---|
| Windows x64 | CPython 3.10 / pyrealsense2 2.53.1.4623 | 双目、IMU、GUI 预览、录制与导出 |
| Ubuntu 26.04 ARM64 | CPython 3.14 / 原生编译 SDK 2.53.1 | 双目、IMU、录制与导出、Wayland/XWayland 桌面启动 |

其他 Linux 版本、x86 Linux 和 macOS 尚未完成硬件验证。Ubuntu 26.04 的兼容构建不是厂商官方认证。

## 采集内容

- 左右鱼眼：848×800、Y8、30 Hz；不旋转、裁剪、缩放或去畸变。
- 陀螺仪：标称 200 Hz、rad/s；加速度计：标称 62 Hz、m/s²，保留重力。
- 每路独立 SDK 时间戳、帧号、主机 UTC/单调接收时间、可用曝光元数据。
- 本机序列号对应的 KB4 内参、运动内参和各流间完整外参。
- 原生 RealSense 无损 bag、计数/跳号/时间戳报告。

GUI 预览约 10 fps，只保留最新的同时间戳双目对；原始录制仍使用全部原采样率。关闭预览不会停止录制。

## Windows 安装与使用

安装 CPython **3.10 x64**，在仓库根目录运行：

```powershell
powershell -File scripts\windows\install.ps1
# 或显式指定解释器
powershell -File scripts\windows\install.ps1 -PythonExecutable 'C:\path\to\Python310\python.exe'
```

双击 `Record-T265.cmd`，或运行：

```powershell
.\.venv\Scripts\python.exe t265_capture.py --gui
.\.venv\Scripts\python.exe t265_capture.py --seconds 60 --label scene01
```

默认保存到仓库的 `recordings/`，该目录被 Git 忽略。

## Ubuntu 26.04 ARM64 安装与使用

```bash
bash scripts/linux/install.sh
# 已自行安装系统编译依赖时
bash scripts/linux/install.sh --no-system-packages
```

默认安装到 `$HOME/t265-capture`，程序、独立 venv、SDK、工作缓存和录制目录相互分开。可通过 `T265_INSTALL_DIR` 指定其他安装目录；不要在已有录制程序运行时重新安装。

```bash
$HOME/t265-capture/bin/record-t265 --gui
$HOME/t265-capture/bin/record-t265 --seconds 60 --label scene01
```

应用列表也会出现“T265 双目与 IMU 录制”。GUI 启动后保持待机，点击“开始录制”才采集。无界面录制可使用 Ctrl+C 正常停止并封包。

安装器下载固定版本源码和官方 Windows SDK wheel，只提取其中已校验的跨架构固件资源，不运行 Windows 二进制。固件和 SDK 二进制均不包含在本仓库中。旧 SDK 的编译兼容、网络代理和离线构建见 [安装细节](docs/installation.md)。

## 录制与导出

GUI：开始录制 → 停止并保存 → 导出最近一段。默认最多 60 秒，剩余空间不足 4 GiB 自动停止。每次建立新目录，不覆盖旧录制。

```bash
# 使用对应平台的 Python 环境
python scripts/validate_capture.py /path/to/session
python t265_export.py /path/to/session
python t265_export.py /path/to/session --no-rosbag
```

完整导出包括原始 PNG、独立 gyro/accel CSV、同时间戳双目配对、标定、VINS-Fusion 初始配置和标准 ROS1 `vins_input.bag`：

```text
/cam0/image_raw  sensor_msgs/Image  mono8
/cam1/image_raw  sensor_msgs/Image  mono8
/imu0           sensor_msgs/Imu
```

合并 IMU 是**派生数据**：以 gyro 时刻线性插值 accel，再转到 gyro 坐标系；不外推，不跨越超过 50 ms 的加速度间隙。原始两路 IMU 始终保留。详见 [数据格式与同步约定](docs/data-format.md)。

## 验证与限制

```bash
python -m unittest discover -s tests -v
```

离线测试覆盖大整数时间戳、SDK 外参列优先转换、IMU 插值/旋转、边界不外推和异常输入。硬件短录记录见 [实机验证](docs/validation.md)。

SDK 时间戳以毫秒浮点给出；转换成整数纳秒只是接口编码，不代表纳秒同步精度。主机接收时间不是曝光时间。VINS 配置中的噪声参数是明确标注的初始值，尚未做 Allan 标定，也不代表自研 SDE+VIO 已完成验证。

本项目不会把短测结论当成长时稳定性或算法精度证明。不同相机布局的采集演示应保留各自原始数据、独立 IMU 与标定，见 [跨设备演示建议](docs/sde-vio-demo.md)。

## 环境变量

| 变量 | 用途 |
|---|---|
| `T265_RECORDINGS_DIR` | 原始录制保存目录 |
| `T265_RUNTIME_DIR` | GUI 日志与临时运行数据 |
| `T265_INSTALL_DIR` | Linux 安装前缀 |
| `T265_SDK_SOURCE_DIR` | 已下载的 v2.53.1 源码目录 |
| `T265_BUILD_JOBS` | Linux SDK 并行编译数，默认 4 |

## 第三方许可

本仓库不携带厂商固件、SDK 二进制、录制图像或私有标定。第三方依赖和固件遵循各自许可；项目代码的额外开源授权尚未指定。见 [第三方说明](THIRD_PARTY_NOTICES.md)。
