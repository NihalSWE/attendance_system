"""Monthly payroll: company salary settings and rule versions, period, run,
one record per employee, and its lines.

Names follow MODEL_FIELD_DICTIONARY.md §54-55, §60-62 and §65. Salary
structures, approval steps, payments and corrections are listed in
docs/PHASE_STATUS.md as not built yet.
"""

from decimal import Decimal

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import RangeBoundary, RangeOperators
from django.core.exceptions import ValidationError
from django.db import models

from common.choices import ActiveStatus
from common.db import DateRange
from common.models import ActorTracked, TenantOwned

ZERO = Decimal("0.00")
_DATE_PERIOD = DateRange("effective_from", "effective_to", RangeBoundary())


class PayrollPolicyVersion(TenantOwned, ActorTracked):
    """The salary calculation rules in force from a date (dictionary §55).

    Never edited once active: a change is a new version from a later month,
    so a month's salary can always be recalculated with the rules that
    applied to it. Every version starts on the 1st of a month; a month uses
    the version in force on its first day.

    Only the rules the calculation reads today are on the settings page.
    Penalty stacking and recovery caps are stored with their defaults and
    come alive with those features (plan steps A4, A13). Overtime (A9) pays
    approved minutes at × the hourly rate: 2× by default (Ajay, 2026-09-14).
    """

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        RETIRED = "retired", "Replaced"

    class MonthlyProration(models.TextChoices):
        FIXED_DIVISOR = "fixed_30", "Monthly salary ÷ a fixed number of days"
        CALENDAR_DAYS = "calendar_days", "Monthly salary ÷ days in that month"
        SCHEDULED_WORKDAYS = "scheduled_workdays", "Monthly salary ÷ working days in that month"
        NONE = "none", "No per-day value"

    class DailyRateMethod(models.TextChoices):
        EXPLICIT_RATE = "explicit_rate", "The employee's own daily rate"
        MONTHLY_DIVISOR = "monthly_divisor", "Monthly salary ÷ the fixed number of days"
        SCHEDULED_WORKDAYS = "scheduled_workdays", "Monthly salary ÷ working days"

    class HourlyRateMethod(models.TextChoices):
        EXPLICIT_RATE = "explicit_rate", "The employee's own hourly rate"
        DAILY_SCHEDULED_HOURS = "daily_scheduled_hours", "Daily rate ÷ shift hours"
        MONTHLY_STANDARD_HOURS = "monthly_standard_hours", "Monthly salary ÷ standard monthly hours"

    class AbsenceDeduction(models.TextChoices):
        DAY_FRACTION = "day_fraction", "By day: an absent day is one day's pay"
        SCHEDULED_MINUTES = "scheduled_minutes", "By minutes: every minute short of the shift"
        RULE_ONLY = "rule_only", "Only through penalty rules"

    class PaidLeaveTreatment(models.TextChoices):
        FULL_PAY = "full_pay", "Paid in full"

    class PartialLeaveTreatment(models.TextChoices):
        PAY_PERCENTAGE = "pay_percentage", "Paid at the approved percentage"

    class UnpaidLeaveTreatment(models.TextChoices):
        DEDUCT = "deduct", "Deducted like an absent day"

    class OvertimeMethod(models.TextChoices):
        NONE = "none", "No overtime pay"
        HOURLY_RATE = "hourly_rate", "Hourly rate"
        FIXED_RATE = "fixed_rate", "Fixed rate"
        MULTIPLIER = "multiplier", "Hourly rate × multiplier"

    class LateStacking(models.TextChoices):
        HIGHEST_ONLY = "highest_only", "Highest rule only"
        CUMULATIVE = "cumulative", "All matching rules"
        CAPPED = "capped", "All matching rules, capped"

    class RoundingMode(models.TextChoices):
        HALF_UP = "half_up", "To the nearest"
        UP = "up", "Up"
        DOWN = "down", "Down"

    # Formula parameters kept in calculation_config, with their defaults.
    # Defaults reproduce the 2026-09-12 salary, with one correction: an hourly
    # employee's Incomplete day (no check-out) is paid the shift's hours, as
    # monthly and daily staff already had it counted present until reviewed.
    CONFIG_DEFAULTS = {
        "incomplete_day_treatment": "pay_full",
        "daily_paid_days_off": False,
        "hourly_paid_days_off": False,
        # Hours added up over the pay period, late ones made up by longer days
        # (2026-12-28, payroll/hours.py).
        "balance_hours_weekly": False,      # weekly workers, over the week
        "balance_hours_monthly": False,     # monthly staff, over the salary month
        # Attendance bonus (2026-11-04, payroll/attendance_bonus.py): off by
        # default. Days None = every working day of the period; else at least
        # that many present days. The percent is of the period's basic pay.
        "bonus_monthly": False,             # monthly staff, every salary month
        "bonus_monthly_days": None,
        "bonus_weekly": False,              # weekly workers, every week
        "bonus_weekly_days": None,
        "bonus_weekly_by_month": False,     # weekly workers, once a month instead
        "bonus_percent": None,
    }
    # Settings that no longer exist; versions saved with them stay as they were.
    # A half day paid a set % until 2026-12-28; now it pays the hours worked.
    RETIRED_CONFIG = ("half_day_pay_percent",)
    BONUS_SWITCHES = ("bonus_monthly", "bonus_weekly", "bonus_weekly_by_month")
    INCOMPLETE_CHOICES = (
        ("pay_full", "Paid in full until reviewed"),
        ("pay_half", "Paid half of the day"),
        ("unpaid", "Not paid"),
    )
    OVERTIME_STEPS = (0, 15, 30, 60)

    name = models.CharField(max_length=120, default="Salary rules")
    code = models.CharField(max_length=32, default="SALARY")
    version_number = models.PositiveIntegerField()
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    monthly_divisor = models.DecimalField(max_digits=18, decimal_places=6, default=Decimal("30"))
    monthly_proration_method = models.CharField(
        max_length=24, choices=MonthlyProration.choices, default=MonthlyProration.FIXED_DIVISOR
    )
    daily_rate_method = models.CharField(
        max_length=24, choices=DailyRateMethod.choices, default=DailyRateMethod.EXPLICIT_RATE
    )
    hourly_rate_method = models.CharField(
        max_length=24, choices=HourlyRateMethod.choices, default=HourlyRateMethod.EXPLICIT_RATE
    )
    joining_leaving_proration_method = models.CharField(
        max_length=24, choices=MonthlyProration.choices, default=MonthlyProration.CALENDAR_DAYS
    )
    absence_deduction_method = models.CharField(
        max_length=24, choices=AbsenceDeduction.choices, default=AbsenceDeduction.DAY_FRACTION
    )
    paid_leave_treatment = models.CharField(
        max_length=24, choices=PaidLeaveTreatment.choices, default=PaidLeaveTreatment.FULL_PAY
    )
    partial_leave_treatment = models.CharField(
        max_length=24, choices=PartialLeaveTreatment.choices,
        default=PartialLeaveTreatment.PAY_PERCENTAGE,
    )
    unpaid_leave_treatment = models.CharField(
        max_length=24, choices=UnpaidLeaveTreatment.choices, default=UnpaidLeaveTreatment.DEDUCT
    )
    overtime_method = models.CharField(
        max_length=16, choices=OvertimeMethod.choices, default=OvertimeMethod.MULTIPLIER
    )
    overtime_multiplier = models.DecimalField(max_digits=18, decimal_places=6, default=Decimal("2"))
    # Work on a holiday or weekly off: every approved minute is paid at this.
    holiday_overtime_multiplier = models.DecimalField(
        max_digits=18, decimal_places=6, default=Decimal("2")
    )
    # Approved overtime is rounded down to blocks of this many minutes (0 =
    # exact), and a day with less than the minimum pays none.
    overtime_rounding_minutes = models.PositiveIntegerField(default=0)
    minimum_overtime_minutes = models.PositiveIntegerField(default=0)
    require_overtime_approval = models.BooleanField(default=True)
    late_penalty_stacking_method = models.CharField(
        max_length=16, choices=LateStacking.choices, default=LateStacking.HIGHEST_ONLY
    )
    maximum_period_deduction_percent = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True
    )
    maximum_recovery_percent_of_net = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True
    )
    money_rounding_mode = models.CharField(
        max_length=16, choices=RoundingMode.choices, default=RoundingMode.HALF_UP
    )
    money_rounding_increment = models.DecimalField(
        max_digits=18, decimal_places=6, default=Decimal("0.01")
    )
    allow_negative_net_pay = models.BooleanField(default=False)
    calculation_config = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    activated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="activated_payroll_policies",
    )
    activated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "payroll_policy_version"
        ordering = ("-effective_from", "-version_number")
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code", "version_number"],
                name="uniq_payroll_policy_version_number",
            ),
            # One set of rules in force at any time.
            ExclusionConstraint(
                name="excl_payroll_policy_active_overlap",
                expressions=[
                    ("company", RangeOperators.EQUAL),
                    ("code", RangeOperators.EQUAL),
                    (_DATE_PERIOD, RangeOperators.OVERLAPS),
                ],
                condition=models.Q(status="active"),
            ),
            models.CheckConstraint(
                condition=models.Q(monthly_divisor__gt=0),
                name="chk_payroll_policy_divisor_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(money_rounding_increment__gt=0),
                name="chk_payroll_policy_rounding_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(effective_to__isnull=True)
                | models.Q(effective_to__gt=models.F("effective_from")),
                name="chk_payroll_policy_period_order",
            ),
        ]

    def __str__(self):
        return f"{self.name} v{self.version_number} from {self.effective_from:%b %Y}"

    def config(self, key):
        return (self.calculation_config or {}).get(key, self.CONFIG_DEFAULTS[key])

    @classmethod
    def _bonus_errors(cls, config):
        """The attendance bonus settings' mistakes, by box name."""
        errors = {}
        if config.get("bonus_weekly") and config.get("bonus_weekly_by_month"):
            errors["bonus_weekly_by_month"] = (
                "Weekly workers get the bonus every week or once a month, not both: switch one off.")
        for key, most in (("bonus_monthly_days", 31), ("bonus_weekly_days", 7)):
            days = config.get(key)
            if days is not None and (not isinstance(days, int) or not 1 <= days <= most):
                errors[key] = f"Use a number of days from 1 to {most}."
        percent = config.get("bonus_percent")
        if any(config.get(key) for key in cls.BONUS_SWITCHES):
            try:
                value = Decimal(str(percent)) if percent not in (None, "") else None
            except ArithmeticError:
                value = None
            if value is None:
                errors["bonus_percent"] = "Give the bonus %: it is needed when the bonus is on."
            elif not (Decimal("0") < value <= Decimal("100")):
                errors["bonus_percent"] = "Use a percentage above 0 and up to 100."
        return errors

    def clean(self):
        super().clean()
        errors = {}
        if self.effective_from and self.effective_from.day != 1:
            errors["effective_from"] = "Salary rules start on the 1st of a month."
        if self.monthly_divisor is not None and not (Decimal("1") <= self.monthly_divisor <= Decimal("31")):
            errors["monthly_divisor"] = "Use a number of days between 1 and 31."
        config = self.calculation_config or {}
        unknown = set(config) - set(self.CONFIG_DEFAULTS) - set(self.RETIRED_CONFIG)
        if unknown:
            errors["calculation_config"] = f"Unknown setting: {', '.join(sorted(unknown))}."
        if config.get("incomplete_day_treatment", "pay_full") not in dict(self.INCOMPLETE_CHOICES):
            errors["calculation_config"] = "Unknown treatment for an incomplete day."
        errors.update(self._bonus_errors(config))
        cap = self.maximum_period_deduction_percent
        if cap is not None and not (Decimal("0") < cap <= Decimal("100")):
            errors["maximum_period_deduction_percent"] = "Use a percentage above 0 and up to 100."
        for field in ("overtime_multiplier", "holiday_overtime_multiplier"):
            value = getattr(self, field)
            if value is not None and not (Decimal("1") <= value <= Decimal("10")):
                errors[field] = "Use a number from 1 to 10, e.g. 2 for double pay."
        if self.overtime_rounding_minutes not in self.OVERTIME_STEPS:
            errors["overtime_rounding_minutes"] = "Choose exact minutes, 15, 30 or 60."
        if self.minimum_overtime_minutes > 24 * 60:
            errors["minimum_overtime_minutes"] = "Use at most 1440 minutes (24 hours)."
        if errors:
            raise ValidationError(errors)


