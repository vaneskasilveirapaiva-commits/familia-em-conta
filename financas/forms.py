from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.utils import timezone

from . import servicos as sv
from .models import (
    Categoria, ContaFinanceira, ContaFixa, Convite, Familia, Lancamento, Membro,
)

User = get_user_model()


class CampoValor(forms.CharField):
    """Campo monetário no formato brasileiro (1.234,56). Sempre devolve Decimal, nunca float."""

    def __init__(self, *args, permitir_zero=False, permitir_negativo=False, **kwargs):
        self.permitir_zero, self.permitir_negativo = permitir_zero, permitir_negativo
        kwargs.setdefault("widget", forms.TextInput(attrs={
            "inputmode": "decimal", "autocomplete": "off", "placeholder": "0,00", "class": "campo-valor",
        }))
        super().__init__(*args, **kwargs)

    def prepare_value(self, value):
        if value in (None, ""):
            return ""
        if isinstance(value, str):
            return value
        return sv.formatar_brl(value).replace("R$ ", "").replace("−", "-")

    def to_python(self, value):
        value = super().to_python(value)
        if value in self.empty_values:
            return None
        negativo = self.permitir_negativo and value.strip().startswith(("-", "−"))
        v = sv.parse_valor(value.strip().lstrip("-−"))
        if v is None:
            raise forms.ValidationError("Informe um valor válido, por exemplo 49,90.")
        if v >= 10**10:
            raise forms.ValidationError("Valor muito alto.")
        if v == 0 and not self.permitir_zero:
            raise forms.ValidationError("O valor precisa ser maior que zero.")
        return -v if negativo else v


