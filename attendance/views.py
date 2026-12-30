"""Company attendance pages, live — and the one place a day is fixed by hand.

There is no Calculate button. ``attendance.services.refresh`` brings the days
being read up to date first — a day whose close has passed, or one never
written because its shift had not finished — so the page shows the finished
answer rather than whatever was stored last time somebody looked.
"""

import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from access_control.branch_access import ALL_BRANCHES
from attendance import access, correction_services, live_status, month_view, scan_requests
from attendance.forms import (
    AcceptReviewForm,
    AddScanForm,
    ChangeStatusForm,
    DailyListFilterForm,
    WithdrawForm,
)
from attendance.models import AttendanceCorrection, AttendanceRecord
from attendance.services import _is_locked, locked_ranges, month_bounds, refresh
from base_template.tables import code_sort_key, paginate, render
from common.exceptions import NotInThisCompany
from common.forms import apply_service_errors
from common.tenant import use_company
from employees.models import Employee
from organization.access_services import branch_choices, people
from organization.services import STRUCTURE_ROLES
from organization.views import _company_or_redirect
from payroll import counted

MONTHS = [
    (1, "January"), (2, "February"), (3, "March"), (4, "April"), (5, "May"),
    (6, "June"), (7, "July"), (8, "August"), (9, "September"), (10, "October"),
    (11, "November"), (12, "December"),
]


def read_month(source):
    """Year and month from a GET/POST dict, defaulting to the current month."""
    today = timezone.localdate()
    raw_year, raw_month = str(source.get("year", "")), str(source.get("month", ""))
    year = int(raw_year) if raw_year.isdigit() and 2000 <= int(raw_year) <= 2100 else today.year
    month = int(raw_month) if raw_month.isdigit() and 1 <= int(raw_month) <= 12 else today.month
    return year, month


def month_context(year, month):
    today = timezone.localdate()
    return {
        "year": year,
        "month": month,
        "month_name": dict(MONTHS)[month],
        "months": MONTHS,
        "years": list(range(today.year + 1, today.year - 5, -1)),
    }


#: The Daily list's table search and sortable columns, by column index. Shared
#: by the page and its downloads (attendance/exports.py).
DAILY_SEARCH = (
    "employee__first_name", "employee__last_name",
    "employee_assignment__employee_code", "branch__name",
    "attendance_status", "note",
)
DAILY_ORDER = (
    "work_date",
    ("employee__first_name", "employee__last_name"),
    "branch__name",
    "attendance_status",
    "first_in_at",
    "last_out_at",
    "worked_minutes",
    "late_minutes",
    "payable_fraction",
    "note",
    # Hidden: the Employee ID, sorted as a number, for the "Sort by" box; one
    # person's days then run in date order.
    ("table_code_sort", "work_date"),
)


