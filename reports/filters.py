"""A report's filters: its period (a day, a week, a month or a range) and the
branch, departments and employees to narrow it to.

Departments and employees add together (2026-10-26): everyone in the chosen
departments (of the chosen branch, if one is), plus each chosen person,
wherever they work - picking someone by name means "include them". With
neither, everyone (of the branch). See ``who``.

One reader for every report, so each one reads its period and filters the same
way - and what the page shows is exactly what its download holds.
"""

import calendar
import datetime
from dataclasses import dataclass, field

from django import forms
from django.db.models import Q
from django.utils import timezone

from attendance.forms import _range_input
from common import weeks as week_filter
from common.forms import StyledFormMixin, date_widget

DAY, WEEK, MONTH, RANGE = "day", "week", "month", "range"

#: Saturday: the week most of our companies keep (Friday the weekly off).
WEEK_STARTS_ON = calendar.SATURDAY

MONTHS = [(number, calendar.month_name[number]) for number in range(1, 13)]


class DatesForm(StyledFormMixin, forms.Form):
    """The date inputs, for the project's calendar pickers."""

    on = forms.DateField(required=False, label="Date", widget=date_widget("Date"))
    week_start = forms.DateField(required=False, label="Week starting",
                                 widget=date_widget("Week starting"))
    date_from = forms.DateField(required=False, label="From",
                                widget=_range_input("report-range", "From"))
    date_to = forms.DateField(required=False, label="To",
                              widget=_range_input("report-range", "To"))


@dataclass
class Filters:
    period: str
    first: datetime.date
    last: datetime.date
    label: str
    dates: DatesForm
    month: int = 0
    year: int = 0
    #: A week report's list of weeks, ``(value, label)``, for the chosen month.
    weeks: list = field(default_factory=list)
    today: datetime.date = None
    branch: str = ""
    departments: list = field(default_factory=list)
    employees: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)

    @property
    def days(self):
        count = (self.last - self.first).days + 1
        return [self.first + datetime.timedelta(days=n) for n in range(count)]

    def slug(self):
        """The period as it goes in a download's file name."""
        if self.first == self.last:
            return self.first.isoformat()
        if self.period == MONTH:
            return f"{self.year}-{self.month:02d}"
        return f"{self.first.isoformat()}-to-{self.last.isoformat()}"


def _week_start(day):
    return day - datetime.timedelta(days=(day.weekday() - WEEK_STARTS_ON) % 7)


def _int(value, default, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if low <= number <= high else default


def read(source, period, *, max_days=92, extras=()):
    """``Filters`` from the query string, for a report of ``period``.

    Anything missing or unreadable falls back to a sensible default (today,
    this week, this month, this month so far) rather than an error; a range
    too long or back to front is said on the page and shortened.
    """
    today = timezone.localdate()
    dates = DatesForm(source)
    values = dates.cleaned_data if dates.is_valid() else {}
    errors = [str(e) for errors in dates.errors.values() for e in errors]
    month = year = 0
    weeks = []

    if period == DAY:
        first = last = values.get("on") or today
        label = f"{first:%A, %d %B %Y}"
    elif period == WEEK:
        # The month and year say which weeks are listed; the week, which is shown.
        asked = values.get("week_start")
        near = asked or today
        year = _int(source.get("year"), near.year, 2000, today.year + 1)
        month = _int(source.get("month"), near.month, 1, 12)
        listed = week_filter.touching(year, month, WEEK_STARTS_ON)
        week = week_filter.week_of(near, WEEK_STARTS_ON)
        first, last = week if week in listed else week_filter.latest_begun(listed, today)
        weeks = week_filter.options(listed, today)
        label = f"Week of {first:%d %b} – {last:%d %b %Y}"
    elif period == MONTH:
        year = _int(source.get("year"), today.year, 2000, today.year + 1)
        month = _int(source.get("month"), today.month, 1, 12)
        first = datetime.date(year, month, 1)
        last = datetime.date(year, month, calendar.monthrange(year, month)[1])
        label = f"{calendar.month_name[month]} {year}"
    else:
        first = values.get("date_from") or today.replace(day=1)
        last = values.get("date_to") or today
        if last < first:
            first, last = last, first
            errors.append("The dates were the wrong way round, so they have been swapped.")
        if (last - first).days + 1 > max_days:
            last = first + datetime.timedelta(days=max_days - 1)
            errors.append(f"A report covers at most {max_days} days, so it stops on "
                          f"{last:%d %b %Y}. Download it in parts for longer.")
        label = (f"{first:%d %b %Y}" if first == last
                 else f"{first:%d %b %Y} – {last:%d %b %Y}")

    # Shown filled with the dates actually reported, picked or defaulted.
    shown = DatesForm(initial={"on": first, "week_start": first,
                               "date_from": first, "date_to": last})
    return Filters(
        period=period, first=first, last=last, label=label, dates=shown,
        month=month, year=year, weeks=weeks, today=today,
        branch=_digits(source.get("branch")),
        departments=_id_list(source, "department"), employees=_id_list(source, "employee"),
        extra={name: (source.get(name) or "").strip() for name in extras},
        errors=errors,
    )


def neighbours(f):
    """``(earlier, later)``: the query values for the period before and after."""
    if f.period == DAY:
        step = datetime.timedelta(days=1)
        return {"on": f.first - step}, {"on": f.first + step}
    if f.period == WEEK:
        step = datetime.timedelta(days=7)
        # The week's own month goes along, so the list always holds it.
        return tuple({"week_start": day, "month": near.month, "year": near.year} for day, near in (
            (f.first - step, f.last - step), (f.first + step, f.first + step)))
    if f.period == MONTH:
        before = f.first - datetime.timedelta(days=1)
        after = f.last + datetime.timedelta(days=1)
        return ({"month": before.month, "year": before.year},
                {"month": after.month, "year": after.year})
    return None, None


def _id_list(source, name):
    """Every id given for ``name`` (repeated, or comma separated), once each."""
    values = source.getlist(name) if hasattr(source, "getlist") else [source.get(name)]
    ids = []
    for value in values:
        for part in str(value or "").split(","):
            part = part.strip()
            if part.isdigit() and part not in ids:
                ids.append(part)
    return ids


def who(f, *, branch, department, employee):
    """The rows' people as a ``Q``: the chosen branch's chosen departments,
    plus each chosen person wherever they work. ``branch``, ``department``
    and ``employee`` name the fields (or paths) holding their ids."""
    group = Q()
    if f.branch:
        group &= Q(**{branch: int(f.branch)})
    if f.departments:
        group &= Q(**{f"{department}__in": [int(d) for d in f.departments]})
    if not f.employees:
        return group
    picked = Q(**{f"{employee}__in": [int(e) for e in f.employees]})
    return group | picked if (f.branch or f.departments) else picked


def _digits(value):
    value = (value or "").strip()
    return value if value.isdigit() else ""
