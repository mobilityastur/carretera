# Carretera · Asturias

App web instalable (PWA) con el estado de los puertos, autovías y principales accesos limítrofes de Asturias: incidencias y cámaras de la DGT y avisos meteorológicos de AEMET.

## Cobertura

- **Huerna**: `AP-66` y `A-66` (Campomanes ↔ La Magdalena ↔ León), con prioridad en el lado leonés.
- **Puertos**: Pajares, San Isidro, Tarna, Somiedo, Leitariegos, Ventana y El Pontón.
- **Autovías asturianas**: A-8 Oriente (hasta Torrelavega), A-8 Occidente (hasta Mondoñedo / O Fiouco / Vilalba), A-66, A-63, A-64 y eje central AS-I / AS-II.
- **Enlaces limítrofes**: Desvío Mondoñedo (`N-634`), `A-6` (Baamonde ↔ Lugo ↔ Pedrafita), `A-67` (Torrelavega ↔ Reinosa ↔ Aguilar) y Desfiladero de la Hermida (`N-621`).

## Arquitectura y funcionamiento

- **`scripts/actualizar.py`** (solo biblioteca estándar de Python 3): descarga en paralelo con `gzip` los feeds DATEX II de la DGT y los avisos CAP de AEMET, verifica la salud de las cámaras (descartando HTTP error, fotogramas vacíos/negros y placeholders uniformes con caché de 1–2 h), prioriza incidencias meteorológicas y accidentes sobre obras, agrupa obras consecutivas y genera `estado.json`, `cache.json.gz` y `vias.json`.
- **`zonas.json`**: define las zonas (carreteras, recuadro geográfico, puntos AEMET, alternativas recomendadas e hitos kilométricos).
- **`.github/workflows/datos.yml`**: se ejecuta cada 10 minutos (y mediante `workflow_dispatch` para sincronización externa) publicando en la rama `datos` únicamente cuando hay cambios relevantes o tras 25 minutos (`--solo-si-cambia`). La clave de AEMET va en el secreto `AEMET_API_KEY`.
- **Frontend (`index.html`, `app.css`, `app.js`, `sw.js`)**: PWA sin bundler, tipografías locales `Barlow`/`Barlow Condensed` en `fonts/`, tema oscuro/claro, carga diferida de Leaflet al abrir `#/mapa`, arranque instantáneo desde `localStorage` y caché offline *Stale-While-Revalidate* + *Network-First* con tiempo límite de 4 s.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Fuentes: DGT, Punto de Acceso Nacional (CC BY) · AEMET OpenData.
