"""Constants and default values for cookie consent."""

from django.conf import settings
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _

# Cookie settings with defaults
COOKIE_NAME = getattr(settings, "COOKIE_LOVE_COOKIE_NAME", "cookie_love_consent")
COOKIE_DURATION = getattr(settings, "COOKIE_LOVE_COOKIE_DURATION", 365)  # days
COOKIE_SECURE = getattr(settings, "COOKIE_LOVE_COOKIE_SECURE", True)
COOKIE_SAMESITE = getattr(settings, "COOKIE_LOVE_COOKIE_SAMESITE", "Lax")
COOKIE_HTTPONLY = getattr(settings, "COOKIE_LOVE_COOKIE_HTTPONLY", True)

# Retention period for UserConsent records (GDPR Art. 5(1)(e) storage limitation)
CONSENT_RETENTION_DAYS = getattr(settings, "COOKIE_LOVE_CONSENT_RETENTION_DAYS", 1095)  # 3 years

# Default cookie groups, created when the first config is added in the admin without groups
DEFAULT_COOKIE_GROUPS = [
    {
        "name": _("Essential"),
        "slug": "essential",
        "description": _("Required for the website to function properly. These cookies cannot be deactivated."),
        "is_required": True,
        "is_default_enabled": True,
        "order": 0,
        "cookies": [
            {
                "name": "sessionid",
                "provider": _("This website"),
                "duration": _("Session"),
                "purpose": _("Session management"),
            },
            {
                "name": "csrftoken",
                "provider": _("This website"),
                "duration": _("1 year"),
                "purpose": _("CSRF protection"),
            },
            {
                "name": COOKIE_NAME,
                "provider": _("This website"),
                "duration": format_lazy(_("{days} days"), days=COOKIE_DURATION),
                "purpose": _("Stores your cookie consent preferences"),
            },
        ],
    },
    {
        "name": _("Analytics"),
        "slug": "analytics",
        "description": _("Help us understand how visitors use our website so we can improve it."),
        "is_required": False,
        "is_default_enabled": False,
        "order": 1,
        "cookies": [],
    },
    {
        "name": _("Marketing"),
        "slug": "marketing",
        "description": _("Used to deliver personalized advertisements and track their effectiveness."),
        "is_required": False,
        "is_default_enabled": False,
        "order": 2,
        "cookies": [],
    },
    {
        "name": _("Preferences"),
        "slug": "preferences",
        "description": _("Allow the website to remember your preferences such as language or region."),
        "is_required": False,
        "is_default_enabled": False,
        "order": 3,
        "cookies": [],
    },
]