class CampoData(forms.DateField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
        kwargs.setdefault("input_formats", ["%Y-%m-%d", "%d/%m/%Y"])
        super().__init__(*args, **kwargs)


def _nome_membro(m):
    return m.nome


# ---------------------------------------------------------------- conta de usuário

class CadastroForm(UserCreationForm):
    first_name = forms.CharField(label="Seu nome", max_length=40)
    email = forms.EmailField(label="E-mail")
    nome_familia = forms.CharField(label="Nome do grupo familiar", max_length=80, required=False,
                                   help_text="Ex.: Família Silva. Pode mudar depois.")

    class Meta:
        model = User
        fields = ["first_name", "email"]

    def __init__(self, *args, convite=None, **kwargs):
        super().__init__(*args, **kwargs)
        if convite:
            del self.fields["nome_familia"]
        self.fields["password1"].help_text = "Mínimo de 8 caracteres, não só números."
        self.fields["password2"].label = "Confirme a senha"

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(username__iexact=email).exists():
            raise forms.ValidationError("Já existe uma conta com este e-mail.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.username = user.email = self.cleaned_data["email"]
        if commit:
            user.save()
        return user


class PerfilForm(forms.Form):
    first_name = forms.CharField(label="Nome", max_length=40)
    apelido = forms.CharField(label="Como aparece para a família", max_length=40, required=False)
    escopo_padrao = forms.ChoiceField(label="Tipo padrão dos novos lançamentos",
                                      choices=Membro._meta.get_field("escopo_padrao").choices)


class ExcluirContaForm(forms.Form):
    senha = forms.CharField(label="Digite sua senha para confirmar", widget=forms.PasswordInput)
    confirmo = forms.BooleanField(label="Entendo que meus dados pessoais serão apagados definitivamente.")

    def __init__(self, *args, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario

    def clean_senha(self):
        if not self.usuario.check_password(self.cleaned_data["senha"]):
            raise forms.ValidationError("Senha incorreta.")
        return self.cleaned_data["senha"]


# ---------------------------------------------------------------- lançamentos

class LancamentoForm(forms.ModelForm):
    valor = CampoValor(label="Valor")
    data = CampoData(label="Data")
    vencimento = CampoData(label="Vencimento", required=False)
    data_pagamento = CampoData(label="Pago em", required=False)
    confirmar_duplicado = forms.BooleanField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = Lancamento
        fields = ["tipo", "valor", "categoria", "descricao", "data", "escopo", "responsavel", "participantes",
                  "forma_pagamento", "conta_financeira", "pago", "vencimento", "data_pagamento", "observacao"]
        widgets = {
            "tipo": forms.RadioSelect,
            "escopo": forms.RadioSelect,
            "forma_pagamento": forms.RadioSelect,
            "participantes": forms.CheckboxSelectMultiple,
            "descricao": forms.TextInput(attrs={"placeholder": "Ex.: compras da semana", "autocomplete": "off"}),
            "observacao": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, membro, **kwargs):
        super().__init__(*args, **kwargs)
        self.membro = membro
        fam = membro.familia
        self.duplicados = []
        self.fields["categoria"].queryset = Categoria.objects.filter(familia=fam, ativa=True)
        self.fields["categoria"].required = False
        membros = fam.membros.select_related("usuario")
        self.multi = membros.count() > 1
        for nome in ("participantes", "responsavel"):
            self.fields[nome].queryset = membros
            self.fields[nome].label_from_instance = _nome_membro
        self.fields["responsavel"].required = False
        self.fields["responsavel"].empty_label = None
        self.fields["forma_pagamento"].choices = [("", "Não informar")] + list(self.fields["forma_pagamento"].choices)[1:]
        self.fields["forma_pagamento"].required = False
        contas = ContaFinanceira.objects.filter(familia=fam, ativa=True)
        self.contas_disponiveis = [c for c in contas if c.visivel_para(membro)]
        self.fields["conta_financeira"].queryset = contas.filter(pk__in=[c.pk for c in self.contas_disponiveis])
        self.fields["conta_financeira"].empty_label = "Não informar"
        self.fields["conta_financeira"].required = False
        self.fields["tipo"].choices = Lancamento.TIPOS
        escopos = list(self.fields["escopo"].choices)
        if not membro.pode("pode_lancar_familia"):
            escopos = [("pessoal", "Pessoal")]
        if not self.multi:
            escopos = [c for c in escopos if c[0] != "compartilhado"]
        self.fields["escopo"].choices = escopos
        if not self.instance.pk and not self.is_bound:
            escopo = membro.escopo_padrao if membro.escopo_padrao in dict(escopos) else "pessoal"
            self.initial.setdefault("escopo", escopo)
            self.initial.setdefault("participantes", list(membros.values_list("pk", flat=True)))
            self.initial.setdefault("responsavel", membro.pk)
            self.initial.setdefault("pago", True)
            self.initial.setdefault("data", timezone.localdate())

    def clean(self):
        d = super().clean()
        cat, tipo = d.get("categoria"), d.get("tipo")
        if cat and cat.tipo != tipo:
            d["categoria"] = None
        escopo = d.get("escopo")
        # Pessoal é sempre de quem registra (ninguém cria dado privado em nome de outro)
        if escopo == "pessoal":
            d["responsavel"] = self.instance.autor if self.instance.pk else self.membro
        elif not d.get("responsavel"):
            d["responsavel"] = self.membro
        if escopo == "compartilhado":
            if not d.get("participantes"):
                self.add_error("participantes", "Escolha quem divide este lançamento.")
        else:
            d["participantes"] = []
        conta = d.get("conta_financeira")
        if conta and conta.eh_cartao and tipo == "despesa":
            d["forma_pagamento"] = "credito"
        if not d.get("pago"):
            if not d.get("vencimento"):
                sugestao = conta.vencimento_para(d["data"]) if conta and d.get("data") else None
                if sugestao:
                    d["vencimento"] = sugestao
                else:
                    self.add_error("vencimento", "Informe quando vence (ou marque como já pago).")
            d["data_pagamento"] = None
        else:
            d["data_pagamento"] = d.get("data_pagamento") or d.get("data")
            if d.get("data_pagamento") and d.get("data") and d["data_pagamento"] < d["data"] and tipo == "despesa":
                self.add_error("data_pagamento", "O pagamento não pode ser antes da compra.")
        # Evita duplicidade: mesmo tipo, valor, data e descrição/categoria
        if not self.errors and not d.get("confirmar_duplicado") and d.get("valor") and d.get("data"):
            self.duplicados = list(sv.possiveis_duplicados(
                self.membro.familia, tipo, d["valor"], d["data"], d.get("descricao", ""), d.get("categoria"),
                excluir_pk=self.instance.pk,
            )[:3])
            if self.duplicados:
                self.data = self.data.copy()
                self.data["confirmar_duplicado"] = "1"
                raise forms.ValidationError(
                    "Já existe um lançamento igual (mesmo valor, data e descrição). "
                    "Se for mesmo outro, toque em Salvar de novo.", code="duplicado")
        return d


class FiltroLancamentosForm(forms.Form):
    q = forms.CharField(required=False, label="Buscar")
    tipo = forms.ChoiceField(required=False, choices=[("", "Todos")] + Lancamento.TIPOS)
    escopo = forms.ChoiceField(required=False, choices=[("", "Todos")] + Lancamento._meta.get_field("escopo").choices)
    situacao = forms.ChoiceField(required=False, label="Situação",
                                 choices=[("", "Todas"), ("pago", "Pagas/recebidas"), ("pendente", "Pendentes")])
    categoria = forms.ModelChoiceField(required=False, queryset=Categoria.objects.none(), empty_label="Todas")
    responsavel = forms.ModelChoiceField(required=False, queryset=Membro.objects.none(), empty_label="Todos",
                                         label="Responsável")

    def __init__(self, *args, membro, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = Categoria.objects.filter(familia=membro.familia)
        self.fields["responsavel"].queryset = membro.familia.membros.select_related("usuario")
        self.fields["responsavel"].label_from_instance = _nome_membro


class FiltroRelatorioForm(forms.Form):
    ano = forms.TypedChoiceField(coerce=int, label="Ano")
    mes = forms.TypedChoiceField(coerce=int, required=False, empty_value=0, label="Mês",
                                 choices=[(0, "Ano inteiro")] + [(i, sv.MESES[i]) for i in range(1, 13)])
    categoria = forms.ModelChoiceField(required=False, queryset=Categoria.objects.none(), empty_label="Todas")
    integrante = forms.ModelChoiceField(required=False, queryset=Membro.objects.none(), empty_label="Todos")
    tipo = forms.ChoiceField(required=False, choices=[("", "Receitas e despesas"), ("despesa", "Só despesas"), ("receita", "Só receitas")])
    escopo = forms.ChoiceField(required=False, label="Pessoal/familiar",
                               choices=[("", "Todos")] + Lancamento._meta.get_field("escopo").choices)

    def __init__(self, *args, membro, **kwargs):
        super().__init__(*args, **kwargs)
        ano = timezone.localdate().year
        primeiro = Lancamento.objects.filter(familia=membro.familia).order_by("data").values_list("data", flat=True).first()
        inicio = min(primeiro.year if primeiro else ano, ano)
        self.fields["ano"].choices = [(a, str(a)) for a in range(ano + 1, inicio - 1, -1)]
        self.fields["categoria"].queryset = Categoria.objects.filter(familia=membro.familia)
        self.fields["integrante"].queryset = membro.familia.membros.select_related("usuario")
        self.fields["integrante"].label_from_instance = _nome_membro


# ---------------------------------------------------------------- contas fixas

class ContaFixaForm(forms.ModelForm):
    valor = CampoValor(label="Valor previsto")
    inicio = CampoData(label="A partir de", required=False, help_text="O primeiro vencimento é no mês desta data.")
    fim = CampoData(label="Até (opcional)", required=False, help_text="Deixe em branco se não tiver fim.")

    class Meta:
        model = ContaFixa
        fields = ["nome", "valor", "dia_vencimento", "frequencia", "categoria", "escopo", "responsavel",
                  "inicio", "fim", "observacao", "ativa"]
        widgets = {
            "escopo": forms.RadioSelect,
            "dia_vencimento": forms.NumberInput(attrs={"min": 1, "max": 31, "inputmode": "numeric"}),
            "nome": forms.TextInput(attrs={"placeholder": "Ex.: Aluguel, Internet, Escola"}),
        }

    def __init__(self, *args, membro, **kwargs):
        super().__init__(*args, **kwargs)
        self.membro = membro
        self.fields["categoria"].queryset = Categoria.objects.filter(familia=membro.familia, tipo="despesa", ativa=True)
        self.fields["categoria"].empty_label = "Sem categoria"
        self.fields["responsavel"].queryset = membro.familia.membros.select_related("usuario")
        self.fields["responsavel"].label_from_instance = _nome_membro
        self.fields["responsavel"].empty_label = "Qualquer um"
        if not membro.pode("pode_lancar_familia"):
            self.fields["escopo"].choices = [("pessoal", "Pessoal")]
        if not self.instance.pk:
            del self.fields["ativa"]
            self.initial.setdefault("responsavel", membro.pk)
            self.initial.setdefault("inicio", timezone.localdate())

    def clean(self):
        d = super().clean()
        if not d.get("inicio"):
            d["inicio"] = self.instance.inicio if self.instance.pk else timezone.localdate()
        if d.get("fim") and d.get("inicio") and d["fim"] < d["inicio"]:
            self.add_error("fim", "A data final precisa ser depois do início.")
        if d.get("escopo") == "pessoal":
            d["responsavel"] = self.instance.responsavel if self.instance.pk else self.membro
        return d


class PagarContaForm(forms.Form):
    valor = CampoValor(label="Valor pago")
    data = CampoData(label="Data efetiva do pagamento")
    forma_pagamento = forms.ChoiceField(label="Forma de pagamento", required=False,
                                        choices=[("", "Não informar")] + [f for f in Lancamento._meta.get_field("forma_pagamento").choices if f[0] != "credito"])
    conta_financeira = forms.ModelChoiceField(label="Pago com a conta", required=False, queryset=ContaFinanceira.objects.none(),
                                              empty_label="Não informar")
    responsavel = forms.ModelChoiceField(label="Quem pagou", queryset=Membro.objects.none(), empty_label=None)

    def __init__(self, *args, membro, **kwargs):
        super().__init__(*args, **kwargs)
        contas = [c.pk for c in ContaFinanceira.objects.filter(familia=membro.familia, ativa=True).exclude(tipo="cartao") if c.visivel_para(membro)]
        self.fields["conta_financeira"].queryset = ContaFinanceira.objects.filter(pk__in=contas)
        self.fields["responsavel"].queryset = membro.familia.membros.select_related("usuario")
        self.fields["responsavel"].label_from_instance = _nome_membro
        self.initial.setdefault("data", timezone.localdate())

    def clean_data(self):
        d = self.cleaned_data["data"]
        if d > timezone.localdate():
            raise forms.ValidationError("A data do pagamento não pode ser no futuro.")
        return d


class QuitarForm(forms.Form):
    data = CampoData(label="Data efetiva do pagamento")


# ---------------------------------------------------------------- contas bancárias e cartões

class ContaFinanceiraForm(forms.ModelForm):
    saldo_informado = CampoValor(label="Saldo atual (conforme o banco)", required=False, permitir_zero=True,
                                 permitir_negativo=True, help_text="Opcional. Use “-” para saldo negativo.")
    saldo_em = CampoData(label="Conferido em", required=False)

    class Meta:
        model = ContaFinanceira
        fields = ["nome", "tipo", "escopo", "saldo_informado", "saldo_em", "dia_vencimento_fatura", "ativa"]
        widgets = {"escopo": forms.RadioSelect, "nome": forms.TextInput(attrs={"placeholder": "Ex.: Nubank"})}

    def __init__(self, *args, membro, **kwargs):
        super().__init__(*args, **kwargs)
        if not membro.pode("pode_lancar_familia"):
            self.fields["escopo"].choices = [("pessoal", "Pessoal")]
        if not self.instance.pk:
            del self.fields["ativa"]

    def clean(self):
        d = super().clean()
        if d.get("tipo") == "cartao":
            d["saldo_informado"], d["saldo_em"] = None, None
        else:
            d["dia_vencimento_fatura"] = None
            if d.get("saldo_informado") is not None and not d.get("saldo_em"):
                d["saldo_em"] = timezone.localdate()
        return d


class SaldoForm(forms.Form):
    saldo = CampoValor(label="Saldo atual", permitir_zero=True, permitir_negativo=True)


# ---------------------------------------------------------------- orçamento

class OrcamentoForm(forms.Form):
    categoria = forms.ModelChoiceField(queryset=Categoria.objects.none(), required=False,
                                       empty_label="🎯 Teto geral do mês", label="Categoria")
    limite = CampoValor(label="Limite mensal")

    def __init__(self, *args, familia, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = Categoria.objects.filter(familia=familia, tipo="despesa", ativa=True)


# ---------------------------------------------------------------- família

class CategoriaForm(forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ["nome", "tipo", "icone", "cor", "ativa"]
        widgets = {
            "cor": forms.TextInput(attrs={"type": "color"}),
            "tipo": forms.RadioSelect,
            "icone": forms.TextInput(attrs={"class": "campo-emoji", "maxlength": 8}),
        }

    def __init__(self, *args, familia, **kwargs):
        super().__init__(*args, **kwargs)
        self.familia = familia
        if self.instance.pk:
            self.fields["tipo"].disabled = True

    def clean(self):
        d = super().clean()
        nome, tipo = d.get("nome"), d.get("tipo")
        if nome and tipo:
            qs = Categoria.objects.filter(familia=self.familia, tipo=tipo, nome__iexact=nome)
            if self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                self.add_error("nome", "Já existe uma categoria com este nome.")
        return d


class FamiliaForm(forms.ModelForm):
    class Meta:
        model = Familia
        fields = ["nome"]


class ConviteForm(forms.ModelForm):
    class Meta:
        model = Convite
        fields = ["para", "papel"]
        widgets = {"para": forms.TextInput(attrs={"placeholder": "Ex.: Ana (opcional)"})}
        labels = {"papel": "Perfil"}


class PermissoesForm(forms.ModelForm):
    class Meta:
        model = Membro
        fields = ["papel", "pode_ver_familia", "pode_lancar_familia", "pode_ver_orcamento", "pode_ver_contas"]
        labels = {"papel": "Perfil"}


class CodigoConviteForm(forms.Form):
    codigo = forms.CharField(label="Código do convite", max_length=200)

    def clean_codigo(self):
        return self.cleaned_data["codigo"].strip().rstrip("/").split("/")[-1]
