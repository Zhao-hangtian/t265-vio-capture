# 数据格式与同步约定

## 原始录制

```text
session/
  raw_realsense.bag
  capture_ledger.csv
  calibration.json
  session.json
  capture_report.json
```

四路通过 SDK 原生 recorder 写入，位于 frameset 同步之前。Python 回调只记小型账本和可选低频预览，不按图像帧率抽取 IMU。图像为设备/SDK 提供的原始 Y8；IMU 已经过设备出厂处理，不等于芯片 ADC 寄存器原始读数。

账本包含每路 `timestamp_ns`、原始 `sdk_timestamp_ms`、时间戳域、帧号、主机 UTC/单调接收时间、可用曝光元数据、独立 IMU 数值。接收时间只用于追查传输和调度，不可替代测量时间。

## 导出目录

```text
dataset_时间/
  cam0/data/*.png
  cam0/data.csv
  cam1/data/*.png
  cam1/data.csv
  imu/gyro.csv
  imu/accel.csv
  imu/imu_at_gyro.csv
  stereo_pairs.csv
  timestamp_trace.csv
  calibration.json
  vins_config/
  vins_input.bag
  export_report.json
```

`cam0` 对应 fisheye 1，`cam1` 对应 fisheye 2。PNG 无损保存，不做预览中的缩放。两个原始 IMU CSV 各自保存时间戳、xyz、帧号。gyro 单位 rad/s，accel 单位 m/s²，保留重力。

SDK 原生 bag 的压缩图像带 RealSense 扩展，因此使用 SDK 的非实时离线回放解码，再核对 bag 消息数、实时账本、回放时间戳和原始 IMU 数值。标准 ROS1 bag 再进行逐条反序列化核验。

## 时间

保留每路 SDK 时间戳和 timestamp domain；实测 T265 四路均为 `global_time`。导出时拒绝混合时间戳域。整数纳秒由毫秒值进行十进制单位转换，避免先乘浮点再转整型造成额外量化；这不提高设备时钟精度。

`stereo_pairs.csv` 只列 SDK 时间戳完全相同的双目对，原始未匹配图像仍保留。不同设备的 `global_time` 不构成跨设备硬件同步证明。

`imu_at_gyro.csv` 以 gyro 时刻为基准，在相邻 accel 之间线性插值，并使用 SDK 旋转统一到 gyro 坐标系。超出 accel 包围区间、或者包围间隔超过 50 ms 的 gyro 不进入派生合并流。边界裁剪均在报告中计数，原始数据不删除。

标准 ROS1 bag 只保留位于派生 IMU 有效时间段内的同时间戳双目对。`header.stamp` 与 bag 消息时间相同，图像编码 `mono8`。IMU 不提供姿态，`orientation_covariance[0]=-1`；零测量协方差表示未知而非无噪声。

## 坐标与配置

`calibration.json` 的 `src_to_dst` 满足 `p_dst = R_dst_src p_src + t_dst_src`，平移单位米。SDK 的列优先 rotation 已转为 JSON 行优先矩阵。

VINS-Fusion 配置选择 gyro 为 body，`body_T_cam` 即 camera → gyro。KB4 系数按 camodocal 的 `k2/k3/k4/k5/mu/mv/u0/v0` 格式导出。噪声密度与随机游走项仍是初始默认值，未冒充 SDK 离散方差或 Allan 标定结果。原版 VINS-Mono 配置键不同，不应直接混用。
