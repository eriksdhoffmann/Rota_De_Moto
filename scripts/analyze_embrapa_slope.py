#!/usr/bin/env python3
"""
Analise de declividade baseada na classificacao oficial da EMBRAPA (%)
para todas as trilhas (Moto-Trail / Motocross), serras/rodovias e pontos de interesse de SC.

Metodologia:
  - Elevacao DEM uniforme via Valhalla /height (SRTM / Copernicus DEM).
  - Trechos das rotas: segmentacao por distancia real de arco (150 m em trilhas/serras, 300 m em travessias longas),
    calculando declividade longitudinal (%) = |dZ| / dArco * 100 e classificando cada trecho nas 6 classes EMBRAPA:
      1. Plano (0-3%)
      2. Suave Ondulado (3-8%)
      3. Ondulado (8-20%)
      4. Forte Ondulado (20-45%)
      5. Montanhoso (45-75%)
      6. Escarpado (>75%)
  - Pontos de Interesse (mirantes, cachoeiras, travessias, serras, paradas):
    grade 3x3 (passo 30 m) e algoritmo de Horn (dz/dx, dz/dy) identico ao gdaldem slope / QGIS.
  - Dificuldade efetiva atribuida com base real na % de declividade EMBRAPA e superficie.
"""

import datetime
import json
import math
import os
import sqlite3
import urllib.request
import zipfile

import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString, MultiLineString, Point

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "Rotas_de_Moto_gpkg")
CACHE_DIR = os.path.join(ROOT, "scripts", ".cache_sc_routes")
DEM_CACHE_PATH = os.path.join(CACHE_DIR, "dem_embrapa_cache.json")

EMBRAPA_CLASSES = [
    ("Plano (0-3%)", 0.0, 3.0, "#22c55e", "Fácil", 1),
    ("Suave Ondulado (3-8%)", 3.0, 8.0, "#84cc16", "Fácil", 1),
    ("Ondulado (8-20%)", 8.0, 20.0, "#eab308", "Moderada", 2),
    ("Forte Ondulado (20-45%)", 20.0, 45.0, "#f97316", "Difícil", 3),
    ("Montanhoso (45-75%)", 45.0, 75.0, "#ef4444", "Muito Difícil", 4),
    ("Escarpado (>75%)", 75.0, 1e9, "#7c3aed", "Muito Difícil", 4),
]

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

