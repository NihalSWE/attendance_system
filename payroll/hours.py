"""Hours counted over the whole week or month (2026-12-28).

Two salary settings, one for weekly workers and one for monthly staff. With
its setting on, a person's hours are added up over the pay period before
anything is called overtime or missing:

    needed    the shift's paid hours, for every day they came to work
    worked    the time inside the shift (never more than the shift's paid
              hours) plus all the time after it
    worked more than needed -> the difference is overtime
    worked less than needed -> only the difference is not paid

The senior's example: an 8-hour shift, five days; 3 and 5 hours late, then
9½, 12½ and 14 hours: 44 worked, 40 needed, so full pay and 4 hours' overtime.

- An absent day stays unpaid: it needs no hours and longer days do not cover
  it. Somebody who did come in, but for so few hours that the day is called
  absent, counts with the hours they worked.
- Weekly offs and holidays are apart: work there is paid at its own rate.
- Leave needs no hours for the part on leave.
- Arriving early counts for nothing, as everywhere else.
- The minimum and the blocks of overtime apply once, to the period's total.

Off (the default): overtime is each day's own, and a short day is paid for the
hours worked on it (``services``).
"""

import copy
from dataclasses import dataclass
from decimal import Decimal

from attendance.models import AttendanceRecord

Status = AttendanceRecord.AttendanceStatus
WORKED = (Status.PRESENT, Status.HALF_DAY)
SIXTY = Decimal("60")
WEEK, MONTH = "week", "month"


def period_for(rules, pay_group):
    """``"week"`` or ``"month"`` when this run counts hours over it, else None."""
    if pay_group is not None:
        return WEEK if rules.balance_weekly else None
    return MONTH if rules.balance_monthly else None


def shift_minutes(record):
    """Minutes inside the shift that count. A day worked out before they were
    kept apart (it is rebuilt when salary is generated) gives its worked time."""
    minutes = getattr(record, "shift_minutes", None)
    return record.worked_minutes if minutes is None else minutes


def after_shift_minutes(record):
    minutes = getattr(record, "after_shift_minutes", None)
    return getattr(record, "approved_overtime_minutes", 0) if minutes is None else minutes


def needed_minutes(record):
    """The shift's paid minutes, less the part of the day on leave."""
    from payroll.services import shift_hours

    leave_day = getattr(record, "leave_day", None)
    return max(0, int(shift_hours(record) * SIXTY) - (leave_day.leave_minutes if leave_day else 0))


def short_minutes(record, worked=None):
    worked = shift_minutes(record) if worked is None else worked
    return max(0, needed_minutes(record) - worked)


def is_short(record):
    """A day worked for less than the shift's full day: present, and paid for
    its hours. (Half days are from before 2026-12-28, when every such day was
    one.) A day set present by hand, or partly on leave, never is."""
    if record.attendance_status == Status.HALF_DAY:
        return True
    if record.attendance_status != Status.PRESENT or getattr(record, "leave_day", None) is not None:
        return False
    full = getattr(getattr(record, "shift", None), "minimum_full_day_minutes", 0) or 0
    return max(record.worked_minutes, shift_minutes(record)) < min(full, needed_minutes(record))


def days_worked(records):
    """The period's days with whoever came in never called absent: a day under
    the shift's minimum counts with its hours. Copies, never saved."""
    days = []
    for record in records:
        if record.attendance_status == Status.ABSENT and shift_minutes(record) > 0:
            record = copy.copy(record)
            record.attendance_status, record.payable_fraction = Status.PRESENT, Decimal("1")
        days.append(record)
    return days


@dataclass
class Hours:
    """One person's period, in minutes. ``*_value`` are at the plain hourly rate."""

    period: str
    needed: int = 0
    after: int = 0
    missed: int = 0                       # inside the shifts, before anything covers it
    missed_value: Decimal = Decimal("0")
    after_value: Decimal = Decimal("0")

    @property
    def covered(self):
        return min(self.missed, self.after)

    @property
    def worked(self):
        return self.needed - self.missed + self.after

    @property
    def short(self):
        return self.missed - self.covered

    @property
    def overtime(self):
        return self.after - self.covered

    @property
    def short_value(self):
        """What the missing hours are worth. Days on different shifts have
        different hourly rates, so it is the missing hours' average."""
        return self.missed_value * self.short / self.missed if self.missed else Decimal("0")

    @property
    def overtime_rate(self):
        """One overtime hour before the multiplier."""
        return self.after_value * SIXTY / self.after if self.after else Decimal("0")

    def describe(self, paid=0):
        return {"period": self.period, "needed": self.needed, "worked": self.worked,
                "missed": self.missed, "after_shift": self.after, "covered": self.covered,
                "short": self.short, "overtime": self.overtime, "overtime_paid": paid}


def count(records, period, hourly_rate=lambda record: Decimal("0")):
    """``Hours`` of the days in ``records`` (already through ``days_worked``)."""
    found = Hours(period)
    for record in records:
        if record.attendance_status not in WORKED:
            continue
        short, after = short_minutes(record), after_shift_minutes(record)
        rate = hourly_rate(record)
        found.needed += needed_minutes(record)
        found.missed += short
        found.after += after
        found.missed_value += rate * short / SIXTY
        found.after_value += rate * after / SIXTY
    return found
