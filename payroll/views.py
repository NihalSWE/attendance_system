"""Company salary pages: generate a month's salary, read payslips, and the
company's salary settings."""

import datetime
from decimal import Decimal
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, DecimalField, Exists, IntegerField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.fields.json import KT
from django.db.models.functions import Cast, Coalesce
from django.http import JsonResponse
from django.shortcuts import redirect
from base_template.tables import code_sort_key, paginate, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from access_control.branch_access import ALL_BRANCHES, branches_for_any
from access_control.page_access import may_open
from attendance.models import AttendanceRecord
from attendance.services import month_bounds
from attendance.views import MONTHS, month_context, read_month
from common.exceptions import NotInThisCompany
from common.forms import StyledFormMixin, apply_service_errors
from common.tenant import use_company
from employees.models import Employee, EmployeeInactivePeriod
from organization.services import (
    STRUCTURE_ROLES,
    require_structure_manager,
)
from common import exports
from common import weeks as week_filter
from common.choices import ActiveStatus
from organization.employee_detail_services import company_today
from organization.models import Branch, Department
from organization.views import _company_or_redirect
from payroll import counted, generate_jobs, overtime, overtime_overrides, paygroups, penalties, periods, policy
from payroll.forms import (
    _ordinal,
    BonusRulesForm,
    GeneralSettingsForm,
    SalaryMonthForm,
    OvertimeDecisionForm,
    OvertimeRulesForm,
    PayRulesForm,
    PenaltyRuleForm,
    SalaryRulesForm,
    StopPenaltyRuleForm,
)
from payroll.models import (
    AttendancePenaltyRule,
    GenerateJob,
    OvertimeDecision,
    PayGroup,
    PayrollAdjustment,
    PayrollLine,
    PayrollPeriod,
    PayrollPolicyVersion,
    PayrollRecord,
    PayrollRun,
    PenaltyAssessment,
)
from payroll.rounding import basis, shown
from payroll.services import (
    add_adjustment,
    approval_blocker,
    attendance_changed_since,
    approve_payroll,
    record_branch_id,
    remove_adjustment,
    reopen_payroll,
    return_payroll,
    submit_payroll,
    salary_branches,
    salary_month_branches,
    summarise,
    waive_penalty,
)


@login_required
@require_http_methods(["GET"])
def payroll_home(request):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    membership, view_branches, prepare_branches, company_wide = _salary_scope(request.user, company_id)
    year, month = read_month(request.GET)
    pay = _pay_choice(company_id, request.GET, year, month)
    group = pay["pay_group"]
    show_inactive = request.GET.get("employees") == "inactive"
    if group is None:
        first, last = periods.bounds(company_id, year, month)
    else:
        first, last = pay["week_first"], pay["week_last"]

    with use_company(company_id):
        period = PayrollPeriod.objects.filter(start_date=first, end_date=last).first()
        run = (
            PayrollRun.objects.filter(payroll_period=period, pay_group=group).order_by("-pk").first()
            if period else None
        )
        shown = run.records.all() if run else PayrollRecord.objects.none()
        if view_branches is not ALL_BRANCHES:
            # A12 part 6: the payslips of people placed in their branches.
            shown = shown.filter(employee_assignment_at_period_end__branch_id__in=view_branches)
        # Branch and department (2026-10-31): the payslips of the people placed
        # there at the end of the period.
        branch_list = Branch.objects.filter(status=ActiveStatus.ACTIVE).order_by("name")
        if view_branches is not ALL_BRANCHES:
            branch_list = branch_list.filter(pk__in=view_branches)
        branch_list = list(branch_list)
        departments = list(Department.objects.filter(branch__in=branch_list, status=ActiveStatus.ACTIVE)
                           .select_related("branch").order_by("name"))
        # Several of each may be chosen (2026-10-31).
        branch = [int(v) for v in request.GET.getlist("branch") if v.isdigit()]
        department = [int(v) for v in request.GET.getlist("department") if v.isdigit()]
        if branch:
            shown = shown.filter(employee_assignment_at_period_end__branch_id__in=branch)
        if department:
            shown = shown.filter(employee_assignment_at_period_end__department_id__in=department)
        view = "departments" if request.GET.get("view") == "departments" else "people"
        if request.GET.get("format") in (exports.XLSX, exports.PDF) and run:
            return _salary_download(request, membership, run, pay, _by_department(shown), shown.count(), year, month)
        # The roster switch is for browsing; checks on the run still use the
        # authorized employees in the selected branches and departments.
        shown_ids = list(shown.values_list("employee_id", flat=True))
        today = company_today(membership.company)
        inactive_now = EmployeeInactivePeriod.objects.filter(
            employee_id=OuterRef("employee_id"),
            status=EmployeeInactivePeriod.Status.ACTIVE,
            start_date__lte=today,
        ).filter(Q(end_date__isnull=True) | Q(end_date__gte=today))
        working = Q(employee__employment_status=Employee.EmploymentStatus.ACTIVE) & ~Exists(inactive_now)
        shown = shown.exclude(working) if show_inactive else shown.filter(working)
        totals = shown.aggregate(employees=Count("pk"), gross=Sum("gross_earnings"),
                                 deductions=Sum("total_deductions"), net=Sum("net_pay"))
        by_department = _by_department(shown) if run else []
        # Overtime over the payslips shown (2026-11-09).
        totals["ot_hours"] = sum((group["ot_hours"] for group in by_department), Decimal("0"))
        totals["ot_pay"] = sum((group["ot_pay"] for group in by_department), Decimal("0"))
        currency = shown.values_list("currency", flat=True).first() or ""
        records = paginate(request,
            _with_overtime(shown).select_related("employee", "employee_assignment_at_period_end__department")
            .annotate(table_rate=Cast(KT("calculation_snapshot__base_rate"), DecimalField(max_digits=18, decimal_places=2)),
                      # The Employee ID sorts as a number: 9, 10, 100 (2026-11-04).
                      table_code_sort=code_sort_key("employee_assignment_at_period_end__employee_code"),
                **{f"table_{key}": Coalesce(Cast(KT(f"calculation_snapshot__counts__{key}"), IntegerField()), 0)
                   for key in ("absent", "unpaid_leave")},
                # Half days (before 2026-12-28) are people who came in.
                table_present=Coalesce(Cast(KT("calculation_snapshot__counts__present"), IntegerField()), 0)
                + Coalesce(Cast(KT("calculation_snapshot__counts__half_day"), IntegerField()), 0))
            .order_by("employee__first_name", "employee__last_name"),
            search=("employee__first_name", "employee__last_name", "calculation_snapshot__pay_basis",
                    "employee_assignment_at_period_end__employee_code",
                    "employee_assignment_at_period_end__department__name"),
            order=("table_code_sort", ("employee__first_name", "employee__last_name"),
                   "calculation_snapshot__pay_basis", "table_rate",
                   "table_present", "table_absent",
                   "table_unpaid_leave", "table_ot_hours", "table_ot_pay",
                   "gross_earnings", "total_deductions", "net_pay", None))

    for record in list(records) + [record for department_group in by_department for record in department_group["records"]]:
        record.can_set_overtime = (
            run.status == PayrollRun.Status.DRAFT and (
                prepare_branches is ALL_BRANCHES or record_branch_id(record) in prepare_branches))
    cycle_rules = policy.rules_for(company_id, first)
    overtime_changed = (
        overtime_overrides.changed_since(company_id, run)
        + overtime_overrides.rules_changed_since(company_id, run)
        if run and run.status != PayrollRun.Status.POSTED else 0
    )
    if company_wide:
        decides_overtime = membership.role in overtime.OVERTIME_ROLES
        overtime_branches = ALL_BRANCHES
    else:
        overtime_branches = branches_for_any(
            request.user, company_id, "overtime.view", "overtime.decide")
        decides_overtime = bool(overtime_branches)
    # Generating in the background (2026-11-01): its progress instead of the
    # payslips while it runs; when it has finished, what it did.
    job = generate_jobs.latest(company_id, year, month, group, pay["week_first"] if group else None)
    if job is not None:
        generate_jobs.resume_if_stalled(job)
        if not request.GET.get("draw"):
            _announce(request, job)
    filters = urlencode([(key, value) for key, value in (
        ("month", month), ("year", year), ("group", group.pk if group else ""),
        ("week", pay["week_first"].isoformat() if pay["week_first"] else ""))
        if value] + [("branch", v) for v in branch] + [("department", v) for v in department])
    return render(request, "payroll/payroll_home.html", {
        **month_context(year, month),
        **pay,
        "period_first": first,
        "period_last": last,
        "period_days": (last - first).days + 1,
        "period_changeover": group is None and periods.is_changeover(company_id, year, month),
        "period_preview": first <= timezone.localdate() < last and run is not None
                          and run.status != PayrollRun.Status.POSTED,
        "run": run,
        "cycle_overtime_rules": overtime_summary(cycle_rules),
        "cycle_rules_from": cycle_rules.version.effective_from if cycle_rules.version else None,
        "cycle_overtime_changed": overtime_changed,
        "generate_job": generate_jobs.describe(job) if job is not None and job.status == GenerateJob.Status.RUNNING else None,
        "records": records,
        "totals": totals,
        "currency": currency,
        "view": view,
        "show_inactive": show_inactive,
        "by_department": by_department,
        "branches": branch_list,
        "departments": departments,
        "branch": branch,
        "department": department,
        "filters": filters,
        "company_wide": company_wide,
        "can_manage": membership.role in STRUCTURE_ROLES,
        # Owner/admin generate the whole month; a branch its own people. A
        # weekly group's week is the whole company's (owner/admin/payroll).
        "can_generate": bool(prepare_branches) and (group is None or prepare_branches is ALL_BRANCHES),
        "decides_overtime": decides_overtime,
        "overtime_waiting": (
            overtime.undecided_count(company_id, first, last, overtime_branches)
            if decides_overtime else 0
        ),
        # Approval (A11): whoever submitted a waiting month can take it back.
        "is_submitter": bool(run and run.submitted_by_id == request.user.pk),
        # May this viewer approve the waiting month, and if not, why - said on
        # the page, not discovered after a click.
        "approval_blocked": (
            approval_blocker(request.user, company_id, run)
            if run and run.status == PayrollRun.Status.SUBMITTED else None
        ),
        # A day fixed since the payslips were built: approving would finalise
        # figures the attendance no longer matches, so approve refuses - said
        # here first, while it can still be regenerated.
        "attendance_since_run": (
            attendance_changed_since(company_id, run)
            if run and run.status != PayrollRun.Status.POSTED else 0
        ),
        # Decisions made since the draft was generated are not in it yet.
        "overtime_since_run": (
            overtime.decided_after(company_id, run, None if company_wide else shown_ids)
            if run and run.status == PayrollRun.Status.DRAFT else 0
        ),
    })


