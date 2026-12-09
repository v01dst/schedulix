"""Job store (JSON file) and run history (SQLite)."""

import json
import sqlite3
import tempfile
import os
from datetime import datetime
from pathlib import Path

__all__ = ["Job", "JobStore", "History", "StoreError"]


class StoreError(ValueError):
    pass


def _now_iso(now=None):
    return (now or datetime.now()).isoformat(timespec="seconds")


def _parse_iso(text):
    return datetime.fromisoformat(text) if text else None


class Job:
    def __init__(self, name, command, schedule, enabled=True, env=None,
                 timeout=600, created_at=None, last_run_at=None):
        self.name = name
        self.command = command                    # str (shell) or list[str]
        self.schedule = schedule                  # dict, see engine.next_due
        self.enabled = enabled
        self.env = dict(env or {})
        self.timeout = timeout
        self.created_at = created_at or _now_iso()
        self.last_run_at = last_run_at

    def to_dict(self):
        return {"name": self.name, "command": self.command, "schedule": self.schedule,
                "enabled": self.enabled, "env": self.env, "timeout": self.timeout,
                "created_at": self.created_at, "last_run_at": self.last_run_at}

    @classmethod
    def from_dict(cls, data):
        return cls(name=data["name"], command=data["command"], schedule=data["schedule"],
                   enabled=data.get("enabled", True), env=data.get("env"),
                   timeout=data.get("timeout", 600), created_at=data.get("created_at"),
                   last_run_at=data.get("last_run_at"))

    def __repr__(self):
        return f"Job({self.name!r}, {self.schedule!r})"


class JobStore:
    """Jobs persisted as one JSON document; writes are atomic (tmp + rename)."""

    def __init__(self, path):
        self.path = Path(path)
        self._jobs = {}
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8") or "{}")
            for raw in data.get("jobs", []):
                job = Job.from_dict(raw)
                self._jobs[job.name] = job

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"jobs": [self._jobs[k].to_dict() for k in sorted(self._jobs)]}
        fd, tmp_name = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def add(self, job):
        if job.name in self._jobs:
            raise StoreError(f"job {job.name!r} already exists")
        self._jobs[job.name] = job
        self.save()
        return job

    def remove(self, name):
        if name not in self._jobs:
            raise StoreError(f"no such job {name!r}")
        job = self._jobs.pop(name)
        self.save()
        return job

    def get(self, name):
        try:
            return self._jobs[name]
        except KeyError:
            raise StoreError(f"no such job {name!r}") from None

    def all(self):
        return [self._jobs[k] for k in sorted(self._jobs)]

    def set_enabled(self, name, enabled):
        job = self.get(name)
        job.enabled = bool(enabled)
        self.save()
        return job

    def touch_run(self, name, when):
        job = self.get(name)
        job.last_run_at = _now_iso(when)
        self.save()
        return job

    def __len__(self):
        return len(self._jobs)


class History:
    """Run records in SQLite: one row per execution."""

    def __init__(self, path=":memory:"):
        self.path = str(path)
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS runs (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   job TEXT NOT NULL,
                   started_at TEXT NOT NULL,
                   finished_at TEXT,
                   status TEXT NOT NULL,
                   exit_code INTEGER,
                   output_tail TEXT NOT NULL DEFAULT ''
               )""")
        self.conn.commit()

    def close(self):
        self.conn.close()

    def record(self, job_name, started_at, finished_at, status, exit_code, output_tail=""):
        self.conn.execute(
            "INSERT INTO runs (job, started_at, finished_at, status, exit_code, output_tail) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (job_name, _now_iso(started_at), _now_iso(finished_at) if finished_at else None,
             status, exit_code, (output_tail or "")[-2000:]))
        self.conn.commit()

    def recent(self, job=None, limit=20):
        if job:
            rows = self.conn.execute(
                "SELECT * FROM runs WHERE job = ? ORDER BY id DESC LIMIT ?",
                (job, limit)).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def stats(self, job=None):
        sql = ("SELECT job, COUNT(*) AS runs, "
               "SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS successes, "
               "SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failures, "
               "MAX(started_at) AS last_run FROM runs")
        params = []
        if job:
            sql += " WHERE job = ?"
            params.append(job)
        sql += " GROUP BY job ORDER BY job"
        return [dict(r) for r in self.conn.execute(sql, params)]
