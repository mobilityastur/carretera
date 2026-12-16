#!/usr/bin/env python3
"""Descarga incidencias y cámaras de la DGT (DATEX II) y avisos de AEMET (CAP),
los recorta por las zonas de zonas.json y escribe estado.json para la app.

Uso: python scripts/actualizar.py --salida out/ [--previo carpeta_con_cache] [--sin-comprobar-camaras] [--solo-si-cambia]
Solo usa la biblioteca estándar. La clave de AEMET va en la variable AEMET_API_KEY.
"""
import argparse
import concurrent.futures
import copy
import gzip
import io
import json
import os
import re
import sys
import tarfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
URL_INCIDENCIAS = "https://nap.dgt.es/datex2/v3/dgt/SituationPublication/datex2_v37.xml"
URL_CAMARAS = "https://nap.dgt.es/datex2/v3/dgt/DevicePublication/camaras_datex2_v37.xml"
URL_AEMET = "https://opendata.aemet.es/opendata/api/avisos_cap/ultimoelaborado/area/{area}"
AREAS_AEMET = ["63", "67", "66", "71"]  # Asturias, Castilla y León, Cantabria y Galicia
# Recuadro amplio: Asturias y los tramos que entran en León, Cantabria y Galicia
BBOX_REGION = (42.45, -7.90, 43.80, -3.85)
UA = "mobilityastur-carretera/1.0 (+https://github.com/mobilityastur/carretera)"
XSI_TYPE = "{http://www.w3.org/2001/XMLSchema-instance}type"
AHORA = datetime.now(timezone.utc)


# ---------- utilidades ----------

def descargar(url, cabeceras=None, intentos=3, espera=5, timeout=90):
    h = {"User-Agent": UA, "Accept": "*/*", "Accept-Encoding": "gzip"}
    h.update(cabeceras or {})
    ultimo = None
    for i in range(intentos):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                enc = (r.headers.get("Content-Encoding") or "").lower()
                if "gzip" in enc:
                    data = gzip.decompress(data)
                return data
        except Exception as e:  # noqa: BLE001
            ultimo = e
            print(f"  aviso: {url} intento {i + 1}: {e}", file=sys.stderr)
            if isinstance(e, urllib.error.HTTPError) and e.code == 429:
                break  # límite de peticiones: reintentar solo lo empeora
            time.sleep(espera * (i + 1))
    raise RuntimeError(f"no se pudo descargar {url}: {ultimo}")


def local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def hijos(el, nombre):
    return [c for c in el if local(c.tag) == nombre]


def primero(el, nombre):
    for c in el.iter():
        if local(c.tag) == nombre:
            return c
    return None


def texto(el, nombre):
    e = primero(el, nombre)
    return e.text.strip() if e is not None and e.text else None


def fecha(s):
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def iso(d):
    return d.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if d else None


def num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def norm_via(s):
    return re.sub(r"\s+", "", (s or "").upper())


def en_bbox(lat, lon, b):
    return lat is not None and lon is not None and b[0] <= lat <= b[2] and b[1] <= lon <= b[3]


def humanizar(valor):
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", valor or "")
    return s[:1].upper() + s[1:].lower()


# ---------- textos en castellano ----------

TEXTOS = {
    # causas y tipos generales
    "roadMaintenance": "Mantenimiento", "roadworks": "Obras", "maintenanceWork": "Trabajos de mantenimiento",
    "accident": "Accidente", "vehicleObstruction": "Vehículo averiado o detenido",
    "brokenDownVehicle": "Vehículo averiado", "brokenDownHeavyLorry": "Camión averiado",
    "emergencyVehicles": "Vehículos de emergencia",
    "obstruction": "Obstáculo en la vía", "objectOnTheRoad": "Objeto en la calzada",
    "obstructionOnTheRoad": "Obstáculo en la calzada", "animalPresence": "Animales en la vía",
    "infrastructureDamageObstruction": "Daños en la infraestructura", "damagedRoadSurface": "Firme en mal estado",
    "rockfalls": "Desprendimientos", "landslips": "Corrimiento de tierras", "fallenTrees": "Árbol caído",
    "flooding": "Inundación", "environmentalObstruction": "Obstáculo natural",
    "poorEnvironment": "Meteorología adversa", "poorEnvironmentConditions": "Meteorología adversa",
    "badWeather": "Mal tiempo", "fog": "Niebla", "denseFog": "Niebla densa",
    "strongWinds": "Viento fuerte", "gales": "Temporal de viento", "strongGustsOfWind": "Rachas fuertes de viento",
    "heavySnowfall": "Nevada intensa", "snowfall": "Nevada", "heavyRain": "Lluvia intensa",
    "rain": "Lluvia", "rainfall": "Lluvia", "sleet": "Aguanieve", "hail": "Granizo",
    "visibilityReduced": "Visibilidad reducida", "lowVisibility": "Visibilidad reducida", "blizzard": "Ventisca",
    "snowOnTheRoad": "Nieve en la calzada", "snowOnRoad": "Nieve en la calzada",
    "ice": "Hielo", "blackIce": "Hielo", "icyPatches": "Placas de hielo", "icyRoad": "Calzada helada",
    "frost": "Helada", "slushOnRoad": "Nieve fundente", "freezingOfWetRoads": "Calzada helada",
    "wetIcyRoad": "Calzada helada", "snowDrifts": "Nieve acumulada", "packedSnow": "Nieve compactada",
    "slipperyRoad": "Calzada deslizante",
    "abnormalTraffic": "Tráfico", "stationaryTraffic": "Tráfico detenido", "queuingTraffic": "Retención",
    "slowTraffic": "Circulación lenta", "heavyTraffic": "Circulación densa",
    "congestion": "Retención", "trafficCongestion": "Retención",
    "roadSurfaceInPoorCondition": "Calzada en mal estado",
    "spillageOnTheRoad": "Vertido en la calzada", "vehicleStuck": "Vehículo atascado",
    "vehicleOnFire": "Vehículo ardiendo", "oilOnRoad": "Aceite en la calzada", "mudOnRoad": "Barro en la calzada",
    "looseChippings": "Gravilla suelta", "snowploughsInUse": "Quitanieves trabajando",
    "saltingInProgress": "Esparcido de sal", "gritting": "Esparcido de fundentes",
    # gestión de carriles
    "roadClosed": "Carretera cortada", "carriagewayClosures": "Calzada cortada",
    "laneClosures": "Carril cortado", "narrowLanes": "Carriles estrechados",
    "singleAlternateLineTraffic": "Paso alternativo", "lanesDeviated": "Desvío de carriles",
    "newRoadworksLayout": "Trazado provisional por obras", "contraflow": "Carril en sentido contrario",
    "doNotUseSpecifiedLanesOrCarriageways": "Carriles no utilizables",
    "useOfSpecifiedLanesOrCarriagewaysAllowed": "Uso de carriles específicos",
    "weightRestrictionInOperation": "Restricción de peso", "heightRestrictionInOperation": "Restricción de altura",
    "lengthRestrictionInOperation": "Restricción de longitud", "speedRestrictionInOperation": "Límite de velocidad",
    "overtakingProhibited": "Prohibido adelantar", "intermittentClosures": "Cortes intermitentes",
    "useSpecifiedLanes": "Uso de carriles específicos",
    # vialidad invernal
    "useSnowChains": "Cadenas obligatorias", "useSnowChainsOrTyres": "Cadenas o neumáticos de invierno",
    "winterTyresMandatory": "Neumáticos de invierno obligatorios", "snowChainsMandatory": "Cadenas obligatorias",
    "snowTyresMandatory": "Neumáticos de invierno obligatorios",
    "snowChainsOrTyresMandatory": "Cadenas o neumáticos de invierno",
    "doNotUseStudTyres": "Sin neumáticos de clavos",
    # carriles
    "rightLane": "carril derecho", "leftLane": "carril izquierdo", "middleLane": "carril central",
    "allLanesCompleteCarriageway": "toda la calzada", "rightHardShoulder": "arcén derecho",
    "leftHardShoulder": "arcén izquierdo", "hardShoulder": "arcén",
}