#: The payslip lines that pay overtime: after the shift, and on a holiday or weekly off.
OVERTIME_CODES = ("OVERTIME", "DAY_OFF_WORK")


def _overtime_sum(field):
    """A payslip's overtime ``field`` (``quantity`` = hours, ``amount`` = pay), 0 for none."""
    lines = (PayrollLine.objects.filter(payroll_record=OuterRef("pk"), code__in=OVERTIME_CODES)
             .order_by().values("payroll_record").annotate(total=Sum(field)).values("total"))
    return Coalesce(Subquery(lines, output_field=DecimalField(max_digits=14, decimal_places=2)),
                    Value(Decimal("0")), output_field=DecimalField(max_digits=14, decimal_places=2))


def _with_overtime(records):
    """The payslips with their overtime hours and pay (2026-11-09)."""
    return records.annotate(table_ot_hours=_overtime_sum("quantity"), table_ot_pay=_overtime_sum("amount"))


def _by_department(shown):
    """The payslips grouped by the department each person was in at the end of
    the period: ``[{name, branch, people, gross, deductions, net, records}]``."""
    groups = {}
    for record in (_with_overtime(shown).select_related(
            "employee", "employee_assignment_at_period_end__department", "employee_assignment_at_period_end__branch")
                   .order_by("employee__first_name", "employee__last_name")):
        placement = record.employee_assignment_at_period_end
        key = placement.department_id if placement else None
        group = groups.setdefault(key, {
            "id": key, "name": placement.department.name if placement else "No department",
            "branch": placement.branch.name if placement else "", "people": 0,
            "gross": Decimal("0"), "deductions": Decimal("0"), "net": Decimal("0"),
            "ot_hours": Decimal("0"), "ot_pay": Decimal("0"), "records": []})
        group["people"] += 1
        group["ot_hours"] += record.table_ot_hours
        group["ot_pay"] += record.table_ot_pay
        group["gross"] += record.gross_earnings
        group["deductions"] += record.total_deductions
        group["net"] += record.net_pay
        group["records"].append(record)
    return sorted(groups.values(), key=lambda group: (group["name"].casefold(), group["branch"]))


def _salary_download(request, membership, run, pay, by_department, employee_count, year, month):
    """The salary sheet in the client's layout (2026-12-01): one sheet per
    department, under the company's pad (``payroll.salary_sheet``)."""
    from payroll import salary_sheet

    fmt = request.GET["format"]
    try:
        exports.check_size(employee_count + 2 * len(by_department) + 1, fmt)
    except exports.TooManyRows as exc:
        messages.error(request, str(exc))
        query = request.GET.copy()
        query.pop("format", None)
        return redirect(f"{request.path}?{query.urlencode()}")
    company = membership.company
    pad = salary_sheet.pad_for(company, weekly=run.pay_group_id is not None)
    if pay["pay_group"] is not None:
        # The week's own month, whichever month it was found under.
        year, month = pay["week_last"].year, pay["week_last"].month
    sheets = salary_sheet.build(company.pk, run, by_department, pad, year, month)
    period = run.payroll_period
    if fmt == exports.XLSX:
        content = salary_sheet.xlsx(pad, sheets, period)
    else:
        content = salary_sheet.pdf(pad, sheets, period, f"{pad.title or 'Salary sheet'} · {pay['run_title']}")
    exports.record(actor=request.user, membership=membership, page="salary-by-department", fmt=fmt,
                   filters={key: ",".join(request.GET.getlist(key)) for key in
                            ("month", "year", "group", "week", "branch", "department")},
                   count=employee_count)
    name = exports.filename("salary-sheet", company.name, f"{period.start_date:%Y-%m-%d}", fmt)
    return exports.response(content, fmt, name)


