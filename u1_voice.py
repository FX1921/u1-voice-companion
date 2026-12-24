#!/usr/bin/env python3
"""U1 Voice Companion: local-first spoken status for Snapmaker U1.

Polls a Moonraker/Klipper endpoint on the local network, turns printer
state changes into short announcements (Chinese first, English optional),
and optionally hands each announcement to a user-configured local TTS
command. Read-only: this tool never sends G-code or changes printer state.

Mock mode replays a built-in sequence so the behaviour can be verified
without a printer:  python3 u1_voice.py --mock
"""
from __future__ import annotations

import argparse
import json
import math
import shlex
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

MILESTONES = (25, 50, 75, 90)
RUNOUT_HINTS = ("runout", "filament", "断料", "缺料", "耗材用完")


def _safe_float(value, default=None):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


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
    if not isinstance(payload, dict) or "error" in payload:
        raise ValueError(f"moonraker error response: {str(payload)[:120]}")
    status = (payload.get("result") or {}).get("status")
    if not isinstance(status, dict):
        raise ValueError("moonraker response missing result.status")
    stats = status.get("print_stats") or {}
    display = status.get("display_status") or {}
    bed = status.get("heater_bed") or {}
    tools = []
    for name in ("extruder", "extruder1", "extruder2", "extruder3"):
        obj = status.get(name) or {}
        temp = _safe_float(obj.get("temperature"))
        if temp is not None:
            tools.append(temp)
    progress = _safe_float(display.get("progress"), 0.0)
    return Snapshot(
        state=str(stats.get("state") or "standby").strip().lower(),
        progress=min(1.0, max(0.0, progress)),
        filename=str(stats.get("filename") or ""),
        message=str(stats.get("message") or ""),
        bed_temp=_safe_float(bed.get("temperature")),
        bed_target=_safe_float(bed.get("target")),
        tool_temps=tools,
    )


TEXT = {
    "zh": {
        "start": "开始打印{name}。", "resume": "已恢复打印。",
        "joined": "正在打印{name}，当前进度百分之{pct}。",
        "paused": "打印已暂停，请检查耗材和喷头。",
        "error": "打印出错，已停止，请到打印机前查看。",
        "complete": "{name}打印完成，可以取件了。",
        "complete_hot": "{name}打印完成，热床还有{temp:.0f}度，小心烫手，稍等再取件。",
        "cancelled": "打印已取消。",
        "milestone": "打印进度百分之{m}，继续加油。",
        "message": "打印机提示：{msg}",
        "runout": "耗材可能用完了，请检查料盘：{msg}",
        "temp_warn": "警告：{head}号喷头温度{temp:.0f}度，超过{limit:.0f}度，请留意。",
        "lost": "暂时连不上打印机，继续重试。",
        "back": "已重新连上打印机。",
        "job": "当前任务",
    },
    "en": {
        "start": "Print started: {name}.", "resume": "Print resumed.",
        "joined": "Print in progress: {name}, {pct} percent done.",
        "paused": "Print paused. Please check filament and nozzles.",
        "error": "Print error. It has stopped; please check the printer.",
        "complete": "{name} finished. You can remove the part.",
        "complete_hot": "{name} finished, but the bed is still {temp:.0f} degrees. Careful, let it cool before removing.",
        "cancelled": "Print cancelled.",
        "milestone": "Print progress {m} percent.",
        "message": "Printer message: {msg}",
        "runout": "Filament may have run out. Please check the spool: {msg}",
        "temp_warn": "Warning: toolhead {head} is at {temp:.0f} degrees, above the {limit:.0f} degree limit.",
        "lost": "Lost connection to the printer, retrying.",
        "back": "Reconnected to the printer.",
        "job": "current job",
    },
}


class Announcer:
    """Stateful event detector with de-duplication."""

    def __init__(self, lang: str = "zh", temp_limit: float = 300.0,
                 bed_hot: float = 60.0) -> None:
        self.t = TEXT.get(lang, TEXT["zh"])
        self.temp_limit = temp_limit
        self.bed_hot = bed_hot
        self.prev: Snapshot | None = None
        self.said_milestones: set[int] = set()
        self.warned_heads: set[int] = set()

    def _new_job(self, prev: Snapshot | None, snap: Snapshot) -> bool:
        if snap.state != "printing":
            return False
        if prev is None or prev.state not in ("printing", "paused"):
            return True
        if snap.filename and prev.filename and snap.filename != prev.filename:
            return True
        # same file restarted: progress fell back near zero
        return prev.state == "printing" and snap.progress + 0.2 < prev.progress

    def feed(self, snap: Snapshot) -> list[str]:
        out: list[str] = []
        prev = self.prev
        name = snap.filename or self.t["job"]
        joined_mid_job = prev is None and snap.state == "printing" and snap.progress >= 0.05
        if self._new_job(prev, snap):
            self.said_milestones = set()
            self.warned_heads = set()
            if prev is not None and prev.state == "paused" and not (
                    snap.filename and prev.filename and snap.filename != prev.filename):
                out.append(self.t["resume"])
            elif joined_mid_job:
                pct = int(snap.progress * 100)
                out.append(self.t["joined"].format(name=name, pct=pct))
                self.said_milestones = {m for m in MILESTONES if pct >= m}
            else:
                out.append(self.t["start"].format(name=name))
        elif prev is None or snap.state != prev.state:
            if snap.state == "printing" and prev is not None and prev.state == "paused":
                out.append(self.t["resume"])
            else:
                out += self._state_change(snap, name)
        if snap.state == "printing":
            pct = int(snap.progress * 100)
            for m in MILESTONES:
                if pct >= m and m not in self.said_milestones:
                    self.said_milestones.add(m)
                    out.append(self.t["milestone"].format(m=m))
        for i, temp in enumerate(snap.tool_temps):
            if temp > self.temp_limit and i not in self.warned_heads:
                self.warned_heads.add(i)
                out.append(self.t["temp_warn"].format(
                    head=i, temp=temp, limit=self.temp_limit))
            elif temp <= self.temp_limit - 10:
                self.warned_heads.discard(i)
        if snap.message and (prev is None or snap.message != prev.message):
            key = "runout" if any(h in snap.message.lower() for h in RUNOUT_HINTS) else "message"
            out.append(self.t[key].format(msg=snap.message))
        self.prev = snap
        return out

    def _state_change(self, snap: Snapshot, name: str) -> list[str]:
        if snap.state == "paused":
            return [self.t["paused"]]
        if snap.state == "error":
            return [self.t["error"]]
        if snap.state == "complete":
            if snap.bed_temp is not None and snap.bed_temp > self.bed_hot:
                return [self.t["complete_hot"].format(name=name, temp=snap.bed_temp)]
            return [self.t["complete"].format(name=name)]
        if snap.state == "cancelled":
            return [self.t["cancelled"]]
        return []