ROJOS = {"roadClosed", "carriagewayClosures", "useSnowChains", "snowChainsMandatory"}
MENORES = {"narrowLanes", "newRoadworksLayout", "lanesDeviated", "weightRestrictionInOperation",
           "heightRestrictionInOperation", "lengthRestrictionInOperation",
           "useOfSpecifiedLanesOrCarriagewaysAllowed", "speedRestrictionInOperation", "overtakingProhibited"}
TIPOS_ACCIDENTE = {"accident", "vehicleOnFire", "rockfalls", "landslips", "flooding", "fallenTrees"}
TIPOS_METEO = {
    "poorEnvironment", "poorEnvironmentConditions", "badWeather", "fog", "denseFog",
    "strongWinds", "gales", "strongGustsOfWind", "heavySnowfall", "snowfall", "heavyRain",
    "rain", "rainfall", "sleet", "hail", "visibilityReduced", "lowVisibility", "blizzard",
    "snowOnTheRoad", "snowOnRoad", "ice", "blackIce", "icyPatches", "icyRoad", "frost",
    "slushOnRoad", "freezingOfWetRoads", "wetIcyRoad", "snowDrifts", "packedSnow", "slipperyRoad",
}
TIPOS_OBSTACULO = {
    "vehicleObstruction", "brokenDownVehicle", "brokenDownHeavyLorry", "obstruction",
    "objectOnTheRoad", "obstructionOnTheRoad", "animalPresence", "spillageOnTheRoad",
    "vehicleStuck", "oilOnRoad", "mudOnRoad", "looseChippings", "emergencyVehicles",
}
TIPOS_TRAFICO = {
    "abnormalTraffic", "stationaryTraffic", "queuingTraffic", "slowTraffic",
    "heavyTraffic", "congestion", "trafficCongestion",
}
TIPOS_OBRAS = {
    "roadMaintenance", "roadworks", "maintenanceWork", "damagedRoadSurface",
    "roadSurfaceInPoorCondition", "infrastructureDamageObstruction",
    "snowploughsInUse", "saltingInProgress", "gritting",
}
CAMPOS_TIPO = ("causeType", "roadMaintenanceType", "accidentType", "abnormalTrafficType",
               "vehicleObstructionType", "obstructionType", "environmentalObstructionType",
               "infrastructureDamageType", "poorEnvironmentType", "weatherRelatedRoadConditionType",
               "nonWeatherRelatedRoadConditionType", "roadOrCarriagewayOrLaneManagementType",
               "winterEquipmentManagementType", "animalPresenceType", "constructionWorkType",
               "speedManagementType", "trafficControlType", "generalInstructionOrMessageToRoadUsersType",
               "driverInstruction", "reroutingManagementType", "roadsideAssistanceType")


def t(v):
    if v is None:
        return None
    if v in TEXTOS:
        return TEXTOS[v]
    return humanizar(v)


# ---------- incidencias DGT ----------

def puntos_de(loc):
    pts = []
    for el in loc.iter():
        pc = hijos(el, "pointCoordinates")
        if not pc:
            continue
        lat = num(texto(pc[0], "latitude"))
        lon = num(texto(pc[0], "longitude"))
        pts.append({
            "papel": local(el.tag),
            "lat": lat, "lon": lon,
            "km": num(texto(el, "kilometerPoint")),
            "provincia": texto(el, "province"),
            "municipio": texto(el, "municipality"),
        })
    return pts


