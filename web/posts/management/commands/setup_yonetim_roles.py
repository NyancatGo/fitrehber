from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand, CommandError

from posts.yonetim.permissions import ROLE_DEFINITIONS


class Command(BaseCommand):
    help = 'Create or update Yonetim V2 groups and permissions.'

    def handle(self, *args, **options):
        missing = []
        for group_name, permission_labels in ROLE_DEFINITIONS.items():
            group, _created = Group.objects.get_or_create(name=group_name)
            permissions = []
            for label in permission_labels:
                app_label, codename = label.split('.', 1)
                permission = Permission.objects.filter(
                    content_type__app_label=app_label,
                    codename=codename,
                ).first()
                if permission is None:
                    missing.append(label)
                    continue
                permissions.append(permission)
            group.permissions.set(permissions)
            self.stdout.write(self.style.SUCCESS(f'{group_name}: {len(permissions)} permission'))

        if missing:
            raise CommandError(
                'Missing permissions. Run migrations first: ' + ', '.join(sorted(set(missing)))
            )
