"""5-field cron parsing and next-run computation (naive local datetimes)."""

from datetime import datetime, timedelta

__all__ = ["CronExpr", "CronError", "parse_cron", "next_run"]

MONTH_NAMES = {name: i + 1 for i, name in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
DOW_NAMES = {name: i for i, name in enumerate(["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"])}


class CronError(ValueError):
    pass


def _parse_field(spec, lo, hi, names=None):
    values = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            raise CronError(f"empty field in cron spec {spec!r}")
        step = 1
        if "/" in part:
            rng, step_s = part.split("/", 1)
            try:
                step = int(step_s)
            except ValueError:
                raise CronError(f"invalid step in {part!r}") from None
            if step <= 0:
                raise CronError(f"step must be positive in {part!r}")
        else:
            rng = part

        def num(token):
            if names and token.upper() in names:
                return names[token.upper()]
            try:
                return int(token)
            except ValueError:
                raise CronError(f"invalid value {token!r} in field {spec!r}") from None

        if rng == "*":
            start, end = lo, hi
        elif "-" in rng:
            a_s, b_s = rng.split("-", 1)
            start, end = num(a_s), num(b_s)
            if start > end:
                raise CronError(f"reversed range {rng!r}")
        else:
            start = end = num(rng)
            if step != 1:
                end = hi  # "N/step" means N-max/step in cron
        if start < lo or end > hi:
            raise CronError(f"value out of range [{lo}-{hi}] in field {spec!r}")
        values.update(range(start, end + 1, step))
    return values


class CronExpr:
    def __init__(self, minutes, hours, dom, months, dow, dom_restricted, dow_restricted, source=""):
        self.minutes = minutes
        self.hours = hours
        self.dom = dom
        self.months = months
        self.dow = dow
        self.dom_restricted = dom_restricted
        self.dow_restricted = dow_restricted
        self.source = source

    def __repr__(self):
        return f"CronExpr({self.source!r})"

    @staticmethod
    def _cron_dow(dt):
        return (dt.weekday() + 1) % 7  # Mon=1 ... Sat=6, Sun=0

    def matches(self, dt):
        if dt.minute not in self.minutes or dt.hour not in self.hours:
            return False
        if dt.month not in self.months:
            return False
        dom_match = dt.day in self.dom
        dow_match = self._cron_dow(dt) in self.dow
        if self.dom_restricted and self.dow_restricted:
            return dom_match or dow_match
        if self.dom_restricted:
            return dom_match
        if self.dow_restricted:
            return dow_match
        return True


def parse_cron(expression):
    fields = str(expression).split()
    if len(fields) != 5:
        raise CronError(
            f"cron expression needs 5 fields (minute hour dom month dow), got {len(fields)}: {expression!r}")
    minutes = _parse_field(fields[0], 0, 59)
    hours = _parse_field(fields[1], 0, 23)
    dom = _parse_field(fields[2], 1, 31)
    months = _parse_field(fields[3], 1, 12, MONTH_NAMES)
    dow_raw = _parse_field(fields[4], 0, 7, DOW_NAMES)
    dow = {0 if v == 7 else v for v in dow_raw}  # both 0 and 7 mean Sunday
    return CronExpr(minutes, hours, dom, months, dow,
                    dom_restricted=fields[2] != "*",
                    dow_restricted=fields[4] != "*",
                    source=str(expression))


def next_run(expression, after):
    """Smallest datetime strictly after `after` matching the cron expression."""
    expr = expression if isinstance(expression, CronExpr) else parse_cron(expression)
    candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    deadline = candidate + timedelta(days=366 * 5)
    iterations = 0
    while candidate <= deadline:
        iterations += 1
        if iterations > 2_000_000:
            break
        if candidate.month not in expr.months:
            year = candidate.year + (1 if candidate.month == 12 else 0)
            month = 1 if candidate.month == 12 else candidate.month + 1
            candidate = candidate.replace(year=year, month=month, day=1, hour=0, minute=0)
            continue
        day_ok = _day_matches(expr, candidate)
        if not day_ok:
            candidate = (candidate + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if candidate.hour not in expr.hours:
            candidate = (candidate + timedelta(hours=1)).replace(minute=0)
            continue
        if candidate.minute not in expr.minutes:
            candidate += timedelta(minutes=1)
            continue
        return candidate
    raise CronError(f"no occurrence of {expression!r} within 5 years after {after}")


def _day_matches(expr, dt):
    dom_match = dt.day in expr.dom
    dow_match = CronExpr._cron_dow(dt) in expr.dow
    if expr.dom_restricted and expr.dow_restricted:
        return dom_match or dow_match
    if expr.dom_restricted:
        return dom_match
    if expr.dow_restricted:
        return dow_match
    return True