def leer_incidencias(xml_bytes):
    raiz = ET.fromstring(xml_bytes)
    salida = []
    for sit in raiz.iter():
        if local(sit.tag) != "situation":
            continue
        sev_global = texto(sit, "overallSeverity")
        for rec in hijos(sit, "situationRecord"):
            loc = primero(rec, "locationReference")
            if loc is None:
                continue
            pts = puntos_de(loc)
            if not any(en_bbox(p["lat"], p["lon"], BBOX_REGION) for p in pts):
                continue
            tipos = []
            vehiculos = []
            comentarios = []
            for el in rec.iter():
                n = local(el.tag)
                val = (el.text or "").strip()
                if n in CAMPOS_TIPO and val:
                    if val == "_extended":
                        val = el.attrib.get("_extendedValue", val)
                    tipos.append(val)
                elif n == "vehicleType" and val:
                    vehiculos.append(val)
                elif n == "grossVehicleWeight" and val:
                    vehiculos.append(f">{val}t")
            for gc in rec.iter():
                if local(gc.tag) in ("generalPublicComment", "nonGeneralPublicComment"):
                    for v in gc.iter():
                        if local(v.tag) == "value" and v.text and v.text.strip():
                            comentarios.append(v.text.strip())
            carril = None
            lu = primero(loc, "laneUsage")
            if lu is not None and lu.text:
                carril = lu.attrib.get("_extendedValue") if lu.text.strip() == "_extended" else lu.text.strip()
            kms = [p["km"] for p in pts if p["km"] is not None]
            inicio = fecha(texto(rec, "overallStartTime"))
            fin = fecha(texto(rec, "overallEndTime"))
            salida.append({
                "id": rec.attrib.get("id"),
                "situacion": sit.attrib.get("id"),
                "clase": local(rec.attrib.get(XSI_TYPE, "")).split(":")[-1],
                "via": texto(loc, "roadName"),
                "destino": texto(loc, "roadDestination"),
                "sentido": texto(loc, "tpegDirection"),
                "sentidoVia": texto(loc, "tpegDirectionRoad"),
                "puntos": pts,
                "kmIni": min(kms) if kms else None,
                "kmFin": max(kms) if kms else None,
                "tipos": list(dict.fromkeys(tipos)),
                "vehiculos": list(dict.fromkeys(vehiculos)),
                "carril": carril,
                "gravedad": texto(rec, "severity") or sev_global,
                "estadoValidez": texto(rec, "validityStatus"),
                "inicio": iso(inicio),
                "fin": iso(fin),
                "creada": iso(fecha(texto(rec, "situationRecordCreationTime"))),
                "comentarios": list(dict.fromkeys(comentarios)),
            })
    return salida


def solo_pesados(vehiculos):
    if not vehiculos:
        return False
    ligeros = {"anyVehicle", "car", "passengerCar", "carOrLightVehicle"}
    return not any(v in ligeros for v in vehiculos)


TIPOS_OBSTACULO_REAL = TIPOS_OBSTACULO - {"obstruction", "obstructionOnTheRoad"}


def _categoria_y_prioridad(tipos, nivel, causa=None):
    if nivel == 0:
        es_obra = causa in ("roadworks", "damagedRoadSurface") or any(x in TIPOS_OBRAS for x in tipos)
        return ("obras" if es_obra else "otro"), 15
    if any(x in TIPOS_ACCIDENTE for x in tipos):
        return "accidente", 85
    if any(x in TIPOS_METEO for x in tipos):
        return "meteo", 75
    if any(x in TIPOS_OBSTACULO_REAL for x in tipos):
        return "obstaculo", 65
    if any(x in TIPOS_OBSTACULO for x in tipos) and not any(x in TIPOS_OBRAS for x in tipos):
        return "obstaculo", 65
    if any(x in TIPOS_TRAFICO for x in tipos):
        return "trafico", 55
    if any(x in TIPOS_OBRAS for x in tipos):
        return "obras", 30
    return "otro", 40


def clasificar(inc):
    """Devuelve (nivel 0-2, categoria, prioridad, título, detalle) de una incidencia."""
    tipos = inc.get("tipos", [])
    principal = next((x for x in tipos if x not in ("roadMaintenance", "poorEnvironment",
                                                      "infrastructureDamageObstruction",
                                                      "environmentalObstruction", "abnormalTraffic",
                                                      "obstruction")), tipos[0] if tipos else None)
    gestion = next((x for x in tipos if x in TEXTOS and x in (
        "roadClosed", "carriagewayClosures", "laneClosures", "narrowLanes", "singleAlternateLineTraffic",
        "lanesDeviated", "newRoadworksLayout", "contraflow", "doNotUseSpecifiedLanesOrCarriageways",
        "useOfSpecifiedLanesOrCarriagewaysAllowed", "weightRestrictionInOperation",
        "intermittentClosures")), None)
    invierno = next((x for x in tipos if x in ("useSnowChains", "useSnowChainsOrTyres", "winterTyresMandatory",
                                                "snowChainsMandatory", "snowTyresMandatory",
                                                "snowChainsOrTyresMandatory")), None)
    vehiculos = inc.get("vehiculos", [])
    pesados = solo_pesados(vehiculos)
    carril = inc.get("carril")
    carril_menor = carril in ("rightHardShoulder", "leftHardShoulder", "hardShoulder")

    if invierno:
        titulo = t(invierno) + (" para camiones" if pesados else "")
        nivel = 1 if pesados or invierno not in ROJOS else 2
        categoria = "invierno"
        prioridad = 100 if nivel == 2 else 75
    elif gestion in ("roadClosed", "carriagewayClosures") and not pesados:
        titulo, nivel = t(gestion), 2
        categoria, prioridad = "corte", 100
    elif gestion:
        causa = next((x for x in tipos if x in ("roadworks", "accident", "rockfalls", "landslips", "flooding",
                                                  "damagedRoadSurface", "fallenTrees", "vehicleOnFire")), None)
        texto_gestion = t(gestion)
        if gestion == "laneClosures" and carril_menor:
            texto_gestion = "Arcén cortado"
        titulo = f"{t(causa)} · {texto_gestion.lower()}" if causa else texto_gestion
        if gestion in ("roadClosed", "carriagewayClosures"):
            titulo += " (vehículos pesados)"
        es_causa_grave = causa in TIPOS_ACCIDENTE
        nivel = 0 if ((gestion in MENORES or carril_menor or pesados) and not es_causa_grave) else 1
        categoria, prioridad = _categoria_y_prioridad(tipos, nivel, causa=causa)
    else:
        titulo = t(principal) or "Incidencia"
        nivel = 1
        categoria, prioridad = _categoria_y_prioridad(tipos, nivel)

    if inc.get("gravedad") in ("highest", "high") and nivel == 1 and not pesados:
        if gestion in ROJOS:
            nivel, prioridad = 2, 100

    partes = []
    sitio = lugar(inc)
    if inc.get("kmIni") is not None:
        a, b = inc["kmIni"], inc["kmFin"]
        partes.append(f"km {a:g}" if a == b else f"km {a:g} a {b:g}")
    if sitio:
        partes.append(sitio)
    if inc.get("sentidoVia") == "both":
        partes.append("ambos sentidos")
    elif inc.get("destino"):
        partes.append(f"sentido {inc['destino'].title()}")
    if carril and carril != "allLanesCompleteCarriageway":
        partes.append(t(carril))
    return nivel, categoria, prioridad, titulo, " · ".join(p for p in partes if p)


