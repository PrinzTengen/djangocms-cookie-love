"""Utility functions for cookie consent."""

import hashlib
from fnmatch import fnmatchcase

from django.conf import settings
from django.utils.crypto import salted_hmac

from .constants import COOKIE_NAME

PUBLIC_IP_SALT = "cookie-love-default-salt"  # default up to 0.1.1, not a secret


def get_ip_salt() -> str:
    """Return the configured salt for IP hashing, or a secret one derived from SECRET_KEY."""
    salt = getattr(settings, "COOKIE_LOVE_IP_SALT", None)
    if salt and salt != PUBLIC_IP_SALT:
        return salt
    return salted_hmac("djangocms_cookie_love.ip_salt", "", algorithm="sha256").hexdigest()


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


def find_rejected_cookies(names, configured_cookies, accepted_cookies) -> list[str]:
    """
    Return those of the given browser cookie names that the user did not accept.

    Configured names may contain wildcards (``_ga_*``). Unknown cookies, required
    cookies and the ones Django needs are never returned.
    """
    accepted_ids = {cookie.pk for cookie in accepted_cookies}
    keep = {COOKIE_NAME, settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME}
    reject = set()
    for cookie in configured_cookies:
        accepted = cookie.pk in accepted_ids or cookie.is_required or cookie.group.is_required
        (keep if accepted else reject).add(cookie.name)

    def matches(name, patterns):
        return any(fnmatchcase(name, pattern) for pattern in patterns)

    return sorted(name for name in set(names) if matches(name, reject) and not matches(name, keep))
