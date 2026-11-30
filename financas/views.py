import csv
import io
import json
from functools import wraps

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import servicos as sv
from .forms import (
    CadastroForm, CategoriaForm, CodigoConviteForm, ContaFinanceiraForm, ContaFixaForm, ConviteForm,
    ExcluirContaForm, FamiliaForm, FiltroLancamentosForm, FiltroRelatorioForm, LancamentoForm, OrcamentoForm,
    PagarContaForm, PerfilForm, PermissoesForm, QuitarForm, SaldoForm,
)
from .models import (
    ESCOPO_AJUDA, Categoria, ContaFinanceira, ContaFixa, Convite, Historico, Lancamento, Membro,
    OcorrenciaConta, Orcamento,
)


# ---------------------------------------------------------------- utilidades

def com_membro(view):
    """Exige login e injeta request.membro (cria uma família se o usuário ainda não tiver)."""

    @login_required
    @wraps(view)
    def inner(request, *args, **kwargs):
        membro = getattr(request.user, "membro", None)
        if membro is None:
            membro = sv.criar_familia_para(request.user)
        request.membro = membro
        return view(request, *args, **kwargs)

    return inner


def so_admin(view):
    @com_membro
    @wraps(view)
    def inner(request, *args, **kwargs):
        if not request.membro.is_admin:
            messages.error(request, "Apenas o administrador da família pode fazer isso.")
            return redirect("familia")
        return view(request, *args, **kwargs)

    return inner


def _visao(request):
    v = request.GET.get("visao") or request.session.get("visao", sv.PESSOAL)
    if v not in (sv.PESSOAL, sv.FAMILIA) or (v == sv.FAMILIA and not request.membro.pode("pode_ver_familia")):
        v = sv.PESSOAL
    request.session["visao"] = v
    return v


def _voltar(request, padrao="painel"):
    destino = request.POST.get("next") or request.GET.get("next")
    if destino and destino.startswith("/") and not destino.startswith("//"):
        return redirect(destino)
    return redirect(padrao)


# ---------------------------------------------------------------- conta de usuário

def cadastro(request):
    if request.user.is_authenticated:
        return redirect("painel")
    codigo = request.GET.get("convite") or request.POST.get("convite")
    convite = Convite.objects.filter(codigo=codigo).first() if codigo else None
    if convite and not convite.valido:
        messages.warning(request, "Este convite expirou ou já foi usado. Você pode criar sua conta mesmo assim.")
        convite = None
    form = CadastroForm(request.POST or None, convite=convite)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        if convite:
            sv.aceitar_convite(user, convite)
            messages.success(request, f"Bem-vindo(a) à {convite.familia.nome}!")
        else:
            sv.criar_familia_para(user, form.cleaned_data.get("nome_familia"))
            messages.success(request, "Conta criada! Comece registrando uma despesa ou receita.")
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return redirect("painel")
    return render(request, "registration/cadastro.html", {"form": form, "convite": convite})


def convite_link(request, codigo):
    convite = Convite.objects.filter(codigo=codigo).select_related("familia").first()
    if not convite:
        raise Http404
    if not request.user.is_authenticated:
        return redirect(f"{reverse('cadastro')}?convite={codigo}")
    membro = getattr(request.user, "membro", None)
    if request.method == "POST":
        try:
            sv.aceitar_convite(request.user, convite)
        except sv.ErroConvite as e:
            messages.error(request, str(e))
            return redirect("familia")
        messages.success(request, f"Agora você faz parte da {convite.familia.nome}.")
        return redirect("painel")
    sozinho = membro is None or not membro.familia.membros.exclude(pk=membro.pk).exists()
    return render(request, "financas/convite_aceitar.html", {"convite": convite, "membro": membro, "sozinho": sozinho})


@com_membro
def perfil(request):
    m = request.membro
    form = PerfilForm(request.POST or None, initial={
        "first_name": request.user.first_name, "apelido": m.apelido, "escopo_padrao": m.escopo_padrao})
    if request.method == "POST" and form.is_valid():
        request.user.first_name = form.cleaned_data["first_name"]
        request.user.save(update_fields=["first_name"])
        m.apelido, m.escopo_padrao = form.cleaned_data["apelido"], form.cleaned_data["escopo_padrao"]
        m.save(update_fields=["apelido", "escopo_padrao"])
        messages.success(request, "Perfil atualizado.")
        return redirect("perfil")
    return render(request, "financas/perfil.html", {"form": form})


@com_membro
def excluir_conta(request):
    m = request.membro
    sozinho = not m.familia.membros.exclude(pk=m.pk).exists()
    ultimo_admin = m.is_admin and not sozinho and not m.familia.membros.filter(papel=Membro.ADMIN).exclude(pk=m.pk).exists()
    form = ExcluirContaForm(request.POST or None, usuario=request.user)
    if request.method == "POST" and not ultimo_admin and form.is_valid():
        sv.excluir_conta(m)
        logout(request)
        messages.success(request, "Sua conta e seus dados pessoais foram excluídos.")
        return redirect("login")
    return render(request, "financas/excluir_conta.html", {"form": form, "sozinho": sozinho, "ultimo_admin": ultimo_admin})


