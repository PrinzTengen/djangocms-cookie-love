"""Model fields that require django CMS. Only import this module if CMS is installed."""

from cms.models.fields import PageField
from django.db import models


class OptionalPageField(PageField):
    """
    A PageField that is cleared when the page is deleted.

    ``PageField`` ignores the ``on_delete`` argument and always cascades, so
    deleting a CMS page would delete the object pointing to it.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.remote_field.on_delete = models.SET_NULL
