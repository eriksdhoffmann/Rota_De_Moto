#!/usr/bin/env python3
"""
Gera todos os artefatos geoespaciais e 3D da Rota Serra do Corvo Branco
(Grão-Pará -> Fenda da Rocha do Corvo Branco -> Café do Rota Bikers -> Mirante de Urubici):
  1. assets/shp/estrada_serra_corvo_branco.{shp,shx,dbf,prj,cpg}
  2. assets/shp/pontos_serra_corvo_branco.{shp,shx,dbf,prj,cpg}
  3. assets/shp/rota_serra_corvo_branco.geojson
  4. assets/modelos/sc_terreno.glb (GLB de SC com a estrada e os 4 pontos embutidos)
  5. js/sc-mapa3d-glb.js (fallback Base64 para abertura offline via file://)
  6. js/rota-corvo-branco.js (dados estruturados + sombra estática para o visor Three.js)
"""

import base64
import heapq
import json
import math
import os
import struct

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_GLB = "/tmp/Geoturismo_Interativo/assets/modelos/sc_terreno.glb"
SDF_JS = "/tmp/Geoturismo_Interativo/js/sc-regioes-sdf.js"
OSM_JSON = "/tmp/osm_corvo.json"

GEOREF = {
    "projection": "equirect",
    "A": 0.17484997464892235,
    "B": 9.431603736643485,
    "C": 0.28649230458314784,
    "D": 8.42387154976973,
}
UV_FIT = {
    "au": 0.408323,
    "bu": 0.500671,
    "av": 0.590974,
    "bv": 0.499044,
}

WGS84_PRJ = (
    'GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",'
    'SPHEROID["WGS_1984",6378137.0,298.257223563]],'
    'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]'
)


def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def lonlat_to_uv(lon, lat):
    u = GEOREF["A"] * lon + GEOREF["B"]
    v = GEOREF["C"] * lat + GEOREF["D"]
    return u, v


def uv_to_local_xy(u, v):
    lx = (u - UV_FIT["bu"]) / UV_FIT["au"]
    ly = (v - UV_FIT["bv"]) / UV_FIT["av"]
    return lx, ly


def lonlat_to_local_xy(lon, lat):
    u, v = lonlat_to_uv(lon, lat)
    return uv_to_local_xy(u, v)


