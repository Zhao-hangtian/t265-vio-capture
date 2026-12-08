# 第三方依赖与资源

- RealSense SDK / librealsense：固定 v2.53.1，源码遵循其 Apache-2.0 及第三方声明。[源码](https://github.com/realsenseai/librealsense/tree/v2.53.1)、[SDK 许可证副本](licenses/librealsense-Apache-2.0.txt)。本仓库只包含小型构建兼容补丁，其中上游代码版权归 Intel Corporation；补丁涉及的修改为构建/Python 包装兼容调整，不携带完整 SDK。
- Intel T265 及其他设备固件属于厂商资源，不因 SDK 开源而自动获得任意再分发许可。本仓库不包含固件文件；安装器在本地提取和核对官方 wheel 中的资源。使用者应遵循厂商资源的适用许可。
- pybind11、NumPy、Pillow、rosbags、pefile、setuptools 等依赖均按各自项目许可证提供，通过包管理器单独安装。

本仓库不声明额外的项目代码开源授权。公开仓库可见性与软件许可证是不同概念；需要再分发或开源授权时由项目维护者另行选择。
