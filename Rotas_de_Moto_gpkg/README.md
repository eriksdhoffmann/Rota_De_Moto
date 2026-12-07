# Rotas de Moto em Santa Catarina — GeoPackages (.gpkg)

Pacote geoespacial para QGIS/GIS com rotas de motocicleta em **Santa Catarina (`EPSG:4326`)**, separando **Rodovias (Motociclismo)** e **Trilhas (Moto-Trail / Off-Road)**, classificadas por **estilo de moto**, **dificuldade** (`Fácil`, `Moderada`, `Difícil`, `Muito Difícil`) e **tipo de rota**, com **estilos QGIS (`layer_styles`) embutidos**.

## Arquivos Gerados

0. **`SC_Rotas_de_Moto.qgz`** (e **`SC_Rotas_de_Moto.qgs`**) — **Projeto QGIS pronto**:
   - Basta abrir `SC_Rotas_de_Moto.qgz` no QGIS (mantenha na mesma pasta dos `.gpkg`).
   - Todas as camadas já vêm carregadas, agrupadas por categoria (**Análise EMBRAPA %**, Rodovias, Trilhas, Dificuldade, Consolidado e Limite SC + OpenStreetMap) e coloridas automaticamente.
1. **`SC_Analise_Declividade_EMBRAPA.gpkg`** *(Análise de Declividade % — Padrão EMBRAPA)*:
   - `trechos_embrapa_trilhas` — trechos segmentados (~150 m) dentro de cada trilha/moto-trail/motocross classificados nas 6 classes EMBRAPA (`Plano 0–3%`, `Suave Ondulado 3–8%`, `Ondulado 8–20%`, `Forte Ondulado 20–45%`, `Montanhoso 45–75%`, `Escarpado >75%`).
   - `trechos_embrapa_serras_rodovias` — trechos segmentados das serras e rodovias de SC classificados pela declividade EMBRAPA (%).
   - `pontos_interesse_embrapa` — 91 pontos de interesse (mirantes, cachoeiras, serras, travessias, paradas) com declividade real do terreno (`decliv_pct`, `decliv_graus`, `classe_embrapa`, `dificuldade_decliv`) via algoritmo Horn 3×3 sobre DEM.
   - `resumo_rotas_embrapa` — estatísticas por rota (`decliv_med_pct`, `decliv_p90_pct`, `decliv_max_pct`, % de extensão em cada classe EMBRAPA e dificuldade efetiva).
2. **`SC_Rotas_Moto_Completo.gpkg`** (arquivo consolidado):
   - `rotas_rodovia_motociclismo` (18 rotas)
   - `rotas_trilha_moto_trail` (14 trilhas/circuitos)
   - `rotas_velok_viagens_completas` (8 viagens completas Velok)
   - `pontos_parada_e_apoio` (91 pontos com declividade EMBRAPA)
   - `trechos_declividade_embrapa` (todos os trechos segmentados por % de declividade)
   - `limite_santa_catarina` (polígono oficial de SC)
3. **`SC_Motociclismo_Rodovias.gpkg`**:
   - Camadas separadas por tipo rodoviário (`rodovia_cenica_serra`, `rodovia_litoranea`, `rodovia_touring_regional`, `rodovia_viagem_velok_sc`, `pontos_parada_rodovia`, `trechos_declividade_serras`).
4. **`SC_MotoTrail_Trilhas.gpkg`**:
   - Camadas separadas por estilo/nível off-road (`bigtrail_adventure_moderada`, `trail_terra_e_rural`, `offroad_tecnico_enduro`, `pontos_trilha_e_cachoeiras`, `trechos_declividade_trilhas`).
5. **`SC_Rotas_Por_Dificuldade.gpkg`**:
   - Camadas separadas por dificuldade efetiva baseada na declividade EMBRAPA (`dificuldade_1_facil`, `dificuldade_2_moderada`, `dificuldade_3_dificil`, `dificuldade_4_muito_dificil`).

## Metodologia EMBRAPA & Fontes dos Dados

- **Classificação EMBRAPA (`%` de declividade = `|Δelevação| / Δdistância × 100`):**
  - `Plano (0–3%)` → Fácil | `Suave Ondulado (3–8%)` → Fácil | `Ondulado (8–20%)` → Moderada | `Forte Ondulado (20–45%)` → Difícil | `Montanhoso (45–75%)` → Muito Difícil | `Escarpado (>75%)` → Muito Difícil / Extremo.
- **Fontes:** Velok (`velok.app`), Rotas Bigtrail Brasil (`rotasbigtrailbrasil.com.br`), repositório `Rota_De_Moto`, OpenStreetMap (BRouter) e Modelo Digital de Elevação (DEM via Valhalla `/height`).

- **Velok (`velok.app/pt-br/destino/br-santa-catarina`)**: 8 viagens rodoviárias reais com passagem por SC e 3 cachoeiras do guia em Doutor Pedrinho / José Boiteux.
- **Rotas Bigtrail Brasil (`rotasbigtrailbrasil.com.br`)**: 5 circuitos GPX reais de SC com altimetria e waypoints.
- **Rota_De_Moto**: Serra do Corvo Branco (SC-370 / SC-110) e 4 pontos oficiais.
- **OpenStreetMap (BRouter)**: 18 rotas clássicas de SC (serras asfaltadas e trilhas de terra) com cálculo real de extensão, altimetria e percentual de piso não pavimentado (`pct_terra`).

> Nota sobre o Wikiloc: as URLs `pt.wikiloc.com/trilhas/moto-trail/brasil/santa-catarina` e `pt.wikiloc.com/trilhas/motociclismo/brasil/santa-catarina` estão protegidas por desafio anti-bot Cloudflare (`HTTP 403`), não sendo possível coletá-las automaticamente sem envio manual de `.gpx`/`.kml`.
