"""A change made by hand shows everywhere (2026-12-30).

The user's example: a weekly worker's present days set to 5 and overtime to 4
hours on Attendance -> Summary, while the weekly report still said 4 days and
the scans' overtime. The daily list, the calendar, the reports, the profile
and the draft payslip now all say what was set.
"""

import datetime
from decimal import Decimal

from django.urls import reverse

from attendance.models import AttendanceRecord
from common.tenant import use_company
from payroll import counted, refresh
from payroll.models import PayrollRun
from payroll.tests_summary_overtime import FETCH, SummaryOvertimeCase
from reports.catalogue import BY_SLUG

D = datetime.date
WEEK = (D(2026, 8, 8), D(2026, 8, 14))      # Saturday to Friday


class HandChangesEverywhereTests(SummaryOvertimeCase):
    def setUp(self):
        super().setUp()                                     # Monday 10: 9 to 18
        self.daily("470")
        self.join(D(2026, 8, 1))
        self.work(D(2026, 8, 11), (9, 0), (20, 0))
        self.work(D(2026, 8, 12), (9, 0), (18, 0))
        self.run = self.week(D(2026, 8, 10))
        self.params = {"year": "2026", "month": "8", "group": self.group.pk, "week": "2026-08-08"}

    def slip(self):
        with use_company(self.company):
            return self.run.records.get(employee=self.employee)

    def set_days(self, days):
        url = reverse("payroll:attendance_summary_save", args=[self.employee.pk])
        reply = self.client.post(url, {**self.params, "mode": "days", "present_days": str(days),
                                       "reason": "Register checked"}, **FETCH).json()
        self.assertTrue(reply["ok"], reply)
        return reply

    def report(self, slug, **params):
        page = self.client.get(reverse(BY_SLUG[slug].url_name), params)
        result = page.context["result"]
        labels = [column.label for column in result.columns]
        return [dict(zip(labels, row)) for row in result.rows if self.employee.full_name in row]

    def test_five_days_and_four_hours_are_the_same_on_every_page(self):
        before = list(AttendanceRecord.all_objects.values_list("pk", "attendance_status", "calculated_overtime_minutes"))
        old = self.slip()
        self.set_days(5)
        self.assertTrue(self.post(self.params, ot_hours="4")["ok"])

        # The reports.
        [week] = self.report("weekly-attendance", week_start="2026-08-10")
        self.assertEqual((week["Present"], week["Overtime"]), (5, "4:00"))
        [month] = self.report("monthly-attendance", month="8", year="2026")
        self.assertEqual((month["Present"], month["Overtime"]), (5, "4:00"))
        # The draft payslip, without generating again.
        slip = self.slip()
        with use_company(self.company):
            self.assertEqual(slip.lines.get(code="OVERTIME").quantity, Decimal(4))
        self.assertEqual(slip.calculation_snapshot["counts"].get("present", 0), 5)
        self.assertGreater(slip.net_pay, old.net_pay)
        # The daily list, on a day that was absent before.
        with use_company(self.company):
            changed = counted.changes(self.company.pk, *WEEK)
        by_hand = [day for (_who, day), copy in changed.items()
                   if copy.by_hand and copy.attendance_status == "present"]
        self.assertTrue(by_hand)
        page = self.client.get(reverse("attendance:attendance_list"), {"on": by_hand[0].isoformat()})
        self.assertContains(page, "by hand")
        # The scans themselves are kept as they were.
        self.assertEqual(before, list(AttendanceRecord.all_objects.values_list(
            "pk", "attendance_status", "calculated_overtime_minutes")))

    def test_the_overtime_report_says_set_by_hand(self):
        self.assertTrue(self.post(self.params, ot_hours="4")["ok"])
        rows = self.report("overtime", date_from="2026-08-08", date_to="2026-08-14")
        self.assertTrue(rows)
        self.assertTrue(any("Set by hand" in row.values() for row in rows))

    def test_back_to_the_scans_everywhere(self):
        old = self.slip().net_pay
        self.set_days(5)
        self.assertGreater(self.slip().net_pay, old)
        self.client.post(reverse("payroll:attendance_summary_revert", args=[self.employee.pk]),
                         {**self.params, "reason": "Back"}, **FETCH)
        with use_company(self.company):
            self.assertEqual(counted.changes(self.company.pk, *WEEK), {})
        [week] = self.report("weekly-attendance", week_start="2026-08-10")
        self.assertEqual(week["Present"], 3)
        self.assertEqual(self.slip().net_pay, old)

    def test_a_submitted_salary_is_left_alone(self):
        before = self.slip()
        PayrollRun.all_objects.filter(pk=self.run.pk).update(status=PayrollRun.Status.SUBMITTED)
        updated, left = refresh.payslips(actor=self.admin, company_id=self.company.pk,
                                         employee_id=self.employee.pk, first=WEEK[0], last=WEEK[1])
        self.assertEqual(updated, 0)
        self.assertEqual(self.slip().pk, before.pk)
