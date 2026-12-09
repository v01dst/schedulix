"""Scheduler engine: decide what is due, run it, record it. Tick-based."""

import os
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from .cron import parse_cron, next_run
from .store import Job


@dataclass
class RunRecord:
    job: str
    status: str            # success | failed
    started_at: datetime
    finished_at: datetime
    exit_code: object = None
    output_tail: str = ""

    def to_dict(self):
        return {"job": self.job, "status": self.status,
                "started_at": self.started_at.isoformat(timespec="seconds"),
                "finished_at": self.finished_at.isoformat(timespec="seconds"),
                "exit_code": self.exit_code, "output_tail": self.output_tail}


def _dt(text):
    return datetime.fromisoformat(text) if text else None


def next_due(job, after=None):
    """The next datetime at/after which `job` should run, or None if never."""
    schedule = job.schedule or {}
    kind = schedule.get("type")
    last = _dt(job.last_run_at)
    created = _dt(job.created_at) or datetime.now()
    if kind == "every":
        base = last or created
        return base + timedelta(minutes=float(schedule["minutes"]))
    if kind == "once":
        if last is not None:
            return None
        return datetime.fromisoformat(schedule["at"])
    if kind == "cron":
        expr = schedule["expr"]
        reference = last or created
        # strictly-after semantics in next_run: step back a minute so a job
        # created exactly at a boundary still fires at that boundary.
        return next_run(expr, reference - timedelta(microseconds=1)) \
            if last is None else next_run(expr, reference)
    raise ValueError(f"unknown schedule type {kind!r} for job {job.name!r}")


def make_schedule(cron=None, every_minutes=None, daily=None, once_at=None):
    """Build (and validate) a schedule dict from CLI-style arguments."""
    chosen = [cron is not None, every_minutes is not None, daily is not None, once_at is not None]
    if sum(chosen) != 1:
        raise ValueError("exactly one of --cron, --every, --daily or --once is required")
    if cron is not None:
        parse_cron(cron)  # validate
        return {"type": "cron", "expr": cron}
    if every_minutes is not None:
        minutes = float(every_minutes)
        if minutes <= 0:
            raise ValueError("--every must be a positive number of minutes")
        return {"type": "every", "minutes": minutes}
    if daily is not None:
        parts = str(daily).split(":")
        if len(parts) != 2:
            raise ValueError(f"--daily expects HH:MM, got {daily!r}")
        hour, minute = int(parts[0]), int(parts[1])
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(f"--daily time out of range: {daily!r}")
        return {"type": "cron", "expr": f"{minute} {hour} * * *"}
    when = datetime.fromisoformat(str(once_at))
    return {"type": "once", "at": when.isoformat(timespec="seconds")}


def _default_runner(job):
    env = dict(os.environ)
    env.update(job.env)
    try:
        if isinstance(job.command, str):
            proc = subprocess.run(job.command, shell=True, env=env, capture_output=True,
                                  text=True, errors="replace", timeout=job.timeout)
        else:
            proc = subprocess.run(job.command, env=env, capture_output=True,
                                  text=True, errors="replace", timeout=job.timeout)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        output = exc.output or ""
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        return None, output + f"\n[timed out after {job.timeout}s]"
    except OSError as exc:
        return None, f"could not start: {exc}"


class Scheduler:
    """Tick-based scheduler. Jobs run sequentially within a tick, so a job
    never overlaps itself; missed occurrences run once (catch-up), not in bursts.
    """

    def __init__(self, store, history, runner=None, on_event=None):
        self.store = store
        self.history = history
        self.runner = runner or _default_runner
        self.on_event = on_event

    def _emit(self, message):
        if self.on_event:
            self.on_event(message)

    def due_jobs(self, now):
        due = []
        for job in self.store.all():
            if not job.enabled:
                continue
            due_at = next_due(job)
            if due_at is not None and due_at <= now:
                due.append(job)
        return due

    def tick(self, now=None):
        now = now or datetime.now()
        records = []
        for job in self.due_jobs(now):
            started = now
            self._emit(f"running {job.name}")
            exit_code, output = self.runner(job)
            finished = datetime.now() if self.runner is _default_runner else now
            status = "success" if exit_code == 0 else "failed"
            record = RunRecord(job.name, status, started, finished, exit_code,
                               (output or "")[-2000:])
            self.history.record(job.name, started, finished, status, exit_code, output)
            self.store.touch_run(job.name, started)
            self._emit(f"{job.name}: {status} (exit {exit_code})")
            records.append(record)
        return records

    def run_forever(self, interval=30.0, max_ticks=None):
        ticks = 0
        while True:
            self.tick()
            ticks += 1
            if max_ticks is not None and ticks >= max_ticks:
                return ticks
            time.sleep(interval)
