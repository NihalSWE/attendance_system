"""Salary settings forms. Convenience only — ``payroll.policy`` re-validates
every value and re-checks the actor before writing."""

import datetime
from decimal import Decimal

from django import forms
from django.utils import timezone

from attendance.views import MONTHS
from common.forms import StyledFormMixin, TIME_INPUT_FORMATS, date_widget, time_widget
from payroll import penalties
from payroll.models import (AttendancePenaltyRule, PayGroup, PayrollPolicyVersion,
                            SalaryComponent)
from payroll.policy import plain

Version = PayrollPolicyVersion

ROUNDING_STEPS = (
    # Every salary amount is already whole (payroll/rounding.py, 2026-12-28).
    ("1", "Whole taka, always rounded up"),
    ("5", "Nearest 5"),
    ("10", "Nearest 10"),
)


#: Who gets the attendance bonus: every working day, or at least some days.
BONUS_RULES = {
    "month": (("all", "Present every working day of the month (100%)"),
              ("min", "Present at least a number of days")),
    "week": (("all", "Present every working day of the week (100%)"),
             ("min", "Present at least a number of days")),
}


class RoundingStepField(forms.TypedChoiceField):
    """"0.01" was "exact amount" until 2026-12-28; it now means whole taka."""

    def to_python(self, value):
        value = super().to_python(value)
        return "1" if value == "0.01" else value