# ---------------------------------------------------------------------------
# 1. Extrair rota real SC-370 / SC-110 do OSM (ou GeoJSON existente)
# ---------------------------------------------------------------------------
def build_route_from_osm():
    with open(OSM_JSON, "r", encoding="utf-8") as f:
        data = json.load(f)
    nodes = data["nodes"]
    ways = data["ways"]

    skip = {"footway", "path", "steps", "cycleway", "pedestrian", "service"}
    adj = {}
    sc_nodes = set()

    for wid, w in ways.items():
        hw = w["tags"].get("highway", "")
        if hw in skip:
            continue
        ref = w["tags"].get("ref", "")
        is_sc = ("370" in ref) or ("110" in ref)
        if is_sc:
            sc_nodes.update(w["nds"])
        pen = 1.0 if is_sc else (1.5 if hw in ("primary", "secondary", "tertiary", "unclassified", "residential") else 10.0)
        nds = w["nds"]
        for a, b in zip(nds, nds[1:]):
            if a in nodes and b in nodes:
                lat1, lon1, _ = nodes[a]
                lat2, lon2, _ = nodes[b]
                d = haversine_m(lat1, lon1, lat2, lon2) * pen
                adj.setdefault(a, []).append((b, d))
                adj.setdefault(b, []).append((a, d))

    def nearest_in(lat, lon, pool):
        best, best_d = None, 1e18
        for nid in pool:
            if nid in nodes and nid in adj:
                nlat, nlon, _ = nodes[nid]
                d = (nlat - lat) ** 2 + (nlon - lon) ** 2
                if d < best_d:
                    best_d, best = d, nid
        return best

    def shortest_path(s, t):
        pq = [(0.0, s)]
        dist = {s: 0.0}
        prev = {}
        while pq:
            d, u = heapq.heappop(pq)
            if u == t:
                break
            if d > dist.get(u, 1e18):
                continue
            for v, w in adj.get(u, []):
                nd = d + w
                if nd < dist.get(v, 1e18):
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(pq, (nd, v))
        path = []
        cur = t
        while cur != s:
            path.append(cur)
            cur = prev[cur]
        path.append(s)
        path.reverse()
        return path

    p1 = nearest_in(-28.185694, -49.216396, adj.keys())
    p2 = str(ways["262402111"]["nds"][1])  # Fenda da Rocha do Corvo Branco (cutting=yes)
    p3 = nearest_in(-27.9987446, -49.5544447, sc_nodes)  # SC-370 em frente ao Café Rota Bikers
    p4 = nearest_in(-28.0245420, -49.6060944, adj.keys())  # Mirante de Urubici

    nids = [p1, p2, p3, p4]
    raw_legs = []
    for i in range(3):
        path = shortest_path(nids[i], nids[i + 1])
        coords = [[round(nodes[n][1], 6), round(nodes[n][0], 6)] for n in path]
        dist_m = sum(
            haversine_m(coords[k][1], coords[k][0], coords[k + 1][1], coords[k + 1][0])
            for k in range(len(coords) - 1)
        )
        raw_legs.append((coords, dist_m / 1000.0))

    waypoints = [
        {
            "id": "grao_para",
            "order": 1,
            "glbNode": "Ponto_01_Grao_Para",
            "name": "Grão-Pará (Início da Subida)",
            "shortName": "Grão-Pará",
            "municipio": "Grão-Pará · SC",
            "roadRef": "SC-370 (km 0,0)",
            "km": 0.0,
            "altM": 110,
            "color": "#10b981",
            "lat": nodes[p1][0],
            "lon": nodes[p1][1],
            "subtitle": "Ponto de partida · Pé da Serra do Corvo Branco",
            "description": (
                "Início do percurso no sentido inverso ao tradicional (subindo a serra). "
                "De Grão-Pará, a moto deixa a planície a 110 m de altitude rumo às encostas "
                "íngremes da Serra Geral pela rodovia SC-370."
            ),
            "googleMapsUrl": f"https://www.google.com/maps/search/?api=1&query={nodes[p1][0]:.6f},{nodes[p1][1]:.6f}",
        },
        {
            "id": "fenda_corvo_branco",
            "order": 2,
            "glbNode": "Ponto_02_Fenda_Corvo_Branco",
            "name": "Fenda da Rocha do Corvo Branco",
            "shortName": "Fenda do Corvo Branco",
            "municipio": "Grão-Pará / Urubici · SC",
            "roadRef": "SC-370 (Corte de Rocha)",
            "km": round(raw_legs[0][1], 2),
            "altM": 1220,
            "color": "#ef4444",
            "lat": nodes[p2][0],
            "lon": nodes[p2][1],
            "subtitle": "Maior corte em rocha do Brasil (~90 m)",
            "description": (
                "Após vencer as curvas fechadas em 'W' e mais de 1.100 m de desnível desde "
                "Grão-Pará, a estrada atravessa a icônica fenda aberta em paredões de arenito "
                "de 90 metros de altura no alto da Serra do Corvo Branco."
            ),
            "googleMapsUrl": f"https://www.google.com/maps/search/?api=1&query={nodes[p2][0]:.6f},{nodes[p2][1]:.6f}",
            "pano360": {
                "type": "svembed",
                "label": "Fenda da Serra do Corvo Branco 360°",
                "embedUrl": "https://maps.google.com/maps?layer=c&cbll=-28.0552664,-49.3677169&cbp=12,109.86,,0,-14.77&panoid=GTlguYB46UkDsO6m7npYaw&output=svembed",
                "mapsUrl": "https://www.google.com/maps/place/Fenda+da+Serra+do+Corvo+Branco/@-28.0552664,-49.3677169,1159a,75y,109.86h,75.23t/data=!3m7!1e1!3m5!1sGTlguYB46UkDsO6m7npYaw!2e0!6shttps:%2F%2Fstreetviewpixels-pa.clients6.google.com%2Fv1%2Fthumbnail%3Fcb_client%3Dmaps_sv.tactile%26w%3D900%26h%3D600%26pitch%3D14.766859080792642%26panoid%3DGTlguYB46UkDsO6m7npYaw%26yaw%3D109.86341338546671!7i16384!8i8192!4m9!3m8!1s0x9520570054d1af31:0x27bfc547018ec6a6!8m2!3d-28.0554331!4d-49.3678059!10e5!14m1!1BCgIgARICCAI!16s%2Fg%2F11z7n1xjjq?entry=ttu",
            },
        },
        {
            "id": "cafe_rota_bikers",
            "order": 3,
            "glbNode": "Ponto_03_Cafe_Rota_Bikers",
            "name": "Café do Rota Bikers (Rota 370 Urubici)",
            "shortName": "Café Rota Bikers",
            "municipio": "Urubici · SC",
            "roadRef": "SC-370 · Monumento 04 Rota Biker",
            "km": round(raw_legs[0][1] + raw_legs[1][1], 2),
            "altM": 915,
            "color": "#f59e0b",
            "lat": -27.9987446,
            "lon": -49.5544447,
            "subtitle": "Parada oficial dos motociclistas na Rota 370",
            "description": (
                "Ponto de encontro biker na SC-370 em Urubici, sede do Monumento 04 do "
                "Cumprimento Biker. Parada clássica para café, carimbo do passaporte e "
                "resenha após cruzar a Serra do Corvo Branco."
            ),
            "googleMapsUrl": "https://www.google.com/maps/place/Rota+370+Urubici/@-27.9987446,-49.5544447,17z",
            "emblem": "assets/img/monumento-rota-biker.png",
            "emblemLabel": "Monumento 04 · Rota Biker",
            "emblemUrl": "https://monumentobikers.com.br/",
            "pano360": {
                "type": "equirect",
                "label": "Café Rota 370 Urubici 360°",
                "imageUrl": "assets/panoramas/cafe_rota_bikers_360.jpg",
                "fallbackUrl": "https://lh3.googleusercontent.com/gpms-cs-s/AM4Q-U-ACZU-6M1mppKcn4BfDv7vBA7MQKk4QwqjuZoepvsEml-nx7SJo-1PQHkNuFnF_j9BCg5E5n8d1Ohk0UzB-R2BdJkTS6zbq28HdoveQ2tZWtPwqLUMBi7m9ciK6wdmiMFehNqo=w4096-h2048",
                "initialYaw": 180.0,
                "initialPitch": -10.0,
                "mapsUrl": "https://www.google.com/maps/place/Rota+370+Urubici/@-27.9984179,-49.5548572,3a,75y,180h,100t/data=!3m8!1e1!3m6!1sCIHM0ogKEICAgIDK_O-SYw!2e10!3e11!6shttps:%2F%2Flh3.googleusercontent.com%2Fgpms-cs-s%2FAM4Q-U-ACZU-6M1mppKcn4BfDv7vBA7MQKk4QwqjuZoepvsEml-nx7SJo-1PQHkNuFnF_j9BCg5E5n8d1Ohk0UzB-R2BdJkTS6zbq28HdoveQ2tZWtPwqLUMBi7m9ciK6wdmiMFehNqo%3Dw900-h600-k-no-pi-10-ya180-ro0-fo100!7i5472!8i2736!4m9!3m8!1s0x952043e4ec725553:0xe4c24c65ef0c3f2f!8m2!3d-27.9987446!4d-49.5544447!10e5!14m1!1BCgIgARICCAI!16s%2Fg%2F11hf2c4w1d?entry=ttu",
            },
        },
        {
            "id": "mirante_urubici",
            "order": 4,
            "glbNode": "Ponto_04_Mirante_Urubici",
            "name": "Mirante de Urubici",
            "shortName": "Mirante de Urubici",
            "municipio": "Urubici · SC",
            "roadRef": "SC-110 · Chegada",
            "km": round(raw_legs[0][1] + raw_legs[1][1] + raw_legs[2][1], 2),
            "altM": 1260,
            "color": "#0ea5e9",
            "lat": -28.0245420,
            "lon": -49.6060944,
            "subtitle": "Ponto final · Vista panorâmica do vale de Urubici",
            "description": (
                "Encerramento da rota no alto da SC-110, com vista panorâmica de 360° "
                "sobre o vale do Rio Canoas, a cidade de Urubici e as cristas da Serra "
                "Catarinense."
            ),
            "googleMapsUrl": "https://www.google.com/maps/search/?api=1&query=-28.0245420,-49.6060944",
            "pano360": {
                "type": "equirect",
                "label": "Mirante de Urubici 360°",
                "imageUrl": "assets/panoramas/mirante_urubici_360.jpg",
                "fallbackUrl": "https://lh3.googleusercontent.com/gpms-cs-s/AM4Q-U-HSMX4GR-hm1xFoVjPRZsZFo2uuUlqlB84glrgxf3EoyVrQYhnENpyZE4VLsHyG_JzQjSrQ7cUnPyYxzC410RjeIF_Os4_EfNxYM39tFVx_ys2f6uoIvwqlr1QCcC-WUMctezO=w4096-h2048",
                "initialYaw": 335.12,
                "initialPitch": 10.43,
                "mapsUrl": "https://www.google.com/maps/place/28%C2%B001'28.4%22S+49%C2%B036'21.9%22W/@-28.0245119,-49.6060403,3a,75y,335.12h,79.57t/data=!3m8!1e1!3m6!1sCIHM0ogKEICAgIDq2rydlAE!2e10!3e11!6shttps:%2F%2Flh3.googleusercontent.com%2Fgpms-cs-s%2FAM4Q-U-HSMX4GR-hm1xFoVjPRZsZFo2uuUlqlB84glrgxf3EoyVrQYhnENpyZE4VLsHyG_JzQjSrQ7cUnPyYxzC410RjeIF_Os4_EfNxYM39tFVx_ys2f6uoIvwqlr1QCcC-WUMctezO%3Dw900-h600-k-no-pi10.43067614116815-ya335.11768353513287-ro0-fo100!7i4096!8i2048!4m4!3m3!8m2!3d-28.024542!4d-49.6060944?entry=ttu",
            },
        },
    ]

    leg_defs = [
        {
            "id": "trecho_1_subida",
            "order": 1,
            "name": "Subida da Serra (Grão-Pará → Fenda)",
            "from": "Grão-Pará",
            "to": "Fenda da Rocha do Corvo Branco",
            "roadRef": "SC-370",
            "distanceKm": round(raw_legs[0][1], 2),
            "coords": raw_legs[0][0],
        },
        {
            "id": "trecho_2_planalto",
            "order": 2,
            "name": "Planalto até o Café (Fenda → Rota 370)",
            "from": "Fenda da Rocha do Corvo Branco",
            "to": "Café do Rota Bikers",
            "roadRef": "SC-370",
            "distanceKm": round(raw_legs[1][1], 2),
            "coords": raw_legs[1][0],
        },
        {
            "id": "trecho_3_mirante",
            "order": 3,
            "name": "Rumo ao Mirante (Rota 370 → Mirante)",
            "from": "Café do Rota Bikers",
            "to": "Mirante de Urubici",
            "roadRef": "SC-370 / SC-110",
            "distanceKm": round(raw_legs[2][1], 2),
            "coords": raw_legs[2][0],
        },
    ]
    return waypoints, leg_defs


