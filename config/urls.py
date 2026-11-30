from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from financas.forms_auth import LoginView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("entrar/", LoginView.as_view(), name="login"),
    path("sair/", auth_views.LogoutView.as_view(), name="logout"),
    path("senha/", auth_views.PasswordChangeView.as_view(success_url="/perfil/?senha=ok"), name="password_change"),
    path("", include("financas.urls")),
]
