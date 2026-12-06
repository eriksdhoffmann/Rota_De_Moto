#!/usr/bin/env python3
"""
Gera os arquivos GeoPackage (.gpkg) de rotas de motocicleta para o Estado de Santa Catarina (SC),
separando trilhas (Moto-Trail / Off-Road) e rodovias (Motociclismo), com classificação por
estilo de moto, dificuldade e tipo de trilha/rota, além de estilos QGIS embutidos (layer_styles).

Fontes reais integradas:
  1. Velok (https://velok.app/pt-br/destino/br-santa-catarina) — viagens rodoviárias e guia SC
  2. Rotas Bigtrail Brasil (https://rotasbigtrailbrasil.com.br/) — circuitos GPX oficiais de SC
  3. Repositório Rota_De_Moto (assets/shp/rota_serra_corvo_branco.geojson) — Serra do Corvo Branco
  4. OpenStreetMap via BRouter (https://brouter.de/) — traçados reais de rodovias cênicas e trilhas SC
     com altimetria DEM e tags reais de superfície (asfalto vs. terra/cascalho).

Saída em: Rotas_de_Moto_gpkg/
"""

import datetime
import json
import math
import os
import re
import sqlite3
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

import geopandas as gpd
from shapely.geometry import LineString, MultiLineString, Point, shape
from shapely.ops import linemerge

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "Rotas_de_Moto_gpkg")
CACHE_DIR = os.path.join(ROOT, "scripts", ".cache_sc_routes")
CORVO_GEOJSON = os.path.join(ROOT, "assets", "shp", "rota_serra_corvo_branco.geojson")

DIFF_COLORS = {
    "Fácil": "#10b981",
    "Moderada": "#f59e0b",
    "Difícil": "#ef4444",
    "Muito Difícil": "#7c3aed",
}

DIFF_LEVELS = {
    "Fácil": 1,
    "Moderada": 2,
    "Difícil": 3,
    "Muito Difícil": 4,
}


def fetch_bytes(url, cache_name=None, timeout=25):
    os.makedirs(CACHE_DIR, exist_ok=True)
    if cache_name:
        cpath = os.path.join(CACHE_DIR, cache_name)
        if os.path.exists(cpath) and os.path.getsize(cpath) > 0:
            with open(cpath, "rb") as f:
                return f.read()
    req = urllib.request.Request(url, headers={"User-Agent": "RotaDeMotoSC/1.0"})
    data = urllib.request.urlopen(req, timeout=timeout).read()
    if cache_name:
        with open(os.path.join(CACHE_DIR, cache_name), "wb") as f:
            f.write(data)
    return data


def fetch_text(url, cache_name=None, timeout=25):
    return fetch_bytes(url, cache_name=cache_name, timeout=timeout).decode("utf-8", "ignore")


