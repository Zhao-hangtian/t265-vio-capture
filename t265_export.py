"""Offline lossless export of native T265 bags; raw streams remain independent.

The optional VINS ROS1 bag uses gyro times, linearly interpolated acceleration
rotated into the gyro frame. This derived stream is not raw/hardware synchronized.
"""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import shutil
import sys
sys.dont_write_bytecode = True
import threading
import time

import numpy as np
from PIL import Image
import pyrealsense2 as rs
from rosbags.rosbag1 import Reader, Writer
from rosbags.typesys import Stores, get_typestore

from t265_capture import CHANNELS, dump
from t265_data import combine_imu, to_ns


def write_csv(path, header, rows):
    with Path(path).open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def camera_yaml(name, row):
    i = row["intrinsics"]
    if i["model"] != "distortion.kannala_brandt4":
        raise RuntimeError("Unexpected camera model: " + i["model"])
    keys = ["k2", "k3", "k4", "k5", "mu", "mv", "u0", "v0"]
    values = i["coefficients"][:4] + [i["fx"], i["fy"], i["cx"], i["cy"]]
    return (f"%YAML:1.0\n---\nmodel_type: KANNALA_BRANDT\ncamera_name: {name}\n"
            f"image_width: {i['width']}\nimage_height: {i['height']}\nprojection_parameters:\n" +
            "".join(f"   {k}: {v:.16g}\n" for k, v in zip(keys, values)))


def write_vins_config(folder, calib):
    folder.mkdir()
    for name in ["cam0", "cam1"]:
        (folder / (name+".yaml")).write_text(camera_yaml(name, calib["streams"][name]), encoding="utf-8")
    matrices = ""
    for name in ["cam0", "cam1"]:
        t = calib["extrinsics"][name+"_to_gyro"]["T_target_source"]
        flat = [x for row in t for x in row]
        matrices += (f"body_T_{name}: !!opencv-matrix\n   rows: 4\n   cols: 4\n   dt: d\n   data: [" +
                     ", ".join(f"{x:.16g}" for x in flat) + "]\n")
    common = ("%YAML:1.0\n---\nimu: 1\nnum_of_cam: 2\nimu_topic: '/imu0'\n"
              "image0_topic: '/cam0/image_raw'\nimage1_topic: '/cam1/image_raw'\n"
              "output_path: '/tmp/t265_vins_output/'\ncam0_calib: 'cam0.yaml'\ncam1_calib: 'cam1.yaml'\n"
              "image_width: 848\nimage_height: 800\n"
              "# SDK factory extrinsics. Body frame is the gyro frame.\nestimate_extrinsic: 0\n" + matrices +
              "multiple_thread: 1\nmax_cnt: 180\nmin_dist: 30\nfreq: 15\nF_threshold: 1.0\n"
              "show_track: 1\nflow_back: 1\nmax_solver_time: 0.04\nmax_num_iterations: 8\nkeyframe_parallax: 10.0\n"
              "# INITIAL DEFAULTS ONLY; not measured T265 noise densities or Allan calibration.\n"
              "acc_n: 0.1\ngyr_n: 0.01\nacc_w: 0.001\ngyr_w: 0.0001\ng_norm: 9.81\n"
              "# Shared SDK clock; allow residual camera/IMU offset refinement.\nestimate_td: 1\ntd: 0.0\n"
              "load_previous_pose_graph: 0\npose_graph_save_path: '/tmp/t265_vins_output/pose_graph/'\nsave_image: 0\n")
    (folder / "t265_stereo_imu.yaml").write_text(common, encoding="utf-8")
    (folder / "t265_mono_imu.yaml").write_text(common.replace("num_of_cam: 2", "num_of_cam: 1"), encoding="utf-8")


