"""
Shared helpers. Pagination lives here so no view ever repeats it.

CityConnect fetches one page at a time with SQL LIMIT/OFFSET (fast, even for
thousands of rows), so these helpers work from a row count, not from a Django
Paginator over a full list.

Typical use in a view:

    page = parse_page(request)
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM users")
        total = cur.fetchone()['n']
    pager = paginate(total, page, per_page=10)
    # ...  LIMIT %s OFFSET %s  with (pager.per_page, pager.offset)
"""
from dataclasses import dataclass, field
from datetime import datetime

from django.utils import timezone

from apps.core.components import PAGE_WINDOW


def parse_page(request, param='page'):
    """Read ?page= safely. Anything malformed or < 1 becomes page 1."""
    try:
        page = int(request.GET.get(param, 1))
    except (TypeError, ValueError):
        page = 1
    return max(page, 1)


def querystring_without_page(request, param='page'):
    """
    The current GET parameters as a URL-encoded string, minus ?page=.
    Pass it to includes/pagination.html so filters/tabs survive page changes.
    """
    params = request.GET.copy()
    params.pop(param, None)
    return params.urlencode()


def get_page_range(total_pages, page, window=PAGE_WINDOW):
    """
    Windowed page list for the pagination control.

    Returns page numbers with None where a gap ("...") should be shown, e.g.
    total_pages=20, page=10, window=2 -> [1, None, 8, 9, 10, 11, 12, None, 20]
    """
    if total_pages <= 1:
        return [1] if total_pages == 1 else []

    first = max(page - window, 1)
    last = min(page + window, total_pages)
    pages = []

    if first > 1:
        pages.append(1)
        if first > 2:
            pages.append(None)
    pages.extend(range(first, last + 1))
    if last < total_pages:
        if last < total_pages - 1:
            pages.append(None)
        pages.append(total_pages)
    return pages


@dataclass
class Page:
    """Everything a view/template needs to render one page of results."""
    page: int
    per_page: int
    total: int
    total_pages: int
    offset: int
    has_prev: bool
    has_next: bool
    prev_page: int
    next_page: int
    page_range: list = field(default_factory=list)


def paginate(total, page, per_page):
    """Build a Page. An out-of-range page is clamped to the last page."""
    total_pages = max((total + per_page - 1) // per_page, 1)
    page = min(max(page, 1), total_pages)
    return Page(
        page=page,
        per_page=per_page,
        total=total,
        total_pages=total_pages,
        offset=(page - 1) * per_page,
        has_prev=page > 1,
        has_next=page < total_pages,
        prev_page=max(page - 1, 1),
        next_page=min(page + 1, total_pages),
        page_range=get_page_range(total_pages, page),
    )


def local_now():
    """Now in the site's time zone (TIME_ZONE) as a plain datetime, for comparing with event dates."""
    return timezone.localtime(timezone.now()).replace(tzinfo=None)