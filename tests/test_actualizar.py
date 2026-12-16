import gzip
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))

import actualizar  # noqa: E402


class TestZonasJson(unittest.TestCase):
    def test_integridad_zonas(self):
        data = json.loads((RAIZ / "zonas.json").read_text(encoding="utf-8"))
        zonas = data["zonas"]
        self.assertGreaterEqual(len(zonas), 18)
        ids = [z["id"] for z in zonas]
        self.assertEqual(len(ids), len(set(ids)), "IDs de zona duplicados")
        id_set = set(ids)
        b_reg = actualizar.BBOX_REGION

        for z in zonas:
            for campo in ("id", "nombre", "tipo", "carreteras", "bbox", "puntos"):
                self.assertIn(campo, z)
            self.assertIn(z["tipo"], {"huerna", "puerto", "autovia", "limitrofe"})
            la0, lo0, la1, lo1 = z["bbox"]
            self.assertLess(la0, la1, f"bbox lat inválida en {z['id']}")
            self.assertLess(lo0, lo1, f"bbox lon inválida en {z['id']}")
            self.assertTrue(len(z["carreteras"]) >= 1)
            self.assertTrue(len(z["puntos"]) >= 1)
            for la, lo in z["puntos"]:
                self.assertTrue(
                    actualizar.en_bbox(la, lo, b_reg),
                    f"Punto ({la}, {lo}) fuera de BBOX_REGION en {z['id']}",
                )
            for alt in z.get("alternativas", []):
                self.assertIn(alt, id_set, f"Alternativa desconocida {alt} en {z['id']}")
            for hito in z.get("hitos", []):
                self.assertEqual(len(hito), 3)
                self.assertLess(hito[0], hito[1], f"Hito inválido en {z['id']}")


