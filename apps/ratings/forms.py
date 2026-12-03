from django import forms

from apps.core.components import RATING_COMMENT_MAX
from apps.core.forms import StyledFormMixin


class RatingForm(StyledFormMixin, forms.Form):
    rating = forms.ChoiceField(
        label='Your rating', widget=forms.RadioSelect,
        choices=[(str(n), f'★ {n}') for n in range(1, 6)],
        error_messages={'required': 'Please choose from 1 to 5 stars.',
                        'invalid_choice': 'Please choose from 1 to 5 stars.'})
    comments = forms.CharField(
        label='Comment (optional)', required=False, max_length=RATING_COMMENT_MAX,
        widget=forms.Textarea(attrs={'rows': 4}),
        help_text=f'Up to {RATING_COMMENT_MAX} characters. Everyone who visits their profile can read it.',
        error_messages={'max_length': f'The comment can have at most {RATING_COMMENT_MAX} characters.'})