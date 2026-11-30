/* Família em Conta — interações leves (sem dependências) */
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));

  // Avisos: fechar e sumir sozinhos
  $$(".aviso").forEach((a) => {
    $(".aviso-fechar", a)?.addEventListener("click", () => a.remove());
    if (!a.classList.contains("aviso-error")) setTimeout(() => a.remove(), 6000);
  });

  // Folha "Mais"
  $$("[data-abrir]").forEach((b) => b.addEventListener("click", () => { $("#" + b.dataset.abrir).hidden = false; }));
  $$(".folha").forEach((f) => $$("[data-fechar]", f).forEach((x) => x.addEventListener("click", () => { f.hidden = true; })));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") $$(".folha").forEach((f) => (f.hidden = true)); });

  // Confirmações
  $$("form[data-confirmar]").forEach((f) => f.addEventListener("submit", (e) => {
    if (!confirm(f.dataset.confirmar)) e.preventDefault();
  }));

  // Copiar / compartilhar link
  $$("[data-copiar]").forEach((b) => b.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(b.dataset.copiar);
      b.classList.add("botao-primario");
      setTimeout(() => b.classList.remove("botao-primario"), 1200);
    } catch { prompt("Copie o link:", b.dataset.copiar); }
  }));
  $$("[data-compartilhar]").forEach((b) => {
    if (!navigator.share) { b.hidden = true; return; }
    b.addEventListener("click", () => navigator.share({ title: "Família em Conta", text: b.dataset.texto, url: b.dataset.compartilhar }).catch(() => {}));
  });

  // Formulário de lançamento
  const form = $("#form-lancamento");
  if (form) {
    const tipoAtual = () => ($("input[name=tipo]:checked", form) || {}).value || "despesa";
    const escopoAtual = () => ($("input[name=escopo]:checked", form) || $("input[name=escopo]", form) || {}).value;
    const atualizar = () => {
      const t = tipoAtual();
      form.classList.toggle("tipo-receita", t === "receita");
      $$(".chips", form).forEach((c) => {
        const visivel = c.dataset.tipo === t;
        c.hidden = !visivel;
        if (!visivel) $$("input", c).forEach((i) => (i.checked = false));
      });
      const e = escopoAtual();
      const bloco = $("#bloco-participantes");
      if (bloco) bloco.hidden = e !== "compartilhado";
      const ajuda = $("#ajuda-escopo");
      if (ajuda && e) ajuda.textContent = ajuda.dataset[e] || "";
      const resp = $("#bloco-responsavel");
      if (resp) resp.hidden = e === "pessoal";
      const pago = $("#id_pago");
      if (pago) {
        $("#bloco-vencimento").hidden = pago.checked;
        $("#bloco-data-pagamento").hidden = !pago.checked;
        $("#rotulo-pago").textContent = t === "receita" ? "Já foi recebido" : "Já foi pago";
      }
    };
    $$("input[name=tipo], input[name=escopo], #id_pago", form).forEach((i) => i.addEventListener("change", atualizar));
    // Cartão de crédito: a compra fica pendente até o vencimento da fatura
    const contas = JSON.parse(($("#dados-contas") || {}).textContent || "{}");
    const marcarCredito = () => {
      const pago = $("#id_pago");
      if (pago && tipoAtual() === "despesa") { pago.checked = false; atualizar(); }
    };
    $("#id_conta_financeira")?.addEventListener("change", (ev) => {
      const c = contas[ev.target.value];
      if (c && c.cartao) {
        const r = $("input[name=forma_pagamento][value=credito]", form);
        if (r) r.checked = true;
        marcarCredito();
      }
    });
    $$("input[name=forma_pagamento]", form).forEach((r) => r.addEventListener("change", () => {
      if (r.checked && r.value === "credito") marcarCredito();
    }));
    // Evita duplo envio (toque duplo no botão)
    form.addEventListener("submit", () => {
      setTimeout(() => $$("button[type=submit]", form).forEach((b) => (b.disabled = true)), 0);
    });
    // Tocar de novo num chip marcado desmarca
    $$(".chip input", form).forEach((i) => {
      i.addEventListener("pointerdown", () => { i.dataset.estava = i.checked ? "1" : ""; });
      i.addEventListener("click", () => { if (i.dataset.estava) { i.checked = false; i.dataset.estava = ""; } });
    });
    $$("[data-data]", form).forEach((b) => b.addEventListener("click", () => {
      const d = new Date(); d.setDate(d.getDate() + Number(b.dataset.data));
      const p = (n) => String(n).padStart(2, "0");
      $("#id_data").value = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
    }));
    atualizar();
    const valor = $("#id_valor");
    if (valor && !valor.value && window.matchMedia("(min-width: 900px)").matches) valor.focus();
  }

  // Máscara simples de moeda: mantém só dígitos, vírgula e ponto
  $$(".campo-valor").forEach((i) => i.addEventListener("input", () => {
    const limpo = i.value.replace(/[^\d.,]/g, "");
    if (limpo !== i.value) i.value = limpo;
  }));

  // Gráficos (Chart.js é carregado só nas páginas que usam)
  const brl = (v) => v.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  window.FC = {
    rosca(id, d) {
      const el = document.getElementById(id);
      if (!el || !d.valores.length) return;
      new Chart(el, {
        type: "doughnut",
        data: { labels: d.rotulos, datasets: [{ data: d.valores, backgroundColor: d.cores, borderWidth: 2, borderColor: css("--superficie") }] },
        options: {
          cutout: "68%", maintainAspectRatio: false,
          plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => ` ${c.label}: ${brl(c.parsed)}` } } },
        },
      });
    },
    barras(id, d, comSaldo) {
      const el = document.getElementById(id);
      if (!el) return;
      Chart.defaults.font.family = css("--fonte");
      Chart.defaults.color = css("--texto-2");
      const ds = [
        { type: "bar", label: "Receitas", data: d.receitas, backgroundColor: css("--receita"), borderRadius: 6, maxBarThickness: 26 },
        { type: "bar", label: "Despesas", data: d.despesas, backgroundColor: css("--despesa"), borderRadius: 6, maxBarThickness: 26 },
      ];
      if (comSaldo) ds.push({ type: "line", label: "Saldo", data: d.saldo, borderColor: css("--saldo"), backgroundColor: css("--saldo"), tension: 0.3, pointRadius: 3 });
      new Chart(el, {
        data: { labels: d.rotulos, datasets: ds },
        options: {
          maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
          plugins: {
            legend: { position: "bottom", labels: { usePointStyle: true, boxWidth: 8 } },
            tooltip: { callbacks: { label: (c) => ` ${c.dataset.label}: ${brl(c.parsed.y)}` } },
          },
          scales: {
            x: { grid: { display: false } },
            y: { grid: { color: css("--borda") }, ticks: { callback: (v) => v.toLocaleString("pt-BR", { notation: "compact", style: "currency", currency: "BRL" }) } },
          },
        },
      });
    },
  };

  window.FC.planejado = (id, d) => {
    const el = document.getElementById(id);
    if (!el || !d.rotulos.length) return;
    new Chart(el, {
      type: "bar",
      data: { labels: d.rotulos, datasets: [
        { label: "Planejado", data: d.planejado, backgroundColor: css("--borda"), borderRadius: 6, maxBarThickness: 22 },
        { label: "Realizado", data: d.realizado, backgroundColor: d.realizado.map((v, i) => v > d.planejado[i] ? css("--despesa") : css("--primaria")), borderRadius: 6, maxBarThickness: 22 },
      ] },
      options: {
        indexAxis: "y", maintainAspectRatio: false,
        plugins: { legend: { position: "bottom", labels: { usePointStyle: true, boxWidth: 8 } }, tooltip: { callbacks: { label: (c) => ` ${c.dataset.label}: ${brl(c.parsed.x)}` } } },
        scales: { x: { grid: { color: css("--borda") }, ticks: { callback: (v) => v.toLocaleString("pt-BR", { notation: "compact", style: "currency", currency: "BRL" }) } }, y: { grid: { display: false } } },
      },
    });
  };

  // PWA: service worker + botão de instalar
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {}));
  }
  let pedidoInstalar = null;
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    pedidoInstalar = e;
    const b = $("#instalar-app");
    if (b) b.hidden = false;
  });
  $("#instalar-app")?.addEventListener("click", async () => {
    if (!pedidoInstalar) return;
    pedidoInstalar.prompt();
    await pedidoInstalar.userChoice;
    pedidoInstalar = null;
    $("#instalar-app").hidden = true;
  });
})();
