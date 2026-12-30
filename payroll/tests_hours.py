"""Hours added up over the week or month (2026-12-28, payroll/hours.py).

The senior's week: an 8-hour shift on five days, 3 and 5 hours late, then
9.5, 12.5 and 14 hours. 44 hours worked, 40 needed: full pay and 4 hours of
overtime.
"""

import datetime
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase
from django.urls import reverse

from attendance.models import AttendanceRecord
from attendance.services import recalculate
from common.tenant import use_company
from payroll import hours, overrides
from payroll.models import PayrollPolicyVersion
from payroll.overtime import countable_after_shift
from payroll.overtime_overrides import rules_changed_since
from payroll.policy import SalaryRules, change_salary_rules
from payroll.services import calculate_pay
from payroll.tests_overtime import LATER
from payroll.tests_settings import OVERTIME_POST
from payroll.tests_weekly import WeeklyCase
from scheduling import services as schedule

D = datetime.date
S = AttendanceRecord.AttendanceStatus
SHIFT = SimpleNamespace(scheduled_minutes=480, default_break_minutes=60)
LONG = SimpleNamespace(scheduled_minutes=660, default_break_minutes=60)
TWELVE = SimpleNamespace(scheduled_minutes=720, default_break_minutes=60)


def day(inside, after=0, status=None, on=D(2026, 8, 10), shift=SHIFT, approved=None, leave=None, fraction=None):
    """``inside`` and ``after`` the shift, in hours."""
    inside, after = int(inside * 60), int(after * 60)
    status = status or (S.PRESENT if inside >= 400 else S.HALF_DAY)
    return SimpleNamespace(
        attendance_status=status, payable_fraction=Decimal(fraction or ("0" if status == S.ABSENT else "1")),
        worked_minutes=inside, shift_minutes=inside, after_shift_minutes=after, late_minutes=0,
        approved_overtime_minutes=after if approved is None else approved, leave_day=leave,
        shift=shift, work_date=on)


def rules(**overrides):
    config = {key: overrides.pop(key) for key in list(overrides) if key in PayrollPolicyVersion.CONFIG_DEFAULTS}
    return SalaryRules.from_version(PayrollPolicyVersion(calculation_config=config, **overrides))


def lines(result):
    return {code: (quantity, amount) for _, code, _, quantity, _, amount in result["lines"]}


def senior_week():
    return [day(5), day(3), day(8, 1.5), day(8, 4.5), day(8, 6)]


