"""The salary sheet (2026-12-01): the client's own "Weekly Wage" layout, as a
PDF and as an Excel file, one sheet per department.

The "pad" (``SalarySheetPad``, Salary -> Salary sheet) is the company's own
header and footer, all optional:

- **Top of every page**: logo; one line naming the company and its address;
  the sheet's title ("Weekly Wage"); "From 21 Nov 2026 To 26 Nov 2026"; the
  sheet's code ("Wage Code : WW-2611-000021") and "Department : ...".
- **The table**: SL, Employee Code, Name, Working Day, Daily Wage, Total Wage,
  OT Hour, OT Rate, OT Amount, Total Amount, Penalty, Net Payable, Remarks,
  Signature; a Total row; "Amount In Words".
- **After the table**: the signature lines (Prepared By, Checked By, ...).
- **Bottom of every page**: "Page 1 OF 2", counted per department.

What each column holds, from the generated payslip:

- *Working Day*: daily pay - the paid days (worked, and paid holidays / weekly
  offs); otherwise the days worked (a short day counts as one;
  it counted half until 2026-12-28).
- *Daily Wage*: the pay rate ("Salary" on a sheet of monthly staff).
- *Total Wage*: everything earned except overtime (basic, allowances, bonus).
- *OT Rate*: one overtime hour's pay - the payslip's overtime rate, or for
  someone with no overtime, what an hour would pay (a day's pay ÷ the shift's
  hours × the overtime multiplier), as the client's sheet shows.
- *Total Amount* = Total Wage + OT Amount (gross); *Penalty*: every
  deduction; *Net Payable*: net pay.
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
#: Column positions: the rate heading changes, the rest never.
COLUMNS = ["SL", "Employee Code", "Name", "Working Day", "Daily Wage", "Total Wage", "OT Hour", "OT Rate",
           "OT Amount", "Total Amount", "Penalty", "Net Payable", "Remarks", "Signature"]
#: The columns the Total row adds up (the client's sheet: wage and money).
TOTALLED = (5, 8, 9, 10, 11)
NUMERIC = (3, 4, 5, 6, 7, 8, 9, 10, 11)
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
    rows: list
    totals: dict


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


def build(company_id, run, by_department, pad, year, month):
    """``[Sheet]``: one per department, in the order the Salary page shows them."""
    from payroll.models import PayrollLine

    records = [record for group in by_department for record in group["records"]]
    with use_company(company_id):
        lines = {}
        for line in PayrollLine.objects.filter(payroll_record__in=records,
                                               code__in=OVERTIME_CODES + PAID_DAY_CODES):
            lines.setdefault(line.payroll_record_id, []).append(line)
    no_overtime = [r for r in records if not any(l.code in OVERTIME_CODES for l in lines.get(r.pk, ()))]
    hourly = _hourly_rates(company_id, run, no_overtime)

    sheets = []
    for group in by_department:
        rows, bases = [], set()
        totals = {index: ZERO for index in TOTALLED}
        for number, record in enumerate(sorted(group["records"], key=_code_order), start=1):
            snapshot = record.calculation_snapshot or {}
            basis = snapshot.get("pay_basis", "")
            bases.add(basis)
            counts = snapshot.get("counts") or {}
            own = lines.get(record.pk, [])
            if basis == "daily":
                # A short day is paid by the hour on a line of its own, and is a day worked.
                working = (sum((l.quantity for l in own if l.code in PAID_DAY_CODES), ZERO)
                           + counts.get("short_days", 0))
            else:
                working = (Decimal(counts.get("present", 0)) + Decimal(counts.get("incomplete", 0))
                           + Decimal(counts.get("half_day", 0))
                           # Until 2026-12-28 a half day paid, and counted, half.
                           / (2 if "half_day_pay" in (snapshot.get("rules") or {}) else 1))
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
            row = [number, placement.employee_code if placement else "", record.employee.full_name,
                   _whole(working.normalize() if working else ZERO), _whole(snapshot.get("base_rate") or 0),
                   _whole(gross - ot_amount), _whole(ot_hours), _whole(ot_rate), _whole(ot_amount),
                   _whole(gross), _whole(record.total_deductions), _whole(record.net_pay), "", ""]
            for index in TOTALLED:
                totals[index] += Decimal(row[index])
            rows.append(row)
        rate_header = RATE_HEADERS.get(next(iter(bases)), "Rate") if len(bases) == 1 else "Rate"
        sheets.append(Sheet(
            department=group["name"], branch=group["branch"],
            code=code_for(company_id, run.payroll_period, run.pay_group, group["id"], pad.code_prefix, year, month),
            rate_header=rate_header, rows=rows, totals={k: _whole(v) for k, v in totals.items()}))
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
    row = list(COLUMNS)
    row[4] = sheet.rate_header
    return row


def period_line(period):
    return f"From {period.start_date:%d %b %Y} To {period.end_date:%d %b %Y}"


# --- the PDF ------------------------------------------------------------------------

def pdf(pad, sheets, period, document_title):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import (BaseDocTemplate, Flowable, Frame, KeepTogether, PageBreak, PageTemplate,
                                    Paragraph, Spacer, Table, TableStyle)

    from common.exports import FONT, FONT_BOLD, _register_fonts
    from sales.invoice_pdf import _esc

    _register_fonts()
    page_w, page_h = landscape(A4)
    margin = 10 * mm
    width = page_w - 2 * margin

    def style(name, size, bold=False, align=TA_LEFT):
        return ParagraphStyle(name, fontName=FONT_BOLD if bold else FONT, fontSize=size,
                              leading=size * 1.3, alignment=align, shaping=1)

    s = {"company": style("co", 14, align=TA_CENTER), "address": style("ad", 9, align=TA_CENTER),
         "title": style("ti", 12, True, TA_CENTER), "period": style("pe", 9.5, True, TA_CENTER),
         "meta": style("me", 9.5), "meta_c": style("mc", 9.5, align=TA_CENTER),
         "head": style("he", 8.6, True, TA_CENTER), "cell": style("ce", 8.6), "cell_c": style("cc", 8.6, align=TA_CENTER),
         "cell_r": style("cr", 8.6, align=TA_RIGHT), "total": style("to", 8.8, True), "total_r": style("tr", 8.8, True, TA_RIGHT),
         "words": style("wo", 9.5, True), "sign": style("si", 9.5, True, TA_CENTER)}

    # The header's height: logo row and the lines under it.
    lines = [(pad.heading, "company"), (pad.sub_heading, "address"), (pad.title, "title")]
    header_h = 6 * mm + sum(s[key].leading for text, key in lines if text) + s["period"].leading + 16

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
        canvas.saveState()
        top = page_h - margin
        if pad.logo_path:
            try:
                from reportlab.lib.utils import ImageReader

                image = ImageReader(pad.logo_path)
                iw, ih = image.getSize()
                h = 18 * mm
                w = min(h * iw / float(ih or 1), 40 * mm)
                canvas.drawImage(image, margin + 6 * mm, top - h, width=w, height=h, mask="auto",
                                 preserveAspectRatio=True)
            except Exception:  # an unreadable logo: the header without it
                pass
        y = top
        for text, key in lines + [(period_line(period), "period")]:
            if not text:
                continue
            para = Paragraph(_esc(text), s[key])
            _w, h = para.wrap(width - 100 * mm, 40 * mm)
            y -= h
            para.drawOn(canvas, margin + 50 * mm, y)
        if sheet is not None:
            y -= 6
            if sheet.code:
                code = Paragraph(f"<b>{_esc(pad.code_label)}</b> :  {_esc(sheet.code)}", s["meta"])
                _w, h = code.wrap(90 * mm, 20 * mm)
                code.drawOn(canvas, margin + 12 * mm, y - h)
            dept = Paragraph(f"<b>Department</b> :  {_esc(sheet.department)}", s["meta_c"])
            _w, h = dept.wrap(width - 100 * mm, 20 * mm)
            dept.drawOn(canvas, margin + 50 * mm, y - h)
        canvas.restoreState()

    class NumberedCanvas(Canvas):
        """Two passes: "Page 1 OF 2" needs each department's page count."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._pages = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            owners = [id(state.get("_salary_sheet")) for state in self._pages]
            for index, state in enumerate(self._pages):
                self.__dict__.update(state)
                owner = owners[index]
                of = owners.count(owner)
                number = owners[:index + 1].count(owner)
                self.setFont(FONT, 8.5)
                self.drawRightString(page_w - margin - 4 * mm, 6 * mm, f"Page {number} OF {of}")
                super().showPage()
            super().save()

    widths_mm = [9, 20, 36, 19, 17, 20, 13, 15, 18, 20, 17, 19, 24, 30]
    scale = width / sum(w * mm for w in widths_mm)
    widths = [w * mm * scale for w in widths_mm]

    story = []
    for position, sheet in enumerate(sheets):
        head = [Paragraph(_esc(h), s["head"]) for h in headers(sheet)]
        data = [head]
        for row in sheet.rows:
            cells = []
            for index, value in enumerate(row):
                key = "cell" if index == 2 else "cell_c" if index in (0, 1, 3, 4, 6, 7) else "cell_r"
                cells.append(Paragraph(_esc(_shown(value)), s[key]))
            data.append(cells)
        total = ["" for _ in COLUMNS]
        total[0] = Paragraph("Total", s["total"])
        for index in TOTALLED:
            total[index] = Paragraph(_shown(sheet.totals[index]), s["total_r"])
        data.append(total)
        table = Table(data, colWidths=widths, repeatRows=1)
        table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#555555")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("SPAN", (0, -1), (4, -1)),
            ("TOPPADDING", (0, 1), (-1, -2), 7), ("BOTTOMPADDING", (0, 1), (-1, -2), 7),
            ("TOPPADDING", (0, 0), (-1, 0), 3), ("BOTTOMPADDING", (0, 0), (-1, 0), 3),
        ]))
        story += [Section(sheet), table, Spacer(1, 4 * mm),
                  Paragraph(f"Amount In Words: {_esc(amount_in_words(sheet.totals[11]))}", s["words"])]
        if pad.signatures:
            cells = [[Paragraph(_esc(label), s["sign"]) for label in pad.signatures]]
            gap = width / len(pad.signatures)
            signs = Table(cells, colWidths=[gap] * len(pad.signatures))
            signs.setStyle(TableStyle([
                *[("LINEABOVE", (i, 0), (i, 0), 0.7, colors.black) for i in range(len(pad.signatures))],
                ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 3), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story.append(KeepTogether([Spacer(1, 18 * mm), signs]))
        if position < len(sheets) - 1:
            story.append(PageBreak())

    buffer = io.BytesIO()
    doc = BaseDocTemplate(buffer, pagesize=landscape(A4), leftMargin=margin, rightMargin=margin,
                          topMargin=margin + header_h + 8 * mm, bottomMargin=14 * mm,
                          title=document_title, author=pad.heading)
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="sheet",
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="sheet", frames=[frame], onPageEnd=draw_header)])
    doc.build(story, canvasmaker=NumberedCanvas)
    return buffer.getvalue()


