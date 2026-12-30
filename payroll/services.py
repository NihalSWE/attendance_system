"""Monthly salary, from attendance and the company's salary rules.

Generating a month first recalculates its attendance, then writes one draft
``PayrollRecord`` per employee with readable lines. How each line is worked
out comes from the company's salary rules for that month (``payroll.policy``);
a company that never changed them gets the standard rules agreed on
2026-09-12:

- **Monthly**: base − (absent + unpaid-leave days) × base ÷ 30, and a short
  day loses only the hours not worked (2026-12-28; it was half a day's pay). Weekly offs, holidays and paid leave are not deducted; an
  unpaid holiday or weekly off is.
- **Daily**: rate × payable working days (present 1, paid leave 1), and a
  short day the hours worked on it. Weekly offs and holidays are not paid.
- **Hourly**: rate × hours worked, plus paid leave hours.
- With "adjust hours over the week / month" on, late hours are first made up by
  longer days of the same period (``payroll.hours``).

The rate is the compensation in force at the end of the month (proration for a
mid-month change is on the plan, step A11). Runs stay **draft** and can be
regenerated at any time — finalising is not built yet.
"""

import calendar
import datetime
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from access_control.branch_access import ALL_BRANCHES, branches_for_any, can
from attendance.models import AttendanceRecord
from attendance.services import calculate_attendance, month_bounds, recalculate
from auditlog.services import record_company_event
from common.choices import ActiveStatus
from common.exceptions import NotInThisCompany
from common.tenant import use_company
from employees import inactive as inactive_periods
from employees.models import EmployeeAssignment, EmployeeCompensation
from organization.services import (
    STRUCTURE_ROLES,
    require_company_membership,
    require_structure_manager,
)
from scheduling.calendar import WorkCalendar
from payroll.models import (
    DaysOverride,
    PayrollAdjustment,
    PayrollLine,
    PenaltyAssessment,
    PenaltyAssessmentAttendance,
    PayrollPeriod,
    PayrollPolicyVersion,
    PayrollRecord,
    PayrollRun,
    PayrollSettings,
)
from payroll import attendance_bonus, hours as period_hours, overrides, overtime_overrides, paygroups, periods
from payroll.penalties import PayValue, assess, rules_in_force
from payroll.policy import STANDARD_RULES, plain, rules_for
from payroll.rounding import deducted, earned, shown

CENT = Decimal("0.01")
ONE = Decimal("1")
Status = AttendanceRecord.AttendanceStatus
WORKING_STATUSES = (Status.PRESENT, Status.HALF_DAY, Status.LEAVE, Status.INCOMPLETE, Status.ABSENT)
Method = PayrollPolicyVersion.MonthlyProration
Absence = PayrollPolicyVersion.AbsenceDeduction


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _compensation_at(employee, at):
    return (
        EmployeeCompensation.objects.filter(employee=employee, effective_from__lte=at)
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gt=at))
        .exclude(status__in=["cancelled", "draft"])
        .order_by("-effective_from")
        .first()
    )


def _monthly_segments(employee, start, end):
    """(rate, first day, last day) for each monthly salary in force between two dates.

    A11 part 4, kept simple: None unless the salary changed inside the range and
    every salary in it is monthly. Daily/hourly changes keep the month-end rate.
    ``revise_compensation`` closes the old row at the instant the new one starts.
    Call inside the company's tenant context.
    """
    begin = timezone.make_aware(datetime.datetime.combine(start, datetime.time.min))
    finish = timezone.make_aware(datetime.datetime.combine(end, datetime.time.max))
    compensations = list(
        EmployeeCompensation.objects.filter(employee=employee, effective_from__lte=finish)
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gt=begin))
        .exclude(status__in=["cancelled", "draft"])
        .order_by("effective_from")
    )
    if len(compensations) < 2 or any(
        c.pay_basis != EmployeeCompensation.PayBasis.MONTHLY for c in compensations
    ):
        return None
    segments, next_free = [], start
    for compensation in compensations:
        first = max(next_free, timezone.localtime(compensation.effective_from).date())
        last = end
        if compensation.effective_to is not None:
            ends = timezone.localtime(compensation.effective_to) - datetime.timedelta(microseconds=1)
            last = min(end, ends.date())
        if last >= first:
            segments.append((compensation.base_rate, first, last))
            next_free = last + datetime.timedelta(days=1)
    return segments if len(segments) > 1 else None


def _paid_minutes(leave_day):
    """The leave minutes that are paid: all of them, or the part-paid share
    (Phase E) - for a paid or unpaid leave exactly what it was."""
    if leave_day is None:
        return 0
    percentage = getattr(leave_day, "approved_pay_percentage", None)
    if percentage is None:
        return leave_day.leave_minutes
    return int(leave_day.leave_minutes * percentage / 100)


def summarise(records):
    """Day counts for one employee's month, as shown on the payslip."""
    counts = Counter()
    worked_minutes = 0
    paid_leave_minutes = 0
    for record in records:
        worked_minutes += record.worked_minutes
        status = record.attendance_status
        if status == Status.LEAVE:
            if record.payable_fraction > 0:
                counts["paid_leave"] += 1
                paid_leave_minutes += _paid_minutes(record.leave_day)
            else:
                counts["unpaid_leave"] += 1
        elif status in (Status.HOLIDAY, Status.WEEKLY_OFF):
            counts[status] += 1
            if record.payable_fraction == 0:
                counts["unpaid_off"] += 1
        else:
            counts[status] += 1
        leave_day = getattr(record, "leave_day", None)
        if status != Status.LEAVE and leave_day is not None and leave_day.approved_pay_type != "unpaid":
            # A paid (or part-paid) part-day leave on a day the employee also worked.
            paid_leave_minutes += _paid_minutes(leave_day)
        counts["late_minutes"] += record.late_minutes
        counts["overtime_minutes"] += getattr(record, "approved_overtime_minutes", 0)
    counts["worked_minutes"] = worked_minutes
    counts["paid_leave_minutes"] = paid_leave_minutes
    return counts


def expected_minutes(record):
    """Minutes of work the day's shift expects: its length less an unpaid break."""
    shift = getattr(record, "shift", None)
    if shift is None:
        return 0
    minutes = shift.scheduled_minutes
    if not shift.break_is_paid:
        minutes -= shift.default_break_minutes
    return max(minutes, 0)


def _per_day(rules, rate, records, days_in_month):
    """One day's pay for a monthly salary, by the company's chosen method."""
    if rules.per_day_method == Method.FIXED_DIVISOR:
        return rate / rules.divisor
    if rules.per_day_method == Method.CALENDAR_DAYS:
        return rate / Decimal(days_in_month)
    if rules.per_day_method == Method.SCHEDULED_WORKDAYS:
        workdays = sum(1 for r in records if r.attendance_status in WORKING_STATUSES)
        return rate / Decimal(workdays) if workdays else Decimal("0")
    return Decimal("0")


def _hours(minutes):
    return Decimal(minutes) / Decimal("60")


def _h(minutes):
    """Minutes as hours in a payslip line: 44 h, 9.5 h."""
    return f"{plain(money(_hours(minutes)))} h"


def _short_days(records, hours=None):
    """``[(day, minutes missing)]`` of the days that did not reach their shift's
    paid hours: those under the shift's full day, or - when hours are counted
    over the period - any day they came in."""
    found = []
    for record in records:
        if period_hours.is_short(record) or (
                hours is not None and record.attendance_status == Status.PRESENT):
            # A short day on its own keeps what was made up after the shift.
            short = period_hours.short_minutes(record, None if hours is not None else _short_day_minutes(record))
            if short:
                found.append((record, short))
    return found


def _short_day_minutes(record):
    """The minutes a short day pays: worked, or as somebody set it by hand."""
    return max(record.worked_minutes, period_hours.shift_minutes(record))


def _monthly_deductions(rules, per_day, records, hours=None):
    """Deduction lines for a monthly salary. Leave and unpaid days off are
    always deducted; absence follows the company's absence method. ``hours``
    (``payroll.hours``): the missing hours are the whole period's."""
    lines = []

    def add(code, label, quantity, amount=None):
        if quantity:
            value = per_day * quantity if amount is None else amount
            lines.append(("deduction", code, label, quantity, per_day, deducted(value)))

    absent = Decimal(sum(1 for r in records if r.attendance_status == Status.ABSENT))
    incomplete = Decimal(sum(1 for r in records if r.attendance_status == Status.INCOMPLETE))
    # Leave days, and days worked with a half-day leave (unpaid half = 0.5).
    unpaid_leave = sum(
        (ONE - r.payable_fraction for r in records
         if r.attendance_status == Status.LEAVE or getattr(r, "leave_day", None) is not None),
        Decimal("0"),
    )
    unpaid_off = Decimal(sum(
        1 for r in records
        if r.attendance_status in (Status.HOLIDAY, Status.WEEKLY_OFF) and r.payable_fraction == 0
    ))

    if rules.absence_method == Absence.DAY_FRACTION:
        add("ABSENT", "Absent days", absent)
        if hours is None:
            short_days = _short_days(records)
            missing = sum(short for _record, short in short_days)
            if missing:
                value = sum((per_day / shift_hours(r) * _hours(short) for r, short in short_days), Decimal("0"))
                count = len(short_days)
                lines.append((
                    "deduction", "SHORT_HOURS",
                    f"Short days ({count}), only the hours not worked",
                    _hours(missing), value / _hours(missing), deducted(value),
                ))
        elif hours.short:
            lines.append(_hours_short_line(hours))
        add("INCOMPLETE", "Incomplete days (no check-out)", incomplete * (ONE - rules.incomplete_pay))
    elif rules.absence_method == Absence.SCHEDULED_MINUTES:
        add("ABSENT", "Absent days", absent)
        short_minutes, short_amount = 0, Decimal("0")
        if hours is not None and hours.short:
            lines.append(_hours_short_line(hours))
        for record in records if hours is None else ():
            if record.attendance_status not in (Status.PRESENT, Status.HALF_DAY):
                continue
            leave_day = getattr(record, "leave_day", None)
            # The half on leave is not "short": it is leave, paid or deducted above.
            expected = max(0, expected_minutes(record) - (leave_day.leave_minutes if leave_day else 0))
            short = max(0, expected - record.worked_minutes)
            if expected and short:
                short_minutes += short
                short_amount += per_day * Decimal(short) / Decimal(expected)
        if short_minutes:
            lines.append((
                "deduction", "SHORT_MINUTES", "Minutes short of the shift",
                Decimal(short_minutes), short_amount / Decimal(short_minutes), deducted(short_amount),
            ))
        add("INCOMPLETE", "Incomplete days (no check-out)", incomplete * (ONE - rules.incomplete_pay))
    # Absence.RULE_ONLY: absence is left to penalty rules.

    add("UNPAID_LEAVE", "Unpaid leave days", unpaid_leave)
    add("UNPAID_OFF", "Unpaid holidays / weekly offs", unpaid_off)
    return lines


