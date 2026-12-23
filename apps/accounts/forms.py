import re

from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.accounts import avatars, repository
from apps.core.components import (BIO_MAX_LENGTH, EMAIL_MAX_LENGTH, GENDER_CHOICES, MAIL_FROM_CHOICES, OTP_LENGTH,
                                  PROFILE_VISIBILITY_CHOICES, USERNAME_MAX_LENGTH, USERNAME_MIN_LENGTH)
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


class LocationInterestForm(StyledFormMixin, forms.Form):
    """Gender, city -> neighborhood and interests: shared by signup and edit-profile."""
    gender = forms.ChoiceField(label='Gender', choices=[('', 'Select...')] + [(g, g) for g in GENDER_CHOICES])
    city = forms.ChoiceField(label='City')
    neighborhood = forms.ChoiceField(label='Neighborhood')
    interests = forms.MultipleChoiceField(
        label='Interests', widget=forms.CheckboxSelectMultiple,
        help_text='Pick at least one. We use these to find neighbors like you.',
        error_messages={'required': 'Please pick at least one interest.'})

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cities = repository.get_cities()
        self.fields['city'].choices = [('', 'Select a city...')] + [
            (str(c['city_code']), c['city_name']) for c in cities]
        self.fields['interests'].choices = [
            (str(i['interest_id']), i['interest_name']) for i in repository.get_interests()]

        # The neighborhood list depends on the chosen city (also refreshed by JavaScript).
        city = self.data.get('city', '') if self.is_bound else str(self.initial.get('city') or '')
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


class SignupForm(LocationInterestForm):
    username = forms.CharField(
        label='Username', min_length=USERNAME_MIN_LENGTH, max_length=USERNAME_MAX_LENGTH,
        help_text=f'{USERNAME_MIN_LENGTH}-{USERNAME_MAX_LENGTH} letters, numbers or underscores.',
        widget=forms.TextInput(attrs={'autocomplete': 'username'}))
    email = forms.EmailField(label='Email', max_length=100,
                             widget=forms.EmailInput(attrs={'autocomplete': 'email'}))
    password = forms.CharField(
        label='Password', strip=False, max_length=128,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='At least 8 characters, not only numbers.')
    password2 = forms.CharField(
        label='Confirm password', strip=False, max_length=128,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))
    field_order = ['username', 'email', 'gender', 'city', 'neighborhood', 'interests',
                   'password', 'password2']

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


class EditProfileForm(LocationInterestForm):
    bio = forms.CharField(
        label='Bio', required=False, max_length=BIO_MAX_LENGTH,
        widget=forms.Textarea(attrs={'rows': 4, 'placeholder': 'Tell your neighbors about yourself...'}),
        help_text=f'Up to {BIO_MAX_LENGTH} characters.')
    photo = forms.FileField(
        label='Profile photo', required=False,
        widget=forms.FileInput(attrs={'accept': 'image/jpeg,image/png,image/webp',
                                               'class': 'form-input'}),
        help_text='JPG, PNG or WebP, up to 2 MB. It is cropped to a square.')
    field_order = ['photo', 'bio', 'gender', 'city', 'neighborhood', 'interests']

    def clean_bio(self):
        return self.cleaned_data['bio'].strip()

    def clean_photo(self):
        photo = self.cleaned_data.get('photo')
        if photo:
            self.processed_photo = avatars.process_upload(photo)  # raises ValidationError
        return photo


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


class PrivacyForm(StyledFormMixin, forms.Form):
    profile_visibility = forms.ChoiceField(
        label='Who can see your full profile?', choices=PROFILE_VISIBILITY_CHOICES, widget=forms.RadioSelect,
        error_messages={'required': 'Please choose who can see your profile.',
                        'invalid_choice': 'Please choose who can see your profile.'})
    mail_from = forms.ChoiceField(
        label='Who can send you mail?', choices=MAIL_FROM_CHOICES, widget=forms.RadioSelect,
        error_messages={'required': 'Please choose who can send you mail.',
                        'invalid_choice': 'Please choose who can send you mail.'})
    searchable = forms.BooleanField(
        label='Show me in search and Find People', required=False,
        help_text='Friends can always find each other, even when this is off.')


class ChangeEmailForm(StyledFormMixin, forms.Form):
    new_email = forms.EmailField(
        label='New email address', max_length=EMAIL_MAX_LENGTH,
        widget=forms.EmailInput(attrs={'autocomplete': 'email', 'autofocus': True}),
        error_messages={'required': 'Please enter your new email address.'})
    password = forms.CharField(
        label='Your password', strip=False, max_length=128,
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}),
        error_messages={'required': 'Please enter your password.'})

    def __init__(self, *args, current_email='', **kwargs):
        super().__init__(*args, **kwargs)
        self.current_email = current_email

    def clean_new_email(self):
        email = self.cleaned_data['new_email'].strip()
        if email.lower() == self.current_email.lower():
            raise ValidationError('That is already your email address.')
        if repository.email_exists(email):
            raise ValidationError('An account with this email already exists.')
        return email


class DeleteAccountForm(StyledFormMixin, forms.Form):
    username = forms.CharField(
        label='Type your username to confirm', max_length=USERNAME_MAX_LENGTH,
        widget=forms.TextInput(attrs={'autocomplete': 'off', 'autocapitalize': 'off', 'autofocus': True}),
        error_messages={'required': 'Please type your username to confirm.'})
    password = forms.CharField(
        label='Your password', strip=False, max_length=128,
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}),
        error_messages={'required': 'Please enter your password.'})

    def __init__(self, *args, expected_username='', **kwargs):
        super().__init__(*args, **kwargs)
        self.expected_username = expected_username

    def clean_username(self):
        typed = self.cleaned_data['username'].strip()
        if typed.lower() != self.expected_username.lower():
            raise ValidationError('That is not your username.')
        return typed

