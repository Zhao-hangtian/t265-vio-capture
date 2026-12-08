import unittest

import numpy as np

from t265_data import combine_imu, rotation_rows, to_ns


class TimestampTests(unittest.TestCase):
    def test_large_epoch_timestamp_does_not_round_trip_through_float_ns(self):
        self.assertEqual(to_ns("1796738686842.6106"), 1796738686842610600)

    def test_nonfinite_timestamp_is_rejected(self):
        for value in ("nan", "inf", "-inf"):
            with self.assertRaises(ValueError):
                to_ns(value)

    def test_sdk_rotation_is_column_major(self):
        r = rotation_rows([0, 1, 0, -1, 0, 0, 0, 0, 1])
        np.testing.assert_allclose(np.asarray(r) @ [1, 0, 0], [0, 1, 0])


class ImuTests(unittest.TestCase):
    def test_interpolation_rotation_and_large_integer_timestamps(self):
        epoch = 1796738686842610600
        accel = [[epoch, 1., 2., 3.], [epoch+10_000_000, 3., 4., 5.]]
        gyro = [[epoch+5_000_000, .1, .2, .3]]
        r = [[0, -1, 0], [1, 0, 0], [0, 0, 1]]
        rows, skipped, gap = combine_imu(accel, gyro, r)
        self.assertEqual(rows[0][0], epoch+5_000_000)
        np.testing.assert_allclose(rows[0][1:], [.1, .2, .3, -3., 2., 4.])
        self.assertEqual((skipped, gap), (0, 10_000_000))

    def test_no_extrapolation_and_no_interpolation_across_large_gap(self):
        accel = [[0, 0., 0., 9.81], [100_000_000, 1., 1., 9.81]]
        gyro = [[-1, 0., 0., 0.], [50_000_000, 0., 0., 0.], [101_000_000, 0., 0., 0.]]
        self.assertEqual(combine_imu(accel, gyro, np.eye(3)), ([], 3, 0))

    def test_duplicate_or_backwards_timestamps_are_rejected(self):
        for times in ((10, 10), (10, 9)):
            with self.assertRaises(ValueError):
                combine_imu([[t, 0., 0., 9.81] for t in times], [[10, 0., 0., 0.]], np.eye(3))

    def test_nonfinite_imu_is_rejected(self):
        with self.assertRaises(ValueError):
            combine_imu([[0, float("nan"), 0., 0.]], [[0, 0., 0., 0.]], np.eye(3))


if __name__ == "__main__":
    unittest.main()
