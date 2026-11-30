"""Testes automáticos. Rodar com: python manage.py test financas"""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import servicos as sv
from .models import (
    Categoria, ContaFinanceira, ContaFixa, Convite, Historico, Lancamento, Membro, OcorrenciaConta, Orcamento, dividir,
)

User = get_user_model()


def usuario(email, nome):
    return User.objects.create_user(username=email, email=email, password="senha-forte-123", first_name=nome)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.hoje = timezone.localdate()
        self.mes = sv.Mes(self.hoje.year, self.hoje.month)
        self.ana = sv.criar_familia_para(usuario("ana@x.com", "Ana"), "Família Teste")
        self.fam = self.ana.familia
        self.beto = sv.aceitar_convite(usuario("beto@x.com", "Beto"), Convite.objects.create(familia=self.fam, criado_por=self.ana))
        self.merc = Categoria.objects.get(familia=self.fam, nome="Supermercado")
        self.lazer = Categoria.objects.get(familia=self.fam, nome="Lazer")
        self.sal = Categoria.objects.get(familia=self.fam, nome="Salário")

    def lanc(self, autor, valor, escopo="pessoal", tipo="despesa", cat=None, participantes=None, data=None, **kw):
        l = Lancamento.objects.create(familia=self.fam, autor=autor, responsavel=kw.pop("responsavel", autor),
                                      valor=D(valor), escopo=escopo, tipo=tipo, categoria=cat,
                                      data=data or self.hoje, **kw)
        if participantes:
            l.participantes.set(participantes)
        return l

    def conta(self, valor="100", dia=None, escopo="familiar", freq=1, inicio=None, **kw):
        return ContaFixa.objects.create(
            familia=self.fam, criado_por=self.ana, responsavel=kw.pop("responsavel", self.ana), nome=kw.pop("nome", "Internet"),
            valor=D(valor), dia_vencimento=dia or 28, escopo=escopo, frequencia=freq,
            inicio=inicio or self.mes.primeiro_dia, **kw)


# ---------------------------------------------------------------- dinheiro

class DinheiroTests(TestCase):
    def test_parse(self):
        self.assertEqual(sv.parse_valor("1.234,56"), D("1234.56"))
        self.assertEqual(sv.parse_valor("1234,5"), D("1234.50"))
        self.assertEqual(sv.parse_valor("49.90"), D("49.90"))
        self.assertEqual(sv.parse_valor("R$ 1.500"), D("1500.00"))
        self.assertIsNone(sv.parse_valor("abc"))

    def test_formatar(self):
        self.assertEqual(sv.formatar_brl(D("1234567.8")), "R$ 1.234.567,80")
        self.assertEqual(sv.formatar_brl(D("-5")), "−R$ 5,00")

    def test_divisao_sem_perder_centavos(self):
        partes = [dividir(D("100.00"), 3, i) for i in range(3)]
        self.assertEqual(partes, [D("33.34"), D("33.33"), D("33.33")])
        self.assertEqual(sum(partes), D("100.00"))

    def test_sem_erro_de_arredondamento(self):
        # 0,10 somado 10 vezes precisa dar exatamente 1,00 (com float daria 0,9999...)
        self.assertEqual(sv.soma([D("0.10")] * 10), D("1.00"))


# ---------------------------------------------------------------- privacidade

