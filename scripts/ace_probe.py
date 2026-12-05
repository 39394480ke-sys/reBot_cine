"""Run the Ace Pro 2 probe on the board after connecting to its Wi-Fi."""

from __future__ import annotations

import argparse
import bisect
import json
import logging
import math
import mmap
import os
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path


HOST, PORT = "192.168.42.1", 6666
RESOLUTIONS = ("RES_1920_1080P30", "RES_1280_720P30", "RES_1440_720P30")
FIELDS = {
    "record_resolution": ("recordResolution", "RECORD_RESOLUTION"),
    "fov_type": ("fovType", "FOV_TYPE"),
    "focal_length_value": ("focalLengthValue", "FOCAL_LENGTH_VALUE"),
}
MIB = 1024 * 1024
FILE_LIMIT = 256 * MIB
INDEX_LIMIT = 16 * MIB
TOTAL_LIMIT = 512 * MIB
REPORT_RESERVE = 2 * MIB
GAP_S = 1.0
RECONNECT_S = 3.0
FIRST_PACKET_S = 5.0
START_CODE = re.compile(rb"\x00\x00\x00?\x01")


class ProbeError(Exception):
    pass


class Stopped(ProbeError):
    pass


class Run:
    def __init__(self, folder, active_seconds):
        self.folder = folder
        self.started = time.monotonic()
        self.deadline = self.started + active_seconds
        self.cancelled = False
        self.remaining_bytes = TOTAL_LIMIT - REPORT_RESERVE
        self.restoration_needed = False
        self.lines = []
        self.clips = []

    def now(self):
        return time.monotonic() - self.started

    def cancel(self, _signum, _frame):
        self.cancelled = True

    def check(self):
        if self.cancelled:
            raise Stopped("收到停止信号")
        if time.monotonic() >= self.deadline:
            raise Stopped("到达探路时间上限")

    def say(self, message):
        print(message, flush=True)
        self.lines.append(message)

    def wait(self, seconds, clip=None, after=None):
        end = time.monotonic() + seconds
        while True:
            self.check()
            if clip is not None:
                clip.check()
                if after is not None and clip.count > after:
                    return True
            remaining = end - time.monotonic()
            if remaining <= 0:
                return after is None
            time.sleep(min(0.10, remaining))


class Clip:
    def __init__(self, run, name):
        self.run = run
        self.name = name
        self.raw_path = run.folder / (name + ".bin")
        self.index_path = run.folder / (name + ".jsonl")
        self.lock = threading.Lock()
        self.started = run.now()
        self.ended = None
        self.count = self.size = self.index_size = 0
        self.last_packet = None
        self.issue = None
        self.marks = []

    def mark(self, event, *, in_index=False, **details):
        with self.lock:
            mark = {"event": event, "t_s": self.run.now(), "offset": self.size, **details}
            if in_index:
                self.check()
                line = (json.dumps(mark, separators=(",", ":")) + "\n").encode()
                if self.index_size + len(line) > INDEX_LIMIT or len(line) > self.run.remaining_bytes:
                    self.issue = "达到索引或整轮存盘上限，已停止收包"
                    raise ProbeError(self.issue)
                self.run.remaining_bytes -= len(line)
                try:
                    self.index.write(line)
                except OSError as exc:
                    self.issue = f"写入 {self.name} 索引失败（{exc}）"
                    raise ProbeError(self.issue) from exc
                self.index_size += len(line)
            self.marks.append(mark)
        return mark

    def check(self):
        if self.issue:
            raise ProbeError(self.issue)

    def save(self, data, timestamp):
        arrived = self.run.now()
        with self.lock:
            if self.ended is not None or self.issue:
                return
            row = {
                "packet": self.count + 1, "t_s": arrived, "camera_timestamp": timestamp,
                "offset": self.size, "length": len(data), "head_hex": data[:12].hex(),
            }
            line = (json.dumps(row, separators=(",", ":")) + "\n").encode()
            used = len(data) + len(line)
            if (self.size + len(data) > FILE_LIMIT
                    or self.index_size + len(line) > INDEX_LIMIT
                    or used > self.run.remaining_bytes):
                self.issue = "达到文件或整轮存盘上限，已停止收包"
                return
            self.run.remaining_bytes -= used
            try:
                self.raw.write(data)
                self.index.write(line)
            except OSError as exc:
                self.issue = f"写入 {self.name} 失败（{exc}）"
                return
            self.count += 1
            self.size += len(data)
            self.index_size += len(line)
            self.last_packet = arrived

    @contextmanager
    def record(self):
        with self.raw_path.open("wb") as self.raw, self.index_path.open("wb") as self.index:
            try:
                yield self
            finally:
                with self.lock:
                    self.ended = self.run.now()


