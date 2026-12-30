from django.urls import path

from payroll import lfa_views, overtime_override_views, paygroup_views, salary_sheet_views, summary_views, views

app_name = "payroll"

urlpatterns = [
    path("", views.payroll_home, name="payroll_home"),
    path("generate/", views.payroll_generate, name="payroll_generate"),
    path("generate/status/", views.generate_status, name="generate_status"),
    # Draft -> submit -> approve (finalise) -> undo; or send a submitted month back.
    path("submit/", views.payroll_submit, name="payroll_submit"),
    path("finalise/", views.payroll_finalise, name="payroll_finalise"),
    path("return/", views.payroll_return, name="payroll_return"),
    path("finalise/undo/", views.payroll_reopen, name="payroll_reopen"),
    path("settings/", views.salary_settings, name="salary_settings"),
    path("settings/overtime/", views.overtime_settings, name="overtime_settings"),
    # The printed salary sheet's own top and foot (2026-12-01).
    path("sheet/", salary_sheet_views.salary_sheet_settings, name="salary_sheet_settings"),
    path("pay-groups/", paygroup_views.pay_groups, name="pay_groups"),
    # Attendance -> Summary: present days set by hand (2026-10-31).
    path("attendance-summary/", summary_views.attendance_summary, name="attendance_summary"),
    path("attendance-summary/<int:employee_id>/", summary_views.summary_person,
         name="attendance_summary_person"),
    path("attendance-summary/<int:employee_id>/save/", summary_views.summary_save,
         name="attendance_summary_save"),
    path("attendance-summary/<int:employee_id>/overtime/", summary_views.summary_overtime,
         name="attendance_summary_overtime"),
    path("attendance-summary/<int:employee_id>/revert/", summary_views.summary_revert,
         name="attendance_summary_revert"),
    # People placed later, counted from an earlier date (2026-12-01).
    path("attendance-summary/count-from/", summary_views.summary_count_from,
         name="attendance_summary_count_from"),
    path("components/", views.component_list, name="component_list"),
    path("components/<int:pk>/edit/", views.component_edit, name="component_edit"),
    path("components/<int:pk>/status/", views.component_status, name="component_status"),
    path("settings/penalties/add/", views.penalty_rule_create, name="penalty_rule_create"),
    path("settings/penalties/<int:pk>/change/", views.penalty_rule_change, name="penalty_rule_change"),
    path("settings/penalties/<int:pk>/stop/", views.penalty_rule_stop, name="penalty_rule_stop"),
    path("penalties/<int:pk>/waive/", views.penalty_waive, name="penalty_waive"),
    path("penalties/<int:pk>/waive/undo/", views.penalty_unwaive, name="penalty_unwaive"),
    path("payslips/<int:pk>/", views.payslip, name="payslip"),
    path("payslips/<int:pk>/overtime/", overtime_override_views.cycle_overtime, name="cycle_overtime"),
    path("payslips/<int:pk>/email/", views.payslip_email, name="payslip_email"),
    path("payslips/<int:pk>/adjustments/add/", views.payslip_adjustment_add, name="payslip_adjustment_add"),
    path("payslips/<int:pk>/corrections/add/", views.payslip_correction_add, name="payslip_correction_add"),
    path("adjustments/<int:pk>/remove/", views.payslip_adjustment_remove, name="payslip_adjustment_remove"),
    path("overtime/", views.overtime_list, name="overtime_list"),
    path("overtime/<int:pk>/", views.overtime_decide, name="overtime_decide"),
    path("overtime/<int:pk>/undo/", views.overtime_undo, name="overtime_undo"),
    # Leave Fare Assistance (2026-09-28).
    path("lfa/settings/", lfa_views.lfa_settings, name="lfa_settings"),
    path("lfa/", lfa_views.lfa_claims, name="lfa_claims"),
    path("lfa/new/", lfa_views.lfa_claim_new, name="lfa_claim_new"),
    path("lfa/<int:pk>/", lfa_views.lfa_claim, name="lfa_claim"),
    path("lfa/<int:pk>/cancel/", lfa_views.lfa_cancel, name="lfa_cancel"),
    path("lfa/<int:pk>/paid/", lfa_views.lfa_paid, name="lfa_paid"),
    path("lfa/<int:pk>/document/", lfa_views.lfa_document, name="lfa_document"),
]
