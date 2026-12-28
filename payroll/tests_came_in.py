"""Whoever comes in is present; the short day is paid for its hours (2026-12-28)."""

import datetime
import importlib
from decimal import Decimal
from types import SimpleNamespace

from django.apps import apps
from django.test import SimpleTestCase

from attendance.models import AttendanceCorrection, AttendanceRecord
from attendance.services import recalculate
from common.tenant import use_company
from payroll.models import PayrollPeriod, PayrollRun
from payroll.services import calculate_pay
from payroll.tests_weekly import WeeklyCase

D = datetime.date
S = AttendanceRecord.AttendanceStatus
SHIFT = SimpleNamespace(scheduled_minutes=480, break_is_paid=True, default_break_minutes=0,
                        minimum_full_day_minutes=420)
migration = importlib.import_module("attendance.migrations.0013_came_in_is_present")


def day(minutes, *, leave=None, shift_minutes=None):
    return SimpleNamespace(
        attendance_status=S.PRESENT, payable_fraction=Decimal("1"), worked_minutes=minutes,
        shift_minutes=minutes if shift_minutes is None else shift_minutes, after_shift_minutes=0,
        late_minutes=0, approved_overtime_minutes=0, leave_day=leave, shift=SHIFT, work_date=D(2026, 8, 10))


class ShortDayPayTests(SimpleTestCase):
    def net(self, basis, rate, *days):
        return calculate_pay(basis, Decimal(rate), list(days))["net"]

    def test_a_short_present_day_is_paid_for_its_hours(self):
        self.assertEqual(self.net("daily", "800", day(480), day(120)), Decimal("1000"))
        self.assertEqual(self.net("monthly", "24000", day(480), day(120)), Decimal("23400"))

    def test_a_little_short_is_still_a_full_day(self):
        # 7h 10m of 8: over the shift's 7-hour full day.
        self.assertEqual(self.net("daily", "800", day(430)), Decimal("800"))
        self.assertEqual(self.net("monthly", "24000", day(430)), Decimal("24000"))

    def test_set_present_by_hand_is_a_full_day(self):
        self.assertEqual(self.net("daily", "800", day(120, shift_minutes=480)), Decimal("800"))


class OldHalfDaysTests(WeeklyCase):
    def setUp(self):
        super().setUp()
        with use_company(self.company):
            self.record = AttendanceRecord.objects.filter(
                employee=self.employee).order_by("work_date").first()
        if self.record is None:
            recalculate(self.company.pk, start=D(2026, 8, 10), end=D(2026, 8, 10),
                        now=datetime.datetime(2026, 8, 20, tzinfo=datetime.timezone.utc))
            with use_company(self.company):
                self.record = AttendanceRecord.objects.filter(employee=self.employee).first()
        AttendanceRecord.all_objects.filter(pk=self.record.pk).update(
            attendance_status="half_day", payable_fraction=Decimal("0.5"))

    def after(self):
        migration.half_days_are_present(apps, None)
        self.record.refresh_from_db()
        return self.record.attendance_status, self.record.payable_fraction

    def test_an_old_half_day_becomes_present(self):
        self.assertEqual(self.after(), ("present", Decimal("1")))

    def test_one_marked_by_hand_is_left(self):
        with use_company(self.company):
            AttendanceCorrection.objects.create(
                company=self.company, employee=self.employee, work_date=self.record.work_date,
                correction_type="change_status", proposed_status="half_day", reason="By hand",
                created_by=self.admin, updated_by=self.admin)
        self.assertEqual(self.after()[0], "half_day")

    def run_over(self, status):
        first = self.record.work_date.replace(day=1)
        last = (first + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        with use_company(self.company):
            period = PayrollPeriod.objects.create(company=self.company, start_date=first, end_date=last)
            PayrollRun.objects.create(company=self.company, payroll_period=period, status=status)

    def test_a_finalised_month_keeps_its_days(self):
        self.run_over("posted")
        self.assertEqual(self.after()[0], "half_day")

    def test_a_draft_month_changes(self):
        self.run_over("draft")
        self.assertEqual(self.after()[0], "present")