class SalaryCycle(TenantOwned, ActorTracked):
    """The day a salary month starts on, from a salary month on (2026-10-24).

    "October 2026" is the period that ends in October: with a start day of 26
    it is 26 Sep - 25 Oct; with 1 it is the calendar month. Each period starts
    the day after the previous one ended, so a change of start day makes one
    shorter changeover period and never a gap or an overlap
    (``payroll/periods.py``). No row: every month starts on the 1st.
    """

    start_day = models.PositiveSmallIntegerField(
        help_text="1 to 28. 1 = the calendar month; 26 = from the 26th to the 25th.")
    # The first salary month this start day applies to (stored as its 1st day).
    first_month = models.DateField()

    class Meta:
        db_table = "payroll_salary_cycle"
        ordering = ("first_month",)
        constraints = [
            models.UniqueConstraint(fields=["company", "first_month"],
                                    name="uniq_salary_cycle_per_month"),
            models.CheckConstraint(condition=models.Q(start_day__gte=1, start_day__lte=28),
                                   name="chk_salary_cycle_start_day"),
        ]

    def __str__(self):
        return f"Day {self.start_day} from {self.first_month:%B %Y}"


class PayGroup(TenantOwned, ActorTracked):
    """People paid every week instead of every month (2026-10-24).

    Everybody not in a pay group is "Monthly staff", paid by salary month as
    before. A weekly group is paid for each week (``week_start`` to the day
    before the next one), with its own draft, approval and finalising
    (docs/payroll-periods/00-PLAN.md item 4).
    """

    class Weekday(models.IntegerChoices):
        MONDAY = 0, "Monday"
        TUESDAY = 1, "Tuesday"
        WEDNESDAY = 2, "Wednesday"
        THURSDAY = 3, "Thursday"
        FRIDAY = 4, "Friday"
        SATURDAY = 5, "Saturday"
        SUNDAY = 6, "Sunday"

    name = models.CharField(max_length=120)
    week_start = models.PositiveSmallIntegerField(choices=Weekday.choices,
                                                  default=Weekday.SATURDAY)
    status = models.CharField(max_length=16, choices=ActiveStatus.choices,
                              default=ActiveStatus.ACTIVE)

    class Meta:
        db_table = "payroll_pay_group"
        ordering = ("name",)
        constraints = [
            models.UniqueConstraint(fields=["company", "name"], name="uniq_pay_group_name"),
        ]

    def __str__(self):
        return self.name