class Camera:
    def __init__(self, run):
        # 只有板上探路才加载相机库。这里用到 0.1.24 的几个内部接口。
        from insta360.rtmp import Client
        from lib_one_proto import photography_options_pb2

        if version("insta360") != "0.1.24" or version("lib-one-proto") != "0.1.4":
            raise ProbeError("相机库版本不符，请按 ace_probe.md 安装指定版本")

        class AceClient(Client):
            def ensure_camera_connected(self):
                with socket.create_connection((HOST, PORT), timeout=2):
                    pass

            def sync_local_time_to_camera(self, **_):
                # open() 的默认时间同步会写相机。-1 是从未发出的序号，
                # 让父类跳过等待。下面用一条真正的只读命令确认协议通了。
                return -1

            def _on_should_reconnect(self):
                # 由主线程决定何时重连和重开流，避免与恢复设置抢同一个连接。
                pass

        self.run = run
        self.client = AceClient(HOST, port=PORT, enable_hwaccel=False)
        self.clip = None
        self.resolution = None
        self.maybe_streaming = False
        self.info = None
        self.settings_fields = photography_options_pb2.PhotographyOptions.DESCRIPTOR.fields_by_name
        self.option_types = photography_options_pb2.PhotographyOptionType

        @self.client.on_video_stream(wait=True)
        async def video(data, timestamp, **_):
            clip = self.clip
            if clip is not None:
                clip.save(data, timestamp)

    def open(self):
        self.run.say(f"[连接] 检查 {HOST}:{PORT}，用 TCP 跳过 /osc/info")
        if not self.client.open():
            raise ProbeError("TCP 会话未打开，请检查热点、路由和手机 App 占用")
        self.run.say("[连接] TCP 已打开，等相机回复只读命令")
        code = self.client.PHONE_COMMAND_GET_OPTIONS
        # 只请求探路需要的三项，也避免把序列号写进要回传的文件。
        message = {"optionTypes": ["CAMERA_TYPE", "FIRMWAREREVISION", "BATTERY_STATUS"]}
        self.info = self.response(self.client._send_message_sync(message, code, wait_for_seconds=3), code)
        self.run.say("[通过] 相机协议已返回 GET_OPTIONS")
        return self.info

    @staticmethod
    def response(reply, code):
        if not isinstance(reply, dict) or reply.get("response_code") != 200 or reply.get("message_code") != code:
            raise ProbeError(f"相机回复无法确认（命令 {code}，回读 {reply!r}）")
        return reply

    def read_settings(self):
        return self.response(
            self.client.get_normal_video_options(wait_for_seconds=3),
            self.client.PHONE_COMMAND_GET_PHOTOGRAPHY_OPTIONS,
        )

    def list_enums(self):
        result = {}
        for key in ("fov_type", "record_resolution"):
            enum = self.settings_fields[key].enum_type
            result[enum.name] = {v.name: v.number for v in enum.values}
            print(f"[库枚举] {enum.name}", flush=True)
            values = [f"{v.name}={v.number}" for v in enum.values]
            for start in range(0, len(values), 5):
                print("  " + "  ".join(values[start:start + 5]), flush=True)
        focal_field = self.option_types.Value("FOCAL_LENGTH_VALUE")
        result["FOCAL_LENGTH_VALUE"] = focal_field
        print(f"[库枚举] FOCAL_LENGTH_VALUE={focal_field}，"
              "焦距值是浮点数，库里没有焦距档位表", flush=True)
        return result

    def describe(self):
        value = self.info.get("value") or {}
        model = value.get("cameraType", "相机未返回")
        firmware = value.get("firmwareRevision", "相机未返回")
        battery = value.get("batteryStatus")
        return f"型号 {model}  固件 {firmware}  电量 {battery or '相机未返回'}"

    def write_and_read(self, values):
        code = self.client.PHONE_COMMAND_SET_PHOTOGRAPHY_OPTIONS
        try:
            reply = self.response(self.client.set_normal_video_options(**values, wait_for_seconds=3), code)
        except Exception:
            if self.client.is_connected:
                try:
                    self.run.say(f"[写入未确认后的回读] {json.dumps(self.read_settings(), ensure_ascii=False)}")
                except Exception as exc:
                    self.run.say(f"[回读失败] {exc}")
            raise
        readback = self.read_settings()
        self.run.say(f"[回读] {json.dumps(readback, ensure_ascii=False)}")
        expected = {FIELDS[key][1] for key in values}
        if not expected.issubset(reply.get("successTypes", ())):
            raise ProbeError(f"相机没有明确确认写入全部字段（{reply!r}）")
        return readback

    def send_stream(self, name, message):
        # 公共预览方法写死分辨率，且把序号从待处理表中消失当成成功。
        code = getattr(self.client, f"PHONE_COMMAND_{name}_LIVE_STREAM")
        return self.response(self.client._send_message_sync(message, code, wait_for_seconds=3), code)

    def stop_preview(self):
        if self.maybe_streaming:
            self.send_stream("STOP", {})
            self.maybe_streaming = False

    def disconnect(self):
        self.client.close()
        self.maybe_streaming = False

    def stop_and_disconnect(self):
        try:
            if self.maybe_streaming:
                self.stop_preview()
                self.run.say("[收尾] 相机确认停预览")
        finally:
            self.disconnect()
            self.run.say("[收尾] 已断开相机会话")

    def start_preview(self, clip):
        resolutions = (self.resolution,) if self.resolution else RESOLUTIONS
        requests = (
            ("ace-studio", {"audioSampleRate": 48000, "enableGyro": False, "resolution1": "RES_424_240P15"}),
            ("minimal", {}),
        )
        attempts = [(resolution, name, fields) for resolution in resolutions for name, fields in requests]
        for index, (resolution, name, fields) in enumerate(attempts):
            self.run.check()
            clip.check()
            before = clip.count
            start = clip.mark("start_preview", resolution=resolution, request=name)
            self.run.say(f"[预览] 请求 {resolution}（{name}），等待首包")
            self.maybe_streaming = True
            try:
                self.send_stream("START", {"enableVideo": True, "resolution": resolution, **fields})
                if not self.run.wait(FIRST_PACKET_S, clip, after=before):
                    raise ProbeError("相机确认开流，但没收到视频包")
            except Stopped:
                raise
            except Exception as exc:
                self.run.say(f"[未通过] {resolution}（{name}）{exc}")
                clip.check()
                if index == len(attempts) - 1:
                    raise ProbeError("预览未收到可确认的开流回复和视频包") from exc
                try:
                    self.stop_preview()
                except Exception:
                    self.run.say("[预览] 未确认停流，断开后再试下一组请求")
                    self.disconnect()
                    self.run.check()
                    self.open()
            else:
                clip.mark("start_preview_passed", in_index=True, resolution=resolution,
                          request=name, start_offset=start["offset"])
                self.resolution = resolution
                self.run.say(f"[通过] {resolution}（{name}）已收到视频包，解码结果见离线检查")
                return