def daily_list_query(request, company_id, late_only=False):
    """The Daily list's rows before the table's own search and sort.

    Branch scoping (A12 part 7, department heads), then the page's filters:
    the month or a date window, branch, employee and status. The page pages
    through this; a download (``?format=``) writes all of it. Returns a dict
    so the page and the download read the same values.

    ``late_only``: the Late entries page - only days someone came in late
    (``late_minutes`` above zero, already net of the shift's grace minutes,
    so exactly the days whose Late column on the Daily list is not 0).
    """
    membership, visible = access.view_scope(request.user, company_id)
    year, month = read_month(request.GET)
    branch_id = request.GET.get("branch", "").strip()
    department_id = request.GET.get("department", "").strip()
    employee_id = request.GET.get("employee", "").strip()
    status = request.GET.get("status", "").strip()

    # A single date or a from/to range narrows the window; otherwise the month.
    date_filter = DailyListFilterForm(request.GET)
    date_window = date_filter.window() if date_filter.is_valid() else None
    if date_window is not None:
        first, last = date_window
    else:
        first, last = month_bounds(year, month)

    refresh(company_id, start=first, end=last)

    with use_company(company_id):
        queryset = access.scope(
            AttendanceRecord.objects.select_related(
                "employee", "branch", "employee_assignment",
            ).filter(work_date__gte=first, work_date__lte=last).annotate(
                table_code_sort=code_sort_key("employee_assignment__employee_code"),
            ),
            visible,
        )
        # Days changed by hand on Attendance -> Summary: shown, and filtered, as
        # the salary counts them (payroll/counted.py, 2026-12-30).
        by_hand = counted.changes(company_id, first, last)
        if late_only:
            queryset = counted.narrow(queryset, Q(late_minutes__gt=0), by_hand,
                                      lambda day: day.late_minutes > 0)
        month_total = queryset.count()
        if branch_id.isdigit():
            queryset = queryset.filter(branch_id=int(branch_id))
        if department_id.isdigit():
            # The department they were placed in that day (as the reports).
            queryset = queryset.filter(employee_assignment__department_id=int(department_id))
        if employee_id.isdigit():
            queryset = queryset.filter(employee_id=int(employee_id))
        if status in dict(AttendanceRecord.AttendanceStatus.choices):
            # An old half day (before 2026-12-28) was somebody who came in.
            wanted = ("present", "half_day") if status == "present" else (status,)
            queryset = counted.narrow(queryset, Q(attendance_status__in=wanted), by_hand,
                                      lambda day: day.attendance_status in wanted)
        queryset = queryset.order_by("work_date", "employee__first_name", "employee__last_name")

    return {
        "membership": membership, "visible": visible, "year": year, "month": month,
        "branch_id": branch_id, "department_id": department_id,
        "employee_id": employee_id, "status": status,
        "date_filter": date_filter, "date_window": date_window,
        "first": first, "last": last, "queryset": queryset, "month_total": month_total,
        "by_hand": by_hand,
        "late_only": late_only,
    }


@login_required
@require_http_methods(["GET"])
def attendance_list(request):
    """Attendance → Daily list: one row per employee-day, paged in the database.

    Month, branch, employee and status are the page's own filters and narrow
    the set before the table sees it; the table's search, order and page are
    then applied to that set in SQL (base_template/tables.py), so its counts
    are the real counts, not what happens to be on screen.

    Limited by branch (A12 part 7): a branch login sees only the days worked
    in branches where it holds ``attendance.view``, and only those branches
    and their people in the filters. Company logins see every branch.

    ``?format=xlsx|pdf`` downloads exactly this list (attendance/exports.py):
    the same view, so the same permissions, filters, search and sort.
    """
    return _daily_page(request, late_only=False)


@login_required
@require_http_methods(["GET"])
def attendance_late(request):
    """Attendance → Late entries: the Daily list, only the days someone came
    in late. Everything else - filters, search, sort, downloads, branch
    limits - is the Daily list's own."""
    return _daily_page(request, late_only=True)


def _quick_days(request, company, window):
    """The Today and Yesterday buttons (2026-10-24): this page for that one day,
    in the company's time, keeping the branch, department, employee and status
    filters. The one being shown is marked."""
    import datetime
    from zoneinfo import ZoneInfo

    today = timezone.now().astimezone(ZoneInfo(company.timezone or "UTC")).date()
    links = []
    for label, day in (("Today", today), ("Yesterday", today - datetime.timedelta(days=1))):
        params = request.GET.copy()
        for drop in ("on", "date_from", "date_to", "page", "per_page", "table", "draw",
                     "start", "length", "format", "table_q"):
            params.pop(drop, None)
        params["on"], params["month"], params["year"] = day.isoformat(), day.month, day.year
        links.append({"label": label, "day": day, "url": f"?{params.urlencode()}",
                      "active": window == (day, day)})
    return links


