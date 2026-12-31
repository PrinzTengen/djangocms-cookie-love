"""Store accepted groups/cookies on the consent itself; keep the config when a CMS page is deleted."""

from django.db import migrations, models

from djangocms_cookie_love.compat import cms_installed

page_field_operations = []

if cms_installed():
    from djangocms_cookie_love.fields import OptionalPageField

    # on_delete is handled by Django, not by the database: only the state changes.
    page_field_operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="cookieconsentconfig",
                    name="privacy_policy_page",
                    field=OptionalPageField(
                        blank=True,
                        help_text="Select an internal CMS page for the privacy policy",
                        null=True,
                        on_delete=models.SET_NULL,
                        related_name="cookie_config_privacy_configs",
                        to="cms.page",
                        verbose_name="Privacy Policy Page",
                    ),
                ),
                migrations.AlterField(
                    model_name="cookieconsentconfig",
                    name="imprint_page",
                    field=OptionalPageField(
                        blank=True,
                        help_text="Select an internal CMS page for the imprint",
                        null=True,
                        on_delete=models.SET_NULL,
                        related_name="cookie_config_imprint_configs",
                        to="cms.page",
                        verbose_name="Imprint Page",
                    ),
                ),
            ]
        )
    ]


class Migration(migrations.Migration):
    dependencies = [
        ("djangocms_cookie_love", "0005_cookieconsentconfig_imprint_page_and_more"),
    ]

    operations = [
        *page_field_operations,
        migrations.AlterField(
            model_name="cookie",
            name="name",
            field=models.CharField(
                help_text="Technical cookie name, e.g. _ga, _fbp. Use * as a wildcard, e.g. _ga_*",
                max_length=100,
                verbose_name="Cookie Name",
            ),
        ),
        migrations.AddField(
            model_name="userconsent",
            name="accepted_snapshot",
            field=models.JSONField(
                blank=True,
                editable=False,
                help_text="Accepted groups and cookies at the time of consent, unaffected by later changes",
                null=True,
                verbose_name="Accepted Snapshot",
            ),
        ),
    ]
