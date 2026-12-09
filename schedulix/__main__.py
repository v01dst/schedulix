"""CLI: schedulix add|list|remove|next|run|history"""

import argparse
import json
import os
import sys
from pathlib import Path

from .engine import Scheduler, make_schedule, next_due
from .store import History, Job, JobStore, StoreError

DEFAULT_STORE = os.environ.get("SCHEDULIX_STORE", str(Path.home() / ".schedulix.json"))
DEFAULT_DB = os.environ.get("SCHEDULIX_DB", str(Path.home() / ".schedulix.db"))


def _schedule_from_args(args):
    return make_schedule(cron=args.cron, every_minutes=args.every,
                         daily=args.daily, once_at=args.once)


def _cmd_add(args):
    cmd = list(args.cmd)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        print("error: nothing to run (usage: schedulix add NAME --schedule -- CMD...)", file=sys.stderr)
        return 2
    command = cmd if len(cmd) > 1 else cmd[0]
    env = {}
    for item in args.env or []:
        key, sep, value = item.partition("=")
        if not sep:
            return _err(f"--env expects KEY=VALUE, got {item!r}")
        env[key] = value
    try:
        job = Job(name=args.name, command=command, schedule=_schedule_from_args(args),
                  env=env, timeout=args.timeout)
        JobStore(args.store).add(job)
    except (StoreError, ValueError, OSError) as exc:
        return _err(str(exc))
    print(f"added job {args.name!r} ({job.schedule.get('type')})")
    return 0


def _err(message):
    print(f"error: {message}", file=sys.stderr)
    return 2


def _cmd_list(args):
    store = JobStore(args.store)
    jobs = store.all()
    if args.json:
        print(json.dumps([j.to_dict() for j in jobs], indent=2))
        return 0
    if not jobs:
        print("no jobs scheduled")
        return 0
    for job in jobs:
        due = next_due(job)
        sched = job.schedule
        if sched["type"] == "cron":
            label = f"cron {sched['expr']}"
        elif sched["type"] == "every":
            label = f"every {sched['minutes']:g}m"
        else:
            label = f"once {sched['at']}"
        print(f"{job.name}  [{label}]  enabled={job.enabled}  "
              f"next={due.isoformat(timespec='seconds') if due else '-'}  "
              f"last_run={job.last_run_at or '-'}")
    return 0


def _cmd_remove(args):
    try:
        JobStore(args.store).remove(args.name)
    except (StoreError, OSError) as exc:
        return _err(str(exc))
    print(f"removed job {args.name!r}")
    return 0


def _cmd_toggle(args):
    try:
        job = JobStore(args.store).set_enabled(args.name, args.command == "enable")
    except (StoreError, OSError) as exc:
        return _err(str(exc))
    print(f"job {args.name!r} {'enabled' if job.enabled else 'disabled'}")
    return 0


def _cmd_next(args):
    try:
        job = JobStore(args.store).get(args.name)
        due = next_due(job)
    except (StoreError, ValueError, OSError) as exc:
        return _err(str(exc))
    print(due.isoformat(timespec="seconds") if due else "never (already ran)")
    return 0


def _cmd_run(args):
    store = JobStore(args.store)
    history = History(args.db)
    scheduler = Scheduler(store, history, on_event=lambda m: print(m, flush=True))
    try:
        if args.once:
            records = scheduler.tick()
            print(f"tick complete: {len(records)} job(s) ran")
            return 0
        scheduler.run_forever(interval=args.interval)
    except KeyboardInterrupt:
        print("scheduler stopped", file=sys.stderr)
        return 130
    finally:
        history.close()
    return 0


def _cmd_history(args):
    history = History(args.db)
    try:
        if args.json:
            print(json.dumps(history.recent(args.job, args.limit), indent=2, default=str))
            return 0
        rows = history.recent(args.job, args.limit)
        if not rows:
            print("no runs recorded")
            return 0
        for r in reversed(rows):
            print(f"{r['started_at']}  {r['job']:<16} {r['status']:<8} exit={r['exit_code']}")
    finally:
        history.close()
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="schedulix", description=__doc__)

    def store_db(sp):
        sp.add_argument("--store", default=DEFAULT_STORE)
        sp.add_argument("--db", default=DEFAULT_DB)

    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("add", help="add a scheduled job")
    s.add_argument("name")
    grp = s.add_mutually_exclusive_group(required=True)
    grp.add_argument("--cron", help="5-field cron expression")
    grp.add_argument("--every", type=float, help="run every N minutes")
    grp.add_argument("--daily", help="run daily at HH:MM")
    grp.add_argument("--once", help="run once at ISO datetime e.g. 2026-12-10T09:00:00")
    s.add_argument("--env", action="append", default=[], help="KEY=VALUE (repeatable)")
    s.add_argument("--timeout", type=int, default=600)
    s.add_argument("cmd", nargs="*", help="command to run (after --)")
    store_db(s)
    s.set_defaults(func=_cmd_add)

    s = sub.add_parser("list", help="list jobs with next due times")
    s.add_argument("--json", action="store_true")
    store_db(s)
    s.set_defaults(func=_cmd_list)

    s = sub.add_parser("remove", help="remove a job")
    s.add_argument("name")
    store_db(s)
    s.set_defaults(func=_cmd_remove)

    for verb in ("enable", "disable"):
        s = sub.add_parser(verb, help=f"{verb} a job")
        s.add_argument("name")
        store_db(s)
        s.set_defaults(func=_cmd_toggle)

    s = sub.add_parser("next", help="print a job's next due time")
    s.add_argument("name")
    store_db(s)
    s.set_defaults(func=_cmd_next)

    s = sub.add_parser("run", help="run the scheduler daemon (or one tick with --once)")
    s.add_argument("--interval", type=float, default=30.0, help="tick interval seconds")
    s.add_argument("--once", action="store_true", help="single tick, then exit")
    store_db(s)
    s.set_defaults(func=_cmd_run)

    s = sub.add_parser("history", help="show recorded runs")
    s.add_argument("--job", default=None)
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--json", action="store_true")
    sp_db = s.add_argument("--db", default=DEFAULT_DB)
    s.set_defaults(func=_cmd_history)
    return p


def main(argv=None):
    raw = list(sys.argv[1:] if argv is None else argv)
    # Split "add NAME [flags] -- COMMAND..." manually: argparse's REMAINDER
    # would swallow optionals appearing after the NAME positional.
    tail = []
    if raw[:1] == ["add"] and "--" in raw:
        idx = raw.index("--")
        tail = raw[idx + 1:]
        raw = raw[:idx]
    args = build_parser().parse_args(raw)
    if getattr(args, "command", None) == "add":
        args.cmd = tail + list(args.cmd or [])
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