def _hours_short_line(hours):
    return ("deduction", "SHORT_HOURS",
            f"Hours missing over the {hours.period} (needed {_h(hours.needed)}, worked {_h(hours.worked)})",
            _hours(hours.short), hours.short_value / _hours(hours.short), deducted(hours.short_value))


def _nothing_earned(lines):
    """A monthly salary deducted in full pays 0. Each deduction is rounded
    down, so several of them can leave a taka or two of the basic behind: the
    last one takes it."""
    exact, whole = Decimal("0"), Decimal("0")
    for kind, _code, _label, quantity, unit, amount in lines:
        sign = 1 if kind == "earning" else -1
        exact += sign * quantity * unit
        whole += sign * amount
    if money(exact) <= 0 < whole and lines[-1][0] == "deduction":
        lines[-1] = (*lines[-1][:-1], lines[-1][-1] + whole)


def _day_pay(record, rules):
    """How much of a day a daily-rate employee is paid for. A short day
    is paid by the hour instead (``_daily_lines``)."""
    status = record.attendance_status
    if status == Status.HALF_DAY:
        return ONE
    if status == Status.INCOMPLETE:
        return rules.incomplete_pay
    if status in (Status.PRESENT, Status.LEAVE):
        return record.payable_fraction
    return Decimal("0")


def _daily_lines(rate, rules, records, hours=None):
    """``(earning lines, days paid by the hour)`` for a daily rate: the days
    paid in full, and the short ones for their hours."""
    if hours is not None and not hours.short:
        short_days = []           # everything missed was made up: all full days
    else:
        short_days = _short_days(records, hours)
    by_the_hour = {id(record) for record, _short in short_days}
    payable = sum((
        # A short day's hours are on their own line; what is left here is the
        # paid part of a part-day leave.
        _day_pay(r, rules) - (Decimal(period_hours.needed_minutes(r)) / (shift_hours(r) * 60)
                              if id(r) in by_the_hour else 0)
        for r in records), Decimal("0"))
    lines = [("earning", "DAYS", "Payable days worked", payable, rate, earned(payable * rate))]
    if short_days:
        worked = sum(period_hours.needed_minutes(r) - short for r, short in short_days)
        value = sum((rate / shift_hours(r) * _hours(period_hours.needed_minutes(r) - short)
                     for r, short in short_days), Decimal("0"))
        count = len(short_days)
        label = f"Short days ({count}), paid for the hours worked"
        if hours is not None:
            worked += hours.covered
            value += hours.missed_value - hours.short_value
            label = (f"Short days ({count}), paid for the hours worked "
                     f"(needed {_h(hours.needed)} over the {hours.period}, worked {_h(hours.worked)})")
        if worked:
            lines.append(("earning", "HOURS", label, _hours(worked), value / _hours(worked), earned(value)))
    return lines, len(short_days)


def shift_hours(record):
    """Paid hours of the day's shift, for turning a day's pay into an hour's."""
    minutes = expected_minutes(record) or getattr(getattr(record, "shift", None), "scheduled_minutes", 0)
    return Decimal(minutes or 480) / Decimal("60")


def _hourly_rate(pay_basis, rate, rules, records, days_in_month):
    """A function giving a day's plain hourly rate: the employee's own for
    hourly staff, a day's pay ÷ the shift's paid hours for everybody else."""
    if pay_basis == EmployeeCompensation.PayBasis.HOURLY:
        return lambda record: rate
    daily = rate
    if pay_basis == EmployeeCompensation.PayBasis.MONTHLY:
        daily = _per_day(rules, rate, records, days_in_month) or rate / rules.divisor
    return lambda record: daily / shift_hours(record)


def _overtime_lines(pay_basis, rate, rules, records, days_in_month, overtime_override=None, hours=None):
    """Earning lines for approved overtime, and the per-day evidence.

    Each day's approved minutes pass the minimum and rounding, then pay
    hours × hourly rate × multiplier (up to the whole taka, 2026-12-30): the day-off multiplier on a holiday or
    weekly off, the overtime one otherwise. The hourly rate is the employee's
    own for hourly staff; a day's pay ÷ the shift's hours for daily and
    monthly staff (a monthly day is worked out as the absence deduction is).

    With ``hours`` (``payroll.hours``) the overtime of working days is one
    figure, what the whole period has over its needed hours; days off stay
    day by day.
    """
    if not rules.pays_overtime:
        return [], []
    hourly_rate = _hourly_rate(pay_basis, rate, rules, records, days_in_month)

    if overtime_override is not None:
        # These are already payable cycle totals, not a fabricated daily scan.
        # Use the latest applicable shift for each category; display that rate
        # on the input page and retain it in the generated calculation evidence.
        if not overtime_override.hours and not overtime_override.day_off_hours:
            return [], []
        eligible = [r for r in records if r.attendance_status != Status.INACTIVE]
        if not eligible:
            raise ValidationError("There are no eligible shift days for this cycle's manual overtime.")
        lines, details = [], []
        for day_off, hours, code, label, multiplier in (
            (False, overtime_override.hours, "OVERTIME", "Overtime", rules.overtime_multiplier),
            (True, overtime_override.day_off_hours, "DAY_OFF_WORK", "Work on holidays / weekly offs", rules.day_off_multiplier),
        ):
            if not hours:
                continue
            if rules.overtime_step and hours * 60 % rules.overtime_step:
                raise ValidationError("Manual overtime hours no longer match the cycle's blocks. Update the totals first.")
            category = [r for r in eligible if (r.attendance_status in (Status.HOLIDAY, Status.WEEKLY_OFF)) == day_off]
            reference = max(category or eligible, key=lambda r: r.work_date)
            hourly = hourly_rate(reference)
            paid_rate = earned(hourly * multiplier)      # an hour of overtime pays whole taka
            amount = earned(hours * paid_rate)
            lines.append(("earning", code, f"{label} (cycle hours set by hand, {plain(multiplier)}× the hourly rate)",
                          hours, paid_rate, amount))
            details.append({"source": "cycle_override", "paid_minutes": str(hours * 60),
                            "hourly_rate": str(money(hourly)), "multiplier": plain(multiplier),
                            "day_off": day_off, "amount": str(amount),
                            "rate_reference_date": reference.work_date.isoformat()})
        return lines, details
    groups = {}
    details = []
    for record in records:
        if hours is not None and record.attendance_status not in (Status.HOLIDAY, Status.WEEKLY_OFF):
            continue
        approved = getattr(record, "approved_overtime_minutes", 0)
        paid = rules.payable_overtime(approved)
        if not paid:
            continue
        hourly = hourly_rate(record)
        day_off = record.attendance_status in (Status.HOLIDAY, Status.WEEKLY_OFF)
        multiplier = rules.day_off_multiplier if day_off else rules.overtime_multiplier
        amount = earned(hourly * multiplier) * Decimal(paid) / Decimal("60")
        group = groups.setdefault(day_off, {"days": 0, "minutes": 0, "amount": Decimal("0")})
        group["days"] += 1
        group["minutes"] += paid
        group["amount"] += amount
        details.append({
            "date": record.work_date.isoformat(),
            "approved_minutes": approved,
            "paid_minutes": paid,
            "hourly_rate": str(money(hourly)),
            "multiplier": plain(multiplier),
            "day_off": day_off,
            "amount": str(money(amount)),
        })
    lines = []
    if hours is not None:
        paid = rules.payable_overtime(hours.overtime)
        if paid:
            paid_rate = earned(hours.overtime_rate * rules.overtime_multiplier)
            amount = _hours(paid) * paid_rate
            lines.append((
                "earning", "OVERTIME",
                f"Overtime over the {hours.period} (needed {_h(hours.needed)}, worked {_h(hours.worked)}, "
                f"{plain(rules.overtime_multiplier)}× the hourly rate)",
                money(_hours(paid)), paid_rate, earned(amount),
            ))
            details.append({
                "source": hours.period, "approved_minutes": hours.overtime, "paid_minutes": paid,
                "hourly_rate": str(money(hours.overtime_rate)),
                "multiplier": plain(rules.overtime_multiplier), "day_off": False,
                "amount": str(money(amount)),
            })
    for day_off, code, label, multiplier in (
        (False, "OVERTIME", "Overtime", rules.overtime_multiplier),
        (True, "DAY_OFF_WORK", "Work on holidays / weekly offs", rules.day_off_multiplier),
    ):
        group = groups.get(day_off)
        if not group:
            continue
        hours = Decimal(group["minutes"]) / Decimal("60")
        days = group["days"]
        lines.append((
            "earning", code,
            f"{label} ({days} day{'s' if days != 1 else ''}, {plain(multiplier)}× the hourly rate)",
            money(hours), group["amount"] / hours, earned(group["amount"]),
        ))
    return lines, details