def _pay_choice(company_id, source, year, month):
    """Which salary the Salary page and its buttons are about (2026-10-24):
    the Monthly staff's month, or a weekly pay group's week (``group`` and
    ``week``, the week's first day, in the GET/POST data)."""
    with use_company(company_id):
        groups = list(PayGroup.objects.filter(status=ActiveStatus.ACTIVE).order_by("name"))
    raw = str(source.get("group", ""))
    group = next((g for g in groups if str(g.pk) == raw), None)
    found = {"pay_groups": groups, "pay_group": group, "weeks": [], "week_first": None,
             "week_last": None, "pay_query": "", "run_title": f"{dict(MONTHS)[month]} {year}",
             "run_label": dict(MONTHS)[month]}
    if group is None:
        return found
    # Every week with a day in the month (2026-12-30): one across two months is
    # found under both. Its salary still belongs to the month it ends in.
    weeks = week_filter.touching(year, month, group.week_start)
    today = timezone.localdate()
    try:
        asked = paygroups.week_of(group, datetime.date.fromisoformat(str(source.get("week", ""))))
    except ValueError:
        asked = None
    if asked not in weeks:
        # This week if it ends in the month, else the month's last week begun.
        asked = week_filter.latest_begun(paygroups.weeks_in_month(group, year, month), today)
    found.update({
        "weeks": week_filter.options(weeks, today), "week_value": asked[0].isoformat(),
        "week_starts_on": group.week_start, "week_today": today.isoformat(), "week_first": asked[0], "week_last": asked[1],
        "pay_query": f"&group={group.pk}&week={asked[0].isoformat()}",
        "run_title": f"{group.name}: {paygroups.week_name(*asked)}", "run_label": "the week",
    })
    return found


def _salary_scope(user, company_id):
    """``(membership, view_branches, prepare_branches, company_wide)`` (A12 part 6).

    The owner/admin and the payroll manager see and generate the whole month.
    A branch manager or a person given access sees the payslips of people
    placed in their branches, and generates those. HR sees no pay at all
    (Ajay, 2026-09-23); ``salary_month_branches`` says who else is let in.
    """
    membership, view = salary_month_branches(user, company_id)
    if not view:
        raise PermissionDenied("Salary needs owner, company administrator or payroll manager "
                               "access, or salary access in a branch.")
    _, prepare = salary_branches(user, company_id, "salary.prepare")
    return membership, view, prepare, view is ALL_BRANCHES


@login_required
@require_http_methods(["POST"])
def payroll_generate(request):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    year, month = read_month(request.POST)
    _, prepare = salary_branches(request.user, company_id, "salary.prepare")
    if not prepare:
        raise PermissionDenied("Generating salary needs owner or company administrator access, "
                               "or access to prepare salary in a branch.")
    branch_ids = None if prepare is ALL_BRANCHES else prepare
    pay = _pay_choice(company_id, request.POST, year, month)
    if pay["pay_group"] is not None and branch_ids is not None:
        raise PermissionDenied("A weekly pay group's week is generated by the owner, company "
                               "administrator or payroll manager.")
    # In the background (2026-11-01): the Salary page shows how far it is.
    own = pay["week_last"] or datetime.date(year, month, 1)
    job, _started = generate_jobs.start(
        actor=request.user, company_id=company_id, year=own.year, month=own.month,
        branch_ids=branch_ids, pay_group=pay["pay_group"], week=pay["week_first"],
    )
    _announce(request, job)
    return redirect(f"{reverse('payroll:payroll_home')}?month={month}&year={year}{pay['pay_query']}")


def _announce(request, job):
    """A finished generation's result, once, to whoever started it."""
    if job is None or job.status == GenerateJob.Status.RUNNING or job.announced:
        return
    if job.requested_by_id != request.user.pk:
        return
    if not GenerateJob.all_objects.filter(pk=job.pk, announced=False).update(announced=True):
        return
    if job.status == GenerateJob.Status.DONE:
        messages.success(request, job.message)
    else:
        messages.error(request, job.message)


@login_required
@require_http_methods(["GET"])
def generate_status(request):
    """How far a salary generation is, for the Salary page's progress card.
    When it has finished, its result is put in the messages the page shows
    when it reloads."""
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    _salary_scope(request.user, company_id)
    try:
        job = GenerateJob.all_objects.get(pk=int(request.GET.get("job", "")), company_id=company_id)
    except (ValueError, GenerateJob.DoesNotExist):
        return JsonResponse({"error": "No such generation."}, status=404)
    generate_jobs.resume_if_stalled(job)
    _announce(request, job)
    found = generate_jobs.describe(job)
    found.pop("started")
    return JsonResponse(found)


class ReopenForm(StyledFormMixin, forms.Form):
    reason = forms.CharField(
        label="Why is it being undone?", widget=forms.Textarea,
        help_text="Recorded in the audit trail. Employees stop seeing these payslips until it is finalised again.",
    )


class ReturnForm(StyledFormMixin, forms.Form):
    reason = forms.CharField(
        label="What needs changing?", widget=forms.Textarea,
        help_text="Shown on the Salary page until it is submitted again, and kept in the audit trail.",
    )


class AdjustmentForm(StyledFormMixin, forms.Form):
    adjustment_type = forms.ChoiceField(
        label="Type", choices=PayrollAdjustment.AdjustmentType.choices
    )
    amount = forms.DecimalField(
        label="Amount", min_value=Decimal("0.01"), max_digits=14, decimal_places=2
    )
    reason = forms.CharField(
        label="Reason", max_length=255,
        help_text="Shown on the payslip, for example Eid bonus or Advance recovery.",
    )


#: The four things that move a month between Draft, Waiting for approval and
#: Finalised: (service, form, page title, button label, button tone, done message).
RUN_ACTIONS = {
    "submit": (submit_payroll, None, "Submit salary for approval", "Submit for approval", "primary",
               "Salary submitted. An owner or company administrator approves it; until then "
               "it cannot be regenerated."),
    "approve": (approve_payroll, None, "Approve salary", "Approve and finalise", "primary",
                "Salary approved and finalised. Employees can now see their payslips; the "
                "month's attendance and overtime are locked."),
    "return": (return_payroll, ReturnForm, "Send salary back", "Send back", "danger",
               "Salary sent back. It is a draft again: fix it, generate it, then submit it."),
    "reopen": (reopen_payroll, ReopenForm, "Undo finalise", "Undo finalise", "danger",
               "Salary is a draft again. Fix what was wrong, generate it, then submit it for approval."),
}


def _run_action(request, action):
    """Confirmation page for Submit / Approve / Send back / Undo finalise.

    Submit: whoever may prepare salary (the owner/administrator, or a branch
    manager with salary access). Approve and Undo finalise: the owner or
    company administrator. Send back: the owner/administrator, or whoever
    submitted it. The services check all of this again.
    """
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    if action in ("approve", "reopen"):
        require_structure_manager(request.user, company_id)
    elif action == "submit" and not salary_branches(request.user, company_id, "salary.prepare")[1]:
        raise PermissionDenied("Submitting salary needs access to prepare it.")
    service, form_class, title, submit_label, tone, done = RUN_ACTIONS[action]
    source = request.POST if request.method == "POST" else request.GET
    year, month = read_month(source)
    pay = _pay_choice(company_id, source, year, month)
    back = f"{reverse('payroll:payroll_home')}?month={month}&year={year}{pay['pay_query']}"
    if action in ("submit", "approve") and generate_jobs.generating(
            company_id, year, month, pay["pay_group"], pay["week_first"] if pay["pay_group"] else None):
        # Half its payslips are being written right now (2026-11-01).
        messages.error(request, "It is being generated right now. Wait until it has finished.")
        return redirect(back)
    form = form_class(request.POST or None) if form_class else None
    if request.method == "POST" and (form is None or form.is_valid()):
        extra = {"reason": form.cleaned_data["reason"]} if form else {}
        try:
            service(actor=request.user, company_id=company_id, year=year, month=month,
                    pay_group=pay["pay_group"], week=pay["week_first"], **extra)
        except ValidationError as exc:
            if form is None:
                messages.error(request, " ".join(exc.messages))
                return redirect(back)
            apply_service_errors(form, exc)
        else:
            messages.success(request, done)
            return redirect(back)
    if pay["pay_group"] is None:
        first, last = periods.bounds(company_id, year, month)
    else:
        first, last = pay["week_first"], pay["week_last"]
    with use_company(company_id):
        run = PayrollRun.objects.select_related("submitted_by").filter(
            payroll_period__start_date=first, payroll_period__end_date=last,
            pay_group=pay["pay_group"],
        ).order_by("-pk").first()
    return render(request, "payroll/run_action.html", {
        **month_context(year, month),
        **pay,
        "run": run, "form": form, "action": action, "back": back,
        "title": title, "submit_label": submit_label, "tone": tone,
        # Said on the page rather than only after the click.
        "blocked": approval_blocker(request.user, company_id, run) if action == "approve" else None,
    })