class PrivacidadeTests(Base):
    def test_pessoal_de_outro_nao_aparece_nem_para_admin(self):
        segredo = self.lanc(self.beto, "100", "pessoal")
        self.assertNotIn(segredo, Lancamento.objects.visiveis_para(self.ana))
        self.client.force_login(self.ana.usuario)
        self.assertEqual(self.client.get(reverse("lancamento_editar", args=[segredo.pk])).status_code, 404)

    def test_sem_permissao_so_ve_compartilhado_em_que_participa(self):
        self.beto.pode_ver_familia = False
        self.beto.save()
        casa = self.lanc(self.ana, "200", "familiar")
        comp = self.lanc(self.ana, "90", "compartilhado", participantes=[self.ana, self.beto])
        vis = set(Lancamento.objects.visiveis_para(self.beto))
        self.assertNotIn(casa, vis)
        self.assertIn(comp, vis)

    def test_visao_familia_bloqueada_sem_permissao(self):
        self.beto.pode_ver_familia = False
        self.beto.save()
        self.lanc(self.ana, "777", "familiar")
        self.client.force_login(self.beto.usuario)
        r = self.client.get(reverse("painel") + "?visao=familia")
        self.assertNotContains(r, "777,00")

    def test_outra_familia_isolada(self):
        outro = sv.criar_familia_para(usuario("zeca@x.com", "Zeca"))
        l = Lancamento.objects.create(familia=outro.familia, autor=outro, responsavel=outro, valor=10, escopo="familiar")
        self.client.force_login(self.ana.usuario)
        self.assertEqual(self.client.get(reverse("lancamento_editar", args=[l.pk])).status_code, 404)
        self.assertNotIn(l, Lancamento.objects.visiveis_para(self.ana))

    def test_conta_bancaria_pessoal_privada(self):
        c = ContaFinanceira.objects.create(familia=self.fam, dono=self.beto, nome="Meu banco", escopo="pessoal", saldo_informado=D("500"))
        self.assertFalse(c.visivel_para(self.ana))
        r = sv.resumo_mes(self.ana, self.mes, sv.FAMILIA)
        self.assertIsNone(r.saldo_informado)

    def test_familiar_nao_administra(self):
        self.client.force_login(self.beto.usuario)
        self.client.post(reverse("convite_criar"), {"papel": "admin"})
        self.assertFalse(Convite.objects.filter(criado_por=self.beto).exists())
        self.assertEqual(self.client.get(reverse("categorias")).status_code, 302)
        self.client.post(reverse("orcamento_salvar"), {"alvo": "familia", "limite": "100"})
        self.assertFalse(Orcamento.objects.exists())


# ---------------------------------------------------------------- regras financeiras (seção 6 e 7)

