# Família em Conta

Aplicação web de controle financeiro pessoal e familiar. Funciona no navegador do celular e do computador, pode ser instalada na tela inicial (PWA) e não depende de nenhuma plataforma de IA.

As decisões técnicas e as regras financeiras estão em [`docs/DECISOES.md`](docs/DECISOES.md).

## Tecnologias

- **Python 3.11+ / Django 5.2**: servidor, autenticação, permissões, cálculos
- **SQLite** (padrão) ou **PostgreSQL** (via `DATABASE_URL`)
- HTML + CSS próprio (responsivo, modo escuro) + JavaScript leve; **Chart.js 4.4.1** incluído no projeto
- **WhiteNoise** (arquivos estáticos), **Gunicorn** (produção), **openpyxl** (exportação Excel)
- PWA: manifest + service worker (instalável, tela "sem conexão")

## Estrutura do projeto

```
config/                 configurações (settings.py lê variáveis de ambiente)
financas/
  models.py             banco de dados (família, membros, lançamentos, contas, orçamento, histórico…)
  servicos.py           regras financeiras e cálculos (saldos, projeção, orçamento, ocorrências)
  views.py / urls.py    telas e rotas
  forms.py              formulários e validação no servidor (valores 1.234,56)
  forms_auth.py         login por e-mail com bloqueio após 5 tentativas
  demo.py               dados fictícios (marcados e removíveis)
  management/commands/  dados_demo, backup
  tests.py              43 testes automáticos
templates/              telas (HTML)
static/                 CSS, JS, ícones, Chart.js
testes_e2e/             teste com vários dispositivos (Playwright)
docs/DECISOES.md        arquitetura, banco, regras, fluxo
```

## Executar localmente

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

Acesse http://127.0.0.1:8000 e clique em **Criar conta**. Para usar o celular na mesma rede Wi-Fi: `python manage.py runserver 0.0.0.0:8000`, adicione o IP do computador em `DJANGO_ALLOWED_HOSTS` e acesse `http://IP-DO-COMPUTADOR:8000`. A instalação como app no celular exige HTTPS, ou seja, o app hospedado.

## Configuração do banco de dados

- **SQLite (padrão):** nada a configurar. O banco fica em `db.sqlite3`.
- **PostgreSQL:** crie um banco vazio e defina `DATABASE_URL=postgres://usuario:senha@servidor:5432/nome`. Depois rode `python manage.py migrate`.
- **Backup:** `python manage.py backup` gera `backups/familia-em-conta-AAAAMMDD-HHMM.json` e mantém os 30 mais recentes. Agende diariamente no servidor (por exemplo, "Scheduled task" no PythonAnywhere). Com SQLite, copiar o arquivo `db.sqlite3` também funciona.
- **Recuperar um backup:** em um banco novo e vazio, rode `python manage.py migrate` e depois `python manage.py loaddata backups/ARQUIVO.json`.

## Hospedagem

Variáveis de ambiente obrigatórias em produção (nunca coloque no código):

| Variável | Valor |
|---|---|
| `DJANGO_DEBUG` | `0` |
| `DJANGO_SECRET_KEY` | texto aleatório longo: `python -c "import secrets; print(secrets.token_urlsafe(50))"` |
| `DJANGO_ALLOWED_HOSTS` | domínio, ex.: `seunome.pythonanywhere.com` |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | `https://seunome.pythonanywhere.com` |
| `DATABASE_URL` | opcional (PostgreSQL) |

