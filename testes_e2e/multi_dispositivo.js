// Teste de ponta a ponta com vários dispositivos (sessões de navegador independentes).
const { chromium, devices } = require('playwright');
const BASE = process.env.BASE_URL || 'http://127.0.0.1:8000';
const OUT = process.argv[2] || '.';
let falhas = 0, passos = 0;
const ok = (cond, msg) => { passos++; console.log(`${cond ? '✅' : '❌'} ${msg}`); if (!cond) falhas++; };
const txt = async (p, sel) => (await p.locator(sel).first().innerText()).trim().replace(/ /g, ' ');

async function cadastrar(p, nome, email, familia) {
  await p.fill('#id_first_name', nome);
  await p.fill('#id_email', email);
  if (familia) await p.fill('#id_nome_familia', familia);
  await p.fill('#id_password1', 'SenhaForte!2026');
  await p.fill('#id_password2', 'SenhaForte!2026');
  await p.click('button:has-text("Criar conta")');
  await p.waitForURL(BASE + '/');
}
async function entrar(p, email) {
  await p.goto(BASE + '/entrar/');
  await p.fill('#id_username', email);
  await p.fill('#id_password', 'SenhaForte!2026');
  await p.click('button:has-text("Entrar")');
  await p.waitForURL(BASE + '/');
}
async function lancar(p, { tipo, valor, categoria, descricao, escopo }) {
  await p.goto(BASE + '/');
  // botão de lançamento rápido (no celular: botão do painel; no computador: menu lateral)
  const rapido = p.locator('a:has-text("Lançamento rápido"):visible, a:has-text("Novo lançamento"):visible').first();
  await rapido.click();
  await p.waitForSelector('#form-lancamento');
  await p.locator(`input[name=tipo][value=${tipo}]`).check({ force: true });
  await p.fill('#id_valor', valor);
  await p.locator(`.chips[data-tipo=${tipo}] label:has-text("${categoria}")`).click();
  await p.fill('#id_descricao', descricao);
  await p.locator(`input[name=escopo][value=${escopo}]`).check({ force: true });
  await p.click('button.botao-primario:has-text("Salvar")');
  await p.waitForURL(BASE + '/**');
}
async function painelFamilia(p) {
  await p.goto(BASE + '/?visao=familia');
  return {
    disponivel: await txt(p, '[data-teste=disponivel]'),
    receitas: await txt(p, '[data-teste=receitas]'),
    despesas: await txt(p, '[data-teste=despesas]'),
    saldo: await txt(p, '[data-teste=saldo-calculado]'),
    pendentes: await txt(p, '[data-teste=pendentes]'),
  };
}

