"""Whole-taka salary amounts (2026-12-28).

No salary amount carries paisa: what a person earns is rounded up (4,500.25 ->
4,501) and what is taken from them is rounded down (333.33 -> 333), so nobody
is paid less than their exact pay. Only the final amount of a line is rounded;
a monthly salary's day rate behind it keeps its decimals. An overtime hour's
pay is a whole taka itself (2026-12-30), so hours x rate is the amount shown.

Nothing on a salary page, payslip or sheet shows a decimal (2026-12-30): amounts
through ``shown``, hours as hours and minutes through ``clock`` / ``hours_text``
(31 minutes is 0:31, never "0.52" and never a whole hour).

Both go to the nearest paisa first: a salary divided by 30 and multiplied by
30 again can come out as 20,000.0000000000000000000001, which is not 20,001.
"""

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
WHOLE = Decimal("1")


def _whole(value, direction):
    paisa = Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)
    return paisa.quantize(WHOLE, rounding=direction).quantize(CENT)


def earned(value):
    """An amount paid to someone: up to the next whole taka."""
    return _whole(value, ROUND_CEILING)


def deducted(value):
    """An amount taken from someone: down to the whole taka."""
    return _whole(value, ROUND_FLOOR)


def shown(value):
    """``13,000`` for 13000.00. Paisa only where somebody typed them in a
    setting (a wage of 429.99): what was saved is what is shown."""
    value = Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)
    return f"{int(value):,}" if value == value.to_integral_value() else f"{value:,.2f}"


def _minutes(hours):
    return int((Decimal(str(hours or 0)) * 60).quantize(WHOLE, rounding=ROUND_HALF_UP))


def clock(hours):
    """Hours in a table: 0.52 -> ``0:31``."""
    minutes = _minutes(hours)
    return f"{'-' if minutes < 0 else ''}{abs(minutes) // 60}:{abs(minutes) % 60:02d}"


def hours_text(hours):
    """Hours in a sentence: 4 -> ``4 h``, 1.5 -> ``1 h 30 min``."""
    whole, minutes = divmod(_minutes(hours), 60)
    return " ".join(part for part in (f"{whole:,} h" if whole or not minutes else "",
                                      f"{minutes} min" if minutes else "") if part)


#: Payslip lines counted in hours; the others are counted in days.
HOUR_LINES = ("HOURS", "PAID_LEAVE", "INCOMPLETE", "OVERTIME", "DAY_OFF_WORK", "SHORT_HOURS")
OVERTIME_LINES = ("OVERTIME", "DAY_OFF_WORK")


def basis(line, pay_basis, base_rate):
    """How a payslip line was worked out, without a decimal: ``6 days x 460``,
    ``27 days x 13,000 / 30``, or only ``27 days`` when the day's value is no
    whole taka and no plain share of the salary."""
    quantity, rate, amount = Decimal(line.quantity), Decimal(line.rate), Decimal(line.amount)
    in_hours = line.code in HOUR_LINES and not (line.code == "INCOMPLETE" and line.line_type == "deduction")
    if in_hours:
        text = hours_text(quantity)
    elif quantity == 1 and amount == rate:
        return ""
    else:
        text = f"{quantity.normalize():f} day{'' if quantity == 1 else 's'}"
    whole = earned(rate) if line.code in OVERTIME_LINES else rate
    if whole == whole.to_integral_value() and abs(quantity * whole - amount) < 1:
        return f"{text} × {shown(whole)}"
    base = Decimal(base_rate or 0)
    if pay_basis == "monthly" and rate and not in_hours:
        share = (base / rate).quantize(CENT)
        if share == share.to_integral_value() and share > 1 and abs(quantity * base / share - amount) < 1:
            return f"{text} × {shown(base)} ÷ {int(share)}"
    return text
