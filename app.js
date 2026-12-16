"use strict";

// Los datos los genera la tarea programada del repo en la rama "datos".
const URL_DATOS = location.hostname === "localhost" || location.hostname === "127.0.0.1"
  ? "data/estado.json"
  : "https://raw.githubusercontent.com/mobilityastur/carretera/datos/estado.json";
const REFRESCO_MS = 3 * 60 * 1000;

const vista = document.getElementById("vista");
const visor = document.getElementById("visor");
let estado = null;
let filtro = "todas";
let filtroCamaras = "todas";
let encuadreMapa = "todo";
let capaIncidencias = true;
let capaCamaras = false;
let mapa = null;
let capaBase = null;
let capaRef = null;
let capaOsm = null;
let grupoInc = null;
let grupoCam = null;
let cargandoRed = false;
let ultimoFetchMs = 0;
let leafletPromesa = null;
let visorLista = [];
let visorIdx = 0;

// ---------- utilidades ----------
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const urlSegura = (u) => typeof u === "string" && /^https:\/\//i.test(u) ? u : "";

const ICO = {
  triangulo: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 2 20h20L12 3zM12 10v4M12 17h.01"/></svg>',
  flecha: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg>',
  atras: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 6-6 6 6 6"/></svg>',
  copo: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2v20M4.9 6.5l14.2 11M19.1 6.5 4.9 17.5"/></svg>',
  refrescar: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12a9 9 0 1 1-2.64-6.36M21 3v6h-6"/></svg>',
  sol: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>',
  luna: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>',
};

const DESTINOS = {
  GIJON: "Gijón", LEON: "León", OVIEDO: "Oviedo", ASTURIAS: "Asturias",
  CANTABRIA: "Cantabria", GALICIA: "Galicia", BAAMONDE: "Baamonde",
  EUSKADI: "Euskadi", PALENCIA: "Palencia", SANTANDER: "Santander",
  TORRELAVEGA: "Torrelavega", MADRID: "Madrid", LUGO: "Lugo",
  "A CORUÑA": "A Coruña", "A CORUNA": "A Coruña", "SAN SEBASTIAN": "San Sebastián",
};
function fmtDestino(dest) {
  if (!dest) return "";
  const u = dest.trim().toUpperCase();
  if (DESTINOS[u]) return DESTINOS[u];
  return dest.trim().toLowerCase().replace(/(^|\s)\S/g, (m) => m.toUpperCase());
}
const fmtKm = (km) => km == null ? "?" : Number(Number(km).toFixed(1)).toLocaleString("es-ES", { maximumFractionDigits: 1 });

function hace(isoStr) {
  if (!isoStr) return "—";
  const min = Math.round((Date.now() - new Date(isoStr).getTime()) / 60000);
  if (min < 1) return "ahora mismo";
  if (min < 60) return `hace ${min} min`;
  const h = Math.round(min / 60);
  if (h < 24) return `hace ${h} h`;
  return `hace ${Math.round(h / 24)} días`;
}
const fmtHora = (d) => d.toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
function fmtFecha(isoStr, conHora = true) {
  if (!isoStr) return "";
  const d = new Date(isoStr);
  const hoy = new Date();
  const man = new Date(); man.setDate(hoy.getDate() + 1);
  const mismo = (a, b) => a.toDateString() === b.toDateString();
  const dia = mismo(d, hoy) ? "hoy" : mismo(d, man) ? "mañana"
    : d.toLocaleDateString("es-ES", { weekday: "short", day: "numeric", month: "short" });
  return conHora ? `${dia} a las ${fmtHora(d)}` : dia;
}
function fmtRango(iniIso, finIso) {
  if (!iniIso && !finIso) return "";
  if (!iniIso) return `hasta ${fmtFecha(finIso)}`;
  if (!finIso) return `desde ${fmtFecha(iniIso)}`;
  const di = new Date(iniIso);
  const df = new Date(finIso);
  if (di.toDateString() === df.toDateString()) {
    return `${fmtFecha(iniIso, false)} de ${fmtHora(di)} a ${fmtHora(df)}`;
  }
  return `${fmtFecha(iniIso)} → ${fmtFecha(finIso)}`;
}
function cuando(inc) {
  if (inc.fin) {
    const fin = new Date(inc.fin);
    if (fin - Date.now() > 3 * 86400000) return `Hasta el ${fin.toLocaleDateString("es-ES", { day: "numeric", month: "long" })}`;
    return `Hasta ${fmtFecha(inc.fin)}`;
  }
  if (inc.inicio) {
    const ini = new Date(inc.inicio);
    if (Date.now() - ini > 2 * 86400000) return `Desde el ${ini.toLocaleDateString("es-ES", { day: "numeric", month: "long", year: ini.getFullYear() !== new Date().getFullYear() ? "numeric" : undefined })}`;
    return `Desde ${fmtFecha(inc.inicio)}`;
  }
  return "";
}

const claseEstado = (z) => z.nivel === 2 ? "n2" : z.soloObras ? "obras" : z.nivel === 1 ? "n1" : "n0";
const claseInc = (i) => i.nivel === 2 ? "n2" : (i.nivel === 1 && i.categoria === "obras") ? "obras" : i.nivel === 1 ? "n1" : "n0";
const etiquetaNivel = (z) => z.estado;
const tieneNieveActiva = (z) => (z.avisos || []).some((a) => a.ahora && /niev|nevad/i.test((a.fenomeno || "") + (a.titulo || "")));
const tieneNievePrevista = (z) => !tieneNieveActiva(z) && (z.avisos || []).some((a) => !a.ahora && /niev|nevad/i.test((a.fenomeno || "") + (a.titulo || "")));