def _daily_page(request, *, late_only):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    daily = daily_list_query(request, company_id, late_only=late_only)
    if request.GET.get("format") in ("xlsx", "pdf"):
        from attendance.exports import export_daily_list

        return export_daily_list(request, company_id, daily, request.GET["format"])

    membership, visible = daily["membership"], daily["visible"]
    with use_company(company_id):
        page = paginate(request, daily["queryset"], search=DAILY_SEARCH, order=DAILY_ORDER)
        page.object_list = counted.merge(page.object_list, daily["by_hand"])
        employees = _pickable(visible).order_by("first_name", "last_name")
        branches = branch_choices(company_id, visible)
        departments = _department_choices(visible, branches)
        no_shift = without_shift(company_id, visible, _shift_day(daily["first"], daily["last"]))

    export_params = request.GET.copy()
    for drop in ("page", "per_page", "table", "draw", "start", "length", "format"):
        export_params.pop(drop, None)
    quick_days = _quick_days(request, membership.company, daily["date_window"])
    branch_id, employee_id, status = daily["branch_id"], daily["employee_id"], daily["status"]
    department_id = daily["department_id"]
    return render(request, "attendance/attendance_list.html", {
        **month_context(daily["year"], daily["month"]),
        "page": page,
        "month_total": daily["month_total"],
        "employees": employees,
        "branches": branches,
        "branch_id": branch_id,
        "departments": departments,
        "department_id": department_id,
        "employee_id": employee_id,
        "status": status,
        "statuses": AttendanceRecord.STATUS_CHOICES,
        "can_manage": membership.role in STRUCTURE_ROLES,
        "date_filter": daily["date_filter"],
        "date_window": daily["date_window"],
        "window_start": daily["first"],
        "window_end": daily["last"],
        "filtered": bool(branch_id or department_id or employee_id or status
                         or daily["date_window"]),
        "export_query": export_params.urlencode(),
        # Punch times are stored in UTC; people read them in company time.
        "company_tz": membership.company.timezone or "UTC",
        "late_only": late_only,
        "quick_days": quick_days,
        "no_shift": no_shift,
        "no_shift_total": sum(count for _name, count in no_shift),
        "list_url": "attendance:attendance_late" if late_only else "attendance:attendance_list",
    })


def _department_choices(visible, branches):
    """The departments the Daily list's filter offers: those of the branches the
    viewer sees - or, for a department head, the departments they head. Call
    inside the company."""
    from organization.models import Department

    departments = Department.objects.filter(branch__in=branches).select_related("branch")
    if not visible.is_all and not visible.branches:
        departments = departments.filter(pk__in=visible.departments)
    return departments.order_by("branch__name", "name")


def _shift_day(first, last):
    """The day a page checks shifts on: today in the range shown, else the
    nearest end of it."""
    return min(max(timezone.localdate(), first), last)


def without_shift(company_id, visible, on, employee_ids=None):
    """People the viewer sees with no shift on ``on``, by department, most
    first: ``[(department name, count)]``.

    Attendance is measured against a shift, so for them no day is worked out
    at all - their scans are kept, and nothing shows until they have one (a
    department shift, a company shift or their own). Call inside the company.
    (2026-10-06: 212 people placed in a department without a shift had
    scanned for weeks with an empty calendar, and nothing said why.)
    """
    from collections import Counter

    from employees.models import EmployeeAssignment
    from scheduling.calendar import WorkCalendar

    placed = people(visible)
    if employee_ids is not None:
        placed = placed.filter(pk__in=employee_ids)
    placements = (
        EmployeeAssignment.objects.filter(employee__in=placed, effective_to__isnull=True)
        .exclude(status__in=["cancelled", "draft"])
        .values_list("employee_id", "department_id", "department__name")
    )
    work = WorkCalendar(company_id, on, on)
    missing, seen = Counter(), set()
    for employee_id, department_id, department in placements:
        if employee_id in seen:
            continue
        seen.add(employee_id)
        if work.shift_for(department_id, on, employee_id) is None:
            missing[department or "No department"] += 1
    return missing.most_common()


def _month_steps(year, month):
    """The previous and next month, for the arrows."""
    previous = (year - 1, 12) if month == 1 else (year, month - 1)
    following = (year + 1, 1) if month == 12 else (year, month + 1)
    return previous, following


