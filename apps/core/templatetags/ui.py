from django import template

register = template.Library()

_COLORS = ('purple', 'blue', 'green', 'orange', 'yellow')


@register.filter
def avatar_color(user_id):
    """A stable colour class suffix for a user's letter avatar."""
    try:
        return _COLORS[int(user_id) % len(_COLORS)]
    except (TypeError, ValueError):
        return _COLORS[0]


@register.filter
def stars(value):
    """4 -> '★★★★☆' (a rating out of 5)."""
    try:
        n = max(0, min(5, int(value)))
    except (TypeError, ValueError):
        n = 0
    return '★' * n + '☆' * (5 - n)