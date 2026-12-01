"""Salary by month: by department, the filters and the download (2026-10-31)."""

import datetime
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from auditlog.models import AuditLog
from common.tenant import use_company
from common.tests_exports import pdf_text
from employees.models import Employee, EmployeeInactivePeriod
from employees.services import create_employee
from organization.catalogue import adopt_department, adopt_designation
from organization.employee_detail_services import company_today
from payroll.models import PayrollRecord
from payroll.services import generate_payroll
from payroll.tests_overtime import OvertimeBase

AUGUST = {"year": "2026", "month": "8"}


class SalaryPageTests(OvertimeBase):
    def setUp(self):
        super().setUp()
        with use_company(self.company):
            self.sewing = adopt_department(self.branch, "SEW", "Sewing")
            operator = adopt_designation(self.sewing, "OP", "Operator")
        create_employee(company=self.company, first_name="Karim", employee_code="E2", branch=self.branch,
                        department=self.sewing, designation=operator,
                        effective_from=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
                        pay_basis="monthly", base_rate=Decimal("20000"))
        generate_payroll(actor=self.admin, company_id=self.company.pk, year=2026, month=8)
        self.client.force_login(self.admin)
        self.page = reverse("payroll:payroll_home")

    def test_by_department_and_the_department_filter(self):
        page = self.client.get(self.page, {**AUGUST, "view": "departments"})
        self.assertEqual([group["name"] for group in page.context["by_department"]], ["Sewing", "Software"])
        self.assertEqual([group["people"] for group in page.context["by_department"]], [1, 1])
        self.assertContains(page, "By department")
        self.assertContains(page, "Karim")
        both = page.context["totals"]["gross"]
        page = self.client.get(self.page, {**AUGUST, "department": self.sewing.pk})
        self.assertEqual(page.context["totals"]["employees"], 1)
        self.assertLess(page.context["totals"]["gross"], both)
        self.assertNotContains(page, "Rahim")
        # Several departments at once (2026-10-31).
        software = page.context["departments"][1] if page.context["departments"][0].pk == self.sewing.pk             else page.context["departments"][0]
        page = self.client.get(self.page, {**AUGUST, "department": [self.sewing.pk, software.pk]})
        self.assertEqual(page.context["totals"]["employees"], 2)
        self.assertContains(page, f"department={self.sewing.pk}&amp;department={software.pk}")
        page = self.client.get(self.page, {**AUGUST, "department": self.sewing.pk})
        # The next step is the one main button; the rest is under More.
        self.assertContains(page, "Submit August for approval")
        self.assertContains(page, "Salary settings")

    def test_the_download_is_a_salary_sheet_per_department(self):
        # 2026-12-01: the client's layout (payroll/tests_salary_sheet.py has the detail).
        reply = self.client.get(self.page, {**AUGUST, "format": "pdf"})
        self.assertEqual(reply["Content-Type"], "application/pdf")
        text = pdf_text(reply.content)
        for words in ("Monthly Salary", "Department", "Sewing", "Software", "Total", "Amount In Words",
                      "Page 1 OF 1"):
            self.assertIn(words, text)
        reply = self.client.get(self.page, {**AUGUST, "format": "xlsx"})
        self.assertIn("spreadsheet", reply["Content-Type"])
        self.assertTrue(AuditLog.objects.filter(action="export.downloaded",
                                                after_data__page="salary-by-department").exists())

    def test_monthly_employee_switch_preserves_department_and_downloads(self):
        Employee.all_objects.filter(company=self.company, first_name="Karim").update(
            employment_status=Employee.EmploymentStatus.RESIGNED,
        )
        with use_company(self.company):
            PayrollRecord.objects.filter(employee=self.employee).update(
                gross_earnings=100, total_deductions=10, net_pay=90,
            )
            PayrollRecord.objects.filter(employee__first_name="Karim").update(
                gross_earnings=300, total_deductions=20, net_pay=280,
            )

        page = self.client.get(self.page, AUGUST)
        self.assertContains(page, "Show inactive employees")
        self.assertContains(page, "Rahim")
        self.assertNotContains(page, "Karim")
        self.assertEqual(page.context["totals"]["employees"], 1)
        self.assertEqual([page.context["totals"][key] for key in ("gross", "deductions", "net")], [100, 10, 90])
        [department] = page.context["by_department"]
        self.assertEqual((department["name"], department["net"]), ("Software", 90))

        filters = {**AUGUST, "department": self.sewing.pk, "view": "departments"}
        page = self.client.get(self.page, {**filters, "employees": "inactive"})
        self.assertContains(page, "Show active employees")
        self.assertContains(page, "Karim")
        self.assertNotContains(page, "Rahim")
        self.assertEqual(page.context["totals"]["employees"], 1)
        self.assertEqual([page.context["totals"][key] for key in ("gross", "deductions", "net")], [300, 20, 280])
        self.assertContains(page, f"department={self.sewing.pk}&amp;view=departments")
        self.assertEqual(self.client.get(self.page, filters).context["totals"]["employees"], 0)

        download = self.client.get(self.page, {**AUGUST, "format": "pdf"})
        self.assertIn("Karim", pdf_text(download.content))

    def test_only_active_status_and_no_current_inactive_period(self):
        company_day = company_today(self.company)
        with use_company(self.company):
            Employee.objects.filter(pk=self.employee.pk).update(employment_status=Employee.EmploymentStatus.PROBATION)
            karim = Employee.objects.get(first_name="Karim")
            inactive = EmployeeInactivePeriod.objects.create(
                company=self.company, employee=karim, reason="Scheduled inactivity",
                start_date=company_day, end_date=company_day,
            )
        with patch("organization.employee_inactive.apply_due_hourly"):
            page = self.client.get(self.page, AUGUST)
            self.assertEqual(page.context["totals"]["employees"], 0)
            page = self.client.get(self.page, {**AUGUST, "employees": "inactive"})
            self.assertContains(page, "Karim")
            self.assertContains(page, "Rahim")

            EmployeeInactivePeriod.all_objects.filter(pk=inactive.pk).update(
                start_date=company_day - datetime.timedelta(days=1),
                end_date=company_day - datetime.timedelta(days=1),
            )
            page = self.client.get(self.page, AUGUST)
            self.assertContains(page, "Karim")
            self.assertNotContains(page, "Rahim")


