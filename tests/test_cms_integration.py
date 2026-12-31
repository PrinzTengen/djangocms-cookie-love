"""Tests for running with django CMS, without it, and for adding it later."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.apps import apps
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder
from django.template.loader import render_to_string
from django.test import Client
from django.urls import reverse
from django.utils import translation

from djangocms_cookie_love.management.commands import cookie_love_add_page_fields as command
from djangocms_cookie_love.models import CookieConsentConfig

HAS_CMS = apps.is_installed("cms")
PAGE_COLUMNS = {"privacy_policy_page_id", "imprint_page_id"}


def config_columns():
    with connection.cursor() as cursor:
        table = CookieConsentConfig._meta.db_table
        return {column.name for column in connection.introspection.get_table_description(cursor, table)}


def test_admin_pages_render(client, config, essential_group, version):
    """The admin forms render on every supported Django version, with and without CMS."""
    client.force_login(User.objects.create_superuser("admin", "admin@example.com", "pw"))
    for model in ("cookieconsentconfig", "cookiegroup", "consentversion", "userconsent"):
        response = client.get(reverse(f"admin:djangocms_cookie_love_{model}_changelist"))
        assert response.status_code == 200, model

    response = client.get(reverse("admin:djangocms_cookie_love_cookieconsentconfig_change", args=[config.pk]))
    assert response.status_code == 200
    assert ("privacy_policy_page" in response.context["adminform"].form.fields) is HAS_CMS


@pytest.mark.skipif(HAS_CMS, reason="plain Django only")
class TestWithoutCMS:
    def test_page_fields_do_not_exist(self, db):
        assert not hasattr(CookieConsentConfig, "privacy_policy_page")
        assert not PAGE_COLUMNS & config_columns()

    def test_add_page_fields_requires_cms(self, db):
        with pytest.raises(CommandError):
            call_command("cookie_love_add_page_fields")

    def test_links_use_external_urls(self, config):
        assert config.get_privacy_policy_link() == "https://example.com/privacy"
        assert config.get_imprint_link() == "https://example.com/imprint"


@pytest.mark.skipif(not HAS_CMS, reason="requires django CMS")
class TestWithCMS:
    @pytest.fixture(autouse=True)
    def clear_page_cache(self):
        cache.clear()
        yield
        cache.clear()

    @pytest.fixture
    def page(self, db):
        from cms.api import create_page

        user = User.objects.create_superuser("editor", "editor@example.com", "pw")
        return create_page("Privacy", "cms_page.html", "en", slug="privacy", created_by=user)

    def test_page_columns_exist(self, db):
        assert PAGE_COLUMNS <= config_columns()

    def test_internal_page_is_preferred_over_url(self, config, page):
        config.privacy_policy_page = page
        config.save()
        config = CookieConsentConfig.objects.get(pk=config.pk)
        assert config.get_privacy_policy_link() == page.get_absolute_url()
        assert config.get_imprint_link() == "https://example.com/imprint"

    def test_deleting_the_page_keeps_the_config(self, config, consent, page):
        config.privacy_policy_page = page
        config.imprint_page = page
        config.save()
        page.delete()
        config = CookieConsentConfig.objects.get(pk=config.pk)
        assert config.privacy_policy_page is None
        assert config.imprint_page is None
        assert config.get_privacy_policy_link() == "https://example.com/privacy"

    def test_banner_links_to_internal_page(self, config, page):
        config.privacy_policy_url = ""
        config.privacy_policy_page = page
        config.save()
        html = render_to_string("djangocms_cookie_love/banner.html", {"cookie_config": config})
        assert f'href="{page.get_absolute_url()}"' in html

    def test_snapshot_does_not_depend_on_language(self, config, page):
        """Otherwise every language change would look like a changed configuration."""
        from cms.api import create_page_content

        user = User.objects.get(username="editor")
        create_page_content("de", "Datenschutz", page, slug="datenschutz", created_by=user)
        config.privacy_policy_page = page
        config.save()
        snapshot = config.create_snapshot()
        with translation.override("de"):
            assert CookieConsentConfig.objects.get().create_snapshot() == snapshot

    def test_consent_works_on_cached_page(self, config, essential_group, settings):
        """Only the first visitor of a page in the CMS cache gets a CSRF cookie with it."""
        from cms.api import create_page

        # Without the toolbar middleware, django CMS does not cache pages
        settings.MIDDLEWARE = [*settings.MIDDLEWARE, "cms.middleware.toolbar.ToolbarMiddleware"]
        user = User.objects.create_superuser("editor", "editor@example.com", "pw")
        page = create_page("Banner", "cms_banner_page.html", "en", slug="banner", created_by=user)
        url = page.get_absolute_url("en")
        assert "csrftoken" in Client().get(url).cookies
        visitor = Client(enforce_csrf_checks=True)
        assert "csrftoken" not in visitor.get(url).cookies
        token = visitor.get("/cookie-love/api/consent/").json()["csrf_token"]
        response = visitor.post("/cookie-love/api/consent/revoke/", HTTP_X_CSRFTOKEN=token)
        assert response.status_code == 200

    def test_failed_command_keeps_migration_records(self, db, monkeypatch):
        applied = MigrationRecorder(connection).applied_migrations().keys()

        def fail(*args, **kwargs):
            # Nothing is missing in the database while the CMS migrations run
            assert MigrationRecorder(connection).migration_qs.filter(app=command.APP_LABEL).count() == 7
            assert not any(app == command.APP_LABEL for app, _ in MigrationRecorder(connection).applied_migrations())
            raise RuntimeError

        monkeypatch.setattr(command, "call_command", fail)
        with pytest.raises(RuntimeError):
            call_command("cookie_love_add_page_fields")
        assert MigrationRecorder(connection).applied_migrations().keys() == applied

    def test_plugin_renders_on_page(self, client, config, essential_group, page):
        from cms.api import add_plugin

        placeholder = page.get_placeholders("en").get(slot="content")
        add_plugin(placeholder, "CookieConsentPlugin", "en")
        response = client.get(page.get_absolute_url("en"))
        assert response.status_code == 200
        assert 'id="cookie-love-banner"' in response.content.decode()

    def test_cms_can_be_added_to_existing_plain_project(self, tmp_path):
        """The documented route: run the command, then migrate – data survives."""

        def manage(settings, *args):
            env = {
                **os.environ,
                "DJANGO_SETTINGS_MODULE": settings,
                "COOKIE_LOVE_TEST_DB": str(tmp_path / "db.sqlite3"),
            }
            result = subprocess.run(
                [sys.executable, "-m", "django", *args],
                env=env,
                cwd=Path(__file__).resolve().parent.parent,
                capture_output=True,
                text=True,
            )
            assert result.returncode == 0, result.stderr
            return result.stdout

        query = "from djangocms_cookie_love.models import CookieConsentConfig as C; "
        manage("tests.settings_plain", "migrate", "-v0")
        manage("tests.settings_plain", "shell", "-c", query + "C.objects.create(title='Keep me')")
        assert "Added 2" in manage("tests.settings", "cookie_love_add_page_fields")
        assert "Added 0" in manage("tests.settings", "cookie_love_add_page_fields")
        manage("tests.settings", "migrate", "-v0")
        manage("tests.settings", "migrate", "--check")
        out = manage(
            "tests.settings", "shell", "-c", query + "print(C.objects.get().title, C.objects.get().imprint_page)"
        )
        assert "Keep me None" in out