class SaldoTests(Base):
    def test_composicao_do_quanto_podemos_gastar(self):
        self.lanc(self.ana, "5000", "familiar", "receita", self.sal)
        self.lanc(self.ana, "1200", "familiar", cat=self.merc)
        self.conta("300", dia=self.mes.ultimo_dia.day)  # ainda não paga
        r = sv.resumo_mes(self.ana, self.mes, sv.FAMILIA)
        self.assertEqual(r.receitas_recebidas, D("5000"))
        self.assertEqual(r.despesas_pagas, D("1200"))
        self.assertEqual(r.saldo_calculado, D("3800"))
        self.assertEqual(r.a_pagar, D("300"))
        self.assertEqual(r.disponivel, D("3500"))

    def test_pendente_nao_entra_no_realizado_mas_entra_na_projecao(self):
        self.lanc(self.ana, "1000", "familiar", "receita")
        self.lanc(self.ana, "250", "familiar", pago=False, vencimento=self.mes.ultimo_dia)
        r = sv.resumo_mes(self.ana, self.mes, sv.FAMILIA)
        self.assertEqual(r.despesas_pagas, D("0"))
        self.assertEqual(r.saldo_calculado, D("1000"))
        self.assertEqual(r.a_pagar, D("250"))
        self.assertEqual(r.disponivel, D("750"))

    def test_pagar_conta_nao_soma_duas_vezes(self):
        self.lanc(self.ana, "1000", "familiar", "receita")
        c = self.conta("100", dia=self.mes.ultimo_dia.day)
        sv.garantir_ocorrencias(self.fam)
        antes = sv.resumo_mes(self.ana, self.mes, sv.FAMILIA)
        self.assertEqual(antes.disponivel, D("900"))
        oc = c.ocorrencias.get(competencia=self.mes.primeiro_dia)
        sv.pagar_ocorrencia(self.ana, oc, D("105.30"), self.hoje)
        depois = sv.resumo_mes(self.ana, self.mes, sv.FAMILIA)
        self.assertEqual(depois.a_pagar, D("0"))            # saiu dos compromissos
        self.assertEqual(depois.despesas_pagas, D("105.30"))  # entrou uma única vez, com o valor real
        self.assertEqual(depois.disponivel, D("894.70"))
        with self.assertRaises(sv.ErroFinanceiro):            # pagar de novo é bloqueado
            sv.pagar_ocorrencia(self.ana, oc, D("105.30"), self.hoje)
        self.assertEqual(Lancamento.objects.filter(ocorrencia=oc).count(), 1)

    def test_pagamento_duplo_pela_tela_bloqueado(self):
        c = self.conta("100", dia=self.mes.ultimo_dia.day)
        sv.garantir_ocorrencias(self.fam)
        oc = c.ocorrencias.first()
        self.client.force_login(self.ana.usuario)
        dados = {"valor": "100,00", "data": self.hoje.isoformat(), "responsavel": self.ana.pk}
        self.client.post(reverse("ocorrencia_pagar", args=[oc.pk]), dados)
        self.client.post(reverse("ocorrencia_pagar", args=[oc.pk]), dados)
        self.assertEqual(Lancamento.objects.filter(conta_fixa=c).count(), 1)

    def test_cartao_conta_no_orcamento_na_compra_e_no_saldo_no_pagamento(self):
        cartao = ContaFinanceira.objects.create(familia=self.fam, dono=self.ana, nome="Visa", tipo="cartao", dia_vencimento_fatura=10)
        venc = self.mes.proximo.primeiro_dia.replace(day=10)
        compra = self.lanc(self.ana, "600", "familiar", cat=self.lazer, forma_pagamento="credito",
                           conta_financeira=cartao, pago=False, vencimento=venc)
        Orcamento.objects.create(familia=self.fam, categoria=self.lazer, limite=D("1000"))
        r = sv.resumo_mes(self.ana, self.mes, sv.FAMILIA)
        self.assertEqual(r.despesas_mes, D("600"))        # orçamento/competência: mês da compra
        self.assertEqual(r.despesas_pagas, D("0"))        # saldo: ainda não saiu
        self.assertEqual(r.a_pagar, D("0"))               # vence no mês seguinte
        self.assertEqual(r.cartao_proximos_meses, D("600"))
        orc = sv.orcamentos_com_uso(self.ana, self.mes, sv.FAMILIA, r)
        self.assertEqual(orc[0]["usado"], D("600"))
        prox = sv.resumo_mes(self.ana, self.mes.proximo, sv.FAMILIA)
        self.assertEqual(prox.a_pagar, D("600"))          # aparece como compromisso no vencimento
        self.assertEqual(prox.despesas_mes, D("0"))       # sem contar de novo no orçamento
        sv.quitar_lancamento(self.ana, compra, venc)
        prox = sv.resumo_mes(self.ana, self.mes.proximo, sv.FAMILIA)
        self.assertEqual(prox.despesas_pagas, D("600"))
        self.assertEqual(prox.a_pagar, D("0"))
        self.assertEqual(Lancamento.objects.count(), 1)   # nenhum lançamento novo

    def test_compartilhado_nao_duplica_no_orcamento_familiar(self):
        self.lanc(self.ana, "300", "compartilhado", cat=self.lazer, participantes=[self.ana, self.beto])
        Orcamento.objects.create(familia=self.fam, categoria=self.lazer, limite=D("1000"))
        fam = sv.resumo_mes(self.ana, self.mes, sv.FAMILIA)
        self.assertEqual(fam.despesas_mes, D("300"))
        self.assertEqual(sv.orcamentos_com_uso(self.ana, self.mes, sv.FAMILIA, fam)[0]["usado"], D("300"))
        self.assertEqual(sum(i["total"] for i in fam.por_integrante), D("300"))
        self.assertEqual(sv.resumo_mes(self.ana, self.mes).despesas_mes, D("150"))
        self.assertEqual(sv.resumo_mes(self.beto, self.mes).despesas_mes, D("150"))

    def test_receita_prevista_nao_entra_no_disponivel(self):
        self.lanc(self.ana, "800", "familiar", "receita", pago=False, vencimento=self.mes.ultimo_dia)
        r = sv.resumo_mes(self.ana, self.mes, sv.FAMILIA)
        self.assertEqual(r.receitas_recebidas, D("0"))
        self.assertEqual(r.a_receber, D("800"))
        self.assertEqual(r.disponivel, D("0"))

    def test_saldo_informado_separado_do_calculado(self):
        ContaFinanceira.objects.create(familia=self.fam, dono=self.ana, nome="Banco", escopo="familiar",
                                       saldo_informado=D("2500"), saldo_em=self.hoje)
        self.lanc(self.ana, "1000", "familiar", "receita")
        r = sv.resumo_mes(self.ana, self.mes, sv.FAMILIA)
        self.assertEqual(r.saldo_informado, D("2500"))
        self.assertEqual(r.saldo_calculado, D("1000"))

    def test_vencidas_separadas(self):
        if self.hoje.day == 1:
            self.skipTest("Sem dia anterior neste mês")
        c = self.conta("90", dia=1)
        sv.garantir_ocorrencias(self.fam)
        r = sv.resumo_mes(self.ana, self.mes, sv.FAMILIA)
        self.assertEqual(r.a_pagar_vencido, D("90"))
        self.assertEqual(r.qtd_vencidas, 1)
        self.assertTrue(c.ocorrencias.exists())

    def test_vencida_de_mes_anterior_continua_na_projecao(self):
        anterior = self.mes.anterior
        self.conta("70", dia=5, inicio=anterior.primeiro_dia, freq=12)
        sv.garantir_ocorrencias(self.fam)
        r = sv.resumo_mes(self.ana, self.mes, sv.FAMILIA)
        self.assertEqual(r.a_pagar, D("70"))
        self.assertEqual(r.qtd_vencidas, 1)

    def test_datas_separadas(self):
        compra = self.mes.primeiro_dia
        l = self.lanc(self.ana, "50", pago=False, vencimento=self.mes.ultimo_dia, data=compra)
        self.assertIsNone(l.data_pagamento)
        sv.quitar_lancamento(self.ana, l, self.hoje)
        l.refresh_from_db()
        self.assertEqual((l.data, l.vencimento, l.data_pagamento), (compra, self.mes.ultimo_dia, self.hoje))


