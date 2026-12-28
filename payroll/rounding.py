"""Whole-taka salary amounts (2026-12-28).

No salary amount carries paisa: what a person earns is rounded up (4,500.25 ->
4,501) and what is taken from them is rounded down (333.33 -> 333), so nobody
is paid less than their exact pay. Only the final amount of a line is rounded;
the day's or hour's rate behind it keeps its decimals.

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
