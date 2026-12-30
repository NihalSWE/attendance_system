"""Amounts for display: 30000 -> "30,000.00".

Presentation only; stored values and calculations are untouched. Use it for
every amount shown on a page:  {% load money %} {{ record.net_pay|money }}
"""

from decimal import Decimal, InvalidOperation

from django import template

register = template.Library()


@register.filter
def money(value, places=2):
    """Thousands separators and a fixed number of decimals; blanks pass through."""
    if value is None or value == "":
        return ""
    try:
        amount = Decimal(str(value))
        places = int(places)
    except (InvalidOperation, ValueError, TypeError):
        return value
    return f"{amount:,.{places}f}"


@register.filter
def taka(value, direction="up"):
    """A salary amount: whole taka, no decimals (2026-12-30, payroll/rounding.py).
    ``taka`` for pay goes up, ``taka:"down"`` for what is taken goes down."""
    from payroll.rounding import deducted, earned, shown

    if value is None or value == "":
        return ""
    try:
        return shown((deducted if direction == "down" else earned)(Decimal(str(value))))
    except InvalidOperation:
        return value


@register.filter
def typed(value):
    """An amount from a setting, as it was typed: 13,000, or 429.99."""
    from payroll.rounding import shown

    if value is None or value == "":
        return ""
    try:
        return shown(Decimal(str(value)))
    except InvalidOperation:
        return value


@register.filter
def clock(hours):
    """Decimal hours in a table: 0.52 -> 0:31."""
    from payroll.rounding import clock as as_clock

    return as_clock(hours)


@register.filter
def hours_text(hours):
    """Decimal hours in a sentence: 4 h, 1 h 30 min."""
    from payroll.rounding import hours_text as as_text

    return as_text(hours)


def typed_number(value):
    """A saved amount back in the box it was typed in: 50000, not 50000.00."""
    value = Decimal(str(value))
    return int(value) if value == value.to_integral_value() else value


@register.filter
def whole_hours(hours):
    """For a box to type hours in: 4, or empty when the scans gave 0.52."""
    hours = Decimal(str(hours or 0))
    return str(int(hours)) if hours == hours.to_integral_value() else ""


@register.filter
def hm(minutes):
    """Minutes as hours and minutes, as the attendance calendar shows them: 95 -> "1h 35m"."""
    try:
        minutes = int(minutes or 0)
    except (ValueError, TypeError):
        return minutes
    return f"{minutes // 60}h {minutes % 60}m"


@register.filter
def qty(value, places=4):
    """A quantity: thousands separators and no trailing zeros, at most
    ``places`` decimals: 112.5000 -> "112.5", 125000 -> "125,000" (2026-11-03)."""
    if value is None or value == "":
        return ""
    try:
        amount = Decimal(str(value))
        places = int(places)
    except (InvalidOperation, ValueError, TypeError):
        return value
    text = f"{amount:,.{places}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text
