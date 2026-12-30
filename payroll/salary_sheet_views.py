"""Salary -> Salary sheet (2026-12-01): the company's own "pad" for the
printed salary sheet - logo, the lines naming the company, the sheet titles,
the code and the signature lines. Everything is optional; the sheet itself is
built in ``payroll.salary_sheet``."""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from common.tenant import use_company
from organization.company_profile import MAX_LOGO_BYTES
from organization.services import require_structure_manager
from organization.views import _company_or_redirect
from payroll import salary_sheet
from payroll.models import SalarySheetPad

PREFIX_CHARACTERS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-/")


class SalarySheetPadForm(forms.ModelForm):
    # The table's columns (2026-12-30); SL, ID, Employee and Net Payable always print.
    columns = forms.MultipleChoiceField(
        label="Columns", required=False, widget=forms.CheckboxSelectMultiple,
        choices=[(column.key, column.label) for column in salary_sheet.COLUMNS
                 if column.key not in salary_sheet.ALWAYS])

    class Meta:
        model = SalarySheetPad
        fields = ("show_logo", "logo", "heading", "sub_heading",
                  "weekly_title", "weekly_code_label", "weekly_code_prefix",
                  "monthly_title", "monthly_code_label", "monthly_code_prefix", "signatures")
        labels = {
            "show_logo": "Print a logo at the top",
            "logo": "The sheet's own logo",
            "heading": "Company line",
            "sub_heading": "Second line",
            "weekly_title": "Title",
            "weekly_code_label": "Code label",
            "weekly_code_prefix": "Code starts with",
            "monthly_title": "Title",
            "monthly_code_label": "Code label",
            "monthly_code_prefix": "Code starts with",
            "signatures": "Signature lines",
        }
        help_texts = {
            "logo": "PNG, JPG or WEBP, up to 2 MB. Leave it empty to print the company profile's logo.",
            "heading": "Printed large at the top. Empty: the company's name.",
            "sub_heading": "Printed small under it, e.g. the address. Empty: the company profile's address.",
            "weekly_code_prefix": "e.g. WW gives WW-2611-000021 (year, month, then a running number). "
                                  "Empty: no code on the sheet.",
            "monthly_code_prefix": "e.g. MS gives MS-2611-000022. Empty: no code on the sheet.",
            "signatures": "One per line, printed left to right under the table. Empty: no signature lines.",
        }
        widgets = {
            "logo": forms.ClearableFileInput(attrs={"accept": ".png,.jpg,.jpeg,.webp", "class": "input input--file"}),
            "signatures": forms.Textarea(attrs={"rows": 7}),
        }

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)
        name, address = salary_sheet.default_heading(company)
        self.fields["heading"].widget.attrs["placeholder"] = name
        self.fields["sub_heading"].widget.attrs["placeholder"] = address
        for name in ("weekly_title", "monthly_title", "weekly_code_label", "monthly_code_label"):
            self.fields[name].required = False
        self.initial["columns"] = self.instance.columns or list(salary_sheet.USUAL)
        for name, field in self.fields.items():
            if name not in ("show_logo", "logo", "columns"):
                field.widget.attrs.setdefault("class", "input")

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        if not logo or not hasattr(logo, "size") or not hasattr(logo, "content_type"):
            return logo                       # unchanged, or removed
        if not (logo.name or "").lower().endswith(salary_sheet.LOGO_SUFFIXES):
            raise ValidationError("Use a PNG, JPG or WEBP image: a printed sheet cannot draw SVG.")
        if logo.size > MAX_LOGO_BYTES:
            raise ValidationError("That image is larger than 2 MB. Use a smaller one.")
        try:
            from PIL import Image

            Image.open(logo).verify()
        except Exception:
            raise ValidationError("That file is not an image that can be read.")
        logo.seek(0)
        return logo

    def _prefix(self, name):
        value = (self.cleaned_data.get(name) or "").strip()
        if not set(value) <= PREFIX_CHARACTERS:
            raise ValidationError("Use letters, digits, - or / only.")
        return value

    def clean_weekly_code_prefix(self):
        return self._prefix("weekly_code_prefix")

    def clean_monthly_code_prefix(self):
        return self._prefix("monthly_code_prefix")

    def clean_columns(self):
        """The keys to print, or [] for the usual ones: a company that never
        chose keeps getting the sheet's own choice."""
        asked = set(self.cleaned_data.get("columns") or []) | set(salary_sheet.ALWAYS)
        if asked == set(salary_sheet.USUAL):
            return []
        return [column.key for column in salary_sheet.COLUMNS if column.key in asked]

    def clean_signatures(self):
        labels = [line.strip() for line in (self.cleaned_data.get("signatures") or "").splitlines() if line.strip()]
        if len(labels) > 8:
            raise ValidationError("Up to 8 signature lines fit across the page.")
        return "\n".join(labels)

    def clean(self):
        data = super().clean()
        # A title or label left empty goes back to its default, never blank.
        for name in ("weekly_title", "monthly_title", "weekly_code_label", "monthly_code_label"):
            if name in data and not (data.get(name) or "").strip():
                data[name] = SalarySheetPad._meta.get_field(name).default
        return data


@login_required
@require_http_methods(["GET", "POST"])
def salary_sheet_settings(request):
    company_id, bail = _company_or_redirect(request)
    if bail:
        return bail
    membership = require_structure_manager(request.user, company_id)
    company = membership.company
    pad = salary_sheet.saved_pad(company_id)
    form = SalarySheetPadForm(request.POST or None, request.FILES or None, instance=pad, company=company)
    if request.method == "POST" and form.is_valid():
        with use_company(company_id):
            saved = form.save(commit=False)
            saved.columns = form.cleaned_data["columns"]
            saved.company_id = company_id
            if saved.pk is None:
                saved.created_by = request.user
            saved.updated_by = request.user
            saved.save()
        messages.success(request, "Salary sheet saved. The next PDF or Excel download uses it.")
        return redirect("payroll:salary_sheet_settings")
    return render(request, "payroll/salary_sheet_settings.html", {
        "form": form,
        "pad": pad,
        "weekly": salary_sheet.pad_for(company, weekly=True),
        "monthly": salary_sheet.pad_for(company, weekly=False),
        "company": company,
        "logo_url": _logo_url(pad, company),
        "sheet_columns": [column.label for column in salary_sheet.COLUMNS
                          if column.key in (salary_sheet.pad_for(company, weekly=True).columns or salary_sheet.USUAL)],
    })


def _logo_url(pad, company):
    """The logo the sheet prints, for the preview; "" for none that can be drawn."""
    from common.pdf_design import logo_picture

    if not pad.show_logo:
        return ""
    for file in (pad.logo, company.logo):
        path = salary_sheet._file_path(file)
        if path:
            return file.url if logo_picture(path) is not None else ""
    return ""