# --- the Excel file -----------------------------------------------------------------

def xlsx(pad, sheets, period):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side
    from openpyxl.utils import get_column_letter

    from common.exports import sheet_title

    book = Workbook()
    book.remove(book.active)
    thin = Side(style="thin", color="555555")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    widths = [5, 12, 24, 9, 10, 11, 7, 9, 10, 12, 9, 12, 14, 16]
    last = get_column_letter(len(COLUMNS))
    used = set()
    for sheet in sheets:
        name = sheet_title(sheet.department) or "Sheet"
        base, n = name, 2
        while name.casefold() in used:
            suffix = f" ({n})"
            name, n = base[:31 - len(suffix)] + suffix, n + 1
        used.add(name.casefold())
        ws = book.create_sheet(name)
        for index, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(index)].width = w

        row = 1

        def centred(text, size, bold=False):
            nonlocal row
            ws.merge_cells(f"C{row}:{get_column_letter(len(COLUMNS) - 2)}{row}")
            cell = ws.cell(row=row, column=3, value=text)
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
        if sheet.code:
            ws.cell(row=row, column=2, value=f"{pad.code_label} :  {sheet.code}").font = Font(bold=True)
        ws.merge_cells(f"E{row}:J{row}")
        cell = ws.cell(row=row, column=5, value=f"Department :  {sheet.department}")
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")
        row += 2
        header_row = row
        for index, text in enumerate(headers(sheet), start=1):
            cell = ws.cell(row=row, column=index, value=text)
            cell.font = Font(bold=True)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = box
        ws.row_dimensions[row].height = 30
        for values in sheet.rows:
            row += 1
            for index, value in enumerate(values, start=1):
                cell = ws.cell(row=row, column=index, value=value)
                cell.border = box
                cell.alignment = Alignment(vertical="center",
                                           horizontal="left" if index == 3 else
                                           "center" if index - 1 in (0, 1, 3, 4, 6, 7) else "right")
                if index - 1 in NUMERIC and not isinstance(value, str):
                    cell.number_format = "#,##0" if isinstance(value, int) else "#,##0.00"
            ws.row_dimensions[row].height = 24
        row += 1
        ws.merge_cells(f"A{row}:E{row}")
        ws.cell(row=row, column=1, value="Total").font = Font(bold=True)
        for index in range(1, len(COLUMNS) + 1):
            ws.cell(row=row, column=index).border = box
        for index in TOTALLED:
            value = sheet.totals[index]
            cell = ws.cell(row=row, column=index + 1, value=value)
            cell.font = Font(bold=True)
            cell.number_format = "#,##0" if isinstance(value, int) else "#,##0.00"
        row += 2
        ws.cell(row=row, column=1, value=f"Amount In Words: {amount_in_words(sheet.totals[11])}").font = Font(bold=True)
        if pad.signatures:
            row += 4
            span = len(COLUMNS) / len(pad.signatures)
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
        ws.oddFooter.right.text = "Page &P OF &N"
    if not sheets:
        book.create_sheet("Sheet")
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