class TestClasificarYResumen(unittest.TestCase):
    def _inc(self, id_="1", via="AP-66", tipos=None, km_ini=80.0, km_fin=81.0,
             carril=None, vehiculos=None, gravedad="medium", inicio="2026-12-16T08:00:00Z",
             fin=None, mun="Lena", prov="Asturias", lat=42.99, lon=-5.82):
        return {
            "id": id_,
            "via": via,
            "destino": None,
            "sentidoVia": None,
            "puntos": [{"papel": "from", "lat": lat, "lon": lon, "km": km_ini, "provincia": prov, "municipio": mun}],
            "kmIni": km_ini,
            "kmFin": km_fin,
            "tipos": tipos or [],
            "vehiculos": vehiculos or [],
            "carril": carril,
            "gravedad": gravedad,
            "inicio": inicio,
            "fin": fin,
            "comentarios": [],
        }

    def test_traducciones_y_prioridad(self):
        n, cat, prio, tit, _ = actualizar.clasificar(self._inc(tipos=["poorEnvironment", "badWeather"]))
        self.assertEqual((n, cat, tit), (1, "meteo", "Mal tiempo"))
        self.assertEqual(prio, 75)

        n, cat, prio, tit, _ = actualizar.clasificar(self._inc(tipos=["frost"]))
        self.assertEqual((n, cat, tit), (1, "meteo", "Helada"))

        n, cat, prio, tit, _ = actualizar.clasificar(self._inc(tipos=["obstructionOnTheRoad"]))
        self.assertEqual((n, cat, tit), (1, "obstaculo", "Obstáculo en la calzada"))
        self.assertEqual(prio, 65)

        # roadworks + obstructionOnTheRoad se mantiene como obras (no obstáculo inesperado)
        n, cat, prio, tit, _ = actualizar.clasificar(
            self._inc(tipos=["roadMaintenance", "roadworks", "obstructionOnTheRoad"])
        )
        self.assertEqual((n, cat, prio, tit), (1, "obras", 30, "Obras"))

        # Cadenas para camiones no dispara nivel 2 rojo general
        n, cat, prio, tit, _ = actualizar.clasificar(
            self._inc(tipos=["useSnowChains"], vehiculos=["heavyLorry"])
        )
        self.assertEqual((n, cat, prio, tit), (1, "invierno", 75, "Cadenas obligatorias para camiones"))

        # Arcén cortado es menor (nivel 0)
        n, cat, prio, tit, det = actualizar.clasificar(
            self._inc(tipos=["roadworks", "laneClosures"], carril="rightHardShoulder")
        )
        self.assertEqual((n, cat, prio, tit), (0, "obras", 15, "Obras · arcén cortado"))
        self.assertIn("arcén derecho", det)

    def test_orden_dedup_agrupacion_y_camaras_sanas(self):
        ahora = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
        zona = {
            "id": "huerna",
            "nombre": "Huerna",
            "tipo": "huerna",
            "carreteras": ["AP-66"],
            "bbox": [42.5, -5.96, 43.1, -5.5],
            "puntos": [[42.97, -5.85]],
            "alternativas": ["pajares"],
            "maxCamaras": 2,
            "hitos": [[75, 85, "Túnel del Negrón"], [85, 100, "Caldas de Luna"]],
        }
        incs = [
            # Dos obras espejo en el mismo tramo distinto carril -> 1 entrada fusionada
            self._inc(id_="o1a", km_ini=78.0, km_fin=79.0, tipos=["roadworks", "laneClosures"], carril="leftLane"),
            self._inc(id_="o1b", km_ini=78.0, km_fin=79.0, tipos=["roadworks", "laneClosures"], carril="rightLane"),
            # Otras 2 obras en tramos distintos -> total 3 obras -> se agrupan
            self._inc(id_="o2", km_ini=81.0, km_fin=82.0, tipos=["roadworks", "laneClosures"], carril="leftLane"),
            self._inc(id_="o3", km_ini=85.0, km_fin=86.0, tipos=["roadworks", "laneClosures"], carril="leftLane"),
            # Niebla más reciente -> debe ir #1 y liderar resumen
            self._inc(id_="n1", km_ini=90.0, km_fin=95.0, tipos=["fog"], inicio="2026-12-16T09:30:00Z"),
        ]
        cams = [
            {"id": "1", "via": "AP-66", "km": 78.0, "destino": "LEON", "provincia": "Asturias",
             "lat": 43.00, "lon": -5.82, "url": "https://etraffic.dgt.es/camarasEtraffic/1.jpg"},
            {"id": "2", "via": "AP-66", "km": 82.0, "destino": "GIJON", "provincia": "Asturias",
             "lat": 42.98, "lon": -5.83, "url": "https://etraffic.dgt.es/camarasEtraffic/2.jpg"},
            {"id": "3", "via": "AP-66", "km": 92.0, "destino": "GIJON", "provincia": "León",
             "lat": 42.90, "lon": -5.85, "url": "https://etraffic.dgt.es/camarasEtraffic/3.jpg"},
        ]
        salud = {
            "1": {"ok": False, "motivo": "vacia"},
            "2": {"ok": True, "motivo": "ok"},
            "3": {"ok": True, "motivo": "ok"},
        }
        res = actualizar.resumen_zona(zona, incs, cams, [], camaras_salud=salud, ahora=ahora)
        self.assertEqual(res["resumen"], "Niebla")
        self.assertEqual(res["estado"], "Precaución")
        self.assertFalse(res["soloObras"])
        self.assertEqual(res["alternativas"], ["pajares"])
        self.assertEqual(len(res["incidencias"]), 2)
        self.assertEqual(res["incidencias"][0]["titulo"], "Niebla")
        grupo = res["incidencias"][1]
        self.assertEqual(grupo["agrupadas"], 3)
        self.assertEqual(len(grupo["tramos"]), 3)
        self.assertIn("ambos carriles", grupo["tramos"][0]["detalle"])
        self.assertEqual([c["id"] for c in res["camaras"]], ["2", "3"])
        self.assertEqual(res["camaras"][0]["hito"], "Túnel del Negrón")
        self.assertEqual(res["camaras"][1]["hito"], "Caldas de Luna")

    def test_solo_obras_cambia_estado(self):
        ahora = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
        zona = {
            "id": "a64", "nombre": "A-64", "tipo": "autovia", "carreteras": ["A-64"],
            "bbox": [43.3, -5.9, 43.5, -5.4], "puntos": [[43.4, -5.6]],
        }
        incs = [self._inc(via="A-64", lat=43.4, lon=-5.6, tipos=["roadworks", "laneClosures"], carril="rightLane")]
        res = actualizar.resumen_zona(zona, incs, [], [], ahora=ahora)
        self.assertTrue(res["soloObras"])
        self.assertEqual(res["estado"], "Obras")
        self.assertEqual(res["nivel"], 1)