class PayGroupMember(TenantOwned, ActorTracked):
    """Who is paid weekly, from a date: a whole department, or one person.

    A person's own row wins over their department's; a person's row with no
    pay group keeps them monthly although their department is weekly. Ended
    by ``effective_to`` (the first day it no longer applies), never deleted.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        CANCELLED = "cancelled", "Cancelled"

    pay_group = models.ForeignKey(PayGroup, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="members")
    department = models.ForeignKey("organization.Department", null=True, blank=True,
                                   on_delete=models.PROTECT, related_name="+")
    employee = models.ForeignKey("employees.Employee", null=True, blank=True,
                                 on_delete=models.PROTECT, related_name="pay_group_rows")
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)

    class Meta:
        db_table = "payroll_pay_group_member"
        ordering = ("effective_from",)
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(department__isnull=False, employee__isnull=True,
                                    pay_group__isnull=False)
                           | models.Q(department__isnull=True, employee__isnull=False)),
                name="chk_pay_group_member_one_target"),
        ]

    def __str__(self):
        who = self.employee_id and f"employee {self.employee_id}" or f"department {self.department_id}"
        return f"{who} -> {self.pay_group or 'Monthly staff'} from {self.effective_from}"


class PayrollSettings(TenantOwned, ActorTracked):
    """One row of current salary settings per company (dictionary §54).

    Calculation rules live in PayrollPolicyVersion, so history never depends
    on this mutable row. ``default_salary_structure`` (§54) is added with the
    salary structure tables (plan step A11).
    """

    class PayFrequency(models.TextChoices):
        MONTHLY = "monthly", "Monthly"

    currency = models.CharField(max_length=3, default="BDT")
    pay_frequency = models.CharField(
        max_length=16, choices=PayFrequency.choices, default=PayFrequency.MONTHLY
    )
    period_start_day = models.PositiveSmallIntegerField(default=1)
    default_pay_day = models.PositiveSmallIntegerField(null=True, blank=True)
    default_policy_version = models.ForeignKey(
        PayrollPolicyVersion, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
    )
    monthly_divisor = models.DecimalField(max_digits=18, decimal_places=6, default=Decimal("30"))
    overtime_enabled = models.BooleanField(default=False)
    bonus_enabled = models.BooleanField(default=False)
    advances_enabled = models.BooleanField(default=False)
    loans_enabled = models.BooleanField(default=False)
    auto_include_approved_overtime = models.BooleanField(default=False)
    auto_include_approved_leave = models.BooleanField(default=True)
    require_payroll_approval = models.BooleanField(default=False)
    allow_negative_net_pay = models.BooleanField(default=False)
    default_payment_method = models.CharField(max_length=32, blank=True, null=True)
    settings_version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "payroll_settings"
        constraints = [
            models.UniqueConstraint(fields=["company"], name="uniq_payroll_settings_company"),
            models.CheckConstraint(
                condition=models.Q(default_pay_day__isnull=True)
                | models.Q(default_pay_day__gte=1, default_pay_day__lte=31),
                name="chk_payroll_settings_pay_day",
            ),
        ]

    def __str__(self):
        return f"Salary settings {self.company_id}"


class OvertimeDecision(TenantOwned):
    """Somebody's decision on one employee-day's overtime (plan step A9).

    Kept apart from ``AttendanceRecord`` because attendance recalculates itself
    and rewrites that row; a decision must survive it. The recalculation copies
    the approved minutes back onto the record (``approved_overtime_minutes``),
    which is what salary reads.

    Keyed by employee and date, not by the record, for the same reason.
    """

    class Status(models.TextChoices):
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT, related_name="overtime_decisions"
    )
    work_date = models.DateField()
    status = models.CharField(max_length=16, choices=Status.choices)
    # What attendance counted when the decision was made, so a later change to
    # the day (a scan arriving late) can be pointed out.
    calculated_minutes = models.PositiveIntegerField(default=0)
    approved_minutes = models.PositiveIntegerField(default=0)
    # The end the approver set for an overtime session nobody scanned out of.
    check_out_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=255, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
        related_name="overtime_decisions",
    )
    decided_at = models.DateTimeField()

    class Meta:
        db_table = "payroll_overtime_decision"
        ordering = ("work_date", "employee_id")
        constraints = [
            models.UniqueConstraint(
                fields=["company", "employee", "work_date"],
                name="uniq_overtime_decision_per_day",
            ),
            models.CheckConstraint(
                condition=~models.Q(status="rejected") | models.Q(approved_minutes=0),
                name="chk_overtime_rejected_pays_nothing",
            ),
        ]
        indexes = [models.Index(fields=["company", "work_date"])]

    def __str__(self):
        return f"{self.employee_id} {self.work_date} {self.status} {self.approved_minutes}"


class AttendancePenaltyRule(TenantOwned, ActorTracked):
    """When attendance costs salary, and how much (dictionary §36).

    Lives in the payroll app (tables keep their planned ``payroll_*`` names)
    because it is a salary setting and the attendance app is Nihal's
    workstream. Versioned like the salary rules: ``code`` names the rule across
    versions, a change is a new version from the 1st of a month, and a month
    uses the versions in force on its first day.
    """

    class Metric(models.TextChoices):
        LATE_MINUTES = "late_minutes", "Arriving late"
        EARLY_OUT_MINUTES = "early_out_minutes", "Leaving early"
        WORKED_SHORTFALL = "worked_shortfall", "Working less than the shift"
        OUTSIDE_MINUTES = "outside_minutes", "Time out of the office"
        ABSENCE = "absence", "An absent day"

    class Operator(models.TextChoices):
        GTE = "gte", "at least"
        GT = "gt", "more than"
        LTE = "lte", "at most"
        LT = "lt", "less than"
        EQUAL = "equal", "exactly"

    class OccurrenceMode(models.TextChoices):
        SINGLE_DAY = "single_day", "Every day it happens"
        WITHIN_PERIOD = "within_period", "Every so many days in a month"
        CONSECUTIVE_WORKDAYS = "consecutive_workdays", "So many working days in a row"
        ROLLING_WINDOW = "rolling_window", "So many days within a rolling window"

    class DeductionMethod(models.TextChoices):
        ACTUAL_MINUTES = "actual_minutes", "The minutes themselves"
        FIXED_MINUTES = "fixed_minutes", "A fixed number of minutes"
        DAY_FRACTION = "day_fraction", "Part of a day's pay"
        FULL_DAY = "full_day", "A full day's pay"
        FIXED_AMOUNT = "fixed_amount", "A fixed amount"

    class Stacking(models.TextChoices):
        HIGHEST_ONLY = "highest_only", "Only the largest in its group"
        ADDITIVE = "additive", "Adds up with other rules"
        CAPPED = "capped", "Adds up, capped per month"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        ACTIVE = "active", "Active"
        RETIRED = "retired", "Replaced"

    MINUTE_METRICS = (
        Metric.LATE_MINUTES, Metric.EARLY_OUT_MINUTES,
        Metric.WORKED_SHORTFALL, Metric.OUTSIDE_MINUTES,
    )
    # How a run of working days in a row treats days that are not working days.
    DEFAULT_SEQUENCE_POLICY = {
        "weekly_off": "skip", "holiday": "skip", "leave": "break", "absent": "break",
    }

    name = models.CharField(max_length=120)
    code = models.CharField(max_length=32)
    metric = models.CharField(max_length=24, choices=Metric.choices)
    operator = models.CharField(max_length=8, choices=Operator.choices, default=Operator.GTE)
    threshold_minutes = models.PositiveIntegerField(null=True, blank=True)
    required_occurrences = models.PositiveIntegerField(default=1)
    occurrence_mode = models.CharField(
        max_length=24, choices=OccurrenceMode.choices, default=OccurrenceMode.SINGLE_DAY
    )
    rolling_window_days = models.PositiveIntegerField(null=True, blank=True)
    sequence_break_policy = models.JSONField(default=dict, blank=True)
    deduction_method = models.CharField(max_length=16, choices=DeductionMethod.choices)
    deduction_value = models.DecimalField(
        max_digits=14, decimal_places=4, default=Decimal("0")
    )
    priority = models.IntegerField(default=0)
    exclusive_group = models.CharField(max_length=40, blank=True, null=True)
    stacking_policy = models.CharField(
        max_length=16, choices=Stacking.choices, default=Stacking.ADDITIVE
    )
    maximum_deduction = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "payroll_attendance_penalty_rule"
        ordering = ("name", "-version")
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code", "version"], name="uniq_penalty_rule_version"
            ),
            ExclusionConstraint(
                name="excl_penalty_rule_active_overlap",
                expressions=[
                    ("company", RangeOperators.EQUAL),
                    ("code", RangeOperators.EQUAL),
                    (_DATE_PERIOD, RangeOperators.OVERLAPS),
                ],
                condition=models.Q(status="active"),
            ),
            models.CheckConstraint(
                condition=models.Q(required_occurrences__gte=1),
                name="chk_penalty_rule_occurrences",
            ),
            models.CheckConstraint(
                condition=models.Q(deduction_value__gte=0),
                name="chk_penalty_rule_value_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(effective_to__isnull=True)
                | models.Q(effective_to__gt=models.F("effective_from")),
                name="chk_penalty_rule_period_order",
            ),
        ]

    def __str__(self):
        return f"{self.name} v{self.version}"

    def sequence_policy(self):
        return {**self.DEFAULT_SEQUENCE_POLICY, **(self.sequence_break_policy or {})}

    def clean(self):
        """Rule inputs must agree with the metric and the deduction method."""
        super().clean()
        errors = {}
        if self.effective_from and self.effective_from.day != 1:
            errors["effective_from"] = "Penalty rules start on the 1st of a month."
        if self.metric in self.MINUTE_METRICS:
            if self.threshold_minutes is None:
                errors["threshold_minutes"] = "Say how many minutes."
        else:
            # An absent day has no minutes to compare.
            self.threshold_minutes = None
        if self.occurrence_mode == self.OccurrenceMode.SINGLE_DAY:
            self.required_occurrences = 1
        elif self.required_occurrences < 2:
            errors["required_occurrences"] = "Use 2 or more days, or choose “Every day it happens”."
        if self.occurrence_mode == self.OccurrenceMode.ROLLING_WINDOW and not self.rolling_window_days:
            errors["rolling_window_days"] = "Say how many days the window covers."
        value = self.deduction_value or Decimal("0")
        if self.deduction_method == self.DeductionMethod.FIXED_MINUTES and value <= 0:
            errors["deduction_value"] = "Say how many minutes to deduct."
        elif self.deduction_method == self.DeductionMethod.DAY_FRACTION and not (
            Decimal("0") < value <= Decimal("31")
        ):
            errors["deduction_value"] = "Use a number of days above 0, e.g. 0.5 for half a day."
        elif self.deduction_method == self.DeductionMethod.FIXED_AMOUNT and value <= 0:
            errors["deduction_value"] = "Say the amount to deduct."
        if self.maximum_deduction is not None and self.maximum_deduction <= 0:
            errors["maximum_deduction"] = "Leave empty for no limit, or use an amount above 0."
        # The stacking policy follows from the inputs rather than being set twice.
        if self.exclusive_group:
            self.stacking_policy = self.Stacking.HIGHEST_ONLY
        elif self.maximum_deduction:
            self.stacking_policy = self.Stacking.CAPPED
        else:
            self.stacking_policy = self.Stacking.ADDITIVE
        if errors:
            raise ValidationError(errors)


class PenaltyAssessment(TenantOwned):
    """One penalty an employee actually incurred in a month (dictionary §37).

    Drafted by salary generation as ``proposed``; regenerating a draft
    replaces the proposed ones but keeps a ``waived`` one, matched by its
    stable ``occurrence_identity``, so a waiver survives regeneration.
    """

    class Status(models.TextChoices):
        PROPOSED = "proposed", "Proposed"
        APPROVED = "approved", "Approved"
        WAIVED = "waived", "Waived"
        POSTED = "posted", "Posted"
        REVERSED = "reversed", "Reversed"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT, related_name="penalty_assessments"
    )
    penalty_rule = models.ForeignKey(
        AttendancePenaltyRule, on_delete=models.PROTECT, related_name="assessments"
    )
    payroll_period = models.ForeignKey(
        "payroll.PayrollPeriod", null=True, blank=True, on_delete=models.PROTECT,
        related_name="penalty_assessments",
    )
    period_start = models.DateField()
    period_end = models.DateField()
    occurrence_identity = models.CharField(max_length=160)
    occurrence_count = models.PositiveIntegerField(default=1)
    deduction_minutes = models.PositiveIntegerField(default=0)
    deduction_day_fraction = models.DecimalField(max_digits=8, decimal_places=4, default=Decimal("0"))
    deduction_amount = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    currency = models.CharField(max_length=3, default="BDT")
    calculation_details = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PROPOSED)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="decided_penalty_assessments",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    reversal_of = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversals"
    )
    calculated_at = models.DateTimeField()

    class Meta:
        db_table = "payroll_penalty_assessment"
        ordering = ("period_start", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=["company", "occurrence_identity"],
                condition=~models.Q(status="reversed"),
                name="uniq_penalty_occurrence",
            ),
        ]

    def __str__(self):
        return f"{self.penalty_rule_id} {self.employee_id} {self.deduction_amount}"


class PenaltyAssessmentAttendance(TenantOwned):
    """The attendance days behind one penalty (dictionary §38)."""

    penalty_assessment = models.ForeignKey(
        PenaltyAssessment, on_delete=models.PROTECT, related_name="days"
    )
    # CASCADE, not the dictionary's PROTECT. Attendance recalculates itself and
    # drops a day that no longer applies (e.g. a placement ended); a PROTECT
    # link from a draft penalty would make that recalculation fail. The
    # penalty is proposed and rebuilt at the next salary generation anyway; a
    # finalised month's attendance never recalculates, so its evidence stays.
    attendance_record = models.ForeignKey(
        "attendance.AttendanceRecord", on_delete=models.CASCADE,
        related_name="penalty_links",
    )
    sequence_number = models.PositiveIntegerField(default=1)
    qualifying_value = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    reason_snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "payroll_penalty_assessment_attendance"
        ordering = ("sequence_number",)
        constraints = [
            models.UniqueConstraint(
                fields=["penalty_assessment", "attendance_record"],
                name="uniq_penalty_assessment_day",
            ),
        ]


class PayrollPeriod(TenantOwned, ActorTracked):
    name = models.CharField(max_length=64)
    start_date = models.DateField()
    end_date = models.DateField()

    class Meta:
        db_table = "payroll_period"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "start_date", "end_date"],
                name="uniq_payroll_period_per_company",
            ),
        ]

    def __str__(self):
        return self.name


class PayrollRun(TenantOwned, ActorTracked):
    # Draft -> Waiting for approval -> Finalised. Whoever submits cannot also
    # approve, unless the company has a single owner/admin (payroll/services.py
    # approval_blocker); send back returns it to Draft with a reason.
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Waiting for approval"
        POSTED = "posted", "Finalised"

    payroll_period = models.ForeignKey(
        PayrollPeriod, on_delete=models.PROTECT, related_name="runs"
    )
    # A weekly pay group's run for one week (2026-10-24); empty: the salary
    # month of the Monthly staff, as every run before pay groups.
    pay_group = models.ForeignKey(
        PayGroup, null=True, blank=True, on_delete=models.PROTECT, related_name="runs"
    )
    # The rules this run was calculated with. Null means the standard rules,
    # used before a company saved its own salary settings; the values used
    # are also copied into totals_snapshot["rules"].
    policy_version = models.ForeignKey(
        PayrollPolicyVersion, null=True, blank=True, on_delete=models.PROTECT,
        related_name="runs",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="generated_payroll_runs",
    )
    calculation_finished_at = models.DateTimeField(null=True, blank=True)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="posted_payroll_runs",
    )
    posted_at = models.DateTimeField(null=True, blank=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="submitted_payroll_runs",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    # The last send-back, shown on the Salary page until it is submitted again
    # (every send-back is also in the audit trail).
    returned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="returned_payroll_runs",
    )
    returned_at = models.DateTimeField(null=True, blank=True)
    return_reason = models.TextField(blank=True)
    totals_snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "payroll_run"
        constraints = [
            # One finalised run per period: a second one needs the correction
            # path, which is not built yet.
            models.UniqueConstraint(
                fields=["company", "payroll_period"],
                condition=models.Q(status="posted"),
                name="uniq_posted_run_per_period",
            ),
        ]

    def __str__(self):
        return f"Payroll {self.payroll_period}"


class PayrollRecord(TenantOwned):
    payroll_run = models.ForeignKey(
        PayrollRun, on_delete=models.PROTECT, related_name="records"
    )
    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT, related_name="payroll_records"
    )
    employee_assignment_at_period_end = models.ForeignKey(
        "employees.EmployeeAssignment", null=True, blank=True, on_delete=models.PROTECT,
        related_name="payroll_records",
    )
    currency = models.CharField(max_length=3, default="BDT")
    gross_earnings = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    total_deductions = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    net_pay = models.DecimalField(max_digits=14, decimal_places=2, default=ZERO)
    calculation_snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "payroll_record"
        constraints = [
            models.UniqueConstraint(
                fields=["payroll_run", "employee"], name="uniq_payroll_record_per_run"
            ),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.net_pay}"


class PayrollAdjustment(TenantOwned, ActorTracked):
    """A one-time bonus or deduction on one employee's month (A11 part 2, dictionary §77).

    Kept simple: amount and reason, added on a draft salary. Generation turns
    each active one into a manual payslip line, so it survives regenerating.
    Removing it marks it removed; nothing is deleted.

    It is also how a **finalised** month is put right: a correction is one of
    these, raised from the finalised payslip and paid in the first month still
    open, with ``source_payroll_period`` saying which month it is for. The
    finalised month itself never changes, so what was paid stays what was paid.
    """

    class AdjustmentType(models.TextChoices):
        EARNING = "earning", "Bonus"
        DEDUCTION = "deduction", "Deduction"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        CANCELLED = "cancelled", "Removed"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT, related_name="payroll_adjustments"
    )
    target_payroll_period = models.ForeignKey(
        PayrollPeriod, on_delete=models.PROTECT, related_name="adjustments"
    )
    # Set when this is putting right a month already finalised (A11): the
    # money is paid in ``target_payroll_period``, and this says what it is for.
    source_payroll_period = models.ForeignKey(
        PayrollPeriod, null=True, blank=True, on_delete=models.PROTECT,
        related_name="corrections",
    )
    adjustment_type = models.CharField(max_length=16, choices=AdjustmentType.choices)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    reason = models.CharField(max_length=255)
    # The payslip line's code when it is not an ordinary bonus or deduction:
    # "LFA" for an approved Leave Fare Assistance claim (2026-09-28).
    code = models.CharField(max_length=32, blank=True, default="")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)

    class Meta:
        db_table = "payroll_adjustment"
        ordering = ("pk",)
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0), name="payroll_adjustment_amount_positive"
            ),
        ]

    def __str__(self):
        return f"{self.get_adjustment_type_display()} {self.amount}"


class PayrollLine(TenantOwned):
    class LineType(models.TextChoices):
        EARNING = "earning", "Earning"
        DEDUCTION = "deduction", "Deduction"

    payroll_record = models.ForeignKey(
        PayrollRecord, on_delete=models.PROTECT, related_name="lines"
    )
    line_type = models.CharField(max_length=16, choices=LineType.choices)
    # What caused the line (dictionary §65). Only "penalty" carries a typed
    # source so far; the other sources arrive with their features.
    source_type = models.CharField(max_length=24, blank=True, default="")
    penalty_assessment = models.ForeignKey(
        PenaltyAssessment, null=True, blank=True, on_delete=models.PROTECT,
        related_name="payroll_lines",
    )
    payroll_adjustment = models.ForeignKey(
        PayrollAdjustment, null=True, blank=True, on_delete=models.PROTECT,
        related_name="payroll_lines",
    )
    code = models.CharField(max_length=32)
    description = models.CharField(max_length=255)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=ZERO)
    rate = models.DecimalField(max_digits=14, decimal_places=4, default=ZERO)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    is_manual = models.BooleanField(default=False)
    sequence = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "payroll_line"
        ordering = ("sequence", "pk")

    def __str__(self):
        return f"{self.code} {self.amount}"


class SalaryComponent(TenantOwned, ActorTracked):
    """One kind of recurring allowance or deduction the company pays or takes.

    The catalogue only: House rent, Transport, Provident fund. What an
    employee actually gets is an ``EmployeeSalaryComponent`` - a component on
    its own pays nobody. Basic salary is not a component; it stays on
    ``EmployeeCompensation`` so it is not kept in two places.
    """

    class Kind(models.TextChoices):
        EARNING = "earning", "Allowance"
        DEDUCTION = "deduction", "Deduction"

    class Method(models.TextChoices):
        FIXED = "fixed", "Fixed amount"
        PERCENT_OF_BASIC = "percent_of_basic", "Percentage of basic"

    code = models.CharField(max_length=32)
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.EARNING)
    method = models.CharField(max_length=24, choices=Method.choices, default=Method.FIXED)
    # What an employee is given by default; either may be changed per person.
    default_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    default_percent = models.DecimalField(max_digits=7, decimal_places=3, null=True, blank=True)
    description = models.TextField(blank=True)
    status = models.CharField(
        max_length=16, choices=ActiveStatus.choices, default=ActiveStatus.ACTIVE
    )

    class Meta:
        db_table = "payroll_salary_component"
        constraints = [
            models.UniqueConstraint(
                fields=["company", "code"], name="uniq_salary_component_code_per_company"
            ),
            models.UniqueConstraint(
                fields=["company", "name"], name="uniq_salary_component_name_per_company"
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(method="fixed", default_percent__isnull=True)
                    | models.Q(method="percent_of_basic", default_amount__isnull=True)
                ),
                name="salary_component_amount_matches_method",
            ),
        ]
        ordering = ("kind", "name")

    def __str__(self):
        return f"{self.code} {self.name}"


class EmployeeSalaryComponent(TenantOwned, ActorTracked):
    """One employee's allowance or deduction, from a date until it is ended.

    Dated rather than edited in place: a payslip already finalised keeps the
    amount it was paid with, and a raise is a new row, exactly as
    ``EmployeeCompensation`` works for basic pay.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        CANCELLED = "cancelled", "Cancelled"

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.PROTECT, related_name="salary_components"
    )
    component = models.ForeignKey(
        SalaryComponent, on_delete=models.PROTECT, related_name="employees"
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    percent = models.DecimalField(max_digits=7, decimal_places=3, null=True, blank=True)
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    reason = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.ACTIVE
    )

    class Meta:
        db_table = "payroll_employee_salary_component"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(effective_to__isnull=True)
                | models.Q(effective_to__gte=models.F("effective_from")),
                name="employee_component_end_after_start",
            ),
            models.UniqueConstraint(
                fields=["employee", "component", "effective_from"],
                condition=~models.Q(status="cancelled"),
                name="uniq_employee_component_start",
            ),
        ]
        indexes = [models.Index(fields=["company", "employee", "effective_from"])]
        ordering = ("component__name", "-effective_from")

    def __str__(self):
        return f"{self.employee_id} {self.component_id}"

    def in_force_on(self, day):
        return (
            self.status == self.Status.ACTIVE
            and self.effective_from <= day
            and (self.effective_to is None or day <= self.effective_to)
        )



