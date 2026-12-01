"""A weekly salary downloads as Excel (2026-12-01): its title, e.g. "Weekly:
Week 08 Aug - 14 Aug 2026", kept a colon in the sheet's name and Excel refused it."""

import datetime
import io

from django.urls import reverse

from payroll.models import PayGroup
from payroll.tests_weekly import WeeklyCase

D = datetime.date


class WeeklyDownloadTests(WeeklyCase):
    def test_excel_and_pdf_of_a_week(self):
        from openpyxl import load_workbook

        PayGroup.all_objects.filter(pk=self.group.pk).update(name="Weekly")
        self.daily("470")
        self.join(D(2026, 8, 1))
        self.work(D(2026, 8, 10), (9, 0), (20, 0))
        self.week(D(2026, 8, 10))
        self.client.force_login(self.admin)
        params = {"month": "8", "year": "2026", "group": self.group.pk, "week": "2026-08-08"}
        for fmt in ("pdf", "xlsx"):
            reply = self.client.get(reverse("payroll:payroll_home"), {**params, "format": fmt})
            self.assertEqual(reply.status_code, 200, fmt)
        book = load_workbook(io.BytesIO(reply.content))
        self.assertNotIn(":", book.active.title)
