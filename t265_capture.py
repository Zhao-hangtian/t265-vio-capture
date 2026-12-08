"""Lossless T265 fisheye + asynchronous IMU recorder, SDK 2.53.1.4623.

GUI: python t265_capture.py
CLI: python t265_capture.py --seconds 10 --label smoke
Export: python t265_export.py SESSION_DIRECTORY
"""
import argparse
import csv
from datetime import datetime
import gc
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import queue
import re
import shutil
import sys
sys.dont_write_bytecode = True
import threading
import time
import traceback

import pyrealsense2 as rs
from t265_data import rotation_rows, to_ns

HERE = Path(__file__).resolve().parent
RUNTIME = Path(os.environ.get("T265_RUNTIME_DIR", HERE / ".runtime"))
RUNTIME.mkdir(parents=True, exist_ok=True)
ROOT = Path(os.environ.get("T265_RECORDINGS_DIR", HERE / "recordings"))
CHANNELS = {(rs.stream.fisheye, 1): "cam0", (rs.stream.fisheye, 2): "cam1",
            (rs.stream.gyro, 0): "gyro", (rs.stream.accel, 0): "accel"}


def dump(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def extrinsics(source, target):
    e = source.get_extrinsics_to(target)
    r = rotation_rows(e.rotation)
    return {"R_target_source": r, "t_target_source_m": list(e.translation),
            "T_target_source": [r[i]+[float(e.translation[i])] for i in range(3)]+[[0, 0, 0, 1]]}


def calibration(device, profiles):
    result = {"device": {"name": device.get_info(rs.camera_info.name),
                         "serial": device.get_info(rs.camera_info.serial_number),
                         "firmware": device.get_info(rs.camera_info.firmware_version),
                         "sdk": version("pyrealsense2")},
              "coordinates": "SDK native stream frames; p_target=R_target_source*p_source+t_target_source",
              "streams": {}, "extrinsics": {}}
    for name, p in profiles.items():
        row = {"stream": str(p.stream_type()), "index": p.stream_index(),
               "format": str(p.format()), "fps": p.fps()}
        if p.is_video_stream_profile():
            v = p.as_video_stream_profile().get_intrinsics()
            row["intrinsics"] = {"width": v.width, "height": v.height, "fx": v.fx,
                                 "fy": v.fy, "cx": v.ppx, "cy": v.ppy,
                                 "model": str(v.model), "coefficients": list(v.coeffs)}
        else:
            m = p.as_motion_stream_profile().get_motion_intrinsics()
            row["motion_intrinsics"] = {"data": [list(a) for a in m.data],
                                         "noise_variances": list(m.noise_variances),
                                         "bias_variances": list(m.bias_variances)}
        result["streams"][name] = row
    for src, p in profiles.items():
        for dst, q in profiles.items():
            result["extrinsics"][f"{src}_to_{dst}"] = extrinsics(p, q)
    return result


class StereoPreview:
    """Bounded, latest-only preview; it never opens an additional camera stream."""
    def __init__(self):
        self.lock = threading.Lock()
        self.enabled = threading.Event()
        self.enabled.set()
        self.reset()

    def reset(self):
        with self.lock:
            self.pending = {}
            self.latest = None
            self.sequence = 0
            self.error = None

    def offer(self, frame, name, timestamp_ns):
        # Copy at most every third 30 Hz image, and do no PIL/Tk work on the SDK callback.
        if not self.enabled.is_set() or name not in ("cam0", "cam1") or frame.frame_number % 3:
            return
        try:
            video = frame.as_video_frame()
            image = (video.get_width(), video.get_height(), video.get_stride_in_bytes(),
                     bytes(video.get_data()), frame.frame_number, timestamp_ns)
            with self.lock:
                pair = self.pending.setdefault(timestamp_ns, {})
                pair[name] = image
                if len(pair) == 2:
                    self.sequence += 1
                    self.latest = (self.sequence, pair["cam0"], pair["cam1"], time.monotonic())
                    self.pending.pop(timestamp_ns)
                while len(self.pending) > 4:
                    self.pending.pop(next(iter(self.pending)))
        except Exception as exc:
            # A preview failure must not interrupt the original recorder/IMU path.
            self.error = str(exc)
            self.enabled.clear()

    def snapshot(self):
        with self.lock:
            return self.latest

    def report(self):
        with self.lock:
            return {"enabled": self.enabled.is_set(), "paired_frames_prepared": self.sequence,
                    "error": self.error, "target_hz": 10,
                    "source": "same raw capture callback; exact timestamp stereo pairs; display only"}


class Capture:
    def __init__(self, root=ROOT, label="capture", seconds=60, min_free_gb=4, notify=None, preview=None):
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("seconds must be finite and nonnegative")
        self.root, self.label = Path(root), re.sub(r"[^\w-]+", "_", label)[:60]
        self.seconds, self.min_free = seconds, min_free_gb * 1024**3
        self.stop = threading.Event()
        self.notify = notify or (lambda value: None)
        self.counts = {key: 0 for key in CHANNELS.values()}
        self.folder = None
        self.started = None
        self.reason = "manual_stop"
        self.callback_error = None
        self.preview = preview

    def run(self):
        self.root.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.root).free < self.min_free + 512*1024**2:
            raise RuntimeError("可用磁盘空间不足；请选择其他目录。")
        self.folder = self.root / (datetime.now().strftime("%Y%m%d_%H%M%S_%f") + "_" + self.label)
        self.folder.mkdir()  # Never overwrite a previous session.
        started_at = datetime.now().astimezone().isoformat()
        messages = queue.Queue(maxsize=8192)
        stats = {name: {"count": 0, "first_ns": None, "last_ns": None,
                        "last_frame": None, "frame_number_gaps": 0, "nonmonotonic_timestamps": 0,
                        "timestamp_domains": []} for name in self.counts}
        lock = threading.Lock()
        sentinel = object()
        writer_errors = []

        def write_ledger():
            try:
                with (self.folder / "capture_ledger.csv").open("w", newline="", encoding="utf-8") as f:
                    writer = csv.writer(f)
                    writer.writerow(["stream", "timestamp_ns", "sdk_timestamp_ms", "timestamp_domain",
                                     "frame_number", "host_arrival_utc_ns", "host_arrival_monotonic_ns",
                                     "actual_exposure_us", "sensor_timestamp_metadata", "x", "y", "z"])
                    while True:
                        row = messages.get()
                        if row is sentinel:
                            break
                        writer.writerow(row)
            except Exception as exc:
                writer_errors.append(str(exc))
                self.stop.set()

        def callback(frame):
            try:
                host_utc, host_mono = time.time_ns(), time.perf_counter_ns()
                p = frame.get_profile()
                name = CHANNELS.get((p.stream_type(), p.stream_index()))
                if name is None:
                    return
                timestamp = frame.get_timestamp()
                ns, number = to_ns(timestamp), frame.frame_number
                domain = str(frame.get_frame_timestamp_domain())
                metadata = []
                for key in (rs.frame_metadata_value.actual_exposure, rs.frame_metadata_value.sensor_timestamp):
                    metadata.append(frame.get_frame_metadata(key) if frame.supports_frame_metadata(key) else "")
                xyz = ["", "", ""]
                if frame.is_motion_frame():
                    v = frame.as_motion_frame().get_motion_data()
                    xyz = [v.x, v.y, v.z]
                with lock:
                    s = stats[name]
                    if s["last_ns"] is not None:
                        if ns <= s["last_ns"]:
                            s["nonmonotonic_timestamps"] += 1
                        s["frame_number_gaps"] += max(0, number-s["last_frame"]-1)
                    s["count"] += 1
                    s["first_ns"] = ns if s["first_ns"] is None else s["first_ns"]
                    s["last_ns"], s["last_frame"] = ns, number
                    if domain not in s["timestamp_domains"]:
                        s["timestamp_domains"].append(domain)
                    self.counts[name] = s["count"]
                messages.put_nowait([name, ns, repr(timestamp), domain, number, host_utc, host_mono] + metadata + xyz)
                if self.preview is not None:
                    self.preview.offer(frame, name, ns)
            except Exception as exc:
                self.callback_error = str(exc)
                self.stop.set()

        ledger_thread = threading.Thread(target=write_ledger, daemon=True)
        ledger_thread.start()
        ctx = device = recorder = sensor = None
        opened = streaming = False
        error = None
        profiles = {}
        try:
            ctx = rs.context()
            devices = [d for d in ctx.query_devices() if "T265" in d.get_info(rs.camera_info.name)]
            if len(devices) != 1:
                raise RuntimeError(f"需要一台可用 T265；检测到 {len(devices)} 台。")
            device = devices.pop()
            # SDK native recording retains all independent streams before any frameset synchronization.
            recorder = rs.recorder(str(self.folder / "raw_realsense.bag"), device, True)
            sensors = recorder.query_sensors()
            for candidate in sensors:
                selected = {CHANNELS[(p.stream_type(), p.stream_index())]: p
                            for p in candidate.get_stream_profiles()
                            if (p.stream_type(), p.stream_index()) in CHANNELS}
                if len(selected) == 4:
                    sensor, profiles = candidate, selected
                    break
            if sensor is None:
                raise RuntimeError("未找到完整的双目鱼眼和 IMU 流。")
            calib = calibration(device, profiles)
            dump(self.folder / "calibration.json", calib)
            dump(self.folder / "session.json", {"started_at": started_at, "label": self.label,
                 "device": calib["device"], "capture_mode": "SDK lossless native recording",
                 "requested_duration_s": self.seconds, "time_policy": "unaltered per-stream SDK timestamps",
                 "host_arrival_policy": "callback receipt time; NOT exposure time",
                 "note": "SDK-calibrated raw image/IMU outputs; no rectification, rotation, resize, gravity removal or interpolation"})
            sensor.open(list(profiles.values()))
            opened = True
            sensor.start(callback)
            streaming = True
            self.started = time.monotonic()
            while not self.stop.wait(0.25):
                elapsed = time.monotonic() - self.started
                self.notify({"state": "recording", "folder": str(self.folder), "seconds": elapsed,
                             "counts": dict(self.counts), "free_gb": shutil.disk_usage(self.root).free/1024**3})
                if self.seconds > 0 and elapsed >= self.seconds:
                    self.reason = "duration_reached"
                    break
                if shutil.disk_usage(self.root).free < self.min_free:
                    self.reason = "disk_space_limit"
                    break
                if elapsed > 8 and any(count == 0 for count in self.counts.values()):
                    raise RuntimeError("部分流未收到数据；双目图像需 USB 3 连接。")
            if self.callback_error or writer_errors:
                raise RuntimeError(self.callback_error or str(writer_errors))
        except KeyboardInterrupt:
            self.stop.set()
            self.reason = "keyboard_interrupt"
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            self.reason = "error"
        finally:
            if streaming:
                try:
                    sensor.stop()
                except Exception as exc:
                    error = error or str(exc)
            if opened:
                try:
                    sensor.close()
                except Exception as exc:
                    error = error or str(exc)
            if ledger_thread.is_alive():
                messages.put(sentinel)
            ledger_thread.join(timeout=10)
            if ledger_thread.is_alive():
                error = error or "Ledger writer did not finish"
            # Release every recorder sensor/profile reference so SDK closes and indexes its bag.
            profiles.clear()
            selected = sensors = candidate = sensor = recorder = device = ctx = None
            gc.collect()
        for s in stats.values():
            span = ((s["last_ns"]-s["first_ns"])/1e9) if s["count"] > 1 else 0
            s["observed_hz"] = (s["count"]-1)/span if span > 0 else 0
        report = {"complete": error is None and all(self.counts.values()), "error": error,
                  "stop_reason": self.reason, "started_at": started_at,
                  "ended_at": datetime.now().astimezone().isoformat(), "streams": stats,
                  "preview": self.preview.report() if self.preview is not None else None,
                  "raw_bag_bytes": (self.folder/"raw_realsense.bag").stat().st_size if (self.folder/"raw_realsense.bag").exists() else 0}
        dump(self.folder / "capture_report.json", report)
        self.notify({"state": "finished", "folder": str(self.folder), "report": report})
        if error:
            raise RuntimeError(error)
        return self.folder