const avisoTexto = (a) => {
  const puertos = estado.zonas.filter((z) => z.tipo === "puerto").map((z) => z.nombre);
  const todos = a.zonas && puertos.length && puertos.every((p) => a.zonas.includes(p));
  const resto = todos ? a.zonas.filter((n) => !puertos.includes(n)) : a.zonas || [];
  const lista = (todos ? ["todos los puertos"] : []).concat(resto);
  const zonas = lista.length ? ` Afecta a ${lista.slice(0, 4).join(", ")}${lista.length > 4 ? "…" : ""}.` : "";
  const per = a.ahora ? `hasta ${fmtFecha(a.fin)}` : fmtRango(a.inicio, a.fin);
  return `${a.zonaNombre}, ${per}.${zonas}`;
};

// ---------- tema ----------
const temaActual = () => document.documentElement.dataset.theme === "light" ? "light" : "dark";
function aplicarTema(tema) {
  if (tema === "light") document.documentElement.dataset.theme = "light";
  else delete document.documentElement.dataset.theme;
  try { localStorage.setItem("carretera:tema", tema); } catch (e) { /* modo privado */ }
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = tema === "light" ? "#F4F6F8" : "#14171B";
  const btn = document.getElementById("btn-tema");
  if (btn) {
    btn.innerHTML = tema === "light" ? ICO.luna : ICO.sol;
    const lbl = tema === "light" ? "Cambiar a modo oscuro" : "Cambiar a modo claro";
    btn.setAttribute("aria-label", lbl);
    btn.title = lbl;
  }
  if (mapa && !capaOsm) actualizarCapaMapa();
}

// ---------- carga y Leaflet diferido ----------
const LEAFLET_CSS = "https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css";
const LEAFLET_CSS_SRI = "sha512-h9FcoyWjHcOcmEVkxOfTLnmZFWIH0iZhZT1H2TbOq55xssQGEJHEaIm+PgoUaZbRvQTNTluNOEfb1ZRy6D3BOw==";
const LEAFLET_JS = "https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js";
const LEAFLET_JS_SRI = "sha512-puJW3E/qXDqYp9IfhAI54BJEaWIfloJ7JWs7OeD5i6ruC9JZL1gERT1wjtwXFlh7CjE7ZJ+/vcRZRkIYIb6p4g==";

function cargarLeaflet() {
  if (window.L) return Promise.resolve();
  if (leafletPromesa) return leafletPromesa;
  leafletPromesa = new Promise((resolve, reject) => {
    if (!document.querySelector(`link[href="${LEAFLET_CSS}"]`)) {
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = LEAFLET_CSS;
      link.integrity = LEAFLET_CSS_SRI;
      link.crossOrigin = "anonymous";
      document.head.appendChild(link);
    }
    const script = document.createElement("script");
    script.src = LEAFLET_JS;
    script.integrity = LEAFLET_JS_SRI;
    script.crossOrigin = "anonymous";
    script.onload = () => (window.L ? resolve() : reject(new Error("Leaflet no disponible")));
    script.onerror = () => { leafletPromesa = null; reject(new Error("Error cargando Leaflet")); };
    document.head.appendChild(script);
  });
  return leafletPromesa;
}

function actualizarHoraUI() {
  if (!estado) return;
  const el = document.querySelector(".hora");
  if (el) el.textContent = `Actualizado ${hace(estado.actualizado)} · DGT y AEMET`;
}

async function cargar({ manual = false } = {}) {
  if (cargandoRed && !manual) return;
  cargandoRed = true;
  const btnRef = document.getElementById("btn-refrescar");
  if (btnRef) btnRef.classList.add("girando");
  const prevEstado = estado;
  const prevActualizado = estado?.actualizado;
  try {
    const cubo = manual ? Date.now() : Math.floor(Date.now() / 300000);
    const opts = manual ? { cache: "no-cache" } : {};
    const r = await fetch(`${URL_DATOS}?t=${cubo}`, opts);
    if (!r.ok) throw new Error(r.status);
    const nuevo = await r.json();
    ultimoFetchMs = Date.now();
    estado = nuevo;
    try { localStorage.setItem("carretera:ultimo", JSON.stringify(estado)); } catch (e) { /* sin almacenamiento */ }
  } catch (e) {
    if (!estado) {
      try { estado = JSON.parse(localStorage.getItem("carretera:ultimo") || "null"); } catch (e2) { estado = null; }
    }
    if (!estado) {
      vista.innerHTML = '<p class="vacio">No se han podido cargar los datos. Comprueba la conexión y vuelve a intentarlo.</p>';
      return;
    }
  } finally {
    cargandoRed = false;
    const btnNow = document.getElementById("btn-refrescar");
    if (btnNow) btnNow.classList.remove("girando");
  }

  const cambio = !prevEstado || estado.actualizado !== prevActualizado;
  if (location.hash.startsWith("#/mapa") && mapa && !manual) {
    actualizarHoraUI();
    if (cambio) dibujarCapasMapa();
    return;
  }
  if (manual || cambio) pintar();
  else actualizarHoraUI();
}

