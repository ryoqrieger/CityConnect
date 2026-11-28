from django import forms

from apps.core.components import USERNAME_MAX_LENGTH
from apps.core.forms import StyledFormMixin


class LoginForm(StyledFormMixin, forms.Form):
    username = forms.CharField(
        label='Username', max_length=USERNAME_MAX_LENGTH,
        widget=forms.TextInput(attrs={'autocomplete': 'username', 'autofocus': True}),
        error_messages={'required': 'Please enter your username.'})
    password = forms.CharField(
        label='Password', max_length=128, strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}),
        error_messages={'required': 'Please enter your password.'})