def calculate_pay(pay_basis, rate, records, rules=None, days_in_month=30,
                  penalty_rules=(), waived=frozenset(), employee_key="", adjustments=(),
                  employed_days=None, basic_segments=None, components=(), inactive_days=(),
                  worked_hours=None, attendance_bonus=None, overtime_override=None,
                  hours_over=None):
    """Lines and totals for one employee. Pure: no database writes.

    ``inactive_days`` are the employed days of the month they were inactive
    (2026-09-29): a monthly salary is not paid for them, day by calendar day
    at the rate in force that day, as a joiner's is not paid before joining.
    A daily or hourly one needs nothing more - an Inactive day pays nothing.

    ``components`` are this employee's allowances and recurring deductions
    for the month (``component_lines``), already narrowed to the days each was
    in force.

    ``penalty_rules`` add one deduction line per penalty found; the
    penalties themselves come back in ``result["penalties"]`` as
    ``(line index, Occurrence)`` so the caller can store them. Approved
    overtime (``AttendanceRecord.approved_overtime_minutes``) adds earning
    lines; the per-day working comes back in ``result["overtime"]``.

    ``attendance_bonus`` (``payroll.attendance_bonus.Bonus``, 2026-11-04) adds
    its earning after the penalties - their cap is a percent of the gross
    without it - and what was decided comes back in ``result["attendance_bonus"]``.

    ``hours_over`` ("week" or "month", ``payroll.hours``, 2026-12-28) adds the
    period's hours up before anything is overtime or missing; the working
    comes back in ``result["hours"]``. Hours set by hand are taken as they are.
    """
    rules = rules or STANDARD_RULES
    hours = None
    if hours_over and worked_hours is None:
        records = period_hours.days_worked(records)
        hours = period_hours.count(
            records, hours_over, _hourly_rate(pay_basis, Decimal(rate), rules, records, days_in_month))
    counts = summarise(records)
    if worked_hours is not None:
        # Hours set by hand for the period (payroll/overrides.py, 2026-10-31).
        counts["worked_minutes"] = int(Decimal(worked_hours) * 60)
    rate = Decimal(rate)
    lines = []
    paid_off = [
        r for r in records
        if r.attendance_status in (Status.HOLIDAY, Status.WEEKLY_OFF) and r.payable_fraction > 0
    ]

    if pay_basis == EmployeeCompensation.PayBasis.MONTHLY:
        if basic_segments:
            # The monthly salary changed inside the month (A11 part 4): one Basic
            # line per rate for the calendar days it was in force.
            for segment_rate, segment_first, segment_last in basic_segments:
                days = (segment_last - segment_first).days + 1
                share = Decimal(days) / Decimal(days_in_month)
                segment_rate = Decimal(segment_rate)
                lines.append((
                    "earning", "BASIC",
                    f"Basic salary {shown(segment_rate)} ({segment_first:%d %b}–{segment_last:%d %b}, "
                    f"{days} of {days_in_month} days)",
                    share, segment_rate, earned(segment_rate * share),
                ))
        elif employed_days is not None and employed_days < days_in_month:
            # Joined or left inside the month (A11 part 3): pay the employed
            # calendar days only.
            share = Decimal(employed_days) / Decimal(days_in_month)
            lines.append((
                "earning", "BASIC",
                f"Basic salary ({employed_days} of {days_in_month} days employed)",
                share, rate, earned(rate * share),
            ))
        else:
            lines.append(("earning", "BASIC", "Basic salary", ONE, rate, earned(rate)))
        if inactive_days:
            def rate_on(day):
                for segment_rate, segment_first, segment_last in basic_segments or ():
                    if segment_first <= day <= segment_last:
                        return Decimal(segment_rate)
                return rate

            count = len(inactive_days)
            unpaid = sum((rate_on(day) for day in inactive_days), Decimal("0")) / Decimal(days_in_month)
            lines.append((
                "deduction", "INACTIVE",
                f"Inactive days ({count} of {days_in_month} days), not paid",
                Decimal(count), unpaid / Decimal(count), deducted(unpaid),
            ))
        per_day = _per_day(rules, rate, records, days_in_month)
        if per_day:
            lines.extend(_monthly_deductions(rules, per_day, records, hours))
        _nothing_earned(lines)
    elif pay_basis == EmployeeCompensation.PayBasis.DAILY:
        daily_lines, short_days = _daily_lines(rate, rules, records, hours)
        lines.extend(daily_lines)
        if short_days:
            counts["short_days"] = short_days
        if rules.daily_paid_days_off and paid_off:
            days_off = Decimal(len(paid_off))
            lines.append((
                "earning", "PAID_OFF", "Paid holidays and weekly offs",
                days_off, rate, earned(days_off * rate),
            ))
    else:
        if hours is None:
            worked = _hours(counts["worked_minutes"])
        else:
            # Inside the shifts, and what longer days made up; the rest is overtime.
            worked = _hours(hours.covered + sum(
                period_hours.shift_minutes(r) if r.attendance_status in period_hours.WORKED else r.worked_minutes
                for r in records))
        lines.append(("earning", "HOURS", "Hours worked", money(worked), rate, earned(worked * rate)))
        incomplete_minutes = sum(
            (Decimal(expected_minutes(r)) * rules.incomplete_pay
             for r in records if r.attendance_status == Status.INCOMPLETE),
            Decimal("0"),
        )
        if incomplete_minutes:
            incomplete_hours = incomplete_minutes / Decimal("60")
            lines.append((
                "earning", "INCOMPLETE", "Incomplete days (shift hours, no check-out)",
                money(incomplete_hours), rate, earned(incomplete_hours * rate),
            ))
        leave_hours = Decimal(counts["paid_leave_minutes"]) / Decimal("60")
        if leave_hours:
            lines.append(("earning", "PAID_LEAVE", "Paid leave hours", money(leave_hours), rate, earned(leave_hours * rate)))
        if rules.hourly_paid_days_off and paid_off:
            off_hours = Decimal(sum(expected_minutes(r) for r in paid_off)) / Decimal("60")
            if off_hours:
                lines.append((
                    "earning", "PAID_OFF", "Paid holidays and weekly offs (shift hours)",
                    money(off_hours), rate, earned(off_hours * rate),
                ))

    overtime_lines, overtime = _overtime_lines(pay_basis, rate, rules, records, days_in_month, overtime_override,
                                               hours)
    lines.extend(overtime_lines)

    # Allowances and recurring deductions (A11). After basic, because a
    # percentage one is a percentage of the basic actually earned this month.
    basic_earned = sum(
        (amount for kind, code, *_, amount in lines
         if kind == "earning" and code in ("BASIC", "DAYS", "HOURS")),
        Decimal("0"),
    ) - sum(
        # Basic not paid for inactive days is not earned either.
        (amount for kind, code, *_, amount in lines if kind == "deduction" and code == "INACTIVE"),
        Decimal("0"),
    )
    lines.extend(component_lines(components, basic_earned, days_in_month))

    # One-time bonus and deduction lines added on the draft (A11 part 2).
    adjustment_lines = []
    for adjustment in adjustments:
        kind = "earning" if adjustment.adjustment_type == "earning" else "deduction"
        adjustment_lines.append((len(lines), adjustment.pk))
        source = getattr(adjustment, "source_payroll_period", None)
        lines.append((
            kind, getattr(adjustment, "code", "") or (
                "CORRECTION" if source else ("BONUS" if kind == "earning" else "DEDUCTION")),
            f"{adjustment.reason} (correction for {source.name})" if source
            else adjustment.reason,
            ONE, adjustment.amount,
            earned(adjustment.amount) if kind == "earning" else deducted(adjustment.amount),
        ))

    gross = sum((amount for kind, *_, amount in lines if kind == "earning"), Decimal("0"))

    penalties = []
    if penalty_rules:
        per_day = _per_day(rules, rate, records, days_in_month) if pay_basis == "monthly" else None
        if pay_basis == "monthly" and not per_day:
            # A penalty needs a day's value even when absence is not prorated.
            per_day = rate / rules.divisor
        found = assess(
            penalty_rules, records, PayValue(pay_basis, rate, per_day, expected_minutes),
            gross=gross, max_percent=rules.max_penalty_percent,
            waived=waived, employee_key=employee_key,
        )
        for occurrence in found:
            penalties.append((len(lines), occurrence))
            lines.append((
                "deduction", "PENALTY",
                f"{occurrence.rule.name} ({occurrence.describe_days()})",
                Decimal(len(occurrence.days)), occurrence.amount / len(occurrence.days),
                occurrence.amount,
            ))

    bonus_detail = None
    if attendance_bonus is not None:
        bonus_line, bonus_detail = attendance_bonus.line(basic_earned, records)
        if bonus_line is not None:
            lines.append(bonus_line)
            gross += bonus_line[-1]

    deductions = sum((amount for kind, *_, amount in lines if kind == "deduction"), Decimal("0"))
    if not rules.allow_negative:
        # A month of absences cannot produce a negative salary.
        deductions = min(deductions, gross)
    net = money(gross - deductions)
    rounded = rules.round_net(net)
    if rounded != net:
        difference = rounded - net
        kind = "earning" if difference > 0 else "deduction"
        lines.append((kind, "ROUNDING", "Rounding", ONE, abs(difference), abs(difference)))
        if difference > 0:
            gross += difference
        else:
            deductions -= difference
    return {
        "lines": lines,
        "gross": money(gross),
        "deductions": money(deductions),
        "net": money(gross - deductions),
        "counts": dict(counts),
        "rules": rules.describe(),
        "penalties": penalties,
        "overtime": overtime,
        "adjustments": adjustment_lines,
        "attendance_bonus": bonus_detail,
        "hours": hours.describe(sum(d["paid_minutes"] for d in overtime if d.get("source") == hours.period))
        if hours is not None else None,
    }


