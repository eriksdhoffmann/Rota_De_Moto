# 🏍️ Rota de Moto — Mapa 3D GLB · Serra do Corvo Branco (SC)

Mapa topográfico 3D interativo de Santa Catarina em formato **`.glb`** (mesma base de relevo e satélite do [`Geoturismo_Interativo`](https://github.com/eriksdhoffmann/Geoturismo_Interativo) / [`3dmap.app`](https://3dmap.app/geoheritage/ra/index.php?id=sc)), **sem regiões turísticas**, estruturado com o **shapefile (SHP)** e a malha 3D embutida da rota **Serra do Corvo Branco** no sentido inverso (**subindo a serra** a partir de **Grão-Pará**).
https://eriksdhoffmann.github.io/Rota_De_Moto/
---

## 📍 Roteiro em Ordem de Subida (`60,75 km` · SC-370 / SC-110)

1. **Grão-Pará (Início da Subida)** — `km 0,0` · `110 m` · Ponto de partida no pé da serra
2. **Fenda da Rocha do Corvo Branco** — `km 27,8` · `1.220 m` · Corte em rocha (~90 m) na SC-370
3. **Café do Rota Bikers (Rota 370 Urubici)** — `km 51,4` · `915 m` · Monumento 04 Rota Biker
4. **Mirante de Urubici** — `km 60,8` · `1.260 m` · Ponto final na SC-110

---

## 🗂️ Estrutura do Repositório

```text
Rota_De_Moto/
├── index.html                           # Visor 3D WebGL (funciona via HTTP/GitHub Pages e file://)
├── ABRIR_NO_CHROME.bat                  # Atalho para abrir direto no Chrome (Windows)
├── css/
│   └── rota-moto.css                    # Estilo limpo do mapa 3D, roteiro e cards
├── js/
│   ├── vendor/                          # three.min.js, OrbitControls.js, GLTFLoader.js (r147)
│   ├── rota-corvo-branco.js             # Dados georreferenciados da rota, 4 pontos e sombra estática
│   ├── sc-mapa3d-glb.js                 # Fallback Base64 do GLB para abertura offline via file://
│   └── rota-moto.js                     # Aplicação Three.js (sem regiões turísticas)
├── assets/
│   ├── img/sc-3d-icon.png               # Ícone do botão Visão SC
│   ├── modelos/
│   │   └── sc_terreno.glb               # GLB de SC contendo SC_Terreno + Rota_Serra_Corvo_Branco + Ponto_01..04
│   └── shp/
│       ├── estrada_serra_corvo_branco.* # Shapefile (SHP/SHX/DBF/PRJ/CPG) da estrada (3 trechos)
│       ├── pontos_serra_corvo_branco.*  # Shapefile (SHP/SHX/DBF/PRJ/CPG) dos 4 pontos
│       └── rota_serra_corvo_branco.geojson
└── scripts/
    └── build_rota_assets.py             # Script reprodutível que gera SHPs, GeoJSON e embute rota/pontos no GLB
```

---

## 🚀 Como Usar

- **Localmente (offline):** abra `index.html` diretamente no navegador (ou clique em `ABRIR_NO_CHROME.bat`).
- **GitHub Pages / servidor web:** `assets/modelos/sc_terreno.glb` é carregado diretamente em binário via `GLTFLoader`.
- **Blender / QGIS / Visores 3D:** abra `assets/modelos/sc_terreno.glb` para inspecionar o relevo já contendo os nós `Rota_Serra_Corvo_Branco` e `Ponto_01_Grao_Para` até `Ponto_04_Mirante_Urubici`, ou abra os arquivos `.shp` em `assets/shp/` diretamente no QGIS.