@login_required
@require_http_methods(["GET"])
def attendance_calendar(request):
    """One employee's month as a planner-style calendar.

    The page picks the employee; the grid itself is an include so the employee
    panel (A7) can render exactly the same month for whoever is logged in.

    A branch login picks only from people placed in its branches, and the grid
    leaves out days worked in any other branch (A12 part 7).
    """
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    membership, visible = access.view_scope(request.user, company_id)
    year, month = read_month(request.GET)
    # "Jump to date": a picked day sets the month shown (nav arrows still work).
    jump = _parse_day(request.GET.get("date", ""))
    if jump is not None:
        year, month = jump.year, jump.month
    company_tz = membership.company.timezone or "UTC"
    requested = request.GET.get("employee", "").strip()

    with use_company(company_id):
        employees = list(_pickable(visible).order_by("first_name", "last_name"))
        employee = None
        if requested.isdigit():
            employee = next(
                (e for e in employees if e.pk == int(requested)), None
            )
        # Default to somebody rather than an empty screen: a calendar with no
        # employee chosen has nothing to say. Somebody outside the viewer's
        # branches is not in the list, so asking for them falls back too.
        if employee is None and employees:
            employee = employees[0]

    first, last = month_bounds(year, month)
    if employee is not None:
        # Live: bring this person's month up to date before drawing it.
        refresh(company_id, employee_ids=[employee.pk], start=first, end=last)

    with use_company(company_id):
        calendar = (
            month_view.build_month(
                employee=employee, year=year, month=month,
                company_timezone=company_tz,
                today=timezone.localdate(),
                branches=visible,
            )
            if employee is not None
            else None
        )
        has_any_record = access.scope(AttendanceRecord.objects.all(), visible).exists()
        by_hand = counted.notes(company_id, employee.pk, first, last) if employee is not None else []
        no_shift = bool(employee) and bool(
            without_shift(company_id, visible, _shift_day(first, last), [employee.pk]))

    # ?format=pdf: the same person's same month, as the page shows it - same
    # view, so the same permissions and the same branch-limited grid.
    if request.GET.get("format") == "pdf" and calendar is not None:
        from attendance.exports import export_calendar

        return export_calendar(request, membership, employee, calendar, year, month)

    previous, following = _month_steps(year, month)
    try:
        access.fix_scope(request.user, company_id)
        can_edit_month = employee is not None
    except PermissionDenied:
        can_edit_month = False
    return render(request, "attendance/attendance_calendar.html", {
        **month_context(year, month),
        "can_edit_month": can_edit_month,
        "by_hand": by_hand,
        "calendar": calendar,
        "employee": employee,
        "employees": employees,
        "employee_id": str(employee.pk) if employee else "",
        "has_any_record": has_any_record,
        "no_shift": no_shift,
        "can_manage": membership.role in STRUCTURE_ROLES,
        "company_tz": company_tz,
        "previous_year": previous[0], "previous_month": previous[1],
        "next_year": following[0], "next_month": following[1],
    })


@login_required
@require_http_methods(["GET"])
def attendance_now(request):
    """Who is in the office right now, as JSON.

    Polled by the Employees page once a minute. Derived on read from today's
    scans — nothing is stored, so this can be called as often as it likes.

    A branch login gets only people placed in branches where it may view
    employees or attendance; any other id asked for is dropped (A12 part 7).
    """
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    _membership, visible = access.now_scope(request.user, company_id)

    wanted = request.GET.get("employees", "").strip()
    employee_ids = [
        int(value) for value in wanted.split(",") if value.strip().isdigit()
    ] or None
    if not visible.is_all:
        with use_company(company_id):
            allowed = set(people(visible).values_list("pk", flat=True))
        employee_ids = sorted(
            allowed if employee_ids is None else allowed.intersection(employee_ids)
        )
        if not employee_ids:
            # An empty list would read as "everybody" below.
            return JsonResponse({"employees": {}})

    statuses = live_status.statuses_for(company_id, employee_ids=employee_ids)
    return JsonResponse({
        "employees": {
            str(employee_id): status.as_dict()
            for employee_id, status in statuses.items()
        },
    })


@login_required
@require_http_methods(["GET"])
def attendance_day(request, employee_id, on):
    """One day's history, rendered as the panel's contents.

    Returned as a fragment rather than JSON so the timeline is built by the
    template like every other list on the site, and the panel still reads
    correctly if the script does not load.
    """
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    membership, visible = access.view_scope(request.user, company_id)
    company_tz = membership.company.timezone or "UTC"

    day = _parse_day(on)
    if day is None:
        if not visible.is_all:
            raise PermissionDenied("That is not a date.")
    else:
        # Before anything is worked out: a day in another branch is refused.
        access.require_view_day(
            request.user, company_id, employee_id, day, month_view.zone(company_tz)
        )
        refresh(company_id, employee_ids=[employee_id], start=day, end=day)
    may_correct = day is not None and correction_services.may_correct(
        request.user, company_id, employee_id, day
    )

    with use_company(company_id):
        record = (
            AttendanceRecord.objects.select_related("shift", "employee")
            .filter(employee_id=employee_id, work_date=on)
            .first()
        )
        if record is None:
            # Only offer a fix for somebody who is this company's employee: the
            # id comes from the URL.
            return render(request, "attendance/includes/day_panel.html", {
                "on": on, "detail": None,
                "may_correct": (
                    may_correct and Employee.objects.filter(pk=employee_id).exists()
                ),
                "employee_id": employee_id,
            })
        [record] = counted.as_counted(company_id, [record])
        detail = month_view.build_day_detail(
            record=record, company_timezone=company_tz
        )
        detail["employee"] = record.employee
    return render(request, "attendance/includes/day_panel.html", {
        "on": on, "detail": detail,
        "may_correct": may_correct,
        "employee_id": employee_id,
    })


