# Attendance implementation status

> **2026-09-15 transfer update:** Read [CLAUDE_HANDOFF_2026-09-15.md](CLAUDE_HANDOFF_2026-09-15.md) first. Ajay disputes the A15 completion report; main attendance/device table conversions remain unfinished under N9. Claude must review and report done/pending/disputed work before implementing anything. Older completion and next-step claims below are historical, not acceptance.


## Platform corrections — 2026-09-07

User feedback corrected the onboarding contract. Read [UI_AND_ONBOARDING_CONVENTIONS.md](UI_AND_ONBOARDING_CONVENTIONS.md) and [PLATFORM_IMPLEMENTATION.md](PLATFORM_IMPLEMENTATION.md). Implemented one current master administrator per company with backend/database uniqueness, account editing, generated string codes/slugs, Bangladesh defaults, scoped Django admin forms, explicit `/platform/companies/`, centered responsive pages and readable four-space templates. No new environment variables. Existing data preserved; only the two shared demo memberships were ended with explicit user approval and audit entries. Full suite: 131 tests passed; the strengthened settings-admin valid-POST check also passed in the seven-test focused rerun. Browser creation/admin/feature flows and screenshots checked at 1440/768/375px. P1 remains in progress: next is company organization/scheduling writes and scoped authorization, then employee lifecycle pages. This supersedes earlier existing-account/role-picker examples.


## Table naming decision — 2026-09-08

Physical table names are now set explicitly with `Meta.db_table`, separately from
Django model names and app labels (which stay chosen for code readability).
`leaves`, `attendance` and `payroll` models all use the **`payroll_`** table
prefix, with the model name in snake_case: `LeaveType` -> `payroll_leave_type`,
`AttendanceRecord` -> `payroll_attendance_record`, `PayrollRun` -> `payroll_run`
(never double-prefixed). Model class names are unchanged - `LeaveType`, not
`PayrollLeaveType`. Company, branch and employee tables keep their own app
prefix because they are shared infrastructure used by every future module
(HR, Accounting), not payroll artifacts.

Applied to the 48 models in `leaves`, `attendance` and `payroll` that are **not
yet implemented**, so no table rename is required — the same free-rename window
used for `workforce` -> `employees`. `docs/scripts/build_schema.cjs` implements
the rule and the schema artifacts were regenerated: 83 models / 88 tables /
1,615 columns / 453 FKs unchanged, 49 tables now `payroll_` prefixed, **no
duplicate table names**.

Two already-migrated tables were deliberately **not** renamed:
`employees_employeecompensation` (8 rows) and
`scheduling_companyattendancesettings` (3 rows). Compensation is dated employment
history that payroll reads rather than a payroll artifact, and attendance
settings are policy configuration rather than attendance records. Renaming either
needs an explicit `AlterModelTable` migration and a deliberate decision — open
question for the lead.

`tenants.Feature` now uses `db_table = "module"` (migration
`tenants.0005_alter_feature_table`, applied). Pure `AlterModelTable`: the model is
still `Feature`, its three rows (`leave`, `attendance`, `payroll`) are unchanged,
and the 4 CompanyFeature grants plus 7 AccessPermission FKs are intact. Table
names serve the client's vocabulary; the backend structure stays whatever suits
the project. 131 tests still pass.

Device tables (`devices_*`) are unaffected, so the parallel device workstream
needs no change.

## Branch write flow — 2026-09-08

First company-administrator write workflow. `organization/services.py` holds the
authorization and the writes (`require_company_membership`,
`require_structure_manager`, `visible_branches`, `assert_branch_in_scope`,
`get_branch_for_edit`, `create_branch`, `update_branch`, `set_branch_status`);
`organization/{forms,views,urls}.py` and `organization/templates/organization/`
provide the UI. `auditlog.services.record_company_event` records a company
actor (USER + membership) as distinct from the platform owner.

Enforced on every write: active membership, role (owner/company_admin only),
branch row scope re-checked against submitted ids, and a field whitelist so a
crafted POST cannot reach an unexposed column. Each write shares one transaction
with its audit row. Exactly one active default branch per company is maintained
by demoting the previous one; the default branch cannot be retired; retiring
never deletes.

Controls corrected after review: native selects now draw our own chevron
(`appearance:none` plus currentColor gradients - no hex, no SVG file), and a
custom date picker / date-range picker was built from `design_reference/`
(`datepicker.css`, `datepicker.js`) replacing raw `input type=date`. Select2 was
already themed in `vendor-controls.css` and wired in `forms.js`.
`Branch.device_attendance_scope_override` was REMOVED from the branch form - it
is device-domain configuration, has no company default to override yet, and
belongs with attendance/device settings. The model field and service whitelist
keep it.

Known limitation: branch row scoping is currently unreachable in practice,
because `uniq_current_company_administrator` allows only one non-ended
owner/company_admin per company and only those roles may manage structure. The
enforcement is in place for when more roles gain structure rights.

147 tests pass on PostgreSQL (16 new), `check` clean, no migration drift, no new
migrations, no new environment variables.

## Root-owned department/designation catalogue — 2026-09-09

Ownership decision, taken by the user: **Department and Designation move under
root control. No company may write to those tables.** DeviceVendor stays root-
owned as already planned.

Why this needed more than a flag. Both models carried company-specific columns —
`Department.branch`, `Designation.department`, `Designation.parent` — and five
other models pointed at them (`EmployeeAssignment.department/designation`,
`DepartmentShift.department`, `DesignationPermission.designation`,
`EmployeePermissionOverride.allowed_departments`,
`CompanyMembership.allowed_departments`). A single global row cannot hold one
company's branch or one company's shift pattern, so the catalogue could not
simply lose its `company_id`; the company-specific half had to move somewhere.

Shape now built:

- `organization.Department` / `organization.Designation` — root-owned global
  catalogues, no `company` column, globally unique names.
- `organization.CompanyDepartment` — tenant; branch + catalogue department +
  nullable `head` (an Employee). Unique `(branch, department)`.
- `organization.CompanyDesignation` — tenant; company department + catalogue
  title. Unique `(company_department, designation)`.
- All five FKs above now point at the adoption rows. `code`/`name` are read
  through to the catalogue and are NOT stored on the adoption row, so they
  cannot drift.

Access model changed with it, at the user's instruction ("i don't need the
designation hierarchy"):

- `Designation.parent` and `hierarchy_level` removed, and with them the
  parent-chain ceiling walk in `DesignationPermission.clean()`.
- New `access_control.DepartmentPermission` — the department is now the unit of
  delegation. A DENIED rule there is a hard ceiling that neither a title rule
  nor an individual grant can lift; an ALLOWED rule is the floor everyone in the
  department gets. `has_permission()` resolution is now
  feature -> department ceiling -> employee override -> designation ->
  department floor -> deny.
- `EmployeePermissionOverride.clean()` gained the same ceiling check, because
  `CompanyDepartment.head` is meant to administer their own people — without it,
  a head could grant themselves anything.

Migrations, in the order they must run: `organization.0002` creates the adoption
rows and fills them from existing data; `employees.0002`, `scheduling.0002`,
`access_control.0002` and `accounts.0005` repoint their FKs (add / backfill /
drop / rename, because the new rows have different primary keys);
`organization.0003` collapses duplicate catalogue rows across companies and
strips `company`/`branch`/`parent`/`hierarchy_level`. `0003` runs last on
purpose: the old columns are the only source of truth for who adopted what.

Two bugs the migration test caught that the ordinary suite could not. The suite
builds an empty database, so it exercises every schema step and none of the
`RunPython` bodies. `organization/tests_migrations.py` rewinds to the
tenant-owned world, writes two companies that each created their own "Software"
department containing their own "Manager", and rolls forward. It failed twice:
`Designation.parent` is PROTECT, so merged-away titles could not be deleted
while another title still named them as a parent; and PostgreSQL refuses to
ALTER a table with pending deferred FK trigger events, which the deletes queue.
Fixes: null the parent chain before collapsing, and `SET CONSTRAINTS ALL
IMMEDIATE` before the schema operations in the same transaction.

Also: new multi-word tables follow the documented snake_case rule
(`organization_company_department`, `organization_company_designation`,
`access_control_department_permission`). Pre-existing run-together names
(`scheduling_departmentshift`, `access_control_designationpermission`,
`employees_employeeassignment`) were left alone and the exception is now written
down in MODEL_FIELD_DICTIONARY.md rather than left as an undocumented
inconsistency.

Inventory moves from 83 models / 88 tables to **86 models / 91 tables /
1,639 columns / 465 FKs**. Schema artifacts regenerated with
`node docs/scripts/build_schema.cjs`; `verify_schema.cjs` passes. The previous
schema documents, and the whole project as it stood before this change, are on
the `department_designation_relation_companywise` branch at commit a5f59f9.

164 tests pass on PostgreSQL (17 new: 11 organization/access_control behaviour,
6 migration), `check` clean, `makemigrations --check` reports no drift, no new
environment variables. **Not yet applied to the development database** — the
user runs `migrate`.

## Designations are independent of departments — 2026-09-12

**Correction of the 2026-09-09 catalogue change.** Ajay's instruction was that
root keeps departments and designations as **two separate lists**, and each
company decides which designations go under which of its departments — the
backup branch was named `department_designation_relation_companywise` for
exactly that reason. The 2026-09-09 change kept the old `Designation.department`
foreign key on the root catalogue, which made the relation root-wise: root had
to create "HR Manager" and "Sales Manager" separately, and no company could put a
designation under a department of its own choosing. That was carried over from
the old model without being checked against the instruction, and it was then
written into Nihal's task prompt as intended behaviour, so his root and company
screens were built to enforce it.

Corrected design, now reflected in `docs/MODEL_FIELD_DICTIONARY.md` §8/§85,
`docs/DATABASE_SCHEMA.md` rows 8/85, `docs/DATABASE_MODEL_PLAN.md` §8/§85 and the
regenerated schema artifacts:

```
Department          root     code, name
Designation         root     code, name          <- no department
CompanyDepartment   company  branch + department (+ head)
CompanyDesignation  company  company_department + designation   <- the relation
```

`CompanyDesignation` already existed and already was the company-wise relation;
the only structural error was the root foreign key and the rules built on it.

Also recorded: a **vocabulary rule** in `docs/UI_AND_ONBOARDING_CONVENTIONS.md`.
Nihal's screens used "Hire an employee", "job title", "adopt a department" and
"catalogue". This portal creates and edits employees; it does not hire. The UI
says **Create employee / Edit employee**, **Designation**, **Add department /
Assign designations**, and never "catalogue" on company screens.

**Status: merged.** Nihal made the code change on
`feature/organisation-catalogue-ui` (commit 2852d07) and it was merged into
`feature/company-org-setup` after review:

- `organization/0004_designation_independent_of_department` — additive and
  reversible. Removes `Designation.department` and the per-department unique
  constraints, merges designations that differed only by department
  (case- and spacing-insensitive), repoints every company placement at the
  survivor, suffixes colliding codes (`MGR`, `MGR-2`), and settles deferred
  constraints before the ALTERs.
- Removed everything the old rule required: `CompanyDesignation.clean()`, the
  department filter on the company's designation multiselect, the
  `department_titles` endpoint and `adoption.js`.
- `tests_migrations.py` now migrates to the graph's leaf nodes and asserts the
  final state: one "Manager" row, every company placement resolving to it,
  globally unique codes.
- Wording applied everywhere a person reads it, per the vocabulary table in
  `UI_AND_ONBOARDING_CONVENTIONS.md`. The `hire_*` modules, templates, script,
  tests and URLs became `employee_*`, and `employees.services.hire_employee`
  became `create_employee`. Root screens moved from `/platform/catalogue/...`
  to `/platform/departments/` and `/platform/designations/`. Internal names
  (`CompanyDepartment`, `CompanyDesignation`, `adoption_*`, `catalogue_*`) are
  unchanged because nobody reads them on screen.
- The root designation usage table gained a Department column, because a
  company using one designation under two of its departments otherwise showed
  as two identical rows.

Review found one edit to an already-applied migration
(`access_control/0002`) — docstring wording only, no operation changed, so it
is safe. His branch notes were written to a new repo-root `PHASE_STATUS.md`
because he had been told not to edit `docs/`; they are folded into this entry
and that file is removed.

**Wording still open** — raised by Nihal, none blocking, for Ajay to decide:

1. **"Platform lists"** as the breadcrumb on the root department/designation
   forms — the only phrase found for "the two root lists together".
2. **"Add a department"** means different things on the two surfaces: root
   *creates* a name for everyone, a company *starts using* one in a branch. The
   company one could become "Use a department here" if it reads ambiguous.
3. **"Used by"** on the root lists counts company placements, so one company
   using Manager under two departments counts as 2. If it should mean "how many
   companies", the annotation needs to count distinct companies instead.

Schema artifacts regenerated: 86 models / 91 tables / **1,638 columns / 464
FKs** (one column and one foreign key fewer). `verify_schema.cjs` passes.

## Salary fast-track — 2026-09-12

**Decision (Ajay):** salary generation is needed today. The original flow is
**reordered, not cut** — in Ajay's words, *"nothing will be removed from the
original flow; we will implement all these that we are skipping today"*.

A thin slice of four phases is built first, in this order, each on the real
dictionary models so later work extends them additively rather than replacing
them:

| Step | What | Status |
|---|---|---|
| 1 | Schedules: shifts, company attendance settings (single company shift), weekly off days, holidays | **Done** — see below |
| 2 | Leave, thin slice: leave types; company admin records approved full-day leave, paid or unpaid | **Done** — see below |
| 3 | Attendance calculation from device punches: present / half day / absent / weekly off / holiday / paid leave / unpaid leave; monthly calculate + review list | **Done** — see below |
| 4 | Basic salary: generate a month (draft, regenerable), one record per employee with lines, payslip | **Done** — see below |

**Formula agreed (defaults, 2026-09-12):**

- Monthly staff: base − (absent days + unpaid-leave days) × base ÷ 30. Weekly
  offs, holidays and paid leave are not deducted.
- Daily staff: rate × days present; a half day counts as 0.5. Weekly offs and
  holidays are not paid.
- Hourly staff: rate × hours worked.
- Days before the employee's joining date are not counted at all.

**Keep payroll runs as draft** until full leave and the payroll correction path
exist. A finalised run is immutable by design, and today's rules are
deliberately incomplete.

### Step 1 — Schedules (done 2026-09-12)

The scheduling tables already existed from P1; this adds the screens and
services. New: `scheduling/services.py`, `forms.py`, `views.py`, `urls.py` and
`templates/scheduling/` (overview, shared form, holiday list, holiday cancel),
mounted at `/schedules/`. The sidebar "Schedules" link, previously a dead `#`,
now points there.

- **Shifts:** code, name, start/end (24-hour text `HH:MM` — no native time
  control), night-shift tick, "late after" grace, full-day and half-day minimum
  minutes. Shift length is **derived** from start and end, never typed.
  Deactivate, never delete; the company shift cannot be deactivated.
- **Attendance settings:** choose the company shift and what a missing punch
  means. Saving switches the company to single-shift mode — onboarding leaves
  it in department mode because no shift exists yet — and bumps
  `settings_version`. The overview warns *"Attendance cannot be calculated
  yet"* until a company shift is chosen.
- **Weekly off days:** company-wide or per branch, paid or unpaid, from a date.
  Stopped with an end date, never deleted, so past months keep them.
- **Holidays:** full-date, company-wide or per branch, paid or unpaid; list by
  year with pagination; cancel keeps the record.
- Every write: owner/company-admin only, field whitelist, branch scope
  re-checked, one transaction with an audit row. Duplicate weekday or holiday
  date gives a readable field error instead of a constraint name.

Two existing bugs in `Shift.clean()` fixed (no migration — `clean()` only):
it compared start and end times without checking they existed, and it blamed
the break field for a zero or negative shift length. Either made any form that
rejected a time crash with a 500 instead of showing the field error.

31 new tests (`scheduling/tests_screens.py`), including a real request to every
page. Full suite: **407 tests pass** on PostgreSQL; `check` clean; no migration
drift; no new environment variables. Browser check at 1440/768/375 is still pending — it needs a signed-in
company administrator.

### Fixes from Ajay's review (2026-09-12)

- **Every calendar closed when a month or year was picked.** The month/year
  dropdowns are custom selects whose option list is moved to `<body>`, so the
  calendar read a click on a month as a click outside and closed. Fixed in
  `datepicker.js`, which every date field on the site uses. Escape inside an
  open list now closes only the list; the check runs in the capture phase
  because `customselect.js` loads first. Custom dropdowns also open scrolled to
  the selected option — the year list used to open at 1946. Verified in a
  browser.
- **Weekly off days: several at once.** The Day dropdown became seven day
  buttons, Saturday first (Ajay's choice). `add_weekly_offs` stores one rule per
  selected day in one all-or-nothing transaction, and a clash names the day
  already off. New `.day-picker` component in `components.css`: real checkboxes,
  visually hidden but focusable, with the calendar's filled-ink selected style.
  Checked at desktop and 375px. 36 scheduling tests pass.

### Step 2 — Leave, thin slice (done 2026-09-12)

New in the `leaves` app: models, migration `leaves/0001_initial`, services,
forms, views, URLs and templates, mounted at `/leave/`. The sidebar "Leave"
link, previously a dead `#`, now points there.

- **Models** use the dictionary's names and fields (§39, §46–48), today's
  subset only: `LeaveType`, `LeaveRequest`, `LeaveRequestSegment`, `LeaveDay`.
  Tables follow the payroll-family rule: `payroll_leave_type`,
  `payroll_leave_request`, `payroll_leave_request_segment`,
  `payroll_leave_day`.
- **Paid or unpaid is chosen per leave, not per type** — the design has the
  approver decide pay, so a leave type carries no paid flag.
- **Record leave**: employee, leave type, from–to (one range control), paid or
  unpaid, reason. Recorded as already approved. The service expands the range
  into one `LeaveDay` per **working** day: weekly offs and holidays inside the
  range are skipped and noted on the request, so a Thursday–Saturday unpaid
  leave with Friday off costs two days. Each day stores the shift window and
  minutes it covers and a pay percentage (100 or 0).
- Refused with a readable message: overlap with existing leave (names the
  dates), before joining or after leaving, no placement on a date, a range with
  no working day, an inactive leave type, no company shift chosen yet.
- **Cancel** keeps the leave on record; its days become cancelled and the same
  dates can be recorded again.
- **Leave types**: list, add, edit, activate/deactivate.
- `scheduling/calendar.py` — new shared `WorkCalendar`: for a branch and date,
  working day / weekly off / holiday. Leave uses it now; attendance will too.
- `common/forms.py` — `apply_service_errors` moved here from the schedule views
  so every app puts a service's error on the right field the same way.

**Another calendar bug found while testing, fixed in `datepicker.js`:** the
date-range picker closed after its first date, so an end date could never be
picked. Clicking a day redraws the grid and removes the clicked button, so the
outside-click check found it "outside". Outside clicks are now judged by the
click's recorded path. Report-style quick ranges ("Last 30 days") are switched
off on the leave field with `data-presets="none"`. Verified in a browser:
17 → 19 September writes both dates.

18 new tests (`leaves/tests_leave.py`), all passing.

### Steps 3 and 4 — Attendance and basic salary (done 2026-09-12)

**Attendance** (`attendance` app, `/attendance/`): `AttendanceRecord`
(dictionary §34 subset, table `payroll_attendance_record`), one per employee
per day. `calculate_attendance` reads authorized, non-duplicate device punches
inside the shift's attendance window, approved `LeaveDay`s and the
`WorkCalendar`:

- leave → *Leave*, payable by its pay percentage
- holiday / weekly off → payable if marked paid
- IN and OUT → *Present* (≥ full-day minutes), *Half day* (≥ half-day
  minutes) or *Absent*; late minutes after the grace are recorded
- IN only → *Incomplete*, counted as present and flagged, when the company's
  missing-punch setting is "review required"; *Absent* when it is "treat as
  absent"
- no punch → *Absent*

Recalculating replaces the month. The attendance page lists every day with
filters, and has a Calculate button.

**Basic salary** (`payroll` app, `/salary/`): `PayrollPeriod`, `PayrollRun`,
`PayrollRecord`, `PayrollLine` (dictionary §60–62, §65 subset; tables
`payroll_period`, `payroll_run`, `payroll_record`, `payroll_line`).
**Generate** recalculates the month's attendance, then writes one draft record
per employee. `calculate_pay` is pure and applies the agreed formula: monthly
base − (absent + unpaid leave + ½ per half day + unpaid off days) × base ÷ 30;
daily rate × payable working days; hourly rate × hours worked plus paid leave
hours. It never goes below zero. The rate is the compensation in force at
month end. Runs stay **draft** and can be regenerated. Each employee has a
**payslip** with earnings, deductions, net pay and the month's attendance
counts, printable from the browser.

**Demo punches** for development: `python manage.py seed_demo_punches
--company <code> [--month YYYY-MM]` registers a clearly labelled simulated
device, enrols the company's employees, and sends a repeatable month of
punches (on time, late, half day, absent, one missing OUT) through the real
parser and `ingest()` pipeline. DEBUG only unless `--force`.

7 new tests (`payroll/tests_basic.py`): the formula for each pay basis, and
punches → attendance → salary end to end. The full suite was not run, at
Ajay's instruction, until salary works; it is the gate before `main`.

### Department shifts (added 2026-09-12, at Ajay's direction)

The fast-track had put every employee on one company shift. Ajay's flow is that
**a shift is assigned to a department and every employee in it gets that shift
automatically**; only the employee-level override waits.

- Attendance settings offer **Shifts per department** or **One shift for the
  company** again (saving no longer forces single-shift mode). In department
  mode the company shift is optional and covers any department without its own.
- **Set department shift** (Schedules): department, shift, from a date. A change
  closes the department's previous shift the day the new one starts — nothing
  deleted, so past months keep the shift they were worked on. The same start
  date replaces; a date before an existing later change is refused.
- The Schedules page lists every department with the shift it works today, or
  "Company shift" / "No shift", and warns when a department has nothing to be
  measured against.
- `WorkCalendar.shift_for(department, date)` is the single place that decides
  the shift. Attendance, leave and the demo punches all use it, so an employee
  is measured against their own department's shift for each day.

Felna Tech is still in single-shift mode (set earlier today so its attendance
could be calculated); switching it to per-department is a settings change in
the UI.

### Skipped today — must be built and connected to salary

This is the authoritative list. Nothing on it is dropped; each item says how it
connects back. **Every row is placed in a step of the 2026-09-13 plan below**
(the "Covers" column there says which).

| Skipped | Effect on today's salary until built | Connects back into |
|---|---|---|
| **Full leave (P2):** employee requests, approval step, half-day and hourly leave, partial pay, leave policies and policy versions, balances/entitlements and the balance ledger, attachments, withdrawal, amendment (cancel exists) | Only admin-recorded, pre-approved full-day leave counts | Attendance day status → payroll deductions |
| Leave fields not built yet: `policy_version`, `original_request`/`supersedes`, `current_approval_stage` (request); `original_segment` (segment); `policy_type_rule`, `entitlement`, `supersedes` (leave day) | None until policies, balances and amendment exist | Additive migrations on the same tables |
| HR role recording leave (only owner/company admin today) | Company admin records all leave | Access work |
| Default leave types created at company onboarding | Each company adds its own types first | Onboarding |
| Employee code shown in the leave form's employee picker | Names only; two people with one name look alike | Record leave form |
| Attendance corrections (manual fixes to a day) | A missed punch stays absent / half day | Attendance record → payroll |
| Breaks and multiple IN/OUT sessions (`AttendanceSession`, `PunchAllocation`) | Only first IN and last OUT count | Worked minutes |
| ~~Late, absence and repeated-lateness penalty rules~~ — **built 2026-09-13 (A4)**; time out of the office waits for N1, a rolling window across months is not offered yet | — | Payroll deduction lines |
| Overtime review, approval and pay | Not paid | Payroll earning lines |
| Employee-level shift override, rotating shifts | Everyone works their department's shift (or the company shift) | Which shift a day is measured against |
| Holiday / weekly-off work assignments (`HolidayWorkAssignment`) | Working a holiday is not paid extra | Payroll earning lines |
| Shift fields not on the form: break minutes, paid break, grace-out, overtime-after, effective dates | Defaults (0 / unpaid) | Worked minutes, overtime |
| Attendance settings not on the form: punch pairing, duplicate-punch window, attendance windows, rounding, overtime approval | Defaults | Punch interpretation |
| Mid-month salary change (compensation segments / proration) | The rate in force at month end is used for the whole month | Payroll record |
| Joining or leaving mid-month (proration rules) | Only days on the payroll are counted | Payroll record |
| Salary structure: allowances and components | Base rate only | Payroll lines |
| ~~**Company salary settings**~~ — **built 2026-09-13 (A3)**; ~~**penalty rules**~~ — **built 2026-09-13 (A4)**; still to come on the same page: overtime method and daily/hourly rate conversion for overtime (A9) | — | Payroll lines |
| **Finalise / lock a payroll run**, approval steps, correction/reversal after finalising | Runs stay draft and are regenerated; nothing is locked | Payroll run |
| Manual bonus / deduction lines on a salary | Not available | Payroll lines (`is_manual` already exists) |
| Attendance review status and manual day corrections; the *Incomplete* (missing OUT) decision | A missing OUT is counted as present and flagged | Attendance record |
| Payslip as PDF / email; per-employee salary history | Browser print only | Payslip |
| Salary and attendance pages for HR and managers, not only the company admin | Company admin only | Access |
| Payments, part-payments, dues, advances, loans (P5) | Payslip shows the amount; paying it is not recorded | Salary management |
| Employee detail/history page and terminate screen (edit details, placement and salary **built 2026-09-12**) | Termination only through the service | Employee records used by payroll |
| Access: department heads, permissions, employee logins; branch-administrator decision | Company admin only | Leave approval |
| A proper time-picker component | Plain `HH:MM` text box | Shift form |
| ~~**Holiday year calendar**~~ — **built 2026-09-13 (A2)** | — | Holiday list |
| ~~Static file cache-busting~~ — **built 2026-09-13 (A1)** | — | Every page |

## Plan after the fast-track — 2026-09-13

**Status: split and ordered 2026-09-13; work starts 2026-09-14.** Ajay: all
residue work and his five points are built, *"this is for sure"*. Salary
(company settings **and** penalty rules — he keeps penalties in the salary
settings) comes before shifts. The attendance calendar, the in-office badge,
the holiday year calendar and file cache-busting were moved up at his
direction; pairing moves up with the calendar and badge because both read it.
Work is divided between Nihal and Ajay's session. Keep this the single plan;
do not start a parallel list.

### Ajay's five points (2026-09-13)

1. An employee can be made a user and given login credentials whenever the
   admin wants.
2. Company salary settings.
3. Attendance history in a calendar. Clicking a date shows the full history:
   check-in, check-out, every break-out and break-in time, total time,
   in-office time and out-of-office time.
4. There can be several devices; an employee's attendance on any of them is
   counted.
5. The employee list shows, with a coloured badge, whether each person is in
   the office.

Also raised: **there is no employee panel**, so no employee can request leave
today (only the company admin records leave, already approved).

All five fit the current design:

- **1** — `Employee.user` (nullable FK) and `CompanyMembership` roles
  `employee` and `manager` with `allowed_branches` already exist.
- **2** — `PayrollSettings` (§54), `PayrollPolicyVersion` (§55) and
  `AttendancePenaltyRule` (§36) were in the dictionary and not built **when this
  was written**; A3 and A4 built all three on 2026-09-13.
- **3** — `AttendanceSession` / `PunchAllocation` and the attendance record's
  break and outside minutes were in the dictionary and not built **when this was
  written**; N1 built them on 2026-09-13 (092901e). `break_minutes` and
  `outside_minutes` are deliberately the same measurement under two names.

> **These bullets describe the plan as it stood on the day they were written.**
> They are not a statement of what exists now, and reading them as one has sent
> two later sessions hunting for features that had been finished for days
> (2026-09-22 and 2026-09-23). Check the code before repeating anything here as
> "not built".
- **4** — attendance already merges authorised punches from every company
  device. `device_attendance_scope` exists (company / branch / department /
  assigned devices) but has no screen, and already-excluded punches have no
  re-check.
- **5** — derived from today's scans with the same pairing as 3; no table.

### Decisions (Ajay, 2026-09-13)

- **Check-in, break-out, break-in and check-out are decided by the software by
  pairing. Final.** The device's own IN/OUT or break keys are not used. The
  rule is written in DEVICE_ATTENDANCE_POLICY.md, processing step 7. Ajay knows
  the limitations of pairing; do not raise them again.
- **Leave requests are approved by the branch manager.** A branch manager is a
  login with role `manager` and `allowed_branches` set to their branch(es) —
  no new table. The approver is the active manager of the employee's branch.
  *Confirmed by Ajay on 2026-09-15:* if the branch has
  no manager, or the person asking is that manager, the request goes to the
  company admin, so no request is stuck.
- **"User list" in point 5 is taken to mean the Employees page.** The same
  badge can go on a device's Users page if Ajay meant that.

### The plan — who builds what, in order

**Split:** Nihal owns the scan → attendance-day chain (it sits next to his
device work); from now on the `attendance` app is his. Ajay's session owns
salary, shifts, holidays, logins and leave. ⬆ marks items Ajay moved up.

#### Nihal

| # | Step | What it delivers | Point | Covers from "Skipped today" |
|---|---|---|---|---|
| N0 | **Button and calendar fix** — ✅ done 2026-09-13, on main | The 8 `btn--secondary` buttons (a class that does not exist), all on his device and adoption pages, become `btn--ghost`. The five `datetime-local` fields in `devices/forms.py` (device installed at; enrollment and device-department effective from/to) show the browser's own calendar: date on the project calendar + `HH:MM` time text. A test fails if any project form has a date field without the project calendar. Device register/edit changes stay with Nihal | — | (loose ends below) |
| N1 | **Pairing and daily totals** — ✅ done 2026-09-13, on main | `AttendanceSession` + `PunchAllocation`; every scan labelled check-in / break-out / break-in / check-out (DEVICE_ATTENDANCE_POLICY.md step 7); total, in-office and out-of-office minutes and break count per day; repeat-scan window. `worked_minutes` becomes in-office time | 3 | Breaks and multiple IN/OUT sessions; attendance settings punch pairing, duplicate window, attendance windows, rounding |
| N1b | **Day close, check-out rule, live attendance** - done 2026-09-14, branch `feature/n1b-day-close` | DEVICE_ATTENDANCE_POLICY.md step 7 "When a day closes, and the check-out": a day runs until the next shift start or 24 h; a trailing OUT stays a break-out until the day closes; a day ending on an IN is checked out at the shift end with `review_status = needs_review`; arriving early is not paid (worked time from the shift start); time after the end is `calculated_overtime_minutes`, an open overtime session is blank, in review and unpaid; attendance recalculates itself on punches and on read, no Calculate button; `attendance.services.recalculate()` for Ajay's apps | 3 | Attendance settings attendance windows; the Incomplete decision |
| N2 | **Attendance calendar** ⬆ — ✅ done 2026-09-13, on main | **A planner-style month view, not the small date-picker grid** (Ajay, 2026-09-13): one big square per day holding a brief summary — status, check-in → check-out, in-office time, breaks — with a month summary above. Clicking a date opens that day's history: every check-in, break-out, break-in and check-out with time and device, plus total, in-office and out-of-office time. On a phone the month becomes a day-by-day list with the same summary. Built as a reusable piece so the employee panel (A7) shows the same calendar for "my attendance" | 3 | (new) |
| N3 | **In-office badge on the Employees page** - done 2026-09-14, branch `feature/n3-in-office-badge` | "Now" column: In office (green), On break (amber), Left (grey), Not in yet (grey), Absent (red, after shift start plus grace), On leave (blue), Off today (grey); refreshes every minute | 5 | (new) |
| N4 | **Which devices count + Re-check punches** - done 2026-09-14, branch `feature/n4-device-scope` | Attendance settings: all company devices / branch devices / department devices / assigned devices. "Re-check punches" for a date range re-runs authorisation on excluded punches, audited, then attendance is recalculated | 4 | (new) |
| N5 | **Attendance corrections** - done 2026-09-14, branch `feature/n5-corrections` | Fix a day (add a missed scan or change status) with reason and audit; review list for days checked out by rule and open overtime sessions (N1b). Approving overtime (set the end time, approved minutes) and its pay are A9's; the list links to A9's approve action (agreed 2026-09-14) | — | Attendance corrections; attendance review status and the Incomplete decision |
| N6 | **Employee detail page + terminate screen** - done 2026-09-14, branch `feature/n6-employee-detail` | Employee history (placement, salary, devices) and ending employment (`terminate_employee` exists) | — | Employee detail/history page and terminate screen |
| N7 | **Payslip redesign** - done 2026-09-14, branch `feature/n7-payslip`, merged with the employee's view (A7) (Ajay, 2026-09-14: "the worst UI … not organized … amounts messy … no padding") | Redesign `payroll/templates/payroll/payslip.html` only: a clear header (employee, period, pay basis, rules), earnings and deductions as separate, padded sections with right-aligned amounts, a totals block where net pay stands out, then attendance counts and penalties (Waive stays). Every amount through `{% load money %}{{ value\|money }}`. Template and CSS only — no change to payroll calculation or views; Ajay's session owns payroll/. Also (A7): the employee opens the same template with `for_employee=True` — breadcrumbs then lead to My payslips, never company pages — and the "Draft" label must come from the run's status (a finalised month says Finalised) | — | (new) |
| N8 | **Device connection check** - done 2026-09-15 incl. part 4, branch `feature/n8-device-connection` (Ajay, 2026-09-14: "if the device is connected to server after changing the device then there should be an alert or ping test or something to check if the device has connected") | A device cannot be pinged — it calls the server, not the other way round — so the check is its next check-in. (1) A live **Connected / Last seen … ago / Not connected** badge on the device list and detail, worked out from `last_seen_at` and the device's poll interval, refreshing itself. (2) After **Register** or **Edit** (and after the terminal's server address is typed on the device), a **Test connection** panel that waits for the next check-in (optionally queues a harmless command and waits for its answer) and says "Connected at 14:32" or, after a couple of minutes, what to check (the server address to type on the terminal, serial number, network). (3) An alert on the device list and the dashboard when an active device stops checking in. (4) **Change server address on a device that has never checked in** is refused with what to do instead — "This device has never connected to this server. Set the server address on the terminal itself first (COMM → Cloud Server)" — rather than queuing a command nobody will collect. Ajay hit this 2026-09-14 with the new SenseFace 3A: registered, never checked in, the change sat as "in progress" and then ended as "lost" ("device not reachable at the new address"), which blamed the address when the device had simply never been connected. Builds on the existing server-address status panel | — | (new) |
| N9 | **Data tables on Nihal's pages** (see A15) - done 2026-09-15, branch `feature/n9-server-side-tables` | Attendance list and every device list (devices, enrollments, punches, messages, unresolved, device users) on A15's shared server-side DataTables helper, with their filters | — | (new) |
| N10 | **Branch access on Nihal's pages** (A12 part 7, [A12_BRANCH_ACCESS_FOR_NIHAL.md](A12_BRANCH_ACCESS_FOR_NIHAL.md)) - done 2026-09-15, branch `feature/n10-branch-attendance` | Codes `attendance.view` and `attendance.fix` (HR company-wide); Daily list, Calendar, day panel, Now, Days to review, Fix a day, Withdraw, the employee page and End employment limited to the viewer's branches, checked in the services too, and listed in `BRANCH_PAGES`. Devices unchanged | — | (new) |
| N11 | **Missed scans and attendance alerts** - done 2026-09-15, branch `feature/n11-scan-requests` (built on N10) | (1) Employees report a missed scan from My attendance; whoever may fix the day's branch approves it, which adds the scan as a normal correction. (2) "Still in 2 hours after the shift" alert on Days to review and the dashboard. (3) A finished day that checked out 2 hours or more before the shift end, or was outside more than the break plus an hour during the shift, goes to Days to review | — | attendance.0005 |

#### Ajay's session

| # | Step | What it delivers | Point | Covers from "Skipped today" |
|---|---|---|---|---|
| A1 | **File cache-busting** ⬆ — ✅ done 2026-09-13 | After a CSS/JS change the browser loads the new file without Ctrl+F5 | — | Static file cache-busting |
| A2 | **Holiday year calendar** ⬆ — ✅ done 2026-09-13 | A full-year calendar to pick many holiday dates at once, with month and year navigation | — | Holiday year calendar |
| A3 | **Company salary settings** — ✅ done 2026-09-13 | Salary settings page with dated versions (`PayrollSettings`, `PayrollPolicyVersion`): monthly divisor (30 / days in month / working days), daily and hourly rate method, weekly off / holiday pay by pay type, half-day and Incomplete treatment, currency. Payroll reads them instead of constants; each run records the version used; every company starts on today's rules | 2 | Company salary settings |
| A4 | **Penalty rules** (on the salary settings page) — ✅ done 2026-09-13 | `AttendancePenaltyRule`: late (per minute, or N late days = one day's pay), absence, repeated lateness; deduction lines on the payslip | 2 | Penalty rules |
| A9 | **Overtime** — ✅ done 2026-09-14 (moved up: right after Nihal's N1b) | Review and approval, including an open overtime session with a blank check-out (the approver sets the time); overtime paid at × the hourly rate on the salary settings page (default 2×), a separate multiplier for holiday / weekly-off work, minimum overtime minutes and rounding; monthly staff's hourly rate = monthly ÷ days ÷ shift hours | — | Overtime review, approval and pay; `HolidayWorkAssignment`; attendance settings overtime approval |
| A5 | **Shifts** — ✅ done 2026-09-14 (rotating shifts deferred by Ajay: "initially I want to keep it simple") | Employee-level shift override (wins over the department shift), rotating shifts; shift form fields break minutes, paid break, grace-out, overtime-after, effective dates; a proper time picker | — | Employee override, rotating shifts; shift fields not on the form; time picker |
| A6 | **Logins** — ✅ done 2026-09-14 | "Give login" on the Edit employee page: admin types email and password, picks Employee or Branch manager (with branches); disable / enable; reset password | 1 | Access: employee logins; branch-administrator decision (= branch manager) |
| A7 | **Employee panel** — ✅ done 2026-09-14 | Own sidebar: My attendance (Nihal's N2 calendar), My leave, My payslips, My profile | 1 | (new) |
| A8 | **Done 2026-09-15 — leave requests, branch-manager approval**, branch `feature/a8-leave-requests` | Employee requests leave → Pending; branch manager approves or rejects from an inbox; approval creates the same `LeaveDay` rows as today, so attendance and salary need no change. Branch manager panel: leave inbox, branch attendance, in-office badges | 1 | Full leave: employee requests, approval step; salary and attendance pages for managers (branch manager part) |
| A10 | **Full leave — DONE and DELIBERATELY NARROWED 2026-09-15.** This cell is the *original* scope; see "A10 split into sub-steps" for what was built and what Ajay dropped. Built: half-day leave, default leave types, HR records leave, employee code in the picker, days per year per leave type, withdraw. Dropped on purpose (Ajay, "keep leave simple"): hourly leave, partly paid leave, morning/afternoon choice, attachments, policies and versions, accrual/carry-forward ledger, amendment, partial cancellation. **Do not put the dropped items back on a to-do list.** | — | Full leave (rest); leave fields not built; HR role recording leave; default leave types; employee code in picker |
| A11 | **Salary completeness — mostly DONE.** This cell is the *original* scope and is not a to-do list; see the A11 plan and the 2026-09-22/23 sections. Built: finalise/lock with undo, submit-and-approve, mid-month salary change, joining/leaving proration, manual bonus and deduction lines, salary history, payslip PDF and email, allowances and components, corrections after finalising, undo a waived penalty | Mid-month salary change and joining / leaving (segments, proration); allowances and components; manual bonus / deduction lines; finalise / lock with approval; corrections after finalising; payslip PDF and email; salary history | — | Mid-month change; joining / leaving; salary structure; finalise / lock; manual lines; payslip PDF / history |
| A12 | **Access** | Department heads, permissions, HR and payroll-manager pages | — | Department heads, permissions; salary and attendance pages for HR |
| A13 | **Later** | Payments, advances, loans (P5) | — | Payments (P5) |
| A14 | **Sidebar menus with submenus — done 2026-09-15**, branch `feature/a14-sidebar-menus` | Every important page reachable from the sidebar: a menu per area with its pages as submenus, e.g. Employees (All employees, Create employee); Attendance (Daily list, Calendar); Leave (Leave list, Record leave, Leave types); Salary (Salary by month, Salary settings, Penalty rules); Shifts (Overview, Shifts, Department shifts, Weekly offs, Holidays, Holiday calendar, Attendance settings); Organisation (Branches, Departments); Devices (Devices, Enrollments, Punches, Messages, Unresolved). Ajay: pages he could not find were only reachable through buttons inside other pages. Every later step adds its pages to these menus | — | (new) |
| A6b | **First salary for an employee without one** (bug, Ajay 2026-09-14) — ✅ done 2026-09-14, branch `feature/a6b-first-salary` | Employees created from a device's users (`devices/services/user_sync.py`) get a placement but no salary row, and Edit employee → Salary refuses: "This employee has no current salary to change" — so they can never be given one. Fix: when there is no salary, the Salary card **sets the first one** (button "Set salary", from the placement's start date by default) instead of refusing; the salary page keeps listing such people under "Skipped, no salary set" until then | — | (bug) |
| A15 | **Server-side tables — done 2026-09-15**, branch `feature/a15-server-side-tables` | Shared queryset/JSON helper and one initializer, retaining the current Paper/Ink table styles. Numbered pages, page-size choice, direct page jump, result counts, database search/order and an HTML fallback. Converted Salary month, Overtime (Employee + Branch filters), Leave, Leave types, Holidays, Penalty rules, Employees, Branches, Departments, My leave, My payslips, Approval inbox and Branch attendance. Nihal’s device/attendance lists remain N9. See SERVER_SIDE_TABLES.md. | — | (new) |
| A5c | **Calendar and salary-settings fixes** — done 2026-09-14, branch `feature/a5c-calendar-fixes` | Weekly-off conflicts compare date ranges, including stopped history. **Change start date** on Shifts → Weekly off days corrects an active or stopped rule and rebuilds changed attendance dates while preserving finalised months. Paid holiday / weekly-off fields are removed; writes force True and the calendar treats legacy flags as paid. Daily/hourly pay remains on Salary settings. The day-value label explains absence deductions and the overtime hourly-rate base. See progress below. | — | (new) |
| A16 | **SenseFace 3A** (Ajay, 2026-09-14: "add this to my task") | **Catalogue row — ✅ done 2026-09-14** (`devices/migrations/0004_seed_senseface_3a.py`, branch `feature/senseface-3a`): ZKTeco, `senseface-3a`, ADMS push, same adapter as the 2A; capabilities set conservatively (push, face) until confirmed; appears under Register device after `migrate`. **Connected 2026-09-14 19:02 (Dhaka)** in company Ajay ("Main Entrance", serial VGU6262600120), through Ajay's ngrok tunnel: set on the terminal (COMM → Cloud Server: domain only, port 443, HTTPS on) — the software's Change server address only moves a device that is already connected. It reports **pushver 2.4.1** (the 2A: 3.0.4S) and `DeviceType=att`. It was refused with 401 at first because registration had invented a communication key the device cannot send — fixed on main (5ed6d10: no key unless typed; Edit device → "Remove the communication key"). **Data retrieval ✅ 2026-09-15 (office, on the real 3A — see "A16: SenseFace 3A data retrieval" below):** firmware ZAM70-NF28VA-3.3.12, PushVersion 3.1.2S; scans arrive (ATTLOG); Device users lists its users and fingerprints (2.x `USER PIN=` / `BIODATA` lines); "Refresh user list" = `DATA QUERY USERINFO`; attendance history = `DATA QUERY ATTLOG`, asked for automatically after a gap. **Still to do:** mapping users to employees (next, automated from the employee list — Ajay); user writes (add/remove on the device) and the server-address change, measured on this protocol first; widen the catalogue capabilities (card, fingerprint) | 4 | (new) |

#### Ajay's session — progress

**A1 — file cache-busting (done 2026-09-13, branch `feature/a1-cache-busting`).**
`STORAGES["staticfiles"]` is `base_template.staticfiles.VersionedStaticFilesStorage`,
a subclass of Django's `ManifestStaticFilesStorage`. Deployed (`DEBUG=False`
after `collectstatic`) every file gets a content-hashed name
(`shell.1a2b3c4d5e6f.css`); in development and tests nothing is collected, so
the link gets `?v=` and a hash of the source file, recomputed only when the
file's modification time changes. A file missing from the manifest falls back
to the versioned link instead of raising. `STATIC_ROOT = BASE_DIR /
"staticfiles"` (already git-ignored). No template changed. 10 tests
(`base_template/tests_staticfiles.py`). Checked on the running dev server:
every stylesheet link carries `?v=` and the versioned URL is served. **No new
.env variables.**

**A2 — holiday year calendar (done 2026-09-13, branch
`feature/a2-holiday-calendar`, stacked on A1).** New page
`scheduling:holiday_year` at `/shifts/holidays/calendar/`, linked from the
holiday list ("Holiday calendar", primary) and the Shifts overview.

- Twelve month grids (Monday first, like the date picker); each day is a real,
  visually hidden checkbox. Click to select; Shift-click selects a run of
  days; arrow keys move between days with one Tab stop.
- Each selected date is a row with its own name; a date right after a named
  selected date takes its name.
- Existing holidays are shaded and listed under their month; a company-wide
  holiday cannot be selected again. Company weekly offs are shaded.
- Changing year keeps the selection: with dates selected the year arrows post
  the form back (`go_year`) and the other year re-renders with the rows kept.
- "Applies to" (branch or all) and "Paid holidays" apply to the whole batch.
- `services.add_holidays(actor, company_id, values={"days": [(date, name)],
  "branch", "is_paid"})`: owner / company admin only, all or nothing, every
  clash with the same scope named, one audit row per holiday
  (`holiday.created`, `"from": "year_calendar"`).
- Form: `HolidayYearForm` + `posted_holiday_rows` in `scheduling/forms.py`.
  Files: `holiday_year.html`, `scheduling/static/scheduling/css/holiday_year.css`,
  `.../js/holiday_year.js`.
- 16 tests (`scheduling/tests_holiday_year.py`). Checked in a browser at 1440
  (three month columns, sticky panel), 768 (two columns, panel above) and 375
  (one column, 38px days, long selections scroll inside the panel); no
  horizontal overflow, no console errors.
- **After pulling:** restart the dev server once — the scheduling app has its
  first `static/` folder, which a running server does not see.

**A3 — company salary settings (done 2026-09-13, branch
`feature/a3-salary-settings`, stacked on A2).** New page
`payroll:salary_settings` at `/salary/settings/` (owner / company admin),
linked from the Salary page; the sidebar keeps Payroll active.

- **Models** (migration `payroll/0002_salary_settings`, additive only; the
  user runs `migrate`): `PayrollPolicyVersion` with every §55 field
  (`payroll_policy_version`) and `PayrollSettings` §54 (`payroll_settings`),
  plus `PayrollRun.policy_version`.
- **Deviations from the dictionary, on purpose:** `PayrollRun.policy_version`
  is nullable — null means the standard rules, used before a company saves
  its own; `PayrollSettings.default_salary_structure` is not added until the
  salary structure tables exist (A11).
- **Versions:** each starts on the 1st of a month; a month uses the version in
  force on its first day. Saving closes the version in force the day before,
  replaces (status `retired`, shown "Replaced") one that starts the same
  month, and is refused if a change is already saved for a later month.
  Active versions cannot overlap (exclusion constraint
  `excl_payroll_policy_active_overlap`). Audit: `payroll.rules_changed`,
  `payroll.settings_updated`.
- **What the calculation reads** (`payroll/policy.py` `SalaryRules`,
  `payroll/services.py` `calculate_pay`): one day of a monthly salary (÷ fixed
  days, ÷ days in the month, ÷ working days); absence by day, by minutes short
  of the shift (shift length less an unpaid break), or only through penalty
  rules; half-day pay %; a day without a check-out (full / half / unpaid);
  paid holidays and weekly offs for daily and hourly staff; net rounding with
  a visible Rounding line; salary below zero allowed or not. Stored in the
  version's fields and `calculation_config` (validated keys only).
- **Standard rules** = the 2026-09-12 formula, with one correction: an hourly
  employee's day without a check-out is paid the shift's hours (it paid 0),
  the same as monthly and daily staff.
- Stored but not on the page until their step: overtime fields (A9),
  penalty stacking and deduction caps (A4), recovery cap (A13), daily/hourly
  rate conversion (A9), joining/leaving proration (A11), leave treatments
  (A10).
- A run records `policy_version` and the rules used (`totals_snapshot["rules"]`,
  each record's `calculation_snapshot["rules"]`); a payslip names them
  ("Standard rules" / "Company rules, version N").
- 27 new tests (`payroll/tests_settings.py`, and an end-to-end test in
  `payroll/tests_basic.py`). Checked in a browser at 1440, 768 and 375 px.
  **No new .env variables.** After pulling: `python manage.py migrate`.

**A4 — penalty rules (done 2026-09-13, branch `feature/a4-penalty-rules`,
stacked on A3; built in a separate worktree, `D:\attendance_device_a4`, so
Ajay's running server was not touched while he checked A3).**

- **Models** (migration `payroll/0003_penalty_rules`, additive only):
  `AttendancePenaltyRule` §36 (`payroll_attendance_penalty_rule`),
  `PenaltyAssessment` §37 (`payroll_penalty_assessment`),
  `PenaltyAssessmentAttendance` §38 (`payroll_penalty_assessment_attendance`),
  and `PayrollLine.source_type` + `PayrollLine.penalty_assessment` (§65).
- **Deviation, on purpose:** the dictionary lists §36–38 with the attendance
  models; they are in the **payroll app** (same table names) because they are
  salary settings and the attendance app is Nihal's — two sides adding
  migrations to one app would collide.
- **Second deviation (2026-09-14, `payroll/0004`):**
  `PenaltyAssessmentAttendance.attendance_record` is `CASCADE`, not PROTECT.
  Attendance recalculates itself and deletes a day that no longer applies; a
  PROTECT link from a draft penalty would make that fail. Draft penalties are
  rebuilt at the next salary generation, and a finalised month's attendance
  never recalculates, so no evidence of a posted penalty can be lost.
- **Versioned like the salary rules** (`payroll/penalties.py`): `code` names a
  rule across versions; change = new version from the 1st of a month (the one
  in force closes, one starting the same month is replaced, a later saved
  change refuses an earlier one); stop = no longer applies from a month.
  Audit: `penalty_rule.created/changed/stopped`, `penalty.waived`.
- **What a rule measures:** arriving late (`late_minutes`), leaving early
  (scheduled end − last OUT), working less than the shift (expected − worked),
  an absent day. `outside_minutes` is stored but not offered until N1's
  pairing. Operators: at least / more than / at most / less than / exactly.
- **How often:** every day it happens; every N qualifying days in the month
  (7 late days with N=3 → 2 penalties); N working days in a row (weekly offs
  and holidays skipped; leave, absence or a non-qualifying day breaks the run;
  `sequence_break_policy` holds this, defaults only). Runs and counts stay
  inside the month; `rolling_window` is stored but not offered.
- **What it deducts:** the minutes themselves (for an absent day, the day's
  shift minutes), a fixed number of minutes, part of a day, a full day, or a
  fixed amount. A day's value is the monthly per-day value from the salary
  rules (falls back to ÷ the fixed days when absence is not prorated), the
  daily rate, or the hourly rate × shift hours; a minute's value is a day ÷
  the shift's expected minutes (hourly: rate ÷ 60).
- **Stacking:** rules in the same group don't add up on one day — the larger
  single-day deduction counts; otherwise rules add up. A rule's "at most per
  month" and the salary setting "penalties can take at most X% of pay"
  (`maximum_period_deduction_percent`, now on the salary settings form) scale
  amounts down proportionally; the assessment records `capped`.
- **In salary generation:** one `PENALTY` deduction line per penalty
  (description = rule name + dates), linked to its `PenaltyAssessment`
  (status `proposed`) and the attendance days behind it. Regenerating a draft
  recalculates proposed penalties; **waived ones are kept and not charged
  again** (matched by `occurrence_identity` = employee + rule code/version +
  first/last date). The run's snapshot records penalty count, amount and the
  rule versions used.
- **Waive:** a draft payslip lists its penalties with days, minutes and a
  Waive button; waiving regenerates that month's draft. Undoing a waiver is
  not built.
- An absence rule deducts **on top of** the absence setting (the help text
  says so), per LEAVE_AND_SALARY_MANAGEMENT.md §6.
- 23 new tests (`payroll/tests_penalties.py`, and an end-to-end test in
  `payroll/tests_basic.py`). Checked in a browser at 1440, 768 and 375 px on
  a payslip generated from a demo month. **No new .env variables.** After
  pulling: `python manage.py migrate`.

**A5 — shifts (done 2026-09-14, branch `feature/a5-shifts`, built in the
worktree `D:\\attendance_device_a5`).** No migration: every field already
existed.

- **Shift form:** break minutes, paid break, leaving-early grace
  (`grace_out_minutes`), "overtime starts after" (`overtime_after_minutes`).
  Blank = 0. Grace in/out must be shorter than the shift.
- **An employee's own shift** (`EmployeeShiftAssignment`, dictionary §17), on
  the Edit employee page (Shift card): shows what the employee works today and
  where it comes from; gives them their own shift from a day and optionally
  until a day; lists their own shifts; ends the current one. No last day =
  `employee_override`; with one = `temporary`, and afterwards they are back on
  what they had (a temporary shift inside an override hands back to it). One
  at a time, like department shifts: a new one closes the one in force, one
  starting the same day replaces it (`cancelled`), a later saved change
  refuses an earlier one. Starts/ends at the company's midnight. Audit:
  `employee_shift.set`, `employee_shift.ended`.
- **`WorkCalendar.shift_for(department_id, on, employee_id=None)`**: the
  employee's own shift wins. Optional so existing callers keep working;
  leave passes it. **Nihal's attendance calculation and demo seeder must pass
  `employee_id`** (in his N1b), or an override is ignored there.
- **Time picker** for every `HH:MM` box (see UI_AND_ONBOARDING_CONVENTIONS.md).
- Penalties: "leaving early" subtracts the shift's grace-out.
- Shift `effective_from/to` stay off the form: a shift is retired with its
  status, and dated assignment lives on department and employee shifts.
- **Rotating shifts: deferred (Ajay, 2026-09-14: "initially I want to keep it simple").** The
  roadmap lists "rotating rosters, arbitrary split shifts" as later and the
  schema has no table for a repeating pattern. A rotation can be entered
  today as a series of temporary shifts. A repeating pattern (e.g. week A
  day, week B night) needs one new table and one step in the shift lookup
  (own shift → rotation → department → company); nothing built now changes.
- 19 new tests (`scheduling/tests_employee_shifts.py`). Browser-checked at
  1440, 768 and 375 px.

**A6 — logins (done 2026-09-14, branch `feature/a6-logins`, built in the
worktree `D:\\attendance_device_a5`).** No migration: `User`,
`CompanyMembership` (roles `employee`, `manager`, `allowed_branches`) and
`Employee.user` already existed.

- **Where:** Employees → **Edit** on a row → **Login** card (second card).
  No login: email, password (twice), Access (Employee / Branch manager) and,
  for a branch manager, the branches they manage → **Create login**. With a
  login: who signs in and their access; **Save access** (change the role or
  branches); **Set new password**; **Disable login** / **Enable login**.
- **Services** (`organization/employee_login.py`): `give_login`,
  `change_login_role`, `reset_login_password`, `set_login_active`. Owner /
  company admin only; audited (`employee.login_created`, `…_role_changed`,
  `…_password_reset`, `…_disabled/enabled`), never with the password.
- **Safety:** a login is always a new account — an email that already has a
  login is refused, so nobody can attach someone else's account; a password is
  only reset for an account that belongs to this company alone (never a
  person who is also a member elsewhere, never a superuser or staff);
  disabling suspends the membership in this company, not the account; the
  company administrator's own login is not changed from an employee record.
  Passwords go through Django's password validators.
- **The gate** (`common.middleware.SelfServiceGate`, after TenantMiddleware):
  an Employee or Branch manager login may only open the `me` pages and sign
  in/out. Any other page redirects to My account (GET) or is refused (form
  post). Needed because Salary, Attendance, Leave, Shifts, the holiday list,
  Branches and Departments only checked "is a member" — fine while only
  administrators could sign in, a salary leak once employees can. One gate
  closes every current and future company page to them by default; A7/A8 open
  their own pages by adding them to the `me` (or a branch-manager) namespace.
- **Their pages** (`base_template/me_views.py`, `/me/`): **My account**
  (name, company, employee code, designation, department, branch, shift
  today, how they sign in and their access) and **Change password** (Django's
  own form, they stay signed in). A small sidebar: My account, Change
  password, Sign out. My attendance / leave / payslips come with A7.
- A **branch manager** is kept on the same pages until A8 gives them the
  leave inbox and branch views.
- 21 new tests (`organization/tests_logins.py`): the services, the safety
  rules, the gate on seven company pages and a form post, a real sign-in,
  changing their own password, a disabled login, and the Login card.
  **No new .env variables.**

**UI fixes from Ajay's review (2026-09-14, branch
`feature/ui-dependent-fields-amounts`).**

- **Dependent fields** (`dependent.js`, see UI conventions): Salary settings
  shows "Fixed number of days" only for "a fixed number of days". Penalty
  rule: "By" and "Minutes" only for minute measures (not an absent day);
  "How many days" only for "every so many days" / "in a row"; "Amount" only
  for fixed minutes, part of a day or a fixed amount, relabelled "Minutes to
  deduct" / "Days of pay" / "Amount to deduct". Login: "Branches they manage"
  only for a branch manager.
- `[hidden]` now always hides (base.css); it was only in platform.css, so a
  hidden `.field` stayed on screen on pages without it.
- **Thousands separators** on every amount shown: the `money` template
  filter (`base_template/templatetags/money.py`) on the salary page, the
  Employees list, the Edit employee salary badge and the penalty rule
  descriptions. The payslip gets it in Nihal's N7 redesign.
- 6 tests (`base_template/tests_display.py`).

**Shift form fixes from Ajay's review (2026-09-14, on main after the N1b/N3
merge).**

- **No "Ends on the next day (night shift)" box.** The times already say it:
  an end earlier than the start (22:00 → 06:00) ends the next day. The form and
  `_apply_shift_values` derive `spans_next_day` from the times (a value passed
  in is ignored), so editing a night shift into a day shift clears it. Same
  start and end is refused. The column stays; N1b's day window reads it.
- **"The break is paid" shows only when Break (minutes) is above 0**
  (`data-show-when="default_break_minutes:>0"`; `dependent.js` now takes a
  `>N` number rule and reacts while typing). A tick left behind with no break
  is saved as unpaid.
- 5 tests in `scheduling/tests_screens.py` (one old test replaced).

**A9 — overtime (done 2026-09-14, branch `feature/a9-overtime`, worktree
`D:\\attendance_device_a5`). Migration `payroll/0005_overtime`.**

- **Approved automatically when scanned out (Ajay, 2026-09-14: "Automatic").**
  Overtime that ends in a real scan (stayed late and scanned out; worked a
  day off and scanned out) is approved by itself and salary pays it. Only a
  day nobody scanned out of **waits for you**: came back after the shift and
  never scanned out, or a check-out set by rule. Admin/HR can still change
  any day — approve fewer minutes or reject — and undo that (back to
  automatic, or waiting). The rule is `payroll.overtime.approved_minutes`,
  which attendance calls each time it writes a day.
- **Where:** sidebar → **Overtime** (also Salary → **Overtime**, "(N
  waiting)" when a day waits). A month's list: date, employee, shift end,
  what attendance counted, the state (Approved automatically / Waiting for
  you / Approved / Rejected / Too short to pay) and the minutes approved and
  paid; Show filters by state. **Decide** (waiting) or **Change** opens the
  day: shift, check-in/out, when overtime starts, every scan with its device,
  and **Approve** / **Reject** with an optional note. A decided day has
  **Undo the decision**.
- **What counts** (attendance, N1b): time after the shift's end, delayed by
  the shift's "overtime after" minutes. **Came back after the shift and never
  scanned out:** the approver types the time they left (time picker; a time
  earlier than the return is the next morning) and the minutes follow from
  it — the day's review flag clears. **Work on a holiday or weekly off:**
  every minute in the office counts, paid at the day-off rate. Changing a
  day approves all of it or fewer minutes, never more than was counted.
- **Who:** owner, company administrator or **HR** ("the admin or HR"),
  within their branches. A month whose salary is finalised is closed.
- **Kept through recalculation:** decisions live in `OvertimeDecision`
  (payroll app, one per employee-day). Attendance rewrites its days live, so
  `attendance.services.recalculate` reads the decisions back and puts the
  approved minutes (a decision's, or the automatic ones) on
  `AttendanceRecord.approved_overtime_minutes`, and marks an approved open
  session reviewed — the only change in the attendance app.
  A scan arriving after a decision shows "The day changed after the decision".
- **Pay** (`payroll/services.py`): each day's approved minutes, after the
  minimum and rounding, × the hourly rate × the multiplier. Hourly rate:
  hourly staff their own; daily staff the daily rate ÷ the shift's paid
  hours; monthly staff one day's pay (as the absence deduction works it out)
  ÷ the shift's paid hours. Two payslip lines, "Overtime (N days, 2× the
  hourly rate)" and "Work on holidays / weekly offs (…)"; the per-day working
  is kept in the payslip's calculation snapshot.
- **Salary settings → Overtime:** "Overtime pays (× the hourly rate)",
  default **2**; "Work on a day off pays", default **2**; "Don't pay
  overtime shorter than (minutes)", default 0; "Pay overtime in blocks of"
  every minute / 15 / 30 / 60 minutes (leftover minutes after the last full
  block are not paid). Dated like every other salary rule. The migration gives
  already-saved rules these defaults (the columns were placeholders nothing
  read: no overtime pay, 1×).
- **Too short to pay (fix after Ajay's review, 2026-09-14):** a day whose
  counted overtime the month's rules would pay nothing for (under "Don't pay
  overtime shorter than", or less than one block) is shown as "Too short to
  pay" and does not wait for a decision. Felan Tech had 26 waiting days of
  1–59 minutes (people scanning out a few minutes after 18:00) under a
  60-minute minimum; now 0. An open session always waits. The two settings
  were renamed to say what they do: "Don't pay overtime shorter than
  (minutes)" and "Pay overtime in blocks of" (every minute / 15 / 30 / 60).
- **Salary page notices:** days still waiting ("will not be paid until
  approved") and decisions made after the draft was generated ("Generate
  again to include it"). Approving does not regenerate salary by itself.
- 30 tests (`payroll/tests_overtime.py`); two salary settings tests post the
  new fields; two end-to-end salary tests now include the demo month's
  automatic overtime. **No new .env variables.**

**A6b — first salary for an employee without one (done 2026-09-14, branch
`feature/a6b-first-salary`). No migration.**

- **The bug:** "Create employees from device users" (Nihal's device user
  sync) makes an employee and a placement but no salary, and Edit employee →
  Salary refused: "This employee has no current salary to change" — so they
  could never be given one, and every salary run skipped them.
- **Now:** the Salary card says **No salary yet**, explains that such an
  employee is left out of salary, and its button is **Set salary**. The date
  starts, by default, when they were first placed, so no worked day is
  missed; a date before the placement is refused. Saving writes the first
  salary row ("First salary"), audited as `employee.salary_set`. An employee
  whose salary has *ended* (employment ended) is not restarted from here.
- Tests: 4 in `organization/tests_employee_edit.py`. Ajay agreed this small,
  contained change needs only the affected apps' tests (organization,
  employees, payroll: 278 OK), not the full suite. **No new .env variables.**

**A7 — employee panel (done 2026-09-14, branch `feature/a7-employee-panel`,
worktree `D:\\attendance_device_a5`). No migration.**

- **Where:** sign in with an employee's login (Employees → Edit → Login card
  gives one). The sidebar is the employee's own: **My account**, **My
  attendance**, **My leave**, **My payslips**, **Change password**, Sign out.
  The top bar says "My panel" instead of the company-wide employee search.
- **My account** (`/me/`): a **Today** card — the same status as the
  Employees page's "Now" badge (N3: In office / On break / Left / Not in yet
  / Absent / On leave / Off today, with the time) — this month so far
  (present, late, absent, on leave, time in the office) and buttons to the
  other pages; then Work and Login as before.
- **My attendance** (`/me/attendance/`): Nihal's planner calendar (N2),
  unchanged, for the signed-in employee only; month/year, Prev/Next; clicking
  a day opens the same side panel with every scan, from `me:attendance_day`.
  The calendar include takes an optional `day_url_template` for this — its
  one change.
- **My leave** (`/me/leave/`): days taken in the year by leave type and pay,
  and every application (dates, type, days, pay, status, reason) with a year
  filter. Asking for leave from here is A8.
- **My payslips** (`/me/payslips/`): **finalised months only** — a draft can
  still change, so the company checks it before anyone reads it as their
  salary. It says "No payslips yet" until a month is finalised — which was
  true of every company for a while, and this line used to say finalising
  itself was not built, which was wrong from A11 onwards and misled a later
  session (corrected 2026-09-22). Opening one shows the same payslip page as the
  company's (`payroll.views.payslip_context(record, for_employee=True)`: no
  Waive). N7 is asked to make the payslip's breadcrumbs and "Draft" label
  follow `for_employee` and the run's status.
- **Safety:** every page reads the employee linked to the login — never an
  id from the URL — so nobody can open another person's day, leave or
  payslip; another person's payslip or a draft is a 404. A login without an
  employee record (a company administrator) is told these pages are an
  employee's own. The gate (A6) still keeps these logins off company pages.
- 8 tests (`base_template/tests_employee_panel.py`). **No new .env
  variables.**

#### Keeping the two sides apart

- **The contract is `AttendanceRecord`.** Payroll reads `attendance_status`,
  `payable_fraction`, `worked_minutes`, `late_minutes` and `leave_day`. Their
  meaning stays; after N1, `worked_minutes` is in-office time (plus paid
  break). Nihal does not edit payroll; Ajay's session does not edit the
  attendance calculation.
- **Cross-waits:** A7 reuses N2's calendar. A9 (overtime) needs N1. N1 reads
  the shift's break minutes and paid break from A5; until A5 lands it uses
  today's defaults (no break).
- **Shared files:** `includes/sidebar.html`, `employee_list.html`,
  `components.css`. Whoever lands first merges; the other pulls main before
  continuing. The badge (N3) owns the Employees list, so "Give login" (A6) goes
  on the Edit employee page.
- Nihal pushes branches only; Ajay's session reviews, merges and pushes main.

### Loose ends from 2026-09-12 (not in the table above)

| Item | State |
|---|---|
| `btn--secondary` buttons | The class does not exist, so 8 buttons render as a plain `.btn`: `devices/device_detail.html` (3), `devices/device_users.html` (2), `devices/message_detail.html`, `devices/punch_detail.html`, `organization/adoption_list.html`. Fix: `btn--ghost` — Nihal's N0. |
| Browser-default calendars on the device pages | Five `datetime-local` fields in `devices/forms.py` (register/edit device, enrollment, device department). Every other date field uses the project calendar. Fix: Nihal's N0. |
| Excluded punches on Nihal's server | The new default tick applies to new enrollments only. Existing enrollments need "Authorised for assigned-devices mode" ticked by hand. Already-excluded punches stay excluded until someone presses **Re-check** on Devices → Which devices count (N4, `feature/n4-device-scope`): on 2026-09-14 that page showed 23 "not an assigned device" and 25 "nobody enrolled with that number" for 1–14 Sep. Not pressed for him — it changes real punches. |
| Felna Tech shift mode | Still single company shift (set 2026-09-12 so its attendance could be calculated). Switching to department shifts is a settings change in Shifts. |
| Demo data in Ajay's local database | Simulated device `DEMO-SIM-FELNA` ("not real hardware") and its 1–12 Sep demo punches stay, at Ajay's request; they feed Felna's attendance and salary. |

### Merged 2026-09-13

Nihal's `feature/device-ui-fixes` (479cc87, 35b7728) and
`fix/device-department-overlap-error` (ef2049c) are merged into `main`
(81daa91). Full suite: **533 tests, green, 3.4 minutes** with `--parallel 4
--keepdb`.

- Checkboxes are drawn by the shared `.check` component; `StyledFormMixin`
  gives checkboxes and radios `check__input` instead of `input` (see
  UI_AND_ONBOARDING_CONVENTIONS.md).
- Both enrollment switches ("Attendance enabled", "Authorised for
  assigned-devices mode") start ticked for a new enrollment; editing keeps the
  saved values.
- Device page actions ("Enrollments", "Enroll an employee", "Open the
  enrollment used") moved into the page header; `.page__actions` wraps.
- Editing a device no longer invents a comm key (it had locked a live device
  out with 401s); the server-address status panel no longer reloads forever.
- Mapping a device to one department twice is a readable form error instead of
  an exclusion-violation page.
- `PASSWORD_HASHERS` is MD5 under `manage.py test` only (the full run fell from
  ~8.5 to ~3.4 minutes). Production is unaffected.
- Ajay's session, in the merge: removed the scheduling forms' `class=""`
  resets on checkboxes, which only existed to undo the old `input` class.

## Current checkpoint

- **Current deliverable:** P1 platform onboarding implemented; company setup and employee write workflows remain next. See [PLATFORM_IMPLEMENTATION.md](PLATFORM_IMPLEMENTATION.md) for files/functions and the UI workflow.
- **Actual code:** 22 implemented domain models, including the planned AuditLog; 13 registered apps and model-free base_template. P0 remains Verified. P1 is In progress; the earlier “backend complete” wording overstated authorization and workflow readiness.
- **Platform UI:** root routes to /platform/companies/ without membership; generated company identifiers, company create/edit/status, one master administrator with editable credentials/status, dated feature access and recent audit history work through forms.
- **Company UI:** existing lists remain read-only. Company-wide access is now restricted to unrestricted owner/company_admin; other roles/scopes fail closed until proper scoped views ship. Unimplemented Add/Export controls are explicitly disabled with reasons.
- **Design:** Warm Paper / Ink tokens and Sora; new platform tables use real DataTables with server-side paging/search/sorting, and database-backed selects use real Select2 while fixed choices use styled native selects. Responsive browser verification is required. Remaining component groups are not claimed complete.
- **Database:** existing PostgreSQL data/history preserved; two original auditlog migrations plus three additive corrections for Company defaults, the code sequence and administrator uniqueness. The root-catalogue change adds six migrations across five apps; with the 2026-09-12 designation correction the documented inventory is 86 models / 91 tables / 1,638 columns / 464 FKs. Nihal's organization/0004 is merged, so code and documents now agree.
- **Architecture/user contract:** modular Django monolith, accounts.User, Django-owned ORM/migrations; future FastAPI and workers reuse services. No DRF or duplicate persistence layer.
- **Hardware:** D1 remains unverified; the original “roughly a week” estimate is historical, not a current availability claim.
- **Next action (2026-09-15, after A11 part 1):** Leave (A10) is complete and simple. A11 is split into five simple parts (see "A11 plan" at the end); **A11 is complete** (parts 1–5: finalise/undo, bonus and deduction lines, joining/leaving mid-month, salary change mid-month, printable payslip). Ajay must have run `python manage.py migrate` for `payroll.0006` and `leaves.0002`. **A12 branch access** is agreed (see "A12 plan" at the end); **part 1, the permission list and access check, is done** (no migration). **A12 parts 2 and 3 are done** (Access page; company pages open by permission through `access_control/page_access.py` `BRANCH_PAGES`, sidebar "Company" section and "Your branches" card follow it); **parts 4, 5 and 6 are done** (the Employees area, Leave and Overtime, then Salary, limited by branch — each branch prepares its own salary, the owner/admin finalises); **part 7 is done** (the note for Nihal, [A12_BRANCH_ACCESS_FOR_NIHAL.md](A12_BRANCH_ACCESS_FOR_NIHAL.md); A12 is complete on Ajay's side). Ajay (2026-09-15): salary (A13) waits. **A16 3A data retrieval is done** (see "A16: SenseFace 3A data retrieval"); next is **mapping device users to employees, automated and from the employee list** (Ajay's request); also on the plan: **every employee (and other database-backed) picker uses our Select2 design** — Ajay named `employees/` (add an employee filter), `salary/overtime/` and `attendance/` (the Daily list, Nihal's, in his Select2 step); then the other plain selects (Record leave employee, Access branch filter, Create employee manager) (Ajay, 2026-09-15); **show whether each person's biometric is registered, and a Mapped / Not mapped badge, on the Employees list and the Device users list** (Ajay, 2026-09-15); and the two outage checks (3A end-to-end; 2A backlog on reconnect, where the automatic history request is not yet on); then A13 (plan first) and the leave-recalculation loose end on request. The September 2026 salary seed for company Ajay is in the git-ignored `.qa/seed_september_office.py` (check: `.qa/inspect_september_office.py`). N9 lists stay with Nihal; attendance code may be changed by Ajay's session only when a leave/salary step needs it (Ajay, 2026-09-15). Ajay's in-browser acceptance of A15, A10a and A10b is still pending. A10 → A11 → A12 → A13 was the prior sequence, not permission to proceed now. Nihal resumed 2026-09-15: **N9, N6, N5 and N8 merged** (office session; N5 brings migration `attendance.0004_corrections`, which Ajay runs). Nihal's pages get branch permissions only after the A12 part 7 note. A16 requires the office SenseFace 3A. Preserve completed setup, A5c, the paid-break fix, A14, A8 and the existing employee panel.
- **Environment:** no new .env variables.
- **Verification on 2026-09-07:** 124/124 tests pass on a fresh dedicated PostgreSQL test database (101 existing + 23 new); `check` clean; `makemigrations --check --dry-run` reports no changes; auditlog.0001 and .0002 applied successfully to the development database. Browser onboarding passed without seed_demo at 1440px, 768px and 375px. Full P1 employee onboarding is still pending.

## Phase tracker

| Phase | Status | Evidence required before completion | Current next action |
|---|---|---|---|
| P0 — Foundation/contracts | **Verified** | Runnable Django/PostgreSQL foundation, initial migrations/checks, tenancy and dependency decisions | Complete: migrations applied on PostgreSQL, 5/5 isolation tests green on Postgres, tenancy strategy + scoping code recorded |
| P1 — Company/people/calendar | In progress — platform onboarding delivered | Browser company setup, employee/history and access checks | Next: company organization/scheduling writes and scoped authorization, then employee lifecycle forms. Full P1 cold-start gate remains outstanding. |
| P2 — Leave | In progress — thin slice (2026-09-12): leave types, admin-recorded approved full-day leave, cancel | Approved full/half/hourly/partial-pay leave, optional balances, cancellation and concurrent-balance checks | A8 and A10 of the 2026-09-13 plan |
| P3 — Attendance simulation/manual | In progress — thin slice (2026-09-12): monthly calculation from authorised punches, first IN / last OUT | Shared ingestion/calculation pipeline, cross-device/retry/history tests, manual correction workflow | N1–N5 (Nihal) and A5 of the 2026-09-13 plan |
| P4 — Payroll | In progress — basic salary (2026-09-12): draft runs, fixed formula, payslip | Correct monthly/daily/hourly calculations, traceable lines, finalization and correction checks | A3, A4, A9 and A11 of the 2026-09-13 plan |
| P5 — Salary management | Not started | Payments/dues, adjustment and funded-advance recovery checks | After P4 |
| D1 — Real device | Waiting for hardware and P3 | Actual model/firmware/payload/retry/offline evidence; distinguish one-device from multi-device proof | Continue software phases while waiting |
| P6 — Pilot | Not started | End-to-end workflows, tenant/isolation checks, operational readiness and explicit manual/biometric release label | After P1–P5; D1 for biometric claim |
| P7 — Extensions | Deferred by release scope | Feature-specific acceptance checks; do not infer completion from model existence | Prioritize after initial client workflow is usable |

## Implementation evidence

Existing planning checks cover documentation field/relationship consistency and the diagram viewer only. The first implementation evidence is recorded in the session log below; it does not yet validate attendance calculations, leave balances, salary amounts or real hardware.

### Session log

```text
Session date: 2026-09-07
Phase: P1 platform-owner onboarding (first part of UI slice 2)
Implemented: root routing; companies list/create/detail/edit/status; new/existing
  administrator accounts and memberships; membership editing; feature changes;
  transactional append-only audit; actual themed DataTables + Select2.
Files/functions: see PLATFORM_IMPLEMENTATION.md for the complete inventory.
Models/migrations: planned AuditLog model (22 implemented total); additive
  auditlog.0001_initial + .0002_protect_audit_rows. No old migrations rewritten.
Checks actually run:
  - 124 tests PASS on PostgreSQL, 69.286 seconds in the final full-suite run.
  - manage.py check: no issues.
  - makemigrations --check --dry-run: no changes.
  - migrate: both auditlog migrations applied OK to the existing development DB.
  - Browser: separate fresh PostgreSQL QA DB with only a bootstrap root, then
    create company, new company admin, feature enablement, activation, company
    edit, membership edit and administrator login using UI forms; no seed_demo.
  - DataTables search, result counts; Select2 actual option interactions;
    desktop/tablet/mobile screenshots and computed styles checked.
  - No page horizontal overflow at 1440/768/375px; mobile menu open/Escape close.
Earlier failures resolved: full_clean requires temporary tenant context even for
  authorized platform writes; preliminary overlapping test runs collided, so all
  final checks ran sequentially in a dedicated test database. A proposed catalogue
  data migration conflicted with existing isolated test fixtures and was removed
  before development migration; onboarding initializes reference features instead.
Limits: company pages still lack write forms and granular scopes. They now fail
  closed for non-admin/restricted memberships. Support impersonation, packages,
  subscription workflows, remaining component groups, RLS and job scoping remain
  unfinished. No real-device/leave/payroll functionality is claimed.
Environment: no new variables; .env.example unchanged.
Exact next task: company authorization/scopes and organization/schedule writes;
  then employee lifecycle forms and the full P1 cold-start employee workflow.
```

```text
Session date: 2026-09-05
Attendance repository/workspace: D:\attendance_device (standalone; separate from Polymer)
Phase(s) worked: P0 — foundation
Implemented behavior:
  - Verified user-created project state: config package, 13 app folders, Django 6.1.1
    in venv, no db/migrations yet (clean slate).
  - Flagged + fixed: tenants, organization, workforce (since renamed to
    "employees") were NOT in INSTALLED_APPS.
  - Set AUTH_USER_MODEL = "accounts.User" before any migration.
  - Created custom accounts.User (AbstractUser, email login via custom UserManager,
    optional username, phone/timezone/language, created_at/updated_at) + admin.
  - Switched DATABASES to PostgreSQL via ATTENDANCE_DB_* env vars (12-factor);
    installed psycopg[binary] 3.3.5; added CONN_MAX_AGE.
  - Added common/ package with abstract bases TimeStamped, ActorTracked
    (TenantOwned deferred to P1 with Company). No new Django app / no new table.
Models/migrations/files changed:
  config/settings.py; accounts/models.py; accounts/admin.py; common/__init__.py;
  common/models.py; accounts/migrations/0001_initial.py (generated);
  docs/ENGINEERING_LEARNING_LOG.md + docs/TEAM_LEAD_PLAYBOOK.md (new).
Checks actually run and results:
  - manage.py check -> "System check identified no issues (0 silenced)".
  - get_user_model()._meta.label -> "accounts.User"; USERNAME_FIELD -> "email".
  - makemigrations -> accounts/0001_initial.py, depends on ('auth', ...),
    db_table accounts_user, custom manager registered.
Manual/simulated/real-device evidence: none (no attendance work this session).
Decisions adopted and outstanding:
  - ADOPTED: email-login custom user; PostgreSQL via env config; abstract bases
    in common/ (not a 14th app).
  - OUTSTANDING (P0 close-out): apply migration to fresh PostgreSQL (user-run);
    tenant-enforcement mechanism (ownership + same-company FK checks + RLS plan);
    83-model dependency/cycle map; then P1 Company/TenantOwned.
Known limitations or blockers:
  - Migration not yet applied to PostgreSQL (user creating DB/role + running
    migrate themselves; assistant did not handle the DB password).
Phase completion criteria still missing:
  - migrate on clean PostgreSQL; tenant context + initial isolation checks;
    recorded dependency/decision notes.
Exact next task:
  - User runs the migrate commands and pastes output; on success, record tenancy
    enforcement + model-dependency notes to close P0, then begin P1 (tenants.Company
    + TenantOwned base + company onboarding).
```

```text
Session date: 2026-09-05 (continued)
Phase(s) worked: P0 close-out / P1 slice 1 — tenant isolation foundation
Implemented behavior:
  - common/tenant.py: contextvars current-company + use_company() context manager.
  - common/models.py: TenantManager (fail-loud when no context) + TenantOwned
    abstract base (company FK, objects scoped, all_objects unscoped,
    base_manager_name=all_objects, save() auto-stamps company from context).
  - tenants/models.py: Company (tenant root; not TenantOwned).
  - accounts/models.py: CompanyMembership (first TenantOwned model; unique
    (company,user)); branch/dept M2M scopes deferred to P1 organization slice.
  - admin: Company registered; CompanyMembership admin uses all_objects.
Models/migrations/files changed:
  common/tenant.py (new); common/models.py; tenants/models.py; tenants/admin.py;
  accounts/models.py; accounts/admin.py; tenants/tests.py (new);
  tenants/migrations/0001_initial.py + accounts/migrations/0002_companymembership.py
  (generated); docs/ENGINEERING_LEARNING_LOG.md (Lesson 5).
Checks actually run and results:
  - manage.py check -> no issues.
  - makemigrations -> tenants/0001_initial (Company) + accounts/0002 (CompanyMembership).
  - Migration chain applied clean in order accounts.0001 -> tenants.0001 ->
    accounts.0002 (cross-app cycle auto-resolved by dependency graph).
  - 5/5 tenant-isolation tests PASS on in-memory SQLite (scoped list, get-by-id
    isolation, no-context fail-loud, unscoped-all, company auto-stamp).
Manual/simulated/real-device evidence: none (no attendance work).
Decisions adopted and outstanding:
  - ADOPTED: fail-loud scoped manager + all_objects escape hatch; company auto-stamp
    on save; CompanyMembership branch/dept M2M deferred to organization slice.
  - OUTSTANDING: run migrate + tests on PostgreSQL (user); request middleware +
    Celery base (next slices); composite (id, company_id) FKs on high-risk relations;
    RLS before P6 pilot.
Known limitations or blockers:
  - Isolation verified on SQLite only; PostgreSQL acceptance run is the user's step.
  - No web request path yet (middleware deferred to the P1 auth/login slice).
Exact next task:
  - User runs migrate + `manage.py test tenants` on PostgreSQL and pastes output.
    Then build the organization app (Branch/Department/Designation) as the next P1
    slice, followed by tenant middleware wired to CompanyMembership resolution.
```

```text
Session date: 2026-09-05 (continued)
Phase(s) worked: P0 sign-off + P1 slice 2 — organization structure
P0 CLOSED — evidence:
  - showmigrations on PostgreSQL: accounts.0001 [X], accounts.0002 [X],
    tenants.0001 [X] (user ran migrate; DB "attendance_system").
  - 5/5 tenant-isolation tests PASS on real PostgreSQL (not just SQLite).
Implemented behavior (P1 slice 2):
  - common/choices.py: ActiveStatus, DeviceAttendanceScope shared enums.
  - common/models.py: TenantOwned.validate_tenant_consistency() — every FK to a
    tenant-owned model must share the company; runs via full_clean(). Inherited
    by all future tenant models.
  - organization/models.py: Branch (unique (company,code); partial-unique single
    active default branch; device_attendance_scope_override), Department (FK
    Branch PROTECT; unique (branch,code) and (branch,name)), Designation (FK
    Department; nullable self-FK parent; hierarchy_level derived in save();
    unique (department,code); check constraint parent != self; clean() rejects
    self-parent, cross-department parent and hierarchy cycles).
  - organization/admin.py: all three registered via unscoped all_objects.
Models/migrations/files changed:
  common/choices.py (new); common/models.py; organization/models.py;
  organization/admin.py; organization/tests.py (new);
  organization/migrations/0001_initial.py (generated, 6 constraints);
  docs/ENGINEERING_LEARNING_LOG.md (Lesson 6).
Checks actually run and results:
  - manage.py check -> no issues.
  - makemigrations organization -> 0001_initial with all 6 constraints.
  - 14/14 tests PASS on real PostgreSQL (9 organization + 5 tenants), covering
    per-company scoping, duplicate code rejection, same code allowed in another
    company, second-active-default rejection, cross-company FK rejection,
    hierarchy_level derivation, self-parent, cycle and cross-department parent.
Decisions adopted and outstanding:
  - ADOPTED: DB constraints for single-row/raceable rules; application clean()
    only for multi-row traversal (cycle detection); shared enums in common/.
  - OUTSTANDING: organization/0001 not yet applied to the dev DB (user runs
    migrate); DB-level composite (id, company_id) FKs still to be added;
    tenant middleware; RLS before P6.
Known limitations or blockers:
  - validate_tenant_consistency() only runs when callers use full_clean();
    services must call it. DB composite-FK backstop still pending.
Exact next task:
  - User runs `manage.py migrate` to apply organization/0001. Then build the
    employees app (Employee, EmployeeAssignment with reusable dated employee_code,
    EmployeeCompensation) as P1 slice 3.
```

```text
Session date: 2026-09-06
Phase(s) worked: P1 slice 3 — app rename + employees domain
App rename (user-requested):
  - "workforce" renamed to "employees" BEFORE any migration existed, so there was
    no table rename and no migration history to rewrite. Old app directory deleted,
    new app created with startapp, INSTALLED_APPS updated.
  - Renamed across code + docs: MODEL_FIELD_DICTIONARY.md (the generator's single
    source of truth), DATABASE_MODEL_PLAN.md, DATABASE_SCHEMA.md,
    IMPLEMENTATION_ROADMAP.md, PROJECT_SETUP.md, accounts/models.py docstring.
    Generated artifacts (FULL_DATABASE_SCHEMA.md, ATTENDANCE_SCHEMA.dbml/.svg/.html,
    schema_diagrams/*.svg, SCHEMA_DATA.json) regenerated via
    `node docs/scripts/build_schema.cjs`; stale schema_diagrams/workforce.svg deleted.
  - Regeneration reported unchanged totals: 83 models, 12 apps, 1615 columns,
    453 FKs — confirming the rename did not alter the design.
  - settings.py also gained 'django.contrib.postgres' (framework app, no tables)
    because ExclusionConstraint requires it. Domain app count remains 13.
Implemented behavior:
  - common/db.py: TstzRange expression for tstzrange(from, to, '[)') ranges.
  - employees/models.py: Employee (permanent identity, public_id UUID, optional
    user, partial-unique (company,user)); EmployeeAssignment (reusable dated
    employee_code, branch/department/designation/manager, device scope override);
    EmployeeCompensation (monthly/daily/hourly dated pay history).
  - Database-enforced history rules via PostgreSQL ExclusionConstraint + btree_gist:
    no overlapping assignments per employee, no overlapping occupancy of
    (company, employee_code), no overlapping active/ended compensation per employee.
    Cancelled rows are excluded so a void row never reserves a code.
  - CheckConstraints: period end after start (assignment + compensation),
    positive base_rate. clean(): department-in-branch, designation-in-department,
    manager is not the employee.
Models/migrations/files changed:
  employees/{models,admin,tests}.py (new app); common/db.py (new);
  config/settings.py; accounts/models.py (docstring);
  employees/migrations/0001_initial.py (generated; BtreeGistExtension() inserted
  as the first operation); docs as listed above.
Checks actually run and results:
  - manage.py check -> no issues.
  - manage.py migrate -> employees.0001_initial applied OK on PostgreSQL.
  - Verified tables exist: employees_employee, employees_employeeassignment,
    employees_employeecompensation (no workforce_* tables).
  - FULL SUITE: 27/27 tests PASS on real PostgreSQL, including employee_code
    reusable after the prior interval ends, overlapping code rejected, history not
    transferred with a reused code, overlapping assignment rejected, cancelled row
    does not reserve a code, manager!=employee, designation-in-department,
    end-after-start, successive compensation allowed, overlapping compensation
    rejected, negative base_rate rejected.
Decisions adopted and outstanding:
  - ADOPTED: app name "employees"; ExclusionConstraint + btree_gist for all
    effective-dated non-overlap rules; cancelled excluded from period reservation.
  - OUTSTANDING: tenant middleware (web request path); DB-level composite
    (id, company_id) FKs; RLS before P6; scheduling models.
Known limitations or blockers:
  - No web request path yet; tenant context is set explicitly via use_company().
  - validate_tenant_consistency() still only runs when callers use full_clean().
Exact next task:
  - Build the tenant middleware wiring CompanyMembership -> tenant context for real
    requests, then the scheduling app (Shift, DepartmentShift, WeeklyOffRule,
    Holiday, CompanyAttendanceSettings) as P1 slice 4.
```

```text
Session date: 2026-09-06 (continued)
Phase(s) worked: P1 slice 4 — tenant middleware / request path
Implemented behavior:
  - accounts/services.py: resolve_active_company_id(user, requested_company_id)
    and get_active_memberships(user). Honours a session-selected company ONLY when
    the user holds an ACTIVE membership in it; otherwise falls back to a company
    they do belong to. Non-active memberships grant nothing. Uses all_objects
    deliberately (bootstrap: resolving the company precedes having a context).
  - common/middleware.py: TenantMiddleware — thin adapter; sets request.company_id,
    sets the tenant context, and ALWAYS clears it in a finally block so a reused
    worker thread cannot leak one tenant's context into the next request.
  - config/settings.py: registered after AuthenticationMiddleware (needs request.user).
Models/migrations/files changed:
  accounts/services.py (new); common/middleware.py (new); accounts/tests.py
  (rewritten); config/settings.py. No models, so NO migration.
Checks actually run and results:
  - manage.py check -> no issues.
  - makemigrations --check --dry-run -> "No changes detected" (no drift).
  - FULL SUITE: 37/37 tests PASS on real PostgreSQL, including context set for a
    member, anonymous gets none, context cleared after response, context cleared
    when the view raises, session cannot select a non-member company, session
    honoured when a member, invited/inactive membership grants nothing, and scoped
    .objects queries working inside a real request.
Decisions adopted and outstanding:
  - ADOPTED: business rule in a service (reusable by Celery/FastAPI), middleware
    stays a thin HTTP adapter; session company id treated as untrusted input;
    context reset in finally.
  - OUTSTANDING: Celery base task applying the same context (when workers arrive);
    DB-level composite (id, company_id) FKs; RLS before P6; scheduling models;
    login/company-switch UI.
Known limitations or blockers:
  - No login views or company-switcher UI yet; middleware is exercised by tests
    via RequestFactory, not yet by a real browser session.
  - validate_tenant_consistency() still only runs when callers use full_clean().
Exact next task:
  - Build the scheduling app (Shift, DepartmentShift, EmployeeShiftAssignment,
    CompanyAttendanceSettings, WeeklyOffRule, Holiday, HolidayWorkAssignment) as
    P1 slice 5 — the last P1 domain before P2 leave.
```

```text
Session date: 2026-09-06 (continued)
Phase(s) worked: P1 slice 5 — scheduling / calendar
Implemented behavior:
  - common/db.py: added DateRange (daterange) alongside TstzRange.
  - scheduling/models.py — 7 models:
    Shift (unique (company,code); positive scheduled_minutes; half-day <= full-day;
      clean() allows a night shift to end before it starts only when
      spans_next_day, and blocks an unpaid break consuming the whole shift),
    CompanyAttendanceSettings (one row per company via UniqueConstraint on company
      — the DB equivalent of the dictionary's O2O, since Django forbids overriding
      an abstract base's field; check constraint: single-shift mode requires
      company_shift; missing_punch_policy defaults to review_required so a device
      outage is never auto-absence),
    DepartmentShift (no duplicate department/shift period; at most one default per
      department at a time — both ExclusionConstraints),
    EmployeeShiftAssignment (no overlapping effective assignment per employee),
    WeeklyOffRule (no duplicate weekday rule per scope/time; Coalesce(branch,0)
      makes NULL = company-wide a comparable scope),
    Holiday (unique ACTIVE holiday per company/scope/date, same Coalesce trick;
      cancelling frees the date),
    HolidayWorkAssignment (XOR check: exactly one of holiday / weekly_off_rule;
      one live assignment per employee/date; clean() verifies the source actually
      applies on work_date). Working a recurring weekly off references the rule
      instead of deleting it.
Models/migrations/files changed:
  scheduling/{models,admin,tests}.py; common/db.py;
  scheduling/migrations/0001_initial.py (7 models, 13 constraints).
Checks actually run and results:
  - manage.py check -> no issues.
  - manage.py migrate -> scheduling.0001_initial applied OK on PostgreSQL.
  - FULL SUITE: 56/56 tests PASS on real PostgreSQL.
Decisions adopted and outstanding:
  - ADOPTED: Coalesce sentinel for nullable scope columns inside unique/exclusion
    constraints (SQL NULL != NULL would silently break them); XOR check constraint
    for exactly-one-source; exceptions recorded as rows referencing a rule rather
    than mutating/deleting the rule; CompanyAttendanceSettings O2O expressed as a
    unique FK (documented equivalence, not a divergence).
  - SIMPLIFICATION RECORDED: HolidayWorkAssignment uniqueness is per
    (company, employee, work_date) rather than per-source — stricter than the
    dictionary, since two contradictory assignments on one date are never valid.
  - OUTSTANDING: P1 workflow services (onboarding, transfer, salary revision),
    seeded roles/permissions, two-company demo fixture, access-scope enforcement;
    Celery tenant base; DB composite (id, company_id) FKs; RLS before P6.
Known limitations or blockers:
  - P1 has MODELS but not WORKFLOWS. No onboarding/transfer service, no UI, no
    seeded demo data. P1 must NOT be marked Verified on model existence alone.
  - No login views yet; middleware proven via RequestFactory, not a browser.
Exact next task:
  - P1 slice 6: company-onboarding and employee-onboarding SERVICES (transactional,
    idempotent) — create company + default branch + attendance settings; hire an
    employee with assignment + compensation + shift; transfer and salary revision
    that close the current dated interval and open the successor. Then the
    two-company demo fixture.
```

```text
Session date: 2026-09-06 (continued)
Phase(s) worked: P1 slice 6 — service layer
Implemented behavior:
  - common/services.py: create_validated(model, **kwargs) — builds, full_clean()s,
    then saves. This is what actually activates TenantOwned.validate_tenant_
    consistency() on every service write (previously only available, not enforced).
  - tenants/services.py: onboard_company() — atomic; creates Company + default
    Branch + CompanyAttendanceSettings; idempotent on company code via
    get_or_create so a retried onboarding cannot duplicate. Settings default to
    department_shifts mode because single-shift mode requires a shift that does
    not exist yet at onboarding.
  - employees/services.py: hire_employee() (atomic: Employee + EmployeeAssignment
    + EmployeeCompensation + optional EmployeeShiftAssignment; currency defaults
    from company); transfer_employee() and revise_compensation() — both lock the
    open dated row with select_for_update(), close it (effective_to + status
    ended), then insert the successor. Unspecified attributes carry forward.
Models/migrations/files changed:
  common/services.py (new); tenants/services.py (new); employees/services.py (new);
  tenants/tests_services.py (new); employees/tests_services.py (new).
  NO models added -> NO migration.
Checks actually run and results:
  - manage.py check -> no issues; makemigrations --check -> "No changes detected".
  - FULL SUITE: 75/75 tests PASS on real PostgreSQL (19 new service tests),
    including: onboarding creates all three rows; onboarding idempotent on code;
    a failure part-way rolls back the company too; hire creates employee+
    assignment+compensation; a failed hire leaves zero partial rows; transfer
    closes the old interval and opens a new one; transfer carries forward
    unspecified attributes; backdated transfer/revision rejected; employee history
    stays distinct after the employee_code is reused by another person; a
    mid-month raise leaves both compensation periods queryable.
Decisions adopted and outstanding:
  - ADOPTED: all business writes go through services; services use
    create_validated() so full_clean() (and tenant-consistency) always runs;
    close-then-open ordering for dated history (insert-then-close would violate
    the exclusion constraint); select_for_update() on the open row.
  - RECORDED LIMIT: hire_employee is not idempotent by key; it is blocked by the
    (company, employee_code) exclusion constraint instead. An idempotency key
    belongs with the API phase.
  - OUTSTANDING: seeded roles/permissions + access-scope enforcement; two-company
    demo fixture; login/company-switch UI; Celery tenant base; DB composite
    (id, company_id) FKs; RLS before P6.
Known limitations or blockers:
  - Still no UI/login. P1 workflows exist as services and are proven by tests, not
    yet by a browser walkthrough.
  - access_control app still has no models; permission ceilings/scope not enforced.
Exact next task:
  - P1 slice 7: access_control models (AccessPermission, DesignationPermission,
    EmployeePermissionOverride) plus an effective-permission resolution service and
    the seeded two-company demo fixture, which together satisfy the remaining P1
    completion evidence.
```

```text
Session date: 2026-09-06 (continued)
Phase(s) worked: P1 slice 7 — access control / permissions
USER INSTRUCTION RECORDED: do NOT build the admin panel or any product UI without
  asking first — the user will supply the admin-panel design. Backend work
  continues meanwhile. (Also saved to assistant memory.)
Implemented behavior:
  - tenants/models.py: Feature (global catalogue, not TenantOwned) and
    CompanyFeature (dated per-company enable/disable with limits JSON; exclusion
    constraint prevents overlapping active rows of the same effect).
  - accounts/models.py: closed the previously deferred gap — CompanyMembership now
    has allowed_branches / allowed_departments M2M and last_access_at.
  - access_control/models.py: AccessPermission (global catalogue, unique code such
    as "leave.approve", action enum, is_sensitive); DesignationPermission (dated
    default/allowed/denied per designation, can_delegate, one effective rule per
    designation/permission via exclusion constraint, clean() enforces the parent
    hierarchy ceiling); EmployeePermissionOverride (dated grant/revoke, optional
    branch/department scopes, one live override per employee/permission).
  - access_control/services.py: has_permission(employee, code, at),
    is_feature_enabled(), get_current_designation(), get_effective_permissions().
    Resolution order: active permission -> company feature enabled -> employee
    override -> designation rule -> DEFAULT DENY. Explicit disable beats enable.
    All lookups dated, so historical answers are correct.
Models/migrations/files changed:
  tenants/models.py; accounts/models.py; access_control/{models,services,tests}.py;
  migrations: tenants/0002_feature_companyfeature, access_control/0001_initial,
  accounts/0003_companymembership_allowed_branches_and_more.
BUG FOUND AND FIXED (important):
  - Full suite failed on a FRESH test database with "data type bigint has no
    default operator class for access method gist". btree_gist was created in
    employees/0001, but tenants/0002 uses an ExclusionConstraint and does not
    depend on employees, so on a clean database it could run first.
  - `manage.py migrate` on the dev DB succeeded because the extension already
    existed — the bug was only visible when a schema was built from scratch.
  - Fix: moved BtreeGistExtension() into tenants/0001_initial, the earliest
    migration every tenant-owned app depends on. CreateExtension is
    "IF NOT EXISTS", so the duplicate in employees/0001 stays harmless.
Checks actually run and results:
  - manage.py check -> no issues; makemigrations --check -> "No changes detected".
  - manage.py migrate -> tenants.0002, access_control.0001, accounts.0003 applied.
  - FULL SUITE: 89/89 tests PASS on a test database built FROM SCRATCH (14 new),
    including default-deny, enabling a feature grants nobody its actions,
    designation allowed/denied/default, feature disable beating enable, a company
    without the feature denied despite an allowed rule, override grant beating a
    missing rule, override revoke beating designation-allowed, dated answers
    (denied in March, allowed in June), parent-denies-child-cannot-be-allowed, and
    the effective-permission set.
Decisions adopted and outstanding:
  - ADOPTED: default deny; feature gate is necessary but not sufficient; explicit
    disable beats enable; permission answers are dated; hierarchy ceiling enforced
    in clean() (chain traversal), uniqueness/overlap in the database.
  - OUTSTANDING: two-company demo seed command; UI (blocked pending the user's
    design); Celery tenant base; DB composite (id, company_id) FKs; RLS before P6.
Known limitations or blockers:
  - No UI yet, by user instruction — ask for the admin-panel design before building.
  - Branch/department scope fields exist on overrides/memberships but scope-level
    filtering is not yet applied inside queries (permission answers yes/no only).
Exact next task:
  - P1 slice 8: `manage.py seed_demo` management command creating two companies
    with branches, departments, designations, employees, shifts, holidays,
    permissions and a reused employee code — the reusable synthetic demonstration
    P1 requires, and the data the future UI will display.
```

```text
Session date: 2026-09-06 (continued)
Phase(s) worked: P1 slice 8 — termination service + synthetic demo seed
Implemented behavior:
  - employees/services.py: terminate_employee() — atomic; closes the open
    assignment and compensation intervals, sets employment_status and
    leaving_date. Deletes nothing; closing the assignment is what frees the
    employee_code for a later non-overlapping holder.
  - tenants/management/commands/seed_demo.py: builds the P1 synthetic
    demonstration. Northwind Textiles (DEMO-NWT): 2 branches, 3 departments,
    5 designations with a parent hierarchy, day + night shifts, Friday weekly
    off, 2 holidays, 7 employees on monthly/daily/hourly bases, one WITH a login
    and the rest without, a transfer (Nusrat -> Sales/Chittagong), a termination
    (Karim) and the REUSED code NWT-014 reissued to Sadia afterwards. Sunrise
    Logistics (DEMO-SNR): 1 employee deliberately reusing code NWT-001 to show
    codes are unique per company, not globally; payroll feature NOT enabled.
  - Safety: refuses to run when DEBUG is False unless --force; company codes are
    prefixed DEMO- and every seeded employee carries metadata["demo"]=True.
  - Idempotent: re-running skips companies that already have employees.
Models/migrations/files changed:
  employees/services.py; tenants/management/{__init__,commands/__init__}.py;
  tenants/management/commands/seed_demo.py; tenants/tests_seed.py.
  NO models added -> NO migration.
Checks actually run and results:
  - manage.py check -> no issues; makemigrations --check -> no changes.
  - manage.py seed_demo -> created both companies; re-run reported
    "already seeded - skipping" (idempotency confirmed against the dev DB).
  - Inspected: NWT-014 held by employee #6 (2023-03-01..2024-02-01) then by
    employee #7 (2024-05-01..open) — two distinct people, no overlap.
  - FULL SUITE: 101/101 tests PASS on PostgreSQL (12 new).
NOTE — the guard proved itself:
  - The suite first failed with 8 errors: "DEBUG is False. Refusing to seed
    synthetic data without --force." Django forces DEBUG=False under test, so the
    guard fired as designed. Fixed by passing --force in tests and ADDING a test
    that asserts the unforced call raises and creates nothing. The guard was not
    weakened.
Decisions adopted and outstanding:
  - ADOPTED: synthetic data is environment-guarded, prefixed and flagged;
    termination closes intervals rather than deleting; seed doubles as executable
    documentation of the identity/history rules.
  - OUTSTANDING: UI — BLOCKED PENDING THE USER'S ADMIN-PANEL DESIGN (user
    instruction, also saved to assistant memory: ask before building any UI).
    Also: Celery tenant base; DB composite (id, company_id) FKs; RLS before P6;
    branch/department scope filtering inside queries.
Known limitations or blockers:
  - P1 cannot be marked Verified: its completion evidence requires the workflow
    to be exercised through pages ("another tenant cannot read/change the
    employee through pages, IDs, exports or jobs"). Isolation is proven at the
    ORM/service layer by tests, NOT yet through a browser.
Exact next task:
  - ASK THE USER FOR THE ADMIN-PANEL DESIGN, then build the P1 UI (login,
    dashboard, company switcher, employee list/detail, hire/transfer/revise
    forms) on top of the existing services. If the user prefers to defer the UI,
    the next backend option is P2 leave models.
```

## Decisions to record during implementation

Record adopted choices and their effect in the implementation session below. Open items include the standalone target, concrete tenant database enforcement, salary proration for mid-period changes, paid-time conversion and holiday pay by rate basis, first-client leave balance rules, penalty sequence/stacking, historical policy reconstruction and eventual billing seat definition. See P0 for when each decision is needed; do not block unrelated work on a decision that belongs to a later phase.

## Session update template

Append a dated entry after each implementation session and update the checkpoint/phase tracker above:

```text
Session date:
Attendance repository/workspace:
Phase(s) worked:
Implemented behavior:
Models/migrations/files changed:
Checks actually run and results:
Manual/simulated/real-device evidence:
Decisions adopted and outstanding:
Known limitations or blockers:
Phase completion criteria still missing:
Exact next task:
```

Use Not started / In progress / Verified / Blocked / Deferred for implementation work. Waiting for the physical device is a condition on D1, not a blocker for all phases. Mark a phase Verified only after its workflow and acceptance criteria are met, not merely after its schema is added.

```text
Session date: 2026-09-06 (continued)
Phase(s) worked: P1 UI — admin panel, first pass (INCOMPLETE, corrected below)
Implemented behavior:
  - Design system from WARM_PAPER_INK_SPEC.md + design_reference/ form:
    base_template/static/base_template/css/{tokens,base,components,shell}.css.
    Zero hard-coded hex outside tokens.css (verified by grep). Contrast
    recalculated for the one colour introduced (--on-accent-soft, 9.35:1 AAA).
  - Shell: sidebar (ink active block, inline SVG icons), topbar (search, company
    switcher, user), breadcrumbs, page furniture, empty states, alerts.
  - Pages: login, dashboard, employee list (search/status filter/pagination with
    real count), branch list, department list.
  - accounts/services.py + base_template/context_processors.py power the company
    switcher; switch_company re-validates the submitted id against active
    memberships before honouring it.
  - seed_demo now also creates logins + CompanyMembership rows so the panel is
    reachable (group.admin@demo.test belongs to BOTH demo companies).
Checks actually run and results:
  - manage.py check clean; 101/101 tests still pass on PostgreSQL.
  - Browser-verified: tenant switching genuinely re-scopes (Northwind 7 employees
    / 2 branches -> Sunrise 1 / 1); reused code NWT-014 visibly held by two
    different people; transfer visible (Nusrat now Chittagong/Sales); mobile 375px
    has no page-level horizontal scroll, sidebar collapses, table scrolls in-card.
  - Computed styles match the spec (body, buttons, inputs and all states, labels,
    thead, zebra, numeric alignment, badges, pagination).
BUGS FOUND BY LOOKING, NOT BY READING MARKUP:
  - A multi-line {# ... #} comment rendered as visible text in the topbar; Django's
    {# #} is single-line only. Replaced with {% comment %}; grepped for others.
  - Table rows measured 44.5px against the spec's ~38px (body leading inflating
    cells). Cell line-height tightened; plain rows now 38.1px.
GAP FOUND BY THE USER (this is the important entry):
  - Signing in as the ROOT/platform owner yields "You are not a member of any
    company" and nothing else. Correct per DATABASE_SCHEMA.md §14 (root needs no
    membership) but a dead end: there is NO platform surface.
  - The panel is READ-ONLY. Every "Add ..." control is <button type="button"> with
    no handler. Nothing in the UI can create a company, membership, branch,
    department, designation or employee.
  - The dependency chain company -> membership -> branch -> department ->
    designation -> employee has no entry point, so from an EMPTY database the
    panel is unusable. It only demonstrated well because seed_demo supplied the
    data — a builder-seeded demo exercises the read path and skips the write path.
  - Services already exist and are tested for onboard_company, hire_employee,
    transfer_employee, revise_compensation, terminate_employee. The missing piece
    is forms + POST handlers, not domain logic.
Decisions adopted and outstanding:
  - ADOPTED (now safeguards 6-9 in TEAM_LEAD_PLAYBOOK.md): cold-start test; no
    dead controls; name the persona before building; read and write ship together.
  - REJECTED: giving the superuser a CompanyMembership to make pages work. That
    would make the root bypass the normal tenant-query path, which
    DATABASE_SCHEMA.md §14 forbids. The fix is a platform area.
Known limitations or blockers:
  - P1 CANNOT be marked Verified: its evidence requires onboarding an employee
    "through a normal workflow", which is impossible in the UI today.
  - No Select2 / DataTables / date picker / modal components yet; tables are
    server-rendered with hand-built pagination.
Exact next task:
  - P1 UI slice 2 — PLATFORM SURFACE + WRITE FLOWS, in this order:
      (a) platform area for is_superuser: company list, create company (calls
          onboard_company), grant a user a CompanyMembership, toggle features;
      (b) company setup writes: branch, department, designation create/edit;
      (c) employee writes: hire form (hire_employee), transfer, revise salary,
          terminate.
    Acceptance is the cold-start test: drop into an EMPTY database and reach a
    working employee list using only the browser, with seed_demo never run.
```

## 2026-09-10 — organisation catalogue UI (Nihal, device workstream)

Phases 0, 0.5, 1, 2 and 3 of the organisation-side brief. Ajay away; no
collision risk, but see the branch note below before merging.

### What was actually run

```
manage.py test                     347 tests, OK   (283 at Phase 0, +64 added)
manage.py check                    clean
makemigrations --check --dry-run   No changes detected
```

No schema change was needed in any phase; every table already existed.

Cold start verified end to end on an empty database, browser POSTs only,
`seed_demo` never run: root created "Software" and "Developer" in the
catalogue, a company adopted Software into Head Office with the Developer
title, and Nadia Khan was hired into Head Office / Software / Developer with
code E-1.

Screens checked at 1440, 768 and 375 px: no horizontal overflow, tables
scroll inside their own container, the two-column form grid collapses to one.

### Phase 0 — merged code and database rebuild

Rebuilt from an empty PostgreSQL database: 25 migrations, seed_demo, 283
tests green.

**Discrepancy worth correcting.** The brief said to take the merged code from
`origin/main`. `main` is still at `4eb6615` and contains **neither**
workstream — `devices/models.py` is a 3-line stub there and `CompanyDepartment`
does not exist. The merge is real but lives on
`origin/feature/company-org-setup` (`3015f13`, "Merge the device integration
and move it onto the company adoption rows"), which contains all 14 device
commits. Work continued from that commit. `main` was deliberately **not**
fast-forwarded: publishing Ajay's feature branch as trunk while he is away is
his call, not mine. It is a clean fast-forward whenever he wants it.

Also moved a personal ngrok hostname out of the shared `ALLOWED_HOSTS`
default into `.env`.

### Phase 0.5 — finishing the schema move

**One stale reference found in the whole project**, the known one:
`organization/views.py:50` counted `Count("departments")`, the reverse
accessor of the tenant-owned Department the catalogue replaced. Every request
to the branch list raised FieldError. Now counts `company_departments`.

Swept `Count(`/`Sum(`/`annotate(`/`select_related(`/`prefetch_related(`/
`order_by(`/`values(`/`values_list(` across every app's `.py`, plus
department/designation references in `.html`. Nothing else was broken. The
templates that looked wrong are correct: `CompanyDepartment` and
`CompanyDesignation` expose read-through `code`/`name` properties, so
`{{ d.name }}` resolves to the catalogue value.

**Why it survived a green suite:** `organization/` and `base_template/` had
zero view tests — nothing ever executed the query. Added
`organization/tests_views.py` (12 tests): every organisation and shell page
now gets a logged-in request asserting 200 **and** a real value read off the
response. Verified the regression test earns its place by reintroducing the
old accessor — it fails with the original FieldError and passes once reverted.

### Phase 1 — root catalogue screens

Eight screens under `/platform/catalogue/`: list, create, edit and
activate/deactivate for departments and job titles, linked from the root
sidebar. `is_superuser` only; a company administrator gets 403 on all eight,
asserted rather than assumed. No superuser is given a CompanyMembership.

Never hard-deletes: the edit and status screens list which companies use a
row so the consequence is visible, and deactivation stops new adoptions while
existing ones keep working. Uniqueness collisions are field errors, not 500s.
An already-adopted title cannot be moved to another department.

**Judgement call:** the catalogue got its own `catalogue` URL namespace
rather than reusing `organization`. Two includes of one namespace raises
`urls.W005` and broke the company sidebar's `branch_list` reverse.
`base_template`'s shell treats that namespace as a platform surface.

### Phase 2 — company adopts a department

One screen: pick a branch and a catalogue department, then the job titles
that branch uses. Adoption plus titles are written in one transaction with
the audit row, and the audit snapshot includes the title list.

Three refusals carry the rules: a title from another department (and the
multiselect never offers it), a second adoption of the same department into
one branch (reported on the department field, not page-level), and removing a
title employees hold (a readable field error, not a ProtectedError page).
Unticking deactivates; re-ticking reactivates the same row. Branch and
department are fixed once adopted.

### Phase 3 — hire an employee

Calls `employees.services.hire_employee`; no domain logic reimplemented.
Branch, department and job title are dependent Select2 fields, each narrowing
the next, with the chain re-checked server-side. Start date is stored
timezone-aware in the company's zone.

`employee_code` reuse is enforced by the exclusion constraint. Django
validates constraints inside `full_clean()`, so the failure arrives named
after the constraint; it is translated into a readable field error. A code
**is** reusable once the previous placement closes — covered by a test that
hires, ends the placement, then hires someone else on the same code.

The employee list's "Add employee (coming next)" button is now a working
"Hire employee" link, and the company sidebar's Departments entry points at
the new adoption screen instead of the old read-only page.

### Known limitations / still open

- `main` has neither workstream; needs Ajay's decision (see Phase 0).
- The old read-only `/departments/` page still exists and is no longer linked
  from the sidebar. Left in place rather than removed unilaterally.
- Transfer, revise-salary and terminate flows remain unbuilt; their services
  exist and are tested.
- Device work: the offline/backlog test on the SenseFace 2A is still not run,
  and writing users to the device is limited to what was verified on the
  hardware.

### Exact next task

Employee lifecycle writes on top of Phase 3: transfer (`transfer_employee`),
revise compensation (`revise_compensation`) and terminate
(`terminate_employee`). All three services exist and are tested; the missing
piece is forms and POST handlers, exactly as the hire flow was.

## 2026-09-12 — device server address from the software (Nihal, device workstream)

Branch `feature/device-server-address`, on top of `main`.

An administrator can now change a device's server address from the device edit
form. The rule that kept it out of `WRITABLE_OPTIONS` has not been relaxed —
a wrong address still strands the hardware, and the software still cannot
revert a device it can no longer reach. What changed is the order of
operations: **the address is proved to reach this server before the device is
told anything.**

The server fetches its own `/iclock/serveraddress-check` endpoint at the
candidate address with a one-time token and requires a reply signed with this
deployment's `SECRET_KEY`, so "reachable" means "reaches *us*", not "something
answered". Only then is the change queued. The new address is saved as current
only when a request actually arrives from the device on that hostname — never
on the device's own `Return=0`, which it sends before it tries. If it never
arrives, the two failures are told apart and worded differently: still checking
in at the old address (it ignored the command, nothing on the device changed)
versus gone silent (it switched and cannot reach us, and only the terminal can
undo that — the page names the exact old address, port and menu path).

No Celery, no worker: states advance on the device's own requests, and the
deadline is judged whenever the status is read.

New model `DeviceServerAddressChange` and three columns on `BiometricDevice`
(`server_scheme`, `server_host`, `server_port`), in `devices/0003`.

### Proved on the SenseFace 2A (ZAM70-NF24HA-Ver3.0.15, PushSDK 3.0.4S)

- `IclockSvrIP` / `IclockSvrPort` are the option names. Read back empty before
  the write and holding the hostname after it.
- **One option per `SET OPTION` command.** A tab-separated pair answers
  `Return=0` and is swallowed whole as the value of the first option — the same
  trap as the lowercase `DATA UPDATE user` field names.
- **No backup or secondary server option exists on this firmware**, and the
  server address is not readable at all (~350 candidate names probed, plus
  `INFO`, `CHECK` and `DATA QUERY tablename=options|config|network`). The
  software can only observe where a request arrived from.
- Step 1 caught every failure without touching the device: dead tunnel,
  unresolvable host, wrong port, http-vs-https, and a hostname missing from
  `ALLOWED_HOSTS`.
- Live hardware also surfaced a race the tests had not: the device polls every
  ~10s, so a check-in lands inside the probe window. It was confirming an
  attempt that had not been sent and flipping it out of `checking` mid-probe,
  which broke the probe's own token lookup. Only a *sent* attempt is now
  advanced by a device request; there is a regression test for it.

### Known limitations / still open

- The hardware success path pointed the device at the address it was already
  using, so every branch was safe. A change to a **different** address, and the
  deliberate lost-device recovery, still need doing with someone at the
  terminal.
- The device detail page overflows horizontally by 8px at 375px, caused by the
  pre-existing "Retire device" button in `page__actions`. Not touched here.
  *(Fixed 2026-09-13: `.page__actions` now wraps, in `feature/device-ui-fixes`.)*
- Devices whose address was typed in by hand show "not confirmed yet" until
  their first change; there is no backfill, deliberately, because we have no
  evidence of where they point until a request arrives.


## 2026-09-14 — N1b: a day closes on a rule, and attendance is live (Nihal)

Branch `feature/n1b-day-close`, on top of `main` (A5 merged in).

**A day owns the scans between its own opening and its close** — the next shift
start, or 24 hours after this shift started, whichever comes first
(`attendance/day_window.py`, `build_windows()`). The windows are built as one
contiguous chain across the range, so no scan falls in a gap and none lands in
two days. One rule covers three cases: a second shift the same day ends the
first, a night shift keeps the 06:00 check-out it began, and a day off owns its
own scans instead of extending the day before.

**While a day is open, a trailing OUT is a break-out, not a check-out.** That
was the bug that made somebody's lunch read as going home. When the day closes,
a trailing OUT becomes the check-out; a day that closes on an IN is checked out
at the shift's scheduled end with `review_status = needs_review` and the reason
"check-out by rule, no scan", and counts up to that end. Those days are the
review list N5 will show.

**Minutes are measured against the shift, not the scans:**

| | |
|---|---|
| `worked_minutes` | in-office time between the scheduled start and end, plus the paid part of the break. No overtime in it. |
| `calculated_overtime_minutes` | in-office time after the scheduled end, delayed by `Shift.overtime_after_minutes` |
| (neither) | time before the scheduled start — arriving early is normal, not overtime, and not paid. The real check-in time is still shown. |

**Attendance is live.** There is no Calculate button. `attendance.services`
exposes `recalculate()` (a date range), `refresh()` (bring a range up to date
only where it can have moved) and `recalculate_for_punches()`; device ingestion
calls the last one after a punch batch lands, and every read path calls
`refresh()`. `calculate_attendance()` is kept as a month wrapper so payroll's
call sites are unchanged. A day inside a **posted** `PayrollRun` is never
rewritten — `locked_ranges()` reads `PayrollPeriod.start_date`/`end_date`
(the model has no year/month columns).

Taking A5 in: an employee's own shift wins, and `shift_for` ignores it unless
the employee is named, so both lookups pass `employee_id=` now. The same
14:00–22:00 day reads 480 regular minutes on the employee's evening shift and
240 regular plus overtime on the company's 09:00–18:00 one.

### Things this cost

- A duplicate-scan window that compared each scan only to the last **kept** one
  let a steady stutter through as a phantom break-out. It chains from the
  previous scan now, kept or dropped.
- `refresh()` treated "nothing stored" as "settled history" and skipped a range
  that had never been built. It now requires `anything_stored and not
  open_days and not reaches_today` before it skips.
- `AttendanceRecord.delete()` hit `ProtectedError` — sessions PROTECT
  allocations. The override clears sessions, then allocations.
- `--parallel` needs `tblib` (added to requirements.txt), and `--parallel`
  with `--keepdb` reuses stale worker clones after a migration.

## 2026-09-14 — N3: the "Now" badge on the Employees page (Nihal)

Branch `feature/n3-in-office-badge`, on top of `feature/n1b-day-close`.

A **Now** column on the Employees page says where each person is, from today's
scans. `attendance/live_status.py` (`statuses_for(company_id, employee_ids=,
now=)`) derives it on read through the same `day_window` + `pairing` code the
calendar uses, so the badge and the calendar can never tell different stories
about the same day. **It writes nothing** — there is a test asserting no
`AttendanceRecord` appears from rendering the list.

| Badge | Tone | When |
|---|---|---|
| In office | success | the last scan today was an IN |
| On break | warning | the last scan was an OUT and the shift is still running |
| Left | neutral | the last scan was an OUT and the shift has ended (or the day has closed) |
| Not in yet | neutral | no scans, and the grace has not run out |
| Absent | danger | no scans, and shift start + `grace_in_minutes` has passed |
| On leave | info | an approved/reserved/consumed `LeaveDay` for today |
| Off today | neutral | a weekly off or a holiday — unless they scanned in anyway, in which case it says where they are |
| No shift | neutral | a working day with no shift to judge against |

"Absent" here is a **live reading, not the stored one**. The record does not
call a day absent until it closes (DEVICE_ATTENDANCE_POLICY.md step 7); the
badge says so as soon as somebody is late enough to be missing, which is the
question the page is being asked. Splitting "Left" from "On break" by the shift
end is the same kind of choice: the stored record keeps the day open until it
closes, which is right for deciding a check-out, but a badge answering "where
are they now" must not read "On break" all evening because somebody left at six.
The next day starts fresh — yesterday's check-out says nothing about this
morning.

`attendance/static/attendance/js/now_badge.js` repolls
`attendance:attendance_now` once a minute and repaints only the cells. Once a
minute, not once a second: the data only moves when somebody walks past a
terminal. Cells are rebuilt as elements, not `innerHTML` — the label is ours,
but this rewrites sixty times an hour and a template string here would be the
one place an injection could hide. A failed poll is silent; the column on
screen is still the last good answer.

The column is correct **before any script runs** — `base_template/views.py`
fills it server-side in one pass for the whole page (punches, placements, leave
and calendar fetched once, not per row). The endpoint is login-gated and
tenant-scoped: another company asking for these employee ids gets `{}`.

`employee_list.html` and `base_template/views.py` are shared files; `main` was
pulled immediately before touching them.

**No new migration, no new environment variable.** 21 tests in
`attendance/tests_now_badge.py`; checked at 1440, 768 and 375 px.


## 2026-09-14 — N7: the payslip, redesigned (Nihal)

Branch `feature/n7-payslip`, from clean `main`. Template and CSS only:
`payroll/templates/payroll/payslip.html`, a new
`payroll/static/payroll/css/payslip.css`, and a test file. No payroll view,
service or calculation was changed — the page uses exactly the context the
view already passed.

It reads top to bottom the way a paper payslip is read:

1. **Who and which month.** Employee name, code, Designation, Department and
   branch beside the pay period, its dates, and the pay basis and rate. The
   page head shows the run's **real status** — Draft or Finalised — where the
   old page always said "Draft".
2. **Three figures.** Gross earnings, deductions, and **net pay as the one
   hero figure** (`metric--hero`, per the style guide: one hero only). Where
   three figures fall to two per row (≤1100 px), net pay takes its own row
   rather than sitting half-width under the others.
3. **Earnings beside deductions**, as separate tables, each closed by its
   total; the deductions table ends with net pay under an ink rule. Every
   line carries **its basis underneath**, e.g. "Monthly salary", "11 days ×
   2,000.00 a day", "12 h × 150.00", "340 minutes short of the shift across
   the month". A penalty names its rule and the dates (with minutes late),
   and **Waive** sits on that line while the run is a draft. A waived
   penalty is listed under the table as "Waived, not deducted", with who
   waived it.
4. **The month's attendance** as a strip of small figures (absent in red when
   there are any), a **Calendar view** link to that employee's N2 calendar for
   the same month, and the salary rules in the card footer.

Every amount goes through `{% load money %}` / `|money`. Print hides the
sidebar, topbar, breadcrumbs and buttons and keeps the two tables side by
side.

The table component has no `tfoot` styles, so totals rendered with 1px
padding and centred labels (the old payslip had the same). `payslip.css`
gives them the body cells' rhythm. That fix is local to the payslip; other
tables with a `tfoot` still have the gap.

Checked on Northwind's September draft at 1440, 768 and 375 px: no page
overflow, and neither table scrolls at 375. 8 tests in
`payroll/tests_payslip.py` (layout and wording only — they reuse the August
fixture from `tests_basic.EndToEndTests`).

### Found along the way — pushed separately

Generating that September draft crashed:
`IntegrityError: null value in column "scheduled_start_at"`. My bug from N1b:
an employee with **no shift** (department mode, their department has none,
another department does) got a record on a weekly off or holiday with no
scheduled start. Before N1b such an employee got no record on any day; N1b
checked that for working days only. Fixed on
**`fix/attendance-no-shift-day-off`** (3 regression tests). Punch ingestion
was never affected — `recalculate_for_punches` catches the error — but
Generate salary and any page calling `refresh()` for that employee were.

## 2026-09-14 — N4: which devices count, and Re-check punches (Nihal)

Branch `feature/n4-device-scope`, from clean `main` (after A9). No migration:
every column already existed — `CompanyAttendanceSettings.device_attendance_scope`,
the branch and employee-assignment overrides, `assigned_device_authorized` —
and so did the decision engine (`devices/services/authorization.py`). What was
missing was a way to choose the rule and a way to apply a changed rule to past
punches.

**Page:** Devices → **Which devices count** (`/devices/attendance-rules/`),
linked from the device list and the punch list. For A14's menu: add it under
Devices.

- **Punches count on** — the four options as cards, each with what it means:
  assigned devices only / department devices / branch devices / company
  devices. Saving goes through `attendance_rules.set_company_scope()`:
  permission re-checked in the service, `settings_version` bumped, and an audit
  record whose `before_data` carries the old scope. That previous value is what
  lets a late punch from an offline device still be judged by the rule in force
  when it was made — there is a test for exactly that. If a branch or employees
  have their own rule, the card says so.
- **Punches that don't count** — a From/To range (default: the last 30 days,
  in company time), a table of why punches were left out and what fixes each
  reason, with the count linking to the punch list.
- **Re-check N punches** — a separate POST for exactly the range shown.

**Where it lives.** The plan put the scope in Attendance settings, which is
`scheduling/`. It is on a Devices page instead so `scheduling/` was not
touched, and because choosing the rule and re-checking the punches it affects
belong on one screen. The company column is the same one either way.
**Decided by Ajay, 2026-09-15:** the company device scope stays on Devices →
Which devices count.

**What a re-check does** (`attendance_rules.recheck_punches()`):

- Takes every punch in the range whose status keeps it out of attendance
  (`EXCLUDING_STATUSES` + `policy_unresolved`) and judges it again **under the
  settings in force now** — `authorization.evaluate(..., policy_at=now)`.
  Only the policy switches move to now: the scope chain, the device grant and
  attendance enabled. Who the punch belongs to is still resolved at the punch's
  own time (device user numbers are reused), and so are the employee's placement
  and the device's department links.
- **Never touches a punch that already counts.** Tightening a rule cannot
  quietly take away a day somebody was credited for.
- **Skips days inside a finalised salary month** — their punches are not even
  re-judged.
- Records `recheck` (when, who, previous status) in each punch's
  `authorization_snapshot`, and one `punches.rechecked` audit row holding every
  punch's before and after status.
- After the commit, rebuilds attendance for the employee-days of punches that
  now count (`recalculate_for_punches`).

Ingestion is unchanged: `policy_at` defaults to the punch time.

A punch from before a person's enrollment on that device started stays
excluded after a re-check, and should: a re-check cannot attach a scan to
someone the device did not know then. The page says the fix — set the
enrollment's start date earlier, then re-check. That is most of the
"nobody enrolled" punches on Nihal's server.

**Tests:** 25 in `devices/tests_attendance_rules.py`. The fixture backdates
the company's setup to January; without that every row is seconds old, a
change a moment after creation reads as the original setup, and the re-check
tests passed whether or not they judged by today's rules. Checked by breaking
`policy_at` on purpose: 7 tests fail. Checked on D Company's real data at
1440, 768 and 375 px (on a phone the "what fixes it" text moves under the
reason so the count stays on screen).

**No new migration, no new environment variable.**


## 2026-09-14 — Home setup and A5c (Ajay's session)

Cloned main at `a892f12` into the home project folder and created `venv` using
Python 3.13. Installed the pinned requirements, including Django 6.1.1 and
`tblib`. PostgreSQL 18 was already running. Copied `.env.example` to the ignored
`.env`; Ajay owns its database values/password, development migrations and
superuser creation. The assistant did not open `.env` or handle the database
password. `manage.py check` and `pip check` pass; scheduling/payroll first passed
196 tests, then 213 after the A5c regressions were added. No development database
reset or assistant-run development migration.

**A5c — branch `feature/a5c-calendar-fixes`.**

- Weekly-off overlap checks use `[effective_from, effective_to)` for the same
  company/branch and weekday, including stopped history. Adjacent periods are
  allowed. Refusals name the weekday, scope and dates and suggest changing the
  existing start date. Weekly-off writes serialize on the company row; the
  existing exclusion constraint remains the final guard.
- **Navigation: Shifts → Weekly off days → Change start date**, for active and
  stopped rules. The project date picker is used. Permission, company and branch
  scope are rechecked in the service. A start must precede the stop date.
  Corrections record before/after dates in `weekly_off.start_changed`.
- Moving either direction rebuilds the changed range with the existing
  `attendance.services.recalculate`, in monthly batches bounded by employee
  placement and today. Branch rules limit the employee set. The calendar write,
  recalculation and audit share a transaction. Finalised months remain locked;
  an unsuccessful rebuild rolls the correction back.
- **Shifts → Add weekly off days**, **Shifts → All holidays → Add holiday/Edit**,
  and **Shifts → Holiday calendar** no longer ask whether days off are paid.
  The columns remain; service writes always store True, including a caller that
  submits False. `WorkCalendar` treats legacy False flags as paid without a data
  rewrite. Daily/hourly day-off payment still follows Salary settings.
  Redundant Paid columns and Unpaid calendar markers are removed.
- **Payroll → Salary settings:** the form and current-rules summary say
  **One day's pay for absence deductions**; help explains unpaid leave and the
  overtime hourly-rate base. No salary formula or monthly pay basis was changed.
- 17 new regression tests cover boundaries, stopped periods, dates back to 2000,
  tenant/branch/role refusal, form submission, audited corrections, recalculation
  in both directions, finalised-month preservation, rollback and legacy paid flags.
- Browser QA used synthetic rendered test fixtures (rolled back) at 1440, 768 and
  375 px: no page horizontal overflow; the new date picker opens within the phone
  viewport; paid fields are absent. No browser login password was entered.
- `makemigrations --check --dry-run`: no changes. **No migration and no new
  environment variable; `.env.example` unchanged.** Full suite: **905 tests
  PASS**, `manage.py test --parallel 4 --keepdb --noinput`, 276.656 seconds.
  After the summary-label follow-up, all 26 salary-settings tests also pass.

Next at home (updated 2026-09-15): **A8**, then A15; A14 is complete. Office A16 still needs the physical
SenseFace 3A. Nihal's planned work is N5, N6, N8; N9 waits for A15. Keep his attendance
recalculation API, overtime hook and finalised-month guard when merging N5.

## 2026-09-14 — Home salary simulation and paid-break correction

Ajay completed local database/migration/account setup and configured his company,
Head Office, shifts, days off, holidays, salary/attendance/overtime rules,
departments, designations and dummy device. The assistant did not open `.env`
or handle the database password.

- Seeded September 2026 as a full-month simulation, including future dates,
  through the real device ingestion and attendance/payroll services. Preserved
  the four existing employees, their salaries/placements and company settings.
  Ajay explicitly approved two extra demo employees: daily BDT 1,500 and hourly
  BDT 200. Six device users are mapped; 397 punches include two intentional
  duplicate scans. There are 180 attendance days, 17 approved leave days, a
  cancelled leave example, seven overtime decisions and one waived penalty.
- Six draft salaries match independent scan-based arithmetic and every earning
  and deduction code. Total net is **BDT 177,047**. The daily demo's negative
  net intentionally exercises additive penalties with no deduction cap.
  This is synthetic data, not evidence from the physical device.
- Fixed `attendance/pairing.py` on `fix/paid-break-outside-shift`: `_account`
  previously credited all outside minutes as paid breaks, including time before
  or after the shift. Each gap is now intersected with the scheduled shift
  before applying the paid-break allowance. Raw outside time and overtime
  calculations remain intact.
- Reproduced Dia's September 28 defect before fixing it. After recalculation,
  scans 09:00, 18:00, 19:15, 21:15 produce **540 regular minutes**, not 615,
  and 120 approved overtime minutes. At BDT 200/hour the read-only equivalent
  now pays **BDT 2,600**, removing the BDT 250 overpayment. Her monthly salary
  and all six seeded net salaries remain unchanged. All 180 attendance days
  now match the independent reference. No employee compensation was changed.
- Regression cases cover gaps before/after shifts, crossing either boundary,
  paid lunch mixed with overtime, allowance caps, open overtime and overnight
  shifts, plus persisted attendance feeding an hourly salary calculation.
- Validation: **229 attendance/payroll tests pass** (78.865 seconds). All eight
  inspected app pages and six payslips render; posting Generate salary preserves
  the draft totals. `git diff --check` passes. No schema changes.
- No migration or environment-variable change. Review the simulated month in
  **Payroll → September 2026** and **Attendance → Calendar → Dia → September 28**.
  The local detailed report and seed scripts are in ignored `.qa/salary-seed/`;
  local data and reports are not shipped to other computers by a git pull.

**Coordination override:** Nihal is not making changes now. Generate his prompt
only when Ajay explicitly asks. His remaining plan is N5, N6, N8, then N9 after
A15; these are not active assignments. Ajay's next build (updated 2026-09-15) is **A15 → A10 → A11 → A12 → A13**; A14 and A8 are complete. A16 awaits the physical SenseFace 3A in the office.


## 2026-09-15 — A14: sidebar menus and submenus (Ajay's session)

Built on `feature/a14-sidebar-menus`. Important pages and settings are now
reachable directly from seven expandable company menus, with 28 submenu links
for an unrestricted company administrator:

| Menu | Submenus |
|---|---|
| Employees | All employees; Create employee |
| Attendance | Daily list; Calendar |
| Leave | Leave list; Record leave; Leave types |
| Salary | Salary by month; Salary settings; Penalty rules; Overtime; Overtime settings |
| Shifts | Overview; Shifts; Department shifts; Weekly off days; Holidays; Holiday calendar; Attendance settings |
| Organisation | Branches; Departments |
| Devices | All devices; Register device; Enrollments; Punches; Messages; Unresolved; Which devices count |

- **Existing links and buttons on individual pages remain.** Penalty rules and
  Overtime settings link to their existing Salary settings sections. Shifts,
  Department shifts and Weekly off days link to anchored cards on the overview.
  Device users still requires choosing a device; its existing device-page link
  is preserved. No replacement settings screens, new lists or duplicated forms.
- `base_template/navigation.py` owns the company menu destinations and their
  edit/detail aliases. Namespaced routes prevent cross-app highlighting clashes.
  The current menu opens on page load; the selected page has the solid ink
  state and `aria-current`. Fragment navigation updates the selected submenu.
- Create/settings links follow structure-manager access. Device navigation and
  the broad employee list/dashboard follow unrestricted administrator access.
  Root and employee/branch-manager sidebars remain separate. Existing endpoint
  and service permissions are unchanged; the sidebar grants no access.
- Shared `navigation.js` handles tablet/phone navigation for all three surfaces.
  The drawer has Close, Escape and backdrop dismissal, focus wrapping/return,
  background page inertness and its own scroll. Native details allow keyboard
  expansion and a usable navigation fallback without JavaScript.
- Browser checks at **1440, 768 and 375 px** found no page horizontal overflow.
  Verified Salary settings, Penalty rules, Overtime settings and Weekly off
  days navigation; keyboard expansion, Tab/Shift+Tab wrapping and Escape;
  phone employee/platform menus retain their own destinations. Previews used
  synthetic test fixtures in a rolled-back transaction, not the local payroll.
- Eight new tests cover every destination and fragment, record-page selection,
  retained page actions, HR/scoped administrator restrictions, company switching,
  employee/manager separation and the platform sidebar.
- Validation: **916 tests pass** in the full suite, run once with
  `manage.py test --parallel 4 --keepdb --noinput`. `git diff --check` passes.
- **No migration; `.env.example` unchanged; no new environment variables.**
  Normal reload picks up the versioned CSS/JS. No local salary or configuration
  changes in this step. QA logs/previews live in ignored `.qa/`.

**Next (updated after A8):** A15 shared server-side tables, A10 full leave, A11 salary completeness, A12 access, A13
payments. A16 still needs the physical SenseFace 3A in the office. Nihal remains
paused; N5/N6/N8/N9 are planned only. Generate his prompt only when Ajay asks.


## 2026-09-15 — A8: employee leave requests and branch-manager approval

Built on `feature/a8-leave-requests`. A7's employee panel now includes the A8
workflow. **Confirmed by Ajay:** the company administrator handles requests
when there is no active assigned branch manager, and managers' own requests.
Nobody may decide their own request. Routing uses current active memberships;
an unassigned manager manages no branches, and inactive managers do not block
the administrator fallback.

- **Employee:** My leave → Request leave (`/me/leave/request/`). Choose a leave
  type, full-day date range, requested paid/unpaid status and a reason. The
  service gets the employee from the login; posted employee IDs grant no access.
  Submission creates Pending request/segment rows and **no LeaveDay rows**.
- **Manager:** My branches → Approval inbox (`/me/leave-inbox/`). Review requests
  for assigned branches, approve as paid/unpaid or reject with a required note.
  **Administrator fallback:** Leave → Approval inbox opens the same scoped page.
  Employees see the status, decision note and approved pay in My leave.
- Approval locks the request and employee, rechecks dates, placements, existing
  leave and finalised salary ranges, then uses the same day-expansion helper as
  admin-recorded leave. Days, decision and audit are atomic. Repeated decisions
  are refused; failure rolls everything back. Approval refreshes affected
  attendance. Draft salary is updated using the existing Generate salary flow.
- Weekly offs/holidays are skipped; empty working-day ranges and overlapping
  pending/approved leave are refused. Requests spanning branches must be split.
  Approved pay may differ from requested pay without rewriting the request.
- **Manager:** My branches → Branch attendance (`/me/branch-attendance/`). Date
  and employee-name filters, scoped attendance and today's in-office badges.
  Badges update on page refresh. No payroll amounts or company-wide employee
  pages are opened to managers; the existing `/me/` gate remains in force.
- Inbox and branch attendance use database pagination (25 rows), filters and
  result counts. Shared DataTables paging/search/sorting/page-size integration
  remains **A15**, the agreed next step; include both new lists in that work.
- Half-day/hourly leave, partial pay, balances, attachments, amendments and
  withdrawals remain A10. Existing admin Record leave and Cancel links remain.
- **166 focused tests pass** (`leaves base_template payroll`, parallel 4,
  keepdb; 47.121 seconds), including 11 new workflow tests. Coverage includes
  employee ownership, branch/company refusal, manager/admin routing, replay,
  audit rollback, posted-range guards, calendar skipping and unpaid salary
  arithmetic. Brief synthetic browser checks verified request/decision forms,
  pay-field hiding on rejection, inbox and branch list at 375/1440 px, with no
  horizontal page overflow. Test fixtures were rolled back; local salaries and
  company configuration were not changed.
- **No migration, no new variable, `.env.example` unchanged.** Reused the
  existing LeaveRequest/Segment/Day tables and statuses. No database password
  was read or handled. Focused verification replaces a repeated full-suite run
  for this step following Ajay's usage-cost feedback.

**Next:** A15 → A10 → A11 → A12 → A13. A16 still needs the office SenseFace 3A.
Nihal remains paused; N5, N6, N8 and N9 are planned only. No prompt until asked.

## A15 completed — 2026-09-15 (Ajay’s session)

- Shared `base_template.tables.paginate/render` handles bounded database pages,
  allowlisted search/order, counts and DataTables JSON through each existing
  authenticated view. Existing escaped cell/action markup is reused.
- Thirteen company/self-service lists converted, including the A8 inbox and
  manager attendance list. Numbered pages, 10/25/50/100 rows, direct page jump,
  first/last navigation and a counted HTML fallback replace Next/Previous-only
  pagination. **Ajay explicitly required the current table styling to remain.**
  Reused the existing Paper/Ink styles; existing page links remain.
- Overtime adds Employee and Branch filters; state counts, search and sorting
  happen before database slicing. SQL state/payment projections were compared
  against the existing overtime rules for automatic, pending, rejected,
  short, day-off and disabled-pay cases. Salary formulas were not changed.
- Salary numeric columns sort numerically; leave requests occupy one table row
  even when they have several segments. Employee Now badges follow the visible
  page after a draw. Finalised-only personal payslips and existing access guards
  remain enforced.
- Verification: **171 focused tests passed** (`leaves base_template payroll`); dedicated table
  tests cover real SQL LIMIT/OFFSET, all company adapters/orders, hostile inputs,
  escaping, tenant/role/self-service restrictions and overtime parity. Browser
  checked the real local employee and overtime pages: retained styling, changed
  page length to 10, jumped to page 3 (21–30 of 30), then clicked numbered page 2
  (11–20 of 30). Browser was closed deliberately after verification.
- No database migrations, dependencies or `.env.example` changes. No database
  password was read. No Nihal prompt generated.

**Next:** A10 → A11 → A12 → A13. A16 stays office-only. Nihal is paused;
N5/N6/N8/N9 are planned work, not active assignments.

## A15 finished — 2026-09-15 (Claude, Ajay's session)

Ajay disputed the A15 completion above. Claude reviewed it read-only, then finished it.

- **Why the pages looked unchanged:** the 13 converted pages were probed against
  Ajay's real local data with Django's test client (inside a rolled-back
  transaction; no password used). Every page returned its table JSON, every
  sortable column and search worked. Most lists are short (Employees 6, Salary by
  month 6, Holidays 2, Branches/Departments/Leave types 1, Leave 18); only
  Overtime (30) has more than one page at 25 rows, so the others show a single
  page "1". The branch-manager pages could not be probed: no manager login exists.
- **Named tables:** `paginate(..., name=...)` / `data-server-table="name"` lets
  one page hold several independent lists (`table=<name>` draws, `<name>_page`
  fallback). Unnamed tables are unchanged. The fallback pager builds its links
  in Python so each list keeps the others' parameters.
- **Converted lists A15 had missed:** Shifts → Shifts, Department shifts and
  Weekly off days (all on the Shifts page; readiness still checks every active
  department, not one page); the older company department list (designation
  count now one SQL annotation); root Departments and Designations (their search
  and status filters stay; browser-only `data-enhance` removed).
- **Remaining:** N9 — Attendance → Daily list and the device lists. Owner to be
  decided by Ajay.
- **Tests:** `manage.py test base_template scheduling organization --parallel 4
  --keepdb` → **319 tests OK**. Two new table tests cover the named Shifts-page
  lists (separate counts, order, search by weekday name, per-list fallback page
  parameters) and the company/root department lists. Not a full-suite run.
- **Not yet done:** Ajay's in-browser check. Claude cannot sign in to the local
  app without his password, so the rendered pager was not screenshot-verified
  in this step.
- No migrations, dependencies or `.env.example` changes.
- Ajay then pointed at `/attendance/`; it is N9 (Nihal's). Ajay decided: **Nihal's
  parts are not built by Ajay's session** — it stays as is for N9.

## A10 split into sub-steps — 2026-09-15 (Claude, Ajay's session)

| Step | Scope | Needs migration |
|---|---|---|
| **A10a — done** | HR records/cancels leave; default leave types; employee code in the Record leave picker; employee withdraws a pending request | No |
| **A10b — done** | Half-day leave: Full day / Half day on Record leave and Request leave; paid or unpaid | No |
| **A10c — done** | Optional **Days per year** on each leave type; left shown on My leave and the approval page; over-allowance refused when recording, requesting and approving. No accrual, carry-forward or ledger | Yes: `leaves.0002_leave_type_days_per_year` |
| — | Cancel approved leave: HR/admin use the existing Cancel. Nothing to build | — |

**Simplified 2026-09-15 (Ajay: "keep leave simple").** Dropped: partly paid
leave (the database allows paid = 100% or unpaid = 0% only, and the attempt was
discarded unpushed), hourly leave, morning/afternoon choice, attachments, leave
policies/versions, accrual/carry-forward ledger, amendment, partial cancellation.

## A10a done — 2026-09-15 (Claude, Ajay's session)

- **HR records leave.** `leaves.services.require_leave_recorder` (owner, company
  admin, HR) guards Record leave and Cancel. Nobody records or cancels their own
  leave. Recording or cancelling inside a finalised salary month is refused
  (record previously did not check). Leave types remain owner/admin only.
  Sidebar: Leave → Record leave now also shows for HR (`record=True` item flag).
- **Default leave types.** Casual (CL), Sick (SL), Earned (EL), Maternity (ML), no
  allowances yet (A10c). Created by the platform's Create company screen
  (`onboard_company(default_leave_types=True)`); seeds/tests are unchanged.
  Existing companies: Leave → Leave types → **Add default leave types** adds only
  missing codes, audited. The button hides once all four exist.
- **Employee code in the picker.** Record leave lists "E1 · Rahim"; Select2 finds
  people by code or name.
- **Withdraw.** My leave → Action → **Withdraw** on a pending request → confirm.
  Status becomes Withdrawn, its segment is cancelled, the dates can be requested
  again; approved requests cannot be withdrawn. Audited as `leave.withdrawn`.
- No migrations, dependencies or `.env.example` changes.
- Tests: **full suite 936 tests OK** (`manage.py test --parallel 4 --keepdb`).
  New/updated tests cover HR record/cancel and the own-leave refusal, default
  types (new company, add-missing, admin only), the code in the picker, the HR
  sidebar link, and withdraw (own pending only; approved refused; dates reusable).
  Not browser-verified by Claude (the local app needs Ajay's sign-in).
- Loose end noticed, not changed: Record/Cancel leave do not recalculate
  attendance immediately (approval does); days update when attendance refreshes.

## A10b done — half-day leave — 2026-09-15 (Claude, Ajay's session)

Ajay allowed attendance changes where a leave step needs them, and asked for
leave to stay simple.

- **Leave:** Leave → Record leave and My leave → Request leave have **Length:
  Full day / Half day**. A half day is one date, 0.5 day, half the shift's
  minutes, paid or unpaid as today. No morning/afternoon choice. Two dates with
  Half day are refused. Leave list and My leave show "Casual (half day)"; My
  leave counts 0.5.
- **Attendance (`attendance/services.py`, Nihal's app, changed with Ajay's
  permission):** half-day leave and the employee scanned in → Present, no late or
  early-out minutes, paid day (paid leave) or half paid (unpaid leave); still
  in progress until the day closes, like any day. No scans → Leave, half paid
  (paid) or unpaid. Full-day leave is unchanged. `live_status.py`: the Now badge
  says On leave only for full-day leave.
- **Salary:** monthly deducts the unpaid half on a worked day too; the
  "minutes short" method does not count the leave half as short; hourly pays a
  paid half's minutes on a worked day. Daily pay already followed the day's
  payable fraction.
- **Nihal, when he resumes:** pull main before touching attendance; keep the
  half-day branch in `_write_day` and the `balance_units__gte=1` badge filter.
- Tests: **full suite 941 tests OK**. New `leaves/tests_half_day.py` runs real
  scans through attendance and salary (paid/unpaid half day, came in / did not);
  leave tests cover one-date rule, 0.5 units, request/approval and My leave text.
  Not browser-verified by Claude (the local app needs Ajay's sign-in).

## A10c done — yearly allowance per leave type — 2026-09-15 (Claude, Ajay's session)

- **Setting:** Leave → Leave types → Add / Edit → **Days per year** (blank = no
  limit, whole or half days). Leave types list shows the column ("No limit").
- **Counting:** approved leave days of that type whose date falls in the calendar
  year (reserved/approved/consumed leave days; a half day is 0.5). Pending
  requests do not use the allowance. Leave crossing New Year counts per year.
- **Refusal:** Record leave, Request leave and approval refuse leave that goes
  over, e.g. "Casual leave: 0 of 1.5 days left in 2026; this leave needs 0.5."
  Approval rechecks, because other leave may have been approved meanwhile.
- **Shown:** My leave → **Allowance in {year}** (Days per year, Used, Left) for
  active types with an allowance; the approval page shows "Casual: 3 of 10 days
  left in 2026". Record leave shows the remaining days in its refusal message
  (kept simple: no live balance on the form).
- **Migration:** `leaves/migrations/0002_leave_type_days_per_year.py` adds the
  nullable field. **Ajay runs `python manage.py migrate`.** Existing leave types
  get no limit; no data changes.
- Tests: `makemigrations --check` → no changes; **full suite 943 tests OK** on
  fresh test databases (new migration, so no `--keepdb`). New tests: allowance
  with half days and New Year reset; request allowed while pending, approval
  and a further request refused; approval page and My leave text. Not
  browser-verified by Claude (the local app needs Ajay's sign-in).
- No `.env.example` changes or dependencies.

## A11 plan — salary, kept simple — 2026-09-15 (agreed by Ajay)

| Part | Scope | Migration |
|---|---|---|
| **1 — done** | Finalise month (owner/admin) and Undo finalise with a reason | No |
| **2 — done** | Add bonus / Add deduction lines on a draft payslip (amount + reason); kept on regenerate; removable only while draft | Yes: `payroll.0006` |
| **3 — done** | Joining/leaving mid-month: monthly salary for the employed days, calendar days of the month | No |
| **4 — done** | Salary change mid-month: days before at the old rate, the rest at the new rate (one Basic line per rate); monthly salaries only | No |
| **5 — done** | Payslip PDF as a print layout (browser Save as PDF); no new package | No |

Agreed choices: undo allowed for owner/admin with a reason; proration by calendar
days; print-layout PDF; one part per turn. Not in A11: email, allowance formulas,
tax, bank files (payments/advances/dues are A13).

## A11 part 1 done — finalise salary — 2026-09-15 (Claude, Ajay's session)

- **Salary → Salary by month**, with a generated draft: **Finalise {month}** →
  confirmation → **Finalise**. Owner/company admin only (HR refused).
  - Status becomes Finalised (badge with date); Generate/Regenerate disappears.
  - Employees see the payslips under My payslips (already finalised-only).
  - The month's attendance and overtime stop changing (`locked_ranges`).
  - Proposed penalties become Posted. Audited as `payroll.finalised`.
  - Refused when overtime was decided after the draft was generated
    ("Generate the month again, then finalise"), so a stale draft is not locked.
- **Undo finalise** (same page, when finalised) → reason required → month becomes
  a draft; posted penalties return to proposed; audited as `payroll.reopened`
  with the reason. Generate again after fixing, then finalise.
- Code: `payroll.services.finalise_payroll` / `reopen_payroll`; views
  `payroll_finalise` / `payroll_reopen` (`/salary/finalise/`, `/salary/finalise/undo/`);
  template `payroll/run_action.html`; sidebar keeps Salary by month selected.
- Tests: new `payroll/tests_finalise.py` (no draft refused, HR refused, lock and
  no regenerate, reason required, undo unlocks and regenerates, stale draft after
  an overtime decision refused, page buttons and confirmation pages); **full
  suite 946 tests OK**. Not browser-verified by Claude (needs Ajay's sign-in).
- No migrations, dependencies or `.env.example` changes.

## A11 part 2 done — bonus and deduction lines — 2026-09-15 (Claude, Ajay's session)

- **Salary → Salary by month → an employee's payslip → Bonus and deductions**
  (owner/company admin, draft month only): choose **Bonus** or **Deduction**,
  amount above zero, reason (shown on the payslip) → **Add line**. The month is
  regenerated and the payslip shows the line in Earnings or Deductions.
- Kept across every regeneration; **Remove** marks it removed (nothing deleted)
  and regenerates. On a finalised month the card says to Undo finalise first.
  Employees see the lines on their finalised payslip but not the card.
- Deductions still respect "never below zero" unless Salary settings allow
  negative salary.
- Model `PayrollAdjustment` (`payroll_adjustment`: employee, target period, type,
  amount > 0, reason, status) and `PayrollLine.payroll_adjustment`
  (`source_type="adjustment"`, `is_manual=True`). Audited as
  `payroll.adjustment_added` / `payroll.adjustment_removed`.
- **Migration `payroll/0006_payroll_adjustment.py` — Ajay runs `python manage.py migrate`.**
- Tests: `makemigrations --check` → no changes. Full suite on fresh databases:
  949 tests, 948 passed; the one failure was the new test expecting a negative
  net after removing a bonus (the standard rules cap at zero). Test corrected;
  `payroll` app rerun fresh: **103 tests OK**. New `payroll/tests_adjustments.py`
  covers net and regeneration, removal, invalid values, HR refused, finalised
  month refused, and the payslip page add/remove. Not browser-verified by Claude.
- No `.env.example` changes or dependencies.

## A11 part 3 done — joining or leaving mid-month — 2026-09-15 (Claude, Ajay's session)

- Uses the employee's existing **Joining date** and **Leaving date** (Edit
  employee). No new setting.
- Salary generation now counts only attendance days from the joining date to
  the leaving date (inclusive). An employee with no days inside employment that
  month gets no payslip.
- **Monthly salary:** Basic = monthly salary × employed calendar days ÷ calendar
  days in the month, e.g. joined 16 Aug → 16 of 31 days → 30,000 × 16/31 =
  15,483.87. The payslip line reads "Basic salary (16 of 31 days employed)".
  Absence and other deductions inside the employed days work as before. A full
  month still shows "Basic salary".
- **Daily and hourly staff:** unchanged apart from ignoring days outside
  employment; they are already paid for the days/hours worked.
- The payslip's calculation snapshot stores `employed_days`.
- Tests: formula test (15 of 30 days → half salary; full month unchanged) and
  new `payroll/tests_proration.py` (joining 16 Aug, leaving 10 Aug, full month);
  **full suite 952 tests OK**. Not browser-verified by Claude.
- No migrations, dependencies or `.env.example` changes.

## A11 part 4 done — salary change mid-month — 2026-09-15 (Claude, Ajay's session)

- Uses the existing dated salary history: a change from a date closes the old
  salary at that moment and opens the new one (`employees.services.revise_compensation`,
  e.g. Edit employee → Salary with a later start date).
- **Monthly salaries:** when more than one monthly salary is in force during the
  employed days of the month, the payslip has one Basic line per salary, e.g.
  "Basic salary 30,000.00 (01 Aug–15 Aug, 15 of 31 days)" = 14,516.13 and
  "Basic salary 31,000.00 (16 Aug–31 Aug, 16 of 31 days)" = 16,000.00. Works
  together with joining/leaving mid-month (part 3).
- Kept simple: one day's pay for absence deductions still uses the salary at
  month end. A change of pay basis inside a month, and daily/hourly rate changes,
  still use the rate in force at month end (not split).
- The payslip snapshot stores `basic_segments` (rate, first day, last day).
- Tests: new `payroll/tests_salary_change.py` (raise on the 16th → two lines;
  raise plus joining on the 10th → 6 and 16 days; no change → one line);
  **full suite 955 tests OK**. Not browser-verified by Claude.
- No migrations, dependencies or `.env.example` changes.

## A11 part 5 done — printable payslip (PDF) — 2026-09-15 (Claude, Ajay's session)

- Found already present: the payslip page (company and My payslips) had a
  Print button and `payroll/static/payroll/css/payslip.css` print rules hiding
  the sidebar, top bar, breadcrumbs and buttons.
- Completed: the button is now **Print or save as PDF** (tooltip: choose Save as
  PDF as the printer). Print rules also hide message banners, the footer and the
  company-only **Bonus and deductions** card (`no-print`), and set 12 mm page
  margins. The printed/PDF payslip keeps the header, earnings and deductions,
  net pay and attendance summary. No new package.
- Tests: payslip page test checks the button and the non-printed card;
  `payroll` + employee panel tests **117 OK** (small template/CSS change, so
  the affected apps only, per the testing agreement; full suite last ran at
  955 OK for part 4). Printing itself is not browser-verified by Claude.
- **A11 is complete.**
- No migrations, dependencies or `.env.example` changes.

## Attendance-related items check — 2026-09-15 (asked by Ajay)

Nothing in the A steps is left partial because of Nihal's attendance code:
- N9 (`/attendance/` Daily list and device lists on server-side tables) is not
  started by Ajay's session, per Ajay's instruction; the discarded attempt left
  nothing behind.
- Half-day leave changed attendance with Ajay's permission and is complete.
- Hourly and partly paid leave were dropped by Ajay's "keep leave simple"
  decision, not left partial.
- Loose end (leave side, not Nihal's code): Record leave and Cancel leave do not
  recalculate attendance immediately (approving a request does); days update on
  the next attendance refresh or salary generation. Small fix; awaits Ajay.

## A12 plan — branch access, handed out dynamically — 2026-09-15 (agreed by Ajay)

Ajay's decisions: access is dynamic; a branch manager automatically controls
everything for their branches and can give any access they hold to HR,
department heads or anyone else in those branches; branch managers can create
logins; salary settings are company-wide and untouchable by branches;
attendance and device pages are left to Nihal. Claude's choices, accepted with
"go": each branch prepares and reviews its own salary, the owner/admin finalises
the whole company once; the existing HR role keeps company-wide leave recording
and overtime.

| Part | Scope | Migration |
|---|---|---|
| **1 — done** | Permission list and one access check (`access_control/branch_access.py`), grant/remove services | No |
| **2 — done** | Organisation → Access page: people in your branches, tick permissions per branch, create logins | No |
| **3 — done** | Branch managers and grantees open company pages; sidebar and dashboard by permission and branch | No |
| **4 — done** | Employees area branch-scoped (list, create/edit, logins) | No |
| **5 — done** | Leave and overtime branch-scoped (list, record/cancel, approval inbox, overtime) | No |
| **6 — done** | Salary branch-scoped: Salary by month and payslips by branch; generate only your branches inside the month; bonus/deductions; finalise and settings stay owner/admin | No (not needed) |
| **7 — done** | Written note for Nihal: [A12_BRANCH_ACCESS_FOR_NIHAL.md](A12_BRANCH_ACCESS_FOR_NIHAL.md) — attendance pages (Daily list, Calendar, day panel, Now, Days to review / Fix a day / Withdraw) and the N6 employee page / End employment; devices stay owner/admin | No |

Permissions: employees view / create and edit / logins; leave view / record and
cancel / approve; overtime view / decide; salary view / prepare (generate, bonus
and deductions); access give to others. Not grantable: company-wide settings,
branches/departments, finalising a month.

**Confirmed by Ajay (2026-09-15), rules for every later part:**
1. The company (owner / company admin) keeps **all access in every branch,
   exactly as it operates today**. Branch scoping in parts 3–6 only limits
   branch managers and people given access; owner/admin pages stay unchanged.
2. **A branch without an active branch manager is handled by the company**
   (owner/admin already hold every branch). Leave approvals already fall back to
   the company inbox (A8). The company may also grant that branch's HR or anyone
   else access from the Access page.

## A12 part 1 done — permission list and access check — 2026-09-15 (Claude, Ajay's session)

- `access_control/branch_access.py` answers "may this person do X, and in which
  branches?": `branches_for`, `can`, `require`, `scope_queryset`.
  - Owner / company admin → every branch. Branch manager → every branch
    permission in their own branches (their login's branch list), automatically.
  - Existing HR role → company-wide `leave.view`, `leave.record`,
    `overtime.view`, `overtime.decide` (unchanged behaviour).
  - Everyone else → only live grants: `EmployeePermissionOverride` rows with a
    branch list (dated; removed grants are ended, not deleted).
- `grant_access` / `revoke_access`: the granter needs `access.grant` and the
  permission itself in every chosen branch; nobody changes their own access;
  granting adds branches to an existing grant; removing keeps the other
  branches. Audited as `access.granted` / `access.revoked`.
- It does not use the older `has_permission` (department/designation rules and
  company feature switches), which no page uses and would deny everything for
  companies without feature rows.
- **No migration.** A first attempt seeded the permissions and features in a
  data migration; it broke 19 older `access_control` tests that create the
  `leave`/`payroll` features themselves (duplicate feature code). It was removed
  before pushing. Checking needs no rows; granting creates the permission row
  (and its feature, if missing) on first use and keeps any existing row with the
  same code.
- No page changes yet; nothing visible until parts 2–6.
- Tests: new `access_control/tests_branch_access.py` (permission row created on
  first grant; owner everywhere, manager own branches, HR company-wide leave,
  employee nothing, branch filter, unknown code; manager grants/removes in own
  branch only with audit rows; a grantee hands on only what they hold, never to
  themselves, HR cannot grant; grants add branches, removal keeps the rest).
  **Full suite 960 tests OK** on fresh databases after removing the migration.
- No `.env.example` changes or dependencies.
- No migrations, dependencies or `.env.example` changes.

## A12 part 2 done — Organisation → Access page — 2026-09-15 (Claude, Ajay's session, office)

- **Where:** sidebar → **Organisation → Access** (owner and company admin);
  a **branch manager** gets **Access** under "My branches" in their sidebar.
  `/organization/access/` (`organization:access`) and
  `/organization/access/<employee>/` (`organization:access_person`).
- **The list:** the people placed now in the branches where you may give
  access (owner/admin: every branch; branch manager: their own). Server-side
  table (A15 helper) with a Branch filter; columns Code, Employee, Branch,
  Login (Employee / Branch manager / HR / Owner / Company administrator, or no
  login; disabled shown), Access (what their role gives, in words, plus every
  permission given by hand with its branches), Manage.
- **Manage (one person):** a grid of the 11 branch permissions × your
  branches. Tick to give, untick to remove, optional reason, **Save access** →
  `grant_access` / `revoke_access` per permission (audited `access.granted` /
  `access.revoked`). Only cells you may change are live (you hold that
  permission there and may give access there); the rest are greyed, and a
  crafted post for another branch or permission is ignored. Your own access and
  an owner/admin (who has everything) cannot be changed here. Role-given
  access is shown in words above the grid ("Branch manager: every permission
  in Head Office, automatically"; "HR: views and records leave and decides
  overtime in every branch").
- **Login card:** someone without a login can be given one right there —
  email and password → an **Employee** login. Allowed for the owner/admin and
  for anyone with "Create and manage logins" in that person's branch (a branch
  manager has it automatically). `give_login` now checks exactly that;
  **making someone a branch manager stays owner/admin only** (on Edit
  employee, unchanged). Other login actions (role, password, disable) stay on
  Edit employee for the owner/admin — part 4 brings the Employees area to
  branches.
- **The gate (A6):** a branch-manager login may now open these two pages
  (`BRANCH_MANAGER_VIEWS` in `common/middleware.py`); every other company page
  still sends them to My account until part 3. HR (no "give access") gets 403.
- Tests: `organization/tests_access_page.py` (13): owner sees everyone, manager
  only their branch; HR refused, Employee login gated; gate opens only these
  pages; granted access shown; manager ticks/unticks in their branch (audited);
  crafted tick for another branch ignored; another branch's person refused;
  own access read-only; owner grants across branches; tick parsing; manager
  creates an Employee login in their branch, not in another branch, and cannot
  make a branch manager. organization + access_control + base_template +
  common: **270 tests OK**.
- No migration, dependency or `.env.example` change.

## A12 part 3 done — company pages open by permission — 2026-09-15 (Claude, Ajay's session, office)

- **One list decides it:** `access_control/page_access.py` →
  `BRANCH_PAGES = {view name: permission}`. An Employee or Branch-manager login
  may open a company page **only if it is listed there and they hold its
  permission in at least one branch**. The gate (`SelfServiceGate`) asks
  `may_open` instead of part 2's fixed list, so a person given "Give access to
  others" (not only a branch manager) now reaches the Access page too.
- **Only branch-scoped pages are listed.** Today: the Access pages. A company
  page that still shows every branch (Employees, Leave, Overtime, Salary) is
  **not** listed yet, so nobody sees another branch's data in between; parts
  4–6 add their pages to `BRANCH_PAGES` as they limit them to the viewer's
  branches, and the sidebar and My account follow automatically.
- **Sidebar:** an Employee/Branch-manager login gets a **Company** section
  under Me / My branches, built by `company_menus(..., allowed=...)` from the
  same list (same grouped menus as the company sidebar). Owner, admin and HR
  keep the company sidebar unchanged.
- **Dashboard → "Your branches" card** on My account (their home page), for a
  branch manager or anyone given access: the branches, and per permission
  held, counts limited to them — people placed in your branches and in the
  office now (`employees.view`), leave waiting for your approval (branch
  manager, links to the Approval inbox) — plus **Give access** when they may.
  The owner/admin company dashboard is unchanged.
- Tests (6 more in `organization/tests_access_page.py`): a person given
  "Give access" reaches the Access page and sees the Company menu, other
  company pages still redirect; without access nothing opens and no menu or
  card; branch manager sees the menu and the card, salary still closed; a grant
  without a page shows the card only; owner keeps the company sidebar;
  `may_open` needs a listed page and its permission. Affected apps
  (organization, access_control, base_template, common, leaves): **314 OK**;
  full suite run before pushing.
- No migration, dependency or `.env.example` change.

## A12 part 4 done — the Employees area by branch — 2026-09-15 (Claude, Ajay's session, office)

Owner and company admin: unchanged (every employee, every card). For a branch
manager or a person given access, each part follows its permission **in the
employee's branch** (a branch manager has every permission in their branches):

| Page / card | Needs | Notes |
|---|---|---|
| **Employees list** (`employee_list`) | View employees | Only people whose latest placement is in those branches. **Base rate** only where they may view salaries (and the rate column is not sortable for them, so pay order is not revealed). Name links to Edit (the employee page is the company's); **Edit** and **Create employee** only where they may edit. The live "Now" refresh stays company-only (Nihal's endpoint is not branch-limited yet; the column shows the state when the page was opened). |
| **Create employee** | Create and edit employees **and** Prepare salary | Only their branches in the Branch list, reporting managers from their branches; the department/designation lookups answer only for their branches. A new person comes with their pay, so salary access for that branch is needed too. |
| Edit → **Details**, **Placement** | Create and edit employees | A placement can only move to a branch where they may edit people. |
| Edit → **Salary** | Prepare salary | Otherwise read-only: the rate shows only with View salaries ("Has a salary" otherwise). |
| Edit → **Login** | Create and manage logins | Create, new password, disable/enable an **Employee** login. Making someone a branch manager, and a branch manager's own login, stay with the owner/admin. |
| Edit → **Shift** (own shift) | Owner/admin | Shifts are the company's Shifts area. |
| Employee page, End employment (N6) | Owner/admin | Nihal's; covered by the part 7 note. |

- Added to `BRANCH_PAGES`: `employee_list`, `organization:employee_create`,
  `organization:employee_edit`, and the two department/designation lookups. The
  sidebar (Employees menu) and My account ("People placed in your branches"
  now links to the list) follow.
- Services check the same rules (a crafted post is refused):
  `employee_edit_services.get_employee_for_edit(code=...)` (no code = the old
  owner/admin rule, still used by Nihal's pages), `card_permissions`,
  `change_placement` (target branch), `change_salary` (`salary.prepare`),
  `employee_login._existing(company_only=...)` (password and disable/enable
  for Employee logins in the branch), `employee_views._creator`.
- A company admin restricted to some branches (a platform-side setting) is
  still refused the Employees list, exactly as before — nothing was widened.
- Tests: `organization/tests_branch_employees.py` (16): manager's list with pay
  and actions; view-only hides pay and editing; another branch's access shows
  that branch; owner unchanged; HR 403 and plain employee gated; manager edits
  details, another branch 403; placement to another branch refused; pay
  follows prepare-salary (edit-only sees no rate, salary post 403); shift and
  role stay company; manager resets and disables an Employee login, not
  another manager's, not in another branch; create in own branch only;
  lookups stay in branch; edit-only cannot create. **Full suite run before
  pushing.**
- No migration, dependency or `.env.example` change.


## Company profile and branding — 2026-09-16 (Claude, Ajay's session)

Asked for quickly (Ajay, 2026-09-16): a small company profile, the logo shown
in the panel, and a footer credit.

- **Organisation → Company profile** (`organization:company_profile`, owner and
  company admin only): company name (required), registered name, contact
  person, email, phone, address and a logo.
  `organization/company_profile.py` holds the form and the audited write
  (`company.profile_updated`); `Company` gains one field, `contact_person`
  (migration `tenants.0006`, `db_default=""` so the migration tests' historical
  inserts still work). Every other Company column stays with the platform.
- **The logo is the panel's brand.** All three sidebars share
  `base_template/includes/brand.html`: the company's logo when there is one,
  otherwise `base_template/static/base_template/img/logo.png` — replace that
  file to change the default. CSS caps it at 120x28 px with `object-fit:
  contain`, so a 1000x800 upload is scaled, never stretched, and cannot push
  the sidebar about.
- **Uploads:** `MEDIA_URL` / `MEDIA_ROOT` (`media/` under the project) are new;
  Django serves them only while DEBUG is on. **A server needs an Nginx
  `location /media/` pointing at `/opt/attendance/media/`** — see
  [DEPLOYMENT.md](DEPLOYMENT.md). Logos are limited to PNG/JPG/WEBP/SVG and
  2 MB, checked in the form and again in the service.
- **Footer on every page:** "Designed and developed by IGL Web Ltd.", linking
  https://iglweb.com/web/.
- Tests: `organization/tests_company_profile.py` (6). No `.env.example` change.

## N10, N11 and Nihal's docs merged — 2026-09-15 (Claude, Ajay's session, office)

- Merged on `merge/nihal-n10-n11` from main `da4817e`: N10
  (`feature/n10-branch-attendance`) and N11 (`feature/n11-scan-requests`)
  cleanly; `docs/n-series-decisions` with one conflict in this file (both
  sections kept — its "waiting for the part 7 note" text is now history: N10
  built it).
- Reviewed: N10 follows [A12_BRANCH_ACCESS_FOR_NIHAL.md](A12_BRANCH_ACCESS_FOR_NIHAL.md)
  (`attendance/access.py`; only Employee and Branch-manager logins are limited;
  fixes re-checked in the services; the day's branch from its record or the
  placement at midday). The two new codes are in `BRANCH_PERMISSIONS` and
  `HR_COMPANY_WIDE`; nine views in `BRANCH_PAGES`; devices unchanged.
- Sidebar: Attendance → **Missed scans** (`attendance:missed_scan_list`,
  Decide keeps it selected); My account → **Missed scans** (`me:missed_scans`,
  Report and Withdraw keep it selected).
- **Migration:** `attendance.0005_missed_scan_requests` — Ajay runs
  `python manage.py migrate` and restarts the server.
- **For Ajay to confirm** (Nihal's questions; Claude's recommendation in
  brackets): the 2 h still-in / 2 h early check-out / break + 60 min limits
  stay constants [yes, until a company needs them different]; a branch
  manager's own missed scan is decided by HR or the company [yes]; unusual days
  go to review and never change pay [yes].
- Full suite run (no `--keepdb`, new migration) before pushing.
- No dependency or `.env.example` change.

## A16: SenseFace 3A data retrieval — 2026-09-15 (Claude, Ajay's session, office)

Tested live on the 3A (company Ajay, "Main Entrance", VGU6262600120; firmware
ZAM70-NF28VA-3.3.12-OCM-2535, PushVersion 3.1.2S-20250616, announces
`pushver=2.4.1`, `DeviceType=att`; options: 2 users, 2 fingerprints, 0 faces).
It speaks the **attendance push 2.x** command dialect whatever the Push
protocol setting says:

| Sent | Answer |
|---|---|
| `DATA QUERY tablename=user,fielddesc=*,filter=*` (3.x, what "Refresh user list" sent) | `Return=-1004` |
| `DATA QUERY USERINFO PIN=1` | `Return=0`; `USER PIN=1 Name=NIHAL Pri=14 Card=196793 …` in the operation log, and his `BIODATA` fingerprint row |
| `DATA QUERY USERINFO` | `Return=0`; **every** user (1 NIHAL, 2 RYHAN) and their fingerprint rows |
| `DATA QUERY ATTLOG StartTime=2026-09-01 00:00:00⇥EndTime=2026-09-15 23:59:59` | `Return=0`; all 10 records: 7 new (six from before it first connected, and one from 15:35 today) and the 3 we held (stored as confirmed duplicates, not counted twice) |

The 15:35 scan was made while the ngrok tunnel was down and was **not** sent
when the device reconnected — a 2.x device can silently keep scans back.

What changed (branch `feature/a16-3a-users`):

- `devices/services/protocol.py` (new): which dialect a device speaks —
  `PUSH3` (2A) or `ATT2` (3A) — from what it announces at the handshake (now
  kept in `settings["announced"]`), or, before that, from the 2.x operation-log
  lines it has sent.
- Commands follow the dialect: on the 3A, **Refresh user list** sends `DATA
  QUERY USERINFO`; **Fetch attendance history (last 31 days)** sends `DATA QUERY
  ATTLOG`; the 3.x-only requests are not offered. The 2A is unchanged.
- **Catch-up:** asked again, the same ATTLOG request returned nothing — the
  3A sends only records it has not handed over, so asking is cheap and never
  repeats. A 2.x device is therefore asked (last 31 days) on its first command
  poll after 2 minutes of silence (or its first ever), and once an hour
  regardless. Tracked as `last_poll_at` / `last_catch_up_at` in the sync
  state, because uploads also stamp `last_seen_at`.
- **Device users** reads both formats (3.x `user pin=` / `biodata`; 2.x `USER
  PIN=` / `BIODATA` / `FP` / `FACE`), and also lists numbers that only scanned
  ("seen in scans; name not received yet") so they can be mapped. A "Refresh
  user list" button is on the page. `table=BIODATA` uploads are filed as
  enrollment data.
- Push/Remove user are refused for a 2.x device until its write form is
  measured (the 3.x forms were measured on the 2A, where a wrong key deleted
  every user).
- Tests: `devices/tests_att2.py` (13, from the captured payloads);
  `devices/tests_server_tables.py` counts the scan-only numbers in the roster.
  No migration or `.env.example` change.

**Advice:** set the 3A's Edit device → Push protocol back to "As the device
announces": everything above worked in 2.x; the 3.x answer (set 2026-09-14)
was never shown to help this device.

## A12 part 7 done — the note for Nihal — 2026-09-15 (Claude, Ajay's session, office)

A12 is complete on Ajay's side. The note
[A12_BRANCH_ACCESS_FOR_NIHAL.md](A12_BRANCH_ACCESS_FOR_NIHAL.md) tells Nihal
how to branch-limit his pages, with the same rules and tools as parts 4–6:

- Two new permission codes, added by Nihal together with the pages that use
  them: **View attendance** (`attendance.view`) and **Fix attendance days**
  (`attendance.fix`), both company-wide for HR as today.
- Page by page: Daily list, Calendar, day panel, Now (`employees.view` or
  `attendance.view`), Days to review / Fix a day / Withdraw (`attendance.fix`,
  services re-check), employee page (`employees.view`; salary history only
  with View salaries) and End employment (`employees.edit`; not a branch
  manager's). **Devices stay owner/admin** (unrestricted), as before.
- Company logins keep today's behaviour; only Employee and Branch-manager
  logins are limited. Tests with `leaves/tests_branch_access.TwoBranchCase`.

Code in this part (Ajay's pages only): links to Nihal's pages now follow
`BRANCH_PAGES` instead of "company-wide", so they switch on by themselves
when he lists a page — the Employees list's live "Now" refresh and its link
to the employee page, and the attendance-calendar link on the overtime day
page and the payslip. Owner/admin: unchanged. Tests: one in
`organization/tests_branch_employees.py`, one in
`payroll/tests_branch_overtime.py` (links appear only once the page is
listed). No migration, dependency or `.env.example` change.

After Nihal's branch: retire My branches → Branch attendance
(`me:branch_attendance`) in favour of the scoped Daily list, if Ajay agrees.

## A12 part 6 done — salary by branch — 2026-09-15 (Claude, Ajay's session, office)

One salary run per month for the company, as before; each branch prepares
its own people inside it, and the owner or company admin finalises the month
once. Owner and company admin: unchanged (Generate rebuilds the whole month;
Finalise, Undo finalise, Salary settings, penalty rules and Waive stay theirs
only). HR and the other company roles keep Salary by month as before.

| Page / action | Needs (in the branch) | What they get |
|---|---|---|
| **Salary by month** (`payroll:payroll_home`) | View salaries **or** Prepare salary | Payslips of people placed in their branches at the month's end; totals for those only ("in your branches"). No Finalise, Undo finalise or Salary settings. The Overtime button follows their overtime access. |
| **Generate … for your branches** | Prepare salary | Rebuilds only their people's payslips (their attendance is brought up to date first); every other branch's draft payslip stays exactly as it was. Refused once the month is finalised. |
| **Payslip** | View salaries or Prepare salary | Their branches only (another branch's payslip: 403). Waive a penalty: owner/admin only. Calendar view hidden (attendance is Nihal's). |
| **Bonus / deduction lines** (add, remove) | Prepare salary | Only on a payslip in that branch; that branch is regenerated. |

- How it works: `payroll.services.generate_payroll(..., branch_ids=...)`.
  With branch ids it rebuilds the people whose last attendance day of the
  month is in those branches, deletes only their old payslips and proposed
  penalties, and recomputes the run's totals from all payslips in it.
  "Skipped, no salary set" is kept per person so a branch pass does not lose
  the others. Owner/admin pass no branch ids: the whole month, as before.
- Finalise is still refused while overtime was decided after the payslip it
  belongs to was generated — now checked **per payslip** (each keeps its own
  generated time), so a branch regenerating cannot hide another branch's
  newer overtime decision (`payroll.overtime.decided_after(company, run)`).
- Added to `BRANCH_PAGES`: `payroll:payroll_home`, `payroll:payroll_generate`,
  `payroll:payslip`, `payroll:payslip_adjustment_add`,
  `payroll:payslip_adjustment_remove`. The sidebar "Company" section shows
  Salary → Salary by month (and Overtime from part 5).
- Services check the same rules: `payroll.services.salary_branches`,
  `_preparer` (lines), `generate_payroll` (each branch needs Prepare salary).
- Tests: `payroll/tests_branch_salary.py` (8): a branch generates its own
  people and leaves the rest (other payslips keep their ids, totals cover the
  month); only branches where they may prepare; finalising stays with the
  company (service and gate); overtime decided after a payslip still blocks
  finalising after another branch regenerates; manager's page, generate
  button and 403 on another branch's payslip; view-only sees payslips
  without Generate or Add line (POST 403); prepare in another branch adds a
  line there and regenerates only that branch; owner and HR unchanged.
  `organization/tests_access_page.py` (two) and `organization/tests_logins.py`
  (one): checks that used Salary as "not yet open" now use Salary settings.
  **Full suite run before pushing** (1119 OK).
- No migration, dependency or `.env.example` change.

## A12 part 5 done — leave and overtime by branch — 2026-09-15 (Claude, Ajay's session, office)

Owner, company admin and HR: unchanged (every branch's leave and overtime, as
before; the other company roles keep the Leave list as before). For a branch
manager or a person given access, each page follows its permission **in the
branch** (a branch manager has every permission in their branches):

| Page | Needs | Notes |
|---|---|---|
| **Leave list** (`leaves:leave_list`) | View leave **or** Record and cancel leave | Only leave asked for in those branches. **Cancel** only where they may record, for every day of the leave. Leave types button hidden (leave types stay the company's). |
| **Record leave** | Record and cancel leave | Employee list: people placed in those branches. The service refuses a day that falls in a placement outside them, and their own leave, as before. |
| **Cancel leave** | Record and cancel leave | Every branch the leave touches must be theirs. |
| **Approval inbox** (My account → My branches) | Approve leave requests | Before: branch managers only. Now also anyone given this access, for requests from people (not branch managers) in those branches, never their own. The company inbox is unchanged (branch managers' requests and branches with no branch manager). Sidebar link and the "Leave waiting for your approval" count on My account follow. |
| **Overtime list** (`payroll:overtime_list`) | View overtime **or** Decide overtime | Days in those branches; Decide/Change only where they may decide, otherwise **View**. "Salary for …" hidden until part 6. |
| **Overtime day** (`payroll:overtime_decide`) | View or Decide | View-only: the day and its scans, no form, no Undo; a POST is refused. "Open in the attendance calendar" hidden (Nihal's page). |
| **Undo an overtime decision** | Decide overtime | |

- Added to `BRANCH_PAGES` (which now accepts "any of these codes"):
  `leaves:leave_list`, `leaves:leave_record`, `leaves:leave_cancel`,
  `payroll:overtime_list`, `payroll:overtime_decide`, `payroll:overtime_undo`.
  The sidebar "Company" section shows Leave (Leave list, Record leave) and
  Salary → Overtime accordingly.
- Services check the same rules: `leaves.services.recorder_branches` (record,
  cancel), `leaves.workflow.approve_branches` / `reviewer` / `reviewable`
  (inbox and decisions), `payroll.overtime.overtime_scope` (list, day, decide,
  undo; replaces `require_overtime_approver`). New helper
  `access_control.branch_access.branches_for_any`.
- Not changed: leave types, the company approval inbox, salary pages
  (part 6), attendance pages (Nihal, part 7 note).
- Tests: `leaves/tests_branch_access.py` (9) and
  `payroll/tests_branch_overtime.py` (5): manager sees/cancels/decides own
  branch only; view-only sees without cancel, record or decide (POST and Undo
  403); access in another branch stays there (crafted record/cancel/decide
  refused); an employee without access is kept out by the gate; owner and HR
  unchanged; a person given "Approve leave" gets the inbox, the My account
  count and decides; the branch manager still decides. **Full suite run
  before pushing.**
- No migration, dependency or `.env.example` change.

## N5 and N8 merged — 2026-09-15 (Claude, Ajay's session, office)

- Merged on `merge/nihal-n5-n8` from main `d353b89`: N5 (`feature/n5-corrections`)
  cleanly, then N8 (`feature/n8-device-connection`) with the one expected
  conflict in this file (both sections kept). `attendance/services.py` keeps
  both the overtime hook (A9) and N5's corrections.
- Sidebar: Attendance → **Days to review** (`attendance:attendance_review`; Fix a
  day and Withdraw keep it selected).
- **Migration:** `attendance.0004_corrections` — Ajay runs
  `python manage.py migrate` and restarts the server.
- Nihal asked whether his pages (Days to review, Fix a day, device pages) should
  get permission codes now. Answer: **no — wait for the A12 part 7 note.** They
  stay owner/admin (plus whatever his own checks allow) and are not added to
  `access_control/page_access.py` `BRANCH_PAGES`, because a page joins that
  list only once it shows nothing outside the viewer's branches.
- Full suite run (no `--keepdb`, new migration) before pushing.
- No dependency or `.env.example` change.

## 2026-09-15 — N9: Nihal's lists on the shared server-side table (Nihal)

Branch `feature/n9-server-side-tables`, from fresh `main` at `d8de2d6`.
**No migration, no dependency, no `.env.example` change.** Built only N9; N5,
N6 and N8 are on their own branches, pushed 2026-09-14 and not merged yet.

Every list below now counts, searches, sorts and pages on the server through
`base_template/tables.py` (`paginate` + `render`, `data-server-table`,
`base_template/includes/table_pagination.html`), with its existing filters,
links, badges and Paper/Ink styling. The page's own filters narrow the set
first; the table's search, order and page run on that set, so
`recordsTotal` / `recordsFiltered` are real counts, never the rows on screen.

| Page | Path | Filters kept | Table search | Sortable columns |
|---|---|---|---|---|
| Attendance → Daily list | `/attendance/` | month, year, **Branch (new)**, employee, status | employee name and code, branch, status, note | all 10 |
| Devices | `/devices/` | name/serial, status, branch | name, serial, branch, model, status | device, serial, branch, status, last seen |
| Enrollments | `/devices/enrollments/` | search, device | employee, device, user number | employee, device, user number, attendance, grant, period |
| Message log | `/devices/messages/` | device, status | device, type, status | received, device, type, records, status |
| Punches | `/devices/punches/` | search, device, authorisation, duplicate status | user number, employee, device, method, outcome | punched, employee, device, method, outcome |
| Unresolved queue | `/devices/unresolved/` | reason | user number, employee, device, reason | punched, identity, device, reason |
| Device users | `/devices/<id>/users/` | search, mapped / not mapped | user id, name, role, card, employee | all but "Write to device" |

**Daily list:** a Branch column was added beside Employee (the filter is easier
to trust when the rows show the branch), and the employee code shows under the
name and is searchable. The badge reads "N of M days" when a filter is on. The
query keeps `branch` on every row, which is the field
`access_control.branch_access.scope_queryset(..., field="branch")` will narrow
on — not wired in, per Ajay, until the A12 part 7 note.

**Device users is not a database table.** The roster is rebuilt from the
uploads the device sent (`devices/services/device_roster.py`); there is nothing
to count or search in SQL without a new model. So `devices/views/ui.py
_paginate_rows` does the same work on the server over the **whole** roster —
never client-side only — with the helper's exact contract: the same request
parameters, 10–100 rows, a literal 200-character search, server-owned sort
keys, and the same table description registered on the request, so
`render`, the pager include and `tables.js` are unchanged. User ids sort as
numbers. **Decided by Ajay, 2026-09-15:** keep it this way — paged on the
server from the device's uploads, no new table.

**Also changed:** the device base template loads its own DataTables copy and
the old `devices.js` enhancer only when a page has no server table (base.html
loads DataTables for those), so no page loads it twice; `data-enhance`, the
"filter this page" notes and the old `_paginate` helper are gone. The
screen-reader-only "Actions" headers became visible text: `.sr-only` is
absolutely positioned and escaped the table's scroll box, widening the page on
a phone. The Punches and Unresolved tables had an unlabelled action column the
first column list missed; the helper's "headers and row cells must have the
same length" guard caught it in the tests.

**Merge note for Ajay:** `feature/n8-device-connection` also edits
`devices/templates/devices/device_list.html` (Connection column),
`devices/templates/devices/base.html` (connection script) and the device list
view. Both changes are small and side by side; expect a textual conflict there
if N8 is merged after N9, not a logical one.

**Checked** on D Company's real data through the browser with the live
DataTables draws: Daily list 87 September days, search "Nihal" 14 of 87,
Late sorted numerically, Branch filter narrowing to 0 for an office with no
attendance; Punches 240, search 63 of 240; Messages 595; Unresolved 191;
Device users 4, user ids sorted as numbers. No page overflow at 1440, 768 or
375 on any of the seven lists.

**Tests:** 10 in `attendance/tests_daily_list.py`, 12 in
`devices/tests_server_tables.py` — whole-set counts, database search across
pages, every orderable column, hostile parameters, tenant boundaries, the
counted HTML pager keeping filters, headers kept on an empty search, escaping,
and a single DataTables script per device page.

**Navigation (A14):** no new pages. The Daily list and the device lists keep
their paths.

## 2026-09-14 — N6: an employee's history, and ending employment (Nihal)

Branch `feature/n6-employee-detail`, from clean `main` (after A6b). **No
migration, no new environment variable.** Owner or company administrator only
— the same check as Edit employee (`get_employee_for_edit`).

**Pages** — for A14's menu these hang off Employees rather than needing their
own entries:

- **Employee** — `/organization/employees/<id>/` (`organization:employee_detail`),
  reached by clicking a name on the Employees list. Read-only; every change
  still happens on Edit. *Now* (status, joined, salary, login, contact) beside
  *Attendance this month* (counts + Calendar view); *Placement history* and
  *Salary history* with first and last day in company time and a "Now" badge
  on the current row; *Devices* (user number, dates, Assigned / Recognised
  only / Attendance off / Ended); *Shift of their own*; *Recent changes* from
  the audit log. Actions: End employment, Edit.
- **End employment** — `/organization/employees/<id>/end/`
  (`organization:employee_end`). Says plainly what will happen, then asks for
  the last working day, resigned / terminated / retired, a note, and two
  ticked-by-default options shown only when they apply: disable their login,
  end their device enrollments.

**What ending does** (`organization/employee_detail_services.end_employment`,
wrapping `employees.services.terminate_employee`, which was not changed):

- Placement and salary end at the **midnight after the last working day**
  (company time) — how every other end is stored.
- `leaving_date` is set to the **last working day** itself. The existing
  service sets it from the end instant, which is the day after; attendance
  reads `leaving_date` as the last day worked, so without this correction the
  day after leaving would still get an (absent) record. A test covers it.
- Attendance is recalculated from the last day to today, which removes any day
  already written after it. A finalised month is never touched.
- Device enrollments (if ticked) end at the same instant, each with an audit
  record whose `before_data` holds the old `effective_to`, as the device policy
  history requires. The person stays on the terminals until removed on the
  device's users page — ending does not delete biometrics.
- The login (if ticked) is suspended through `employee_login.set_login_active`,
  with its own audit record.
- One `employee.employment_ended` audit record with before/after.

**Refused:** somebody who has already left; a last working day in the future
(record it once it has happened — until then they are at work and on
attendance); a day before the current placement began; a day before the end of
a finalised salary month; a salary that starts after the last day (closing it
would break the salary row's end-after-start rule — change the salary first).

**Not done here, on purpose:** part-month salary proration for a leaver
(A11 — the screen says so); ending leave booked after the last day (leaves/ is
Ajay's); re-hiring; notice periods recorded ahead of time.

Shared file touched: `employee_list.html` (the name links to the page),
checked identical to `origin/main` first. `organization/urls.py` gained the two
routes next to `employee_edit`.

**Tests:** 20 in `organization/tests_employee_detail.py`. Checked on D
Company's Nihal at 1440, 768 and 375 px (GET only — nobody's employment was
ended); below 1100 px the history tables drop the Note column so nothing
scrolls, and on a phone the placement table scrolls inside its own box.

## 2026-09-14 — N5: fixing a day by hand, and the days to review (Nihal)

Branch `feature/n5-corrections`, from clean `main` (N4, N7 and A9 merged).
**One migration: `attendance/0004_corrections`** — a new table
`payroll_attendance_correction`, a nullable `PunchAllocation.attendance_correction`
column, and a check that every allocation has exactly one source (a punch or a
correction). Checked first: no existing allocation lacked a punch.

**The design rule.** Attendance recalculates itself whenever a punch arrives,
so a fix made by editing the record would be gone by the next scan. A
correction is an *input* instead: `recalculate()` reads the corrections in
force for every employee-day it builds (`attendance/corrections.py`), exactly
as it reads A9's `OvertimeDecision`. Corrections are keyed by employee and
date, not by record, because a record can be removed and written again. A
PunchEvent is never edited.

**Three fixes** (`attendance/correction_services.py`), each audited, each with
a required reason, each refused inside a finalised salary month, and each
applied straight away by owner, company administrator or HR (the same people
as A9's overtime):

- **Add a missed scan** — joins the day's stream and is labelled by pairing
  like any other scan (a scan added between two real ones becomes a break,
  not a check-out). After recalculating, the service checks the scan really
  landed on that day: a time that belongs to another day's window, or one
  seconds after a real scan (swallowed as a repeat), is refused and nothing
  is kept. The timeline shows it as "Added by hand". The Now badge sees it too.
- **Change the status** — present, half day or absent, on a finished working
  day. Scans and minutes stay as measured; status, payable fraction and a
  "Marked … by hand: reason" note follow the correction, and the day is
  reviewed. One in force per day: a new one supersedes the last. Leave,
  holidays and weekly offs are refused — they have their own pages.
- **Accept as it is** — "the rule's check-out is right". Kept only while the
  day still needs review for that same reason; a different reason turning up
  later is a new question.

**Withdraw** takes any correction back and rebuilds the day without it. The
correction keeps what it did (before/after), with the withdrawal's own
before/after beside it. Every action writes an AuditLog row with the day
before and after.

Each action first brings the day up to date, then judges it — a day may have
closed, or never been written, since anybody last looked. (A test caught
this: the status change refused a closed day nobody had opened yet.)

**Pages** — for A14's menu, under **Attendance**:

- **Days to review** — `/attendance/review/` (`attendance:attendance_review`).
  Closed days waiting for a person: "Check-out by rule" rows link to Fix this
  day; "Overtime, no check-out" rows link to A9's approval,
  `payroll:overtime_decide record.pk`. Days in a finalised salary month are
  not listed. The page refreshes this month and last before listing.
- **Fix a day** — `/attendance/day/<employee_id>/<date>/fix/`
  (`attendance:attendance_day_fix`). The day now (status, review banner,
  totals, every scan), Add a missed scan, Change the status, Accept the rule's
  check-out (only on that kind of day), and Changes made to this day with
  Withdraw. An open overtime day's banner links to A9 instead of offering
  Accept. Reached from Days to review and from a **Fix this day** link in the
  calendar's day panel (shown only to people who may fix, and never for
  another company's employee).

The day panel's empty state no longer says "Calculate the month" — there has
been no Calculate button since N1b.

**Brought up to date with main on 2026-09-15** (after N9, `60792e9`):
`attendance/views.py` conflicted on imports only (N9's `paginate`/`render`
beside N5's forms and services). Main's half-day leave branch in `_write_day`
merged beside the corrections untouched. One interaction git could not see:
a half-day leave day somebody came in on reads "present", but `_write_day`
applies a status correction only to an ordinary working day — so a status
change there would have been stored and silently done nothing. *Change the
status* is now refused on any day with leave recorded ("Change or cancel the
leave on the Leave page"), and the Fix a day page does not offer it; tested,
and the test fails without the guard.

**Deviations from MODEL_FIELD_DICTIONARY §35**, deliberately: keyed by
`employee` + `work_date` instead of an `attendance_record` FK (records are
derived and can be rewritten); types are `add_scan` / `change_status` /
`accept_review` (only what is built); statuses are `applied` / `superseded` /
`withdrawn` (no request-and-approve workflow yet); no attachment. The
dictionary's `approved_by`, `approved_at`, `decision_note`, `before_snapshot`,
`after_snapshot` and `proposed_event_at` names are kept.

**Tests:** 29 in `attendance/tests_corrections.py`; two calendar fixtures now
give their allocations a real punch (required by the new check). Checked on
D Company's real review days (Nihal's rule check-outs on 9, 10 and 13 Sep and
open overtime on 12 Sep; Ajay and Moin on 13 Sep) at 1440, 768 and 375 —
the review list folds times under the date below 1100 px and becomes one card
per day on a phone, so the action is never behind a sideways scroll. None of
those days was corrected.

**No new environment variable.**

## 2026-09-14 — N8: is the device connected, and a connection test (Nihal)

Branch `feature/n8-device-connection`, from clean `main` (after A16). **No
migration, no new environment variable.**

A terminal cannot be pinged — it calls the server. So "connected" means one
thing: it has checked in recently. `last_seen_at` is stamped on every
authenticated device request, including the idle `getrequest` poll, and
`devices/services/connection.py` reads it against the device's push interval:

| Badge | When |
|---|---|
| **Connected** (green) | seen within 6 × the push interval, and never tighter than 2 minutes — real polling drifts from the setting (Nihal's SenseFace is set to 20 s; the server log shows it polling every 5–10 s) |
| **Last seen … ago** (amber) | quiet for up to 15 minutes |
| **Not connected** (red) | quiet for longer, or never checked in |
| Retired / Suspended (grey) | not judged |

**1. Live badge** — on the device list (new *Connection* column replacing
*Last seen*) and on the device page. Correct when served; `connection.js`
refreshes it every 20 s from `devices:device_connections` (JSON, this
company's devices only; unknown or foreign ids are ignored).

**2. Connection test** — a *Connection* card at the top of the device page.
A test is a start time; it passes when a check-in arrives after it.
*Register device* and *Edit* now land on the device page with a test already
running (`?test=<start>#connection`), because whether the terminal can reach
the server is the next thing anybody wants to know. *Test connection* starts
one by hand; ticking *Also send a harmless command* queues
`query_options` (the device re-sends its own settings) and follows it by its
command id: queued → picked up → answered (with the return code if it
failed). The panel polls every 3 s and stops once everything has answered.
After max(6 × interval, 2 minutes) with no check-in it says what to check —
the server address and port to type on the terminal (from
`setup_instructions`), the registered serial number, the network, the comm
key — and keeps listening. The start time is URL-encoded: an ISO time ends in
"+00:00", and an unencoded "+" reads back as a space, which silently showed no
test at all (caught by a test).

**3. Alert** — *"N devices have stopped checking in"*, listing each with its
branch and how long it has been quiet, on the device list and on the dashboard
(dashboard only for people who may manage devices). Only **active** devices
that are *Not connected*: a pending device is being set up, not broken.

Shared files touched: `base_template/views.py` and `dashboard.html` (the alert),
both identical to `origin/main` before the change.

**Found on the way:** the device list's header had a screen-reader-only
"Actions" label. `.sr-only` is `position: absolute`, and `.table-wrap` is not
positioned, so the label escaped the table's scroll box and widened the whole
page to 684 px on a phone. Fixed on this page by making the header text
visible. **The same trap is on every table with an `.sr-only` header** (other
device lists, the attendance list). The one-line general fix is
`position: relative` on `.table-wrap` in `components.css` — a shared
design-system file, so it is left for Ajay. N5's review list had the same
problem and was fixed the same way.

**Part 4, added 2026-09-15 — no address change for a device that never
checked in.** `server_address.request_change` refuses it before anything is
written (no attempt row, no probe, no command) with *"This device has never
connected to this server. Set the server address on the terminal itself first
(COMM → Cloud Server), using the values under “Enter these on the device” on
its page. Once it has checked in, its address can be changed from here."* The
Edit form closes the Server address field for such a device with the same
words, the way it already did while a change was running. The server-address
test fixture now sets `last_seen_at` (it always meant an already-connected
device). 4 tests; removing the service guard fails the refusal test. The
branch first took main in at `d8de2d6` (only `PHASE_STATUS.md` conflicted).

**Brought up to date with main again on 2026-09-15** (after N9 and N6,
`53295f8`): `devices/views/ui.py` conflicted in the device list — N9's
`paginate` kept, each row's connection attached after it, the stopped-devices
alert kept. One interaction the merge could not show: `connection.js` polled
the device ids the page was *served* with, so after a table redraw to another
page or a search the new rows' badges would never refresh. It now reads the
ids on screen at every poll (`data-connection-for`), and the unused
`data-connection-devices` attribute is gone.

**Checked on the real terminal** (Main Entrance, NYU7251601501): a test started
before its last check-in reads *Connected at 18:44:13*; one started after it
and older than 2 minutes shows the advice. While testing, the terminal stopped
polling at 18:44:13 local with every earlier request answered 200 and the
server still up — the badge showed *Last seen … ago* as designed. Checked at
1440, 768 and 375 px.

**Tests:** 26 in `devices/tests_connection.py`, including a real `getrequest`
poll passing a test end to end, and signed-out access to every new route. A
mistake worth recording: inserting the redirect helper above
`device_register` moved its `@login_required` / `@company_user_required` onto
the helper, leaving Register unprotected. The existing tests failed at once;
the decorators are back on `device_register` and the diff against `main` shows
no decorator change on any existing view.

## 2026-09-15 — N10: branch access on attendance and the employee page (Nihal)

Branch `feature/n10-branch-attendance`, from main `fd85eda`, following
[A12_BRANCH_ACCESS_FOR_NIHAL.md](A12_BRANCH_ACCESS_FOR_NIHAL.md). No migration,
no `.env.example` change.

**Codes.** `attendance.view` ("View attendance") and `attendance.fix` ("Fix
attendance days") added to `BRANCH_PERMISSIONS`, both in `HR_COMPANY_WIDE` —
HR keeps seeing and fixing attendance everywhere, as under N5.

**Who sees what.** `attendance/access.py` holds the rules. Company logins
(owner, admin, HR, payroll manager, auditor) see attendance in every branch as
before; only an Employee or Branch-manager login is limited, to branches where
it holds `attendance.view`. Fixing needs `attendance.fix` in the **day's**
branch — the branch on the day's record, or the placement at midday that date
when no record is written yet; a day with no placement only for someone who
may fix every branch. Payroll manager and auditor still cannot fix unless given
the code.

| Page | Now |
|---|---|
| Daily list | rows, Branch and Employee filters limited to the viewer's branches |
| Calendar | picker offers people placed in those branches; asking for anyone else falls back to the first; the grid leaves out days worked in another branch |
| Day panel | 403 for a day in another branch, checked before it is recalculated; Fix link only with `attendance.fix` there |
| Now | a branch login gets only people placed where it may view employees or attendance; other ids are dropped, and none left answers `{}` (an empty list would otherwise mean everybody) |
| Days to review | `review_queue(company_id, branches)` |
| Fix a day / Withdraw | `correction_services.require_corrector(actor, company_id, employee_id, work_date)`; `add_scan`, `change_status`, `accept_review` check it, `withdraw` checks the corrected day's branch inside its lock. `CORRECTION_ROLES` is gone. Calendar link only when the viewer could open that person there |
| Employee page | `get_employee_for_edit(code="employees.view")`; salary card, salary history and salary audit events only with `salary.view` in the branch; Edit / End employment links only with `employees.edit`; Calendar link and month counts follow `attendance.view` |
| End employment | `code="employees.edit"`; a branch login cannot end someone with more than an Employee login (a branch manager) or its own employment; disabling the login needs `employees.logins` in the branch, checked before anything is written |

Two things found while testing End employment as a branch manager: the login
was disabled *after* the placement closed, so `set_login_active`'s branch check
found no placement and refused — it now runs first, in the same transaction.
And once ended the person is placed nowhere, so a branch login cannot open
their page any more; it is sent to the Employees list instead (the company
still lands on the employee page).

All nine views are in `BRANCH_PAGES`. Ajay's two "link follows BRANCH_PAGES"
tests (`organization/tests_branch_employees.py`,
`payroll/tests_branch_overtime.py`) assumed the pages were not listed yet; they
now check the link is there and goes when the entry is removed. `access_control/tests_branch_access.py` counts 13 permissions
now instead of 11.

**Tests:** 32 in `attendance/tests_branch_attendance.py` on `TwoBranchCase` —
per page: branch manager sees own branch only; a grant in the other branch
shows that branch only; without the code the gate redirects to My account;
owner and HR unchanged; crafted posts and direct service calls refused. Also:
auditor still sees the list but cannot fix; devices still closed to a branch
manager. Full suite: 1153 tests, OK after the count update. Pages checked at 1440,
768 and 375 px as the D Company owner (no branch-manager login exists in the
dev data; the limited views are covered by the tests).

## 2026-09-15 — N11: missed scans, still in after the shift, unusual days (Nihal)

Branch `feature/n11-scan-requests`, built on `feature/n10-branch-attendance`
with main `6fa80d8` (A16) merged in — **merge N10 first**. Migration
`attendance.0005_missed_scan_requests` (one new table,
`payroll_missed_scan_request`). No `.env.example` change.

Why: a fingerprint cannot tell a forgotten scan from a person who was not
there. Nihal's scenarios — walking back in behind a colleague after scanning out
for tea, forgetting to scan out, staying late without scanning — were either
silent (a short day with nothing flagged) or waited for HR to notice.

**1. Missed-scan requests.** `MissedScanRequest` (employee, attendance day, scan
time, reason, the day's branch, status, decision). My attendance has a *Missed
scans* button and the day panel a *Report a missed scan* link (`me:missed_scans`,
`me:missed_scan_report`, `me:missed_scan_withdraw`). The scan is tried against
the day when it is asked — `correction_services.check_scan_fits` runs the real
add-scan in a transaction that is always rolled back — so "that time is not part
of this day" or "you already scanned then" is said straight away. Nothing
changes until approved. *Attendance → Missed scans* (`attendance:missed_scan_list`,
`attendance:missed_scan_decide`, in `BRANCH_PAGES` under `attendance.fix`) lists
requests for the branches where the viewer may fix attendance: a branch manager
their own, HR and the company everywhere. Approving calls
`correction_services.add_scan`, the same fix as Fix a day, and links the
correction (it can be withdrawn there like any other). Rejecting needs a note
the employee reads. Nobody sees or decides their own request. Days to review
links to it with the waiting count.

**2. Still in after the shift.** `live_status.still_in_after_shift`: people whose
last scan today is an IN two hours (`STILL_IN_ALERT_MINUTES = 120`) after
today's shift ended. Shown as an alert on Days to review and on the dashboard
(beside N8's stopped-devices alert), limited to the branches where the viewer
may fix attendance; each name opens Fix a day.

**3. Unusual days to review.** `attendance.services.unusual_reason`, applied
when a working day closes and nothing else already needs review:
*checked out long before the shift end* (2 hours or more,
`EARLY_CHECK_OUT_REVIEW_MINUTES`) and *long time outside during the shift*
(more than the shift's break plus 60 minutes, counting only time inside the
scheduled shift, `LONG_OUTSIDE_REVIEW_MINUTES`). They change nothing the day
counts or pays. Fix a day explains them and offers *Accept the day as it is*
(`accept_review` now accepts these two reasons as well as the rule's check-out).
Not applied on a half-day leave, where leaving early is the point.

The three thresholds are constants for now; they can become attendance
settings if a company wants different numbers.

For Ajay: menu entries not added (sidebar is Ajay's) — suggested *Attendance →
Missed scans* (`attendance:missed_scan_list`) and *My account → Missed scans*
(`me:missed_scans`). Small edits outside Nihal's area: `base_template/me_urls.py`
(three paths), `base_template/templates/base_template/me/attendance.html` (the
button), `base_template/views.py` and `dashboard.html` (the alert).

**Tests:** 19 in `attendance/tests_missed_scans.py`. Full suite 1185 tests, OK. New pages checked at 768 and 375 px (no overflow) as the Northwind owner, whose login has an employee record; nothing was submitted in the dev data.

## 2026-09-15 — Nihal's steps after the N5/N8 merge (Nihal)

Main at `f17f054` (N5 and N8 merged, 1097 tests). `attendance.0004_corrections`
applied. Nothing left to build in the N-series.

**Settled (Ajay, 2026-09-15)** — no longer open:

- **Device users** stay paged on the server from the device's own uploads
  (`devices/views/ui.py _paginate_rows`); no roster table.
- **The company device scope** stays on Devices → Which devices count
  (`devices:attendance_rules`), not Attendance settings.

**Waiting for the A12 part 7 note:** my pages stay owner/admin and are **not**
added to `access_control/page_access.py` `BRANCH_PAGES` until then — Days to
review, Fix a day, the device pages and connection test, Daily list, Calendar,
the employee page and End employment, and the live "Now" refresh. The note will
say how to limit each to the viewer's branches with `branches_for` /
`scope_queryset`; the queries already carry `branch`.

**Still needs data, not code:** first salaries for Nihal, Dia and Ajay (D
Company, skipped by the September draft) — pay basis and rate from Nihal.

## 2026-09-19 — Departments and designations back to company level (Nihal)

Branch `feature/company-departments`, from main `54aa0a0`. Reverses the
2026-09-09 "root-owned catalogue + adoption" decision (see "Root-owned
department/designation catalogue"): **departments and designations are
company-owned again.** Data loss for the old catalogue/adoption rows was
accepted by the owner.

**Models (organization/models.py):**
- `Department` is `TenantOwned` again: branch, code, name, **head**,
  description, status, opened_on, closed_on. Unique `(branch, code)` and
  `(branch, name)`.
- `Designation` is `TenantOwned` again: department, **parent** (kept; how it
  drives access is decided later), hierarchy_level, code, name, status. Unique
  `(department, code)`, and the same-department / no-cycle `clean()`.
- `CompanyDepartment` and `CompanyDesignation` are **removed**.

**FK repoints (field names kept, logic untouched):** EmployeeAssignment,
scheduling.DepartmentShift, access_control.DepartmentPermission /
DesignationPermission and both `allowed_departments` M2Ms
(accounts.CompanyMembership, access_control.EmployeePermissionOverride),
devices.DeviceDepartment — all now point at Department / Designation. The
`DepartmentPermission.company_department` field name is deliberately kept so
the access framework code reads unchanged.

**UI:** the root catalogue screens (`organization.catalogue_*`, `platform/`
templates, and the `platform/` catalogue URL include) are removed. The company
"adoption" screens are repurposed into company department CRUD
(`organization.adoption_*`, URL names kept): create/edit a department with
code + name + head + status, and manage its designations on the edit page
(`designation_add`, `designation_status`). The `adopt_department` /
`adopt_designation` helpers keep their signatures but now create the company's
own rows.

**Migrations (destructive; data loss accepted):** organization 0005/0006,
plus AlterField in employees, scheduling, access_control, accounts, devices.
The dev DB was **not** migrated (the running server stays on main); tests build
a fresh DB. Applying on an existing DB drops the old catalogue/adoption data —
deliberate.

**Designations have their own screen (2026-09-19):** a separate Organisation → Designations page (list / create / edit / status, `organization:designation_list` etc.) instead of managing them inline on the department; a **Designations** entry was added to the company sidebar next to Departments. Each designation still belongs to one department (chosen on the form) and may name a parent in the same department.

**Not done (decide later):** using `head` (or `parent`) for delegated access —
the access *rules* were left working as-is, only their model targets swapped.

**Nav (Ajay's — needs his edit):** the platform sidebar links to the removed
catalogue screens were removed to unbreak the platform pages; the company
sidebar "Departments" item still resolves (organization:adoption_list).

**Tests:** full suite 1124, OK. Obsolete catalogue/adoption/migration tests
removed (`organization/tests_catalogue.py`, `tests_adoption.py`,
`tests_migrations.py`); `organization/tests.py` rewritten for the company-owned
model. Fresh CRUD-screen tests for the repurposed department pages are a
follow-up worth adding.



## Device data flow, part 1: templates kept and a trial write — 2026-09-19 (Claude, Ajay's session)

**Plan agreed with Nihal (2026-09-19): "enrol once, copy to the rest".** A
company's devices are one model; a person is enrolled on one, the software maps
the device user to an employee, pulls the fingerprint/face/card and writes them
to the company's other devices. Two workstreams in parallel: Nihal moves
departments and designations back to company level (organization/employees);
Ajay's session builds the device side in the `devices` app only, keyed on
(device, device user number), never an employee. Bulk employee import and the
employee-to-device-user mapping wait for Nihal's merge. The seam:
`commands.push_to_device(device, device_user_id, name, card, role,
finger_template, face_template)` — plain values.

**Decision to confirm with the owner — a biometric store on the server.** Until
now templates lived only on the devices. `DeviceUserTemplate`
(`devices_device_user_template`, migration `devices.0005`) now keeps each
fingerprint/face a device uploads, **encrypted** with `BIOMETRIC_TEMPLATE_KEY`
(Fernet, `cryptography`). No key or a wrong key: nothing is saved and the
Device users page says why (and `manage.py check` warns, `devices.W001`);
nothing is ever stored in plain text by this code. Retention: rebuildable — the
device holds the originals, so a lost key or table is recovered by pulling
again. **Open, for Ajay/the owner:** the raw upload itself (`DeviceMessage.
raw_payload_text`, append-only evidence) already holds every template the
device sent, unencrypted, since before this change. Encrypting the copy does
not remove those; redacting `tmp=` from stored raw messages would break the
"raw evidence is never rewritten" rule, so it needs an explicit decision.

What was built (branch `feature/device-templates`):

- `devices/services/templates.py`: encrypt/decrypt, `save_from_payload` (every
  `biodata`/`BIODATA` upload, called by `/iclock/cdata`), `save_from_messages`
  (from uploads already stored), `templates_for`, `as_payload`, `saved_counts`,
  `key_problem` and the system check.
- `devices/services/commands.py`: `build_template_update` (PushSDK 3.x
  `DATA UPDATE biodata Pin=…\tNo=…\tIndex=…\tValid=…\tDuress=…\tType=…\tMajorVer=…\tMinorVer=…\tFormat=…\tTmp=…`
  — **not yet measured**), `push_to_device` (all-or-nothing, user record first;
  refuses a 2.x device, another model's template, bad numbers/roles/cards; while
  `TEMPLATE_WRITE_MEASURED` is False templates go only to test user
  `TEST_USER_ID` = 99999), `COMMANDS_PER_POLL` = 5 per check-in (a
  server-address pair is never split), queued template bodies kept encrypted
  and redacted (`Tmp=…`) once handed over, `note_results` / `recent_results`
  (each `ID=&Return=` answer kept beside its command, last 50).
- Device users page: **Save fingerprints and faces**, a **Saved here** column,
  a **trial card** (copy one user's saved finger/face to test user 99999;
  **Remove test user 99999**) and **Commands and answers**.
- Tests: `devices/tests_templates.py` (28, made-up template strings — real ones
  never go in the repository); `devices` app 321 OK.
- `.env.example`: `BIOMETRIC_TEMPLATE_KEY=` (placeholder). `requirements.txt`:
  `cryptography`, `cffi`, `pycparser`.

**Measured on the office SenseFace 2A (NYU7251601501, ZAM70-NF24HA-Ver3.0.15,
Push 3.0.4S), company Amazon, 2026-09-19:** `DATA QUERY tablename=biodata,…`
→ `Return=8`: 4 fingerprints (Type 1, MajorVer 13, ~1.5 KB base64) and 4 faces
(Type 9, MajorVer 40, MinorVer 1, ~850 chars) for 445966, 445962, 445900,
445961; 445963 has none. Its user table has three rows with an **empty user
number** (uid 7, 8, 9) left by the old lowercase-write trap; they cannot be
removed by Pin and must be deleted on the terminal.

**Write commands measured on the office 2A, 2026-09-19 (Ajay at the device):**

| What | Command that works | Proof |
|---|---|---|
| User record | `DATA UPDATE user Pin=…	Name=…	CardNo=…	Privilege=…	Grp=1` | read back in the user table |
| Role | field **`Privilege`** (0/2/6/14). **`Pri` is ignored** (Return=0, nothing changes) — the old code sent `Pri`, so no role sent before this ever applied | 99999 read back `privilege=14`, opened the admin menu |
| Card | `CardNo=` in the user record | read back (Nihal 196793, Sajal 2796848) |
| Fingerprint | `DATA UPDATE biodata Pin=…	No=6	Index=0	Valid=1	Duress=0	Type=1	MajorVer=13	MinorVer=0	Format=0	Tmp=…` | Nihal's saved finger written to 99999 (Nihal deleted from the device first): the device identified him as 99999 |
| Door permission | `DATA UPDATE userauthorize Pin=…	AuthorizeTimezoneId=1	AuthorizeDoorId=1` | without it: "Invalid time period" (rtlog event 23); after it the userauthorize count went 3 -> 4 and he was let through. The device counts this table when asked but does not upload its rows |
| Delete one user | `DATA DELETE user Pin=…` (as before) | 99999 gone from the read-back |
| Face | same `biodata` form, `Type=9`, `No=0`, `MajorVer=40`, `MinorVer=1` | Ajay removed himself on the terminal; his saved face, finger and card were written back to 445962 and each was recognised as him |

Re-sending a user record keeps that user's fingerprint and door permission.
Ajay's own 445962 had no door permission before any of this (refused at 14:04,
before the first write) and was given one. Nihal (445966, Super Admin, card)
and Sajal (445961, card), removed for the test, were restored from the
software with fingerprint, face and door permission; Ajay (445962, Super
Admin) the same after he removed himself.

The code now sends `Privilege`, adds the door permission on an access-control
device (`needs_access_grant`: DeviceType `acc`), writes fingerprints and faces to any
user on this model (`MEASURED_TEMPLATE_TYPES = {"1", "9"}`); an unmeasured type
still goes only to test user 99999, and the face trial card is hidden. `take_pending_commands` no longer fails the whole reply when a
template cannot be decrypted: that one command is dropped and shown as not
sent (a second dev server without the key had returned 500 to every poll).

Next: a second device of the same model for the real device-to-device test
(so far each template was written back to the device that captured it); the 3A the same way (ATT2 forms) once a 3A is
reachable; then bulk queueing beyond `MAX_PENDING` for whole fleets.

## Device data flow, part 2: mapping, bulk map, copy between devices — 2026-09-19 (Claude, Ajay's session)

Built on main after the company-departments merge (branch `feature/device-mapping`).
The Employee ID (the employee's current code) is the device user number.

- **Employees list:** a **Devices** column (Mapped · N / Not mapped, and Finger ·
  Face when the server holds them), a **Map** button per row and **Bulk map to
  devices** on the page. Map dialog: the employee's branch shown read-only, a
  device of that branch (Select2), "Counts from" date, both switches ticked.
  Bulk map: a branch (read-only when the viewer has one) and all its devices or
  one. Anyone who may edit employees in the branch (`employees.edit`) may map;
  both views are in `BRANCH_PAGES`.
- **Mapping** (`devices/services/mapping.py` `map_employee`, `map_one`,
  `map_branch`): creates the DeviceEnrollment under the Employee ID (digits only,
  ≤ 20); refuses another branch's device, a second mapping, a number another
  person holds there. A person not on the device yet — or on it without a
  fingerprint/face another same-model device captured — is **sent to it** via
  `push_to_device` with name, card, role (from any company device that reports
  them), door permission, fingerprint and face. A start day before today
  re-checks the company's excluded punches from that day (administrators).
- **Device users:** **Map automatically by Employee ID** (unmapped users whose
  number is an employee's current code; nothing written to the device).
  **Removed from device**: a user absent from the device's latest complete user
  list (the upload answering "Refresh user list" carries `cmdid`) is kept on
  the list, marked, sorted last and not counted as unmapped.
- **Copy users to another device** (Ajay, 2026-09-19): checkboxes with a
  select-all on Device users; ticking shows a selection bar (count, "Select all
  N on this device", Clear, the target device, Copy to device). Targets are the
  company's other devices **of the same model** only. `transfer_users` copies
  name, card, role, door permission, fingerprint and face from the source's
  saved templates; a user mapped to an employee on the source is mapped on the
  target too when it is in that employee's branch. Ticks survive paging.
- **Outbox** (`DeviceOutboxCommand`, `devices.0007`): device writes now wait in
  their own table (up to 5,000 per device) instead of the 10-slot refresh queue,
  handed over 5 per check-in after any refresh commands; answers mark each row
  done/refused; a template body waits encrypted and is cleared once sent.
- Shared UI: a native `<dialog>` modal and the selection bar/checkbox in
  `components.css`; the date picker attaches to a dialog it sits in and follows
  a value set by script.
- Tests: `devices/tests_mapping.py` (23); table/template tests updated for the
  new columns and the outbox. Browser-checked (rendered pages) at 1280 and 375.
- No `.env` change. Migration `devices.0007`.

### Part 2b — the scenarios (Ajay, 2026-09-19)

| Situation | Where | What happens |
|---|---|---|
| People enrolled at the terminal, not in the software | Device users → tick (or "Add them all") → **Add as employees** | Employee per user: name from the device, Employee ID = device number, device's branch, department/designation **"Unassigned"** (made on first use; HR moves them later), linked at once, fingerprint/face kept. No salary yet. Someone whose number is already an Employee ID is linked, not duplicated (`import_users`) |
| Employees in the software (bulk-made), not on devices | Employees → tick / Select all → **Send to devices** | To every device of their branch: ID and name (+ card, fingerprint, face when saved); enrol the rest at the terminal and the device reports the templates back (`send_employees`) |
| Both exist, numbers match | Device users → **Link to existing employees** | Linked by Employee ID, nothing written |
| New or replaced device of the same model | New device's Users → **Load employees onto this device** | Every active employee of its branch, with the saved fingerprint/face from any device of the model (`load_device`) |
| A second device alongside the first | Device users → tick → **Copy to device** | Same model only (`transfer_users`) |

Checkboxes are always on Device users now (not only when a copy target exists).
The old "Create employees for the unmapped users" (draft codes `DEV-<n>`) is
replaced on the page by Add as employees (Employee ID = device number).
Tests: `ScenarioTests` in `devices/tests_mapping.py`.

### Verified on the office 2A — 2026-09-19 (Ajay at the device)

Everyone except Ajay deleted on the terminal, then **Load employees onto this
device**: Moin, Nihal and Sajal came back with name, card, role, door
permission, fingerprint and face — **faces and fingers recognised for everyone,
Nihal's card works and he opens the admin menu (Super Admin restored)**.
Rayhan went back with ID and name only (nothing captured yet). The
device → software → device loop is proven on the 2A for all of it.

Still open: capture on one 2A and write to a *second* 2A (no second unit yet);
the 3A (ATT2, writes refused, unmeasured); volume; the raw-upload encryption
decision; merging `feature/device-mapping` to main (awaiting Ajay).

### Plan — next session (2026-09-20), agreed with Ajay

1. **Volume test on the 2A, outside office hours:** put **at least 50 test
   users** on the device from the software, time it, then **remove them all from
   the software** and confirm the device's user count is back to where it was.
   Only test numbers (a reserved range, e.g. 90001–90050), deleted by Pin only.
2. Needed for that test, to build first:
   - **Bulk "Remove from device"** in the Device users selection bar (today
     Remove is one row at a time), behind the confirm modal, delete by Pin only.
   - **A progress card** on the device's Users page: done / refused / waiting,
     a bar and time left, refreshing itself, kept when you leave the page; a
     "Sending…" badge on the device in the Devices list; refused ones listed per
     person with Retry.
3. **Speed, measured during that test:** raise commands per check-in from 5
   (cautious, not measured) to 20, then 50 (the 2A reports MaxPackageSize ≈ 2 MB,
   a template command is ≈ 1.5 KB); and shorten the device's check-in interval
   (Delay 10 s → 2–3 s) while a job runs, restored to 10 s when it finishes.
   Watch that scans are still recognised promptly while a batch is written.
   Target: 500 people ≈ 7 min at 50/check-in, ≈ 2 min with the shorter interval.
4. Then: merge to main (after Ajay's go, full suite first), CSV/Excel bulk
   employee import, removal from devices when employment ends.

### 3A remote test — checklist from what the 2A taught us (2026-09-19)

The 3A is reachable only through `workforce.iglweb.com` and nobody is on site,
so the device must prove every write itself: **each write is followed by a
read-back** (`DATA QUERY USERINFO PIN=99999`, proven on this 3A) and compared.
Test user 99999 only, on the less-used 3A, outside office hours, one command at a
time. Before anything: pull both 3As' users + fingerprints/faces (read-only,
proven) — the backup. Needs the new code on the live server first (blocked by
the company-departments migration: wipe or a data-keeping migration).

| 2A trap (what happened) | Check on the 3A |
|---|---|
| **"Done" is not proof.** `Return=0` came back for commands that changed nothing or did the wrong thing | Read back after every write; compare field by field |
| **Write names ≠ upload names.** Lowercase `pin=` was accepted and made a user with an **empty number** (the three empty rows on the 2A, undeletable by Pin); `Card` was ignored, `CardNo` worked | Write with the spelling the 3A *uploads* (`PIN`, `Name`, `Pri`, `Card`, `Grp`, `TZ`) and read back; any field missing from the read-back means a wrong name |
| **Role silently ignored.** `Pri=14` → nothing; `Privilege=14` worked | Test the role on its own (0 → 14) and read back; on the 3A `Pri` is the documented name — prove it |
| **"Invalid time period"** (rtlog event 23): a user written from software had **no door permission** (`userauthorize`), so the device recognised and refused them | The 3A is time-attendance (`DeviceType=att`): expect no door table, **but** its user row carries `TZ=0000000100000000` and `Grp=1` — a wrong or blank TZ/group can refuse the same way. Write TZ and Grp exactly as the 3A uploads them, and look for the refusal code in its scans |
| **Device type forgotten after the DB rebuild** (the device does not re-register), so the door permission was skipped | Do not rely on registration data; the dialect comes from what the device announced/sent, and the 3A is already known as ATT2 |
| **A wrong delete key wiped every user** (`uid=` on the 2A) | **No deletes on the client's 3A.** 99999 stays, harmless, with no templates of its own. Delete is measured on an office 3A |
| **Several options in one command** became one wrong value (`SET OPTION` with tabs) | One field/option per command when in doubt; never the server address on the 3A |
| **Template types.** 2A: fingerprint Type 1 v13, face Type 9 v40.1; templates only transfer within one model | Read the 3A's own types/versions from the backup; `BIODATA` vs the older `FINGERTMP`/`FACE` — try `BIODATA` first (it uploads that), read back, compare the stored template exactly (hash) |
| **Verify mode.** The 3A uploads `Verify=-1` (device default) | Send `Verify=-1` or omit it; a wrong verify mode could stop face/finger working |
| **Query forms differ per dialect** (3.x table form → `-1004` on the 3A; `USERINFO` → `-629` on the 2A) | Only the 2.x forms on the 3A |
| **Scans made while offline were not re-sent** by the 3A until asked (`DATA QUERY ATTLOG`) | Already handled (catch-up); after the test, confirm no scans were missed |
| **"Removed from device" needs a complete user list** marked with `cmdid` — the 2A's answers have it | The 3A's `USERINFO` answer may not; check before trusting the Removed badge there |
| **Invented comm key → 401** after registration | Leave the 3A's comm key as it is |
| **Two dev servers on one port** split device and browser traffic | Not relevant on the live server; check only one worker set is serving |

Recognition (does the copied face open for the person) and delete stay
unproven until someone stands at a 3A — recommend a 3A in the office.

### Part 2c — remove from the device in bulk, and a progress card — 2026-09-20

- **Remove from device** in the Device users selection bar (and the row's own
  Remove button, now through the same service): deletes **by user number only**
  — the form measured as safe — and **never the device's last super admin**
  (removing every administrator leaves a terminal nobody can open the menu on;
  only a factory reset recovers it). Saved fingerprints/faces, the enrollment
  and the punch history are all kept, so anyone removed can be sent back.
  `mapping.remove_users`; refused on a 2.x device (unmeasured).
- **Single user writes now use the outbox too** (`queue_user_push`,
  `queue_user_delete`): they went to the 10-slot refresh queue, which a bulk
  removal would have overflowed — found by the new tests.
- **Progress card** on Device users: "Sending to <device> — N of M", a bar,
  done / waiting / refused, time left (from the queue and the device's
  check-in interval), refreshing every 5 s and stopping when the run ends.
  It survives leaving the page. `commands.job_progress` +
  `devices:device_job_progress` (JSON) + `devices/js/job_progress.js`.
- The confirm modal now also takes its wording from the **button** pressed, so
  one bar with several actions asks only for the risky one.
- Tests: `RemoveFromDeviceTests`, `JobProgressTests` (devices: 362 OK).

### 3A writes measured on the client's device — 2026-09-20

Remote, through `workforce.iglweb.com`, nobody on site; one device only
("Healthy Chooice Shade - 1"), test user 99999, every write read back with
`DATA QUERY USERINFO PIN=99999`.

| Sent | Answer | Read back |
|---|---|---|
| `DATA QUERY tablename=user,…` (3.x) | **Refused (-1004)** | — |
| `DATA QUERY USERINFO` | Done (0) | the whole user list, with BIODATA |
| `DATA UPDATE USERINFO PIN=99999⇥Name=TEST 99999⇥Pri=0⇥Passwd=⇥Card=⇥Grp=1⇥TZ=0000000100000000` | Done (0) | `name "TEST 99999", role Normal User` — **the 2.x user write is proven** |
| the same with `Card=987654321` and one `DATA UPDATE BIODATA` per template | Done (0) | `card 987654321, 1 fingerprint, 1 face` — the device **stored** both templates |

Also found and fixed on the way: after the server's database was rebuilt the
device never re-announced, so the dialect fell back to 3.x and Refresh user
list was refused — `protocol.dialect` now falls back to the model catalogue
(`senseface-3a` speaks ATT2) and Edit device offers a 2.x override. The trial
card also refused to write a user record without a template; it now writes the
record alone, which is the right first step on an unproven protocol.

**What this changes:** `MEASURED_WRITES["att2"] = {"user"}` — a real person's
record, name, role and card may now be written to a 3A (so the client's people
can be put on their devices from the software). **Templates still go only to
test user 99999**: the device stored a copied fingerprint and face, but nobody
has scanned against one, so "it stores it" is not yet "it recognises them".
**Deleting stays refused on ATT2 entirely**, not even trialled — the wrong
delete key wiped a 2A, and this device is at a client with nobody on site.

Still open for the 3A: recognition of a copied template (watch for punches
from 99999, or someone at the terminal), deletes, and a second 3A for a true
device-to-device copy.
## 2026-09-20 — Tests for the department and designation screens (Nihal)

Branch `feature/department-screen-tests`, from main. The screens rebuilt on
2026-09-19 (Departments repurposed, Designations given their own page) shipped
without tests; Ajay asked for them. 19 tests in
`organization/tests_department_screens.py`, covering the refusals that carry
the rules rather than only that a page renders:

- Departments: the list shows the department and its branch; adding one;
  a branch refusing a second department with the same code; the same code
  being free in another branch; editing renaming it while the **branch stays
  fixed**; a department with employees refusing to deactivate; an empty one
  deactivating; copying to another branch bringing the designations but
  **not** the head; copying twice skipping what is already there.
- Designations: the list showing the title, its department and branch; adding
  one; a department refusing a second title with the same code; the same code
  being free in another department; editing renaming it while the
  **department stays fixed**; a parent in another department being refused;
  a title somebody holds refusing to deactivate; an unused one deactivating
  from the list.
- Who may: an Employee login is sent to My account from all four pages, and
  the services refuse a crafted call as well.

No migration, no `.env` change. Full suite 1213 OK.
## 2026-09-20 — Attendance date and date-range filters (Nihal)

Branch `feature/attendance-date-filters`, from main `5302833` (Ajay's task B).
No migration, no `.env` change. Full suite 1163 OK.

- **Daily list**: an **On date** single-day filter and a **From / To** range,
  both using the project widgets (`data-datepicker`, `data-daterange`), kept in
  the query string and applied *before* the server-side table, so its counts
  are the real counts of the chosen window. Precedence: a single date wins,
  then the range, then the month selectors. A range is capped at 366 days
  (the window is recalculated on read, as Re-check punches is); a backwards
  range is refused with a message and the month is shown instead. The card
  heading and the badge show the active window.
- **Calendar**: a **Jump to date** picker sets the month shown; the month/year
  selectors and the prev/next arrows still work.
- The filter is a real Django form (`DailyListFilterForm` in
  `attendance/forms.py`) so `common/tests_form_controls.py` — the sweep that
  fails on a browser-default picker — covers these fields too.

7 tests in `attendance/tests_date_filters.py`: a single date, a range, a
one-sided range as a single day, a backwards range falling back to the month,
the single date overriding a range, the inputs rendering, and the calendar
jump landing on the right month.
## 2026-09-20 — Department head access (Nihal, framework included)

Branch `feature/department-head-access`, from main `5302833`. Ajay's decision:
the head of a department manages that department's people, and Nihal writes all
of it including `access_control`. No migration, no `.env` change, no new
sidebar destination (a head uses pages already in `BRANCH_PAGES`).
Full suite **1214 OK with no existing test changed** — the only test file added
is `access_control/tests_department_head.py`.

**The framework, beside the branch one** (`access_control/branch_access.py`):

- `HEAD_CODES` — `employees.view`, `attendance.view`, `attendance.fix`,
  `leave.view`, `leave.approve`, `overtime.view`. Deliberately out:
  `employees.edit`, `employees.logins`, `salary.view`, `salary.prepare`,
  `overtime.decide` (it changes pay) and `access.grant`.
- `headed_departments(user, company_id, at=None)` — the active departments
  whose `head` is this user. The field keeps no dated history, so `at` is
  accepted (a dated head would slot in) but unused.
- `scope_for(...) -> Scope(branches, departments)`, and
  `can(..., branch_id=None, department_id=None)`,
  `scope_queryset(..., department_field=None)`.

Two semantics worth remembering:

- **`can(branch_id=X)` keeps its old meaning.** Heading a department inside X
  does *not* open branch X — a head is not a branch-wide anything. The row's
  `department_id` must be passed for a head to pass.
- **`can()` with neither id** answers "anywhere", and that now counts
  departments. That is what makes `page_access.may_open` open the page to a
  head, and it is the only behaviour change; nothing depended on it before,
  because nobody was a head.
- `scope_queryset` **without** `department_field` is byte-identical to before.

**Pages filtered by department as well as branch** (Ajay's as well as Nihal's):
employees list and employee page, attendance daily list / calendar / day panel
/ days to review / fix a day / withdraw / missed scans, leave list and approval
inbox, overtime list (view only). Enforced in the services too —
`require_fix_day`, `correction_services`, `scan_requests.reviewable/decide`,
`leaves.workflow.reviewable` (which `decide_request` re-runs), and payroll's
`_record_in_scope`.

**A head never decides their own** day fix, missed scan or leave; those fall
back to the branch manager or the company. Pay stays hidden. Access ends the
moment the head field changes or the department is deactivated, and the change
is audited on its own line, `department.head_changed`, with the before/after
employee id.

**A leak caught during the build, recorded because it nearly shipped:** the
first cut widened payroll's branch queryset to include the head's branch, which
would have let a head open *another department's* overtime day in that branch.
`branches` is now the genuine branch reach used for filtering, a separate
`choice_branches` feeds only the branch dropdown, and `_record_in_scope` allows
a branch match **or** a headed-department match. Two tests cover it.

20 tests: what a head holds and does not, the three boundaries (own record,
another department in the same branch, another branch), no editing / no pay /
no deciding overtime, losing access when the head field or the department
status changes, and the audit line.


### Leavers are taken off the terminals — 2026-09-20

Ending employment already closed the device enrollments, so a leaver's scans
stopped counting — but their face and fingerprint stayed on the terminal and
still opened the door until somebody deleted them there by hand.

**End employment → "End their device access"** (the same tick, renamed) now
also removes them from every device they are on:

- `mapping.remove_on_leaving` deletes by user number only, the proven form.
- A device whose protocol has **no measured delete** (the 3A) is **named on
  screen** — "Delete them on the terminal itself: <device> (user <n>)" —
  rather than silently leaving them enrolled.
- Their saved fingerprint and face are **kept**, so someone who returns is put
  straight back with Send to devices.
- Audited as `device.users_removed_on_leaving`, with what went to each device
  and what was left for a person.
- `mapping.still_on_devices(employee)` gives the devices someone is still on.

Tests: `LeaverRemovalTests` in devices/tests_mapping.py (5). Full suite 1261 OK.

### 3A: templates enabled for real people; delete trialled — 2026-09-20 (Ajay's call)

Ajay: treat the copied template as working and finish the flow now, rather than
waiting for Monday's scan.

- `MEASURED_WRITES["att2"] = {"user", "template"}` — a 3A now takes a person's
  record, name, role, card **and** their fingerprint and face, so employees can
  be bulk-uploaded to another 3A with everything. Evidence so far: the device
  stored a copied fingerprint and face for test user 99999 and reported them
  back. **A live scan against a copied template is still not witnessed**; if
  copies turn out not to match, people use their card until they re-enrol, and
  nothing is lost (the originals stay on the old device and on the server).
- **Delete on 2.x is now trialled on test user 99999 only**, the last unmeasured
  command: `DATA DELETE USERINFO PIN=99999` (upper case, as the query and write
  forms measured on this device). A real person is still refused until the
  trial passes — a wrong delete key wiped a 2A. Both 3As' users, cards, roles
  and templates are already saved here, so even the worst case is recoverable
  by re-sending them.
- The read-back card stays on any 2.x device after the trial form goes: asking
  the device what it holds is how every write is checked on this protocol.

To finish the 3A: press **Remove test user 99999** on the device's Users page,
then **Refresh user list** and check the count drops by exactly one (49 → 48).
Then deletes can be enabled for real people, and leaver removal works there too.

## The Employees list drops the pay column when there is no pay to show (2026-09-20)

Ajay's answer to the note left on the department head work: the "Base rate"
column used to be rendered for every viewer, showing a dash to anyone without
`salary.view`. It is now built only when the viewer may see pay in **at least
one** branch — otherwise the header and every cell go together, so the table is
not left with a column of dashes.

Who keeps it: owner, company admin and any company login, and a **branch
manager**, who holds every branch permission in their own branches
automatically, `salary.view` included. Who loses it: a **department head**, and
an employee login granted `employees.view` without `salary.view`.

Seeing pay in one branch is enough for the column to exist; the existing
per-row `show_rate` check still withholds another branch's rate, so a partly
granted viewer sees the column with dashes where they may not look. Sorting by
pay is still offered only to a company login, and the sortable-column list is
built from the same column list, so the two cannot drift apart.

9 tests in `base_template/tests_employee_list_pay.py`, including one that
counts `<th>` against `<td>` so a dropped header can never leave its cells
behind, and one that pins the sortable-column list for both shapes.

## Bulk employee import: Employee ID and Name (2026-09-21)

A new company arrives with 400-600 people. The file carries **two columns
only — `Employee ID` and `Name`**, the two things the attendance terminals know a
person by. Everything else (department, designation, salary, contact details)
is filled in afterwards on Edit employee, as HR gets to each person. This
replaces the first, many-column version on this branch, which was never merged.

**No database change.** Each person is created the way the device import
already creates one (`devices.services.mapping`), so both ways in behave the
same: placed in the branch's **Unassigned** department and designation
(`unassigned_placement`, made on first use, reused after), **no salary
record** (payroll already skips such people by name), `needs_hr_review` in
their metadata. They count for attendance at once — with no department shift
they work the company shift. Their placement starts at **midnight today** in
the company's timezone, so HR setting the real department "from today" on
Edit employee *corrects* that row instead of adding a one-day history line
(tested).

**Which branch:**
- The company picks it from a dropdown that **starts on the default branch**;
  not changing it means the default branch.
- A **branch manager** imports into their own branch only. With one branch the
  field is **locked** (a disabled field, so a posted value is ignored); with
  several, the dropdown lists only theirs. `check_branch` refuses any other
  branch in the service too.
- Permission: `employees.edit` in that branch, as Create employee. No pay is
  set, so `salary.prepare` is not needed.

**Steps:** download the demo CSV (the headings and five made-up people) →
upload → preview (nothing written; every bad row named with its line: not
digits, missing, repeated in the file, already in the company) → confirm. All
or nothing, one transaction, one `employees.imported` audit line, and
everything re-checked at confirm because it comes back through the session.
Headings are forgiving ("Employee ID", "emp id", "EMPID"); Excel .xlsx is still
read (openpyxl stays in requirements.txt); 2000 rows per file.

`BRANCH_PAGES` gains the three import views under `employees.edit` — purely
additive; without it SelfServiceGate bounces a branch manager to `/me/`.

35 tests in `organization/tests_employee_import.py`. Clearing the company's
branch dropdown is not an error: an empty branch means the default branch.

## "Employee ID" everywhere, and same-day edits no longer refused (2026-09-21)

**Label.** The employee's number is called **Employee ID** wherever it is
shown — the same words the device pages already use: Employees list and access
list column, the employee page's placement history, My account, the payslip,
Create/Edit employee, the End employment note, the code-clash messages, and
the import (file heading, demo file, preview). Labels only; the field is still
`employee_code`. Branch, department, designation, leave-type and shift codes
keep "Code". The import still accepts "EMP-ID", "Emp Id" and "EMPID" as the
heading.

**Bug fixed: editing someone on the day their placement began.** Both device
paths start a placement at the moment they run (`devices/services/mapping.py`
`_import_rows` and `user_sync.py`, e.g. 14:05). Edit employee works in whole
days — "from 21 Sep" arrives as midnight — and midnight is before 14:05, so:

- setting the real department "from today" on the import day was refused:
  "The current placement started on 21 Sep 2026; a change cannot start before it";
- the **first salary on its own default date** (the day they were placed) was
  refused on *any* day: "They were placed on 21 Sep 2026; the salary cannot
  start before that" — so every device-imported person needed someone to type
  a later date by hand.

Fixed in one place, `organization/employee_edit_services._on_the_day`: a date
on the same local day that the placement or salary began means *that day*. A
placement or salary change becomes a correction of the current row; a first
salary starts with the placement, never before it. A date on an earlier day is
still refused. Ajay's device files are untouched, and people already imported
this way are fixed too, because the rule is on the edit side.

8 tests in `organization/tests_same_day_edits.py`, driving the real device
import and the real Edit employee page — they failed with exactly those two
messages before the fix.

## A changed name, card or role reaches the terminals — 2026-09-21

The device shows the name it was given at enrolment and keeps showing it
until something tells it otherwise. Renaming somebody in the software left
the old name on every terminal, and there was no way at all to change their
card or their role from here.

`devices.services.mapping.resend_identity(actor, employee, only_device=None)`
writes the record again — number, name, card, role — to every device the
person is live on. The device keys people by number, so this updates them in
place: nothing is duplicated, and the fingerprint and face already on the
terminal are untouched. Templates are deliberately not re-sent; the device
already has them. A protocol with no measured user write is reported, not
pretended at.

Three ways in:

- **Renaming an employee** (Edit employee → details) sends it by itself.
  Changing their phone or email does not.
- **Edit enrollment** now carries **Card number** and **Role on the terminal**,
  and saving either sends the record. This is also the only way to make
  somebody a super admin from the software — which is what the last-super-admin
  guard on leaver removal tells an administrator to do.
- **Push user record** on the Device users page goes through the same service.

Two traps this closed, both of which would have been silent:

- The old push button sent name and card with `privilege` left at its default,
  so pushing a terminal administrator's record demoted them to a normal user.
  The privilege is part of the same write; it now always goes with it.
- `DeviceEnrollment.device_privilege` defaulted to "normal user" and was never
  filled in from the device, so the software believed every administrator was
  an ordinary user. Mapping now records what the terminal reports
  (`mapping.privilege_of`): 14 → Device admin, 0 → Normal user, anything else
  (an enroller, a manager) → Other, which means "leave whatever the device
  holds" and is never overwritten.

On 2.x the user row carries its own `Grp` and `TZ`, so `_att2_user_defaults`
now prefers **that person's** group and time zone over the device's usual ones.
Re-sending a changed name with the wrong time zone is exactly how a recognised
person starts being refused at the door ("Invalid time period", measured on the
2A on 2026-09-19).

Tests: 7 in `devices/tests_mapping.py::ResendIdentityTests` (both devices, the
name going without a template, an administrator not demoted, an unnamed role
left alone, one named device, renaming sending by itself, and another field
sending nothing) and one in `devices/tests_att2.py` that fails if the person's
own group and time zone are not used.

## Excel demo file, "Needs setup" filter, Excel/PDF downloads (2026-09-21)

**Import: an Excel demo file.** "Download demo file (Excel)" beside the CSV
one — same two headings, same five people, built with openpyxl, Employee IDs
stored as text so Excel does not reformat them. Served by the same view
(`?format=xlsx`), so no new page-access entry. A test reads both demo files
back through the parser and requires identical rows. The file stays two
columns; no update mode (Ajay's decision).

**"Needs setup" on the Employees list.** All / Needs department / Needs salary
/ Needs both / Complete, each with a count, and a chip on the row ("No
department", "No salary"). The states are **computed from the live data every
request** — the department is the branch's Unassigned row (`department__code`),
there is no salary record (`table_rate` is null) — never from
`needs_hr_review`, which the import still writes for the audit trail but which
nobody clears; a test fixes someone and watches them move while the flag stays
set. Options are inclusive ("Needs department" includes those needing both).
Pay rule: the salary side only counts rows whose pay the viewer may see, so a
department head gets no salary options, no "No salary" chip, and a crafted
`?setup=salary` returns nobody; a viewer with pay in one branch only sees that
branch's salary gaps. Counts are one aggregate over the scoped, searched,
status-filtered list; NULL-safe (someone with no placement lands in exactly
one state).

**Downloads — one rule above the rest: a download is the page's own view with
`?format=xlsx|pdf`.** Employees list → Excel/PDF; Attendance Daily list →
Excel/PDF; Attendance calendar → PDF only. Because it is the same view:
- the **same permissions** by construction — same SelfServiceGate entry, same
  scoping, no new URL or BRANCH_PAGES entry;
- the **same rows** — the page and the download share one query function
  (`base_template.views.employee_list_query`, `attendance.views.daily_list_query`),
  and the table search/sort code is now one helper in `base_template/tables.py`
  (`_search_and_order`) used by both `paginate` and the new `table_queryset`.
  The live table's search box and sort live in DataTables, not the address bar,
  so `base_template/js/export_links.js` adds them to the link at click time
  (`search[value]`, `order[i][...]` — the table's own request format); the
  table exposes itself as `table.serverTableApi`. Without JS the link still
  carries the page filters and the no-script `table_q`.

Pay in the Employees file follows the screen exactly: Salary / Currency / Pay
basis columns only for a viewer who may see pay in at least one branch
(`show_rate_column`), and blank on any row whose pay that viewer may not see
(`show_rate`). Tested for a department head, an employees.view-only login, a
viewer with pay in one of two branches, and a branch manager.

Every file says what it is — title, filters (scope, search, status, setup,
period, branch, employee, table search, sort), row count, who and when — as a
header block in Excel and a subtitle in PDF. Filenames:
`employees-headoffice-2026-09-21.xlsx`, `attendance-headoffice-2026-09.pdf`,
`attendance-liveltd-2026-08-10-to-2026-08-12.xlsx`,
`attendance-calendar-rahim-2026-08.pdf` — the chosen or only branch, else the
company.

**Ceilings** (`common/exports.MAX_ROWS`): 10,000 rows for Excel, 1,500 for PDF.
Over it the download is refused with a message naming the ceiling and asking
for a narrower filter; nothing is truncated, and nothing is recorded. Measured
at the ceiling: PDF 1,500 rows 3.3 s, Excel 10,000 rows 2.5 s.

**Audit:** every download is `export.downloaded` with page, format, filters and
row count.

**Calendar PDF** is one person's month, as the page is: the summary strip and
the Monday-first grid, each square with status, in–out, time in office, late
minutes and note. Same fallback as the page for someone outside the viewer's
branches. `?format=xlsx` on the calendar just shows the page.

**New dependencies:** `reportlab==5.0.1`, which brings `pillow==12.3.0` and
`charset-normalizer==3.5.1` — prebuilt wheels, no system packages. (The
Employee.photo comment about keeping Pillow out of the dependency set is now
out of date; the field itself is unchanged.) PDF uses Helvetica, so a name in a
non-Latin script prints as boxes — a Unicode TTF would fix it if needed.
`pip install -r requirements.txt` on the server before restarting.

Tests: `common/tests_exports.py` (4, plus `xlsx_table` / `pdf_text` helpers
that read a download back), `base_template/tests_setup_filter.py` (9),
`base_template/tests_employee_export.py` (16), `attendance/tests_exports.py`
(15), and 2 more in `organization/tests_employee_import.py`. Full suite 1373 OK.

## Bangla names print correctly in every PDF (2026-09-22)

Ajay's next item: HR types real Bangla names, and a printed sheet of boxes
reads as lost data. Every PDF (Employees, Attendance, the calendar) now uses
one bundled font for the whole document, set on the document, every paragraph
style, the tables and the page footer — no per-string switching, and no
Helvetica left anywhere in the file (tested).

**The font is Hind Siliguri, not Noto Sans Bengali.** Noto Sans Bengali was
downloaded first and checked: it has **no Latin letters, no digits and no
punctuation**, so as the one font for a document every English name, date and
number would have printed as boxes. Hind Siliguri (Indian Type Foundry, SIL
Open Font License, from Google Fonts) has Bangla, Bangla digits, Latin, digits
and the `–` / `·` the files use, in Regular and Bold. Files and licence:
`common/fonts/` (~540 KB).

**Shaping, the part that is easy to miss.** Bangla letters present is not
enough: vowel signs such as ি are written after their consonant but drawn
before it, and conjuncts like ক্ষ্ম join into one glyph. reportlab does this
only when (a) `uharfbuzz` is installed — now in requirements.txt, prebuilt
wheel — and (b) the paragraph style has `shaping=1`, which reportlab defaults
**off**. Without (b) a "no boxes" test passes while names print scrambled, so
every style sets it and a test pins it; `_register_fonts` refuses to run
without uharfbuzz.

Tests (`common/tests_exports.py`, +5, and +2 in tests_employee_export):
Bangla names shape to real glyphs, never glyph 0 (.notdef, the box); a
control proves the check catches boxes (reportlab's Latin-only Vera draws the
same name as boxes); কি comes out with ি first; লক্ষ্মী is 3 glyphs from 7
characters; every style is the bundled font with shaping on; a PDF with a
Bangla title, line and row carries only Hind Siliguri; and a real employee
renamed in Bangla goes through the real Employees download (Excel keeps the
name exactly; the PDF has no Helvetica).

`tables.table_queryset` also carries Ajay's note: its `search[value]` /
`order[...]` params are not namespaced by table name yet — do that before a
download goes on a page with two server tables.

**Server:** `pip install -r requirements.txt` (adds uharfbuzz) before restart.
Full suite 1380 OK.

## Daily list filters on one row (2026-09-22)

The date picker's wrapper (`.dp`) is `width: 100%` so it fills a form field;
inside a `.toolbar` flex row that made "Any day" and "From – To" each take a
whole line of their own. In any toolbar a date picker now sizes like the
selects beside it (`.toolbar > .dp`). The Daily list's eight filters also get
`toolbar--fit`, which sizes its selects to their contents instead of the
150 px floor (a year does not need 150 px): month, year, branch, employee,
status, day, range and Apply now sit on one row at 1440 px and wrap cleanly on
a narrower screen, with no horizontal scroll. Checked in the running app at
1440 and 1100 px, both calendars still open full size. CSS only.

## A person brought in after noon lost that whole day — 2026-09-22

Dia scanned on the office 2A and her punches were **authorised** — and no
attendance day existed to hold them. Not a setting, and nothing on the screens
could have fixed it.

Attendance finds a person's shift by asking where they were placed at **noon**
on that day (`attendance/services.py`, `shift_on` → `_assignment_on`). The
device import stamped her placement at the moment it ran, **12:54**. At noon
she was placed nowhere, so no shift, so no window, so no record — while her
punches sat in the punch list marked authorised. Moin, imported on a previous
day at 00:00, was fine; that was the only difference between them.

**The code:** `mapping.day_start(company, day=None)` returns company midnight,
and everything the devices create now starts there — `_start()` (so the
mapping/enrollment), the assignment in `_import_rows`, and both rows in
`user_sync`. The other two doors into a placement were already correct:
Create employee converts the picked date to local midnight
(`organization/employee_forms.py`), and Nihal's CSV import does the same. All
four ways in now agree.

**The rows already written:** `devices/0008_first_placements_start_at_midnight`
moves them, so people imported before the fix are not left with a hole in
their first day either. Deliberately narrow — only a person's *earliest*
placement and the *earliest* mapping of one number on one device, only where
the employee's metadata or change reason says a device created them, only
where it is not already midnight, and never across a day boundary. A transfer
genuinely recorded at 3pm is a real event at a real time and is left alone.

Afterwards, "Re-check punches" for the day is what makes the earlier scans
count: identity is resolved at each punch's own instant, so scans from before
the mapping existed stay `unknown_employee` until the mapping covers them —
which, once it starts at midnight, it does.

3 tests in `devices/tests_mapping.py::PlacementStartsAtMidnightTests`: a
mapping made now starts at the start of today, an imported employee is placed
from the start of today, and a chosen day is still that day.

## Salary approval: submit, then approve (A11, 2026-09-22)

**What already existed, and what did not.** Ajay's A11 list opened with
"finalise / lock a month, with approval — nothing is finalised today". Checked
against the code: Finalise/lock was already built (button on Salary by month,
locks attendance and overtime via `locked_ranges`, employees then see My
payslips, audited Undo finalise); D Company's August and September are simply
drafts nobody has finalised. So were mid-month salary changes and proration,
manual bonus/deduction lines and the employee's salary history. Still
missing: **approval** (this entry), allowances/components, payslip PDF and
email, a carried-over correction after finalising, undo a waived penalty.

**The design, and why.** `accounts.uniq_current_company_administrator` allows
exactly **one** owner-or-company-admin per company, so "a second admin
approves" is impossible. The second person is whoever *prepares* salary:

- **Draft → Waiting for approval** — `submit_payroll`, by anyone who may
  prepare salary: the owner/admin, or a branch manager with `salary.prepare`
  (and later the payroll manager, once those pages exist). The month is one
  run for the company, so a branch submits all of it; the approver sees every
  branch.
- **Waiting → Finalised** — `approve_payroll`, the owner/admin only
  (`approval_blocker` says why not, on the page, before any click). When the
  owner/admin prepared the month themselves they approve their own: there is
  nobody else to ask.
- **Waiting → Draft** — `return_payroll`, with a reason: the owner/admin sends
  it back, or the submitter takes it back. The last reason shows on the Salary
  page until it is submitted again; every one is audited.
- **Finalised → Draft** — Undo finalise, unchanged.

**Nothing changes while it waits:** Generate refuses (it would otherwise have
quietly created a *second* draft run beside the submitted one — found while
reading `generate_payroll`), and bonus/deduction lines can be neither added
nor removed (`remove_adjustment` only refused a finalised month). Approving
re-runs the "overtime decided after this was generated" check that
finalising had.

`PayrollRun`: status `submitted` ("Waiting for approval"), `submitted_by/at`,
`returned_by/at`, `return_reason` — migration 0007, nullable fields only.
URLs: `payroll_submit`, `payroll_finalise` (kept, now the approve step, so the
sidebar's existing reference still matches), `payroll_return`,
`payroll_reopen`. `BRANCH_PAGES` gains submit and return under
`salary.prepare`; approve stays owner/admin. The one-step `finalise_payroll`
is gone from the real code; tests that only need a finalised month use a
helper in `payroll/tests_approval.py`.

Not changed, same as before this work: attendance fixed between generating
and approving does not block approval (finalising never checked it either).

17 tests in `payroll/tests_approval.py`; the older finalise/branch-salary/
adjustment tests now go through submit → approve. Checked in the running app
as the admin and as a branch manager (no submit/approve pressed on real data).
Full suite 1400 OK.

## The import takes old .xls files, and an "ID" column (2026-09-23)

A client's employee list (90 people) was refused. Two separate reasons, both
fixed:

1. **The file was a genuine Excel 97-2003 (.xls)** - an OLE container holding
   BIFF, which openpyxl cannot read at all, so only .csv and .xlsx were
   accepted. `xlrd==2.0.2` (94 KB, pure Python, BSD; 2.x reads .xls *only*)
   now reads it, dates and all.
2. **Its heading was `ID`, not `Employee ID`** - so the same list would have
   been refused even saved as CSV. The accepted spellings now include `ID`,
   `ID No`, `Code` and `Employee Code`, and `Employee` for the name column.
   Other columns (a serial number, say) are ignored as before. A refusal now
   also says what headings it *did* find, which is what makes this kind of
   mismatch obvious.

**Read by what the file is, not what it is named.** People rename
spreadsheets, and "export to Excel" often writes something else. The reader
picks by signature first - `PK..` (.xlsx), OLE or a bare BIFF stream (.xls) -
and only then by extension. So a .xlsx named .xls works, a CSV named .xls
works, and an HTML table saved as .xls (a common "export to Excel") gets its
own message instead of a confusing parse: "That file is a web page saved with
a spreadsheet name". Another OLE document (a .doc renamed .xls) or a
password-protected workbook says so too.

7 tests in `organization/tests_employee_import.py`. The .xls fixture is built
in the test with `struct` (a real BIFF stream xlrd reads), so no binary
fixture and no customer file lives in the repo. Verified against the client's
own File_01.xls outside the repo: 90 people, IDs read as digits
(830011, not 830011.0).

**Server:** `pip install -r requirements.txt` before restart, or .xls uploads
fail there while CSV and .xlsx keep working. Full suite 1406 OK.

### A vague heading must not beat the real one — 2026-09-23

Accepting a bare `ID` and `Code` as the employee-number column (so a client's
`ID | Name` file would import) made the **first** matching column win. A file
headed `ID | Employee ID | Name`, where `ID` is a row number, therefore
imported the row numbers: digits, so every check passed, and ninety people
would have arrived numbered 1 to 90 — becoming their device user numbers.

`_HEADING_WORDS` is now two tiers per column. A specific heading
(`Employee ID`, `Emp No`, `Employee Code`; `Name`, `Full Name`) beats a vague
one (`ID`, `Code`; `Employee`) **wherever each sits in the row**; between two
equally specific headings the left-hand column still wins. The client's
`ID | Name` file still imports, because nothing more specific is present.

4 tests in `organization/tests_employee_import.py::VagueHeadingsTests`.

## Approving refuses when attendance changed since the month was prepared (2026-09-23)

Ajay's answer to the question left open by the approval work: a day fixed
between generating and approving left the run's figures no longer matching
the attendance they came from, and approving finalised stale numbers.
`approve_payroll` now refuses — "Attendance changed for N people since this
was prepared" — in the same shape as the overtime-decided-after-generation
check beside it. Fixing a day while a month waits is still allowed; the
approval is what refuses. The Salary page says it too, while the month can
still be regenerated.

**Why a fingerprint and not a timestamp.** `_write_day` uses
`update_or_create`, so every recalculation rewrites the row and bumps
`updated_at`, and `refresh` recalculates an *open* month on every page view —
so "attendance rows touched since the run" would have blocked approval just
because somebody opened the Attendance page in the month being paid. Instead
each payslip carries a digest of what it was calculated from
(`FINGERPRINT_FIELDS`: status, worked/total/late/early-out minutes, payable
fraction, approved overtime, leave day), stored in `calculation_snapshot`;
approving compares it with the same digest taken now. A day rewritten with the
same values is not a change; a fixed day is. A payslip with no digest (any
draft generated before this shipped) never blocks.

6 tests in `payroll/tests_approval.py`. One is the false positive:
`recalculate` + `refresh` over the month, then approve — still fine. Another
is the real one, and writing it found that a single added scan changes
nothing the pay is built from (an unfinished visit: one scan in, none out),
so the test fixes the day with the pair it takes to matter — 540 minutes
becomes 690.

Full suite 1415 OK.
## Payslip PDF, and emailing it (A11, 2026-09-23)

**PDF.** A payslip downloads as a PDF from `?format=pdf` on its own page -
the company's payslip page and the employee's own - so it carries that page's
rules by construction: a branch manager gets their branches, an employee only
their own finalised months, and neither needs a new URL or access entry. It
holds the details block, the earning and deduction lines with quantity, rate
and amount, the attendance counts, any penalties, and the gross/deductions/net
box; a draft says on it that it can still change.

One PDF path, as Ajay asked: `common.exports.document_pdf` was added beside
`table_pdf` and `grid_pdf` - portrait, headed tables, a summary box - so a
payslip gets the bundled Hind Siliguri font, the shared page furniture and the
`export.downloaded` audit line. A Bangla name prints as letters here for the
same reason it does everywhere else. Both new tables set FONTNAME explicitly:
reportlab's table default is Helvetica, which crept back into the file and a
test caught it.

**Email.** "Email to employee" on the company's payslip page sends that PDF to
the address on the employee's record, audited as `payslip.emailed`.

- **Off until configured.** Mail settings come from .env; Django 6 refuses the
  old `EMAIL_*` names beside `MAILERS`, so they are private to settings.py and
  the project asks `settings.MAIL_CONFIGURED`. With nothing set the button is
  shown disabled with the reason, the service refuses, and mail goes to the
  console - no success message for a message nobody receives. `.env.example`
  documents the keys.
- **Only a finalised payslip**, and only to that employee: a draft can still
  change and is not theirs to see. Whoever may prepare salary in the payslip's
  branch may send it (the same people who may change its lines); the
  employee's own page never offers it.
- The reason it cannot be sent - not configured, not finalised, no address -
  is on the page beside the button, not discovered after a click.

15 tests in `payroll/tests_payslip_pdf.py`, including a Bangla name through
the real download and an email with the PDF attached (locmem backend). Full
suite 1425 OK.
## Allowances and recurring deductions (A11, 2026-09-23)

House rent, transport, provident fund: paid on top of basic salary or taken
off it every month, on the payslip beside basic and the one-off bonus lines.

**Two steps, and the smaller half of the documented design.** The docs plan
four tables (component catalogue, reusable structures, structure lines,
per-employee structure assignment). This builds the two that deliver the
feature - `SalaryComponent` (the company's catalogue) and
`EmployeeSalaryComponent` (who has what, dated) - and leaves reusable
structures for when a company needs to hand the same bundle to many people at
once. Naming a component pays nobody; it has to be given to someone.

**Dated, like basic pay.** A change is a new row: giving the same component
again from a later date ends the old row the day before, so a month split
between two amounts pays each for its own days, and a payslip already paid
keeps what it was paid with. Ending one sets its last day.

**How the money is worked out** (`component_lines`, beside `calculate_pay` so
it is pure and testable):
- **Fixed amount** - paid for the days of the month it was in force *and* the
  person was employed, so one given mid-month, or a joiner, is paid the part
  that applied: the same shape as a prorated basic.
- **Percentage of basic** - of the basic *actually earned* that month, not of
  the full rate, so a month worked half does not pay a whole month's house
  rent.
An allowance adds to gross; a deduction is taken off, still inside the
existing "a salary never goes negative" cap.

**Who may do what.** The catalogue is the company's, like salary settings:
owner/company admin. Giving one to an employee, or ending it, follows that
employee's branch - whoever may prepare salary there, which is who may already
add a bonus line to their payslip. A component no longer offered stops
counting on the next generation and cannot be given to anybody new; nothing is
deleted, because paid payslips refer to it.

Screens: Salary → Allowances (list, add, edit, stop offering) and an
"Allowances and deductions" card on Edit employee (what they have, give one,
end one). The payslip and its PDF show the lines with no change - they render
whatever lines a payslip holds. **Sidebar:** the new page is reachable from
the Salary page's actions; adding it to the Salary menu is Ajay's
(navigation.py).

Migration 0008 adds the two tables. 19 tests in `payroll/tests_components.py`.
Writing them found that this fixture's employee is absent for much of August,
so his net is already capped at zero - the deduction test gives a large
allowance first, otherwise it would have proved nothing. Full suite 1429 OK.
## A branch filter on the Employees list (2026-09-23)

Nihal: the company could not look at one branch's people on their own. The
Employees list gains a Branch box beside Status, drawn only when the viewer
has more than one branch to choose from (a branch manager sees one, so there
is nothing to pick).

It sits in `employee_list_query`, so everything downstream follows without
its own code: the "Needs setup" counts are of the chosen branch, the setup
links and the download links carry it, and the Excel/PDF downloads hold that
branch's people, say "Scope: Chittagong" in the file, and are named
`employees-chittagong-…`. The branch scoping still applies underneath -
asking for a branch the viewer may not see shows nobody, not everybody - and
an unknown id is ignored rather than refused.

7 tests in `base_template/tests_setup_filter.py`. Checked in the running app
against D Company: Head Office 94, Branch 2 zero, counts and download link
following the choice. Full suite 1417 OK.
### Putting right a month already finalised — 2026-09-23

A finalised month never changes. What was paid stays paid, and an employee's
payslip does not move under them weeks later. So a mistake found afterwards is
paid **in the next month still open**, as a line that says which month it is
for: "August overtime was missed (correction for August 2026)".

`PayrollAdjustment` gained `source_payroll_period` (migration
`payroll/0009_correction_source.py`). It is empty on an ordinary bonus or
deduction; when it is set, the line's code is `CORRECTION` instead of
`BONUS`/`DEDUCTION`. `open_period_after()` finds the target: the next month
whose salary is not posted, creating the period row if nobody has generated
that month yet, and skipping on if that one is finalised too. If the target
month is already a draft, the payslip is regenerated at once so the money
shows immediately.

On a finalised payslip the page offers **Put this month right**; on a draft it
does not, because a draft is corrected by an ordinary bonus or deduction line.
The finalised payslip also lists the corrections raised from it and which
month each is paid in. Who may: whoever may prepare that branch's salary —
a branch manager for their own branch, not another's. Employees never see the
form.

14 tests in `payroll/tests_corrections.py`.

### Undoing a waived penalty — 2026-09-23

A waiver given by mistake had no way back. **Undo waiver** beside the waived
line puts the penalty back to proposed and regenerates the month, so it is
charged again like any other penalty.

Only while the month is still a draft. Once it is waiting for approval or
finalised, undoing would change a figure somebody has approved, so it refuses
and points at the correction above instead. Audited as
`penalty.waiver_undone` with the status either side.

One thing worth knowing for anything built on this later: regenerating
**rebuilds the proposed penalty rows**, so the row that comes back is a new
one with a new id, not the row that was waived. Code holding an id across a
regeneration will not find it.

8 tests in `payroll/tests_unwaive.py`.

**Server:** `migrate` after pulling. Full suite 1432 OK.

### The payroll manager on the salary pages; HR sees no pay — 2026-09-23

Ajay's decision (2026-09-23): the **payroll manager** views salary, prepares it
and submits it for approval, across every branch. Not approve: there is exactly
one owner-or-admin per company, and approving stays theirs. **HR has no salary
access at all**: HR already sees attendance and leave company-wide, and pay
stays with the people who administer pay.

**No new permission codes.** `access_control/branch_access.py` gains
`PAYROLL_MANAGER_COMPANY_WIDE = {"salary.view", "salary.prepare"}`, held in
every branch the same way HR holds `HR_COMPANY_WIDE`. HR's set is unchanged and
holds no salary code.

What that opens, and what it does not:

| | Payroll manager | HR |
|---|---|---|
| Salary by month, every branch; Generate the whole month | yes | no (was: saw the month page, every figure) |
| Payslips, bonus/deduction lines, corrections, email, PDF | yes | no |
| Submit for approval; take back their own submission | yes | no |
| Approve, send back someone else's, Undo finalise | no | no |
| Waive or un-waive a penalty, salary settings, allowance catalogue | no | no |

Found while doing it: `_salary_scope` let **every** company login into Salary
by month, so HR (and the auditor, and the payroll manager) saw every
employee's gross and net there while being refused the payslips themselves.
Salary by month now follows the salary codes (`salary_month_branches`). The
**auditor** keeps exactly what it had (the month page, not payslips) under A12
rule 4, "other company roles keep today's behaviour", pending Ajay.

Also changed so the payroll manager is not offered what it cannot do:
- Generating the whole month, and `calculate_attendance` (used only by that),
  allow whoever prepares salary in every branch, not just owner/admin.
- The payslip's Waive button follows the owner/admin role, not "sees every branch".
- "Generate … for your branches" follows `company_wide`, not the owner/admin flag.
- **Sidebar** (`base_template/navigation.py`, Ajay's): "Salary by month" gets a
  `salary=True` flag, mirroring `record=True`, so HR no longer sees a link that
  refuses. Nothing else in the menus changes; HR keeps Record leave and Overtime.

19 tests in `payroll/tests_payroll_manager.py`; Ajay's `test_the_owner_and_hr_are_unchanged` now pins the new HR rule (renamed `test_the_owner_is_unchanged_and_hr_sees_no_salary`). No migration. Full suite 1497 OK.

### The auditor sees no salary — 2026-09-23

Ajay's decision: `MONTH_READERS` is gone and the auditor gets nothing on
salary. It saw Salary by month (every total) but no payslip: the aggregate
leaked while the detail was withheld, which is backwards for auditing. Salary
by month now follows `salary.view` / `salary.prepare` and nothing else, so no
role sees pay just by being a company login. An auditor is designed when one
is actually needed.

Not changed, and still open: `attendance/access.py` gives the auditor (with
owner, admin, HR and payroll manager) attendance in every branch, pinned by
`attendance/tests_branch_attendance.py`. That is the same "company logins see
it" shape, left for Ajay to decide.

`payroll/tests_payroll_manager.py::AuditorHasNoSalaryTests`. No migration. Full suite 1497 OK.

### Employee import: real files, and a refusal nobody can misread — 2026-09-24

Ajay's upload was refused on the live server with no error. His file is not
in hand yet; these are the causes found in the reader itself, each fixed and
tested, so most real files now import without anyone editing them:

- **A title above the headings.** The first filled row had to be the headings.
  `_find_headings` now looks down the first `HEADING_SEARCH_ROWS` (20) filled
  rows for a row naming both columns, so "D Company Limited / Employee list,
  September 2026 / (blank)" above the headings is stepped over. `line` is now
  the row number the spreadsheet shows, not a count from the headings.
- **The list on another sheet.** Only the first sheet was read. Every sheet is
  now looked at in turn (a cover sheet before the list is common).
- **An .xlsx that misreports its size.** openpyxl's read-only mode trusts the
  `<dimension>` a file declares; some "export to Excel" programs write `A1:A1`
  there, and the reader then saw one cell - "Employee ID" - and reported Name
  missing. `reset_dimensions()` on each sheet; the test builds such a file and
  was checked to fail without it. A file saved by Excel itself never shows
  this, which fits "works on my PC".
- **More spellings.** Emp. ID, Employee Number, Emp Code, Staff ID/No/Code,
  ID Number, Employee's Name, Name of Employee, Staff Name, and Bangla
  (কর্মচারী আইডি, আইডি, নাম, কর্মচারীর নাম). Headings are compared by
  letters and digits in any script; before, a Bangla heading reduced to
  nothing. "User ID" is accepted as a vague heading, below Employee ID.

**The refusal.** A refused file is a red box at the top of the Upload card,
headed "<file name> was not imported.", said once (no longer small print under
the field). When the headings are not found it says what it wanted (with the
accepted alternatives), where it looked (the first 20 rows of each sheet, by
name), the closest row with every heading on it and which column is missing,
and what to change - ending "Sending this to someone? Copy this whole box."

Checked in the running app (temporary server on :8001, temporary session
deleted after): a titled CSV with "Emp. ID / Employee's Name" previews two
people (not confirmed, nothing written); a "Card No / Staff Name" file shows
the box. 8 tests in `organization/tests_employee_import.py::RealFilesTests`.
No migration, no new dependency. Full suite 1505 OK.

### Employee import: people already in the software are skipped, not refused — 2026-09-24

Nihal re-uploaded a list already imported with three new people added
(File_02.xls: 90 rows). The 87 already in the software were each an error
("already belongs to an employee"), and the import is all or nothing, so the
three new people could never be imported - the page even said they were
"waiting", with no way to import them.

Someone whose Employee ID belongs to a current employee is now **skipped and
left unchanged** - not an error. `check` sets `row["existing"]` to the name the
software has; `already_here(rows)` lists them; `summarise`'s `good` counts only
the new people (the `{total, bad, good}` shape is unchanged). Nothing about an
existing employee is ever changed from a file - this is not an update mode.

- The preview says "3 new people can be imported into Head Office. 87 already
  in the software are skipped and left unchanged." and lists the skipped ones
  in a collapsed table: row, Employee ID, name in the file, name in the
  software. A different name is pointed out ("check this is the right Employee
  ID") but does not refuse.
- Real mistakes (not a number, missing name, the same new ID twice) still stop
  the whole file, as before.
- Everyone already here: "nobody new to import", no Import button; `commit`
  refuses it too.
- Confirm keeps to what the preview showed: a person shown as new who has been
  taken by then refuses the lot (unchanged); one shown as skipped stays
  skipped even if the ID was freed in between.
- The success message adds "87 already in the software were skipped and left
  unchanged."; the audit line gains `skipped_codes`.

The old `test_an_emp_id_already_in_the_company_is_refused` pinned the refusal;
it is removed with a comment pointing at the replacement,
`organization/tests_employee_import.py::ExistingPeopleTests` (9 tests).
Checked against the real File_02.xls and D Company's data (read-only `check`):
90 read, 3 new (Nihal, Ajay, Sajal), 87 skipped, 0 errors. Checked the page in
the running app (temporary server on :8001, session deleted after, Import not
pressed). No migration. Full suite 1513 OK.

### Sorting, Late entries, and names updated from an import — 2026-09-24

Four requests from Nihal (Ajay on leave, pushing to main):

**1. Employees list: sort by name and by Employee ID.** The headers already
sorted, but Employee ID sorted as *text* - 100 before 99. `code_sort_key` in
`base_template/tables.py` pads an all-digit ID with zeros to the column's 64
characters, so it sorts as the number; an ID with letters sorts after the
numbers. A **"Sort by" box** in the filter row (Name A–Z / Z–A, Employee ID
lowest / highest first) does exactly what a header click does and follows the
headers ("another column" after, say, Branch). It has no form name, so Apply
is untouched. Generic in `tables.js`: `<select data-table-sort="TABLE">`.

**2. Daily list: the same.** Its Employee cell already shows the ID, so rather
than reshape the page and its downloads, a hidden column (`<th data-hidden>`,
DataTables `visible: false`) carries the ID to sort by: `DAILY_ORDER[10]`,
each person's days then in date order. Downloads sort the same way and say
"Sorted by: Employee ID ...".
Found in the browser, not by tests: `createdRow` copied cell attributes onto
`row.cells[index]`, which holds only *drawn* cells - a hidden column made it
throw and the table showed "No results" over 16 real rows. It now uses the
`cells` argument DataTables passes (every column, hidden too).

**3. Late entries** (Attendance → Late entries, `attendance:attendance_late`,
`/attendance/late/`): the Daily list with one more condition,
`late_minutes > 0` - already net of the shift's grace minutes, so exactly the
days whose Late column is not 0. Same template, filters, search, sort, branch
limits (`attendance.view` in `BRANCH_PAGES`), downloads titled "Late entries"
and named `late-entries-...`, plus a "Most minutes late first" sort. Sidebar:
under Attendance, after Daily list.

**4. Import: a different name for an existing Employee ID updates it.**
Ajay had said no update mode; Nihal asked for this one thing with Ajay's
work delegated to him. Only the name, nothing else. The preview lists every
change under "Names to update", old name and new, before anything is written;
the button says "Import 3 employees and update 1 name" (or "Update 1 name").
The whole name is replaced the way an import writes one (no middle name left
behind). Any difference counts, capitals included; extra spaces alone do not.
Audited in `employees.imported` as `renamed: [{employee_id, code, from, to}]`.
A blank name leaves the person as they are; the same ID twice in a file is a
mistake. Confirm keeps to the preview: a rename whose ID nobody holds any
more refuses the lot.

Fixed on the way (from the skip-existing change earlier today): a branch
manager's preview showed the name of an existing employee in *another* branch.
Now an ID held by someone outside the importer's branches is an error ("already
belongs to someone outside your branches"), with no name shown and no rename.

Tests: `attendance/tests_late_and_sort.py` (17), `organization/tests_employee_import.py::RenameFromFileTests` (10);
two tests that pinned "an existing name is never changed" were replaced.
Checked in the running app (temporary server on :8001, session deleted):
Employees sorted by ID both ways matched the database's lowest and highest;
the box and headers stay in step; Late entries for August showed 16 days, the
Daily list 124; renames not exercised on real data. No migration. Full suite 1539 OK.

### Email settings per company, and a compose page for payslips — 2026-09-24

Nihal found "Email to employee" did nothing: with no mail server in .env the
button was a greyed `<span>` whose reason lived only in a hover tooltip. He
asked for it to work like Gmail - a compose page with the payslip attached -
and for each company to set its own sending account ("like an SMS provider
gives an email, sender id, API...").

**Organisation → Email settings** (`organization:mail_settings`, owner/admin
only, sidebar under Organisation): `CompanyMailSettings` (migration
`organization/0007_company_mail_settings.py`), one per company - SMTP server,
port, security (STARTTLS / SSL / none), username, password or API key, sender
email and name, on/off - plus **Send test email**, whose result is kept and
shown. Every common provider gives SMTP details; for API-key providers
(SendGrid, Mailgun, Brevo, SES) the key is the password; the page lists the
usual servers. Service: `organization/mail_settings.py`.
- The password is encrypted (Fernet, key derived from `SECRET_KEY` - nothing
  new in .env; not the biometric key) and never shown again; an empty field
  keeps it. A changed SECRET_KEY makes it unreadable, and the page says to
  enter it again. Audited as `mail_settings.saved` / `mail_settings.tested`,
  never with the password.
- The server is the company's choice, so it is reached only on 25/465/587/2525
  and never at a private or local address (resolved and checked each time) -
  a company cannot use it to probe this server's network.
- None saved, or switched off: the server's .env account as before
  (`MAIL_CONFIGURED`). Neither: nothing is sent, and the pages say so.
- Django 6.1 deprecates `get_connection()` and bare backend construction; the
  SMTP backend is built with an `alias` so it takes exactly these values.

**Email to employee** now opens `payroll:payslip_email` (GET: compose; POST:
send): **From** (the sender's name, editable; the address is the account's -
a server can only send as an account it can log in to), **To** (the address on
file, or any typed), **Subject** and **Message** already written and editable,
the **PDF attached** (same file as Download PDF). Mail-server refusals are
said in plain words on the compose page, which keeps what was typed. A POST
without the compose fields still sends the old way (own address, standard
wording) - the existing tests pass unchanged. Only a finalised payslip goes
out. When it cannot, the payslip page now says why in words beside the
button (with "Set up email" for the owner/admin), and the button is shown
disabled.

Tests: `organization/tests_mail_settings.py` (15), `payroll/tests_payslip_compose.py` (12);
`payroll/tests_payslip_pdf.py` unchanged and passing. Checked in the running
app (temporary server on :8001, session deleted, nothing saved or sent).
**Server:** `migrate` after pulling. Full suite 1566 OK.

### Reports — 2026-09-26

Nihal asked for a **Reports** menu with thirteen reports. New app `reports`
(`/reports/`), in the sidebar between Salary and Organisation, with small
group headings (`item(..., group=...)`, `.sidebar__subhead`) - the first menu
to need them:

| Menu | Report | Period | Reads |
|---|---|---|---|
| All reports | the list, by group | | |
| Attendance Report | Daily / Weekly / Monthly / Customize | a day / a week from Saturday / a month / any dates (92 days) | attendance days |
| | Leave Report | any dates (a year) | leave requests, by type and status |
| Absent Report | Daily / Monthly | | absent days |
| Late Report | Daily / Monthly | | late days (net of grace, as the Daily list) |
| | Working Hour Report | any dates | worked against shift hours |
| | Less than Full Working Hour Report | any dates | worked < shift hours, leave days left out |
| | Overtime Report | any dates | the Overtime page's own days and states |
| | Entry Logs Report | any dates (31 days) | every scan, counted or not, and why |

- **One page and one set of filters for all** (`reports/catalogue.py` lists
  them; the menu, the index, the URLs and `BRANCH_PAGES` are read from it):
  the period, branch, department, employee, plus a report's own (Customize:
  totals or every day, one status; Leave: status and type). Earlier / Later
  step a day, week or month. 100 rows a page on screen; **Excel and PDF** hold
  every row (`common.exports`, audited as `export.downloaded`,
  `page="report:<slug>"`). `table_pdf` gained `compact=True` for the
  forty-column month grid; everything else prints as before.
- **Nothing new is counted**: every figure comes from what the system already
  records, so a report agrees with its page - checked on D Company's August:
  124 days (Daily list 124), 16 late of 15 minutes (Late entries 16 × 15),
  2 leave days (the grid's two LV). The Overtime report calls
  `payroll.overtime` itself (`CANDIDATES`, `claim_for`, `state_of`,
  `payable_overtime`), so day-off work, open sessions, "approved
  automatically" and paid minutes are the Overtime page's.
- **Access is the source page's**, no new permissions (`reports/access.py`):
  attendance reports as the Daily list, Leave as the Leave list, Overtime as
  the Overtime page (owner/admin/HR, or overtime access in a branch). A
  branch login sees its branches; a filter outside the viewer's reach is
  dropped, not trusted. The menu and the index show only what the viewer may
  open (`company_menus(report_kinds=...)`).
- Weekly grids start on **Saturday** (no company setting exists; Friday is
  the usual weekly off). Grid codes: P, LT (late), HD, A, LV, H, W, IN.

Tests: `reports/tests.py` (27). Checked in the running app (temporary server
on :8001, session deleted): every report 200 in 72–130 ms on D Company, the
menu's headings, the grid scrolling sideways on a phone. No migration. Full suite 1593 OK.

### Report tables are the project's DataTables — 2026-09-26

Nihal: the report tables had no entries-per-page, search or DataTables
paging. They now use the same server-side table as every list:
`base_template.tables.paginate_rows` is `paginate` for rows worked out in
Python - entries per page, search across every row (the cells' text), any
column sorted, numbered pages, page jump, the no-script fallback - and
`table_rows` is `table_queryset`'s twin, so a download holds what the table
showed ("Table search", "Sorted by" in its header; `export_links.js`).
`paginate`'s paging part moved into a shared `_serve`, unchanged.
Sorting is by value, not text: `Sortable` cells carry a key - a date sorts
as a date ("Tue 11 Aug" after "Mon 10 Aug"), hours as minutes (10:00 after
9:59), leave days as numbers; digit-only IDs sort as numbers (9, 20, 100).
6 tests in `reports/tests.py::DataTableTests`. Checked in the running app:
entry logs for August, 228 scans, "Show 50", searching "Dia" gives 56 of 228,
sorting by time. Full suite 1599 OK.

### Leave Report hidden from the sidebar — 2026-09-26

Nihal: comment the Leave Report out of the sidebar - nothing removed. The
Reports menu is now listed line by line in `base_template/navigation.py`
(`report_item(slug)`), with `# report_item("leave"),` commented and a note
above it. The page (`/reports/leave/`), the catalogue, the Reports page and
`BRANCH_PAGES` keep it. To show it again, remove the `# `.

### Reports menu as dropdowns; no "All reports" page — 2026-09-26

Nihal: the headings inside the Reports menu were not right - use dropdowns;
and the All reports page is not needed. The sidebar now nests: Reports ▸
Attendance Report ▸ Daily / Weekly / Monthly / Customize, Absent Report ▸
Daily / Monthly, Late Report ▸ Daily / Monthly, then the other reports as
links. `company_menus` gives each menu a `tree` beside its flat `links`
(everything else still reads `links`); both sidebars render the tree as
`<details class="sidebar__subgroup">`, open when it holds the current page,
and `navigation.js` opens every dropdown around the current link. The
`.sidebar__subhead` headings are gone. `reports:index`, its view, template,
`BRANCH_PAGES` entry and styles are removed; a report's breadcrumb reads
Dashboard / Reports / title. The Leave Report's line stays commented out.
Checked at desktop width in the running app. Full suite 1599 OK.

### Leave Report back in the sidebar — 2026-09-26

Nihal: show it again. `report_item("leave"),` is uncommented in
`base_template/navigation.py` (and the "hidden for now" note removed); it sits
after the Attendance Report dropdown. Nothing else changed.

### The auditor opens nothing; review notes — 2026-09-26

**Auditor.** Ajay: strip its attendance, as salary was. Checked first: it did
not do "one thing" - opening every sidebar page as an auditor, it reached the
Daily list, Calendar, Late entries, Leave list, Leave types, Shifts overview,
Holidays, Branches, Departments, Designations and every report but Overtime,
all through "any company login may". Rather than strip page by page, it
joins `SELF_SERVICE_ROLES` (`common/middleware.py`): like an employee it opens
only its own pages and whatever it is given a permission for - none today,
and a company page added later is closed to it by default. Probe after: no
company page opens; My account shows "Auditor". Three tests that pinned the
old access now pin this (each with the reason).

**Import:** the NAME ONLY boundary is in `import_services`' docstring and on
`_rename`. **Deployment:** DEPLOYMENT.md says rotating `SECRET_KEY` makes every
saved company mail password unreadable (and signs everyone out). **Mail host
check:** `_check_host` runs on every connection (each test and send, in
`_smtp`), not at save; the one gap left is the moment between that lookup
and smtplib's own. Closing it means connecting to the checked address, which
breaks STARTTLS certificate checking against the host name - not done.

### Employee profile — 2026-09-26 (Ajay's features 1, 4 and 5, first part)

The employee page (N6) grew into the profile, as Ajay asked, rather than a
new page. `organization/employee_profile.py` (services and forms), the views
in `employee_detail_views.py`, `employee_detail.html` rebuilt around the
existing sections (kept word for word), `organization/js/employee_profile.js`.

- **Header**: photo (initials when none), name, ID and placement, status and
  "Left out of reports" badges, contact; actions - Edit, Personal info
  (modal), Record leave (opens with them chosen: `?employee=`), Calendar,
  Remove from reports / Show in reports (the project's confirm modal), End
  employment (its page, `end_employment` as before).
- **Tabs**: Overview · Personal · Attendance · Leave · Employment · Devices &
  shift · Activity; the address keeps the tab (#attendance); without script
  every section shows.
- **Photo** (`Employee.photo` was never used): PNG/JPG/WEBP up to 3 MB, checked
  with Pillow (a renamed file or an SVG is refused), stored under a random
  name, the old file deleted, served only by `organization:employee_photo` to
  whoever may view the employee (`private` cache) - never a public media URL.
- **Personal information**: the Employee fields no screen ever edited - date of
  birth, gender, blood group, marital status, national ID, passport, personal
  email, address, emergency contact, confirmation date, preferred name. In a
  modal; a refused form reopens it with the reasons. Audited with only what
  changed (`employee.personal_updated`).
- **Summaries (feature 5)**: the Attendance tab calls the Monthly attendance,
  absent and late report builders for this one person - a day strip, the
  totals, absent dates, late dates and minutes - so the profile and the
  reports agree. The Leave tab is the Leave report for them for the year.
- **Remove from reports (feature 4, Nihal: "hide from reports only")**:
  `Employee.hide_from_reports` (migration `employees/0004`); every report and
  download, and the reports' employee picker, leave them out; their days,
  salary and the Daily list are unchanged, and their own profile still shows
  them (`Context.include_hidden`). Audited.
- Who may: `employees.edit` in their branch for changes (as Edit employee);
  `employees.view` to see the page and photo. `BRANCH_PAGES` has the new URLs.
- Found on the way: the import's name update did not rename people on the
  terminals, as Edit employee does. It now calls `resend_identity`.

19 tests in `organization/tests_employee_profile.py`. Checked in the running
app at desktop width: header, tabs, Attendance tab on D Company's August (26
present, 4 late, 1 absent), the personal modal. **Server: `migrate`.** Full suite 1618 OK.

### Manual attendance: named cases, entered for someone, approved stays reviewed — 2026-09-26 (Ajay's feature 2)

Built on N11's `MissedScanRequest` + `AttendanceCorrection`, as Ajay said.

- **The case is named** (`MissedScanRequest.kind`, migration
  `attendance/0006_missed_scan_kinds.py`): missing check-in, missing
  check-out, missing both (a second time, `scan_out_at`, and `correction_out`),
  or a whole missing day (the day's `scheduled_start_at`/`scheduled_end_at`,
  worked out when it is entered, so the approver sees exact times; a day with
  no shift is refused). Earlier requests are the "A missed scan" case, and a
  post without a case still is one. The employee's own form names the case too.
- **Entered for someone** (`scan_requests.enter_for`): anyone who may see that
  day's attendance - HR, the branch manager, the department head. From the
  profile ("Add missing attendance", a modal), or, for HR (which holds no
  "view employees", so has no profile), from Missed scans → "Enter missing
  attendance" (pick the person). Not for oneself (that is Report a missed
  scan). Both scans are tried together when entered (`check_scans_fit`, rolled
  back), so a bad time is refused then, not at approval.
- **Maker and checker**: whoever entered it does not approve it - unless they
  are the owner or company admin, who has nobody above (as salary approval).
  The approver sees the case, both times and "Entered by".
- **Approved stays out of Days to review (the real gap)**: approving rebuilds
  the day; if it still asks for a look for a reason a person can accept (left
  early, long outside, the rule's check-out), approving now also records
  `accept_review`. Acceptances are kept through every rebuild, so salary
  generation (`calculate_attendance`, the whole month) does not bring it back.
  Tested both ways: approved → stays reviewed after the month is recalculated;
  the same scans added by hand → still asks. An open overtime session is not
  accepted here: it is decided on the Overtime page, as before.

17 tests in `attendance/tests_manual_attendance.py` (+2 for the HR entry
point); N11's 21 unchanged. Checked in the running app: the case selector
shows one time, two, or none. **Server: `migrate`.** Full suite 1637 OK.

### Leave: cancel some days, change an approved leave — 2026-09-27 (handover phase 1)

Ajay's feature 3, first part (`docs/HANDOVER_PLAN_2026-09-26.md`).

- **Cancel some days** (`services.cancel_days`): someone came back early - the
  chosen days stop counting (their `LeaveDay` rows cancelled, kept on record),
  the rest stay, the leave is "Partially cancelled"; every day chosen is the
  whole leave. A reason is needed; finalised months refused; audited
  `leave.days_cancelled`. Freed days return to the yearly allowance.
- **Change a leave** (`services.amend_leave`, Leave list → Change): type,
  dates, full or half day, pay. On the same leave: its days and part are
  cancelled and the new ones written through the same code as Record leave
  (`_write_leave`, the segment builder shared), so clashes, the allowance and
  finalised months are checked as when recording; refused means nothing
  changed (one transaction). Audited `leave.amended` with the days before.
- **Attendance at once**: recording, cancelling, cancelling days and changing
  leave work the affected days out again immediately (`_refresh_attendance`) -
  the loose end noted in A10a ("do not recalculate attendance immediately").
- **The Leave list and the Leave report** show a changed leave's current dates,
  type and pay (a leave cancelled whole still shows what it was), and count
  only the days that still count; the report's "Approved" includes partly
  cancelled leave.
- The cancel page offers "The whole leave / Some days" with a box per day.
  `leaves/includes/field.html` now draws radio and checkbox lists as the
  project's `.check` rows (they overlapped before) - every form using it.

19 tests in `leaves/tests_cancel_amend.py`. Checked in the running app: the
cancel page. No migration. Full suite 1656 OK.

### Leave documents — 2026-09-27 (handover phase 2)

Ajay's leave depth: attachments yes; a new table means stop and ask. So
**one document per leave**, kept on the leave (`LeaveRequest.attachment` +
`attachment_name`, migration `leaves/0003_leave_attachment.py`) - no table.

- Added when leave is **recorded** (Record leave), **requested** (Request
  leave) or **changed** (Change - replaces it, the old file removed). A
  leave type can require one: "Needs a document" on the Leave type form
  (`requires_attachment_by_default` existed in the database but no screen set
  it); without one, recording or requesting that type is refused, and a
  changed leave keeps the one it has.
- PDF, JPG, PNG or WEBP up to 5 MB, checked to be what it says (`%PDF-`, or
  Pillow), stored under a random name (`leaves/documents.py`).
- Opened only through `me:leave_document` (every login reaches "me" pages;
  the view checks): the employee, whoever may see that leave on the Leave list,
  and whoever may decide it; served `private`. Links on the Leave list, My
  leave, and the approval page. Audited with the file name.
- Views pass the document separately: the services' strict field check
  (`_writable`) stays as it was.

15 tests in `leaves/tests_documents.py`; the leave suite's 66 pass unchanged.
Not browser-checked (Nihal asked for speed; the tests post the real forms).
**Server: `migrate`.** Full suite 1671 OK.

### Leave types saved again; every leave form submitted in tests — 2026-09-27

Nihal: adding a leave type said "Unsupported field:
requires_attachment_by_default". The "Needs a document" box (leave documents,
fba9130) was put on the Leave type form, but `LEAVE_TYPE_FIELDS` - the list
the leave-type services accept, a deliberate strict check - was not given it,
so every add and edit was refused. Its test only opened the page. Fixed.

To find anything else like it, `leaves/tests_every_form.py` submits every
leave form through its page as the person who uses it: leave type add, edit
(the box on and off), off/on, the defaults; Record leave (full, half, with a
document, by a branch manager); Change; Cancel some days and whole; Request,
Approve, Reject, Withdraw; a type that needs a document refused without one;
and every leave page opening for owner, HR, branch manager and employee.
Checked against the bug: with it put back, 3 of these fail. Nothing else was
found broken.

Also: a single checkbox drawn by `leaves/includes/field.html` sits beside its
words (the app's `.check` row) instead of under a label; the Leave types list
marks a type "Needs a document"; the box has a help text.

14 tests. Leave suite 95 OK. Full suite 1685 OK.

### Phase A (Ajay's second message): HR and employees, pay kept out — 2026-09-27

Ajay: HR gets `employees.view` and `employees.edit` company-wide, and in the
same change every pay figure follows `salary.view` in that person's branch.
HR gets salary only per branch, from the Access page.

- `HR_COMPANY_WIDE` gains `employees.view`, `employees.edit`. HR's Access page
  note says so ("Salary only where given here").
- **A leak this found:** the Employees list showed pay to anyone who sees every
  branch (it took "company-wide" to mean "sees pay"). Pay on the list, its
  sort and its download now follow `salary.view` alone.
- Edit employee: the Allowances card (amounts) shows only with `salary.view`;
  changing pay needs `salary.prepare` **and** `salary.view` (the form shows
  the current pay). The profile already followed `salary.view`.
- Create employee without salary access: the pay fields are left out and the
  person is added without pay ("Needs salary"), for whoever prepares that
  branch's salary to set. With salary access in some branches only, pay is
  optional and checked against the chosen branch; pay sent where it may not
  be set is refused. `create_employee(base_rate=None)` adds no salary row.
- Sidebar: HR gets All employees and Create employee (`people=` on the entry).
- HR may end employment (it edits employees), except for a login holder with
  more than employee access - unchanged rule for everyone who is not the
  owner or admin.
- **As Ajay expected:** a salary grant attaches to an Employee record, so an
  HR login with no employee record of its own cannot be given salary.

14 tests in `organization/tests_hr_access.py`; 6 older tests that encoded
"HR is kept out of employees" updated to the new rule.

### Phase B: every Edit employee option on the profile, in modals — 2026-09-27

Ajay: every edit opens in a modal; every option Edit employee has must be on
the profile; keep the Edit employee page as it is until he has seen the
profile complete.

- `organization/employee_edit_views.edit_sections` is the Edit employee page's
  work (every card's form, and saving the posted one), taken out of the view
  unchanged. The Edit page calls it and draws its cards as before; the profile
  calls it for its modals and posts to `employee_profile_edit`. Same forms,
  same checks, same services. Saved: back to the profile's tab. Refused: the
  profile with that modal open, its reasons and what was typed.
- On the profile, as modals: Edit details, Change placement (with the
  dependent branch/department/designation lists), Salary, Give an allowance or
  deduction, End one (per row), Their own shift and End it, Give a login,
  Change password, Change access, Disable/Enable (the app's confirm modal).
  Personal info and photo were modals already.
- **New: Line manager.** The placement's `manager` was set only when someone
  was created and never editable. Now a modal on General information
  (`employee_line_manager`): someone working in a branch the editor sees, not
  themselves; audited. It does not change who approves leave.
- Tabs regrouped toward Ajay's list: Profile information (General
  information, Personal & contact info, Address, Login & password, Salary
  with allowances, Employment history, Salary history, Recent changes),
  Attendance report, Leave, Devices, Roster (today's shift, own shifts).
- General information shows Ajay's fields as the system holds them: device
  person ID and RFID card from current device enrolments, shift today and
  where it comes from, line manager, HR manager (the company's HR logins).
- Fields share names across forms, so each modal's form has its own ids.
- Select2 and the app's own select now open inside a modal (both attached
  their list to the page, below the modal's layer).
- The "Edit employee page" link stays on the profile.

19 tests in `organization/tests_profile_edits.py` (every modal submitted,
refused ones reopen, view-only and HR without pay). Browser-checked on a
temporary :8001: both kinds of dropdown open inside modals; a refused edit
reopens its modal with the reason.

### Phase C: the profile's sections and tabs — 2026-09-27

Ajay's checklist: Approver Information, Education History, Employee
Documents; tabs Enrol Employee, Device Permissions, Roster, Pending Approvals.
Notification Settings left out: the app sends no notifications.

- **Approver information** (`employee_records.approvers`), read from the rules
  that decide, not stored: line manager, department head, branch manager(s),
  who decides their leave (branch manager, department head, anyone given
  "Approve leave" there - or the company, for a branch manager's own leave
  or a branch without one, as `leaves.workflow.reviewable` does), who fixes
  their attendance, the company administrator.
- **Education history** - new table `employees_education` (qualification,
  institution, subject, result, year, note). Add / Edit / Remove in modals,
  audited.
- **Employee documents** - new table `employees_document` (what it is, name,
  file, note). PDF or picture up to 5 MB, checked; stored under a random
  name; opened only through the profile by whoever may see the employee;
  removing it deletes the file. Audited.
- **Enrol employee** tab: their branch's devices, Enrol on each (the Employees
  list's own Map, `devices:employee_map`, coming back to the tab); says so
  when the Employee ID cannot go on a device; the device history.
- **Device permissions** tab: per current enrolment - scans count, assigned
  device, RFID card, role on the terminal. Changed in a modal by whoever
  manages devices only (as Devices → Enrollments → Edit), audited with every
  touched field in `before_data` (historical punches are judged by it); a new
  card or role is sent to their terminals. Dates and user number stay on the
  Enrollments page.
- **Roster** tab: the next 14 days - shift (own or not), weekly off, holiday,
  leave.
- **Pending approvals** tab (count on the tab): their leave requests waiting,
  missed scans waiting, days to review and overtime nobody scanned out of
  (last 62 days), each linked to where it is decided - only the kinds the
  viewer may see.

**Server: `migrate`** (employees 0005). 17 tests in
`organization/tests_profile_sections.py`.

### Phase D: the profile's twelve actions — 2026-09-27

An **Actions** menu on the profile header (a bottom sheet on a phone); each
action opens a modal. Mapping (`organization/employee_actions.py`):

| Ajay's action | What it does here |
|---|---|
| Apply for Leave | Record leave for this person, in a modal (same form and service as Record leave) |
| Apply for Late Approval | **New:** approve a late arrival on one of their late days (last 62 days, not in a finalised month). A new correction kind `excuse_late`: the day keeps its scans and counts 0 late minutes - no late penalty, no Late entry. Whoever may fix that day's attendance; withdrawn like any correction |
| Manual Entry | Add missing attendance (unchanged) |
| Set as Admin | Explains: a company has exactly one administrator; not given from a profile |
| Set as HR Manager | **New:** HR is now a login role (owner/admin only), set or taken back |
| Set as Line Manager | Choose the people who report to them (their line manager); gives no access |
| Disallow Overtime | **New:** `Employee.no_overtime_from` - from that day no overtime approved or paid, the Overtime page does not ask, approving is refused; days before keep theirs; Allow again undoes it. Whoever decides overtime in their branch |
| Exclude From Attendance Report | Remove from reports (unchanged) |
| Make Employee Status Inactive | Suspended (and back to Active). Marks them only: attendance and salary as before; no leave requests or missed-scan reports while suspended |
| Resign / Delete Employee | End employment in a modal (Delete = terminated, history kept) |
| Sync Employee | Send them to their branch's devices again (needs a device-usable ID) |

The Leave tab's button opens the leave modal too. **Server: `migrate`**
(attendance 0007, employees 0006). 23 tests in
`organization/tests_profile_actions.py`. Browser-checked on a temporary :8001:
the menu, the leave modal and its date-range picker.

### Phase E: leave in full — 2026-09-27

Designed first (`docs/LEAVE_FULL_DESIGN.md`, committed before building), with
what it does and does not change said up front. Built as designed:

- **E1 day shapes** (`leaves/shape.py`): morning / afternoon half days, leave
  by the hour, part-paid leave (1-99 %). Record leave, Request leave, the
  approver's decision and Change leave all take them (fields show only when
  they apply). Attendance reads a part-day leave with the paid share; a
  morning half / hours at the start excuse lateness, an afternoon half / hours
  at the end leaving early. **Every existing leave day reads exactly as
  before** (tested: half days with no part, paid 1/0.5, unpaid 0.5/0).
  Hourly-paid salary pays leave minutes × the paid share. The database rule
  on pay was widened to allow part pay.
- **E2 policies with versions**: Leave → Leave policies (owner/admin). A
  policy has versions from dates, each with a rule per leave type: days per
  year, given yearly (prorated for later joiners) or monthly, carry forward
  up to N days, carried days expire after N months, half days / hours allowed,
  may go below zero. One policy can be the company default. A version that
  has started never changes; a new one starts today or later (the first may
  reach back).
- **E3 ledger and balances** (`leaves/policies.py`): accruals, carry-forward,
  expiry, adjustments by hand; taken = the live leave days, never copied.
  Recording, requesting and approving leave check the balance for dates a
  policy covers; the type's days per year still decide everything else.
  `manage.py post_leave_accruals` for a nightly run (pages post as they read).
- **E4 screens**: the profile's Leave tab shows the balance and how it adds
  up, "Leave policy" in General information with a modal, "Adjust balance"
  modal (owner, admin, HR); the employee's own leave page shows their
  balance; Leave → Leave balances lists everyone the viewer sees leave for.

**Server: `migrate`** (leaves 0004, 0005). Optional cron:
`manage.py post_leave_accruals` nightly. Tests: `leaves/tests_leave_shapes.py`
(17), `leaves/tests_policies.py` (22), `leaves/tests_policy_pages.py` (11).
Browser-checked on a temporary :8001 (read-only on the real data).

### Employees see only their own pages; My profile — 2026-09-27

Nihal: an Employee login saw a "Company" menu (Employees, Attendance, Leave,
Salary, Reports) - and could not edit their own details.

- **Why the Company menu showed:** Dia was head of Brand & Marketing, and a
  department head automatically managed their own department (Ajay's rule,
  2026-09-20). Nihal decided (2026-09-27): **being head of a department gives
  no access by itself.** An Employee login sees nothing of the company until
  an owner, admin or manager gives it access on the Access page.
  `access_control.branch_access.HEAD_ACCESS = False`; the head rule and its
  tests stay (run with it on), so it can be switched back. Approver
  information no longer lists the head as deciding leave. Access given on
  the Access page works as before (Sajal's "View salaries").
- **My profile** (`me:profile`, sidebar "My profile"): the employee's own
  record. They edit, in modals, their personal and contact details, address
  and emergency contact, photo, and education history. Name, Employee ID,
  work email, placement and dates are shown as "kept by the company". Every
  change is audited as theirs; nobody else's record can be reached from it.
  The photo is served privately (`me:photo`) and is the same photo HR sees.
- Fixed: Gender and Blood group showed as "None" in the personal details
  list (no label on those fields), on both profiles.

Tests: `organization/tests_my_profile.py` (10), head-by-default tests in
`access_control/tests_department_head.py`. Browser-checked as Dia on a
temporary :8001.

### Leave Fare Assistance (LFA) — 2026-09-28

Nihal: each company sets its own LFA rules in a form and switches it on;
employees claim it; it is approved and paid. As in many Bangladeshi
companies, no trip is needed unless the company says so.

- **Salary → LFA settings** (owner/admin): on/off, name, note for
  employees; amount: fixed, **months of basic salary** (1, 1.5...), **months
  of gross salary** (basic + the monthly allowances in force: fixed ones in
  full, percentage ones on basic - as the payslip gives them), with an
  optional maximum (Nihal, 2026-09-28: months, not a percentage - migration
  0011 turns a saved % into months; "decided by the approver" removed as the
  same as a fixed amount - 0012 turns it into a fixed amount of its maximum.
  For someone paid by the day or hour, or with no salary set, the approver
  still enters the amount when approving, up to the maximum); months of service needed;
  probation or not; once a calendar or service year, claims per year; leave
  needed or not (which types, at least how many days); proof needed or not;
  less in the first year or not; paid on the payslip or separately.
- **My LFA** (employee sidebar, only while LFA is on): whether they can claim
  it now and how much, or why not; Claim LFA (modal); their claims; withdraw
  while waiting.
- **Salary → LFA claims**: decided by the owner, admin, or whoever prepares
  salary in that branch - never their own. Approve with the amount and the
  salary month, or reject with a reason; enter a claim for someone without a
  login; cancel an approved claim not yet paid; mark paid (paid separately).
- **Payment**: on the payslip as its own **LFA** line in the chosen month (the
  first not finalised from it), through `PayrollAdjustment` (`code="LFA"`);
  **Paid** once that month is finalised. It cannot be removed as a bonus -
  cancelling the claim takes it off. Separately: marked paid with date and
  reference.
- A claim keeps the rules it was made under (`settings_snapshot`); proof is
  stored privately.

**Server: `migrate`** (payroll 0010). Tests: `payroll/tests_lfa.py` (20),
`payroll/tests_lfa_pages.py` (11).

### Profile actions shown directly; manual entry fixes — 2026-09-28

Nihal: the actions were hidden under an "Actions" dropdown; the clock in
Manual entry did not open; a manual entry did not change the attendance.

- The twelve actions are buttons across the bottom of the profile header,
  not a menu (hidden when a viewer has none).
- **The time picker now opens inside a modal** (`timepicker.js` attached its
  panel to the page, below the modal's layer - as the dropdowns did before).
  This fixes every time field in a modal (manual entry, leave by the hour).
- **Why the entry did not change the day:** it was saved and waiting for
  approval (Attendance → Missed scans), as manual entry was built. The owner
  or company admin - the only ones allowed to approve their own entry - now
  get **"Approve it now"** (ticked) and the day is worked out at once
  (`scan_requests.enter_and_approve`: entry and approval together or not at
  all). Everyone else's entry still waits for someone else. The request Ajay
  (445962) was entered with on 27 Sep is still waiting: approve it under
  Missed scans.
- Fixed: a two-line template comment showed as text on the profile.

### Employee profile redesigned — 2026-09-28

Nihal: make the profile more professional and modern. Layout and look only;
every action, modal, permission and form is as it was.

- **Hero** (the palette's ink card): photo, designation, name, department and
  branch; chips for Employee ID, status, left out of reports, overtime off,
  login role; email, phone, joined; Edit employee page and Calendar; a strip
  of this month so far - Present, Absent, Leave, Waiting (pending
  approvals), With us (time since joining).
- **Two columns**: the tabs (a pill bar) and sections on the left; on the
  right the **actions, grouped** - Leave & attendance, Roles & access,
  Employment - each with an icon, and **At a glance** (line manager, shift
  today, leave policy, login, device person ID). Below 1180px the right column
  moves above the tabs; on a phone everything stacks, no sideways scroll.
- Tokens only: the day strip's hard-coded colours now use the status
  soft/ink pairs.
- My profile (the employee's own page) uses the same hero.

### Root: Create company with its administrator; password eye — 2026-09-28

Nihal: on the root, creating a company then its administrator took two
forms; legal name was not needed; the password help printed HTML; no way to
see a password being typed.

- **Create company is one form**: Name, Email, Phone / mobile number,
  Address, Password, Confirm password, Status (Trial or Active).
  `platform_services.create_company_with_administrator` makes the company, its
  administrator's login (signs in with that email; named after the company
  until edited) and its status together - or nothing, if the email is taken,
  the password is weak or they do not match. "Add company administrator"
  stays for a company that has none.
- **No legal name** on the root's Create and Edit company (the field stays in
  the database; the company's own Company profile still has "Registered
  name").
- **Password help**: one plain line ("At least 8 characters, not only
  numbers, and not a common password."; on Edit administrator "Leave blank to
  keep the current password.") instead of Django's HTML list printed as text.
- **Eye icon on every password box** - sign-in, root, Edit employee logins,
  profile modals, Change password (`password_toggle.js`, loaded by the base
  page and the sign-in page). The box posts exactly as before.

Tests: `tenants/tests_platform_create.py` (9); the cold-start test uses the
one form.
- (Same day) Address beside Phone / mobile number on the root's company
  forms; the phone there must be an **11-digit Bangladesh mobile number**
  (013-019, e.g. 01712345678; +88 or 88 in front is fine), stored as
  8801712345678 - `common.forms.normalize_bd_mobile`. Blank is allowed.
  Other phone fields (company profile, employees) keep accepting landlines.

### Device users "why not linked"; one scan under 5 seconds; forms show what they hold; one calendar per time — 2026-09-29

Nihal's list of 2026-09-29 (items 2, 3 and 5 were questions, answered in chat;
item 2 - Ajay's punches "unresolved" - is diagnosed, not changed, until Nihal
says how).

- **Device users → why each user is not linked** (`mapping.why_not_linked`):
  under every "Not linked" badge, the reason and what links them - ready
  (press Link to existing employees), the employee with that Employee ID is
  already linked on this device under another number, works at another
  branch, no employee has that Employee ID, or the number is not digits. The
  reasons are the same checks `map_employee` makes, so the screen and the
  button agree. The yellow notice counts them with links, and the Mapping
  filter gains one "Not linked - <reason>" option per reason present.
- **Repeat presses under 5 seconds are one scan** (`ingestion.REPEAT_SCAN_SECONDS`):
  a scan by the same device user on the same device less than 5 s after the
  scan before is stored as evidence, `confirmed_duplicate` of that scan, and
  excluded - so 2, 3 or more presses in a row count once. 5 s or more apart
  is left to the company's review window as before. Punches shows "Repeat -
  ignored" (`PunchEvent.is_repeat_scan`). New punches only; punches already
  stored keep their status (attendance already dropped repeats inside the
  company's 30 s window when pairing).
- **Edit forms open on what they hold**: Leave policy on the policy given to
  them; Set shift on their own shift; Line manager on who is recorded even
  when that person is outside the viewer's list (keeping them is not
  refused); a gender, blood group or marital status saved in another
  spelling is matched, and one that is no choice is offered as it is, so
  saving never wipes it.
- **Manual entry / Report a missed scan: one calendar per time.** The
  "Attendance day" box shows only for "A whole missing day". For a check-in,
  check-out or both, the day is the scan's own date - or, after midnight on a
  night shift, the day before, whichever the scan counts on
  (`scan_requests.attendance_day`); a date left in the hidden box is ignored.
  What is wrong with a worked-out day is said at the scan's time.

Tests: `devices/tests_ingestion.py` (+4), `devices/tests_mapping.py`
(WhyNotLinkedTests, 3), `attendance/tests_manual_attendance.py`
(DayFromTheScanTests, 5), `organization/tests_profile_edits.py`
(FormsOpenOnWhatTheyHaveTests, 4).
- (Same day) **Replace old link** on Device users: a user whose employee is
  linked on the device under another number (the demo data's 14/15/13 for
  Ajay, Dia, Sajal) - the old link ends and the device's number is linked
  from its first scan there; the excluded punches since then are re-checked.
  Nihal pressed it; their punches count (`mapping.replace_old_links`).

### Inactive for a period: scans blocked, days Inactive, no salary — 2026-09-29

Nihal: "Make employee status inactive" takes a start and end date; after the
end they are active again by themselves; without an end, until the admin,
HR or branch manager makes them active; their punches show blocked and count
for nothing - no hours, no attendance, no salary for those days.

- **`EmployeeInactivePeriod`** (employees 0007): first day, last day or
  none, reason, the status to give back. Set and ended in
  `organization.employee_inactive`; read by date in `employees.inactive`.
- **Status**: Suspended while a period covers today; after its last day the
  previous status (active or probation) comes back by itself. Applied at
  most once an hour per company on a request (`common.middleware`) and by
  `manage.py apply_inactive_periods` for a scheduler. A planned period
  starts by itself; "Cancel planned inactive" drops it.
- **Punches**: `Blocked: employee inactive` (devices 0009, an excluding
  status), shown "Blocked - inactive" on Punches. Decided by the punch's
  own day, so a re-check after ending a period early counts them again.
- **Attendance day**: `Inactive` (attendance 0008) - nothing worked, payable
  0, not absent; a scan added by hand does not count. Calendar: neutral
  "Inactive"; report grids: IA.
- **Salary**: monthly - a deduction line "Inactive days (N of M days), not
  paid", each day at the rate in force that day (as a joiner's days before
  joining); fixed allowances prorated without those days; percent ones follow
  the basic earned. Daily/hourly - an Inactive day pays nothing. Not counted
  absent, so no absence deduction or penalty on top.
- **Make active** (admin, HR, branch manager - `employees.edit`): active from
  today; the period ends yesterday (or is cancelled if it had not started),
  and today's scans are judged again. A Suspended status from before periods
  existed is simply made Active, as before.
- **Refused**: a period over another one, over recorded leave (cancel it
  first), before joining, or over a finalised salary month. No leave and no
  manual entry on an inactive day.

Tests: `organization/tests_profile_actions.py` (StatusTests, 12),
`payroll/tests_proration.py` (InactiveDaysTests).

### Reports: times out of the office; clearer pages; every list a DataTable — 2026-09-30

Nihal: the attendance reports should show how many times someone left the
office and for how long in all (four 10-minute breaks: 4 and 0:40), next to
worked, late, early out and overtime; make the reports easier to read and
more professional; every list with entries, search and pagination.

- **Times out / Time out** (the day's `break_count` and `outside_minutes`:
  leaving between the first and last scan): on Daily and Customize (every
  day), as totals on Weekly, Monthly, Customize (per person) and Working
  Hour, and in their summaries. The grids also gain Late (min), Early out
  (min) and Overtime totals; In/Out read First in / Last out. The profile's
  month shows Times out and Time out too.
- **Page**: the period on top with Earlier/Later, filters on a band with a
  primary Show, summary cards (Absent red, Late amber, Present green), a
  note on what the columns mean, statuses as coloured badges, the grids'
  letters as coloured squares with a legend in the same colours, zeros and
  empty times faint, today's column marked, and the ID and name kept in
  view while a month scrolls sideways (`reports/cells.py`,
  `reports/static/reports/css/report.css`). Downloads keep the plain values.
- **Lists**: Days to review (Previous/Next only) and Allowances and
  deductions (no paging) are now server-side DataTables like the rest. The
  other plain tables are detail panels or forms (a payslip, a device's
  details, a profile section), not lists.

Tests: `reports/tests.py` (+2; column counts updated).
- (Same day) **SL on every list**: the row's number across pages (26 on the
  second page of 25), drawn first by `tables.js` on every server-side table
  and by `platform.js` on the root's Companies. The server's columns keep
  their numbers: every sort sent, read or put in a download link is shifted
  by the SL column (`tables.js`, the Sort box, `export_links.js`). The report
  grids keep SL, Employee ID and Name in view.

### Repeat scans: only under 5 seconds apart — 2026-09-30

Nihal: a day showed 12:48:30 and 12:48:53 "Ignored" - 30 and 23 seconds after
the scan before - when only scans under 5 seconds apart should be.

- The day's pairing used the company's repeat window, 30 seconds by default,
  counted from the scan before (ignored or not): 12:48:30 was 30 s after
  12:48:00, and 12:48:53 23 s after 12:48:30. The 5-second rule of
  2026-09-29 only marked punches as they arrived.
- **Window 5 seconds**, and a repeat is *less than* it (the same "under 5
  seconds" as on arrival): `CompanyAttendanceSettings.duplicate_punch_window_seconds`
  default 5; companies still on the old default 30 moved to 5 (scheduling
  0004), a company's own other value is kept. `pairing.drop_repeats` and
  the arrival's review window compare strictly.
- The day panel says why a scan was ignored in plain words.
- Days already stored keep their old reading until worked out again:
  `manage.py recalculate_attendance --since YYYY-MM-DD` (finalised months
  are never touched); generating a month's salary also does it.

Tests: `attendance/tests_pairing.py` (+2), ingestion and simulator tests
updated to the 5-second rule.

### ERP webhook: attendance pushed to a company's own system — 2026-10-01

Nihal (with his senior's `attendance-webhook.md`, the IGL ERP's receiving
side): companies set up a webhook so their ERP gets attendance as it happens;
a guide they can download says how to receive it.

- **New app `webhooks`** (migration 0001): `WebhookSettings` (one per
  company), `WebhookEvent` (the outbox and its history), `WebhookDayState`
  (what was queued per employee-day).
- **Organisation → ERP webhook** (owner/admin). The form asks only what is
  needed (Nihal, same day): the address, the secret key, on/off. The rest is
  behind "Advanced - only if your developer asks": signing secret
  (`X-Webhook-Signature: sha256=<HMAC of the body>`), test address (default
  address + `/ping`), employee field name (default `au_user_id`, value =
  Employee ID), when to send, batch, send days from. The secret goes both
  ways on every request (`X-Webhook-Secret` and `Authorization: Bearer`), so
  nothing has to be chosen. Secrets encrypted, never shown again; changes
  audited. **Save and test connection** / **Test connection**: a green
  "Connected", or a red box naming the problem and what to do (wrong secret
  key, nothing at that address, server not allowed, the receiver's error, no
  answer in 10 s, server name not found, certificate, private network,
  redirect...) - `services.diagnose`. Send waiting now, Send failed again,
  and a server-side table of what was sent and what the receiver answered.
- **What and when**: `attendance.services.recalculate` hands every day it
  wrote to `note_days`. Default mode: a `check_in` event on the first counted
  scan, a `check_out` event (with check_in) once the day is finished - breaks
  are never a check-out, so an ERP that keeps the first check-in and treats a
  day with a check-out as final stays right. "Every scan" mode: the latest
  scan out after each scan. An assumed check-out (nobody scanned out) is
  never sent; a corrected day goes as `update`; inactive days are not sent.
  Times in the company's time zone, `YYYY-MM-DD HH:MM:SS`; `device_ip` is
  the terminal's public address.
- **Sending**: straight after the scan is saved, in a background thread;
  retries at 1, 2, 5, 15, 30 min, 1, 3, 6, 12 h, then given up (Send failed
  again). Retries and finished days ride on device check-ins (once a minute
  per company) and `manage.py send_webhooks` (for a scheduler). A 2xx
  answer's `results` list is followed per event (`failed` retried, `skipped`
  not). https only, never a private/local address, no redirects, 10 s.
- **Guide**: one source (`webhooks/guide.py`), filled in with the company's
  settings and never its secrets - on screen, and downloaded as PDF and
  Markdown. In plain words: Part 1 for the company (what it does, the two
  things to get from the developer, the steps, every test message and what
  to do), Part 2 for the developer (one table, the data, the fields, what
  the address must do, the test address, retries, curl, PHP and Python
  receivers, the IGL ERP's settings).

- (Same day) **Create a secret key**: the ERP's developer wanted the key
  from us to put in its .env. The button makes a 64-character random key,
  shows it once with Copy and the exact .env line
  (`ATTENDANCE_WEBHOOK_SECRET=...`), and fills it into the form with what was
  typed; Save keeps it (encrypted, hidden from then on). The guide says the
  key can come from either side.

- (Same day) **Send a test**: with no device connected yet (localhost),
  type an Employee ID, a day, a check-in and an optional check-out and send
  them now, in the real format (marked `"test": true`). The result box says
  what the receiver did - created, updated, unchanged, skipped (with its
  message, e.g. an unknown au_user_id) - or explains its refusal. Kept in
  What was sent as "Test (sent by hand)" (webhooks 0002); never re-sent by
  the queue. The first real test against erp25 answered 503 "Webhook secret
  is not configured on the server": the ERP had not loaded the key yet.

- (Same day) **The saved key stays in its box**: Nihal expected the secret
  key, once saved, to show as dots with the eye revealing it, not an empty
  box. Both keys are now filled in (decrypted, password boxes) for the owner
  and company admin; saving the same key again is not a change; an emptied
  box keeps the saved one.

Tests: `webhooks/tests.py` (33).

### Load employees in the background; deleted on the terminal = not on the device — 2026-10-01

- **Load employees onto this device** (Device users) with 250+ employees
  answered 500 on the live server: everything was done inside the click and
  ran past Gunicorn's time limit. Measured locally with 176 employees: 5.8 s
  and 3,094 queries in one request.
  - Faster: each person's placement is read once per run, the branch's
    employees in one query, devices and permission once per branch, and on a
    2.x device the user list once per run instead of once per person
    (176 people: 3.2 s, 2,306 queries).
  - In the background: the click writes a `DeviceLoadJob` (devices 0010) with
    the list of employees and returns at once. A thread prepares them 10 at a (25 at first)
    time (`devices/services/load_jobs.py`, each step one short transaction
    holding the job row with `skip_locked`, so two threads never prepare the
    same people), and the device starts collecting the first ones while the
    rest are prepared. One person failing unexpectedly does not stop the
    others: the step is retried one by one.
  - Survives restarts: a job whose heartbeat is silent for 2 minutes is
    picked up where it was, the next time the device checks in (once a
    minute at most) or someone looks at its progress. A second click while
    it runs does not start another.
  - The progress card shows "Preparing employees for <device>: X of Y" with
    who could not be sent and why, above the existing sending bar.
  - Reading a device's users, fingerprints and faces (to copy them from
    device A to device B) searched the text of every message the device ever
    sent, heartbeats and punches included - nearly all of a busy device's
    messages. Those kinds never hold user rows and are now skipped
    (`device_roster.row_messages`; locally 466 messages searched -> 65). The
    Device users page and the Employees list's device column gain the same.
  - Celery (suggested): not added. It needs Redis and a worker service kept
    running beside the site; the job is in the database instead, and
    `run_job` is the task a Celery worker would call if more work moves to
    the background later.
- **Deleted on the terminal**: an employee sent to a device and then deleted
  on the terminal still showed that device on the Employees list. The link
  is kept (their scans are still theirs), but a number missing from the
  device's latest complete user list is now not counted: the list says
  "Not on any device" with "Removed on <device>" under it, and the profile's
  device table marks the row "Removed on the terminal". The SenseFace 2A
  does not report a delete made on the terminal by itself; the next
  **Refresh user list** on its Users page shows it.

Tests: `devices/tests_mapping.py` (LoadJobTests, LoadInBackgroundTests,
DeletedOnTerminalBadgeTests).

### Load employees: 142 of 272 "could not be sent" — a check-in undid the queue — 2026-10-01

- Live, Healthy Chooice Shed - 1 (Female): 130 prepared, then every other
  one "an unexpected error stopped this one". The error was
  `IntegrityError: duplicate key ... uniq_outbox_device_command`.
- Why: each write to a device takes the next number from a counter kept in
  the device's sync row (`DeviceSyncState.state_data`). Every message the
  device sends (check-ins, door state, punches) also updates that row, and
  `_touch_sync_state` saved the *whole* row from a copy it had read without
  the lock. While a load step held the row, the check-in waited, then wrote
  its old copy back over the step's work: the counter went back, the next
  write reused a number already taken and was refused, and as the refusal
  is rolled back the counter never moved forward again - so everyone after
  that point failed. It could happen before, but rarely; a long load with
  the device checking in every second made it near certain.
- Fixed:
  - `_touch_sync_state` saves only its own health fields, never the queue.
  - The refresh-queue hand-over (`_take_refresh_queue`) reads and writes the
    row under its lock.
  - Command numbers come from one place (`_last_command_id`), never below a
    number already in the outbox, so a counter left behind (the live device
    now) repairs itself on the next write.
  - A load step is 10 people (was 25): it holds the device's row for less
    time, so the device's check-ins wait less.
  - An unexpected failure shows its error on the card itself.
- To do on live after updating: press **Load employees onto this device**
  again. People already on it are updated, not duplicated.

Tests: `devices/tests_mapping.py` CommandCounterTests (both fail on the old
code with the live error).

### One device, one company: a serial active elsewhere is refused — 2026-10-01

- A device added in a second company with the same serial stopped working in
  both: a ZKTeco push device sends only its serial, so `authenticate_device`
  cannot tell the companies apart and refuses it for both (by design - never
  guess whose punches they are). But registering only checked the same
  company, so nothing warned.
- Registering a device, or making a retired one active again, now refuses a
  serial that is active (pending, active or offline) in another company, in
  any letter case, without naming that company
  (`ingestion.serial_used_elsewhere`). A serial retired or suspended there
  can be registered: a device handed over moves once the old company
  retires it.
- The device page of one already registered twice says in red why it is
  refused and what to do (retire it in one company; it reconnects on its
  next check-in).

Tests: `devices/tests_ui.py` (4).

### Edit employee: a first placement or salary can start earlier — 2026-10-03

- An employee added on 3 Oct who has worked there since 1 Jun 2023 could not
  have that date: any date before the current placement was refused ("The
  current placement started on 02 Oct 2026; a change cannot start before
  it"). The message also showed the wrong day - the row is stored in UTC and
  midnight on 3 Oct in Dhaka is 2 Oct there.
- Now an earlier date corrects the start of their **first** placement (no
  history before it) in place, with whatever else was changed. With history
  before it, the two would overlap, so it is still refused - with both dates.
- The same for the first salary, never before they were placed (the day they
  were placed means from the placement).
- Messages give the company's own date (`_day`).
- Unchanged: days before the joining date are not counted in attendance or
  salary, so moving a placement back does not create absences before it;
  change the joining date under Details when they joined earlier.

Tests: `organization/tests_same_day_edits.py` (3 new, 1 rewritten).

### Edit employee: the latest save wins — 2026-10-03 (later the same day)

- On live the first fix still refused 1 Jun 2023 for this employee: they had
  two placements (1 Oct and 3 Oct - an earlier save had added the second).
  Nihal: when the admin saves a new update, it overrides the old ones.
- Placement and salary (`_override_from`): an earlier date than the current
  row (or the date it started) applies the new values from that date. Rows
  starting on or after it are **cancelled** (kept, in the audit row as
  `overrode`, no longer read by attendance or payroll); a row running on that
  date ends there. A later date still keeps the old one as history.
- Never into a finalised payroll: "Salary up to 31 Aug 2026 (Aug 2026) is
  already finalised; a change can start on 01 Sep 2026 at the earliest."
- A salary still never starts before they were placed.
- After an earlier placement date, the employee's attendance from that date
  (or the joining date, if later) to today is rebuilt, so no day points at a
  cancelled placement (3 years for one person: 0.8 s locally).

Tests: `organization/tests_same_day_edits.py` (14).
- (Same day) The placement and salary **From** boxes show the date the
  current one started, not today's: after saving 1 Jun 2023 the box still
  said 3 Oct 2026, which looked as if the save had not worked. Saved as it
  is, that date only corrects; a later date adds history as before.

### ERP webhook: debug messages for 15 minutes — 2026-10-03

- Nihal wanted to see everything the webhook does, as messages and as JSON,
  on the same page, temporarily. **Show debug messages (15 min)** on
  Organisation → ERP webhook turns them on (`WebhookSettings.debug_until`,
  webhooks 0003); **Stop and clear** ends them early.
- Kept meanwhile (`WebhookDebugEntry`), success or not: each check-in or
  check-out queued, and why one was not (webhook switched off, before Send
  from, no Employee ID, nothing new, a check-out already sent); each send
  with the exact request (headers with the secret key hidden), the
  receiver's whole answer (status, meaning, body), time taken and each
  event's outcome; each Test connection and Send a test, with the error and
  its code when there was no answer.
- The page shows them live (every 3 s, `webhooks:debug` JSON) with a
  countdown, as **Messages** (each with its JSON) or all as **JSON** with
  Copy. When the 15 minutes end they are deleted and the card switches off.
- Never in the way of sending: a debug message that cannot be kept is logged
  and skipped. Owner and company admin only, like the rest of the page.

Tests: `webhooks/tests.py` DebugMessagesTests (4).

### Webhook on live: check-out after the shift, and far fewer checks — 2026-10-03

Live test, shift 09:00-11:05, three people scanning, debug messages on.

- **"Break-out" after 11:05.** A day stays open until the next shift starts
  or 24 hours after this one began, and while open a trailing scan out was
  always a break-out - so a scan at 11:06 waited until 09:00 next day to be
  the check-out, and the ERP (When to send: arrive and leave) got no check-out
  until then. Now a trailing scan out **at or after the shift's scheduled
  end** is the check-out at once (`pairing.label_scans`), with its time and
  total; the webhook sends it straight away. If they come back in, it becomes
  a break again and the next scan out is sent as the new check-out
  (`update`). Before the shift's end a scan out is still a break. The day
  stays Incomplete / In progress until it closes; nothing is paid on a guess.
- **"Nothing new" every few seconds.** The webhook was not sending old punches
  again - every line said *not queued*. But every screen that shows
  attendance rebuilds today for everybody first, and each rebuild asked the
  webhook about every person; the device check-in refresh, meant to be once a
  minute, ran once a minute *per server worker* (the cache is each worker's
  own). Now:
  - the check-in refresh is claimed in the database (`polled_at`, webhooks
    0004): once a minute per company, whatever the number of workers;
  - queuing compares first and does the rest (device addresses, saving) only
    for days that changed;
  - a debug message that would repeat is not written again in the same 15
    minutes, and "nothing new" says what the receiver has and, while a day is
    open, when its check-out will go - so it appears once per change.

Tests: `attendance/tests_pairing.py` AfterTheShiftTests (3),
`webhooks/tests.py` QuietAndAfterShiftTests (4).

### ERP webhook: on/off switch for the scans in between — 2026-10-03

- IGL wants only the check-in (first scan) and the check-out (the scan out
  after the shift's end); the scans in between ignored. Others may want them.
  New switch on the webhook page, **Also send the scans in between (breaks)**
  (`WebhookSettings.send_breaks`, webhooks 0005), off by default.
- Off: as before - check-in, then check-out (first scan out at or after the
  shift's end, or the last one when the day closes).
- On: each scan between check-in and check-out (labelled Break-out /
  Break-in by the pairing) is sent once (`WebhookDayState.breaks_sent`), in
  the order they happened, as its own `break_out` / `break_in` event with
  `punch_time` and **no** check_in / check_out - the IGL ERP finalises a day
  at its first check_out, so a break must never be sent as one.
- The guide explains the new events (and whether this company sends them).

Tests: `webhooks/tests.py` ScansInBetweenTests (3).

### Edit shift: times show as HH:MM — 2026-10-03

- Edit shift showed a saved time as `09:00:00`; the box takes HH:MM (5
  characters), so changing only the start made the untouched end "invalid"
  until it was typed again as 18:00 - and after saving it showed seconds
  again. The box was a `TextInput`, which ignores the HH:MM format the form
  set; only `TimeInput` applies it.
- The shift times, the shared time box (`common.forms.time_widget`: leave
  hours, payroll's "They left at", every date-and-time picker) and the
  webhook's Send a test now use `TimeInput(format="%H:%M")`. The shift times
  also accept HH:MM:SS, from a page opened before the fix.

Tests: `scheduling/tests_screens.py` test_editing_one_time_keeps_the_other.

### The check-out stays when they scan in again after it — 2026-10-03

- Live, shift 09:00-12:00: out 12:02:51 was the check-out (and went to the
  ERP); a scan in at 12:04:08 turned it back into a "Break-out" and showed
  12:04 as "Break-in". The earlier fix made a scan out after the shift's end
  the check-out only while it was the last scan.
- Now (`pairing.label_scans`), a scan out at or after the shift's end stays
  the check-out when they scan in again after it - what a closed day already
  did (`build_day`: "the OUT that ended the shift is the check-out"). A later
  scan out takes over as the check-out (the webhook sends it as an update).
  A scan out during the shift followed by one in is still a break.
- The day panel names a scan in after the check-out "Back in after
  check-out", not "Break-in".

Tests: `attendance/tests_pairing.py` (3 new/changed), `webhooks/tests.py`
test_back_in_after_the_check_out_keeps_it_and_leaving_again_updates_it.

### Day totals: no break after the check-out; In office is the real time inside — 2026-10-03

- Back in after the check-out was counted as a break and in Out of office
  (Ajay: 2 breaks / 55m out; really 1 break, 54m). Gaps from the check-out on
  are not breaks now (`pairing.build_day`, and the long-outside review check).
  The test case "open overtime after 18:00" now has 0 outside (was 75): that
  gap is after the check-out. Pay is unchanged.
- "In office" showed `worked_minutes` - what counts for pay: time inside the
  shift hours plus the paid break - so it never matched the scans (Ajay: 17m
  inside, shown 20m = 15 + 5 paid). New `AttendanceRecord.in_office_minutes`
  (attendance 0009): the real time inside, kept with the day so the calendar
  box, the day panel, the month summary, My attendance and the export agree.
  The day panel and Fix this day add **Worked (paid)** under the totals,
  saying what it is. Days worked out before this keep showing the old figure
  until rebuilt (`recalculate_attendance --since`).

Tests: `attendance/tests_pairing.py` AfterTheCheckOutTests (+1 changed case),
`webhooks/tests.py` (day panel totals).

### A day checked out after the shift is judged at once — 2026-10-03

- Shift 09:00-12:50, everybody checked out at 12:51-12:53; at 13:21 every
  page still said Incomplete / "In progress." A day closes at the next
  shift's start (or 24 hours), and until then nothing was decided.
- Now (`_classify_working_day`), a day that is still open but has a check-out
  at or after the shift's end gets its real status (Present / Half day /
  Absent by the shift's minutes, late minutes as usual), with the note
  "Checked out; this can still change until the day closes." It stays open
  (`is_open`), so a later scan is taken into account, overtime and payroll
  still wait for it to close, and the review checks run at close as before.
  Without such a check-out it is still "In progress."

Tests: `attendance/tests_live.py` (2).

### Register device, Test connection, unique company contacts — 2026-10-03

Nihal's list:
1. **Field order:** Branch, Name, Device model, Serial number first
   (`BiometricDeviceForm.field_order`).
2. **Serial already used:** checked as it is typed (`devices:serial_check`,
   `device_form.js`, device managers only) and on saving: "already used by
   <device> in this company", or "already used by <company>" for an active
   device of another company - naming the company, as asked, so the right
   one can retire it.
3. **Device model:** select2 with a search box however short the list
   (`data-search="always"`, read by forms.js).
4. **Test connection:** always sends the harmless command (re-send settings)
   and waits for its answer; the tick is gone. A device whose protocol has no
   such command is tested by its check-in, as before.
5. **Push protocol** removed from the form; a value set earlier is kept.
6. **"I understand the risk of changing the server address"** removed; the
   warning is in the address field's help, and the address is still probed
   before the device is told anything.
7. **One company per email and per phone number** (`Company.clean`): Create
   company, Edit company and the company's own profile refuse one another
   company already uses. A new company's email is also its administrator's
   login, so "already belongs to an account" usually answers first.

Tests: `devices/tests_ui.py` (3), `devices/tests_connection.py`,
`devices/tests_server_address.py`, `tenants/tests_platform_create.py`.

### Setting: first scan is the check-in, last scan the check-out — 2026-10-03

- Nihal's senior: take only the check-in and the check-out; the last scan
  is the check-out. With scans read as alternating in/out, one forgotten scan
  turns the day around (out 13:00, forgot to scan back in, left 18:05: 18:05
  read as an *in*, check-out 13:00), and an early leaver had no check-out
  until the day closed next morning.
- New choice on Shifts → Attendance settings, **Check-in and check-out**
  (`CompanyAttendanceSettings.punch_pairing_strategy`, the unused field now
  with choices, scheduling 0005): *Scans alternate in and out* (default, as
  before) or *First scan is the check-in, last scan the check-out*.
- First and last (`pairing._first_and_last`): scans in between are kept on
  the day as "Between (not counted)" - no breaks, no time out of office. The
  check-out is decided when the shift's scheduled end passes: the latest scan
  by then, even if they left early; a later scan takes over (the webhook sends
  it as an update). Worked = check-in to check-out within the shift, less the
  shift's break unless it is paid (way (b)). The two scans go through the
  usual rules, so late, early out, overtime and "no check-out" at the close
  are unchanged. The day is judged at once ("Checked out; this can still
  change until the day closes") and its check-out goes to the ERP within a
  minute of the shift's end (the device check-in refresh).
- `_classify_working_day`: an open day with a check-out is judged at once -
  one condition for both rules.

Tests: `attendance/tests_pairing.py` FirstAndLastScanTests (6),
`attendance/tests_live.py` FirstAndLastScanLiveTests, `webhooks/tests.py`,
`scheduling/tests_screens.py` (the setting, posted).

### API phase 0 — foundation & documentation site — 2026-10-04

The REST API's base, per `docs/api/00-PLAN.md` (v4). The panels are not
changed (one line in `SelfServiceGate`: `/api/` is the API's to check).

- New app `api` (`api/core/`, `api/v1/<area>/`, `api/docs_site/`), packages
  djangorestframework, drf-spectacular, django-cors-headers, Markdown.
- Deny by default (`DenyAll`); one error shape with a reference = `X-Request-Id`
  (`api/core/errors.py`, the error catalogue: 13 errors); paging (≤ 100);
  `StrictSerializer` (unknown fields refused); rate limits per kind counted in
  the database cache (`CACHES["api"]`, `createcachetable`); `Idempotency-Key`
  (`api_idempotency_record`, 24 h, per caller); the `X-Company` rule
  (`api/core/company.py`, wired in phase 1); CORS for listed frontends only
  (`API_CORS_ORIGINS`).
- `GET /api/v1/ping`.
- The documentation site `/api/docs/` (nomadly-style): menu, endpoint pages
  generated from each endpoint's `@endpoint` declaration and its serializers
  (nested fields opened with +, Expand / Collapse all), request examples in 8
  languages, response example, the endpoint's errors with fix and example;
  error reference, rate limits, getting started, conventions, changelog
  (the guide pages are `docs/api/*.md`). Swagger at `/api/swagger/`, schema at
  `/api/v1/schema/`.
- The documentation test fails on an undocumented endpoint, field or error,
  or a view that leaves its permission to the default.

Tests: `api/tests/` (31).

### API phase 1 — security & login — 2026-10-04

Per `docs/api/00-PLAN.md` Part 2. Panels unchanged, except that Argon2 is now
the first password hasher (old hashes upgrade at the next login, panel or API).

- Logins: apps (`/api/v1/auth/login`, two-step, refresh, logout) with opaque
  tokens (SHA-256 stored; access 10 min, refresh 30 days rotated with reuse
  detection) and every request HMAC-signed with the session's secret; browser
  frontends (`/auth/web/*`) with HttpOnly cookies + CSRF; API keys for machines
  (`/api/v1/api-keys`: scopes, IP allow-list, expiry, rotate with ≤ 24 h grace,
  revoke; a key acts as its creator and stops if they stop managing the company).
- Signing (`api/core/signing.py`): method, path, sorted query, Unix-seconds
  timestamp (± 5 min), nonce (used once, `api_used_nonce`), body SHA-256.
  `POST /auth/signature-test` explains a wrong signature.
- Me, my sessions, staff sessions (admins), password change / forgot / reset,
  two-step login (TOTP + 10 recovery codes) required for owners and company
  administrators (`two_step_setup_required` until set up).
- Lockout: 5 wrong in 15 min → 15 min; 10 in 1 h → 1 h; 20 per address in
  15 min. A password change anywhere ends that login's API sessions.
- New tables (migration `api.0002_logins_keys`): sessions, API keys, used
  nonces, two-step, login attempts, password resets. Secrets encrypted with a
  key derived from `SECRET_KEY`.
- Settings / `.env`: `API_PROXY_COUNT` (1 behind nginx), `API_COOKIE_SECURE`,
  `API_COOKIE_SAMESITE`, `API_PASSWORD_RESET_URL`, `API_ACCESS_MINUTES`,
  `API_REFRESH_DAYS`; rate scope `login` 10/minute. Packages argon2-cffi, PyOTP.
- Documentation: guides *Logging in & signing*, *Security*, *Testing with
  Postman*; request examples sign in all 8 languages (the Python one is run by
  the tests); a Postman collection generated from the endpoint declarations
  (`/api/docs/postman.json`) signs each request in its pre-request script.

Tests: `api/tests/` (94).

### API — two-step login by email — 2026-10-04

At the senior's request: the authenticator app stays the main way; a 6-digit
code by email is the second. `POST /auth/two-step/setup` takes
`method: app | email` (changing the way needs a current code and a confirm);
`POST /auth/login/two-step/email-code` (at login) and
`POST /auth/two-step/email-code` (logged in) send a code. Codes: 10 minutes,
once, 5 wrong tries, one email a minute, hash only, on the session
(`api/core/email_codes.py`). Sent through the company's mail account or the
server's; with DEBUG and neither, printed in the console. The challenge now
lasts 10 minutes. Code checks commit their own bookkeeping (authenticator
steps and recovery codes claimed atomically). Migration `api.0003_two_step_email`.
Swagger describes the API's authentication (`api/core/schema.py`).

Tests: `api/tests/` (101).

### API phase 2 — company & branches — 2026-10-05

Per `docs/api/00-PLAN.md` phase 2 (endpoint list updated to match the panel
as it is today). 26 endpoints: company profile, logo (base64 JSON), email
settings and test; branches, departments, designations (list with filters and
paging, create, one, change, status; copy departments between branches);
access (permissions, people, one person's grid, save the grid).

- `api/core/permissions.PanelRule`: the panel's own gate - owner, company
  admin, HR and payroll open company pages; Employee / Branch manager /
  Auditor logins only pages listed in `access_control.page_access` for a
  permission they hold. API keys need `read_scope` / `write_scope`; email
  settings and access refuse keys.
- `api/core/forms.py`: input is validated by the panel page's own form (PATCH
  merges the stored values first), then the panel's service writes - same
  rules, messages and audit lines. API field names `branch_id`, `head_employee_id`,
  `department_id`, `parent_id`, `source_branch_id`, `target_branch_id` are mapped
  to the form's names both ways.
- Records of another company, or outside the caller's branches, answer 404.
- `DATA_UPLOAD_MAX_MEMORY_SIZE` = 4 MB (a 2 MB logo in base64 is about 2.7 MB).
- **Panel bug fixed:** Organisation → Company profile → "Remove the logo"
  crashed (the form's False was stored on the FileField); `save_profile` now
  stores None. Test: `organization.tests_company_profile.RemoveLogoTests`.
- Docs: guide `docs/api/20-company-and-branches.md` (menu: the area's
  *Overview*), changelog. Postman collection picks the endpoints up by itself.

Tests: `api/tests/test_company.py`, `api/tests/test_access.py`.

### API — two-step: app first, email as the backup — 2026-10-05

The senior's decision: the authenticator app is the main way, a code by email
the backup for everyone (phone lost, app deleted, account gone), recovery codes
the last resort. The email-only setup is removed (migration
`api.0004_two_step_app_with_email_backup` deletes any email-only setup; that
person sets up the app at the next login). Setup with a current code moves the
app to a new phone (pending until confirmed). `email_backup` tells the app
whether this server can send the backup email. The platform owner can reset a
person's two-step in the Django admin (`api/admin.py`: view and delete only).

### API phase 3, part 1 — employees — 2026-10-05

13 endpoints: the list (the panel's `employee_list_query`, so the same people,
filters and pay rules), choices and Create employee, the profile and history
(`employee_detail_services.employee_history`), details, personal, placement,
salary, line manager, end employment, inactive / active - each through its
panel page's gate, form and service. Pay for API keys needs `payroll:read` /
`payroll:write`.

Panel refactor (no behaviour change, organization tests 391 OK):
`organization.employee_views.creation_setup` / `create_from_form` (Create
employee's rules, now shared with the API) and
`employee_edit_services.placement_branches`.

Guide `docs/api/30-employees.md`. Tests `api/tests/test_employees.py`. Part 2
(photo, education, documents, import, logins, leave policy, overtime and the
other profile settings) follows.

### API phase 3, part 2 — the rest of the profile, and import — 2026-10-05

Photo, education, documents (files as base64 in JSON, `api/core/files.py`;
served privately, the panel's rule), the login (give, access, password,
disable, enable), leave policy and adjustments, overtime, report visibility,
set as line manager, device permissions, import (check, then `confirm: true`
with the same file - no server-side state; refused while any row is bad, as
the panel offers Import only then) and the demo file. A view may now name a
panel page per method (`panel_page = {"GET": …, "PUT": …}`). A docs test
opens every endpoint's page.

### API — two-step: email codes stay as an option — 2026-10-05

At the senior's word the email-only way stays (migration
`api.0005_two_step_email_option` brings `method` / `pending_method` back): the
app (recommended) or email codes only; app users keep the email backup;
changing the way or the phone needs a current code and a confirm.

### API phase 4 — shifts & calendar — 2026-10-05

23 endpoints over `scheduling.services`: the overview (ready / departments
without a shift), attendance settings, shifts, department shifts (on a day),
an employee's own shift, weekly offs (weekday names) and holidays (one, or
many - the year calendar). Each through its panel page's gate and form
(times HH:MM via ShiftForm; the form derives a night shift's next-day end).
Guide `docs/api/40-shifts-and-calendar.md`. Tests `api/tests/test_shifts.py`.

### API phase 5 — devices: setup — 2026-10-05

Devices (list, register, one, change, retire), serial check, models, setup
lines, connections and the connection test, department mappings, enrollments
and which devices count (rules, recheck) - each behind the panel's own device
rule (`panel_access`: owner or unrestricted company admin).

Panel refactor (no behaviour change, devices tests 430 OK): the device writes
moved from `devices/views/ui.py` into `devices/services/device_admin.py`
(register, update, retire, department link add/end, enrollment create/update
with the audit rows), called by the panel and the API. The audit "before" is
read from the database - a validated ModelForm has already put the new values
on the instance (a devices test caught that during the move). Retiring an
already-retired device and ending an ended mapping are now refused with a
message instead of overwriting their dates.

Guide `docs/api/50-devices-setup.md`. Tests `api/tests/test_devices_setup.py`.

### API phase 6, part a — devices: what they sent — 2026-10-05

11 read-only endpoints: device messages (raw text to people only - it can
hold biometric templates), punches, punches to sort out (+ counts), and per
device its users (build_roster + why_not_linked), saved templates (summary
only), settings, command queue and jobs. Tests send real scans through
/iclock/cdata. Guide `docs/api/60-devices-data-flow.md`. Part b (commands to
devices, users, load, settings, server address, linking people, pushing scans
from other devices) next.

### API phase 6, part b — devices: telling them — 2026-10-05

19 endpoints over the panel's services (mapping, commands, load_jobs,
templates, server_address): commands, one user (send / remove / ask), remove
many, copy to another device, link by Employee ID, replace old links, import
as employees, load, save templates, set an option, the server address
(status / change - probed first / cancel); the Employees list's map, bulk map
and send (open to branch managers for their branch, the mapping service
checks); and `POST /ingest/punches` - other makes of device push scans with an
API key (`punches:write`) through `devices.services.ingestion.ingest`, the
same pipeline as the terminals (batch_id = idempotency key). The firmware
trial tools stay panel-only.

### API phase 7 — attendance — 2026-10-05

15 endpoints over the panel's own code: the daily list and late entries
(`daily_list_query` via a request shim; the same export, size-checked first),
now (`live_status`), the month and the day (`month_view` builders, refreshed
first), the days to review, the four fixes (`correction_services`, the
panel's `AddScanForm` / `LateForm` and late-day list), withdraw, and missed
scans (`scan_requests.reviewable` / `decide` / `enter_for` /
`enter_and_approve`). Each endpoint uses its panel page's gate; the services
do the branch checks. No panel code changed.

### API phase 8 — leave — 2026-10-05

18 endpoints over the panel's leave code: types (`leaves.services`, the
panel's `LeaveTypeForm`), policies and versions (`leaves.policy_admin`,
`LeavePolicyForm` / `PolicyVersionForm` / one `PolicyRuleForm` per rule),
balances (`policies.overview`, or each type's days per year), recorded leave
(`RecordLeaveForm` / `AmendLeaveForm` / `CancelLeaveForm`, documents as base64
through the panel's `DocumentField`), and the approval inbox
(`workflow.reviewable` / `decide_request`, `DecideLeaveForm`). Panel
refactor, no behaviour change: `leaves.views.leave_rows` (the Leave list's
query) and `recordable_employees` (Record leave's people), shared with the
API. `PanelRule` opens My account pages (the inbox) to every login, as the
panel's gate does; the service decides.

### API phase 9, part a — salary: months, payslips, overtime — 2026-10-05

19 endpoints over the panel's payroll code: the month by
`/payroll/months/{year}/{month}` (the panel is month-based; the services take
year and month) with generate / submit / approve / send-back / reopen;
payslips (`payslip_records`, `payslip_context`, `export_payslip`,
`email_payslip` with `PayslipEmailForm`), lines by hand and corrections
(`add_adjustment`, `correct_finalised_month`, `remove_adjustment`), waive /
unwaive, and overtime (`overtime_scope`, the panel's `overtime_queryset`,
`overtime_day`, `decide_overtime` with `OvertimeDecisionForm`,
`undo_overtime_decision`). No panel code changed.

### API phase 9, part b — salary: settings, components, penalty rules, LFA — 2026-10-05

21 endpoints over the panel's code: salary settings (`policy.salary_settings_page`,
`GeneralSettingsForm`, `SalaryRulesForm` started from the rules in force so a
change sends only what changes, `change_salary_rules`), components
(`SalaryComponentForm`, `component_services`; a person's through
`GiveComponentForm` / `EndComponentForm`), penalty rules (`PenaltyRuleForm`,
`penalties.create/change/stop_penalty_rule`, the settings page's
`_penalty_rows`), and LFA (`LfaSettingsForm`, `lfa.eligibility`,
`LfaClaimForm` with the proof as base64, `LfaDecisionForm`, `lfa.decide /
cancel / mark_paid`). Months travel as YYYY-MM. No panel code changed.

### API phase 10 — My account (the employee app) — 2026-10-05

29 endpoints under `/api/v1/me` over the panel's own My account code:
`employee_self` (details through `MyDetailsForm`, photo, education),
`month_view` for the month and the day, `scan_requests.submit / withdraw`
through `MissedScanForm`, `workflow.submit_request / withdraw_request` through
`RequestLeaveForm`, finalised payslips (`me_views._my_payslips`,
`payslip_context(for_employee=True)`), `lfa.eligibility / submit / withdraw`
through `LfaClaimForm`, and the branch manager's day (as
`request_views.branch_attendance`). Always the login's own record; API keys
are refused. No panel code changed.

### API phase 11 — reports and the dashboard — 2026-10-05

4 endpoints over the panel's own report code: the list (each report by
`reports.access.may_see`), a report (`reports.filters.read` from the API's
names, `report_scope` + the page's `_choices`, `report.build`; a filter
outside reach is refused rather than dropped, rows paged), its download
(`reports.views._download`, size-checked first), and the dashboard (the
panel's figures, `connection.stopped_devices`, `still_in_for`; owner or
unrestricted administrator only). Each report's gate is its own panel page
(`OneReportView.panel_page` from the slug). No panel code changed.

### API phase 12 — integrations and the finish — 2026-10-05

12 endpoints: the ERP webhook (`webhooks.services` through the panel's
`WebhookSettingsForm` and `TestEventForm`; secrets never shown back; address
and keys changed by people only) and the audit log (read only, owner or
administrator). Finish: guides `120-integrations.md` and
`120-build-a-client.md` (`ClientGuideTests` runs its code against a live
server), `api.security` log for refused signatures and replays
(`api/core/signing.py`), HSTS / https redirect settings (off unless set in
`.env`), and `api/tests/test_security_sweep.py` (every endpoint without a
login, as an Employee without grants, with made-up ids; another company's
records). The API is complete: 301 endpoints.

### Attendance speed, department filter, Employee ID in pickers — 2026-10-06

- **Speed.** `attendance.services.refresh` rebuilt every employee's every day
  of the range on each load whenever it reached today (the Daily list's
  default): 677 queries for 21 people on day 6, every load. Now a table
  `AttendanceDayBuild` (company, day, built_at) remembers when a day was
  built for everybody: a day built after it became final (two days after) is
  never rebuilt; today and yesterday only when the last build is older than 5
  minutes (`PAGE_FRESH_SECONDS`); settled history is read as before. Changes
  still rewrite their days at once (ingestion, corrections, leave, schedule).
  `create_employee` forgets the built days from the placement on, so a new
  person's days are built. Background: `settle_soon` on every device
  check-in (once a minute per company and process), and `manage.py
  settle_attendance` for a timer; the ERP webhook keeps its one-minute
  freshness. Second load: 27 queries.
- **Department filter** on the Daily list and Late entries (and their
  downloads, and the API's `department_id`): the department of the day's
  placement, as the reports. The reports already had it.
- **Employee ID in pickers**: Calendar (search box always on), Daily list,
  missed scans - "130106 · A.salam", so the search finds the ID.

### Attendance: change times per employee-day (option 2) — 2026-10-06

Replaces the "today and yesterday for everyone every 5 minutes" rebuild.
`recalculate` writes `AttendanceDue` (company, employee, day, due_at) for every
day it builds that is not final: an open day waits for its shift's end, then
its close; a day nobody came in yet ("pending", from `_write_day`) waits for
its close. `settle_due` rebuilds exactly the rows whose time has come, grouped
into one pass per span. `refresh` = settled history as before + build once the
days never built for everybody (`AttendanceDayBuild` now means "seeded") +
`settle_due` in range. Background: `settle_recent` on device check-in (every
30 s per company and process) and `manage.py settle_attendance`; the ERP
webhook uses the same. Migration 0011 clears the old build marks so each open
day gets its change time once. Measured at 201 people all at work: one
rebuild of everyone's day 1.94 s; a check with nothing due 0.8 ms; each
person rebuilt about twice a day.

### Attendance: schedule changes reach built days; no-shift notice — 2026-10-06

Client complaint (Healthy Choice): a woman who scanned daily had an empty
calendar, and a man who worked almost 12 hours got half days.

- **Causes.** (1) 212 of 272 people sit in the "Unassigned" department, which
  has no shift, and there is no company shift: attendance is measured against
  a shift, so no day was written for them (scans kept). (2) Shift W1 07:00-19:00
  has a 60-minute unpaid break but needed 720 minutes for a full day - every
  minute of the shift - so 704 worked minutes was a half day; with alternating
  pairing a scan at a second shed read as going out. (3) A regression from
  option 2: a schedule change rebuilt nothing, so a fix in the panel changed
  nothing on screen.
- **Fix (3).** `update_shift` (when a measuring field changes),
  `set_department_shift`, `set_employee_shift`, `end_employee_shift` and
  `update_attendance_settings` call `attendance.services.schedule_changed`:
  every placed employee's days from the change (dated changes: no further back
  than last month's start; undated: this month) become due now in
  `AttendanceDue`; a background thread runs `settle_due` after commit, and
  `refresh` no longer treats a range with due rows as settled history. Real
  data: marking 0.4 s, rebuilding 3052 employee-days 29 s in the background.
  Older months: `manage.py recalculate_attendance`.
- **Notice.** Daily list: "N people have no shift ... Unassigned (212)" with a
  Set shifts link; Calendar: "<name> has no shift". (`attendance.views.without_shift`.)
- **Warning.** `Shift.full_day_warning`: a full day that needs more than the
  shift's working minutes (length less an unpaid break), or all of them. Shown
  after saving a shift and as "Too high" in the shift list. Not a refusal.
- **Client's to decide** (panel): a shift for Unassigned (or a company shift),
  realistic full/half-day minutes, "first and last scan" pairing for sheds.

### Attendance: late time made up after the shift; absent only when nobody came — 2026-10-07

Nihal's senior. Two company settings (Attendance settings), **on for every
company** (migration `scheduling/0006`), each can be switched off:

- **`late_made_up_after_shift`** — "Staying after the shift makes up for
  coming late". On a working day with a check-out, time in the office after
  the shift's end first fills worked time up to the shift's full-day
  minutes; only the rest is overtime, after the shift's "overtime starts
  after" minutes. Senior's example (9:00-18:00, paid lunch, full day 8 h):
  4 h late + 4 h after = full day + 1 h overtime; on time 9-18 = full day,
  no overtime. Arriving early still counts nothing; an
  unclosed overtime session counts nothing; not on days off or part-day
  leave. `attendance.pairing.make_up_late`, called from
  `attendance.services._make_up`. The note says "N min after the shift made
  up for time missed"; lateness is still recorded.
- **`came_in_is_half_day`** — "Anyone who came in gets at least a half day":
  a day with scans below the half-day minutes is a half day, not absent.
  "Treat as absent" for a missing check-out still wins (an explicit choice).
- Healthy Choice, 1-5 Oct, live copy: present 2 → 68, absent 121 → 73.
- **Deploy:** migrate, then `recalculate_attendance --since 2026-10-01` so
  this month's stored days follow the new rules.

### Attendance: four rules made fair — 2026-10-07

Reviewed with Nihal's senior ("do it right"); no setting, everyone:

1. **Grace is on time for worked minutes too.** Arriving within the late
   grace / leaving within the leaving-early grace counts those minutes as
   worked (`pairing._grace_credit`), at most 60 (`GRACE_CREDIT_LIMIT_MINUTES`).
   Before, 07:04 on a 07:00 shift was "not late" but 4 minutes short.
2. **"First and last scan" takes an unpaid break only beyond 5 hours**
   (`pairing.unpaid_break_taken`: `min(break, worked - 300)`): a 4-hour day
   keeps 4 hours; a 5½-hour day loses 30 minutes; a full day the whole break.
3. **"Came in" needs a scan before the shift's end**: a lone evening scan is
   absent, not a half day.
4. **Graces at most 60 minutes** (form, service, API). Labels now "Late
   grace" / "Leaving early grace" - Healthy Choice had typed 480/660 (shift
   length less an hour), reading "Leaving early after" as minutes worked.
   Older shifts show "Grace too long" in the shift list (`Shift.grace_warning`)
   and must be fixed before their next save.

Late penalties unchanged: a late day made up after the shift is still late
(punctuality, not hours); "excuse late" is there for exceptions.
Live copy, 1-5 Oct: present 68, half 99 → 90, absent 73 → 82 (lone
after-shift scans). Deploy: pull, restart, `recalculate_attendance --since 2026-10-01`.

### Working days on a weekly off; calendar changes reach built days — 2026-10-17

Decided by the senior (2026-10-17, the small version of
`docs/working-day/00-PLAN.md`): a worked weekly-off date follows the normal
rules (late, half day, absent with the cut, overtime only after the shift at
the normal rate); past dates allowed unless that month's salary is posted;
one employee working a day off waits.

- **`scheduling.WorkingDay`** (migration `scheduling.0007_working_day`):
  date, branch (empty: every branch), reason, active/cancelled.
  `WorkCalendar.day()` order: holiday → working day → weekly off.
- **Services** `add_working_day` / `cancel_working_day`: only a weekly-off
  date, not a holiday ("cancel the holiday instead"), not twice, not in a
  posted month; overtime decisions on the date are dropped (listed in the
  audit row); people whose leave spans the date are named (leave books
  working days only, so they show absent until HR changes the leave).
- **`attendance.services.dates_changed`**: the given dates made due for the
  people placed there, rebuilt in the background. Now also called by
  holiday add / year calendar / edit / cancel and weekly off add / stop
  (before, those left built days unchanged until `recalculate_attendance`).
  A swap day off is an ordinary holiday.
- **Screen** Shifts → Holidays → **Working days**
  (`/shifts/working-days/`): server-side list (year, branch, status,
  count), "Make a day a working day" modal, Cancel by confirm modal. Links
  from the Holidays page and the Weekly off days card. Sidebar: Shifts → "Working days" (added 2026-10-18, `base_template/navigation.py`).
- **API** `GET/POST /api/v1/working-days`, `GET /working-days/{id}`,
  `POST /working-days/{id}/cancel` (CHANGELOG).
- Tests: `scheduling/tests_working_day.py` (22), `api.tests.test_shifts`.
- Deploy: pull, `migrate`, restart. No recalculation needed.

### Device user lists kept as rows (speed, phase 1) — 2026-10-18

Measured on a copy of the live database (2026-10-17): the Device users page
took 10.3 s, then 10.3 s again for its table, on Shed 1 (Male); the Employees
list 2.3 s and an employee's page up to 4.7 s. Cause: `build_roster` and
`_removed_pins` worked the user list out on every view from every upload the
device ever sent. A device re-sends its whole user table (names, templates,
photos): 4,644 uploads, 195 MB, searched about ten times per view.

- **`devices.DeviceUser`** (one row per device and number: name, card,
  privilege, group/tz, template counts, photo, last seen in a 3.x list, the
  list it was in) and **`devices.DeviceUserSync`** (per device: last upload
  applied, latest "Refresh user list" answer). Migration `devices.0011`.
- **`devices/services/device_users.py`**: each upload is applied once, when
  it arrives (`ingest` → `record_message`, best effort); readers call
  `sync`, which applies anything after the last upload applied (so nothing is
  lost if an upload was stored without it), and builds a device from all of
  its uploads the first time. Same rules as before: newest fields win, each
  template counted once, photo, removed = not in the latest complete list.
- `build_roster` and `_removed_pins` read the rows; every caller (Device
  users page, Employees list badges, employee page, mapping, API) is
  unchanged. The old way stays as `roster_from_messages` for checking.
- **`manage.py rebuild_device_users [--device ID] [--check]`**: rebuild from
  the stored uploads; `--check` compares with the old way.
- Live copy: all 6 devices "same as before"; Device users 0.2–0.5 s (was
  10.3 + 10.3 s), Employees list 0.39 s (2.3 s), employee page 0.45 s (up to
  4.7 s). Tests: `devices/tests_device_users.py` (10); devices + device API
  461 OK.
- Deploy: pull, `migrate`, restart, then once
  `python manage.py rebuild_device_users` (about 2 s on the live data; without
  it each device is built on its first view). No `.env` change.

### Lists load once and the page stops jumping (speed, phase 2) — 2026-10-18

Measured in the browser on the live copy (Device users, Shed 1 Male): CLS
1.15 from two jumps - the narrow-screen sidebar drawn full-width until
`navigation.js` ran (0.82), and the table redrawn when its second request
answered (0.33); every server table asked again for the first page the server
had already drawn into the HTML.

- `base.html`: a one-line script in `<head>` sets `navigation-ready` and
  `tables-js` before the first paint (no CSP on the site; no inline-script
  rule broken).
- `table_pagination.html`: the no-script pager carries
  `data-server-table-for`, `data-total` and `data-filtered`.
- `tables.js`: `deferLoading` with those counts - the first page is the
  server's HTML rows; paging, search and sort still ask the server, one page
  at a time. An empty kept page says "No results for these filters." If
  DataTables did not load, `tables-js` is removed and the counted HTML pager
  shows again.
- `vendor-controls.css`: with `tables-js`, the no-script pager and
  `.server-table-empty` notes stay hidden; a table not yet started keeps 61px
  above and below for DataTables' rows.
- After: CLS 0.000 and no second request on Device users, Shifts (three named
  lists) and Working days; page 2 starts at SL 26; search asks the server.
- Not done, on purpose: the employee page's 27 membership lookups (about
  10-20 ms of 0.45 s; most of the rest is building its edit forms) - caching
  permission checks is not worth the risk for that.
- Test: `base_template.tests_tables` (the counts on the page). No `.env`
  change.

### Safer page addresses (phase 3) — 2026-10-18

The senior changed `/organization/employees/268/` to `269` and saw the next
person. Checked on the live copy: only the company's own owner and
administrator could (others: 403, other companies: 403), so access was
enforced - but the plain number let anyone allowed in count the people and
try the next one, and a 403 confirmed a number existed elsewhere.

- **Random ids for employee pages**: the 23 `organization` employee routes
  use `<employee:pk>` (`organization/converters.py`): the address carries
  `Employee.public_id`, the view still gets the employee's id as `pk` (no
  view changed). `/organization/employees/269/` is now 404. Links built from
  `employee.pk` still work (one lookup each); lists pass `public_id` directly
  (Employees list, Device users, employee page, leave balances, LFA claim).
- **"Not found", not "refused"**: `common.exceptions.NotInThisCompany` (a
  `PermissionDenied`) replaces the 41 "… not found in this company."
  refusals; `common.middleware.NotFoundOutsideCompany` answers it 404 on the
  panel. The API is unchanged (its handler still answers as before).
- **Address sweep** `base_template/tests_address_sweep.py`: another
  company's administrator opens every panel page whose address has an id
  (264 tries; pages added later are included automatically) with the first
  company's ids - its names never appear and nothing crashes. Plain number
  404; another company's employee 404.
- Not changed: API ids (documented integers, behind login, scopes and the
  same checks); other pages' numeric ids (branches, departments, leave…) -
  the sweep covers them, random ids for them can follow the same converter.
- No migration, no `.env` change.

### Old device uploads pruned (phase 4) — 2026-10-18

Built, not run on live: deleting stored uploads needs the senior's go-ahead.

- `devices/services/message_prune.py`: an upload is kept while anything in
  it is still the newest of its kind (each number's user row and latest 3.x
  user line, each template, each photo, every part of the latest "Refresh user
  list" answer), or it has punches, a line not understood, or no user lines
  at all. The rest are full copies.
- `manage.py prune_device_messages` - counts only; `--check` deletes inside a
  transaction, rebuilds each device's user list from what is left, compares
  with the list before, then undoes; `--apply` deletes (a device whose list
  would change is left as it was). `--device ID` for one device.
- Live copy (2026-10-18): 5,306 of 10,896 user uploads are copies, 288 MB of
  the 310 MB of stored text; `--check` - all 6 devices' lists unchanged,
  nothing deleted.
- Deploy: needs phase 1 deployed first (`DeviceUser`). Then, with the
  senior's OK: `python manage.py prune_device_messages --check`, then
  `--apply`, then in a quiet hour `VACUUM FULL devices_devicemessage` (locks
  the table while it runs) to give the space back to the disk; take a
  database backup first. The Messages page will list fewer uploads.
- Tests: `devices/tests_message_prune.py` (5). No migration, no `.env` change.

### Inventory Phase 0: decisions pack and Excel templates — 2026-10-15

First step of the Store & Inventory module ([inventory/00-PLAN.md](inventory/00-PLAN.md)).
No code, no migrations; documents for the client meeting only.

- [inventory/01-PHASE-0-DECISIONS.md](inventory/01-PHASE-0-DECISIONS.md): the
  meeting pack. Each open decision (D2 valuation, D3/D4 labels and hardware,
  D8 QC/batches/expiry, D9 month-end, D12 VAT/invoices/numbering year, the
  approval chains, AI channels and the 5 managers, opening stock date) has a
  recommendation, an answer line and the phase that needs it; sign-off table
  for the client and the senior.
- Six Excel templates in `docs/inventory/templates/` (stores + bins, items +
  pack units, suppliers, customers, BOMs, opening stock), built by
  `docs/scripts/build_inventory_templates.py`: a How to fill sheet, an
  Example sheet and the sheet to fill, with dropdowns and number/date checks.
  The headings are the contract for the Phase 1 importers.
- Phase 1 may start on the recommendations; only D2 (average per company or
  per store) shapes a table, and the cost table will hold both.

**Next:** send the templates and hold the meeting; Phase 1 (apps, masters,
stock ledger and posting service) when the senior says go.

### Inventory Phase 1: foundation, masters, stock ledger, opening stock — 2026-10-15

Store & Inventory, Phase 1 of [inventory/00-PLAN.md](inventory/00-PLAN.md);
details in [inventory/02-PHASE-1.md](inventory/02-PHASE-1.md).

- New apps `inventory`, `purchasing` (Supplier), `sales` (Customer),
  `production` (empty shell); 17 tables. Feature `inventory` ("Store &
  Inventory", `tenants.0008`), off for every company until root enables it.
- **Posting service** (`inventory/posting.py`): the only writer of the
  immutable `StockMove` ledger and the locked `StockBalance`; no negative
  stock, no issue from quarantined/expired batches, reserved stock kept,
  closed months refused, moving weighted average (per company or per store),
  reversal by counter-moves, per-type yearly numbering, nightly
  `check_stock`.
- Masters with server-side tables, Add/Edit in modals, deactivate behind a
  confirmation: units (+ standard units), categories, items (+ pack units,
  item page with stock card), stores, bins, suppliers, customers, settings.
- Opening stock: draft → post → reverse; Excel import of the Phase 0
  templates for stores+bins, items+packs, suppliers, customers and opening
  stock (preview, then all-or-nothing confirm; existing codes skipped).
- Nine `inventory.*` branch permissions, offered (Access page, API) only with
  the module; inventory pages open to Employee logins given access.
- Menu "Inventory" via `base_template/navigation.py`; new icon in
  `navigation_icon.html` (Ajay to review; `sidebar.html` untouched).
- Tests: 42 in `inventory` (posting rules, every form POSTed, gates, the
  whole done-when flow from the templates).

**Deploy:** pull, migrate, collectstatic, restart. Nothing changes for a
company until root enables Store & Inventory.

### Inventory Phase 2: barcodes, labels and scanning — 2026-10-15

Details in [inventory/03-PHASE-2.md](inventory/03-PHASE-2.md).

- Labels for items (EAN-13 or Code 128), batches and packages (QR + Code 128,
  optional GS1-128) and bins, as PDFs one page per label in the chosen sizes
  (50×25 / 40×30 / 60×40 and 100×50 / 100×75 / 75×50 mm). Codes
  `P|B|L<company id>-000001`.
- Label register: print, reprint (reason required, logged), void (a void label's
  scan is refused). Print buttons on the item page, Bins, Stores and posted
  opening stock lines; package labels for N packages of a quantity.
- One lookup for every scan (our QR, GS1-128 in every scanner form, label
  codes, product and pack barcodes, item codes) and the Scan page with a scan
  box for keyboard scanners (queued) and phone cameras (html5-qrcode).
- Proven in software: labels rendered at 203 dpi and read back by zxing-cpp
  resolve to the right item, batch, expiry and quantity (test runs where the
  decoder is installed). **Still to do on site:** the client's printer,
  scanner and a phone on the live https:// address.
- Tables `inventory_barcode_label`, `inventory_label_print`; label settings on
  `inventory_settings` (`inventory.0002_labels`). Tests: 62 in `inventory`.

**Deploy:** pull, migrate, collectstatic, restart.

### Inventory Phase 3: purchase — requisition, order, GRN, QC, return — 2026-10-15

Details in [inventory/04-PHASE-3.md](inventory/04-PHASE-3.md).

- Purchase requisitions (approve / reject), purchase orders (from approved
  requisition lines or direct; discount, VAT; approve / send back / cancel /
  close; A4 PDF and email to the supplier through the company's mail account).
- Goods receipts against orders (partial, filled from the open quantities) or
  direct: refused-at-the-gate quantities, batch numbers made when empty,
  expiry from shelf life, GS1 scan fills a line; posting moves stock at cost
  (average updated), updates the order, and makes one label per package.
- QC: items needing it arrive in quarantine; pass releases, fail blocks.
  Purchase returns go out at the receipt's cost (average un-blends exactly).
- Five `purchase.*` permissions (module-gated); own submissions are approved
  by someone else unless owner/admin. Purchase menu.
- Tests: `purchasing` 13 (the done-when flow through services and pages).
  Average cost in the flow: 125 → 131.4286 → 125 after the return.

**Deploy:** pull, migrate, collectstatic, restart.

### Inventory Phase 4: store operations — 2026-10-15

Details in [inventory/05-PHASE-4.md](inventory/05-PHASE-4.md).

- Store requisitions (approve with the new `inventory.issue_approve`), store
  issues (first expiry first, split across batches; a later batch needs a
  reason; scan package labels; labels used up), material returns (at the
  issue's cost; damaged to the Rejected store), transfers (dispatch → in
  transit → receive; shortages written off with a reason; per-store cost
  carried), stock adjustments (approved by someone else; new batches for
  found stock), blind stock counts (frozen quantities, scan or type, "Not
  found = 0"; approval posts the differences as an adjustment).
- Posting service: nothing is issued, used or delivered from quarantine,
  rejected or in-transit stores; reversals apply incoming moves first.
- Tests: 17 more in `inventory` (services and pages); the done-when rules
  each covered.

**Deploy:** pull, migrate, collectstatic, restart; grant "Approve store
requisitions" on the Access page.

### Inventory Phase 5: production and BOM — 2026-10-15

Details in [inventory/06-PHASE-5.md](inventory/06-PHASE-5.md).

- BOMs in versions (draft → active; a new version copies the materials and
  archives the old one on activation).
- Production orders: planned, released by someone else, materials used
  (planned quantities with scrap, first expiry first, scan labels; unused
  material returned at its cost), output posted once at the end: a new
  finished-goods batch (expiry from shelf life, QC quarantine when needed,
  one label per package) at materials ÷ good quantity; rejects recorded as
  wastage. Planned vs used per order; production report of completed runs.
- Three `production.*` permissions; Production menu.
- Tests: `production` 12 (the done-when run: 16,357 ÷ 990 = 16.5222 a bottle).

**Deploy:** pull, migrate, collectstatic, restart.

### Inventory Phase 6: sales — order, reserve, deliver, invoice, return — 2026-10-15

Details in [inventory/07-PHASE-6.md](inventory/07-PHASE-6.md).

- Price lists by customer group (from-quantity prices; item sale price as
  fallback). Sales orders: confirmed by someone else, reserving usable stock
  first expiry first per order line; credit-limit warning (confirm with a
  reason); reserve again; cancel/close free the reservation.
- Delivery challans drafted from the reservation or by scanning cartons,
  never taking another order's reservation; posting releases it; challan
  PDF; reversal re-reserves. Invoices: one per delivery, exactly what was
  delivered at the order's prices (draft → issued → paid), invoice PDF.
  Sales returns at the delivery's cost (damaged to Rejected).
- Four `sales.*` permissions; any sales role may view sales pages. Sales menu.
- Tests: `sales` 13 (the done-when flow: 3,795 invoiced for 150 delivered).

**Deploy:** pull, migrate, collectstatic, restart.

### Inventory Phase 7: valuation, monitoring and reports — 2026-10-15

Details in [inventory/08-PHASE-7.md](inventory/08-PHASE-7.md).

- Inventory dashboard: value by type and store, low stock, expiring and
  expired batches, quarantine, the work waiting, today's production and sales.
- 14 reports with Excel and PDF downloads (stock on hand, item card,
  movement, valuation at any date, batch and expiry, aging, slow-moving,
  reorder, consumption by department, purchase and GRN registers,
  production yield, sales register, customer and item sales). Values only
  for those who see stock costs.
- Valuation read from the stock ledger: any past day equals what the
  balances held that evening; back-dated entries change only their days on.
- Month-end close (refused while documents in the month wait or the stock
  check finds differences; reopen with a reason). Morning reorder and expiry
  alert by email (`stock_alerts`), addresses in Inventory settings.
- Tests: `inventory.tests_reports` 15 (the done-when: 21,887.50 at 12 Sep).

**Deploy:** pull, migrate, collectstatic, restart; alert addresses in
Inventory settings; the `inventory_alerts` and `inventory_check` timers.

### Inventory Phase 8: mixed-store sales orders and the AI sales order assistant — 2026-10-17

Details in [inventory/09-PHASE-8.md](inventory/09-PHASE-8.md).

- Sales order lines each have their own store (juice from finished goods,
  sugar from the raw material store, one order); one delivery challan per
  store; existing orders keep their order's store.
- AI order assistant (`ai_assistant`), off until the client's written
  consent is recorded: the order inbox (IMAP) and pasted WhatsApp text are
  read by Claude into strict JSON; our code matches customer, items, units
  and stores, prices from our price lists, and makes a draft sales order
  with problems listed (stock, credit, repeats, unsure matches). A person
  reviews (matched words remembered as aliases) and confirms; the managers
  get the order summary. Daily and weekly reports with figures from the ERP
  and a short AI paragraph. Every AI call logged with cost; daily limit;
  key and inbox password encrypted.
- Tests: `ai_assistant` 12 (fake Claude and inbox), `sales` mixed-store 4.

**Deploy:** pull, `pip install -r requirements.txt` (new: anthropic), migrate,
collectstatic, restart; the `ai_inbox`, `ai_report_daily` and
`ai_report_weekly` timers; settings with the client (consent, key, inbox,
managers).

### Inventory Phase 9: the Store & Inventory API — 2026-10-17

Details in [inventory/10-PHASE-9.md](inventory/10-PHASE-9.md); client guide
[api/130-inventory.md](api/130-inventory.md).

- 205 new API endpoints (508 in all) under Store & inventory, Purchase,
  Production and Sales: masters, stock, ledger, batches, label lookup, every
  store / purchase / production / sales document with its lines, scans and
  actions, the 14 inventory reports (data, Excel, PDF), the dashboard and
  month-end close.
- `POST /api/v1/sales/intake`: orders from the client's other systems (by
  code, or text for the AI inbox), never taken twice.
- Built from the panels' own forms and services (one spec per document kind),
  one response shape for every document; new API key scopes.
- Tests: `api.tests.test_inventory` 12; the documentation test covers every
  new endpoint and field.

**Deploy:** pull, collectstatic, restart; API keys with the new scopes.

### Inventory Phase 10: go-live tools and runbook — 2026-10-17

Details in [inventory/11-GO-LIVE.md](inventory/11-GO-LIVE.md); training
sheets in [inventory/training/](inventory/training/).

- Inventory → Go-live: the readiness checklist (decisions, masters, people
  and permissions with someone to approve, opening stock and its labels, the
  ledger, mail and alerts), each item linking to where it is fixed; the same
  as `python manage.py golive_check --company ID` (exit 1 while anything
  must be fixed).
- Count sheets per store (Excel in the opening stock import's own layout,
  or PDF): count, fill in, import; rows without a quantity are skipped as
  not counted.
- Opening stock → Print all labels (a label per batch, per item without
  batches).
- Parallel run: upload the old system's stock list and see every item and
  store that differs (or download it as Excel).
- The go-live runbook (timeline, count day, parallel run, switch criteria,
  rollback, hypercare) and one training sheet per role.
- Tests: `inventory.tests_golive` 5.

**Deploy:** pull, collectstatic, restart. The go-live itself is on site with
the client, following the runbook.

### Daily list: Today and Yesterday — 2026-10-24

Item 1 of [payroll-periods/00-PLAN.md](payroll-periods/00-PLAN.md) (the plan
for salary periods, weekly pay, facilities and two attendance items; the
senior took its defaults for every decision, 2026-10-24).

- Attendance → Daily list and Late entries: **Today** and **Yesterday**
  buttons next to the date filters (`attendance/views.py` `_quick_days`):
  that one day in the company's time, keeping the branch, department,
  employee and status filters; the one shown is marked.
- Tests: `attendance/tests_quick_days.py` (4). No migration, no `.env` change.

### Salary month from the settings, and weekly pay groups — 2026-10-24

Items 3 and 4 of [payroll-periods/00-PLAN.md](payroll-periods/00-PLAN.md),
branch `feature/salary-periods`. The plan's "How 3 and 4 were built" lists
the code.

- **Salary month** (Salary settings → Salary month): starts on day 1–28 from
  a chosen month. Day 26: "October" is 26 Sep – 25 Oct, named after the month
  it ends in. The first month after a change is a shorter changeover month
  paid basic × its days ÷ its calendar month's days. A change only applies
  from a month with no salary run and no bonus, deduction or LFA line. The
  Salary page says what the month covers and marks a month not yet over as a
  preview.
- **Weekly pay groups** (Salary settings → Pay groups): add a group (e.g.
  Weekly workers, weeks Saturday to Friday); put a department or one person
  in it from the first day of a week (never inside a finalised salary). On
  the Salary page choose **Paid** (Monthly staff or the group) and the
  **Week**: Generate, Submit, Approve and Undo work as for a month. A week
  pays the daily or hourly rate for the days in the group. Allowances and
  recurring deductions come in the last week ending in the month. Somebody on
  a monthly salary stays Monthly staff. A finalised week locks attendance
  only for that week's people.
- Not done: the API salary endpoints still show the Monthly staff's month
  only.
- Migrations: `payroll` 0013 (`SalaryCycle`), 0014 (`PayGroup`,
  `PayGroupMember`, `PayrollRun.pay_group`). No `.env` change. A company with
  no salary-month change and no pay group sees no difference.
- Tests: `payroll/tests_salary_periods.py` (11), `payroll/tests_weekly.py` (10).

**Deploy:** pull, migrate, collectstatic, restart.

### Pay groups get their own page — 2026-10-25

The senior could not use the Pay groups card on Salary settings: both pickers
could be filled, nothing listed what was saved, "From" was a blank date that
was then refused, and a refused save reloaded at the top of a long page with
the reason far below. Branch `feature/pay-groups-page`.

- **Salary → Pay groups** (`payroll/paygroup_views.py`, sidebar item, a button
  on the Salary page; Salary settings keeps a card that links to it). One card
  per group: its week (e.g. "Weekly, Monday to Sunday", "This week: …") and a
  table of who is in it, with an empty-state line.
- Every change is a modal (the employee profile's pattern): **Add pay group**,
  **Add people** (Whole department / One person, one picker shown; the server
  reads only the chosen one), **Keep one person monthly**, **Edit** (rename;
  the week start only while the group is unused), **Back to monthly** / **Weekly
  again** per row (choosing the row's own start removes it). A refused save
  opens its modal again with the reason.
- Start days are a list (`paygroups.start_days`): the group's week starts from
  4 weeks back to 8 ahead, this week chosen (or the first open week), weeks
  inside a finalised salary left out.
- Tests: `payroll/tests_weekly.py` (16). No migration, no `.env` change.
- Other pages that stack several forms on one page, to check for the same
  hidden-error problem: Salary settings (salary month, rules, general),
  Edit employee (`employee_edit.html`), Webhooks settings, Access for a
  person, Mail settings, AI assistant settings.

### Inventory: valid choices, a page per item type, the recipe on the product — 2026-10-26

The senior found the inventory forms hard to use: Unit, Category and Batch
lists offered choices that saving then refused; one Items page with a long
form for every type; the recipe (BOM) on a page of its own with versions to
activate; production orders with boxes nobody needed. Branch
`feature/inventory-validation`.

- **Lists follow the field they depend on** (`inventory/forms.py`
  `CompanyForm.link_choices`, `base_template/js/forms.js` `follow`): Unit offers
  only the item's base unit and packs (chosen and hidden when it is the only
  one); Batch only the item's batches; Bin only the store's; Category only the
  item type's. Batch, supplier batch, manufacture and expiry boxes show only
  for an item that keeps batches (`BATCH_ENTRY`, `data-item-needs`). Ticking
  "Has an expiry date" ticks "Keeps batches" (`data-ticks`).
- **"This or that" forms ask first** (`CompanyForm.EITHER`): issues, receipts and
  returns show a choice (e.g. From a requisition / Direct) and only that side's
  fields; the hidden side is ignored and the "choose one" message is at the top.
- **One page per item type** (`inventory/views.py`): Raw materials, Packaging,
  Finished goods, Spare parts, General items (`/inventory/raw-materials/` ...),
  plus All items. The page sets the type; the Add form shows the main fields and
  folds the rest under "More details (optional)".
- **Materials (recipe) on the finished good's page** (`production/recipes.py`,
  `production/recipe_views.py`, `production/templates/production/recipe_card.html`):
  one batch makes N; Add material offers raw materials and packaging not on it
  yet, in the material's own unit. In use as soon as it has a material; a change
  after a production order used it makes a new version (`production/boms.py`
  `_changeable`). BOMs left the menu (the pages still open).
- **Production orders in the menu, fewer boxes** (`production/forms.py`): no
  Unit, line or shift; the stores are chosen already; the output form folds
  batch, expiry, bin and packages. A planner who is not an owner does not see
  Release on their own order (`orders.may_release`).
- **Dates**: the date picker greys out days outside the input's `min`/`max`
  (`datepicker.js`); the opening stock manufacture date stops at the opening day.
- Wording: expiry help and errors say the manufacture date is needed for the
  shelf life to work; "Recipe v1" instead of "BOM v1"; page anchors land below
  the sticky top bar (`shell.css`).
- Tests: `inventory/tests_follow.py`, `production/tests_recipes.py`, and updates
  in `inventory/tests_pages.py`, `production/tests_flow.py`,
  `production/tests_pages.py`. Tutorial rebuilt (Steps 6, 13, new 14).
- Checked in the browser on a test copy: Add raw material, the recipe card,
  opening stock (unit and batch boxes following the item, the date limit),
  plan → release → use materials → post output → Stock on hand.

Same day, after the senior's review:
- **Delete** on item rows and the item page for an item whose stock never moved
  (`masters.delete_item`); stock, a recipe it is on, production orders or any
  document stop it with the reason. Pack units and an unused recipe go with it.
- **Add material → "A new raw material or packaging item"** makes the item and
  puts it on the recipe in one step; a refused form opens again with what was
  written (`production/recipe_views.py`).
- **No version on screen**: the recipe card and the order header no longer show
  one (still kept underneath, so past orders keep what they were planned with).
- **Data tables**: `tables.js` `data-local-table` gives short lists SL, Show N,
  search, sortable headers and pages; on the 32 document and detail tables of
  inventory, production, purchasing and sales. DataTables now loads on every page.

**Deploy:** pull, collectstatic, restart. No migration.

### Attendance → Fix setup: the one-time fix for people added from a device — 2026-10-26

People added with "Add as employees" landed in their branch's Unassigned
department and designation (no shift, so attendance wrote no days), some were
never put on the branch's other devices, and their scans from before the link
stayed refused as "unknown employee". Branch `fix/attendance-setup`.

- **Attendance → Fix setup** (owner / company admin; `attendance/setup_fix_views.py`,
  `devices/services/setup_fix.py`): one data table of everyone with a problem
  (Unassigned department, No shift, Not on every device), filters by branch and
  problem with counts, tick boxes.
- **1. Set department**: branch → department → designation for the ticked people
  or everyone in the list. It *corrects* the current placement (attendance reads
  the placement of each day, so a transfer from today would not fix past days),
  audited as `employee.placement_corrected`, then recalculates them from the
  chosen salary month's first day. Unassigned is not offered.
- **2. Send to devices**: every device of their branch (`mapping.send_employees`).
- **3. Re-check refused scans**: `recheck_punches` from a salary month's first
  day; the days of scans that now count are recalculated.
- The three slow steps run in the background (`SetupFixJob`, like
  `DeviceLoadJob`); the page shows the job and refreshes until it is done, with
  a table of who could not be done and why. Only salary months not yet posted
  are offered.
- Tests: `devices/tests_setup_fix.py` (10). Checked in the browser on a test copy
  with the jobs in the background.

- **Missing days** (2026-10-27): for people set up correctly now whose first days
  are missing. People added from a device had their placement, salary, own shift
  and device links start on the day they were added, so earlier scans were refused
  and those days had no placement. For chosen people (or a department) and a salary
  month start: the first of each record starts from that day (when later; one held
  by someone else is said, not moved), joining date too; refused scans re-checked;
  attendance rebuilt; a table per person of days still absent, linked to the month
  edit page to mark worked days by hand. `setup_fix.move_start_back`.

**Deploy:** pull, migrate (devices 0012 and 0013), collectstatic, restart.

### Inventory redesign, phase 3: production switch, buy/make, pack prices, stock to keep — 2026-10-27

Plan: docs/inventory/PRODUCTION_PLAN.md §15. Phases 1-2 (layout pieces, screens on
sample data at /inventory/preview/) were merged before this.

- **Production is its own module** (tenants 0009): needs Store & Inventory; its three
  permissions move to it; production pages answer "Production is not enabled" without it
  (`production/gate.py`); the menu hides Production, Raw materials and Packaging
  (`item(module=...)`). Every company with Inventory on gets Production on, so nothing
  changes for them.
- **How you get it** on items (`Item.sourcing`: buy / make / both; only a finished good is
  made). Finished goods with a recipe became "make" (inventory 0005). The recipe card and
  production planning are for made products only; a recipe for a bought one is refused.
- **A sale price per pack** (`ItemUom.sale_price`): sales use it before price × pack size.
- **Stock to keep** as a quantity (`min_stock`) or days of sales (`keep_by`, `keep_days`,
  `inventory/keep.py`: 30-day average of deliveries less returns); the reorder report and
  the morning email use it.
- Tests: `inventory/tests_phase3.py` (9) and the apps touched. Full suite: after all phases.

**Deploy:** pull, migrate (tenants 0009, inventory 0005), collectstatic, restart.

### Inventory redesign, phase 4: Materials and Products on real records — 2026-10-27

Plan: docs/inventory/PRODUCTION_PLAN.md §15 phase 4 (and 1.5, the menu in work order).
The screens approved on sample data are now real pages:

- **Start here** `/inventory/start/` (`inventory/hub.py` `checklist`): tiles (materials and
  products low or out, value in stock, set-up steps) and the checklist from the company's
  own records - stores, materials, products, recipes, stock in, first production, first
  sale, below stock to keep - each a link; a trading company sees no production steps. The
  Next step box is the first step not done.
- **Materials** `/inventory/materials/` (Production only) and **Products**
  `/inventory/products/`: server tables (SL, search, pages) with stock in the stores the
  person sees, stock to keep, value, status chip (OK / Low / Out); products also how you
  get it, price, cost and margin (money only with "See costs"). Filters: category, store,
  status.
- **Add / Edit / Delete save with fetch** (`inventory/hub_forms.py`, `hub_views.py`): the
  answer above the Save button, wrong boxes red. A code is suggested when left empty
  (RM-0003); the unit is asked once and shown beside every quantity; the bigger unit
  (1 bag = 50 kg, 1 carton = 24 at its own price) is on the Add form. Delete for an item
  that never moved, else Deactivate. Pack add/remove, delete and status answer fetch too.
- **Material page**: stock by store and batch, used in, units, Next step.
- **Product hub**: cost, price, margin, in stock (also in its biggest unit), sold in the
  last 30 days and per day; recipe with what is in stock and how many batches it is enough
  for (editing it stays on the item page until phase 5); stock by store and batch;
  productions or purchases; units and prices; Next step.
- **Menu**: Start here, Materials, Products first; Raw materials / Packaging / Finished
  goods leave the menu (their pages still open). The BOM list goes to Products.
- Tests: `inventory/tests_phase4.py` (17) and the apps touched. Full suite: after all phases.

**Deploy:** pull, collectstatic, restart (no migration).

### Inventory redesign, phase 5: recipe and cost — 2026-10-27

Plan: docs/inventory/PRODUCTION_PLAN.md §7.3, §7.4, §15 phase 5.

- **The recipe is on the product's page** (`inventory/hub/_recipe.html`): one batch makes N;
  Add material (one already added, a new one made right there, or a product made here);
  Batch size; Remove - all save with fetch (`production/recipe_views.py` answers fetch and
  goes back to the product). Each line shows its cost, what is in stock and how many batches
  it is enough for; a switched-off material is marked "Switched off: replace it". The old
  card on the item page is gone (it points to the product); `recipe_card.html` removed.
- **Cost rates** `/production/cost-rates/` (`production.CostRate`, migration production 0002):
  people or machine, Tk per hour; add, edit, switch off with fetch. A rate a product uses
  keeps its kind. A new rate counts from then on.
- **Cost of one batch** (`production.CostLine`, `production/costing.py`): people × hours ×
  rate, machine hours × rate, a fixed amount, or a % of the materials; only the boxes the
  chosen way needs are shown and kept. Materials = recipe × average cost, wastage included;
  a material with no cost yet is named. Total, per unit, per pack, margin.
- **Expected cost** is the product's cost per unit on its page and on the Products list (made
  products with a full sheet); otherwise the stock's average.
- **Semi-finished**: a product made here can go into another's recipe; a loop is refused;
  with none in stock it costs what making it costs.
- Branch access: Start here, Materials, Products and their pages open to "View stock"; item
  saving to "Set up items"; cost rates and costs to "Set up BOMs (recipes)" - a store keeper
  given access now finds the new pages (`access_control/page_access.py`).
- Tests: `inventory/tests_phase5.py` (14) and the apps touched. Full suite: after all phases.

**Deploy:** pull, migrate (production 0002), collectstatic, restart.

### Inventory redesign, phase 6: planning a production — 2026-10-27

Plan: docs/inventory/PRODUCTION_PLAN.md §8.1, §8.2, §11 (1-7, 26); §15 phase 6.

- **How many to make** (`production/planning.py` `suggest`): stock to keep − in stock −
  what open productions will make, in whole batches, capped by what the materials allow.
  A card on the product page says it and links to the plan ("Make 2 batches").
- **Plan page** `/production/products/<id>/make/` (`production/plan_views.py`,
  `inventory/hub/plan.html`): batches, date, store the products go into. The materials
  table redraws as these change: needed (wastage included, rounded up to the unit),
  usable in the branch, taken from which stores, enough / short.
- **Where from**: every usable store of the output store's branch - the material's usual
  store first, then the others, first expiry first inside each. Expired batches, batches
  waiting for QC, and quarantine / rejected / transit stores are not counted; another
  branch's stock is not taken.
- **Short**: red, with the most batches the materials allow, **Make fewer** (sets it) and
  **Buy the rest** (a draft purchase requisition for exactly what is missing, rounded up to
  the unit). A product made here that is short offers **Make it first**. Other open
  productions needing the same material are named. A short plan can be saved.
- **Plan it** creates the production (planned quantity = whole batches; materials store =
  the store most materials come from until Start takes from several, phase 7); a date in a
  closed month is refused.
- Tests: `inventory/tests_phase6.py` (11) and the apps touched. Full suite: after all phases.

**Deploy:** pull, collectstatic, restart (no migration).

### Inventory redesign, phase 7: Start and Finish — 2026-10-27

Plan: docs/inventory/PRODUCTION_PLAN.md §8.3-8.6, §11; §15 phase 7. Service
`production/making.py`; pages `production/run_views.py` (`/production/runs/`, one
production at `/production/runs/<id>/`), templates `inventory/hub/runs.html`, `run.html`.

- **Start** (7.1): the store lines come from the plan (every usable store of the branch,
  usual store first, first expiry first); the store keeper changes a quantity only if a store
  gave more or less; more than 5 % over needs a reason; refused while short. One material use
  per store (`Consumption.warehouse`), posted at once; the expected cost per unit is kept.
- **Finish** (7.2-7.4): good and damaged; into one store or split (`OutputPart`, must add up);
  the day's other costs filled from the cost sheet × batches and editable (`OrderCost`);
  leftovers back to the store and batch they came from at the cost used, or wasted with a
  reason (`Leftover`); good below 90 % / above 105 % needs a reason; 0 good = **Failed**
  (reason, cost a loss). Unit cost = (materials used + other costs) ÷ good; the new batch is
  valued at it; the page shows expected against actual.
- **Batch per mix** (7.6): product switch "New batch number for every batch made"
  (`Item.batch_per_mix`, inventory 0006): one batch per mix, the good shared over them, one
  store only.
- **Reverse** (7.5, reason) while nothing made was sold, moved or used; **Cancel after Start**
  returns every material. QC pass / fail covers every batch made.
- Statuses read Planned → Started → Finished (+ Failed, Reversed, Cancelled). Old production
  orders still open on their old page. The menu's Make and the flow bar go to the new list.
- Tests: `inventory/tests_phase7.py` (15) and the apps touched. Full suite: after all phases.

**Deploy:** pull, migrate (production 0003, inventory 0006), collectstatic, restart.

### Inventory redesign, phase 8: warranty — 2026-10-27

Plan: docs/inventory/PRODUCTION_PLAN.md §10; §15 phase 8. Service `inventory/warranty.py`,
page `inventory/warranty_views.py` (`/inventory/warranty/`), template `inventory/hub/warranty.html`.

- **Company switch** (8.1): Inventory settings → Warranty (`InventorySettings.warranty_on`,
  off by default). Off: no warranty box on any item, no menu entry, no flow-bar step; the page
  says it is off (owner/admin get the settings link).
- **Per item**: Warranty (months) and "A serial number for each unit" (`Item.warranty_months`,
  `serial_numbers`) on the product and material forms. A product's warranty runs from delivery;
  a material's (the supplier's) from receipt.
- **Serial numbers** (8.2): one per unit made when a production finishes (batch number + running
  number; removed again if it is reversed); "Serial numbers in" for units received; "Serial
  numbers out" scans them against a delivery (each in stock, on the delivery, no more than
  delivered) - the customer and date are kept; labels as a PDF per item or per production.
- **Claims** (8.3): by serial (looked up as you type: covered until / out of warranty since) or
  by item and delivery date; replace / repair (cost) / refund (amount) / refuse (reason);
  covering one out of warranty needs a reason; the faulty unit can go into a store (its own
  blocked batch), the new unit leaves one (first expiry first); a unit replaced or refunded once
  is not claimed again. Claims list, and this year's claims by item with the commonest problems.
- New permission "Record warranty claims and serial numbers" (`inventory.warranty`).
- Tests: `inventory/tests_phase8.py` (12) and the apps touched. Full suite: after all phases.

**Deploy:** pull, migrate (inventory 0007), collectstatic, restart.

### Inventory redesign, phase 9 part 1: reports, data conversion, table look — 2026-10-28

Plan: docs/inventory/PRODUCTION_PLAN.md §13; §15 phase 9 (9.1, 9.2) and 1.2.

- **Reports** (9.1, `inventory/reports.py`, same filters / server table / Excel / PDF as the
  others, under Inventory reports → Production): **Production cost** (materials, other costs,
  total, cost per unit against expected, % over), **Material use** (per material and store:
  out at Start, back at Finish, used, of it wasted, cost), **Waste and failed productions**
  (wasted material, damaged output, failed productions with reason and loss), **Shortages**
  (planned productions that cannot start, each material short now). Stock value, expiry and
  reorder were there already.
- **Conversion** (9.2, migration production 0004, runs once at deploy, safe to repeat): old
  material uses get their store; old outputs record the store they went into; old finished
  productions get other costs 0. A company with exactly one active price list gets its prices
  onto products where none is set (base unit → sale price, pack → pack price); with several
  lists nothing is guessed.
- **Table look** (1.2, `ui.css`, `.ui-page` only): plain-case headers, action-blue current
  page and focus, soft blue row hover, quiet SL column, filter row padding inside cards.
- Tests: `inventory/tests_phase9.py` (5) and the apps touched. Full suite: after all phases.

**Deploy:** pull, migrate (production 0004), collectstatic, restart.
Left in phase 9: 9.3 tutorial from the new screens; 9.4 Stock in, Stock, Move stock and Sell in
the new look (the flow bar opens their current pages today).

### Inventory redesign, phase 9 part 2: Stock in, Stock, Move stock, Sell — 2026-10-28

Plan: docs/inventory/PRODUCTION_PLAN.md §3, §15 9.4 (screens approved on sample data in 2.5).
Service `inventory/flows.py`, pages `inventory/flow_views.py`, templates `inventory/hub/stock_in*`,
`stock_now`, `moves`, `move_new`, `sales`, `sale_new`, `_line.html`, script
`inventory/static/inventory/js/lines.js`.

- **One screen per job**, each filling the existing document and posting it at once in one
  transaction (every check of the document still applies; a refusal keeps nothing):
  - **Stock in** `/inventory/stock-in/`: a purchase (goods receipt, received and posted), the
    first count (opening stock: posted when the person may approve, else waits), a customer
    return (good back to stock, damaged to the rejected store). The list shows all three,
    each linking to its document.
  - **Stock** `/inventory/stock/now/`: every item in stock, where it is, stock to keep, value,
    status; the batches that expire first (within the settings' warning days). The detailed
    stock-on-hand page stays one click away.
  - **Move stock** `/inventory/move/`: send from one store to another (a batch can be chosen,
    else the one expiring first); it waits in transit until the other store presses Receive.
  - **Sell** `/inventory/sell/`: customer, store, lines → the sale is confirmed and delivered
    (first expiry first), and invoiced when asked. Someone who may not confirm their own sale
    leaves it for whoever confirms. More than the store has is refused, nothing kept.
- **Lines follow their item**: the item's own units, "per <unit>" for cost / price, batch and
  expiry only for items that keep them (and not on a return), what is in the chosen store,
  the batch list of that store; "Add a line" up to 30. A refused line names its row and box.
  The product's price is only a hint on Sell: empty, the customer's price list decides.
- The flow bar, the menu (Stock in, Stock, Move stock, Sell) and every button on the new
  pages now open these screens.
- Tests: `inventory/tests_phase9b.py` (9) and the apps touched. Full suite: after all phases.

**Deploy:** pull, collectstatic, restart (no migration).
Left in phase 9: 9.3 the tutorial from the new screens; then the full suite and deploy.

### Inventory redesign, phase 9.3 and the full test run — 2026-10-28

- **Tutorial** (9.3): `docs/scripts/build_products_tutorial.py` writes
  `docs/inventory/PRODUCTS-AND-STOCK-TUTORIAL.pdf` - Start here, Materials, Products, recipe and
  cost, Stock in, Make (Plan, Start, Finish), Stock, Move stock, Sell, Warranty, reports and the
  questions people ask; every box with what to write and what it does. The training README points
  to it first.
- **Full suite** (after every phase, as asked): 2,761 tests, 1 failure -
  `api.tests.test_inventory.ProductionTests`: its fixture made the product straight through the
  service, without "How you get it", so it was a bought product, which since phase 3 cannot be
  planned. The API itself creates products through the form, which defaults to Make: the
  behaviour is right, the fixture was not (the same fix the production fixture had in phase 3).
  Fixed; the 12 API inventory tests pass.

**The redesign (phases 0-9) is complete. Deploy everything together:** pull, migrate (devices
0012/0013, tenants 0009, inventory 0005-0007, production 0002-0004), collectstatic, restart.

### Generate salary in the background, with its progress — 2026-11-01

- Generate ran inside the click: with 150+ people it took longer than a person will wait and
  with 2,000+ it would pass the server's time limit, with nothing on screen meanwhile.
- The click now writes a `GenerateJob` (payroll 0016) and returns at once
  (`payroll/generate_jobs.py`). A thread runs `generate_payroll`, which reports
  `progress(stage, done, total)`: attendance person by person (`recalculate(progress=...)`), then
  the payslips. The Salary page shows the shared progress card - "Generating August 2026", a bar,
  step 1 "Bringing attendance up to date: 640 of 2000 people", step 2 "Calculating payslips" -
  asks `payroll:generate_status` every second and reloads with the result when it has finished.
- While it runs, Generate and Submit are hidden and Submit/Approve are refused; a second click
  returns the running job. Whoever started it sees what it did (or why it stopped) once.
- A job whose thread stopped (deploy, restart) has a silent heartbeat; after 3 minutes the next
  look at the Salary page starts it again (generating replaces the draft, so this is safe).
- So the progress can be seen, the background run saves attendance days as it goes (like scans
  arriving) instead of in one transaction; days with nothing stored are written 5,000 at a time.
- The API's generate (`api/v1/payroll`) is unchanged: it still answers when done.
- Supersedes the unmerged branch `fix/fast-salary-generation` (2026-10-26), whose migration
  clashes with payroll 0015 and which showed no progress.
- Tests: `payroll/tests_generate_jobs.py` (10).

**Deploy:** pull, migrate (payroll 0016), collectstatic, restart.

### Ask: questions in the top search bar — 2026-11-02

- **What:** type a question in plain words in the top search bar ("find all the employees who
  were late today", "how much salary generated for Ajay this month", in English, Bangla or a
  mix). A name or code (one or two words) still searches employees as before; a question (three
  words or more, or ending in "?") opens `/ask/`. "Thinking…" shows while it is read.
- **How:** one Claude call (`ai_assistant.claude.ask_json`, kind "ask") gets the question, today's
  date, the company's timezone and its branch and department names, and returns only JSON: a
  search and its filters (`ask/interpret.py`). Claude never sees results, salaries or attendance,
  never writes SQL, and gets no employee names: names are matched in our code among the people the
  viewer may see. Every value it returns is checked; the understood search then lives in the
  address, so a reload, a removed chip or Change runs again without another AI call.
- **Searches** (`ask/searches.py`, read-only, each on the code its page uses, so the numbers are
  the page's): attendance days by status (late, absent, present, half day, on leave, left early,
  missing scan, inactive), attendance counts per person (most first), in the office now, on leave
  on a day or range, leave balance, overtime (approved / waiting), one person's salary (monthly
  run and weekly pay group weeks; "not generated yet" when it is not), salary totals by
  department or branch.
- **Access, in our code only:** the same rules as the pages - attendance `view_scope` /
  `now_scope`, the Leave list's scope, `overtime_scope`, `salary_month_branches` (HR and the
  auditor see no pay; a branch manager only their branches), always inside the active company.
  `/ask/` is a branch page (`access_control/page_access.py`): an Employee login opens it only once
  given a permission it answers for, and then sees only that.
- **Page:** a one-line answer, chips with how it was understood (remove one, or Change), a server
  table with links to the real pages (the day on the calendar, the payslip, the profile) and to
  the page it comes from. Several people matching a name are listed to choose from; no match says
  so. Ask off, no consent, no key, the daily limit reached, an unanswerable question or a bad AI
  answer: said plainly, then the normal employee name search.
- **Settings:** Organisation › Ask settings (owner/company admin; `ask/settings/`): its own switch
  and consent ("questions and employee names are sent to Anthropic; salaries and attendance are
  not"), the model (Claude Haiku 5.5 by default, low effort), the shared key and daily limit.
  `AiSettings` gains `ask_enabled`, `ask_consent_received`, `ask_consent_date`, `ask_model`;
  `AiCall.Kind` gains "ask". The AI order assistant keeps its own switch.
- **Files:** `ask/` (new app: interpret, searches, views, forms, templates, static), 
  `ai_assistant/models.py` + migration 0002, `ai_assistant/claude.py`, `config/settings.py`,
  `config/urls.py`, `base_template/includes/topbar.html`, `base_template/context_processors.py`,
  `base_template/navigation.py`, `access_control/page_access.py`,
  `ai_assistant/templates/ai_assistant/settings.html` (a link to Ask settings).
- **Tests:** `ask/tests.py` (32): each search per role (company admin, payroll manager, branch
  manager, HR, Employee login, auditor; HR gets no salary), both examples end to end with a fake
  client (two Ajays → asks which), Ask off / no key / no consent / limit reached / unknown / bad
  JSON / a bare name, the address checked again, settings and the top bar.

**Deploy:** pull, migrate (ai_assistant 0002), collectstatic, restart. Then, as the owner or company
admin, Organisation › Ask settings: record the client's consent, save the key if it is not saved
yet, switch Ask on.

### Inventory menu dropdowns; supplier and customer forms — 2026-11-02

- **Menu** (`base_template/navigation.py`): Units and Item categories, Stores and Bins, Suppliers,
  and Customers left the Setup dropdown for dropdowns of their own, in this order after Setup:
  **Stores & Bins**, **Categories & Units**, **Suppliers**, **Customers**. Setup keeps Start here,
  Inventory settings, Price lists and Cost rates. `sidebar.html` unchanged.
- **Add / Edit supplier** (`inventory/forms.py` `SupplierForm`): "Name" reads **Company / shop
  name**; code, company / shop name, contact person, phone number, email, address and payment terms
  must be filled. **Items supplied** is no longer on the form (a typed list of item codes confused
  people; what a supplier brings shows on its stock in). The column stays in the database, the
  Excel import and the API, so nothing saved is lost.
- **Add / Edit customer** (`CustomerForm`): **Company / shop name**, optional (someone may buy in
  their own name: left empty, the contact person's name is saved as the customer's name, so orders,
  invoices and lists still name them); code, customer type, contact person and WhatsApp number must
  be filled, the rest is optional.
- **Phone numbers** (supplier phone; customer phone and WhatsApp): Bangladeshi mobile numbers of
  11 digits (01XXXXXXXXX, `inventory.forms.bd_number`). Spaces, dashes, Bangla digits and a +880
  prefix are tidied, and the number is saved as 11 digits. The AI order assistant still recognises
  them (it compares the last 10 digits). The boxes take digits only and stop at 11, and say at once
  when the number cannot be a BD mobile number (e.g. 11 zeros, or not starting 013-019):
  `inventory/static/inventory/js/bd_phone.js`; the server checks again on save.
- **New modal** for both (`inventory/includes/party_form.html`): a title and one line under it,
  sections (Business, Contact, Terms and tax / Credit and prices, Notes), address and notes across
  the whole row, "* must be filled" beside Cancel and Add. The other master pages keep their modal.
- The required boxes are checked by the web forms; the Excel import and the API keep their own
  rules (unchanged).
- Tests: `inventory/tests_pages.py` (two new, one updated), `inventory/tests_update_list.py`
  (the menu order).

**Deploy:** pull, collectstatic, restart. No migration.

### Price lists: Edit and Delete, and Edit on each price — 2026-11-02

- **Price lists page** (`sales/price_list_list.html`): each list has **Edit** (name, from, until,
  note, in a modal) and **Delete**, beside Open.
- **A price list's page**: **Edit list** and **Delete list** at the top (with how many customers
  use it), **Add a price** (was "Set a price"), and **Edit** beside Remove on every price (item,
  unit, from quantity, price, in a modal opened filled in).
- **Rules** (`sales/orders.py`): `update_price_list`: customers name their list, so a renamed list
  moves its customers to the new name. `delete_price_list`: its prices go; orders already made
  keep their prices; its customers' list is cleared, so they get each item's own sale price.
  `update_price`: refused when the list already has a price for that item, unit and from quantity.
  All three need "Enter sales orders" and are in the audit log.
- URLs `sales:price_list_edit`, `sales:price_list_delete`, `sales:price_edit` (branch pages like
  the other sales pages; menu aliases of Price lists).
- Tests: `sales/tests_pages.py` (`test_edit_and_delete_a_price_list`,
  `test_a_deliverer_cannot_change_price_lists`).

**Deploy:** pull, restart. No migration.

### Inventory: search lists, store items, VAT, last price, materials by type — 2026-11-02

- **Search in every dropdown** (`inventory/static/inventory/js/searchable.js`, loaded by
  `inventory/_js.html`): the short fixed lists (`.js-select`) and the Stock in / Move / Sell line
  lists become Select2 with the search box always shown. A converted list (`data-bridge`) also
  fires a real `change`, so `data-show-when` and the lists that follow it keep working; a copied
  line gets its own Select2 (`window.inventorySelect2`).
- **Stock in** (`inventory/flow_views.py`, `flows.py`, `hub/stock_in_new.html`, `lines.js`):
  - what each "Where it comes from" means, under the choice (`flows.STOCK_IN_HELP`);
  - once a store is chosen the item lists offer only its items: usual store, else a store of the
    item's type (raw, packaging, finished, spare) or one with no type, or stock already there.
    Sell and Move stock: only what is in stock in that store;
  - each line's quantity × cost, the subtotal, **VAT** (% or amount, either fills the other) and
    the total to pay (`hub/_stock_in_total.html`). `GoodsReceipt.vat_rate` / `vat_amount`
    (migration `purchasing 0003_receipt_vat`), shown on the GRN. Stock stays costed before VAT;
  - the cost typed on a purchase becomes the item's expected buy price (`standard_cost`).
- **Cost of one = the last price paid** (`InventorySettings.price_cost`, default "last",
  migration `inventory 0009_price_cost`; `production.costing.last_cost` / `unit_cost`): prices,
  margins, below-cost checks and recipes use what one unit cost the last time it came in (bought,
  first count, made). "Average" brings the old behaviour back. Stock value stays at average cost.
  The material page shows Last price paid and Stock value.
- **Sell**: under each line "Ready to sell: N · M waits for a quality check: pass it first" (link
  to Quality check); `_balances_json` marks quarantined batches `held`. The refusal is unchanged.
- **Materials page by type** (`hub_views.materials`, `hub/materials.html`): tabs All materials,
  Raw materials, Packaging, Finished goods (finished open their product page), tiles per type.
- **Recipe: several materials at once** (`production/recipe_views._add_many`, `hub/_recipe.html`,
  `inventory.js`): a multi-select; each chosen material gets `qty_<id>` and `scrap_<id>`; one
  refused, none added. The single and "new material" paths are unchanged.
- **Cost of one batch written out** (`hub/_cost_sheet.html`, `costing.sheet`): how it is worked
  out, one row per material ("500 PCS + 10 % wastage = 550 PCS × 4.00 Tk = 2,200.00"), and the
  per-unit and per-pack sums.
- Tutorial: `docs/inventory/PRODUCTS-AND-STOCK-TUTORIAL.pdf` Step 17 (the ten changes, the 2.76
  average explained, general items and spare parts with where they fit), Steps 4 and 5 updated.
- Tests: `inventory/tests_update_nov2.py`; `tests_pages.test_settings_by_posting_the_form`.

**Deploy:** pull, `migrate` (inventory 0009, purchasing 0003), `collectstatic`, restart.

### Real cost of what is bought: delivery cost and VAT in the cost — 2026-11-03

- A purchase's cost was only the supplier's price: the VAT paid and the delivery were left out, so
  stock, recipes, the cost of one product, prices and profit were counted too low.
- **Delivery / carrying cost** (optional) on Stock in (a purchase) and on a goods receipt against a
  purchase order (card *Bill and real cost*, while it is a draft).
- **Inventory settings → VAT paid on purchases**: *Part of our cost* (default) or *We claim it back
  (VAT-registered)*.
- The delivery cost, and the VAT unless it is claimed back, is shared over the lines **by value**
  (`purchasing/landed.py`; shares rounded to the paisa, adding up exactly) and each line goes into stock
  at its **real cost** (`post_receipt`): stock value, average cost, last cost, recipes, the cost of one
  product, the below-cost check and margins all follow. Example: subtotal 31,000 + VAT 4,650 +
  delivery 1,550 = 37,200 paid: each line's cost × 1.2.
- Stock in shows each line's real cost while typing and the total paid; the goods receipt shows
  *Real cost each* (with the line's share) and the bill. A receipt against an order takes the order's
  VAT %. The next purchase still starts from the supplier's price, so nothing is counted twice.
- Receipts posted before keep their cost (their share is 0).
- Tutorial: *The real cost* box in Step 5 (`docs/scripts/build_products_tutorial.py`).
- Tests: `inventory/tests_real_cost.py` (13); wording in `inventory/tests_update_nov2.py` and the
  settings test in `inventory/tests_pages.py`.

**Deploy:** pull, migrate (inventory 0010, purchasing 0004), collectstatic, restart.

### Recipe: wastage optional on screen; VAT as a cost of one batch — 2026-11-03

- Add to the recipe (several materials): the row's red star is gone; "Normal wastage (optional)"
  (empty = 0). "One batch uses" is still needed, and saying so stays on the server.
- Cost of one batch → Add cost → **VAT: a % of the batch cost**: worked out last, on the materials
  and every other cost (production/costing.sheet), named VAT. 15 % of 18,344.85 = 2,751.73. It counts
  in the cost of one unit, the margin and the price check like any other cost.
- Tests: `inventory/tests_phase5.py` (VAT line). Tutorial text updated.

**Deploy:** pull, migrate (production 0005: choices only), collectstatic, restart.

### Make any amount: plan by quantity, "the recipe is for" — 2026-11-03

- "Batch" meant two things: each production (the client's 1st batch, 2nd batch) and the recipe's
  size ("one batch makes 10,000 ML"), so 125,000 ML had to be planned as "12.5 batches", which
  the screen refused.
- **Plan → How much to make**: any quantity in the product's unit (whole where it is counted whole).
  The recipe is scaled: a recipe for 10,000 ML, 125,000 ML to make, every material × 12.5. Each
  production is one batch with one batch number. *Make less* gives the most the materials allow; the
  suggestion from the stock to keep is a quantity too (`production/planning.py`).
- The recipe says **"Recipe for 10,000 ML"** / *What quantity the recipe is for*; its cost card is the
  cost of that quantity; Enough for shows a quantity of the product. Finish's other costs are the
  recipe's × the production's share (unchanged); a part of a mix counts as a mix (per-mix batch numbers).
- Template filter `qty` (base_template/templatetags/money.py): 112.5000 → 112.5, 125000 → 125,000.
- Tests: `inventory/tests_phase6.py` AnyQuantityTests and the plan tests in quantities.

**Deploy:** pull, migrate (production 0006: choices only), collectstatic, restart.

### One production = one batch number (per-mix option removed) — 2026-11-03

- The product switch *Batch number per mix* split a production into one batch per recipe mix: 125,000 ML
  on a recipe for 10,000 ML became 13 batch numbers, and it hid the Batch number box on Finish. The
  client counts each production as one batch (1st batch 10,000 ML, 2nd batch 125,000 ML).
- The switch and the field `Item.batch_per_mix` are gone (inventory 0011). Finish always makes one batch:
  typed, or `CODE-DDMMYY-N` (ORJ101-031126-2 for the second production of the day). Splitting across
  stores is allowed for every product. Batches made earlier the per-mix way still pass QC together.
- `inventory/tests_phase9.py` ConversionTests run the old data migration against today's inventory tables.

**Deploy:** pull, migrate (inventory 0011), restart.

### How you sell it: as it is and in bottle sizes — 2026-11-03

- The client makes orange juice in bulk (ML) and sells it as liquid (ML / L) and in 250 ml, 500 ml and 1 L
  bottles, by the bottle and by the carton. A bottle costs the juice in it + bottle, cap, label + bottling.
- A made product's page has a **How you sell it** card (`inventory/hub/_sell_as.html`): the product as it is,
  then every product whose recipe in use takes it, each with what it holds, its cost, price, price per ML,
  margin, stock, its units (PCS and CARTON), **Fill bottles** (Plan of that size) and **Sell** (the sale form
  with it on line 1).
- **Add a bottle size** (`production/bottling.py add_size`, `inventory:bottle_size_add`): size, bottle/cap/label,
  counted in (PCS), optional bottling cost, sale price (refused below cost), name, code and bottles per carton.
  It makes a product made here with the bulk product's category, batches, expiry, QC, usual store and VAT,
  a recipe for 1 = the size of the bulk product + one of each container, a "Bottling" cost, the carton unit
  and the price - all or nothing. The form has the prefix `bottle-` (the Edit form on the page has the same names).
- Wording: the cost tile says "expected: the recipe ÷ N".
- Tests: `production/tests_bottling.py`.

**Deploy:** pull, restart (no migration).
- 2026-11-03 later: the dialog shows **Cost of one filled bottle** as you choose (juice × its cost per ML +
  each empty bottle, cap, label at its cost + bottling, the same costs as the bottle's cost sheet), then
  **Sale price of one filled bottle** with its margin live. A material's Sale price card says it is only for
  selling the material itself (making uses its cost, never that price).

### Finish: damaged come off Good — 2026-11-03

- PRD-2026-00005 (client's local data) was finished Good 500 + Damaged 25 for 500 planned: stock 500, cost
  69.15 instead of 475 at 72.79. Good was left at the planned amount it starts with.
- Finish (`inventory/hub/run.html`): typing Damaged sets Good to planned − damaged until Good is typed by hand;
  a single store box follows Good; under Damaged: "475 good + 25 damaged = 500 came out, of 500 planned".
- `production/making.py finish`: Good + Damaged above the plan (+5 %) without a reason is refused on Damaged:
  "lower it to 475, or say why". Test: `inventory/tests_phase7.py` test_damaged_are_not_in_good.

### Reports part 1: Overview — 2026-11-03

The client wants to see everything that happens through reports. Inventory → Reports → **Overview**
(`inventory/reports.py`, top of `REPORTS`):

- **Daily summary** (`daily-summary`, needs "See stock costs and values"): per day or month in money -
  bought, first count, made, used in making, sold at cost, customer returns, issues, moves, adjustments,
  reversals (columns with nothing are left out), sales, profit, stock value at the close (start + every move).
- **Profit** (`profit`, same permission): every delivered sale with or without an invoice (reversed deliveries
  left out), amount before VAT after discount, cost = what the goods went out at; by item, customer, day,
  month or sale by sale. `sold(ctx)` is shared with the daily summary.
- **All stock movements** (`all-moves`): every move in the dates in plain words (`PLAIN_KIND`), with document,
  batch, in/out, cost and who; filters for kind of move and person.
- **Activity log** (`activity`): the company's `auditlog.AuditLog`, newest first - when, who, area, what, on,
  changes (before → after). Filters person and area. Only owner, company admin and auditor (`Report.roles`).
- Framework: `Report.by` (grouping select), `Report.roles`; filters `move`, `person`, `area`; datetime cells.
- Tests: `inventory/tests_overview_reports.py`. Part 2 (supplier, item sales, write-offs, below cost, QC, batch
  trace) waits for the client's go.

### Reports part 2 and the tutorial — 2026-11-04

- `inventory/reports.py`: **Purchases by supplier** (`supplier-purchases`, by supplier or supplier and item:
  price, VAT and delivery, real cost, returned, still to come on approved orders), **Sales by item**
  (`sales-by-item`, best first, in packs, share), **Damaged, lost and written off** (`write-offs`: adjusted out
  with the adjustment's reason, count differences, wasted in making at what it cost, damaged output at the
  production's unit cost, failed productions), **Below-cost sales and price changes** (`below-cost`; the reason
  from the order's "Sold below cost:" note; price changes from the audit log), **Quality checks**
  (`quality-checks`: decisions from the audit log + batches waiting now) and **Batch trace** (`batch-trace`,
  new `batch` filter: back through production output and consumption to receipts / first counts, forward to
  deliveries, productions and their batches, and what is left in stock).
- Tests: `inventory/tests_reports_part2.py`. All 32 reports were run on the local data (read only).
- `docs/scripts/build_products_tutorial.py` → PDF rebuilt: Finish (damaged off Good, one batch number), Reports
  (28, Overview first), Step 18 sell as it is and in bottles, Step 19 what changed on 3-4 November, new questions.

### Attendance bonus — 2026-11-04

Optional bonus for full attendance (Ajay's request; decisions by the user the same day):

- **Company** (Salary settings → Change the rules → Attendance bonus; saved with the salary rules from a
  month, `calculation_config`): Monthly staff every salary month; weekly workers every week **or** once a
  month (never both: `Version.clean` and the form refuse it, `attendance_bonus.js` unticks the other; if
  both were ever saved, weekly wins in `SalaryRules`). Each: every working day (100 %) or at least N days
  (capped at the period's working days). Bonus % of basic pay, needed when any bonus is on.
- **Department** (Salary settings → Attendance bonus by department) and **employee** (Edit employee →
  Attendance bonus): a % or a flat amount per bonus (`payroll.AttendanceBonusRate`, current value, audit
  logged); employee > department > company; on one row the % wins (only one is kept). The employee card
  shows the % as an amount of a monthly salary and back, as you type.
- **Who**: present days = Present (late included) + Incomplete; half day, any leave and absence break it;
  holidays/weekly offs are not working days; present days set by hand count. No bonus for a period the
  person joined or left in, was inactive in, or was partly paid by the other run.
- **How much**: % of the period's basic pay (monthly basic; the pay for days/hours of the week; for the
  weekly workers' monthly bonus, the weeks ending in the month, each week as its payslip reads it, days set
  by hand included), paid in the last week ending in the month.
- **Payslip**: one earning `ATTENDANCE_BONUS` "Attendance bonus (23 of 23 days present, 10% of basic …)",
  added after the penalties so their cap and every other line are unchanged; the decision is kept in
  `calculation_snapshot["attendance_bonus"]` (paid, why not, source).
- Code: `payroll/attendance_bonus.py`, `calculate_pay(attendance_bonus=)`, `generate_payroll`. Tests:
  `payroll/tests_attendance_bonus.py`. **Deploy:** migrate (payroll 0017), collectstatic, restart.

### Sort by ID, full-name search, employee picker — 2026-11-04

- **Sort by Employee ID** (as a number: 9, 10, 100, then IDs with letters): Attendance → Summary and Salary by
  month / week now have their own **ID** column (`code_sort_key` on the salary table, `sort_key` on the
  summary rows). The Employees list already had it (column header and the Sort choice).
- **Full-name search**: every table search and the Employees search box match each word typed in any field
  (`base_template.tables.words_clause`, and the same in `_search_and_order_rows`): "Rahim Uddin" finds
  him although first and last names are separate fields; one word works as before.
- **Attendance summary**: an employee picker (Select2, several at once, "ID · name"), carried by the tabs.
- Salary table's totals row widened by the new column. Tests: `payroll/tests_id_sort_search.py`.

### Salary page: overtime columns — 2026-11-09

- Salary by month / week: **OT hours** and **OT pay** on each payslip row (sortable), in the totals row, in
  the By department view (per department and per person) and in the Excel/PDF download. Both are the sum of
  the payslip's overtime lines (`OVERTIME` and `DAY_OFF_WORK`: work on holidays and weekly offs), so they
  are exactly what was paid (`payroll/views.py _with_overtime`). Tests: `payroll/tests_salary_overtime_columns.py`.

### Overtime threshold blocks and manual cycle hours — 2026-11-10

- Corrected `SalaryRules.payable_overtime`: complete blocks plus a remainder reaching the
  configured minimum are payable. With minimum 40 and blocks 60: 39 -> 0, 50 -> 60,
  160 -> 180 minutes. Applied separately per day, then summed. Zero minimum keeps completed
  blocks; block size 0 keeps exact eligible minutes. The user's monthly example (30,000,
  8 paid shift hours, multiplier 1, 50m + 2h40m on separate days) earns 500 overtime.
- Salary by month/week: each draft employee row has **Set overtime hours**. Audited regular
  and holiday/weekly-off payable cycle totals replace automatic overtime, survive regeneration,
  and can be returned to attendance totals. The rates shown use the salary base rate and latest
  applicable shift per category. Daily attendance is unchanged. Salary preparation permission,
  company/branch scope, draft locks, reasons, finite values and block increments are enforced.
- `OvertimeOverride`, migration `payroll.0018_overtime_override`, retains change history and is
  independent of replaced payslips. Payslips, salary totals, Excel/PDF and API earnings all use
  the same generated lines. Preflight rejects incompatible manual totals before replacing a draft.
- Salary shows the overtime rules selected at the cycle's **first date**, including custom
  monthly cycles. Submission/approval refuse outdated overtime totals or rules. Saved payslips
  are never silently recalculated. The local fractional-hour examples were generated with
  minimum 0, blocks 0 and multiplier 2; no company rules or existing salaries were changed.
- API parity: `GET/POST /api/v1/payroll/payslips/{payslip_id}/overtime`; see the salary API guide.
- Verified: 47 focused tests, then 421 regression tests (all payroll, salary API/settings,
  new cycle API, API documentation/downloads and attendance calculation/make-up); all passed.
  Final rerun after the UI/API refinements: 21 focused tests passed.
  Django check and migration drift check clean. Migration applied locally. Rendered form checked
  at 1440px and 390px, no horizontal overflow. Existing business data was not regenerated.
- Deploy: migrate, collectstatic, restart. Ensure the desired salary rules are effective at
  the target cycle's start, then regenerate open cycles. No new dependencies or environment keys.

### Present days set by hand reach the reports — 2026-11-29

- Attendance -> Summary "Change" (a number of present days for a salary month or week) used to change only
  the salary: the Weekly report showed Parvez 6 x A while the summary and salary said 2 present.
- `reports/builders.py records()` now loads the stored days, applies every active `DaysOverride` with the
  salary's own `payroll.overrides.apply` on the period's days as `period_records` reads them (absent days
  first, earliest first; the rest absent), and only then narrows by status - so Daily, Weekly, Monthly,
  Customize, Absent, Late, Working hours and Less-than-full reports count exactly what the salary counts.
  Changed days are marked: grid letter `P*` (legend "Set by hand", tooltip), status "Present (by hand)".
  The Overtime report still reads the stored days (overtime is in the scans). Hours set by hand (hourly pay)
  stay a salary total. Tests: `reports/tests_hand_set_days.py`.

### Overtime hours on Attendance -> Summary, before generating — 2026-11-29

- Manual overtime (cycle totals, `payroll.OvertimeOverride`) could only be entered on a generated draft
  payslip (Salary -> Set overtime hours). Now the Summary's Change panel has **4 Overtime hours**: payable
  overtime hours and holiday / weekly-off hours for the month or week, and a reason - before any salary
  exists. `overtime_overrides.save_for_period` makes the salary period as generating would, refuses while
  the salary waits for approval or is finalised, and needs "prepare salary" in the person's branch; the
  payslip button and this panel edit the same entry (shared `_save`, same checks, blocks and history).
  Generating pays them. The Summary row shows "OT 5 h"; "Changed by hand" counts them; "Back to the scans".
- Tests: `payroll/tests_summary_overtime.py` (month, week, blocks, reason, lock, revert).

### Employees list: department, designation and shift filters — 2026-12-01

- Employees -> All employees has three more pickers (Select2) beside Status: **department** (of the branches
  you can see), **designation** and **shift**. Shift means the shift the person works *today*, decided as
  attendance decides it (`WorkCalendar.shift_for`): their own shift, else - in department-shift mode -
  their department's default, else the company shift. Ids not offered are ignored. Clear resets them.
- The Excel / PDF downloads use the same filters and name them in the header line ("Department: Software").
- Tests: `base_template/tests_employee_filters.py`.

### Salary sheet in the client's layout, with the company's own pad — 2026-12-01

- Salary by month -> **Salary sheet (Excel)** / **Salary sheet (PDF)** (were "Excel/PDF by department") now print
  the client's "Weekly Wage" sheet, one per department (one Excel tab each): logo, company line, address line,
  title, "From .. To ..", "Wage Code : WW-2611-000021", "Department : ..."; columns SL, Employee Code, Name,
  Working Day, Daily Wage ("Salary" for monthly staff), Total Wage, OT Hour, OT Rate, OT Amount, Total Amount,
  Penalty, Net Payable, Remarks, Signature; a Total row (wage and money only), "Amount In Words", the signature
  lines, and "Page 1 OF 2" counted per department. Landscape A4. `payroll/salary_sheet.py`.
  - Working Day: daily pay = paid days (DAYS + PAID_OFF); otherwise days worked (half day = 0.5).
  - Total Wage = gross - overtime; Total Amount = gross; Penalty = all deductions; Net Payable = net.
  - OT Rate: the payslip's overtime rate; with no overtime, a day's pay / shift hours x overtime multiplier.
- **Salary -> Salary sheet** (owner / admin; also "Sheet layout" beside the downloads): the "pad" -
  `payroll.SalarySheetPad`: show a logo, own logo (PNG/JPG; empty = company profile logo), company line
  (empty = company name), second line (empty = profile address), weekly / monthly title, code label and prefix
  (empty prefix = no code), signature lines (one per line, up to 8, empty = none). Preview on the page.
- Codes (`payroll.SalarySheetNumber`): prefix-YYMM-running number, given on the first download of that
  period + pay group + department and kept for reprints. Migration **payroll 0019**.
- Tests: `payroll/tests_salary_sheet.py`; `tests_salary_page`, `tests_salary_overtime_columns` updated.

### People placed late, counted in earlier periods (Sojib 100003) — 2026-12-01

- Attendance days are built only while someone has a placement, so a person placed (or added) after they started
  had no days in earlier weeks/months: missing from Attendance -> Summary, present days not settable, not paid.
- Summary (an open period) now shows **"Placed after this week/month began (N)"**: pick the person (Select2;
  "scanned in this period" / "joined ..." marked, those first), a **Count them from** date (default: the
  period's first day), **Add to this period**. `payroll/late_placed.py count_from` moves back, audited
  ("employee.counted_from"): the joining date (when later), the **first** placement, the first salary row
  (only for someone who may prepare salary; otherwise the message says who must), and their own weekly pay
  group row (to that week's first day). Attendance is rebuilt from the date: no scans = absent; then Change
  sets the present days as for anyone else, and generating pays them.
- Refused: a date on/after the placement, a future date, a date inside a finalised salary of their kind.
  Offered only people of the page's kind (weekly group or Monthly staff, as when placed), in the viewer's
  branches; not on a period waiting for approval or finalised.
- Tests: `payroll/tests_late_placed.py`. No migration.

### Whole-taka salary amounts — 2026-12-28

- Agreed with the user: no salary amount carries paisa. What a person earns is rounded **up**
  (4,500.25 -> 4,501.00), what is taken from them is rounded **down** (333.33 -> 333.00), so nobody is paid
  less than their exact pay. Only a line's final amount is rounded; the day / hour / overtime **rate** keeps
  its decimals (overtime rate: to be discussed next). Salary only: inventory, sales and purchasing unchanged.
- `payroll/rounding.py` (`earned`, `deducted`), used by every pay line, allowance, recurring or one-time
  deduction, overtime, attendance bonus, penalty and LFA (an LFA never goes over its most-allowed amount).
- A monthly salary deducted in full still pays 0: the last deduction takes the taka the rounding left.
- Salary settings: "Exact amount (no rounding)" is gone; the choice is whole taka, nearest 5 or nearest 10
  (a stored or posted 0.01 means whole taka).
- Drafts change when they are generated again; finalised months keep what was paid. No migration.
- Tests: `payroll/tests_rounding.py`; expected amounts updated in basic, overtime, proration, salary change,
  components and settings.

### Hours added up over the week or month; half day pay removed — 2026-12-28

- Agreed with the user. **Salary settings -> Overtime** has two switches, both off until turned on: *Weekly
  workers: add up the hours of the whole week* and *Monthly staff: add up the hours of the whole month*
  (`balance_hours_weekly`, `balance_hours_monthly` in the dated salary rules; also in the API's rules).
- On: needed = the shift's paid hours for each day the person came; worked = time inside the shifts (at most the
  shift's paid hours) + all time after them. Over = overtime, short = only those hours are not paid. The user's
  week: 8-hour shift, 5 + 3 + 9.5 + 12.5 + 14 = 44 of 40 -> full pay + 4 h overtime. `payroll/hours.py`.
  - An absent day stays unpaid and is not covered. Someone who came for too few hours to be a half day counts.
  - Weekly off / holiday work is apart, at its own rate. Leave needs no hours for the part on leave.
  - The shift's "overtime starts after" minutes are not taken off; a rejected or reduced evening counts only what
    was approved. The minimum and blocks (40-minute rule) apply once, to the total.
  - Overtime hours set by hand still win; hours set by hand (hourly pay) are taken as they are.
  - Late penalty rules still apply on top.
- **Half day pay % is gone**, switches on or off: a half day is paid for the hours worked. Monthly: the missing
  hours are deducted ("Half days (3), only the hours not worked"); daily: a "Short days, paid for the hours
  worked" line. A half day set by hand pays at least half the shift. Half-day *leave* is unchanged. Rules saved
  with the old % still open; the API refuses `half_day_pay_percent` now.
- Attendance keeps two more numbers per day, `shift_minutes` and `after_shift_minutes`: migration
  **attendance 0012**. Filled whenever a day is rebuilt; generating salary rebuilds its period.
- The payslip (page, PDF) and Attendance -> Summary show needed and worked hours. Salary sheet: Working Day counts
  a short day as one (payslips generated before today keep half). A draft made before a switch was changed must
  be generated again before approval; a draft with half days changes when generated again.
- The Overtime page and report stay day by day and say so when a switch is on.
- Tests: `payroll/tests_hours.py`; half-day amounts updated in basic, settings and attendance bonus.

### No half day any more: whoever comes in is present — 2026-12-28

- The user's rule: "if he comes to office he will be present". A working day with a scan before the shift's end is
  **Present**, however short. Still absent: nobody came, or one lone scan after the shift ended; and, as before,
  a day without a check-out where the company set those to absent.
- **Pay does not change.** A present day shorter than the shift's *Full day needs* minutes is paid for the hours
  worked ("Short days (3), only the hours not worked"); above that it is a full day. Compared on the local copy
  of the October salary: 227 payslips, switches on and off, no difference.
- **Attendance bonus changes**: it counts present days, so a short day now counts too.
- **Old days**: migration **attendance 0013** turns stored half days into present. Left alone: a day marked half day
  by hand, and days in a finalised salary. Reports and calendar read them at once; a draft salary says attendance
  changed and has to be generated again.
- Gone from the calendar totals, Edit month, Attendance -> Summary, Salary page, Employee page, Ask, and all
  reports (column, legend, filter). An old half day that was kept is counted as present in the totals. "Half day"
  cannot be chosen when changing a day; the API refuses it. Half-day *leave* is unchanged.
- Settings: "Anyone who came in is present" (was "at least a half day"); a shift's "Half day needs" is now
  "Absent below", used only when that setting is off.
- The Salary page's total row is lined up with its columns again.
- Tests: `payroll/tests_came_in.py`.

### Documents redesigned; hand changes show everywhere; select fixed — 2026-12-30

Branch `feature/documents-and-sync`. Migration: **payroll 0020** (`SalarySheetPad.columns`).

**1. What is changed by hand shows everywhere.** Present days, hours and
overtime set on Attendance > Summary (or Set overtime hours) lived only in the
salary; reports read the present days but never the overtime, and the draft
payslip waited to be generated again.
- `payroll/counted.py` is the one place that says how a day counts: the stored
  day with the hand-set days, hours and overtime of its period laid over it.
  Overtime set for a week or month is shared over its days, so days, weeks and
  months add up. The stored scans are never changed.
- Read by: all reports (Overtime report: "Set by hand"), the daily list, the
  calendar, the month edit page, the profile, the payslip's days, My
  attendance, Ask and the API.
- `payroll/refresh.py`: after a hand change, a correction or an overtime
  decision, that person's **draft** payslip is worked out again at once, with
  the rules of today. Submitted and posted salaries are never touched.

**2. Attendance reports: fewer columns, and a choice.** `reports/columns.py`:
the **Columns** button ticks what to show; page, Excel and PDF agree, and the
choice is remembered while signed in. By default the weekly report shows the
days and six totals; the monthly shows totals only (Working days, Present,
Absent, Leave, Off days, Late, Expected / Worked hours, Difference, Overtime),
each day being one tick. Designation and department stand under the name.
Someone inactive for the whole period is left out, and the report says how many.

**3. PDFs.** `common/pdf_design.py` is the design of every printed list:
letterhead, strip of numbers, dark heading, light stripes, SL, page x of y.
The salary sheet (`payroll/salary_sheet.py`) prints Present, Absent, Leave,
Late, the money columns, Net Payable and Signature; Remarks and the decimal
"Working Day" are gone. Paid Days appears only where it differs from Present.
Salary > Salary sheet picks other columns.

**4. The select over a select.** A `<label>` round a Select2 field passed the
click to the hidden native select, so the browser's own list opened too. The
"Placed after this month began" picker is fixed, and `forms.js` guards every
other one.

### PDFs on the company's own paper; the week's days optional — 2026-12-30

Branch `feature/pdf-letterhead`, on the user's review of the entry above. No migration.

- **Letterhead** on every list, report, calendar and salary sheet PDF: the
  company's logo at the left; name, address, phone, email and registration
  numbers in the middle (from the company profile, or Salary > Salary sheet);
  under the rule the document's name and period between Branch / Department
  and the code or date.
- **Our own style**: a ruled table with a pale green heading, no dark bars and
  no number boxes. The weekly, monthly and custom reports end in a Total row.
- **Weekly report**: opens like the monthly one, with every important total
  (Early exits added to both). The seven days are one tick, "Each day", under
  Columns. Sending the filter form with the usual ticks is not remembered as a
  choice any more.
- The logo is a file: a database copied without the `media` folder prints none.

- **Logo, 2026-12-30** (branch `fix/logo-in-pdfs`): PNG, JPG and WEBP logos print on PDF and Excel; none set, a missing, a
  damaged or an SVG file gives the same document without a logo, never a broken one (`pdf_design.logo_picture`).

### Week filters: one press of Show — 2026-12-30

Branch `fix/week-filters`, on the user's complaint. No migration.

- **One week list** (`common/weeks.py`, `base_template/js/week_filter.js`) on
  Attendance > Summary, Salary by month and the weekly report: Month, Year, then
  the week by its dates, "(this week)" marked. Changing the month or year refills
  the list at once; Show is pressed once.
- **The weekly report** no longer asks for a date; Earlier / Later stay.
- A week across two months is listed under both. Its salary, code and generation
  still belong to the month it ends in.
- **Summary** has a "Weekly report" ("Monthly report", or "Attendance report" for
  other dates) button: the report of the same dates and people.

### No decimals anywhere on salary — 2026-12-30

Branch `fix/whole-taka-everywhere`. **Deploy: migrate payroll 0021.**

- **Old drafts**: salaries generated before the whole-taka rule (2026-12-28) kept
  their paisa. Migration 0021 rounds the lines of drafts (pay up, deductions
  down) and adds the totals up again; nothing else in them changes. Finalised
  salaries, and ones waiting for approval, are left alone.
- **Overtime rate**: an hour of overtime now pays whole taka (41.82 -> 42), so
  hours x rate is the amount. Applies when a salary is next generated.
- **Shown without decimals** on Salary by month, Summary, payslips (page and PDF),
  salary sheet (PDF and Excel), LFA, penalties, bonus and employee pages. Hours read
  as hours and minutes (0:31, not 0.52). A wage typed with paisa shows as typed in the
  employee's settings.
- **Late** on the salary sheet no longer counts absent days with one scan.
- The errors that stop a salary because of overtime set by hand name the person.

### An hour out of office is always paid — 2026-12-30

Branch `feature/out-of-office-paid`. **Deploy: migrate attendance 0014 and scheduling 0008.**

- Every shift has **Paid time out of office (minutes)**, 60 by default. Time out
  during the shift, up to that, is working time; only what goes over it is not
  paid. The "break is paid" choice is gone, for every company.
- A shift's working time is its **whole length** (07-19 is 12 hours, not 11), so
  coming an hour late is an hour short. It was hidden when nobody scanned out for
  lunch. An hour's pay is the day's pay ÷ that length.
- "First scan in, last scan out" takes nothing off.
- Shifts that had no allowance (0) get the hour. Days already worked out that
  change are measured again from the start of last month; finalised salaries are
  not touched, a draft changes when it is generated again.
- API: `break_is_paid` is always true; `false` is refused.

### Overtime settings page and a new Salary settings layout — 2026-12-30

Branch `feature/salary-settings-pages`. No migration; deploy: collectstatic.

- **Salary → Overtime settings** (`payroll:overtime_settings`, `/salary/settings/overtime/`)
  is its own page and its own sidebar link: adding up the hours, the rates, the
  minimum and the blocks. The old `#overtime-rules` address goes there.
- **Salary settings** shows one section at a time (Overview, Pay and absence,
  Attendance bonus, Penalty rules, Month and pay day, History); the address says
  which (`#penalty-rules`). `payroll/js/settings.js`, `payroll/css/settings.css`,
  built from the ui-* pieces and the new `ui/field.html`.
- The three rule forms are saved apart: `change_salary_rules(keep_rest=True)`
  carries every rule the form does not show over from the version before.
- "Start from" says which salary the month first reaches: with months from the
  26th, December first reaches the January salary (26 Dec - 25 Jan).
- API: a rules change no longer switches the attendance bonus off.