@contextmanager
def capture(run, camera, name):
    clip = Clip(run, name)
    with clip.record():
        run.clips.append(clip)
        camera.clip = clip
        try:
            yield clip
        finally:
            camera.clip = None


def preview(run, camera, seconds, long_run):
    with capture(run, camera, "preview") as clip:
        camera.start_preview(clip)
        end = time.monotonic() + seconds
        clip.mark("observation_start")
        if long_run:
            run.say("[长跑] 先跑一会，再用第二个终端手动断一次相机 Wi-Fi 并连回。保持 Mac 网线连接")
        retry_at = run.now()
        while (remaining := end - time.monotonic()) > 0:
            run.wait(min(remaining, 0.25), clip)
            now = run.now()
            if not long_run or now < retry_at or now - clip.last_packet < RECONNECT_S:
                continue
            clip.mark("reconnect_attempt")
            run.say(f"[长跑] {now:.1f} s 没有新包，尝试重连并开流")
            try:
                camera.stop_and_disconnect()
            except Exception as exc:
                run.say(f"[长跑] 未确认停流（{exc}）")
            try:
                run.check()
                camera.open()
                camera.start_preview(clip)
            except Stopped:
                raise
            except Exception as exc:
                run.say(f"[长跑] 还没恢复（{exc}）")
                retry_at = run.now() + 2
            else:
                clip.mark("reconnect_received_packet")
                run.say(f"[长跑] {run.now():.1f} s 重新收到视频包")
        clip.mark("observation_end")
        camera.stop_preview()


def check_settings(reply, expected):
    actual = reply.get("value") or {}
    if any(actual.get(FIELDS[key][0]) != value for key, value in expected.items()):
        raise ProbeError(f"回读和预期不一致（预期 {expected!r}，实际 {actual!r}）")


