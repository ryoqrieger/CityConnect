import re

from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.accounts import repository
from apps.core.components import (GENDER_CHOICES, OTP_LENGTH, USERNAME_MAX_LENGTH,
                                  USERNAME_MIN_LENGTH)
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


class SignupForm(StyledFormMixin, forms.Form):
    username = forms.CharField(
        label='Username', min_length=USERNAME_MIN_LENGTH, max_length=USERNAME_MAX_LENGTH,
        help_text=f'{USERNAME_MIN_LENGTH}-{USERNAME_MAX_LENGTH} letters, numbers or underscores.',
        widget=forms.TextInput(attrs={'autocomplete': 'username'}))
    email = forms.EmailField(label='Email', max_length=100,
                             widget=forms.EmailInput(attrs={'autocomplete': 'email'}))
    gender = forms.ChoiceField(label='Gender', choices=[('', 'Select...')] + [(g, g) for g in GENDER_CHOICES])
    city = forms.ChoiceField(label='City')
    neighborhood = forms.ChoiceField(label='Neighborhood')
    interests = forms.MultipleChoiceField(
        label='Interests', widget=forms.CheckboxSelectMultiple,
        help_text='Pick at least one. We use these to find neighbors like you.',
        error_messages={'required': 'Please pick at least one interest.'})
    password = forms.CharField(
        label='Password', strip=False, max_length=128,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='At least 8 characters, not only numbers.')
    password2 = forms.CharField(
        label='Confirm password', strip=False, max_length=128,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cities = repository.get_cities()
        self.fields['city'].choices = [('', 'Select a city...')] + [
            (str(c['city_code']), c['city_name']) for c in cities]
        self.fields['interests'].choices = [
            (str(i['interest_id']), i['interest_name']) for i in repository.get_interests()]

        # The neighborhood list depends on the chosen city (also refreshed by JavaScript).
        city = self.data.get('city', '') if self.is_bound else ''
        choices = [('', 'Select a neighborhood...' if city.isdigit() else 'Choose a city first')]
        if city.isdigit():
            choices += [(str(n['postal_code']), n['area_name'])
                        for n in repository.get_neighborhoods(int(city))]
        self.fields['neighborhood'].choices = choices
        self.fields['city'].widget.attrs.update({
            'data-neighborhood-target': 'id_neighborhood',
            'data-neighborhood-url': reverse('accounts:neighborhoods'),
        })
        self.style_fields()

    def clean_username(self):
        username = self.cleaned_data['username'].strip()
        if not re.fullmatch(r'[A-Za-z0-9_]+', username):
            raise ValidationError('Use only letters, numbers and underscores.')
        if repository.username_exists(username):
            raise ValidationError('That username is already taken.')
        return username

    def clean_email(self):
        email = self.cleaned_data['email'].strip()
        if repository.email_exists(email):
            raise ValidationError('An account with this email already exists.')
        return email

    def clean_password(self):
        password = self.cleaned_data['password']
        validate_password(password)
        return password

    def clean(self):
        data = super().clean()
        if data.get('password') and data.get('password2') and data['password'] != data['password2']:
            self.add_error('password2', 'The two passwords do not match.')
        if data.get('password') and data.get('username') and \
                data['password'].lower() == data['username'].lower():
            self.add_error('password', 'Your password cannot be the same as your username.')
        return data


class OtpForm(StyledFormMixin, forms.Form):
    code = forms.CharField(
        label='Verification code', min_length=OTP_LENGTH, max_length=OTP_LENGTH,
        widget=forms.TextInput(attrs={'inputmode': 'numeric', 'autocomplete': 'one-time-code',
                                      'autofocus': True, 'placeholder': '123456'}),
        error_messages={'required': 'Please enter the 6-digit code.',
                        'min_length': 'The code has 6 digits.', 'max_length': 'The code has 6 digits.'})

    def clean_code(self):
        code = self.cleaned_data['code'].strip()
        if not code.isdigit():
            raise ValidationError('The code has only digits.')
        return code


class ForgotPasswordForm(StyledFormMixin, forms.Form):
    email = forms.EmailField(
        label='Email', max_length=100,
        widget=forms.EmailInput(attrs={'autocomplete': 'email', 'autofocus': True}),
        error_messages={'required': 'Please enter your email address.'})


class NewPasswordForm(StyledFormMixin, forms.Form):
    """New password + confirmation, with the same rules as signup."""
    password = forms.CharField(
        label='New password', strip=False, max_length=128,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='At least 8 characters, not only numbers.')
    password2 = forms.CharField(
        label='Confirm new password', strip=False, max_length=128,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))

    def __init__(self, *args, username='', **kwargs):
        self.username = username
        super().__init__(*args, **kwargs)

    def clean_password(self):
        password = self.cleaned_data['password']
        validate_password(password)
        if self.username and password.lower() == self.username.lower():
            raise ValidationError('Your password cannot be the same as your username.')
        return password

    def clean(self):
        data = super().clean()
        if data.get('password') and data.get('password2') and data['password'] != data['password2']:
            self.add_error('password2', 'The two passwords do not match.')
        return data


class ChangePasswordForm(NewPasswordForm):
    current_password = forms.CharField(
        label='Current password', strip=False, max_length=128,
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password', 'autofocus': True}),
        error_messages={'required': 'Please enter your current password.'})
    field_order = ['current_password', 'password', 'password2']