@login_required
@require_http_methods(["GET", "POST"])
def payroll_submit(request):
    return _run_action(request, "submit")


@login_required
@require_http_methods(["GET", "POST"])
def payroll_finalise(request):
    """Approve a submitted month, which finalises it (the URL keeps its old name)."""
    return _run_action(request, "approve")


@login_required
@require_http_methods(["GET", "POST"])
def payroll_return(request):
    return _run_action(request, "return")


@login_required
@require_http_methods(["GET", "POST"])
def payroll_reopen(request):
    return _run_action(request, "reopen")


@login_required
@require_http_methods(["GET", "POST"])
def payslip_email(request, pk):
    """Email one finalised payslip: a compose page (From, To, Subject, Message,
    the PDF attached), then send it through the company's mail account
    (payroll/payslip_email.py).

    A POST without the compose fields sends to the employee's own address with
    the standard wording, as the button did before the compose page."""
    from payroll.payslip_email import PayslipEmailForm, compose_initial, email_payslip, why_not
    from payroll.payslip_export import payslip_filename
    from organization import mail_settings

    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    membership, prepare = salary_branches(request.user, company_id, "salary.prepare")
    if not prepare:
        raise PermissionDenied("Emailing a payslip needs access to prepare salary.")
    with use_company(company_id):
        record = payslip_records().filter(pk=pk).first()
        if record is None or record_branch_id(record) not in prepare:
            raise PermissionDenied("Payslip not found in your branches.")
        context = payslip_context(record)
    company = membership.company
    payslip_url = reverse("payroll:payslip", args=[pk])
    composed = request.method == "POST" and "to" in request.POST
    form = PayslipEmailForm(request.POST if composed else None,
                            initial=compose_initial(context, company))

    if request.method == "POST" and (not composed or form.is_valid()):
        fields = form.cleaned_data if composed else {}
        try:
            with use_company(company_id):
                address = email_payslip(actor=request.user, company_id=company_id,
                                        context=context, sent_by=request.user.get_username(),
                                        **fields)
        except ValidationError as exc:
            if not composed:
                messages.error(request, " ".join(exc.messages))
                return redirect(payslip_url)
            form.add_error(None, " ".join(exc.messages))
        else:
            messages.success(request, f"Payslip emailed to {address}.")
            return redirect(payslip_url)

    how, from_email, _name = mail_settings.sender(company_id)
    return render(request, "payroll/payslip_email.html", {
        "form": form,
        "record": record,
        "period": context["period"],
        "blocked": why_not(record, record.employee),
        "how": how,
        "from_email": from_email,
        "attachment": payslip_filename(record, context["period"]),
        "payslip_url": payslip_url,
        "can_set_up_mail": membership.role in STRUCTURE_ROLES,
    })


@login_required
@require_http_methods(["GET", "POST"])
def component_list(request):
    """The company's allowances and recurring deductions, and adding one."""
    from payroll import component_services
    from payroll.forms import SalaryComponentForm

    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    require_structure_manager(request.user, company_id)
    with use_company(company_id):
        form = SalaryComponentForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            try:
                component = component_services.create_component(
                    actor=request.user, company_id=company_id, values=form.cleaned_data)
            except ValidationError as exc:
                apply_service_errors(form, exc)
            else:
                messages.success(
                    request,
                    f"{component.name} added. Give it to people on their Edit employee page.")
                return redirect("payroll:component_list")
        # The project's server-side table: entries, search, sort, pages (2026-09-30).
        page = paginate(
            request, component_services.components(company_id).order_by("code"),
            search=("code", "name", "description"),
            order=("code", "name", "kind", "method", "status", None),
        )
        return render(request, "payroll/components.html", {
            "form": form,
            "page": page,
            "components": page.object_list,
        })


@login_required
@require_http_methods(["GET", "POST"])
def component_edit(request, pk):
    from payroll import component_services
    from payroll.forms import SalaryComponentForm

    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    require_structure_manager(request.user, company_id)
    with use_company(company_id):
        component = component_services.components(company_id).filter(pk=pk).first()
        if component is None:
            raise NotInThisCompany("Component not found in this company.")
        form = SalaryComponentForm(request.POST or None, instance=component)
        if request.method == "POST" and form.is_valid():
            try:
                component_services.update_component(
                    actor=request.user, company_id=company_id, component_id=pk,
                    values=form.cleaned_data)
            except ValidationError as exc:
                apply_service_errors(form, exc)
            else:
                messages.success(request, "Saved. It applies from the next time salary is generated.")
                return redirect("payroll:component_list")
        return render(request, "payroll/component_form.html", {
            "form": form, "component": component,
        })


@login_required
@require_http_methods(["POST"])
def component_status(request, pk):
    from payroll import component_services

    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    status = "inactive" if request.POST.get("status") == "inactive" else "active"
    try:
        component = component_services.set_component_status(
            actor=request.user, company_id=company_id, component_id=pk, status=status)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, (
            f"{component.name} is no longer offered; it stops counting the next time salary "
            "is generated." if status == "inactive" else f"{component.name} is offered again."))
    return redirect("payroll:component_list")