class PayTests(SimpleTestCase):
    def pay(self, basis, rate, records, over="week", **kwargs):
        return calculate_pay(basis, Decimal(rate), records, kwargs.pop("rules", None), hours_over=over, **kwargs)

    def test_the_seniors_week(self):
        result = self.pay("daily", "800", senior_week())
        self.assertEqual(lines(result), {"DAYS": (Decimal("5"), Decimal("4000")),
                                         "OVERTIME": (Decimal("4.00"), Decimal("800"))})
        self.assertEqual({k: v / 60 for k, v in result["hours"].items() if k != "period"},
                         {"needed": 40, "worked": 44, "missed": 8, "after_shift": 12, "covered": 8,
                          "short": 0, "overtime": 4, "overtime_paid": 4})

    def test_the_same_week_for_an_hourly_and_a_monthly_salary(self):
        hourly = self.pay("hourly", "100", senior_week())
        self.assertEqual(lines(hourly), {"HOURS": (Decimal("40.00"), Decimal("4000")),
                                         "OVERTIME": (Decimal("4.00"), Decimal("800"))})
        # 24,000 / 30 = 800 a day, 100 an hour.
        monthly = self.pay("monthly", "24000", senior_week(), over="month")
        self.assertEqual(lines(monthly), {"BASIC": (Decimal("1"), Decimal("24000")),
                                          "OVERTIME": (Decimal("4.00"), Decimal("800"))})

    def test_short_of_the_needed_hours_only_the_missing_ones_are_not_paid(self):
        week = [day(5), day(3), day(8, 1.5), day(8, 1.5), day(8)]     # 35 of 40
        daily = self.pay("daily", "800", week)
        self.assertEqual(daily["net"], Decimal("3500.00"))
        self.assertEqual(lines(daily), {"DAYS": (Decimal("3"), Decimal("2400")),
                                        "HOURS": (Decimal("11"), Decimal("1100"))})
        self.assertEqual(self.pay("hourly", "100", week)["net"], Decimal("3500.00"))
        monthly = lines(self.pay("monthly", "24000", week, over="month"))
        self.assertEqual(monthly["SHORT_HOURS"], (Decimal("5"), Decimal("500")))
        self.assertNotIn("OVERTIME", monthly)
        self.assertNotIn("HALF_DAY", monthly)

    def test_by_minutes_uses_the_total_too(self):
        by_minutes = rules(absence_deduction_method="scheduled_minutes")
        week = [day(5), day(8, 1)]
        self.assertEqual(lines(self.pay("monthly", "24000", week, rules=by_minutes))["SHORT_HOURS"],
                         (Decimal("2"), Decimal("200")))

    def test_only_through_penalty_rules_deducts_no_hours(self):
        self.assertEqual(self.pay("monthly", "24000", [day(5)], rules=rules(
            absence_deduction_method="rule_only"))["net"], Decimal("24000.00"))

    def test_an_absent_day_is_not_covered(self):
        week = [day(0, status=S.ABSENT), day(8, 4), day(8, 4)]
        daily = lines(self.pay("daily", "800", week))
        self.assertEqual((daily["DAYS"][1], daily["OVERTIME"][0]), (Decimal("1600"), Decimal("8.00")))
        monthly = lines(self.pay("monthly", "24000", week, over="month"))
        self.assertEqual(monthly["ABSENT"], (Decimal("1"), Decimal("800")))
        self.assertEqual(monthly["OVERTIME"][0], Decimal("8.00"))

    def test_coming_in_for_too_few_hours_to_be_a_half_day_still_counts(self):
        week = [day(5), day(3, status=S.ABSENT), day(8, 1.5), day(8, 4.5), day(8, 6)]
        result = self.pay("daily", "800", week)
        self.assertEqual(result["net"], Decimal("4800.00"))
        self.assertNotIn("absent", result["counts"])
        self.assertEqual(week[1].attendance_status, S.ABSENT)          # the day itself is untouched

    def test_a_day_off_is_paid_on_its_own(self):
        week = [day(5), day(0, 3, status=S.WEEKLY_OFF, approved=180)]
        daily = lines(self.pay("daily", "800", week))
        self.assertEqual(daily["DAY_OFF_WORK"], (Decimal("3.00"), Decimal("600")))
        self.assertEqual(daily["HOURS"], (Decimal("5"), Decimal("500")))

    def test_the_part_hour_rule_is_for_the_total(self):
        forty = rules(minimum_overtime_minutes=40, overtime_rounding_minutes=60)
        # 25 minutes on each of four days: nothing day by day, 1 h 40 in all.
        week = [day(8, Decimal(25) / 60) for _ in range(4)]
        self.assertEqual(lines(self.pay("daily", "800", week, rules=forty))["OVERTIME"][0], Decimal("2.00"))
        self.assertNotIn("OVERTIME", lines(self.pay("daily", "800", week, over=None, rules=forty)))
        self.assertNotIn("OVERTIME", lines(self.pay("daily", "800", week[:1], rules=forty)))

    def test_a_twelve_hour_shift_needs_twelve_hours(self):
        """Time out of office is working time (2026-12-30), so 07-19 is 12 hours
        and an hour late is an hour missing."""
        full = self.pay("daily", "1200", [day(12, shift=TWELVE)] * 2)
        self.assertEqual(lines(full), {"DAYS": (Decimal("2"), Decimal("2400"))})
        late = self.pay("daily", "1200", [day(12, shift=TWELVE), day(11, shift=TWELVE)])
        self.assertEqual((late["net"], late["hours"]["needed"], late["hours"]["short"]),
                         (Decimal("2300"), 24 * 60, 60))

    def test_a_part_day_leave_needs_only_the_rest(self):
        half = SimpleNamespace(leave_minutes=240, approved_pay_type="paid", approved_pay_percentage=Decimal("100"))
        full = self.pay("daily", "800", [day(4, status=S.PRESENT, leave=half)])
        self.assertEqual(lines(full), {"DAYS": (Decimal("1"), Decimal("800"))})
        # An hour short of its 4: the paid half stays, 3 hours are paid.
        short = self.pay("daily", "800", [day(3, status=S.PRESENT, leave=half)])
        self.assertEqual(lines(short), {"DAYS": (Decimal("0.5"), Decimal("400")),
                                        "HOURS": (Decimal("3"), Decimal("300"))})

    def test_different_shifts_use_their_own_hourly_rate(self):
        # 1,100 a day: 137.50 an hour on the 8-hour shift, 100 on the 11-hour one;
        # an overtime hour is their average x 2 = 237.50, up to 238 (2026-12-30).
        result = self.pay("daily", "1100", [day(8, 2), day(11, 2, shift=LONG)])
        self.assertEqual(lines(result)["OVERTIME"], (Decimal("4.00"), Decimal("952")))

    def test_overtime_not_paid_still_makes_up_for_late_hours(self):
        result = self.pay("daily", "800", [day(5), day(8, 4)], rules=rules(overtime_method="none"))
        self.assertEqual(lines(result), {"DAYS": (Decimal("2"), Decimal("1600"))})

    def test_overtime_set_by_hand_wins(self):
        by_hand = SimpleNamespace(hours=Decimal("7"), day_off_hours=Decimal("0"))
        result = self.pay("daily", "800", senior_week(), overtime_override=by_hand)
        self.assertEqual(lines(result), {"DAYS": (Decimal("5"), Decimal("4000")),
                                         "OVERTIME": (Decimal("7"), Decimal("1400"))})

    def test_present_days_set_by_hand_are_full_days(self):
        week = [day(3), day(8, 2)]
        for record, date in zip(week, (D(2026, 8, 10), D(2026, 8, 11))):
            record.work_date, record.early_out_minutes = date, 0
        fixed = overrides.apply(week, SimpleNamespace(present_days=2))
        self.assertEqual(lines(self.pay("daily", "800", fixed)),
                         {"DAYS": (Decimal("2"), Decimal("1600")), "OVERTIME": (Decimal("2.00"), Decimal("400"))})
        one = overrides.apply(week, SimpleNamespace(present_days=1))
        self.assertEqual(lines(self.pay("daily", "800", one))["DAYS"], (Decimal("1"), Decimal("800")))

    def test_hours_set_by_hand_are_taken_as_they_are(self):
        result = self.pay("hourly", "100", senior_week(), worked_hours=Decimal("42"))
        self.assertEqual(lines(result)["HOURS"], (Decimal("42.00"), Decimal("4200")))
        self.assertIsNone(result["hours"])

    def test_off_it_is_day_by_day(self):
        result = calculate_pay("daily", Decimal("800"), senior_week())
        self.assertEqual(lines(result), {"DAYS": (Decimal("3"), Decimal("2400")),
                                         "HOURS": (Decimal("8"), Decimal("800")),
                                         "OVERTIME": (Decimal("12.00"), Decimal("2400"))})


