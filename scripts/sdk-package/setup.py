from setuptools import Distribution, setup


class BinaryDistribution(Distribution):
    def has_ext_modules(self):
        return True


setup(
    name="pyrealsense2",
    version="2.53.1.4623",
    description="RealSense SDK 2.53.1, native host build with modern pybind11",
    packages=["pyrealsense2"],
    package_data={"pyrealsense2": ["*.so"]},
    distclass=BinaryDistribution,
    zip_safe=False,
)
