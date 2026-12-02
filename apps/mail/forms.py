from django import forms

from apps.core.components import MAIL_BODY_MAX, MAIL_SUBJECT_MAX
from apps.core.forms import StyledFormMixin


class ComposeForm(StyledFormMixin, forms.Form):
    to = forms.CharField(label='To', max_length=30, error_messages={'required': 'Please say who the mail is for.'},
                         help_text='The username of one of your friends.')
    subject = forms.CharField(label='Subject', max_length=MAIL_SUBJECT_MAX, error_messages={
        'required': 'Please write a subject.',
        'max_length': f'The subject can have at most {MAIL_SUBJECT_MAX} characters.'})
    body = forms.CharField(label='Message', max_length=MAIL_BODY_MAX, widget=forms.Textarea(attrs={'rows': 10}),
                           error_messages={'required': 'Please write your message.',
                                           'max_length': f'The message can have at most {MAIL_BODY_MAX} characters.'})

    def _stripped(self, name, message):
        value = self.cleaned_data[name].strip()
        if not value:
            raise forms.ValidationError(message)
        return value

    def clean_to(self):
        return self._stripped('to', 'Please say who the mail is for.')

    def clean_subject(self):
        return self._stripped('subject', 'Please write a subject.')

    def clean_body(self):
        return self._stripped('body', 'Please write your message.')