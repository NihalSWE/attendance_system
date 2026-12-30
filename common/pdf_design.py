"""How every printed document looks (2026-12-30): one letterhead, one table.

The company's own paper: its logo, name, address, phone and email across the
top, the document's name under a rule, then a ruled table that is easy to read
across and to sign on. ``common.exports.table_pdf`` (all lists and reports)
and ``payroll.salary_sheet.pdf`` draw from these pieces.
"""

from dataclasses import dataclass

INK, ACCENT = "#1f2421", "#1d5c47"
MUTED, LINE = "#66706a", "#bccac2"
TINT, PALE = "#e4efe9", "#f3f8f5"
TONES = {"success": "#2f6b34", "warning": "#8a5a0b", "danger": "#b3372b", "info": "#2f5d7c", "neutral": "#7a8490"}


@dataclass
class Letterhead:
    """What the top of the paper says about the company."""

    name: str = ""
    address: str = ""
    contact: str = ""
    logo_path: str = ""


def of_company(company):
    """The company's letterhead: its choices on Salary > Salary sheet, else its profile."""
    from payroll.salary_sheet import pad_for

    pad = pad_for(company, weekly=False)
    return Letterhead(pad.heading, pad.sub_heading, pad.contact, pad.logo_path)


def color(value):
    from reportlab.lib import colors

    return colors.HexColor(value)


def style(name, size, bold=False, align=0, ink=INK, leading=1.3):
    """A paragraph style in the bundled font, shaped for Bangla."""
    from reportlab.lib.styles import ParagraphStyle

    from common.exports import FONT, FONT_BOLD

    return ParagraphStyle(name, fontName=FONT_BOLD if bold else FONT, fontSize=size, leading=size * leading,
                          alignment=align, textColor=color(ink), shaping=1)


def logo_picture(path):
    """The logo file as a PNG in memory, or None when there is none that can be drawn.

    Read whole first: a missing, damaged or half-uploaded file leaves the
    document without a logo, never broken. A WEBP becomes a PNG on the way.
    """
    import io

    from PIL import Image

    if not path:
        return None
    try:
        with Image.open(path) as source:
            picture = source.convert("RGBA")
        picture.thumbnail((900, 900))       # sharp in print, small in the file
        ready = io.BytesIO()
        picture.save(ready, "PNG")
    except Exception:
        return None
    ready.seek(0)
    return ready


def logo(path, height, width):
    """The logo as a flowable no larger than this, or None."""
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image

    picture = logo_picture(path)
    if picture is None:
        return None
    across, down = ImageReader(picture).getSize()
    ratio = min(width / float(across), height / float(down))
    picture.seek(0)
    return Image(picture, width=across * ratio, height=down * ratio, mask="auto")


def _info(pairs, name, align):
    from reportlab.platypus import Paragraph

    from common.exports import _escape

    look = style(name, 8.6, align=align, leading=1.4)
    return [Paragraph(f'<font color="{MUTED}">{_escape(label)} :</font>  <b>{_escape(str(value))}</b>', look)
            for label, value in pairs if value not in (None, "")] or ""


