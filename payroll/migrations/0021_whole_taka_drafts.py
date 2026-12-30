"""Salary drafts generated before 2026-12-28 still carry paisa: their amounts
become whole taka by the agreed rule (payroll/rounding.py) - what is earned
goes up, what is taken goes down - without generating the salary again.

Only drafts. A salary waiting for approval or finalised keeps its amounts, and
no day, hour, rate or absence changes: only the paisa of each line, and the
totals added up from the lines again.
"""

from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from django.db import migrations

ONE, CENT = Decimal("1"), Decimal("0.01")


def whole(amount, kind):
    return amount.quantize(ONE, rounding=ROUND_CEILING if kind == "earning" else ROUND_FLOOR).quantize(CENT)


def forwards(apps, schema_editor):
    Run = apps.get_model("payroll", "PayrollRun")
    Record = apps.get_model("payroll", "PayrollRecord")
    Line = apps.get_model("payroll", "PayrollLine")
    Penalty = apps.get_model("payroll", "PenaltyAssessment")

    for run in Run._base_manager.filter(status="draft").order_by("pk"):
        lines_of = {}
        for line in Line._base_manager.filter(payroll_record__payroll_run_id=run.pk):
            lines_of.setdefault(line.payroll_record_id, []).append(line)
        changed_lines, changed_records, penalties = [], [], {}
        totals = {"gross": Decimal("0"), "deductions": Decimal("0"), "net": Decimal("0")}
        for record in Record._base_manager.filter(payroll_run_id=run.pk):
            sums = {"earning": Decimal("0"), "deduction": Decimal("0")}
            before = {"earning": Decimal("0"), "deduction": Decimal("0")}
            touched = []
            for line in lines_of.get(record.pk, ()):
                amount = whole(line.amount, line.line_type)
                before[line.line_type] += line.amount
                sums[line.line_type] += amount
                if amount != line.amount:
                    line.amount = amount
                    touched.append(line)
                    if line.penalty_assessment_id:
                        penalties[line.penalty_assessment_id] = amount
            # Totals are added up again only where they were the lines' sum.
            if touched and (before["earning"], before["deduction"]) == (record.gross_earnings, record.total_deductions):
                changed_lines += touched
                record.gross_earnings, record.total_deductions = sums["earning"], sums["deduction"]
                record.net_pay = record.gross_earnings - record.total_deductions
                changed_records.append(record)
            totals["gross"] += record.gross_earnings
            totals["deductions"] += record.total_deductions
            totals["net"] += record.net_pay
        if not changed_records:
            continue
        Line._base_manager.bulk_update(changed_lines, ["amount"], batch_size=500)
        Record._base_manager.bulk_update(changed_records, ["gross_earnings", "total_deductions", "net_pay"],
                                         batch_size=500)
        for pk, amount in penalties.items():
            Penalty._base_manager.filter(pk=pk).update(deduction_amount=amount)
        snapshot = dict(run.totals_snapshot or {})
        snapshot.update({key: str(value.quantize(CENT)) for key, value in totals.items()})
        Run._base_manager.filter(pk=run.pk).update(totals_snapshot=snapshot)


class Migration(migrations.Migration):

    dependencies = [("payroll", "0020_salary_sheet_columns")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
