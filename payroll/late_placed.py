"""People placed late, counted in earlier periods (2026-12-01).

Attendance days are only built while someone has a placement (branch and
department). A person added - or placed in a department - after they had
started working has no days before that date, so an earlier week or month
on Attendance -> Summary did not list them, their present days could not be
set, and that salary did not pay them.

``candidates`` lists, for a period, the people whose first placement began
after the period started. ``count_from`` moves the start back to a date:

- the joining date, when it is later (days before it are never counted);
- the first placement (the same branch, department and designation);
- the first salary row, when it starts later (only for someone who may
  prepare salary - HR does not touch pay);
- their own weekly pay group row, when it starts later.

Then their attendance is rebuilt from that date: days with no scans are
absent, and the present days are set on the Summary as for anyone else.
Nothing is moved into a finalised salary, and every change is audited.
"""

import datetime
from zoneinfo import ZoneInfo

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q

from access_control.branch_access import ALL_BRANCHES, can
from common.tenant import use_company

REASON = "Counted from an earlier date on Attendance -> Summary"


def _zone(company):
    return ZoneInfo(getattr(company, "timezone", None) or "UTC")


def _first_rows(employee_ids):
    """``{employee_id: first placement}`` (not cancelled), inside a company context."""
    from employees.models import EmployeeAssignment

    first = {}
    for row in (EmployeeAssignment.objects.filter(employee_id__in=list(employee_ids))
                .exclude(status__in=["cancelled", "draft"])
                .select_related("branch", "department", "employee").order_by("effective_from", "pk")):
        first.setdefault(row.employee_id, row)
    return first


def candidates(company_id, first, last, pay_group, branches):
    """People in reach whose first placement began
    after ``first``: ``[{employee, placement, placed_on, likely}]``, the likely
    ones first - joined by the period's end, or scanned during it."""
    from devices.models import PunchEvent
    from employees.models import Employee, EmployeeAssignment
    from payroll import paygroups
    from tenants.models import Company

    company = Company.objects.get(pk=company_id)
    zone = _zone(company)
    starts = datetime.datetime.combine(first, datetime.time.min, tzinfo=zone)
    ends = datetime.datetime.combine(last + datetime.timedelta(days=1), datetime.time.min, tzinfo=zone)
    with use_company(company_id):
        # Only people whose placement began after the period's first day can be missing from it.
        ids = set(EmployeeAssignment.objects.exclude(status__in=["cancelled", "draft"])
                  .filter(effective_from__gte=starts + datetime.timedelta(days=1))
                  .values_list("employee_id", flat=True))
        if not ids:
            return []
        people = {e.pk: e for e in Employee.objects.filter(pk__in=ids)
                  .filter(Q(leaving_date__isnull=True) | Q(leaving_date__gte=first))}
        rows = {pk: row for pk, row in _first_rows(people).items()
                if row.effective_from.astimezone(zone).date() > first}
        scanned = set(PunchEvent.objects.filter(employee_id__in=list(rows), punched_at_utc__gte=starts,
                                                punched_at_utc__lt=ends)
                      .values_list("employee_id", flat=True).distinct())
    if not rows:
        return []
    # Weekly or monthly is the group they are in when placed: read up to then.
    latest = max(row.effective_from.astimezone(zone).date() for row in rows.values())
    groups = paygroups.Groups(company_id, first, max(last, latest))
    wanted = pay_group.pk if pay_group is not None else None
    found = []
    for employee_id, row in rows.items():
        if branches is not ALL_BRANCHES and row.branch_id not in branches:
            continue
        placed_on = row.effective_from.astimezone(zone).date()
        if groups.any and groups.group_id(employee_id, row.department_id, placed_on) != wanted:
            continue
        employee = people[employee_id]
        likely = employee_id in scanned or (employee.joining_date is not None and employee.joining_date <= last)
        found.append({"employee": employee, "placement": row, "placed_on": placed_on, "likely": likely,
                      "scanned": employee_id in scanned})
    found.sort(key=lambda c: (not c["likely"], c["placement"].employee_code or "", c["employee"].full_name.lower()))
    return found


def _finalised_overlap(company_id, employee_id, department_id, day, until):
    """A finalised salary of this person's kind (their weekly group, or the
    Monthly staff) between ``day`` and ``until``: nothing moves into it."""
    from payroll import paygroups
    from payroll.models import PayrollRun

    groups = paygroups.Groups(company_id, day, until)
    group_id = groups.group_id(employee_id, department_id, day) if groups.any else None
    with use_company(company_id):
        return (PayrollRun.objects.filter(status=PayrollRun.Status.POSTED, pay_group_id=group_id,
                                          payroll_period__start_date__lte=until,
                                          payroll_period__end_date__gte=day)
                .select_related("payroll_period").order_by("-payroll_period__end_date").first())


