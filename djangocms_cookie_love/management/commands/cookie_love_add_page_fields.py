"""Management command for projects that add django CMS after installing this package."""

from contextlib import contextmanager

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.migrations.recorder import MigrationRecorder

from djangocms_cookie_love.compat import cms_installed
from djangocms_cookie_love.models import CookieConsentConfig

APP_LABEL = "djangocms_cookie_love"
PAGE_FIELDS_MIGRATION = "0005_cookieconsentconfig_imprint_page_and_more"


@contextmanager
def hidden_migration_records():
    """Let Django ignore that our migrations are applied. The database is not changed."""
    original = MigrationRecorder.applied_migrations

    def applied_migrations(self):
        return {key: value for key, value in original(self).items() if key[0] != APP_LABEL}

    MigrationRecorder.applied_migrations = applied_migrations
    try:
        yield
    finally:
        MigrationRecorder.applied_migrations = original


class Command(BaseCommand):
    help = (
        "Run this once instead of a plain 'migrate' after adding django CMS to a project that already "
        "uses this package. Migrates django CMS and adds the page columns (privacy policy, imprint) "
        "that were skipped before. Existing data is kept. Safe to run repeatedly."
    )

    def add_arguments(self, parser):
        parser.add_argument("--database", default=DEFAULT_DB_ALIAS, help="Database to update")

    def handle(self, *args, **options):
        if not cms_installed():
            raise CommandError('Add "cms" to INSTALLED_APPS first.')

        connection = connections[options["database"]]
        if (APP_LABEL, PAGE_FIELDS_MIGRATION) not in MigrationRecorder(connection).applied_migrations():
            raise CommandError('The page fields are not migrated yet. Run "migrate" instead.')

        self.migrate_cms(connection, options["verbosity"])
        added = self.add_missing_columns(connection)
        self.stdout.write(self.style.SUCCESS(f"Added {added} column(s)."))

    def migrate_cms(self, connection, verbosity):
        """
        Migrate django CMS although our migration 0005 was applied before it.

        Django refuses to migrate while a migration is recorded as applied before its
        dependency, so our records are hidden while the CMS migrations run.
        """
        with hidden_migration_records():
            call_command("migrate", "cms", database=connection.alias, verbosity=verbosity, interactive=False)

    def add_missing_columns(self, connection):
        with connection.cursor() as cursor:
            table = CookieConsentConfig._meta.db_table
            existing = {column.name for column in connection.introspection.get_table_description(cursor, table)}

        fields = [CookieConsentConfig._meta.get_field(name) for name in ("privacy_policy_page", "imprint_page")]
        missing = [field for field in fields if field.column not in existing]
        with connection.schema_editor() as editor:
            for field in missing:
                editor.add_field(CookieConsentConfig, field)
        return len(missing)
