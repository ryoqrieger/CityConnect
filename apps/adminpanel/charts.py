"""
Turns the daily numbers into bar positions for the dashboard's SVG charts.

The server does the drawing maths, so there is no chart library and no inline style: the template
only writes plain SVG attributes, and colours come from classes in site.css.
"""
CHART_HEIGHT = 100   # SVG units
BAR_STEP = 10        # one day takes this much width ...
BAR_WIDTH = 7        # ... and the bar fills this much of it

# (row key, chart title, CSS class)
SERIES = (
    ('signups', 'Sign-ups', 'chart-users'),
    ('mails', 'Mails sent', 'chart-mail'),
    ('events', 'Events created', 'chart-events'),
    ('reports', 'Reports filed', 'chart-reports'),
)


def build_charts(rows):
    """One chart per series. Each chart is scaled to its own busiest day."""
    charts = []
    for key, title, css in SERIES:
        values = [row[key] for row in rows]
        peak = max(values, default=0)
        bars = []
        for i, row in enumerate(rows):
            if not row[key]:
                continue  # an empty day is simply a gap
            height = max(3, round(row[key] * CHART_HEIGHT / peak))  # a small day must still be visible
            bars.append({'x': i * BAR_STEP, 'y': CHART_HEIGHT - height, 'height': height,
                         'day': row['day'], 'value': row[key]})
        charts.append({'title': title, 'css': css, 'bars': bars, 'total': sum(values), 'peak': peak,
                       'width': len(rows) * BAR_STEP, 'box_height': CHART_HEIGHT, 'bar_width': BAR_WIDTH})
    return charts