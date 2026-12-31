"""Tests for the audit trail, default groups, cookie deletion and input validation."""

import csv
import io
import json

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.template.loader import render_to_string
from django.test import Client
from django.urls import reverse
from django.utils import translation

from djangocms_cookie_love import views
from djangocms_cookie_love.models import ConsentVersion, Cookie, CookieConsentConfig, CookieGroup, UserConsent
from djangocms_cookie_love.utils import hash_ip

CONSENT_URL = "/cookie-love/api/consent/"
REVOKE_URL = "/cookie-love/api/consent/revoke/"


def post_consent(client, groups=(), cookies=(), method="settings"):
    data = {"accepted_groups": list(groups), "accepted_cookies": list(cookies), "consent_method": method}
    return client.post(CONSENT_URL, json.dumps(data), content_type="application/json")


@pytest.fixture
def admin_client(client, db):
    client.force_login(User.objects.create_superuser("admin", "admin@example.com", "pw"))
    return client


class TestAuditTrail:
    def test_first_consent_freezes_the_groups_shown(self, client, config, essential_group, analytics_group):
        """Version 1.0 is created before the groups; its snapshot must still contain them."""
        assert config.get_current_version().snapshot["cookie_groups"] == []
        assert post_consent(client, ["analytics"]).status_code == 201
        slugs = [g["slug"] for g in config.get_current_version().snapshot["cookie_groups"]]
        assert slugs == ["essential", "analytics"]

    def test_used_snapshot_is_never_changed(self, client, config, essential_group):
        post_consent(client)
        version = config.get_current_version()
        CookieGroup.objects.create(config=config, name="New", slug="new", description="New")
        assert version.sync_snapshot() is False
        post_consent(client)
        assert ConsentVersion.objects.get(pk=version.pk).snapshot == version.snapshot

    def test_changed_config_gets_its_own_version(self, client, config, essential_group):
        """A consent never points to a version that does not describe what was accepted."""
        assert post_consent(client).json()["version"] == "1.0"
        for number in (1, 2):
            CookieGroup.objects.create(config=config, name="New", slug=f"new{number}", description="New")
            assert post_consent(client).json()["version"] == f"1.0-auto{number}"
            assert post_consent(client).json()["version"] == f"1.0-auto{number}"
            assert UserConsent.objects.first().version.snapshot == config.create_snapshot()
        # Users are only asked again if the admin wants that
        assert all(consent.is_valid() for consent in UserConsent.objects.all())

    def test_consent_survives_group_deletion(self, client, config, analytics_group, analytics_cookies):
        post_consent(client, ["analytics"])
        analytics_group.delete()
        accepted = UserConsent.objects.get().get_accepted_snapshot()
        assert accepted["groups"] == [{"slug": "analytics", "name": "Analytics"}]
        assert sorted(accepted["cookies"]) == ["analytics:ga", "analytics:gid"]
        status = client.get(CONSENT_URL)
        assert status.json()["accepted_groups"] == ["analytics"]
        assert sorted(status.json()["accepted_cookies"]) == ["analytics:ga", "analytics:gid"]
        assert status.wsgi_request.cookie_consent_groups == ["analytics"]
        assert "analytics:ga" in status.wsgi_request.cookie_consent_cookies

    def test_nothing_is_stored_if_the_cleanup_fails(self, client, config, analytics_group, monkeypatch):
        def fail(*args):
            raise RuntimeError

        monkeypatch.setattr(views, "find_rejected_cookies", fail)
        with pytest.raises(RuntimeError):
            client.post(REVOKE_URL)
        assert not UserConsent.objects.exists()

    def test_repeated_request_is_stored_once(self, client, config, analytics_group):
        def post(groups, key):
            data = json.dumps({"accepted_groups": groups, "consent_method": "settings"})
            return client.post(CONSENT_URL, data, content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)

        first, second = post(["analytics"], "k" * 32), post(["analytics"], "k" * 32)
        assert first.status_code == second.status_code == 201
        assert first.json()["consent_id"] == second.json()["consent_id"]
        assert post([], "k" * 32).status_code == 409
        assert post([], "short").status_code == 400
        assert UserConsent.objects.count() == 1
        assert post(["analytics"], "x" * 32).json()["consent_id"] != first.json()["consent_id"]

    def test_csv_export_uses_audit_record_and_escapes_formulas(self, admin_client, config, analytics_group):
        admin_client.defaults["HTTP_USER_AGENT"] = '=HYPERLINK("http://evil.example")'
        post_consent(admin_client, ["analytics"])
        analytics_group.delete()
        response = admin_client.post(
            reverse("admin:djangocms_cookie_love_userconsent_changelist"),
            {"action": "export_consent_csv", "_selected_action": [UserConsent.objects.get().pk]},
        )
        row = next(csv.DictReader(io.StringIO(response.content.decode())))
        assert row["User Agent"].startswith("'=HYPERLINK")
        assert row["Accepted Groups"] == "Analytics"

    def test_admin_warns_about_undocumented_changes(self, admin_client, config, consent, analytics_group):
        url = reverse("admin:djangocms_cookie_love_cookiegroup_delete", args=[analytics_group.pk])
        response = admin_client.post(url, {"post": "yes"}, follow=True)
        assert any("documented as a new version" in str(m) for m in response.context["messages"])