def haversine_km(lon1, lat1, lon2, lat2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def geom_length_km(geom):
    if geom is None or geom.is_empty:
        return 0.0
    if isinstance(geom, LineString):
        coords = list(geom.coords)
        return sum(haversine_km(coords[i][0], coords[i][1], coords[i + 1][0], coords[i + 1][1]) for i in range(len(coords) - 1))
    if isinstance(geom, MultiLineString):
        return sum(geom_length_km(g) for g in geom.geoms)
    return 0.0


def to_multiline_2d(geom):
    if geom is None or geom.is_empty:
        return None
    if isinstance(geom, LineString):
        coords = [(c[0], c[1]) for c in geom.coords]
        return MultiLineString([LineString(coords)]) if len(coords) >= 2 else None
    if isinstance(geom, MultiLineString):
        lines = []
        for g in geom.geoms:
            coords = [(c[0], c[1]) for c in g.coords]
            if len(coords) >= 2:
                lines.append(LineString(coords))
        return MultiLineString(lines) if lines else None
    if hasattr(geom, "geoms"):
        lines = []
        for g in geom.geoms:
            ml = to_multiline_2d(g)
            if ml is not None:
                lines.extend(list(ml.geoms))
        return MultiLineString(lines) if lines else None
    return None


def compute_elev_stats(eles):
    if not eles:
        return 0, 0, 0
    gain = 0.0
    for a, b in zip(eles, eles[1:]):
        if b - a > 1.5:
            gain += (b - a)
    return int(round(min(eles))), int(round(max(eles))), int(round(gain))


# ---------------------------------------------------------------------------
# 1. Velok (https://velok.app/pt-br/destino/br-santa-catarina)
# ---------------------------------------------------------------------------
def decode_rsc_chunks(html):
    chunks = re.findall(r'self\.__next_f\.push\(\[1,(".*?")\]\)\s*</script>', html, re.S)
    out = []
    for c in chunks:
        try:
            out.append(json.loads(c))
        except Exception:
            pass
    return "".join(out)


def load_velok_data():
    dest_html = fetch_text("https://velok.app/pt-br/destino/br-santa-catarina", "velok_destino_sc.html")
    dest_text = decode_rsc_chunks(dest_html)
    m = re.search(r'"boundary":(\{"type":"MultiPolygon".*?\})\s*[,}]', dest_text)
    sc_geom = shape(json.loads(m.group(1)))

    trip_ids = sorted(set(re.findall(r"/pt-br/trips/(\d+)", dest_html)))
    trips = []
    for tid in trip_ids:
        thtml = fetch_text(f"https://velok.app/pt-br/trips/{tid}", f"velok_trip_{tid}.html")
        ttext = decode_rsc_chunks(thtml)
        title_m = re.search(r"<title>(.*?)</title>", thtml)
        title = title_m.group(1).replace(" | Velok", "").strip() if title_m else f"Viagem Velok {tid}"
        runs_m = re.search(r'"runs":(\[\[\[.*?\]\]\])', ttext)
        runs = json.loads(runs_m.group(1)) if runs_m else []
        stops_m = re.search(r'"stops":(\[\{.*?\}\])', ttext)
        stops = json.loads(stops_m.group(1)) if stops_m else []
        trips.append({
            "id": tid,
            "title": title,
            "url": f"https://velok.app/pt-br/trips/{tid}",
            "runs": runs,
            "stops": stops,
        })

    places = []
    for pid in ["2548", "2549", "2550"]:
        phtml = fetch_text(f"https://velok.app/pt-br/guia/negocio/{pid}", f"velok_place_{pid}.html")
        title_m = re.search(r"<title>(.*?)</title>", phtml)
        title = title_m.group(1).replace(" | Velok Life", "").strip() if title_m else f"Lugar Velok {pid}"
        g = re.search(r"destination=(-?\d+\.\d+)%2C(-?\d+\.\d+)", phtml)
        lat, lon = (float(g.group(1)), float(g.group(2))) if g else (None, None)
        desc_m = re.search(r'<meta name="description" content="([^"]*)"', phtml)
        places.append({
            "id": pid,
            "title": title,
            "url": f"https://velok.app/pt-br/guia/negocio/{pid}",
            "lat": lat,
            "lon": lon,
            "description": desc_m.group(1) if desc_m else "",
        })

    return sc_geom, trips, places


# ---------------------------------------------------------------------------
# 2. Rotas Bigtrail Brasil (GPX reais de SC)
# ---------------------------------------------------------------------------
RBB_DEFS = [
    {
        "id": "rbb_urubici",
        "nome": "Circuito Urubici: Rio do Rastro ao Corvo Branco",
        "url": "https://rotasbigtrailbrasil.com.br/urubici/",
        "gpx_url": "https://rotasbigtrailbrasil.com.br/wp-content/uploads/2026/06/Circuito_Urubici__Rio_do_Rastro_ao_Corvo_Branco.gpx",
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Circuito Off-Road Técnico / Serras",
        "estilo_moto": "Big Trail Preparada / Trail / Enduro",
        "dificuldade": "Muito Difícil",
        "superficie": "Misto (Asfalto + Pedra / Cascalho Técnico)",
        "pct_terra": 65.0,
        "regiao_sc": "Serra Catarinense",
        "rodovia_ref": "SC-390 / SC-370 / Campos de Santa Bárbara",
        "descricao": "Travessia de alta montanha ligando Serra do Rio do Rastro, Cânion do Espraiado, Abrigo 1500, Serra dos Bitus, Caminhos de Santa Bárbara e Serra do Corvo Branco.",
    },
    {
        "id": "rbb_doutor_pedrinho",
        "nome": "Circuito Doutor Pedrinho e Rio dos Cedros",
        "url": "https://rotasbigtrailbrasil.com.br/circuito-doutor-pedrinho-e-rio-dos-cedros/",
        "gpx_url": "https://rotasbigtrailbrasil.com.br/wp-content/uploads/2026/06/Circuito_Doutor_Pedrinho_e_Rio_dos_Cedros.gpx",
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Adventure Touring / Barragens e Cascatas",
        "estilo_moto": "Big Trail / Adventure (Asfalto + Terra)",
        "dificuldade": "Difícil",
        "superficie": "Terra Batida / Cascalho / Trechos Asfaltados",
        "pct_terra": 70.0,
        "regiao_sc": "Vale Europeu",
        "rodovia_ref": "SC-477 / Estradas Rurais Vale Europeu",
        "descricao": "Rota das Barragens e Cascatas no Vale Europeu (Doutor Pedrinho, Rio Negrinho e Rio dos Cedros), com travessias de rio e mirantes.",
    },
    {
        "id": "rbb_caminho_da_fe",
        "nome": "Caminhos da Fé (São Pedro de Alcântara → Angelina)",
        "url": "https://rotasbigtrailbrasil.com.br/caminho-da-fe/",
        "gpx_url": "https://rotasbigtrailbrasil.com.br/wp-content/uploads/2026/06/Caminhos_da_Fe_Santa_Tereza_e_Sao_Pedro_de_Alcantara_a_Angelina.gpx",
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Travessia Rural / Estrada de Terra",
        "estilo_moto": "Big Trail / Trail / Dual-Sport",
        "dificuldade": "Moderada",
        "superficie": "Terra Batida / Cascalho",
        "pct_terra": 75.0,
        "regiao_sc": "Litoral / Grande Florianópolis",
        "rodovia_ref": "Estradas Rurais SC-281 / Angelina",
        "descricao": "Percurso rural entre Gruta Santa Tereza, Igreja São Pedro de Alcântara e Angelina.",
    },
    {
        "id": "rbb_rio_do_manso",
        "nome": "Serra Rio do Manso (Jaraguá do Sul / Schroeder)",
        "url": "https://rotasbigtrailbrasil.com.br/serra-rio-do-manso/",
        "gpx_url": "https://rotasbigtrailbrasil.com.br/wp-content/uploads/2026/06/Serra_Rio_do_Manso.gpx",
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Estrada de Serra em Terra",
        "estilo_moto": "Big Trail / Adventure (Asfalto + Terra)",
        "dificuldade": "Moderada",
        "superficie": "Terra Batida / Cascalho",
        "pct_terra": 80.0,
        "regiao_sc": "Norte / Planalto Norte",
        "rodovia_ref": "Estrada Rio do Manso",
        "descricao": "Subida de serra em terra na região de Jaraguá do Sul passando pela Cachoeira Salto Pilão.",
    },
    {
        "id": "rbb_rio_do_julio",
        "nome": "Estrada Rio do Júlio (Caminho das Hortênsias)",
        "url": "https://rotasbigtrailbrasil.com.br/estrada-rio-do-julio/",
        "gpx_url": "https://rotasbigtrailbrasil.com.br/wp-content/uploads/2026/06/Estrada_Rio_do_Julio.gpx",
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Estrada Cênica em Terra / Mata Atlântica",
        "estilo_moto": "Big Trail / Adventure (Asfalto + Terra)",
        "dificuldade": "Moderada",
        "superficie": "Terra Batida / Cascalho",
        "pct_terra": 85.0,
        "regiao_sc": "Norte / Planalto Norte",
        "rodovia_ref": "Estrada Rio do Júlio / Acesso SC-418",
        "descricao": "Caminho das Hortênsias conectando Santa Luzia/Jaraguá à Serra Dona Francisca passando pela Barragem do Rio do Júlio.",
    },
]


def parse_rbb_gpx(cfg):
    raw = fetch_bytes(cfg["gpx_url"], cache_name=f"{cfg['id']}.gpx", timeout=25)
    root = ET.fromstring(raw)
    ns = {"g": "http://www.topografix.com/GPX/1/1"}

    segments = []
    eles = []
    for seg in root.findall(".//g:trkseg", ns) or root.findall(".//trkseg"):
        pts = []
        for p in seg.findall("g:trkpt", ns) or seg.findall("trkpt"):
            lat = float(p.attrib["lat"])
            lon = float(p.attrib["lon"])
            pts.append((lon, lat))
            el = p.find("g:ele", ns)
            if el is None:
                el = p.find("ele")
            if el is not None and el.text:
                try:
                    eles.append(float(el.text))
                except ValueError:
                    pass
        if len(pts) >= 2:
            segments.append(LineString(pts))

    geom = MultiLineString(segments) if segments else None
    alt_min, alt_max, ganho = compute_elev_stats(eles)

    wpts = []
    for w in root.findall(".//g:wpt", ns) or root.findall(".//wpt"):
        lat = float(w.attrib["lat"])
        lon = float(w.attrib["lon"])
        nm_el = w.find("g:name", ns)
        if nm_el is None:
            nm_el = w.find("name")
        wname = nm_el.text.strip() if (nm_el is not None and nm_el.text) else "Ponto"
        el_node = w.find("g:ele", ns)
        if el_node is None:
            el_node = w.find("ele")
        alt = int(round(float(el_node.text))) if (el_node is not None and el_node.text) else None
        wpts.append({
            "nome": wname,
            "lat": lat,
            "lon": lon,
            "alt_m": alt,
            "rota_id": cfg["id"],
            "rota_nome": cfg["nome"],
            "fonte": "Rotas Bigtrail Brasil",
            "url_fonte": cfg["url"],
            "categoria": "Trilha / Moto-Trail",
        })

    return geom, alt_min, alt_max, ganho, wpts


# ---------------------------------------------------------------------------
# 3. Rotas Clássicas SC via OpenStreetMap / BRouter (com elevação & WayTags)
# ---------------------------------------------------------------------------
OSM_ROUTE_DEFS = [
    # --- RODOVIAS / MOTOCICLISMO ---
    {
        "id": "osm_rio_do_rastro",
        "nome": "Serra do Rio do Rastro (SC-390)",
        "profile": "car-eco",
        "waypoints": [(-28.39422, -49.39754), (-28.39342, -49.54903), (-28.33803, -49.62559)],
        "categoria_principal": "Rodovia / Motociclismo",
        "tipo_rota": "Rodovia Cênica / Serra",
        "estilo_moto": "Touring / Sport-Touring / Custom / Big Trail",
        "dificuldade": "Difícil",
        "regiao_sc": "Serra Catarinense",
        "rodovia_ref": "SC-390",
        "descricao": "Subida clássica de Lauro Müller ao Mirante da Serra do Rio do Rastro até Bom Jardim da Serra (284 curvas em serra íngreme).",
    },
    {
        "id": "osm_dona_francisca",
        "nome": "Serra Dona Francisca (SC-418)",
        "profile": "car-eco",
        "waypoints": [(-26.16563, -48.93244), (-26.19417, -49.26575)],
        "categoria_principal": "Rodovia / Motociclismo",
        "tipo_rota": "Rodovia Cênica / Serra",
        "estilo_moto": "Touring / Custom / Naked / Big Trail",
        "dificuldade": "Moderada",
        "regiao_sc": "Norte / Planalto Norte",
        "rodovia_ref": "SC-418",
        "descricao": "Subida da Serra Dona Francisca entre Pirabeiraba (Joinville) e Campo Alegre na Mata Atlântica.",
    },
    {
        "id": "osm_morro_da_igreja",
        "nome": "Estrada do Morro da Igreja / Pedra Furada (Urubici)",
        "profile": "car-eco",
        "waypoints": [(-28.01570, -49.59250), (-28.05511, -49.48908), (-28.12591, -49.47456)],
        "categoria_principal": "Rodovia / Motociclismo",
        "tipo_rota": "Rodovia Cênica / Serra",
        "estilo_moto": "Touring / Naked / Big Trail",
        "dificuldade": "Moderada",
        "regiao_sc": "Serra Catarinense",
        "rodovia_ref": "Estrada Geral do Morro da Igreja",
        "descricao": "Subida asfaltada de altitude até o ponto habitado mais alto do Sul do Brasil (1.822 m) no Parque Nacional de São Joaquim.",
    },
    {
        "id": "osm_serra_corupa",
        "nome": "Serra de Corupá (BR-280 · Rota das Cachoeiras)",
        "profile": "car-eco",
        "waypoints": [(-26.42672, -49.24747), (-26.24837, -49.38207)],
        "categoria_principal": "Rodovia / Motociclismo",
        "tipo_rota": "Rodovia Cênica / Serra",
        "estilo_moto": "Touring / Custom / Naked",
        "dificuldade": "Moderada",
        "regiao_sc": "Norte / Planalto Norte",
        "rodovia_ref": "BR-280",
        "descricao": "Travessia sinuosa da BR-280 subindo de Corupá a São Bento do Sul no Planalto Norte.",
    },
    {
        "id": "osm_vale_europeu_asfalto",
        "nome": "Circuito Vale Europeu (Asfalto · Pomerode – Timbó – Rio dos Cedros)",
        "profile": "car-eco",
        "waypoints": [(-26.73562, -49.17701), (-26.82460, -49.26900), (-26.78100, -49.35930), (-26.73980, -49.27180)],
        "categoria_principal": "Rodovia / Motociclismo",
        "tipo_rota": "Rodovia Touring / Regional",
        "estilo_moto": "Touring / Custom / Naked",
        "dificuldade": "Fácil",
        "regiao_sc": "Vale Europeu",
        "rodovia_ref": "SC-421 / SC-477 / SC-110",
        "descricao": "Passeio em asfalto liso pelas cidades históricas do Vale Europeu (Pomerode, Timbó, Benedito Novo e Rio dos Cedros).",
    },
    {
        "id": "osm_litoral_sul_baleia",
        "nome": "Rota Litoral Sul & Baleia Franca (Garopaba – Imbituba – Laguna)",
        "profile": "car-eco",
        "waypoints": [(-28.02748, -48.62402), (-28.22840, -48.66590), (-28.48374, -48.78166)],
        "categoria_principal": "Rodovia / Motociclismo",
        "tipo_rota": "Rodovia Litorânea",
        "estilo_moto": "Touring / Custom / Scooter / Naked",
        "dificuldade": "Fácil",
        "regiao_sc": "Litoral / Sul Catarinense",
        "rodovia_ref": "SC-434 / BR-101 / SC-437",
        "descricao": "Rota costeira ligando Garopaba, Praia do Rosa, Imbituba e o centro histórico e faróis de Laguna.",
    },
    {
        "id": "osm_caminhos_da_neve",
        "nome": "Caminhos da Neve (São Joaquim – Bom Jardim – Urubici)",
        "profile": "car-eco",
        "waypoints": [(-28.29250, -49.93533), (-28.33803, -49.62559), (-28.01570, -49.59250)],
        "categoria_principal": "Rodovia / Motociclismo",
        "tipo_rota": "Rodovia Cênica / Serra",
        "estilo_moto": "Touring / Big Trail / Naked",
        "dificuldade": "Moderada",
        "regiao_sc": "Serra Catarinense",
        "rodovia_ref": "SC-110 / SC-390",
        "descricao": "Circuito de altitude pelas vinícolas e campos frios do Planalto Serrano entre São Joaquim, Bom Jardim da Serra e Urubici.",
    },
    {
        "id": "osm_meio_oeste",
        "nome": "Rota do Contestado & Meio-Oeste (Campos Novos – Joaçaba – Treze Tílias)",
        "profile": "car-eco",
        "waypoints": [(-27.39629, -51.22244), (-27.17372, -51.50652), (-26.99968, -51.40731)],
        "categoria_principal": "Rodovia / Motociclismo",
        "tipo_rota": "Rodovia Touring / Regional",
        "estilo_moto": "Touring / Custom / Naked",
        "dificuldade": "Fácil",
        "regiao_sc": "Meio-Oeste / Oeste",
        "rodovia_ref": "BR-282 / SC-355 / SC-465",
        "descricao": "Rota rodoviária pelo vale do Rio do Peixe passando por Campos Novos, Joaçaba e a vila austríaca de Treze Tílias.",
    },
    {
        "id": "osm_serra_rocinha",
        "nome": "Serra da Rocinha (BR-285 · Timbé do Sul → Divisa SC/RS)",
        "profile": "car-eco",
        "waypoints": [(-28.83176, -49.84664), (-28.74760, -50.06770)],
        "categoria_principal": "Rodovia / Motociclismo",
        "tipo_rota": "Rodovia Cênica / Serra (Trecho Misto)",
        "estilo_moto": "Big Trail / Adventure / Touring",
        "dificuldade": "Difícil",
        "regiao_sc": "Sul Catarinense",
        "rodovia_ref": "BR-285",
        "descricao": "Subida da Serra da Rocinha ligando Timbé do Sul (SC) aos cânions dos Campos de Cima da Serra (RS), com trechos de serra íngreme.",
    },
    # --- TRILHAS / MOTO-TRAIL ---
    {
        "id": "osm_serra_faxinal",
        "nome": "Serra do Faxinal (SC-290 · Praia Grande → Cânions)",
        "profile": "trekking",
        "waypoints": [(-29.19715, -49.95037), (-29.04740, -50.14650)],
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Estrada de Serra em Terra / Big Trail",
        "estilo_moto": "Big Trail / Trail / Dual-Sport",
        "dificuldade": "Difícil",
        "regiao_sc": "Sul Catarinense",
        "rodovia_ref": "SC-290",
        "descricao": "Subida clássica em chão batido e cascalho saindo de Praia Grande (SC) rumo aos cânions Itaimbezinho e Fortaleza.",
    },
    {
        "id": "osm_coxilha_rica",
        "nome": "Travessia Coxilha Rica (Lages → Painel → São Joaquim)",
        "profile": "trekking",
        "waypoints": [(-27.81500, -50.32590), (-28.08000, -50.25000), (-27.92148, -50.09949), (-28.29250, -49.93533)],
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Travessia Rural / Estrada de Terra",
        "estilo_moto": "Big Trail / Trail / Dual-Sport",
        "dificuldade": "Difícil",
        "regiao_sc": "Serra Catarinense",
        "rodovia_ref": "Corredor Histórico Coxilha Rica",
        "descricao": "Travessia clássica de moto-trail por estradas de terra, taipas de pedra e campos de altitude entre Lages, Painel e São Joaquim.",
    },
    {
        "id": "osm_canion_espraiado",
        "nome": "Trilha Cânion do Espraiado & Serra dos Bitus (Urubici)",
        "profile": "trekking",
        "waypoints": [(-28.01570, -49.59250), (-28.02405, -49.37243), (-27.99741, -49.33603)],
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Trilha Off-Road / Pedra e Cascalho",
        "estilo_moto": "Enduro / Trail / Big Trail Preparada",
        "dificuldade": "Muito Difícil",
        "regiao_sc": "Serra Catarinense",
        "rodovia_ref": "Estrada Geral Campo dos Padres",
        "descricao": "Subida técnica em pedra solta e cascalho passando por Pedra da Águia até a borda do Cânion do Espraiado (~1.600 m).",
    },
    {
        "id": "osm_campos_santa_barbara",
        "nome": "Campos de Santa Bárbara (Parque Nacional São Joaquim Off-Road)",
        "profile": "trekking",
        "waypoints": [(-28.01570, -49.59250), (-28.16261, -49.61265), (-28.23129, -49.60158)],
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Trilha Off-Road / Alta Montanha",
        "estilo_moto": "Enduro / Trail / Big Trail Preparada",
        "dificuldade": "Muito Difícil",
        "regiao_sc": "Serra Catarinense",
        "rodovia_ref": "Estrada de Santa Bárbara",
        "descricao": "Rota remota de altitude com travessias de riachos, pontes rústicas e lajeados de pedra no Parque Nacional de São Joaquim.",
    },
    {
        "id": "osm_campos_quiriri",
        "nome": "Serra dos Campos do Quiriri (Campo Alegre → Garuva)",
        "profile": "trekking",
        "waypoints": [(-26.19417, -49.26575), (-26.12000, -49.10000), (-26.02920, -48.85200)],
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Travessia Rural / Serra de Terra",
        "estilo_moto": "Big Trail / Trail / Dual-Sport",
        "dificuldade": "Difícil",
        "regiao_sc": "Norte / Planalto Norte",
        "rodovia_ref": "Estradas Rurais Serra do Quiriri",
        "descricao": "Travessia em estradas rurais e terra batida pelas cristas do Quiriri descendo em direção a Garuva.",
    },
    {
        "id": "osm_serra_tabuleiro",
        "nome": "Trilha Serra do Tabuleiro (Águas Mornas – Rancho Queimado – Anitápolis)",
        "profile": "trekking",
        "waypoints": [(-27.69400, -48.82400), (-27.67846, -49.06653), (-27.90412, -49.12874), (-28.04042, -49.12804)],
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Estrada de Terra / Mata Atlântica",
        "estilo_moto": "Big Trail / Adventure (Asfalto + Terra)",
        "dificuldade": "Moderada",
        "regiao_sc": "Litoral / Grande Florianópolis",
        "rodovia_ref": "SC-282 / Estradas Rurais Anitápolis",
        "descricao": "Circuito misto entre a Grande Florianópolis e as encostas da Serra do Tabuleiro até Santa Rosa de Lima.",
    },
    {
        "id": "osm_corupa_offroad",
        "nome": "Trilha Cachoeiras de Corupá & Rio Natal → São Bento do Sul",
        "profile": "trekking",
        "waypoints": [(-26.42672, -49.24747), (-26.36500, -49.33500), (-26.24837, -49.38207)],
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Estrada de Terra / Cascalho",
        "estilo_moto": "Big Trail / Trail / Dual-Sport",
        "dificuldade": "Moderada",
        "regiao_sc": "Norte / Planalto Norte",
        "rodovia_ref": "Estrada Rio Natal / Corupá",
        "descricao": "Subida de terra e cascalho paralela à ferrovia e ao vale das cachoeiras entre Corupá e São Bento do Sul.",
    },
    {
        "id": "osm_rio_rufino_bom_retiro",
        "nome": "Estrada de Terra Rio Rufino → Bom Retiro",
        "profile": "trekking",
        "waypoints": [(-27.85920, -49.77540), (-27.79900, -49.48700)],
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Estrada Rural / Coxilha",
        "estilo_moto": "Big Trail / Trail / Dual-Sport",
        "dificuldade": "Difícil",
        "regiao_sc": "Serra Catarinense",
        "rodovia_ref": "Estradas Rurais Rio Rufino / Bom Retiro",
        "descricao": "Ligação off-road pelo interior serrano com 85% de piso em terra e cascalho entre Rio Rufino e Bom Retiro.",
    },
    {
        "id": "osm_oeste_rural",
        "nome": "Circuito Rural do Alto Uruguai (Chapecó – Itá – Concórdia)",
        "profile": "trekking",
        "waypoints": [(-27.10040, -52.61520), (-27.29070, -52.32120), (-27.23350, -52.02600)],
        "categoria_principal": "Trilha / Moto-Trail",
        "tipo_rota": "Estrada de Terra Batida / Iniciante",
        "estilo_moto": "Big Trail / Trail Iniciante",
        "dificuldade": "Fácil",
        "regiao_sc": "Meio-Oeste / Oeste",
        "rodovia_ref": "Estradas Rurais Vale do Uruguai",
        "descricao": "Trajeto misto e estradas rurais panorâmicas margeando o lago da Usina de Itá e os vales do Oeste Catarinense.",
    },
]


def fetch_brouter_route(cfg):
    lonlats = "|".join(f"{lon},{lat}" for lat, lon in cfg["waypoints"])
    url = f"https://brouter.de/brouter?lonlats={urllib.parse.quote(lonlats, safe='|,')}&profile={cfg['profile']}&alternativeidx=0&format=geojson"
    raw = fetch_text(url, cache_name=f"{cfg['id']}.geojson", timeout=25)
    data = json.loads(raw)
    feat = data["features"][0]
    coords = feat["geometry"]["coordinates"]
    props = feat["properties"]
    msgs = props.get("messages", [])
    total_d = 0.0
    unpaved_d = 0.0
    if len(msgs) > 1:
        hdr = msgs[0]
        i_d = hdr.index("Distance")
        i_wt = hdr.index("WayTags")
        for row in msgs[1:]:
            d = float(row[i_d] or 0)
            wt = row[i_wt]
            total_d += d
            if any(
                k in wt
                for k in [
                    "surface=unpaved",
                    "surface=gravel",
                    "surface=dirt",
                    "surface=earth",
                    "surface=ground",
                    "surface=sand",
                    "surface=mud",
                    "surface=cobblestone",
                    "surface=compacted",
                    "highway=track",
                ]
            ):
                unpaved_d += d
    pct_terra = round(100.0 * unpaved_d / total_d, 1) if total_d > 0 else 0.0
    eles = [c[2] for c in coords if len(c) > 2]
    alt_min, alt_max, ganho = compute_elev_stats(eles)
    geom = MultiLineString([LineString([(c[0], c[1]) for c in coords])])
    superficie = (
        "Asfalto"
        if pct_terra < 10.0
        else ("Misto (Asfalto + Terra)" if pct_terra < 50.0 else "Terra / Cascalho")
    )
    return geom, alt_min, alt_max, ganho, pct_terra, superficie


# ---------------------------------------------------------------------------
# 4. Estilos QGIS (layer_styles) embutidos diretamente nos GeoPackages
# ---------------------------------------------------------------------------
def build_categorized_line_qml(attr_field, categories):
    """
    categories: list of (value, label, hex_color, width_mm, pen_style)
      pen_style: 'solid' or 'dash'
    """
    cats_xml = []
    syms_xml = []
    for idx, (val, label, hex_col, width, pen_style) in enumerate(categories):
        # Convert #RRGGBB to r,g,b,255
        h = hex_col.lstrip("#")
        rgb = f"{int(h[0:2],16)},{int(h[2:4],16)},{int(h[4:6],16)},255"
        cats_xml.append(
            f'<category render="true" symbol="{idx}" value="{val}" label="{label}"/>'
        )
        syms_xml.append(
            f'''<symbol alpha="1" clip_to_extent="1" force_rhr="0" name="{idx}" type="line">
          <layer class="SimpleLine" enabled="1" locked="0" pass="0">
            <Option type="Map">
              <Option name="line_color" type="QString" value="{rgb}"/>
              <Option name="line_style" type="QString" value="{pen_style}"/>
              <Option name="line_width" type="QString" value="{width}"/>
              <Option name="line_width_unit" type="QString" value="MM"/>
              <Option name="capstyle" type="QString" value="round"/>
              <Option name="joinstyle" type="QString" value="round"/>
            </Option>
          </layer>
        </symbol>'''
        )
    return f'''<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis styleCategories="Symbology" version="3.34.0">
  <renderer-v2 attr="{attr_field}" enableorderby="0" forceraster="0" referencescale="-1" symbollevels="0" type="categorizedSymbol">
    <categories>
      {"".join(cats_xml)}
    </categories>
    <symbols>
      {"".join(syms_xml)}
    </symbols>
  </renderer-v2>
</qgis>'''


def build_categorized_point_qml(attr_field, categories):
    cats_xml = []
    syms_xml = []
    for idx, (val, label, hex_col, size_mm) in enumerate(categories):
        h = hex_col.lstrip("#")
        rgb = f"{int(h[0:2],16)},{int(h[2:4],16)},{int(h[4:6],16)},255"
        cats_xml.append(
            f'<category render="true" symbol="{idx}" value="{val}" label="{label}"/>'
        )
        syms_xml.append(
            f'''<symbol alpha="1" clip_to_extent="1" force_rhr="0" name="{idx}" type="marker">
          <layer class="SimpleMarker" enabled="1" locked="0" pass="0">
            <Option type="Map">
              <Option name="color" type="QString" value="{rgb}"/>
              <Option name="outline_color" type="QString" value="255,255,255,255"/>
              <Option name="outline_width" type="QString" value="0.4"/>
              <Option name="size" type="QString" value="{size_mm}"/>
              <Option name="size_unit" type="QString" value="MM"/>
            </Option>
          </layer>
        </symbol>'''
        )
    return f'''<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis styleCategories="Symbology" version="3.34.0">
  <renderer-v2 attr="{attr_field}" enableorderby="0" forceraster="0" referencescale="-1" symbollevels="0" type="categorizedSymbol">
    <categories>
      {"".join(cats_xml)}
    </categories>
    <symbols>
      {"".join(syms_xml)}
    </symbols>
  </renderer-v2>
</qgis>'''


def build_polygon_qml(fill_rgba="148,163,184,35", line_rgba="71,85,105,220"):
    return f'''<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis styleCategories="Symbology" version="3.34.0">
  <renderer-v2 enableorderby="0" forceraster="0" referencescale="-1" symbollevels="0" type="singleSymbol">
    <symbols>
      <symbol alpha="1" clip_to_extent="1" force_rhr="0" name="0" type="fill">
        <layer class="SimpleFill" enabled="1" locked="0" pass="0">
          <Option type="Map">
            <Option name="color" type="QString" value="{fill_rgba}"/>
            <Option name="outline_color" type="QString" value="{line_rgba}"/>
            <Option name="outline_width" type="QString" value="0.5"/>
            <Option name="outline_width_unit" type="QString" value="MM"/>
          </Option>
        </layer>
      </symbol>
    </symbols>
  </renderer-v2>
</qgis>'''


def attach_qgis_styles(gpkg_path, layer_qml_map):
    con = sqlite3.connect(gpkg_path)
    cur = con.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS layer_styles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            f_table_catalog TEXT,
            f_table_schema TEXT,
            f_table_name TEXT,
            f_geometry_column TEXT,
            styleName TEXT,
            styleQML TEXT,
            styleSLD TEXT,
            useAsDefault BOOLEAN,
            description TEXT,
            owner TEXT,
            ui TEXT,
            update_time DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for layer_name, (style_name, qml) in layer_qml_map.items():
        cur.execute("DELETE FROM layer_styles WHERE f_table_name = ?", (layer_name,))
        cur.execute(
            """
            INSERT INTO layer_styles
                (f_table_catalog, f_table_schema, f_table_name, f_geometry_column,
                 styleName, styleQML, styleSLD, useAsDefault, description, owner, ui, update_time)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "",
                "",
                layer_name,
                "geom",
                style_name,
                qml,
                "",
                1,
                f"Estilo padrão {style_name} para {layer_name}",
                "RotaDeMotoSC",
                "",
                now,
            ),
        )
    con.commit()
    con.close()


# ---------------------------------------------------------------------------
# 5. Pipeline Principal
# ---------------------------------------------------------------------------
def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    routes = []
    velok_full_routes = []
    points = []

    # --- A) Velok ---
    print("1) Carregando dados do Velok (Santa Catarina)...")
    sc_boundary, velok_trips, velok_places = load_velok_data()
    sc_clip_poly = sc_boundary.buffer(0.01)

    for trip in velok_trips:
        lines = [LineString([(c[0], c[1]) for c in run]) for run in trip["runs"] if len(run) >= 2]
        if not lines:
            continue
        full_geom = to_multiline_2d(linemerge(lines) if len(lines) > 1 else lines[0])
        full_km = round(geom_length_km(full_geom), 2)

        # Registro completo (referência Velok)
        velok_full_routes.append({
            "id_rota": f"velok_{trip['id']}",
            "nome": trip["title"],
            "fonte": "Velok",
            "url_fonte": trip["url"],
            "categoria_principal": "Rodovia / Motociclismo",
            "tipo_rota": "Viagem Rodoviária Completa (Velok)",
            "estilo_moto": "Touring / Custom / Adventure (Asfalto)",
            "dificuldade": "Moderada",
            "nivel_dif": 2,
            "superficie": "Asfalto",
            "pct_terra": 0.0,
            "regiao_sc": "Travessia Estadual / Internacional",
            "rodovia_ref": "BR-101 / BR-282 / Rodovias Velok",
            "alt_min_m": 0,
            "alt_max_m": 0,
            "ganho_elev_m": 0,
            "extensao_km": full_km,
            "cor_estilo": DIFF_COLORS["Moderada"],
            "descricao": f"Viagem publicada na comunidade Velok ({trip['title']}), trajeto completo.",
            "geometry": full_geom,
        })

        # Recorte exato dentro de SC
        clipped = to_multiline_2d(full_geom.intersection(sc_boundary))
        if clipped is not None and not clipped.is_empty:
            sc_km = round(geom_length_km(clipped), 2)
            if sc_km >= 1.0:
                dif = "Moderada" if sc_km >= 150.0 else "Fácil"
                routes.append({
                    "id_rota": f"velok_{trip['id']}_sc",
                    "nome": f"{trip['title']} (Trecho SC)",
                    "fonte": "Velok",
                    "url_fonte": trip["url"],
                    "categoria_principal": "Rodovia / Motociclismo",
                    "tipo_rota": "Rodovia de Viagem (Velok SC)",
                    "estilo_moto": "Touring / Custom / Adventure (Asfalto)",
                    "dificuldade": dif,
                    "nivel_dif": DIFF_LEVELS[dif],
                    "superficie": "Asfalto",
                    "pct_terra": 0.0,
                    "regiao_sc": "Travessia Estadual SC",
                    "rodovia_ref": "BR-101 / BR-282 / SC",
                    "alt_min_m": 0,
                    "alt_max_m": 0,
                    "ganho_elev_m": 0,
                    "extensao_km": sc_km,
                    "cor_estilo": DIFF_COLORS[dif],
                    "descricao": f"Trecho dentro de Santa Catarina da viagem Velok '{trip['title']}' ({sc_km} km em SC de {full_km} km totais).",
                    "geometry": clipped,
                })

        for idx, s in enumerate(trip["stops"], start=1):
            pt = Point(float(s["lng"]), float(s["lat"]))
            if sc_clip_poly.contains(pt):
                points.append({
                    "id_ponto": f"velok_stop_{trip['id']}_{idx}",
                    "nome": s.get("name") or f"Parada {idx}",
                    "tipo_ponto": "Parada de Viagem (Velok)",
                    "categoria": "Rodovia / Motociclismo",
                    "rota_id": f"velok_{trip['id']}_sc",
                    "rota_nome": trip["title"],
                    "fonte": "Velok",
                    "url_fonte": trip["url"],
                    "alt_m": 0,
                    "lat": round(pt.y, 6),
                    "lon": round(pt.x, 6),
                    "descricao": f"Parada registrada na viagem Velok '{trip['title']}'.",
                    "geometry": pt,
                })

    for pl in velok_places:
        if pl["lat"] is not None and pl["lon"] is not None:
            points.append({
                "id_ponto": f"velok_guia_{pl['id']}",
                "nome": pl["title"],
                "tipo_ponto": "Cachoeira / Ponto Turístico",
                "categoria": "Trilha / Moto-Trail",
                "rota_id": "velok_guia_sc",
                "rota_nome": "Guia Velok Santa Catarina",
                "fonte": "Velok",
                "url_fonte": pl["url"],
                "alt_m": 0,
                "lat": round(pl["lat"], 6),
                "lon": round(pl["lon"], 6),
                "descricao": pl["description"],
                "geometry": Point(pl["lon"], pl["lat"]),
            })

    # --- B) Serra do Corvo Branco (Repositório Rota_De_Moto) ---
    print("2) Carregando Serra do Corvo Branco do repositório...")
    with open(CORVO_GEOJSON, "r", encoding="utf-8") as f:
        corvo_gj = json.load(f)
    corvo_lines = []
    for feat in corvo_gj["features"]:
        props = feat["properties"]
        if props.get("tipo") == "estrada":
            corvo_lines.append(LineString([(c[0], c[1]) for c in feat["geometry"]["coordinates"]]))
        elif props.get("tipo") == "ponto":
            lon, lat = feat["geometry"]["coordinates"]
            points.append({
                "id_ponto": f"corvo_{props.get('id')}",
                "nome": props.get("nome"),
                "tipo_ponto": "Mirante / Monumento Biker",
                "categoria": "Rodovia / Motociclismo",
                "rota_id": "repo_serra_corvo_branco",
                "rota_nome": "Serra do Corvo Branco — Subida (SC-370 / SC-110)",
                "fonte": "Rota_De_Moto",
                "url_fonte": "https://github.com/eriksdhoffmann/Rota_De_Moto",
                "alt_m": int(props.get("altM") or 0),
                "lat": round(lat, 6),
                "lon": round(lon, 6),
                "descricao": f"{props.get('municipio', '')} · {props.get('rodovia', '')}",
                "geometry": Point(lon, lat),
            })
    corvo_geom = to_multiline_2d(corvo_lines[0] if len(corvo_lines) == 1 else MultiLineString(corvo_lines))
    routes.append({
        "id_rota": "repo_serra_corvo_branco",
        "nome": "Serra do Corvo Branco — Subida (SC-370 / SC-110)",
        "fonte": "Rota_De_Moto",
        "url_fonte": "https://github.com/eriksdhoffmann/Rota_De_Moto",
        "categoria_principal": "Rodovia / Motociclismo",
        "tipo_rota": "Rodovia Cênica / Serra",
        "estilo_moto": "Touring / Big Trail / Naked",
        "dificuldade": "Difícil",
        "nivel_dif": 3,
        "superficie": "Asfalto / Concreto (Corte em Rocha)",
        "pct_terra": 5.0,
        "regiao_sc": "Serra Catarinense",
        "rodovia_ref": "SC-370 / SC-110",
        "alt_min_m": 110,
        "alt_max_m": 1260,
        "ganho_elev_m": 1150,
        "extensao_km": round(geom_length_km(corvo_geom), 2),
        "cor_estilo": DIFF_COLORS["Difícil"],
        "descricao": "Subida da Serra do Corvo Branco a partir de Grão-Pará, atravessando a fenda de 90 m até o Café Rota Bikers e o Mirante de Urubici.",
        "geometry": corvo_geom,
    })

    # --- C) Rotas Bigtrail Brasil (5 GPX reais de SC) ---
    print("3) Processando circuitos GPX do Rotas Bigtrail Brasil (SC)...")
    for cfg in RBB_DEFS:
        geom, alt_min, alt_max, ganho, wpts = parse_rbb_gpx(cfg)
        km = round(geom_length_km(geom), 2)
        routes.append({
            "id_rota": cfg["id"],
            "nome": cfg["nome"],
            "fonte": "Rotas Bigtrail Brasil",
            "url_fonte": cfg["url"],
            "categoria_principal": cfg["categoria_principal"],
            "tipo_rota": cfg["tipo_rota"],
            "estilo_moto": cfg["estilo_moto"],
            "dificuldade": cfg["dificuldade"],
            "nivel_dif": DIFF_LEVELS[cfg["dificuldade"]],
            "superficie": cfg["superficie"],
            "pct_terra": cfg["pct_terra"],
            "regiao_sc": cfg["regiao_sc"],
            "rodovia_ref": cfg["rodovia_ref"],
            "alt_min_m": alt_min,
            "alt_max_m": alt_max,
            "ganho_elev_m": ganho,
            "extensao_km": km,
            "cor_estilo": DIFF_COLORS[cfg["dificuldade"]],
            "descricao": cfg["descricao"],
            "geometry": geom,
        })
        for idx, w in enumerate(wpts, start=1):
            nm_low = w["nome"].lower()
            if "cachoeira" in nm_low or "cascata" in nm_low:
                tp = "Cachoeira / Ponto Turístico"
            elif "mirante" in nm_low or "miradouro" in nm_low or "cânion" in nm_low or "rachadura" in nm_low:
                tp = "Mirante / Monumento Biker"
            elif "rio" in nm_low or "travessia" in nm_low or "ponte" in nm_low or "desvio" in nm_low:
                tp = "Travessia / Obstáculo Trail"
            elif "posto" in nm_low or "café" in nm_low or "camping" in nm_low or "hospital" in nm_low:
                tp = "Apoio / Abastecimento / Café"
            else:
                tp = "Ponto de Interesse Trail"
            points.append({
                "id_ponto": f"{cfg['id']}_wpt_{idx}",
                "nome": w["nome"],
                "tipo_ponto": tp,
                "categoria": w["categoria"],
                "rota_id": w["rota_id"],
                "rota_nome": w["rota_nome"],
                "fonte": w["fonte"],
                "url_fonte": w["url_fonte"],
                "alt_m": w["alt_m"] if w["alt_m"] is not None else 0,
                "lat": round(w["lat"], 6),
                "lon": round(w["lon"], 6),
                "descricao": f"Waypoint do circuito {cfg['nome']}.",
                "geometry": Point(w["lon"], w["lat"]),
            })

    # --- D) Rotas Clássicas de SC via OpenStreetMap / BRouter ---
    print("4) Roteando serras e trilhas clássicas de SC via OpenStreetMap (BRouter)...")
    for cfg in OSM_ROUTE_DEFS:
        geom, alt_min, alt_max, ganho, pct_terra, superficie = fetch_brouter_route(cfg)
        km = round(geom_length_km(geom), 2)
        routes.append({
            "id_rota": cfg["id"],
            "nome": cfg["nome"],
            "fonte": "OpenStreetMap (BRouter)",
            "url_fonte": "https://www.openstreetmap.org/",
            "categoria_principal": cfg["categoria_principal"],
            "tipo_rota": cfg["tipo_rota"],
            "estilo_moto": cfg["estilo_moto"],
            "dificuldade": cfg["dificuldade"],
            "nivel_dif": DIFF_LEVELS[cfg["dificuldade"]],
            "superficie": superficie,
            "pct_terra": pct_terra,
            "regiao_sc": cfg["regiao_sc"],
            "rodovia_ref": cfg["rodovia_ref"],
            "alt_min_m": alt_min,
            "alt_max_m": alt_max,
            "ganho_elev_m": ganho,
            "extensao_km": km,
            "cor_estilo": DIFF_COLORS[cfg["dificuldade"]],
            "descricao": cfg["descricao"],
            "geometry": geom,
        })
        print(f"   - {cfg['nome']}: {km} km | terra={pct_terra}% | {alt_min}..{alt_max}m (+{ganho}m)")

    # --- DataFrames ---
    gdf_routes = gpd.GeoDataFrame(routes, crs="EPSG:4326")
    gdf_velok_full = gpd.GeoDataFrame(velok_full_routes, crs="EPSG:4326")
    gdf_points = gpd.GeoDataFrame(points, crs="EPSG:4326")
    gdf_sc = gpd.GeoDataFrame(
        [{"nome": "Santa Catarina", "uf": "SC", "fonte": "Velok / IBGE", "geometry": sc_boundary}],
        crs="EPSG:4326",
    )

    gdf_rodovia = gdf_routes[gdf_routes["categoria_principal"] == "Rodovia / Motociclismo"].copy()
    gdf_trilha = gdf_routes[gdf_routes["categoria_principal"] == "Trilha / Moto-Trail"].copy()

    # Estilos QGIS
    line_diff_cats = [
        ("Fácil", "1 - Fácil (Asfalto/Terra Leve)", "#10b981", "0.95", "solid"),
        ("Moderada", "2 - Moderada", "#f59e0b", "1.05", "solid"),
        ("Difícil", "3 - Difícil", "#ef4444", "1.15", "solid"),
        ("Muito Difícil", "4 - Muito Difícil (Técnica)", "#7c3aed", "1.25", "solid"),
    ]
    trail_diff_cats = [
        ("Fácil", "1 - Fácil (Terra Batida)", "#10b981", "0.95", "dash"),
        ("Moderada", "2 - Moderada (Big Trail)", "#f59e0b", "1.05", "dash"),
        ("Difícil", "3 - Difícil (Trail / Dual-Sport)", "#ef4444", "1.15", "dash"),
        ("Muito Difícil", "4 - Muito Difícil (Enduro / Pedra)", "#7c3aed", "1.30", "dash"),
    ]
    pt_cats = [
        ("Mirante / Monumento Biker", "Mirante / Monumento Biker", "#ef4444", "3.2"),
        ("Cachoeira / Ponto Turístico", "Cachoeira / Ponto Turístico", "#0ea5e9", "3.0"),
        ("Travessia / Obstáculo Trail", "Travessia / Obstáculo Trail", "#7c3aed", "2.8"),
        ("Apoio / Abastecimento / Café", "Apoio / Abastecimento / Café", "#f59e0b", "2.8"),
        ("Parada de Viagem (Velok)", "Parada de Viagem (Velok)", "#10b981", "2.8"),
        ("Ponto de Interesse Trail", "Ponto de Interesse Trail", "#64748b", "2.4"),
    ]
    qml_road_diff = build_categorized_line_qml("dificuldade", line_diff_cats)
    qml_trail_diff = build_categorized_line_qml("dificuldade", trail_diff_cats)
    qml_pts = build_categorized_point_qml("tipo_ponto", pt_cats)
    qml_sc = build_polygon_qml()

    # --- 1) SC_Rotas_Moto_Completo.gpkg ---
    p_comp = os.path.join(OUT_DIR, "SC_Rotas_Moto_Completo.gpkg")
    if os.path.exists(p_comp):
        os.remove(p_comp)
    gdf_rodovia.to_file(p_comp, layer="rotas_rodovia_motociclismo", driver="GPKG")
    gdf_trilha.to_file(p_comp, layer="rotas_trilha_moto_trail", driver="GPKG")
    gdf_velok_full.to_file(p_comp, layer="rotas_velok_viagens_completas", driver="GPKG")
    gdf_points.to_file(p_comp, layer="pontos_parada_e_apoio", driver="GPKG")
    gdf_sc.to_file(p_comp, layer="limite_santa_catarina", driver="GPKG")
    attach_qgis_styles(
        p_comp,
        {
            "rotas_rodovia_motociclismo": ("Dificuldade (Rodovia)", qml_road_diff),
            "rotas_trilha_moto_trail": ("Dificuldade (Trilha)", qml_trail_diff),
            "rotas_velok_viagens_completas": ("Dificuldade (Viagem Velok)", qml_road_diff),
            "pontos_parada_e_apoio": ("Tipo de Ponto", qml_pts),
            "limite_santa_catarina": ("Limite SC", qml_sc),
        },
    )

    # --- 2) SC_Motociclismo_Rodovias.gpkg ---
    p_rod = os.path.join(OUT_DIR, "SC_Motociclismo_Rodovias.gpkg")
    if os.path.exists(p_rod):
        os.remove(p_rod)
    rod_serra = gdf_rodovia[gdf_rodovia["tipo_rota"].str.contains("Serra", na=False)]
    rod_litoral = gdf_rodovia[gdf_rodovia["tipo_rota"].str.contains("Litor", na=False)]
    rod_touring = gdf_rodovia[gdf_rodovia["tipo_rota"].str.contains("Touring", na=False)]
    rod_velok = gdf_rodovia[gdf_rodovia["fonte"] == "Velok"]
    pts_rod = gdf_points[gdf_points["categoria"] == "Rodovia / Motociclismo"]

    rod_layers = {}
    for lname, sub in [
        ("rodovia_cenica_serra", rod_serra),
        ("rodovia_litoranea", rod_litoral),
        ("rodovia_touring_regional", rod_touring),
        ("rodovia_viagem_velok_sc", rod_velok),
    ]:
        if len(sub) > 0:
            sub.to_file(p_rod, layer=lname, driver="GPKG")
            rod_layers[lname] = (f"Dificuldade ({lname})", qml_road_diff)
    if len(pts_rod) > 0:
        pts_rod.to_file(p_rod, layer="pontos_parada_rodovia", driver="GPKG")
        rod_layers["pontos_parada_rodovia"] = ("Tipo de Ponto", qml_pts)
    attach_qgis_styles(p_rod, rod_layers)

    # --- 3) SC_MotoTrail_Trilhas.gpkg ---
    p_trl = os.path.join(OUT_DIR, "SC_MotoTrail_Trilhas.gpkg")
    if os.path.exists(p_trl):
        os.remove(p_trl)
    trl_big = gdf_trilha[gdf_trilha["dificuldade"] == "Moderada"]
    trl_rural = gdf_trilha[gdf_trilha["dificuldade"].isin(["Fácil", "Difícil"])]
    trl_enduro = gdf_trilha[gdf_trilha["dificuldade"] == "Muito Difícil"]
    pts_trl = gdf_points[gdf_points["categoria"] == "Trilha / Moto-Trail"]

    trl_layers = {}
    for lname, sub in [
        ("bigtrail_adventure_moderada", trl_big),
        ("trail_terra_e_rural", trl_rural),
        ("offroad_tecnico_enduro", trl_enduro),
    ]:
        if len(sub) > 0:
            sub.to_file(p_trl, layer=lname, driver="GPKG")
            trl_layers[lname] = (f"Dificuldade ({lname})", qml_trail_diff)
    if len(pts_trl) > 0:
        pts_trl.to_file(p_trl, layer="pontos_trilha_e_cachoeiras", driver="GPKG")
        trl_layers["pontos_trilha_e_cachoeiras"] = ("Tipo de Ponto", qml_pts)
    attach_qgis_styles(p_trl, trl_layers)

    # --- 4) SC_Rotas_Por_Dificuldade.gpkg ---
    p_dif = os.path.join(OUT_DIR, "SC_Rotas_Por_Dificuldade.gpkg")
    if os.path.exists(p_dif):
        os.remove(p_dif)
    dif_layers = {}
    for lname, dval in [
        ("dificuldade_1_facil", "Fácil"),
        ("dificuldade_2_moderada", "Moderada"),
        ("dificuldade_3_dificil", "Difícil"),
        ("dificuldade_4_muito_dificil", "Muito Difícil"),
    ]:
        sub = gdf_routes[gdf_routes["dificuldade"] == dval]
        if len(sub) > 0:
            sub.to_file(p_dif, layer=lname, driver="GPKG")
            qml_by_cat = build_categorized_line_qml(
                "categoria_principal",
                [
                    ("Rodovia / Motociclismo", "Rodovia / Motociclismo", "#0ea5e9", "1.05", "solid"),
                    ("Trilha / Moto-Trail", "Trilha / Moto-Trail", "#f97316", "1.10", "dash"),
                ],
            )
            dif_layers[lname] = (f"Tipo ({dval})", qml_by_cat)
    attach_qgis_styles(p_dif, dif_layers)

    # --- 5) README_QGIS.md + ZIP único ---
    readme_path = os.path.join(OUT_DIR, "README.md")
    with open(readme_path, "w", encoding="utf-8") as f:
        f.write(
            f"""# Rotas de Moto em Santa Catarina — GeoPackages (.gpkg)

Pacote geoespacial para QGIS/GIS com rotas de motocicleta em **Santa Catarina (`EPSG:4326`)**, separando **Rodovias (Motociclismo)** e **Trilhas (Moto-Trail / Off-Road)**, classificadas por **estilo de moto**, **dificuldade** (`Fácil`, `Moderada`, `Difícil`, `Muito Difícil`) e **tipo de rota**, com **estilos QGIS (`layer_styles`) embutidos**.

## Arquivos Gerados

1. **`SC_Rotas_Moto_Completo.gpkg`** (arquivo consolidado):
   - `rotas_rodovia_motociclismo` ({len(gdf_rodovia)} rotas)
   - `rotas_trilha_moto_trail` ({len(gdf_trilha)} trilhas/circuitos)
   - `rotas_velok_viagens_completas` ({len(gdf_velok_full)} viagens completas Velok)
   - `pontos_parada_e_apoio` ({len(gdf_points)} pontos: mirantes, monumentos, cachoeiras, travessias, paradas)
   - `limite_santa_catarina` (polígono oficial de SC)
2. **`SC_Motociclismo_Rodovias.gpkg`**:
   - Camadas separadas por tipo rodoviário (`rodovia_cenica_serra`, `rodovia_litoranea`, `rodovia_touring_regional`, `rodovia_viagem_velok_sc`, `pontos_parada_rodovia`).
3. **`SC_MotoTrail_Trilhas.gpkg`**:
   - Camadas separadas por estilo/nível off-road (`bigtrail_adventure_moderada`, `trail_terra_e_rural`, `offroad_tecnico_enduro`, `pontos_trilha_e_cachoeiras`).
4. **`SC_Rotas_Por_Dificuldade.gpkg`**:
   - Camadas separadas por dificuldade (`dificuldade_1_facil`, `dificuldade_2_moderada`, `dificuldade_3_dificil`, `dificuldade_4_muito_dificil`), diferenciando cor sólida para rodovia e tracejado para trilha.

## Fontes dos Dados

- **Velok (`velok.app/pt-br/destino/br-santa-catarina`)**: {len(velok_trips)} viagens rodoviárias reais com passagem por SC e {len(velok_places)} cachoeiras do guia em Doutor Pedrinho / José Boiteux.
- **Rotas Bigtrail Brasil (`rotasbigtrailbrasil.com.br`)**: 5 circuitos GPX reais de SC com altimetria e waypoints.
- **Rota_De_Moto**: Serra do Corvo Branco (SC-370 / SC-110) e 4 pontos oficiais.
- **OpenStreetMap (BRouter)**: 18 rotas clássicas de SC (serras asfaltadas e trilhas de terra) com cálculo real de extensão, altimetria e percentual de piso não pavimentado (`pct_terra`).

> Nota sobre o Wikiloc: as URLs `pt.wikiloc.com/trilhas/moto-trail/brasil/santa-catarina` e `pt.wikiloc.com/trilhas/motociclismo/brasil/santa-catarina` estão protegidas por desafio anti-bot Cloudflare (`HTTP 403`), não sendo possível coletá-las automaticamente sem envio manual de `.gpx`/`.kml`.
"""
        )

    zip_path = os.path.join(OUT_DIR, "SC_Rotas_de_Moto_GPKG.zip")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fn in [
            "SC_Rotas_Moto_Completo.gpkg",
            "SC_Motociclismo_Rodovias.gpkg",
            "SC_MotoTrail_Trilhas.gpkg",
            "SC_Rotas_Por_Dificuldade.gpkg",
            "README.md",
        ]:
            zf.write(os.path.join(OUT_DIR, fn), arcname=fn)

    print("\n=== RESUMO FINAL ===")
    print(f"Total rodovias SC: {len(gdf_rodovia)} ({gdf_rodovia['extensao_km'].sum():.1f} km)")
    print(f"Total trilhas SC:  {len(gdf_trilha)} ({gdf_trilha['extensao_km'].sum():.1f} km)")
    print(f"Total pontos SC:   {len(gdf_points)}")
    print("Por dificuldade:")
    print(gdf_routes.groupby(["categoria_principal", "dificuldade"])["extensao_km"].agg(["count", "sum"]))
    print(f"\nZIP gerado: {zip_path} ({os.path.getsize(zip_path):,} bytes)")


if __name__ == "__main__":
    main()
