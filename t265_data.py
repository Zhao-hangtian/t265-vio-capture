"""Hardware-independent timestamp, calibration and IMU transformations."""
import bisect
from decimal import Decimal

import numpy as np


def to_ns(timestamp_ms):
    """Encode SDK milliseconds in integer ns, without claiming ns accuracy."""
    value = Decimal(str(timestamp_ms))
    if not value.is_finite():
        raise ValueError("Timestamp must be finite")
    return int((value * 1000000).to_integral_value())


def rotation_rows(column_major):
    if len(column_major) != 9:
        raise ValueError("A rotation requires 9 coefficients")
    return [[float(column_major[j*3+i]) for j in range(3)] for i in range(3)]


def combine_imu(accel, gyro, rotation, max_gap_ns=50_000_000):
    """Interpolate acceleration at bracketed gyro times, then rotate to gyro axes.

    Rows are [timestamp_ns, x, y, z, ...]. No extrapolation or gravity removal.
    Returns derived rows [t, wx, wy, wz, ax, ay, az], skipped count, max bracket.
    """
    rotation = np.asarray(rotation, dtype=float)
    if rotation.shape != (3, 3) or not np.isfinite(rotation).all():
        raise ValueError("Rotation must be a finite 3x3 matrix")
    for name, rows in [("accel", accel), ("gyro", gyro)]:
        if any(b[0] <= a[0] for a, b in zip(rows, rows[1:])):
            raise ValueError(f"{name} timestamps must be strictly increasing")
        if any(not np.isfinite(row[1:4]).all() for row in rows):
            raise ValueError(f"{name} measurements must be finite")
    times = [row[0] for row in accel]
    result, skipped, max_bracket = [], 0, 0
    for g in gyro:
        index = bisect.bisect_right(times, g[0])
        if index == 0 or index == len(accel):
            skipped += 1
            continue
        a, b = accel[index-1], accel[index]
        gap = b[0]-a[0]
        if gap > max_gap_ns:
            skipped += 1
            continue
        alpha = (g[0]-a[0])/gap
        av = rotation @ ((1-alpha)*np.asarray(a[1:4]) + alpha*np.asarray(b[1:4]))
        result.append([g[0]]+list(g[1:4])+av.tolist())
        max_bracket = max(max_bracket, gap)
    return result, skipped, max_bracket
