from django.core.management.base import BaseCommand
from django.core.cache import cache
from django.conf import settings
from django.db import connection
from django.contrib.auth import get_user_model

User = get_user_model()

class Command(BaseCommand):
    help = 'Clear rate limit cooldowns and counters for a user, IP address, or globally.'

    def add_arguments(self, parser):
        parser.add_argument('--ip', type=str, help='IP address to unblock')
        parser.add_argument('--user', type=str, help='User ID, username, or email to unblock')
        parser.add_argument('--all', action='store_true', help='Clear all rate limit cache keys')

    def handle(self, *args, **options):
        prefix = getattr(settings, "RATELIMIT_CACHE_PREFIX", "rate_limit_v2")
        
        if options['all']:
            self._clear_all(prefix)
            return

        actor_key = None
        if options['ip']:
            actor_key = f"ip:{options['ip'].strip()}"
            self.stdout.write(f"Clearing rate limit for IP: {options['ip']}")
        elif options['user']:
            user_input = options['user'].strip()
            # Try parsing as ID, then username, then email
            user = None
            if user_input.isdigit():
                user = User.objects.filter(pk=int(user_input)).first()
            if not user:
                user = User.objects.filter(username=user_input).first()
            if not user:
                user = User.objects.filter(email=user_input).first()
                
            if not user:
                self.stdout.write(self.style.ERROR(f"User not found: {user_input}"))
                return
            actor_key = f"user:{user.pk}"
            self.stdout.write(f"Clearing rate limit for User: {user.username} (ID: {user.pk}, Email: {user.email})")

        if not actor_key:
            self.stdout.write(self.style.ERROR("You must specify --ip, --user, or --all"))
            return

        self._clear_actor(prefix, actor_key)

    def _clear_actor(self, prefix, actor_key):
        # 1. Standard Django Cache deletion for known scopes
        scopes = ["global", "comment", "action", "search"]
        types = ["cooldown", "counter"]
        deleted_count = 0
        
        for t in types:
            for s in scopes:
                key = f"{prefix}:{t}:{s}:{actor_key}"
                if cache.delete(key):
                    deleted_count += 1
                    self.stdout.write(f"Deleted cache key: {key}")

        # 2. DatabaseCache SQL deletion (backup to catch any other custom scopes/keys)
        try:
            cache_setting = settings.CACHES.get('default', {})
            if cache_setting.get('BACKEND') == 'django.core.cache.backends.db.DatabaseCache':
                table_name = cache_setting.get('LOCATION', 'rate_limit_cache_table')
                with connection.cursor() as cursor:
                    # Delete keys matching actor_key
                    cursor.execute(
                        f"DELETE FROM {table_name} WHERE cache_key LIKE %s",
                        [f"%{actor_key}"]
                    )
                    sql_deleted = cursor.rowcount
                    if sql_deleted > 0:
                        self.stdout.write(self.style.SUCCESS(f"Cleared {sql_deleted} entries from {table_name} matching '{actor_key}'"))
                        return
        except Exception as e:
            self.stdout.write(f"SQL delete skipped or failed (might not be using DB cache locally): {e}")

        if deleted_count > 0:
            self.stdout.write(self.style.SUCCESS(f"Successfully cleared rate limit for {actor_key}."))
        else:
            self.stdout.write(self.style.WARNING(f"No active rate limit keys found for {actor_key}."))

    def _clear_all(self, prefix):
        # Delete using SQL query if DatabaseCache is used
        try:
            cache_setting = settings.CACHES.get('default', {})
            if cache_setting.get('BACKEND') == 'django.core.cache.backends.db.DatabaseCache':
                table_name = cache_setting.get('LOCATION', 'rate_limit_cache_table')
                with connection.cursor() as cursor:
                    cursor.execute(f"DELETE FROM {table_name} WHERE cache_key LIKE %s", [f"{prefix}%"])
                    sql_deleted = cursor.rowcount
                    self.stdout.write(self.style.SUCCESS(f"Successfully cleared ALL ({sql_deleted}) rate limit cache entries from {table_name}."))
                    return
        except Exception as e:
            self.stdout.write(f"SQL clear all failed: {e}")
            
        self.stdout.write(self.style.WARNING("Not using DatabaseCache or SQL failed. Please clear cache manually if needed."))
