"""The salary sheet (2026-12-01): the client's own "Weekly Wage" layout, as a
PDF and as an Excel file, one sheet per department.

The "pad" (``SalarySheetPad``, Salary -> Salary sheet) is the company's own
header and footer, all optional:

- **Top of every page**: logo, company and address on the left; the sheet's
  title ("Weekly Wage"), "From 21 Nov 2026 To 26 Nov 2026" and the sheet's code
  ("Wage Code : WW-2611-000021") on the right; "Department : ..." under them.
- **The numbers of the department**: people, present days, overtime hours,
  gross, deductions, net payable (2026-12-30).
- **The table** (``COLUMNS``): the company picks its columns on Salary ->
  Salary sheet; without a choice it is ``USUAL``. A Total row; "Amount In Words".
- **After the table**: the signature lines (Prepared By, Checked By, ...).
- **Bottom of every page**: "Page 1 of 2", counted per department.

What the columns hold, from the generated payslip:

- *Present, Absent, Leave*: the days the pay was worked out from - present days
  set by hand included. *Late*: days late, and *Worked Hours*, from the
  attendance days as they count (``payroll.counted``).
- *Paid Days*: daily pay - the days paid (worked, and paid holidays / weekly
  offs; a short day counts as one). In the usual columns it appears only on a
  sheet where it differs from Present for somebody.
- *Daily Wage*: the pay rate ("Salary" on a sheet of monthly staff).
- *Total Wage*: everything earned except overtime (basic, allowances, bonus).
- *OT Rate*: one overtime hour's pay - the payslip's overtime rate, or for
  someone with no overtime, what an hour would pay (a day's pay ÷ the shift's
  hours × the overtime multiplier), as the client's sheet shows.
- *Total Amount* = Total Wage + OT Amount (gross); *Deductions*: penalties and
  every other deduction; *Net Payable*: net pay.
"""

import calendar
import io
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.db.models import Max

from common.tenant import use_company

ZERO = Decimal("0")
CENT = Decimal("0.01")
OVERTIME_CODES = ("OVERTIME", "DAY_OFF_WORK")
PAID_DAY_CODES = ("DAYS", "PAID_OFF")
RATE_HEADERS = {"daily": "Daily Wage", "monthly": "Salary", "hourly": "Hourly Rate"}
@dataclass(frozen=True)
class SheetColumn:
    key: str
    label: str
    width: float            # millimetres in the PDF, before it is fitted to the page
    align: str = "c"        # c, l or r
    total: bool = False     # added up in the Total row
    money: bool = False


#: Every column the sheet knows, in its order. The rate's heading follows the pay.
COLUMNS = (
    SheetColumn("sl", "SL", 9),
    SheetColumn("code", "ID", 17),
    SheetColumn("name", "Employee", 42, "l"),
    SheetColumn("working_days", "Working Days", 15, total=True),
    SheetColumn("present", "Present", 14, total=True),
    SheetColumn("absent", "Absent", 13.5, total=True),
    SheetColumn("leave", "Leave", 12.5, total=True),
    SheetColumn("late", "Late", 11, total=True),
    SheetColumn("paid_days", "Paid Days", 13, total=True),
    SheetColumn("worked", "Worked Hours", 16),
    SheetColumn("rate", "Daily Wage", 16, "r", money=True),
    SheetColumn("wage", "Total Wage", 19, "r", total=True, money=True),
    SheetColumn("ot_hours", "OT Hour", 12, total=True),
    SheetColumn("ot_rate", "OT Rate", 14, "r", money=True),
    SheetColumn("ot_amount", "OT Amount", 17, "r", total=True, money=True),
    SheetColumn("gross", "Total Amount", 20, "r", total=True, money=True),
    SheetColumn("deductions", "Deductions", 19.5, "r", total=True, money=True),
    SheetColumn("net", "Net Payable", 21, "r", total=True, money=True),
    SheetColumn("remarks", "Remarks", 22, "l"),
    SheetColumn("signature", "Signature", 27, "l"),
)
DESIGNATION = SheetColumn("designation", "Designation", 32, "l")     # Excel only
BY_KEY = {column.key: column for column in COLUMNS}
#: What a sheet is no use without.
ALWAYS = ("sl", "code", "name", "net")
#: The columns of a company that has not chosen: what is read and signed.
USUAL = ("sl", "code", "name", "present", "absent", "leave", "late", "paid_days", "rate", "wage", "ot_hours",
         "ot_rate", "ot_amount", "gross", "deductions", "net", "signature")
