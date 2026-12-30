"""A8 pages stay under /me/; each service checks its own role and branch scope."""

import datetime
from zoneinfo import ZoneInfo

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Min, Q
from django.shortcuts import get_object_or_404, redirect
from base_template.tables import paginate, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from attendance.live_status import statuses_for
from attendance.models import AttendanceRecord
from attendance.services import recalculate
from common.forms import StyledFormMixin, apply_service_errors
from common.tenant import use_company
from employees.models import EmployeeAssignment
from leaves.forms import RequestLeaveForm, DecideLeaveForm
from leaves.models import LeaveRequest, LeaveType
from leaves import workflow
from leaves.policies import left_for
from payroll import counted


@login_required
@require_http_methods(['GET', 'POST'])
def request_leave(request):
    member = workflow.require_company_membership(request.user, request.company_id)
    with use_company(request.company_id):
        form = RequestLeaveForm(request.POST or None, request.FILES or None,
                                leave_types=LeaveType.objects.filter(status='active'),
                                initial={'pay_type': 'paid', 'duration': 'full_day'})
        if request.method == 'POST' and form.is_valid():
            try:
                values = {key: value for key, value in form.cleaned_data.items()
                          if key != 'document'}
                workflow.submit_request(actor=request.user, company_id=request.company_id,
                                        values=values,
                                        document=form.cleaned_data.get('document'))
            except ValidationError as exc:
                apply_service_errors(form, exc)
            else:
                messages.success(request, 'Leave request submitted for approval.')
                return redirect('me:leave')
        return render(request, 'leaves/request_form.html', {'form': form, 'title': 'Request leave',
                       'submit_label': 'Submit request', 'back_url': 'me:leave'})


@login_required
@require_http_methods(['GET', 'POST'])
def withdraw_leave(request, pk):
    workflow.require_company_membership(request.user, request.company_id)
    with use_company(request.company_id):
        leave = get_object_or_404(LeaveRequest.objects.select_related('employee'),
                                  pk=pk, employee__user=request.user, status='pending')
        segment = leave.segments.select_related('leave_type').get(status='active')
    if request.method == 'POST':
        try:
            workflow.withdraw_request(actor=request.user, company_id=request.company_id, request_id=pk)
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
        else:
            messages.success(request, 'Leave request withdrawn.')
        return redirect('me:leave')
    return render(request, 'leaves/withdraw_form.html', {'leave': leave, 'segment': segment})


@login_required
@require_http_methods(['GET'])
def leave_inbox(request):
    member = workflow.reviewer(request.user, request.company_id)
    status = request.GET.get('status', 'pending')
    if status not in ('pending', 'approved', 'rejected'):
        status = 'pending'
    query = request.GET.get('q', '').strip()[:100]
    with use_company(request.company_id):
        items = workflow.reviewable(member).filter(status=status).select_related(
            'employee', 'submission_assignment__branch').prefetch_related('segments__leave_type')
        if query:
            items = items.filter(Q(employee__first_name__icontains=query) | Q(employee__last_name__icontains=query))
        page = paginate(request, items.annotate(table_date=Min("segments__start_date"), table_type=Min("segments__leave_type__name")).order_by('-submitted_at', '-pk'),
            search=("employee__first_name", "employee__last_name", "submission_assignment__branch__name", "table_type"),
            order=(("employee__first_name", "employee__last_name"), "submission_assignment__branch__name", "table_date", "status", None))
        return render(request, 'leaves/inbox.html', {'page_obj': page, 'status': status, 'q': query})


@login_required
@require_http_methods(['GET', 'POST'])
def leave_decide(request, pk):
    member = workflow.reviewer(request.user, request.company_id)
    with use_company(request.company_id):
        leave = get_object_or_404(workflow.reviewable(member).select_related('employee'), pk=pk)
        segment = leave.segments.select_related('leave_type').get(status='active')
        # Their policy's balance, or the type's days per year (Phase E).
        left = left_for(leave.employee, segment.leave_type, segment.start_date.year)
        form = DecideLeaveForm(request.POST or None, initial={
            'decision': 'approve', 'pay_type': segment.requested_pay_type,
            'pay_percentage': (segment.requested_pay_percentage
                               if segment.requested_pay_type == 'partial' else None)})
        if request.method == 'POST' and form.is_valid():
            try:
                workflow.decide_request(actor=request.user, company_id=request.company_id, request_id=pk,
                                        approve=form.cleaned_data['decision'] == 'approve',
                                        pay_type=form.cleaned_data['pay_type'], reason=form.cleaned_data['reason'],
                                        pay_percentage=form.cleaned_data.get('pay_percentage'))
            except ValidationError as exc:
                apply_service_errors(form, exc)
            else:
                messages.success(request, 'Leave decision saved.')
                return redirect('me:leave_inbox')
        return render(request, 'leaves/request_form.html', {
            'form': form, 'title': 'Review leave request', 'submit_label': 'Save decision',
            'back_url': 'me:leave_inbox', 'leave': leave, 'segment': segment,
            'allowance_left': left,
        })


