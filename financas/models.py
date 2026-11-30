"""Modelo de dados do Família em Conta.

Regras de datas de um lançamento (seção 7 do escopo):
  - data            -> data da compra/competência: define o MÊS DO ORÇAMENTO.
  - vencimento      -> quando precisa ser pago (pendentes, cartão, boletos).
  - data_pagamento  -> quando o dinheiro saiu/entrou de fato: define o SALDO REALIZADO.
Um lançamento pendente (pago=False) nunca entra no saldo realizado, só na projeção.
"""
import calendar
import secrets
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

VALOR_MINIMO = [MinValueValidator(Decimal("0.01"))]


def _dinheiro(**kw):
    """DecimalField: valores monetários sempre exatos (nunca float)."""
    return models.DecimalField(max_digits=12, decimal_places=2, **kw)


class Familia(models.Model):
    nome = models.CharField("nome do grupo", max_length=80)
    criada_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "família"
        verbose_name_plural = "famílias"

    def __str__(self):
        return self.nome

    def criar_categorias_padrao(self):
        for tipo, itens in CATEGORIAS_PADRAO.items():
            for ordem, (nome, icone, cor) in enumerate(itens):
                Categoria.objects.get_or_create(
                    familia=self, nome=nome, tipo=tipo,
                    defaults={"icone": icone, "cor": cor, "ordem": ordem},
                )

    @property
    def tem_demo(self):
        return (self.lancamentos.filter(demo=True).exists() or self.contas_fixas.filter(demo=True).exists()
                or self.contas_financeiras.filter(demo=True).exists())


CATEGORIAS_PADRAO = {
    "despesa": [
        ("Moradia", "🏠", "#3D5A80"),
        ("Alimentação", "🍽️", "#D1495B"),
        ("Supermercado", "🛒", "#E07A5F"),
        ("Transporte", "🚗", "#6C8EAD"),
        ("Saúde", "🩺", "#4CAF8E"),
        ("Educação", "📚", "#8E7DBE"),
        ("Lazer", "🎉", "#EDAE49"),
        ("Vestuário", "👕", "#00798C"),
        ("Assinaturas", "📺", "#5E548E"),
        ("Contas domésticas", "💡", "#F2A541"),
        ("Compras pessoais", "🛍️", "#C06C84"),
        ("Viagens", "✈️", "#2A9D8F"),
        ("Outros", "📦", "#8D99AE"),
    ],
    "receita": [
        ("Salário", "💼", "#2A9D8F"),
        ("Renda extra", "✨", "#57CC99"),
        ("Reembolsos", "🔁", "#4D908E"),
        ("Rendimentos", "📈", "#38A3A5"),
        ("Outros", "💰", "#80B918"),
    ],
}


class Membro(models.Model):
    ADMIN = "admin"
    FAMILIAR = "familiar"
    PAPEIS = [(ADMIN, "Administrador"), (FAMILIAR, "Familiar")]

    usuario = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="membro")
    familia = models.ForeignKey(Familia, on_delete=models.CASCADE, related_name="membros")
    papel = models.CharField(max_length=10, choices=PAPEIS, default=FAMILIAR)
    apelido = models.CharField("como quer ser chamado", max_length=40, blank=True)
    entrou_em = models.DateTimeField(auto_now_add=True)

    # Permissões definidas pelo administrador (valem para o perfil Familiar)
    pode_ver_familia = models.BooleanField("vê lançamentos familiares e compartilhados", default=True)
    pode_lancar_familia = models.BooleanField("registra lançamentos familiares e compartilhados", default=True)
    pode_ver_orcamento = models.BooleanField("vê o orçamento familiar", default=True)
    pode_ver_contas = models.BooleanField("vê as contas fixas da família", default=True)

    escopo_padrao = models.CharField(
        "tipo padrão dos novos lançamentos", max_length=13, default="pessoal",
        choices=[("pessoal", "Pessoal"), ("familiar", "Familiar"), ("compartilhado", "Compartilhado")],
    )

    class Meta:
        ordering = ["entrou_em"]

    def __str__(self):
        return self.nome

    @property
    def nome(self):
        return self.apelido or self.usuario.first_name or self.usuario.username

    @property
    def is_admin(self):
        return self.papel == self.ADMIN

    @property
    def inicial(self):
        return (self.nome[:1] or "?").upper()

    def pode(self, permissao):
        """Administradores têm todas as permissões sobre dados familiares (nunca sobre os pessoais)."""
        return self.is_admin or getattr(self, permissao)


