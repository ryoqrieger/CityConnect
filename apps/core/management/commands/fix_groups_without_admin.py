"""
python manage.py fix_groups_without_admin

A one-off tidy-up for groups that lost their only admin before this was handled automatically:
the longest-standing member of each becomes its admin and is told. Safe to run more than once.
"""
from django.core.management.base import BaseCommand

from apps.groups.repository import fix_groups_without_admin
from apps.notifications.services import notify


class Command(BaseCommand):
    help = 'Give an admin to every group that has members but no admin.'

    def handle(self, *args, **options):
        fixed = fix_groups_without_admin()
        for group_id, group_name, user_id in fixed:
            notify('group_admin', user_id, group_id=group_id, group_name=group_name)
        self.stdout.write(f'Gave an admin to {len(fixed)} group(s).')