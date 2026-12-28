"""There is no half day any more: whoever came in is present (2026-12-28).

Days already stored as a half day become present, as they would be when built
again; reports and the calendar show it at once, a draft salary (or one
waiting for approval) says its attendance changed and must be generated again.
Left alone: a day somebody marked a half day by hand, and a day whose salary
is finalised - what was paid keeps its day.
"""

from decimal import Decimal

from django.db import migrations
from django.db.models import Exists, OuterRef

CLOSED = ("posted",)


def half_days_are_present(apps, schema_editor):
    Record = apps.get_model("attendance", "AttendanceRecord")
    Correction = apps.get_model("attendance", "AttendanceCorrection")
    PayrollRun = apps.get_model("payroll", "PayrollRun")
    PayrollRecord = apps.get_model("payroll", "PayrollRecord")
    by_hand = Correction._base_manager.filter(
        company_id=OuterRef("company_id"), employee_id=OuterRef("employee_id"), work_date=OuterRef("work_date"),
        correction_type="change_status", status="applied")
    month = PayrollRun._base_manager.filter(
        company_id=OuterRef("company_id"), pay_group__isnull=True, status__in=CLOSED,
        payroll_period__start_date__lte=OuterRef("work_date"), payroll_period__end_date__gte=OuterRef("work_date"))
    week = PayrollRecord._base_manager.filter(
        company_id=OuterRef("company_id"), employee_id=OuterRef("employee_id"),
        payroll_run__pay_group__isnull=False, payroll_run__status__in=CLOSED,
        payroll_run__payroll_period__start_date__lte=OuterRef("work_date"),
        payroll_run__payroll_period__end_date__gte=OuterRef("work_date"))
    Record._base_manager.filter(attendance_status="half_day").exclude(Exists(by_hand)).exclude(
        Exists(month)).exclude(Exists(week)).update(attendance_status="present", payable_fraction=Decimal("1"))


class Migration(migrations.Migration):

    dependencies = [
        ("attendance", "0012_shift_and_after_minutes"),
        ("payroll", "0019_salary_sheet_pad"),
    ]

    operations = [migrations.RunPython(half_days_are_present, migrations.RunPython.noop)]
