"""The salary sheet in the client's "Weekly Wage" layout (2026-12-01).

``salary_sheets`` reads every sheet of a downloaded Excel file back: the lines
above the table, the headings, the people, the Total row and what follows.
"""

import datetime
import io
from decimal import Decimal

from django.urls import reverse

from attendance.models import AttendanceRecord
from common.tenant import use_company
from common.tests_exports import pdf_text
from payroll.rounding import clock, earned
from payroll import salary_sheet
from payroll.models import PayGroup, SalarySheetNumber, SalarySheetPad
from payroll.tests_weekly import WeeklyCase

D = datetime.date


def salary_sheets(content):
    """``[{name, lines, headers, rows, total, after}]``, one per sheet of the file."""
    from openpyxl import load_workbook

    found = []
    for sheet in load_workbook(io.BytesIO(content), data_only=True).worksheets:
        values = [list(row) for row in sheet.iter_rows(values_only=True)]
        head = next(i for i, row in enumerate(values) if row and row[0] == "SL")
        total = next(i for i, row in enumerate(values) if row and row[0] == "Total")
        texts = [cell for row in values[:head] for cell in row if isinstance(cell, str)]
        after = [cell for row in values[total + 1:] for cell in row if isinstance(cell, str)]
        found.append({"name": sheet.title, "lines": texts, "headers": values[head],
                      "rows": values[head + 1:total], "total": values[total], "after": after})
    return found


class AmountInWordsTests(WeeklyCase):
    def test_the_clients_wording(self):
        self.assertEqual(salary_sheet.amount_in_words(8565), "Eight Thousand Five Hundred Sixty Five")
        self.assertEqual(salary_sheet.amount_in_words(Decimal("1666.50")),
                         "One Thousand Six Hundred Sixty Six and Fifty Paisa")
        self.assertEqual(salary_sheet.amount_in_words(0), "Zero")


