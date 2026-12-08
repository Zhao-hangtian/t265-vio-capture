"""Validate a completed hardware session against its native bag and live ledger."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path

from rosbags.rosbag1 import Reader


def validate(folder):
    folder = Path(folder).resolve()
    report = json.loads((folder / "capture_report.json").read_text(encoding="utf-8"))
    if not report["complete"]:
        raise ValueError("Capture did not finish successfully")
    counts = {}
    names = {"Fisheye_1": "cam0", "Fisheye_2": "cam1", "Gyro_0": "gyro", "Accel_0": "accel"}
    with Reader(folder / "raw_realsense.bag") as reader:
        for conn in reader.connections:
            if conn.topic.endswith(("/image/data", "/imu/data")):
                for token, name in names.items():
                    if token in conn.topic:
                        counts[name] = conn.msgcount
    if counts != {k: s["count"] for k, s in report["streams"].items()}:
        raise ValueError("Native bag counts differ from capture counters")
    if any(s["frame_number_gaps"] or s["nonmonotonic_timestamps"] for s in report["streams"].values()):
        raise ValueError("Frame gaps or nonmonotonic timestamps detected")
    with (folder / "capture_ledger.csv").open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if dict(Counter(row["stream"] for row in rows)) != counts:
        raise ValueError("Ledger counts differ from native bag counts")
    left = {int(r["timestamp_ns"]) for r in rows if r["stream"] == "cam0"}
    right = {int(r["timestamp_ns"]) for r in rows if r["stream"] == "cam1"}
    if left != right or len(left) != counts["cam0"]:
        raise ValueError("Stereo timestamps are unmatched or duplicated")
    result = {"validated": True, "session": str(folder), "native_bag_counts": counts,
              "exact_same_timestamp_stereo_pairs": len(left), "capture_report": report}
    target = folder / "validation.json"
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("session", type=Path)
    args = parser.parse_args()
    print(json.dumps(validate(args.session), ensure_ascii=False, indent=2))
