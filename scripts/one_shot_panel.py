#!/usr/bin/env python3
"""Control a BS/UE pair configured for one-shot power control."""

from __future__ import annotations

import argparse
import math
import socket
import time
import tkinter as tk
from enum import IntEnum
from pathlib import Path
from tkinter import ttk

import yaml
import zmq

from sensing_runtime_protocol import (
    CTRL_HEADER,
    REQ_HEADER,
    REQUEST_PACKET_STRUCT,
    make_control_dealer,
    make_tcp_endpoint,
)
from udp_sender import build_payload


class State(IntEnum):
    IDLE = 0
    COLLECTING = 1
    SOLVING = 2
    READY = 3
    UPLOADING = 4
    ACKNOWLEDGED = 5
    VERIFIED = 6
    MEASURING = 7
    COLLECTION_FAILED = 8
    UPLOAD_FAILED = 9


STATE_LABELS = {
    State.IDLE: "等待收集 CSI",
    State.COLLECTING: "收集 CSI 中",
    State.SOLVING: "BS 正在求解",
    State.READY: "計畫已算好，可上傳",
    State.UPLOADING: "等待 UE ACK",
    State.ACKNOWLEDGED: "UE 已回覆 ACK，等待新計畫解碼確認",
    State.VERIFIED: "上傳成功，BS／UE 已套用",
    State.MEASURING: "功率計畫已鎖定",
    State.COLLECTION_FAILED: "CSI 收集或求解失敗，請查 BS 日誌",
    State.UPLOAD_FAILED: "UE ACK 或解碼確認逾時，可重試上傳",
}


class ControlClient:
    def __init__(self, host, port, final_field):
        self.socket = make_control_dealer(make_tcp_endpoint(host, port))
        self.socket.setsockopt(zmq.SNDHWM, 4)
        self.final_field = final_field
        self.partial = {}
        self.status = {}
        self.last_reply = -math.inf

    def request(self, action=0):
        packet = REQUEST_PACKET_STRUCT.pack(REQ_HEADER, b"OSPC", action)
        try:
            self.socket.send(packet, zmq.DONTWAIT)
            return True
        except zmq.Again:
            return False

    def receive(self, now):
        while self.socket.poll(0, zmq.POLLIN):
            packet = self.socket.recv()
            if len(packet) != REQUEST_PACKET_STRUCT.size:
                continue
            header, field, value = REQUEST_PACKET_STRUCT.unpack(packet)
            if header != CTRL_HEADER or not field.startswith(b"OS"):
                continue
            self.partial[field] = value
            if field == self.final_field:
                self.status = self.partial
                self.partial = {}
                self.last_reply = now

    def online(self, now):
        return now - self.last_reply < 2.0