# --------------------------------------------------------------------------
# Leave Fare Assistance (2026-09-28): the company sets its own rules; an
# employee claims it (or HR for them); an approver decides it; it is paid on a
# payslip or separately. docs/PHASE_STATUS.md "LFA".
# --------------------------------------------------------------------------


class LfaSettings(TenantOwned, ActorTracked):
    """One company's LFA rules. A claim keeps a copy of the rules it was made
    under (``LfaClaim.settings_snapshot``), so changing them later never
    changes a claim already made."""

    class AmountMethod(models.TextChoices):
        FIXED = "fixed", "A fixed amount"
        BASIC_MONTHS = "basic_months", "Months of basic salary"
        GROSS_MONTHS = "gross_months", "Months of gross salary (basic + allowances)"
        # "Decided by the approver" was removed (Nihal, 2026-09-28): the same as
        # a fixed amount. The approver still enters it for someone whose salary
        # cannot give it (paid by the day or hour, or no salary set).

    class Cycle(models.TextChoices):
        CALENDAR_YEAR = "calendar_year", "Once a calendar year (January to December)"
        SERVICE_YEAR = "service_year", "Once a service year (from their joining date)"

    class Payment(models.TextChoices):
        WITH_SALARY = "with_salary", "On the monthly payslip"
        SEPARATELY = "separately", "Paid separately"

    enabled = models.BooleanField(default=False)
    name = models.CharField(max_length=100, default="Leave Fare Assistance")
    description = models.TextField(blank=True)
    amount_method = models.CharField(max_length=16, choices=AmountMethod.choices,
                                     default=AmountMethod.BASIC_MONTHS)
    fixed_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    # How many months of basic (or gross) salary: 1, 1.5, 2 (Nihal, 2026-09-28).
    months = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    max_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    min_service_months = models.PositiveSmallIntegerField(default=12)
    probation_eligible = models.BooleanField(default=False)
    cycle = models.CharField(max_length=16, choices=Cycle.choices, default=Cycle.CALENDAR_YEAR)
    claims_per_cycle = models.PositiveSmallIntegerField(default=1)
    requires_leave = models.BooleanField(default=False)
    leave_types = models.ManyToManyField("leaves.LeaveType", blank=True, related_name="+")
    min_leave_days = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    requires_document = models.BooleanField(default=False)
    prorate_first_cycle = models.BooleanField(default=False)
    payment = models.CharField(max_length=16, choices=Payment.choices,
                               default=Payment.WITH_SALARY)

    class Meta:
        db_table = "payroll_lfa_settings"
        constraints = [
            models.UniqueConstraint(fields=["company"], name="uniq_lfa_settings_per_company"),
        ]

    def __str__(self):
        return f"{self.name} ({'on' if self.enabled else 'off'})"