@com_membro
def exportar_meus_dados(request):
    """Cópia em JSON de tudo que o usuário pode ver (portabilidade/backup pessoal)."""
    m = request.membro
    lancs = Lancamento.objects.visiveis_para(m).select_related("categoria", "responsavel__usuario", "conta_financeira")
    dados = {
        "exportado_em": timezone.now().isoformat(),
        "usuario": {"nome": m.nome, "email": request.user.email, "familia": m.familia.nome},
        "lancamentos": [{
            "tipo": l.tipo, "valor": str(l.valor), "data_compra": l.data.isoformat(), "descricao": l.descricao,
            "categoria": l.categoria.nome if l.categoria else None, "escopo": l.escopo,
            "responsavel": l.responsavel.nome, "forma_pagamento": l.forma_pagamento,
            "conta": l.conta_financeira.nome if l.conta_financeira else None, "pago": l.pago,
            "vencimento": l.vencimento.isoformat() if l.vencimento else None,
            "data_pagamento": l.data_pagamento.isoformat() if l.data_pagamento else None, "observacao": l.observacao,
        } for l in lancs],
        "contas_fixas": [{"descricao": c.nome, "valor": str(c.valor), "dia": c.dia_vencimento,
                          "frequencia": c.get_frequencia_display(), "escopo": c.escopo} for c in sv.contas_visiveis(m)],
    }
    resp = HttpResponse(json.dumps(dados, ensure_ascii=False, indent=2), content_type="application/json; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="familia-em-conta-meus-dados.json"'
    return resp


# ---------------------------------------------------------------- painel

@com_membro
def painel(request):
    m = request.membro
    mes = sv.Mes.de_texto(request.GET.get("mes"))
    visao = _visao(request)
    resumo = sv.resumo_mes(m, mes, visao)
    serie = sv.evolucao(m, mes, 6, visao)
    mostrar_orc = visao == sv.PESSOAL or m.pode("pode_ver_orcamento")
    orcamentos = sv.orcamentos_com_uso(m, mes, visao, resumo) if mostrar_orc else []
    pct_orc, usado_orc, limite_orc = sv.percentual_orcamento(orcamentos)
    top = resumo.por_categoria[:8]
    grafico_cat = {"rotulos": [c["nome"] for c in top], "valores": [float(c["total"]) for c in top],
                   "cores": [c["cor"] for c in top]}
    if len(resumo.por_categoria) > 8:
        grafico_cat["rotulos"].append("Demais")
        grafico_cat["valores"].append(float(sv.soma(c["total"] for c in resumo.por_categoria[8:])))
        grafico_cat["cores"].append("#C9CED6")
    planejado = [o for o in orcamentos if o["orcamento"].categoria_id]
    return render(request, "financas/painel.html", {
        "mes": mes, "visao": visao, "resumo": resumo,
        "ultimos": resumo.lancamentos[:6],
        "a_pagar": resumo.compromissos[:6],
        "orcamentos": planejado[:6], "pct_orc": pct_orc, "usado_orc": usado_orc, "limite_orc": limite_orc,
        "mostrar_orc": mostrar_orc,
        "grafico_cat": grafico_cat,
        "grafico_evo": {"rotulos": [s["rotulo"] for s in serie], "receitas": [float(s["receitas"]) for s in serie],
                        "despesas": [float(s["despesas"]) for s in serie]},
        "grafico_orc": {"rotulos": [o["nome"] for o in planejado], "planejado": [float(o["limite"]) for o in planejado],
                        "realizado": [float(o["usado"]) for o in planejado]},
        "top_categorias": resumo.por_categoria[:5],
        "tem_demo": m.familia.tem_demo,
    })


# ---------------------------------------------------------------- lançamentos

@com_membro
def lancamentos(request):
    m = request.membro
    mes = sv.Mes.de_texto(request.GET.get("mes"))
    filtro = FiltroLancamentosForm(request.GET or None, membro=m)
    qs = (Lancamento.objects.visiveis_para(m).do_mes(mes.ano, mes.mes)
          .select_related("categoria", "autor__usuario", "responsavel__usuario", "conta_financeira")
          .prefetch_related("participantes"))
    if filtro.is_valid():
        f = filtro.cleaned_data
        if f["q"]:
            qs = qs.filter(Q(descricao__icontains=f["q"]) | Q(observacao__icontains=f["q"]) | Q(categoria__nome__icontains=f["q"]))
        for campo in ("tipo", "escopo", "categoria", "responsavel"):
            if f[campo]:
                qs = qs.filter(**{campo: f[campo]})
        if f["situacao"]:
            qs = qs.filter(pago=f["situacao"] == "pago")
    itens = list(qs)
    grupos = []
    for l in itens:
        l.editavel = l.pode_editar(m)
        if not grupos or grupos[-1]["data"] != l.data:
            grupos.append({"data": l.data, "itens": [], "total": sv.ZERO})
        grupos[-1]["itens"].append(l)
        grupos[-1]["total"] += l.valor if l.tipo == "receita" else -l.valor
    return render(request, "financas/lancamentos.html", {
        "mes": mes, "grupos": grupos, "filtro": filtro, "quantidade": len(itens),
        "total_receitas": sv.soma(l.valor for l in itens if l.tipo == "receita"),
        "total_despesas": sv.soma(l.valor for l in itens if l.tipo == "despesa"),
        "filtros_ativos": any(v for k, v in request.GET.items() if k != "mes"),
    })


def _ctx_form_lancamento(form, membro):
    cats = Categoria.objects.filter(familia=membro.familia, ativa=True)
    return {
        "form": form,
        "categorias_despesa": [c for c in cats if c.tipo == "despesa"],
        "categorias_receita": [c for c in cats if c.tipo == "receita"],
        "escopo_ajuda": ESCOPO_AJUDA,
        "contas_json": {str(c.pk): {"cartao": c.eh_cartao} for c in form.contas_disponiveis},
    }


@com_membro
def lancamento_novo(request):
    m = request.membro
    inicial = {"tipo": request.GET["tipo"]} if request.GET.get("tipo") in ("despesa", "receita") else {}
    form = LancamentoForm(request.POST or None, membro=m, initial=inicial)
    if request.method == "POST" and form.is_valid():
        l = form.save(commit=False)
        l.familia, l.autor = m.familia, m
        l.responsavel = form.cleaned_data["responsavel"]
        l.save()
        form.save_m2m()
        rotulo = "Receita" if l.tipo == "receita" else "Despesa"
        sv.registrar(m, "criou", l, f"{rotulo} {l.titulo} ({sv.formatar_brl(l.valor)})")
        extra = "" if l.pago else f" — pendente, vence em {l.vencimento:%d/%m/%Y}"
        messages.success(request, f"{rotulo} de {sv.formatar_brl(l.valor)} registrada{extra}.")
        if "salvar_outro" in request.POST:
            return redirect(f"{reverse('lancamento_novo')}?tipo={l.tipo}")
        return _voltar(request)
    ctx = _ctx_form_lancamento(form, m)
    ctx["titulo"] = "Novo lançamento"
    return render(request, "financas/lancamento_form.html", ctx)


@com_membro
def lancamento_editar(request, pk):
    m = request.membro
    l = get_object_or_404(Lancamento, pk=pk, familia=m.familia)
    if l not in Lancamento.objects.visiveis_para(m):
        raise Http404
    if not l.pode_editar(m):
        return HttpResponseForbidden("Você não pode editar este lançamento.")
    antes = sv.foto(l)
    form = LancamentoForm(request.POST or None, instance=l, membro=m)
    if request.method == "POST" and form.is_valid():
        l = form.save(commit=False)
        l.responsavel = form.cleaned_data["responsavel"]
        l.save()
        form.save_m2m()
        sv.registrar(m, "alterou", l, f"Alterou {l.titulo}", antes)
        messages.success(request, "Lançamento atualizado.")
        return _voltar(request, "lancamentos")
    ctx = _ctx_form_lancamento(form, m)
    ctx.update({"titulo": "Editar lançamento", "lancamento": l,
                "historico": Historico.objects.filter(objeto="lancamento", objeto_id=l.pk).select_related("membro__usuario")[:20]})
    return render(request, "financas/lancamento_form.html", ctx)


@require_POST
@com_membro
def lancamento_excluir(request, pk):
    m = request.membro
    l = get_object_or_404(Lancamento, pk=pk, familia=m.familia)
    if not l.pode_editar(m):
        return HttpResponseForbidden()
    sv.registrar(m, "excluiu", l, f"Excluiu {l.titulo} ({sv.formatar_brl(l.valor)}, {l.data:%d/%m/%Y})")
    l.delete()
    messages.success(request, "Lançamento excluído." + (" A conta fixa voltou a ficar pendente." if l.ocorrencia_id else ""))
    return _voltar(request, "lancamentos")


@com_membro
def lancamento_quitar(request, pk):
    m = request.membro
    l = get_object_or_404(Lancamento, pk=pk, familia=m.familia)
    if l not in Lancamento.objects.visiveis_para(m):
        raise Http404
    form = QuitarForm(request.POST or None, initial={"data": timezone.localdate()})
    if request.method == "POST" and form.is_valid():
        try:
            sv.quitar_lancamento(m, l, form.cleaned_data["data"])
            messages.success(request, f"{l.titulo} marcado como pago.")
        except sv.ErroFinanceiro as e:
            messages.info(request, str(e))
        return _voltar(request, "lancamentos")
    return render(request, "financas/quitar.html", {"form": form, "lancamento": l})


# ---------------------------------------------------------------- contas fixas

@com_membro
def contas(request):
    m = request.membro
    mes = sv.Mes.de_texto(request.GET.get("mes"))
    itens = [c for c in sv.compromissos(m, mes, incluir_pagos=True, so_visiveis_ao_membro=True) if c.ocorrencia]
    for i in itens:
        i.editavel = i.ocorrencia.conta.pode_editar(m)
    ids = {i.ocorrencia.conta_id for i in itens}
    outras = [c for c in sv.contas_visiveis(m) if c.pk not in ids]
    pendentes = [i for i in itens if not i.pago]
    return render(request, "financas/contas.html", {
        "mes": mes, "itens": itens, "outras": outras,
        "pendente": sv.soma(i.valor for i in pendentes if i.situacao != "vencida"),
        "vencido": sv.soma(i.valor for i in pendentes if i.situacao == "vencida"),
        "pago": sv.soma(i.pago_valor for i in itens if i.pago),
        "qtd_pagas": sum(1 for i in itens if i.pago),
        "qtd_vencidas": sum(1 for i in pendentes if i.situacao == "vencida"),
    })


@com_membro
def conta_form(request, pk=None):
    m = request.membro
    conta = None
    if pk:
        conta = get_object_or_404(ContaFixa, pk=pk, familia=m.familia)
        if not conta.pode_editar(m):
            return HttpResponseForbidden()
    antes = sv.foto(conta) if conta else None
    form = ContaFixaForm(request.POST or None, instance=conta, membro=m)
    if request.method == "POST" and form.is_valid():
        c = form.save(commit=False)
        if not conta:
            c.familia, c.criado_por = m.familia, m
        c.responsavel = form.cleaned_data.get("responsavel")
        c.save()
        if conta:
            sv.atualizar_ocorrencias_futuras(c)
            sv.registrar(m, "alterou", c, f"Alterou a conta fixa {c.nome}", antes)
        else:
            sv.garantir_ocorrencias(m.familia)
            sv.registrar(m, "criou", c, f"Cadastrou a conta fixa {c.nome} ({sv.formatar_brl(c.valor)}, {c.get_frequencia_display().lower()})")
        messages.success(request, "Conta salva. Os próximos vencimentos já foram gerados.")
        return redirect("contas")
    return render(request, "financas/conta_form.html", {"form": form, "conta": conta})


@require_POST
@com_membro
def conta_excluir(request, pk):
    m = request.membro
    conta = get_object_or_404(ContaFixa, pk=pk, familia=m.familia)
    if not conta.pode_editar(m):
        return HttpResponseForbidden()
    sv.registrar(m, "excluiu", conta, f"Excluiu a conta fixa {conta.nome}")
    conta.delete()  # pagamentos já feitos continuam como lançamentos
    messages.success(request, "Conta removida. Os pagamentos já feitos continuam nos lançamentos.")
    return redirect("contas")


@com_membro
def ocorrencia_pagar(request, pk):
    m = request.membro
    oc = get_object_or_404(OcorrenciaConta.objects.select_related("conta"), pk=pk, conta__familia=m.familia)
    if not oc.conta.visivel_para(m):
        raise Http404
    if oc.pago:
        messages.info(request, "Esta conta já está paga.")
        return _voltar(request, "contas")
    hoje = timezone.localdate()
    form = PagarContaForm(request.POST or None, membro=m, initial={
        "valor": oc.valor_previsto, "data": hoje,
        "responsavel": oc.conta.responsavel_id or m.pk})
    if request.method == "POST" and form.is_valid():
        f = form.cleaned_data
        try:
            l = sv.pagar_ocorrencia(m, oc, f["valor"], f["data"], f["forma_pagamento"], f["conta_financeira"], f["responsavel"])
            messages.success(request, f"{oc.conta.nome} marcada como paga ({sv.formatar_brl(l.valor)}).")
        except sv.ErroFinanceiro as e:
            messages.info(request, str(e))
        return _voltar(request, "contas")
    return render(request, "financas/conta_pagar.html", {"form": form, "oc": oc})


@require_POST
@com_membro
def ocorrencia_desfazer(request, pk):
    m = request.membro
    oc = get_object_or_404(OcorrenciaConta, pk=pk, conta__familia=m.familia)
    pag = oc.lancamento_pagamento
    if pag and pag.pode_editar(m):
        sv.registrar(m, "desfez", pag, f"Desfez o pagamento de {oc.conta.nome} ({sv.formatar_brl(pag.valor)})")
        pag.delete()
        messages.success(request, "Pagamento desfeito. A conta voltou a ficar pendente.")
    else:
        messages.error(request, "Só quem registrou o pagamento (ou o administrador) pode desfazê-lo.")
    return _voltar(request, "contas")


# ---------------------------------------------------------------- contas bancárias e cartões

@com_membro
def carteiras(request):
    m = request.membro
    todas = ContaFinanceira.objects.filter(familia=m.familia).select_related("dono__usuario")
    visiveis = [c for c in todas if c.visivel_para(m)]
    bancos = [c for c in visiveis if not c.eh_cartao]
    return render(request, "financas/carteiras.html", {
        "bancos": bancos, "cartoes": [c for c in visiveis if c.eh_cartao],
        "total_meus": sv.soma(c.saldo_informado for c in bancos if c.dono_id == m.pk and c.saldo_informado is not None and c.ativa),
        "total_familia": sv.soma(c.saldo_informado for c in bancos if c.escopo == "familiar" and c.saldo_informado is not None and c.ativa),
    })


@com_membro
def carteira_form(request, pk=None):
    m = request.membro
    obj = get_object_or_404(ContaFinanceira, pk=pk, familia=m.familia, dono=m) if pk else None
    antes = sv.foto(obj) if obj else None
    form = ContaFinanceiraForm(request.POST or None, instance=obj, membro=m)
    if request.method == "POST" and form.is_valid():
        c = form.save(commit=False)
        if not obj:
            c.familia, c.dono = m.familia, m
        c.save()
        sv.registrar(m, "alterou" if obj else "criou", c, f"{'Alterou' if obj else 'Cadastrou'} {c.nome}", antes)
        messages.success(request, "Salvo.")
        return redirect("carteiras")
    return render(request, "financas/carteira_form.html", {"form": form, "obj": obj})


@require_POST
@com_membro
def carteira_saldo(request, pk):
    m = request.membro
    c = get_object_or_404(ContaFinanceira, pk=pk, familia=m.familia, dono=m)
    form = SaldoForm(request.POST)
    if form.is_valid() and not c.eh_cartao:
        antes = sv.foto(c)
        c.saldo_informado, c.saldo_em = form.cleaned_data["saldo"], timezone.localdate()
        c.save()
        sv.registrar(m, "alterou", c, f"Atualizou o saldo de {c.nome}", antes)
        messages.success(request, f"Saldo de {c.nome} atualizado.")
    else:
        messages.error(request, "Informe um valor válido.")
    return _voltar(request, "carteiras")


@require_POST
@com_membro
def carteira_excluir(request, pk):
    m = request.membro
    c = get_object_or_404(ContaFinanceira, pk=pk, familia=m.familia, dono=m)
    c.delete()
    messages.success(request, "Removida. Os lançamentos continuam, sem a conta associada.")
    return redirect("carteiras")


# ---------------------------------------------------------------- orçamento

@com_membro
def orcamento(request):
    m = request.membro
    mes = sv.Mes.de_texto(request.GET.get("mes"))
    pode_familia = m.pode("pode_ver_orcamento")
    familiar = sv.orcamentos_com_uso(m, mes, sv.FAMILIA) if pode_familia else []
    pessoal = sv.orcamentos_com_uso(m, mes, sv.PESSOAL)
    return render(request, "financas/orcamento.html", {
        "mes": mes, "familiar": familiar, "pessoal": pessoal, "pode_familia": pode_familia,
        "form": OrcamentoForm(familia=m.familia),
        "tot_familiar": _totais_orc(familiar), "tot_pessoal": _totais_orc(pessoal),
    })


def _totais_orc(itens):
    pct, usado, limite = sv.percentual_orcamento(itens)
    return {"pct": pct, "usado": usado, "limite": limite, "restante": limite - usado}


@require_POST
@com_membro
def orcamento_salvar(request):
    m = request.membro
    alvo = request.POST.get("alvo", "pessoal")
    if alvo == "familia" and not m.is_admin:
        messages.error(request, "Apenas o administrador define o orçamento familiar.")
        return redirect("orcamento")
    form = OrcamentoForm(request.POST, familia=m.familia)
    if form.is_valid():
        o, criado = Orcamento.objects.update_or_create(
            familia=m.familia, dono=None if alvo == "familia" else m, categoria=form.cleaned_data["categoria"],
            defaults={"limite": form.cleaned_data["limite"], "demo": False})
        o.escopo = "familiar" if alvo == "familia" else "pessoal"
        sv.registrar(m, "criou" if criado else "alterou", o, f"Limite {o.categoria.nome if o.categoria else 'geral'}: {sv.formatar_brl(o.limite)}")
        messages.success(request, "Orçamento salvo.")
    else:
        for erros in form.errors.values():
            messages.error(request, erros[0])
    return redirect("orcamento")


@require_POST
@com_membro
def orcamento_excluir(request, pk):
    m = request.membro
    o = get_object_or_404(Orcamento, pk=pk, familia=m.familia)
    if (o.dono_id is None and not m.is_admin) or (o.dono_id and o.dono_id != m.pk):
        return HttpResponseForbidden()
    o.delete()
    messages.success(request, "Limite removido.")
    return redirect("orcamento")


# ---------------------------------------------------------------- relatórios

def _dados_relatorio(request):
    m = request.membro
    visao = _visao(request)
    hoje = timezone.localdate()
    dados = request.GET.copy()
    dados.setdefault("ano", str(hoje.year))
    form = FiltroRelatorioForm(dados, membro=m)
    f = form.cleaned_data if form.is_valid() else {"ano": hoje.year, "mes": 0}
    ano, mes = f.get("ano") or hoje.year, f.get("mes") or 0
    base = sv.lancamentos_da_visao(m, visao).filter(data__year=ano)
    if mes:
        base = base.filter(data__month=mes)
    if f.get("categoria"):
        base = base.filter(categoria=f["categoria"])
    if f.get("tipo"):
        base = base.filter(tipo=f["tipo"])
    if f.get("escopo"):
        base = base.filter(escopo=f["escopo"])
    integrante = f.get("integrante")
    lancs = list(base.select_related("categoria", "responsavel__usuario", "conta_financeira").prefetch_related("participantes").order_by("data"))

    def valor(l):
        v = sv.valor_na_visao(l, m, visao)
        if integrante:
            if l.escopo == "compartilhado":
                parts = list(l.participantes.all())
                ids = [p.pk for p in parts]
                return sv.dividir(l.valor, len(ids), ids.index(integrante.pk)) if integrante.pk in ids else sv.ZERO
            return v if l.responsavel_id == integrante.pk else sv.ZERO
        return v

    linhas = [(l, valor(l)) for l in lancs]
    linhas = [(l, v) for l, v in linhas if v]
    meses = [mes] if mes else list(range(1, 13))
    mensal = {i: {"receitas": sv.ZERO, "despesas": sv.ZERO} for i in meses}
    cats, integrantes = {}, {}
    for l, v in linhas:
        chave = "receitas" if l.tipo == "receita" else "despesas"
        mensal[l.data.month][chave] += v
        if l.tipo == "despesa":
            nome = (l.categoria.icone + " " + l.categoria.nome) if l.categoria else "❔ Sem categoria"
            cats[nome] = cats.get(nome, sv.ZERO) + v
            if l.escopo == "compartilhado":
                parts = list(l.participantes.all())
                for i, p in enumerate(parts):
                    if (not integrante or p.pk == integrante.pk) and (visao == sv.FAMILIA or p.pk == m.pk):
                        integrantes[p.nome] = integrantes.get(p.nome, sv.ZERO) + sv.dividir(l.valor, len(parts), i)
            else:
                integrantes[l.responsavel.nome] = integrantes.get(l.responsavel.nome, sv.ZERO) + v
    serie = [{"rotulo": sv.MESES_CURTOS[i], "mes": sv.Mes(ano, i), **mensal[i],
              "saldo": mensal[i]["receitas"] - mensal[i]["despesas"]} for i in meses]
    # Orçamento planejado x realizado (por mês do período)
    orc = []
    if not f.get("tipo") == "receita":
        filtro_dono = {"dono__isnull": True} if visao == sv.FAMILIA else {"dono": m}
        if visao == sv.PESSOAL or m.pode("pode_ver_orcamento"):
            for o in Orcamento.objects.filter(familia=m.familia, **filtro_dono).select_related("categoria"):
                if f.get("categoria") and o.categoria_id not in (None, f["categoria"].pk):
                    continue
                realizado = sv.soma(v for l, v in linhas if l.tipo == "despesa" and (o.categoria_id is None or l.categoria_id == o.categoria_id))
                planejado = o.limite * len(meses)
                orc.append({"nome": o.categoria.nome if o.categoria else "Teto geral", "planejado": planejado,
                            "realizado": realizado, "diferenca": planejado - realizado,
                            "pct": int(realizado / planejado * 100)})
    total_r = sv.soma(s["receitas"] for s in serie)
    total_d = sv.soma(s["despesas"] for s in serie)
    return {
        "form": form, "visao": visao, "ano": ano, "mes_num": mes, "linhas": linhas, "serie": serie,
        "por_categoria": sorted(cats.items(), key=lambda x: -x[1]),
        "por_integrante": sorted(integrantes.items(), key=lambda x: -x[1]),
        "orc": orc, "total_receitas": total_r, "total_despesas": total_d, "saldo": total_r - total_d,
        "periodo": f"{sv.MESES[mes]} de {ano}" if mes else f"Ano de {ano}",
    }


@com_membro
def relatorios(request):
    ctx = _dados_relatorio(request)
    ctx["mes"] = sv.Mes(ctx["ano"], ctx["mes_num"] or timezone.localdate().month)
    ctx["query"] = request.GET.urlencode()
    total_d = ctx["total_despesas"]
    ctx["por_categoria_pct"] = [(n, v, int(v / total_d * 100) if total_d else 0) for n, v in ctx["por_categoria"]]
    ctx["por_integrante_pct"] = [(n, v, int(v / total_d * 100) if total_d else 0) for n, v in ctx["por_integrante"]]
    ctx["grafico"] = {
        "rotulos": [s["rotulo"] for s in ctx["serie"]], "receitas": [float(s["receitas"]) for s in ctx["serie"]],
        "despesas": [float(s["despesas"]) for s in ctx["serie"]], "saldo": [float(s["saldo"]) for s in ctx["serie"]],
    }
    ctx["grafico_orc"] = {"rotulos": [o["nome"] for o in ctx["orc"]], "planejado": [float(o["planejado"]) for o in ctx["orc"]],
                          "realizado": [float(o["realizado"]) for o in ctx["orc"]]}
    return render(request, "financas/relatorios.html", ctx)


COLUNAS_EXPORT = ["Data da compra", "Tipo", "Descrição", "Categoria", "Valor", "Valor na visão", "Escopo",
                  "Responsável", "Forma de pagamento", "Conta/cartão", "Situação", "Vencimento", "Data do pagamento", "Observação"]


def _linha_export(l, v):
    return [l.data, l.get_tipo_display(), l.descricao, l.categoria.nome if l.categoria else "", l.valor, v,
            l.get_escopo_display(), l.responsavel.nome, l.get_forma_pagamento_display() if l.forma_pagamento else "",
            l.conta_financeira.nome if l.conta_financeira else "", "Pago" if l.pago else "Pendente",
            l.vencimento, l.data_pagamento, l.observacao]


@com_membro
def exportar(request, formato):
    ctx = _dados_relatorio(request)
    nome = f"familia-em-conta-{ctx['ano']}" + (f"-{ctx['mes_num']:02d}" if ctx["mes_num"] else "")
    if formato == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font
        wb = Workbook()
        ws = wb.active
        ws.title = "Lançamentos"
        ws.append(COLUNAS_EXPORT)
        for c in ws[1]:
            c.font = Font(bold=True)
        for l, v in ctx["linhas"]:
            ws.append(_linha_export(l, v))
        for row in ws.iter_rows(min_row=2):
            for i in (0, 11, 12):
                row[i].number_format = "DD/MM/YYYY"
            for i in (4, 5):
                row[i].number_format = '"R$" #,##0.00'
        for col, larg in zip("ABCDEFGHIJKLMN", [12, 9, 30, 18, 12, 14, 13, 14, 16, 16, 10, 12, 14, 30]):
            ws.column_dimensions[col].width = larg
        ws2 = wb.create_sheet("Resumo mensal")
        ws2.append(["Mês", "Receitas", "Despesas", "Saldo"])
        for s in ctx["serie"]:
            ws2.append([s["mes"].nome, s["receitas"], s["despesas"], s["saldo"]])
        buf = io.BytesIO()
        wb.save(buf)
        resp = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp["Content-Disposition"] = f'attachment; filename="{nome}.xlsx"'
        return resp
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{nome}.csv"'
    resp.write("﻿")  # BOM: o Excel abre os acentos corretamente
    w = csv.writer(resp, delimiter=";")
    w.writerow(COLUNAS_EXPORT)
    for l, v in ctx["linhas"]:
        linha = _linha_export(l, v)
        w.writerow([x.strftime("%d/%m/%Y") if hasattr(x, "strftime") else (str(x).replace(".", ",") if i in (4, 5) else (x or ""))
                    for i, x in enumerate(linha)])
    return resp


# ---------------------------------------------------------------- família

@com_membro
def familia(request):
    m = request.membro
    fam = m.familia
    return render(request, "financas/familia.html", {
        "membros": fam.membros.select_related("usuario"),
        "convites": fam.convites.filter(usado_por__isnull=True, revogado=False, expira_em__gt=timezone.now()) if m.is_admin else [],
        "convite_form": ConviteForm(), "familia_form": FamiliaForm(instance=fam), "codigo_form": CodigoConviteForm(),
        "sozinho": fam.membros.count() == 1, "tem_demo": fam.tem_demo,
        "familia_vazia": not fam.lancamentos.exists(),
        "historico": sv.historico_visivel(m, 15),
    })


@require_POST
@so_admin
def familia_renomear(request):
    form = FamiliaForm(request.POST, instance=request.membro.familia)
    if form.is_valid():
        form.save()
        messages.success(request, "Nome do grupo atualizado.")
    return redirect("familia")


@require_POST
@so_admin
def demo_carregar(request):
    from .demo import carregar_demo
    if request.membro.familia.lancamentos.exists():
        messages.error(request, "Os dados de exemplo só podem ser carregados em uma família ainda sem lançamentos.")
    else:
        carregar_demo(request.membro)
        messages.success(request, "Dados de exemplo carregados. Eles aparecem com o selo “exemplo” e podem ser removidos a qualquer momento.")
    return redirect("painel")


@require_POST
@so_admin
def demo_remover(request):
    n = sv.remover_demo(request.membro.familia)
    messages.success(request, f"Dados de exemplo removidos ({n} registros). Seus dados reais não foram alterados.")
    return redirect("painel")


@require_POST
@so_admin
def convite_criar(request):
    form = ConviteForm(request.POST)
    if form.is_valid():
        c = form.save(commit=False)
        c.familia, c.criado_por = request.membro.familia, request.membro
        c.save()
        messages.success(request, "Convite criado. Copie o link e envie para seu familiar.")
    return redirect("familia")


@require_POST
@so_admin
def convite_revogar(request, pk):
    c = get_object_or_404(Convite, pk=pk, familia=request.membro.familia)
    c.revogado = True
    c.save(update_fields=["revogado"])
    messages.success(request, "Convite cancelado.")
    return redirect("familia")


@require_POST
@com_membro
def convite_usar_codigo(request):
    form = CodigoConviteForm(request.POST)
    if form.is_valid():
        return redirect("convite_link", codigo=form.cleaned_data["codigo"])
    return redirect("familia")


@so_admin
def membro_editar(request, pk):
    alvo = get_object_or_404(Membro, pk=pk, familia=request.membro.familia)
    form = PermissoesForm(request.POST or None, instance=alvo)
    if request.method == "POST" and form.is_valid():
        if alvo.pk == request.membro.pk and form.cleaned_data["papel"] != Membro.ADMIN \
                and not alvo.familia.membros.filter(papel=Membro.ADMIN).exclude(pk=alvo.pk).exists():
            messages.error(request, "A família precisa de pelo menos um administrador.")
            return redirect("membro_editar", pk=pk)
        form.save()
        messages.success(request, f"Permissões de {alvo.nome} atualizadas.")
        return redirect("familia")
    return render(request, "financas/membro_form.html", {"form": form, "alvo": alvo})


@require_POST
@so_admin
def membro_remover(request, pk):
    alvo = get_object_or_404(Membro, pk=pk, familia=request.membro.familia)
    if alvo.pk == request.membro.pk:
        messages.error(request, "Para sair do grupo, use o botão “Sair do grupo”.")
        return redirect("familia")
    try:
        sv.sair_da_familia(alvo)
    except sv.ErroConvite as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"{alvo.nome} foi removido(a) do grupo e levou apenas os registros pessoais.")
    return redirect("familia")