// ---------- vistas ----------
function cabecera(titulo, { atras = "", subtitulo = "" } = {}) {
  const viejo = !estado.actualizado || Date.now() - new Date(estado.actualizado) > 40 * 60000;
  // una descarga fallida puntual no se avisa: la app sigue con los últimos datos buenos si tienen menos de 45 min
  const fallos = Object.entries(estado.fuentes || {}).filter(([k, f]) => !f.ok && !(k === "avisos" && /AEMET_API_KEY/.test(f.error || ""))
    && (!f.hora || Date.now() - new Date(f.hora) > 45 * 60000));
  const chip = viejo ? '<span class="chip-estado mal">Datos antiguos</span>'
    : fallos.length ? `<span class="chip-estado mal">Sin datos de ${fallos.map(([k]) => k === "camaras" ? "cámaras" : k).join(", ")}</span>` : "";
  const tema = temaActual();
  const lblTema = tema === "light" ? "Cambiar a modo oscuro" : "Cambiar a modo claro";
  return `<header class="cabecera">
    <div class="fila">
      <span class="marca">mobilityastur · Carretera</span>
      <div class="acciones-cab">
        ${chip}
        <button type="button" class="btn-ico${cargandoRed ? " girando" : ""}" id="btn-refrescar" aria-label="Actualizar datos" title="Actualizar ahora">${ICO.refrescar}</button>
        <button type="button" class="btn-ico" id="btn-tema" aria-label="${lblTema}" title="${lblTema}">${tema === "light" ? ICO.luna : ICO.sol}</button>
      </div>
    </div>
    ${atras ? `<a class="atras" href="${esc(atras)}">${ICO.atras}Zonas</a>` : ""}
    <h1 class="${atras ? "medio" : ""}">${esc(titulo)}</h1>
    ${subtitulo ? `<p class="subtitulo">${esc(subtitulo)}</p>` : ""}
    <span class="hora">Actualizado ${hace(estado.actualizado)} · DGT y AEMET</span>
  </header>`;
}

function bloqueAvisos(avisos, max = 3, conDetalle = false) {
  return avisos.slice(0, max).map((a) => `
    <section class="aviso ${esc(a.nivel)} ${a.ahora ? "" : "previsto"}">
      ${ICO.triangulo}
      <div><strong>${a.ahora ? "" : "Previsto: "}Aviso ${esc(a.nivel)} por ${esc((a.fenomeno || a.titulo || "").toLowerCase())}</strong>
      <span>${esc(avisoTexto(a))}${conDetalle && a.texto ? " " + esc(a.texto) : ""}</span></div>
    </section>`).join("");
}

function resumenPrevistos(previstos) {
  if (!previstos.length) return "";
  const fens = [...new Set(previstos.map((a) => (a.fenomeno || a.titulo || "").toLowerCase()).filter(Boolean))];
  const txt = fens.length ? ` (${fens.slice(0, 3).join(", ")})` : "";
  return `<a class="aviso-previsto-resumen" href="#/avisos">
    ${ICO.triangulo}
    <span class="txt-prev"><strong>${previstos.length} ${previstos.length === 1 ? "aviso previsto" : "avisos previstos"}</strong>${esc(txt)}</span>
    <span class="ver-av">Ver${ICO.flecha}</span>
  </a>`;
}

function iconoNieve(z) {
  if (tieneNieveActiva(z)) {
    return `<span class="copo" title="Aviso activo de nevadas">${ICO.copo}</span>`;
  }
  if (tieneNievePrevista(z)) {
    return `<span class="copo prev" title="Aviso previsto de nevadas">${ICO.copo}<small>Prev.</small></span>`;
  }
  return "";
}

function tarjetaZona(z) {
  return `<a class="zona ${claseEstado(z)}" href="#/zona/${esc(z.id)}">
    <span class="barra"></span>
    <div class="cuerpo">
      <div class="arriba"><strong>${esc(z.nombre)}${iconoNieve(z)}</strong>
      <span class="etq">${esc(etiquetaNivel(z))}</span></div>
      <span class="sub">${esc(z.carreteras[0])} · ${esc(z.resumen)}</span>
    </div>${ICO.flecha}</a>`;
}

function tarjetaGrid(z) {
  const totalIncs = (z.incidencias || []).reduce((acc, i) => acc + (i.agrupadas || 1), 0);
  const badge = totalIncs > 1 ? `<span class="badge-n">${totalIncs}</span>` : "";
  return `<a class="autovia ${claseEstado(z)}" href="#/zona/${esc(z.id)}">
    <div class="top-aut"><strong>${esc(z.nombre)}${iconoNieve(z)}</strong>${badge}</div>
    ${z.tramo ? `<span class="sub">${esc(z.tramo)}</span>` : ""}
    <span class="etq">${esc(z.nivel ? z.resumen : etiquetaNivel(z))}</span>
  </a>`;
}

