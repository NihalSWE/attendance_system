"""Time out of office is always paid, up to the shift's allowance (2026-12-30).

A shift could say its break was unpaid. That choice is gone (scheduling 0008),
so days already worked out under it are measured again: the ones that change -
somebody was out of office, or the company counts the first and last scan only
and took the break off - from the start of last month. The background, or the
next screen that reads them, does it (``AttendanceDue``); a day whose salary is
finalised is never touched, and a draft salary says its attendance changed.
"""

import datetime

from django.db import migrations
from django.db.models import Q
from django.utils import timezone


def measure_again(apps, schema_editor):
    Record = apps.get_model("attendance", "AttendanceRecord")
    Due = apps.get_model("attendance", "AttendanceDue")
    Settings = apps.get_model("scheduling", "CompanyAttendanceSettings")
    now = timezone.now()
    this_month = timezone.localdate(now).replace(day=1)
    since = (this_month - datetime.timedelta(days=1)).replace(day=1)
    first_last = Settings._base_manager.filter(
        punch_pairing_strategy="first_last").values("company_id")
    days = Record._base_manager.filter(
        work_date__gte=since, shift__break_is_paid=False,
    ).filter(Q(outside_minutes__gt=0)
             | Q(shift__default_break_minutes__gt=0, worked_minutes__gt=0, company_id__in=first_last)
             ).values_list("company_id", "employee_id", "work_date")
    Due._base_manager.bulk_create(
        [Due(company_id=company_id, employee_id=employee_id, work_date=day, due_at=now)
         for company_id, employee_id, day in days.distinct()],
        batch_size=2000, update_conflicts=True,
        unique_fields=["company", "employee", "work_date"], update_fields=["due_at"])


class Migration(migrations.Migration):

    dependencies = [
        ("attendance", "0013_came_in_is_present"),
        ("scheduling", "0007_working_day"),
    ]

    operations = [migrations.RunPython(measure_again, migrations.RunPython.noop)]