@require_POST
@so_admin
def membro_redefinir_senha(request, pk):
    """Gera uma senha provisória para um familiar que esqueceu a dele."""
    import secrets
    alvo = get_object_or_404(Membro, pk=pk, familia=request.membro.familia)
    if alvo.pk == request.membro.pk:
        return redirect("password_change")
    senha = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(10))
    alvo.usuario.set_password(senha)
    alvo.usuario.save(update_fields=["password"])
    messages.warning(request, f"Senha provisória de {alvo.nome}: {senha} — envie para a pessoa e peça que a altere "
                              "em Perfil → Alterar senha. Ela não será mostrada novamente.")
    return redirect("membro_editar", pk=pk)


@require_POST
@com_membro
def familia_sair(request):
    try:
        sv.sair_da_familia(request.membro)
    except sv.ErroConvite as e:
        messages.error(request, str(e))
        return redirect("familia")
    messages.success(request, "Você saiu do grupo. Seus registros pessoais vieram com você.")
    return redirect("painel")


# ---------------------------------------------------------------- categorias

@so_admin
def categorias(request):
    fam = request.membro.familia
    return render(request, "financas/categorias.html", {
        "despesas": fam.categorias.filter(tipo="despesa"), "receitas": fam.categorias.filter(tipo="receita")})