LOGO_SUFFIXES = (".png", ".jpg", ".jpeg")


# --- the pad ------------------------------------------------------------------------

@dataclass
class Pad:
    """What the header and footer print, the company's choices filled in."""

    logo_path: str = ""
    heading: str = ""
    sub_heading: str = ""
    title: str = ""
    code_label: str = ""
    code_prefix: str = ""
    signatures: list = field(default_factory=list)
    columns: list = field(default_factory=list)     # chosen keys; empty = USUAL


def saved_pad(company_id):
    """The company's ``SalarySheetPad`` row, or an unsaved one with the defaults."""
    from payroll.models import SalarySheetPad

    with use_company(company_id):
        return SalarySheetPad.objects.filter().first() or SalarySheetPad(company_id=company_id)


def _file_path(file):
    """A raster image on disk (PDF and Excel cannot draw an SVG), else ""."""
    if not file:
        return ""
    name = (getattr(file, "name", "") or "").lower()
    if not name.endswith(LOGO_SUFFIXES):
        return ""
    try:
        path = file.path
    except (NotImplementedError, ValueError):
        return ""
    import os

    return path if os.path.exists(path) else ""


def default_heading(company):
    """The profile's name and address on one line, as the client's sheet has it."""
    address = ", ".join(part.strip() for part in (company.address or "").splitlines() if part.strip())
    return company.name, address


def pad_for(company, weekly):
    row = saved_pad(company.pk)
    name, address = default_heading(company)
    logo = ""
    if row.show_logo:
        logo = _file_path(row.logo) or _file_path(company.logo)
    return Pad(
        logo_path=logo,
        heading=row.heading or name,
        # The second line: their own, else the profile's address (as on the client's sheet).
        sub_heading=row.sub_heading or address,
        title=(row.weekly_title if weekly else row.monthly_title) or "",
        code_label=(row.weekly_code_label if weekly else row.monthly_code_label) or "Code",
        code_prefix=((row.weekly_code_prefix if weekly else row.monthly_code_prefix) or "").strip(),
        signatures=row.signature_labels,
        columns=[key for key in row.columns or [] if key in BY_KEY],
    )


def code_for(company_id, period, pay_group, department_id, prefix, year, month):
    """The sheet's code, given once and kept: ``WW-2611-000021``. "" with no prefix."""
    from payroll.models import SalarySheetNumber
    from tenants.models import Company

    if not prefix:
        return ""
    with use_company(company_id), transaction.atomic():
        # One sheet at a time per company takes the next number.
        Company.objects.select_for_update().filter(pk=company_id).first()
        found = SalarySheetNumber.objects.filter(
            payroll_period=period, pay_group=pay_group, department_id=department_id).first()
        if found is not None:
            return found.code
        number = (SalarySheetNumber.objects.aggregate(top=Max("number"))["top"] or 0) + 1
        code = f"{prefix}-{year % 100:02d}{month:02d}-{number:06d}"
        SalarySheetNumber.objects.create(company_id=company_id, payroll_period=period, pay_group=pay_group,
                                         department_id=department_id, number=number, code=code)
        return code


# --- the rows -----------------------------------------------------------------------

@dataclass
class Sheet:
    department: str
    branch: str
    code: str
    rate_header: str
    rows: list              # one dict per person, by column key
    totals: dict
    columns: list           # the SheetColumns this sheet prints
    summary: list = field(default_factory=list)     # (label, value) over the table


