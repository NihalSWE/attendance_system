"""Which company pages a branch manager or a person given access may open (A12 part 3).

Owner, company admin and HR use the company pages as before; nothing here
changes them. An Employee or Branch-manager login is kept on its own pages by
``common.middleware.SelfServiceGate`` — except the pages listed here, which it
opens to anyone holding the listed permission in at least one branch.

**A page is listed only once it limits what it shows to the viewer's
branches.** Opening a page that still shows the whole company would hand a
branch manager every other branch's people, leave or salary. Parts 4–6 of A12
add each area here as it becomes branch-scoped; the sidebar and the My account
page follow this list, so a page appears the moment it is added.
"""

from access_control.branch_access import CODES, can
from base_template.navigation import INVENTORY_REPORT_CODES as REPORT_CODES
from inventory.reports import REPORTS as INVENTORY_REPORTS
from reports.catalogue import REPORTS

# view name -> the branch permission it needs, or a tuple: any one of them.
#: Store & Inventory's page per item type (inventory/urls.py, 2026-10-26).
ITEM_TYPE_PAGES = ("raw_materials", "packaging", "finished_goods", "spare_parts", "general_items")

BRANCH_PAGES = {
    # A12 part 2: who has which access (itself limited to the viewer's branches).
    "organization:access": "access.grant",
    "organization:access_person": "access.grant",
    # A12 part 4: the Employees area. The list shows only your branches' people
    # (pay only where you may see salaries); Create employee offers only your
    # branches; Edit employee opens details, placement and logins for someone
    # in your branch, and pay where you may prepare salary — own shifts and
    # making a branch manager stay with the company.
    "employee_list": "employees.view",
    "organization:employee_create": "employees.edit",
    # Bulk import (Employee ID + Name). Purely additive, and the same permission the
    # one-at-a-time page already asks for: the service checks the chosen branch
    # against employees.edit, so a branch manager imports into their own
    # branch only (the field is locked for them) and nowhere else.
    "organization:employee_import": "employees.edit",
    "organization:employee_import_confirm": "employees.edit",
    "organization:employee_import_demo": "employees.edit",
    "organization:employee_edit": "employees.edit",
    "organization:employee_branch_departments": "employees.edit",
    "organization:employee_department_designations": "employees.edit",
    # Map / Bulk map on the Employees list: the service checks the branch.
    "devices:employee_map": "employees.edit",
    "devices:employee_bulk_map": "employees.edit",
    "devices:employees_send": "employees.edit",
    # A12 part 5: leave and overtime, each limited to your branches. Someone
    # who may record leave also sees the list (that is where Cancel is); the
    # overtime day opens to viewers, and only deciders get its form. Leave
    # types stay the company's. The approval inbox lives under My account.
    "leaves:leave_list": ("leave.view", "leave.record"),
    "leaves:leave_balance_list": ("leave.view", "leave.record"),
    "leaves:leave_record": "leave.record",
    "leaves:leave_cancel": "leave.record",
    "leaves:leave_amend": "leave.record",
    # Ask (2026-11-02): each search limits itself to what the viewer may see
    # with that search's own permission (ask/searches.py).
    "ask:ask": ("attendance.view", "employees.view", "leave.view", "leave.record", "overtime.view",
                "overtime.decide", "salary.view", "salary.prepare"),
    "payroll:overtime_list": ("overtime.view", "overtime.decide"),
    "payroll:overtime_decide": ("overtime.view", "overtime.decide"),
    "payroll:overtime_undo": "overtime.decide",
    # A12 part 6: salary. Salary by month and payslips show the people placed
    # in your branches; Generate rebuilds only their payslips, and bonus or
    # deduction lines need Prepare salary in the payslip's branch. Finalise,
    # Undo finalise, salary settings, penalty rules and waiving a penalty are
    # not listed: they stay with the owner and company admin.
    "payroll:payroll_home": ("salary.view", "salary.prepare"),
    # LFA claims: decided by whoever prepares salary in the branch (payroll.lfa).
    "payroll:lfa_claims": "salary.prepare",
    "payroll:lfa_claim": "salary.prepare",
    "payroll:lfa_claim_new": "salary.prepare",
    "payroll:lfa_cancel": "salary.prepare",
    "payroll:lfa_paid": "salary.prepare",
    "payroll:lfa_document": "salary.prepare",
    "payroll:payroll_generate": "salary.prepare",
    "payroll:generate_status": "salary.prepare",
    # Salary approval (A11): whoever prepares salary submits the month, and
    # can take it back; approving stays with the owner and company admin.
    "payroll:payroll_submit": "salary.prepare",
    "payroll:payroll_return": "salary.prepare",
    "payroll:payslip": ("salary.view", "salary.prepare"),
    "payroll:payslip_email": "salary.prepare",
    "payroll:payslip_adjustment_add": "salary.prepare",
    "payroll:cycle_overtime": "salary.prepare",
    "payroll:payslip_correction_add": "salary.prepare",
    "payroll:payslip_adjustment_remove": "salary.prepare",
    # A12 part 7 (Nihal's N10): attendance and the employee page. The Daily list,
    # Calendar and day panel show only days worked in your branches and pick
    # from their people; the live "Now" answers only for people placed in them.
    # Days to review, Fix a day and Withdraw need Fix attendance in the day's
    # branch, checked again in the services. The employee page hides pay without
    # View salaries there; End employment is refused for someone with more than
    # an Employee login, and for yourself. Devices are not listed: they stay
    # with the owner and company admin.
    "attendance:attendance_list": "attendance.view",
    "attendance:attendance_late": "attendance.view",
    # Entering a missing scan or day for someone (2026-09-26): whoever may
    # see their attendance; the service checks that day's branch.
    "attendance:missed_scan_enter": "attendance.view",
    "attendance:missed_scan_pick": "attendance.view",
    # Reports (2026-09-26): each opens by the rule of the page it reads from.
    **{report.url_name: report.code for report in REPORTS},
    "attendance:attendance_calendar": "attendance.view",
    "attendance:attendance_day": "attendance.view",
    "attendance:attendance_now": ("employees.view", "attendance.view"),
    "attendance:attendance_review": "attendance.fix",
    # Stock waiting for a quality check (2026-11-01): seen with the stock;
    # deciding needs purchase.qc, checked by inventory/qc.py.
    "inventory:qc": "inventory.view",
    "inventory:qc_decide": ("purchase.qc",),
    # Present days set by hand (2026-10-31): the service also refuses a head
    # of department, who fixes days but not a period's count.
    "payroll:attendance_summary": "attendance.fix",
    "payroll:attendance_summary_person": "attendance.fix",
    "payroll:attendance_summary_save": "attendance.fix",
    "payroll:attendance_summary_revert": "attendance.fix",
    # Overtime hours are pay: the service also asks for "prepare salary" in the branch.
    "payroll:attendance_summary_overtime": "attendance.fix",
    "attendance:attendance_day_fix": "attendance.fix",
    "attendance:attendance_correction_withdraw": "attendance.fix",
    # N11: missed scans employees report, for whoever may fix the day's branch.
    "attendance:missed_scan_list": "attendance.fix",
    "attendance:missed_scan_decide": "attendance.fix",
    "organization:employee_detail": "employees.view",
    "organization:employee_end": "employees.edit",
    # The profile (2026-09-26): the photo to whoever may see the person; the
    # changes to whoever may edit them, as Edit employee.
    "organization:employee_photo": "employees.view",
    "organization:employee_photo_change": "employees.edit",
    "organization:employee_personal": "employees.edit",
    "organization:employee_profile_edit": "employees.edit",
    "organization:employee_line_manager": "employees.edit",
    "organization:employee_education_add": "employees.edit",
    "organization:employee_education_edit": "employees.edit",
    "organization:employee_education_remove": "employees.edit",
    "organization:employee_document_add": "employees.edit",
    "organization:employee_document": "employees.view",
    "organization:employee_document_remove": "employees.edit",
    "organization:employee_device_permission": "employees.edit",
    "organization:employee_leave": ("employees.view", "leave.record"),
    "organization:employee_late": ("employees.view", "attendance.fix"),
    # The owner, admin or HR only (leaves.policies.BALANCE_ROLES): the
    # service decides.
    "organization:employee_leave_policy": "employees.view",
    "organization:employee_leave_adjust": "employees.view",
    "organization:employee_active": "employees.edit",
    "organization:employee_overtime": ("employees.edit", "overtime.decide"),
    "organization:employee_reports": "employees.edit",
    "organization:employee_report_visibility": "employees.edit",
    # Store & Inventory (docs/inventory/00-PLAN.md): a store keeper is usually
    # an Employee login given access. Every page also needs the company to
    # have the module; stock and stores show only the viewer's branches, and
    # the services check each store's branch again. Settings are not listed.
    **{f"inventory:{key}": "inventory.view"
       for key in ("home", "stock", "item_detail", "units", "categories", "items", "stores",
                   "bins", "suppliers", "customers", "opening", "opening_detail",
                   *ITEM_TYPE_PAGES)},
    **{f"inventory:{key}_{action}": "inventory.items"
       for key in ("units", "categories", "items", "stores", "bins", "suppliers", "customers",
                   *ITEM_TYPE_PAGES)
       for action in ("edit", "status")},
    **{f"inventory:{key}_delete": "inventory.items" for key in ("items", "stores", *ITEM_TYPE_PAGES)},
    # The redesigned pages (2026-10-27, plan §15 phases 4-5): Start here,
    # Materials, Products and their pages to viewers; saving an item to
    # "Set up items"; the cost rates to "Set up BOMs (recipes)".
    **{f"inventory:{key}": "inventory.view"
       for key in ("start", "materials", "material", "products", "product")},
    "inventory:item_save": "inventory.items",
    "inventory:item_price": "inventory.items",
    "inventory:bottle_size_add": "inventory.items",
    **{f"inventory:{name}": ("inventory.view", "inventory.warranty") for name in ("warranty", "serial_lookup")},
    **{f"inventory:{name}": "inventory.warranty"
       for name in ("claim_save", "serials_add", "serials_deliver", "serial_labels")},
    "production:plan": "production.plan",
    "inventory:stock_in": ("inventory.view", "purchase.receive", "inventory.adjust"),
    "inventory:stock_in_new": ("purchase.receive", "inventory.adjust", "sales.deliver"),
    "inventory:stock_now": "inventory.view",
    "inventory:moves": ("inventory.view", "inventory.transfer"),
    "inventory:move_new": "inventory.transfer",
    "inventory:move_receive": "inventory.transfer",
    "inventory:sales": ("inventory.view", "sales.order", "sales.deliver", "sales.invoice"),
    "inventory:sale_new": "sales.order",
    **{f"production:{name}": ("inventory.view", "production.plan", "production.execute")
       for name in ("runs", "run")},
    **{f"production:{name}": "production.execute" for name in ("run_start", "run_finish", "run_action")},
    **{f"production:{name}": "production.bom"
       for name in ("cost_rates", "cost_rate_save", "cost_rate_status", "cost_line_add",
                    "cost_line_remove")},
    "inventory:standard_units": "inventory.items",
    "inventory:pack_unit_add": "inventory.items",
    "inventory:pack_unit_remove": "inventory.items",
    "inventory:import": ("inventory.items", "inventory.adjust"),
    "inventory:import_confirm": ("inventory.items", "inventory.adjust"),
    "inventory:import_template": ("inventory.items", "inventory.adjust"),
    "inventory:opening_line_add": "inventory.adjust",
    "inventory:opening_line_remove": "inventory.adjust",
    "inventory:opening_cancel": "inventory.adjust",
    "inventory:opening_post": "inventory.adjust_approve",
    "inventory:opening_reverse": "inventory.adjust_approve",
    # Phase 2: labels and scanning. The register and the Scan page to viewers;
    # printing and voiding to "Print and reprint labels" (the services check
    # the store's branch for bin and package labels).
    "inventory:labels": "inventory.view",
    "inventory:scan": "inventory.view",
    "inventory:scan_lookup": "inventory.view",
    **{f"inventory:{key}": "inventory.labels"
       for key in ("label_print", "label_void", "bin_labels_print", "item_label_print",
                   "package_labels", "batch_label_print")},
    # Phase 6: sales. Every page opens to anyone who may view stock or take
    # part; the services check the order's store branch and the exact
    # permission (order, confirm, deliver, invoice).
    **{f"sales:{name}": ("inventory.view", "sales.order", "sales.approve", "sales.deliver", "sales.invoice")
       for name in ("price_lists", "price_list_detail", "price_list_edit", "price_list_delete", "price_edit",
                    "price_remove", "orders", "order_detail",
                    "order_line_add", "order_line_remove", "order_action", "deliveries", "delivery_detail",
                    "delivery_line_add", "delivery_line_remove", "delivery_scan", "delivery_pdf",
                    "delivery_action", "invoices", "invoice_detail", "invoice_pdf", "invoice_action",
                    "returns", "return_detail", "return_line_add", "return_line_remove", "return_action")},
    # A finished good's Materials card (2026-10-26): "Set up BOMs (recipes)".
    **{f"production:{name}": "production.bom"
       for name in ("recipe_batch", "recipe_add", "recipe_remove")},
    # Phase 5: production. Every page opens to anyone who may view stock or
    # take part; the services check the finished-goods store's branch and the
    # exact permission (BOMs, planning, running, QC).
    **{f"production:{name}": ("inventory.view", "production.bom", "production.plan", "production.execute", "purchase.qc")
       for name in ("boms", "bom_detail", "bom_line_add", "bom_line_remove", "bom_action", "orders",
                    "order_detail", "order_output", "order_labels", "order_action", "consumption_detail",
                    "consumption_line_add", "consumption_line_remove", "consumption_scan",
                    "consumption_action", "report")},
    # Phase 10: going live - the checklist to whoever enters or approves the
    # count; count sheets to who enters it; the comparison to viewers; the
    # opening stock's labels to "Print and reprint labels".
    "inventory:golive": ("inventory.adjust", "inventory.adjust_approve"),
    "inventory:golive_count_sheet": "inventory.adjust",
    "inventory:golive_compare": ("inventory.view", "inventory.adjust", "inventory.adjust_approve"),
    "inventory:opening_labels": "inventory.labels",
    # Phase 8: the AI order inbox to whoever enters or confirms sales orders
    # (the services check again; confirming needs "Confirm sales orders" in
    # the order's branch). Its settings are the owner's and admin's: not listed.
    **{f"ai_assistant:{name}": ("sales.order", "sales.approve") for name in ("inbox", "message", "message_action")},
    # Phase 7: the dashboard to viewers; each report to the permissions it
    # names (any one), month-end close to "Close a stock month".
    "inventory:dashboard": "inventory.view",
    "inventory:reports": ("inventory.view", "inventory.valuation", *REPORT_CODES),
    **{report.url_name: report.code for report in INVENTORY_REPORTS},
    "inventory:period_close": "inventory.period_close",
    "inventory:period_reopen": "inventory.period_close",
    # Phase 4: store operations. Every page opens to anyone who may view stock
    # or take part; each service checks the document's store branch and the
    # exact permission (issue, approve, transfer, adjust, approve adjustments).
    **{f"inventory:{name}": ("inventory.view", "inventory.issue", "inventory.issue_approve", "inventory.transfer", "inventory.adjust", "inventory.adjust_approve")
       for name in ("store_list", "store_detail", "store_line_add", "store_line_remove", "store_scan",
                    "store_action", "transfer_receive", "count_save",
                    *(f"store_{key}" for key in ("requisitions", "issues", "returns", "transfers",
                                                 "adjustments", "counts")),
                    *(f"store_{key}_detail" for key in ("requisitions", "issues", "returns", "transfers",
                                                        "adjustments", "counts")))},
    # Phase 3: purchase. Every page opens to anyone holding a purchase
    # permission (or viewing stock); each service checks the document's
    # branch and the exact permission again.
    **{f"purchasing:{name}": ("inventory.view", "purchase.request", "purchase.approve", "purchase.order", "purchase.receive", "purchase.qc")
       for name in ("requisitions", "requisition_detail", "requisition_line_add",
                    "requisition_line_remove", "requisition_submit", "requisition_decide",
                    "requisition_cancel", "orders", "order_from_requisitions", "order_detail",
                    "order_line_add", "order_line_remove", "order_pdf", "order_email",
                    "order_action", "receipts", "receipt_detail", "receipt_line_add",
                    "receipt_line_remove", "receipt_labels", "receipt_costs", "receipt_action", "qc", "qc_record",
                    "returns", "return_detail", "return_line_add", "return_line_remove",
                    "return_action")},
}


def _codes(view_name):
    codes = BRANCH_PAGES.get(view_name, ())
    return (codes,) if isinstance(codes, str) else codes


def may_open(user, company_id, view_name):
    """True when ``view_name`` is a branch page and ``user`` holds its permission somewhere."""
    return any(can(user, company_id, code) for code in _codes(view_name))


def held_codes(user, company_id):
    """The branch permissions ``user`` holds in at least one branch."""
    return {code for code in CODES if can(user, company_id, code)}


def opener(user, company_id):
    """A cached ``may_open`` for one request (the sidebar asks per menu entry)."""
    held = held_codes(user, company_id)

    def allowed(view_name):
        return any(code in held for code in _codes(view_name))

    return allowed
