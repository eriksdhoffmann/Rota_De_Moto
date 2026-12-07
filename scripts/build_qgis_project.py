#!/usr/bin/env python3
"""
Gera o projeto QGIS (SC_Rotas_de_Moto.qgs e SC_Rotas_de_Moto.qgz) dentro de Rotas_de_Moto_gpkg/
com todas as camadas dos 4 GeoPackages organizadas em grupos, simbologia extraída do layer_styles
e mapa base OpenStreetMap em caminhos relativos. Atualiza também SC_Rotas_de_Moto_GPKG.zip.
"""

import copy
import os
import sqlite3
import uuid
import xml.etree.ElementTree as ET
import zipfile

import geopandas as gpd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "Rotas_de_Moto_gpkg")


def read_gpkg_layers(gpkg_filename):
    path = os.path.join(OUT_DIR, gpkg_filename)
    con = sqlite3.connect(path)
    rows = con.execute(
        """
        SELECT c.table_name, g.geometry_type_name, c.min_x, c.min_y, c.max_x, c.max_y, s.styleQML
        FROM gpkg_contents c
        JOIN gpkg_geometry_columns g ON c.table_name = g.table_name
        LEFT JOIN layer_styles s ON c.table_name = s.f_table_name AND s.useAsDefault = 1
        WHERE c.data_type = 'features'
        """
    ).fetchall()
    con.close()
    out = {}
    for tname, gtype, xmin, ymin, xmax, ymax, qml in rows:
        gdf = gpd.read_file(path, layer=tname)
        out[tname] = {
            "gpkg": gpkg_filename,
            "layer": tname,
            "geom_type": gtype,
            "bounds": (xmin, ymin, xmax, ymax),
            "qml": qml,
            "fields": [(col, str(gdf[col].dtype)) for col in gdf.columns if col != "geometry"],
        }
    return out


def qgis_geom_str(gtype):
    u = (gtype or "").upper()
    if "POINT" in u:
        return "Point", "0"
    if "POLYGON" in u:
        return "Polygon", "2"
    return "LineString", "1"


def add_srs_wgs84(parent):
    srs = ET.SubElement(parent, "srs")
    sref = ET.SubElement(srs, "spatialrefsys", {"nativeFormat": "Wkt"})
    ET.SubElement(sref, "proj4").text = "+proj=longlat +datum=WGS84 +no_defs"
    ET.SubElement(sref, "srsid").text = "3452"
    ET.SubElement(sref, "srid").text = "4326"
    ET.SubElement(sref, "authid").text = "EPSG:4326"
    ET.SubElement(sref, "description").text = "WGS 84"
    ET.SubElement(sref, "projectionacronym").text = "longlat"
    ET.SubElement(sref, "ellipsoidacronym").text = "EPSG:7030"
    ET.SubElement(sref, "geographicflag").text = "true"


def add_srs_3857(parent):
    srs = ET.SubElement(parent, "srs")
    sref = ET.SubElement(srs, "spatialrefsys", {"nativeFormat": "Wkt"})
    ET.SubElement(sref, "proj4").text = (
        "+proj=merc +a=6378137 +b=6378137 +lat_ts=0 +lon_0=0 +x_0=0 +y_0=0 +k=1 "
        "+units=m +nadgrids=@null +wktext +no_defs"
    )
    ET.SubElement(sref, "srsid").text = "3857"
    ET.SubElement(sref, "srid").text = "3857"
    ET.SubElement(sref, "authid").text = "EPSG:3857"
    ET.SubElement(sref, "description").text = "WGS 84 / Pseudo-Mercator"
    ET.SubElement(sref, "projectionacronym").text = "merc"
    ET.SubElement(sref, "ellipsoidacronym").text = "EPSG:7030"
    ET.SubElement(sref, "geographicflag").text = "false"


def make_vector_maplayer(layer_id, display_name, meta):
    gstr, gcode = qgis_geom_str(meta["geom_type"])
    ml = ET.Element(
        "maplayer",
        {
            "type": "vector",
            "geometry": gstr,
            "simplifyDrawingHints": "1",
            "autoRefreshEnabled": "0",
            "hasScaleBasedVisibilityFlag": "0",
            "labelsEnabled": "0",
            "readOnly": "0",
        },
    )
    ET.SubElement(ml, "id").text = layer_id
    ET.SubElement(ml, "datasource").text = f"./{meta['gpkg']}|layername={meta['layer']}"
    ET.SubElement(ml, "layername").text = display_name
    add_srs_wgs84(ml)
    ET.SubElement(ml, "provider", {"encoding": "UTF-8"}).text = "ogr"

    xmin, ymin, xmax, ymax = meta["bounds"]
    ext = ET.SubElement(ml, "extent")
    ET.SubElement(ext, "xmin").text = str(xmin)
    ET.SubElement(ext, "ymin").text = str(ymin)
    ET.SubElement(ext, "xmax").text = str(xmax)
    ET.SubElement(ext, "ymax").text = str(ymax)

    # Injeta renderer-v2 do QML salvo no GeoPackage
    if meta["qml"]:
        try:
            qroot = ET.fromstring(meta["qml"])
            rend = qroot.find("renderer-v2")
            if rend is not None:
                ml.append(rend)
        except ET.ParseError:
            pass

    ET.SubElement(ml, "layerGeometryType").text = gcode
    return ml


