"""Helpers for running with and without django CMS."""

from django.apps import apps


def cms_installed() -> bool:
    """
    Return True if django CMS is part of this project.

    Checks ``INSTALLED_APPS`` instead of trying an import: the ``cms`` package
    may be present in the environment without being used by the project.
    """
    return apps.is_installed("cms")