def _hourly_rates(company_id, run, records):
    """``{employee_id: one overtime hour's pay}`` for people with no overtime line:
    a day's pay ÷ the shift's paid hours × the overtime multiplier."""
    from attendance.models import AttendanceRecord
    from payroll import periods
    from payroll.policy import rules_for
    from payroll.services import _per_day, shift_hours

    period = run.payroll_period
    wanted = {r.employee_id: r for r in records}
    if not wanted:
        return {}
    rules = rules_for(company_id, period.start_date)
    days_in_month = (calendar.monthrange(period.end_date.year, period.end_date.month)[1] if run.pay_group_id
                     else periods.full_days(company_id, period.end_date.year, period.end_date.month))
    with use_company(company_id):
        days = {}
        for day in (AttendanceRecord.objects.filter(employee_id__in=wanted, work_date__gte=period.start_date,
                                                    work_date__lte=period.end_date)
                    .select_related("shift").order_by("work_date")):
            days.setdefault(day.employee_id, []).append(day)
    rates = {}
    for employee_id, record in wanted.items():
        snapshot = record.calculation_snapshot or {}
        basis, rate = snapshot.get("pay_basis", ""), Decimal(snapshot.get("base_rate") or 0)
        own = days.get(employee_id, [])
        with_shift = [d for d in own if getattr(d, "shift", None) is not None]
        if basis == "hourly":
            hourly = rate
        else:
            daily = rate if basis == "daily" else (_per_day(rules, rate, own, days_in_month) or rate / rules.divisor)
            hourly = daily / shift_hours(with_shift[-1]) if with_shift else daily / Decimal("8")
        rates[employee_id] = hourly * rules.overtime_multiplier
    return rates


def _whole(value):
    """A Decimal shown as a whole number when it is one: 1,410 not 1,410.00."""
    value = Decimal(value or 0).quantize(CENT)
    return int(value) if value == value.to_integral_value() else value


def _attended(company_id, run, records):
    """``{employee_id: (days late, minutes worked)}`` of the period, as the days count."""
    from payroll import counted
    from payroll.services import period_records

    period = run.payroll_period
    found, _weekly = period_records(company_id, period.start_date, period.end_date, run.pay_group,
                                    employee_ids=[record.employee_id for record in records])
    days = counted.as_counted(company_id, [day for own in found.values() for day in own])
    attended = {}
    for day in days:
        late, worked = attended.get(day.employee_id, (0, 0))
        attended[day.employee_id] = (late + bool(day.late_minutes), worked + day.worked_minutes)
    return attended


def columns_for(pad, rows):
    """The sheet's columns: the company's own choice, or the usual ones - with
    Paid Days only where it says something Present does not."""
    if pad.columns:
        return [column for column in COLUMNS if column.key in pad.columns or column.key in ALWAYS]
    same = all(row["paid_days"] in ("", row["present"]) for row in rows)
    return [column for column in COLUMNS if column.key in USUAL and not (same and column.key == "paid_days")]