# ---------- cámaras DGT ----------

def leer_camaras(xml_bytes):
    raiz = ET.fromstring(xml_bytes)
    salida = []
    for dev in raiz.iter():
        if local(dev.tag) != "device":
            continue
        if (texto(dev, "typeOfDevice") or "").lower() != "camera":
            continue
        lat = num(texto(dev, "latitude"))
        lon = num(texto(dev, "longitude"))
        if not en_bbox(lat, lon, BBOX_REGION):
            continue
        salida.append({
            "id": dev.attrib.get("id"),
            "via": texto(dev, "roadName"),
            "destino": texto(dev, "roadDestination"),
            "km": num(texto(dev, "kilometerPoint")),
            "provincia": texto(dev, "province"),
            "lat": lat, "lon": lon,
            "url": texto(dev, "deviceUrl"),
            "actualizada": texto(dev, "lastUpdateOfDeviceInformation"),
        })
    return salida


def verificar_imagen(data):
    """Comprueba que la imagen devuelta por la DGT es un fotograma real útil."""
    if not data or not (data.startswith(b"\xff\xd8") or data.startswith(b"\x89PNG")):
        return False, "no_imagen"
    if len(data) < 11500:
        return False, "vacia"
    zratio = len(zlib.compress(data, 6)) / len(data)
    if zratio < 0.76:
        return False, f"uniforme:{zratio:.2f}"
    return True, "ok"


def _camaras_candidatas(zonas, cams):
    candidatas = {}
    for zona in zonas:
        if zona.get("camaras"):
            ids = {str(i) for i in zona["camaras"]}
            lista = [c for c in cams if str(c["id"]) in ids]
        else:
            vias = {norm_via(v) for v in zona["carreteras"]}
            lista = [c for c in cams if norm_via(c["via"]) in vias and en_bbox(c["lat"], c["lon"], zona["bbox"])]
        for c in lista:
            if c.get("url") and c.get("id") is not None:
                candidatas[str(c["id"])] = c
    return list(candidatas.values())


def verificar_camaras(zonas, cams, salud_previa=None, ahora=None):
    """Comprueba salud de cámaras candidatas respetando TTL (2h ok / 1h error)."""
    ahora = ahora or AHORA
    salud = dict(salud_previa or {})
    candidatas = _camaras_candidatas(zonas, cams)
    pendientes = []
    for c in candidatas:
        cid = str(c["id"])
        prev = salud.get(cid)
        if prev and prev.get("ts"):
            ts = fecha(prev["ts"])
            ttl = timedelta(hours=2) if prev.get("ok") else timedelta(hours=1)
            if ts and ahora - ts < ttl:
                continue
        pendientes.append(c)

    if not pendientes:
        return salud, False

    def sondear(c):
        cid = str(c["id"])
        url = c["url"]
        for intento in range(2):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=6) as r:
                    data = r.read()
                    ok, motivo = verificar_imagen(data)
                    return cid, {"ok": ok, "ts": iso(ahora), "motivo": motivo}
            except urllib.error.HTTPError as e:
                return cid, {"ok": False, "ts": iso(ahora), "motivo": f"http:{e.code}"}
            except (urllib.error.URLError, TimeoutError, OSError):
                if intento == 0:
                    time.sleep(0.3)
        return cid, None

    actualizadas = False
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for cid, estado_cam in ex.map(sondear, pendientes):
            if estado_cam is not None:
                salud[cid] = estado_cam
                actualizadas = True
    return salud, actualizadas