class TestSaludImagenes(unittest.TestCase):
    def test_verificar_imagen(self):
        self.assertFalse(actualizar.verificar_imagen(b"")[0])
        self.assertFalse(actualizar.verificar_imagen(b"<html>error</html>")[0])
        # JPEG demasiado pequeño (negro de ~8KB)
        self.assertFalse(actualizar.verificar_imagen(b"\xff\xd8" + b"\x00" * 8200)[0])
        # JPEG grande pero altamente compresible (placeholder uniforme)
        self.assertFalse(actualizar.verificar_imagen(b"\xff\xd8" + b"\x11" * 32000)[0])
        # JPEG grande con alta entropía
        pseudo = b"\xff\xd8" + os.urandom(25000)
        self.assertTrue(actualizar.verificar_imagen(pseudo)[0])


class TestAemetYSanity(unittest.TestCase):
    def test_leer_cap_excluye_costeros_y_caducados(self):
        ahora = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
        cap_xml = b"""<?xml version="1.0" encoding="utf-8"?>
<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2">
  <msgType>Alert</msgType>
  <info>
    <language>es-ES</language>
    <event>Aviso de nevadas de nivel amarillo</event>
    <onset>2026-12-16T08:00:00Z</onset>
    <expires>2026-12-16T20:00:00Z</expires>
    <description>5 cm</description>
    <parameter><valueName>AEMET-Meteoalerta nivel</valueName><value>amarillo</value></parameter>
    <parameter><valueName>AEMET-Meteoalerta fenomeno</valueName><value>04;Nevadas</value></parameter>
    <area>
      <areaDesc>Cordillera</areaDesc>
      <polygon>43.0,-5.8 43.0,-5.7 42.9,-5.7</polygon>
      <geocode><valueName>AEMET-Meteoalerta zona</valueName><value>633305</value></geocode>
    </area>
    <area>
      <areaDesc>Costa</areaDesc>
      <polygon>43.5,-5.8 43.5,-5.7 43.4,-5.7</polygon>
      <geocode><valueName>AEMET-Meteoalerta zona</valueName><value>633301C</value></geocode>
    </area>
  </info>
  <info>
    <language>es-ES</language>
    <event>Aviso de costeros de nivel amarillo</event>
    <onset>2026-12-16T08:00:00Z</onset>
    <expires>2026-12-16T20:00:00Z</expires>
    <parameter><valueName>AEMET-Meteoalerta nivel</valueName><value>amarillo</value></parameter>
    <parameter><valueName>AEMET-Meteoalerta fenomeno</valueName><value>06;Costeros</value></parameter>
    <area>
      <areaDesc>Litoral</areaDesc>
      <geocode><valueName>AEMET-Meteoalerta zona</valueName><value>633302</value></geocode>
    </area>
  </info>
</alert>"""
        res = actualizar.leer_cap(cap_xml, ahora=ahora)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["zona"], "633305")
        self.assertTrue(res[0]["ahora"])

    def test_refrescar_avisos_cache(self):
        ahora = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        cache_av = [
            {"zona": "1", "inicio": "2026-12-16T11:00:00Z", "fin": "2026-12-16T18:00:00Z", "ahora": False},
            {"zona": "2", "inicio": "2026-12-16T06:00:00Z", "fin": "2026-12-16T10:00:00Z", "ahora": True},
        ]
        vig = actualizar.refrescar_avisos_cache(cache_av, ahora=ahora)
        self.assertEqual(len(vig), 1)
        self.assertEqual(vig[0]["zona"], "1")
        self.assertTrue(vig[0]["ahora"])

    def test_leer_avisos_degradacion_por_area(self):
        ahora = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
        prev = {
            "67": [{
                "zona": "672401", "zonaNombre": "León", "nivel": "amarillo", "nivelNum": 1,
                "fenomeno": "Nieblas", "titulo": "Aviso de nieblas", "texto": "",
                "probabilidad": "40-70%", "inicio": "2026-12-16T09:00:00Z",
                "fin": "2026-12-16T15:00:00Z", "ahora": True, "poligono": [],
            }]
        }

        def fake_descargar(url, *args, **kwargs):
            if "/area/67" in url:
                raise RuntimeError("429 Too Many Requests")
            return json.dumps({"estado": 404, "descripcion": "sin avisos"}).encode("latin-1")

        with mock.patch.object(actualizar, "descargar", side_effect=fake_descargar), \
             mock.patch.object(actualizar.time, "sleep"):
            unicos, por_area, errores = actualizar.leer_avisos("clave", prev_por_area=prev, ahora=ahora)

        self.assertIn("67", errores)
        self.assertEqual(len(unicos), 1)
        self.assertEqual(unicos[0]["zona"], "672401")
        self.assertEqual(por_area["63"], [])

    def test_sanity_check_dgt_preserva_cache_previa(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            prev_dir = tmp_p / "previo"
            out_dir = tmp_p / "out"
            prev_dir.mkdir()
            prev_incs = [{"id": str(i), "via": "A-66", "puntos": [], "tipos": [], "vehiculos": [],
                          "carril": None, "gravedad": None, "inicio": None, "fin": None, "comentarios": []}
                         for i in range(12)]
            prev_cams = [{"id": str(i), "via": "A-66", "km": 40.0 + i, "destino": "OVIEDO",
                          "lat": 43.3, "lon": -5.8, "url": "https://x/1.jpg"}
                         for i in range(12)]
            prev_payload = {
                "_cache": {"incidencias": prev_incs, "camaras": prev_cams, "avisos": []},
                "fuentes": {"incidencias": {"ok": True, "hora": "2026-12-16T09:50:00Z", "n": 12},
                            "camaras": {"ok": True, "hora": "2026-12-16T09:50:00Z", "n": 12}},
            }
            (prev_dir / "cache.json.gz").write_bytes(gzip.compress(json.dumps(prev_payload).encode("utf-8")))

            with mock.patch.object(actualizar, "descargar", return_value=b"<root/>"), \
                 mock.patch.object(sys, "argv", ["actualizar.py", "--salida", str(out_dir), "--previo", str(prev_dir), "--sin-comprobar-camaras"]), \
                 mock.patch.dict(os.environ, {"AEMET_API_KEY": ""}, clear=False):
                actualizar.main()

            est = json.loads((out_dir / "estado.json").read_text(encoding="utf-8"))
            self.assertFalse(est["fuentes"]["incidencias"]["ok"])
            self.assertIn("vacía", est["fuentes"]["incidencias"]["error"])
            self.assertFalse(est["fuentes"]["camaras"]["ok"])
            cache_nuevo = json.loads(gzip.decompress((out_dir / "cache.json.gz").read_bytes()))
            self.assertEqual(len(cache_nuevo["_cache"]["incidencias"]), 12)
            self.assertEqual(len(cache_nuevo["_cache"]["camaras"]), 12)

    def test_solo_si_cambia_crea_no_push(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            prev_dir = tmp_p / "previo"
            out_dir = tmp_p / "out"
            prev_dir.mkdir()
            ahora_fija = datetime(2026, 12, 16, 10, 10, tzinfo=timezone.utc)
            hace_10m = actualizar.iso(ahora_fija - timedelta(minutes=10))
            with mock.patch.object(actualizar, "AHORA", ahora_fija), \
                 mock.patch.object(actualizar, "descargar", return_value=b"<root/>"), \
                 mock.patch.object(sys, "argv", ["actualizar.py", "--salida", str(prev_dir), "--sin-comprobar-camaras"]), \
                 mock.patch.dict(os.environ, {"AEMET_API_KEY": ""}, clear=False):
                actualizar.main()

            # Ajustar timestamp del estado previo a hace 10 min
            est_prev = json.loads((prev_dir / "estado.json").read_text(encoding="utf-8"))
            est_prev["actualizado"] = hace_10m
            (prev_dir / "estado.json").write_text(json.dumps(est_prev), encoding="utf-8")

            with mock.patch.object(actualizar, "AHORA", ahora_fija), \
                 mock.patch.object(actualizar, "descargar", return_value=b"<root/>"), \
                 mock.patch.object(sys, "argv", ["actualizar.py", "--salida", str(out_dir), "--previo", str(prev_dir), "--sin-comprobar-camaras", "--solo-si-cambia"]), \
                 mock.patch.dict(os.environ, {"AEMET_API_KEY": ""}, clear=False):
                actualizar.main()
            self.assertTrue((out_dir / "NO_PUSH").exists())

            # Si han pasado >= 25 min, NO debe crearse NO_PUSH (heartbeat)
            est_prev["actualizado"] = actualizar.iso(ahora_fija - timedelta(minutes=26))
            (prev_dir / "estado.json").write_text(json.dumps(est_prev), encoding="utf-8")
            with mock.patch.object(actualizar, "AHORA", ahora_fija), \
                 mock.patch.object(actualizar, "descargar", return_value=b"<root/>"), \
                 mock.patch.object(sys, "argv", ["actualizar.py", "--salida", str(out_dir), "--previo", str(prev_dir), "--sin-comprobar-camaras", "--solo-si-cambia"]), \
                 mock.patch.dict(os.environ, {"AEMET_API_KEY": ""}, clear=False):
                actualizar.main()
            self.assertFalse((out_dir / "NO_PUSH").exists())


if __name__ == "__main__":
    unittest.main()
