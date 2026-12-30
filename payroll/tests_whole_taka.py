"""No decimals on salary (2026-12-30): how amounts and hours read, and the
drafts saved with paisa before the rule (migration 0021)."""

import importlib
from decimal import Decimal
from types import SimpleNamespace

from django.apps import apps
from django.test import SimpleTestCase

from base_template.templatetags.money import taka, typed
from common.tenant import use_company
from payroll.models import PayrollRun
from payroll.rounding import basis, clock, hours_text
from payroll.tests_weekly import D, WeeklyCase


def line(code, quantity, rate, amount, kind="earning"):
    return SimpleNamespace(code=code, line_type=kind, quantity=Decimal(quantity), rate=Decimal(rate),
                           amount=Decimal(amount))


class ReadingTests(SimpleTestCase):
    def test_amounts(self):
        self.assertEqual((taka("3637.58"), taka("9066.67", "down"), taka("13000.00")), ("3,638", "9,066", "13,000"))
        self.assertEqual((typed("429.99"), typed("13000.00"), taka(None), taka("n/a")), ("429.99", "13,000", "", "n/a"))

    def test_hours(self):
        self.assertEqual((clock("0.52"), clock("1.87"), clock("4"), clock(0)), ("0:31", "1:52", "4:00", "0:00"))
        self.assertEqual((hours_text("4.00"), hours_text("1.5"), hours_text("0.52"), hours_text(0)),
                         ("4 h", "1 h 30 min", "31 min", "0 h"))

    def test_how_a_line_was_worked_out(self):
        self.assertEqual(basis(line("DAYS", "6", "460", "2760"), "daily", "460"), "6 days × 460")
        self.assertEqual(basis(line("OVERTIME", "4", "41.8182", "168"), "daily", "460"), "4 h × 42")
        self.assertEqual(basis(line("ABSENT", "27", "433.3333", "11700", "deduction"), "monthly", "13000"),
                         "27 days × 13,000 ÷ 30")
        self.assertEqual(basis(line("ABSENT", "1", "481.4815", "481", "deduction"), "monthly", "13000"),
                         "1 day × 13,000 ÷ 27")
        self.assertEqual(basis(line("BASIC", "1", "13000", "13000"), "monthly", "13000"), "")
        # A rate that would not give the amount is not printed next to it.
        self.assertEqual(basis(line("OVERTIME", "10", "41.8182", "419"), "daily", "460"), "10 h")


class DraftTests(WeeklyCase):
    def make(self, status="draft"):
        self.daily("470")
        self.join(D(2026, 8, 1))
        self.work(D(2026, 8, 10), (9, 0), (20, 0))
        run = self.week(D(2026, 8, 10))
        with use_company(self.company):
            record = run.records.get(employee=self.employee)
            record.lines.filter(code="OVERTIME").update(amount=Decimal("37.58"))
            record.lines.create(company=self.company, line_type="deduction", code="ABSENT", description="Absent",
                                quantity=1, rate=Decimal("66.6667"), amount=Decimal("66.67"), sequence=90)
            type(record).objects.filter(pk=record.pk).update(
                gross_earnings=Decimal("507.58"), total_deductions=Decimal("66.67"), net_pay=Decimal("440.91"))
            PayrollRun.objects.filter(pk=run.pk).update(status=status)
        importlib.import_module("payroll.migrations.0021_whole_taka_drafts").forwards(apps, None)
        with use_company(self.company):
            run = PayrollRun.objects.get(pk=run.pk)
            return run, run.records.get(employee=self.employee)

    def test_a_draft_becomes_whole_taka(self):
        run, record = self.make()
        self.assertEqual((record.gross_earnings, record.total_deductions, record.net_pay),
                         (Decimal("508"), Decimal("66"), Decimal("442")))
        with use_company(self.company):
            self.assertEqual(set(record.lines.values_list("code", "amount")),
                             {("DAYS", Decimal("470")), ("OVERTIME", Decimal("38")), ("ABSENT", Decimal("66"))})
        self.assertEqual(run.totals_snapshot["net"], "442.00")

    def test_a_finalised_salary_is_left_alone(self):
        _run, record = self.make(status="posted")
        self.assertEqual(record.net_pay, Decimal("440.91"))