class AfterShiftTests(SimpleTestCase):
    def after(self, decided=None, allowed=True, **day_values):
        values = {"made_up_minutes": 0, "after_shift_minutes": 90, "overtime_minutes": 30,
                  "is_closed": True, "open_overtime": False, "check_out_by_rule": False, **day_values}
        return countable_after_shift(SimpleNamespace(**values), decided=decided, allowed=allowed)

    def test_every_minute_after_the_shift_counts(self):
        self.assertEqual(self.after(), 90)                     # "starts after 60" would leave 30
        self.assertEqual(self.after(decided=30), 90)           # all of it approved

    def test_a_decision_wins(self):
        self.assertEqual(self.after(decided=0), 0)
        self.assertEqual(self.after(decided=20), 20)
        self.assertEqual(self.after(decided=0, made_up_minutes=45), 45)

    def test_nobody_scanned_out_or_overtime_not_allowed(self):
        self.assertEqual(self.after(open_overtime=True), 0)
        self.assertEqual(self.after(allowed=False), 0)
        # An open session somebody then set the end of.
        self.assertEqual(self.after(decided=120, open_overtime=True, after_shift_minutes=0, overtime_minutes=0), 120)


class WeekCase(WeeklyCase):
    """The senior's week from real scans, generated as a pay group's week."""

    def setUp(self):
        super().setUp()
        self.day_shift = schedule.create_shift(actor=self.admin, company_id=self.company.pk, values={
            "code": "EIGHT", "name": "Eight hours", "start_time": datetime.time(9), "end_time": datetime.time(17),
            "spans_next_day": False, "grace_in_minutes": 0, "minimum_full_day_minutes": 480,
            "minimum_half_day_minutes": 240, "overtime_after_minutes": 60})
        schedule.update_attendance_settings(actor=self.admin, company_id=self.company.pk,
                                            values={"company_shift": self.day_shift})

    def turn_on(self, **values):
        return change_salary_rules(actor=self.admin, company_id=self.company.pk,
                                   values={"effective_from": D(2026, 8, 1), **values})

    def seniors_week(self):
        self.work(D(2026, 8, 9), (12, 0), (17, 0))
        self.work(D(2026, 8, 10), (14, 0), (17, 0))
        self.work(D(2026, 8, 11), (9, 0), (18, 30))
        self.work(D(2026, 8, 12), (9, 0), (21, 30))
        self.work(D(2026, 8, 13), (9, 0), (23, 0))

    def codes(self, record):
        with use_company(self.company):
            return {line.code: (line.quantity, line.amount) for line in record.lines.all()}