function vistaZonas() {
  const zs = estado.zonas;
  const huerna = zs.filter((z) => z.tipo === "huerna");
  const puertos = zs.filter((z) => z.tipo === "puerto");
  const autovias = zs.filter((z) => z.tipo === "autovia");
  const limitrofes = zs.filter((z) => z.tipo === "limitrofe");
  const todosAvisos = estado.avisos || [];
  const activos = todosAvisos.filter((a) => a.ahora);
  const previstos = todosAvisos.filter((a) => !a.ahora);
  const ver = (f) => filtro === "todas" || filtro === f;
  const filtroBtn = (id, txt) => `<button type="button" data-filtro="${id}" aria-pressed="${filtro === id}">${txt}</button>`;

  let html = cabecera("Asturias") + bloqueAvisos(activos, 3, false) + resumenPrevistos(previstos) +
    `<nav class="filtros" aria-label="Filtrar zonas">${filtroBtn("todas", "Todas")}${huerna.length ? filtroBtn("huerna", "Huerna") : ""}${filtroBtn("puertos", "Puertos")}${filtroBtn("autovias", "Autovías")}${limitrofes.length ? filtroBtn("limitrofes", "Limítrofes") : ""}</nav>`;

  if (ver("huerna") && huerna.length) {
    html += `<section class="seccion"><h2>Huerna</h2><div class="rejilla-zonas">${huerna.map(tarjetaZona).join("")}</div></section>`;
  }
  if (ver("puertos") && puertos.length) {
    const orden = [...puertos].sort((a, b) => b.nivel - a.nivel);
    html += `<section class="seccion"><h2>Puertos</h2><div class="rejilla-zonas">${orden.map(tarjetaZona).join("")}</div></section>`;
  }
  if (ver("autovias") && autovias.length) {
    html += `<section class="seccion"><h2>Autovías</h2><div class="rejilla">${autovias.map(tarjetaGrid).join("")}</div></section>`;
  }
  if (ver("limitrofes") && limitrofes.length) {
    html += `<section class="seccion"><h2>Limítrofes</h2><div class="rejilla">${limitrofes.map(tarjetaGrid).join("")}</div></section>`;
  }
  html += pie();
  vista.innerHTML = html;
  vista.querySelectorAll("[data-filtro]").forEach((b) => b.addEventListener("click", () => { filtro = b.dataset.filtro; pintar(); }));
}

function etiquetaCamara(c) {
  const dest = fmtDestino(c.destino);
  const kmTxt = `${c.via} km ${fmtKm(c.km)}`;
  if (c.hito) {
    return {
      nom: c.hito,
      sub: `${kmTxt}${dest ? " · hacia " + dest : ""}`,
      pie: `${c.hito} · ${kmTxt}${dest ? " · hacia " + dest : ""}`,
    };
  }
  return {
    nom: `${kmTxt}${dest ? " · hacia " + dest : ""}`,
    sub: "",
    pie: `${kmTxt}${dest ? " · hacia " + dest : ""}`,
  };
}

function camaras(lista) {
  if (!lista.length) return '<p class="vacio" style="padding:12px 0;text-align:left">La DGT no tiene cámaras en este tramo.</p>';
  const t = Math.floor(Date.now() / 120000);
  return `<div class="cams">${lista.map((c) => {
    const src = urlSegura(c.url);
    const etq = etiquetaCamara(c);
    if (!src) return "";
    return `<button type="button" class="cam" data-src="${esc(src)}" data-nom="${esc(etq.pie)}">
      <span class="marco cargando"><img loading="lazy" decoding="async" referrerpolicy="no-referrer" src="${esc(src)}?t=${t}" alt="Cámara ${esc(etq.pie)}"></span>
      <span class="nom-cam">${esc(etq.nom)}</span>${etq.sub ? `<span class="sub-cam">${esc(etq.sub)}</span>` : ""}</button>`;
  }).join("")}</div>`;
}

function itemInc(i) {
  if (i.tramos && i.tramos.length) {
    return `<details class="inc inc-grupo"><summary>
      <span class="ico ${claseInc(i)}"></span>
      <div class="cuerpo-inc">
        <strong>${esc(i.titulo)}</strong>
        <span class="det">${esc(i.via)} · ${esc(i.detalle)}</span>
        <span class="cuando">Toca para ver los ${i.tramos.length} tramos</span>
      </div>
      ${ICO.flecha.replace("<svg ", '<svg class="chevr" ')}
    </summary><div class="tramos-lista">${i.tramos.map((tr) => `
      <div class="tramo-item">
        <strong>${esc(tr.detalle)}</strong>
        ${tr.comentario ? `<span>${esc(tr.comentario)}</span>` : ""}
        <span>${esc(cuando(tr))}</span>
      </div>`).join("")}</div></details>`;
  }
  return `<article class="inc"><span class="ico ${claseInc(i)}"></span><div class="cuerpo-inc">
    <strong>${esc(i.titulo)}</strong>
    ${i.detalle ? `<span class="det">${esc(i.via)} · ${esc(i.detalle)}</span>` : `<span class="det">${esc(i.via)}</span>`}
    ${i.comentario ? `<span class="com">${esc(i.comentario)}</span>` : ""}
    <span class="cuando">${esc(cuando(i))}</span></div></article>`;
}