def letterhead(width, head, *, title="", subtitle="", left=(), right=()):
    """The company across the top - logo at the left, the words in the middle -
    and under the rule the document's name between ``left`` and ``right``,
    each a few ``(label, value)``."""
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Table, TableStyle

    from common.exports import FONT, _escape

    bare = [("FONTNAME", (0, 0), (-1, -1), FONT), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]
    words = [Paragraph(_escape(text), look) for text, look in (
        (head.name, style("lh-name", 18, True, 1, ACCENT, 1.25)),
        (head.address, style("lh-address", 9, False, 1, INK)),
        (head.contact, style("lh-contact", 8.4, False, 1, MUTED))) if text]
    side = 42 * mm
    top = Table([[logo(head.logo_path, 20 * mm, side - 4 * mm) or "", words, ""]],
                colWidths=[side, width - 2 * side, side])
    top.setStyle(TableStyle(bare))
    name = [Paragraph(_escape(title), style("lh-title", 13, True, 1, INK, 1.25))] if title else []
    if subtitle:
        name.append(Paragraph(_escape(subtitle), style("lh-period", 9.4, True, 1, ACCENT)))
    band = Table([[_info(left, "lh-left", 0), name or "", _info(right, "lh-right", 2)]],
                 colWidths=[width * 0.34, width * 0.32, width * 0.34])
    band.setStyle(TableStyle(bare))
    whole = Table([[top], [band]], colWidths=[width])
    whole.setStyle(TableStyle(bare + [
        ("BOTTOMPADDING", (0, 0), (0, 0), 6), ("TOPPADDING", (0, 1), (0, 1), 6), ("BOTTOMPADDING", (0, 1), (0, 1), 7),
        ("LINEBELOW", (0, 0), (0, 0), 1.8, color(ACCENT))]))
    return whole


def said(pairs):
    """A report's few numbers in one line of text."""
    from reportlab.platypus import Paragraph

    from common.exports import _escape

    text = "     ".join(f'<font color="{MUTED}">{_escape(str(label))} :</font> <b>{_escape(str(value))}</b>'
                        for label, value in pairs)
    return Paragraph(text.replace("     ", "&nbsp;&nbsp;&nbsp; "), style("said", 8.6)) if text else None


def table_look(padding=3.2, side=4):
    """The table's lines and colours; the first row is the heading."""
    from common.exports import FONT

    return [
        ("FONTNAME", (0, 0), (-1, -1), FONT),    # not the table default, Helvetica
        ("BACKGROUND", (0, 0), (-1, 0), color(TINT)),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, color(LINE)),
        ("BOX", (0, 0), (-1, -1), 0.8, color(ACCENT)),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, color(ACCENT)),
        ("LINEBELOW", (0, "splitlast"), (-1, "splitlast"), 0.8, color(ACCENT)),     # a page's last row
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), padding), ("BOTTOMPADDING", (0, 0), (-1, -1), padding),
        ("LEFTPADDING", (0, 0), (-1, -1), side), ("RIGHTPADDING", (0, 0), (-1, -1), side),
    ]


def total_look():
    """The last row, adding up the ones above."""
    return [("BACKGROUND", (0, -1), (-1, -1), color(TINT)), ("LINEABOVE", (0, -1), (-1, -1), 0.8, color(ACCENT))]


def name_cell(value, look, under_look):
    """A name, with what stands small under it (designation, department)."""
    from reportlab.platypus import Paragraph

    from common.exports import _escape

    under = getattr(value, "under", "")
    parts = [Paragraph(_escape(str(value)), look)]
    if under:
        parts.append(Paragraph(_escape(under), under_look))
    return parts


def numbered_canvas(left, size, owner_of=None):
    """A canvas that ends each page "Page 1 of 3" (``owner_of(state)``: counted
    per part of the document), with ``left`` in the other corner."""
    from reportlab.lib.units import mm
    from reportlab.pdfgen.canvas import Canvas

    from common.exports import FONT

    class Numbered(Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._pages = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            owners = [owner_of(state) if owner_of else None for state in self._pages]
            for index, state in enumerate(self._pages):
                self.__dict__.update(state)
                number, of = owners[:index + 1].count(owners[index]), owners.count(owners[index])
                self.setStrokeColor(color(LINE))
                self.setLineWidth(0.5)
                self.line(12 * mm, 10.5 * mm, size[0] - 12 * mm, 10.5 * mm)
                self.setFillColor(color(MUTED))
                self.setFont(FONT, 7)
                self.drawString(12 * mm, 6.5 * mm, left, shaping=True)
                self.drawRightString(size[0] - 12 * mm, 6.5 * mm, f"Page {number} of {of}")
                super().showPage()
            super().save()

    return Numbered