# ---------------------------------------------------------------------------
# 2. Escritor ESRI Shapefile puro em Python (.shp / .shx / .dbf / .prj / .cpg)
# ---------------------------------------------------------------------------
def write_dbf(path, fields, records):
    # fields: [(name, ftype, length, decimals)]
    num_rec = len(records)
    header_bytes = 32 + 32 * len(fields) + 1
    rec_bytes = 1 + sum(f[2] for f in fields)
    header = struct.pack(
        "<BBBBIHH20x",
        3,
        26, 12, 1,
        num_rec,
        header_bytes,
        rec_bytes,
    )
    field_descs = bytearray()
    for name, ftype, flen, fdec in fields:
        nm = name.encode("ascii")[:11].ljust(11, b"\x00")
        field_descs += struct.pack("<11sc4xBB14x", nm, ftype.encode("ascii"), flen, fdec)
    body = bytearray()
    for rec in records:
        body.append(0x20)
        for (name, ftype, flen, fdec), val in zip(fields, rec):
            if ftype == "C":
                raw = str(val).encode("utf-8")[:flen]
                body += raw.ljust(flen, b" ")
            elif ftype in ("N", "F"):
                if fdec > 0:
                    s = f"{float(val):.{fdec}f}"
                else:
                    s = str(int(val))
                body += s.encode("ascii")[-flen:].rjust(flen, b" ")
    with open(path, "wb") as f:
        f.write(header)
        f.write(field_descs)
        f.write(b"\x0d")
        f.write(body)
        f.write(b"\x1a")


