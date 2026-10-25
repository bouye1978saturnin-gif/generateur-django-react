from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    # Compatibilité : ancien endpoint de santé conservé
    path("api/", include("core.urls")),
    # API versionnée
    path("api/v1/", include("core.urls")),
    path("api/v1/auth/", include("accounts.urls")),
]
