"""
Finding people (Strategy pattern).

A MatchStrategy decides WHICH people are candidates (the location rule).
Everything else - ranking by shared interests, hiding friends and restricted
users, request status - is identical, so it lives in repository.find_matches().
Adding a new rule later (for example "whole country") means adding one small
class here and registering it; no view or template logic changes.
"""
from abc import ABC, abstractmethod

from apps.accounts import repository
from apps.core.components import MATCH_SCOPES, MATCHES_PER_PAGE
from apps.core.utils import paginate


class MatchStrategy(ABC):
    scope = ''
    label = ''

    @abstractmethod
    def location_filter(self, location):
        """Return (sql_condition_on_users_alias_u, parameter) for this rule."""


class SameCityStrategy(MatchStrategy):
    scope = 'city'
    label = 'Same city'

    def location_filter(self, location):
        return 'u.city_code = %s', location['city_code']


class SameNeighborhoodStrategy(MatchStrategy):
    scope = 'neighborhood'
    label = 'Same neighborhood'

    def location_filter(self, location):
        return 'u.postal_code = %s', location['postal_code']


STRATEGIES = {s.scope: s for s in (SameCityStrategy(), SameNeighborhoodStrategy())}
assert tuple(STRATEGIES) == MATCH_SCOPES  # components.py and the strategies must agree


def get_strategy(scope):
    """Unknown or missing scope falls back to the city strategy."""
    return STRATEGIES.get(scope) or STRATEGIES[MATCH_SCOPES[0]]


def find_people(user_id, scope, page):
    """Return (strategy, location, pager, rows) for one page of matches."""
    strategy = get_strategy(scope)
    location = repository.get_location(user_id)
    condition, param = strategy.location_filter(location)
    total = repository.count_matches(user_id, condition, param)
    pager = paginate(total, page, MATCHES_PER_PAGE)
    rows = repository.find_matches(user_id, condition, param, pager.per_page, pager.offset)
    return strategy, location, pager, rows