function vistaZona(id) {
  const z = estado.zonas.find((x) => x.id === id);
  if (!z) { location.hash = "#/"; return; }
  const textoEstado = z.nivel === 0
    ? (z.incidencias.length ? "Circulación normal. Solo hay incidencias menores." : "Circulación normal. La DGT no informa de incidencias.")
    : z.resumen + ".";
  const sub = `${z.carreteras.join(" · ")}${z.tramo ? " · " + z.tramo : ""}`;
  let html = cabecera(z.titulo, { atras: "#/", subtitulo: sub });
  html += `<section class="estado-grande ${claseEstado(z)}"><span class="rotulo">Estado ahora</span>
    <strong>${esc(z.estado)}</strong><span>${esc(textoEstado)}</span></section>`;
  if (z.avisos.length) {
    html += `<div style="height:10px"></div>` + bloqueAvisos(z.avisos.map((a) => ({ ...a, zonas: [] })), 4, true);
  }

  // alternativas declaradas en zonas.json (con respaldo histórico pajares ↔ huerna)
  const alts = z.alternativas && z.alternativas.length
    ? z.alternativas
    : ({ pajares: ["huerna"], huerna: ["pajares"] }[z.id] || []);
  const tieneMeteoOCorte = (z.incidencias || []).some((i) => i.categoria === "meteo" || i.categoria === "corte" || i.categoria === "invierno");
  for (const altId of alts) {
    const za = estado.zonas.find((x) => x.id === altId);
    if (za && z.nivel > 0 && (za.nivel < z.nivel || (!z.soloObras && za.soloObras) || tieneMeteoOCorte)) {
      html += `<a class="alternativa" href="#/zona/${esc(za.id)}"><span class="barra ${claseEstado(za)}"></span>
        <div><span class="rot">Alternativa recomendada</span><strong>${esc(za.nombre)} (${esc(za.carreteras[0])}): ${esc(za.estado.toLowerCase())}</strong></div>
        <span class="ver">Ver</span></a>`;
    }
  }

  html += `<section class="seccion"><h2>Incidencias DGT</h2><div class="lista">${z.incidencias.length
    ? z.incidencias.map(itemInc).join("") : '<p class="nada">Sin incidencias en este tramo.</p>'}</div></section>`;
  html += `<section class="seccion"><div class="cab"><h2>Cámaras</h2><small>DGT</small></div>${camaras(z.camaras)}</section>`;
  if (z.programadas.length) {
    html += `<section class="seccion"><h2>Programadas</h2><div class="lista">${z.programadas.map((i) => itemInc({ ...i, fin: null })).join("")}</div></section>`;
  }
  html += pie();
  vista.innerHTML = html;
  revisarImagenesCargadas();
}

function vistaCamaras() {
  const conCams = estado.zonas.filter((z) => z.camaras.length > 0);
  if (filtroCamaras !== "todas" && !conCams.some((z) => z.id === filtroCamaras)) {
    filtroCamaras = "todas";
  }
  const btn = (id, txt) => `<button type="button" data-fcam="${esc(id)}" aria-pressed="${filtroCamaras === id}">${esc(txt)}</button>`;
  let html = cabecera("Cámaras") + `<nav class="filtros" aria-label="Filtrar cámaras por zona">${btn("todas", "Todas")}${conCams.map((z) => btn(z.id, z.nombre)).join("")}</nav>`;
  const mostrar = filtroCamaras === "todas" ? conCams : conCams.filter((z) => z.id === filtroCamaras);
  for (const z of mostrar) {
    html += `<section class="seccion"><div class="cab"><h2>${esc(z.nombre)}</h2>
      <small class="etq ${claseEstado(z)}">${esc(z.estado)}</small></div>${camaras(z.camaras)}</section>`;
  }
  html += pie();
  vista.innerHTML = html;
  vista.querySelectorAll("[data-fcam]").forEach((b) => b.addEventListener("click", () => {
    filtroCamaras = b.dataset.fcam;
    pintar();
  }));
  revisarImagenesCargadas();
}

function vistaAvisos() {
  let html = cabecera("Avisos");
  const av = estado.avisos || [];
  const sinClave = /AEMET_API_KEY/.test(estado.fuentes?.avisos?.error || "");
  html += `<section class="seccion" style="padding-left:0;padding-right:0"><h2 style="padding:0 24px">AEMET</h2>${av.length
    ? bloqueAvisos(av, 20, true)
    : `<p class="nada" style="margin:0 20px">${sinClave ? "Avisos de AEMET pendientes de configurar." : "AEMET no tiene avisos en vigor ni previstos para estas zonas."}</p>`}</section>`;
  const prog = estado.zonas.flatMap((z) => z.programadas.map((i) => ({ ...i, zona: z.nombre })));
  html += `<section class="seccion"><h2>Cortes y obras programados</h2><div class="lista">${prog.length
    ? prog.map((i) => itemInc({ ...i, via: `${i.zona} · ${i.via}`, fin: null })).join("")
    : '<p class="nada">No hay cortes programados para los próximos 7 días.</p>'}</div></section>`;
  html += pie();
  vista.innerHTML = html;
}

function colorZonaHex(z) {
  if (z.nivel === 2) return "#F0605A";
  if (z.soloObras) return "#5B9BF8";
  if (z.nivel === 1) return "#F2B33D";
  return "#3FBF7F";
}
function colorIncHex(i) {
  if (i.nivel === 2) return "#F0605A";
  if (i.categoria === "obras") return "#5B9BF8";
  return "#F2B33D";
}

