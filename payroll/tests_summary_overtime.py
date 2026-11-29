"""Overtime hours set on Attendance -> Summary before any salary exists (2026-11-29).

The same cycle totals as Salary -> Set overtime hours (payroll/overtime_overrides.py),
entered for one person's salary month or week before generating; generating
then pays them.
"""

import datetime
from decimal import Decimal

from django.urls import reverse

from common.tenant import use_company
from payroll.models import OvertimeOverride, PayrollPeriod
from payroll.policy import change_salary_rules
from payroll.services import generate_payroll, submit_payroll
from payroll.tests_weekly import WeeklyCase

D = datetime.date
FETCH = {"HTTP_X_REQUESTED_WITH": "fetch"}
AUGUST = {"year": "2026", "month": "8"}


class SummaryOvertimeCase(WeeklyCase):
    def setUp(self):
        super().setUp()
        self.work(D(2026, 8, 10), (9, 0), (18, 0))
        change_salary_rules(actor=self.admin, company_id=self.company.pk, values={
            "effective_from": D(2026, 8, 1), "overtime_multiplier": Decimal("1"),
            "minimum_overtime_minutes": 40, "overtime_rounding_minutes": 60})
        self.client.force_login(self.admin)

    def post(self, params, **values):
        url = reverse("payroll:attendance_summary_overtime", args=[self.employee.pk])
        return self.client.post(url, {**params, "ot_reason": "Supervisor's register", **values}, **FETCH).json()

    def overtime_line(self, run):
        with use_company(self.company):
            record = run.records.get(employee=self.employee)
            return record, record.lines.filter(code="OVERTIME").first()


class MonthlyTests(SummaryOvertimeCase):
    def test_set_before_generating_then_generating_pays_it(self):
        self.assertFalse(PayrollPeriod.all_objects.filter(company=self.company).exists())
        reply = self.post(AUGUST, ot_hours="3")
        self.assertTrue(reply["ok"], reply)
        self.assertIn("3 overtime hours", reply["message"])
        record, line = self.overtime_line(self.month())
        self.assertEqual(line.quantity, Decimal("3.00"))
        self.assertTrue(record.calculation_snapshot.get("overtime_override"))
        # The summary row and its panel say so.
        page = self.client.get(reverse("payroll:attendance_summary"), {**AUGUST, "show": "hand"})
        self.assertContains(page, "OT 3 h")
        panel = self.client.get(reverse("payroll:attendance_summary_person", args=[self.employee.pk]), AUGUST)
        self.assertContains(panel, "Overtime hours")
        self.assertContains(panel, "The salary pays <strong>3 h</strong> overtime", html=False)
        # The salary's own button edits the same entry.
        with use_company(self.company):
            self.assertEqual(OvertimeOverride.objects.filter(status="active").count(), 1)

    def test_blocks_reason_and_back_to_the_scans(self):
        reply = self.post(AUGUST, ot_hours="1.5")
        self.assertFalse(reply["ok"])
        self.assertIn("ot_hours", reply["errors"])
        reply = self.post(AUGUST, ot_hours="2", ot_reason="")
        self.assertIn("ot_reason", reply["errors"])
        self.assertTrue(self.post(AUGUST, ot_hours="2")["ok"])
        self.assertTrue(self.post(AUGUST, action="revert")["ok"])
        _record, line = self.overtime_line(self.month())
        self.assertIsNone(line)

    def test_not_while_the_salary_waits_for_approval(self):
        self.month()
        submit_payroll(actor=self.admin, company_id=self.company.pk, year=2026, month=8)
        reply = self.post(AUGUST, ot_hours="2")
        self.assertFalse(reply["ok"])
        self.assertIn("waits for approval", reply["message"] + str(reply.get("form_errors", "")))


class WeeklyTests(SummaryOvertimeCase):
    def test_a_week_before_generating(self):
        self.daily("1000")
        self.join(D(2026, 8, 1))
        week = {**AUGUST, "group": self.group.pk, "week": "2026-08-08"}
        reply = self.post(week, ot_hours="2")
        self.assertTrue(reply["ok"], reply)
        _record, line = self.overtime_line(self.week(D(2026, 8, 10)))
        self.assertEqual(line.quantity, Decimal("2.00"))
