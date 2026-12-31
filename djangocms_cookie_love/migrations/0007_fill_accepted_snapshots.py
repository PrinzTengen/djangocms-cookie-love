"""Freeze what existing consents accepted, as far as the groups still exist."""

from django.db import migrations

BATCH_SIZE = 500


def fill_snapshots(apps, schema_editor):
    UserConsent = apps.get_model("djangocms_cookie_love", "UserConsent")
    consents = UserConsent.objects.using(schema_editor.connection.alias)
    last_pk = 0
    while True:
        batch = list(
            consents.filter(accepted_snapshot__isnull=True, pk__gt=last_pk)
            .order_by("pk")
            .prefetch_related("accepted_groups", "accepted_cookies__group")[:BATCH_SIZE]
        )
        if not batch:
            break
        for consent in batch:
            consent.accepted_snapshot = {
                "groups": [{"slug": g.slug, "name": g.name} for g in consent.accepted_groups.all()],
                "cookies": [f"{c.group.slug}:{c.slug}" for c in consent.accepted_cookies.all()],
            }
        consents.bulk_update(batch, ["accepted_snapshot"])
        last_pk = batch[-1].pk


class Migration(migrations.Migration):
    # Each batch is committed on its own, so large tables are not locked for long.
    # If interrupted, running it again continues with the remaining records.
    atomic = False

    dependencies = [
        ("djangocms_cookie_love", "0006_consent_snapshot_and_page_set_null"),
    ]

    operations = [
        migrations.RunPython(fill_snapshots, migrations.RunPython.noop),
    ]
