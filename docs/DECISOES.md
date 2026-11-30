# Decisões técnicas e regras do Família em Conta

Documento das seções 11 e 13 do escopo: arquitetura, banco de dados, fluxo de navegação, regras financeiras e telas.

## 1. Arquitetura (decisão aprovada pela usuária)

| Opção avaliada | Por que (não) foi escolhida |
|---|---|
| **Django 5.2 (servidor) + HTML/CSS/JS leve + PWA** ✅ | Um único código para manter. Autenticação, senhas com hash (PBKDF2), proteção contra CSRF e clickjacking já vêm prontas. Toda checagem de permissão roda no servidor, onde o navegador não consegue contornar. Hospedagem gratuita com banco permanente. É a mesma tecnologia do Diário de Ocorrências. |
| React + TypeScript + Supabase | Sugestão do escopo. Exigiria manter frontend, banco e regras de segurança em SQL (RLS) separados, e o plano gratuito do Supabase pausa projetos inativos. Ficou como possível evolução, não como necessidade. |

- **Banco relacional:** SQLite (padrão, um arquivo, backup simples) ou PostgreSQL (basta definir `DATABASE_URL`). O código é o mesmo nos dois.
- **"Segurança no banco" (seção 8):** em vez de RLS, todo acesso passa por funções que filtram pela família e pela permissão do usuário (`Lancamento.objects.visiveis_para`, `lancamentos_da_visao`, `visivel_para`, `pode_editar`). O navegador nunca recebe credenciais do banco nem dados que o usuário não possa ver.
- **Dinheiro:** sempre `Decimal` com 2 casas (`DecimalField`), nunca `float`. Divisões em centavos inteiros: R$ 100,00 / 3 = 33,34 + 33,33 + 33,33.
- **Preparado para o futuro (seção 10):** `ContaFinanceira` já tem tipo cartão e dia da fatura; `Lancamento` já separa compra, vencimento e pagamento, o que viabiliza fechamento de fatura e parcelamento sem refazer o modelo.

## 2. Banco de dados

```
Familia ─┬─ Membro (usuário, papel admin/familiar, 4 permissões)
         ├─ Categoria (receita/despesa, emoji, cor, ativa)
         ├─ ContaFinanceira (conta corrente, poupança, carteira, cartão; dono; pessoal/familiar; saldo INFORMADO)
         ├─ Lancamento (tipo, valor, data da compra, vencimento, data do pagamento, pago?,
         │              escopo pessoal/familiar/compartilhado, autor, responsável, participantes,
         │              forma de pagamento, conta/cartão, observação, demo?)
         ├─ ContaFixa (descrição, valor previsto, dia, frequência, categoria, responsável, tipo, início/fim)
         │     └─ OcorrenciaConta (1 por conta e mês: UNIQUE(conta, competência))
         │           └─ pagamento: Lancamento (1:1 → impossível pagar duas vezes)
         ├─ Orcamento (limite mensal; dono vazio = familiar; categoria vazia = teto geral)
         ├─ Convite (link de uso único, 7 dias)
         └─ Historico (quem, quando, o quê, campos alterados "antes → depois")
```

## 3. Regras financeiras

| Regra (seção) | Como foi implementada |
|---|---|
| Quanto ainda podemos gastar (6) | Receitas **recebidas** no mês − despesas **pagas** no mês − compromissos **não pagos** até o fim do mês (contas fixas e compras pendentes, incluindo vencidas de meses anteriores). |
| Três saldos distintos (6) | **Saldo em contas (informado):** digitado pela pessoa, com data. **Saldo calculado:** recebido − pago. **Saldo projetado:** calculado − compromissos. Cada um tem rótulo próprio e o painel explica a conta. |
| Receitas previstas | Não entram no "podemos gastar" (abordagem conservadora). Aparecem como "a receber". |
| Não somar duas vezes (7) | Pagar uma conta fixa cria **um** lançamento ligado 1:1 à ocorrência. Quitar uma compra pendente apenas muda o mesmo lançamento de "a pagar" para "pago". |
| Pendente fora do realizado (7) | O saldo realizado usa apenas `pago=True` pela `data_pagamento`. |
| Cartão de crédito (7, decisão aprovada) | Conta no **orçamento na data da compra** e no **saldo na data do pagamento**. Até lá, é compromisso no mês do vencimento da fatura. |
| Compartilhado sem duplicar (7) | Na visão família conta o valor total uma vez. Na visão pessoal, cada um vê sua parte. "Por integrante" divide o valor entre os participantes. |
| Evitar duplicidade (7) | Aviso ao salvar um lançamento igual (tipo, valor, data e descrição/categoria): o usuário precisa confirmar. O botão é bloqueado contra toque duplo. As ocorrências têm restrição única no banco. |
| Correção e histórico (7) | Editar valor e datas é livre (autor ou admin, se não for pessoal). Cada criação, edição, exclusão e pagamento vai para o `Historico`, com "antes → depois". |
| Datas separadas (7) | Data da compra (orçamento), vencimento (projeção), data do pagamento (saldo). |
| Ocorrências recorrentes (5.4) | Geradas automaticamente de 3 meses atrás até 2 meses à frente (ou até o mês consultado), de forma idempotente. Frequências: mensal, bimestral, trimestral, semestral e anual. Editar a conta ajusta só as futuras não pagas. |
| Orçamento (5.5) | Calculado pela data da compra. Alertas em 80% ("Atenção") e 100% ("Limite atingido"/"ultrapassado"). |

## 4. Privacidade e permissões

- **Pessoal:** só o autor vê. O administrador também não vê.
- **Familiar e compartilhado:** visíveis para quem tem "vê lançamentos familiares". Sem essa permissão, a pessoa vê apenas os compartilhados de que participa.
- **Administrador:** gerencia grupo, convites, permissões, categorias, orçamento familiar e dados de exemplo; edita lançamentos familiares de outros.
- **Familiar:** registra receitas e despesas (familiares, se tiver permissão), consulta o que é compartilhado, orçamento e contas conforme as permissões.

## 5. Fluxo de navegação

```
Entrar / Criar conta ──(link de convite)──► Painel (Eu | Família, seletor de mês)
  │   botão "Lançamento rápido" / ＋ ──► Novo lançamento ──► volta ao painel
  ├─ Extrato (lançamentos, filtros, editar/excluir, histórico, "marcar como pago")
  ├─ Contas fixas (vencimentos do mês: pendente / vencida / paga → Pagar / Desfazer)
  └─ Mais ▸ Orçamento · Relatórios (filtros, Excel/CSV) · Bancos e cartões ·
            Família (membros, permissões, convites, exemplos, histórico) · Categorias · Perfil
```
