"""Dados fictícios de demonstração.

Tudo o que é criado aqui recebe demo=True, aparece com o selo "exemplo" e pode ser
removido de uma vez em Família → Dados de demonstração (ou `servicos.remover_demo`).
"""
import random
from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from . import servicos as sv
from .models import Categoria, ContaFinanceira, ContaFixa, Lancamento, Orcamento


@transaction.atomic
def carregar_demo(admin):
    fam = admin.familia
    membros = list(fam.membros.all())
    outro = next((m for m in membros if m.pk != admin.pk), admin)
    cat = {(c.tipo, c.nome): c for c in Categoria.objects.filter(familia=fam)}

    def c(nome, tipo="despesa"):
        return cat.get((tipo, nome))

    rnd = random.Random(42)
    hoje = timezone.localdate()
    atual = sv.Mes(hoje.year, hoje.month)
    banco = ContaFinanceira.objects.create(familia=fam, dono=admin, nome="Conta da casa (exemplo)", tipo="corrente",
                                           escopo="familiar", saldo_informado=Decimal("3250.40"), saldo_em=hoje, demo=True)
    cartao = ContaFinanceira.objects.create(familia=fam, dono=admin, nome="Cartão (exemplo)", tipo="cartao",
                                            escopo="familiar", dia_vencimento_fatura=10, demo=True)

    def novo(autor, valor, data, desc, categoria, escopo="familiar", tipo="despesa", **kw):
        l = Lancamento.objects.create(familia=fam, autor=autor, responsavel=kw.pop("responsavel", autor), tipo=tipo,
                                      valor=Decimal(valor), data=data, descricao=desc, categoria=categoria,
                                      escopo=escopo, demo=True, **kw)
        if escopo == "compartilhado":
            l.participantes.set(membros)
        return l

    for i in range(5, -1, -1):
        mes = atual.somar(-i)
        ultimo = hoje.day if i == 0 else mes.ultimo_dia.day

        def dia(d):
            return mes.primeiro_dia + timedelta(days=min(d, ultimo) - 1)

        novo(admin, "6200", dia(5), "Salário", c("Salário", "receita"), tipo="receita", forma_pagamento="transferencia", conta_financeira=banco)
        if outro != admin:
            novo(outro, "4800", dia(5), "Salário", c("Salário", "receita"), tipo="receita", forma_pagamento="transferencia")
        for d in (3, 10, 17, 24):
            if d <= ultimo:
                novo(rnd.choice(membros), Decimal(rnd.randrange(280, 620)) + Decimal("0.90"), dia(d), "Supermercado",
                     c("Supermercado"), forma_pagamento="debito")
        extras = [("Combustível", "Transporte", "pessoal", 180, 320), ("Farmácia", "Saúde", "familiar", 60, 210),
                  ("Pizza de sexta", "Alimentação", "compartilhado", 90, 160), ("Cinema", "Lazer", "compartilhado", 60, 120),
                  ("Roupa", "Vestuário", "pessoal", 120, 300), ("Uber", "Transporte", "pessoal", 25, 60)]
        for desc, nome_cat, escopo, a, b in extras:
            d = rnd.randint(1, 28)
            if d <= ultimo and rnd.random() > .25:
                novo(rnd.choice(membros), Decimal(rnd.randrange(a, b)) + Decimal("0.50"), dia(d), desc, c(nome_cat),
                     escopo=escopo, forma_pagamento="pix")
    # Compra no cartão: entra no orçamento agora, sai do saldo no vencimento da fatura
    compra = hoje - timedelta(days=min(3, hoje.day - 1))
    novo(admin, "389.90", compra, "Tênis (no cartão)", c("Compras pessoais"), escopo="pessoal", forma_pagamento="credito",
         conta_financeira=cartao, pago=False, vencimento=cartao.vencimento_para(compra))

    inicio = atual.somar(-5).primeiro_dia
    for nome, valor, dv, nome_cat, freq in [("Aluguel", "2100", 5, "Moradia", 1), ("Condomínio", "480", 10, "Moradia", 1),
                                            ("Energia", "260", 15, "Contas domésticas", 1), ("Água", "95", 18, "Contas domésticas", 1),
                                            ("Internet", "119.90", 20, "Contas domésticas", 1), ("Escola", "950", 8, "Educação", 1),
                                            ("Plano de saúde", "780", 27, "Saúde", 1), ("Seguro do carro", "1450", 12, "Transporte", 12)]:
        ContaFixa.objects.create(familia=fam, criado_por=admin, responsavel=admin, nome=nome, valor=Decimal(valor),
                                 dia_vencimento=dv, frequencia=freq, categoria=c(nome_cat), escopo="familiar",
                                 inicio=inicio, demo=True)
    sv.garantir_ocorrencias(fam)
    # Paga as ocorrências já vencidas (exceto a de energia deste mês, para mostrar uma conta vencida)
    for oc in sv.OcorrenciaConta.objects.filter(conta__familia=fam, conta__demo=True, vencimento__lt=hoje):
        if oc.conta.nome == "Energia" and oc.competencia == atual.primeiro_dia:
            continue
        valor = oc.valor_previsto if oc.conta.nome != "Energia" else Decimal(rnd.randrange(210, 320))
        sv.pagar_ocorrencia(admin, oc, valor, oc.vencimento, forma="boleto", responsavel=rnd.choice(membros))
    for categoria, limite in [(None, "9500"), (c("Supermercado"), "1800"), (c("Alimentação"), "300"), (c("Lazer"), "250")]:
        if categoria is None and limite != "9500":
            continue  # categoria renomeada/removida pela família
        Orcamento.objects.update_or_create(familia=fam, dono=None, categoria=categoria,
                                           defaults={"limite": Decimal(limite), "demo": True})