def employee_components(company_id, first, last, employee_ids, inactive=None):
    """``{employee_id: [(kind, code, name, method, value, days)]}`` for a month.

    ``days`` counts the days of the month the row was in force and the person
    was employed, so somebody given an allowance mid-month, or who joined or
    left, is paid for the part that applied. ``inactive`` (``{employee_id:
    set of days}``) takes their inactive days out too (2026-09-29). Call
    inside no particular context; it opens the company's own.
    """
    from payroll.models import EmployeeSalaryComponent

    month_days = (last - first).days + 1
    found = {}
    with use_company(company_id):
        rows = (
            EmployeeSalaryComponent.objects.select_related("component", "employee")
            .filter(
                employee_id__in=list(employee_ids),
                status=EmployeeSalaryComponent.Status.ACTIVE,
                component__status=ActiveStatus.ACTIVE,
                effective_from__lte=last,
            )
            .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=first))
            .order_by("component__kind", "component__name", "effective_from")
        )
        for row in rows:
            employee = row.employee
            starts = max(first, row.effective_from, employee.joining_date or first)
            ends = min(last, row.effective_to or last, employee.leaving_date or last)
            days = (ends - starts).days + 1
            days -= sum(1 for day in (inactive or {}).get(row.employee_id, ())
                        if starts <= day <= ends)
            if days <= 0:
                continue
            component = row.component
            value = row.amount if component.method == component.Method.FIXED else row.percent
            found.setdefault(row.employee_id, []).append((
                component.kind, component.code, component.name,
                component.method, value, min(days, month_days),
            ))
    return found


def component_lines(components, basic_earned, days_in_month):
    """Pay lines for one month's allowances and recurring deductions.

    Each component arrives as ``(kind, code, name, method, value, days)``:
    ``days`` is how many of the month's days it was in force *and* the person
    was employed, so a component given mid-month, or a joiner, is paid for the
    part of the month it applied to - the same shape as a prorated basic.

    A percentage is a percentage of the basic actually earned this month, so a
    month worked half is not given a whole month's house rent.
    """
    lines = []
    for kind, code, name, method, value, days in components:
        whole = earned if kind == "earning" else deducted
        value = Decimal(value or 0)
        if not value:
            continue
        if method == "percent_of_basic":
            amount = whole(basic_earned * value / Decimal("100"))
            label = f"{name} ({plain(value)}% of basic)"
            quantity, unit = value / Decimal("100"), basic_earned
        else:
            share = Decimal(days) / Decimal(days_in_month) if days < days_in_month else ONE
            amount = whole(value * share)
            label = name if share == ONE else (
                f"{name} ({days} of {days_in_month} days)")
            quantity, unit = share, value
        if amount:
            lines.append((kind, code, label, quantity, unit, amount))
    return lines


def _store_penalty(company, employee, period, occurrence, currency):
    """Save one penalty and the attendance days behind it."""
    rule = occurrence.rule
    assessment = PenaltyAssessment.objects.create(
        company=company, employee=employee, penalty_rule=rule, payroll_period=period,
        period_start=occurrence.first, period_end=occurrence.last,
        occurrence_identity=f"{employee.pk}:{occurrence.identity}",
        occurrence_count=len(occurrence.days),
        deduction_minutes=occurrence.minutes,
        deduction_day_fraction=occurrence.day_fraction,
        deduction_amount=occurrence.amount,
        currency=currency,
        calculation_details={
            "rule": f"{rule.code} v{rule.version}",
            "method": rule.deduction_method,
            "values": [str(value) for _, value in occurrence.days],
            **occurrence.details,
        },
        calculated_at=timezone.now(),
    )
    PenaltyAssessmentAttendance.objects.bulk_create([
        PenaltyAssessmentAttendance(
            company=company, penalty_assessment=assessment, attendance_record=record,
            sequence_number=number, qualifying_value=Decimal(value),
            reason_snapshot={
                "status": record.attendance_status, "late_minutes": record.late_minutes,
                "worked_minutes": record.worked_minutes,
            },
        )
        for number, (record, value) in enumerate(occurrence.days, start=1)
    ])
    return assessment


@transaction.atomic
def waive_penalty(*, actor, company_id, assessment_id):
    """Waive one proposed penalty, then regenerate that month's draft salary.

    The waiver is kept across regenerations: the same occurrence is not
    charged again while the draft is rebuilt.
    """
    membership = require_structure_manager(actor, company_id)
    with use_company(company_id):
        assessment = (
            # Lock only the penalty row: FOR UPDATE cannot reach the nullable
            # side of the outer join to its period.
            PenaltyAssessment.objects.select_for_update(of=("self",)).select_related("payroll_period")
            .filter(pk=assessment_id).first()
        )
        if assessment is None:
            raise NotInThisCompany("Penalty not found in this company.")
        if assessment.status != PenaltyAssessment.Status.PROPOSED:
            raise ValidationError("Only a penalty on a draft salary can be waived.")
        assessment.status = PenaltyAssessment.Status.WAIVED
        assessment.approved_by = actor
        assessment.approved_at = timezone.now()
        assessment.save(update_fields=["status", "approved_by", "approved_at"])
        record_company_event(
            actor=actor, membership=membership, company=membership.company,
            action="penalty.waived", obj=assessment,
            before={"status": "proposed"},
            after={"status": "waived", "amount": str(assessment.deduction_amount)},
        )
        period = assessment.payroll_period
        employee_id = assessment.employee_id
    run = generate_payroll(
        actor=actor, company_id=company_id,
        year=period.end_date.year, month=period.end_date.month,
    )
    with use_company(company_id):
        return run.records.filter(employee_id=employee_id).first()


@transaction.atomic
def unwaive_penalty(*, actor, company_id, assessment_id):
    """Undo a waiver, then regenerate that month's draft salary.

    For a waiver given by mistake: the penalty goes back to proposed, so the
    next generation charges it again like any other. Only while the month is
    still a draft - a finalised month is put right with a correction instead.
    """
    membership = require_structure_manager(actor, company_id)
    with use_company(company_id):
        assessment = (
            PenaltyAssessment.objects.select_for_update(of=("self",)).select_related("payroll_period")
            .filter(pk=assessment_id).first()
        )
        if assessment is None:
            raise NotInThisCompany("Penalty not found in this company.")
        if assessment.status != PenaltyAssessment.Status.WAIVED:
            raise ValidationError("That penalty is not waived.")
        period = assessment.payroll_period
        if period is not None and PayrollRun.objects.filter(
            payroll_period=period,
            status__in=(PayrollRun.Status.POSTED, PayrollRun.Status.SUBMITTED),
        ).exists():
            raise ValidationError(
                "That month's salary is no longer a draft, so the waiver cannot be "
                "undone. Put the month right with a correction instead."
            )
        assessment.status = PenaltyAssessment.Status.PROPOSED
        assessment.approved_by = None
        assessment.approved_at = None
        assessment.save(update_fields=["status", "approved_by", "approved_at"])
        record_company_event(
            actor=actor, membership=membership, company=membership.company,
            action="penalty.waiver_undone", obj=assessment,
            before={"status": "waived"},
            after={"status": "proposed", "amount": str(assessment.deduction_amount)},
        )
        employee_id = assessment.employee_id
    if period is None:
        return None
    run = generate_payroll(
        actor=actor, company_id=company_id,
        year=period.end_date.year, month=period.end_date.month,
    )
    with use_company(company_id):
        return run.records.filter(employee_id=employee_id).first()


def salary_branches(actor, company_id, *codes):
    """``(membership, branches)`` for the salary pages (A12 part 6).

    Owner and company admin: every branch, as before. Anyone else: the
    branches where they hold one of ``codes`` (a branch manager holds them
    all in their own branches). Finalising and salary settings are not
    branch permissions and stay with the owner and company admin.
    """
    membership = require_company_membership(actor, company_id)
    if membership.role in STRUCTURE_ROLES:
        return membership, ALL_BRANCHES
    return membership, branches_for_any(actor, company_id, *codes)


def salary_month_branches(actor, company_id):
    """``(membership, branches)`` where ``actor`` sees Salary by month.

    Whoever holds salary view or prepare there, and nobody else: the
    owner/admin and the payroll manager everywhere, a branch manager or a
    person given access in their branches. No role sees pay by being a company
    login - HR and the auditor hold neither code, so see none (Ajay, 2026-09-23).
    """
    return salary_branches(actor, company_id, "salary.view", "salary.prepare")


def record_branch_id(record):
    assignment = record.employee_assignment_at_period_end
    return assignment.branch_id if assignment else None


def _bring_branches_up_to_date(company_id, year, month, branch_ids, progress=None):
    """``calculate_attendance`` for the people placed in some branches, for a
    branch's own salary: the same checks, without recalculating the company."""
    first, last = periods.bounds(company_id, year, month)
    today = timezone.localdate()
    if first > today:
        raise ValidationError("That month has not started yet.")
    if not WorkCalendar(company_id, first, min(last, today)).has_any_shift:
        raise ValidationError(
            "Set up shifts under Shifts first: a shift for each department, or a "
            "company shift. Attendance is measured against the shift."
        )
    begin = timezone.make_aware(datetime.datetime.combine(first, datetime.time.min))
    finish = timezone.make_aware(datetime.datetime.combine(last, datetime.time.max))
    with use_company(company_id):
        employee_ids = set(
            EmployeeAssignment.objects.filter(branch_id__in=branch_ids, effective_from__lte=finish)
            .filter(Q(effective_to__isnull=True) | Q(effective_to__gt=begin))
            .exclude(status="cancelled").values_list("employee_id", flat=True)
        )
    if employee_ids:
        recalculate(company_id, employee_ids=employee_ids, start=first, end=last, progress=progress)