class OcorrenciasTests(Base):
    def test_gera_sem_duplicar(self):
        c = self.conta("100", inicio=self.mes.somar(-2).primeiro_dia)
        for _ in range(3):
            sv.garantir_ocorrencias(self.fam)
        comps = list(c.ocorrencias.values_list("competencia", flat=True))
        self.assertEqual(len(comps), len(set(comps)))
        self.assertEqual(len(comps), 5)  # 2 atrás + atual + 2 à frente

    def test_frequencia_bimestral(self):
        c = self.conta("100", freq=2, inicio=self.mes.primeiro_dia)
        sv.garantir_ocorrencias(self.fam, self.mes.somar(5))
        meses = [sv.Mes.de_data(d) for d in c.ocorrencias.values_list("competencia", flat=True)]
        self.assertEqual(meses, [self.mes, self.mes.somar(2), self.mes.somar(4)])

    def test_vencimento_em_mes_curto(self):
        self.assertEqual(ContaFixa(dia_vencimento=31).vencimento_em(2026, 2), date(2026, 2, 28))

    def test_editar_valor_atualiza_so_futuras_nao_pagas(self):
        c = self.conta("100", dia=self.mes.ultimo_dia.day)
        sv.garantir_ocorrencias(self.fam)
        atual = c.ocorrencias.get(competencia=self.mes.primeiro_dia)
        sv.pagar_ocorrencia(self.ana, atual, D("100"), self.hoje)
        c.valor = D("150")
        c.save()
        sv.atualizar_ocorrencias_futuras(c)
        atual.refresh_from_db()
        self.assertEqual(atual.valor_previsto, D("100"))
        self.assertEqual(c.ocorrencias.get(competencia=self.mes.proximo.primeiro_dia).valor_previsto, D("150"))

    def test_desfazer_pagamento(self):
        c = self.conta("100", dia=self.mes.ultimo_dia.day)
        sv.garantir_ocorrencias(self.fam)
        oc = c.ocorrencias.first()
        sv.pagar_ocorrencia(self.ana, oc, D("100"), self.hoje)
        self.client.force_login(self.ana.usuario)
        self.client.post(reverse("ocorrencia_desfazer", args=[oc.pk]))
        oc.refresh_from_db()
        self.assertFalse(oc.pago)
        self.assertEqual(sv.resumo_mes(self.ana, self.mes, sv.FAMILIA).a_pagar, D("100"))


