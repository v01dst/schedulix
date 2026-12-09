# Schedulix

Cron-style job scheduling in pure Python (stdlib only): a hand-written cron
parser, a tick-based engine, JSON job store and SQLite run history.

```bash
schedulix add report   --daily 09:00 -- python report.py
schedulix add poll     --every 30    -- python poll.py
schedulix add backup   --cron "0 3 * * 0" -- backup.sh
schedulix add deploy   --once 2026-12-10T09:00:00 -- deploy.py
schedulix add nightly  --cron "0 2 * * *" --env MODE=full -- python etl.py

schedulix list
schedulix next report
schedulix run                 # daemon: tick every 30s (Ctrl+C stops)
schedulix run --once          # single tick
schedulix history --job report --limit 20
schedulix remove report
```

Schedules:

- `--cron` — full 5-field cron (lists, ranges, steps, `JAN`/`MON` names;
  when both day-of-month and day-of-week are restricted, either matching
  fires, like Vixie cron).
- `--every N` — every N minutes from creation/last run.
- `--daily HH:MM` — shorthand for a daily cron time.
- `--once ISO` — one-shot at a local datetime; runs once even if the
  scheduler was down at the time (catch-up), never in bursts.

Missed occurrences run **once** at the next tick, not once per miss. Jobs run
sequentially inside a tick, so a job never overlaps itself. Every execution is
recorded in SQLite (`~/.schedulix.db`) and job state in `~/.schedulix.json`
(override with `--store`/`--db` or `SCHEDULIX_STORE`/`SCHEDULIX_DB`).

```python
from schedulix import JobStore, History, Scheduler, next_run

next_run("0 9 * * 1-5", after)      # -> next matching naive datetime
scheduler = Scheduler(JobStore("jobs.json"), History("hist.db"))
records = scheduler.tick()          # run everything due right now
scheduler.run_forever(interval=30)  # daemon loop
```

Datetimes are naive local time. Exit codes: `0` ok, `2` usage/spec errors.

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

MIT — see `LICENSE`.