def gui(initial_label="sde_vio_demo", initial_seconds=60):
    import os
    import subprocess
    import tkinter as tk
    from tkinter import filedialog, messagebox
    from PIL import Image, ImageTk
    root = tk.Tk()
    root.title("T265 原始双目 + IMU 录制")
    root.geometry("1100x880")
    root.minsize(900, 750)
    root.configure(bg="#101723")
    events = queue.SimpleQueue()
    active = {"capture": None, "thread": None, "folder": None, "exporting": False, "closing": False}
    output = tk.StringVar(value=str(ROOT))
    duration = tk.StringVar(value=str(initial_seconds))
    label = tk.StringVar(value=initial_label)
    preview_enabled = tk.BooleanVar(value=True)
    preview = StereoPreview()
    status = tk.StringVar(value="就绪。点击开始后才录制。")
    counts = tk.StringVar(value="cam0 —    cam1 —    gyro —    accel —")
    font = ("Microsoft YaHei UI", 11)
    def text(value, **kwargs):
        return tk.Label(root, text=value, bg="#101723", fg="#dce7f6", font=font, **kwargs)
    text("T265  原始双目鱼眼 + IMU").pack(anchor="w", padx=24, pady=(20, 10))
    text("848×800 双目 30 Hz · gyro 200 Hz · accel 标称 62 Hz").pack(anchor="w", padx=24)
    text("保留原始鱼眼、独立 IMU 时间戳、内外参及主机接收时间。").pack(anchor="w", padx=24, pady=6)
    form = tk.Frame(root, bg="#101723")
    form.pack(fill="x", padx=24, pady=12)
    form.columnconfigure(1, weight=1)
    for row, (name, variable) in enumerate([("保存目录", output), ("采集标签", label), ("最大秒数（0=手动停止）", duration)]):
        tk.Label(form, text=name, font=font, bg="#101723", fg="#a9b9d0").grid(row=row, column=0, sticky="w", pady=5)
        tk.Entry(form, textvariable=variable, font=font).grid(row=row, column=1, sticky="ew", padx=10)
    def browse():
        path = filedialog.askdirectory(initialdir=output.get())
        if path:
            output.set(path)
    tk.Button(form, text="选择", command=browse).grid(row=0, column=2)
    text("剩余空间低于 4 GB 自动停止；原始 bag 请用停止按钮正常封包。", wraplength=1030).pack(anchor="w", padx=24, pady=6)
    tk.Label(root, textvariable=status, font=font, bg="#101723", fg="#6bdec7", wraplength=1030, justify="left").pack(anchor="w", padx=24, pady=10)
    tk.Label(root, textvariable=counts, font=("Consolas", 12), bg="#101723", fg="white").pack(anchor="w", padx=24, pady=8)
    def start():
        if active["exporting"]:
            messagebox.showinfo("正在导出", "请等待导出完成后再开始下一段录制。")
            return
        if active["thread"] and active["thread"].is_alive():
            return
        try:
            seconds = float(duration.get())
            if not math.isfinite(seconds) or seconds < 0:
                raise ValueError()
        except ValueError:
            messagebox.showerror("秒数错误", "请输入大于等于零的秒数。")
            return
        preview.reset()
        if preview_enabled.get():
            preview.enabled.set()
        else:
            preview.enabled.clear()
        capture = Capture(output.get(), label.get(), seconds, notify=events.put, preview=preview)
        active["capture"] = capture
        def work():
            try:
                capture.run()
            except Exception as exc:
                events.put({"state": "error", "message": str(exc)})
                traceback.print_exc()
        active["thread"] = threading.Thread(target=work, daemon=True)
        active["thread"].start()
        status.set("正在打开相机… 请先关闭其他占用 T265 的预览程序。")
    def stop():
        if active["capture"]:
            active["capture"].stop.set()
            status.set("正在停止并完成 bag 索引…")
    def export():
        if active["exporting"] or (active["thread"] and active["thread"].is_alive()):
            return
        if not active["folder"]:
            folder = filedialog.askdirectory(title="选择包含 raw_realsense.bag 的录制目录", initialdir=output.get())
            if not folder:
                return
            if not (Path(folder)/"raw_realsense.bag").exists():
                messagebox.showerror("目录错误", "此目录没有 raw_realsense.bag。")
                return
            active["folder"] = folder
        active["exporting"] = True
        status.set("正在离线导出 PNG / CSV / 标准 ROS1 bag…")
        def work():
            try:
                from t265_export import export_session
                report = export_session(active["folder"])
                events.put({"state": "exported", "report": report})
            except Exception as exc:
                events.put({"state": "error", "message": str(exc)})
                traceback.print_exc()
            finally:
                active["exporting"] = False
        threading.Thread(target=work, daemon=True).start()
    def open_folder():
        path = Path(active["folder"] or output.get())
        path.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(path))
        else:
            subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    buttons = tk.Frame(root, bg="#101723")
    buttons.pack(anchor="w", padx=24, pady=10)
    for title, command in [("开始录制", start), ("停止并保存", stop), ("导出最近一段", export), ("打开目录", open_folder)]:
        tk.Button(buttons, text=title, command=command, font=font, padx=10, pady=6).pack(side="left", padx=(0, 8))
    def toggle_preview():
        if preview_enabled.get():
            preview.enabled.set()
        else:
            preview.enabled.clear()
    tk.Checkbutton(buttons, text="左右目实时预览（约 10 fps）", variable=preview_enabled,
                   command=toggle_preview, font=font, bg="#101723", fg="#dce7f6",
                   selectcolor="#25364e", activebackground="#101723", activeforeground="white").pack(side="left", padx=8)
    preview_area = tk.Frame(root, bg="#101723")
    preview_area.pack(fill="both", expand=True, padx=24, pady=(4, 0))
    preview_area.rowconfigure(1, weight=1)
    canvases, image_items, hint_items = [], [], []
    photos = [None, None]
    render_state = {"key": None}
    for index, title in enumerate(["左目  ·  cam0 / fisheye 1", "右目  ·  cam1 / fisheye 2"]):
        preview_area.columnconfigure(index, weight=1, uniform="stereo")
        tk.Label(preview_area, text=title, font=font, bg="#1a2638", fg="#79b6ff").grid(
            row=0, column=index, sticky="ew", padx=4, pady=(0, 4))
        canvas = tk.Canvas(preview_area, bg="#080d15", width=400, height=290,
                           highlightthickness=0)
        canvas.grid(row=1, column=index, sticky="nsew", padx=4)
        canvases.append(canvas)
        image_items.append(canvas.create_image(0, 0, anchor="center"))
        hint_items.append(canvas.create_text(0, 0, text="开始录制后显示实时画面",
                                            fill="#8fa2bc", font=font))
    preview_status = tk.StringVar(value="预览只缩放显示；原始 848×800 图像与所有 IMU 样本照常保存。")
    tk.Label(root, textvariable=preview_status, font=("Microsoft YaHei UI", 10), bg="#101723",
             fg="#a9b9d0", anchor="w", wraplength=1030).pack(fill="x", padx=28, pady=(6, 12))

    def render_preview():
        snapshot = preview.snapshot() if preview_enabled.get() else None
        sizes = [(max(2, c.winfo_width()), max(2, c.winfo_height())) for c in canvases]
        key = (snapshot[0] if snapshot else None, tuple(sizes), preview_enabled.get())
        if key != render_state["key"]:
            render_state["key"] = key
            for index, canvas in enumerate(canvases):
                cw, ch = sizes[index]
                canvas.coords(image_items[index], cw/2, ch/2)
                canvas.coords(hint_items[index], cw/2, ch/2)
                if snapshot:
                    width, height, stride, pixels, _, _ = snapshot[index+1]
                    image = Image.frombytes("L", (width, height), pixels, "raw", "L", stride, 1)
                    image.thumbnail((cw, ch), Image.Resampling.BILINEAR)
                    photos[index] = ImageTk.PhotoImage(image, master=root)
                    canvas.itemconfigure(image_items[index], image=photos[index])
                    canvas.itemconfigure(hint_items[index], state="hidden")
                else:
                    canvas.itemconfigure(image_items[index], image="")
                    canvas.itemconfigure(hint_items[index], state="normal",
                                         text="开始录制后显示实时画面" if preview_enabled.get() else "预览已关闭（录制不受影响）")
        if preview.error:
            preview_status.set("预览不可用，原始录制继续："+preview.error)
        elif snapshot:
            age = time.monotonic()-snapshot[3]
            state = "实时" if age < 1 else "最近一帧 · 已停止/等待新帧"
            preview_status.set(f"{state}  |  约 10 fps  |  帧 {snapshot[1][4]} / {snapshot[2][4]}  |  "
                               f"双目 Δt = {abs(snapshot[1][5]-snapshot[2][5])/1e6:.3f} ms  |  仅预览缩放，原始数据不变")
        elif not preview_enabled.get():
            preview_status.set("预览已关闭，原始双目和 IMU 仍按原采样率录制。")
        else:
            preview_status.set("开始录制后显示左右目；保存的仍是原始 848×800 图像。")

    def close():
        if active["exporting"]:
            messagebox.showinfo("正在导出", "请等待离线导出完成后关闭。")
            return
        active["closing"] = True
        if active["capture"]:
            active["capture"].stop.set()
    def poll():
        while not events.empty():
            event = events.get()
            state = event["state"]
            if state == "recording":
                status.set(f"录制中 · {event['seconds']:.1f} s · 剩余 {event['free_gb']:.1f} GB")
                counts.set("   ".join(f"{k} {v}" for k, v in event["counts"].items()))
            elif state == "finished":
                active["folder"] = event["folder"]
                counts.set("   ".join(f"{k} {v['count']}" for k, v in event["report"]["streams"].items()))
                status.set("已保存："+event["folder"]+"\n可点击导出最近一段；录制时没有重采样 IMU。")
            elif state == "error":
                status.set("错误："+event["message"])
            elif state == "exported":
                status.set("导出完成：PNG、原始 IMU、插值后 IMU、标定和 vins_input.bag；详见 export_report.json。")
        if active["closing"] and not (active["thread"] and active["thread"].is_alive()):
            root.destroy()
            return
        try:
            render_preview()
        except Exception as exc:
            # A display error must never stop the recorder, event processing, or close handler.
            preview_status.set("预览显示异常，录制继续："+str(exc))
            traceback.print_exc()
        root.after(100, poll)
    root.protocol("WM_DELETE_WINDOW", close)
    root.after(100, poll)
    root.mainloop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float)
    parser.add_argument("--output", type=Path, default=ROOT)
    parser.add_argument("--label", default="sde_vio_demo")
    parser.add_argument("--gui", action="store_true", help="Open GUI with optional seconds/label defaults")
    args = parser.parse_args()
    if args.seconds is not None and not args.gui:
        cap = Capture(args.output, args.label, args.seconds)
        try:
            print(cap.run(), flush=True)
        except KeyboardInterrupt:
            cap.stop.set()
    else:
        sys.stderr = (RUNTIME / "recorder.log").open("a", encoding="utf-8", buffering=1)
        gui(initial_label=args.label, initial_seconds=args.seconds if args.seconds is not None else 60)
