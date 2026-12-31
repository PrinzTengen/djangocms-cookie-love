"""Tests for running with django CMS, without it, and for adding it later."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.apps import apps
from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.db import connection
from django.template.loader import render_to_string
from django.urls import reverse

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