@transaction.atomic
def period_records(company_id, first, last, pay_group=None, employee_ids=None, groups=None):
    """``({employee: [days]}, {employee_id: days paid weekly})``: the attendance
    days a salary month - or, with ``pay_group``, its week - pays, read exactly as
    ``generate_payroll`` reads them (the Attendance summary page counts the
    same days, 2026-10-31). Only days inside the employment count; when pay
    groups are in use, only the days the person is in this run's group."""
    groups = groups or paygroups.Groups(company_id, first, last)
    group_id = pay_group.pk if pay_group is not None else None
    records_by_employee = {}
    with use_company(company_id):
        days = (AttendanceRecord.objects.select_related(
            "employee", "employee_assignment", "employee_assignment__department", "leave_day", "shift")
            .filter(work_date__gte=first, work_date__lte=last)
            .order_by("employee_id", "work_date"))
        if employee_ids is not None:
            days = days.filter(employee_id__in=list(employee_ids))
        for record in days:
            records_by_employee.setdefault(record.employee, []).append(record)
    weekly_days = {}
    for employee, records in list(records_by_employee.items()):
        start = max(first, employee.joining_date or first)
        end = min(last, employee.leaving_date or last)
        records = [r for r in records if start <= r.work_date <= end]
        if groups.any:
            # Only the days they are in this run's pay group (Monthly
            # staff: none); the others are paid by the other run.
            mine = [r for r in records if groups.group_id(
                employee.pk, r.employee_assignment.department_id, r.work_date) == group_id]
            weekly_days[employee.pk] = len(records) - len(mine)
            records = mine
        records_by_employee[employee] = records
    return records_by_employee, weekly_days


