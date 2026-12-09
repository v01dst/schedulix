import unittest
from datetime import datetime

from schedulix import next_run, parse_cron
from schedulix.cron import CronError


class TestCron(unittest.TestCase):
    def test_every_15_minutes(self):
        self.assertEqual(next_run("*/15 * * * *", datetime(2026, 1, 1, 10, 7, 30)),
                         datetime(2026, 1, 1, 10, 15))

    def test_weekday_morning_skips_weekend(self):
        # 2026-01-02 is a Friday; after Fri 10:00 next weekday 09:00 is Mon.
        self.assertEqual(datetime(2026, 1, 2).weekday(), 4)
        self.assertEqual(next_run("0 9 * * 1-5", datetime(2026, 1, 2, 10, 0)),
                         datetime(2026, 1, 5, 9, 0))

    def test_dom_dow_or_semantics(self):
        # Both restricted: fires on dom=13 OR dow=Friday(5).
        # 2026-01-02 is a Friday, before the 13th.
        self.assertEqual(next_run("0 0 13 * 5", datetime(2026, 1, 1, 0, 0)),
                         datetime(2026, 1, 2, 0, 0))
        # after Friday the 2nd, next is Friday the 9th (still before the 13th)
        self.assertEqual(next_run("0 0 13 * 5", datetime(2026, 1, 2, 0, 0)),
                         datetime(2026, 1, 9, 0, 0))

    def test_names_and_ranges(self):
        expr = parse_cron("0 0 1 JAN *")
        self.assertEqual(next_run(expr, datetime(2026, 6, 15, 12, 0)),
                         datetime(2027, 1, 1, 0, 0))
        self.assertEqual(next_run("30 8 * * MON-FRI", datetime(2026, 1, 3, 9, 0)),
                         datetime(2026, 1, 5, 8, 30))  # Sat -> Mon

    def test_sunday_zero_and_seven(self):
        # 2026-01-04 is a Sunday.
        self.assertEqual(datetime(2026, 1, 4).weekday(), 6)
        self.assertEqual(next_run("0 12 * * 0", datetime(2026, 1, 1, 0, 0)),
                         datetime(2026, 1, 4, 12, 0))
        self.assertEqual(next_run("0 12 * * 7", datetime(2026, 1, 1, 0, 0)),
                         datetime(2026, 1, 4, 12, 0))

    def test_lists_and_steps(self):
        self.assertEqual(next_run("0 9,17 * * *", datetime(2026, 1, 1, 10, 0)),
                         datetime(2026, 1, 1, 17, 0))
        self.assertEqual(next_run("0-30/10 * * * *", datetime(2026, 1, 1, 0, 11)),
                         datetime(2026, 1, 1, 0, 20))

    def test_invalid_expressions(self):
        for bad in ("* * * *", "61 * * * *", "* 24 * * *", "0 0 32 * *",
                    "0 0 * 13 *", "0 0 * * 8", "a b c d e", "*/0 * * * *", "5-1 * * * *"):
            with self.assertRaises(CronError, msg=bad):
                parse_cron(bad)


if __name__ == "__main__":
    unittest.main()