# Pontos de interesse adicionais de Serras e Trail de SC para garantir cobertura estadual
EXTRA_SERRA_TRAIL_POIS = [
    ("extra_mirante_rio_rastro", "Mirante da Serra do Rio do Rastro (SC-390)", "Mirante / Monumento Biker", "Rodovia / Motociclismo", "osm_rio_do_rastro", "Serra do Rio do Rastro (SC-390)", -28.39342, -49.54903, "Mirante no topo dos 284 curvas da SC-390 em Bom Jardim da Serra."),
    ("extra_dona_francisca", "Mirante Serra Dona Francisca (SC-418)", "Mirante / Monumento Biker", "Rodovia / Motociclismo", "osm_dona_francisca", "Serra Dona Francisca (SC-418)", -26.20890, -49.04310, "Mirante panorâmico da Serra Dona Francisca entre Joinville e Campo Alegre."),
    ("extra_morro_igreja", "Morro da Igreja / Pedra Furada (Urubici)", "Mirante / Monumento Biker", "Rodovia / Motociclismo", "osm_morro_da_igreja", "Estrada do Morro da Igreja / Pedra Furada (Urubici)", -28.12591, -49.47456, "Ponto habitado mais alto do Sul do Brasil (1.822 m) na Serra Catarinense."),
    ("extra_serra_faxinal", "Alto da Serra do Faxinal (SC-290)", "Mirante / Monumento Biker", "Trilha / Moto-Trail", "osm_serra_faxinal", "Serra do Faxinal (SC-290 · Praia Grande → Cânions)", -29.10650, -50.03650, "Trecho íngreme em chão batido na subida da Serra do Faxinal rumo aos cânions."),
    ("extra_serra_rocinha", "Mirante Serra da Rocinha (BR-285)", "Mirante / Monumento Biker", "Rodovia / Motociclismo", "osm_serra_rocinha", "Serra da Rocinha (BR-285 · Timbé do Sul → Divisa SC/RS)", -28.79850, -49.94620, "Subida da Serra da Rocinha entre Timbé do Sul e a borda dos cânions."),
    ("extra_coxilha_rica", "Coxilha Rica — Corredor das Taipas (Lages/Painel)", "Ponto de Interesse Trail", "Trilha / Moto-Trail", "osm_coxilha_rica", "Travessia Coxilha Rica (Lages → Painel → São Joaquim)", -28.08000, -50.25000, "Trecho clássico de moto-trail entre campos de altitude e taipas históricas."),
    ("extra_campos_quiriri", "Crista dos Campos do Quiriri (Campo Alegre/Garuva)", "Ponto de Interesse Trail", "Trilha / Moto-Trail", "osm_campos_quiriri", "Serra dos Campos do Quiriri (Campo Alegre → Garuva)", -26.12000, -49.10000, "Travessia off-road pelas cristas da Serra do Quiriri."),
    ("extra_serra_corupa", "Serra de Corupá — Vale das Cachoeiras (BR-280)", "Mirante / Monumento Biker", "Rodovia / Motociclismo", "osm_serra_corupa", "Serra de Corupá (BR-280 · Rota das Cachoeiras)", -26.35100, -49.30500, "Trecho serrano sinuoso entre Corupá e São Bento do Sul."),
    ("extra_tabuleiro_rancho", "Mirante Serra da Boa Vista / Rancho Queimado", "Mirante / Monumento Biker", "Trilha / Moto-Trail", "osm_serra_tabuleiro", "Trilha Serra do Tabuleiro (Águas Mornas – Rancho Queimado – Anitápolis)", -27.67846, -49.06653, "Portal serrano da região da Serra do Tabuleiro."),
]


def classify_embrapa(slope_pct):
    for label, lo, hi, color, diff, lvl in EMBRAPA_CLASSES:
        if lo <= slope_pct < hi:
            return label, color, diff, lvl
    return EMBRAPA_CLASSES[-1][0], EMBRAPA_CLASSES[-1][3], EMBRAPA_CLASSES[-1][4], EMBRAPA_CLASSES[-1][5]