def build(company_id, run, by_department, pad, year, month):
    """``[Sheet]``: one per department, in the order the Salary page shows them."""
    from payroll.models import PayrollLine
    from reports.builders import Named

    records = [record for group in by_department for record in group["records"]]
    with use_company(company_id):
        lines = {}
        for line in PayrollLine.objects.filter(payroll_record__in=records,
                                               code__in=OVERTIME_CODES + PAID_DAY_CODES):
            lines.setdefault(line.payroll_record_id, []).append(line)
        from employees.models import EmployeeAssignment

        titles = dict(EmployeeAssignment.objects.filter(
            pk__in={r.employee_assignment_at_period_end_id for r in records}).values_list("pk", "designation__name"))
    no_overtime = [r for r in records if not any(l.code in OVERTIME_CODES for l in lines.get(r.pk, ()))]
    hourly = _hourly_rates(company_id, run, no_overtime)
    attended = _attended(company_id, run, records)

    sheets = []
    for group in by_department:
        rows, bases = [], set()
        for number, record in enumerate(sorted(group["records"], key=_code_order), start=1):
            snapshot = record.calculation_snapshot or {}
            basis = snapshot.get("pay_basis", "")
            bases.add(basis)
            counts = snapshot.get("counts") or {}
            own = lines.get(record.pk, [])
            # Whoever came in; until 2026-12-28 a half day was one of its own.
            present = counts.get("present", 0) + counts.get("incomplete", 0) + counts.get("half_day", 0)
            leave = counts.get("paid_leave", 0) + counts.get("unpaid_leave", 0)
            absent = counts.get("absent", 0)
            # A short day is paid by the hour on a line of its own, and is a day worked.
            paid_days = (_whole(sum((l.quantity for l in own if l.code in PAID_DAY_CODES), ZERO)
                                + counts.get("short_days", 0)) if basis == "daily" else "")
            ot_lines = [l for l in own if l.code in OVERTIME_CODES]
            ot_hours = sum((l.quantity for l in ot_lines), ZERO)
            ot_amount = sum((l.amount for l in ot_lines), ZERO)
            regular = next((l for l in ot_lines if l.code == "OVERTIME"), None)
            if regular is not None:
                ot_rate = regular.rate
            elif ot_hours:
                ot_rate = ot_amount / ot_hours
            else:
                ot_rate = hourly.get(record.employee_id, ZERO)
            gross = record.gross_earnings
            placement = record.employee_assignment_at_period_end
            late, minutes = attended.get(record.employee_id, (0, 0))
            rows.append({
                "sl": number, "code": placement.employee_code if placement else "",
                "name": Named(record.employee.full_name,
                              titles.get(record.employee_assignment_at_period_end_id) or ""),
                "working_days": present + absent + leave, "present": present, "absent": absent, "leave": leave,
                "late": late, "paid_days": paid_days, "worked": f"{minutes // 60}:{minutes % 60:02d}",
                "rate": _whole(snapshot.get("base_rate") or 0), "wage": _whole(gross - ot_amount),
                "ot_hours": _whole(ot_hours), "ot_rate": _whole(ot_rate), "ot_amount": _whole(ot_amount),
                "gross": _whole(gross), "deductions": _whole(record.total_deductions),
                "net": _whole(record.net_pay), "remarks": "", "signature": ""})
        totals = {column.key: _whole(sum((Decimal(row[column.key] or 0) for row in rows), ZERO))
                  for column in COLUMNS if column.total}
        sheets.append(Sheet(
            department=group["name"], branch=group["branch"],
            code=code_for(company_id, run.payroll_period, run.pay_group, group["id"], pad.code_prefix, year, month),
            rate_header=RATE_HEADERS.get(next(iter(bases)), "Rate") if len(bases) == 1 else "Rate",
            rows=rows, totals=totals, columns=columns_for(pad, rows),
            summary=[("People", len(rows)), ("Present days", _shown(totals["present"])),
                     ("Overtime hours", _shown(totals["ot_hours"])), ("Total amount", _shown(totals["gross"])),
                     ("Deductions", _shown(totals["deductions"])), ("Net payable", _shown(totals["net"]))]))
    return sheets


def _code_order(record):
    """By Employee Code as a number (9, 10, 100), then by name."""
    placement = record.employee_assignment_at_period_end
    code = (placement.employee_code if placement else "") or ""
    digits = "".join(ch for ch in code if ch.isdigit())
    return (0 if code.isdigit() else 1, int(digits) if code.isdigit() else 0, code, record.employee.full_name)


def amount_in_words(amount):
    """``8565`` -> ``Eight Thousand Five Hundred Sixty Five`` (the client's wording)."""
    from sales.invoice_pdf import _under_thousand, in_words

    amount = Decimal(amount or 0).quantize(CENT)
    whole, cents = int(amount), int((amount - int(amount)) * 100)
    text = in_words(whole, currency="X").removeprefix("X ").removesuffix(" Only")
    if cents:
        text += " and " + " ".join(_under_thousand(cents)) + " Paisa"
    return text.replace("-", " ")


def _shown(value):
    """How a cell prints: 1,410 / 42.73 / 2.5 / text as it is."""
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        return f"{value:,}"
    return f"{value:,.2f}"


def headers(sheet):
    return [sheet.rate_header if column.key == "rate" else column.label for column in sheet.columns]


