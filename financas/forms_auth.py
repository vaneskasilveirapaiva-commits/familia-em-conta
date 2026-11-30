from django import forms
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache

MAX_TENTATIVAS = 5
BLOQUEIO_SEGUNDOS = 15 * 60


def _chave(request, email):
    ip = (request.META.get("HTTP_X_FORWARDED_FOR") or request.META.get("REMOTE_ADDR") or "").split(",")[0].strip()
    return f"login-falhas:{email}:{ip}"


class LoginForm(AuthenticationForm):
    """Login por e-mail, com bloqueio temporário após várias senhas erradas."""

    username = forms.CharField(label="E-mail", widget=forms.EmailInput(attrs={"autofocus": True, "autocomplete": "email"}))
    error_messages = {
        **AuthenticationForm.error_messages,
        "bloqueado": "Muitas tentativas incorretas. Aguarde 15 minutos e tente de novo.",
    }

    def clean(self):
        email = (self.cleaned_data.get("username") or "").strip().lower()
        self.cleaned_data["username"] = email
        chave = _chave(self.request, email)
        if cache.get(chave, 0) >= MAX_TENTATIVAS:
            raise forms.ValidationError(self.error_messages["bloqueado"], code="bloqueado")
        try:
            dados = super().clean()
        except forms.ValidationError:
            try:
                cache.incr(chave)
            except ValueError:
                cache.set(chave, 1, BLOQUEIO_SEGUNDOS)
            raise
        cache.delete(chave)
        return dados


class LoginView(auth_views.LoginView):
    authentication_form = LoginForm
    redirect_authenticated_user = True