def write_recovery(run, reply, original, info):
    path = run.folder / "restore.json"
    with path.open("x", encoding="utf-8") as file:
        json.dump({
            "camera": info.get("value", {}).get("cameraType"),
            "mode": "FUNCTION_MODE_NORMAL_VIDEO",
            "original": original,
            "original_reply": reply,
            "manual_restore": "在相机上选普通录像，按 original 恢复录像分辨率、视角和焦距，再运行默认只读档核对。",
        }, file, ensure_ascii=False, indent=2, allow_nan=False)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())
    # 掉电时除了内容，还要尽量保住恢复文件的目录项。
    fd = os.open(run.folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    run.say(f"[恢复记录] {path}")


def restore(run, camera, original):
    # 停流确认不了也要尝试恢复原设置。必要时只重连一次。
    try:
        camera.stop_preview()
    except Exception as exc:
        run.say(f"[恢复] 未确认停流（{exc}），先重建会话")
        camera.disconnect()
    if not camera.client.is_connected:
        camera.disconnect()
        camera.open()
    check_settings(camera.write_and_read(original), original)
    run.restoration_needed = False
    run.say("[通过] 已写回并确认原分辨率、视角和焦距")


def try_fov(run, camera, targets, reply):
    value = reply.get("value") or {}
    original = {key: value.get(field) for key, (field, _) in FIELDS.items()}
    for key in ("record_resolution", "fov_type"):
        if original[key] not in camera.settings_fields[key].enum_type.values_by_name:
            raise ProbeError(f"原值缺失或无法恢复（{key}），本轮停在只读")
    focal = original["focal_length_value"]
    if type(focal) not in (int, float) or not math.isfinite(focal):
        raise ProbeError("相机没有返回可恢复的原焦距，本轮停在只读")
    for target in targets:
        if target["fov_type"] not in camera.settings_fields["fov_type"].enum_type.values_by_name:
            raise ProbeError(f"视角档名不在库里（{target['fov_type']}），本轮停在只读")
        if all(original[key] == setting for key, setting in target.items()):
            raise ProbeError("指定档已经是原设置，请点名一个不同的档。本轮停在只读")

    write_recovery(run, reply, original, camera.info)
    run.check()
    run.say("[写入前验证] 原样写回原设置，必须收到确认并读回原值")
    run.restoration_needed = True
    restore(run, camera, original)

    failed = False
    for number, target in enumerate(targets, 1):
        for live in (True, False):
            run.check()
            mode = "开着预览改" if live else "停预览后改"
            name = f"fov_{number:02d}_{'live' if live else 'stopped'}"
            run.say(f"[试档] {name}  {mode}  {target}")
            try:
                with capture(run, camera, name) as clip:
                    if live:
                        camera.start_preview(clip)
                        run.wait(2, clip)
                    run.check()
                    run.restoration_needed = True
                    clip.mark("write_requested", target=target)
                    try:
                        readback = camera.write_and_read(target)
                        clip.mark("write_readback", reply=readback)
                        check_settings(readback, {"record_resolution": original["record_resolution"], **target})
                    except Exception as exc:
                        failed = True
                        clip.mark("write_result", confirmed=False, error=str(exc))
                        run.say(f"[试档未通过] {name} 写入未确认（{exc}）")
                    else:
                        clip.mark("write_result", confirmed=True)
                    run.check()
                    if live:
                        run.wait(4, clip)
                        restart = run.now() - clip.last_packet >= RECONNECT_S
                        clip.mark("restart_decision", needed=restart)
                        if restart:
                            run.say("[试档] 开着改后没恢复出包，尝试停流再开一次")
                            clip.mark("restart_requested")
                            try:
                                camera.stop_preview()
                            except Exception as exc:
                                run.say(f"[试档] 未确认停流（{exc}），尝试重新连接")
                                camera.disconnect()
                                run.check()
                                camera.open()
                            camera.start_preview(clip)
                            run.wait(4, clip)
                    else:
                        if not camera.client.is_connected:
                            camera.disconnect()
                            run.check()
                            camera.open()
                        camera.start_preview(clip)
                        run.wait(4, clip)
                    clip.mark("sample_end")
            except Stopped:
                raise
            except Exception as exc:
                failed = True
                run.say(f"[试档未通过] {name}（{exc}）")
            finally:
                if run.restoration_needed:
                    restore(run, camera, original)
                elif camera.maybe_streaming:
                    camera.stop_preview()
    if failed:
        raise ProbeError("有试档步骤未通过，原设置已确认恢复")


def packet_stats(clip, rows):
    times = [row["t_s"] for row in rows]
    duration = clip.ended - clip.started
    gaps = [(b - a, a, b) for a, b in zip(times, times[1:])]
    outages = sorted((gap for gap in gaps if gap[0] >= GAP_S), reverse=True)
    trailing = clip.ended - times[-1] if times else duration
    return {
        "packets": len(rows), "bytes": clip.size, "capture_s": duration,
        "average_mbps": clip.size * 8 / (duration * 1_000_000) if duration else None,
        "max_packet_gap_s": max((gap[0] for gap in gaps), default=None),
        "outage_count_ge_1s": len(outages),
        "longest_outages": [
            {"seconds": length, "from_t_s": start, "to_t_s": end}
            for length, start, end in outages[:12]
        ],
        "wait_first_packet_s": times[0] - clip.started if times else None,
        "no_packet_at_end_s": trailing,
        "still_no_packet_at_observation_end_s": next(
            (mark["t_s"] - max(
                (t for t in times if t <= mark["t_s"]), default=clip.started
            ) for mark in clip.marks if mark["event"] == "observation_end"), None
        ),
    }


def nal_headers(path):
    """Scan Annex B across packet boundaries. Parameter sets identify the codec."""
    if not path.stat().st_size:
        return {"codec": None, "reason": "无视频字节"}
    h264, hevc = {}, {}
    h264_names = {5: "IDR", 7: "SPS", 8: "PPS"}
    hevc_names = {19: "IDR", 20: "IDR", 21: "CRA", 32: "VPS", 33: "SPS", 34: "PPS"}
    with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for match in START_CODE.finditer(data):
            pos = match.end()
            if pos + 1 >= len(data) or data[pos] & 0x80:
                continue
            # AVC SPS/PPS/IDR must have a nonzero reference indicator.
            if data[pos] & 0x60:
                name = h264_names.get(data[pos] & 31)
                if name:
                    note_nal(h264, name, match.start())
            # Accept single-layer HEVC headers with a nonzero temporal_id_plus1.
            if not (data[pos] & 1 or data[pos + 1] & 0xF8) and data[pos + 1] & 7:
                name = hevc_names.get((data[pos] >> 1) & 63)
                if name:
                    note_nal(hevc, name, match.start())
    avc_sets = {"SPS", "PPS"} <= h264.keys()
    hevc_sets = {"VPS", "SPS", "PPS"} <= hevc.keys()
    if avc_sets != hevc_sets:
        return {"codec": "h264" if avc_sets else "hevc", "nal": h264 if avc_sets else hevc}
    return {"codec": None, "reason": "缺少明确的 Annex B 参数集，或编码有歧义",
            "h264_candidates": h264, "hevc_candidates": hevc}


def note_nal(groups, name, offset):
    entry = groups.setdefault(name, {"count": 0, "offsets": []})
    entry["count"] += 1
    if len(entry["offsets"]) < 12:
        entry["offsets"].append(offset)


def decoded_stats(path, codec, rows, marks, deadline):
    if not codec:
        return {"decode": "编码未知，保留原始数据", "frames": None}
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        return {"decode": "找不到 ffprobe，请按 ace_probe.md 安装或把原始数据带回", "frames": None}
    available = deadline - time.monotonic()
    if available <= 0:
        return {"decode": "离线检查时间已用完，保留原始数据", "frames": None}
    command = [
        ffprobe, "-v", "error", "-threads", "1", "-err_detect", "explode",
        "-f", codec, "-select_streams", "v:0", "-show_frames",
        "-show_entries", "frame=key_frame,width,height,pkt_pos,pkt_size", "-of", "json", str(path),
    ]
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=min(25, available), check=False)
        frames = json.loads(result.stdout).get("frames", [])
    except (subprocess.TimeoutExpired, OSError, ValueError) as exc:
        return {"decode": f"离线解码失败（{type(exc).__name__}）", "frames": None}

    offsets = [row["offset"] for row in rows]
    mapped, key_times, sizes = [], [], set()
    keys = 0
    for number, frame in enumerate(frames, 1):
        if "width" in frame and "height" in frame:
            sizes.add((frame["width"], frame["height"]))
        keys += frame.get("key_frame") == 1
        try:
            start = int(frame["pkt_pos"])
            end = start + max(1, int(frame.get("pkt_size", 1))) - 1
        except (KeyError, ValueError, TypeError):
            continue
        i = bisect.bisect_right(offsets, end) - 1
        if not 0 <= start <= end or i < 0 or end >= rows[i]["offset"] + rows[i]["length"]:
            continue
        row = rows[i]
        packet = bisect.bisect_right(offsets, start)
        point = {"frame": number, "offset": start, "packet": packet,
                 "last_packet": row["packet"], "t_s": row["t_s"]}
        mapped.append(point)
        if frame.get("key_frame") == 1:
            key_times.append(row["t_s"])
    # Decoder order can differ from packet order (e.g. B frames).
    mapped.sort(key=lambda point: (point["t_s"], point["offset"]))
    key_times.sort()
    elapsed = mapped[-1]["t_s"] - mapped[0]["t_s"] if len(mapped) >= 2 else 0
    first = next((point for point in mapped if point["frame"] == 1), None)
    first_after = []
    for mark in marks:
        if mark["event"] in {"write_requested", "write_readback", "start_preview",
                             "restart_requested", "reconnect_attempt"}:
            point = next(
                (p for p in mapped if p["offset"] >= mark["offset"] and p["t_s"] >= mark["t_s"]), None
            )
            first_after.append({
                "event": mark["event"], "t_s": mark["t_s"], "first_frame": point,
                "seconds_to_frame": point["t_s"] - mark["t_s"] if point else None,
            })
    key_gaps = [b - a for a, b in zip(key_times, key_times[1:])]
    return {
        "decode": "已解码" if frames and result.returncode == 0 else (
            "部分解码" if frames else f"无可解码帧（ffprobe 退出码 {result.returncode}）"
        ),
        "frames": len(frames), "frames_mapped_to_packets": len(mapped),
        "sizes": sorted(sizes), "observed_fps": (len(mapped) - 1) / elapsed if elapsed > 0 else None,
        "first_frame": first, "first_frame_number": 1 if frames else None,
        "decoded_keyframes": keys, "keyframe_gaps_s": key_gaps[:24],
        "max_keyframe_gap_s": max(key_gaps, default=None),
        "first_after": first_after,
    }