@pytest.mark.django_db(transaction=True)
def test_migration_fills_snapshots_of_existing_consents():
    app = "djangocms_cookie_love"
    leaves = [node for node in MigrationExecutor(connection).loader.graph.leaf_nodes() if node[0] == app]
    try:
        executor = MigrationExecutor(connection)
        executor.migrate([(app, "0005_cookieconsentconfig_imprint_page_and_more")])
        old = executor.loader.project_state([(app, "0005_cookieconsentconfig_imprint_page_and_more")]).apps
        config = old.get_model(app, "CookieConsentConfig").objects.create()
        version = old.get_model(app, "ConsentVersion").objects.create(config=config, version="1", snapshot={})
        group = old.get_model(app, "CookieGroup").objects.create(config=config, name="Ads", slug="ads")
        cookie = old.get_model(app, "Cookie").objects.create(group=group, name="_fbp", slug="fbp")
        consent = old.get_model(app, "UserConsent").objects.create(version=version, consent_method="api")
        consent.accepted_groups.add(group)
        consent.accepted_cookies.add(cookie)

        # The old release must still be able to save consents while 0006 is applied
        MigrationExecutor(connection).migrate([(app, "0006_consent_snapshot_and_page_set_null")])
        old.get_model(app, "UserConsent").objects.create(version=version, consent_method="api")
    finally:
        MigrationExecutor(connection).migrate(leaves)
    assert UserConsent.objects.get(accepted_groups=group.pk).accepted_snapshot == {
        "groups": [{"slug": "ads", "name": "Ads"}],
        "cookies": ["ads:fbp"],
    }


class TestDefaultGroups:
    def test_created_completely_or_not_at_all(self, config, monkeypatch):
        def fail(*args, **kwargs):
            raise RuntimeError

        with monkeypatch.context() as patch:
            patch.setattr(Cookie.objects, "create", fail)
            with pytest.raises(RuntimeError):
                config.create_default_groups()
        assert not config.cookie_groups.exists()
        assert len(config.create_default_groups()) == 4

    def add_config(self, client, **extra):
        data = {
            "title": "Cookies",
            "description": "Text",
            "is_active": "on",
            "position": "bottom",
            "accept_all_label": "Yes",
            "reject_all_label": "No",
            "settings_label": "Settings",
            "save_label": "Save",
            "cookie_groups-TOTAL_FORMS": "0",
            "cookie_groups-INITIAL_FORMS": "0",
            **extra,
        }
        response = client.post(reverse("admin:djangocms_cookie_love_cookieconsentconfig_add"), data)
        assert response.status_code == 302, response.context["errors"]
        return CookieConsentConfig.objects.get()

    def test_created_for_new_config(self, admin_client):
        config = self.add_config(admin_client)
        assert list(config.cookie_groups.values_list("slug", flat=True)) == [
            "essential",
            "analytics",
            "marketing",
            "preferences",
        ]
        assert Cookie.objects.filter(group__slug="essential", is_required=True).count() == 3
        assert len(ConsentVersion.objects.get().snapshot["cookie_groups"]) == 4

    def test_not_created_when_groups_are_entered(self, admin_client):
        group = {"name": "Mine", "slug": "essential", "description": "Mine", "order": "0"}
        config = self.add_config(
            admin_client,
            **{"cookie_groups-TOTAL_FORMS": "1"},
            **{f"cookie_groups-0-{key}": value for key, value in group.items()},
        )
        assert [g.name for g in config.cookie_groups.all()] == ["Mine"]


