"""Admin configuration for cookie consent."""

import csv

from django.contrib import admin, messages
from django.db import transaction
from django.http import HttpResponse
from django.utils.translation import gettext_lazy as _

from .compat import cms_installed
from .models import ConsentVersion, Cookie, CookieConsentConfig, CookieGroup, UserConsent


def sync_current_version(request, config):
    """Keep the current version's snapshot up to date, or tell the admin to publish a new one."""
    version = config.get_current_version()
    if version and not version.sync_snapshot():
        messages.warning(
            request,
            _(
                "Users have already consented to version %(version)s, which does not include your changes. "
                "They will be documented as a new version with the next consent. "
                "Publish a new version yourself if users should be asked again."
            )
            % {"version": version.version},
        )


def csv_safe(value):
    """Prevent spreadsheet programs from running user-supplied text as a formula."""
    return f"'{value}" if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


# ---------------------------------------------------------------------------
# Inline
# ---------------------------------------------------------------------------


class CookieInline(admin.TabularInline):
    """Inline for editing individual cookies within a cookie group."""

    model = Cookie
    extra = 0
    fields = [
        "name",
        "slug",
        "provider",
        "duration",
        "purpose",
        "is_required",
        "order",
    ]
    prepopulated_fields = {"slug": ("name",)}
    ordering = ["order", "name"]


class CookieGroupInline(admin.TabularInline):
    """Inline for editing cookie groups on the config page."""

    model = CookieGroup
    extra = 0
    fields = [
        "name",
        "slug",
        "description",
        "is_required",
        "is_default_enabled",
        "order",
    ]
    prepopulated_fields = {"slug": ("name",)}
    ordering = ["order"]
    show_change_link = True


# ---------------------------------------------------------------------------
# CookieConsentConfig  (Singleton)
# ---------------------------------------------------------------------------


@admin.register(CookieConsentConfig)
class CookieConsentConfigAdmin(admin.ModelAdmin):
    """Admin for the singleton cookie consent configuration."""

    list_display = ["title", "position", "is_active", "updated_at"]
    list_filter = ["is_active"]
    fieldsets = [
        (
            None,
            {
                "fields": ["title", "description", "is_active"],
            },
        ),
        (
            _("Links"),
            {
                "fields": [
                    *(["privacy_policy_page"] if cms_installed() else []),
                    "privacy_policy_url",
                    *(["imprint_page"] if cms_installed() else []),
                    "imprint_url",
                ],
            },
        ),
        (
            _("Design"),
            {
                "fields": ["position"],
            },
        ),
        (
            _("Button Labels"),
            {
                "fields": [
                    "accept_all_label",
                    "reject_all_label",
                    "settings_label",
                    "save_label",
                ],
                "classes": ["collapse"],
            },
        ),
    ]
    inlines = [CookieGroupInline]

    def has_add_permission(self, request):
        """Singleton: only allow adding if no config exists yet."""
        if CookieConsentConfig.objects.exists():
            return False
        return super().has_add_permission(request)

    def save_model(self, request, obj, form, change):
        CookieConsentConfig.lock(pk=obj.pk)
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        """Add the default groups to a new config and update the version snapshot."""
        super().save_related(request, form, formsets, change)
        if not change:
            form.instance.create_default_groups()
        sync_current_version(request, form.instance)


# ---------------------------------------------------------------------------
# CookieGroup  (own admin page with CookieInline)
# ---------------------------------------------------------------------------


@admin.register(CookieGroup)
class CookieGroupAdmin(admin.ModelAdmin):
    """Admin for cookie groups with individual cookie inline editing."""

    list_display = ["name", "slug", "config", "is_required", "order", "cookie_count"]
    list_filter = ["is_required", "config"]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ("name",)}
    inlines = [CookieInline]
    fields = [
        "config",
        "name",
        "slug",
        "description",
        "is_required",
        "is_default_enabled",
        "order",
    ]

    @admin.display(description=_("Cookies"))
    def cookie_count(self, obj):
        return obj.cookie_items.count()

    def save_model(self, request, obj, form, change):
        CookieConsentConfig.lock(pk=obj.config_id)
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        sync_current_version(request, form.instance.config)

    def delete_model(self, request, obj):
        config = CookieConsentConfig.lock(pk=obj.config_id)
        super().delete_model(request, obj)
        sync_current_version(request, config)

    @transaction.atomic
    def delete_queryset(self, request, queryset):
        config_ids = sorted(set(queryset.order_by().values_list("config_id", flat=True)))
        configs = [CookieConsentConfig.lock(pk=pk) for pk in config_ids]
        super().delete_queryset(request, queryset)
        for config in configs:
            sync_current_version(request, config)


# ---------------------------------------------------------------------------
# ConsentVersion
# ---------------------------------------------------------------------------


@admin.register(ConsentVersion)
class ConsentVersionAdmin(admin.ModelAdmin):
    """Admin for cookie consent version management."""

    list_display = ["version", "config", "requires_reconsent", "published_at"]
    list_filter = ["requires_reconsent", "published_at"]
    readonly_fields = ["snapshot", "published_at"]
    fields = [
        "config",
        "version",
        "change_description",
        "requires_reconsent",
        "snapshot",
        "published_at",
    ]

    def save_model(self, request, obj, form, change):
        """Auto-generate snapshot from config on creation."""
        CookieConsentConfig.lock(pk=obj.config_id)
        if not change:
            obj.snapshot = obj.config.create_snapshot()
        super().save_model(request, obj, form, change)


# ---------------------------------------------------------------------------
# UserConsent  (Read-only audit trail)
# ---------------------------------------------------------------------------


@admin.register(UserConsent)
class UserConsentAdmin(admin.ModelAdmin):
    """Read-only admin for GDPR consent audit trail."""

    list_display = [
        "consent_id",
        "version",
        "consent_method",
        "consent_given_at",
    ]
    list_filter = ["consent_method", "consent_given_at", "version"]
    search_fields = ["consent_id", "ip_hash"]
    readonly_fields = [
        "consent_id",
        "version",
        "ip_hash",
        "user_agent",
        "accepted_groups",
        "accepted_cookies",
        "accepted_snapshot",
        "consent_method",
        "consent_given_at",
    ]
    actions = ["export_consent_csv"]

    def has_add_permission(self, request):
        return False  # Consents are only created via the API

    def has_change_permission(self, request, obj=None):
        return False  # Consents are immutable

    def has_delete_permission(self, request, obj=None):
        return False  # Consents must not be deleted (audit trail)

    @admin.action(description=_("Export selected consent records as CSV"))
    def export_consent_csv(self, request, queryset):
        """Export selected consent records as CSV for GDPR compliance."""
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="consent_records.csv"'
        writer = csv.writer(response)
        writer.writerow(
            [
                "Consent ID",
                "Version",
                "IP Hash",
                "User Agent",
                "Consent Method",
                "Accepted Groups",
                "Accepted Cookies",
                "Consent Given At",
            ]
        )
        for consent in queryset.select_related("version").prefetch_related(
            "accepted_groups", "accepted_cookies__group"
        ):
            accepted = consent.get_accepted_snapshot()
            row = [
                str(consent.consent_id),
                str(consent.version),
                consent.ip_hash,
                consent.user_agent,
                consent.get_consent_method_display(),
                ", ".join(group["name"] for group in accepted["groups"]),
                ", ".join(accepted["cookies"]),
                consent.consent_given_at.isoformat(),
            ]
            writer.writerow([csv_safe(value) for value in row])
        return response