def save_report(path, data):
    encoded = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    if len(encoded) > 128 * 1024:
        raise ProbeError(f"{path.name} 超出报告大小上限")
    path.write_bytes(encoded)


def analyze(clip, deadline):
    with clip.index_path.open(encoding="utf-8") as file:
        rows = [row for row in map(json.loads, file) if "packet" in row]
    stats = packet_stats(clip, rows)
    headers = nal_headers(clip.raw_path)
    decoded = decoded_stats(clip.raw_path, headers["codec"], rows, clip.marks, deadline)
    save_report(clip.run.folder / (clip.name + ".json"), {
        **stats, **headers, **decoded, "events": clip.marks, "capture_issue": clip.issue,
    })

    def metric(value, unit):
        return f"{value:.3f} {unit}" if value is not None else "未知"

    resolution = ", ".join(f"{w}×{h}" for w, h in decoded.get("sizes", ())) or "未知"
    frames = decoded["frames"] if decoded["frames"] is not None else "未知"
    lines = [
        f"{clip.name}  {stats['packets']} 包 / {frames} 解码帧，"
        f"{headers['codec'] or '编码未知'} {resolution}，"
        f"{metric(decoded.get('observed_fps'), '帧/s')}，"
        f"{metric(stats['average_mbps'], 'Mb/s')}（采集期均值）",
        f"  最大包间隔 {metric(stats['max_packet_gap_s'], 's')}，"
        f"至少 1 s 的断流 {stats['outage_count_ge_1s']} 次，"
        f"实测最大关键帧间隔 {metric(decoded.get('max_keyframe_gap_s'), 's')}",
    ]
    tail = stats["still_no_packet_at_observation_end_s"]
    if tail is not None and tail >= GAP_S:
        lines.append(f"  观察结束时仍断流，已无新包 {tail:.3f} s")
    if decoded.get("first_frame"):
        frame = decoded["first_frame"]
        lines.append(f"  首个解码帧在第 {frame['packet']} 包、字节 {frame['offset']}，"
                     f"该帧最后一包到达 t={frame['t_s']:.3f} s")
    else:
        lines.append(f"  首帧位置未知（{headers.get('reason', decoded['decode'])}）")
    post_write_frame = not any(mark["event"] == "write_requested" for mark in clip.marks)
    for entry in decoded.get("first_after", ()):
        if entry["event"] in {"write_requested", "restart_requested"}:
            label = "写入请求后" if entry["event"] == "write_requested" else "请求重开后"
            lines.append(f"  {label}首个解码帧 {metric(entry['seconds_to_frame'], 's')}")
            post_write_frame = entry["first_frame"] is not None
    for mark in clip.marks:
        if mark["event"] == "write_result":
            lines.append("  指定档回读一致" if mark["confirmed"] else "  指定档写入未确认")
        if mark["event"] == "restart_decision":
            lines.append("  出包中断，尝试重开预览" if mark["needed"] else "  无需重开预览")
    if clip.issue:
        lines.append(f"  采集提前停止（{clip.issue}）")
    return lines, bool(decoded["frames"] and post_write_frame and not clip.issue)


