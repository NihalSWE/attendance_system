"""The weeks a filter offers (2026-12-30, common/weeks.py)."""

import calendar
import datetime

from django.test import SimpleTestCase

from common import weeks

D = datetime.date


class WeeksTests(SimpleTestCase):
    def test_a_week_across_two_months_is_under_both(self):
        december = weeks.touching(2026, 12, calendar.SATURDAY)
        self.assertEqual((december[0], december[-1]),
                         ((D(2026, 11, 28), D(2026, 12, 4)), (D(2026, 12, 26), D(2027, 1, 1))))
        self.assertEqual(weeks.touching(2027, 1, calendar.SATURDAY)[0], december[-1])
        self.assertEqual(weeks.touching(2026, 11, calendar.SATURDAY)[-1], december[0])

    def test_every_day_of_a_month_is_in_exactly_one_week(self):
        for starts_on in range(7):
            for month in range(1, 13):
                listed = weeks.touching(2028, month, starts_on)
                for day in range(1, calendar.monthrange(2028, month)[1] + 1):
                    self.assertEqual(sum(a <= D(2028, month, day) <= b for a, b in listed), 1)
                self.assertTrue(all(a.weekday() == starts_on for a, _ in listed))

    def test_the_running_week_is_marked_and_the_default(self):
        listed = weeks.touching(2026, 12, calendar.SATURDAY)
        self.assertEqual(weeks.latest_begun(listed, D(2026, 12, 21)), (D(2026, 12, 19), D(2026, 12, 25)))
        self.assertEqual(weeks.latest_begun(listed, D(2026, 1, 1)), listed[0])
        self.assertEqual([label for _, label in weeks.options(listed, D(2026, 12, 21))][-2:],
                         ["19 Dec – 25 Dec (this week)", "26 Dec – 01 Jan"])