@login_required
@require_http_methods(["GET", "POST"])
def salary_settings(request):
    """Company salary settings, one section on screen at a time (2026-12-30):
    dated calculation rules, attendance bonus, penalty rules, salary month,
    currency and pay day. The forms are told apart by the posted ``section``.
    Overtime has its own page (``overtime_settings``).
    """
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    today = timezone.localdate()
    page = policy.salary_settings_page(actor=request.user, company_id=company_id, today=today)
    settings = page["settings"]

    section = request.POST.get("section") if request.method == "POST" else None
    rules_form = PayRulesForm(request.POST if section == "rules" else None, initial=_rules_initial(page, today))
    bonus_form = BonusRulesForm(request.POST if section == "bonus" else None, initial=_rules_initial(page, today))
    general_form = GeneralSettingsForm(
        request.POST if section == "general" else None,
        initial={
            "currency": page["currency"],
            "default_pay_day": settings.default_pay_day if settings else None,
        },
    )

    month_page = _salary_month_page(company_id, today)
    salary_month_form = SalaryMonthForm(
        request.POST if section == "salary_month" else None,
        initial={"start_day": month_page["salary_start_day"]},
    )

    if section == "salary_month":
        # One box (2026-10-26). A change starts from the first salary month
        # with no salary yet; what happened is said in the card itself, where
        # the page lands (the message bar is out of sight that far down).
        def back(tone, text):
            request.session["salary_month_note"] = [tone, text]
            return redirect(f"{reverse('payroll:salary_settings')}#salary-month")

        if not salary_month_form.is_valid():
            return back("danger", " ".join(
                error for errors in salary_month_form.errors.values() for error in errors))
        day = salary_month_form.cleaned_data["start_day"]
        year, month = month_page["salary_free"]
        if day == periods.start_day_of(company_id, year, month):
            return back("info", f"Nothing changed: salary months already start on day {day}.")
        try:
            first, last = periods.set_start_day(actor=request.user, company_id=company_id,
                                                start_day=day, year=year, month=month)
        except ValidationError as exc:
            return back("danger", "Not changed: " + " ".join(exc.messages))
        return back("success", (
            f"Saved. From {periods.name(year, month)} ({first:%d %b} - {last:%d %b %Y}) every "
            f"salary month starts on day {day}."))
    elif section == "bonus_department":
        # A department's own attendance bonus (2026-11-04): said in its card.
        from organization.models import Department
        from payroll import attendance_bonus

        def said(tone, text):
            request.session["bonus_note"] = [tone, text]
            return redirect(f"{reverse('payroll:salary_settings')}#bonus-departments")

        with use_company(company_id):
            department = Department.objects.filter(pk=request.POST.get("department", "") or 0).first()
        if department is None:
            return said("danger", "That department is not in this company.")
        percent, amount = (request.POST.get(name, "").strip() for name in ("bonus_percent", "bonus_amount"))
        try:
            row = attendance_bonus.set_department_rate(
                actor=request.user, company_id=company_id, department=department,
                percent=percent or None, amount=amount or None)
        except (ValidationError, ArithmeticError) as exc:
            reasons = exc.messages if isinstance(exc, ValidationError) else ["Write a number."]
            return said("danger", f"{department.name} not saved: " + " ".join(reasons))
        if row is None:
            return said("success", f"{department.name}: back to the company's %.")
        what = f"{policy.plain(row.percent)}% of basic pay" if row.percent is not None else f"{shown(row.amount)} flat"
        return said("success", f"{department.name}: attendance bonus {what}. Regenerate a month's salary to apply it.")
    elif section == "rules" and _save_rules(request, company_id, rules_form, "Salary rules"):
        return redirect(f"{reverse('payroll:salary_settings')}#pay-rules")
    elif section == "bonus" and _save_rules(request, company_id, bonus_form, "Attendance bonus"):
        return redirect(f"{reverse('payroll:salary_settings')}#attendance-bonus")
    elif section == "general" and general_form.is_valid():
        try:
            policy.update_general_settings(
                actor=request.user, company_id=company_id, values=general_form.cleaned_data
            )
        except ValidationError as exc:
            apply_service_errors(general_form, exc)
        else:
            messages.success(request, "Salary settings saved.")
            return redirect(f"{reverse('payroll:salary_settings')}#salary-month")

    for version in page["versions"]:
        # effective_to is the first day of the next version; show the last month.
        version.last_day = (
            version.effective_to - datetime.timedelta(days=1) if version.effective_to else None
        )
        if version.status != PayrollPolicyVersion.Status.ACTIVE:
            version.state = ("Replaced", "neutral")
        elif version.effective_from > today:
            version.state = ("Upcoming", "info")
        elif version.effective_to and version.effective_to <= today:
            version.state = ("Ended", "neutral")
        else:
            version.state = ("In use", "success")
    return render(request, "payroll/salary_settings.html", {
        **page,
        # Each rule in force with where it is changed.
        "summary": [(label, text, _WHERE_CHANGED.get(label) or (
            reverse("payroll:overtime_settings") if label in ("Hours added up", "Overtime") else ""))
            for label, text in rules_summary(page["rules"])],
        # A refused form comes back with its own section open.
        "open_section": {"rules": "pay-rules", "bonus": "attendance-bonus",
                         "general": "salary-month"}.get(section, "overview"),
        "rules_form": rules_form,
        "bonus_form": bonus_form,
        "starts_words": _starts_words(company_id, rules_form),
        "general_form": general_form,
        "salary_month_form": salary_month_form,
        "salary_month_note": request.session.pop("salary_month_note", None),
        "bonus_note": request.session.pop("bonus_note", None),
        "bonus_departments": _bonus_departments(company_id),
        **month_page,
        "penalty_rules": _penalty_rows(company_id, today, page["currency"], request=request),
    })


_WHERE_CHANGED = {**dict.fromkeys(("One day's pay for absence deductions", "Absence", "A day without a check-out",
                                   "Paid holidays and weekly offs", "Net salary", "Penalties"), "#pay-rules"),
                  "Attendance bonus": "#attendance-bonus"}


def _rules_initial(page, today):
    """Start a rules form from the newest saved rules: if a change is already
    saved for a later month, a new change can only start from that month on."""
    latest = next((v for v in page["versions"] if v.status == "active"), None)
    if latest and latest.effective_from > today:
        return SalaryRulesForm.initial_from(policy.SalaryRules.from_version(latest), latest.effective_from)
    return SalaryRulesForm.initial_from(page["rules"], today)


def _save_rules(request, company_id, form, what):
    """Save one part of the salary rules; the other rules stay. True when saved."""
    if not form.is_valid():
        return False
    try:
        version = policy.change_salary_rules(actor=request.user, company_id=company_id,
                                             values=form.service_values(), keep_rest=True)
    except ValidationError as exc:
        apply_service_errors(form, exc)
        return False
    messages.success(request, f"{what} saved from {version.effective_from:%B %Y}. "
                              "Regenerate a month's salary to apply it.")
    return True


def _starts_words(company_id, form):
    """For every month a change can start in: the first salary it reaches.

    A salary uses the rules in force on its first day, so with salary months
    from the 26th, rules from December first reach the January salary
    (26 Dec - 25 Jan)."""
    cycles = periods._cycles(company_id)
    words = {}
    for year, _label in form.fields["applies_year"].choices:
        for month in range(1, 13):
            start = datetime.date(year, month, 1)
            named = periods.month_of(company_id, start, cycles)
            first, last = periods.bounds(company_id, *named, cycles)
            if first < start:
                named = (named[0] + 1, 1) if named[1] == 12 else (named[0], named[1] + 1)
                first, last = periods.bounds(company_id, *named, cycles)
            words[f"{year}-{month}"] = (
                f"Monthly staff: {periods.name(*named)} salary ({first:%d %b} - {last:%d %b}) and later.\n"
                f"Weekly workers: weeks starting from {start:%d %b %Y}.")
    return words


@login_required
@require_http_methods(["GET", "POST"])
def overtime_settings(request):
    """How overtime is counted and paid (2026-12-30, its own page). The same
    dated salary rules: saving here changes only the overtime part."""
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    today = timezone.localdate()
    page = policy.salary_settings_page(actor=request.user, company_id=company_id, today=today)
    form = OvertimeRulesForm(request.POST or None, initial=_rules_initial(page, today))
    if request.method == "POST" and _save_rules(request, company_id, form, "Overtime settings"):
        return redirect("payroll:overtime_settings")
    rules = page["rules"]
    counted = {(True, True): "Whole week and month", (True, False): "Whole week",
               (False, True): "Whole month", (False, False): "Day by day"}
    return render(request, "payroll/overtime_settings.html", {
        **page,
        "form": form,
        "starts_words": _starts_words(company_id, form),
        "counted": counted[bool(rules.balance_weekly), bool(rules.balance_monthly)],
        "counted_for": {(True, True): "for everyone", (True, False): "for weekly workers only",
                        (False, True): "for monthly staff only",
                        (False, False): "each day on its own"}[
                            bool(rules.balance_weekly), bool(rules.balance_monthly)],
        "times": policy.plain(rules.overtime_multiplier),
        "day_off_times": policy.plain(rules.day_off_multiplier),
        "paid_in": {0: "Every minute", 60: "1-hour blocks"}.get(
            rules.overtime_step, f"{rules.overtime_step}-minute blocks"),
    })


def _bonus_departments(company_id):
    """Active departments, each with its own attendance bonus (or None)."""
    from organization.models import Department
    from payroll import attendance_bonus

    _by_employee, by_department = attendance_bonus.rates(company_id)
    with use_company(company_id):
        departments = list(Department.objects.filter(status="active").select_related("branch")
                           .order_by("branch__name", "name"))
    for department in departments:
        department.bonus = by_department.get(department.pk)
    return departments


