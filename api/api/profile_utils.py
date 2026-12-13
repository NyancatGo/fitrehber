from .models import Profil


DEFAULT_PROFILE_ABOUT = 'Merhaba, ben spor ve sağlıklı yaşam tutkunuyum!'


def ensure_user_profile(user):
    profile, _ = Profil.objects.get_or_create(
        user=user,
        defaults={
            'hakkinda': DEFAULT_PROFILE_ABOUT,
            'is_banned': False,
            'cinsiyet': 'B',
            'fitness_hedefi': '',
            'is_onboarded': False,
        },
    )
    return profile
