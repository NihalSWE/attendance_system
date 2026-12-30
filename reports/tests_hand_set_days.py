"""Present days set by hand reach the reports (2026-11-29).

Attendance -> Summary sets a number of present days for a salary period; the
salary marks that many working days present (absent ones first, earliest
first). The reports now show the same days, marked "by hand", so a weekly
report and the summary never disagree.
"""

import datetime

from attendance.services import recalculate
from payroll import overrides, periods
from payroll.services import generate_payroll
from reports.tests import AUGUST, ReportCase

FIRST, LAST = datetime.date(2026, 8, 1), datetime.date(2026, 8, 31)


class HandSetDaysTests(ReportCase):
    def setUp(self):
        super().setUp()
        recalculate(self.company.pk, start=FIRST, end=LAST)
        before = self.rows("monthly-absent", **AUGUST)
        self.absent_before = next(row for row in before if row[1] == "Clerk")[4]
        first, last = periods.bounds(self.company.pk, 2026, 8)
        overrides.set_override(actor=self.admin, company_id=self.company.pk, employee_id=self.clerk.pk,
                               first=first, last=last, present_days=2, reason="Register checked")

    def clerk_row(self, rows):
        return next(row for row in rows if row[1] == "Clerk")

    def test_the_month_grid_and_its_totals(self):
        shown = {"cols": "chosen", "col": ["days", "present", "absent"]}
        result = self.open("monthly-attendance", **AUGUST, **shown).context["result"]
        clerk = self.clerk_row(result.rows)
        codes = clerk[2:2 + 31]
        self.assertEqual(codes.count("P*"), 2)
        self.assertEqual(clerk[2 + 31], 2)                         # Present
        self.assertEqual(clerk[2 + 31 + 1], self.absent_before - 2)  # Absent
        self.assertIn("* set by hand", result.legend)
        page = self.open("monthly-attendance", **AUGUST, **shown)
        self.assertContains(page, "set by hand on Attendance &gt; Summary")

    def test_the_same_days_as_the_salary(self):
        run = generate_payroll(actor=self.admin, company_id=self.company.pk, year=2026, month=8)
        from common.tenant import use_company

        with use_company(self.company):
            counts = run.records.get(employee=self.clerk).calculation_snapshot["counts"]
        rows = self.rows("custom-attendance", date_from=FIRST.isoformat(), date_to=LAST.isoformat())
        clerk = self.clerk_row(rows)                # ID, name, working days, present, absent
        self.assertEqual((clerk[3], clerk[4]), (counts.get("present", 0), counts.get("absent", 0)))

    def test_absent_and_one_status_reports_follow(self):
        absent = self.clerk_row(self.rows("monthly-absent", **AUGUST))
        self.assertEqual(absent[4], self.absent_before - 2)
        detail = self.rows("custom-attendance", view="detail", status="present",
                           date_from=FIRST.isoformat(), date_to=LAST.isoformat())
        mine = [row for row in detail if row[2] == "Clerk"]
        self.assertEqual(len(mine), 2)
        self.assertTrue(all(row[5] == "Present (by hand)" for row in mine))

    def test_back_to_scans(self):
        first, last = periods.bounds(self.company.pk, 2026, 8)
        overrides.revert(actor=self.admin, company_id=self.company.pk, employee_id=self.clerk.pk,
                         first=first, last=last)
        absent = self.clerk_row(self.rows("monthly-absent", **AUGUST))
        self.assertEqual(absent[4], self.absent_before)

    def test_the_excel_counts_are_whole_numbers(self):
        import io

        from openpyxl import load_workbook

        download = self.open("weekly-attendance", week_start="2026-08-08", format="xlsx")
        sheet = load_workbook(io.BytesIO(download.content)).active
        header = next(row for row in sheet.iter_rows() if row[0].value == "Employee ID")
        present = [cell.column for cell in header if cell.value == "Present"][0]
        row = sheet[header[0].row + 1]
        cell = row[present - 1]
        self.assertIsInstance(cell.value, int)
        self.assertEqual(cell.number_format, "#,##0")
