"""The attendance days as they count, everywhere (2026-12-30).

Attendance -> Summary sets a person's present days (hourly pay: hours) and
overtime hours by hand for a salary month or week. The scans are never
rewritten, so every page that shows days - Daily list, Calendar, employee
profile, reports, "My attendance", Ask, the API and their downloads - reads
them through here and shows what the salary counts:

- **Present days**: exactly the days ``payroll.overrides.apply`` makes present
  or absent for the salary. A changed day is marked ``by_hand``.
- **Hours by hand** (hourly pay) and **overtime by hand** are one total for the
  period. It is spread over the period's own days, in proportion to what the
  scans gave each day (evenly when the scans gave nothing), so a day list, a
  week and a month always add up to the number that was typed.

``changes`` finds the changed days once; ``merge`` puts them into a list of
days and ``narrow`` makes a database filter agree with them.
"""

import copy
from collections import defaultdict
from types import SimpleNamespace

from django.db.models import Q

from attendance.models import AttendanceRecord

Status = AttendanceRecord.AttendanceStatus
CAME = (Status.PRESENT, Status.HALF_DAY, Status.INCOMPLETE)
OFF = (Status.HOLIDAY, Status.WEEKLY_OFF)
#: What a change by hand may alter on a day.
FIELDS = ("attendance_status", "payable_fraction", "worked_minutes", "shift_minutes", "after_shift_minutes",
          "late_minutes", "early_out_minutes", "calculated_overtime_minutes", "approved_overtime_minutes")


def was_late(day):
    """Late is a day they came: one scan on an absent day is not "late" too."""
    return bool(day.late_minutes and day.attendance_status in CAME)


def _spread(total, weights):
    """``total`` whole minutes shared by ``weights`` (evenly when all are 0)."""
    if not weights:
        return []
    if not sum(weights):
        weights = [1] * len(weights)
    whole, shares, given = sum(weights), [], 0
    for index, _weight in enumerate(weights, start=1):
        upto = round(total * sum(weights[:index]) / whole)
        shares.append(upto - given)
        given = upto
    return shares


def _overtime_by_hand(days, override):
    """Put the period's overtime set by hand on its days: the overtime hours on
    the days worked, the day-off hours on the holidays and weekly offs."""
    working = [d for d in days if d.attendance_status not in OFF + (Status.INACTIVE,)]
    off = [d for d in days if d.attendance_status in OFF]
    for hours, every, best in (
        (override.hours, working, [d for d in working if d.attendance_status in CAME]),
        (override.day_off_hours, off, [d for d in off if d.first_in_at]),
    ):
        group = best or every
        # What the scans gave a day: on a day off the whole time worked is overtime.
        weights = [d.calculated_overtime_minutes or d.approved_overtime_minutes for d in group]
        for day in every:
            day.overtime_by_hand = bool(day.calculated_overtime_minutes or day.approved_overtime_minutes)
            day.calculated_overtime_minutes = day.approved_overtime_minutes = 0
        for day, share in zip(group, _spread(int(hours * 60), weights)):
            day.calculated_overtime_minutes = day.approved_overtime_minutes = share
            day.overtime_by_hand = day.overtime_by_hand or share > 0


def _hours_by_hand(days, hours):
    """Hourly pay: the period's hours set by hand, on the days worked."""
    group = [d for d in days if d.attendance_status in CAME] or [
        d for d in days if d.attendance_status not in OFF + (Status.LEAVE, Status.INACTIVE)]
    for day, share in zip(group, _spread(int(hours * 60), [d.worked_minutes for d in group])):
        day.by_hand = day.by_hand or day.worked_minutes != share
        day.worked_minutes = share


def _overrides(company_id, first, last, employee_ids):
    """``{(start, end, pay_group): {employee_id: (days, overtime)}}`` in force."""
    from payroll.models import DaysOverride, OvertimeOverride

    days = DaysOverride.all_objects.filter(
        company_id=company_id, status=DaysOverride.Status.ACTIVE,
        start_date__lte=last, end_date__gte=first).select_related("pay_group")
    overtime = OvertimeOverride.all_objects.filter(
        company_id=company_id, status=OvertimeOverride.Status.ACTIVE,
        payroll_period__start_date__lte=last, payroll_period__end_date__gte=first,
    ).select_related("pay_group", "payroll_period")
    if employee_ids is not None:
        ids = list(employee_ids)
        days, overtime = days.filter(employee_id__in=ids), overtime.filter(employee_id__in=ids)
    found = defaultdict(lambda: defaultdict(lambda: [None, None]))
    for row in days:
        found[(row.start_date, row.end_date, row.pay_group)][row.employee_id][0] = row
    for row in overtime:
        period = row.payroll_period
        found[(period.start_date, period.end_date, row.pay_group)][row.employee_id][1] = row
    return found


