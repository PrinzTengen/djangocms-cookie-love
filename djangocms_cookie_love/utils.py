"""Utility functions for cookie consent."""

import hashlib
from fnmatch import fnmatchcase

from django.conf import settings

from .constants import COOKIE_NAME

DEFAULT_IP_SALT = "cookie-love-default-salt"


def get_ip_salt() -> str:
    """Return the configured salt for IP hashing."""
    return getattr(settings, "COOKIE_LOVE_IP_SALT", DEFAULT_IP_SALT)


def hash_ip(ip_address: str) -> str:
    """
    Hash an IP address with SHA-256 and a configurable salt.
    Returns a 64-character hex string. Never stores the raw IP.
    """
    return hashlib.sha256(f"{get_ip_salt()}:{ip_address}".encode()).hexdigest()


def get_client_ip(request) -> str:
    """
    Extract the client IP address from a Django request.
    Supports X-Forwarded-For header for reverse proxies.
    """
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


def find_rejected_cookies(request, config, accepted_cookies) -> list[str]:
    """
    Return the names of cookies in this request that the user did not accept.

    Configured names may contain wildcards (``_ga_*``). Unknown cookies, required
    cookies and the ones Django needs are never returned.
    """
    from .models import Cookie

    accepted_ids = {cookie.pk for cookie in accepted_cookies}
    keep = {COOKIE_NAME, settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME}
    reject = set()
    for cookie in Cookie.objects.filter(group__config=config).select_related("group"):
        accepted = cookie.pk in accepted_ids or cookie.is_required or cookie.group.is_required
        (keep if accepted else reject).add(cookie.name)

    def matches(name, patterns):
        return any(fnmatchcase(name, pattern) for pattern in patterns)

    return sorted(name for name in request.COOKIES if matches(name, reject) and not matches(name, keep))