def write_shapefile_polylines(base_path, polylines_coords, fields, records):
    shp_records = bytearray()
    shx_records = bytearray()
    xmin = ymin = 1e18
    xmax = ymax = -1e18

    offset_words = 50  # 100-byte header = 50 16-bit words
    for idx, coords in enumerate(polylines_coords, start=1):
        xs = [c[0] for c in coords]
        ys = [c[1] for c in coords]
        rxmin, rxmax = min(xs), max(xs)
        rymin, rymax = min(ys), max(ys)
        xmin, xmax = min(xmin, rxmin), max(xmax, rxmax)
        ymin, ymax = min(ymin, rymin), max(ymax, rymax)

        n_pts = len(coords)
        content = bytearray()
        content += struct.pack("<iddddii", 3, rxmin, rymin, rxmax, rymax, 1, n_pts)
        content += struct.pack("<i", 0)
        for x, y in coords:
            content += struct.pack("<dd", float(x), float(y))
        clen_words = len(content) // 2
        shp_records += struct.pack(">ii", idx, clen_words) + content
        shx_records += struct.pack(">ii", offset_words, clen_words)
        offset_words += 4 + clen_words

    def make_header(total_bytes):
        return (
            struct.pack(">iiiiiii", 9994, 0, 0, 0, 0, 0, total_bytes // 2)
            + struct.pack("<iidddddddd", 1000, 3, xmin, ymin, xmax, ymax, 0.0, 0.0, 0.0, 0.0)
        )

    with open(base_path + ".shp", "wb") as f:
        f.write(make_header(100 + len(shp_records)) + shp_records)
    with open(base_path + ".shx", "wb") as f:
        f.write(make_header(100 + len(shx_records)) + shx_records)
    write_dbf(base_path + ".dbf", fields, records)
    with open(base_path + ".prj", "w", encoding="utf-8") as f:
        f.write(WGS84_PRJ)
    with open(base_path + ".cpg", "w", encoding="utf-8") as f:
        f.write("UTF-8")


def write_shapefile_points(base_path, points_xy, fields, records):
    shp_records = bytearray()
    shx_records = bytearray()
    xmin = ymin = 1e18
    xmax = ymax = -1e18

    offset_words = 50
    for idx, (x, y) in enumerate(points_xy, start=1):
        xmin, xmax = min(xmin, x), max(xmax, x)
        ymin, ymax = min(ymin, y), max(ymax, y)
        content = struct.pack("<idd", 1, float(x), float(y))
        clen_words = len(content) // 2
        shp_records += struct.pack(">ii", idx, clen_words) + content
        shx_records += struct.pack(">ii", offset_words, clen_words)
        offset_words += 4 + clen_words

    def make_header(total_bytes):
        return (
            struct.pack(">iiiiiii", 9994, 0, 0, 0, 0, 0, total_bytes // 2)
            + struct.pack("<iidddddddd", 1000, 1, xmin, ymin, xmax, ymax, 0.0, 0.0, 0.0, 0.0)
        )

    with open(base_path + ".shp", "wb") as f:
        f.write(make_header(100 + len(shp_records)) + shp_records)
    with open(base_path + ".shx", "wb") as f:
        f.write(make_header(100 + len(shx_records)) + shx_records)
    write_dbf(base_path + ".dbf", fields, records)
    with open(base_path + ".prj", "w", encoding="utf-8") as f:
        f.write(WGS84_PRJ)
    with open(base_path + ".cpg", "w", encoding="utf-8") as f:
        f.write("UTF-8")


# ---------------------------------------------------------------------------
# 3. Raycast preciso na malha topográfica do GLB e construção de malhas 3D
# ---------------------------------------------------------------------------
class TerrainSampler:
    def __init__(self, pos_list, idx_list):
        self.pos = pos_list
        self.tris = []
        # Grade espacial 2D para lookup instantâneo de Z(lx, ly)
        self.min_x = min(p[0] for p in pos_list) - 1e-4
        self.max_x = max(p[0] for p in pos_list) + 1e-4
        self.min_y = min(p[1] for p in pos_list) - 1e-4
        self.max_y = max(p[1] for p in pos_list) + 1e-4
        self.cols = 120
        self.rows = 80
        self.cw = (self.max_x - self.min_x) / self.cols
        self.ch = (self.max_y - self.min_y) / self.rows
        self.cells = [[] for _ in range(self.cols * self.rows)]

        for t_i in range(0, len(idx_list), 3):
            a, b, c = idx_list[t_i], idx_list[t_i + 1], idx_list[t_i + 2]
            ax, ay, az = pos_list[a]
            bx, by, bz = pos_list[b]
            cx, cy, cz = pos_list[c]
            denom = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(denom) < 1e-12:
                continue
            tri_idx = len(self.tris)
            self.tris.append((ax, ay, az, bx, by, bz, cx, cy, cz, denom))
            c0 = max(0, min(self.cols - 1, int((min(ax, bx, cx) - self.min_x) / self.cw)))
            c1 = max(0, min(self.cols - 1, int((max(ax, bx, cx) - self.min_x) / self.cw)))
            r0 = max(0, min(self.rows - 1, int((min(ay, by, cy) - self.min_y) / self.ch)))
            r1 = max(0, min(self.rows - 1, int((max(ay, by, cy) - self.min_y) / self.ch)))
            for r in range(r0, r1 + 1):
                ro = r * self.cols
                for col in range(c0, c1 + 1):
                    self.cells[ro + col].append(tri_idx)

    def sample_z(self, lx, ly):
        col = max(0, min(self.cols - 1, int((lx - self.min_x) / self.cw)))
        row = max(0, min(self.rows - 1, int((ly - self.min_y) / self.ch)))
        best_z = None
        for tri_idx in self.cells[row * self.cols + col]:
            ax, ay, az, bx, by, bz, cx, cy, cz, denom = self.tris[tri_idx]
            w1 = ((by - cy) * (lx - cx) + (cx - bx) * (ly - cy)) / denom
            w2 = ((cy - ay) * (lx - cx) + (ax - cx) * (ly - cy)) / denom
            w3 = 1.0 - w1 - w2
            if w1 >= -1e-5 and w2 >= -1e-5 and w3 >= -1e-5:
                z = w1 * az + w2 * bz + w3 * cz
                if best_z is None or z > best_z:
                    best_z = z
        return best_z if best_z is not None else 0.12


def smooth_and_resample_xy(coords_lonlat, sampler, step=0.00085, chaikin_iters=3, lift=0.0014):
    raw_xy = [lonlat_to_local_xy(lon, lat) for lon, lat in coords_lonlat]

    # 1. Remove micro-vertices muito próximos para evitar dobras no traçado
    pts = [raw_xy[0]]
    for p in raw_xy[1:-1]:
        if math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) >= 0.00028:
            pts.append(p)
    pts.append(raw_xy[-1])

    # 2. Suavização de Chaikin (mantendo início e fim fixos) para curvas delicadas na serra
    for _ in range(chaikin_iters):
        if len(pts) < 3:
            break
        nxt = [pts[0]]
        for i in range(len(pts) - 1):
            p0, p1 = pts[i], pts[i + 1]
            nxt.append((0.75 * p0[0] + 0.25 * p1[0], 0.75 * p0[1] + 0.25 * p1[1]))
            nxt.append((0.25 * p0[0] + 0.75 * p1[0], 0.25 * p0[1] + 0.75 * p1[1]))
        nxt.append(pts[-1])
        pts = nxt

    # 3. Reamostragem uniforme por comprimento de arco
    cum = [0.0]
    for i in range(len(pts) - 1):
        cum.append(cum[-1] + math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]))
    total_len = cum[-1]
    n_samples = max(2, int(math.ceil(total_len / step)) + 1)
    uniform_xy = []
    seg = 0
    for k in range(n_samples):
        target = total_len * k / (n_samples - 1)
        while seg < len(cum) - 2 and cum[seg + 1] < target:
            seg += 1
        d = cum[seg + 1] - cum[seg]
        t = (target - cum[seg]) / d if d > 1e-12 else 0.0
        lx = pts[seg][0] + (pts[seg + 1][0] - pts[seg][0]) * t
        ly = pts[seg][1] + (pts[seg + 1][1] - pts[seg][1]) * t
        uniform_xy.append((lx, ly))

    # 4. Amostragem de elevação suave (envelope superior + média gaussiana)
    z_raw = [sampler.sample_z(x, y) for x, y in uniform_xy]
    n = len(z_raw)
    z_env = []
    for i in range(n):
        lo = max(0, i - 2)
        hi = min(n, i + 3)
        z_env.append(max(z_raw[lo:hi]))

    z_smooth = []
    win = 6
    for i in range(n):
        acc = 0.0
        wsum = 0.0
        for j in range(max(0, i - win), min(n, i + win + 1)):
            w = math.exp(-0.5 * ((j - i) / 2.6) ** 2)
            acc += z_env[j] * w
            wsum += w
        z_smooth.append(max(z_raw[i], acc / wsum) + lift)

    return [(uniform_xy[i][0], uniform_xy[i][1], z_smooth[i]) for i in range(n)]