@so_admin
def categoria_form(request, pk=None):
    fam = request.membro.familia
    cat = get_object_or_404(Categoria, pk=pk, familia=fam) if pk else None
    inicial = None if cat else {"tipo": request.GET.get("tipo", "despesa")}
    form = CategoriaForm(request.POST or None, instance=cat, familia=fam, initial=inicial)
    if request.method == "POST" and form.is_valid():
        c = form.save(commit=False)
        c.familia = fam
        c.save()
        messages.success(request, "Categoria salva.")
        return redirect("categorias")
    return render(request, "financas/categoria_form.html", {"form": form, "categoria": cat})


# ---------------------------------------------------------------- PWA

def manifest(request):
    from django.templatetags.static import static
    dados = {
        "name": "Família em Conta", "short_name": "Família em Conta",
        "description": "Controle financeiro pessoal e familiar", "lang": "pt-BR",
        "start_url": "/?origem=app", "scope": "/", "display": "standalone",
        "background_color": "#F6F4EF", "theme_color": "#2F6B5E",
        "icons": [
            {"src": static("icons/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("icons/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": static("icons/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [{"name": "Nova despesa", "url": "/lancamentos/novo/?tipo=despesa"},
                      {"name": "Nova receita", "url": "/lancamentos/novo/?tipo=receita"}],
    }
    return HttpResponse(json.dumps(dados, ensure_ascii=False), content_type="application/manifest+json")


def service_worker(request):
    resp = render(request, "sw.js", content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/"
    resp["Cache-Control"] = "no-cache"
    return resp


def offline(request):
    return render(request, "offline.html")