def period_line(period):
    return f"From {period.start_date:%d %b %Y} To {period.end_date:%d %b %Y}"


# --- the PDF ------------------------------------------------------------------------

def pdf(pad, sheets, period, document_title):
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.platypus import (BaseDocTemplate, Flowable, Frame, KeepTogether, PageBreak, PageTemplate,
                                    Paragraph, Spacer, Table, TableStyle)

    from common import pdf_design as design
    from common.exports import FONT, _escape, _register_fonts

    _register_fonts()
    size = page_w, page_h = landscape(A4)
    margin = 12 * mm
    width = page_w - 2 * margin

    def head_of(sheet):
        code = f"{pad.code_label} : {sheet.code}" if sheet.code else ""
        return design.letterhead(width, company=pad.heading, address=pad.sub_heading, title=pad.title,
                                 subtitle=period_line(period), extra=code, logo_path=pad.logo_path)

    # Every page starts with the letterhead: as tall as the tallest one.
    header_h = max((head_of(sheet).wrap(width, page_h)[1] for sheet in sheets), default=20 * mm)

    class Section(Flowable):
        """Takes no room: tells the page drawer whose sheet this page is."""

        def __init__(self, sheet):
            super().__init__()
            self.sheet = sheet

        def wrap(self, *_args):
            return 0, 0

        def draw(self):
            self.canv._salary_sheet = self.sheet

    def draw_header(canvas, _doc):
        sheet = getattr(canvas, "_salary_sheet", None)
        if sheet is None:
            return
        canvas.saveState()
        head = head_of(sheet)
        _w, height = head.wrap(width, page_h)
        head.drawOn(canvas, margin, page_h - margin + 2 * mm - height)
        where = f"<b>Department :</b>  {_escape(sheet.department)}"
        if sheet.branch:
            where += f'  <font color="{design.MUTED}">· {_escape(sheet.branch)}</font>'
        place = Paragraph(where, design.style("dept", 9.5))
        _w, down = place.wrap(width, 20 * mm)
        place.drawOn(canvas, margin, page_h - margin + 2 * mm - height - 5 - down)
        canvas.restoreState()

    # Fewer columns, larger type.
    def looks_for(count):
        type_size = 8.6 if count <= 14 else 8 if count <= 18 else 7.2
        found = {key: design.style(f"c{key}", type_size, align=align) for key, align in (("c", 1), ("l", 0), ("r", 2))}
        found.update({f"b{key}": design.style(f"b{key}", type_size, True, align)
                      for key, align in (("c", 1), ("l", 0), ("r", 2))})
        found.update({f"h{key}": design.style(f"h{key}", type_size - 0.5, True, align, "#ffffff", 1.15)
                      for key, align in (("c", 1), ("l", 0), ("r", 2))})
        found["under"] = design.style("under", type_size - 1.4, ink=design.MUTED, leading=1.2)
        return found

    story = []
    for position, sheet in enumerate(sheets):
        columns, looks = sheet.columns, looks_for(len(sheet.columns))
        scale = width / sum(column.width * mm for column in columns)
        data = [[Paragraph(_escape(label), looks["h" + column.align])
                 for column, label in zip(columns, headers(sheet))]]
        for row in sheet.rows:
            cells = []
            for column in columns:
                value = row[column.key]
                if column.key == "name":
                    cells.append(design.name_cell(value, looks["bl"], looks["under"]))
                else:
                    text = "–" if value == 0 and column.key != "net" else _shown(value)
                    cells.append(Paragraph(_escape(text), looks[("b" if column.key == "net" else "") + column.align]))
            data.append(cells)
        first_total = next((i for i, column in enumerate(columns) if column.total), len(columns))
        total = [Paragraph(_shown(sheet.totals[column.key]), looks["b" + column.align]) if column.total else ""
                 for column in columns]
        total[0] = Paragraph("Total", looks["bl"])
        data.append(total)
        table = Table(data, colWidths=[column.width * mm * scale for column in columns], repeatRows=1)
        look = design.table_look(4, 3) + [
            ("TOPPADDING", (0, 0), (-1, 0), 5), ("BOTTOMPADDING", (0, 0), (-1, 0), 5),
            ("SPAN", (0, -1), (first_total - 1, -1)),
            ("BACKGROUND", (0, -1), (-1, -1), design.color(design.TINT)),
            ("LINEABOVE", (0, -1), (-1, -1), 1, design.color(design.NAVY)),
            ("LINEBELOW", (0, -1), (-1, -1), 1, design.color(design.NAVY))]
        for index, column in enumerate(columns):
            if column.key == "net":
                look.append(("BACKGROUND", (index, 1), (index, -2), design.color(design.SOFT)))
            elif column.key in ("remarks", "signature"):
                # Room to write: a line each side, so one signature stays in its own box.
                look.append(("LINEBEFORE", (index, 1), (index, -2), 0.4, design.color(design.LINE)))
        table.setStyle(TableStyle(look))
        words = Table([[Paragraph(f'<font color="{design.MUTED}">Amount In Words:</font>  '
                                  f"<b>{_escape(amount_in_words(sheet.totals['net']))}</b>",
                                  design.style("words", 9.5))]], colWidths=[width])
        words.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, -1), FONT), ("BACKGROUND", (0, 0), (-1, -1), design.color(design.ZEBRA)),
            ("LINEBEFORE", (0, 0), (0, -1), 2.5, design.color(design.NAVY)), ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        story += [Section(sheet), design.numbers(width, sheet.summary, strong=("Net payable",)), Spacer(1, 3 * mm),
                  table, Spacer(1, 4 * mm)]
        end = [words]
        if pad.signatures:
            gap = 6 * mm
            each = (width - gap * (len(pad.signatures) - 1)) / len(pad.signatures)
            cells, widths, over = [], [], []
            for index, label in enumerate(pad.signatures):
                if index:
                    cells.append("")
                    widths.append(gap)
                over.append(("LINEABOVE", (len(cells), 0), (len(cells), 0), 0.8, design.color(design.INK)))
                cells.append(Paragraph(_escape(label), design.style("sign", 9, True, 1)))
                widths.append(each)
            signs = Table([cells], colWidths=widths)
            signs.setStyle(TableStyle([
                *over, ("FONTNAME", (0, 0), (-1, -1), FONT), ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2), ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            end += [Spacer(1, 15 * mm), signs]
        story.append(KeepTogether(end))
        if position < len(sheets) - 1:
            story.append(PageBreak())

    buffer = io.BytesIO()
    doc = BaseDocTemplate(buffer, pagesize=size, leftMargin=margin, rightMargin=margin,
                          topMargin=margin + header_h + 7 * mm, bottomMargin=14 * mm,
                          title=document_title, author=pad.heading, initialFontName=FONT)
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="sheet",
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="sheet", frames=[frame], onPageEnd=draw_header)])
    doc.build(story, canvasmaker=design.numbered_canvas(
        document_title, size, owner_of=lambda state: id(state.get("_salary_sheet"))))
    return buffer.getvalue()