class LfaClaim(TenantOwned, ActorTracked):
    """One employee's claim for LFA in one cycle."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for approval"
        APPROVED = "approved", "Approved"
        PAID = "paid", "Paid"
        REJECTED = "rejected", "Rejected"
        WITHDRAWN = "withdrawn", "Withdrawn"
        CANCELLED = "cancelled", "Cancelled"

    employee = models.ForeignKey("employees.Employee", on_delete=models.PROTECT,
                                 related_name="lfa_claims")
    cycle_start = models.DateField()
    cycle_end = models.DateField()
    leave_request = models.ForeignKey("leaves.LeaveRequest", null=True, blank=True,
                                      on_delete=models.PROTECT, related_name="lfa_claims")
    note = models.TextField(blank=True)
    document = models.FileField(upload_to="lfa_documents/", null=True, blank=True)
    document_name = models.CharField(max_length=255, blank=True)
    calculated_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True,
                                            blank=True)
    approved_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True,
                                          blank=True)
    currency = models.CharField(max_length=3, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    payment = models.CharField(max_length=16, choices=LfaSettings.Payment.choices)
    payroll_adjustment = models.OneToOneField(PayrollAdjustment, null=True, blank=True,
                                              on_delete=models.PROTECT,
                                              related_name="lfa_claim")
    paid_on = models.DateField(null=True, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name="+")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=255, blank=True)
    settings_snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "payroll_lfa_claim"
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["company", "employee", "cycle_start"])]

    def __str__(self):
        return f"LFA {self.employee_id} {self.cycle_start:%Y-%m-%d} {self.status}"


class DaysOverride(TenantOwned, ActorTracked):
    """Present days (or, for hourly pay, hours) set by hand for one person's
    salary month or week (2026-10-31, payroll/overrides.py).

    The attendance days are never rewritten: the salary applies this on top of
    them, so "Back to scans" is exact. Every change is a new row; the one in
    force is ``active``, the earlier ones ``replaced``, and going back to the
    scans makes it ``reverted`` - the history stays.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "In force"
        REPLACED = "replaced", "Changed again"
        REVERTED = "reverted", "Back to scans"

    employee = models.ForeignKey("employees.Employee", on_delete=models.PROTECT,
                                 related_name="days_overrides")
    # The period: a salary month of the Monthly staff (no pay group) or a
    # weekly pay group's week.
    pay_group = models.ForeignKey(PayGroup, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="+")
    start_date = models.DateField()
    end_date = models.DateField()
    present_days = models.PositiveSmallIntegerField(null=True, blank=True)
    hours = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    # What the scans said when it was set, for the history ("scans 15 -> 19").
    scan_present_days = models.PositiveSmallIntegerField(null=True, blank=True)
    scan_hours = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True)
    reason = models.CharField(max_length=255)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    ended_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="+")
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "payroll_days_override"
        ordering = ("-created_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=["company", "employee", "start_date", "end_date"],
                condition=models.Q(status="active"), name="uniq_active_days_override"),
            models.CheckConstraint(
                condition=models.Q(present_days__isnull=False) | models.Q(hours__isnull=False),
                name="chk_days_override_has_value"),
        ]
        indexes = [models.Index(fields=["company", "start_date", "end_date"])]

    def __str__(self):
        value = self.present_days if self.present_days is not None else f"{self.hours} h"
        return f"{self.employee_id} {self.start_date:%Y-%m-%d}..{self.end_date:%Y-%m-%d}: {value}"


