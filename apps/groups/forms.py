from django import forms

from apps.accounts import repository as accounts_repository
from apps.core.components import (COMMENT_MAX_LENGTH, GROUP_DESC_MAX, GROUP_NAME_MAX, POST_MAX_LENGTH)
from apps.core.forms import StyledFormMixin


class GroupForm(StyledFormMixin, forms.Form):
    group_name = forms.CharField(label='Group name', max_length=GROUP_NAME_MAX,
                                 error_messages={'required': 'Please give the group a name.'})
    description = forms.CharField(
        label='Description', required=False, max_length=GROUP_DESC_MAX,
        widget=forms.Textarea(attrs={'rows': 4}), help_text=f'Up to {GROUP_DESC_MAX} characters.')
    is_private = forms.BooleanField(
        label='Private group', required=False,
        help_text='Private groups are hidden from search. Only people an admin adds can see and join them.')
    interests = forms.MultipleChoiceField(
        label='Interests', required=False, widget=forms.CheckboxSelectMultiple,
        help_text='Optional. Helps people find the group.')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['interests'].choices = [
            (str(i['interest_id']), i['interest_name']) for i in accounts_repository.get_interests()]

    def clean_group_name(self):
        name = self.cleaned_data['group_name'].strip()
        if not name:
            raise forms.ValidationError('Please give the group a name.')
        return name

    def clean_description(self):
        return self.cleaned_data['description'].strip()


class PostForm(forms.Form):
    content = forms.CharField(max_length=POST_MAX_LENGTH, error_messages={
        'required': 'Please write something first.',
        'max_length': f'Posts can have at most {POST_MAX_LENGTH} characters.'})

    def clean_content(self):
        content = self.cleaned_data['content'].strip()
        if not content:
            raise forms.ValidationError('Please write something first.')
        return content


class CommentForm(PostForm):
    content = forms.CharField(max_length=COMMENT_MAX_LENGTH, error_messages={
        'required': 'Please write something first.',
        'max_length': f'Comments can have at most {COMMENT_MAX_LENGTH} characters.'})


class MemberAddForm(forms.Form):
    username = forms.CharField(max_length=30, error_messages={'required': 'Please type a username.'})

    def clean_username(self):
        username = self.cleaned_data['username'].strip()
        if not username:
            raise forms.ValidationError('Please type a username.')
        return username