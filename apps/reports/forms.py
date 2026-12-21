from django import forms

from apps.core.components import REPORT_DETAILS_MAX, REPORT_NOTE_MAX, REPORT_REASONS
from apps.core.forms import StyledFormMixin


class ReportForm(StyledFormMixin, forms.Form):
    reason = forms.ChoiceField(
        label='What is wrong?', widget=forms.RadioSelect, choices=REPORT_REASONS,
        error_messages={'required': 'Please choose a reason.', 'invalid_choice': 'Please choose a reason.'})
    details = forms.CharField(
        label='Details (optional)', required=False, max_length=REPORT_DETAILS_MAX,
        widget=forms.Textarea(attrs={'rows': 4}),
        help_text=f'Up to {REPORT_DETAILS_MAX} characters. Only the administrators can read this.',
        error_messages={'max_length': f'The details can have at most {REPORT_DETAILS_MAX} characters.'})


class ReviewForm(StyledFormMixin, forms.Form):
    """What an administrator fills in when closing a report."""
    note = forms.CharField(
        label='Note (optional, only administrators see it)', required=False, max_length=REPORT_NOTE_MAX,
        error_messages={'max_length': f'The note can have at most {REPORT_NOTE_MAX} characters.'})