class OvertimeOverride(TenantOwned, ActorTracked):
    """Payable overtime totals for one employee's salary cycle, with history.

    Independent of generated payslips (which are replaced on regeneration)
    and of daily attendance evidence. Regular and day-off hours retain their
    own pay multipliers.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "In force"
        REPLACED = "replaced", "Changed again"
        REVERTED = "reverted", "Back to attendance"

    employee = models.ForeignKey("employees.Employee", on_delete=models.PROTECT, related_name="overtime_overrides")
    payroll_period = models.ForeignKey(PayrollPeriod, on_delete=models.PROTECT, related_name="overtime_overrides")
    pay_group = models.ForeignKey(PayGroup, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    hours = models.DecimalField(max_digits=7, decimal_places=2)
    day_off_hours = models.DecimalField(max_digits=7, decimal_places=2, default=Decimal("0"))
    reason = models.CharField(max_length=255)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    ended_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "payroll_overtime_override"
        ordering = ("-created_at", "-pk")
        constraints = [
            models.UniqueConstraint(fields=["company", "employee", "payroll_period"],
                                    condition=models.Q(status="active", pay_group__isnull=True),
                                    name="uniq_monthly_ot_override"),
            models.UniqueConstraint(fields=["company", "employee", "payroll_period", "pay_group"],
                                    condition=models.Q(status="active", pay_group__isnull=False),
                                    name="uniq_weekly_ot_override"),
            models.CheckConstraint(condition=models.Q(hours__gte=0, day_off_hours__gte=0),
                                   name="ot_override_nonnegative"),
        ]


class GenerateJob(TenantOwned):
    """Generate salary, done in the background (2026-11-01): a month for 2,000
    people takes minutes, past the server's time limit, with nothing on screen.

    The button only writes this row; ``payroll.generate_jobs`` runs
    ``generate_payroll`` in a thread and writes here how far it is (attendance,
    then payslips), which the Salary page shows. A job stopped by a restart is
    started again: generating replaces the draft, so running it twice is safe."""

    class Status(models.TextChoices):
        RUNNING = "running", "Generating"
        DONE = "done", "Generated"
        FAILED = "failed", "Stopped"

    class Stage(models.TextChoices):
        ATTENDANCE = "attendance", "Bringing attendance up to date"
        SALARY = "salary", "Calculating payslips"

    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name="+")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    # A weekly pay group's week (its first day), or neither for the month.
    pay_group = models.ForeignKey(PayGroup, null=True, blank=True, on_delete=models.CASCADE,
                                  related_name="+")
    week = models.DateField(null=True, blank=True)
    branch_ids = models.JSONField(null=True, blank=True)   # a branch's own salary
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RUNNING)
    stage = models.CharField(max_length=16, choices=Stage.choices, default=Stage.ATTENDANCE)
    done_count = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)
    message = models.TextField(blank=True)      # what it did, or why it stopped
    announced = models.BooleanField(default=False)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "payroll_generate_job"
        indexes = [models.Index(fields=["company", "status"])]

    def __str__(self):
        return f"generate {self.year}-{self.month:02d}: {self.stage} {self.done_count}/{self.total}"


class AttendanceBonusRate(TenantOwned, ActorTracked):
    """A department's, or one employee's, own attendance bonus (2026-11-04).

    A percent of the period's basic pay or a flat amount for each bonus (a
    month's, or a week's). One employee's row wins over their department's,
    which wins over the company's percent (Salary settings); on one row the
    percent wins over the amount. It only changes how much: who gets a bonus
    at all is the company's rule. The current value applies to every month
    generated - a finalised month is never generated again.
    """

    department = models.ForeignKey("organization.Department", null=True, blank=True,
                                   on_delete=models.CASCADE, related_name="+")
    employee = models.ForeignKey("employees.Employee", null=True, blank=True,
                                 on_delete=models.CASCADE, related_name="+")
    percent = models.DecimalField("Bonus %", max_digits=6, decimal_places=2, null=True, blank=True)
    amount = models.DecimalField("Flat amount", max_digits=14, decimal_places=2, null=True, blank=True)

    class Meta:
        db_table = "payroll_attendance_bonus_rate"
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(department__isnull=False, employee__isnull=True)
                           | models.Q(department__isnull=True, employee__isnull=False)),
                name="chk_attendance_bonus_one_target"),
            models.CheckConstraint(
                condition=models.Q(percent__isnull=False) | models.Q(amount__isnull=False),
                name="chk_attendance_bonus_has_value"),
            models.UniqueConstraint(fields=["company", "department"], condition=models.Q(department__isnull=False),
                                    name="uniq_attendance_bonus_department"),
            models.UniqueConstraint(fields=["company", "employee"], condition=models.Q(employee__isnull=False),
                                    name="uniq_attendance_bonus_employee"),
        ]

    def __str__(self):
        who = f"employee {self.employee_id}" if self.employee_id else f"department {self.department_id}"
        return f"{who}: {self.percent}% / {self.amount}"

    def clean(self):
        super().clean()
        errors = {}
        if self.percent is not None and not (Decimal("0") < self.percent <= Decimal("100")):
            errors["percent"] = "Use a percentage above 0 and up to 100."
        if self.amount is not None and self.amount <= 0:
            errors["amount"] = "Use an amount above 0."
        if errors:
            raise ValidationError(errors)


class SalarySheetPad(TenantOwned, ActorTracked):
    """How the company's printed salary sheet looks (2026-12-01): its "pad".

    The client's own sheet: a logo and one line naming the company at the
    top, the sheet's title ("Weekly Wage"), its period, a code and the
    department; signature lines at the foot. Everything is optional - a
    company with no row prints its profile's name, address and logo and the
    default titles (``payroll.salary_sheet.pad_for``).
    """

    show_logo = models.BooleanField("Show a logo", default=True)
    # The sheet's own logo; empty = the company profile's logo.
    logo = models.FileField(upload_to="salary_sheet_logos/", null=True, blank=True)
    # The line naming the company; empty = the profile's name and address.
    heading = models.CharField("Company line", max_length=255, blank=True)
    sub_heading = models.CharField("Second line", max_length=255, blank=True)
    weekly_title = models.CharField("Weekly sheet title", max_length=80, default="Weekly Wage")
    monthly_title = models.CharField("Monthly sheet title", max_length=80, default="Monthly Salary")
    weekly_code_label = models.CharField(max_length=40, default="Wage Code")
    monthly_code_label = models.CharField(max_length=40, default="Salary Code")
    # Empty = no code on the sheet.
    weekly_code_prefix = models.CharField(max_length=10, blank=True, default="WW")
    monthly_code_prefix = models.CharField(max_length=10, blank=True, default="MS")
    # The table's columns (payroll.salary_sheet.COLUMNS keys); empty = the usual ones (2026-12-30).
    columns = models.JSONField(default=list, blank=True)
    # One label per line; empty = no signature lines.
    signatures = models.TextField(blank=True, default="Prepared By\nChecked By\nApproved By")

    class Meta:
        db_table = "payroll_salary_sheet_pad"
        constraints = [
            models.UniqueConstraint(fields=["company"], name="uniq_salary_sheet_pad_company"),
        ]

    def __str__(self):
        return f"Salary sheet pad {self.company_id}"

    @property
    def signature_labels(self):
        return [line.strip() for line in (self.signatures or "").splitlines() if line.strip()]


class SalarySheetNumber(TenantOwned):
    """The code printed on one department's salary sheet for one period
    (2026-12-01), e.g. ``WW-2611-000021``: given the first time that sheet is
    downloaded and kept, so a reprint carries the same code. The number runs
    on across the company."""

    payroll_period = models.ForeignKey(PayrollPeriod, on_delete=models.CASCADE, related_name="+")
    pay_group = models.ForeignKey(PayGroup, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    # None: the people placed in no department.
    department = models.ForeignKey("organization.Department", null=True, blank=True,
                                   on_delete=models.CASCADE, related_name="+")
    number = models.PositiveIntegerField()
    code = models.CharField(max_length=40)

    class Meta:
        db_table = "payroll_salary_sheet_number"
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], name="uniq_salary_sheet_number"),
        ]

    def __str__(self):
        return self.code
