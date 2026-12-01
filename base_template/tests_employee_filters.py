"""Employees list: filter by department, designation and today's shift (2026-12-01).

Rahim and Clerk work at Head Office in its department and designation; Karim
in the other branch's Software department as a Developer. Everyone is on the
company shift until Karim gets a night shift of his own from today.
"""

import datetime

from django.urls import reverse
from django.utils import timezone

from base_template.tests_employee_export import EmployeeExportCase
from scheduling import services as schedule


class EmployeeFilterTests(EmployeeExportCase):
    def names(self, rows):
        return sorted(row["Name"] for row in rows)

    def test_department_and_designation(self):
        from employees.models import EmployeeAssignment

        far = EmployeeAssignment.all_objects.get(employee=self.far)
        lines, _h, rows = self.table(department=far.department_id)
        self.assertEqual(self.names(rows), ["Karim"])
        self.assertIn("Department: Software", lines[1])     # the file says what it lists
        _l, _h, rows = self.table(designation=self.hq_designation.pk)
        self.assertEqual(self.names(rows), ["Clerk", "Rahim"])
        # Something not offered is ignored, not trusted.
        _l, _h, rows = self.table(department="999999")
        self.assertEqual(self.names(rows), ["Clerk", "Karim", "Rahim"])

    def test_the_shift_they_work_today(self):
        night = schedule.create_shift(actor=self.admin, company_id=self.company.pk, values={
            "code": "NIGHT", "name": "Night", "start_time": datetime.time(20), "end_time": datetime.time(4),
            "spans_next_day": True, "grace_in_minutes": 10, "minimum_full_day_minutes": 400,
            "minimum_half_day_minutes": 200})
        schedule.set_employee_shift(actor=self.admin, company_id=self.company.pk, values={
            "employee": self.far, "shift": night, "first_day": timezone.localdate()})
        _l, _h, rows = self.table(shift=night.pk)
        self.assertEqual(self.names(rows), ["Karim"])
        _l, _h, rows = self.table(shift=self.shift.pk)
        self.assertEqual(self.names(rows), ["Clerk", "Rahim"])

    def test_the_page_offers_them(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("employee_list"), {"designation": self.hq_designation.pk})
        for name in ('id="department"', 'id="designation"', 'id="shift"', "All departments", "All shifts"):
            self.assertContains(page, name)
        self.assertContains(page, f'value="{self.hq_designation.pk}" selected')