def build_tube_geometry(dense_pts, radius=0.00068, sides=8):
    positions = []
    normals = []
    indices = []
    n = len(dense_pts)

    def norm3(vx, vy, vz):
        l = math.sqrt(vx * vx + vy * vy + vz * vz) or 1.0
        return vx / l, vy / l, vz / l

    for i in range(n):
        x, y, z = dense_pts[i]
        if i == 0:
            tx, ty, tz = norm3(dense_pts[1][0] - x, dense_pts[1][1] - y, dense_pts[1][2] - z)
        elif i == n - 1:
            tx, ty, tz = norm3(x - dense_pts[n - 2][0], y - dense_pts[n - 2][1], z - dense_pts[n - 2][2])
        else:
            tx, ty, tz = norm3(
                dense_pts[i + 1][0] - dense_pts[i - 1][0],
                dense_pts[i + 1][1] - dense_pts[i - 1][1],
                dense_pts[i + 1][2] - dense_pts[i - 1][2],
            )
        # Vetor lateral horizontal (perpendicular à tangente e ao eixo Z)
        nx, ny, nz = norm3(-ty, tx, 0.0)
        # Binormal (para cima no plano da seção)
        bx = ty * nz - tz * ny
        by = tz * nx - tx * nz
        bz = tx * ny - ty * nx
        bx, by, bz = norm3(bx, by, bz)

        for s in range(sides):
            ang = 2.0 * math.pi * s / sides
            ca, sa = math.cos(ang), math.sin(ang)
            rx = nx * ca + bx * sa
            ry = ny * ca + by * sa
            rz = nz * ca + bz * sa
            positions.append((x + rx * radius, y + ry * radius, z + rz * radius))
            normals.append((rx, ry, rz))

    for i in range(n - 1):
        b0 = i * sides
        b1 = (i + 1) * sides
        for s in range(sides):
            ns = (s + 1) % sides
            indices.extend([b0 + s, b1 + s, b0 + ns, b1 + s, b1 + ns, b0 + ns])
    return positions, normals, indices