def fov_arg(value):
    name, sep, focal = value.partition(":")
    if not re.fullmatch(r"FOV_[A-Z0-9_]+", name):
        raise argparse.ArgumentTypeError("请填库里的 FOV_ 档名，可选加 :焦距值")
    target = {"fov_type": name}
    if sep:
        try:
            focal = float(focal)
        except ValueError:
            raise argparse.ArgumentTypeError("焦距须为正数") from None
        if not math.isfinite(focal) or focal <= 0:
            raise argparse.ArgumentTypeError("焦距须为正数")
        target["focal_length_value"] = focal
    return target


def parse_args():
    parser = argparse.ArgumentParser(
        description="在 RDK X5 上探测 Ace Pro 2。默认只读（最安全），不改设置、不启动预览。",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="低风险。启停预览并存盘，录像设置保持原样")
    mode.add_argument("--try-fov", action="append", metavar="档名[:焦距值]", type=fov_arg,
                      help="会写相机设置，风险最高。每次只试点名的档，再恢复原值。可重复，最多 4 档")
    mode.add_argument("--self-check", action="store_true", help="离线自检，不加载相机库、不连相机")
    duration = parser.add_mutually_exclusive_group()
    duration.add_argument("--seconds", type=int, metavar="N", help="预览观察秒数，默认 20，范围 1–120")
    duration.add_argument("--minutes", type=int, metavar="N",
                          help="预览长跑 1–10 分钟，提示断开相机 Wi-Fi 再连回")
    args = parser.parse_args()
    if not args.preview and (args.seconds is not None or args.minutes is not None):
        parser.error("--seconds 和 --minutes 只能和 --preview 一起用")
    if args.seconds is not None and not 1 <= args.seconds <= 120:
        parser.error("--seconds 需要 1–120")
    if args.minutes is not None and not 1 <= args.minutes <= 10:
        parser.error("--minutes 需要 1–10")
    if args.try_fov and len(args.try_fov) > 4:
        parser.error("--try-fov 一轮最多 4 档")
    return args


