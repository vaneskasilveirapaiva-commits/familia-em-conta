"""Regras de negócio e cálculos financeiros do Família em Conta.

Três saldos diferentes, nunca confundidos (seção 6):
  1. Saldo em contas (informado)  -> o que a pessoa digitou ao conferir o banco.
  2. Saldo calculado do mês        -> receitas RECEBIDAS - despesas PAGAS no mês (pela data do pagamento).
  3. Quanto ainda podemos gastar  -> saldo calculado - compromissos ainda não pagos até o fim do mês.

Orçamento e gastos por categoria usam a data da COMPRA (competência): compra no cartão
conta no orçamento do mês em que foi feita, mas só sai do saldo quando é paga.
"""
import calendar
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .models import (
    Categoria, ContaFinanceira, ContaFixa, Familia, Historico, Lancamento, Membro, OcorrenciaConta,
    Orcamento, dividir,
)

ZERO = Decimal("0.00")
MESES = ["", "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
         "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]
MESES_CURTOS = ["", "jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]


# ---------------------------------------------------------------- dinheiro

def parse_valor(texto):
    """Aceita '1.234,56', '1234,56', '1234.56', 'R$ 1.500' e devolve Decimal com 2 casas (ou None)."""
    if texto is None:
        return None
    s = str(texto).strip().replace("R$", "").replace(" ", "").replace(" ", "")
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    elif "." in s and len(s.split(".")[1]) == 3:
        s = s.replace(".", "")  # "1.500" no padrão brasileiro é mil e quinhentos
    try:
        return Decimal(s).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def formatar_brl(valor, sinal=False):
    valor = Decimal(valor or 0).quantize(Decimal("0.01"))
    inteiro, centavos = f"{abs(valor):.2f}".split(".")
    grupos = []
    while inteiro:
        grupos.insert(0, inteiro[-3:])
        inteiro = inteiro[:-3]
    txt = f"R$ {'.'.join(grupos)},{centavos}"
    if valor < 0:
        return f"−{txt}"
    if sinal and valor > 0:
        return f"+{txt}"
    return txt


def soma(valores):
    return sum(valores, ZERO)


# ---------------------------------------------------------------- meses

@dataclass(frozen=True)
class Mes:
    ano: int
    mes: int

    @classmethod
    def atual(cls):
        hoje = timezone.localdate()
        return cls(hoje.year, hoje.month)

    @classmethod
    def de_texto(cls, texto):
        try:
            a, m = (int(x) for x in str(texto).split("-"))
            if 1 <= m <= 12 and 2000 <= a <= 2100:
                return cls(a, m)
        except (ValueError, AttributeError):
            pass
        return cls.atual()

    @classmethod
    def de_data(cls, d):
        return cls(d.year, d.month)

    def __str__(self):
        return f"{self.ano:04d}-{self.mes:02d}"

    @property
    def nome(self):
        return f"{MESES[self.mes]} {self.ano}"

    @property
    def curto(self):
        return f"{MESES_CURTOS[self.mes]}/{str(self.ano)[2:]}"

    @property
    def primeiro_dia(self):
        return date(self.ano, self.mes, 1)

    @property
    def ultimo_dia(self):
        return date(self.ano, self.mes, calendar.monthrange(self.ano, self.mes)[1])

    def somar(self, n):
        total = self.ano * 12 + (self.mes - 1) + n
        return Mes(total // 12, total % 12 + 1)

    @property
    def anterior(self):
        return self.somar(-1)

    @property
    def proximo(self):
        return self.somar(1)

    @property
    def eh_atual(self):
        return self == Mes.atual()

    @property
    def eh_passado(self):
        return self.ultimo_dia < timezone.localdate()

    def dias_restantes(self):
        hoje = timezone.localdate()
        if self.ultimo_dia < hoje:
            return 0
        if self.primeiro_dia > hoje:
            return self.ultimo_dia.day
        return (self.ultimo_dia - hoje).days + 1

    def __lt__(self, outro):
        return (self.ano, self.mes) < (outro.ano, outro.mes)

    def __le__(self, outro):
        return (self.ano, self.mes) <= (outro.ano, outro.mes)


# ---------------------------------------------------------------- histórico

CAMPOS_HISTORICO = {
    "valor": "valor", "data": "data da compra", "descricao": "descrição", "categoria": "categoria",
    "escopo": "tipo", "tipo": "receita/despesa", "pago": "situação", "vencimento": "vencimento",
    "data_pagamento": "data do pagamento", "forma_pagamento": "forma de pagamento",
    "conta_financeira": "conta/cartão", "responsavel": "responsável", "nome": "descrição",
    "dia_vencimento": "dia do vencimento", "frequencia": "frequência", "limite": "limite",
    "saldo_informado": "saldo informado",
}


def _fmt_campo(obj, campo):
    v = getattr(obj, campo, None)
    if v is None or v == "":
        return "—"
    if isinstance(v, Decimal):
        return formatar_brl(v)
    if isinstance(v, date):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, bool):
        return "pago" if v else "pendente"
    exibir = getattr(obj, f"get_{campo}_display", None)
    if exibir:
        return exibir()
    return str(v)


def foto(obj):
    return {c: _fmt_campo(obj, c) for c in CAMPOS_HISTORICO if hasattr(obj, c)}


def registrar(membro, acao, obj, resumo, antes=None):
    """Grava no histórico. Com `antes` (foto do objeto), registra só os campos que mudaram."""
    detalhes = ""
    if antes is not None:
        depois = foto(obj)
        mudancas = [f"{CAMPOS_HISTORICO[c]}: {antes[c]} → {depois[c]}" for c in antes if antes[c] != depois.get(c)]
        if not mudancas:
            return
        detalhes = "\n".join(mudancas)
    Historico.objects.create(
        familia=membro.familia, membro=membro, acao=acao, objeto=obj._meta.model_name,
        objeto_id=obj.pk, escopo=getattr(obj, "escopo", "familiar"), resumo=resumo[:200], detalhes=detalhes,
    )


def historico_visivel(membro, limite=50):
    q = Q(membro=membro)
    if membro.pode("pode_ver_familia"):
        q |= ~Q(escopo="pessoal")
    return Historico.objects.filter(familia=membro.familia).filter(q).select_related("membro__usuario")[:limite]


# ---------------------------------------------------------------- visão (pessoal x família)

PESSOAL, FAMILIA = "pessoal", "familia"


def lancamentos_da_visao(membro, visao):
    """Lançamentos que compõem a visão (a permissão para ver a família é checada nas views).

    - família: familiares + compartilhados (valor total, uma única vez).
    - pessoal: o que é de minha responsabilidade (pessoal ou familiar) + minha parte dos compartilhados.
    """
    base = Lancamento.objects.filter(familia=membro.familia)
    if visao == FAMILIA:
        return base.filter(escopo__in=["familiar", "compartilhado"])
    return base.filter(
        Q(responsavel=membro, escopo__in=["pessoal", "familiar"])
        | Q(escopo="compartilhado", participantes=membro)
    ).distinct()


def valor_na_visao(lanc, membro, visao):
    if visao == PESSOAL and lanc.escopo == "compartilhado":
        return lanc.parte_de(membro)
    return lanc.valor


def contas_da_visao(membro, visao):
    base = ContaFixa.objects.filter(familia=membro.familia).select_related("categoria", "responsavel__usuario")
    if visao == FAMILIA:
        return base.filter(escopo="familiar")
    return base.filter(Q(responsavel=membro) | Q(responsavel__isnull=True, criado_por=membro))


def contas_visiveis(membro):
    base = ContaFixa.objects.filter(familia=membro.familia).select_related("categoria", "responsavel__usuario")
    q = Q(criado_por=membro) | Q(responsavel=membro)
    if membro.pode("pode_ver_contas"):
        q |= Q(escopo="familiar")
    return base.filter(q)


def contas_financeiras_da_visao(membro, visao):
    base = ContaFinanceira.objects.filter(familia=membro.familia, ativa=True)
    if visao == FAMILIA:
        return base.filter(escopo="familiar")
    return base.filter(dono=membro)


# ---------------------------------------------------------------- ocorrências de contas fixas

def garantir_ocorrencias(familia, ate=None):
    """Gera as ocorrências das contas fixas (3 meses atrás até `ate` ou +2 meses). Idempotente."""
    atual = Mes.atual()
    fim = max(ate or atual, atual.somar(2), key=lambda m: (m.ano, m.mes))
    fim = min(fim, atual.somar(24), key=lambda m: (m.ano, m.mes))
    inicio = atual.somar(-3)
    for conta in ContaFixa.objects.filter(familia=familia, ativa=True):
        m = max(inicio, Mes.de_data(conta.inicio), key=lambda x: (x.ano, x.mes))
        existentes = set(conta.ocorrencias.values_list("competencia", flat=True))
        while m <= fim:
            if conta.ocorre_em(m.ano, m.mes) and m.primeiro_dia not in existentes:
                try:
                    with transaction.atomic():
                        OcorrenciaConta.objects.create(
                            conta=conta, competencia=m.primeiro_dia,
                            vencimento=conta.vencimento_em(m.ano, m.mes), valor_previsto=conta.valor,
                        )
                except IntegrityError:
                    pass  # outra requisição criou ao mesmo tempo: a restrição única evita duplicar
            m = m.proximo


def atualizar_ocorrencias_futuras(conta):
    """Após editar uma conta: ajusta as ocorrências não pagas a partir deste mês e remove as que não valem mais."""
    desde = Mes.atual().primeiro_dia
    for oc in conta.ocorrencias.filter(competencia__gte=desde, pagamento__isnull=True):
        m = Mes.de_data(oc.competencia)
        if not conta.ocorre_em(m.ano, m.mes):
            oc.delete()
        else:
            oc.vencimento = conta.vencimento_em(m.ano, m.mes)
            oc.valor_previsto = conta.valor
            oc.save()
    garantir_ocorrencias(conta.familia)


@dataclass
class Compromisso:
    """Algo a pagar: ocorrência de conta fixa ou lançamento pendente (cartão, boleto...)."""
    nome: str
    valor: Decimal
    vencimento: date
    icone: str
    cor: str
    escopo: str
    responsavel: Membro | None
    ocorrencia: OcorrenciaConta | None = None
    lancamento: Lancamento | None = None
    pago_em: date | None = None
    pago_valor: Decimal | None = None
    pago_por: Membro | None = None

    @property
    def pago(self):
        return self.pago_em is not None

    @property
    def dias(self):
        return (self.vencimento - timezone.localdate()).days

    @property
    def situacao(self):
        if self.pago:
            return "paga"
        if self.dias < 0:
            return "vencida"
        if self.dias == 0:
            return "hoje"
        return "proxima" if self.dias <= 5 else "pendente"

    @property
    def situacao_curta(self):
        return {"paga": "Paga", "vencida": "Vencida", "hoje": "Pendente", "proxima": "Pendente", "pendente": "Pendente"}[self.situacao]

    @property
    def situacao_texto(self):
        d = self.dias
        return {
            "paga": f"Paga em {self.pago_em:%d/%m}" if self.pago_em else "Paga",
            "vencida": f"Venceu há {-d} dia{'s' if -d != 1 else ''}",
            "hoje": "Vence hoje",
            "proxima": f"Vence em {d} dia{'s' if d != 1 else ''}",
            "pendente": f"Vence em {self.vencimento:%d/%m}",
        }[self.situacao]


def compromissos(membro, mes, visao=PESSOAL, incluir_pagos=False, so_visiveis_ao_membro=False):
    """Compromissos do mês. No mês atual, inclui também os vencidos de meses anteriores ainda não pagos."""
    garantir_ocorrencias(membro.familia, mes)
    fim = mes.ultimo_dia
    inicio = None if mes.eh_atual else mes.primeiro_dia
    itens = []

    contas = contas_visiveis(membro) if so_visiveis_ao_membro else contas_da_visao(membro, visao)
    ocs = OcorrenciaConta.objects.filter(conta__in=contas, vencimento__lte=fim).select_related(
        "conta__categoria", "conta__responsavel__usuario", "pagamento__responsavel__usuario")
    for oc in ocs:
        pag = oc.lancamento_pagamento
        no_mes = oc.vencimento >= mes.primeiro_dia
        if pag and not (incluir_pagos and no_mes):
            continue
        if not pag and inicio and oc.vencimento < inicio:
            continue
        c = oc.conta
        itens.append(Compromisso(
            nome=c.nome, valor=oc.valor_previsto, vencimento=oc.vencimento,
            icone=c.categoria.icone if c.categoria else "📌", cor=c.categoria.cor if c.categoria else "#8D99AE",
            escopo=c.escopo, responsavel=c.responsavel, ocorrencia=oc,
            pago_em=pag.data_pagamento if pag else None, pago_valor=pag.valor if pag else None,
            pago_por=pag.responsavel if pag else None,
        ))

    pend = lancamentos_da_visao(membro, visao) if not so_visiveis_ao_membro else Lancamento.objects.visiveis_para(membro)
    pend = pend.filter(tipo="despesa", pago=False, vencimento__lte=fim)
    if inicio:
        pend = pend.filter(vencimento__gte=inicio)
    for l in pend.select_related("categoria", "responsavel__usuario", "conta_financeira").prefetch_related("participantes"):
        valor = valor_na_visao(l, membro, visao) if not so_visiveis_ao_membro else l.valor
        sufixo = f" · {l.conta_financeira.nome}" if l.conta_financeira else ""
        itens.append(Compromisso(
            nome=l.titulo + sufixo, valor=valor, vencimento=l.vencimento,
            icone=l.categoria.icone if l.categoria else "🧾", cor=l.categoria.cor if l.categoria else "#8D99AE",
            escopo=l.escopo, responsavel=l.responsavel, lancamento=l,
        ))
    itens.sort(key=lambda i: (i.pago, i.vencimento, i.nome))
    return itens


# ---------------------------------------------------------------- resumo do mês

@dataclass
class ResumoMes:
    mes: Mes
    visao: str
    # Caixa (data do pagamento)
    receitas_recebidas: Decimal = ZERO
    despesas_pagas: Decimal = ZERO
    # Competência (data da compra)
    despesas_mes: Decimal = ZERO
    receitas_mes: Decimal = ZERO
    despesas_a_pagar_do_mes: Decimal = ZERO
    # Projeção
    a_pagar: Decimal = ZERO
    a_pagar_vencido: Decimal = ZERO
    qtd_a_pagar: int = 0
    qtd_vencidas: int = 0
    a_receber: Decimal = ZERO
    cartao_proximos_meses: Decimal = ZERO
    # Saldo informado
    saldo_informado: Decimal | None = None
    saldo_informado_em: date | None = None
    contas_bancarias: list = field(default_factory=list)
    por_categoria: list = field(default_factory=list)
    por_integrante: list = field(default_factory=list)
    lancamentos: list = field(default_factory=list)
    compromissos: list = field(default_factory=list)

    @property
    def saldo_calculado(self):
        return self.receitas_recebidas - self.despesas_pagas

    @property
    def disponivel(self):
        """Quanto ainda podemos gastar este mês."""
        return self.saldo_calculado - self.a_pagar

    @property
    def saldo_informado_apos_compromissos(self):
        if self.saldo_informado is None:
            return None
        return self.saldo_informado - self.a_pagar

    @property
    def por_dia(self):
        dias = self.mes.dias_restantes()
        if dias <= 0 or self.disponivel <= 0:
            return None
        return (self.disponivel / dias).quantize(Decimal("0.01"))

    @property
    def percentual_gasto(self):
        if not self.receitas_mes:
            return None
        return int(min(999, self.despesas_mes / self.receitas_mes * 100))


def resumo_mes(membro, mes, visao=PESSOAL, com_compromissos=True):
    r = ResumoMes(mes=mes, visao=visao)
    base = lancamentos_da_visao(membro, visao).select_related(
        "categoria", "autor__usuario", "responsavel__usuario", "conta_financeira").prefetch_related("participantes")

    # 1) Competência: o que foi comprado/recebido no mês (orçamento, categorias, integrantes)
    cats, info, integrantes = defaultdict(lambda: ZERO), {}, defaultdict(lambda: ZERO)
    for l in base.do_mes(mes.ano, mes.mes):
        v = valor_na_visao(l, membro, visao)
        l.valor_visao = v
        l.editavel = l.pode_editar(membro)
        r.lancamentos.append(l)
        if l.tipo == "receita":
            r.receitas_mes += v
            continue
        r.despesas_mes += v
        if not l.pago:
            r.despesas_a_pagar_do_mes += v
        chave = l.categoria_id or 0
        cats[chave] += v
        info.setdefault(chave, l.categoria)
        # Por integrante: compartilhado é dividido entre participantes (sem duplicar o total)
        if l.escopo == "compartilhado":
            parts = list(l.participantes.all())
            for i, p in enumerate(parts):
                if visao == FAMILIA or p.pk == membro.pk:
                    integrantes[p] += dividir(l.valor, len(parts), i)
        else:
            integrantes[l.responsavel] += v
    for chave, total in sorted(cats.items(), key=lambda x: -x[1]):
        c = info[chave]
        r.por_categoria.append({
            "id": chave, "nome": c.nome if c else "Sem categoria", "icone": c.icone if c else "❔",
            "cor": c.cor if c else "#B0B7C3", "total": total,
            "pct": int(round(total / r.despesas_mes * 100)) if r.despesas_mes else 0,
        })
    r.por_integrante = [
        {"membro": m, "total": t, "pct": int(round(t / r.despesas_mes * 100)) if r.despesas_mes else 0}
        for m, t in sorted(integrantes.items(), key=lambda x: -x[1])
    ]

    # 2) Caixa: o que foi efetivamente pago/recebido no mês (pela data do pagamento)
    for l in base.filter(pago=True, data_pagamento__year=mes.ano, data_pagamento__month=mes.mes):
        v = valor_na_visao(l, membro, visao)
        if l.tipo == "receita":
            r.receitas_recebidas += v
        else:
            r.despesas_pagas += v

    # 3) Receitas previstas ainda não recebidas (informativo; não entram no "podemos gastar")
    for l in base.filter(tipo="receita", pago=False, vencimento__year=mes.ano, vencimento__month=mes.mes):
        r.a_receber += valor_na_visao(l, membro, visao)

    # 4) Compromissos ainda não pagos
    if com_compromissos:
        r.compromissos = compromissos(membro, mes, visao)
        for c in r.compromissos:
            r.a_pagar += c.valor
            r.qtd_a_pagar += 1
            if c.situacao == "vencida":
                r.a_pagar_vencido += c.valor
                r.qtd_vencidas += 1
        for l in base.filter(tipo="despesa", pago=False, vencimento__gt=mes.ultimo_dia):
            r.cartao_proximos_meses += valor_na_visao(l, membro, visao)

        # 5) Saldo bancário informado manualmente (nunca calculado)
        contas = [c for c in contas_financeiras_da_visao(membro, visao) if not c.eh_cartao and c.saldo_informado is not None]
        r.contas_bancarias = contas
        if contas:
            r.saldo_informado = soma(c.saldo_informado for c in contas)
            r.saldo_informado_em = min(c.saldo_em for c in contas if c.saldo_em) if any(c.saldo_em for c in contas) else None
    return r


def evolucao(membro, mes_final, n=6, visao=PESSOAL):
    serie = []
    for i in range(n - 1, -1, -1):
        m = mes_final.somar(-i)
        r = resumo_mes(membro, m, visao, com_compromissos=False)
        serie.append({"mes": m, "rotulo": m.curto, "receitas": r.receitas_mes, "despesas": r.despesas_mes,
                      "saldo": r.receitas_mes - r.despesas_mes,
                      "recebidas": r.receitas_recebidas, "pagas": r.despesas_pagas})
    return serie


# ---------------------------------------------------------------- orçamento

def orcamentos_com_uso(membro, mes, visao=PESSOAL, resumo=None):
    if resumo is None:
        resumo = resumo_mes(membro, mes, visao, com_compromissos=False)
    filtro = {"dono__isnull": True} if visao == FAMILIA else {"dono": membro}
    gastos = {c["id"]: c["total"] for c in resumo.por_categoria}
    itens = []
    for o in Orcamento.objects.filter(familia=membro.familia, **filtro).select_related("categoria"):
        usado = resumo.despesas_mes if o.categoria_id is None else gastos.get(o.categoria_id, ZERO)
        pct = int(usado / o.limite * 100)
        itens.append({
            "orcamento": o,
            "nome": o.categoria.nome if o.categoria else "Teto geral do mês",
            "icone": o.categoria.icone if o.categoria else "🎯",
            "cor": o.categoria.cor if o.categoria else "#2F6B5E",
            "limite": o.limite, "usado": usado, "restante": o.limite - usado, "pct": pct, "barra": min(pct, 100),
            "nivel": "estourado" if pct >= 100 else ("alerta" if pct >= 80 else "ok"),
            "aviso": "Limite atingido" if pct == 100 else ("Limite ultrapassado" if pct > 100 else ("Atenção: 80% usado" if pct >= 80 else "")),
        })
    itens.sort(key=lambda x: (x["orcamento"].categoria_id is not None, -x["pct"]))
    return itens


def percentual_orcamento(itens):
    """% do orçamento utilizado: pelo teto geral, se houver; senão pela soma dos limites por categoria."""
    geral = next((i for i in itens if i["orcamento"].categoria_id is None), None)
    if geral:
        return geral["pct"], geral["usado"], geral["limite"]
    cats = [i for i in itens if i["orcamento"].categoria_id]
    if not cats:
        return None, ZERO, ZERO
    usado, limite = soma(i["usado"] for i in cats), soma(i["limite"] for i in cats)
    return int(usado / limite * 100), usado, limite


# ---------------------------------------------------------------- pagamentos

class ErroFinanceiro(Exception):
    pass


@transaction.atomic
def pagar_ocorrencia(membro, oc, valor, data_pagamento, forma="", conta_fin=None, responsavel=None):
    """Marca uma ocorrência como paga criando UM lançamento (a restrição 1:1 impede pagar duas vezes)."""
    oc = OcorrenciaConta.objects.select_for_update().select_related("conta").get(pk=oc.pk)
    if oc.pago:
        raise ErroFinanceiro("Esta conta já está paga neste mês.")
    conta = oc.conta
    escopo = conta.escopo if (conta.escopo == "pessoal" or membro.pode("pode_lancar_familia")) else "pessoal"
    l = Lancamento.objects.create(
        familia=membro.familia, autor=membro, responsavel=responsavel or membro, tipo="despesa", valor=valor,
        data=oc.vencimento, vencimento=oc.vencimento, data_pagamento=data_pagamento, pago=True,
        descricao=conta.nome, categoria=conta.categoria, escopo=escopo, conta_fixa=conta, ocorrencia=oc,
        forma_pagamento=forma, conta_financeira=conta_fin, demo=conta.demo,
    )
    registrar(membro, "pagou", l, f"Pagou {conta.nome} ({formatar_brl(valor)}) em {data_pagamento:%d/%m/%Y}")
    return l


@transaction.atomic
def quitar_lancamento(membro, l, data_pagamento):
    l = Lancamento.objects.select_for_update().get(pk=l.pk)
    if l.pago:
        raise ErroFinanceiro("Este lançamento já está pago.")
    antes = foto(l)
    l.pago, l.data_pagamento = True, data_pagamento
    l.save()
    registrar(membro, "pagou", l, f"Marcou como pago: {l.titulo} ({formatar_brl(l.valor)})", antes)
    return l


def possiveis_duplicados(familia, tipo, valor, data, descricao, categoria, excluir_pk=None):
    qs = Lancamento.objects.filter(familia=familia, tipo=tipo, valor=valor, data=data)
    if descricao:
        qs = qs.filter(Q(descricao__iexact=descricao) | Q(descricao="", categoria=categoria))
    else:
        qs = qs.filter(categoria=categoria)
    if excluir_pk:
        qs = qs.exclude(pk=excluir_pk)
    return qs


# ---------------------------------------------------------------- família

@transaction.atomic
def criar_familia_para(usuario, nome_familia=None):
    nome = nome_familia or f"Família {usuario.first_name or usuario.username}".strip()
    familia = Familia.objects.create(nome=nome)
    familia.criar_categorias_padrao()
    return Membro.objects.create(usuario=usuario, familia=familia, papel=Membro.ADMIN)


class ErroConvite(Exception):
    pass


def _mapa_categorias(origem, destino):
    mapa = {}
    for cat in origem.categorias.all():
        novo, _ = Categoria.objects.get_or_create(
            familia=destino, tipo=cat.tipo, nome=cat.nome,
            defaults={"icone": cat.icone, "cor": cat.cor, "ordem": cat.ordem},
        )
        mapa[cat.pk] = novo
    return mapa


@transaction.atomic
def aceitar_convite(usuario, convite):
    """Coloca o usuário na família do convite. Se ele estava sozinho em outra família, seus dados vão junto."""
    convite = type(convite).objects.select_for_update().get(pk=convite.pk)
    if not convite.valido:
        raise ErroConvite("Este convite não é mais válido. Peça um novo ao administrador.")
    atual = getattr(usuario, "membro", None)
    if atual and atual.familia_id == convite.familia_id:
        raise ErroConvite("Você já faz parte desta família.")
    nova = convite.familia
    if atual:
        antiga = atual.familia
        if antiga.membros.exclude(pk=atual.pk).exists():
            raise ErroConvite("Você já participa de outra família com outros membros. "
                              "Saia dela primeiro (Família → Sair do grupo) para aceitar este convite.")
        mapa = _mapa_categorias(antiga, nova)
        for modelo in (ContaFinanceira, ContaFixa):
            modelo.objects.filter(familia=antiga).update(familia=nova)
        for c in ContaFixa.objects.filter(familia=nova, criado_por=atual):
            c.categoria = mapa.get(c.categoria_id)
            c.save(update_fields=["categoria"])
        for l in antiga.lancamentos.all():
            l.familia, l.categoria = nova, mapa.get(l.categoria_id)
            l.save()
        for o in antiga.orcamentos.filter(dono=atual):
            if o.categoria_id and o.categoria_id not in mapa:
                continue
            Orcamento.objects.update_or_create(familia=nova, dono=atual, categoria=mapa.get(o.categoria_id),
                                               defaults={"limite": o.limite})
        Historico.objects.filter(familia=antiga, membro=atual).update(familia=nova)
        atual.familia, atual.papel = nova, convite.papel
        atual.save()
        antiga.delete()
        membro = atual
    else:
        membro = Membro.objects.create(usuario=usuario, familia=nova, papel=convite.papel)
    convite.usado_por, convite.usado_em = membro, timezone.now()
    convite.save()
    return membro


@transaction.atomic
def sair_da_familia(membro, criar_nova=True):
    """Sai do grupo. Leva só o que é pessoal; o que é familiar fica com um administrador."""
    antiga = membro.familia
    outros = antiga.membros.exclude(pk=membro.pk)
    if not outros.exists():
        raise ErroConvite("Você é o único membro deste grupo.")
    if membro.is_admin and not outros.filter(papel=Membro.ADMIN).exists():
        raise ErroConvite("Promova outro membro a administrador antes de sair.")
    admin = outros.filter(papel=Membro.ADMIN).first()
    nova = None
    if criar_nova:
        nova = Familia.objects.create(nome=f"Família {membro.nome}")
        nova.criar_categorias_padrao()
        mapa = _mapa_categorias(antiga, nova)
        movidas = set()
        for c in antiga.contas_fixas.filter(escopo="pessoal").filter(Q(criado_por=membro) | Q(responsavel=membro)):
            c.familia, c.categoria, c.criado_por, c.responsavel = nova, mapa.get(c.categoria_id), membro, membro
            c.save()
            movidas.add(c.pk)
        for cf in antiga.contas_financeiras.filter(dono=membro, escopo="pessoal"):
            cf.familia = nova
            cf.save()
        for l in antiga.lancamentos.filter(escopo="pessoal").filter(Q(autor=membro) | Q(responsavel=membro)):
            l.familia, l.categoria, l.autor, l.responsavel = nova, mapa.get(l.categoria_id), membro, membro
            if l.conta_fixa_id not in movidas:
                l.conta_fixa, l.ocorrencia = None, None
            l.save()
    else:
        antiga.lancamentos.filter(escopo="pessoal").filter(Q(autor=membro) | Q(responsavel=membro)).delete()
        antiga.contas_fixas.filter(escopo="pessoal").filter(Q(criado_por=membro) | Q(responsavel=membro)).delete()
    # O que é da família permanece, atribuído a um administrador
    antiga.lancamentos.filter(autor=membro).update(autor=admin)
    antiga.lancamentos.filter(responsavel=membro).update(responsavel=admin)
    antiga.contas_fixas.filter(criado_por=membro).update(criado_por=admin)
    antiga.contas_fixas.filter(responsavel=membro).update(responsavel=None)
    antiga.contas_financeiras.filter(dono=membro).update(dono=admin)
    antiga.orcamentos.filter(dono=membro).delete()
    for l in antiga.lancamentos.filter(participantes=membro):
        l.participantes.remove(membro)
    Historico.objects.filter(familia=antiga, membro=membro, escopo="pessoal").delete()
    if nova:
        membro.familia, membro.papel = nova, Membro.ADMIN
        membro.save()
    return membro


@transaction.atomic
def excluir_conta(membro):
    """Exclui o usuário e seus dados pessoais. Dados familiares ficam com a família (se houver outros membros)."""
    familia = membro.familia
    usuario = membro.usuario
    if familia.membros.exclude(pk=membro.pk).exists():
        sair_da_familia(membro, criar_nova=False)
        usuario.delete()
    else:
        usuario.delete()
        familia.delete()


# ---------------------------------------------------------------- dados de demonstração

def remover_demo(familia):
    """Remove apenas os registros marcados como demonstração."""
    n = Lancamento.objects.filter(familia=familia, demo=True).delete()[0]
    n += ContaFixa.objects.filter(familia=familia, demo=True).delete()[0]
    n += ContaFinanceira.objects.filter(familia=familia, demo=True).delete()[0]
    n += Orcamento.objects.filter(familia=familia, demo=True).delete()[0]
    return n
