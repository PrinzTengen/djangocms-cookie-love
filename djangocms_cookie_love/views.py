"""API views for cookie consent."""

import json
import uuid
from http.cookies import CookieError

from django.db import transaction
from django.http import JsonResponse
from django.http.request import RawPostDataException
from django.middleware.csrf import get_token
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect

from .constants import (
    COOKIE_DURATION,
    COOKIE_HTTPONLY,
    COOKIE_NAME,
    COOKIE_SAMESITE,
    COOKIE_SECURE,
)
from .models import CookieConsentConfig, UserConsent
from .utils import find_rejected_cookies, get_client_ip, hash_ip

# ---------------------------------------------------------------------------
# GET /cookie-love/api/config/
# ---------------------------------------------------------------------------


def config_view(request):
    """Return the active banner configuration as JSON."""
    if request.method != "GET":
        return JsonResponse({"error": "Method not allowed"}, status=405)

    config = CookieConsentConfig.get_active()
    if not config:
        return JsonResponse({"error": "No active configuration"}, status=404)

    current_version = config.get_current_version()
    groups = config.cookie_groups.all().prefetch_related("cookie_items").order_by("order")

    data = {
        "title": str(config.title),
        "description": str(config.description),
        "privacy_policy_url": config.get_privacy_policy_link(),
        "imprint_url": config.get_imprint_link(),
        "position": config.position,
        "buttons": {
            "accept_all": str(config.accept_all_label),
            "reject_all": str(config.reject_all_label),
            "settings": str(config.settings_label),
            "save": str(config.save_label),
        },
        "version": current_version.version if current_version else "0.0",
        "cookie_groups": [
            {
                "slug": group.slug,
                "name": str(group.name),
                "description": str(group.description),
                "is_required": group.is_required,
                "cookies": [
                    {
                        "slug": cookie.slug,
                        "name": cookie.name,
                        "provider": cookie.provider,
                        "duration": cookie.duration,
                        "purpose": cookie.purpose,
                        "is_required": cookie.is_required,
                    }
                    for cookie in group.cookie_items.all().order_by("order", "name")
                ]
                or (group.cookies or []),
            }
            for group in groups
        ],
    }
    return JsonResponse(data)


# ---------------------------------------------------------------------------
# GET/POST /cookie-love/api/consent/
# ---------------------------------------------------------------------------


@never_cache
@csrf_protect
def consent_view(request):
    """
    GET  – Return current consent status for this user (via cookie).
    POST – Save a new consent decision.
    """
    if request.method == "GET":
        return _get_consent_status(request)
    elif request.method == "POST":
        return _save_consent(request)
    return JsonResponse({"error": "Method not allowed"}, status=405)


def _get_consent_status(request):
    """
    Return the user's current consent status.

    Includes a CSRF token and sets the matching cookie: the page with the banner may come
    from a cache (e.g. the django CMS page cache), which does not deliver a valid one.
    """
    data = {"csrf_token": get_token(request)}
    consent_id = request.COOKIES.get(COOKIE_NAME)
    consent = UserConsent.get_by_consent_id(consent_id) if consent_id else None
    if not consent:
        return JsonResponse({**data, "has_consent": False, "requires_consent": True, "reason": "no_consent"})

    is_valid = consent.is_valid()
    return JsonResponse(
        {
            **data,
            "has_consent": True,
            "consent_id": str(consent.consent_id),
            "version": consent.version.version,
            "accepted_groups": consent.get_accepted_group_slugs(),
            "accepted_cookies": consent.get_accepted_cookie_slugs(),
            "is_current_version": is_valid,
            **({} if is_valid else {"requires_consent": True, "reason": "version_outdated"}),
        }
    )