class BranchAttendanceForm(StyledFormMixin, forms.Form):
    date = forms.DateField(widget=forms.DateInput(attrs={'data-datepicker': '', 'type': 'date'}))
    q = forms.CharField(label='Employee name', required=False, max_length=100)

    def clean_date(self):
        on = self.cleaned_data['date']
        if not 2000 <= on.year <= 2100:
            raise ValidationError('Choose a date from 2000 to 2100.')
        return on


@login_required
@require_http_methods(['GET'])
def branch_attendance(request):
    member = workflow.reviewer(request.user, request.company_id)
    if member.role != 'manager':
        raise PermissionDenied('This page is for branch managers.')
    today = timezone.now().astimezone(ZoneInfo(member.company.timezone or 'UTC')).date()
    params = request.GET.copy()
    if params and 'date' not in params:
        params['date'] = today.isoformat()
    form = BranchAttendanceForm(params or None, initial={'date': today})
    valid = not request.GET or form.is_valid()
    on = form.cleaned_data['date'] if request.GET and valid else today
    query = form.cleaned_data.get('q', '') if request.GET and valid else ''
    rows = []
    page = None
    if valid:
        probe = datetime.datetime.combine(on, datetime.time(12), tzinfo=ZoneInfo(member.company.timezone or 'UTC'))
        with use_company(request.company_id):
            placements = EmployeeAssignment.objects.filter(
                branch_id__in=workflow.branch_ids(member), effective_from__lte=probe,
            ).filter(Q(effective_to__isnull=True) | Q(effective_to__gt=probe)).exclude(
                status__in=['draft', 'cancelled']).select_related('employee', 'branch')
            departments = list(member.allowed_departments.values_list('pk', flat=True))
            if departments:
                placements = placements.filter(department_id__in=departments)
            if query:
                placements = placements.filter(Q(employee__first_name__icontains=query) | Q(employee__last_name__icontains=query))
            page = paginate(request, placements.order_by('employee__first_name', 'employee_id'),
                search=("employee__first_name", "employee__last_name", "employee_code", "branch__name"),
                order=(("employee__first_name", "employee__last_name"), "branch__name", None, None, None))
            ids = [placement.employee_id for placement in page]
            if ids:
                recalculate(request.company_id, start=on, end=on, employee_ids=ids)
            records = {record.employee_id: record for record in AttendanceRecord.objects.filter(
                employee_id__in=ids, work_date=on, branch_id__in=workflow.branch_ids(member))}
            by_hand = counted.changes(request.company_id, on, on, ids) if ids else {}
            records = {pk: day for pk, day in zip(records, counted.merge(records.values(), by_hand))}
            live = statuses_for(request.company_id, employee_ids=ids) if ids and on == today else {}
            rows = [{'placement': p, 'record': records.get(p.employee_id), 'now': live.get(p.employee_id)} for p in page]
    return render(request, 'leaves/branch_attendance.html', {
        'form': form, 'rows': rows, 'page_obj': page, 'on': on, 'q': query,
    })


@login_required
@require_http_methods(['GET'])
def leave_document(request, pk):
    """A leave's document: the employee's own, or for whoever may see or decide
    that leave (leaves.documents.may_open) - never a public file address."""
    import mimetypes

    from django.http import FileResponse, Http404

    from leaves.documents import may_open

    if not request.company_id:
        raise Http404('No company.')
    with use_company(request.company_id):
        leave = get_object_or_404(
            LeaveRequest.objects.select_related('employee', 'submission_assignment'), pk=pk)
        if not may_open(request.user, request.company_id, leave):
            raise PermissionDenied('This document is not yours to open.')
        if not leave.attachment:
            raise Http404('No document.')
        kind = mimetypes.guess_type(leave.attachment.name)[0] or 'application/octet-stream'
        reply = FileResponse(leave.attachment.open('rb'), content_type=kind,
                             filename=leave.attachment_name or None)
    reply['Cache-Control'] = 'private, max-age=300'
    reply['X-Content-Type-Options'] = 'nosniff'
    return reply