# --------------------------------------------------------------------------
# Fixing a day, and the days waiting for review (plan step N5)
# --------------------------------------------------------------------------

FIX_ACTIONS = {
    "add_scan": AddScanForm,
    "change_status": ChangeStatusForm,
    "accept_review": AcceptReviewForm,
}


def _fix_url(employee_id, day):
    return reverse("attendance:attendance_day_fix", args=[employee_id, day.isoformat()])


def _pickable(branches):
    """Who the pickers offer. Call inside the company.

    Company logins: every employee, as before. A branch login: people placed now
    in its branches. Each carries ``table_code``, their current Employee ID, so
    a picker can be searched by ID as well as by name (2026-10-06).
    """
    if not branches.is_all:
        return people(branches)
    from django.db.models import Subquery

    from organization.access_services import _current_placement

    return Employee.objects.annotate(
        table_code=Subquery(_current_placement().values("employee_code")[:1]))


def _may_see_calendar(user, company_id, employee_id):
    try:
        _membership, visible = access.view_scope(user, company_id)
    except PermissionDenied:
        return False
    if visible.is_all:
        return True
    with use_company(company_id):
        return people(visible).filter(pk=employee_id).exists()


def _parse_day(on):
    import datetime as _dt

    try:
        return _dt.date.fromisoformat(str(on))
    except ValueError:
        return None


@login_required
@require_http_methods(["GET", "POST"])
def attendance_day_fix(request, employee_id, on):
    """One employee-day: what it is now, and the three ways to fix it."""
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    access.fix_scope(request.user, company_id)
    day = _parse_day(on)
    if day is None:
        messages.error(request, "That is not a date.")
        return redirect("attendance:attendance_review")
    # attendance.fix in this day's branch (A12 part 7); the services check again.
    membership = correction_services.require_corrector(
        request.user, company_id, employee_id, day
    )

    with use_company(company_id):
        employee = Employee.objects.filter(pk=employee_id).first()
    if employee is None:
        raise NotInThisCompany("Employee not found in this company.")

    forms = {
        "add_scan": AddScanForm(day=day, prefix="scan"),
        "change_status": ChangeStatusForm(prefix="status"),
        "accept_review": AcceptReviewForm(prefix="accept"),
    }
    if request.method == "POST":
        action = request.POST.get("action", "")
        form_class = FIX_ACTIONS.get(action)
        if form_class is None:
            messages.error(request, "Choose what to fix.")
            return redirect(_fix_url(employee_id, day))
        prefix = {"add_scan": "scan", "change_status": "status", "accept_review": "accept"}[action]
        kwargs = {"day": day} if action == "add_scan" else {}
        form = form_class(request.POST, prefix=prefix, **kwargs)
        forms[action] = form
        if form.is_valid():
            data = form.cleaned_data
            common = {
                "actor": request.user, "company_id": company_id,
                "employee_id": employee_id, "work_date": day, "reason": data["reason"],
            }
            try:
                if action == "add_scan":
                    correction_services.add_scan(at=data["at"], **common)
                    done = "Scan added. The day has been worked out again with it."
                elif action == "change_status":
                    correction_services.change_status(status=data["status"], **common)
                    done = "Status changed. The day now counts as marked."
                else:
                    correction_services.accept_review(**common)
                    done = "Accepted. The day no longer needs a review."
            except ValidationError as exc:
                apply_service_errors(form, exc)
            else:
                messages.success(request, done)
                return redirect(_fix_url(employee_id, day))

    refresh(company_id, employee_ids=[employee_id], start=day, end=day)
    company_tz = membership.company.timezone or "UTC"
    with use_company(company_id):
        record = (
            AttendanceRecord.objects.select_related("shift", "employee")
            .filter(employee_id=employee_id, work_date=day).first()
        )
        detail = (
            month_view.build_day_detail(record=record, company_timezone=company_tz)
            if record is not None else None
        )
    corrections = correction_services.corrections_for_day(company_id, employee_id, day)
    locked = _is_locked(day, locked_ranges(company_id))
    can_change_status = (
        record is not None and not record.is_open and not record.leave_day_id
        and record.attendance_status in correction_services.CORRECTABLE_DAY_STATUSES
    )
    return render(request, "attendance/day_fix.html", {
        "employee": employee,
        "day": day,
        "record": record,
        "detail": detail,
        "forms": forms,
        "corrections": corrections,
        "withdraw_form": WithdrawForm(),
        "company_tz": company_tz,
        "locked": locked,
        "can_change_status": can_change_status,
        "is_rule_check_out": record is not None and record.review_status == "needs_review"
        and correction_services.is_rule_check_out(record),
        "is_open_overtime": record is not None and record.review_status == "needs_review"
        and correction_services.is_open_overtime(record),
        "is_unusual": record is not None and record.review_status == "needs_review"
        and correction_services.is_unusual(record),
        "early_check_out": correction_services.EARLY_CHECK_OUT,
        # The Calendar picks only from people placed in the viewer's branches
        # now, so the link is offered only where it would open this person.
        "calendar_url": (
            reverse("attendance:attendance_calendar")
            + f"?employee={employee_id}&year={day.year}&month={day.month}"
        ) if _may_see_calendar(request.user, company_id, employee_id) else "",
    })