def generate_payroll(*, actor, company_id, year=None, month=None, branch_ids=None,
                     pay_group=None, week=None, progress=None, employee_ids=None):
    """Recalculate the month's attendance, then (re)build its draft salary run.

    With ``pay_group`` and ``week`` (a day in it), the weekly pay group's run
    for that week instead (2026-10-24, payroll/paygroups.py): the whole
    company's members only, paid for the days they are in the group. The
    Monthly staff's month leaves those days out.

    ``branch_ids`` (A12 part 6): a branch prepares its own salary. Only the
    people whose placement at the end of the month is in those branches are
    rebuilt; everybody else's draft payslip stays exactly as it was. The run
    stays one per month for the company, finalised once by the owner or admin.

    ``employee_ids`` (2026-12-30, payroll/refresh.py): only these people's
    payslips are worked out again after a change by hand. The change was
    allowed where it was made, so this asks for no salary access of its own;
    no page passes it.

    ``progress(stage, done, total)``, if given, is told how far it is: stage
    "attendance" per person recalculated, then "salary" per payslip
    (payroll/generate_jobs.py shows it on the Salary page, 2026-11-01).
    """
    def attendance_progress(done, total):
        if progress is not None:
            progress("attendance", done, total)

    if pay_group is not None:
        if branch_ids is not None:
            raise ValidationError("A weekly pay group's week is generated for the whole company.")
        first, last = paygroups.week_of(pay_group, week)
        year, month = last.year, last.month
    if employee_ids is not None:
        membership = require_company_membership(actor, company_id)
        employee_ids = set(employee_ids)
        if pay_group is None:
            first, last = periods.bounds(company_id, year, month)
        recalculate(company_id, employee_ids=employee_ids, start=first, end=last)
    elif branch_ids is None:
        # The whole month: the owner/admin, or the payroll manager, who
        # prepares salary in every branch.
        membership, prepare = salary_branches(actor, company_id, "salary.prepare")
        if prepare is not ALL_BRANCHES:
            raise PermissionDenied(
                "Generating the whole month needs owner, company administrator or "
                "payroll manager access."
            )
        if pay_group is None:
            first, last = periods.bounds(company_id, year, month)
        calculate_attendance(actor=actor, company_id=company_id, year=year, month=month,
                             first=first, last=last,
                             progress=attendance_progress if progress is not None else None)
    else:
        membership = require_company_membership(actor, company_id)
        branch_ids = {int(branch_id) for branch_id in branch_ids}
        if not branch_ids or not all(
            can(actor, company_id, "salary.prepare", branch_id) for branch_id in branch_ids
        ):
            raise PermissionDenied("You can generate salary only for branches where you may prepare it.")
        _bring_branches_up_to_date(company_id, year, month, branch_ids,
                                   progress=attendance_progress if progress is not None else None)
    # The salary month's own dates: the calendar month, or e.g. 26 Sep - 25 Oct
    # for "October" (payroll/periods.py, 2026-10-24).
    if pay_group is None:
        first, last = periods.bounds(company_id, year, month)
        full_days = periods.full_days(company_id, year, month)
        period_name = periods.name(year, month)
    else:
        # Allowances and recurring deductions come once a month, in the last
        # week that ends in it (the senior's choice).
        full_days = calendar.monthrange(last.year, last.month)[1]
        period_name = paygroups.week_name(first, last)
    groups = paygroups.Groups(company_id, first, last)
    period_end = timezone.make_aware(
        datetime.datetime.combine(last, datetime.time.max)
    )

    rules = rules_for(company_id, first)
    hours_over = period_hours.period_for(rules, pay_group)
    penalty_rules = rules_in_force(company_id, first)

    with use_company(company_id):
        settings = PayrollSettings.objects.first()
        default_currency = settings.currency if settings else membership.company.currency
        period, _ = PayrollPeriod.objects.get_or_create(
            company=membership.company, start_date=first, end_date=last,
            defaults={"name": period_name, "created_by": actor, "updated_by": actor},
        )
        runs_here = PayrollRun.objects.filter(payroll_period=period, pay_group=pay_group)
        if runs_here.filter(status=PayrollRun.Status.POSTED).exists():
            raise ValidationError("This month's salary is finalised and cannot be regenerated.")
        if runs_here.filter(status=PayrollRun.Status.SUBMITTED).exists():
            raise ValidationError(
                "This month's salary is waiting for approval. Send it back before "
                "generating it again."
            )

        records_by_employee, weekly_days = period_records(company_id, first, last, pay_group, groups=groups,
                                                          employee_ids=employee_ids)
        # A branch's people, or the ones just changed: the rest stay as they are.
        partial = branch_ids is not None or employee_ids is not None
        if branch_ids is not None:
            # A branch's own salary: the people placed there at the month's end.
            records_by_employee = {
                employee: records for employee, records in records_by_employee.items()
                if records and records[-1].employee_assignment.branch_id in branch_ids
            }
        rebuilt = {employee.pk for employee in records_by_employee}
        overtime_by_hand = overtime_overrides.active(company_id, period, pay_group, list(rebuilt))
        # Validate before replacing any payslips: generation is incremental.
        for employee, employee_days in records_by_employee.items():
            manual = overtime_by_hand.get(employee.pk)
            if manual is not None:
                overtime_overrides.validate_for_generation(manual, employee, employee_days, rules, last)

        run = runs_here.filter(status=PayrollRun.Status.DRAFT).first()
        previous_skipped = {}
        if run is None:
            run = PayrollRun.objects.create(
                company=membership.company, payroll_period=period, pay_group=pay_group,
                created_by=actor, updated_by=actor,
            )
        else:
            # Regenerating a draft replaces it: all of it, or a branch's people.
            replaced = run.records.all()
            if partial:
                replaced = replaced.filter(employee_id__in=rebuilt)
                previous_skipped = {
                    int(employee_id): name
                    for employee_id, name in (run.totals_snapshot.get("skipped") or {}).items()
                    if int(employee_id) not in rebuilt
                }
            PayrollLine.objects.filter(payroll_record__in=replaced).delete()
            replaced.delete()
        # Proposed penalties are recalculated; a waived one is kept and its
        # occurrence is not charged again.
        proposed = PenaltyAssessment.objects.filter(
            payroll_period=period, status=PenaltyAssessment.Status.PROPOSED
        )
        if partial:
            proposed = proposed.filter(employee_id__in=rebuilt)
        PenaltyAssessmentAttendance.objects.filter(penalty_assessment__in=proposed).delete()
        proposed.delete()
        waived = set(
            PenaltyAssessment.objects.filter(
                payroll_period=period, status=PenaltyAssessment.Status.WAIVED
            ).values_list("occurrence_identity", flat=True)
        )
        adjustments_by_employee = {}
        for adjustment in PayrollAdjustment.objects.select_related(
            "source_payroll_period"
        ).filter(
            target_payroll_period=period, status=PayrollAdjustment.Status.ACTIVE
        ).order_by("pk"):
            adjustments_by_employee.setdefault(adjustment.employee_id, []).append(adjustment)

        # What each payslip is being calculated from, kept on the payslip so
        # a day fixed afterwards is caught before the month is approved.
        fingerprints = attendance_fingerprints(
            company_id, period, [employee.pk for employee in records_by_employee])
        # Their inactive days inside the employment this month (2026-09-29).
        found =inactive_periods.periods(company_id, [e.pk for e in records_by_employee],
                                         first, last)
        inactive_by_employee = {
            employee.pk: inactive_periods.days(
                found.get(employee.pk, ()), max(first, employee.joining_date or first),
                min(last, employee.leaving_date or last))
            for employee in records_by_employee if employee.pk in found
        }
        # Present days (or hours) set by hand for this period (2026-10-31).
        by_hand = overrides.active(company_id, first, last, [e.pk for e in records_by_employee])
        # Allowances and recurring deductions in force this month, per person.
        if pay_group is None:
            components_by_employee = employee_components(
                company_id, first, last, [employee.pk for employee in records_by_employee],
                inactive=inactive_by_employee)
        elif paygroups.is_last_week_of_month(last):
            components_by_employee = employee_components(
                company_id, last.replace(day=1), last.replace(day=full_days),
                [employee.pk for employee in records_by_employee])
        else:
            components_by_employee = {}

        # Attendance bonus (2026-11-04, payroll/attendance_bonus.py).
        bonus_kind = attendance_bonus.kind_for(
            rules, pay_group, last, pay_group is not None and paygroups.is_last_week_of_month(last))
        bonus_rates = attendance_bonus.rates(company_id) if bonus_kind else None
        bonus_window = None
        if bonus_kind == attendance_bonus.WEEKLY_BY_MONTH:
            # The weeks that end in this month: their days, read as each week's run reads them.
            window_first = paygroups.weeks_in_month(pay_group, last.year, last.month)[0][0]
            window_records, window_other = period_records(
                company_id, window_first, last, pay_group,
                employee_ids=[employee.pk for employee in records_by_employee],
                groups=paygroups.Groups(company_id, window_first, last))
            window_inactive = inactive_periods.periods(
                company_id, [employee.pk for employee in records_by_employee], window_first, last)
            weeks = [(week_first, week_last, overrides.active(
                         company_id, week_first, week_last, [employee.pk for employee in records_by_employee]))
                     for week_first, week_last in paygroups.weeks_in_month(pay_group, last.year, last.month)]
            bonus_window = (window_first, {e.pk: days for e, days in window_records.items()}, window_inactive,
                            window_other, weeks)

        skipped = dict(previous_skipped)
        on_monthly = {}
        skipped_now = []
        for index, (employee, records) in enumerate(records_by_employee.items()):
            if progress is not None:
                progress("salary", index, len(records_by_employee))
            if not records:
                continue
            start = max(first, employee.joining_date or first)
            end = min(last, employee.leaving_date or last)
            # Monthly staff: the days they were weekly are not paid here.
            employed_days = (end - start).days + 1 - weekly_days.get(employee.pk, 0)
            if pay_group is not None:
                employed_days = full_days
            compensation = _compensation_at(employee, period_end) or _compensation_at(
                employee, timezone.make_aware(datetime.datetime.combine(records[-1].work_date, datetime.time.max))
            )
            if compensation is None:
                skipped[employee.pk] = employee.full_name
                skipped_now.append(employee.full_name)
                continue
            if pay_group is not None and compensation.pay_basis == EmployeeCompensation.PayBasis.MONTHLY:
                # A monthly salary is paid by the month, not the week: a whole
                # month's basic would land in one week.
                on_monthly[employee.pk] = employee.full_name
                continue
            override = by_hand.get(employee.pk)
            overtime_override = overtime_by_hand.get(employee.pk)
            records = overrides.apply(records, override)
            basic_segments = (
                _monthly_segments(employee, start, end)
                if compensation.pay_basis == EmployeeCompensation.PayBasis.MONTHLY else None
            )
            bonus = None
            if bonus_kind:
                source, percent, amount = attendance_bonus.pick(
                    rules, bonus_rates, employee.pk, records[-1].employee_assignment.department_id)
                bonus = attendance_bonus.Bonus(
                    kind=bonus_kind, min_days=attendance_bonus.min_days_for(rules, bonus_kind),
                    percent=percent, amount=amount, source=source)
                if bonus_window is not None:
                    window_first, window_days, window_inactive, window_other, weeks = bonus_window
                    # Week by week, as each week's payslip sees it: its days set
                    # by hand applied, its basic worked out the same way.
                    bonus.records, bonus.basic = [], Decimal("0")
                    mine = window_days.get(employee.pk, [])
                    for week_first, week_last, by_hand_then in weeks:
                        week_override = by_hand_then.get(employee.pk)
                        week_days = overrides.apply(
                            [r for r in mine if week_first <= r.work_date <= week_last], week_override)
                        bonus.records.extend(week_days)
                        bonus.basic += attendance_bonus.basic_of(calculate_pay(
                            compensation.pay_basis, compensation.base_rate, week_days,
                            rules=rules, days_in_month=full_days, hours_over=hours_over,
                            worked_hours=(week_override.hours if week_override is not None
                                          and week_override.present_days is None else None))["lines"])
                    bonus.blocked = attendance_bonus.blocked_by(
                        employee, window_first, last, inactive=bool(window_inactive.get(employee.pk)),
                        other_run=bool(window_other.get(employee.pk)))
                else:
                    bonus.blocked = attendance_bonus.blocked_by(
                        employee, first, last, inactive=bool(inactive_by_employee.get(employee.pk)),
                        other_run=bool(weekly_days.get(employee.pk)))
            result = calculate_pay(
                compensation.pay_basis, compensation.base_rate, records,
                rules=rules, days_in_month=full_days,
                penalty_rules=penalty_rules, waived=waived, employee_key=f"{employee.pk}:",
                adjustments=adjustments_by_employee.get(employee.pk, ()),
                components=components_by_employee.get(employee.pk, ()),
                employed_days=employed_days,
                basic_segments=basic_segments,
                inactive_days=sorted(inactive_by_employee.get(employee.pk, ())),
                worked_hours=override.hours if override is not None and override.present_days is None else None,
                attendance_bonus=bonus,
                overtime_override=overtime_override,
                hours_over=hours_over,
            )
            payroll_record = PayrollRecord.objects.create(
                company=membership.company, payroll_run=run, employee=employee,
                employee_assignment_at_period_end=records[-1].employee_assignment,
                currency=compensation.currency or default_currency,
                gross_earnings=result["gross"], total_deductions=result["deductions"],
                net_pay=result["net"],
                calculation_snapshot={
                    "pay_basis": compensation.pay_basis,
                    "base_rate": str(compensation.base_rate),
                    "compensation_id": compensation.pk,
                    "employed_days": employed_days,
                    "basic_segments": [
                        [str(rate), first_day.isoformat(), last_day.isoformat()]
                        for rate, first_day, last_day in (basic_segments or [])
                    ],
                    # What this payslip was calculated from, so a day fixed
                    # afterwards is caught before the month is approved.
                    "attendance": fingerprints.get(employee.pk, ""),
                    "counts": result["counts"],
                    "rules": result["rules"],
                    "overtime": result["overtime"],
                    "hours": result["hours"],
                    "override": overrides.describe(override),
                    "overtime_override": overtime_overrides.describe(overtime_override),
                    "attendance_bonus": result["attendance_bonus"],
                },
            )
            currency = compensation.currency or default_currency
            assessments = {
                index: _store_penalty(
                    membership.company, employee, period, occurrence, currency
                )
                for index, occurrence in result["penalties"]
            }
            adjusted = dict(result["adjustments"])
            PayrollLine.objects.bulk_create([
                PayrollLine(
                    company=membership.company, payroll_record=payroll_record,
                    line_type=kind, code=code, description=label,
                    quantity=money(quantity), rate=rate, amount=amount, sequence=index,
                    penalty_assessment=assessments.get(index),
                    payroll_adjustment_id=adjusted.get(index),
                    is_manual=index in adjusted or (overtime_override is not None and code in ("OVERTIME", "DAY_OFF_WORK")),
                    source_type=(
                        "penalty" if index in assessments
                        else "adjustment" if index in adjusted
                        else "overtime_override" if overtime_override is not None and code in ("OVERTIME", "DAY_OFF_WORK") else ""
                    ),
                )
                for index, (kind, code, label, quantity, rate, amount) in enumerate(result["lines"])
            ])

        if progress is not None:
            progress("salary", len(records_by_employee), len(records_by_employee))
        # Totals over the whole run: after a branch regenerates, the other
        # branches' payslips are still in it.
        totals = run.records.aggregate(
            employees=Count("pk"), gross=Sum("gross_earnings"),
            deductions=Sum("total_deductions"), net=Sum("net_pay"),
        )
        penalty_totals = PenaltyAssessment.objects.filter(
            payroll_period=period, status=PenaltyAssessment.Status.PROPOSED
        ).aggregate(count=Count("pk"), amount=Sum("deduction_amount"))
        before = run.totals_snapshot or {}
        if employee_ids is None:
            run.generated_by = actor
            run.policy_version = rules.version
            run.calculation_finished_at = timezone.now()
        run.totals_snapshot = {
            "employees": totals["employees"],
            "gross": str(money(totals["gross"] or 0)),
            "deductions": str(money(totals["deductions"] or 0)),
            "net": str(money(totals["net"] or 0)),
            "skipped_without_salary": list(skipped.values()),
            "skipped": {str(employee_id): name for employee_id, name in skipped.items()},
            # Weekly runs: members on a monthly salary, left out (2026-10-24).
            "on_monthly_salary": sorted(on_monthly.values()),
            "rules": rules.describe(),
            "penalties": penalty_totals["count"],
            "penalty_amount": str(money(penalty_totals["amount"] or 0)),
            "penalty_rules": [f"{rule.code} v{rule.version}" for rule in penalty_rules],
        }
        if employee_ids is not None:
            # What describes the whole run stays as it was generated.
            run.totals_snapshot.update({key: before[key] for key in (
                "on_monthly_salary", "rules", "penalty_rules") if key in before})
        run.updated_by = actor
        run.save()
        after = dict(run.totals_snapshot)
        if branch_ids is not None:
            after.update(branches=sorted(branch_ids), rebuilt=len(rebuilt))
        record_company_event(
            actor=actor, membership=membership, company=membership.company,
            action="payroll.generated" if employee_ids is None else "payroll.payslips_updated",
            obj=run, after=after if employee_ids is None else {
                "employees": sorted(rebuilt), "net": after["net"]},
        )
    # Who this pass skipped (for the message); the snapshot keeps the month's list.
    run.skipped_now = skipped_now
    return run