def haversine_m(lon1, lat1, lon2, lat2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def load_dem_cache():
    if os.path.exists(DEM_CACHE_PATH):
        with open(DEM_CACHE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_dem_cache(cache):
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(DEM_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f)


def fetch_valhalla_heights(latlons, cache):
    import time

    missing = []
    missing_keys = []
    for lat, lon in latlons:
        key = f"{lat:.5f},{lon:.5f}"
        if key not in cache:
            missing.append((lat, lon))
            missing_keys.append(key)

    if missing:
        uniq = {}
        for k, ll in zip(missing_keys, missing):
            uniq[k] = ll
        items = list(uniq.items())
        for i in range(0, len(items), 800):
            batch = items[i : i + 800]
            payload = json.dumps({"shape": [{"lat": ll[0], "lon": ll[1]} for _, ll in batch]}).encode()
            for attempt in range(5):
                try:
                    req = urllib.request.Request(
                        "https://valhalla1.openstreetmap.de/height",
                        data=payload,
                        headers={"Content-Type": "application/json", "User-Agent": "RotaDeMotoSC/1.0"},
                    )
                    resp = json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
                    for (k, _), h in zip(batch, resp["height"]):
                        cache[k] = h
                    save_dem_cache(cache)
                    break
                except Exception as exc:
                    if attempt == 4:
                        raise
                    time.sleep(1.5 * (attempt + 1))
            time.sleep(0.35)

    return [cache[f"{lat:.5f},{lon:.5f}"] for lat, lon in latlons]


def split_by_arc(line, target_m=150.0):
    coords = list(line.coords)
    chunks = []
    cur = [coords[0]]
    arc = 0.0
    for (x0, y0), (x1, y1) in zip(coords, coords[1:]):
        seg = haversine_m(x0, y0, x1, y1)
        if seg < 1e-3:
            continue
        while arc + seg >= target_m:
            need = target_m - arc
            t = need / seg
            nx = x0 + (x1 - x0) * t
            ny = y0 + (y1 - y0) * t
            cur.append((nx, ny))
            chunks.append((cur, target_m))
            cur = [(nx, ny)]
            x0, y0 = nx, ny
            seg -= need
            arc = 0.0
        cur.append((x1, y1))
        arc += seg
    if len(cur) >= 2 and arc >= 25.0:
        chunks.append((cur, arc))
    return chunks


def route_difficulty_from_embrapa(cat_principal, p90, mx, pct_terra, pct_forte_ond, pct_mont_esc):
    is_trail = "Trilha" in cat_principal or pct_terra >= 30.0
    if is_trail:
        if p90 >= 18.0 or (pct_mont_esc >= 0.5 and mx >= 45.0):
            return "Muito Difícil"
        if p90 >= 11.0 or pct_forte_ond >= 2.0 or mx >= 25.0:
            return "Difícil"
        if p90 >= 8.0 or pct_terra >= 40.0:
            return "Moderada"
        return "Fácil"
    else:
        if p90 >= 20.0 or pct_mont_esc >= 3.0:
            return "Muito Difícil"
        if p90 >= 12.0 or (p90 >= 10.0 and (pct_forte_ond >= 2.0 or pct_mont_esc >= 0.5)):
            return "Difícil"
        if p90 >= 8.0:
            return "Moderada"
        return "Fácil"


def build_qml_embrapa_line(attr_field="classe_embrapa", width="1.15", pen_style="solid"):
    cats_xml = []
    syms_xml = []
    for idx, (label, _, _, hex_col, _, _) in enumerate(EMBRAPA_CLASSES):
        h = hex_col.lstrip("#")
        rgb = f"{int(h[0:2],16)},{int(h[2:4],16)},{int(h[4:6],16)},255"
        cats_xml.append(f'<category render="true" symbol="{idx}" value="{label}" label="{label}"/>')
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
    <categories>{"".join(cats_xml)}</categories>
    <symbols>{"".join(syms_xml)}</symbols>
  </renderer-v2>
</qgis>'''


def build_qml_embrapa_point(attr_field="classe_embrapa"):
    cats_xml = []
    syms_xml = []
    sizes = ["2.6", "2.8", "3.1", "3.5", "3.9", "4.3"]
    for idx, (label, _, _, hex_col, _, _) in enumerate(EMBRAPA_CLASSES):
        h = hex_col.lstrip("#")
        rgb = f"{int(h[0:2],16)},{int(h[2:4],16)},{int(h[4:6],16)},255"
        cats_xml.append(f'<category render="true" symbol="{idx}" value="{label}" label="{label}"/>')
        syms_xml.append(
            f'''<symbol alpha="1" clip_to_extent="1" force_rhr="0" name="{idx}" type="marker">
          <layer class="SimpleMarker" enabled="1" locked="0" pass="0">
            <Option type="Map">
              <Option name="color" type="QString" value="{rgb}"/>
              <Option name="outline_color" type="QString" value="255,255,255,255"/>
              <Option name="outline_width" type="QString" value="0.45"/>
              <Option name="size" type="QString" value="{sizes[idx]}"/>
              <Option name="size_unit" type="QString" value="MM"/>
            </Option>
          </layer>
        </symbol>'''
        )
    return f'''<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis styleCategories="Symbology" version="3.34.0">
  <renderer-v2 attr="{attr_field}" enableorderby="0" forceraster="0" referencescale="-1" symbollevels="0" type="categorizedSymbol">
    <categories>{"".join(cats_xml)}</categories>
    <symbols>{"".join(syms_xml)}</symbols>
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
        if qml is None:
            continue
        cur.execute("DELETE FROM layer_styles WHERE f_table_name = ?", (layer_name,))
        cur.execute(
            """
            INSERT INTO layer_styles
                (f_table_catalog, f_table_schema, f_table_name, f_geometry_column,
                 styleName, styleQML, styleSLD, useAsDefault, description, owner, ui, update_time)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("", "", layer_name, "geom", style_name, qml, "", 1, f"Estilo {style_name}", "RotaDeMotoSC", "", now),
        )
    con.commit()
    con.close()


def read_existing_styles(gpkg_path):
    con = sqlite3.connect(gpkg_path)
    rows = con.execute("SELECT f_table_name, styleName, styleQML FROM layer_styles WHERE useAsDefault = 1").fetchall()
    con.close()
    return {r[0]: (r[1], r[2]) for r in rows}


def main():
    cache = load_dem_cache()
    p_comp = os.path.join(OUT_DIR, "SC_Rotas_Moto_Completo.gpkg")
    p_rod = os.path.join(OUT_DIR, "SC_Motociclismo_Rodovias.gpkg")
    p_trl = os.path.join(OUT_DIR, "SC_MotoTrail_Trilhas.gpkg")
    p_dif = os.path.join(OUT_DIR, "SC_Rotas_Por_Dificuldade.gpkg")

    # Preserva estilos originais das camadas existentes
    st_comp = read_existing_styles(p_comp)
    st_rod = read_existing_styles(p_rod)
    st_trl = read_existing_styles(p_trl)
    st_dif = read_existing_styles(p_dif)

    gdf_rod = gpd.read_file(p_comp, layer="rotas_rodovia_motociclismo")
    gdf_trl = gpd.read_file(p_comp, layer="rotas_trilha_moto_trail")
    gdf_velok_full = gpd.read_file(p_comp, layer="rotas_velok_viagens_completas")
    gdf_pts = gpd.read_file(p_comp, layer="pontos_parada_e_apoio")
    gdf_sc = gpd.read_file(p_comp, layer="limite_santa_catarina")

    # Adiciona POIs extras de serras/trilhas se nao existirem
    existing_ids = set(gdf_pts["id_ponto"])
    extra_rows = []
    for pid, nm, tp, cat, rid, rnm, lat, lon, desc in EXTRA_SERRA_TRAIL_POIS:
        if pid not in existing_ids:
            extra_rows.append(
                {
                    "id_ponto": pid,
                    "nome": nm,
                    "tipo_ponto": tp,
                    "categoria": cat,
                    "rota_id": rid,
                    "rota_nome": rnm,
                    "fonte": "Rota_De_Moto / OSM",
                    "url_fonte": "https://www.openstreetmap.org/",
                    "alt_m": 0,
                    "lat": round(lat, 6),
                    "lon": round(lon, 6),
                    "descricao": desc,
                    "geometry": Point(lon, lat),
                }
            )
    if extra_rows:
        gdf_pts = gpd.GeoDataFrame(pd.concat([gdf_pts, gpd.GeoDataFrame(extra_rows, crs="EPSG:4326")], ignore_index=True), crs="EPSG:4326")

    # -----------------------------------------------------------------------
    # 1. Analise Horn 3x3 EMBRAPA nos Pontos de Interesse
    # -----------------------------------------------------------------------
    print(f"1) Analisando declividade EMBRAPA (Horn 3x3) em {len(gdf_pts)} pontos de interesse...")
    cell = 30.0
    grid_latlons = []
    for _, r in gdf_pts.iterrows():
        lat, lon = float(r.geometry.y), float(r.geometry.x)
        dlat = cell / 111132.0
        dlon = cell / (111320.0 * math.cos(math.radians(lat)))
        for dr in [1, 0, -1]:
            for dc in [-1, 0, 1]:
                grid_latlons.append((lat + dr * dlat, lon + dc * dlon))

    pt_heights = fetch_valhalla_heights(grid_latlons, cache)
    pt_cols = {
        "alt_dem_m": [],
        "decliv_pct": [],
        "decliv_graus": [],
        "classe_embrapa": [],
        "dificuldade_decliv": [],
        "nivel_decliv": [],
        "cor_embrapa": [],
    }
    for i, (_, r) in enumerate(gdf_pts.iterrows()):
        z = pt_heights[i * 9 : (i + 1) * 9]
        if any(v is None for v in z):
            slope = 0.0
            zc = int(r.get("alt_m") or 0)
        else:
            # z = [NW, N, NE, W, C, E, SW, S, SE]
            dz_dx = ((z[2] + 2.0 * z[5] + z[8]) - (z[0] + 2.0 * z[3] + z[6])) / (8.0 * cell)
            dz_dy = ((z[0] + 2.0 * z[1] + z[2]) - (z[6] + 2.0 * z[7] + z[8])) / (8.0 * cell)
            slope = round(math.hypot(dz_dx, dz_dy) * 100.0, 2)
            zc = int(round(z[4]))
        deg = round(math.degrees(math.atan(slope / 100.0)), 1)
        cls, col, diff, lvl = classify_embrapa(slope)
        pt_cols["alt_dem_m"].append(zc)
        pt_cols["decliv_pct"].append(slope)
        pt_cols["decliv_graus"].append(deg)
        pt_cols["classe_embrapa"].append(cls)
        pt_cols["dificuldade_decliv"].append(diff)
        pt_cols["nivel_decliv"].append(lvl)
        pt_cols["cor_embrapa"].append(col)

    for k, v in pt_cols.items():
        gdf_pts[k] = v
    gdf_pts["alt_m"] = gdf_pts["alt_dem_m"]

    print("   Distribuicao EMBRAPA dos pontos:", gdf_pts["classe_embrapa"].value_counts().to_dict())

    # -----------------------------------------------------------------------
    # 2. Segmentacao e Analise EMBRAPA ao longo de TODAS as Rotas e Trilhas
    # -----------------------------------------------------------------------
    all_routes = pd.concat([gdf_rod, gdf_trl], ignore_index=True)
    print(f"2) Segmentando e analisando declividade EMBRAPA ao longo de {len(all_routes)} rotas/trilhas...")

    # Prepara todos os pontos de borda de segmentos para batch DEM
    route_chunks = []
    batch_latlons = []
    for idx, r in all_routes.iterrows():
        step_m = 300.0 if r["fonte"] == "Velok" else 150.0
        lines = list(r.geometry.geoms) if isinstance(r.geometry, MultiLineString) else [r.geometry]
        line_entries = []
        for l in lines:
            chunks = split_by_arc(l, step_m)
            if not chunks:
                continue
            # Como o fim de chunk i == inicio de chunk i+1, consultamos apenas os n+1 nos de fronteira
            start_i = len(batch_latlons)
            batch_latlons.append((chunks[0][0][0][1], chunks[0][0][0][0]))
            for ch, _ in chunks:
                batch_latlons.append((ch[-1][1], ch[-1][0]))
            line_entries.append((chunks, start_i, len(chunks) + 1))
        route_chunks.append(line_entries)

    print(f"   Consultando DEM Valhalla /height para {len(batch_latlons)} nos de trechos (com cache)...")
    all_zs = fetch_valhalla_heights(batch_latlons, cache)

    segment_records = []
    updated_route_stats = []

    for r_idx, (_, r) in enumerate(all_routes.iterrows()):
        line_entries = route_chunks[r_idx]
        seg_slopes = []
        seg_arcs = []
        class_km = {c[0]: 0.0 for c in EMBRAPA_CLASSES}
        all_route_z = []

        seg_order = 0
        for chunks, start_i, cnt in line_entries:
            zs = all_zs[start_i : start_i + cnt]
            for c_i, (ch, arc_m) in enumerate(chunks):
                z0, z1 = zs[c_i], zs[c_i + 1]
                if z0 is None or z1 is None:
                    slope = 0.0
                    z0v, z1v = 0, 0
                else:
                    slope = round(abs(z1 - z0) / arc_m * 100.0, 2)
                    z0v, z1v = int(round(z0)), int(round(z1))
                    all_route_z.extend([z0v, z1v])
                cls, col, diff, lvl = classify_embrapa(slope)
                km_seg = arc_m / 1000.0
                class_km[cls] += km_seg
                seg_slopes.append(slope)
                seg_arcs.append(km_seg)
                seg_order += 1
                segment_records.append(
                    {
                        "id_trecho": f"{r['id_rota']}_seg_{seg_order:04d}",
                        "ordem": seg_order,
                        "id_rota": r["id_rota"],
                        "nome_rota": r["nome"],
                        "categoria_principal": r["categoria_principal"],
                        "tipo_rota": r["tipo_rota"],
                        "estilo_moto": r["estilo_moto"],
                        "regiao_sc": r["regiao_sc"],
                        "superficie": r["superficie"],
                        "extensao_m": round(arc_m, 1),
                        "alt_ini_m": z0v,
                        "alt_fim_m": z1v,
                        "desnivel_m": z1v - z0v,
                        "decliv_pct": slope,
                        "decliv_graus": round(math.degrees(math.atan(slope / 100.0)), 1),
                        "classe_embrapa": cls,
                        "dificuldade_decliv": diff,
                        "nivel_decliv": lvl,
                        "cor_embrapa": col,
                        "geometry": LineString(ch),
                    }
                )

        total_km = sum(seg_arcs) or 1.0
        sorted_slopes = sorted(seg_slopes) if seg_slopes else [0.0]
        n = len(sorted_slopes)
        med_s = round(sorted_slopes[n // 2], 2)
        p90_s = round(sorted_slopes[min(n - 1, int(n * 0.90))], 2)
        max_s = round(sorted_slopes[-1], 2)

        pct_classes = {k: round(100.0 * v / total_km, 1) for k, v in class_km.items()}
        dom_cls = max(class_km.items(), key=lambda x: x[1])[0]
        p90_cls, _, _, _ = classify_embrapa(p90_s)
        max_cls, _, _, _ = classify_embrapa(max_s)

        pct_forte_ond = pct_classes["Forte Ondulado (20-45%)"]
        pct_mont_esc = pct_classes["Montanhoso (45-75%)"] + pct_classes["Escarpado (>75%)"]
        dif_efetiva = route_difficulty_from_embrapa(
            r["categoria_principal"], p90_s, max_s, float(r["pct_terra"]), pct_forte_ond, pct_mont_esc
        )

        alt_min = min(all_route_z) if all_route_z else int(r["alt_min_m"])
        alt_max = max(all_route_z) if all_route_z else int(r["alt_max_m"])

        updated_route_stats.append(
            {
                "alt_min_m": alt_min,
                "alt_max_m": alt_max,
                "decliv_med_pct": med_s,
                "decliv_p90_pct": p90_s,
                "decliv_max_pct": max_s,
                "classe_embrapa_dom": dom_cls,
                "classe_embrapa_p90": p90_cls,
                "classe_embrapa_max": max_cls,
                "pct_plano_0_3": pct_classes["Plano (0-3%)"],
                "pct_suave_3_8": pct_classes["Suave Ondulado (3-8%)"],
                "pct_ondulado_8_20": pct_classes["Ondulado (8-20%)"],
                "pct_forte_ond_20_45": pct_classes["Forte Ondulado (20-45%)"],
                "pct_montanhoso_45_75": pct_classes["Montanhoso (45-75%)"],
                "pct_escarpado_75_mais": pct_classes["Escarpado (>75%)"],
                "dificuldade": dif_efetiva,
                "nivel_dif": DIFF_LEVELS[dif_efetiva],
                "cor_estilo": DIFF_COLORS[dif_efetiva],
            }
        )

    df_stats = pd.DataFrame(updated_route_stats)
    for col in df_stats.columns:
        all_routes[col] = df_stats[col].values

    gdf_routes_upd = gpd.GeoDataFrame(all_routes, crs="EPSG:4326")
    gdf_rod_upd = gdf_routes_upd[gdf_routes_upd["categoria_principal"] == "Rodovia / Motociclismo"].copy()
    gdf_trl_upd = gdf_routes_upd[gdf_routes_upd["categoria_principal"] == "Trilha / Moto-Trail"].copy()

    gdf_segs = gpd.GeoDataFrame(segment_records, crs="EPSG:4326")
    gdf_segs_trl = gdf_segs[gdf_segs["categoria_principal"] == "Trilha / Moto-Trail"].copy()
    gdf_segs_rod = gdf_segs[gdf_segs["categoria_principal"] == "Rodovia / Motociclismo"].copy()

    print(f"   Total de trechos analisados: {len(gdf_segs)} (Trilhas={len(gdf_segs_trl)}, Rodovias/Serras={len(gdf_segs_rod)})")
    print("   Distribuicao EMBRAPA dos trechos:", gdf_segs["classe_embrapa"].value_counts().to_dict())

    # -----------------------------------------------------------------------
    # 3. Atualizar todos os GeoPackages + criar SC_Analise_Declividade_EMBRAPA.gpkg
    # -----------------------------------------------------------------------
    qml_seg_rod = build_qml_embrapa_line("classe_embrapa", width="1.10", pen_style="solid")
    qml_seg_trl = build_qml_embrapa_line("classe_embrapa", width="1.15", pen_style="solid")
    qml_pts_emb = build_qml_embrapa_point("classe_embrapa")

    # 3A) SC_Analise_Declividade_EMBRAPA.gpkg
    p_emb = os.path.join(OUT_DIR, "SC_Analise_Declividade_EMBRAPA.gpkg")
    if os.path.exists(p_emb):
        os.remove(p_emb)
    gdf_segs_trl.to_file(p_emb, layer="trechos_embrapa_trilhas", driver="GPKG")
    gdf_segs_rod.to_file(p_emb, layer="trechos_embrapa_serras_rodovias", driver="GPKG")
    gdf_pts.to_file(p_emb, layer="pontos_interesse_embrapa", driver="GPKG")
    gdf_routes_upd.to_file(p_emb, layer="resumo_rotas_embrapa", driver="GPKG")
    attach_qgis_styles(
        p_emb,
        {
            "trechos_embrapa_trilhas": ("Declividade EMBRAPA (Trilhas)", qml_seg_trl),
            "trechos_embrapa_serras_rodovias": ("Declividade EMBRAPA (Serras/Rodovias)", qml_seg_rod),
            "pontos_interesse_embrapa": ("Declividade EMBRAPA (Pontos)", qml_pts_emb),
            "resumo_rotas_embrapa": st_comp.get("rotas_rodovia_motociclismo", (None, None)),
        },
    )

    # 3B) SC_Rotas_Moto_Completo.gpkg
    if os.path.exists(p_comp):
        os.remove(p_comp)
    gdf_rod_upd.to_file(p_comp, layer="rotas_rodovia_motociclismo", driver="GPKG")
    gdf_trl_upd.to_file(p_comp, layer="rotas_trilha_moto_trail", driver="GPKG")
    gdf_velok_full.to_file(p_comp, layer="rotas_velok_viagens_completas", driver="GPKG")
    gdf_pts.to_file(p_comp, layer="pontos_parada_e_apoio", driver="GPKG")
    gdf_segs.to_file(p_comp, layer="trechos_declividade_embrapa", driver="GPKG")
    gdf_sc.to_file(p_comp, layer="limite_santa_catarina", driver="GPKG")
    st_comp["trechos_declividade_embrapa"] = ("Declividade EMBRAPA (%)", qml_seg_trl)
    st_comp["pontos_parada_e_apoio"] = ("Declividade EMBRAPA (Pontos)", qml_pts_emb)
    attach_qgis_styles(p_comp, st_comp)

    # 3C) SC_Motociclismo_Rodovias.gpkg
    if os.path.exists(p_rod):
        os.remove(p_rod)
    pts_rod = gdf_pts[gdf_pts["categoria"] == "Rodovia / Motociclismo"]
    rod_map = {
        "rodovia_cenica_serra": gdf_rod_upd[gdf_rod_upd["tipo_rota"].str.contains("Serra", na=False)],
        "rodovia_litoranea": gdf_rod_upd[gdf_rod_upd["tipo_rota"].str.contains("Litor", na=False)],
        "rodovia_touring_regional": gdf_rod_upd[gdf_rod_upd["tipo_rota"].str.contains("Touring", na=False)],
        "rodovia_viagem_velok_sc": gdf_rod_upd[gdf_rod_upd["fonte"] == "Velok"],
        "pontos_parada_rodovia": pts_rod,
        "trechos_declividade_serras": gdf_segs_rod,
    }
    for lname, sub in rod_map.items():
        if len(sub) > 0:
            sub.to_file(p_rod, layer=lname, driver="GPKG")
    st_rod["trechos_declividade_serras"] = ("Declividade EMBRAPA (Serras)", qml_seg_rod)
    st_rod["pontos_parada_rodovia"] = ("Declividade EMBRAPA (Pontos)", qml_pts_emb)
    attach_qgis_styles(p_rod, st_rod)

    # 3D) SC_MotoTrail_Trilhas.gpkg
    if os.path.exists(p_trl):
        os.remove(p_trl)
    pts_trl = gdf_pts[gdf_pts["categoria"] == "Trilha / Moto-Trail"]
    trl_map = {
        "bigtrail_adventure_moderada": gdf_trl_upd[gdf_trl_upd["dificuldade"] == "Moderada"],
        "trail_terra_e_rural": gdf_trl_upd[gdf_trl_upd["dificuldade"].isin(["Fácil", "Difícil"])],
        "offroad_tecnico_enduro": gdf_trl_upd[gdf_trl_upd["dificuldade"] == "Muito Difícil"],
        "pontos_trilha_e_cachoeiras": pts_trl,
        "trechos_declividade_trilhas": gdf_segs_trl,
    }
    for lname, sub in trl_map.items():
        if len(sub) > 0:
            sub.to_file(p_trl, layer=lname, driver="GPKG")
    st_trl["trechos_declividade_trilhas"] = ("Declividade EMBRAPA (Trilhas)", qml_seg_trl)
    st_trl["pontos_trilha_e_cachoeiras"] = ("Declividade EMBRAPA (Pontos)", qml_pts_emb)
    attach_qgis_styles(p_trl, st_trl)

    # 3E) SC_Rotas_Por_Dificuldade.gpkg
    if os.path.exists(p_dif):
        os.remove(p_dif)
    dif_map = {
        "dificuldade_1_facil": gdf_routes_upd[gdf_routes_upd["dificuldade"] == "Fácil"],
        "dificuldade_2_moderada": gdf_routes_upd[gdf_routes_upd["dificuldade"] == "Moderada"],
        "dificuldade_3_dificil": gdf_routes_upd[gdf_routes_upd["dificuldade"] == "Difícil"],
        "dificuldade_4_muito_dificil": gdf_routes_upd[gdf_routes_upd["dificuldade"] == "Muito Difícil"],
    }
    for lname, sub in dif_map.items():
        if len(sub) > 0:
            sub.to_file(p_dif, layer=lname, driver="GPKG")
    attach_qgis_styles(p_dif, st_dif)

    print("\n=== RESUMO DAS ROTAS APOS ANALISE EMBRAPA ===")
    cols_show = ["nome", "dificuldade", "decliv_med_pct", "decliv_p90_pct", "decliv_max_pct", "classe_embrapa_p90"]
    print(gdf_routes_upd[cols_show].to_string(index=False))


if __name__ == "__main__":
    main()
