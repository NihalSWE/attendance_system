"""The weeks a filter offers (2026-12-30): Month, Year, then the week by its dates.

One rule for every page with a week on it (Attendance -> Summary, Salary by
month, the weekly report): the list holds every week with a day in the month,
so a week across two months is found under both. The page refills the list as
soon as the month or year changes (``base_template/js/week_filter.js``, which
keeps to the same rules), so a week is reached with one press of Show.
"""

import calendar
import datetime

WEEK = datetime.timedelta(days=7)


def week_of(day, starts_on):
    """``(first, last)`` of the week holding ``day``; ``starts_on`` is a weekday."""
    first = day - datetime.timedelta(days=(day.weekday() - starts_on) % 7)
    return first, first + datetime.timedelta(days=6)


def touching(year, month, starts_on):
    """The weeks with at least one day in the month, in order."""
    end = datetime.date(year, month, calendar.monthrange(year, month)[1])
    first, last = week_of(datetime.date(year, month, 1), starts_on)
    weeks = []
    while first <= end:
        weeks.append((first, last))
        first, last = first + WEEK, last + WEEK
    return weeks


def latest_begun(weeks, today):
    """The last of ``weeks`` that has begun; the first when none has."""
    return next((week for week in reversed(weeks) if week[0] <= today), weeks[0])


def options(weeks, today):
    """``(value, label)`` for a select, the running week marked."""
    return [(first.isoformat(),
             f"{first:%d %b} – {last:%d %b}{' (this week)' if first <= today <= last else ''}")
            for first, last in weeks]