def _salary_month_page(company_id, today):
    """The Salary month card: the next salary months' dates, the start days
    saved, and the first month a change can start from (one with no salary)."""
    from payroll.models import PayrollAdjustment, SalaryCycle

    cycles = periods._cycles(company_id)
    year, month = periods.month_of(company_id, today, cycles)
    ahead = []
    for _ in range(4):
        first, last = periods.bounds(company_id, year, month, cycles)
        ahead.append({"name": periods.name(year, month), "first": first, "last": last,
                      "days": (last - first).days + 1,
                      "changeover": periods.is_changeover(company_id, year, month, cycles),
                      "current": first <= today <= last})
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    with use_company(company_id):
        ends = [PayrollRun.objects.filter(pay_group__isnull=True).order_by("-payroll_period__end_date")
                .values_list("payroll_period__end_date", flat=True).first(),
                PayrollAdjustment.objects.order_by("-target_payroll_period__end_date")
                .values_list("target_payroll_period__end_date", flat=True).first()]
        history = list(SalaryCycle.objects.select_related("created_by").order_by("-first_month"))
    used = max((end for end in ends if end), default=None)
    if used is None:
        free = periods.month_of(company_id, today, cycles)
    else:
        y, m = periods.month_of(company_id, used, cycles)
        free = (y + 1, 1) if m == 12 else (y, m + 1)
    current = periods.start_day_of(company_id, *periods.month_of(company_id, today, cycles), cycles)
    return {
        "salary_months_ahead": ahead,
        "salary_cycles": history,
        "salary_start_day": current,
        "salary_first_free": periods.name(*free),
        "salary_free": free,
        "salary_start_words": (_ordinal(current), _ordinal(current - 1)),
        # The saved start day in force now, and since which salary month.
        "salary_since": next((periods.name(c.first_month.year, c.first_month.month) for c in history
                              if (c.first_month.year, c.first_month.month)
                              <= periods.month_of(company_id, today, cycles)), None),
    }


def _penalty_rows(company_id, today, currency, *, request=None):
    """Penalty rules in use now or saved for a later month, as table rows."""
    Rule = AttendancePenaltyRule
    with use_company(company_id):
        later = Rule.objects.filter(code=OuterRef("code"), status=Rule.Status.ACTIVE,
                                    effective_from__gt=OuterRef("effective_from"))
        versions = Rule.objects.filter(status=Rule.Status.ACTIVE).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gt=today)
        ).annotate(table_has_later=Exists(later)).order_by("name", "effective_from")
        if request is not None:
            versions = paginate(request, versions, search=("name", "code", "metric", "deduction_method"),
                order=("name", "metric", "deduction_method", "effective_from", None))
        versions = list(versions)
    rows = []
    for rule in versions:
        if rule.effective_from > today:
            state = ("Upcoming", "info")
        else:
            state = ("In use", "success")
        rows.append({
            "rule": rule,
            "when": penalties.describe_when(rule),
            "deducts": penalties.describe_deduction(rule, currency),
            "state": state,
            "last_day": rule.effective_to - datetime.timedelta(days=1) if rule.effective_to else None,
            "can_change": not rule.table_has_later,
        })
    return rows


def _penalty_form_page(request, *, form, title, submit_label, rule=None):
    return render(request, "payroll/penalty_rule_form.html", {
        "form": form, "title": title, "submit_label": submit_label, "rule": rule,
    })


@login_required
@require_http_methods(["GET", "POST"])
def penalty_rule_create(request):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    require_structure_manager(request.user, company_id)
    form = PenaltyRuleForm(request.POST or None, initial={
        "operator": "gte", "occurrence_mode": "single_day", "required_occurrences": 1,
        "deduction_method": "day_fraction",
    })
    if request.method == "POST" and form.is_valid():
        try:
            rule = penalties.create_penalty_rule(
                actor=request.user, company_id=company_id, values=form.service_values()
            )
        except ValidationError as exc:
            apply_service_errors(form, exc)
        else:
            messages.success(
                request, f"Penalty rule “{rule.name}” added from {rule.effective_from:%B %Y}."
            )
            return redirect(f"{reverse('payroll:salary_settings')}#penalty-rules")
    return _penalty_form_page(request, form=form, title="Add penalty rule", submit_label="Add rule")


@login_required
@require_http_methods(["GET", "POST"])
def penalty_rule_change(request, pk):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    _, rule = penalties.get_rule_for_edit(actor=request.user, company_id=company_id, rule_id=pk)
    form = PenaltyRuleForm(
        request.POST or None,
        initial=PenaltyRuleForm.initial_from(rule, timezone.localdate()),
    )
    if request.method == "POST" and form.is_valid():
        try:
            new = penalties.change_penalty_rule(
                actor=request.user, company_id=company_id, rule_id=rule.pk,
                values=form.service_values(),
            )
        except ValidationError as exc:
            apply_service_errors(form, exc)
        else:
            messages.success(
                request, f"“{new.name}” changed from {new.effective_from:%B %Y}. Earlier months keep the old rule."
            )
            return redirect(f"{reverse('payroll:salary_settings')}#penalty-rules")
    return _penalty_form_page(
        request, form=form, title=f"Change {rule.name}", submit_label="Save the change", rule=rule,
    )


@login_required
@require_http_methods(["GET", "POST"])
def penalty_rule_stop(request, pk):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    _, rule = penalties.get_rule_for_edit(actor=request.user, company_id=company_id, rule_id=pk)
    form = StopPenaltyRuleForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            penalties.stop_penalty_rule(
                actor=request.user, company_id=company_id, rule_id=rule.pk,
                stops_from=form.stops_from(),
            )
        except ValidationError as exc:
            apply_service_errors(form, exc)
        else:
            messages.success(
                request, f"“{rule.name}” no longer applies from {form.stops_from():%B %Y}."
            )
            return redirect(f"{reverse('payroll:salary_settings')}#penalty-rules")
    return render(request, "payroll/penalty_rule_stop.html", {"form": form, "rule": rule})


@login_required
@require_http_methods(["POST"])
def penalty_waive(request, pk):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    try:
        record = waive_penalty(actor=request.user, company_id=company_id, assessment_id=pk)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("payroll:payroll_home")
    messages.success(request, "Penalty waived. The month's salary was regenerated without it.")
    if record is None:
        return redirect("payroll:payroll_home")
    return redirect("payroll:payslip", record.pk)


@login_required
@require_http_methods(["POST"])
def penalty_unwaive(request, pk):
    """Undo a waiver given by mistake, while the month is still a draft."""
    from payroll.services import unwaive_penalty

    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    try:
        record = unwaive_penalty(actor=request.user, company_id=company_id, assessment_id=pk)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("payroll:payroll_home")
    messages.success(
        request, "Waiver undone. The month's salary was regenerated with the penalty.")
    if record is None:
        return redirect("payroll:payroll_home")
    return redirect("payroll:payslip", record.pk)


@login_required
@require_http_methods(["POST"])
def payslip_adjustment_add(request, pk):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    form = AdjustmentForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose Bonus or Deduction, and enter an amount above zero and a reason.")
        return redirect("payroll:payslip", pk)
    try:
        record = add_adjustment(actor=request.user, company_id=company_id, record_id=pk,
                                **form.cleaned_data)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("payroll:payslip", pk)
    messages.success(request, "Line added. The month's salary was regenerated with it.")
    return redirect("payroll:payslip", record.pk) if record else redirect("payroll:payroll_home")


