from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from posts.models import AdminActionLog, Icerik, Kategori, YAYIN_DURUMU_GIZLI, YAYIN_DURUMU_YAYINDA, Yorum
from posts.yonetim.services import delete_user, invalidate_manual_ban_cache, manual_ban_cache_key


class ModerationVisibilityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('author', 'author@example.com', 'pass12345')
        self.category = Kategori.objects.create(isim='Test')

    def _content(self, title, status=YAYIN_DURUMU_YAYINDA):
        return Icerik.objects.create(
            baslik=title,
            yazi='body',
            yazar=self.user,
            kategori=self.category,
            tur='soru',
            durum=status,
        )

    def test_published_manager_excludes_hidden_content(self):
        visible = self._content('visible')
        hidden = self._content('hidden', YAYIN_DURUMU_GIZLI)

        self.assertIn(visible, Icerik.published.all())
        self.assertNotIn(hidden, Icerik.published.all())

    def test_total_replies_excludes_hidden_replies(self):
        content = self._content('thread')
        root = Yorum.objects.create(icerik=content, yazar=self.user, mesaj='root')
        Yorum.objects.create(icerik=content, yazar=self.user, parent=root, mesaj='visible reply')
        Yorum.objects.create(
            icerik=content,
            yazar=self.user,
            parent=root,
            mesaj='hidden reply',
            durum=YAYIN_DURUMU_GIZLI,
        )

        self.assertEqual(root.total_replies(), 1)


class SecurityServiceTests(TestCase):
    @override_settings(RATELIMIT_CACHE_PREFIX='rate_limit_v2')
    def test_manual_ban_cache_invalidation_uses_middleware_key(self):
        key = manual_ban_cache_key('203.0.113.10')
        cache.set(key, True, 300)

        invalidate_manual_ban_cache('203.0.113.10')

        self.assertIsNone(cache.get(key))


class UserAdministrationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('admin', 'admin@example.com', 'adminpass')
        self.staff = User.objects.create_user('staff', 'staff@example.com', 'staffpass', is_staff=True)
        self.target = User.objects.create_user('target', 'target@example.com', 'targetpass')
        
    def test_delete_user_service_success(self):
        class MockRequest:
            def __init__(self, user):
                self.user = user
                self.META = {'HTTP_USER_AGENT': 'Mozilla'}
        
        request = MockRequest(self.admin)
        username = delete_user(request, self.target)
        
        self.assertEqual(username, 'target')
        self.assertFalse(User.objects.filter(username='target').exists())
        
        # Verify Audit Log
        log = AdminActionLog.objects.filter(action='hard_delete').first()
        self.assertIsNotNone(log)
        self.assertEqual(log.actor, self.admin)
        self.assertEqual(log.target_model, 'auth.User')
        self.assertEqual(log.metadata['username'], 'target')

    def test_delete_user_service_guards(self):
        class MockRequest:
            def __init__(self, user):
                self.user = user
        
        # Self deletion guard
        request = MockRequest(self.target)
        with self.assertRaises(ValidationError):
            delete_user(request, self.target)
            
        # Superuser deletion guard
        request = MockRequest(self.staff)
        with self.assertRaises(ValidationError):
            delete_user(request, self.admin)

    def test_delete_user_view_permission_denied_for_staff_without_perm(self):
        self.client.force_login(self.staff)
        response = self.client.post(reverse('yonetim:user_delete', args=[self.target.id]))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(User.objects.filter(id=self.target.id).exists())

    def test_delete_user_view_success_for_superuser(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse('yonetim:user_delete', args=[self.target.id]))
        self.assertRedirects(response, reverse('yonetim:users'))
        self.assertFalse(User.objects.filter(id=self.target.id).exists())
