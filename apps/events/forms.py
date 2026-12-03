from datetime import datetime

from django import forms
from django.urls import reverse

from apps.accounts import repository as accounts_repository
from apps.core.components import EVENT_CAPACITY_MAX, EVENT_DESC_MAX, EVENT_NAME_MAX
from apps.core.forms import StyledFormMixin
from apps.core.utils import local_now


class EventForm(StyledFormMixin, forms.Form):
    event_name = forms.CharField(label='Event name', max_length=EVENT_NAME_MAX,
                                 error_messages={'required': 'Please give the event a name.'})
    event_description = forms.CharField(
        label='Description', required=False, max_length=EVENT_DESC_MAX,
        widget=forms.Textarea(attrs={'rows': 4}), help_text=f'Up to {EVENT_DESC_MAX} characters.')
    event_date = forms.DateField(
        label='Date', widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
        error_messages={'required': 'Please choose a date.', 'invalid': 'Please enter a valid date.'})
    event_time = forms.TimeField(
        label='Time', widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time'}),
        input_formats=['%H:%M', '%H:%M:%S'],
        error_messages={'required': 'Please choose a time.', 'invalid': 'Please enter a valid time.'})
    city = forms.ChoiceField(label='City', required=False)
    neighborhood = forms.ChoiceField(
        label='Neighborhood', required=False,
        error_messages={'invalid_choice': 'Please choose a city first, then one of its neighborhoods.'})
    capacity = forms.IntegerField(
        label='Places', required=False, min_value=1, max_value=EVENT_CAPACITY_MAX,
        help_text='Leave empty for no limit.',
        error_messages={'min_value': 'There must be at least 1 place.',
                        'max_value': f'At most {EVENT_CAPACITY_MAX} places.',
                        'invalid': 'Please enter a whole number.'})

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['city'].choices = [('', 'Any / not set')] + [
            (str(c['city_code']), c['city_name']) for c in accounts_repository.get_cities()]
        city = self.data.get('city', '') if self.is_bound else str(self.initial.get('city') or '')
        choices = [('', 'Not set' if city.isdigit() else 'Choose a city first')]
        if city.isdigit():
            choices += [(str(n['postal_code']), n['area_name']) for n in accounts_repository.get_neighborhoods(int(city))]
        self.fields['neighborhood'].choices = choices
        self.fields['city'].widget.attrs.update({
            'data-neighborhood-target': 'id_neighborhood',
            'data-neighborhood-url': reverse('accounts:neighborhoods'),
        })
        self.style_fields()

    def clean_event_name(self):
        name = self.cleaned_data['event_name'].strip()
        if not name:
            raise forms.ValidationError('Please give the event a name.')
        return name

    def clean(self):
        cleaned = super().clean()
        date, time = cleaned.get('event_date'), cleaned.get('event_time')
        if date and time and datetime.combine(date, time) <= local_now():
            self.add_error('event_date', 'The event must be in the future.')
        return cleaned

    def to_data(self):
        """Values ready for the database."""
        c = self.cleaned_data
        return {
            'name': c['event_name'], 'description': c['event_description'].strip(),
            'date': c['event_date'], 'time': c['event_time'],
            'city': int(c['city']) if c['city'] else None,
            'postal': int(c['neighborhood']) if c['neighborhood'] else None,
            'capacity': c['capacity'],
        }