class Categoria(models.Model):
    TIPOS = [("despesa", "Despesa"), ("receita", "Receita")]

    familia = models.ForeignKey(Familia, on_delete=models.CASCADE, related_name="categorias")
    nome = models.CharField(max_length=40)
    tipo = models.CharField(max_length=8, choices=TIPOS, default="despesa")
    icone = models.CharField("ícone (emoji)", max_length=8, default="📦")
    cor = models.CharField(max_length=7, default="#8D99AE")
    ordem = models.PositiveSmallIntegerField(default=0)
    ativa = models.BooleanField(default=True)

    class Meta:
        ordering = ["tipo", "ordem", "nome"]
        constraints = [models.UniqueConstraint(fields=["familia", "tipo", "nome"], name="categoria_unica")]

    def __str__(self):
        return f"{self.icone} {self.nome}"


ESCOPOS = [("pessoal", "Pessoal"), ("familiar", "Familiar"), ("compartilhado", "Compartilhado")]
ESCOPOS_CONTA = [("pessoal", "Pessoal"), ("familiar", "Familiar")]
ESCOPO_AJUDA = {
    "pessoal": "Privado: só você vê.",
    "familiar": "Da casa. Quem tem permissão vê.",
    "compartilhado": "Dividido entre os participantes; cada um vê sua parte.",
}
FORMAS_PAGAMENTO = [
    ("pix", "Pix"), ("debito", "Débito"), ("credito", "Crédito"), ("dinheiro", "Dinheiro"),
    ("boleto", "Boleto"), ("transferencia", "Transferência"), ("outro", "Outro"),
]


class ContaFinanceira(models.Model):
    """Conta bancária, carteira ou cartão. O saldo é INFORMADO pela pessoa, nunca calculado."""

    TIPOS = [("corrente", "Conta corrente"), ("poupanca", "Poupança"), ("carteira", "Dinheiro/carteira"),
             ("cartao", "Cartão de crédito")]

    familia = models.ForeignKey(Familia, on_delete=models.CASCADE, related_name="contas_financeiras")
    dono = models.ForeignKey(Membro, on_delete=models.CASCADE, related_name="contas_financeiras")
    nome = models.CharField(max_length=40, help_text="Ex.: Nubank, Caixa, Itaú Visa")
    tipo = models.CharField(max_length=10, choices=TIPOS, default="corrente")
    escopo = models.CharField("de quem é", max_length=10, choices=ESCOPOS_CONTA, default="pessoal")
    saldo_informado = _dinheiro(verbose_name="saldo atual (informado)", null=True, blank=True)
    saldo_em = models.DateField("saldo conferido em", null=True, blank=True)
    dia_vencimento_fatura = models.PositiveSmallIntegerField(
        "dia de vencimento da fatura", null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        help_text="Só para cartão. Usado para sugerir o vencimento das compras.",
    )
    ativa = models.BooleanField(default=True)
    demo = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ["tipo", "nome"]
        verbose_name = "conta ou cartão"
        verbose_name_plural = "contas e cartões"

    def __str__(self):
        return self.nome

    @property
    def eh_cartao(self):
        return self.tipo == "cartao"

    def visivel_para(self, membro):
        return self.familia_id == membro.familia_id and (
            self.dono_id == membro.pk or (self.escopo == "familiar" and membro.pode("pode_ver_familia"))
        )

    def vencimento_para(self, compra):
        """Próximo vencimento de fatura após a compra (simplificado: sem data de fechamento)."""
        if not self.dia_vencimento_fatura:
            return None
        ano, mes = compra.year, compra.month
        for _ in range(2):
            ultimo = calendar.monthrange(ano, mes)[1]
            venc = date(ano, mes, min(self.dia_vencimento_fatura, ultimo))
            if venc > compra:
                return venc
            ano, mes = (ano + 1, 1) if mes == 12 else (ano, mes + 1)
        return venc