class WeeklyTableTests(SalaryPageTests.__mro__[1]):
    """The People table of a weekly group's week answers its own requests."""

    def test_search_and_pages_of_a_week(self):
        from employees.models import EmployeeCompensation
        from payroll import paygroups
        from payroll.models import PayGroup

        group = paygroups.create_group(actor=self.admin, company_id=self.company.pk, name="Weekly workers",
                                       week_start=PayGroup.Weekday.SATURDAY)
        with use_company(self.company):
            EmployeeCompensation.objects.filter(employee=self.employee).update(pay_basis="daily",
                                                                               base_rate=Decimal("1000"))
        paygroups.set_member(actor=self.admin, company_id=self.company.pk, effective_from=datetime.date(2026, 8, 1),
                             employee=self.employee, pay_group=group)
        generate_payroll(actor=self.admin, company_id=self.company.pk, pay_group=group,
                         week=datetime.date(2026, 8, 8))
        self.client.force_login(self.admin)
        week = {**AUGUST, "group": group.pk, "week": "2026-08-08"}
        page = self.client.get(reverse("payroll:payroll_home"), week)
        self.assertContains(page, "Rahim")
        for extra in ({"search[value]": "Rahim"}, {"order[0][column]": "9", "order[0][dir]": "desc"},
                      {"start": "25"}):
            reply = self.client.get(reverse("payroll:payroll_home"), {
                **week, "table": "1", "draw": "2", "start": "0", "length": "25", **extra})
            self.assertEqual(reply.status_code, 200, extra)
            self.assertIn("data", reply.json())

        Employee.all_objects.filter(pk=self.employee.pk).update(employment_status=Employee.EmploymentStatus.SUSPENDED)
        page = self.client.get(reverse("payroll:payroll_home"), week)
        self.assertNotContains(page, "Rahim")
        self.assertEqual(page.context["totals"]["employees"], 0)
        self.assertIsNone(page.context["totals"]["net"])
        self.assertContains(page, f"group={group.pk}&amp;week=2026-08-08&amp;view=people&amp;employees=inactive")
        page = self.client.get(reverse("payroll:payroll_home"), {**week, "employees": "inactive"})
        self.assertContains(page, "Rahim")
        reply = self.client.get(reverse("payroll:payroll_home"), {
            **week, "employees": "inactive", "table": "1", "draw": "2", "search[value]": "Rahim",
        })
        self.assertEqual(reply.json()["recordsFiltered"], 1)
