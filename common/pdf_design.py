"""How every printed list looks (2026-12-30): one letterhead, one table.

A quiet navy-and-grey design that also prints well in black and white: the
company on the left and the document's name on the right, a strip of the
important numbers, a dark heading row, light stripes, no boxes round the
cells. ``common.exports.table_pdf`` (all lists and reports) and
``payroll.salary_sheet.pdf`` draw from these pieces.
"""

INK, NAVY, BLUE = "#1b2430", "#1e3a5f", "#2f6b9a"
MUTED, FAINT, LINE = "#5f6b7a", "#9aa5b1", "#d8e0e8"
SOFT, ZEBRA, TINT = "#eef3f8", "#f7f9fc", "#e3ecf5"
TONES = {"success": "#2f6b34", "warning": "#8a5a0b", "danger": "#b3372b", "info": "#2f5d7c", "neutral": "#7a8490"}


def color(value):
    from reportlab.lib import colors

    return colors.HexColor(value)


def style(name, size, bold=False, align=0, ink=INK, leading=1.3):
    """A paragraph style in the bundled font, shaped for Bangla."""
    from reportlab.lib.styles import ParagraphStyle

    from common.exports import FONT, FONT_BOLD

    return ParagraphStyle(name, fontName=FONT_BOLD if bold else FONT, fontSize=size, leading=size * leading,
                          alignment=align, textColor=color(ink), shaping=1)


def logo(path, height, width):
    """The logo as a flowable no larger than this, or None when it cannot be read."""
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image

    if not path:
        return None
    try:
        across, down = ImageReader(path).getSize()
        ratio = min(width / float(across or 1), height / float(down or 1))
        return Image(path, width=across * ratio, height=down * ratio, mask="auto")
    except Exception:  # an unreadable logo: the letterhead without it
        return None


def letterhead(width, *, company, address="", title="", subtitle="", extra="", logo_path=""):
    """Company on the left, the document's name on the right, a navy line under both."""
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Table, TableStyle

    from common.exports import FONT, _escape

    left = [Paragraph(_escape(company), style("lh-co", 14, True, ink=NAVY))]
    if address:
        left.append(Paragraph(_escape(address), style("lh-ad", 8, ink=MUTED)))
    right = [Paragraph(_escape(text), look) for text, look in (
        (title, style("lh-ti", 13, True, 2)), (subtitle, style("lh-su", 9, True, 2, BLUE)),
        (extra, style("lh-ex", 8, False, 2, MUTED))) if text]
    picture = logo(logo_path, 15 * mm, 34 * mm)
    cells, widths = [left, right], [width * 0.52, width * 0.48]
    if picture is not None:
        space = picture.drawWidth + 5 * mm
        cells, widths = [picture] + cells, [space, width * 0.52 - space, width * 0.48]
    head = Table([cells], colWidths=widths)
    head.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), FONT), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LINEBELOW", (0, 0), (-1, -1), 1.4, color(NAVY))]))
    return head


#: Words of a number that call for a colour when it is not zero.
ALERTS = {"Absent": "danger", "Late": "warning", "Present": "success", "Leave": "info"}


def numbers(width, pairs, strong=()):
    """The strip of important numbers: ``(label, value)``; ``strong`` ones on navy."""
    from reportlab.platypus import Paragraph, Table, TableStyle

    from common.exports import FONT, _escape

    pairs = [(str(label), str(value)) for label, value in pairs]
    if not pairs:
        return None
    value_size = 12 if len(pairs) <= 8 else 10
    cells, look = [], [
        ("FONTNAME", (0, 0), (-1, -1), FONT), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("BACKGROUND", (0, 0), (-1, -1), color(SOFT)), ("LINEAFTER", (0, 0), (-2, -1), 3, color("#ffffff"))]
    for index, (label, value) in enumerate(pairs):
        dark = label in strong
        ink = "#ffffff" if dark else TONES[ALERTS[label]] if label in ALERTS and value not in ("0", "") else INK
        cells.append([Paragraph(_escape(value), style(f"nu-v{index}", value_size, True, ink=ink, leading=1.2)),
                      Paragraph(_escape(label), style(f"nu-l{index}", 7.2, ink="#dbe6f1" if dark else MUTED))])
        if dark:
            look.append(("BACKGROUND", (index, 0), (index, 0), color(NAVY)))
    strip = Table([cells], colWidths=[width / len(pairs)] * len(pairs))
    strip.setStyle(TableStyle(look))
    return strip


def table_look(padding=3.2, side=4):
    """The table's lines and colours; the first row is the heading."""
    from common.exports import FONT

    return [
        ("FONTNAME", (0, 0), (-1, -1), FONT),    # not the table default, Helvetica
        ("BACKGROUND", (0, 0), (-1, 0), color(NAVY)),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [color("#ffffff"), color(ZEBRA)]),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, color(LINE)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), padding), ("BOTTOMPADDING", (0, 0), (-1, -1), padding),
        ("LEFTPADDING", (0, 0), (-1, -1), side), ("RIGHTPADDING", (0, 0), (-1, -1), side),
    ]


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
