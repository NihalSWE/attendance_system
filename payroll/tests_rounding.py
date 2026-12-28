"""Whole-taka salary amounts (2026-12-28): pay goes up, deductions go down."""

import random
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from payroll.attendance_bonus import MONTHLY, Bonus
from payroll.forms import SalaryRulesForm
from payroll.lfa import _whole
from payroll.rounding import deducted, earned
from payroll.services import calculate_pay
from payroll.tests_settings import S, day, lines_by_code, rules


class RoundingTests(SimpleTestCase):
    def test_pay_goes_up_and_deductions_go_down(self):
        self.assertEqual(str(earned("4500.25")), "4501.00")
        self.assertEqual(str(earned("4500.01")), "4501.00")
        self.assertEqual(str(earned("4500")), "4500.00")
        self.assertEqual(str(deducted("333.99")), "333.00")

    def test_a_division_that_does_not_come_out_even_adds_no_taka(self):
        self.assertEqual(earned(Decimal("20000") / 30 * 30), Decimal("20000"))
        self.assertEqual(deducted(Decimal("10000") / 30 * 30), Decimal("10000"))

    def test_the_agreed_example(self):
        # 10,000 with one day absent: 333.33 is taken as 333.
        result = calculate_pay("monthly", Decimal("10000"), [day(S.PRESENT)] * 20 + [day(S.ABSENT, "0", 0)])
        self.assertEqual(lines_by_code(result)["ABSENT"], Decimal("333.00"))
        self.assertEqual(result["net"], Decimal("9667.00"))

    def test_only_the_final_amount_is_rounded_not_the_daily_rate(self):
        rate = Decimal("10000") / 30
        result = calculate_pay("daily", rate, [day(S.PRESENT)] * 20)
        self.assertEqual(result["net"], Decimal("6667.00"))
        self.assertEqual(result["lines"][0][4], rate)

    def test_allowances_go_up_and_recurring_deductions_go_down(self):
        result = calculate_pay("monthly", Decimal("10000"), [day(S.PRESENT)] * 20, components=[
            ("earning", "MED", "Medical", "fixed", Decimal("100.10"), 30),
            ("deduction", "FUND", "Fund", "fixed", Decimal("100.90"), 30)])
        lines = lines_by_code(result)
        self.assertEqual((lines["MED"], lines["FUND"]), (Decimal("101.00"), Decimal("100.00")))

    def test_an_attendance_bonus_goes_up(self):
        bonus = Bonus(kind=MONTHLY, min_days=None, percent=Decimal("3.33"))
        result = calculate_pay("monthly", Decimal("10010"), [day(S.PRESENT)] * 20, attendance_bonus=bonus)
        self.assertEqual(result["attendance_bonus"]["value"], "334.00")

    def test_a_month_with_nothing_worked_still_pays_nothing(self):
        # 10 and 20 days: 3,333.33 + 6,666.67. Down they are 9,999, not 10,000.
        records = [day(S.ABSENT, "0", 0)] * 10 + [day(S.LEAVE, "0", 0)] * 20
        result = calculate_pay("monthly", Decimal("10000"), records)
        self.assertEqual(result["net"], Decimal("0.00"))
        self.assertEqual(result["deductions"], Decimal("10000.00"))

    def test_nobody_is_ever_paid_less_than_the_exact_amount(self):
        pick = random.Random(28)
        for _ in range(300):
            rate = Decimal(pick.randint(100000, 5000000)) / 100
            absent, leave, present = pick.randint(0, 9), pick.randint(0, 9), pick.randint(1, 12)
            result = calculate_pay("monthly", rate, [day(S.PRESENT)] * present
                                   + [day(S.ABSENT, "0", 0)] * absent + [day(S.LEAVE, "0", 0)] * leave)
            exact = rate - rate / 30 * (absent + leave)
            with self.subTest(rate=rate, absent=absent, leave=leave):
                self.assertGreaterEqual(result["net"], exact.quantize(Decimal("0.01")))
                self.assertLess(result["net"], exact + 3)
                self.assertEqual(result["gross"] - result["deductions"], result["net"])
                for amount in (result["gross"], result["deductions"], result["net"],
                               *lines_by_code(result).values()):
                    self.assertEqual(amount, amount.to_integral_value())

    def test_an_lfa_amount_goes_up_but_never_over_the_most_allowed(self):
        self.assertEqual(_whole(Decimal("12500.40")), Decimal("12501.00"))
        self.assertEqual(_whole(Decimal("12500.50"), Decimal("12500.50")), Decimal("12500.00"))

    def test_the_settings_page_no_longer_offers_the_exact_amount(self):
        field = SalaryRulesForm.base_fields["money_rounding_increment"]
        self.assertEqual([value for value, _label in field.choices], ["1", "5", "10"])
        self.assertEqual(field.clean("0.01"), Decimal("1"))  # a page opened before the update
        initial = SalaryRulesForm.initial_from(rules(), SimpleNamespace(month=12, year=2026))
        self.assertEqual(initial["money_rounding_increment"], "1")
