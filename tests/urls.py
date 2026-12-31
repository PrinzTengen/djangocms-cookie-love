"""URL configuration for tests."""

from django.apps import apps
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("cookie-love/", include("djangocms_cookie_love.urls")),
]

if apps.is_installed("cms"):
    urlpatterns.append(path("", include("cms.urls")))
