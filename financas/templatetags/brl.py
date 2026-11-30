from django import template

from ..servicos import formatar_brl

register = template.Library()


@register.filter
def brl(valor):
    return formatar_brl(valor)


@register.filter
def brl_sinal(valor):
    return formatar_brl(valor, sinal=True)


@register.filter
def data_br(d):
    return d.strftime("%d/%m/%Y") if d else ""


DIAS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]


@register.filter
def dia_semana(d):
    return DIAS[d.weekday()] if d else ""


@register.filter
def dia_rotulo(d):
    from datetime import timedelta
    from django.utils import timezone
    hoje = timezone.localdate()
    if d == hoje:
        return "Hoje"
    if d == hoje - timedelta(days=1):
        return "Ontem"
    return f"{d:%d/%m/%Y} · {DIAS[d.weekday()]}"