def self_check():
    class FakeCamera:
        clip = None

    with tempfile.TemporaryDirectory(prefix="ace-probe-check-") as folder:
        run = Run(Path(folder), 10)
        fake = FakeCamera()
        # H.264 SPS/PPS/IDR。第一个起始码横跨两包。
        packets = (b"\x00\x00", b"\x01\x67a\x00\x00\x00\x01\x68b",
                   b"\x00\x00\x01\x65c")
        with capture(run, fake, "avc") as clip:
            for timestamp, data in enumerate(packets, 10):
                fake.clip.save(data, timestamp)
        assert clip.raw_path.read_bytes() == b"".join(packets)
        rows = [json.loads(line) for line in clip.index_path.read_text().splitlines()]
        assert [row["offset"] for row in rows] == [0, 2, 11]
        assert [row["camera_timestamp"] for row in rows] == [10, 11, 12]
        assert [row["length"] for row in rows] == list(map(len, packets))
        assert [row["head_hex"] for row in rows] == [data.hex() for data in packets]
        assert all(a["t_s"] <= b["t_s"] for a, b in zip(rows, rows[1:]))
        assert packet_stats(clip, rows)["packets"] == 3
        print("[通过] 3 包原样存盘，索引含时间、长度、偏移和包头")

        avc = nal_headers(clip.raw_path)
        assert avc["codec"] == "h264" and avc["nal"]["IDR"]["offsets"] == [11]
        sample = Path(folder) / "hevc.bin"
        sample.write_bytes(b"\x00\x00\x01\x40\x01v\x00\x00\x01\x42\x01s"
                           b"\x00\x00\x01\x44\x01p\x00\x00\x01\x26\x01i")
        assert nal_headers(sample)["codec"] == "hevc"
        sample.write_bytes(b"\x00\x00\x01\x06")
        assert nal_headers(sample)["codec"] is None
        print("[通过] 跨包的 H.264、H.265 参数集和未知编码均按 NAL 类型判别")

        run.remaining_bytes = 1
        try:
            with capture(run, fake, "limited") as limited:
                fake.clip.save(packets[0], 10)
                limited.check()
        except ProbeError:
            assert limited.issue and limited.size == 0
        else:
            raise AssertionError("达到存盘上限时应该报告失败")
        assert fake.clip is None and limited.raw.closed and limited.index.closed
        print("[通过] 到达存盘上限时完整关闭码流和索引，解除收包回调")
    assert not Path(folder).exists()
    print("[完成] 自检通过，临时目录已清理")


