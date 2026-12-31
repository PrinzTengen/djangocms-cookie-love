"""System checks for cookie consent."""

from django.core.checks import Warning, register

from .utils import DEFAULT_IP_SALT, get_ip_salt


@register()
def check_ip_salt(app_configs, **kwargs):
    """Warn if IP hashes are not protected by a secret salt."""
    if get_ip_salt() not in ("", None, DEFAULT_IP_SALT):
        return []
    return [
        Warning(
            "COOKIE_LOVE_IP_SALT is not set.",
            hint=(
                "Without a secret salt, the IP addresses in the consent records can be recovered "
                "from their hashes. Set COOKIE_LOVE_IP_SALT to a long random string."
            ),
            id="djangocms_cookie_love.W001",
        )
    ]