def inspect_rosbag(path):
    store = get_typestore(Stores.ROS1_NOETIC)
    counts = Counter()
    previous = {}
    with Reader(path) as reader:
        for conn, timestamp, data in reader.messages():
            msg = store.deserialize_ros1(data, conn.msgtype)
            stamp = msg.header.stamp.sec*10**9 + msg.header.stamp.nanosec
            if timestamp != stamp or (conn.topic in previous and stamp <= previous[conn.topic]):
                raise RuntimeError("ROS1 timestamp validation failed: " + conn.topic)
            previous[conn.topic] = stamp
            counts[conn.topic] += 1
            if conn.msgtype.endswith("Image"):
                if (msg.width, msg.height, msg.encoding, len(msg.data)) != (848, 800, "mono8", 848*800):
                    raise RuntimeError("Image serialization mismatch")
            else:
                values = [msg.angular_velocity.x, msg.angular_velocity.y, msg.angular_velocity.z,
                          msg.linear_acceleration.x, msg.linear_acceleration.y, msg.linear_acceleration.z]
                if not np.isfinite(values).all():
                    raise RuntimeError("Invalid IMU values")
    return dict(counts)


def export_session(session, make_rosbag=True):
    session = Path(session).resolve()
    source = session / "raw_realsense.bag"
    if not source.exists():
        raise FileNotFoundError(source)
    # Reserve enough space for decoded PNGs plus the derived bag, without touching originals.
    required = source.stat().st_size * (2 if make_rosbag else 1) + 4*1024**3
    if shutil.disk_usage(session).free < required:
        raise RuntimeError("导出空间不足；请先把整段录制目录移至空间更大的磁盘。")
    target = session / ("dataset_" + time.strftime("%Y%m%d_%H%M%S"))
    target.mkdir()  # Existing exports are never overwritten.
    for name in ["cam0", "cam1"]:
        (target / name / "data").mkdir(parents=True)
    (target / "imu").mkdir()
    calib = json.loads((session / "calibration.json").read_text(encoding="utf-8"))
    dump(target / "calibration.json", calib)
    rows = {name: [] for name in CHANNELS.values()}
    done = threading.Event()
    callback_errors = []
    domains = {name: set() for name in rows}
    metadata_rows = []
    expected = {}
    mapping = {"Fisheye_1": "cam0", "Fisheye_2": "cam1", "Gyro_0": "gyro", "Accel_0": "accel"}
    with Reader(source) as reader:
        for conn in reader.connections:
            if conn.topic.endswith(("/image/data", "/imu/data")):
                for token, name in mapping.items():
                    if token in conn.topic:
                        expected[name] = conn.msgcount

    def callback(frame):
        try:
            p = frame.get_profile()
            name = CHANNELS.get((p.stream_type(), p.stream_index()))
            if name is None:
                return
            ns = to_ns(frame.get_timestamp())
            domains[name].add(str(frame.get_frame_timestamp_domain()))
            if name.startswith("cam"):
                array = np.asanyarray(frame.get_data())
                if array.shape != (800, 848) or array.dtype != np.uint8:
                    raise RuntimeError(f"Unexpected raw image layout: {array.shape}, {array.dtype}")
                filename = f"{ns}.png"
                if (target / name / "data" / filename).exists():
                    raise RuntimeError("Duplicate image timestamp")
                Image.fromarray(array).save(target / name / "data" / filename, compress_level=1)
                rows[name].append([ns, filename, frame.frame_number])
                if len(rows[name]) == 1:
                    restored = np.array(Image.open(target / name / "data" / filename))
                    if not np.array_equal(restored, array):
                        raise RuntimeError("PNG lossless round-trip failed")
            else:
                v = frame.as_motion_frame().get_motion_data()
                rows[name].append([ns, v.x, v.y, v.z, frame.frame_number])
            metadata_rows.append([name, ns, repr(frame.get_timestamp()), frame.frame_number])
        except Exception as exc:
            callback_errors.append(repr(exc))
            done.set()

    ctx = rs.context()
    playback = ctx.load_device(str(source))
    playback.set_real_time(False)
    sensor = playback.query_sensors()[0]
    profiles = [p for p in sensor.get_stream_profiles() if (p.stream_type(), p.stream_index()) in CHANNELS]
    sensor.open(profiles)
    playback.set_status_changed_callback(lambda status: done.set() if status == rs.playback_status.stopped else None)
    try:
        sensor.start(callback)
        if not done.wait(max(120, source.stat().st_size / 1024**2 * 2)):
            raise RuntimeError("Offline SDK playback timed out")
    finally:
        sensor.stop()
        sensor.close()
    if callback_errors:
        raise RuntimeError(str(callback_errors[:5]))
    actual = {name: len(values) for name, values in rows.items()}
    if actual != expected:
        raise RuntimeError(f"Offline decode lost samples: source={expected}; export={actual}")
    if len(set.union(*domains.values())) != 1:
        raise RuntimeError("Mixed timestamp domains; do not merge without an explicit time mapping")
    for name, values in rows.items():
        if any(b[0] <= a[0] for a, b in zip(values, values[1:])):
            raise RuntimeError("Nonmonotonic/duplicate timestamps: " + name)
        write_csv(target/name/"data.csv" if name.startswith("cam") else target/"imu"/(name+".csv"),
                  ["#timestamp [ns]", "filename", "frame_number"] if name.startswith("cam") else
                  ["#timestamp [ns]", "x [rad/s]" if name == "gyro" else "x [m/s^2]", "y", "z", "frame_number"], values)
    write_csv(target / "timestamp_trace.csv", ["stream", "timestamp_ns", "sdk_timestamp_ms", "frame_number"], metadata_rows)

    # Preserve both raw clocks/rates. Only the explicitly derived VINS IMU is interpolated.
    merged, skipped, bracket_max_ns = combine_imu(
        rows["accel"], rows["gyro"], calib["extrinsics"]["accel_to_gyro"]["R_target_source"])
    if len(merged) < 2:
        raise RuntimeError("Insufficient common IMU interval")
    write_csv(target / "imu" / "imu_at_gyro.csv",
              ["#timestamp [ns]", "wx [rad/s]", "wy [rad/s]", "wz [rad/s]", "ax [m/s^2]", "ay [m/s^2]", "az [m/s^2]"], merged)
    # Audit exact stereo pair timestamps; keep all original images, including unmatched ones.
    left, right = {r[0]: r for r in rows["cam0"]}, {r[0]: r for r in rows["cam1"]}
    pairs = sorted(left.keys() & right.keys())
    write_csv(target / "stereo_pairs.csv", ["timestamp_ns", "cam0_filename", "cam1_filename", "delta_ns"],
              [[t, left[t][1], right[t][1], 0] for t in pairs])
    # Check SDK timestamps and native playback against the independently logged live data.
    with (session / "capture_ledger.csv").open(newline="", encoding="utf-8") as f:
        live_rows = list(csv.DictReader(f))
    ledger = {(r["stream"], int(r["frame_number"])): int(r["timestamp_ns"]) for r in live_rows}
    if dict(Counter(r["stream"] for r in live_rows)) != actual:
        raise RuntimeError("Live ledger counts differ from native bag/export counts")
    errors_ns = [abs(t-ledger[(name, number)]) for name, t, _, number in metadata_rows]
    if max(errors_ns, default=0) > 1000:
        raise RuntimeError("Live vs playback timestamps differ by more than 1 microsecond")
    raw_motion = {(r["stream"], int(r["frame_number"])): [float(r[k]) for k in ["x", "y", "z"]]
                  for r in live_rows if r["stream"] in ["gyro", "accel"]}
    motion_max_delta = max(abs(v-raw_motion[(name, row[4])][i])
                           for name in ["gyro", "accel"] for row in rows[name]
                           for i, v in enumerate(row[1:4]))
    if motion_max_delta != 0:
        raise RuntimeError("Live vs playback raw IMU values differ")
    write_vins_config(target / "vins_config", calib)

    ros_counts = None
    if make_rosbag:
        typestore = get_typestore(Stores.ROS1_NOETIC)
        T = typestore.types
        Time, Header = T["builtin_interfaces/msg/Time"], T["std_msgs/msg/Header"]
        ImageMsg, Imu = T["sensor_msgs/msg/Image"], T["sensor_msgs/msg/Imu"]
        Quaternion, Vector3 = T["geometry_msgs/msg/Quaternion"], T["geometry_msgs/msg/Vector3"]
        events = [(row[0], "imu", index) for index, row in enumerate(merged)]
        for name in ["cam0", "cam1"]:
            # Keep equal-timestamp stereo pairs within the bracketed IMU interval.
            events.extend((t, name, t) for t in pairs if merged[0][0] <= t <= merged[-1][0])
        events.sort()
        counts = Counter()
        bag = target / "vins_input.bag"
        writer = Writer(bag)
        writer.set_compression(Writer.CompressionFormat.LZ4)
        with writer:
            conns = {name: writer.add_connection("/"+name+"/image_raw", "sensor_msgs/msg/Image", typestore=typestore) for name in ["cam0", "cam1"]}
            conns["imu"] = writer.add_connection("/imu0", "sensor_msgs/msg/Imu", typestore=typestore)
            for stamp, name, index in events:
                header = Header(counts[name], Time(stamp//10**9, stamp % 10**9), "gyro" if name == "imu" else name+"_optical")
                if name == "imu":
                    row = merged[index]
                    covariance = np.zeros(9, dtype=np.float64)
                    orientation_covariance = covariance.copy()
                    orientation_covariance[0] = -1  # Orientation is not measured.
                    message = Imu(header, Quaternion(0., 0., 0., 1.), orientation_covariance,
                                  Vector3(*map(float, row[1:4])), covariance,
                                  Vector3(*map(float, row[4:7])), covariance)
                else:
                    data = np.array(Image.open(target/name/"data"/(str(stamp)+".png")), dtype=np.uint8).ravel()
                    message = ImageMsg(header, 800, 848, "mono8", 0, 848, data)
                writer.write(conns[name], stamp, typestore.serialize_ros1(message, message.__msgtype__))
                counts[name] += 1
        ros_counts = inspect_rosbag(bag)
        expected_ros = {"/cam0/image_raw": counts["cam0"], "/cam1/image_raw": counts["cam1"], "/imu0": counts["imu"]}
        if ros_counts != expected_ros:
            raise RuntimeError("ROS1 bag readback counts differ")
    report = {"complete": True, "dataset": str(target), "source_bag": str(source),
              "native_bag_message_counts": expected, "exported_raw_counts": actual,
              "timestamp_domains": {k: list(v) for k, v in domains.items()},
              "live_to_playback_max_timestamp_delta_ns": max(errors_ns, default=0),
              "live_to_playback_max_raw_imu_value_delta": motion_max_delta,
              "exact_stereo_pairs": len(pairs), "unmatched_cam0": len(left)-len(pairs), "unmatched_cam1": len(right)-len(pairs),
              "derived_imu_count": len(merged), "derived_imu_skipped_gyro_samples": skipped,
              "derived_accel_max_bracket_ms": bracket_max_ns/1e6, "rosbag_readback_counts": ros_counts,
              "processing": "Raw PNG/CSV unchanged; VINS IMU = gyro + linear-interpolated accel rotated to gyro frame; no extrapolation, no gravity removal",
              "timestamp_precision": "SDK millisecond-valued timestamp encoded in integer ns; not nanosecond synchronization accuracy",
              "vins_config_status": "Factory intrinsics/extrinsics; initial noise defaults and time-offset estimate require algorithm validation; VINS itself not run"}
    dump(target / "export_report.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("session", type=Path)
    parser.add_argument("--no-rosbag", action="store_true")
    args = parser.parse_args()
    print(json.dumps(export_session(args.session, not args.no_rosbag), ensure_ascii=False, indent=2))