class SalarySheetTests(WeeklyCase):
    def setUp(self):
        super().setUp()
        PayGroup.all_objects.filter(pk=self.group.pk).update(name="Weekly")
        self.daily("470")
        self.join(D(2026, 8, 1))
        self.work(D(2026, 8, 10), (9, 0), (20, 0))       # a day, and overtime after the shift
        self.work(D(2026, 8, 11), (9, 0), (18, 0))
        self.run = self.week(D(2026, 8, 10))
        self.client.force_login(self.admin)
        self.params = {"month": "8", "year": "2026", "group": self.group.pk, "week": "2026-08-08"}

    def download(self, fmt="xlsx"):
        reply = self.client.get(reverse("payroll:payroll_home"), {**self.params, "format": fmt})
        self.assertEqual(reply.status_code, 200, fmt)
        return reply.content

    def test_the_weekly_wage_sheet(self):
        with use_company(self.company):
            record = self.run.records.get(employee=self.employee)
            overtime = record.lines.get(code="OVERTIME")
        [sheet] = salary_sheets(self.download())
        # The usual columns (2026-12-30); Paid Days only where it differs from Present.
        self.assertEqual(sheet["headers"], [
            "SL", "ID", "Employee", "Designation", "Present", "Absent", "Leave", "Late", "Daily Wage",
            "Total Wage", "OT Hour", "OT Rate", "OT Amount", "Total Amount", "Deductions", "Net Payable",
            "Signature"])
        lines = " | ".join(sheet["lines"])
        for words in (self.company.name, "Weekly Wage", "From 08 Aug 2026 To 14 Aug 2026",
                      "Wage Code :  WW-2608-000001", "Department :  "):
            self.assertIn(words, lines)
        [row] = sheet["rows"]
        person = dict(zip(sheet["headers"], row))
        self.assertEqual(person["SL"], 1)
        self.assertEqual(person["Employee"], self.employee.full_name)
        self.assertEqual((person["Present"], person["Daily Wage"], person["Total Wage"]), (2, 470, 940))
        self.assertEqual(person["OT Hour"], clock(overtime.quantity))
        self.assertEqual(person["OT Rate"], overtime.rate)
        self.assertEqual(overtime.rate, int(overtime.rate))
        self.assertEqual(Decimal(str(person["OT Amount"])), overtime.amount)
        self.assertEqual(Decimal(str(person["Total Amount"])), record.gross_earnings)
        self.assertEqual(Decimal(str(person["Net Payable"])), record.net_pay)
        self.assertEqual(Decimal(str(person["Deductions"])), record.total_deductions)
        self.assertIsNone(person["Signature"])
        # Total: the days, the hours and the money, not the rates.
        total = dict(zip(sheet["headers"], sheet["total"]))
        self.assertEqual((total["Present"], total["Daily Wage"], total["OT Rate"]), (2, None, None))
        self.assertEqual(total["OT Hour"], clock(overtime.quantity))
        self.assertEqual(Decimal(str(total["Net Payable"])), record.net_pay)
        words = salary_sheet.amount_in_words(record.net_pay)
        self.assertIn(f"Amount In Words: {words}", sheet["after"])
        self.assertEqual(sheet["after"][-3:], ["Prepared By", "Checked By", "Approved By"])

    def test_someone_with_no_overtime_still_shows_the_hours_rate(self):
        from payroll.policy import rules_for
        from payroll.services import shift_hours

        with use_company(self.company):
            self.run.records.get(employee=self.employee).lines.filter(code="OVERTIME").delete()
            day = self.record(D(2026, 8, 11))
        [sheet] = salary_sheets(self.download())
        person = dict(zip(sheet["headers"], sheet["rows"][0]))
        rules = rules_for(self.company.pk, D(2026, 8, 8))
        expected = earned(Decimal("470") / shift_hours(day) * rules.overtime_multiplier)
        self.assertEqual((person["OT Hour"], Decimal(str(person["OT Rate"]))), (0, expected))

    def test_a_sheet_never_prints_a_decimal(self):
        """2026-12-30: even for amounts saved with paisa before the rule."""
        with use_company(self.company):
            record = self.run.records.get(employee=self.employee)
            record.lines.filter(code="OVERTIME").update(quantity=Decimal("0.52"), rate=Decimal("72.7273"),
                                                        amount=Decimal("37.58"))
            type(record).objects.filter(pk=record.pk).update(
                gross_earnings=Decimal("977.58"), total_deductions=Decimal("33.33"), net_pay=Decimal("944.25"))
        [sheet] = salary_sheets(self.download())
        person = dict(zip(sheet["headers"], sheet["rows"][0]))
        self.assertEqual([person[key] for key in ("Total Wage", "OT Hour", "OT Rate", "OT Amount", "Total Amount",
                                                  "Deductions", "Net Payable")],
                         [940, "0:31", 73, 38, 978, 33, 945])
        self.assertNotIn("Paisa", " ".join(map(str, sheet["after"])))

    def test_an_absent_day_is_never_late(self):
        """2026-12-30: one evening scan left the day absent and 829 minutes late."""
        [sheet] = salary_sheets(self.download())
        before = dict(zip(sheet["headers"], sheet["rows"][0]))["Late"]
        with use_company(self.company):
            AttendanceRecord.objects.filter(employee=self.employee, work_date__range=(D(2026, 8, 8), D(2026, 8, 14)),
                                            attendance_status="absent").update(late_minutes=829)
        [sheet] = salary_sheets(self.download())
        self.assertEqual(dict(zip(sheet["headers"], sheet["rows"][0]))["Late"], before)

    def test_the_code_is_given_once_and_kept(self):
        first = salary_sheets(self.download())[0]["lines"]
        again = salary_sheets(self.download())[0]["lines"]
        self.download("pdf")
        self.assertEqual(first, again)
        with use_company(self.company):
            self.assertEqual(SalarySheetNumber.objects.count(), 1)

    def test_the_pad_is_the_companys_own(self):
        with use_company(self.company):
            SalarySheetPad.objects.create(
                company=self.company, heading="Healthy Choice Food & Beverage Ltd.",
                sub_heading="Isobpur, Sreemongal, Moulvibazar", weekly_title="Weekly Wage",
                weekly_code_prefix="", signatures="Prepared By\nChecked By\nAssistant Officer Accounts\n"
                                                  "HR Manager\nGM (Factory)\nCFO\nManaging Director")
        [sheet] = salary_sheets(self.download())
        lines = " | ".join(sheet["lines"])
        self.assertIn("Healthy Choice Food & Beverage Ltd. | Isobpur, Sreemongal, Moulvibazar | Weekly Wage", lines)
        self.assertNotIn("Wage Code", lines)                # no prefix: no code
        self.assertEqual(sheet["after"][-7:], ["Prepared By", "Checked By", "Assistant Officer Accounts",
                                               "HR Manager", "GM (Factory)", "CFO", "Managing Director"])
        text = pdf_text(self.download("pdf"))
        for words in ("Healthy Choice Food", "Weekly Wage", "Managing Director", "Page 1 of 1",
                      "Amount In Words"):
            self.assertIn(words, text)

    def test_the_company_chooses_its_columns(self):
        with use_company(self.company):
            SalarySheetPad.objects.create(company=self.company,
                                          columns=["present", "paid_days", "worked", "wage", "remarks"])
        [sheet] = salary_sheets(self.download())
        self.assertEqual(sheet["headers"], ["SL", "ID", "Employee", "Designation", "Present", "Paid Days",
                                            "Worked Hours", "Total Wage", "Net Payable", "Remarks"])
        person = dict(zip(sheet["headers"], sheet["rows"][0]))
        self.assertEqual((person["Paid Days"], person["Worked Hours"]), (2, "18:00"))      # less the hour's break
        self.assertIn("Worked Hours", " ".join(pdf_text(self.download("pdf")).split()))
        # As few as can be: still a sheet.
        with use_company(self.company):
            SalarySheetPad.objects.update(columns=list(salary_sheet.ALWAYS))
        [sheet] = salary_sheets(self.download())
        self.assertEqual(sheet["headers"], ["SL", "ID", "Employee", "Designation", "Net Payable"])
        self.assertTrue(self.download("pdf").startswith(b"%PDF"))

    def test_no_signatures_and_no_logo_are_fine(self):
        with use_company(self.company):
            SalarySheetPad.objects.create(company=self.company, signatures="", show_logo=False)
        [sheet] = salary_sheets(self.download())
        self.assertFalse([text for text in sheet["after"] if text.endswith("By")])
        self.assertTrue(self.download("pdf").startswith(b"%PDF"))