def _is_string_list(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _error(message, status=400):
    return JsonResponse({"error": message}, status=status)


def _record_decision(request, method, group_slugs=(), cookie_refs=(), visible_cookies=()):
    """
    Store a consent decision with an audit record of what was accepted.

    Returns ``(consent, removed_cookies, error_response)``. Required groups are always
    included. Everything is read and written under one lock and before the commit, so the
    record is consistent and the browser learns about every decision that was stored.
    """
    # Clients may send a random key to repeat a request without storing it twice
    key = request.headers.get("Idempotency-Key", "")
    if key and len(key) < 16:
        return None, [], _error("Idempotency-Key must have at least 16 random characters")
    consent_id = uuid.uuid4()
    if key:
        digest = salted_hmac("djangocms_cookie_love.consent_id", key, algorithm="sha256").digest()
        consent_id = uuid.UUID(bytes=digest[:16], version=4)

    with transaction.atomic():
        config = CookieConsentConfig.lock(is_active=True)
        if not config:
            return None, [], _error("No active configuration", 404)
        version = config.get_current_version()
        if not version:
            return None, [], _error("No published version", 404)

        all_groups = list(config.cookie_groups.prefetch_related("cookie_items"))
        all_cookies = {f"{group.slug}:{c.slug}": c for group in all_groups for c in group.cookie_items.all()}

        unknown_groups = set(group_slugs) - {group.slug for group in all_groups}
        if unknown_groups:
            return None, [], _error(f"Unknown cookie groups: {', '.join(sorted(unknown_groups))}")
        unknown_cookies = set(cookie_refs) - set(all_cookies)
        if unknown_cookies:
            return None, [], _error(f"Unknown cookies: {', '.join(sorted(unknown_cookies))}")

        groups = [group for group in all_groups if group.is_required or group.slug in group_slugs]
        cookies = [c for ref, c in all_cookies.items() if c.group in groups or ref in cookie_refs]
        snapshot = UserConsent.build_snapshot(groups, cookies)
        removed_cookies = find_rejected_cookies(
            [*request.COOKIES, *visible_cookies],
            all_cookies.values(),
            cookies,
        )

        consent = UserConsent.get_by_consent_id(consent_id) if key else None
        if consent:
            if (consent.consent_method, consent.get_accepted_snapshot()) != (method, snapshot):
                return None, [], _error("Idempotency-Key was already used for another decision", 409)
            return consent, removed_cookies, None

        consent = UserConsent.objects.create(
            consent_id=consent_id,
            version=version.for_current_config(),
            ip_hash=hash_ip(get_client_ip(request)),
            user_agent=request.META.get("HTTP_USER_AGENT", ""),
            consent_method=method,
            accepted_snapshot=snapshot,
        )
        consent.accepted_groups.set(groups)
        consent.accepted_cookies.set(cookies)
    return consent, removed_cookies, None


def _finish_response(request, response, consent, removed_cookies):
    """Set the consent cookie and delete cookies the user did not accept."""
    for name in removed_cookies:
        if name in request.COOKIES:  # the others are deleted by the script
            try:
                response.delete_cookie(name)
            except CookieError:
                pass  # browsers accept names that Python does not
    response.set_cookie(
        COOKIE_NAME,
        str(consent.consent_id),
        max_age=COOKIE_DURATION * 86400,
        secure=COOKIE_SECURE,
        samesite=COOKIE_SAMESITE,
        httponly=COOKIE_HTTPONLY,
    )
    return response


def _save_consent(request):
    """Create a new UserConsent from the submitted data."""
    try:
        data = json.loads(request.body)
    except ValueError:
        return _error("Invalid JSON")
    if not isinstance(data, dict):
        return _error("Request body must be a JSON object")

    group_slugs = data.get("accepted_groups", [])
    cookie_refs = data.get("accepted_cookies", [])
    visible_cookies = data.get("visible_cookies", [])
    method = data.get("consent_method", "")

    valid_methods = [choice[0] for choice in UserConsent.CONSENT_METHOD_CHOICES]
    if method not in valid_methods:
        return _error(f"Invalid consent_method. Must be one of: {', '.join(valid_methods)}")
    if not _is_string_list(group_slugs):
        return _error("accepted_groups must be a list of slugs")
    if not _is_string_list(cookie_refs):
        return _error("accepted_cookies must be a list of 'group_slug:cookie_slug' strings")
    if not _is_string_list(visible_cookies):
        return _error("visible_cookies must be a list of cookie names")

    consent, removed_cookies, error = _record_decision(request, method, group_slugs, cookie_refs, visible_cookies)
    if error:
        return error

    response = JsonResponse(
        {
            "consent_id": str(consent.consent_id),
            "version": consent.version.version,
            "accepted_groups": consent.get_accepted_group_slugs(),
            "accepted_cookies": consent.get_accepted_cookie_slugs(),
            "removed_cookies": removed_cookies,
            "consent_given_at": consent.consent_given_at.isoformat(),
        },
        status=201,
    )
    return _finish_response(request, response, consent, removed_cookies)


# ---------------------------------------------------------------------------
# POST /cookie-love/api/consent/revoke/
# ---------------------------------------------------------------------------


@csrf_protect
def revoke_view(request):
    """Revoke optional consent — create new consent with only essential groups."""
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed"}, status=405)

    # The body is optional and must never prevent a revocation
    try:
        visible_cookies = json.loads(request.body)["visible_cookies"]
    except (ValueError, KeyError, TypeError, RawPostDataException):
        visible_cookies = []
    if not _is_string_list(visible_cookies):
        visible_cookies = []

    consent, removed_cookies, error = _record_decision(request, "revoke", visible_cookies=visible_cookies)
    if error:
        return error

    response = JsonResponse(
        {
            "consent_id": str(consent.consent_id),
            "accepted_groups": consent.get_accepted_group_slugs(),
            "accepted_cookies": consent.get_accepted_cookie_slugs(),
            "removed_cookies": removed_cookies,
            "revoked_at": consent.consent_given_at.isoformat(),
        }
    )
    return _finish_response(request, response, consent, removed_cookies)