@login_required
@require_http_methods(["POST"])
def payslip_correction_add(request, pk):
    """Put right a finalised month, in the first month still open."""
    from payroll.services import correct_finalised_month

    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    form = AdjustmentForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Choose Bonus or Deduction, and enter an amount above zero and a reason.")
        return redirect("payroll:payslip", pk)
    try:
        adjustment = correct_finalised_month(
            actor=request.user, company_id=company_id, record_id=pk, **form.cleaned_data)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, (
            f"Correction saved. It is paid with {adjustment.target_payroll_period.name}'s "
            f"salary; {adjustment.source_payroll_period.name} stays as it was paid."
        ))
    return redirect("payroll:payslip", pk)


@login_required
@require_http_methods(["POST"])
def payslip_adjustment_remove(request, pk):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    try:
        record = remove_adjustment(actor=request.user, company_id=company_id, adjustment_id=pk)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("payroll:payroll_home")
    messages.success(request, "Line removed. The month's salary was regenerated without it.")
    return redirect("payroll:payslip", record.pk) if record else redirect("payroll:payroll_home")


def rules_summary(rules):
    """The rules in force, as plain sentences for the settings page."""
    Version = PayrollPolicyVersion
    if rules.per_day_method == Version.MonthlyProration.FIXED_DIVISOR:
        per_day = f"Monthly salary ÷ {policy.plain(rules.divisor)} days"
    else:
        per_day = Version.MonthlyProration(rules.per_day_method).label
    incomplete = {
        Decimal("1"): "Paid in full until reviewed",
        Decimal("0.5"): "Paid half of the day",
        Decimal("0"): "Not paid",
    }[rules.incomplete_pay]
    step = policy.plain(rules.rounding_increment)
    if rules.rounding_increment <= 1:
        # Every amount is already whole (payroll/rounding.py, 2026-12-28).
        rounding = "Whole taka, always rounded up"
    elif rules.rounding_mode == Version.RoundingMode.UP:
        rounding = f"Rounded up to a multiple of {step}"
    elif rules.rounding_mode == Version.RoundingMode.DOWN:
        rounding = f"Rounded down to a multiple of {step}"
    else:
        rounding = f"Rounded to the nearest {step}"
    return [
        ("One day's pay for absence deductions", per_day),
        ("Absence", Version.AbsenceDeduction(rules.absence_method).label),
        ("A short day", "Present, and paid for the hours worked"),
        ("A day without a check-out", incomplete),
        (
            "Paid holidays and weekly offs",
            "Monthly staff: not deducted. "
            f"Daily staff: {'paid' if rules.daily_paid_days_off else 'not paid'}. "
            f"Hourly staff: {'paid their shift hours' if rules.hourly_paid_days_off else 'not paid'}.",
        ),
        (
            "Net salary",
            f"{rounding} · {'can go below zero' if rules.allow_negative else 'never below zero'}",
        ),
        (
            "Penalties",
            f"At most {policy.plain(rules.max_penalty_percent)}% of a month's pay, all rules together"
            if rules.max_penalty_percent is not None else "No monthly limit",
        ),
        ("Attendance bonus", bonus_summary(rules)),
        ("Hours added up", hours_summary(rules)),
        ("Overtime", overtime_summary(rules, hours=False)),
    ]


def bonus_summary(rules):
    """Who gets the attendance bonus (payroll/attendance_bonus.py), in short."""
    who = [text for on, text in ((rules.bonus_monthly, "monthly staff every month"),
                                 (rules.bonus_weekly, "weekly workers every week"),
                                 (rules.bonus_weekly_by_month, "weekly workers once a month")) if on]
    if not who:
        return "Off"
    text = " and ".join(who)
    return f"{text[0].upper()}{text[1:]}: {policy.plain(rules.bonus_percent)}% of basic pay"


def hours_summary(rules):
    """Whose hours are counted over the week or month (payroll/hours.py)."""
    who = [text for on, text in ((rules.balance_weekly, "weekly workers over the week"),
                                 (rules.balance_monthly, "monthly staff over the month")) if on]
    if not who:
        return "No: overtime and missing hours are each day's own"
    text = " and ".join(who)
    return f"{text[0].upper()}{text[1:]}: longer days first make up for late hours, the rest is overtime"


def overtime_summary(rules, *, hours=True):
    """``hours=False`` where "Hours added up" has its own row."""
    if not rules.pays_overtime:
        return "Not paid"
    parts = [
        f"Approved overtime pays {policy.plain(rules.overtime_multiplier)}× the hourly rate",
        f"work on a day off {policy.plain(rules.day_off_multiplier)}×",
    ]
    if rules.overtime_minimum:
        both = rules.balance_weekly and rules.balance_monthly
        parts.append(f"under {rules.overtime_minimum} minutes {'in all' if both else 'a day'} pays none")
    if rules.overtime_step:
        parts.append(
            "paid in whole hours" if rules.overtime_step == 60
            else f"paid in {rules.overtime_step}-minute blocks"
        )
        if 0 < rules.overtime_minimum < rules.overtime_step:
            parts.append(f"a remainder of {rules.overtime_minimum} minutes earns the next block")
    else:
        parts.append("eligible overtime paid by exact minutes")
    if hours and (rules.balance_weekly or rules.balance_monthly):
        parts.append(hours_summary(rules))
    return " · ".join(parts)


OVERTIME_TABS = (
    ("all", "All"),
    ("waiting", "Waiting for you"),
    ("approved", "Approved"),
    ("rejected", "Rejected"),
    ("too_short", "Too short to pay"),
)
OVERTIME_FILTERS = {
    "waiting": (overtime.WAITING,),
    "approved": overtime.APPROVED_STATES,
    "rejected": (OvertimeDecision.Status.REJECTED,),
    "too_short": (overtime.TOO_SHORT,),
}


def _draft_run_exists(company_id, day):
    first, last = periods.bounds(company_id, *periods.month_of(company_id, day))
    with use_company(company_id):
        return PayrollRun.objects.filter(
            payroll_period__start_date=first, payroll_period__end_date=last,
            status=PayrollRun.Status.DRAFT,
        ).exists()


@login_required
@require_http_methods(["GET"])
def overtime_list(request):
    """A month's overtime, waiting for a decision or already decided."""
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    year, month = read_month(request.GET)
    show = request.GET.get("show", "all")
    if show not in dict(OVERTIME_TABS):
        show = "all"
    from payroll.table_views import overtime_table
    page = overtime_table(request, company_id=company_id, year=year, month=month,
                          states=OVERTIME_FILTERS.get(show))
    counts = {key: sum(page["counts"].get(state, 0) for state in states)
              for key, states in OVERTIME_FILTERS.items()}
    counts["all"] = sum(page["counts"].values())
    rows = page["rows"]
    return render(request, "payroll/overtime_list.html", {
        **month_context(year, month),
        **page,
        "shown": rows,
        "show": show,
        "tabs": [(key, label, counts[key]) for key, label in OVERTIME_TABS],
        "summary": overtime_summary(page["rules"]),
        "can_manage": page["membership"].role in STRUCTURE_ROLES,
        "company_tz": page["membership"].company.timezone or "UTC",
        "salary_link": page["company_wide"] or may_open(request.user, company_id, "payroll:payroll_home"),
    })


def _calendar_link(request, company_id, company_wide):
    """Link to the attendance calendar (Nihal's) once this viewer may open it."""
    return company_wide or may_open(request.user, company_id, "attendance:attendance_calendar")


def _overtime_list_url(day, show="all"):
    return f"{reverse('payroll:overtime_list')}?month={day.month}&year={day.year}&show={show}"