def build_pin_geometry(base_radius=0.0022, stem_radius=0.00065, stem_height=0.0095, head_radius=0.0032, segs=16):
    # Parte A (branca): anel base + haste vertical
    w_pos, w_nrm, w_idx = [], [], []

    # Disco base na superfície (+0.0022 acima do ponto âncora para não cortar encostas íngremes)
    z0 = 0.0018
    z1 = 0.0030
    # Topo do disco
    c_top = len(w_pos)
    w_pos.append((0.0, 0.0, z1))
    w_nrm.append((0.0, 0.0, 1.0))
    for i in range(segs):
        ang = 2.0 * math.pi * i / segs
        cx, cy = math.cos(ang), math.sin(ang)
        w_pos.append((cx * base_radius, cy * base_radius, z1))
        w_nrm.append((0.0, 0.0, 1.0))
    for i in range(segs):
        w_idx.extend([c_top, c_top + 1 + i, c_top + 1 + ((i + 1) % segs)])

    # Lateral do disco
    b_start = len(w_pos)
    for i in range(segs):
        ang = 2.0 * math.pi * i / segs
        cx, cy = math.cos(ang), math.sin(ang)
        w_pos.append((cx * base_radius, cy * base_radius, z0))
        w_nrm.append((cx, cy, 0.0))
        w_pos.append((cx * base_radius, cy * base_radius, z1))
        w_nrm.append((cx, cy, 0.0))
    for i in range(segs):
        ni = (i + 1) % segs
        i0, i1 = b_start + i * 2, b_start + i * 2 + 1
        j0, j1 = b_start + ni * 2, b_start + ni * 2 + 1
        w_idx.extend([i0, j0, i1, j0, j1, i1])

    # Haste cilíndrica
    s_start = len(w_pos)
    for i in range(segs):
        ang = 2.0 * math.pi * i / segs
        cx, cy = math.cos(ang), math.sin(ang)
        w_pos.append((cx * stem_radius, cy * stem_radius, z1))
        w_nrm.append((cx, cy, 0.0))
        w_pos.append((cx * stem_radius, cy * stem_radius, z1 + stem_height))
        w_nrm.append((cx, cy, 0.0))
    for i in range(segs):
        ni = (i + 1) % segs
        i0, i1 = s_start + i * 2, s_start + i * 2 + 1
        j0, j1 = s_start + ni * 2, s_start + ni * 2 + 1
        w_idx.extend([i0, j0, i1, j0, j1, i1])

    # Parte B (colorida): esfera no topo da haste
    c_pos, c_nrm, c_idx = [], [], []
    hz = z1 + stem_height + head_radius * 0.72
    rings = 10
    slices = 16
    for r in range(rings + 1):
        phi = math.pi * r / rings
        sp, cp = math.sin(phi), math.cos(phi)
        for s in range(slices + 1):
            th = 2.0 * math.pi * s / slices
            nx, ny, nz = sp * math.cos(th), sp * math.sin(th), cp
            c_pos.append((nx * head_radius, ny * head_radius, hz + nz * head_radius))
            c_nrm.append((nx, ny, nz))
    stride = slices + 1
    for r in range(rings):
        for s in range(slices):
            a = r * stride + s
            b = a + stride
            c_idx.extend([a, b, a + 1, b, b + 1, a + 1])

    return (w_pos, w_nrm, w_idx), (c_pos, c_nrm, c_idx)


def hex_to_rgb_f(hex_str):
    h = hex_str.lstrip("#")
    return [int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0]


