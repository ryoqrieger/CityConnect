"""
Finding people (Strategy pattern).

A MatchStrategy decides WHO is a candidate and HOW they are ranked. The two location rules rank by
shared interests; the mutual-friends rule ranks by the number of friends you have in common. Every
rule hides your friends, restricted and unsearchable people, and anyone blocked in either direction.
Adding a new rule later means adding one small class here and registering it.
"""
from abc import ABC, abstractmethod

from apps.accounts import repository
from apps.core.components import MATCH_SCOPES, MATCHES_PER_PAGE
from apps.core.utils import paginate


class MatchStrategy(ABC):
    scope = ''
    label = ''

    @abstractmethod
    def count(self, user_id, location):
        """How many people this rule finds."""

    @abstractmethod
    def rows(self, user_id, location, limit, offset):
        """One slice of them, best first."""


class LocationStrategy(MatchStrategy):
    """People who live in the same place and share at least one interest."""

    @abstractmethod
    def location_filter(self, location):
        """Return (sql_condition_on_users_alias_u, parameter) for this rule."""

    def count(self, user_id, location):
        return repository.count_matches(user_id, *self.location_filter(location))

    def rows(self, user_id, location, limit, offset):
        condition, param = self.location_filter(location)
        return repository.find_matches(user_id, condition, param, limit, offset)


class SameCityStrategy(LocationStrategy):
    scope = 'city'
    label = 'Same city'

    def location_filter(self, location):
        return 'u.city_code = %s', location['city_code']


class SameNeighborhoodStrategy(LocationStrategy):
    scope = 'neighborhood'
    label = 'Same neighborhood'

    def location_filter(self, location):
        return 'u.postal_code = %s', location['postal_code']


class MutualFriendsStrategy(MatchStrategy):
    """Friends of your friends, wherever they live ("People you may know")."""
    scope = 'mutual'
    label = 'Mutual friends'

    def count(self, user_id, location):
        return repository.count_suggestions(user_id)

    def rows(self, user_id, location, limit, offset):
        return repository.find_suggestions(user_id, limit, offset)


STRATEGIES = {s.scope: s for s in (SameCityStrategy(), SameNeighborhoodStrategy(), MutualFriendsStrategy())}
assert tuple(STRATEGIES) == MATCH_SCOPES  # components.py and the strategies must agree


def get_strategy(scope):
    """Unknown or missing scope falls back to the city strategy."""
    return STRATEGIES.get(scope) or STRATEGIES[MATCH_SCOPES[0]]


def people_you_may_know(user_id, limit):
    """The first few mutual-friend suggestions, for the dashboard."""
    return STRATEGIES['mutual'].rows(user_id, None, limit, 0)


def find_people(user_id, scope, page):
    """Return (strategy, location, pager, rows) for one page of matches."""
    strategy = get_strategy(scope)
    location = repository.get_location(user_id)
    pager = paginate(strategy.count(user_id, location), page, MATCHES_PER_PAGE)
    rows = strategy.rows(user_id, location, pager.per_page, pager.offset)
    return strategy, location, pager, rows