@login_required
@require_http_methods(["GET", "POST"])
def overtime_decide(request, pk):
    """Approve or reject one day's overtime."""
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    page = overtime.overtime_day(actor=request.user, company_id=company_id, record_id=pk)
    record, claim, decision = page["record"], page["claim"], page["decision"]
    initial = {"minutes": claim.minutes or None}
    if decision is not None:
        initial["note"] = decision.note
        if decision.status == OvertimeDecision.Status.APPROVED and claim.open_from is None:
            initial["minutes"] = decision.approved_minutes
    form = OvertimeDecisionForm(request.POST or None, claim=claim, initial=initial)
    if request.method == "POST" and not page["may_decide"]:
        # A12 part 5: viewing a branch's overtime is not deciding it.
        raise PermissionDenied("You may view this overtime, not decide it.")
    if request.method == "POST" and form.is_valid():
        approve = request.POST.get("decision") == "approve"
        try:
            decision = overtime.decide_overtime(
                actor=request.user, company_id=company_id, record_id=record.pk,
                approve=approve,
                minutes=form.cleaned_data.get("minutes"),
                check_out=form.cleaned_data.get("check_out"),
                note=form.cleaned_data.get("note", ""),
            )
        except ValidationError as exc:
            apply_service_errors(form, exc)
        else:
            name, day = record.employee.full_name, record.work_date
            if approve:
                minutes = decision.approved_minutes
                message = f"Approved {minutes // 60}h {minutes % 60}m of overtime for {name} on {day:%d %b}."
            else:
                message = f"Overtime for {name} on {day:%d %b} rejected; it will not be paid."
            if _draft_run_exists(company_id, day):
                message += f" Their draft payslip is worked out again with it."
            messages.success(request, message)
            return redirect(_overtime_list_url(day))
    return render(request, "payroll/overtime_decide.html", {
        **page,
        "calendar_link": _calendar_link(request, company_id, page["company_wide"]),
        "form": form,
        "back_url": _overtime_list_url(record.work_date),
        "company_tz": page["membership"].company.timezone or "UTC",
        "day_off_rate": policy.plain(page["rules"].day_off_multiplier),
    })


@login_required
@require_http_methods(["POST"])
def overtime_undo(request, pk):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    try:
        state = overtime.undo_overtime_decision(
            actor=request.user, company_id=company_id, record_id=pk
        )
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("payroll:overtime_decide", pk)
    with use_company(company_id):
        day = AttendanceRecord.objects.filter(pk=pk).values_list("work_date", flat=True).first()
    day = day or timezone.localdate()
    message = (
        "Decision undone; the overtime is waiting for a decision again."
        if state == overtime.WAITING
        else "Decision undone; the overtime is approved automatically again."
    )
    if _draft_run_exists(company_id, day):
        message += f" Their draft payslip is worked out again with the change."
    messages.success(request, message)
    return redirect(_overtime_list_url(day))


@login_required
@require_http_methods(["GET"])
def payslip(request, pk):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    # Owner/admin: any payslip, as before. A12 part 6: someone with salary
    # access in the payslip's branch sees it; preparing adds Bonus/Deduction.
    membership, view = salary_branches(request.user, company_id, "salary.view", "salary.prepare")
    _, prepare = salary_branches(request.user, company_id, "salary.prepare")
    if not view:
        raise PermissionDenied("Payslips need owner or company administrator access, or salary access in a branch.")
    with use_company(company_id):
        record = payslip_records().filter(pk=pk).first()
        if record is None or record_branch_id(record) not in view:
            raise PermissionDenied("Payslip not found in your branches.")
        company_wide = view is ALL_BRANCHES
        context = payslip_context(record)
        context["adjustments"] = list(PayrollAdjustment.objects.filter(
            employee=record.employee, target_payroll_period=context["period"],
            status=PayrollAdjustment.Status.ACTIVE,
        ))
        # A finalised month is put right in a later one (A11): what was paid
        # stays paid, and the correction is a line on the next open month.
        from payroll.services import corrections_for

        finalised = record.payroll_run.status == PayrollRun.Status.POSTED
        context["can_correct"] = finalised and (
            prepare is ALL_BRANCHES or record_branch_id(record) in prepare)
        context["corrections"] = list(corrections_for(company_id, record)) if finalised else []
        context["correction_form"] = AdjustmentForm()
        draft = record.payroll_run.status == PayrollRun.Status.DRAFT
        context["can_adjust"] = draft and (
            prepare is ALL_BRANCHES or record_branch_id(record) in prepare)
        status = record.payroll_run.status
        context["adjust_note"] = (
            "This salary is waiting for approval. Send it back on Salary by month to change these lines."
            if status == PayrollRun.Status.SUBMITTED else
            "This salary is finalised. Undo finalise on Salary by month to change these lines."
            if status == PayrollRun.Status.POSTED else
            "Adding lines needs access to prepare salary."
        )
        # Waiving a penalty stays with the owner and company admin - not the
        # payroll manager, who also sees every branch.
        context["can_waive"] = context["can_waive"] and membership.role in STRUCTURE_ROLES
        context["calendar_link"] = _calendar_link(request, company_id, company_wide)
        context["adjustment_form"] = AdjustmentForm()
        # Emailing it: the owner/admin, or whoever may prepare salary in this
        # payslip's branch - the same people who may change its lines.
        from payroll.payslip_email import why_not

        context["can_email"] = prepare is ALL_BRANCHES or record_branch_id(record) in prepare
        context["email_blocked"] = why_not(record, record.employee)
        # Who can fix "email is not set up": Organisation → Email settings.
        context["can_manage_mail"] = membership.role in STRUCTURE_ROLES
        if request.GET.get("format") == "pdf":
            # The payslip's own view, so the download obeys the same rules.
            from payroll.payslip_export import export_payslip

            return export_payslip(request, context)
    return render(request, "payroll/payslip.html", context)


def payslip_records():
    """Payslips with everything the page reads. Call inside the company's context."""
    return PayrollRecord.objects.select_related(
        "employee", "payroll_run__payroll_period",
        "employee_assignment_at_period_end__department",
        "employee_assignment_at_period_end__designation",
        "employee_assignment_at_period_end__branch",
    )


def payslip_context(record, *, for_employee=False):
    """What payroll/payslip.html shows. Call inside the company's context.

    Shared by the company's payslip page and the employee's own (A7);
    ``for_employee`` hides what is the company's to act on (Waive) and tells
    the template it is the employee's page.
    """
    period = record.payroll_run.payroll_period
    days = list(
        AttendanceRecord.objects.select_related("leave_day").filter(
            employee=record.employee,
            work_date__gte=period.start_date, work_date__lte=period.end_date,
        ).order_by("work_date")
    )
    # Present days and overtime set by hand, as the pay counts them.
    days = counted.as_counted(record.company_id, days)
    lines = list(record.lines.all())
    snapshot = record.calculation_snapshot or {}
    for line in lines:
        line.basis = basis(line, snapshot.get("pay_basis", ""), snapshot.get("base_rate"))
    penalty_list = list(
        PenaltyAssessment.objects.select_related("penalty_rule", "approved_by")
        .prefetch_related("days__attendance_record")
        .filter(employee=record.employee, payroll_period=period)
        .exclude(status=PenaltyAssessment.Status.REVERSED)
        .order_by("period_start", "pk")
    )
    # Present days set by hand (2026-10-31): the counts the pay was worked out
    # from, not the scanned days, with who set them and why.
    by_hand = (record.calculation_snapshot or {}).get("override")
    counts = summarise(days)
    if by_hand:
        counts = {**counts, **(record.calculation_snapshot.get("counts") or {})}
    return {
        "record": record,
        "period": period,
        "assignment": record.employee_assignment_at_period_end,
        "earnings": [line for line in lines if line.line_type == "earning"],
        "deductions": [line for line in lines if line.line_type == "deduction"],
        "counts": counts,
        "by_hand": by_hand,
        "days": days,
        "penalties": penalty_list,
        "can_waive": (
            not for_employee and record.payroll_run.status == PayrollRun.Status.DRAFT
        ),
        "for_employee": for_employee,
    }