function actualizarCapaMapa() {
  if (!mapa || !window.L) return;
  if (capaBase) { mapa.removeLayer(capaBase); capaBase = null; }
  if (capaRef) { mapa.removeLayer(capaRef); capaRef = null; }
  if (capaOsm) { mapa.removeLayer(capaOsm); capaOsm = null; }

  const claro = temaActual() === "light";
  const ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/";
  const baseNombre = claro ? "World_Light_Gray_Base" : "World_Dark_Gray_Base";
  const refNombre = claro ? "World_Light_Gray_Reference" : "World_Dark_Gray_Reference";
  capaBase = L.tileLayer(`${ESRI}${baseNombre}/MapServer/tile/{z}/{y}/{x}`, {
    maxZoom: 16, attribution: 'Mapa © <a href="https://www.esri.com/">Esri</a>, HERE, Garmin, © OpenStreetMap',
  }).addTo(mapa);
  capaRef = L.tileLayer(`${ESRI}${refNombre}/MapServer/tile/{z}/{y}/{x}`, { maxZoom: 16 }).addTo(mapa);
  let fallos = 0;
  capaBase.on("tileerror", () => {
    if (++fallos !== 4) return;
    if (capaBase) mapa.removeLayer(capaBase);
    if (capaRef) mapa.removeLayer(capaRef);
    capaBase = null; capaRef = null;
    capaOsm = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 16, attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    }).addTo(mapa);
  });
}

function aplicarEncuadreMapa(id) {
  if (!mapa || !window.L || !estado) return;
  encuadreMapa = id;
  const presets = {
    asturias: [[42.90, -7.15], [43.62, -4.45]],
    huerna: [[42.52, -6.00], [43.25, -5.50]],
    mondonedo: [[43.18, -7.80], [43.60, -6.95]],
    cantabria: [[42.78, -4.85], [43.46, -3.90]],
  };
  if (presets[id]) {
    mapa.fitBounds(presets[id], { padding: [18, 18], animate: false });
    return;
  }
  const caja = L.latLngBounds(estado.zonas.flatMap((z) => [[z.bbox[0], z.bbox[1]], [z.bbox[2], z.bbox[3]]]));
  mapa.fitBounds(caja, { padding: [18, 18], maxZoom: 9, animate: false });
}

function dibujarCapasMapa() {
  if (!mapa || !window.L || !estado) return;
  if (grupoInc) { mapa.removeLayer(grupoInc); grupoInc = null; }
  if (grupoCam) { mapa.removeLayer(grupoCam); grupoCam = null; }
  const bordeColor = temaActual() === "light" ? "#FFFFFF" : "#14171B";

  if (capaIncidencias) {
    grupoInc = L.layerGroup().addTo(mapa);
    for (const z of estado.zonas) {
      for (const i of z.incidencias) {
        if (i.lat == null || i.nivel === 0) continue;
        L.circleMarker([i.lat, i.lon], {
          radius: i.nivel === 2 ? 6 : 5, color: colorIncHex(i), weight: 2, fillColor: bordeColor, fillOpacity: 1,
        }).addTo(grupoInc).bindPopup(`<strong>${esc(i.titulo)}</strong><br>${esc(i.via)} · ${esc(i.detalle)}`);
      }
    }
  }
  if (capaCamaras) {
    grupoCam = L.layerGroup().addTo(mapa);
    const vistas = new Set();
    const t = Math.floor(Date.now() / 120000);
    for (const z of estado.zonas) {
      for (const c of z.camaras) {
        if (c.lat == null || c.lon == null || vistas.has(c.id)) continue;
        const src = urlSegura(c.url);
        if (!src) continue;
        vistas.add(c.id);
        const etq = etiquetaCamara(c);
        L.circleMarker([c.lat, c.lon], {
          radius: 5, color: bordeColor, weight: 2, fillColor: "#6CB4FF", fillOpacity: 0.95,
        }).addTo(grupoCam).bindPopup(
          `<div class="popup-cam"><img src="${esc(src)}?t=${t}" alt="Cámara ${esc(etq.pie)}" referrerpolicy="no-referrer"><strong>${esc(etq.pie)}</strong><br><button type="button" class="popup-ampliar" data-src="${esc(src)}" data-nom="${esc(etq.pie)}">Ampliar</button></div>`
        );
      }
    }
  }
}

function iniciarMapa() {
  const cont = document.getElementById("mapa");
  if (!cont || !window.L || !estado) return;
  cont.innerHTML = "";
  if (mapa) { mapa.remove(); mapa = null; }
  mapa = L.map("mapa", { zoomControl: true, attributionControl: true, zoomSnap: 0.5 }).setView([43.18, -5.85], 8);
  capaBase = capaRef = capaOsm = grupoInc = grupoCam = null;
  actualizarCapaMapa();
  aplicarEncuadreMapa(encuadreMapa);

  const bordeColor = temaActual() === "light" ? "#FFFFFF" : "#14171B";
  for (const z of estado.zonas) {
    const [la, lo] = z.centro;
    L.circleMarker([la, lo], {
      radius: z.tipo === "autovia" || z.tipo === "limitrofe" ? 9 : 11,
      color: bordeColor, weight: 3, fillColor: colorZonaHex(z), fillOpacity: 1,
    }).addTo(mapa)
      .bindTooltip(z.nombre, { direction: "top", offset: [0, -8] })
      .bindPopup(`<strong>${esc(z.nombre)}</strong><br>${esc(z.estado)}${z.nivel ? " · " + esc(z.resumen) : ""}<br><a href="#/zona/${esc(z.id)}">Ver detalle</a>`);
  }
  dibujarCapasMapa();
  requestAnimationFrame(() => { if (mapa) mapa.invalidateSize(false); });
}