#: The fields of an attendance day that a payslip is calculated from. A day
#: rewritten with the same values (the screens recalculate an open month on
#: every view) must not count as a change; a real fix must.
FINGERPRINT_FIELDS = (
    "work_date", "attendance_status", "worked_minutes", "total_minutes",
    "late_minutes", "early_out_minutes", "payable_fraction",
    "approved_overtime_minutes", "leave_day_id",
)


def attendance_fingerprints(company_id, period, employee_ids=None):
    """``{employee_id: digest}`` of the attendance a month's pay comes from."""
    import hashlib

    fields = FINGERPRINT_FIELDS
    rules = rules_for(company_id, period.start_date)
    if rules.balance_weekly or rules.balance_monthly:
        # Hours counted over the period read these two as well (payroll/hours.py).
        fields += ("shift_minutes", "after_shift_minutes")
    rows = {}
    with use_company(company_id):
        days = AttendanceRecord.objects.filter(
            work_date__gte=period.start_date, work_date__lte=period.end_date,
        ).order_by("employee_id", "work_date")
        if employee_ids is not None:
            days = days.filter(employee_id__in=list(employee_ids))
        for values in days.values_list("employee_id", *fields):
            rows.setdefault(values[0], []).append(
                "|".join(str(value) for value in values[1:]))
        # Present days set by hand change the pay as a fixed day does (2026-10-31).
        by_hand = DaysOverride.objects.filter(
            start_date=period.start_date, end_date=period.end_date, status=DaysOverride.Status.ACTIVE)
        if employee_ids is not None:
            by_hand = by_hand.filter(employee_id__in=list(employee_ids))
        for pk, employee_id, present_days, hours in by_hand.values_list(
                "pk", "employee_id", "present_days", "hours"):
            if employee_id in rows:
                rows[employee_id].append(f"by hand|{pk}|{present_days}|{hours}")
    return {
        employee_id: hashlib.sha256("\n".join(lines).encode()).hexdigest()
        for employee_id, lines in rows.items()
    }


def attendance_changed_since(company_id, run):
    """How many payslips were calculated from attendance that has since changed.

    Compares what each payslip was built from with what is stored now, by
    value - so recalculating a day without changing it (which the attendance
    screens do for an open month on every view) is not a change, and a fixed
    day is.
    """
    if run is None:
        return 0
    with use_company(company_id):
        stored = dict(run.records.values_list("employee_id", "calculation_snapshot"))
    if not stored:
        return 0
    now = attendance_fingerprints(company_id, run.payroll_period, list(stored))
    return sum(
        1 for employee_id, snapshot in stored.items()
        if (snapshot or {}).get("attendance")
        and (snapshot or {}).get("attendance") != now.get(employee_id)
    )


def _run_for_month(company_id, year, month, status, pay_group=None, week=None):
    """The Monthly staff's run for a salary month, or (``pay_group``, ``week``)
    a weekly pay group's run for the week holding ``week``."""
    if pay_group is not None:
        first, last = paygroups.week_of(pay_group, week)
    else:
        first, last = periods.bounds(company_id, year, month)
    return PayrollRun.objects.select_for_update(of=("self",)).select_related("payroll_period").filter(
        payroll_period__start_date=first, payroll_period__end_date=last, status=status,
        pay_group=pay_group,
    ).first()


def _is_approver(actor, company_id):
    """The company's owner/administrator - there is exactly one per company
    (accounts: uniq_current_company_administrator)."""
    from accounts.models import CompanyMembership

    return CompanyMembership.all_objects.filter(
        company_id=company_id, user=actor, status=CompanyMembership.Status.ACTIVE,
        role__in=STRUCTURE_ROLES,
    ).exists()


def approval_blocker(actor, company_id, run):
    """Why ``actor`` may not approve ``run`` right now, or None if they may.

    Whoever prepares salary submits it - a branch manager with salary access,
    and later the payroll manager - and the owner/administrator approves it:
    two people see the month before employees do. A company has exactly one
    owner/administrator, so when they prepared the month themselves they
    approve their own submission; there is nobody else to ask.
    """
    if run is None or run.status != PayrollRun.Status.SUBMITTED:
        return "This month's salary is not waiting for approval."
    if not _is_approver(actor, company_id):
        return "Only the owner or company administrator can approve salary."
    return None


@transaction.atomic
def submit_payroll(*, actor, company_id, year=None, month=None, pay_group=None, week=None):
    """Send a month's draft salary for approval (A11: finalise with approval).

    Whoever may prepare salary submits: the owner/administrator, or a branch
    manager with salary access (the month is one run for the company, so a
    branch submits all of it; the approver sees every branch and can send it
    back). Nothing about the month can change while it waits - Generate and
    the bonus/deduction lines refuse - so the approver approves exactly what
    was submitted.
    """
    from payroll import overtime

    membership, prepare = salary_branches(actor, company_id, "salary.prepare")
    if not prepare:
        raise PermissionDenied("Submitting salary needs access to prepare it.")
    with use_company(company_id):
        run = _run_for_month(company_id, year, month, PayrollRun.Status.DRAFT, pay_group, week)
        if run is None:
            if _run_for_month(company_id, year, month, PayrollRun.Status.SUBMITTED, pay_group, week):
                raise ValidationError("This month's salary is already waiting for approval.")
            raise ValidationError("Generate this month's salary before submitting it.")
        overtime_overrides.require_current(company_id, run)
        if overtime.decided_after(company_id, run):
            raise ValidationError(
                "Overtime was decided after this salary was generated. "
                "Generate the month again, then submit it."
            )
        run.status = PayrollRun.Status.SUBMITTED
        run.submitted_by = actor
        run.submitted_at = timezone.now()
        run.returned_by = None
        run.returned_at = None
        run.return_reason = ""
        run.updated_by = actor
        run.save()
        record_company_event(
            actor=actor, membership=membership, company=membership.company,
            action="payroll.submitted", obj=run,
            before={"status": PayrollRun.Status.DRAFT},
            after={"status": PayrollRun.Status.SUBMITTED, "net": run.totals_snapshot.get("net")},
        )
    return run


@transaction.atomic
def approve_payroll(*, actor, company_id, year=None, month=None, pay_group=None, week=None):
    """Approve a submitted month: it is finalised.

    Employees then see their payslips, and the month's attendance and overtime
    stop changing (``attendance.services.locked_ranges`` reads the status).
    """
    from payroll import overtime

    membership = require_structure_manager(actor, company_id)
    with use_company(company_id):
        run = _run_for_month(company_id, year, month, PayrollRun.Status.SUBMITTED, pay_group, week)
        refusal = approval_blocker(actor, company_id, run)
        if refusal:
            raise ValidationError(refusal)
        overtime_overrides.require_current(company_id, run)
        if overtime.decided_after(company_id, run):
            raise ValidationError(
                "Overtime was decided after this salary was generated. "
                "Send it back, generate the month again, then submit it."
            )
        changed = attendance_changed_since(company_id, run)
        if changed:
            # Approving here would finalise figures that no longer match the
            # attendance they came from (Ajay, 2026-09-23).
            raise ValidationError(
                f"Attendance changed for {changed} "
                f"{'person' if changed == 1 else 'people'} since this was prepared "
                "— generate it again. Send it back, generate the month, then submit it."
            )
        run.status = PayrollRun.Status.POSTED
        run.posted_by = actor
        run.posted_at = timezone.now()
        run.updated_by = actor
        run.save()
        PenaltyAssessment.objects.filter(
            payroll_period=run.payroll_period, status=PenaltyAssessment.Status.PROPOSED,
            employee_id__in=run.records.values("employee_id"),
        ).update(status=PenaltyAssessment.Status.POSTED)
        record_company_event(
            actor=actor, membership=membership, company=membership.company,
            action="payroll.finalised", obj=run,
            before={"status": PayrollRun.Status.SUBMITTED},
            after={"status": PayrollRun.Status.POSTED, "net": run.totals_snapshot.get("net"),
                   "submitted_by": run.submitted_by_id, "approved_by": actor.pk},
        )
    return run


@transaction.atomic
def return_payroll(*, actor, company_id, year=None, month=None, reason="", pay_group=None,
                   week=None):
    """Send a submitted month back to Draft, with a reason.

    The owner/administrator sends it back to have it corrected; whoever
    submitted it can also take it back themselves on noticing a mistake.
    """
    membership = require_company_membership(actor, company_id)
    reason = str(reason or "").strip()
    with use_company(company_id):
        run = _run_for_month(company_id, year, month, PayrollRun.Status.SUBMITTED, pay_group, week)
        if run is None:
            raise ValidationError("This month's salary is not waiting for approval.")
        if not (_is_approver(actor, company_id) or run.submitted_by_id == actor.pk):
            raise PermissionDenied(
                "Only the owner or company administrator, or whoever submitted it, "
                "can send it back."
            )
        if not reason:
            raise ValidationError({"reason": "Say what needs changing, so it can be fixed."})
        run.status = PayrollRun.Status.DRAFT
        run.returned_by = actor
        run.returned_at = timezone.now()
        run.return_reason = reason
        run.updated_by = actor
        run.save()
        record_company_event(
            actor=actor, membership=membership, company=membership.company,
            action="payroll.returned", obj=run,
            before={"status": PayrollRun.Status.SUBMITTED, "submitted_by": run.submitted_by_id},
            after={"status": PayrollRun.Status.DRAFT, "reason": reason},
        )
    return run