class SalaryRulesForm(StyledFormMixin, forms.Form):
    """New salary rules from a month. Saving never edits the rules in force.

    ``PART`` (2026-12-30): a subclass shows and saves only those rules, plus
    the month; the service keeps the others as they are. The API uses all."""

    PART = None

    applies_month = forms.TypedChoiceField(label="Applies from month", choices=MONTHS, coerce=int)
    applies_year = forms.TypedChoiceField(label="Year", coerce=int)

    monthly_proration_method = forms.ChoiceField(
        label="One day's pay for absence deductions",
        choices=[
            choice for choice in Version.MonthlyProration.choices
            if choice[0] != Version.MonthlyProration.NONE
        ],
        help_text=(
            "How a monthly salary becomes one day's pay for absence and unpaid leave "
            "deductions. This also sets the daily base of the overtime hourly rate."
        ),
    )
    monthly_divisor = forms.DecimalField(
        label="Fixed number of days",
        min_value=Decimal("1"), max_value=Decimal("31"), decimal_places=2,
        help_text="Only used with “a fixed number of days”. The standard is 30.",
    )
    absence_deduction_method = forms.ChoiceField(
        label="Absence is deducted",
        choices=Version.AbsenceDeduction.choices,
        help_text=(
            "“By minutes” also deducts arriving late or leaving early. "
            "“Only through penalty rules” deducts nothing until penalty rules are set."
        ),
    )
    incomplete_day_treatment = forms.ChoiceField(
        label="A day without a check-out is",
        choices=Version.INCOMPLETE_CHOICES,
        help_text="Until someone corrects the day.",
    )
    daily_paid_days_off = forms.BooleanField(
        required=False, label="Pay daily-rate staff for paid holidays and weekly offs",
    )
    hourly_paid_days_off = forms.BooleanField(
        required=False, label="Pay hourly staff their shift hours on paid holidays and weekly offs",
    )
    money_rounding_increment = RoundingStepField(
        label="Round net salary to", choices=ROUNDING_STEPS, coerce=Decimal,
    )
    money_rounding_mode = forms.ChoiceField(
        label="Rounding direction", choices=Version.RoundingMode.choices,
        help_text="Only used with 5 or 10.",
    )
    allow_negative_net_pay = forms.BooleanField(
        required=False, label="Allow a salary below zero when deductions are larger than pay",
    )
    maximum_period_deduction_percent = forms.DecimalField(
        label="Penalties can take at most (%)", required=False,
        min_value=Decimal("0.01"), max_value=Decimal("100"), decimal_places=2,
        help_text="Of a month's pay, all penalty rules together. Leave empty for no limit.",
    )
    # Hours over the pay period (2026-12-28, payroll/hours.py).
    balance_hours_weekly = forms.BooleanField(
        required=False, label="Weekly workers: add up the hours of the whole week")
    balance_hours_monthly = forms.BooleanField(
        required=False, label="Monthly staff: add up the hours of the whole month")
    overtime_multiplier = forms.DecimalField(
        label="Overtime pays (× the hourly rate)",
        min_value=Decimal("1"), max_value=Decimal("10"), decimal_places=2,
        help_text="2 = double pay. Only approved overtime is paid.",
    )
    holiday_overtime_multiplier = forms.DecimalField(
        label="Work on a day off pays (× the hourly rate)",
        min_value=Decimal("1"), max_value=Decimal("10"), decimal_places=2,
        help_text="Holidays and weekly offs: every approved minute worked.",
    )
    minimum_overtime_minutes = forms.IntegerField(
        label="Don't pay overtime shorter than (minutes)", min_value=0, max_value=1440,
        help_text=(
            "Per day, or for the whole week or month when its hours are added up: less than this earns nothing. With blocks, a remainder reaching "
            "this many minutes earns the next block. With 40 minutes and 1-hour blocks, "
            "50 minutes pays 1 hour; 2 hours 40 minutes pays 3 hours."
        ),
    )
    overtime_rounding_minutes = forms.TypedChoiceField(
        label="Pay overtime in blocks of", coerce=int,
        choices=[(0, "Every minute (no blocks)"), (15, "15 minutes"),
                 (30, "30 minutes"), (60, "1 hour")],
        help_text=(
            "Applied separately each day, or once to the week's or month's total when its hours "
            "are added up. Complete blocks "
            "plus a remainder reaching the minimum are paid. If the minimum is 0, only "
            "complete blocks are paid. No blocks pays exact minutes after the daily minimum."
        ),
    )

    # Attendance bonus (2026-11-04, payroll/attendance_bonus.py).
    bonus_monthly = forms.BooleanField(required=False, label="Monthly staff: a bonus every salary month")
    bonus_monthly_rule = forms.ChoiceField(
        label="Monthly bonus: who gets it", choices=BONUS_RULES["month"], required=False,
        help_text="Also the rule of weekly workers' once-a-month bonus.")
    bonus_monthly_days = forms.IntegerField(
        label="Present at least (days in the month)", required=False, min_value=1, max_value=31,
        help_text="A month with fewer working days needs all of them.")
    bonus_weekly = forms.BooleanField(required=False, label="Weekly workers: a bonus every week")
    bonus_weekly_rule = forms.ChoiceField(label="Weekly bonus: who gets it", choices=BONUS_RULES["week"],
                                          required=False)
    bonus_weekly_days = forms.IntegerField(
        label="Present at least (days in the week)", required=False, min_value=1, max_value=7,
        help_text="A week with fewer working days needs all of them.")
    bonus_weekly_by_month = forms.BooleanField(
        required=False,
        label="Weekly workers: a bonus once a month instead (paid in the last week of the month)")
    bonus_percent = forms.DecimalField(
        label="Bonus (% of basic pay)", required=False,
        min_value=Decimal("0.01"), max_value=Decimal("100"), decimal_places=2,
        help_text=("Needed when a bonus is on. Of the month's basic salary, or the pay for the days or hours "
                   "of that week or month. A department's or an employee's own % or amount wins over it."))

    def __init__(self, *args, years=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._set_up(years)
        if self.PART is not None:
            for name in set(self.fields) - {"applies_month", "applies_year", *self.PART}:
                del self.fields[name]

    def _set_up(self, years):
        for name in ("bonus_monthly_days", "bonus_weekly_days"):
            self.fields[name].widget.attrs["data-show-when"] = f"{name.replace('_days', '_rule')}:min"
        # Weekly workers: every week or once a month, never both (the page
        # switches the other one off; the rules refuse both).
        self.fields["bonus_weekly"].widget.attrs["data-only-one"] = "bonus_weekly_by_month"
        self.fields["bonus_weekly_by_month"].widget.attrs["data-only-one"] = "bonus_weekly"
        # Only for "a fixed number of days" (dependent.js shows/hides it).
        self.fields["monthly_divisor"].widget.attrs["data-show-when"] = (
            f"monthly_proration_method:{Version.MonthlyProration.FIXED_DIVISOR}"
        )
        today = timezone.localdate()
        years = set(years or range(today.year - 1, today.year + 3))
        # A change already saved further ahead must still be selectable.
        start = self.initial.get("applies_year")
        if start:
            years |= set(range(min(years), start + 1))
        self.fields["applies_year"].choices = [(year, year) for year in sorted(years)]

    @classmethod
    def initial_from(cls, rules, today):
        """Start the form from the rules in force, applying from this month."""
        version = rules.version or Version()
        return {
            "applies_month": today.month,
            "applies_year": today.year,
            "monthly_proration_method": version.monthly_proration_method,
            "monthly_divisor": plain(version.monthly_divisor),
            "absence_deduction_method": version.absence_deduction_method,
            "incomplete_day_treatment": version.config("incomplete_day_treatment"),
            "daily_paid_days_off": version.config("daily_paid_days_off"),
            "hourly_paid_days_off": version.config("hourly_paid_days_off"),
            "money_rounding_increment": plain(max(version.money_rounding_increment, Decimal("1"))),
            "money_rounding_mode": version.money_rounding_mode,
            "allow_negative_net_pay": version.allow_negative_net_pay,
            "maximum_period_deduction_percent": (
                plain(version.maximum_period_deduction_percent)
                if version.maximum_period_deduction_percent is not None else None
            ),
            "balance_hours_weekly": version.config("balance_hours_weekly"),
            "balance_hours_monthly": version.config("balance_hours_monthly"),
            "overtime_multiplier": plain(version.overtime_multiplier),
            "holiday_overtime_multiplier": plain(version.holiday_overtime_multiplier),
            "minimum_overtime_minutes": version.minimum_overtime_minutes,
            "overtime_rounding_minutes": version.overtime_rounding_minutes,
            "bonus_monthly": version.config("bonus_monthly"),
            "bonus_monthly_rule": "min" if version.config("bonus_monthly_days") else "all",
            "bonus_monthly_days": version.config("bonus_monthly_days"),
            "bonus_weekly": version.config("bonus_weekly"),
            "bonus_weekly_rule": "min" if version.config("bonus_weekly_days") else "all",
            "bonus_weekly_days": version.config("bonus_weekly_days"),
            "bonus_weekly_by_month": version.config("bonus_weekly_by_month"),
            "bonus_percent": version.config("bonus_percent"),
        }

    def clean(self):
        data = super().clean()
        on = data.get("bonus_monthly") or data.get("bonus_weekly") or data.get("bonus_weekly_by_month")
        if data.get("bonus_weekly") and data.get("bonus_weekly_by_month"):
            self.add_error("bonus_weekly_by_month", "Weekly workers get the bonus every week or once a month, "
                                                    "not both: switch one off.")
        for period in ("monthly", "weekly"):
            if data.get(f"bonus_{period}_rule") == "min" and not data.get(f"bonus_{period}_days"):
                used = data.get(f"bonus_{period}") or (period == "monthly" and data.get("bonus_weekly_by_month"))
                if used:
                    self.add_error(f"bonus_{period}_days", "Give the number of days.")
        if on and data.get("bonus_percent") is None and "bonus_percent" not in self.errors:
            self.add_error("bonus_percent", "Give the bonus %: it is needed when the bonus is on.")
        return data

    def service_values(self):
        data = dict(self.cleaned_data)
        data["effective_from"] = datetime.date(data.pop("applies_year"), data.pop("applies_month"), 1)
        for period in ("monthly", "weekly"):
            if data.pop(f"bonus_{period}_rule", "min") != "min":
                data[f"bonus_{period}_days"] = None
        return data


class OvertimeRulesForm(SalaryRulesForm):
    """Salary -> Overtime settings."""

    PART = ("balance_hours_weekly", "balance_hours_monthly", "overtime_multiplier",
            "holiday_overtime_multiplier", "minimum_overtime_minutes", "overtime_rounding_minutes")


class PayRulesForm(SalaryRulesForm):
    """Salary settings -> Pay and absence."""

    PART = ("monthly_proration_method", "monthly_divisor", "absence_deduction_method",
            "incomplete_day_treatment", "daily_paid_days_off", "hourly_paid_days_off",
            "money_rounding_increment", "money_rounding_mode", "allow_negative_net_pay",
            "maximum_period_deduction_percent")


class BonusRulesForm(SalaryRulesForm):
    """Salary settings -> Attendance bonus."""

    PART = ("bonus_monthly", "bonus_monthly_rule", "bonus_monthly_days", "bonus_weekly",
            "bonus_weekly_rule", "bonus_weekly_days", "bonus_weekly_by_month", "bonus_percent")


def _month_fields(label):
    return (
        forms.TypedChoiceField(label=label, choices=MONTHS, coerce=int),
        forms.TypedChoiceField(label="Year", coerce=int),
    )


def _set_month_choices(form, month_key, year_key):
    """This month by default; years around today, plus any year already chosen."""
    today = timezone.localdate()
    form.fields[month_key].initial = today.month
    form.fields[year_key].initial = today.year
    years = set(range(today.year - 1, today.year + 3))
    if form.initial.get(year_key):
        years.add(form.initial[year_key])
    form.fields[year_key].choices = [(year, year) for year in sorted(years)]


class PenaltyRuleForm(StyledFormMixin, forms.Form):
    """A penalty rule, or a new version of one from a month."""

    Rule = AttendancePenaltyRule

    name = forms.CharField(label="Rule name", max_length=120,
                           help_text="Shown on payslips, e.g. “Late more than 10 minutes”.")
    metric = forms.ChoiceField(
        label="What it measures",
        choices=[(m, AttendancePenaltyRule.Metric(m).label) for m in penalties.AVAILABLE_METRICS],
    )
    operator = forms.ChoiceField(label="By", choices=AttendancePenaltyRule.Operator.choices)
    threshold_minutes = forms.IntegerField(
        label="Minutes", required=False, min_value=0, max_value=1440,
        help_text="Not used for an absent day.",
    )
    occurrence_mode = forms.ChoiceField(
        label="It counts",
        choices=[(m, AttendancePenaltyRule.OccurrenceMode(m).label) for m in penalties.AVAILABLE_MODES],
    )
    required_occurrences = forms.IntegerField(
        label="How many days", min_value=1, max_value=31, initial=1,
        help_text="For “every so many days” or “in a row”, e.g. 3.",
    )
    deduction_method = forms.ChoiceField(
        label="Deduct", choices=AttendancePenaltyRule.DeductionMethod.choices,
    )
    deduction_value = forms.DecimalField(
        label="Amount", required=False, min_value=Decimal("0"), decimal_places=4,
        help_text="Minutes, days (0.5 = half a day) or money, depending on what is deducted.",
    )
    exclusive_group = forms.CharField(
        label="Group", required=False, max_length=40,
        help_text="Rules in one group do not add up on the same day: the larger counts. Optional.",
    )
    maximum_deduction = forms.DecimalField(
        label="At most per month", required=False, min_value=Decimal("0.01"), decimal_places=2,
        help_text="Leave empty for no limit.",
    )
    applies_month, applies_year = _month_fields("Applies from month")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _set_month_choices(self, "applies_month", "applies_year")
        # Fields that only apply to some choices (dependent.js shows/hides them;
        # the service ignores a value that does not apply).
        minutes = ",".join(m for m in penalties.AVAILABLE_METRICS if m != AttendancePenaltyRule.Metric.ABSENCE)
        for name in ("operator", "threshold_minutes"):
            self.fields[name].widget.attrs["data-show-when"] = f"metric:{minutes}"
        self.fields["required_occurrences"].widget.attrs["data-show-when"] = (
            "occurrence_mode:within_period,consecutive_workdays"
        )
        amount = self.fields["deduction_value"].widget.attrs
        amount["data-show-when"] = "deduction_method:fixed_minutes,day_fraction,fixed_amount"
        amount["data-label-when"] = (
            "deduction_method:fixed_minutes=Minutes to deduct"
            "|day_fraction=Days of pay (0.5 = half a day)"
            "|fixed_amount=Amount to deduct"
        )
        self.fields["deduction_value"].help_text = ""

    @classmethod
    def initial_from(cls, rule, today):
        month = max(rule.effective_from, today.replace(day=1))
        return {
            **{field: getattr(rule, field) for field in penalties.RULE_FIELDS},
            "deduction_value": plain(rule.deduction_value),
            "applies_month": month.month,
            "applies_year": month.year,
        }

    def service_values(self):
        data = dict(self.cleaned_data)
        data["effective_from"] = datetime.date(data.pop("applies_year"), data.pop("applies_month"), 1)
        if data.get("deduction_value") is None:
            data["deduction_value"] = Decimal("0")
        return data


class StopPenaltyRuleForm(StyledFormMixin, forms.Form):
    stops_month, stops_year = _month_fields("No longer applies from month")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _set_month_choices(self, "stops_month", "stops_year")

    def stops_from(self):
        return datetime.date(self.cleaned_data["stops_year"], self.cleaned_data["stops_month"], 1)


class OvertimeDecisionForm(StyledFormMixin, forms.Form):
    """Approve or reject one day's overtime; the pressed button says which.

    A day whose overtime session was never scanned out of asks for the time
    the person left; any other day asks how many of the counted minutes to
    approve. ``payroll.overtime`` re-checks both.
    """

    minutes = forms.IntegerField(
        label="Minutes to approve", required=False, min_value=1, max_value=1440,
        help_text="All of it, or fewer.",
    )
    check_out = forms.TimeField(
        label="They left at", required=False, input_formats=TIME_INPUT_FORMATS,
        widget=time_widget(),
        help_text="24-hour time. The minutes are counted from when overtime starts to this time.",
    )
    note = forms.CharField(
        label="Note", required=False, max_length=255,
        help_text="Optional. Kept with the decision, e.g. “Stock count”.",
    )

    def __init__(self, *args, claim, **kwargs):
        super().__init__(*args, **kwargs)
        if claim.open_from is not None:
            del self.fields["minutes"]
        else:
            del self.fields["check_out"]


class GeneralSettingsForm(StyledFormMixin, forms.Form):
    currency = forms.RegexField(
        label="Currency", regex=r"^[A-Za-z]{3}$", max_length=3,
        error_messages={"invalid": "Use a three-letter currency code, e.g. BDT."},
        help_text="Three-letter code, e.g. BDT. Used on payslips when a salary has none.",
    )
    default_pay_day = forms.IntegerField(
        label="Pay day", required=False, min_value=1, max_value=31,
        help_text="Day of the month salary is usually paid. Optional.",
    )


def _ordinal(day):
    suffix = "th" if 10 <= day % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


class SalaryMonthForm(StyledFormMixin, forms.Form):
    """When a salary month starts (payroll/periods.py, 2026-10-24). One box
    (2026-10-26): the month a change starts from is the first with no salary."""

    start_day = forms.TypedChoiceField(
        label="Salary month starts on", coerce=int,
        choices=[(1, "1st - the calendar month (1st to the last day)")] + [
            (day, f"{_ordinal(day)} - from the {_ordinal(day)} to the {_ordinal(day - 1)} of the next month")
            for day in range(2, 29)],
    )


class PayGroupForm(StyledFormMixin, forms.Form):
    """A weekly pay group (payroll/paygroups.py, 2026-10-24)."""

    name = forms.CharField(label="Name", max_length=120,
                           help_text="For example Weekly workers or Factory floor.")
    week_start = forms.TypedChoiceField(label="Week starts on", choices=PayGroup.Weekday.choices,
                                        coerce=int, initial=PayGroup.Weekday.SATURDAY,
                                        help_text="Saturday: each week is Saturday to Friday. It "
                                                  "can change only while the group is unused.")


def _day_field(label, days, help_text=""):
    """A choice of the group's start days (paygroups.start_days), this week's
    first and chosen: never a date the service would refuse."""
    # Added after StyledFormMixin styled the declared fields: styled here.
    return forms.TypedChoiceField(
        label=label, choices=[(day.isoformat(), text) for day, text in days],
        coerce=datetime.date.fromisoformat, initial=days[0][0].isoformat() if days else None,
        help_text=help_text, widget=forms.Select(attrs={"class": "input select js-select"}))


class PayGroupMemberForm(StyledFormMixin, forms.Form):
    """Put departments and people in a pay group (2026-10-26: several of each
    at once; the start day chosen from a list)."""

    departments = forms.ModelMultipleChoiceField(
        queryset=PayGroup.all_objects.none(), required=False, label="Departments",
        help_text="Everyone in them, including people who join the department later.")
    employees = forms.ModelMultipleChoiceField(
        queryset=PayGroup.all_objects.none(), required=False, label="People",
        help_text="Single people, from any department. A person's own choice wins over their "
                  "department's.")

    def __init__(self, *args, departments, employees, days, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["departments"].queryset = departments.select_related("branch")
        # Two branches can both have "Software": the branch tells them apart.
        self.fields["departments"].label_from_instance = lambda d: f"{d.name} · {d.branch.name}"
        self.fields["employees"].queryset = employees
        self.fields["employees"].label_from_instance = lambda person: person.full_name
        self.fields["effective_from"] = _day_field(
            "Paid weekly from", days, "The first day of a week. Days before it stay monthly.")
        for name, placeholder in (("departments", "Choose departments"), ("employees", "Choose people")):
            self.fields[name].widget.attrs.update({"data-placeholder": placeholder,
                                                   "data-search": "always"})

    def clean(self):
        data = super().clean()
        if not data.get("departments") and not data.get("employees"):
            raise forms.ValidationError("Choose at least one department or one person.")
        return data


class KeepMonthlyForm(StyledFormMixin, forms.Form):
    """People who stay monthly although their department is in the group."""

    employees = forms.ModelMultipleChoiceField(queryset=PayGroup.all_objects.none(), label="People")

    def __init__(self, *args, employees, days, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employees"].queryset = employees
        self.fields["employees"].label_from_instance = lambda person: person.full_name
        self.fields["employees"].widget.attrs.update({"data-placeholder": "Choose people",
                                                      "data-search": "always"})
        self.fields["effective_from"] = _day_field("Monthly from", days)


class EndMemberForm(StyledFormMixin, forms.Form):
    """Back to monthly from a start day of the group's weeks."""

    def __init__(self, *args, days, label="Monthly again from", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["effective_to"] = _day_field(
            label, days, "Choosing the day it started removes it, as if never saved.")


class SalaryComponentForm(StyledFormMixin, forms.ModelForm):
    """One catalogue entry: an allowance or a recurring deduction."""

    class Meta:
        model = SalaryComponent
        fields = ("code", "name", "kind", "method", "default_amount",
                  "default_percent", "description")
        labels = {"default_amount": "Amount", "default_percent": "Percentage of basic"}
        help_texts = {
            "code": "Short and unchanging, e.g. HOUSE_RENT. It appears on the payslip line.",
            "default_amount": "What someone gets by default; it can be changed per person.",
            "default_percent": "For example 40 for 40% of that month's basic.",
        }
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["default_amount"].required = False
        self.fields["default_percent"].required = False
        # Only one of the two applies; the other is hidden as the method changes.
        self.fields["default_amount"].widget.attrs["data-show-when"] = "method:fixed"
        self.fields["default_percent"].widget.attrs["data-show-when"] = "method:percent_of_basic"


class GiveComponentForm(StyledFormMixin, forms.Form):
    """Give one employee an allowance or deduction from a date."""

    component = forms.ModelChoiceField(
        queryset=SalaryComponent.all_objects.none(), label="Allowance or deduction"
    )
    amount = forms.DecimalField(
        label="Amount", required=False, max_digits=14, decimal_places=2, min_value=0,
        help_text="Leave empty to use the company's default for it.",
    )
    percent = forms.DecimalField(
        label="Percentage of basic", required=False, max_digits=7, decimal_places=3,
        min_value=0, help_text="Leave empty to use the company's default.",
    )
    effective_from = forms.DateField(label="From", widget=date_widget("Choose a date"))
    reason = forms.CharField(label="Note", max_length=255, required=False)

    def __init__(self, *args, components=None, **kwargs):
        super().__init__(*args, **kwargs)
        if components is not None:
            self.fields["component"].queryset = components
        self.fields["component"].empty_label = "Select one"


class EndComponentForm(StyledFormMixin, forms.Form):
    last_day = forms.DateField(label="Last day", widget=date_widget("Choose a date"))


class AttendanceBonusForm(StyledFormMixin, forms.Form):
    """One employee's own attendance bonus (2026-11-04): a % of basic pay or a
    flat amount per bonus; both empty goes back to the department's or the
    company's. Typing in one box empties the other (attendance_bonus.js)."""

    bonus_percent = forms.DecimalField(label="Bonus % of basic pay", required=False,
                                       min_value=Decimal("0.01"), max_value=Decimal("100"), decimal_places=2)
    bonus_amount = forms.DecimalField(label="Or a flat amount per bonus", required=False,
                                      min_value=Decimal("0.01"), decimal_places=2)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["bonus_percent"].widget.attrs["data-either"] = "bonus_amount"
        self.fields["bonus_amount"].widget.attrs["data-either"] = "bonus_percent"
        self.fields["bonus_percent"].widget.attrs["data-bonus-percent"] = ""
        self.fields["bonus_amount"].widget.attrs["data-bonus-amount"] = ""
