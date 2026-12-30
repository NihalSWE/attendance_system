"""A change by hand reaches the salary draft at once (2026-12-30).

Until now a draft payslip stayed as it was generated: present days or overtime
set on Attendance -> Summary, a day fixed, an overtime decision - each needed
"Generate" again before the payslip and the salary sheet showed it. Now the
draft payslip of *that one person* is worked out again as part of the change;
everybody else's stays exactly as it was.

- Only a **draft**, and only somebody who already has a payslip in it. Waiting
  for approval or finalised: never touched (those changes are refused anyway).
- Whoever may make the change may cause this: it is the same change, reaching
  the payslip. It does not let them prepare salary.
- When it cannot be worked out (say overtime is no longer allowed for them)
  the draft stays, and the Salary page keeps saying "generate again".
"""

import logging

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from common.tenant import use_company

logger = logging.getLogger(__name__)


def drafts_for(company_id, employee_id, first, last):
    """The draft runs holding this person's payslip for any of these days."""
    from payroll.models import PayrollRun

    with use_company(company_id):
        return list(PayrollRun.objects.select_related("payroll_period", "pay_group").filter(
            status=PayrollRun.Status.DRAFT, payroll_period__start_date__lte=last,
            payroll_period__end_date__gte=first, records__employee_id=employee_id).distinct())


def payslips(*, actor, company_id, employee_id, first, last):
    """Work out this person's draft payslips for these days again. Returns
    ``(updated, left)``: how many follow the change, and how many could not."""
    from payroll import generate_jobs, paygroups, periods
    from payroll.services import generate_payroll

    updated = left = 0
    for run in drafts_for(company_id, employee_id, first, last):
        period, group = run.payroll_period, run.pay_group
        year, month = period.end_date.year, period.end_date.month
        dates = (paygroups.week_of(group, period.start_date) if group
                 else periods.bounds(company_id, year, month))
        week = period.start_date if group else None
        if (dates != (period.start_date, period.end_date)
                or generate_jobs.generating(company_id, year, month, group, week)):
            left += 1            # the salary month's dates changed since, or it is being generated now
            continue
        try:
            with transaction.atomic():
                generate_payroll(actor=actor, company_id=company_id, year=year, month=month,
                                 pay_group=group, week=week, employee_ids=[employee_id])
            updated += 1
        except (ValidationError, PermissionDenied) as exc:
            logger.info("Payslip of employee %s not updated: %s", employee_id, exc)
            left += 1
    return updated, left


def said(counts):
    """The end of the "Saved" message."""
    updated, left = counts
    if left:
        return "The salary draft could not follow by itself: generate it again."
    if updated:
        return "The salary draft and the reports follow."
    return "The reports follow; generating the salary pays it."


def after_day_change(*, actor, company_id, employee_id, work_date):
    """A day was fixed (or its overtime decided): once that is saved, update
    the draft payslip. Many days saved together update it once."""
    connection = transaction.get_connection()
    waiting = [args for _sids, callback, *_rest in connection.run_on_commit
               for args in (getattr(callback, "payslip_of", None),) if args]
    key = (company_id, employee_id)
    for args in waiting:
        if args["key"] == key:
            args["first"], args["last"] = min(args["first"], work_date), max(args["last"], work_date)
            return
    args = {"key": key, "first": work_date, "last": work_date}

    def update():
        payslips(actor=actor, company_id=company_id, employee_id=employee_id,
                 first=args["first"], last=args["last"])

    update.payslip_of = args
    # robust: the day is already saved, whatever happens to the draft.
    transaction.on_commit(update, robust=True)