class LancamentoQuerySet(models.QuerySet):
    def visiveis_para(self, membro):
        """Pessoais: só autor/responsável. Familiares e compartilhados: conforme permissão."""
        q = models.Q(autor=membro) | models.Q(responsavel=membro, escopo__in=["familiar", "compartilhado"])
        q |= models.Q(escopo="compartilhado", participantes=membro)
        if membro.pode("pode_ver_familia"):
            q |= models.Q(escopo__in=["familiar", "compartilhado"])
        return self.filter(familia=membro.familia).filter(q).distinct()

    def do_mes(self, ano, mes):
        return self.filter(data__year=ano, data__month=mes)


class Lancamento(models.Model):
    TIPOS = Categoria.TIPOS

    familia = models.ForeignKey(Familia, on_delete=models.CASCADE, related_name="lancamentos")
    autor = models.ForeignKey(Membro, on_delete=models.CASCADE, related_name="lancamentos",
                              help_text="Quem registrou no app.")
    responsavel = models.ForeignKey(Membro, on_delete=models.CASCADE, related_name="responsavel_por",
                                    verbose_name="responsável", help_text="Quem pagou ou recebeu.")
    tipo = models.CharField(max_length=8, choices=TIPOS, default="despesa")
    valor = _dinheiro(validators=VALOR_MINIMO)
    data = models.DateField("data da compra", default=timezone.localdate)
    descricao = models.CharField("descrição", max_length=120, blank=True)
    categoria = models.ForeignKey(Categoria, on_delete=models.SET_NULL, null=True, blank=True, related_name="lancamentos")
    escopo = models.CharField(max_length=13, choices=ESCOPOS, default="pessoal")
    participantes = models.ManyToManyField(Membro, blank=True, related_name="compartilhados")
    forma_pagamento = models.CharField("forma de pagamento", max_length=13, choices=FORMAS_PAGAMENTO, blank=True)
    conta_financeira = models.ForeignKey(ContaFinanceira, on_delete=models.SET_NULL, null=True, blank=True,
                                         related_name="lancamentos", verbose_name="conta ou cartão")
    pago = models.BooleanField("já foi pago/recebido", default=True)
    vencimento = models.DateField(null=True, blank=True)
    data_pagamento = models.DateField("data do pagamento", null=True, blank=True)
    conta_fixa = models.ForeignKey("ContaFixa", on_delete=models.SET_NULL, null=True, blank=True, related_name="pagamentos")
    ocorrencia = models.OneToOneField("OcorrenciaConta", on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name="pagamento")
    observacao = models.TextField("observação", blank=True)
    demo = models.BooleanField(default=False, editable=False)
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    objects = LancamentoQuerySet.as_manager()

    class Meta:
        ordering = ["-data", "-criado_em"]
        verbose_name = "lançamento"
        indexes = [models.Index(fields=["familia", "data"]), models.Index(fields=["familia", "data_pagamento"])]

    def __str__(self):
        return f"{self.get_tipo_display()} {self.valor} em {self.data:%d/%m/%Y}"

    def save(self, *args, **kwargs):
        # Mantém as datas coerentes: pago => tem data de pagamento; pendente => tem vencimento.
        if self.pago:
            self.data_pagamento = self.data_pagamento or self.data
        else:
            self.data_pagamento = None
            self.vencimento = self.vencimento or self.data
        if self.responsavel_id is None:
            self.responsavel_id = self.autor_id
        super().save(*args, **kwargs)

    @property
    def titulo(self):
        return self.descricao or (self.categoria.nome if self.categoria else self.get_tipo_display())

    @property
    def vencido(self):
        return not self.pago and self.vencimento and self.vencimento < timezone.localdate()

    def parte_de(self, membro):
        """Quanto deste lançamento pesa para o membro na visão pessoal."""
        if self.escopo == "compartilhado":
            ids = [p.pk for p in self.participantes.all()]
            if membro.pk not in ids:
                return Decimal("0.00")
            return dividir(self.valor, len(ids), ids.index(membro.pk))
        return self.valor if self.responsavel_id == membro.pk else Decimal("0.00")

    def pode_editar(self, membro):
        if self.familia_id != membro.familia_id:
            return False
        return self.autor_id == membro.pk or (membro.is_admin and self.escopo != "pessoal")