class WeekRunTests(WeekCase):
    def setUp(self):
        super().setUp()
        self.daily("800")
        self.join(D(2026, 8, 1))
        self.seniors_week()

    def test_the_week_pays_full_and_four_hours(self):
        self.turn_on(balance_hours_weekly=True)
        record = self.pay_record(self.week(D(2026, 8, 12)))
        self.assertEqual(self.codes(record), {"DAYS": (Decimal("5.00"), Decimal("4000.00")),
                                              "OVERTIME": (Decimal("4.00"), Decimal("800.00"))})
        page = self.client
        page.force_login(self.admin)
        slip = page.get(reverse("payroll:payslip", args=[record.pk]))
        self.assertContains(slip, "Hours over the week")
        self.assertContains(slip, "<strong>44h 0m</strong> worked", html=False)
        self.assertNotContains(slip, "Hours in office")
        self.assertEqual(page.get(reverse("payroll:payslip", args=[record.pk]) + "?format=pdf").status_code, 200)
        # Attendance -> Summary shows the same hours before generating.
        panel = page.get(reverse("payroll:attendance_summary_person", args=[self.employee.pk]),
                         {"group": self.group.pk, "week": "2026-08-08", "year": 2026, "month": 8})
        self.assertContains(panel, "<strong>4 h</strong> overtime", html=False)
        self.assertContains(panel, "40h 0m needed, 44h 0m worked")

    def test_the_monthly_switch_leaves_weekly_workers_alone(self):
        self.turn_on(balance_hours_monthly=True)
        record = self.pay_record(self.week(D(2026, 8, 12)))
        self.assertIsNone(record.calculation_snapshot["hours"])

    def test_same_day_make_up_is_not_counted_twice(self):
        # 3 hours late and 5 hours after the shift on one day: 10 hours in all.
        self.turn_on(balance_hours_weekly=True)
        self.work(D(2026, 8, 17), (12, 0), (22, 0))
        record = self.pay_record(self.week(D(2026, 8, 17)))
        self.assertEqual(self.record(D(2026, 8, 17)).shift_minutes, 300)
        self.assertEqual(self.record(D(2026, 8, 17)).after_shift_minutes, 300)
        self.assertEqual(self.codes(record), {"DAYS": (Decimal("1.00"), Decimal("800.00")),
                                              "OVERTIME": (Decimal("2.00"), Decimal("400.00"))})

    def test_a_rejected_evening_counts_nothing(self):
        self.turn_on(balance_hours_weekly=True)
        self.decide(self.record(D(2026, 8, 13)), approve=False)
        record = self.pay_record(self.week(D(2026, 8, 12)))
        # 12 h after the shifts less 6 rejected: 38 of 40.
        self.assertEqual(record.calculation_snapshot["hours"]["short"], 120)
        self.assertEqual(record.net_pay, Decimal("3800.00"))

    def test_turning_it_on_asks_for_the_draft_again(self):
        run = self.week(D(2026, 8, 12))
        self.assertEqual(rules_changed_since(self.company.pk, run), 0)
        self.turn_on(balance_hours_weekly=True)
        self.assertEqual(rules_changed_since(self.company.pk, run), 1)
        self.assertEqual(rules_changed_since(self.company.pk, self.week(D(2026, 8, 12))), 0)

    def test_a_draft_from_before_the_setting_existed_is_current(self):
        run = self.week(D(2026, 8, 12))
        with use_company(self.company):
            record = run.records.get()
            del record.calculation_snapshot["rules"]["balance_hours"]
            record.save(update_fields=["calculation_snapshot"])
        self.assertEqual(rules_changed_since(self.company.pk, run), 0)