def count_from(*, actor, company_id, employee_id, day, reason=""):
    """Count ``employee_id`` from ``day``: see the module. Returns a dict of what moved."""
    from attendance.services import recalculate
    from auditlog.services import record_company_event
    from employees.models import EmployeeCompensation
    from organization.employee_detail_services import company_today
    from organization.employee_edit_services import get_employee_for_edit, is_company_wide
    from payroll import overrides
    from payroll.models import PayGroupMember

    if not isinstance(day, datetime.date):
        try:
            day = datetime.date.fromisoformat(str(day))
        except ValueError:
            raise ValidationError({"count_from": "Choose the date to count them from."})
    branches = overrides.reach(actor, company_id)
    # Placement and joining date: whoever edits employees in their branch.
    membership, employee, _current, _ = get_employee_for_edit(
        actor=actor, company_id=company_id, employee_id=employee_id, code="employees.edit")
    company = membership.company
    zone = _zone(company)
    today = company_today(company)
    if day > today:
        raise ValidationError({"count_from": "Choose a date up to today."})
    with use_company(company_id):
        placement = _first_rows([employee.pk]).get(employee.pk)
    if placement is None:
        raise ValidationError("They have no placement yet: place them on their employee page first.")
    if branches is not ALL_BRANCHES and placement.branch_id not in branches:
        raise PermissionDenied("You can only change attendance in branches you look after.")
    placed_on = placement.effective_from.astimezone(zone).date()
    if day >= placed_on:
        raise ValidationError({"count_from": f"They are already counted from {placed_on:%d %b %Y}."})
    finalised = _finalised_overlap(company_id, employee.pk, placement.department_id, day,
                                   placed_on - datetime.timedelta(days=1))
    if finalised is not None:
        period = finalised.payroll_period
        raise ValidationError({"count_from": (
            f"Salary up to {period.end_date:%d %b %Y} ({period.name}) is already finalised; count them "
            f"from {period.end_date + datetime.timedelta(days=1):%d %b %Y} at the earliest.")})
    may_pay = is_company_wide(membership) or can(actor, company_id, "salary.prepare", placement.branch_id)
    new_start = datetime.datetime.combine(day, datetime.time.min, tzinfo=zone)
    moved = {"joining_date": None, "placement": placement.effective_from.isoformat(), "salary": None,
             "pay_group": None, "salary_left": None}
    with use_company(company_id), transaction.atomic():
        before = {"joining_date": str(employee.joining_date or ""),
                  "placement_from": placement.effective_from.isoformat()}
        if employee.joining_date is None or employee.joining_date > day:
            moved["joining_date"] = str(employee.joining_date or "")
            employee.joining_date = day
            employee.updated_by = actor
            employee.full_clean()
            employee.save()
        placement.effective_from = new_start
        placement.updated_by = actor
        placement.change_reason = placement.change_reason or (reason or REASON)
        placement.full_clean()
        placement.save()
        salary = (EmployeeCompensation.objects.filter(employee=employee)
                  .exclude(status__in=["cancelled", "draft"]).order_by("effective_from", "pk").first())
        if salary is not None and salary.effective_from > new_start:
            if may_pay:
                before["salary_from"] = moved["salary"] = salary.effective_from.isoformat()
                salary.effective_from = new_start
                salary.updated_by = actor
                salary.full_clean()
                salary.save()
            else:
                moved["salary_left"] = salary.effective_from.astimezone(zone).date()
        own_group = (PayGroupMember.objects.filter(employee=employee, status=PayGroupMember.Status.ACTIVE)
                     .order_by("effective_from", "pk").first())
        if own_group is not None and own_group.effective_from > day:
            from payroll import paygroups

            before["pay_group_from"] = moved["pay_group"] = own_group.effective_from.isoformat()
            # A weekly group's row starts on its week's first day; the days
            # before ``day`` hold no placement, so nothing else is counted.
            own_group.effective_from = (paygroups.week_of(own_group.pay_group, day)[0]
                                        if own_group.pay_group_id else day)
            own_group.updated_by = actor
            own_group.save(update_fields=["effective_from", "updated_by", "updated_at"])
        record_company_event(
            actor=actor, membership=membership, company=company, action="employee.counted_from",
            obj=employee, before=before,
            after={"joining_date": str(employee.joining_date or ""), "placement_from": new_start.isoformat(),
                   "salary_moved": bool(moved["salary"]), "pay_group_moved": bool(moved["pay_group"]),
                   "reason": reason or REASON})
    recalculate(company_id, employee_ids=[employee.pk], start=day, end=min(today, placed_on))
    return moved