def elegir(lista, maximo=8, clave=None):
    """Reparte 'maximo' elementos a lo largo del tramo. Con 'clave' (posición a lo largo
    del tramo) los reparte por distancia, para que no se amontonen donde hay muchas."""
    if maximo <= 0:
        return []
    if len(lista) <= maximo:
        return list(lista)
    if maximo == 1:
        return [lista[len(lista) // 2]]
    if clave is None:
        paso = (len(lista) - 1) / (maximo - 1)
        return [lista[round(i * paso)] for i in range(maximo)]
    pos = [clave(x) for x in lista]
    lo, hi = min(pos), max(pos)
    libres = list(range(len(lista)))
    elegidos = []
    for i in range(maximo):
        objetivo = lo + (hi - lo) * i / (maximo - 1)
        j = min(libres, key=lambda k: abs(pos[k] - objetivo))
        libres.remove(j)
        elegidos.append(lista[j])
    return elegidos


def orden_tramo(zona):
    modo = zona.get("orden", "lat-")
    if modo == "lon-":
        return lambda c: -(c["lon"] or 0)
    if modo == "lon+":
        return lambda c: c["lon"] or 0
    return lambda c: -(c["lat"] or 0)


def hito_de_camara(km, hitos):
    if km is None or not hitos:
        return None
    for ini, fin, nombre in hitos:
        if ini <= km <= fin:
            return nombre
    return None


PROVINCIA_LOCAL = {"ASTURIAS", "PRINCIPADO DE ASTURIAS"}


def lugar(inc):
    p = next((p for p in inc.get("puntos", []) if p.get("municipio")), None) or next(
        (p for p in inc.get("puntos", []) if p.get("provincia")), None)
    if not p:
        return None
    mun = (p.get("municipio") or "").strip()
    prov = (p.get("provincia") or "").strip()
    fuera = prov and prov.upper() not in PROVINCIA_LOCAL
    if mun and fuera and mun.upper() != prov.upper():
        return f"{mun} ({prov})"
    return mun or prov


# ---------- avisos AEMET ----------

NIVELES_AEMET = {"amarillo": 1, "naranja": 2, "rojo": 3}


def en_poligono(lat, lon, poli):
    dentro = False
    j = len(poli) - 1
    for i in range(len(poli)):
        yi, xi = poli[i]
        yj, xj = poli[j]
        if (xi > lon) != (xj > lon) and lat < (yj - yi) * (lon - xi) / ((xj - xi) or 1e-12) + yi:
            dentro = not dentro
        j = i
    return dentro


def leer_cap(xml_bytes, ahora=None):
    ahora = ahora or AHORA
    raiz = ET.fromstring(xml_bytes)
    if (texto(raiz, "msgType") or "").lower() == "cancel":
        return []
    salida = []
    for info in hijos(raiz, "info"):
        if not (texto(info, "language") or "").lower().startswith("es"):
            continue
        params = {}
        for p in hijos(info, "parameter"):
            params[texto(p, "valueName") or ""] = texto(p, "value") or ""
        nivel = (params.get("AEMET-Meteoalerta nivel") or "").lower()
        if nivel not in NIVELES_AEMET:
            continue
        expira = fecha(texto(info, "expires"))
        if expira and expira < ahora:
            continue
        inicio = fecha(texto(info, "onset")) or fecha(texto(info, "effective"))
        fenomeno = params.get("AEMET-Meteoalerta fenomeno", "")
        fenomeno = fenomeno.split(";", 1)[-1] if fenomeno else ""
        if not fenomeno:
            m = re.search(r"[Aa]viso (?:especial )?de (.+?) de nivel", texto(info, "event") or "")
            fenomeno = m.group(1) if m else (texto(info, "event") or "")
        fenomeno = fenomeno[:1].upper() + fenomeno[1:]
        if "costero" in fenomeno.lower():
            continue
        for area in hijos(info, "area"):
            zona = None
            for g in hijos(area, "geocode"):
                if "zona" in (texto(g, "valueName") or "").lower():
                    zona = texto(g, "value")
            if zona and zona.upper().endswith("C"):
                continue
            poli = []
            for par in (texto(area, "polygon") or "").split():
                la, _, lo = par.partition(",")
                if num(la) is not None and num(lo) is not None:
                    poli.append((float(la), float(lo)))
            salida.append({
                "zona": zona,
                "zonaNombre": texto(area, "areaDesc"),
                "nivel": nivel,
                "nivelNum": NIVELES_AEMET[nivel],
                "fenomeno": fenomeno,
                "titulo": texto(info, "event"),
                "texto": texto(info, "description"),
                "probabilidad": params.get("AEMET-Meteoalerta probabilidad"),
                "inicio": iso(inicio),
                "fin": iso(expira),
                "ahora": bool(inicio is None or inicio <= ahora),
                "poligono": poli,
            })
    return salida


def refrescar_avisos_cache(lista, ahora=None):
    """Filtra avisos caducados y recalcula el flag 'ahora' respecto a la hora actual."""
    ahora = ahora or AHORA
    vigentes = []
    for a in lista or []:
        expira = fecha(a.get("fin"))
        if expira and expira < ahora:
            continue
        ini = fecha(a.get("inicio"))
        item = dict(a)
        item["ahora"] = bool(ini is None or ini <= ahora)
        vigentes.append(item)
    return vigentes


def _consolidar_avisos(avisos, ahora=None):
    ahora = ahora or AHORA
    vistos, unicos = set(), []
    for a in sorted(avisos, key=lambda a: (a["zona"] or "", a["fenomeno"], a["nivelNum"], a["inicio"] or "")):
        k = (a["zona"], a["fenomeno"], a["inicio"], a["fin"])
        if k in vistos:
            continue
        vistos.add(k)
        prev = unicos[-1] if unicos else None
        # AEMET parte un mismo aviso en tramos seguidos: se unen en uno
        if (prev and (prev["zona"], prev["fenomeno"], prev["nivel"]) == (a["zona"], a["fenomeno"], a["nivel"])
                and prev["fin"] and a["inicio"]
                and fecha(a["inicio"]) <= fecha(prev["fin"]) + timedelta(minutes=2)):
            if (fecha(a["fin"]) or ahora) > (fecha(prev["fin"]) or ahora):
                prev["fin"] = a["fin"]
            prev["ahora"] = prev["ahora"] or a["ahora"]
            continue
        unicos.append(dict(a))
    unicos.sort(key=lambda a: (-a["nivelNum"], a["inicio"] or ""))
    return unicos


def leer_avisos(clave, prev_por_area=None, ahora=None):
    ahora = ahora or AHORA
    prev_por_area = prev_por_area or {}
    por_area = {}
    errores_areas = {}
    avisos = []
    areas_ok = 0

    for idx, area in enumerate(AREAS_AEMET):
        if idx > 0:
            time.sleep(0.4)
        try:
            meta = json.loads(
                descargar(URL_AEMET.format(area=area), {"api_key": clave, "Accept": "application/json"},
                          intentos=2, espera=3, timeout=30).decode("latin-1")
            )
            if meta.get("estado") == 404 or not meta.get("datos"):
                print(f"  AEMET área {area}: sin avisos ({meta.get('descripcion')})")
                por_area[area] = []
                areas_ok += 1
                continue
            if meta.get("estado") not in (200, None):
                raise RuntimeError(f"AEMET área {area}: {meta}")
            datos = descargar(meta["datos"], intentos=2, espera=3, timeout=30)
            area_avisos = []
            try:
                with tarfile.open(fileobj=io.BytesIO(datos), mode="r:*") as tar:
                    for m in tar.getmembers():
                        if m.isfile() and m.name.lower().endswith(".xml"):
                            area_avisos.extend(leer_cap(tar.extractfile(m).read(), ahora=ahora))
            except tarfile.ReadError:
                area_avisos.extend(leer_cap(datos, ahora=ahora))
            por_area[area] = area_avisos
            avisos.extend(area_avisos)
            areas_ok += 1
        except Exception as e:  # noqa: BLE001
            errores_areas[area] = str(e)[:120]
            print(f"  aviso AEMET área {area}: {e}", file=sys.stderr)
            if area in prev_por_area:
                reutil = refrescar_avisos_cache(prev_por_area[area], ahora=ahora)
                por_area[area] = reutil
                avisos.extend(reutil)

    if areas_ok == 0 and not prev_por_area:
        raise RuntimeError(f"AEMET sin respuesta en todas las áreas: {errores_areas}")

    return _consolidar_avisos(avisos, ahora=ahora), por_area, errores_areas


# ---------- composición ----------

def zona_de_incidencia(inc, zona):
    vias = {norm_via(v) for v in zona["carreteras"]}
    if norm_via(inc["via"]) not in vias:
        return False
    return any(en_bbox(p["lat"], p["lon"], zona["bbox"]) for p in inc["puntos"])


def _fusionar_espejo(existente, nuevo):
    c1, c2 = existente.get("_carril"), nuevo.get("_carril")
    if c1 and c2 and c1 != c2:
        det = existente["detalle"]
        if {c1, c2} <= {"leftLane", "rightLane"}:
            det = re.sub(r"carril (?:izquierdo|derecho)", "ambos carriles", det)
        elif {c1, c2} <= {"leftHardShoulder", "rightHardShoulder"}:
            det = re.sub(r"arcén (?:izquierdo|derecho)", "ambos arcenes", det)
        existente["detalle"] = det
        existente["_carril"] = "ambos"
    s1, s2 = existente.get("_sitio"), nuevo.get("_sitio")
    if s1 and s2 and s1 != s2 and s2 not in existente["detalle"]:
        existente["detalle"] = existente["detalle"].replace(s1, f"{s1} / {s2}", 1)
        existente["_sitio"] = f"{s1} / {s2}"
    if nuevo.get("comentario") and not existente.get("comentario"):
        existente["comentario"] = nuevo["comentario"]


def _agrupar_obras(activas):
    grupos = {}
    for item in activas:
        if item["categoria"] == "obras":
            k = (norm_via(item["via"]), item["titulo"], item["nivel"])
            grupos.setdefault(k, []).append(item)

    salida = []
    emitidos = set()
    for item in activas:
        if item["categoria"] != "obras":
            salida.append(item)
            continue
        k = (norm_via(item["via"]), item["titulo"], item["nivel"])
        lista = grupos[k]
        if len(lista) < 3:
            salida.append(item)
            continue
        if k in emitidos:
            continue
        emitidos.add(k)
        ordenada = sorted(
            lista,
            key=lambda x: (x["_kmIni"] if x["_kmIni"] is not None else 1e9,
                           x["_kmFin"] if x["_kmFin"] is not None else 1e9),
        )
        kms = [v for x in ordenada for v in (x["_kmIni"], x["_kmFin"]) if v is not None]
        detalle = f"km {min(kms):g} a {max(kms):g} · {len(ordenada)} tramos" if kms else f"{len(ordenada)} tramos"
        lats = [x["lat"] for x in ordenada if x["lat"] is not None]
        lons = [x["lon"] for x in ordenada if x["lon"] is not None]
        inicios = [x["inicio"] for x in ordenada if x["inicio"]]
        fines = [x["fin"] for x in ordenada if x["fin"]]
        tramos = [
            {
                "detalle": x["detalle"],
                "inicio": x["inicio"],
                "fin": x["fin"],
                "comentario": x["comentario"],
                "lat": x["lat"],
                "lon": x["lon"],
            }
            for x in ordenada
        ]
        salida.append({
            "id": ordenada[0]["id"],
            "nivel": ordenada[0]["nivel"],
            "categoria": "obras",
            "prioridad": ordenada[0]["prioridad"],
            "titulo": ordenada[0]["titulo"],
            "detalle": detalle,
            "lat": round(sum(lats) / len(lats), 6) if lats else None,
            "lon": round(sum(lons) / len(lons), 6) if lons else None,
            "via": ordenada[0]["via"],
            "inicio": max(inicios) if inicios else None,
            "fin": max(fines) if fines else None,
            "comentario": None,
            "agrupadas": len(ordenada),
            "tramos": tramos,
        })
    return salida


def _limpiar_item(item):
    return {k: v for k, v in item.items() if not k.startswith("_")}


def _ts_inicio(item):
    d = fecha(item.get("inicio"))
    return d.timestamp() if d else 0.0


def _seleccionar_camaras(zona, cams, camaras_salud):
    vias = {norm_via(v) for v in zona["carreteras"]}
    if zona.get("camaras"):
        ids = [str(i) for i in zona["camaras"]]
        sel = [c for c in cams if str(c["id"]) in ids and c.get("url")]
        return sel

    clave = orden_tramo(zona)
    todas = sorted(
        [c for c in cams if c.get("url") and norm_via(c["via"]) in vias and en_bbox(c["lat"], c["lon"], zona["bbox"])],
        key=clave,
    )
    maximo = zona.get("maxCamaras", 8)
    salud = camaras_salud or {}
    sanas = [c for c in todas if salud.get(str(c["id"]), {}).get("ok") is True]
    desconocidas = [c for c in todas if str(c["id"]) not in salud]
    rotas = [c for c in todas if salud.get(str(c["id"]), {}).get("ok") is False]

    def escoger(pool, cuota):
        if not pool or cuota <= 0:
            return []
        foco = zona.get("foco")
        if foco:
            dentro = [c for c in pool if en_bbox(c["lat"], c["lon"], foco["bbox"])]
            fuera = [c for c in pool if c not in dentro]
            n_foco = min(foco.get("camaras", cuota // 2), len(dentro))
            eleg = elegir(dentro, n_foco, clave) + elegir(fuera, cuota - n_foco, clave)
            if len(eleg) < cuota:
                resto = [c for c in pool if c not in eleg]
                eleg += elegir(resto, cuota - len(eleg), clave)
            return eleg
        return elegir(pool, cuota, clave)

    minimo = min(maximo, len(todas))
    if len(sanas) >= minimo:
        sel = escoger(sanas, maximo)
    elif len(sanas) + len(desconocidas) >= minimo:
        sel = escoger(sorted(sanas + desconocidas, key=clave), maximo)
    else:
        sel = escoger(sanas, maximo)
        if len(sel) < minimo and desconocidas:
            sel += elegir(desconocidas, minimo - len(sel), clave)
        if len(sel) < minimo and rotas:
            sel += elegir(rotas, minimo - len(sel), clave)
    sel.sort(key=clave)
    return sel


def resumen_zona(zona, incs, cams, avisos, camaras_salud=None, ahora=None):
    ahora = ahora or AHORA
    activas, programadas = [], []
    limite = ahora + timedelta(days=7)
    vistos_act = {}
    vistos_prog = {}

    for inc in incs:
        if not zona_de_incidencia(inc, zona):
            continue
        ini, fin = fecha(inc["inicio"]), fecha(inc["fin"])
        if fin and fin < ahora:
            continue
        nivel, categoria, prioridad, titulo, detalle = clasificar(inc)
        p0 = next((p for p in inc["puntos"] if p["lat"] is not None), {})
        item = {
            "id": inc["id"],
            "nivel": nivel,
            "categoria": categoria,
            "prioridad": prioridad,
            "titulo": titulo,
            "detalle": detalle,
            "lat": p0.get("lat"),
            "lon": p0.get("lon"),
            "via": inc["via"],
            "inicio": inc["inicio"],
            "fin": inc["fin"],
            "comentario": " ".join(inc["comentarios"])[:280] or None,
            "_kmIni": inc.get("kmIni"),
            "_kmFin": inc.get("kmFin"),
            "_carril": inc.get("carril"),
            "_sitio": lugar(inc),
        }
        es_prog = bool(ini and ini > ahora)
        if es_prog and ini > limite:
            continue
        destino = programadas if es_prog else activas
        vistos = vistos_prog if es_prog else vistos_act
        if inc.get("kmIni") is not None and inc.get("kmFin") is not None:
            k_dedup = (norm_via(inc["via"]), titulo, inc["kmIni"], inc["kmFin"])
        else:
            k_dedup = (norm_via(inc["via"]), titulo, detalle)
        if k_dedup in vistos:
            _fusionar_espejo(vistos[k_dedup], item)
        else:
            vistos[k_dedup] = item
            destino.append(item)

    activas.sort(key=lambda x: (-x["nivel"], -x["prioridad"], -_ts_inicio(x)))
    activas = [_limpiar_item(x) for x in _agrupar_obras(activas)]
    programadas.sort(key=lambda x: x["inicio"] or "")
    programadas = [_limpiar_item(x) for x in programadas]

    sel = _seleccionar_camaras(zona, cams, camaras_salud)
    hitos = zona.get("hitos")
    camaras = [
        {
            "id": c["id"],
            "via": c["via"],
            "km": c["km"],
            "destino": c["destino"],
            "provincia": c.get("provincia"),
            "hito": hito_de_camara(c["km"], hitos),
            "url": c["url"],
            "lat": c["lat"],
            "lon": c["lon"],
        }
        for c in sel if c.get("url")
    ]

    codigos = set(zona.get("aemet", []))
    av = [a for a in avisos if a["zona"] in codigos
          or any(en_poligono(la, lo, a["poligono"]) for la, lo in zona["puntos"])]
    av_salida = [{k: v for k, v in a.items() if k != "poligono"} for a in av]

    nivel = max([i["nivel"] for i in activas], default=0)
    graves = [i for i in activas if i["nivel"] == nivel and nivel > 0]
    solo_obras = bool(nivel == 1 and graves and all(i["categoria"] == "obras" for i in graves))
    if nivel == 2:
        estado, linea = "Cortes", graves[0]["titulo"]
        if any("adena" in i["titulo"] for i in graves):
            estado = "Cadenas"
        elif any("ortad" in i["titulo"] for i in graves):
            estado = "Cortada"
    elif solo_obras:
        estado, linea = "Obras", graves[0]["titulo"]
    elif nivel == 1:
        estado, linea = "Precaución", graves[0]["titulo"]
    elif activas:
        estado, linea = "Sin incidencias graves", activas[0]["titulo"]
    else:
        estado, linea = "Sin incidencias", "Circulación normal"

    return {
        "id": zona["id"],
        "nombre": zona["nombre"],
        "titulo": zona.get("titulo", zona["nombre"]),
        "tipo": zona["tipo"],
        "carreteras": zona["carreteras"],
        "tramo": zona.get("tramo"),
        "centro": zona["puntos"][0],
        "bbox": zona["bbox"],
        "alternativas": zona.get("alternativas", []),
        "nivel": nivel,
        "soloObras": solo_obras,
        "estado": estado,
        "resumen": linea,
        "incidencias": activas,
        "programadas": programadas,
        "camaras": camaras,
        "avisos": av_salida,
    }


def _leer_cache_previa(carpeta_previo):
    if not carpeta_previo:
        return {}, None
    p = Path(carpeta_previo)
    previo = {}
    ruta_gz = p / "cache.json.gz"
    ruta_json = p / "cache.json"
    if ruta_gz.exists():
        try:
            previo = json.loads(gzip.decompress(ruta_gz.read_bytes()).decode("utf-8"))
        except (OSError, json.JSONDecodeError):
            previo = {}
    elif ruta_json.exists():
        try:
            previo = json.loads(ruta_json.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            previo = {}
    estado_prev = None
    ruta_estado = p / "estado.json"
    if ruta_estado.exists():
        try:
            estado_prev = json.loads(ruta_estado.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            estado_prev = None
    return previo, estado_prev


def _estado_comparable(d):
    copia = copy.deepcopy(d)
    copia.pop("actualizado", None)
    for f in (copia.get("fuentes") or {}).values():
        if isinstance(f, dict):
            f.pop("hora", None)
    return copia


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--salida", default="out")
    ap.add_argument("--previo", default=None)
    ap.add_argument("--sin-comprobar-camaras", action="store_true")
    ap.add_argument("--solo-si-cambia", action="store_true")
    args = ap.parse_args()
    salida = Path(args.salida)
    salida.mkdir(parents=True, exist_ok=True)
    no_push = salida / "NO_PUSH"
    if no_push.exists():
        no_push.unlink()

    zonas = json.loads((RAIZ / "zonas.json").read_text(encoding="utf-8"))["zonas"]

    previo, estado_prev = _leer_cache_previa(args.previo)
    cache_previa = previo.get("_cache", {})
    fuentes_previas = previo.get("fuentes", {})
    fuentes, cache = {}, {}

    def bajar_dgt(nombre, url):
        xml_bytes = descargar(url, {"Accept": "application/xml"})
        datos = leer_incidencias(xml_bytes) if nombre == "incidencias" else leer_camaras(xml_bytes)
        if not datos and len(cache_previa.get(nombre, [])) >= 10:
            raise RuntimeError(f"respuesta DGT de {nombre} vacía")
        return datos

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        f_inc = ex.submit(bajar_dgt, "incidencias", URL_INCIDENCIAS)
        f_cam = ex.submit(bajar_dgt, "camaras", URL_CAMARAS)
        for nombre, fut in (("incidencias", f_inc), ("camaras", f_cam)):
            try:
                datos = fut.result()
                fuentes[nombre] = {"ok": True, "hora": iso(AHORA), "n": len(datos)}
                cache[nombre] = datos
            except Exception as e:  # noqa: BLE001
                print(f"ERROR {nombre}: {e}", file=sys.stderr)
                ant = fuentes_previas.get(nombre, {})
                fuentes[nombre] = {"ok": False, "hora": ant.get("hora"), "error": str(e)[:200], "n": ant.get("n", 0)}
                cache[nombre] = cache_previa.get(nombre, [])
            print(f"{nombre}: {fuentes[nombre]}")

    salud_previa = cache_previa.get("camarasSalud", {})
    if args.sin_comprobar_camaras:
        camaras_salud, refresco_salud = salud_previa, False
    else:
        camaras_salud, refresco_salud = verificar_camaras(zonas, cache["camaras"], salud_previa, ahora=AHORA)
        n_ok = sum(1 for v in camaras_salud.values() if v.get("ok"))
        n_mal = sum(1 for v in camaras_salud.values() if not v.get("ok"))
        print(f"camarasSalud: ok={n_ok}, no_utiles={n_mal}, refresco={refresco_salud}")
    cache["camarasSalud"] = camaras_salud

    clave = os.environ.get("AEMET_API_KEY", "").strip()
    prev_av = fuentes_previas.get("avisos", {})
    hora_av = fecha(prev_av.get("hora"))
    refresco_avisos = False
    if clave and prev_av.get("ok") and cache_previa.get("avisos") is not None and hora_av \
            and AHORA - hora_av < timedelta(minutes=25):
        # AEMET renueva los avisos pocas veces al día y la clave se comparte con la app de costa:
        # se piden como mucho cada 25-30 minutos para no pasar su límite de peticiones
        fuentes["avisos"] = prev_av
        cache["avisos"] = refrescar_avisos_cache(cache_previa["avisos"], ahora=AHORA)
        if cache_previa.get("avisosPorArea"):
            cache["avisosPorArea"] = {
                area: refrescar_avisos_cache(lst, ahora=AHORA)
                for area, lst in cache_previa["avisosPorArea"].items()
            }
        print(f"avisos: reutilizados de {prev_av.get('hora')}")
    elif clave:
        refresco_avisos = True
        try:
            av_unicos, por_area, errores_areas = leer_avisos(
                clave, prev_por_area=cache_previa.get("avisosPorArea"), ahora=AHORA
            )
            fuentes["avisos"] = {"ok": True, "hora": iso(AHORA), "n": len(av_unicos)}
            if errores_areas:
                fuentes["avisos"]["parcial"] = errores_areas
            cache["avisos"] = av_unicos
            cache["avisosPorArea"] = por_area
        except Exception as e:  # noqa: BLE001
            print(f"ERROR avisos: {e}", file=sys.stderr)
            ant = fuentes_previas.get("avisos", {})
            fuentes["avisos"] = {"ok": False, "hora": ant.get("hora"), "error": str(e)[:200], "n": ant.get("n", 0)}
            cache["avisos"] = refrescar_avisos_cache(cache_previa.get("avisos", []), ahora=AHORA)
            if cache_previa.get("avisosPorArea"):
                cache["avisosPorArea"] = cache_previa["avisosPorArea"]
        print(f"avisos: {fuentes['avisos']}")
    else:
        fuentes["avisos"] = {"ok": False, "hora": None, "error": "Falta el secreto AEMET_API_KEY", "n": 0}
        cache["avisos"] = []

    res = [resumen_zona(z, cache["incidencias"], cache["camaras"], cache["avisos"], camaras_salud, ahora=AHORA)
           for z in zonas]
    # avisos AEMET que afectan a alguna zona, para el banner
    vistos, banner = set(), []
    for z in res:
        for a in z["avisos"]:
            k = (a["zona"], a["fenomeno"], a["inicio"])
            if k not in vistos:
                vistos.add(k)
                banner.append({**a, "zonas": [x["nombre"] for x in res if any(
                    (b["zona"], b["fenomeno"], b["inicio"]) == k for b in x["avisos"])]})
    banner.sort(key=lambda a: (not a["ahora"], -a["nivelNum"], a["inicio"] or ""))

    estado = {
        "actualizado": iso(AHORA),
        "fuentes": fuentes,
        "avisos": banner,
        "zonas": res,
    }
    (salida / "estado.json").write_text(json.dumps(estado, ensure_ascii=False, separators=(",", ":")),
                                        encoding="utf-8")
    # copia comprimida con datos en bruto para revisar y para reutilizar si una fuente falla
    cache_bytes = json.dumps({"_cache": cache, "fuentes": fuentes}, ensure_ascii=False).encode("utf-8")
    (salida / "cache.json.gz").write_bytes(gzip.compress(cache_bytes, compresslevel=6))
    # resumen de depuración: todas las vías de la región con incidencias o cámaras
    vias = {}
    for inc in cache["incidencias"]:
        vias.setdefault(inc["via"], {"incidencias": 0, "camaras": 0, "tipos": set()})
        vias[inc["via"]]["incidencias"] += 1
        vias[inc["via"]]["tipos"].update(inc["tipos"])
    for c in cache["camaras"]:
        vias.setdefault(c["via"], {"incidencias": 0, "camaras": 0, "tipos": set()})
        vias[c["via"]]["camaras"] += 1
    (salida / "vias.json").write_text(json.dumps(
        {str(k): {**v, "tipos": sorted(v["tipos"])} for k, v in sorted(vias.items(), key=lambda x: str(x[0]))},
        ensure_ascii=False, indent=1), encoding="utf-8")

    if args.solo_si_cambia and estado_prev:
        hora_prev = fecha(estado_prev.get("actualizado"))
        sin_cambios = _estado_comparable(estado) == _estado_comparable(estado_prev)
        if sin_cambios and hora_prev and AHORA - hora_prev < timedelta(minutes=25) \
                and not refresco_avisos and not refresco_salud:
            no_push.write_text("sin cambios\n", encoding="utf-8")
            print("sin cambios relevantes: NO_PUSH")

    print(f"ok: {len(res)} zonas, {sum(len(z['incidencias']) for z in res)} incidencias, "
          f"{sum(len(z['camaras']) for z in res)} cámaras, {len(banner)} avisos")


if __name__ == "__main__":
    main()