class MonthRunTests(WeekCase):
    def test_monthly_staff_over_the_month(self):
        self.turn_on(balance_hours_monthly=True)
        self.seniors_week()
        record = self.pay_record(self.month())
        found = record.calculation_snapshot["hours"]
        self.assertEqual((found["period"], found["needed"], found["worked"], found["overtime"]),
                         ("month", 2400, 2640, 240))
        # 30,000 / 30 / 8 h x 2 = 250 an hour.
        self.assertEqual(self.codes(record)["OVERTIME"], (Decimal("4.00"), Decimal("1000.00")))
        self.assertNotIn("HALF_DAY", self.codes(record))


class SettingsTests(WeekCase):
    def test_the_two_switches_on_the_page(self):
        self.client.force_login(self.admin)
        url = reverse("payroll:salary_settings")
        page = self.client.get(url)
        self.assertContains(page, "Weekly workers: add up the hours of the whole week")
        self.assertContains(page, "Monthly staff: add up the hours of the whole month")
        self.assertNotContains(page, "A half day pays")
        response = self.client.post(url, {
            "section": "rules", "applies_month": "8", "applies_year": "2026",
            "monthly_proration_method": "fixed_30", "monthly_divisor": "30",
            "absence_deduction_method": "day_fraction", "incomplete_day_treatment": "pay_full",
            "money_rounding_increment": "1", "money_rounding_mode": "half_up",
            "balance_hours_weekly": "on", **OVERTIME_POST})
        self.assertRedirects(response, url)
        with use_company(self.company):
            version = PayrollPolicyVersion.objects.get()
        self.assertTrue(version.config("balance_hours_weekly"))
        self.assertFalse(version.config("balance_hours_monthly"))
        self.assertContains(self.client.get(url), "Weekly workers over the week")


class DayTests(WeekCase):
    """What attendance keeps for it on the day itself."""

    def test_a_status_set_by_hand(self):
        from attendance import correction_services

        self.work(D(2026, 8, 10), (14, 0), (17, 0))
        for status, minutes in (("present", 480), ("absent", 0)):
            correction_services.change_status(
                actor=self.admin, company_id=self.company.pk, employee_id=self.employee.pk,
                work_date=D(2026, 8, 10), status=status, reason="Site visit")
            recalculate(self.company.pk, start=D(2026, 8, 10), end=D(2026, 8, 10), now=LATER)
            self.assertEqual(self.record(D(2026, 8, 10)).shift_minutes, minutes, status)

    def test_a_day_off_keeps_none(self):
        self.assertEqual(hours.count([day(0, 5, status=S.HOLIDAY)], "week").after, 0)