function vistaMapa() {
  const presetBtn = (id, txt) => `<button type="button" data-encuadre="${id}" aria-pressed="${encuadreMapa === id}">${txt}</button>`;
  vista.innerHTML = `<div class="vista-mapa">
    ${cabecera("Mapa")}
    <nav class="mapa-controles" aria-label="Encuadres y capas del mapa">
      ${presetBtn("todo", "Todo")}
      ${presetBtn("asturias", "Asturias")}
      ${presetBtn("huerna", "Huerna / León")}
      ${presetBtn("mondonedo", "Mondoñedo")}
      ${presetBtn("cantabria", "Cantabria")}
      <span class="sep" aria-hidden="true"></span>
      <button type="button" class="capa" data-capa="incidencias" aria-pressed="${capaIncidencias}">Incidencias</button>
      <button type="button" class="capa" data-capa="camaras" aria-pressed="${capaCamaras}">Cámaras</button>
    </nav>
    <div id="mapa" role="region" aria-label="Mapa de zonas"></div>
    <div class="leyenda">
      <span><i style="background:var(--verde)"></i>Normal</span>
      <span><i style="background:var(--obras)"></i>Obras</span>
      <span><i style="background:var(--ambar)"></i>Precaución</span>
      <span><i style="background:var(--rojo)"></i>Cortes o cadenas</span>
    </div>
    ${pie()}
  </div>`;

  vista.querySelectorAll("[data-encuadre]").forEach((b) => b.addEventListener("click", () => {
    vista.querySelectorAll("[data-encuadre]").forEach((x) => x.setAttribute("aria-pressed", x === b ? "true" : "false"));
    aplicarEncuadreMapa(b.dataset.encuadre);
  }));
  vista.querySelectorAll("[data-capa]").forEach((b) => b.addEventListener("click", () => {
    if (b.dataset.capa === "incidencias") capaIncidencias = !capaIncidencias;
    else capaCamaras = !capaCamaras;
    b.setAttribute("aria-pressed", (b.dataset.capa === "incidencias" ? capaIncidencias : capaCamaras) ? "true" : "false");
    dibujarCapasMapa();
  }));

  if (!window.L) {
    document.getElementById("mapa").innerHTML = '<p class="cargando">Cargando mapa…</p>';
    cargarLeaflet().then(() => {
      if (location.hash.startsWith("#/mapa")) iniciarMapa();
    }).catch(() => {
      const cont = document.getElementById("mapa");
      if (cont) cont.innerHTML = '<p class="vacio">No se ha podido cargar el mapa.</p>';
    });
    return;
  }
  iniciarMapa();
}

function pie() {
  return `<p class="fuentes">Fuentes: <a href="https://nap.dgt.es/" target="_blank" rel="noopener">DGT</a> (incidencias y cámaras, CC BY) ·
    <a href="https://www.aemet.es/" target="_blank" rel="noopener">AEMET</a> (avisos). Información orientativa: ante la duda, consulta la DGT.</p>`;
}

// ---------- cámaras: estados y visor ----------
function revisarImagenesCargadas() {
  vista.querySelectorAll(".cam .marco img").forEach((img) => {
    if (img.complete) {
      if (img.naturalWidth > 0) img.parentNode?.classList.remove("cargando");
      else { img.parentNode?.classList.remove("cargando"); img.parentNode?.classList.add("error"); img.remove(); }
    }
  });
}

vista.addEventListener("load", (e) => {
  const img = e.target;
  if (img.tagName === "IMG" && img.parentNode?.classList.contains("marco")) {
    img.parentNode.classList.remove("cargando");
  }
}, true);

vista.addEventListener("error", (e) => {
  const img = e.target;
  if (img.tagName === "IMG" && img.parentNode?.classList.contains("marco")) {
    img.parentNode.classList.remove("cargando");
    img.parentNode.classList.add("error");
    img.remove();
  }
}, true);

function abrirVisor(lista, idx) {
  if (!lista.length) return;
  visorLista = lista;
  visorIdx = Math.max(0, Math.min(idx, lista.length - 1));
  const item = visorLista[visorIdx];
  const img = visor.querySelector(".visor-media img");
  img.src = `${item.src}?t=${Date.now()}`;
  img.alt = `Cámara ${item.nom}`;
  visor.querySelector(".pie").textContent = item.nom;
  const cont = visor.querySelector(".visor-cont");
  const ant = visor.querySelector(".visor-ant");
  const sig = visor.querySelector(".visor-sig");
  if (visorLista.length > 1) {
    cont.textContent = `${visorIdx + 1} / ${visorLista.length}`;
    ant.disabled = visorIdx === 0;
    sig.disabled = visorIdx === visorLista.length - 1;
    ant.hidden = sig.hidden = false;
  } else {
    cont.textContent = "";
    ant.hidden = sig.hidden = true;
  }
  if (!visor.open) visor.showModal();
}

