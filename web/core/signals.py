from allauth.account.signals import email_confirmed
from django.dispatch import receiver


@receiver(email_confirmed)
def activate_user_on_email_confirm(sender, request, email_address, **kwargs):
    user = email_address.user
    if not user:
        return
    if not user.is_active:
        user.is_active = True
        user.save(update_fields=["is_active"])
    # Profil e-posta degisikligi: dogrulanan yeni adres login e-postasi olur.
    # Kayitta user.email zaten ayni oldugu icin bu dal calismaz.
    if (user.email or "").lower() != (email_address.email or "").lower():
        email_address.set_as_primary(conditional=False)