def make_osm_maplayer(layer_id):
    ml = ET.Element(
        "maplayer",
        {
            "type": "raster",
            "autoRefreshEnabled": "0",
            "hasScaleBasedVisibilityFlag": "0",
        },
    )
    ET.SubElement(ml, "id").text = layer_id
    ET.SubElement(ml, "datasource").text = (
        "type=xyz&url=https://tile.openstreetmap.org/%7Bz%7D/%7Bx%7D/%7By%7D.png&zmax=19&zmin=0"
    )
    ET.SubElement(ml, "layername").text = "OpenStreetMap (Mapa Base)"
    add_srs_3857(ml)
    ET.SubElement(ml, "provider").text = "wms"
    return ml


def add_tree_layer(parent_group, layer_id, display_name, datasource, provider, checked=True):
    el = ET.SubElement(
        parent_group,
        "layer-tree-layer",
        {
            "id": layer_id,
            "name": display_name,
            "source": datasource,
            "providerKey": provider,
            "checked": "Qt::Checked" if checked else "Qt::Unchecked",
            "expanded": "1",
        },
    )
    return el


def build_qgis_project():
    m_comp = read_gpkg_layers("SC_Rotas_Moto_Completo.gpkg")
    m_rod = read_gpkg_layers("SC_Motociclismo_Rodovias.gpkg")
    m_trl = read_gpkg_layers("SC_MotoTrail_Trilhas.gpkg")
    m_dif = read_gpkg_layers("SC_Rotas_Por_Dificuldade.gpkg")
    m_emb = read_gpkg_layers("SC_Analise_Declividade_EMBRAPA.gpkg")

    groups_spec = [
        (
            "0. Análise de Declividade EMBRAPA (%)",
            True,
            [
                ("Pontos de Interesse (Declividade EMBRAPA %)", m_emb["pontos_interesse_embrapa"], True),
                ("Trilhas & Motocross por Declividade EMBRAPA (%)", m_emb["trechos_embrapa_trilhas"], True),
                ("Serras & Rodovias por Declividade EMBRAPA (%)", m_emb["trechos_embrapa_serras_rodovias"], True),
                ("Resumo Rotas com Métricas EMBRAPA", m_emb["resumo_rotas_embrapa"], False),
            ],
        ),
        (
            "1. Rodovias / Motociclismo (SC)",
            False,
            [
                ("Pontos de Parada (Rodovias)", m_rod["pontos_parada_rodovia"], False),
                ("Serras Cênicas Pavimentadas", m_rod["rodovia_cenica_serra"], False),
                ("Rodovia Litorânea", m_rod["rodovia_litoranea"], False),
                ("Rodovia Touring Regional", m_rod["rodovia_touring_regional"], False),
                ("Viagens Velok (Trecho SC)", m_rod["rodovia_viagem_velok_sc"], False),
            ],
        ),
        (
            "2. Trilhas / Moto-Trail (SC)",
            False,
            [
                ("Pontos & Cachoeiras (Trilhas)", m_trl["pontos_trilha_e_cachoeiras"], False),
                ("Big Trail / Adventure (Moderada)", m_trl["bigtrail_adventure_moderada"], False),
                ("Trail / Terra & Rural (Fácil/Difícil)", m_trl["trail_terra_e_rural"], False),
                ("Off-Road Técnico / Enduro (Muito Difícil)", m_trl["offroad_tecnico_enduro"], False),
            ],
        ),
        (
            "3. Classificação por Dificuldade (EMBRAPA)",
            False,
            [
                ("Nível 1 - Fácil", m_dif["dificuldade_1_facil"], False),
                ("Nível 2 - Moderada", m_dif["dificuldade_2_moderada"], False),
                ("Nível 3 - Difícil", m_dif["dificuldade_3_dificil"], False),
                ("Nível 4 - Muito Difícil", m_dif["dificuldade_4_muito_dificil"], False),
            ],
        ),
        (
            "4. Consolidado & Viagens Completas Velok",
            False,
            [
                ("Todos os Pontos (SC)", m_comp["pontos_parada_e_apoio"], False),
                ("Todas as Rodovias SC", m_comp["rotas_rodovia_motociclismo"], False),
                ("Todas as Trilhas SC", m_comp["rotas_trilha_moto_trail"], False),
                ("Viagens Velok Completas (Fora de SC)", m_comp["rotas_velok_viagens_completas"], False),
            ],
        ),
        (
            "5. Base Santa Catarina & Mapa",
            True,
            [
                ("Limite Estadual (SC)", m_comp["limite_santa_catarina"], True),
            ],
        ),
    ]

    qgis_root = ET.Element("qgis", {"projectname": "Rotas de Moto - Santa Catarina (SC)", "version": "3.34.0-Prizren"})
    ET.SubElement(qgis_root, "title").text = "Rotas de Moto - Santa Catarina (SC)"

    pcrs = ET.SubElement(qgis_root, "projectCrs")
    add_srs_wgs84(pcrs)

    # Canvas inicial focado em Santa Catarina
    sc_xmin, sc_ymin, sc_xmax, sc_ymax = m_comp["limite_santa_catarina"]["bounds"]
    mc = ET.SubElement(qgis_root, "mapcanvas", {"name": "theMapCanvas", "annotationsVisible": "1"})
    ET.SubElement(mc, "units").text = "degrees"
    ext = ET.SubElement(mc, "extent")
    ET.SubElement(ext, "xmin").text = str(round(sc_xmin - 0.25, 4))
    ET.SubElement(ext, "ymin").text = str(round(sc_ymin - 0.25, 4))
    ET.SubElement(ext, "xmax").text = str(round(sc_xmax + 0.25, 4))
    ET.SubElement(ext, "ymax").text = str(round(sc_ymax + 0.25, 4))
    ET.SubElement(mc, "destinationsrs").append(copy.deepcopy(pcrs.find("srs/spatialrefsys")))

    tree_root = ET.SubElement(qgis_root, "layer-tree-group")
    project_layers = ET.SubElement(qgis_root, "projectlayers")
    layer_order = ET.SubElement(qgis_root, "layer-tree-custom-order", {"enabled": "0"})

    for gname, gchecked, items in groups_spec:
        grp = ET.SubElement(
            tree_root,
            "layer-tree-group",
            {
                "name": gname,
                "checked": "Qt::Checked" if gchecked else "Qt::Unchecked",
                "expanded": "1" if gchecked else "0",
            },
        )
        for dname, meta, lchecked in items:
            lid = f"{meta['layer']}_{uuid.uuid4().hex[:12]}"
            ds = f"./{meta['gpkg']}|layername={meta['layer']}"
            add_tree_layer(grp, lid, dname, ds, "ogr", checked=lchecked)
            project_layers.append(make_vector_maplayer(lid, dname, meta))
            ET.SubElement(layer_order, "item").text = lid

        if gname.startswith("5."):
            osm_id = f"OpenStreetMap_{uuid.uuid4().hex[:10]}"
            osm_ds = "type=xyz&url=https://tile.openstreetmap.org/%7Bz%7D/%7Bx%7D/%7By%7D.png&zmax=19&zmin=0"
            add_tree_layer(grp, osm_id, "OpenStreetMap (Mapa Base)", osm_ds, "wms", checked=True)
            project_layers.append(make_osm_maplayer(osm_id))
            ET.SubElement(layer_order, "item").text = osm_id

    props = ET.SubElement(qgis_root, "properties")
    paths = ET.SubElement(props, "Paths")
    ET.SubElement(paths, "Absolute", {"type": "bool"}).text = "false"

    xml_bytes = ET.tostring(qgis_root, encoding="utf-8", xml_declaration=True)

    qgs_path = os.path.join(OUT_DIR, "SC_Rotas_de_Moto.qgs")
    with open(qgs_path, "wb") as f:
        f.write(xml_bytes)

    qgz_path = os.path.join(OUT_DIR, "SC_Rotas_de_Moto.qgz")
    with zipfile.ZipFile(qgz_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("SC_Rotas_de_Moto.qgs", xml_bytes)

    # Atualiza ZIP completo com .qgz e .qgs
    zip_path = os.path.join(OUT_DIR, "SC_Rotas_de_Moto_GPKG.zip")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fn in [
            "SC_Rotas_de_Moto.qgz",
            "SC_Rotas_de_Moto.qgs",
            "SC_Analise_Declividade_EMBRAPA.gpkg",
            "SC_Rotas_Moto_Completo.gpkg",
            "SC_Motociclismo_Rodovias.gpkg",
            "SC_MotoTrail_Trilhas.gpkg",
            "SC_Rotas_Por_Dificuldade.gpkg",
            "README.md",
        ]:
            zf.write(os.path.join(OUT_DIR, fn), arcname=fn)

    print("Projeto QGIS salvo:", qgz_path, f"({os.path.getsize(qgz_path):,} bytes)")
    print("Projeto QGS salvo:", qgs_path, f"({os.path.getsize(qgs_path):,} bytes)")
    print("ZIP atualizado:", zip_path, f"({os.path.getsize(zip_path):,} bytes)")


if __name__ == "__main__":
    build_qgis_project()
