"""
The "Add to calendar" file (iCalendar, RFC 5545), written by hand so no extra package is needed.

The start time is written as a "floating" local time, which every calendar app (Google, Apple,
Outlook) shows at the same clock time wherever you are. Events have no end time, so the file
says they last EVENT_DEFAULT_MINUTES.
"""
from datetime import datetime, timedelta

from apps.core.components import EVENT_DEFAULT_MINUTES

CRLF = '\r\n'
MAX_LINE_BYTES = 75


def escape(text):
    """Escape a TEXT value: backslash, semicolon, comma and line breaks."""
    text = (text or '').replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,')
    return text.replace('\r\n', '\\n').replace('\r', '\\n').replace('\n', '\\n')


def fold(line):
    """Lines longer than 75 bytes continue on the next line after one space (never splitting a character)."""
    raw = line.encode('utf-8')
    if len(raw) <= MAX_LINE_BYTES:
        return line
    parts, current, size = [], '', 0
    for char in line:
        width = len(char.encode('utf-8'))
        limit = MAX_LINE_BYTES if not parts else MAX_LINE_BYTES - 1      # continuation lines start with a space
        if size + width > limit:
            parts.append(current)
            current, size = '', 0
        current += char
        size += width
    parts.append(current)
    return (CRLF + ' ').join(parts)


def _local(value):
    return f'{value:%Y%m%dT%H%M%S}'


def build_ics(event, url, now_utc=None):
    """`event` is a row from events.repository.get_event; `url` is the full address of its page."""
    now_utc = now_utc or datetime.utcnow()
    start = datetime.combine(event['event_date'], event['event_time'])
    end = start + timedelta(minutes=EVENT_DEFAULT_MINUTES)
    place = ', '.join(part for part in (event.get('area_name'), event.get('city_name')) if part)
    lines = [
        'BEGIN:VCALENDAR',
        'VERSION:2.0',
        'PRODID:-//CityConnect//Events//EN',
        'CALSCALE:GREGORIAN',
        'METHOD:PUBLISH',
        'BEGIN:VEVENT',
        f'UID:event-{event["event_id"]}@cityconnect',
        f'DTSTAMP:{now_utc:%Y%m%dT%H%M%S}Z',
        f'DTSTART:{_local(start)}',
        f'DTEND:{_local(end)}',
        f'SUMMARY:{escape(event["event_name"])}',
    ]
    description = event.get('event_description') or ''
    description = (description + '\n\n' if description else '') + f'Hosted by {event["group_name"]} on CityConnect.'
    lines.append(f'DESCRIPTION:{escape(description)}')
    if place:
        lines.append(f'LOCATION:{escape(place)}')
    lines += [f'URL:{url}', 'END:VEVENT', 'END:VCALENDAR']
    return CRLF.join(fold(line) for line in lines) + CRLF