class OrcamentoTests(Base):
    def test_alertas_80_e_100(self):
        Orcamento.objects.create(familia=self.fam, dono=self.ana, categoria=self.merc, limite=D("200"))
        Orcamento.objects.create(familia=self.fam, dono=self.ana, categoria=self.lazer, limite=D("100"))
        self.lanc(self.ana, "160", cat=self.merc)
        self.lanc(self.ana, "100", cat=self.lazer)
        itens = {i["nome"]: i for i in sv.orcamentos_com_uso(self.ana, self.mes)}
        self.assertEqual((itens["Supermercado"]["pct"], itens["Supermercado"]["nivel"]), (80, "alerta"))
        self.assertEqual((itens["Lazer"]["pct"], itens["Lazer"]["nivel"], itens["Lazer"]["aviso"]), (100, "estourado", "Limite atingido"))
        self.assertEqual(itens["Supermercado"]["restante"], D("40"))


# ---------------------------------------------------------------- formulários e fluxos

class FluxoTests(Base):
    def test_cadastro_cria_familia_e_categorias(self):
        r = self.client.post(reverse("cadastro"), {
            "first_name": "Carla", "email": "Carla@X.com", "nome_familia": "Casa da Carla",
            "password1": "umasenha-boa-9", "password2": "umasenha-boa-9"})
        self.assertRedirects(r, reverse("painel"))
        m = Membro.objects.get(usuario__username="carla@x.com")
        self.assertTrue(m.is_admin)
        nomes = set(m.familia.categorias.values_list("nome", flat=True))
        self.assertTrue({"Supermercado", "Compras pessoais", "Viagens", "Reembolsos"} <= nomes)
        self.assertFalse(m.usuario.password.startswith("umasenha"))  # senha nunca em texto puro

    def test_cadastro_com_convite(self):
        c = Convite.objects.create(familia=self.fam, criado_por=self.ana)
        self.client.post(reverse("cadastro"), {"first_name": "Duda", "email": "duda@x.com", "convite": c.codigo,
                                               "password1": "umasenha-boa-9", "password2": "umasenha-boa-9"})
        self.assertEqual(Membro.objects.get(usuario__username="duda@x.com").familia, self.fam)
        c.refresh_from_db()
        self.assertFalse(c.valido)

    def test_login_e_bloqueio(self):
        url = reverse("login")
        for _ in range(5):
            self.client.post(url, {"username": "ana@x.com", "password": "errada"})
        r = self.client.post(url, {"username": "ana@x.com", "password": "senha-forte-123"})
        self.assertContains(r, "Muitas tentativas")
        cache.clear()
        r = self.client.post(url, {"username": "ANA@x.com", "password": "senha-forte-123"})
        self.assertRedirects(r, reverse("painel"))

    def _novo(self, **extra):
        dados = {"tipo": "despesa", "valor": "1.234,50", "data": self.hoje.isoformat(), "escopo": "pessoal",
                 "descricao": "Geladeira", "pago": "on"}
        dados.update(extra)
        return self.client.post(reverse("lancamento_novo"), dados)

    def test_lancamento_com_todos_os_campos(self):
        conta = ContaFinanceira.objects.create(familia=self.fam, dono=self.beto, nome="Caixa")
        self.client.force_login(self.beto.usuario)
        r = self._novo(escopo="familiar", responsavel=self.ana.pk, forma_pagamento="pix", conta_financeira=conta.pk,
                       categoria=self.merc.pk, observacao="obs")
        self.assertEqual(r.status_code, 302)
        l = Lancamento.objects.get()
        self.assertEqual((l.valor, l.autor, l.responsavel, l.forma_pagamento, l.conta_financeira, l.pago),
                         (D("1234.50"), self.beto, self.ana, "pix", conta, True))
        self.assertEqual(l.data_pagamento, self.hoje)
        self.assertTrue(Historico.objects.filter(objeto="lancamento", objeto_id=l.pk, acao="criou").exists())

    def test_aviso_de_duplicidade(self):
        self.client.force_login(self.beto.usuario)
        self._novo()
        r = self._novo()
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Já existe um lançamento igual")
        self.assertEqual(Lancamento.objects.count(), 1)
        self._novo(confirmar_duplicado="1")  # o usuário confirma que é outro
        self.assertEqual(Lancamento.objects.count(), 2)

    def test_pendente_exige_vencimento_e_cartao_sugere(self):
        self.client.force_login(self.ana.usuario)
        r = self._novo(pago="")
        self.assertContains(r, "Informe quando vence")
        cartao = ContaFinanceira.objects.create(familia=self.fam, dono=self.ana, nome="Visa", tipo="cartao", dia_vencimento_fatura=10)
        self._novo(pago="", conta_financeira=cartao.pk, descricao="Tênis")
        l = Lancamento.objects.get(descricao="Tênis")
        self.assertFalse(l.pago)
        self.assertEqual(l.forma_pagamento, "credito")
        self.assertEqual(l.vencimento.day, 10)
        self.assertGreater(l.vencimento, l.data)

    def test_correcao_registra_historico(self):
        self.client.force_login(self.ana.usuario)
        self._novo()
        l = Lancamento.objects.get()
        self.client.post(reverse("lancamento_editar", args=[l.pk]), {
            "tipo": "despesa", "valor": "1.300,00", "data": (self.hoje - timedelta(days=0)).isoformat(),
            "escopo": "pessoal", "descricao": "Geladeira", "pago": "on"})
        l.refresh_from_db()
        self.assertEqual(l.valor, D("1300"))
        h = Historico.objects.get(objeto_id=l.pk, acao="alterou")
        self.assertIn("R$ 1.234,50 → R$ 1.300,00", h.detalhes)

    def test_sem_permissao_nao_lanca_para_familia(self):
        self.beto.pode_lancar_familia = False
        self.beto.save()
        self.client.force_login(self.beto.usuario)
        self.assertEqual(self._novo(escopo="familiar").status_code, 200)
        self.assertFalse(Lancamento.objects.exists())

    def test_sair_da_familia_leva_so_pessoais(self):
        p = self.lanc(self.beto, "10", "pessoal", cat=self.merc)
        f = self.lanc(self.beto, "20", "familiar")
        sv.sair_da_familia(self.beto)
        p.refresh_from_db(); f.refresh_from_db(); self.beto.refresh_from_db()
        self.assertEqual(p.familia, self.beto.familia)
        self.assertEqual(p.categoria.nome, "Supermercado")
        self.assertEqual((f.familia, f.autor), (self.fam, self.ana))

    def test_excluir_conta(self):
        p = self.lanc(self.beto, "10", "pessoal")
        f = self.lanc(self.beto, "20", "familiar")
        self.client.force_login(self.beto.usuario)
        self.client.post(reverse("excluir_conta"), {"senha": "senha-forte-123", "confirmo": "on"})
        self.assertFalse(User.objects.filter(username="beto@x.com").exists())
        self.assertFalse(Lancamento.objects.filter(pk=p.pk).exists())
        f.refresh_from_db()
        self.assertEqual(f.responsavel, self.ana)

    def test_ultimo_admin_nao_rebaixa(self):
        self.client.force_login(self.ana.usuario)
        self.client.post(reverse("membro_editar", args=[self.ana.pk]), {"papel": "familiar"})
        self.ana.refresh_from_db()
        self.assertTrue(self.ana.is_admin)

    def test_demo_carrega_identifica_e_remove(self):
        real = self.lanc(self.ana, "42", "familiar")
        self.client.force_login(self.ana.usuario)
        self.client.post(reverse("demo_carregar"))
        self.assertFalse(Lancamento.objects.filter(demo=True).exists())  # recusado: família já tem dados
        real.delete()
        self.client.post(reverse("demo_carregar"))
        self.assertTrue(Lancamento.objects.filter(demo=True).exists())
        self.assertContains(self.client.get(reverse("painel")), "dados fictícios")
        real = self.lanc(self.ana, "42", "familiar")
        self.client.post(reverse("demo_remover"))
        self.assertFalse(Lancamento.objects.filter(demo=True).exists())
        self.assertFalse(ContaFixa.objects.filter(demo=True).exists())
        self.assertTrue(Lancamento.objects.filter(pk=real.pk).exists())

    def test_paginas_e_exportacoes(self):
        self.client.force_login(self.ana.usuario)
        self.client.post(reverse("demo_carregar"))
        for nome in ["painel", "lancamentos", "lancamento_novo", "contas", "conta_nova", "orcamento", "relatorios",
                     "familia", "categorias", "categoria_nova", "perfil", "carteiras", "carteira_nova", "manifest",
                     "sw", "password_change", "excluir_conta", "exportar_meus_dados"]:
            self.assertEqual(self.client.get(reverse(nome)).status_code, 200, nome)
        for v in ("pessoal", "familia"):
            self.assertEqual(self.client.get(reverse("painel") + f"?visao={v}").status_code, 200)
            self.assertEqual(self.client.get(reverse("relatorios") + f"?visao={v}&mes=0").status_code, 200)
        r = self.client.get(reverse("exportar", args=["xlsx"]) + f"?ano={self.hoje.year}")
        self.assertEqual(r["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        r = self.client.get(reverse("exportar", args=["csv"]) + f"?ano={self.hoje.year}&mes={self.hoje.month}")
        self.assertIn("Data da compra", r.content.decode("utf-8-sig"))
        oc = OcorrenciaConta.objects.filter(pagamento__isnull=True).first()
        self.assertEqual(self.client.get(reverse("ocorrencia_pagar", args=[oc.pk])).status_code, 200)


class RelatorioTests(Base):
    def test_filtros_e_integrante(self):
        self.lanc(self.ana, "100", "familiar", cat=self.merc)
        self.lanc(self.beto, "60", "familiar", cat=self.lazer)
        self.lanc(self.ana, "90", "compartilhado", cat=self.lazer, participantes=[self.ana, self.beto])
        self.client.force_login(self.ana.usuario)
        base = reverse("relatorios") + f"?visao=familia&ano={self.hoje.year}&mes={self.hoje.month}"
        r = self.client.get(base)
        self.assertEqual(r.context["total_despesas"], D("250"))
        self.assertEqual(dict(r.context["por_integrante"]), {"Ana": D("145"), "Beto": D("105")})
        r = self.client.get(base + f"&integrante={self.beto.pk}")
        self.assertEqual(r.context["total_despesas"], D("105"))
        r = self.client.get(base + f"&categoria={self.lazer.pk}")
        self.assertEqual(r.context["total_despesas"], D("150"))


@override_settings(DEBUG=False)
class SegurancaTests(Base):
    def test_paginas_exigem_login(self):
        for nome in ["painel", "lancamentos", "contas", "relatorios", "familia", "carteiras"]:
            r = self.client.get(reverse(nome))
            self.assertEqual(r.status_code, 302)
            self.assertIn(reverse("login"), r["Location"])


class FormularioPadraoTests(Base):
    """Os formulários novos já vêm com a data de hoje (lançamento rápido sem mexer na data)."""

    def test_datas_preenchidas(self):
        self.client.force_login(self.ana.usuario)
        hoje = self.hoje.isoformat()
        self.assertContains(self.client.get(reverse("lancamento_novo")), f'value="{hoje}"')
        self.assertContains(self.client.get(reverse("conta_nova")), f'value="{hoje}"')