@require_POST
@login_required
def attendance_correction_withdraw(request, pk):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    access.fix_scope(request.user, company_id)
    with use_company(company_id):
        correction = AttendanceCorrection.objects.filter(pk=pk).first()
    if correction is None:
        raise NotInThisCompany("Correction not found in this company.")
    # The corrected day's branch; withdraw() checks again inside its lock.
    correction_services.require_corrector(
        request.user, company_id, correction.employee_id, correction.work_date
    )
    form = WithdrawForm(request.POST)
    form.is_valid()
    try:
        correction_services.withdraw(
            actor=request.user, company_id=company_id, correction_id=pk,
            note=form.cleaned_data.get("note", ""),
        )
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, "Withdrawn. The day has been worked out again without it.")
    return redirect(_fix_url(correction.employee_id, correction.work_date))


@login_required
@require_http_methods(["GET"])
def attendance_review(request):
    """Days that closed without a clear answer and need a person.

    Only days in branches where the viewer may fix attendance (A12 part 7).
    """
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    membership, fixable = access.fix_scope(request.user, company_id)
    # Bring this month and last up to date first: a day that has closed since
    # anybody last looked is exactly the kind that lands here.
    today = timezone.now().astimezone(month_view.zone(membership.company.timezone)).date()
    last_month_start = (today.replace(day=1) - datetime.timedelta(days=1)).replace(day=1)
    refresh(company_id, start=last_month_start, end=today)
    # The project's server-side table: entries, search, sort, pages (2026-09-30).
    with use_company(company_id):
        page = paginate(
            request, correction_services.review_queryset(company_id, fixable),
            search=("employee__first_name", "employee__last_name", "review_reason",
                    "employee_assignment__department__name"),
            order=(("employee__first_name", "employee__last_name"), "work_date",
                   "review_reason", "first_in_at", None),
        )
    return render(request, "attendance/review_list.html", {
        "page": page,
        "total": request.server_table["total"],
        "still_in": access.still_in_for(request.user, company_id),
        "missed_scans_waiting": scan_requests.waiting_count(request.user, company_id),
        "still_in_hours": live_status.STILL_IN_ALERT_MINUTES // 60,
        "rule_check_out": correction_services.RULE_CHECK_OUT,
        "early_check_out": correction_services.EARLY_CHECK_OUT,
        "long_outside": correction_services.LONG_OUTSIDE,
        "open_overtime": correction_services.OPEN_OVERTIME,
        "company_tz": membership.company.timezone or "UTC",
    })