class MeasurementPanel:
    def __init__(self, root, args, bs_config, ue_config):
        self.root = root
        self.args = args
        self.bs = ControlClient(args.bs_host, bs_config["network_output"]["control_port"], b"OSST")
        self.udp_destination = (args.bs_host, bs_config["network_output"]["udp_input_port"])
        self.udp = None
        self.sequence = 0
        self.next_send = 0.0
        self.send_until = 0.0
        self.finish_deadline = 0.0
        self.start_wait_until = 0.0
        self.next_poll = 0.0
        self.error = ""

        root.title("OpenISAC | 一次性功率控制")
        root.minsize(650, 320)
        root.columnconfigure(0, weight=1)
        content = ttk.Frame(root, padding=18)
        content.grid(sticky="nsew")
        content.columnconfigure(1, weight=1)
        self.link_label = tk.StringVar(value="連線中")
        self.plan_label = tk.StringVar()
        self.record_label = tk.StringVar(value="等待正式量測")
        ttk.Label(content, textvariable=self.link_label).grid(row=0, columnspan=3, sticky="w", pady=(0, 12))

        power = bs_config["power_control"]
        self.csi_target = int(power.get("csi_min_observations", 8))
        self.sensing_csi = power.get("optimizer_sensing_csi_source", "analytic") == "monostatic"
        self.csi_counts = (tk.StringVar(), tk.StringVar())
        self.progress = []
        for index, title in enumerate(("通訊 CSI", "感測 CSI"), start=1):
            ttk.Label(content, text=title).grid(row=index, column=0, sticky="w", pady=5)
            bar = ttk.Progressbar(content, maximum=self.csi_target)
            bar.grid(row=index, column=1, sticky="ew", padx=12)
            self.progress.append(bar)
            ttk.Label(content, textvariable=self.csi_counts[index - 1], width=20).grid(row=index, column=2, sticky="w")
        ttk.Label(content, textvariable=self.plan_label).grid(row=3, columnspan=3, sticky="w", pady=12)

        actions = ttk.Frame(content)
        actions.grid(row=4, columnspan=3, sticky="w")
        self.buttons = []
        for action, title in enumerate(("開始收集 CSI", "上傳控制計畫", "開始正式量測"), start=1):
            button = ttk.Button(actions, text=title, command=lambda value=action: self.command(value))
            button.pack(side="left", padx=(0, 8))
            button.state(["disabled"])
            self.buttons.append(button)
        ttk.Label(content, textvariable=self.record_label, wraplength=600).grid(
            row=5, columnspan=3, sticky="w", pady=(14, 6)
        )
        configs = [("BS", bs_config)]
        if ue_config is not None:
            configs.append(("UE", ue_config))
        for row, (name, config) in enumerate(configs, start=6):
            recorder = config.get("offline_recorder", {})
            if not recorder.get("enable", False):
                continue
            path = Path(recorder.get("output_dir", "capture")) / recorder.get("dataset_id", "openisac_capture")
            ttk.Label(content, text=f"{name} 輸出  {path}", wraplength=600).grid(
                row=row, columnspan=3, sticky="w"
            )

        root.protocol("WM_DELETE_WINDOW", self.close)
        self.tick()

    def command(self, action):
        # OSPC 3 starts the default 15 s window. Custom durations use negative ms.
        request = -max(1, round(self.args.duration * 1000)) if action == 3 and self.args.duration != 15 else action
        if not self.bs.request(request):
            self.error = "控制通道忙碌，請重試"
            return
        self.error = ""
        if action == 3:
            self.start_wait_until = time.monotonic() + 3.0

    def start_udp(self, now):
        self.start_wait_until = 0.0
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.send_until = now + self.args.duration
        self.finish_deadline = self.send_until + self.args.record_timeout
        self.next_send = now

    def stop_udp(self):
        if self.udp is not None:
            self.udp.close()
            self.udp = None
            self.bs.request(4)

    def update_udp(self, now):
        if self.udp is None:
            return
        if now >= self.send_until:
            self.stop_udp()
        elif now >= self.next_send:
            try:
                self.udp.sendto(build_payload(self.sequence, self.args.payload_bytes), self.udp_destination)
                self.sequence += 1
                self.next_send = now + self.args.interval
            except OSError as error:
                self.error = f"UDP 發送失敗  {error}"
                self.stop_udp()

    def update_recording(self, now, state, bs):
        if self.start_wait_until:
            if state == State.MEASURING:
                self.start_udp(now)
            elif now > self.start_wait_until:
                self.start_wait_until = 0.0
                self.error = "BS 未確認開始量測"
        self.update_udp(now)

        counts = []
        for label, value, limit in (
            ("BS 下行", bs.get(b"OSTX", -1), bs.get(b"OSMX", 0)),
            ("BS 感測", bs.get(b"OSSE", -1), bs.get(b"OSMX", 0)),
            ("UE 下行", bs.get(b"OSRX", -1), bs.get(b"OSUM", 0)),
        ):
            if value >= 0:
                counts.append((label, value, limit))
        progress = "  ·  ".join(
            f"{label} {value}/{limit}" if limit > 0 else f"{label} {value} 幀"
            for label, value, limit in counts
        )
        # 2 = stopped and writer drained, -2 = disabled. Missing status is not success.
        stopped = all(bs.get(key) in (2, -2) for key in (b"OSRC", b"OSUR"))
        empty = any(value == 0 for _, value, _ in counts)

        if -1 in (bs.get(b"OSRC"), bs.get(b"OSUR")):
            self.record_label.set(f"錄製失敗  {progress}")
        elif self.error:
            self.record_label.set(self.error)
        elif self.start_wait_until:
            self.record_label.set("等待 BS 開放 UDP")
        elif state != State.MEASURING:
            self.record_label.set("等待正式量測")
        elif self.udp is None and stopped:
            self.record_label.set(f"錄製失敗，有通道未錄到資料  {progress}" if empty else f"量測完成  {progress}")
        elif self.finish_deadline and now > self.finish_deadline:
            self.record_label.set(f"停錄逾時，未確認兩端完成  {progress}")
        elif self.udp is None:
            self.record_label.set(f"等待兩端停錄  {progress}")
        else:
            activity = ("發送量測封包" if not counts else
                        "錄製中" if 1 in (bs.get(b"OSRC"), bs.get(b"OSUR")) else "等待錄製")
            self.record_label.set(f"{activity}  {progress}")

    def tick(self):
        now = time.monotonic()
        if now >= self.next_poll:
            self.bs.request()
            self.next_poll = now + 0.25
        self.bs.receive(now)
        bs = self.bs.status
        bs_online = self.bs.online(now)
        self.link_label.set(
            f"BS {'已連線' if bs_online else '未回覆'}   ·   UE 狀態由 RF 上行回報"
        )
        state = State(bs[b"OSST"]) if b"OSST" in bs else None
        for index, field in enumerate((b"OSCM", b"OSSC")):
            count = bs.get(field, 0)
            self.progress[index]["value"] = min(count, self.csi_target)
            self.csi_counts[index].set(
                f"{count}/{self.csi_target}" if index == 0 or self.sensing_csi else "解析模型"
            )
        plan_id = ((bs.get(b"OSPH", 0) & 0xFFFFFFFF) << 32) | (bs.get(b"OSPL", 0) & 0xFFFFFFFF)
        collection_id = bs.get(b"OSID", 0)
        round_label = f"第 {collection_id} 輪   ·   " if collection_id else ""
        plan_label = f"   ·   計畫 {plan_id}" if plan_id else ""
        self.plan_label.set(round_label + STATE_LABELS.get(state, "等待 BS 狀態") + plan_label)
        self.update_recording(now, state, bs)
        if not bs_online and state == State.MEASURING:
            self.record_label.set("狀態連線中斷，等待 BS 回報")

        allowed = (
            state is not None and state != State.MEASURING and not self.start_wait_until,
            state in (State.READY, State.UPLOAD_FAILED),
            state == State.VERIFIED and not self.start_wait_until,
        )
        for button, enabled in zip(self.buttons, allowed):
            button.state(["!disabled" if enabled and bs_online else "disabled"])
        self.root.after(20, self.tick)

    def close(self):
        self.stop_udp()
        self.bs.socket.close()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bs-config", type=Path, required=True)
    parser.add_argument("--ue-config", type=Path, help="optional local copy for displaying the UE output path")
    parser.add_argument("--bs-host", default="127.0.0.1")
    parser.add_argument("--duration", type=float, default=15.0, help="measurement seconds")
    parser.add_argument("--interval", type=float, default=0.05, help="UDP seconds between packets")
    parser.add_argument("--payload-bytes", type=int, default=256)
    parser.add_argument("--record-timeout", type=float, default=30.0, help="extra seconds for recorder writes")
    args = parser.parse_args()
    for value in (args.duration, args.interval, args.record_timeout):
        if not math.isfinite(value) or value <= 0:
            parser.error("duration, interval and record-timeout must be finite and positive")
    if args.duration > 2147483.647:
        parser.error("duration exceeds the control protocol limit")
    if not 24 <= args.payload_bytes <= 65507:
        parser.error("payload-bytes must be in 24..65507")
    configs = []
    for path in (args.bs_config, args.ue_config):
        if path is None:
            configs.append(None)
            continue
        with path.open(encoding="utf-8-sig") as stream:
            config = yaml.safe_load(stream)
        if config.get("power_control", {}).get("mode") != "one_shot":
            parser.error(f"{path} requires power_control.mode: one_shot")
        configs.append(config)

    root = tk.Tk()
    MeasurementPanel(root, args, *configs)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