@transaction.atomic
def reopen_payroll(*, actor, company_id, year=None, month=None, reason="", pay_group=None,
                   week=None):
    """Undo a finalise, for a mistake: the month becomes a draft again. Audited with the reason."""
    membership = require_structure_manager(actor, company_id)
    reason = str(reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Give a reason for undoing the finalise."})
    with use_company(company_id):
        run = _run_for_month(company_id, year, month, PayrollRun.Status.POSTED, pay_group, week)
        if run is None:
            raise ValidationError("This month's salary is not finalised.")
        before = {"status": run.status, "posted_by": run.posted_by_id,
                  "posted_at": run.posted_at.isoformat() if run.posted_at else None}
        run.status = PayrollRun.Status.DRAFT
        run.posted_by = None
        run.posted_at = None
        run.updated_by = actor
        run.save()
        PenaltyAssessment.objects.filter(
            payroll_period=run.payroll_period, status=PenaltyAssessment.Status.POSTED,
            employee_id__in=run.records.values("employee_id"),
        ).update(status=PenaltyAssessment.Status.PROPOSED)
        record_company_event(
            actor=actor, membership=membership, company=membership.company,
            action="payroll.reopened", obj=run, before=before,
            after={"status": PayrollRun.Status.DRAFT, "reason": reason},
        )
    return run


def _preparer(actor, company_id, record):
    """``(membership, branch_ids)``: who may change a draft payslip's lines.

    Owner and company admin: any payslip, and the whole month is regenerated
    as before. Someone who may prepare salary in the payslip's branch (A12
    part 6): that branch is regenerated.
    """
    membership, branches = salary_branches(actor, company_id, "salary.prepare")
    if branches is ALL_BRANCHES:
        return membership, None
    branch_id = record_branch_id(record) if record else None
    if branch_id is None or branch_id not in branches:
        raise PermissionDenied("You can change payslips only in branches where you may prepare salary.")
    return membership, {branch_id}


def _regenerated_record(actor, company_id, period, employee_id, branch_ids=None):
    run = generate_payroll(
        actor=actor, company_id=company_id,
        year=period.end_date.year, month=period.end_date.month, branch_ids=branch_ids,
    )
    with use_company(company_id):
        return run.records.filter(employee_id=employee_id).first()


@transaction.atomic
def add_adjustment(*, actor, company_id, record_id, adjustment_type, amount, reason):
    """Add a one-time bonus or deduction to a draft payslip, then regenerate the month."""
    if not salary_branches(actor, company_id, "salary.prepare")[1]:
        raise PermissionDenied("Adding bonus or deduction lines needs access to prepare salary.")
    if adjustment_type not in PayrollAdjustment.AdjustmentType.values:
        raise ValidationError({"adjustment_type": "Choose Bonus or Deduction."})
    try:
        amount = Decimal(str(amount))
    except ArithmeticError:
        amount = Decimal("0")
    if not amount > 0:
        raise ValidationError({"amount": "Enter an amount above zero."})
    reason = str(reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Give a reason; it is shown on the payslip."})
    with use_company(company_id):
        record = PayrollRecord.objects.select_related(
            "payroll_run__payroll_period", "employee_assignment_at_period_end"
        ).filter(pk=record_id).first()
        if record is None:
            raise NotInThisCompany("Payslip not found in this company.")
        membership, branch_ids = _preparer(actor, company_id, record)
        if record.payroll_run.status != PayrollRun.Status.DRAFT:
            raise ValidationError(
                "Bonus and deduction lines can only change while the salary is a draft."
            )
        period = record.payroll_run.payroll_period
        adjustment = PayrollAdjustment(
            company=membership.company, employee_id=record.employee_id,
            target_payroll_period=period, adjustment_type=adjustment_type,
            amount=amount, reason=reason, created_by=actor, updated_by=actor,
        )
        adjustment.full_clean()
        adjustment.save()
        record_company_event(
            actor=actor, membership=membership, company=membership.company,
            action="payroll.adjustment_added", obj=adjustment,
            after={"employee_id": record.employee_id, "type": adjustment_type,
                   "amount": str(amount), "reason": reason},
        )
        employee_id = record.employee_id
    return _regenerated_record(actor, company_id, period, employee_id, branch_ids)


def open_period_after(company_id, period, months=12):
    """The first month after ``period`` whose salary is not finalised.

    A correction is paid in the next month; if that one is finalised too it
    moves to the one after. The period row is made if the month has none yet,
    so a correction can be raised before anybody generates that month.
    """
    first = period.end_date + datetime.timedelta(days=1)
    with use_company(company_id):
        for _ in range(months):
            year, month = periods.month_of(company_id, first)
            start, end = periods.bounds(company_id, year, month)
            row, _made = PayrollPeriod.objects.get_or_create(
                company_id=company_id, start_date=start, end_date=end,
                defaults={"name": periods.name(year, month)},
            )
            if not PayrollRun.objects.filter(
                payroll_period=row, status=PayrollRun.Status.POSTED
            ).exists():
                return row
            first = end + datetime.timedelta(days=1)
    raise ValidationError(
        "Every month after this one is finalised too. Undo a finalise to make "
        "room for the correction."
    )


@transaction.atomic
def correct_finalised_month(*, actor, company_id, record_id, adjustment_type, amount, reason):
    """Put right a month already finalised, in the first month still open.

    The finalised month is never touched - what was paid stays what was paid,
    and the employee's payslip for it does not change under them. The money
    is paid as a line on the next open month, saying which month it is for.
    """
    if adjustment_type not in PayrollAdjustment.AdjustmentType.values:
        raise ValidationError({"adjustment_type": "Choose Bonus or Deduction."})
    try:
        amount = Decimal(str(amount))
    except ArithmeticError:
        amount = Decimal("0")
    if not amount > 0:
        raise ValidationError({"amount": "Enter an amount above zero."})
    reason = str(reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Say what is being put right; it is shown on the payslip."})
    with use_company(company_id):
        record = PayrollRecord.objects.select_related(
            "payroll_run__payroll_period", "employee_assignment_at_period_end", "employee"
        ).filter(pk=record_id).first()
        if record is None:
            raise NotInThisCompany("Payslip not found in this company.")
        membership, branch_ids = _preparer(actor, company_id, record)
        if record.payroll_run.status != PayrollRun.Status.POSTED:
            raise ValidationError(
                "This month is not finalised. Add a bonus or deduction line to it instead."
            )
        source = record.payroll_run.payroll_period
    target = open_period_after(company_id, source)
    with use_company(company_id):
        adjustment = PayrollAdjustment(
            company=membership.company, employee_id=record.employee_id,
            target_payroll_period=target, source_payroll_period=source,
            adjustment_type=adjustment_type, amount=amount, reason=reason,
            created_by=actor, updated_by=actor,
        )
        adjustment.full_clean()
        adjustment.save()
        record_company_event(
            actor=actor, membership=membership, company=membership.company,
            action="payroll.correction_added", obj=adjustment,
            after={"employee_id": record.employee_id, "type": adjustment_type,
                   "amount": str(amount), "reason": reason,
                   "for_month": source.name, "paid_in": target.name},
        )
        # If that month is already a draft, show it there straight away.
        exists = PayrollRun.objects.filter(
            payroll_period=target, status=PayrollRun.Status.DRAFT).exists()
    if exists:
        _regenerated_record(actor, company_id, target, record.employee_id, branch_ids)
    return adjustment


def corrections_for(company_id, record):
    """Corrections raised from this finalised payslip. Call in the company."""
    return (
        PayrollAdjustment.objects.select_related("target_payroll_period")
        .filter(employee_id=record.employee_id,
                source_payroll_period=record.payroll_run.payroll_period)
        .exclude(status=PayrollAdjustment.Status.CANCELLED)
        .order_by("pk")
    )


@transaction.atomic
def remove_adjustment(*, actor, company_id, adjustment_id):
    """Remove a bonus or deduction from a draft month (kept as removed), then regenerate."""
    if not salary_branches(actor, company_id, "salary.prepare")[1]:
        raise PermissionDenied("Removing bonus or deduction lines needs access to prepare salary.")
    with use_company(company_id):
        adjustment = PayrollAdjustment.objects.select_for_update(of=("self",)).select_related(
            "target_payroll_period"
        ).filter(pk=adjustment_id, status=PayrollAdjustment.Status.ACTIVE).first()
        if adjustment is None:
            raise NotInThisCompany("Line not found in this company.")
        if adjustment.code == "LFA":
            # It belongs to an approved LFA claim: cancelling the claim takes
            # it off, so the claim and the payslip never disagree.
            raise ValidationError("This is an LFA payment. Cancel the LFA claim to take it off.")
        period = adjustment.target_payroll_period
        # The payslip it sits on decides the branch.
        record = PayrollRecord.objects.select_related("employee_assignment_at_period_end").filter(
            payroll_run__payroll_period=period, employee_id=adjustment.employee_id,
        ).order_by("-pk").first()
        membership, branch_ids = _preparer(actor, company_id, record)
        if PayrollRun.objects.filter(
            payroll_period=period,
            status__in=(PayrollRun.Status.POSTED, PayrollRun.Status.SUBMITTED),
        ).exists():
            raise ValidationError(
                "Bonus and deduction lines can only change while the salary is a draft."
            )
        adjustment.status = PayrollAdjustment.Status.CANCELLED
        adjustment.updated_by = actor
        adjustment.save()
        record_company_event(
            actor=actor, membership=membership, company=membership.company,
            action="payroll.adjustment_removed", obj=adjustment,
            before={"status": "active"},
            after={"status": "cancelled", "amount": str(adjustment.amount), "reason": adjustment.reason},
        )
        employee_id = adjustment.employee_id
    return _regenerated_record(actor, company_id, period, employee_id, branch_ids)
