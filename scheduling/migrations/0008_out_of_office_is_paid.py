"""Time out of office is always paid, an hour unless the shift says otherwise
(2026-12-30): the "break is paid" choice is gone, and a shift that never had
an allowance gets the hour."""

from django.db import migrations, models


def an_hour_for_every_shift(apps, schema_editor):
    apps.get_model("scheduling", "Shift")._base_manager.filter(
        default_break_minutes=0, scheduled_minutes__gt=60).update(default_break_minutes=60)


class Migration(migrations.Migration):

    dependencies = [
        ("scheduling", "0007_working_day"),
        # Reads break_is_paid to find the days to measure again, so it goes first.
        ("attendance", "0014_out_of_office_is_paid"),
    ]

    operations = [
        migrations.RemoveField(model_name="shift", name="break_is_paid"),
        migrations.AlterField(
            model_name="shift", name="default_break_minutes",
            field=models.PositiveIntegerField(default=60),
        ),
        migrations.AlterField(
            model_name="companyattendancesettings", name="punch_pairing_strategy",
            field=models.CharField(
                choices=[("alternating", "Scans alternate in and out - time out of office is measured"),
                         ("first_last", "First scan is the check-in, last scan the check-out")],
                default="alternating", max_length=32),
        ),
        migrations.RunPython(an_hour_for_every_shift, migrations.RunPython.noop),
    ]
