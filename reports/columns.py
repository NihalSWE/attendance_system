"""Which columns a report shows (2026-12-30).

A report knows many columns and opens with the few most people read
(``Column.shown``). The Columns button offers the rest: ``col=`` in the
address, once per column, so the page, its Excel and its PDF agree. What was
chosen is remembered for that report while the person stays signed in.

A grid's days are one choice ("Each day"), not thirty-one: they share a key.
"""

from dataclasses import dataclass, replace

from django.utils.text import slugify

#: The address parameter, and the hidden field that says "the box was sent"
#: (every tick taken off sends no ``col`` at all).
PARAM, SENT = "col", "cols"
SESSION = "report_columns_2"        # 2: the week's days became a choice too
#: Never taken off: a row without its person says nothing.
ALWAYS = ("employee-id", "name", "employee", "date")


@dataclass
class Choice:
    key: str
    label: str
    on: bool
    fixed: bool = False


def key_of(column):
    return column.key or slugify(column.label)


def _keys(result):
    keys = []
    for column in result.columns:
        key = key_of(column)
        if key not in keys:
            keys.append(key)
    return keys


def defaults(result):
    return [key for key in _keys(result)
            if any(column.shown for column in result.columns if key_of(column) == key)]


def chosen(request, slug, result):
    """The keys to show: what the address asks for, else what was chosen
    before, else the report's own."""
    known = _keys(result)
    saved = request.session.get(SESSION, {}) if hasattr(request, "session") else {}
    if request.GET.get(SENT) == "default":
        if slug in saved:
            request.session[SESSION] = {name: keys for name, keys in saved.items() if name != slug}
        return defaults(result)
    if request.GET.get(SENT) or PARAM in request.GET:
        asked = [key for key in request.GET.getlist(PARAM) if key in known]
        if hasattr(request, "session"):
            # The filter form always sends its ticks: the usual ones are no choice.
            kept = {name: keys for name, keys in saved.items() if name != slug}
            if set(asked) - set(ALWAYS) != set(defaults(result)) - set(ALWAYS):
                kept[slug] = asked
            if kept != saved:
                request.session[SESSION] = kept
        return asked
    if slug in saved:
        return [key for key in saved[slug] if key in known]
    return defaults(result)


def choices(result, keys):
    """The boxes of the Columns button, in the table's order."""
    found = {}
    for column in result.columns:
        key = key_of(column)
        if key not in found:
            found[key] = Choice(key, column.group or column.label, key in keys or key in ALWAYS, key in ALWAYS)
    return list(found.values())


def narrowed(result, keys=None):
    """``result`` with only these columns (its own default ones when None)."""
    keys = defaults(result) if keys is None else keys
    kept = [index for index, column in enumerate(result.columns)
            if key_of(column) in keys or key_of(column) in ALWAYS]
    if len(kept) == len(result.columns):
        return result
    columns = [result.columns[index] for index in kept]
    days = any(column.kind == "code" for column in columns)
    # "Difference: worked less expected." explains a column: gone with it.
    hidden = {column.label for index, column in enumerate(result.columns) if index not in kept}
    note = ". ".join(part for part in result.note.removesuffix(".").split(". ")
                     if part.partition(":")[0] not in hidden)
    note += "." if note and result.note.endswith(".") else ""
    return replace(result, columns=columns, rows=[[row[index] for index in kept] for row in result.rows],
                   # The letters mean nothing once the days are not shown.
                   grid=result.grid and days, note=note, legend=result.legend if days else "",
                   legend_items=result.legend_items if days else [])
