/**
 * ============================================================================
 * ROTA DE MOTO — Mapa 3D Interativo (Serra do Corvo Branco · SC-370 / SC-110)
 * ============================================================================
 * - Carrega o modelo 3D de Santa Catarina (assets/modelos/sc_terreno.glb) com
 *   fallback Base64 offline (js/sc-mapa3d-glb.js) para uso via file://.
 * - O próprio .glb já contém o traçado 3D da estrada (Rota_Serra_Corvo_Branco)
 *   e os 4 pontos da subida (Grão-Pará -> Fenda -> Café Rota Bikers -> Mirante
 *   de Urubici), gerados a partir dos shapefiles em assets/shp/.
 */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const loadingEl = $("geoLoading");

  function fail(msg) {
    loadingEl.innerHTML = '<p style="max-width:420px;text-align:center;color:#b91c1c">' + msg + "</p>";
  }
  if (!window.THREE || !THREE.GLTFLoader || !THREE.OrbitControls) {
    return fail("Não foi possível carregar o three.js (js/vendor).");
  }
  if (!window.ROTA_CORVO_BRANCO) {
    return fail("Arquivo de dados da rota (js/rota-corvo-branco.js) não encontrado.");
  }

  const DATA = window.ROTA_CORVO_BRANCO;
  const G = DATA.georef;
  const UV_FIT = DATA.uvFit;

  // --------------------------------------------------------------------------
  // Renderizador, cena, câmera, controles e luzes
  // --------------------------------------------------------------------------
  const canvas = $("geoCanvas");
  const stage = $("geoStage");
  const labelsLayer = $("geoLabels");
  const hoverPill = $("geoHoverPill");
  const legendBox = $("geoLegendBox");
  const legendList = $("geoLegendList");
  const legendMinBtn = $("btnGeoLegendToggle");
  const card = $("geoInfoCard");
  const hintEl = $("geoHint");
  const toastEl = $("geoToast");

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: true,
      powerPreference: "high-performance",
    });
  } catch (e) {
    return fail("Seu navegador não suporta WebGL, necessário para o mapa 3D.");
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.outputEncoding = THREE.sRGBEncoding;

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(38, 1, 0.004, 100);
  const controls = new THREE.OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.dampingFactor = 0.095;
  controls.minDistance = 0.06;
  controls.maxDistance = 7;
  controls.maxPolarAngle = THREE.MathUtils.degToRad(82);
  controls.zoomSpeed = 0.95;
  controls.autoRotateSpeed = 0.55;

  scene.add(new THREE.HemisphereLight(0xffffff, 0xcbd5e1, 0.48));
  scene.add(new THREE.AmbientLight(0xffffff, 0.38));
  const sun = new THREE.DirectionalLight(0xffffff, 0.48);
  sun.position.set(-1.3, 3.4, -1.5);
  scene.add(sun);

  // --------------------------------------------------------------------------
  // Sombra estática pré-assada sob Santa Catarina
  // --------------------------------------------------------------------------
  function loadPngTexture(b64) {
    const tex = new THREE.Texture();
    tex.flipY = false;
    tex.generateMipmaps = false;
    tex.minFilter = THREE.LinearFilter;
    tex.magFilter = THREE.LinearFilter;
    tex.wrapS = THREE.ClampToEdgeWrapping;
    tex.wrapT = THREE.ClampToEdgeWrapping;
    const img = new Image();
    img.onload = () => {
      tex.image = img;
      tex.needsUpdate = true;
      requestRender();
    };
    img.src = "data:image/png;base64," + b64;
    return tex;
  }

  if (DATA.shadowPngB64) {
    const shadowPlane = new THREE.Mesh(
      new THREE.PlaneGeometry(3.0613, 2.1151),
      new THREE.MeshBasicMaterial({
        color: 0x0f172a,
        transparent: true,
        opacity: 0.16,
        depthWrite: false,
        alphaMap: loadPngTexture(DATA.shadowPngB64),
      })
    );
    shadowPlane.rotation.x = -Math.PI / 2;
    shadowPlane.position.set(0.05, -0.002, 0.06);
    scene.add(shadowPlane);
  }

  // --------------------------------------------------------------------------
  // Estado da aplicação
  // --------------------------------------------------------------------------
  const state = {
    model: null,
    terrainMesh: null,
    pinGroups: {},
    pinHitMeshes: [],
    points: [],
    byId: {},
    selectedId: null,
    hoverId: null,
    tween: null,
    seqTimers: [],
    seqActive: false,
    rafId: 0,
    dirty: true,
    overview: null,
    overviewParams: null,
    routeFrame: null,
    viewOffX: 0,
    viewOffTarget: 0,
    pointer: new THREE.Vector2(),
    pointerClient: { x: 0, y: 0 },
    isDragging: false,
    pickPending: false,
    lastPickAt: 0,
    w: 1,
    h: 1,
  };

  const labelEls = {};
  const legendEls = {};
  const raycaster = new THREE.Raycaster();
  const easeInOut = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

  function b64ToArrayBuffer(b64) {
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return bytes.buffer;
  }

  function localToWorld(localPos, liftY) {
    if (!state.terrainMesh) return new THREE.Vector3();
    const p = new THREE.Vector3(localPos[0], localPos[1], localPos[2]).applyMatrix4(state.terrainMesh.matrixWorld);
    p.y += liftY || 0;
    return p;
  }

  // --------------------------------------------------------------------------
  // Carregamento do GLB (HTTP binário direto; fallback Base64 via file:///)
  // --------------------------------------------------------------------------
  const loader = new THREE.GLTFLoader();

  function loadB64Fallback() {
    if (window.SC_MAP_GLB_B64) {
      parseB64Glb();
      return;
    }
    const s = document.createElement("script");
    s.src = "js/sc-mapa3d-glb.js";
    s.onload = parseB64Glb;
    s.onerror = () => fail("Não foi possível carregar o modelo 3D (js/sc-mapa3d-glb.js).");
    document.body.appendChild(s);
  }

  function parseB64Glb() {
    try {
      const buf = b64ToArrayBuffer(window.SC_MAP_GLB_B64);
      loader.parse(buf, "", onModelLoaded, (err) => {
        console.error(err);
        fail("Falha ao decodificar o modelo 3D (.glb).");
      });
    } catch (e) {
      fail("Falha ao carregar o modelo 3D (.glb).");
    }
  }

  if (location.protocol === "file:") {
    loadB64Fallback();
  } else {
    loader.load("assets/modelos/sc_terreno.glb", onModelLoaded, undefined, loadB64Fallback);
  }

  function onModelLoaded(gltf) {
    const model = gltf.scene;
    state.model = model;
    scene.add(model);

    const maxAniso = Math.min(4, renderer.capabilities.getMaxAnisotropy());
    const terrainObj = model.getObjectByName("SC_Terreno") || model;
    let maxVerts = 0;

    model.traverse((o) => {
      if (!o.isMesh) return;
      const name = o.name || (o.parent && o.parent.name) || "";
      const isRoute = name.indexOf("Rota_") === 0;
      const isPin = name.indexOf("Ponto_") === 0;

      if (isRoute) {
        const oldMat = o.material;
        const isOrange = oldMat && oldMat.name === "Rota_Estrada_Laranja";
        o.material = new THREE.MeshLambertMaterial({
          color: oldMat && oldMat.color ? oldMat.color.clone() : new THREE.Color(isOrange ? 0xf97316 : 0x0f172a),
          emissive: new THREE.Color(isOrange ? 0x9a3412 : 0x000000),
          emissiveIntensity: isOrange ? 0.55 : 0.0,
          side: THREE.DoubleSide,
          polygonOffset: isOrange,
          polygonOffsetFactor: isOrange ? -2 : 0,
          polygonOffsetUnits: isOrange ? -2 : 0,
        });
        o.renderOrder = isOrange ? 3 : 2;
        return;
      }

      if (isPin) {
        const oldMat = o.material;
        const col = oldMat && oldMat.color ? oldMat.color.clone() : new THREE.Color(0xffffff);
        const isWhite = oldMat && oldMat.name === "Ponto_Haste_Branca";
        o.material = new THREE.MeshLambertMaterial({
          color: col,
          emissive: isWhite ? new THREE.Color(0x1e293b) : col.clone(),
          emissiveIntensity: isWhite ? 0.15 : 0.35,
        });
        o.userData.pointNode = name;
        state.pinHitMeshes.push(o);
        return;
      }

      // Malha do terreno de Santa Catarina (sem regiões turísticas)
      o.geometry.computeVertexNormals();
      const oldMat = o.material;
      if (oldMat && oldMat.map) {
        oldMat.map.anisotropy = maxAniso;
        oldMat.map.needsUpdate = true;
      }
      o.material = new THREE.MeshLambertMaterial({
        map: oldMat && oldMat.map ? oldMat.map : null,
        color: 0xffffff,
      });
      const vc = o.geometry.attributes.position ? o.geometry.attributes.position.count : 0;
      if (vc > maxVerts && (o === terrainObj || o.parent === terrainObj || !state.terrainMesh)) {
        maxVerts = vc;
        state.terrainMesh = o;
      }
    });

    if (!state.terrainMesh) state.terrainMesh = terrainObj;
    model.updateMatrixWorld(true);

    DATA.points.forEach((pt) => {
      const grp = model.getObjectByName(pt.glbNode);
      if (grp) state.pinGroups[pt.id] = grp;
    });

    buildPoints();
    buildLegend();
    buildLabels();
    computeOverview();
    computeRouteFrame();

    const ovw = state.overview;
    camera.position.copy(ovw.target).add(new THREE.Vector3(0, 7.5, 0.7));
    controls.target.copy(ovw.target);
    controls.update();
    flyTo(ovw.pos, ovw.target, 1300);

    loadingEl.classList.add("is-done");
    requestRender();
    handleDeepLink();
  }

  // --------------------------------------------------------------------------
  // Pontos da rota, legenda e rótulos 3D (com anti-sobreposição + linhas-guia)
  // --------------------------------------------------------------------------
  const leaderSvg = $("geoLeaderSvg");
  const leaderEls = {};
  const LABEL_OFFSETS = {
    grao_para: { dx: 24, dy: -26 },
    fenda_corvo_branco: { dx: 54, dy: -36 },
    cafe_rota_bikers: { dx: -8, dy: -58 },
    mirante_urubici: { dx: -64, dy: -22 },
  };

  function buildPoints() {
    state.points = DATA.points.map((pt) => {
      const world = localToWorld(pt.localPos, 0);
      const labelWorld = localToWorld(pt.localPos, 0.016);
      const obj = Object.assign({}, pt, { world, labelWorld });
      state.byId[pt.id] = obj;
      return obj;
    });
  }

  function buildLegend() {
    legendList.innerHTML = "";
    state.points.forEach((pt) => {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.style.setProperty("--c", pt.color);
      btn.innerHTML =
        '<span class="geo-step-num">' + pt.order + "</span>" +
        '<span class="geo-step-info">' +
          '<span class="geo-step-name">' + pt.shortName + "</span>" +
          '<span class="geo-step-meta">' + pt.municipio + " · " + pt.altM + " m</span>" +
        "</span>" +
        (pt.emblem ? '<span class="geo-emblem-dot" title="' + (pt.emblemLabel || "Rota Biker") + '"><img src="' + pt.emblem + '" alt="" /></span>' : "") +
        (pt.pano360 ? '<span class="geo-legend-360">360°</span>' : "") +
        '<span class="geo-step-km">' + Number(pt.km).toFixed(1).replace(".", ",") + " km</span>";
      btn.addEventListener("mouseenter", () => setHover(pt.id));
      btn.addEventListener("mouseleave", () => setHover(null));
      btn.addEventListener("click", () => selectPoint(pt.id));
      li.appendChild(btn);
      legendList.appendChild(li);
      legendEls[pt.id] = btn;
    });
  }

  function buildLabels() {
    const svgNS = "http://www.w3.org/2000/svg";
    state.points.forEach((pt) => {
      const el = document.createElement("button");
      el.type = "button";
      el.className = "geo-point-label";
      el.style.setProperty("--c", pt.color);
      el.title = pt.order + ". " + pt.name + " (" + Number(pt.km).toFixed(1).replace(".", ",") + " km)";
      el.innerHTML =
        '<span class="txt"><span class="num">' + pt.order + "</span>" +
        (pt.emblem ? '<span class="lbl-emblem"><img src="' + pt.emblem + '" alt="" /></span>' : "") +
        '<span class="lbl-name">' + pt.shortName + "</span>" +
        (pt.pano360 ? '<span class="lbl-360">360°</span>' : "") +
        "</span>";
      el.addEventListener("mouseenter", () => setHover(pt.id));
      el.addEventListener("mouseleave", () => setHover(null));
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        selectPoint(pt.id);
      });
      labelsLayer.appendChild(el);
      labelEls[pt.id] = el;

      if (leaderSvg) {
        const line = document.createElementNS(svgNS, "line");
        line.setAttribute("stroke", pt.color);
        line.setAttribute("stroke-width", "1.8");
        line.setAttribute("stroke-linecap", "round");
        line.setAttribute("opacity", "0.92");
        const dot = document.createElementNS(svgNS, "circle");
        dot.setAttribute("r", "3.6");
        dot.setAttribute("fill", "#ffffff");
        dot.setAttribute("stroke", pt.color);
        dot.setAttribute("stroke-width", "2.2");
        leaderSvg.appendChild(line);
        leaderSvg.appendChild(dot);
        leaderEls[pt.id] = { line, dot };
      }
    });
  }

  const tmpV = new THREE.Vector3();
  function updateLabels() {
    const dCam = state.routeFrame ? camera.position.distanceTo(state.routeFrame.center) : 3.0;
    const isCompact = dCam > 1.85;
    const items = [];

    for (let i = 0; i < state.points.length; i++) {
      const pt = state.points[i];
      const el = labelEls[pt.id];
      if (!el) continue;
      el.classList.toggle("is-compact", isCompact);
      tmpV.copy(pt.labelWorld).project(camera);
      const vis = tmpV.z < 1 && tmpV.z > -1 && Math.abs(tmpV.x) < 1.15 && Math.abs(tmpV.y) < 1.15;
      const ax = (tmpV.x * 0.5 + 0.5) * state.w;
      const ay = (-tmpV.y * 0.5 + 0.5) * state.h;
      if (!vis) {
        el.style.visibility = "hidden";
        const ld = leaderEls[pt.id];
        if (ld) {
          ld.line.setAttribute("visibility", "hidden");
          ld.dot.setAttribute("visibility", "hidden");
        }
        continue;
      }
      const off = LABEL_OFFSETS[pt.id] || { dx: 0, dy: -28 };
      const scale = isCompact ? 0.55 : 1.0;
      const w = el.offsetWidth || (isCompact ? 42 : 140);
      const h = el.offsetHeight || 26;
      const tx = ax + off.dx * scale;
      const ty = ay + off.dy * scale;
      items.push({ pt, el, ax, ay, tx, ty, lx: tx, ly: ty, w, h });
    }

    // Solver iterativo de anti-sobreposição 2D entre caixas dos rótulos
    const padX = isCompact ? 6 : 12;
    const padY = isCompact ? 6 : 10;
    for (let iter = 0; iter < 22; iter++) {
      for (let i = 0; i < items.length; i++) {
        for (let j = i + 1; j < items.length; j++) {
          const a = items[i];
          const b = items[j];
          const reqX = (a.w + b.w) * 0.5 + padX;
          const reqY = (a.h + b.h) * 0.5 + padY;
          const dx = b.lx - a.lx;
          const dy = b.ly - a.ly;
          const ovX = reqX - Math.abs(dx);
          const ovY = reqY - Math.abs(dy);
          if (ovX > 0 && ovY > 0) {
            if (ovY <= ovX) {
              const sy = dy >= 0 ? 1 : -1;
              const push = ovY * 0.52;
              a.ly -= sy * push;
              b.ly += sy * push;
            } else {
              const sx = dx >= 0 ? 1 : -1;
              const push = ovX * 0.52;
              a.lx -= sx * push;
              b.lx += sx * push;
            }
          }
        }
      }
      for (let i = 0; i < items.length; i++) {
        const it = items[i];
        it.lx += (it.tx - it.lx) * 0.08;
        it.ly += (it.ty - it.ly) * 0.08;
        it.lx = THREE.MathUtils.clamp(it.lx, it.w * 0.5 + 12, state.w - it.w * 0.5 - 12);
        it.ly = THREE.MathUtils.clamp(it.ly, it.h * 0.5 + 72, state.h - it.h * 0.5 - 92);
      }
    }

    for (let i = 0; i < items.length; i++) {
      const it = items[i];
      it.el.style.transform = "translate3d(" + it.lx.toFixed(1) + "px," + it.ly.toFixed(1) + "px,0) translate(-50%,-50%)";
      it.el.style.visibility = "visible";
      const ld = leaderEls[it.pt.id];
      if (ld) {
        ld.line.setAttribute("x1", it.ax.toFixed(1));
        ld.line.setAttribute("y1", it.ay.toFixed(1));
        ld.line.setAttribute("x2", it.lx.toFixed(1));
        ld.line.setAttribute("y2", it.ly.toFixed(1));
        ld.line.setAttribute("visibility", "visible");
        ld.dot.setAttribute("cx", it.ax.toFixed(1));
        ld.dot.setAttribute("cy", it.ay.toFixed(1));
        ld.dot.setAttribute("visibility", "visible");
      }
    }
  }

  function refreshClasses() {
    state.points.forEach((pt) => {
      const sel = state.selectedId === pt.id;
      const hov = state.hoverId === pt.id;
      const el = labelEls[pt.id];
      const lg = legendEls[pt.id];
      if (el) {
        el.classList.toggle("is-active", sel);
        el.classList.toggle("is-hover", hov);
        el.classList.toggle("is-faded", Boolean(state.selectedId) && !sel && !hov);
      }
      if (lg) {
        lg.classList.toggle("is-active", sel);
        lg.classList.toggle("is-hover", hov);
      }
      const grp = state.pinGroups[pt.id];
      if (grp) {
        const s = sel ? 1.45 : (hov ? 1.28 : 1.0);
        grp.scale.set(s, s, s);
      }
    });
  }

  function setHover(id) {
    if (state.hoverId === id) return;
    state.hoverId = id;
    stage.classList.toggle("is-pointer", Boolean(id));
    if (hoverPill) {
      const pt = id ? state.byId[id] : null;
      if (pt) {
        hoverPill.innerHTML = pt.order + ". " + pt.shortName + "<small>" + Number(pt.km).toFixed(1).replace(".", ",") + " km · " + pt.altM + " m</small>";
        hoverPill.style.left = state.pointerClient.x + "px";
        hoverPill.style.top = state.pointerClient.y + "px";
        hoverPill.hidden = false;
      } else {
        hoverPill.hidden = true;
      }
    }
    refreshClasses();
    requestRender();
  }

  // --------------------------------------------------------------------------
  // Câmera e voos suaves
  // --------------------------------------------------------------------------
  function viewFor(center, radius, polarDeg, azimuthRad) {
    const fov = THREE.MathUtils.degToRad(camera.fov);
    const effAspect = Math.max(0.4, (state.w - state.viewOffTarget * 2) / state.h);
    const hfov = 2 * Math.atan(Math.tan(fov / 2) * effAspect);
    const f = Math.min(fov, hfov);
    const dist = radius / Math.sin(f / 2);
    const pol = THREE.MathUtils.degToRad(polarDeg);
    const az = azimuthRad || 0;
    const dir = new THREE.Vector3(Math.sin(pol) * Math.sin(az), Math.cos(pol), Math.sin(pol) * Math.cos(az));
    return { pos: center.clone().add(dir.multiplyScalar(dist)), target: center.clone() };
  }

  function computeOverview() {
    const box = new THREE.Box3().setFromObject(state.terrainMesh || state.model);
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    center.y = 0.03;
    const isPortrait = state.w < state.h;
    if (isPortrait) center.z += size.z * 0.25;
    const pad = isPortrait ? 1.15 : 0.98;
    state.overviewParams = { center, radius: Math.max(size.x, size.z * 1.3) * 0.5 * pad };
    state.overview = viewFor(center, state.overviewParams.radius, 40, 0);
  }

  function computeRouteFrame() {
    if (!state.points.length) return;
    const box = new THREE.Box3();
    state.points.forEach((pt) => box.expandByPoint(pt.world));
    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    const radius = Math.max(size.x, size.z, 0.22) * 0.78;
    state.routeFrame = { center, radius };
  }

  function flyTo(pos, target, dur, done) {
    const p0 = camera.position.clone();
    state.tween = {
      p0,
      t0: controls.target.clone(),
      p1: pos.clone(),
      t1: target.clone(),
      start: null,
      dur: dur || 1100,
      arc: Math.min(0.6, p0.distanceTo(pos) * 0.13),
      done,
    };
    requestRender();
  }

  function stepTween(now) {
    const tw = state.tween;
    if (!tw) return false;
    if (tw.start === null) tw.start = now;
    const t = Math.max(0, Math.min(1, (now - tw.start) / tw.dur));
    const e = easeInOut(t);
    camera.position.lerpVectors(tw.p0, tw.p1, e);
    camera.position.y += Math.sin(Math.PI * e) * tw.arc;
    controls.target.lerpVectors(tw.t0, tw.t1, e);
    if (t >= 1) {
      state.tween = null;
      if (tw.done) tw.done();
    }
    return true;
  }

  // --------------------------------------------------------------------------
  // Card de informação e ações
  // --------------------------------------------------------------------------
  function showCard(pt) {
    const idx = state.points.findIndex((p) => p.id === pt.id);
    const prevPt = state.points[(idx - 1 + state.points.length) % state.points.length];
    const nextPt = state.points[(idx + 1) % state.points.length];

    card.style.setProperty("--c", pt.color);
    card.innerHTML =
      '<div class="geo-card-bar"></div><div class="geo-card-body">' +
      '<button type="button" class="geo-card-close" title="Fechar">✕</button>' +
      '<span class="kicker">PONTO 0' + pt.order + " DE 04 · " + pt.municipio.toUpperCase() + "</span>" +
      "<h2>" + pt.name + "</h2>" +
      '<div class="subtitle">' + pt.subtitle + "</div>" +
      "<p>" + pt.description + "</p>" +
      (pt.emblem
        ? '<a class="geo-card-emblem" href="' + (pt.emblemUrl || "https://monumentobikers.com.br/") + '" target="_blank" rel="noopener">' +
            '<span class="geo-card-emblem-badge"><img src="' + pt.emblem + '" alt="' + (pt.emblemLabel || "Monumento Rota Biker") + '" /></span>' +
            '<span class="geo-card-emblem-text"><strong>' + (pt.emblemLabel || "Monumento Rota Biker") + "</strong><small>Cumprimento Biker · monumentobikers.com.br ↗</small></span>" +
          "</a>"
        : "") +
      '<div class="geo-b-stats">' +
        '<div class="geo-b-stat"><div class="geo-b-stat-k">Percurso</div><div class="geo-b-stat-v">' + Number(pt.km).toFixed(1).replace(".", ",") + " km</div></div>" +
        '<div class="geo-b-stat"><div class="geo-b-stat-k">Altitude</div><div class="geo-b-stat-v">' + pt.altM + " m</div></div>" +
        '<div class="geo-b-stat"><div class="geo-b-stat-k">Via</div><div class="geo-b-stat-v">' + pt.roadRef.split(" ")[0] + "</div></div>" +
      "</div>" +
      (pt.pano360 ? '<button type="button" class="geo-cta-360" data-open-360>🌐 Abrir Foto 360° · ' + pt.shortName + "</button>" : "") +
      '<a class="geo-maps-link" href="' + pt.googleMapsUrl + '" target="_blank" rel="noopener">📍 Abrir ponto no Google Maps</a>' +
      '<div class="geo-card-nav">' +
        '<button type="button" class="geo-mini-btn" data-prev>‹ ' + prevPt.shortName + "</button>" +
        '<button type="button" class="geo-mini-btn" data-next>' + nextPt.shortName + " ›</button>" +
      "</div>" +
      "</div>";
    card.hidden = false;
    document.body.classList.add("has-geo-card");
    card.style.animation = "none";
    void card.offsetWidth;
    card.style.animation = "";

    card.querySelector(".geo-card-close").addEventListener("click", () => {
      state.selectedId = null;
      refreshClasses();
      hideCard();
      focusRoute();
    });
    const btn360 = card.querySelector("[data-open-360]");
    if (btn360) btn360.addEventListener("click", () => open360(pt));
    card.querySelector("[data-prev]").addEventListener("click", () => selectPoint(prevPt.id));
    card.querySelector("[data-next]").addEventListener("click", () => selectPoint(nextPt.id));

    state.viewOffTarget = window.innerWidth > 820 ? 185 : 0;
    requestRender();
  }

  function hideCard() {
    card.hidden = true;
    document.body.classList.remove("has-geo-card");
    state.viewOffTarget = 0;
    requestRender();
  }

  let toastTimer = null;
  function toast(msg, ms) {
    toastEl.textContent = msg;
    toastEl.classList.add("is-on");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("is-on"), ms || 2400);
  }

  function cancelSequence() {
    state.seqTimers.forEach(clearTimeout);
    state.seqTimers = [];
    state.seqActive = false;
    $("btnPlayTour").classList.remove("is-on");
  }

  function selectPoint(id, opts) {
    const pt = state.byId[id];
    if (!pt) return;
    opts = opts || {};
    if (!opts.keepSequence) cancelSequence();
    controls.autoRotate = false;
    $("btnGeoRotate").classList.remove("is-on");
    hideHint();

    state.selectedId = pt.id;
    refreshClasses();
    showCard(pt);

    const v = viewFor(pt.world, 0.145, 48, 0.35);
    flyTo(v.pos, v.target, opts.dur || 1050);
  }

  function focusRoute() {
    cancelSequence();
    controls.autoRotate = false;
    $("btnGeoRotate").classList.remove("is-on");
    hideHint();
    if (!state.routeFrame) return;
    const v = viewFor(state.routeFrame.center, state.routeFrame.radius * 1.05, 36, -0.35);
    flyTo(v.pos, v.target, 1100);
    toast("🏔️ Serra do Corvo Branco · Subida de Grão-Pará a Urubici (60,8 km)", 2400);
  }

  function goOverview() {
    cancelSequence();
    state.selectedId = null;
    refreshClasses();
    hideCard();
    if (!state.overviewParams) return;
    const v = viewFor(state.overviewParams.center, state.overviewParams.radius, 40, 0);
    flyTo(v.pos, v.target, 1100);
  }

  function playClimbTour() {
    if (state.seqActive) {
      cancelSequence();
      toast("⏸️ Percurso pausado", 1600);
      return;
    }
    cancelSequence();
    state.seqActive = true;
    $("btnPlayTour").classList.add("is-on");
    toast("🏍️ Iniciando subida da Serra do Corvo Branco (4 pontos)…", 2200);

    const stepMs = 3100;
    state.points.forEach((pt, idx) => {
      const t = setTimeout(() => {
        if (!state.seqActive) return;
        selectPoint(pt.id, { keepSequence: true, dur: 1200 });
        if (idx === state.points.length - 1) {
          const endT = setTimeout(() => {
            cancelSequence();
          }, 2600);
          state.seqTimers.push(endT);
        }
      }, idx * stepMs);
      state.seqTimers.push(t);
    });
  }

  // --------------------------------------------------------------------------
  // Interação no canvas
  // --------------------------------------------------------------------------
  function hideHint() {
    if (hintEl) hintEl.classList.add("is-hidden");
  }

  function pickPin() {
    if (!state.pinHitMeshes.length) return null;
    raycaster.setFromCamera(state.pointer, camera);
    const hits = raycaster.intersectObjects(state.pinHitMeshes, false);
    if (hits.length) {
      const nodeName = hits[0].object.userData.pointNode;
      const found = state.points.find((p) => p.glbNode === nodeName);
      if (found) return found;
    }
    return null;
  }

  let downAt = null;
  function userInterrupt() {
    if (state.tween || state.seqActive) {
      state.tween = null;
      cancelSequence();
    }
    hideHint();
  }

  controls.addEventListener("change", requestRender);
  controls.addEventListener("start", () => { state.isDragging = true; });
  controls.addEventListener("end", () => { state.isDragging = false; requestRender(); });

  canvas.addEventListener("pointerdown", (e) => {
    downAt = { x: e.clientX, y: e.clientY, t: performance.now() };
    userInterrupt();
  });
  canvas.addEventListener("wheel", userInterrupt, { passive: true });
  canvas.addEventListener("pointermove", (e) => {
    if (e.pointerType !== "mouse" || state.isDragging || state.tween) return;
    const now = performance.now();
    if (now - state.lastPickAt < 45) return;
    state.lastPickAt = now;
    const rect = canvas.getBoundingClientRect();
    state.pointerClient = { x: e.clientX, y: e.clientY };
    state.pointer.set(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
    state.pickPending = true;
    requestRender();
  });
  canvas.addEventListener("pointerleave", () => setHover(null));
  canvas.addEventListener("pointerup", (e) => {
    if (!downAt) return;
    const moved = Math.hypot(e.clientX - downAt.x, e.clientY - downAt.y);
    const dt = performance.now() - downAt.t;
    downAt = null;
    if (moved > 6 || dt > 600) return;
    const rect = canvas.getBoundingClientRect();
    state.pointerClient = { x: e.clientX, y: e.clientY };
    state.pointer.set(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
    const pt = pickPin();
    if (pt) selectPoint(pt.id);
  });

  window.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (tourState.isOpen) {
      close360();
    } else if (state.selectedId) {
      state.selectedId = null;
      refreshClasses();
      hideCard();
    } else {
      goOverview();
    }
  });

  // --------------------------------------------------------------------------
  // Visualizador 360° (Panorama Esférico WebGL + Google Street View Embed)
  // --------------------------------------------------------------------------
  const tourOverlay = $("tour360Overlay");
  const tourStage = $("tour360Stage");
  const tourCanvas = $("tour360Canvas");
  const tourLoading = $("tour360Loading");
  const tourLoadingText = $("tour360LoadingText");
  const tourTitleEl = $("tour360Title");
  const tourSubtitleEl = $("tour360Subtitle");
  const btn360AutoRotate = $("btn360AutoRotate");
  const btn360OpenMaps = $("btn360OpenMaps");
  const btnBackToMap = $("btnBackToMap");

  const tourState = {
    isOpen: false,
    mode: null,
    renderer: null,
    scene: null,
    camera: null,
    sphereMesh: null,
    tex: null,
    iframe: null,
    lon: 0,
    lat: 0,
    fov: 75,
    autoRotate: false,
    dragging: false,
    downX: 0,
    downY: 0,
    downLon: 0,
    downLat: 0,
    rafId: 0,
  };

  function initTourWebGL() {
    if (tourState.renderer) return;
    const r = new THREE.WebGLRenderer({ canvas: tourCanvas, antialias: true, powerPreference: "high-performance" });
    r.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.75));
    r.outputEncoding = THREE.sRGBEncoding;
    const s = new THREE.Scene();
    const c = new THREE.PerspectiveCamera(75, window.innerWidth / window.innerHeight, 0.1, 100);
    const geom = new THREE.SphereGeometry(20, 64, 32);
    geom.scale(-1, 1, 1);
    const mat = new THREE.MeshBasicMaterial({ color: 0xffffff });
    const mesh = new THREE.Mesh(geom, mat);
    s.add(mesh);

    tourState.renderer = r;
    tourState.scene = s;
    tourState.camera = c;
    tourState.sphereMesh = mesh;

    tourCanvas.addEventListener("pointerdown", (e) => {
      tourState.dragging = true;
      tourState.downX = e.clientX;
      tourState.downY = e.clientY;
      tourState.downLon = tourState.lon;
      tourState.downLat = tourState.lat;
      tourCanvas.setPointerCapture(e.pointerId);
    });
    tourCanvas.addEventListener("pointermove", (e) => {
      if (!tourState.dragging) return;
      const scale = tourState.fov / 75 * 0.18;
      tourState.lon = (tourState.downX - e.clientX) * scale + tourState.downLon;
      tourState.lat = THREE.MathUtils.clamp((e.clientY - tourState.downY) * scale + tourState.downLat, -85, 85);
    });
    const endDrag = () => { tourState.dragging = false; };
    tourCanvas.addEventListener("pointerup", endDrag);
    tourCanvas.addEventListener("pointercancel", endDrag);
    tourCanvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      tourState.fov = THREE.MathUtils.clamp(tourState.fov + e.deltaY * 0.04, 35, 105);
      tourState.camera.fov = tourState.fov;
      tourState.camera.updateProjectionMatrix();
    }, { passive: false });
  }

  function renderTourLoop() {
    if (!tourState.isOpen || tourState.mode !== "equirect") {
      tourState.rafId = 0;
      return;
    }
    if (tourState.autoRotate && !tourState.dragging) {
      tourState.lon += 0.08;
    }
    const phi = THREE.MathUtils.degToRad(90 - tourState.lat);
    const theta = THREE.MathUtils.degToRad(tourState.lon);
    const tx = 10 * Math.sin(phi) * Math.cos(theta);
    const ty = 10 * Math.cos(phi);
    const tz = 10 * Math.sin(phi) * Math.sin(theta);
    tourState.camera.lookAt(tx, ty, tz);
    tourState.renderer.render(tourState.scene, tourState.camera);
    tourState.rafId = requestAnimationFrame(renderTourLoop);
  }

  function clearTourIframe() {
    if (tourState.iframe) {
      tourState.iframe.src = "about:blank";
      tourState.iframe.remove();
      tourState.iframe = null;
    }
  }

  function open360(pt) {
    if (!pt || !pt.pano360) return;
    const p = pt.pano360;
    cancelSequence();
    controls.autoRotate = false;
    $("btnGeoRotate").classList.remove("is-on");

    tourTitleEl.textContent = p.label || pt.name;
    tourSubtitleEl.textContent = pt.municipio + " · " + pt.altM + " m · Arraste para girar 360°";
    btn360OpenMaps.href = p.mapsUrl || pt.googleMapsUrl;
    tourLoadingText.textContent = "Carregando 360° de " + pt.shortName + "…";
    tourLoading.classList.remove("is-hidden");

    tourOverlay.classList.add("is-open");
    tourOverlay.setAttribute("aria-hidden", "false");
    tourState.isOpen = true;

    clearTourIframe();

    if (p.type === "svembed") {
      tourState.mode = "svembed";
      tourCanvas.style.display = "none";
      btn360AutoRotate.hidden = true;
      const ifr = document.createElement("iframe");
      ifr.title = p.label || pt.name;
      ifr.allow = "fullscreen; gyroscope; accelerometer; xr-spatial-tracking";
      ifr.setAttribute("allowfullscreen", "");
      ifr.addEventListener("load", () => tourLoading.classList.add("is-hidden"));
      ifr.src = p.embedUrl;
      tourStage.appendChild(ifr);
      tourState.iframe = ifr;
      return;
    }

    // Modo panorama equiretangular 2:1 em WebGL
    tourState.mode = "equirect";
    tourCanvas.style.display = "block";
    btn360AutoRotate.hidden = false;
    tourState.autoRotate = false;
    btn360AutoRotate.classList.remove("is-on");

    initTourWebGL();
    tourState.renderer.setSize(window.innerWidth, window.innerHeight, false);
    tourState.camera.aspect = window.innerWidth / window.innerHeight;
    tourState.fov = 75;
    tourState.camera.fov = 75;
    tourState.camera.updateProjectionMatrix();

    // Converte yaw (0=Norte/centro da equiretangular) para coordenadas da esfera
    tourState.lon = (p.initialYaw !== undefined ? p.initialYaw : 0) - 90;
    tourState.lat = p.initialPitch !== undefined ? p.initialPitch : 0;

    const loadTex = (url, fallback) => {
      const texLoader = new THREE.TextureLoader();
      texLoader.setCrossOrigin("anonymous");
      texLoader.load(
        url,
        (tex) => {
          tex.encoding = THREE.sRGBEncoding;
          tex.minFilter = THREE.LinearFilter;
          tex.magFilter = THREE.LinearFilter;
          if (tourState.tex) tourState.tex.dispose();
          tourState.tex = tex;
          tourState.sphereMesh.material.map = tex;
          tourState.sphereMesh.material.needsUpdate = true;
          tourLoading.classList.add("is-hidden");
        },
        undefined,
        () => {
          if (fallback) loadTex(fallback, null);
          else {
            tourLoadingText.textContent = "Não foi possível carregar o panorama 360°.";
          }
        }
      );
    };
    loadTex(p.imageUrl, p.fallbackUrl);

    if (!tourState.rafId) tourState.rafId = requestAnimationFrame(renderTourLoop);
  }

  function close360() {
    tourState.isOpen = false;
    tourState.mode = null;
    if (tourState.rafId) {
      cancelAnimationFrame(tourState.rafId);
      tourState.rafId = 0;
    }
    tourOverlay.classList.remove("is-open");
    tourOverlay.setAttribute("aria-hidden", "true");
    clearTourIframe();
    requestRender();
  }

  btnBackToMap.addEventListener("click", close360);
  btn360AutoRotate.addEventListener("click", () => {
    tourState.autoRotate = !tourState.autoRotate;
    btn360AutoRotate.classList.toggle("is-on", tourState.autoRotate);
  });

  // Botões da interface
  const legendTopBar = legendBox ? legendBox.querySelector(".geo-legend-top") : null;
  if (legendTopBar) {
    legendTopBar.addEventListener("click", () => {
      const collapsed = !legendBox.classList.contains("is-collapsed");
      legendBox.classList.toggle("is-collapsed", collapsed);
      if (legendMinBtn) legendMinBtn.textContent = collapsed ? "▸" : "▾";
    });
  }
  $("btnLegendFocusRoute").addEventListener("click", focusRoute);
  $("btnFocusRoute").addEventListener("click", focusRoute);
  $("btnPlayTour").addEventListener("click", playClimbTour);
  $("btnGeoOverview").addEventListener("click", goOverview);
  $("btnGeoRotate").addEventListener("click", (e) => {
    controls.autoRotate = !controls.autoRotate;
    e.currentTarget.classList.toggle("is-on", controls.autoRotate);
    requestRender();
  });
  $("btnGeoFullscreen").addEventListener("click", () => {
    const docEl = document.documentElement;
    const isFs = Boolean(document.fullscreenElement || document.webkitFullscreenElement);
    if (!isFs) {
      const req = docEl.requestFullscreen || docEl.webkitRequestFullscreen;
      if (typeof req === "function") {
        try {
          const p = req.call(docEl, { navigationUI: "hide" });
          if (p && typeof p.catch === "function") p.catch(() => {});
        } catch (_) {}
      }
    } else {
      const exit = document.exitFullscreen || document.webkitExitFullscreen;
      if (typeof exit === "function") {
        try { exit.call(document); } catch (_) {}
      }
    }
  });

  function handleDeepLink() {
    const params = new URLSearchParams(location.search);
    const foco = params.get("foco");
    const ponto = params.get("ponto");
    if (ponto) {
      const idx = parseInt(ponto, 10) - 1;
      const pt = state.points[idx] || state.byId[ponto];
      if (pt) setTimeout(() => selectPoint(pt.id), 1400);
    } else if (foco === "rota") {
      setTimeout(focusRoute, 1400);
    }
  }

  // --------------------------------------------------------------------------
  // Redimensionamento e renderização sob demanda
  // --------------------------------------------------------------------------
  function resize() {
    state.w = window.innerWidth;
    state.h = window.innerHeight;
    renderer.setSize(state.w, state.h, false);
    camera.aspect = state.w / state.h;
    if (state.model) computeOverview();
    applyViewOffset();
    if (!card.hidden) state.viewOffTarget = state.w > 820 ? 185 : 0;
    if (tourState.renderer && tourState.camera) {
      tourState.renderer.setSize(state.w, state.h, false);
      tourState.camera.aspect = state.w / state.h;
      tourState.camera.updateProjectionMatrix();
    }
    requestRender();
  }

  function applyViewOffset() {
    if (Math.abs(state.viewOffX) < 0.5) camera.clearViewOffset();
    else camera.setViewOffset(state.w, state.h, state.viewOffX, 0, state.w, state.h);
    camera.updateProjectionMatrix();
  }
  window.addEventListener("resize", resize);

  let prevFrameNow = null;
  function tick(now) {
    state.rafId = 0;
    state.dirty = false;

    const dt = prevFrameNow === null ? 0.016 : Math.min(0.1, Math.max(0.001, (now - prevFrameNow) / 1000));
    prevFrameNow = now;

    const tweening = stepTween(now);

    let offsetMoving = false;
    const offDiff = state.viewOffTarget - state.viewOffX;
    if (Math.abs(offDiff) > 0.5) {
      state.viewOffX += offDiff * (1 - Math.exp(-9 * dt));
      applyViewOffset();
      offsetMoving = true;
    } else if (state.viewOffX !== state.viewOffTarget) {
      state.viewOffX = state.viewOffTarget;
      applyViewOffset();
      offsetMoving = true;
    }

    const controlsMoved = controls.update();

    if (state.pickPending && !tweening) {
      state.pickPending = false;
      const pt = pickPin();
      setHover(pt ? pt.id : null);
    }

    if (state.terrainMesh) {
      renderer.render(scene, camera);
      updateLabels();
    }

    if (tweening || offsetMoving || controlsMoved || controls.autoRotate || state.dirty) {
      scheduleTick();
    } else {
      prevFrameNow = null;
    }
  }

  function scheduleTick() {
    if (!state.rafId) state.rafId = requestAnimationFrame(tick);
  }

  function requestRender() {
    state.dirty = true;
    scheduleTick();
  }

  resize();
  window.RotaDeMoto = { selectPoint, focusRoute, goOverview, playClimbTour, open360, close360, state };
})();