def main(args):
    seconds = args.minutes * 60 if args.minutes else args.seconds or 20
    targets = args.try_fov or []
    active_seconds = 45 + (seconds if args.preview else 65 * len(targets))
    # 软件时限先进入收尾。硬时限防第三方库的非 daemon 线程卡住退出。
    # 正常退出前不取消硬时限，否则卡在线程 join 时失去最后一道时限。
    signal.alarm(active_seconds + 100)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    base = Path(__file__).resolve().parents[1] / "data" / "pi" / "ace_probe"
    folder = base / stamp
    folder.mkdir(parents=True)
    run = Run(folder, active_seconds)
    signal.signal(signal.SIGINT, run.cancel)
    signal.signal(signal.SIGTERM, run.cancel)
    mode = "试写视角" if targets else "开预览" if args.preview else "只读"
    run.say(f"[开始] {mode}  输出 {folder}  整轮硬上限 {active_seconds + 100} s")
    camera = None
    camera_label = None
    outcome = "通过"
    status = 0
    try:
        camera = Camera(run)
        run.check()
        info = camera.open()
        camera_label = camera.describe()
        run.say(f"[相机] {camera_label}")
        enums = camera.list_enums()
        run.check()
        readout = {"camera_info": info, "library_enums": enums}
        try:
            settings = camera.read_settings()
            readout["video_settings"] = settings
            run.say(f"[原始视频设置] {json.dumps(settings, ensure_ascii=False)}")
            if not settings.get("value"):
                raise ProbeError("相机未返回录像设置")
        except Exception as exc:
            readout["video_settings_error"] = str(exc)
            run.say(f"[读取设置未通过] {exc}")
            if not args.preview:
                raise
        finally:
            save_report(folder / "readout.json", readout)
        if targets:
            try_fov(run, camera, targets, settings)
        if args.preview:
            preview(run, camera, seconds, bool(args.minutes))
    except Stopped as exc:
        outcome, status = str(exc), 130 if run.cancelled else 1
        run.say(f"[停止] {outcome}")
    except Exception as exc:
        outcome, status = str(exc), 1
        run.say(f"[失败] {type(exc).__name__}（{outcome}）")
    finally:
        if camera is not None:
            try:
                camera.stop_and_disconnect()
            except Exception as exc:
                run.say(f"[收尾未确认] {exc}")
                if status == 0:
                    outcome, status = "相机未确认收尾", 1
        if run.restoration_needed:
            run.say(f"!!! 未确认恢复原设置。停止继续试档，按 {folder / 'restore.json'} 手动核对 !!!")

    summary = []
    analysis_deadline = time.monotonic() + 55
    for clip in run.clips:
        try:
            lines, decoded = analyze(clip, analysis_deadline)
        except Exception as exc:
            lines, decoded = [f"{clip.name}  离线检查失败（{exc}），原始数据保留"], False
        summary.extend(lines)
        if not decoded and status == 0:
            outcome, status = "有片段尚未证明能解码", 1
    if run.cancelled and status == 0:
        outcome, status = "收到停止信号", 130
    result = [
        "", "--- 可贴回的结果 ---", f"{mode}  {outcome}",
        camera_label or "相机资料未确认", f"输出目录  {folder}", *summary,
    ]
    if run.restoration_needed:
        result.append("!!! 原设置未确认恢复，先查看 restore.json !!!")
    elif targets and (folder / "restore.json").exists():
        result.append("原录像设置已回读确认")
    for line in result:
        run.say(line)
    try:
        (folder / "summary.txt").write_text("\n".join(run.lines)[-128 * 1024:] + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"[存盘失败] summary.txt（{exc}）", flush=True)
        return status or 1
    return status


if __name__ == "__main__":
    options = parse_args()
    if options.self_check:
        self_check()
    else:
        logging.basicConfig(level=logging.ERROR)
        raise SystemExit(main(options))
