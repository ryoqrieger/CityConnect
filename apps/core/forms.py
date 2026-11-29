from django import forms


class StyledFormMixin:
    """Gives every field the design-system CSS classes and marks invalid ones."""
    CSS = {
        forms.Select: 'form-select',
        forms.SelectMultiple: 'form-select',
        forms.Textarea: 'form-textarea',
    }

    def style_fields(self):
        for name, field in self.fields.items():
            if isinstance(field.widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple,
                                         forms.RadioSelect, forms.FileInput)):
                continue
            css = next((c for w, c in self.CSS.items() if isinstance(field.widget, w)), 'form-input')
            tokens = field.widget.attrs.get('class', '').split()
            tokens += [c for c in css.split() if c not in tokens]
            if self._errors and name in self._errors:  # never trigger validation here
                if 'is-invalid' not in tokens:
                    tokens.append('is-invalid')
                field.widget.attrs['aria-invalid'] = 'true'
            field.widget.attrs['class'] = ' '.join(tokens)

    def full_clean(self):
        super().full_clean()
        self.style_fields()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style_fields()