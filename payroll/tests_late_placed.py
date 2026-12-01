"""People placed late, counted in earlier periods (2026-12-01).

Sojib (100003) joined and was placed in his department on 20 Aug, but had
worked since July. July's summary did not list him: no placement, no days.
"Add to this period" counts him from 1 Jul - joining date, placement and
salary start move - then his present days are set by hand and July pays him.
"""

import datetime
from decimal import Decimal

from django.urls import reverse
from zoneinfo import ZoneInfo

from common.tenant import use_company
from employees.models import Employee, EmployeeAssignment, EmployeeCompensation
from employees.services import create_employee
from payroll import late_placed, overrides
from payroll.models import PayGroupMember, PayrollRun
from payroll.services import generate_payroll
from payroll.tests_weekly import WeeklyCase

D = datetime.date
UTC = datetime.timezone.utc


class LatePlacedCase(WeeklyCase):
    def setUp(self):
        super().setUp()
        with use_company(self.company):
            assignment = EmployeeAssignment.objects.get(employee=self.employee)
        self.sojib = create_employee(
            company=self.company, first_name="Sojib", employee_code="100003", branch=self.branch,
            department=assignment.department, designation=assignment.designation,
            effective_from=datetime.datetime(2026, 8, 20, tzinfo=UTC), joining_date=D(2026, 8, 20),
            pay_basis="monthly", base_rate=Decimal("31000"))["employee"]
        self.client.force_login(self.admin)
        self.url = reverse("payroll:attendance_summary")

    def summary(self, **params):
        page = self.client.get(self.url, {"show": "all", **params})
        self.assertEqual(page.status_code, 200)
        return page

    def listed(self, page):
        return [row[17] for row in page.context["page"].object_list]

    def count(self, day, **period):
        return self.client.post(reverse("payroll:attendance_summary_count_from"), {
            "employee": self.sojib.pk, "count_from": day, "back": f"{self.url}?year=2026&month=7", **period})


class CountFromTests(LatePlacedCase):
    def test_july_lists_him_and_counting_him_pays_him(self):
        page = self.summary(year=2026, month=7)
        self.assertNotIn("Sojib", self.listed(page))
        [late] = page.context["late"]
        self.assertEqual((late["employee"], late["placed_on"]), (self.sojib, D(2026, 8, 20)))
        self.assertContains(page, "Placed after this month began")
        self.assertContains(page, "summary__late\" open")         # nobody else here: shown open
        self.assertContains(page, "100003 · Sojib")

        reply = self.count("2026-07-01", year=2026, month=7)
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertTrue(reply.json()["ok"])
        self.assertIn("joining date moved", reply.json()["message"])
        self.assertIn("show=all", reply.json()["redirect"])
        sojib = Employee.all_objects.get(pk=self.sojib.pk)
        zone = ZoneInfo(self.company.timezone)
        self.assertEqual(sojib.joining_date, D(2026, 7, 1))
        with use_company(self.company):
            placed = EmployeeAssignment.objects.get(employee=sojib)
            paid = EmployeeCompensation.objects.get(employee=sojib)
        self.assertEqual(placed.effective_from.astimezone(zone).date(), D(2026, 7, 1))
        self.assertEqual(paid.effective_from.astimezone(zone).date(), D(2026, 7, 1))

        # Listed in July now, every working day absent until changed.
        page = self.summary(year=2026, month=7)
        self.assertIn("Sojib", self.listed(page))
        self.assertEqual(page.context["late"], [])
        row = next(r for r in page.context["page"].object_list if r[17] == "Sojib")
        self.assertEqual(row[13]["present"], 0)
        self.assertGreater(row[13]["absent"], 20)

        # Changed by hand like anyone else; July's salary pays it.
        overrides.set_override(actor=self.admin, company_id=self.company.pk, employee_id=sojib.pk,
                               present_days=str(row[13]["working"]), hours=None, reason="Worked all July",
                               first=D(2026, 7, 1), last=D(2026, 7, 31), pay_group=None)
        run = generate_payroll(actor=self.admin, company_id=self.company.pk, year=2026, month=7)
        with use_company(self.company):
            record = run.records.get(employee=sojib)
        self.assertEqual(record.net_pay, Decimal("31000.00"))

    def test_what_it_refuses(self):
        reply = self.count("2026-08-25", year=2026, month=7)
        self.assertEqual(reply.status_code, 400)
        self.assertIn("already counted from 20 Aug 2026", str(reply.json()))
        reply = self.count("", year=2026, month=7)
        self.assertEqual(reply.status_code, 400)
        # A finalised July is never reached into.
        run = generate_payroll(actor=self.admin, company_id=self.company.pk, year=2026, month=7)
        PayrollRun.all_objects.filter(pk=run.pk).update(status=PayrollRun.Status.POSTED)
        reply = self.count("2026-07-01", year=2026, month=7)
        self.assertEqual(reply.status_code, 400)
        self.assertIn("count them from 01 Aug 2026 at the earliest", str(reply.json()))
        self.assertEqual(Employee.all_objects.get(pk=self.sojib.pk).joining_date, D(2026, 8, 20))
        # ...and the finalised month offers nobody.
        self.assertEqual(self.summary(year=2026, month=7).context["late"], [])

    def test_a_week_of_a_weekly_pay_group(self):
        from payroll import paygroups

        with use_company(self.company):
            EmployeeCompensation.objects.filter(employee=self.sojib).update(pay_basis="daily", base_rate=Decimal("470"))
        paygroups.set_member(actor=self.admin, company_id=self.company.pk, effective_from=D(2026, 8, 22),
                             employee=self.sojib, pay_group=self.group)
        week = {"year": 2026, "month": 8, "group": self.group.pk, "week": "2026-08-08"}
        page = self.summary(**week)
        self.assertEqual([p["employee"] for p in page.context["late"]], [self.sojib])
        reply = self.count("2026-08-10", **week)
        self.assertTrue(reply.json()["ok"], reply.content)
        with use_company(self.company):
            member = PayGroupMember.objects.get(employee=self.sojib)
        self.assertEqual(member.effective_from, D(2026, 8, 8))     # the week of 10 Aug starts on Saturday 8th
        self.assertIn("Sojib", self.listed(self.summary(**week)))
        # Not offered on the Monthly staff's month: he is weekly.
        self.assertEqual(late_placed.candidates(self.company.pk, D(2026, 7, 1), D(2026, 7, 31), None,
                                                overrides.reach(self.admin, self.company.pk)), [])