class PadSettingsPageTests(WeeklyCase):
    """Salary -> Salary sheet: the owner or admin sets the pad; nobody else."""

    def setUp(self):
        super().setUp()
        import tempfile

        from django.test import override_settings

        media = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, media, True)
        patch = override_settings(MEDIA_ROOT=media)
        patch.enable()
        self.addCleanup(patch.disable)
        self.url = reverse("payroll:salary_sheet_settings")

    def png(self, name="logo.png"):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (120, 60), "green").save(buffer, "PNG")
        return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")

    def values(self, **changes):
        values = {"show_logo": "on", "heading": "Healthy Choice Food & Beverage Ltd.",
                  "sub_heading": "Isobpur, Sreemongal, Moulvibazar", "weekly_title": "Weekly Wage",
                  "weekly_code_label": "Wage Code", "weekly_code_prefix": "WW", "monthly_title": "",
                  "monthly_code_label": "", "monthly_code_prefix": "MS",
                  "signatures": "Prepared By\n\n  Checked By \nCFO"}
        values.update(changes)
        return values

    def test_choosing_the_columns(self):
        self.client.force_login(self.admin)
        usual = [key for key in salary_sheet.USUAL if key not in salary_sheet.ALWAYS]
        page = self.client.get(self.url)
        self.assertEqual(sorted(page.context["form"].initial["columns"]), sorted(salary_sheet.USUAL))
        self.client.post(self.url, self.values(columns=["present", "remarks"]))
        pad = SalarySheetPad.all_objects.get(company=self.company)
        self.assertEqual(pad.columns, ["sl", "code", "name", "present", "net", "remarks"])
        self.client.post(self.url, self.values(columns=usual))      # back to the usual ones
        pad.refresh_from_db()
        self.assertEqual(pad.columns, [])

    def test_saving_the_pad_with_a_logo(self):
        self.client.force_login(self.admin)
        page = self.client.get(self.url)
        self.assertContains(page, "Signature lines")
        self.assertContains(page, f'placeholder="{self.company.name}"')
        reply = self.client.post(self.url, {**self.values(), "logo": self.png()})
        self.assertRedirects(reply, self.url)
        pad = SalarySheetPad.all_objects.get(company=self.company)
        self.assertEqual(pad.signature_labels, ["Prepared By", "Checked By", "CFO"])
        self.assertEqual((pad.monthly_title, pad.monthly_code_label), ("Monthly Salary", "Salary Code"))
        self.assertTrue(pad.logo.name.endswith(".png"))
        self.assertEqual(pad.updated_by, self.admin)
        printed = salary_sheet.pad_for(self.company, weekly=True)
        self.assertEqual(printed.logo_path, pad.logo.path)
        page = self.client.get(self.url)
        self.assertContains(page, pad.logo.url)
        self.assertContains(page, "WW-2611-000021")
        # The logo is drawn on both files.
        from openpyxl import load_workbook

        self.daily("470")
        self.join(D(2026, 8, 1))
        self.work(D(2026, 8, 10), (9, 0), (18, 0))
        self.week(D(2026, 8, 10))
        params = {"month": "8", "year": "2026", "group": self.group.pk, "week": "2026-08-08"}
        reply = self.client.get(reverse("payroll:payroll_home"), {**params, "format": "pdf"})
        self.assertIn(b"/Subtype /Image", reply.content)
        reply = self.client.get(reverse("payroll:payroll_home"), {**params, "format": "xlsx"})
        self.assertEqual(len(load_workbook(io.BytesIO(reply.content)).worksheets[0]._images), 1)

    def test_what_it_refuses(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_login(self.admin)
        svg = SimpleUploadedFile("logo.svg", b"<svg/>", content_type="image/svg+xml")
        reply = self.client.post(self.url, {**self.values(weekly_code_prefix="W W"), "logo": svg})
        self.assertEqual(reply.status_code, 200)
        self.assertContains(reply, "Use a PNG, JPG or WEBP image")
        self.assertContains(reply, "Use letters, digits, - or / only.")
        fake = SimpleUploadedFile("logo.png", b"not an image", content_type="image/png")
        reply = self.client.post(self.url, {**self.values(), "logo": fake})
        self.assertContains(reply, "not an image that can be read")
        self.assertFalse(SalarySheetPad.all_objects.filter(company=self.company).exists())

    def test_only_the_owner_or_admin(self):
        from django.contrib.auth import get_user_model

        from accounts.models import CompanyMembership

        clerk = get_user_model().objects.create_user(email="pay@liv.test", password="pw")
        CompanyMembership.all_objects.create(company=self.company, user=clerk,
                                             role=CompanyMembership.Role.PAYROLL_MANAGER,
                                             status=CompanyMembership.Status.ACTIVE)
        self.client.force_login(clerk)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, self.values()).status_code, 403)
