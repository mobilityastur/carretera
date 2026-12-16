// Service worker: permite instalar la app, arrancar al instante y ver la última consulta sin cobertura.
// Activos propios: Stale-While-Revalidate. Datos (estado.json): Network-First con tiempo límite de 4 s.
const CACHE = "carretera-v3";
const BASE = [
  "./",
  "index.html",
  "app.css",
  "app.js",
  "manifest.webmanifest",
  "icono.svg",
  "icono-192.png",
  "fonts/barlow-400.woff2",
  "fonts/barlow-500.woff2",
  "fonts/barlow-600.woff2",
  "fonts/barlow-condensed-600.woff2",
  "fonts/barlow-condensed-700.woff2",
];
const DATOS = "https://raw.githubusercontent.com/mobilityastur/carretera/datos/estado.json";

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(BASE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  const esDatos = url.href.startsWith(DATOS);
  const propio = url.origin === self.location.origin;
  if (!propio && !esDatos) return; // cámaras, mapa y tiles: directo a la red

  if (esDatos) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 4000);
    e.respondWith(
      fetch(req, { signal: ctrl.signal })
        .then((res) => {
          clearTimeout(timer);
          if (res.ok) {
            const copia = res.clone();
            caches.open(CACHE).then((c) => c.put(DATOS, copia));
          }
          return res;
        })
        .catch(() => {
          clearTimeout(timer);
          return caches.match(DATOS, { ignoreSearch: true }).then((r) => r || Response.error());
        })
    );
    return;
  }

  // Stale-While-Revalidate para activos propios (respuesta inmediata en zonas de baja cobertura)
  const actualizar = () => fetch(req, { cache: "no-cache" }).then((res) => {
    if (res.ok) {
      const copia = res.clone();
      caches.open(CACHE).then((c) => c.put(req, copia));
    }
    return res;
  });
  e.respondWith(
    caches.match(req, { ignoreSearch: true }).then((cached) => {
      if (cached) {
        e.waitUntil(actualizar().catch(() => {}));
        return cached;
      }
      return actualizar().catch(() => (req.mode === "navigate" ? caches.match("index.html") : Response.error()));
    })
  );
});