class TestCookieDeletion:
    @pytest.fixture(autouse=True)
    def cookies(self, client, config, essential_group, essential_cookies, analytics_group, analytics_cookies):
        Cookie.objects.create(group=analytics_group, name="_ga_*", slug="ga-any")
        for name in ("_ga", "_gid", "_ga_ABC123", "sessionid", "csrftoken", "unknown"):
            client.cookies[name] = "x"

    @staticmethod
    def deleted(response):
        names = response.json()["removed_cookies"]
        assert all(response.cookies[name]["max-age"] == 0 for name in names)
        return set(names)

    def test_revoke_deletes_only_rejected_cookies(self, client):
        response = client.post(REVOKE_URL)
        assert response.json()["removed_cookies"] == ["_ga", "_ga_ABC123", "_gid"]
        assert response.json()["accepted_cookies"] == ["essential:sessionid"]
        assert self.deleted(response) == {"_ga", "_ga_ABC123", "_gid"}

    def test_partial_consent_keeps_accepted_cookie(self, client):
        response = post_consent(client, cookies=["analytics:ga"])
        assert self.deleted(response) == {"_ga_ABC123", "_gid"}

    def test_accept_all_deletes_nothing(self, client):
        assert self.deleted(post_consent(client, ["analytics"])) == set()

    def test_django_cookies_are_protected(self, client, analytics_group):
        Cookie.objects.create(group=analytics_group, name="*", slug="everything")
        assert self.deleted(client.post(REVOKE_URL)) == {"_ga", "_ga_ABC123", "_gid", "unknown"}

    def test_cookies_only_visible_to_the_page(self, client):
        """Cookies with another path are not sent to the API, so the script reports them."""
        data = json.dumps({"visible_cookies": ["_ga_shop", "other", "sessionid"]})
        response = client.post(REVOKE_URL, data, content_type="application/json")
        assert response.json()["removed_cookies"] == ["_ga", "_ga_ABC123", "_ga_shop", "_gid"]
        assert "_ga_shop" not in response.cookies

    def test_secure_prefix_and_unusual_names(self, client, analytics_group):
        Cookie.objects.create(group=analytics_group, name="__Host-*", slug="host")
        response = client.post(REVOKE_URL, HTTP_COOKIE="__Host-ads=1; _ga_[x]=1")
        assert response.status_code == 200
        assert response.json()["removed_cookies"] == ["__Host-ads", "_ga_[x]"]
        assert response.cookies["__Host-ads"]["secure"]

    @pytest.mark.parametrize("body", ["", "[]", "nonsense", '{"visible_cookies": 1}'])
    def test_revoke_ignores_invalid_body(self, client, body):
        assert client.post(REVOKE_URL, body, content_type="application/json").status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        [],
        "text",
        None,
        {"consent_method": {}},
        {"consent_method": "api", "accepted_groups": [{}]},
        {"consent_method": "api", "accepted_groups": None},
        {"consent_method": "api", "accepted_cookies": [1]},
        {"consent_method": "api", "accepted_cookies": ["no-group"]},
        {"consent_method": "api", "accepted_cookies": ["analytics:unknown"]},
        {"consent_method": "api", "visible_cookies": "_ga"},
    ],
)
def test_malformed_input_is_rejected(client, config, body):
    assert client.post(CONSENT_URL, json.dumps(body), content_type="application/json").status_code == 400
    assert not UserConsent.objects.exists()


def test_status_provides_csrf_token(config):
    """Pages from a cache have no valid token, so the script gets it from the status."""
    client = Client(enforce_csrf_checks=True)
    assert client.post(REVOKE_URL).status_code == 403
    response = client.get(CONSENT_URL)
    assert "no-store" in response["Cache-Control"]
    token = response.json()["csrf_token"]
    assert client.post(REVOKE_URL, HTTP_X_CSRFTOKEN=token).status_code == 200


def test_ip_salt_falls_back_to_secret_key(settings):
    settings.COOKIE_LOVE_IP_SALT = "configured"
    configured = hash_ip("127.0.0.1")
    settings.COOKIE_LOVE_IP_SALT = "cookie-love-default-salt"  # public default of old releases
    fallback = hash_ip("127.0.0.1")
    settings.COOKIE_LOVE_IP_SALT = ""
    assert hash_ip("127.0.0.1") == fallback != configured
    del settings.COOKIE_LOVE_IP_SALT
    assert hash_ip("127.0.0.1") == fallback
    settings.SECRET_KEY = "another"
    assert hash_ip("127.0.0.1") != fallback


@pytest.mark.parametrize("variant", ["", "bootstrap/", "tailwind/", "custom/"])
def test_banner_variants_render_in_german(config, analytics_group, variant):
    context = {"cookie_config": config, "cookie_groups": config.cookie_groups.all()}
    with translation.override("de"):
        html = render_to_string(f"djangocms_cookie_love/{variant}banner.html", context)
    assert "Datenschutzerklärung" in html
    assert 'id="cookie-love-settings"' in html
    assert "bridge" not in html