class ConnectionTracker:
    """Announce connection loss/restore once per episode."""

    def __init__(self, lang: str = "zh") -> None:
        self.t = TEXT.get(lang, TEXT["zh"])
        self.down = False

    def failed(self) -> list[str]:
        if self.down:
            return []
        self.down = True
        return [self.t["lost"]]

    def ok(self) -> list[str]:
        if not self.down:
            return []
        self.down = False
        return [self.t["back"]]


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
    Snapshot(state="printing", progress=0.92, filename="crystal-cat.3mf"),
    Snapshot(state="complete", progress=1.0, filename="crystal-cat.3mf",
             bed_temp=45.0),
]


def speak(text: str, tts_cmd: str | None, timeout: float = 30.0) -> bool:
    print(f"[播报] {text}", flush=True)
    if not tts_cmd:
        return True
    try:
        result = subprocess.run(shlex.split(tts_cmd) + [text],
                                check=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        print(f"[TTS失败] {exc}", file=sys.stderr, flush=True)
        return False
    if result.returncode != 0:
        print(f"[TTS失败] exit {result.returncode}", file=sys.stderr, flush=True)
        return False
    return True


def load_config(path: str | None) -> dict:
    if not path:
        return {}
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("config must be a JSON object")
    return data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", help="Moonraker host[:port] on your LAN, e.g. 192.168.1.50:7125")
    ap.add_argument("--mock", action="store_true", help="replay built-in sequence, no printer needed")
    ap.add_argument("--interval", type=float, default=None, help="poll seconds (default 10)")
    ap.add_argument("--tts-cmd", help="local TTS command; announcement text is appended as one argument")
    ap.add_argument("--lang", choices=("zh", "en"), default=None, help="announcement language")
    ap.add_argument("--temp-limit", type=float, default=None,
                    help="per-toolhead temperature warning limit in C (default 300)")
    ap.add_argument("--config", help="JSON config file; CLI flags override it")
    ap.add_argument("--log", help="append announcements to this log file")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
    except (OSError, ValueError) as exc:
        ap.error(f"bad --config: {exc}")
    host = args.host or cfg.get("host")
    interval = args.interval if args.interval is not None else cfg.get("interval", 10.0)
    tts_cmd = args.tts_cmd or cfg.get("tts_cmd")
    lang = args.lang or cfg.get("lang", "zh")
    temp_limit = args.temp_limit if args.temp_limit is not None else cfg.get("temp_limit", 300.0)
    log_path = args.log or cfg.get("log")
    if not (isinstance(interval, (int, float)) and math.isfinite(interval) and interval >= 1):
        ap.error("--interval must be a finite number >= 1")
    if lang not in TEXT:
        ap.error("--lang must be zh or en")
    if host and ("://" in str(host) or "/" in str(host) or " " in str(host)):
        ap.error("--host must be host[:port] without scheme or path")

    def emit(lines: list[str]) -> list[str]:
        """Speak lines; return the ones TTS failed on, for one retry."""
        failed = []
        for line in lines:
            if log_path:
                with open(log_path, "a", encoding="utf-8") as fh:
                    fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
            if not speak(line, tts_cmd):
                failed.append(line)
        return failed

    announcer = Announcer(lang=lang, temp_limit=float(temp_limit))
    if args.mock:
        for snap in MOCK_SEQUENCE:
            emit(announcer.feed(snap))
        return 0
    if not host:
        ap.error("give --host or --mock")
    tracker = ConnectionTracker(lang=lang)
    pending: list[str] = []
    while True:
        try:
            snap = fetch(str(host))
        except Exception as exc:  # network or bad payload: keep watching
            print(f"[等待] {exc}", file=sys.stderr, flush=True)
            pending = emit(pending + tracker.failed())
        else:
            pending = emit(pending + tracker.ok() + announcer.feed(snap))
        time.sleep(interval)


if __name__ == "__main__":
    raise SystemExit(main())