Comandos de implantação:

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py check --deploy
```

**Opção sem custo sugerida: PythonAnywhere** (plano gratuito com Django + SQLite persistente):
1. Crie a conta e, em *Consoles*, abra um Bash. Envie o projeto (`git clone` ou upload) e crie o virtualenv com `pip install -r requirements.txt`.
2. Em *Web*, crie um *Web app* com **Manual configuration**, aponte o virtualenv e edite o arquivo WSGI para definir as variáveis acima (`os.environ[...] = ...`) e carregar `config.wsgi`.
3. Em *Static files*, mapeie `/static/` para a pasta `staticfiles/` do projeto.
4. Rode `migrate` e `collectstatic` e recarregue o app. O endereço já vem com HTTPS.

Confira as condições atuais do plano gratuito antes de escolher (por exemplo, a renovação periódica). Em qualquer outro servidor Python, use `gunicorn config.wsgi` atrás de HTTPS.

## Primeiro administrador

A primeira pessoa que cria conta e informa o nome do grupo vira **administradora** dessa família. Depois, em **Família → Convidar familiar**, ela gera um link (uso único, 7 dias) e envia para cada pessoa. Quem abre o link cria a conta já dentro da família.

O painel técnico `/admin/` é opcional e serve só para suporte: `python manage.py createsuperuser`.

## Dados de demonstração

- Em uma família ainda sem lançamentos, o administrador pode usar **Família → Carregar dados de exemplo**.
- Tudo aparece com o selo **exemplo** e um aviso no painel, e sai com **Remover dados de exemplo**, sem tocar nos dados reais.
- `python manage.py dados_demo` cria uma família de demonstração separada (`maria@demo.com` / `joao@demo.com`, senha `demo-familia-2026`). Não use em produção.

## Testes

```bash
python manage.py test financas
```

43 testes: privacidade, permissões, cálculos dos três saldos, pagamento sem duplicar, cartão, compartilhado, ocorrências, orçamento 80%/100%, histórico, duplicidade, bloqueio de login, exclusão de conta, demonstração, exportações.

**Teste com vários dispositivos** (requer Node + Playwright e um banco **vazio**):

```bash
python manage.py runserver
```
```bash
node testes_e2e/multi_dispositivo.js
```

Ele cria a família no "computador", aceita o convite num "iPhone", lança uma despesa no celular e confere no computador o painel, os saldos e os relatórios. Depois entra em um "Android" e confere que os dados persistem após sair e entrar, corrige um valor, verifica a privacidade, paga uma conta e confere a exportação. São 22 verificações com valores exatos.

## Checklist de testes manuais

- [ ] Criar conta e grupo familiar no computador
- [ ] Gerar convite e aceitar pelo celular de outra pessoa
- [ ] Registrar uma despesa pelo **Lançamento rápido** no celular e vê-la no computador
- [ ] Conferir no painel (visão Família): receitas, despesas, saldo calculado, contas pendentes e "quanto ainda podemos gastar"
- [ ] Abrir "Como este valor é calculado" e conferir a soma
- [ ] Informar o saldo do banco em **Bancos e cartões** e ver que ele aparece separado do saldo calculado
- [ ] Cadastrar conta fixa (mensal e anual), pagar com valor diferente do previsto, desfazer
- [ ] Compra no cartão: conferir que entra no orçamento do mês e só sai do saldo ao marcar como paga
- [ ] Despesa compartilhada: cada participante vê só a sua parte; a família vê o total uma vez
- [ ] Despesa pessoal de um membro **não** aparece para os outros nem para o administrador
- [ ] Orçamento: categoria em 80% (amarelo) e 100% (vermelho)
- [ ] Editar valor e data de um lançamento e ver o histórico
- [ ] Lançar duas vezes a mesma despesa e ver o aviso de duplicidade
- [ ] Relatórios com filtros (ano, mês, categoria, integrante, tipo, pessoal/familiar) e exportar Excel e CSV
- [ ] Sair, entrar em outro aparelho e encontrar tudo igual
- [ ] Instalar na tela inicial (Android: menu ⋮ → Instalar app; iPhone: Compartilhar → Adicionar à Tela de Início)

## Limitações conhecidas

- **Esqueci a senha:** não há envio de e-mail. O administrador gera uma senha provisória em Família → membro → *Gerar senha provisória*.
- **Cartão de crédito:** sem fechamento de fatura nem parcelamento (previstos para depois, seção 10). O vencimento da compra é sugerido pelo dia da fatura cadastrado no cartão.
- **Saldo bancário:** é apenas informado. Não há integração bancária nem importação de extratos (fora do escopo da primeira versão).
- **Sem conexão:** o app abre, mas exige internet para ver e registrar dados (não há fila offline).
- **Ocorrências de contas fixas:** geradas de 3 meses atrás até 2 meses à frente (ou até o mês consultado, no máximo 24 meses).
- **Bloqueio de login:** usa cache em arquivo; em uma hospedagem com vários servidores, configure um cache compartilhado.
- O **histórico** registra alterações feitas pelo app, não as feitas pelo painel técnico `/admin/`.