(async () => {
  const b = await chromium.launch();
  const hoje = new Date();
  // Três dispositivos independentes: nada é compartilhado entre eles além do servidor.
  const pc = await b.newContext({ viewport: { width: 1366, height: 900 } });
  const iphone = await b.newContext({ ...devices['iPhone 13'] });
  const android = await b.newContext({ ...devices['Pixel 7'] });
  const pAna = await pc.newPage(), pBeto = await iphone.newPage();
  for (const p of [pAna, pBeto]) p.on('pageerror', (e) => ok(false, 'erro JS: ' + e.message));

  console.log('\n— 1. Computador: Ana cria a conta e a família');
  await pAna.goto(BASE + '/cadastro/');
  await cadastrar(pAna, 'Ana', 'ana@teste.com', 'Família Teste');
  ok((await pAna.content()).includes('Minhas finanças'), 'Ana entrou no painel');

  console.log('— 2. Ana gera convite; Beto aceita no iPhone');
  await pAna.goto(BASE + '/familia/');
  await pAna.click('button:has-text("Gerar link de convite")');
  const link = await pAna.locator('.codigo-convite input[readonly]').first().inputValue();
  ok(link.includes('/convite/'), 'link de convite gerado');
  await pBeto.goto(link.replace(/^https?:\/\/[^/]+/, BASE));
  await cadastrar(pBeto, 'Beto', 'beto@teste.com');
  await pBeto.goto(BASE + '/familia/');
  ok((await pBeto.content()).includes('Família Teste'), 'Beto está na Família Teste (iPhone)');

  console.log('— 3. Ana (computador): receita de 5.000,00 e conta fixa de 120,00 vencendo no fim do mês');
  await lancar(pAna, { tipo: 'receita', valor: '5.000,00', categoria: 'Salário', descricao: 'Salário', escopo: 'familiar' });
  await pAna.goto(BASE + '/contas/nova/');
  await pAna.fill('#id_nome', 'Internet');
  await pAna.fill('#id_valor', '120,00');
  await pAna.fill('#id_dia_vencimento', '31');
  await pAna.click('button:has-text("Salvar")');
  await pAna.waitForURL(BASE + '/contas/');

  console.log('— 4. Beto (iPhone): despesa familiar de 250,00 no Supermercado pelo lançamento rápido');
  await lancar(pBeto, { tipo: 'despesa', valor: '250,00', categoria: 'Supermercado', descricao: 'Compra do mês', escopo: 'familiar' });
  await pBeto.screenshot({ path: `${OUT}/e2e-1-iphone-apos-lancar.png` });

  console.log('— 5. Ana (computador) recarrega: a despesa do Beto aparece e os saldos batem');
  let v = await painelFamilia(pAna);
  ok(v.receitas === 'R$ 5.000,00', `receitas = ${v.receitas} (esperado R$ 5.000,00)`);
  ok(v.despesas === 'R$ 250,00', `despesas = ${v.despesas} (esperado R$ 250,00)`);
  ok(v.saldo === 'R$ 4.750,00', `saldo calculado = ${v.saldo} (esperado R$ 4.750,00)`);
  ok(v.pendentes === 'R$ 120,00', `contas pendentes = ${v.pendentes} (esperado R$ 120,00)`);
  ok(v.disponivel === 'R$ 4.630,00', `quanto ainda podemos gastar = ${v.disponivel} (esperado R$ 4.630,00)`);
  await pAna.screenshot({ path: `${OUT}/e2e-2-pc-painel.png`, fullPage: true });
  await pAna.goto(BASE + '/lancamentos/');
  ok((await pAna.content()).includes('Compra do mês'), 'lançamento do Beto aparece no extrato da Ana');
  await pAna.goto(`${BASE}/relatorios/?visao=familia&ano=${hoje.getFullYear()}&mes=${hoje.getMonth() + 1}`);
  let rel = await pAna.content();
  ok(rel.includes('🛒 Supermercado') && rel.includes('R$ 250,00'), 'relatório por categoria: Supermercado R$ 250,00');
  ok(/Beto<\/td><td class="num">100%<\/td><td class="num">R\$ 250,00/.test(rel), 'relatório por integrante: Beto R$ 250,00');

  console.log('— 6. Beto sai e entra de novo em OUTRO celular (Android): dados persistem; corrige o valor');
  await pBeto.goto(BASE + '/perfil/');
  await pBeto.click('form[action="/sair/"] button');
  await iphone.close();
  const pBeto2 = await android.newPage();
  pBeto2.on('pageerror', (e) => ok(false, 'erro JS: ' + e.message));
  await entrar(pBeto2, 'beto@teste.com');
  await pBeto2.goto(BASE + '/lancamentos/');
  ok((await pBeto2.content()).includes('Compra do mês'), 'Beto vê o lançamento no Android após novo login');
  await pBeto2.click('a.item:has-text("Compra do mês")');
  await pBeto2.fill('#id_valor', '260,00');
  await pBeto2.click('button.botao-primario:has-text("Salvar")');
  await pBeto2.waitForURL(BASE + '/lancamentos/**');

  console.log('— 7. Beto lança uma despesa PESSOAL de 50,00 (não pode aparecer para a Ana)');
  await lancar(pBeto2, { tipo: 'despesa', valor: '50,00', categoria: 'Lazer', descricao: 'Segredo do Beto', escopo: 'pessoal' });

  console.log('— 8. Ana (computador) confere a correção e a privacidade');
  v = await painelFamilia(pAna);
  ok(v.despesas === 'R$ 260,00', `despesas após correção = ${v.despesas} (esperado R$ 260,00)`);
  ok(v.disponivel === 'R$ 4.620,00', `disponível após correção = ${v.disponivel} (esperado R$ 4.620,00)`);
  await pAna.goto(BASE + '/lancamentos/');
  ok(!(await pAna.content()).includes('Segredo do Beto'), 'despesa pessoal do Beto NÃO aparece para a Ana');
  await pAna.goto(BASE + '/');
  ok(!(await pAna.content()).includes('Segredo do Beto'), 'nem no painel da Ana');

  console.log('— 9. Ana paga a Internet com valor real de 125,00');
  await pAna.goto(BASE + '/contas/');
  await pAna.click('a.botao-primario:has-text("Pagar")');
  await pAna.fill('#id_valor', '125,00');
  await pAna.click('button:has-text("Confirmar pagamento")');
  await pAna.waitForURL(BASE + '/contas/**');

  console.log('— 10. Beto (Android) vê o pagamento refletido');
  v = await painelFamilia(pBeto2);
  ok(v.pendentes === 'R$ 0,00', `contas pendentes = ${v.pendentes} (esperado R$ 0,00)`);
  ok(v.despesas === 'R$ 385,00', `despesas = ${v.despesas} (esperado R$ 385,00 = 260 + 125)`);
  ok(v.disponivel === 'R$ 4.615,00', `disponível = ${v.disponivel} (esperado R$ 4.615,00)`);
  await pBeto2.screenshot({ path: `${OUT}/e2e-3-android-painel.png`, fullPage: true });
  await pBeto2.goto(BASE + '/?visao=pessoal');
  const pessoal = await txt(pBeto2, '[data-teste=despesas]');
  ok(pessoal === 'R$ 310,00', `visão pessoal do Beto = ${pessoal} (esperado R$ 310,00 = 260 + 50)`);
  await pBeto2.goto(BASE + '/contas/');
  ok((await pBeto2.content()).includes('por Ana'), 'Beto vê que a Internet foi paga pela Ana');

  console.log('— 11. Exportação para Excel no Android');
  const [dl] = await Promise.all([
    pBeto2.waitForEvent('download'),
    pBeto2.evaluate((u) => { const a = document.createElement('a'); a.href = u; a.download = ''; document.body.appendChild(a); a.click(); },
      `/relatorios/exportar.xlsx?visao=familia&ano=${hoje.getFullYear()}&mes=${hoje.getMonth() + 1}`),
  ]);
  await dl.saveAs(`${OUT}/e2e-export.xlsx`);
  ok(dl.suggestedFilename().endsWith('.xlsx'), 'planilha Excel baixada: ' + dl.suggestedFilename());

  console.log(`\n${passos - falhas}/${passos} verificações OK`);
  await b.close();
  process.exit(falhas ? 1 : 0);
})().catch((e) => { console.error('ERRO:', e.message); process.exit(2); });
