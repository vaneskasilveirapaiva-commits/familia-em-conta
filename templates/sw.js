{% load static %}/* Service worker do Família em Conta.
   Páginas sempre vêm da rede (dados financeiros precisam estar atualizados);
   arquivos estáticos ficam em cache; sem conexão, mostra a página offline. */
const VERSAO = "fc-v1";
const ESTATICOS = [
  "{% url 'offline' %}",
  "{% static 'css/app.css' %}",
  "{% static 'js/app.js' %}",
  "{% static 'icons/favicon.svg' %}",
  "{% static 'icons/icon-192.png' %}",
  "{% static 'vendor/chart.umd.min.js' %}",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VERSAO).then((c) => c.addAll(ESTATICOS)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((ks) => Promise.all(ks.filter((k) => k !== VERSAO).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (req.mode === "navigate") {
    e.respondWith(fetch(req).catch(() => caches.match("{% url 'offline' %}")));
    return;
  }
  const ehEstatico =
    url.pathname.startsWith("{% get_static_prefix %}") ||
    url.hostname === "cdnjs.cloudflare.com" ||
    url.hostname === "fonts.googleapis.com" ||
    url.hostname === "fonts.gstatic.com";
  if (ehEstatico) {
    e.respondWith(
      caches.match(req).then((r) => r || fetch(req).then((resp) => {
        if (resp.ok || resp.type === "opaque") {
          const copia = resp.clone();
          caches.open(VERSAO).then((c) => c.put(req, copia));
        }
        return resp;
      }))
    );
  }
});