# --- the Excel file -----------------------------------------------------------------

def xlsx(pad, sheets, period):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    from common.exports import sheet_title

    book = Workbook()
    book.remove(book.active)
    thin = Side(style="thin", color="C3CDD8")
    navy, tint = PatternFill("solid", fgColor="1E3A5F"), PatternFill("solid", fgColor="E3ECF5")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    used = set()
    for sheet in sheets:
        # The designation, small under the name in the PDF, is a column here.
        at = [column.key for column in sheet.columns].index("name") + 1
        columns = [*sheet.columns[:at], DESIGNATION, *sheet.columns[at:]]
        last = get_column_letter(len(columns))
        name = sheet_title(sheet.department) or "Sheet"
        base, n = name, 2
        while name.casefold() in used:
            suffix = f" ({n})"
            name, n = base[:31 - len(suffix)] + suffix, n + 1
        used.add(name.casefold())
        ws = book.create_sheet(name)
        for index, column in enumerate(columns, start=1):
            ws.column_dimensions[get_column_letter(index)].width = max(5, round(column.width * 0.62, 1))

        row = 1

        def centred(text, size, bold=False):
            nonlocal row
            # Clear of the logo, unless the sheet has too few columns to spare two.
            first, end = (3, len(columns) - 2) if len(columns) >= 8 else (1, len(columns))
            ws.merge_cells(start_row=row, start_column=first, end_row=row, end_column=end)
            cell = ws.cell(row=row, column=first, value=text)
            cell.font = Font(size=size, bold=bold)
            cell.alignment = Alignment(horizontal="center")
            row += 1

        for text, size, bold in ((pad.heading, 14, False), (pad.sub_heading, 9, False), (pad.title, 12, True),
                                 (period_line(period), 10, True)):
            if text:
                centred(text, size, bold)
        if pad.logo_path:
            try:
                from openpyxl.drawing.image import Image

                image = Image(pad.logo_path)
                ratio = image.width / float(image.height or 1)
                image.height = 60
                image.width = min(int(60 * ratio), 140)
                ws.add_image(image, "A1")
            except Exception:  # an unreadable logo: the sheet without it
                pass
        row = max(row, 5) + 1
        ws.cell(row=row, column=1, value=f"Department :  {sheet.department}").font = Font(bold=True)
        if sheet.code:
            row += 1
            ws.cell(row=row, column=1, value=f"{pad.code_label} :  {sheet.code}").font = Font(bold=True)
        row += 2
        header_row = row
        across = {"c": "center", "l": "left", "r": "right"}
        titles = headers(sheet)
        titles.insert(at, DESIGNATION.label)
        for index, text in enumerate(titles, start=1):
            cell = ws.cell(row=row, column=index, value=text)
            cell.font, cell.fill = Font(bold=True, color="FFFFFF"), navy
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = box
        ws.row_dimensions[row].height = 30
        for person in sheet.rows:
            row += 1
            for index, column in enumerate(columns, start=1):
                value = person["name"].under if column is DESIGNATION else person[column.key]
                cell = ws.cell(row=row, column=index, value=str(value) if isinstance(value, str) else value)
                cell.border = box
                cell.alignment = Alignment(vertical="center", horizontal=across[column.align])
                if column.key == "net":
                    cell.font = Font(bold=True)
                if not isinstance(value, str) and column.key != "sl":
                    cell.number_format = "#,##0" if isinstance(value, int) else "#,##0.00"
            ws.row_dimensions[row].height = 24
        row += 1
        first_total = next((i for i, column in enumerate(columns) if column.total), len(columns))
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=first_total)
        ws.cell(row=row, column=1, value="Total")
        for index, column in enumerate(columns, start=1):
            cell = ws.cell(row=row, column=index)
            cell.border, cell.fill = box, tint
            if column.total:
                cell.value = sheet.totals[column.key]
                cell.alignment = Alignment(horizontal=across[column.align])
                cell.number_format = "#,##0" if isinstance(cell.value, int) else "#,##0.00"
            if index == 1 or column.total:
                cell.font = Font(bold=True)
        row += 2
        ws.cell(row=row, column=1, value=f"Amount In Words: {amount_in_words(sheet.totals['net'])}").font = Font(bold=True)
        if pad.signatures:
            row += 4
            span = len(columns) / len(pad.signatures)
            for n, label in enumerate(pad.signatures):
                first = int(round(n * span)) + 1
                end = max(first, int(round((n + 1) * span)))
                if end > first:
                    ws.merge_cells(start_row=row, start_column=first, end_row=row, end_column=end)
                cell = ws.cell(row=row, column=first, value=label)
                cell.font = Font(bold=True)
                cell.alignment = Alignment(horizontal="center", wrap_text=True)
                for column in range(first, end + 1):
                    ws.cell(row=row, column=column).border = Border(top=Side(style="thin", color="000000"))
        ws.page_setup.orientation = "landscape"
        ws.page_setup.paperSize = ws.PAPERSIZE_A4
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.print_title_rows = f"{header_row}:{header_row}"
        ws.print_area = f"A1:{last}{row}"
        ws.oddFooter.right.text = "Page &P of &N"
    if not sheets:
        book.create_sheet("Sheet")
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
