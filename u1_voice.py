#!/usr/bin/env python3
"""U1 Voice Companion: local-first spoken status for Snapmaker U1.

Polls a Moonraker/Klipper endpoint on the local network, turns printer
state changes into short Chinese announcements, and optionally hands each
announcement to a user-configured local TTS command. No cloud, no account,
read-only: this tool never sends G-code or changes printer state.

Mock mode replays a built-in sequence so the behaviour can be verified
without a printer:  python3 u1_voice.py --mock
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field

MILESTONES = (25, 50, 75, 90)


@dataclass
class Snapshot:
    state: str = "standby"          # standby/printing/paused/error/complete/cancelled
    progress: float = 0.0           # 0..1
    filename: str = ""
    message: str = ""
    bed_temp: float | None = None
    bed_target: float | None = None
    tool_temps: list[float] = field(default_factory=list)


def parse_moonraker(payload: dict) -> Snapshot:
    status = payload.get("result", {}).get("status", {})
    stats = status.get("print_stats", {})
    display = status.get("display_status", {})
    bed = status.get("heater_bed", {})
    tools = []
    for name in ("extruder", "extruder1", "extruder2", "extruder3"):
        if name in status and status[name].get("temperature") is not None:
            tools.append(float(status[name]["temperature"]))
    return Snapshot(
        state=str(stats.get("state", "standby")),
        progress=float(display.get("progress", 0.0) or 0.0),
        filename=str(stats.get("filename", "")),
        message=str(stats.get("message", "")),
        bed_temp=bed.get("temperature"),
        bed_target=bed.get("target"),
        tool_temps=tools,
    )


class Announcer:
    """Stateful event detector with de-duplication."""

    def __init__(self) -> None:
        self.prev: Snapshot | None = None
        self.said_milestones: set[int] = set()

    def feed(self, snap: Snapshot) -> list[str]:
        out: list[str] = []
        prev = self.prev
        if prev is None or snap.state != prev.state:
            out += self._state_change(prev, snap)
            if snap.state == "printing" and (prev is None or prev.state != "paused"):
                self.said_milestones = set()
        if snap.state == "printing":
            pct = int(snap.progress * 100)
            for m in MILESTONES:
                if pct >= m and m not in self.said_milestones:
                    self.said_milestones.add(m)
                    out.append(f"打印进度百分之{m}，继续加油。")
        if snap.message and (prev is None or snap.message != prev.message):
            out.append(f"打印机提示：{snap.message}")
        self.prev = snap
        return out

    @staticmethod
    def _state_change(prev: Snapshot | None, snap: Snapshot) -> list[str]:
        name = snap.filename or "当前任务"
        if snap.state == "printing":
            if prev is not None and prev.state == "paused":
                return ["已恢复打印。"]
            return [f"开始打印{name}。"]
        if snap.state == "paused":
            return ["打印已暂停，请检查耗材和喷头。"]
        if snap.state == "error":
            return ["打印出错，已停止，请到打印机前查看。"]
        if snap.state == "complete":
            return [f"{name}打印完成，可以取件了。"]
        if snap.state == "cancelled":
            return ["打印已取消。"]
        return []


def fetch(host: str, timeout: float = 5.0) -> Snapshot:
    query = ("print_stats&display_status&heater_bed"
             "&extruder&extruder1&extruder2&extruder3")
    url = f"http://{host}/printer/objects/query?{query}"
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return parse_moonraker(json.load(resp))


MOCK_SEQUENCE = [
    Snapshot(state="standby"),
    Snapshot(state="printing", progress=0.02, filename="crystal-cat.3mf"),
    Snapshot(state="printing", progress=0.26, filename="crystal-cat.3mf"),
    Snapshot(state="paused", progress=0.26, filename="crystal-cat.3mf",
             message="Filament runout on toolhead 2"),
    Snapshot(state="printing", progress=0.51, filename="crystal-cat.3mf"),
    Snapshot(state="printing", progress=0.76, filename="crystal-cat.3mf"),
    Snapshot(state="complete", progress=1.0, filename="crystal-cat.3mf"),
]


def speak(text: str, tts_cmd: str | None) -> None:
    print(f"[播报] {text}", flush=True)
    if tts_cmd:
        subprocess.run(tts_cmd.split() + [text], check=False)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", help="Moonraker host[:port] on your LAN, e.g. 192.168.1.50:7125")
    ap.add_argument("--mock", action="store_true", help="replay built-in sequence, no printer needed")
    ap.add_argument("--interval", type=float, default=10.0, help="poll seconds (default 10)")
    ap.add_argument("--tts-cmd", help="local TTS command; announcement text is appended as one argument")
    args = ap.parse_args(argv)

    announcer = Announcer()
    if args.mock:
        for snap in MOCK_SEQUENCE:
            for line in announcer.feed(snap):
                speak(line, args.tts_cmd)
        return 0
    if not args.host:
        ap.error("give --host or --mock")
    while True:
        try:
            for line in announcer.feed(fetch(args.host)):
                speak(line, args.tts_cmd)
        except Exception as exc:  # keep watching; a dropped poll is not a print failure
            print(f"[等待] 暂时连不上打印机：{exc}", file=sys.stderr, flush=True)
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
