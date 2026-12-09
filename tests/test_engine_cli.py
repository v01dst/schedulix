import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path

from schedulix import History, Job, JobStore, Scheduler, make_schedule, next_due
from schedulix import __main__ as cli


class FakeRunner:
    def __init__(self, exit_code=0):
        self.calls = []
        self.exit_code = exit_code

    def __call__(self, job):
        self.calls.append(job.name)
        return self.exit_code, f"ran {job.name}"


class TestEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.store = JobStore(self.dir / "jobs.json")
        self.history = History(self.dir / "hist.db")
        self.runner = FakeRunner()
        self.scheduler = Scheduler(self.store, self.history, runner=self.runner)

    def tearDown(self):
        self.history.close()
        self.tmp.cleanup()

    def add(self, name, schedule, created):
        job = Job(name, ["true"], schedule, created_at=created.isoformat(timespec="seconds"))
        return self.store.add(job)

    def test_every_schedule_due_window(self):
        self.add("poll", {"type": "every", "minutes": 30}, datetime(2026, 1, 1, 10, 0))
        self.assertEqual(self.scheduler.tick(datetime(2026, 1, 1, 10, 29)), [])
        records = self.scheduler.tick(datetime(2026, 1, 1, 10, 30))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].status, "success")
        # not due again immediately; next is 11:00
        self.assertEqual(self.scheduler.tick(datetime(2026, 1, 1, 10, 45)), [])
        self.assertEqual(next_due(self.store.get("poll")), datetime(2026, 1, 1, 11, 0))

    def test_cron_job_runs_at_boundary_once(self):
        self.add("report", {"type": "cron", "expr": "0 9 * * *"}, datetime(2026, 1, 1, 8, 0))
        self.assertEqual(self.scheduler.tick(datetime(2026, 1, 1, 8, 59)), [])
        self.assertEqual(len(self.scheduler.tick(datetime(2026, 1, 1, 9, 0))), 1)
        self.assertEqual(self.scheduler.tick(datetime(2026, 1, 1, 9, 30)), [])

    def test_once_job_runs_exactly_once_even_if_late(self):
        self.add("deploy", {"type": "once", "at": "2026-01-01T09:00:00"},
                 datetime(2026, 1, 1, 8, 0))
        self.assertEqual(len(self.scheduler.tick(datetime(2026, 1, 1, 12, 0))), 1)
        self.assertEqual(self.scheduler.tick(datetime(2026, 1, 1, 13, 0)), [])
        self.assertIsNone(next_due(self.store.get("deploy")))

    def test_failed_run_recorded_and_rescheduled(self):
        self.runner.exit_code = 3
        self.add("flaky", {"type": "every", "minutes": 10}, datetime(2026, 1, 1, 10, 0))
        records = self.scheduler.tick(datetime(2026, 1, 1, 10, 10))
        self.assertEqual(records[0].status, "failed")
        self.assertEqual(records[0].exit_code, 3)
        rows = self.history.recent("flaky")
        self.assertEqual(rows[0]["status"], "failed")
        stats = self.history.stats("flaky")[0]
        self.assertEqual((stats["runs"], stats["failures"]), (1, 1))

    def test_disabled_job_never_due(self):
        job = self.add("off", {"type": "every", "minutes": 1}, datetime(2026, 1, 1, 10, 0))
        job.enabled = False
        self.assertEqual(self.scheduler.tick(datetime(2026, 1, 1, 11, 0)), [])

    def test_store_persistence_and_duplicate(self):
        self.add("keep", {"type": "every", "minutes": 5}, datetime(2026, 1, 1, 10, 0))
        fresh = JobStore(self.dir / "jobs.json")
        self.assertEqual([j.name for j in fresh.all()], ["keep"])
        with self.assertRaises(Exception):
            fresh.add(Job("keep", ["true"], {"type": "every", "minutes": 5}))

    def test_make_schedule_validation(self):
        self.assertEqual(make_schedule(daily="09:30"),
                         {"type": "cron", "expr": "30 9 * * *"})
        with self.assertRaises(ValueError):
            make_schedule(cron="0 9 * * *", every_minutes=5)
        with self.assertRaises(ValueError):
            make_schedule(every_minutes=0)
        with self.assertRaises(ValueError):
            make_schedule(daily="25:00")


class TestCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.store = str(self.dir / "jobs.json")
        self.db = str(self.dir / "hist.db")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = cli.main(argv)
        return rc, out.getvalue()

    def test_add_list_next_remove(self):
        rc, out = self.run_cli(["add", "report", "--daily", "09:00",
                                "--store", self.store, "--db", self.db,
                                "--", "echo", "hi"])
        self.assertEqual(rc, 0)
        self.assertIn("report", out)
        rc, out = self.run_cli(["list", "--store", self.store, "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("cron 0 9 * * *", out)
        rc, out = self.run_cli(["next", "report", "--store", self.store, "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("T09:00:00", out.getvalue() if hasattr(out, "getvalue") else out)
        rc, out = self.run_cli(["remove", "report", "--store", self.store, "--db", self.db])
        self.assertEqual(rc, 0)
        rc, _ = self.run_cli(["remove", "report", "--store", self.store, "--db", self.db])
        self.assertEqual(rc, 2)

    def test_enable_disable(self):
        rc, _ = self.run_cli(["add", "job1", "--every", "5",
                              "--store", self.store, "--db", self.db, "--", "echo", "x"])
        self.assertEqual(rc, 0)
        rc, out = self.run_cli(["disable", "job1", "--store", self.store, "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("disabled", out)
        rc, out = self.run_cli(["list", "--store", self.store, "--db", self.db])
        self.assertIn("enabled=False", out)
        rc, out = self.run_cli(["enable", "job1", "--store", self.store, "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("enabled", out)
        rc, _ = self.run_cli(["disable", "ghost", "--store", self.store, "--db", self.db])
        self.assertEqual(rc, 2)

    def test_run_once_with_due_job(self):
        # every 0.001 minutes via library-created job file, then CLI tick runs it
        store = JobStore(self.store)
        store.add(Job("now-job", [sys.executable, "-c", "pass"], {"type": "every", "minutes": 0.001},
                      created_at=(datetime.now() - timedelta(minutes=1)).isoformat(timespec="seconds")))
        rc, out = self.run_cli(["run", "--once", "--store", self.store, "--db", self.db])
        self.assertEqual(rc, 0)
        self.assertIn("1 job(s) ran", out)
        rc, out = self.run_cli(["history", "--db", self.db])
        self.assertIn("now-job", out)
        self.assertIn("success", out)


if __name__ == "__main__":
    unittest.main()