visor.querySelector(".visor-ant").addEventListener("click", () => { if (visorIdx > 0) abrirVisor(visorLista, visorIdx - 1); });
visor.querySelector(".visor-sig").addEventListener("click", () => { if (visorIdx < visorLista.length - 1) abrirVisor(visorLista, visorIdx + 1); });
visor.querySelector(".visor-recargar").addEventListener("click", () => { if (visorLista.length) abrirVisor(visorLista, visorIdx); });
visor.addEventListener("click", (e) => { if (e.target === visor) visor.close(); });
addEventListener("keydown", (e) => {
  if (!visor.open) return;
  if (e.key === "ArrowLeft" && visorIdx > 0) { e.preventDefault(); abrirVisor(visorLista, visorIdx - 1); }
  else if (e.key === "ArrowRight" && visorIdx < visorLista.length - 1) { e.preventDefault(); abrirVisor(visorLista, visorIdx + 1); }
});

// ---------- navegación ----------
function pintar({ enfocar = false } = {}) {
  if (!estado) return;
  const h = location.hash.replace(/^#\/?/, "");
  const [seccion, arg] = h.split("/");
  const tab = { "": "zonas", zona: "zonas", mapa: "mapa", camaras: "camaras", avisos: "avisos" }[seccion] || "zonas";
  document.querySelectorAll(".pestanas a").forEach((a) => {
    if (a.dataset.tab === tab) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  vista.classList.toggle("modo-mapa", seccion === "mapa");
  if (seccion !== "mapa" && mapa) { mapa.remove(); mapa = null; }
  if (seccion === "zona") vistaZona(arg);
  else if (seccion === "mapa") vistaMapa();
  else if (seccion === "camaras") vistaCamaras();
  else if (seccion === "avisos") vistaAvisos();
  else vistaZonas();

  document.getElementById("btn-refrescar")?.addEventListener("click", () => cargar({ manual: true }));
  document.getElementById("btn-tema")?.addEventListener("click", () => aplicarTema(temaActual() === "light" ? "dark" : "light"));
  if (enfocar) vista.focus({ preventScroll: true });
}

vista.addEventListener("click", (e) => {
  const popupBtn = e.target.closest(".popup-ampliar");
  if (popupBtn) {
    const src = urlSegura(popupBtn.dataset.src);
    if (src) abrirVisor([{ src, nom: popupBtn.dataset.nom || "" }], 0);
    return;
  }
  const b = e.target.closest(".cam");
  if (!b) return;
  const botones = [...vista.querySelectorAll(".cam")].map((el) => ({ src: el.dataset.src, nom: el.dataset.nom })).filter((x) => urlSegura(x.src));
  const idx = [...vista.querySelectorAll(".cam")].indexOf(b);
  abrirVisor(botones, Math.max(0, idx));
});

addEventListener("hashchange", () => { pintar({ enfocar: true }); scrollTo(0, 0); });
document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  actualizarHoraUI();
  if (Date.now() - ultimoFetchMs >= 60000) cargar();
});
setInterval(() => { if (!document.hidden) actualizarHoraUI(); }, 60000);
setInterval(() => { if (!document.hidden && !location.hash.startsWith("#/mapa")) cargar(); }, REFRESCO_MS);

try {
  const guardado = JSON.parse(localStorage.getItem("carretera:ultimo") || "null");
  if (guardado && guardado.zonas) {
    estado = guardado;
    pintar();
  }
} catch (e) { /* modo privado */ }
cargar();

// ---------- instalación ----------
if ("serviceWorker" in navigator) {
  addEventListener("load", () => navigator.serviceWorker.register("sw.js").catch(() => {}));
}

(function avisoInstalar() {
  const caja = document.getElementById("instalar");
  const CLAVE = "carretera:instalar-cerrado";
  const leer = () => { try { return localStorage.getItem(CLAVE); } catch (e) { return null; } };
  const guardar = () => { try { localStorage.setItem(CLAVE, "1"); } catch (e) { /* modo privado */ } };
  const instalada = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  if (instalada || leer()) return;

  const ua = navigator.userAgent;
  const ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  const interno = /FBAN|FBAV|Instagram|Line\/|; wv\)|WhatsApp/i.test(ua);
  let peticion = null;

  const mostrar = (modo) => {
    caja.classList.remove("modo-android", "modo-ios", "modo-interno");
    caja.classList.add(`modo-${modo}`);
    caja.hidden = false;
  };
  const ocultar = (recordar) => { caja.hidden = true; if (recordar) guardar(); };

  caja.querySelector(".cerrar-instalar").addEventListener("click", () => ocultar(true));
  caja.querySelector(".si").addEventListener("click", async () => {
    if (!peticion) return;
    peticion.prompt();
    const { outcome } = await peticion.userChoice;
    peticion = null;
    ocultar(outcome === "accepted");
  });

  // Android y escritorio con Chrome/Edge: botón de instalar de verdad
  addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    peticion = e;
    if (!leer()) mostrar("android");
  });
  addEventListener("appinstalled", () => ocultar(true));

  // iPhone: instrucciones; navegadores internos de otras apps: abrir fuera
  setTimeout(() => {
    if (!caja.hidden || leer()) return;
    if (interno) mostrar("interno");
    else if (ios) mostrar("ios");
  }, 1500);
})();