def augment_glb(waypoints, leg_defs):
    with open(BASE_GLB, "rb") as f:
        raw = f.read()

    magic, version, length = struct.unpack("<III", raw[:12])
    assert magic == 0x46546C67 and version == 2
    c0_len, c0_type = struct.unpack("<II", raw[12:20])
    assert c0_type == 0x4E4F534A
    gltf = json.loads(raw[20 : 20 + c0_len].decode("utf-8"))
    c1_off = 20 + c0_len
    c1_len, c1_type = struct.unpack("<II", raw[c1_off : c1_off + 8])
    assert c1_type == 0x004E4942
    orig_bin = raw[c1_off + 8 : c1_off + 8 + c1_len]

    # Ler top surface (primitive 1) de SC_Terreno
    def read_acc(idx):
        acc = gltf["accessors"][idx]
        bv = gltf["bufferViews"][acc["bufferView"]]
        off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        cnt = acc["count"]
        if acc["type"] == "VEC3":
            return [struct.unpack_from("<fff", orig_bin, off + i * 12) for i in range(cnt)]
        elif acc["type"] == "SCALAR":
            fmt = "<I" if acc["componentType"] == 5125 else "<H"
            sz = 4 if acc["componentType"] == 5125 else 2
            return [struct.unpack_from(fmt, orig_bin, off + i * sz)[0] for i in range(cnt)]

    pos1 = read_acc(1)
    idx1 = read_acc(5)
    sampler = TerrainSampler(pos1, idx1)

    # Atualiza localPos e elevação dos 4 pontos a partir do terreno real do GLB
    for wp in waypoints:
        u, v = lonlat_to_uv(wp["lon"], wp["lat"])
        lx, ly = uv_to_local_xy(u, v)
        lz = sampler.sample_z(lx, ly)
        wp["uv"] = [round(u, 6), round(v, 6)]
        wp["localPos"] = [round(lx, 6), round(ly, 6), round(lz, 6)]

    # Combina todas as coordenadas da rota em sequência contínua
    full_coords = []
    for i, leg in enumerate(leg_defs):
        c = leg["coords"]
        full_coords.extend(c if i == 0 else c[1:])

    dense_pts = smooth_and_resample_xy(full_coords, sampler, step=0.00085, chaikin_iters=3, lift=0.0014)
    road_geom = build_tube_geometry(dense_pts, radius=0.00068, sides=8)

    # Buffer binário estendido (mantém orig_bin intacto no início)
    bin_buf = bytearray(orig_bin)
    while len(bin_buf) % 4 != 0:
        bin_buf.append(0)

    def append_geometry(pos_list, nrm_list, idx_list):
        while len(bin_buf) % 4 != 0:
            bin_buf.append(0)
        p_off = len(bin_buf)
        for x, y, z in pos_list:
            bin_buf.extend(struct.pack("<fff", float(x), float(y), float(z)))
        p_len = len(bin_buf) - p_off

        n_off = len(bin_buf)
        for nx, ny, nz in nrm_list:
            bin_buf.extend(struct.pack("<fff", float(nx), float(ny), float(nz)))
        n_len = len(bin_buf) - n_off

        i_off = len(bin_buf)
        for idx in idx_list:
            bin_buf.extend(struct.pack("<I", int(idx)))
        i_len = len(bin_buf) - i_off

        bv_p = len(gltf["bufferViews"])
        gltf["bufferViews"].append({"buffer": 0, "byteOffset": p_off, "byteLength": p_len, "byteStride": 12, "target": 34962})
        bv_n = len(gltf["bufferViews"])
        gltf["bufferViews"].append({"buffer": 0, "byteOffset": n_off, "byteLength": n_len, "byteStride": 12, "target": 34962})
        bv_i = len(gltf["bufferViews"])
        gltf["bufferViews"].append({"buffer": 0, "byteOffset": i_off, "byteLength": i_len, "target": 34963})

        p_min = [float(min(p[k] for p in pos_list)) for k in range(3)]
        p_max = [float(max(p[k] for p in pos_list)) for k in range(3)]

        acc_p = len(gltf["accessors"])
        gltf["accessors"].append({
            "bufferView": bv_p, "byteOffset": 0, "count": len(pos_list),
            "componentType": 5126, "type": "VEC3", "min": p_min, "max": p_max,
        })
        acc_n = len(gltf["accessors"])
        gltf["accessors"].append({
            "bufferView": bv_n, "byteOffset": 0, "count": len(nrm_list),
            "componentType": 5126, "type": "VEC3",
        })
        acc_i = len(gltf["accessors"])
        gltf["accessors"].append({
            "bufferView": bv_i, "byteOffset": 0, "count": len(idx_list),
            "componentType": 5125, "type": "SCALAR",
        })
        return acc_p, acc_n, acc_i

    # Materiais adicionados:
    # 1: Estrada laranja (#f97316)
    # 2: Borda escura da estrada (#0f172a)
    # 3: Base/Haste branca (#f8fafc)
    # 4..7: Cabeça de cada um dos 4 pontos
    mat_orange = len(gltf["materials"])
    gltf["materials"].append({
        "name": "Rota_Estrada_Laranja",
        "pbrMetallicRoughness": {"baseColorFactor": [0.976, 0.451, 0.086, 1.0], "metallicFactor": 0.05, "roughnessFactor": 0.45},
        "emissiveFactor": [0.22, 0.07, 0.01],
        "doubleSided": True,
    })
    mat_casing = len(gltf["materials"])
    gltf["materials"].append({
        "name": "Rota_Estrada_Borda",
        "pbrMetallicRoughness": {"baseColorFactor": [0.059, 0.090, 0.165, 1.0], "metallicFactor": 0.0, "roughnessFactor": 0.75},
        "doubleSided": True,
    })
    mat_white = len(gltf["materials"])
    gltf["materials"].append({
        "name": "Ponto_Haste_Branca",
        "pbrMetallicRoughness": {"baseColorFactor": [0.97, 0.98, 0.99, 1.0], "metallicFactor": 0.1, "roughnessFactor": 0.35},
    })

    # Mesh 1: Rota_Serra_Corvo_Branco (tubo contínuo e delicado sobre o traçado SHP)
    r_p, r_n, r_i = append_geometry(*road_geom)
    road_mesh_idx = len(gltf["meshes"])
    gltf["meshes"].append({
        "name": "Rota_Serra_Corvo_Branco",
        "primitives": [
            {"attributes": {"POSITION": r_p, "NORMAL": r_n}, "indices": r_i, "mode": 4, "material": mat_orange},
        ],
    })
    road_node_idx = len(gltf["nodes"])
    gltf["nodes"].append({
        "name": "Rota_Serra_Corvo_Branco",
        "mesh": road_mesh_idx,
    })

    child_nodes = [road_node_idx]

    # Meshes 2..5: Os 4 pontos da rota embutidos no GLB
    white_geom, head_geom = build_pin_geometry()
    w_p, w_n, w_i = append_geometry(*white_geom)
    h_p, h_n, h_i = append_geometry(*head_geom)

    for wp in waypoints:
        rgb = hex_to_rgb_f(wp["color"])
        mat_pt = len(gltf["materials"])
        gltf["materials"].append({
            "name": f"Mat_{wp['glbNode']}",
            "pbrMetallicRoughness": {"baseColorFactor": [rgb[0], rgb[1], rgb[2], 1.0], "metallicFactor": 0.1, "roughnessFactor": 0.32},
            "emissiveFactor": [rgb[0] * 0.18, rgb[1] * 0.18, rgb[2] * 0.18],
        })
        pt_mesh_idx = len(gltf["meshes"])
        gltf["meshes"].append({
            "name": wp["glbNode"],
            "primitives": [
                {"attributes": {"POSITION": w_p, "NORMAL": w_n}, "indices": w_i, "mode": 4, "material": mat_white},
                {"attributes": {"POSITION": h_p, "NORMAL": h_n}, "indices": h_i, "mode": 4, "material": mat_pt},
            ],
        })
        pt_node_idx = len(gltf["nodes"])
        gltf["nodes"].append({
            "name": wp["glbNode"],
            "mesh": pt_mesh_idx,
            "translation": wp["localPos"],
        })
        child_nodes.append(pt_node_idx)

    gltf["nodes"][0]["children"] = child_nodes
    gltf["asset"]["generator"] = "RotaDeMoto (base: 3dmap.app/geoheritage id=sc + Rota Serra do Corvo Branco)"

    while len(bin_buf) % 4 != 0:
        bin_buf.append(0)
    gltf["buffers"][0]["byteLength"] = len(bin_buf)

    json_bytes = bytearray(json.dumps(gltf, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    while len(json_bytes) % 4 != 0:
        json_bytes.append(0x20)

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_buf)
    glb_out = (
        struct.pack("<III", 0x46546C67, 2, total_len)
        + struct.pack("<II", len(json_bytes), 0x4E4F534A)
        + json_bytes
        + struct.pack("<II", len(bin_buf), 0x004E4942)
        + bin_buf
    )

    out_glb_path = os.path.join(ROOT, "assets", "modelos", "sc_terreno.glb")
    with open(out_glb_path, "wb") as f:
        f.write(glb_out)
    print(f"GLB salvo: {out_glb_path} ({len(glb_out):,} bytes, {len(dense_pts)} pts adensados na rota)")
    return glb_out


def extract_shadow_b64():
    with open(SDF_JS, "r", encoding="utf-8") as f:
        txt = f.read()
    key = 'shadowPngB64: "'
    i = txt.find(key)
    assert i >= 0, "shadowPngB64 não encontrado"
    start = i + len(key)
    end = txt.find('"', start)
    return txt[start:end]


def main():
    waypoints, leg_defs = build_route_from_osm()

    # 1) Shapefiles
    shp_dir = os.path.join(ROOT, "assets", "shp")
    os.makedirs(shp_dir, exist_ok=True)

    # Polyline shapefile (estrada)
    road_fields = [
        ("ORDEM", "N", 4, 0),
        ("ID_TRECHO", "C", 24, 0),
        ("NOME", "C", 48, 0),
        ("ORIGEM", "C", 36, 0),
        ("DESTINO", "C", 36, 0),
        ("RODOVIA", "C", 20, 0),
        ("SENTIDO", "C", 28, 0),
        ("DIST_KM", "F", 10, 2),
    ]
    road_records = [
        [
            leg["order"],
            leg["id"],
            leg["name"],
            leg["from"],
            leg["to"],
            leg["roadRef"],
            "Subida (Inverso)",
            leg["distanceKm"],
        ]
        for leg in leg_defs
    ]
    write_shapefile_polylines(
        os.path.join(shp_dir, "estrada_serra_corvo_branco"),
        [leg["coords"] for leg in leg_defs],
        road_fields,
        road_records,
    )

    # Point shapefile (4 pontos)
    pt_fields = [
        ("ORDEM", "N", 4, 0),
        ("ID_PONTO", "C", 24, 0),
        ("NOME", "C", 48, 0),
        ("MUNICIPIO", "C", 30, 0),
        ("RODOVIA", "C", 32, 0),
        ("KM_ACUM", "F", 10, 2),
        ("ALT_M", "N", 6, 0),
        ("LAT", "F", 12, 6),
        ("LON", "F", 12, 6),
    ]
    pt_records = [
        [
            wp["order"],
            wp["id"],
            wp["name"],
            wp["municipio"],
            wp["roadRef"],
            wp["km"],
            wp["altM"],
            wp["lat"],
            wp["lon"],
        ]
        for wp in waypoints
    ]
    write_shapefile_points(
        os.path.join(shp_dir, "pontos_serra_corvo_branco"),
        [(wp["lon"], wp["lat"]) for wp in waypoints],
        pt_fields,
        pt_records,
    )

    # 2) GLB aumentado (com estrada + 4 pontos dentro do GLB)
    glb_bytes = augment_glb(waypoints, leg_defs)

    # 3) GeoJSON
    geojson = {
        "type": "FeatureCollection",
        "name": "Rota_Serra_do_Corvo_Branco_Subida",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": [],
    }
    for leg in leg_defs:
        geojson["features"].append({
            "type": "Feature",
            "properties": {
                "tipo": "estrada",
                "ordem": leg["order"],
                "id": leg["id"],
                "nome": leg["name"],
                "origem": leg["from"],
                "destino": leg["to"],
                "rodovia": leg["roadRef"],
                "sentido": "Grão-Pará → Mirante de Urubici (Subida)",
                "distanceKm": leg["distanceKm"],
            },
            "geometry": {"type": "LineString", "coordinates": leg["coords"]},
        })
    for wp in waypoints:
        geojson["features"].append({
            "type": "Feature",
            "properties": {
                "tipo": "ponto",
                "ordem": wp["order"],
                "id": wp["id"],
                "nome": wp["name"],
                "municipio": wp["municipio"],
                "rodovia": wp["roadRef"],
                "km": wp["km"],
                "altM": wp["altM"],
                "color": wp["color"],
                "glbNode": wp["glbNode"],
            },
            "geometry": {"type": "Point", "coordinates": [round(wp["lon"], 6), round(wp["lat"], 6)]},
        })
    gj_path = os.path.join(shp_dir, "rota_serra_corvo_branco.geojson")
    with open(gj_path, "w", encoding="utf-8") as f:
        json.dump(geojson, f, ensure_ascii=False, indent=2)

    # 4) js/sc-mapa3d-glb.js (Base64 fallback para file://)
    b64_glb = base64.b64encode(glb_bytes).decode("ascii")
    glb_js_path = os.path.join(ROOT, "js", "sc-mapa3d-glb.js")
    with open(glb_js_path, "w", encoding="utf-8") as f:
        f.write("// Mapa 3D de Santa Catarina (.glb) com a Rota Serra do Corvo Branco e 4 pontos embutidos.\n")
        f.write("// Base do terreno: https://3dmap.app/geoheritage/ra/index.php?id=sc\n")
        f.write(f'window.SC_MAP_GLB_B64 = "{b64_glb}";\n')
    print(f"GLB JS Base64 salvo: {glb_js_path} ({len(b64_glb):,} chars)")

    # 5) js/rota-corvo-branco.js
    shadow_b64 = extract_shadow_b64()
    total_km = round(sum(leg["distanceKm"] for leg in leg_defs), 2)
    route_payload = {
        "georef": GEOREF,
        "uvFit": UV_FIT,
        "shadowPngB64": shadow_b64,
        "route": {
            "id": "serra_corvo_branco_subida",
            "title": "Serra do Corvo Branco — Subida de Moto",
            "subtitle": "Grão-Pará → Fenda da Rocha → Café Rota Bikers → Mirante de Urubici",
            "roadRef": "SC-370 / SC-110",
            "direction": "Sentido inverso (Subida a partir de Grão-Pará)",
            "totalKm": total_km,
            "color": "#f97316",
            "sourceRouteUrl": "https://estradeiros.com/rotas/serra-do-corvo-branco",
        },
        "legs": leg_defs,
        "points": waypoints,
    }
    data_js_path = os.path.join(ROOT, "js", "rota-corvo-branco.js")
    with open(data_js_path, "w", encoding="utf-8") as f:
        f.write("// Dados georreferenciados da Rota Serra do Corvo Branco (SHP -> GLB 3D)\n")
        f.write("window.ROTA_CORVO_BRANCO = ")
        json.dump(route_payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")
    print(f"Dados JS salvos: {data_js_path} ({total_km} km, {len(waypoints)} pontos)")


if __name__ == "__main__":
    main()
