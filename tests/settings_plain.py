"""Django test settings without django CMS (plain Django project)."""

from .settings import *  # noqa: F403
from .settings import INSTALLED_APPS, TEMPLATES

CMS_APPS = {"cms", "menus", "treebeard", "sekizai"}

INSTALLED_APPS = [app for app in INSTALLED_APPS if app not in CMS_APPS]

TEMPLATES[0]["OPTIONS"]["context_processors"] = [
    processor for processor in TEMPLATES[0]["OPTIONS"]["context_processors"] if processor.split(".")[0] not in CMS_APPS
]