def changes(company_id, first, last, employee_ids=None):
    """``{(employee_id, work_date): day}``: the days between ``first`` and
    ``last`` that count otherwise than the scans say. Each is a copy, never saved."""
    from payroll import overrides
    from payroll.services import period_records

    changed = {}
    for (start, end, pay_group), people in _overrides(company_id, first, last, employee_ids).items():
        found, _weekly = period_records(company_id, start, end, pay_group, employee_ids=list(people))
        for employee, scanned in found.items():
            by_days, by_overtime = people[employee.pk]
            counted = [copy.copy(day) for day in overrides.apply(scanned, by_days)]
            for before, day in zip(scanned, counted):
                day.by_hand = (day.attendance_status != before.attendance_status
                               or day.worked_minutes != before.worked_minutes)
                day.overtime_by_hand = False
            if by_days is not None and by_days.present_days is None and by_days.hours is not None:
                _hours_by_hand(counted, by_days.hours)
            if by_overtime is not None:
                _overtime_by_hand(counted, by_overtime)
            for before, day in zip(scanned, counted):
                if first <= day.work_date <= last and (
                        day.by_hand or day.overtime_by_hand
                        or any(getattr(day, name) != getattr(before, name) for name in FIELDS)):
                    changed[(employee.pk, day.work_date)] = day
    return changed


def merge(days, changed):
    """``days`` with the changed ones as they count. What each day was read
    with (its branch, shift, annotations) stays."""
    merged = []
    for day in days:
        counted = changed.get((day.employee_id, day.work_date)) if changed else None
        if counted is not None:
            day = copy.copy(day)
            for name in FIELDS:
                setattr(day, name, getattr(counted, name))
            day.by_hand, day.overtime_by_hand = counted.by_hand, counted.overtime_by_hand
        merged.append(day)
    return merged


def as_counted(company_id, days):
    """``changes`` and ``merge`` in one go, for a list of days."""
    days = [day for day in days]
    if not days:
        return days
    return merge(days, changes(company_id, min(d.work_date for d in days), max(d.work_date for d in days),
                               {d.employee_id for d in days}))


def narrow(queryset, condition, changed, matches):
    """``queryset.filter(condition)`` where the days in ``changed`` are judged
    by ``matches(day)`` - as they count - instead of by what is stored."""
    if not changed:
        return queryset.filter(condition)
    everyone = [day.pk for day in changed.values()]
    yes = [day.pk for day in changed.values() if matches(day)]
    # Two conditions by id, so a condition over another table still means the same.
    return queryset.filter((condition & ~Q(pk__in=everyone)) | Q(pk__in=yes))


def notes(company_id, employee_id, first, last):
    """What was set by hand for one person in these dates, period by period:
    ``.start``, ``.end``, ``.text`` ("5 present days, 4 overtime hours"), ``.by``, ``.reason``."""
    found = []
    periods = _overrides(company_id, first, last, [employee_id])
    for (start, end, _group), people in sorted(periods.items(), key=lambda item: item[0][:2]):
        days, overtime = people[employee_id]
        said = []
        if days is not None:
            said.append(f"{days.present_days} present day{'' if days.present_days == 1 else 's'}"
                        if days.present_days is not None else f"{days.hours.normalize():f} hours")
        if overtime is not None:
            said.append(f"{overtime.hours.normalize():f} overtime hours")
            if overtime.day_off_hours:
                said.append(f"{overtime.day_off_hours.normalize():f} day-off hours")
        row = days or overtime
        found.append(SimpleNamespace(start=start, end=end, text=", ".join(said), reason=row.reason,
                                     by=str(row.created_by) if row.created_by_id else ""))
    return found