def dividir(valor, partes, indice):
    """Divide em centavos sem perder nem criar dinheiro: 100,00/3 = 33,34 + 33,33 + 33,33."""
    centavos = int(valor * 100)
    base, resto = divmod(centavos, partes)
    return Decimal(base + (1 if indice < resto else 0)) / 100


FREQUENCIAS = [(1, "Mensal"), (2, "Bimestral"), (3, "Trimestral"), (6, "Semestral"), (12, "Anual")]


class ContaFixa(models.Model):
    familia = models.ForeignKey(Familia, on_delete=models.CASCADE, related_name="contas_fixas")
    criado_por = models.ForeignKey(Membro, on_delete=models.CASCADE, related_name="contas_fixas")
    responsavel = models.ForeignKey(Membro, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="contas_responsavel", verbose_name="responsável",
                                    help_text="Quem normalmente paga.")
    nome = models.CharField("descrição", max_length=60)
    valor = _dinheiro(verbose_name="valor previsto", validators=VALOR_MINIMO)
    dia_vencimento = models.PositiveSmallIntegerField("dia do vencimento", validators=[MinValueValidator(1), MaxValueValidator(31)])
    frequencia = models.PositiveSmallIntegerField("frequência", choices=FREQUENCIAS, default=1)
    categoria = models.ForeignKey(Categoria, on_delete=models.SET_NULL, null=True, blank=True)
    escopo = models.CharField("tipo", max_length=13, choices=ESCOPOS_CONTA, default="familiar")
    inicio = models.DateField("primeiro vencimento a partir de", default=timezone.localdate)
    fim = models.DateField("até (opcional)", null=True, blank=True, help_text="Deixe em branco se não tiver fim.")
    ativa = models.BooleanField(default=True)
    observacao = models.CharField("observação", max_length=120, blank=True)
    demo = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ["dia_vencimento", "nome"]
        verbose_name = "conta fixa"
        verbose_name_plural = "contas fixas"

    def __str__(self):
        return self.nome

    def vencimento_em(self, ano, mes):
        return date(ano, mes, min(self.dia_vencimento, calendar.monthrange(ano, mes)[1]))

    def ocorre_em(self, ano, mes):
        if not self.ativa:
            return False
        if (self.inicio.year, self.inicio.month) > (ano, mes):
            return False
        if self.fim and (self.fim.year, self.fim.month) < (ano, mes):
            return False
        meses = (ano * 12 + mes) - (self.inicio.year * 12 + self.inicio.month)
        return meses % self.frequencia == 0

    def visivel_para(self, membro):
        if self.familia_id != membro.familia_id:
            return False
        if self.escopo == "pessoal":
            return membro.pk in (self.criado_por_id, self.responsavel_id)
        return membro.pk in (self.criado_por_id, self.responsavel_id) or membro.pode("pode_ver_contas")

    def pode_editar(self, membro):
        return self.familia_id == membro.familia_id and (
            self.criado_por_id == membro.pk or (membro.is_admin and self.escopo != "pessoal")
        )


class OcorrenciaConta(models.Model):
    """Uma parcela (vencimento) de uma conta fixa. Única por conta e mês: nunca duplica."""

    conta = models.ForeignKey(ContaFixa, on_delete=models.CASCADE, related_name="ocorrencias")
    competencia = models.DateField(help_text="Primeiro dia do mês da ocorrência.")
    vencimento = models.DateField()
    valor_previsto = _dinheiro(validators=VALOR_MINIMO)

    class Meta:
        ordering = ["vencimento"]
        constraints = [models.UniqueConstraint(fields=["conta", "competencia"], name="ocorrencia_unica")]

    def __str__(self):
        return f"{self.conta.nome} {self.vencimento:%m/%Y}"

    @property
    def lancamento_pagamento(self):
        try:
            return self.pagamento
        except Lancamento.DoesNotExist:
            return None

    @property
    def pago(self):
        return self.lancamento_pagamento is not None


class Orcamento(models.Model):
    """Limite mensal recorrente. dono=None: orçamento familiar; categoria=None: teto geral."""

    familia = models.ForeignKey(Familia, on_delete=models.CASCADE, related_name="orcamentos")
    dono = models.ForeignKey(Membro, on_delete=models.CASCADE, null=True, blank=True, related_name="orcamentos")
    categoria = models.ForeignKey(Categoria, on_delete=models.CASCADE, null=True, blank=True)
    limite = _dinheiro(validators=VALOR_MINIMO)
    demo = models.BooleanField(default=False, editable=False)

    class Meta:
        verbose_name = "orçamento"
        # Unicidade (familia, dono, categoria) garantida por update_or_create nas views
        # (o SQLite não suporta UNIQUE com NULLs tratados como iguais).

    def __str__(self):
        return f"{self.categoria.nome if self.categoria else 'Geral'}: {self.limite}"


def _gerar_codigo():
    return secrets.token_urlsafe(9)


def _expira_padrao():
    return timezone.now() + timedelta(days=7)


class Convite(models.Model):
    familia = models.ForeignKey(Familia, on_delete=models.CASCADE, related_name="convites")
    codigo = models.CharField(max_length=20, unique=True, default=_gerar_codigo)
    para = models.CharField("para quem (opcional)", max_length=80, blank=True)
    papel = models.CharField(max_length=10, choices=Membro.PAPEIS, default=Membro.FAMILIAR)
    criado_por = models.ForeignKey(Membro, on_delete=models.SET_NULL, null=True, related_name="+")
    criado_em = models.DateTimeField(auto_now_add=True)
    expira_em = models.DateTimeField(default=_expira_padrao)
    usado_por = models.ForeignKey(Membro, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    usado_em = models.DateTimeField(null=True, blank=True)
    revogado = models.BooleanField(default=False)

    class Meta:
        ordering = ["-criado_em"]

    @property
    def valido(self):
        return not self.revogado and self.usado_por_id is None and self.expira_em > timezone.now()


class Historico(models.Model):
    """Registro das alterações relevantes (criação, edição, exclusão, pagamento)."""

    familia = models.ForeignKey(Familia, on_delete=models.CASCADE, related_name="historico")
    membro = models.ForeignKey(Membro, on_delete=models.SET_NULL, null=True, related_name="+")
    quando = models.DateTimeField(auto_now_add=True)
    acao = models.CharField(max_length=20)
    objeto = models.CharField(max_length=20)
    objeto_id = models.PositiveBigIntegerField()
    escopo = models.CharField(max_length=13, default="familiar")
    resumo = models.CharField(max_length=200)
    detalhes = models.TextField(blank=True)

    class Meta:
        ordering = ["-quando"]
        indexes = [models.Index(fields=["objeto", "objeto_id"])]
        verbose_name = "histórico"
