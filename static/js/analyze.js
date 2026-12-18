/* Ardenix CAM Studio V9.8.16 — Unified Engineering Report */
(() => {
  'use strict';

  const VERSION = '9.8.16';
  const state = { section: 'overview', cacheKey: '', cache: null, busy: false, report: null };
  const REPORT_PREF_KEY = 'ardenixAnalyzeReportV9667';
  const $ = selector => document.querySelector(selector);
  const $$ = selector => [...document.querySelectorAll(selector)];
  const escHtml = value => String(value ?? '').replace(/[&<>"']/g, ch => ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;' }[ch]));
  const fmt = (value, digits = 3) => Number.isFinite(Number(value)) ? Number(value).toLocaleString('tr-TR', { minimumFractionDigits: 0, maximumFractionDigits: digits }) : '-';
  const pct = value => Number.isFinite(Number(value)) ? `%${fmt(value, 2)}` : '-';
  const isProject = () => !!project?.layers?.length;
  const isStencil = () => isProject() && activeWorkspace === 'stencil-viewer' && typeof viewerDocumentKind === 'function' && viewerDocumentKind() === 'stencil' && !compareOverlaySession?.active;
  const projectName = () => workspaceProjectName || project?.displayName || project?.projectId || 'Deka Project';

  function packedPoly(object){ return object?.type === 'poly' && object.p && (Array.isArray(object.p) || ArrayBuffer.isView(object.p)) ? object.p : null; }
  function polyCount(object){ const p=packedPoly(object); return p ? Math.floor(p.length / 2) : (Array.isArray(object?.pts) ? object.pts.length : 0); }
  function polyXY(object,index){ const p=packedPoly(object); return p ? [Number(p[index*2]),Number(p[index*2+1])] : [Number(object.pts[index].x),Number(object.pts[index].y)]; }

  function boundsOf(object) {
    if (!object) return null;
    try { if (typeof objectBoundsMm === 'function') return objectBoundsMm(object); } catch (_) {}
    if (object.type === 'line') {
      const p = Math.max(Number(object.w) || 0, 0.001) / 2;
      return { minX: Math.min(object.x1, object.x2) - p, minY: Math.min(object.y1, object.y2) - p, maxX: Math.max(object.x1, object.x2) + p, maxY: Math.max(object.y1, object.y2) + p };
    }
    if (object.type === 'rect') return { minX: Number(object.x), minY: Number(object.y), maxX: Number(object.x) + Number(object.w), maxY: Number(object.y) + Number(object.h) };
    if (object.type === 'circle') return { minX: Number(object.x) - Number(object.r), minY: Number(object.y) - Number(object.r), maxX: Number(object.x) + Number(object.r), maxY: Number(object.y) + Number(object.r) };
    if (object.type === 'oval') return { minX: Number(object.x) - Number(object.w) / 2, minY: Number(object.y) - Number(object.h) / 2, maxX: Number(object.x) + Number(object.w) / 2, maxY: Number(object.y) + Number(object.h) / 2 };
    if (object.type === 'poly' && polyCount(object)) {
      let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;
      for(let i=0,n=polyCount(object);i<n;i++){const [x,y]=polyXY(object,i);if(x<minX)minX=x;if(x>maxX)maxX=x;if(y<minY)minY=y;if(y>maxY)maxY=y;}
      return Number.isFinite(minX) ? { minX, minY, maxX, maxY } : null;
    }
    return null;
  }

  function sizeOf(object) {
    const b = boundsOf(object);
    if (!b) return { w: 0, h: 0, min: 0, max: 0 };
    const w = Math.max(0, b.maxX - b.minX), h = Math.max(0, b.maxY - b.minY);
    return { w, h, min: Math.min(w, h), max: Math.max(w, h) };
  }

  function areaOf(object) {
    if (!object) return 0;
    if (object.type === 'rect') return Math.abs(Number(object.w || 0) * Number(object.h || 0));
    if (object.type === 'circle') return Math.PI * Math.pow(Math.abs(Number(object.r || 0)), 2);
    if (object.type === 'oval') return Math.PI * Math.abs(Number(object.w || 0)) * Math.abs(Number(object.h || 0)) / 4;
    if (object.type === 'poly' && polyCount(object) >= 3) {
      let sum = 0, n=polyCount(object);
      for (let i = 0; i < n; i++) {
        const [ax,ay]=polyXY(object,i),[bx,by]=polyXY(object,(i+1)%n);
        sum += ax*by-bx*ay;
      }
      return Math.abs(sum) / 2;
    }
    if (object.type === 'line') return Math.max(0, Math.hypot(Number(object.x2 || 0) - Number(object.x1 || 0), Number(object.y2 || 0) - Number(object.y1 || 0)) * Math.max(0, Number(object.w || 0)));
    return 0;
  }

  function perimeterOf(object) {
    if (!object) return 0;
    if (object.type === 'rect') return 2 * (Math.abs(Number(object.w || 0)) + Math.abs(Number(object.h || 0)));
    if (object.type === 'circle') return 2 * Math.PI * Math.abs(Number(object.r || 0));
    if (object.type === 'oval') {
      const a = Math.abs(Number(object.w || 0)) / 2, b = Math.abs(Number(object.h || 0)) / 2;
      if (!a || !b) return 0;
      return Math.PI * (3 * (a + b) - Math.sqrt((3 * a + b) * (a + 3 * b)));
    }
    if (object.type === 'poly' && polyCount(object) >= 2) {
      let perimeter = 0, n=polyCount(object);
      for (let i = 0; i < n; i++) {
        const [ax,ay]=polyXY(object,i),[bx,by]=polyXY(object,(i+1)%n);
        perimeter += Math.hypot(bx-ax,by-ay);
      }
      return perimeter;
    }
    return 0;
  }

  function shapeOf(object) {
    if (!object) return '?';
    if (object.type === 'circle') return 'Circle';
    if (object.type === 'oval') return 'Oval';
    if (object.type === 'rect') return 'Rectangle';
    if (object.type === 'poly') return 'Polygon';
    if (object.type === 'line') return 'Trace/Slot';
    return String(object.type || '?');
  }

  function dcodeOf(object) {
    return String(object?.dcode || object?.tool || object?.aperture || object?.diameter || '?');
  }

  function signature() {
    if (!isProject()) return '';
    return `${project.projectId || ''}|${activeWorkspace || ''}|${project.layers.map(layer => `${layer.id}:${layer.objects?.length || 0}:${Number(layer.geometryRevision) || 0}:${layer.visible ? 1 : 0}`).join('|')}`;
  }

  function quant(value, digits = 4) { return Number(value || 0).toFixed(digits); }
  function objectHash(object) {
    const pol = object.pol || 'dark', d = dcodeOf(object);
    if (object.type === 'line') return `line|${quant(object.x1)}|${quant(object.y1)}|${quant(object.x2)}|${quant(object.y2)}|${quant(object.w)}|${d}|${pol}`;
    if (object.type === 'rect') return `rect|${quant(object.x)}|${quant(object.y)}|${quant(object.w)}|${quant(object.h)}|${d}|${pol}`;
    if (object.type === 'circle') return `circle|${quant(object.x)}|${quant(object.y)}|${quant(object.r)}|${d}|${pol}`;
    if (object.type === 'oval') return `oval|${quant(object.x)}|${quant(object.y)}|${quant(object.w)}|${quant(object.h)}|${d}|${pol}`;
    if (object.type === 'poly') { let body=''; for(let i=0,n=polyCount(object);i<n;i++){const [x,y]=polyXY(object,i);body+=`${i?';':''}${quant(x)}:${quant(y)}`;} return `poly|${body}|${d}|${pol}`; }
    return `${object.type || '?'}|${JSON.stringify(object)}`;
  }

  function layerAnalysis(layer) {
    const objects = layer.objects || [], types = {}, shapes = {}, dcodes = {}, polarity = { dark: 0, clear: 0 };
    let area = 0, minFeature = Infinity;
    for (const object of objects) {
      const type = String(object.type || '?'); types[type] = (types[type] || 0) + 1;
      const shape = shapeOf(object); shapes[shape] = (shapes[shape] || 0) + 1;
      const d = dcodeOf(object); dcodes[d] = (dcodes[d] || 0) + 1;
      const pol = object.pol === 'clear' ? 'clear' : 'dark'; polarity[pol] += 1;
      const objectArea = areaOf(object); area += pol === 'clear' ? -objectArea : objectArea;
      const s = sizeOf(object); if (s.min > 0) minFeature = Math.min(minFeature, s.min);
      if (object.type === 'line' && Number(object.w) > 0) minFeature = Math.min(minFeature, Number(object.w));
    }
    const b = typeof layerBounds === 'function' ? layerBounds(layer) : objects.map(boundsOf).filter(Boolean).reduce((acc, bnd) => acc ? ({ minX: Math.min(acc.minX, bnd.minX), minY: Math.min(acc.minY, bnd.minY), maxX: Math.max(acc.maxX, bnd.maxX), maxY: Math.max(acc.maxY, bnd.maxY) }) : { ...bnd }, null);
    return { id: layer.id, name: layer.name, kind: layer.kind, visible: !!layer.visible, count: objects.length, types, shapes, dcodes, polarity, area: Math.max(0, area), minFeature: Number.isFinite(minFeature) ? minFeature : 0, bounds: b };
  }

  function drillAnalysis(layers) {
    const drillLayers = layers.filter(layer => {
      const kind=String(layer?.kind||'').toLowerCase(),name=String(layer?.name||'').toLowerCase();
      if(kind==='drill')return true;
      if(kind&&kind!=='unknown')return false;
      const helper=/(drill|hole)[ _.-]*(map|drawing|legend|chart)|(?:map|drawing|legend|chart)[ _.-]*(drill|hole)|tool[ _.-]*(table|legend)|fabrication[ _.-]*drawing/.test(name);
      return !helper&&/drill|xln|drl|ncdrill|pth|npth/.test(name);
    });
    const groups = new Map(); let holes = 0, slots = 0;
    for (const layer of drillLayers) {
      for (const object of layer.objects || []) {
        const size = sizeOf(object);
        const slot = object.type === 'line' || object.type === 'oval' || (size.max > size.min * 1.2);
        if (slot) slots += 1; else holes += 1;
        const label = slot ? `${fmt(size.w, 3)} × ${fmt(size.h, 3)} mm slot` : `Ø ${fmt((size.w + size.h) / 2, 3)} mm`;
        const key = `${slot ? 'S' : 'H'}|${quant(size.w, 3)}|${quant(size.h, 3)}`;
        const row = groups.get(key) || { label, count: 0, slot, w: size.w, h: size.h, layers: new Set() };
        row.count += 1; row.layers.add(layer.name); groups.set(key, row);
      }
    }
    return { layerCount: drillLayers.length, holes, slots, total: holes + slots, distribution: [...groups.values()].map(row => ({ ...row, layers: [...row.layers] })).sort((a, b) => b.count - a.count) };
  }

  function apertureAnalysis(layers) {
    const groups = new Map();
    for (const layer of layers) {
      for (const object of layer.objects || []) {
        const dcode = dcodeOf(object), shape = shapeOf(object), size = sizeOf(object);
        const key = `${layer.id}|${dcode}|${shape}|${quant(size.w, 4)}|${quant(size.h, 4)}`;
        const row = groups.get(key) || { layerId: layer.id, layerName: layer.name, dcode, shape, w: size.w, h: size.h, count: 0, area: 0 };
        row.count += 1; row.area += areaOf(object); groups.set(key, row);
      }
    }
    return [...groups.values()].sort((a, b) => b.count - a.count);
  }

  function outlineAnalysis(layers) {
    const candidates = layers.filter(layer => layer.kind === 'outline' || /outline|profile|gko|edge|rout|route|mill|cevre|çevre|contour|board[_ -]?(?:edge|outline|cut)/i.test(layer.name || ''));
    if (!candidates.length) return { status: 'warning', message: 'Outline / GKO layer bulunamadı.', layers: [], openEndpoints: 0, segments: 0 };
    let segments = 0; const endpoints = new Map();
    const addPoint = (x, y) => { const key = `${quant(x, 3)},${quant(y, 3)}`; endpoints.set(key, (endpoints.get(key) || 0) + 1); };
    for (const layer of candidates) for (const object of layer.objects || []) {
      if (object.type === 'line') { segments += 1; addPoint(object.x1, object.y1); addPoint(object.x2, object.y2); }
      else if (object.type === 'poly' && polyCount(object) > 1) {
        const n=polyCount(object); segments += n; for (let i = 0; i < n - 1; i++) { const [ax,ay]=polyXY(object,i),[bx,by]=polyXY(object,i+1); addPoint(ax,ay); addPoint(bx,by); }
      }
    }
    const openEndpoints = [...endpoints.values()].filter(count => count % 2 === 1).length;
    const bounds = candidates.map(layer => typeof layerBounds === 'function' ? layerBounds(layer) : null).filter(Boolean).reduce((acc,b)=>acc?({minX:Math.min(acc.minX,b.minX),minY:Math.min(acc.minY,b.minY),maxX:Math.max(acc.maxX,b.maxX),maxY:Math.max(acc.maxY,b.maxY)}):({...b}),null);
    return { status: openEndpoints ? 'warning' : 'pass', message: openEndpoints ? `${openEndpoints} eşleşmemiş uç noktası bulundu; açık kontur olabilir.` : 'Line endpoint kontrolünde açık kontur işareti bulunmadı.', layers: candidates.map(layer => layer.name), openEndpoints, segments, bounds };
  }

  function duplicateAnalysis(layers) {
    let duplicateObjects = 0; const rows = [];
    for (const layer of layers) {
      const map = new Map();
      for (const object of layer.objects || []) { const key = objectHash(object); map.set(key, (map.get(key) || 0) + 1); }
      const duplicates = [...map.values()].filter(count => count > 1).map(count => count - 1).reduce((sum, count) => sum + count, 0);
      duplicateObjects += duplicates;
      if (duplicates) rows.push({ layer: layer.name, duplicates, groups: [...map.values()].filter(count => count > 1).length });
    }
    return { duplicateObjects, layers: rows.sort((a, b) => b.duplicates - a.duplicates) };
  }

  function smallFeatureAnalysis(layers) {
    const thresholds = { critical: 0.05, warning: 0.10 }, rows = [];
    let critical = 0, warning = 0, minimum = Infinity;
    for (const layer of layers) {
      let layerCritical = 0, layerWarning = 0, layerMin = Infinity;
      for (const object of layer.objects || []) {
        let value = sizeOf(object).min;
        if (object.type === 'line' && Number(object.w) > 0) value = Number(object.w);
        if (!(value > 0)) continue;
        minimum = Math.min(minimum, value); layerMin = Math.min(layerMin, value);
        if (value < thresholds.critical) { critical += 1; layerCritical += 1; }
        else if (value < thresholds.warning) { warning += 1; layerWarning += 1; }
      }
      if (layerCritical || layerWarning) rows.push({ layer: layer.name, critical: layerCritical, warning: layerWarning, minimum: layerMin });
    }
    return { thresholds, critical, warning, minimum: Number.isFinite(minimum) ? minimum : 0, layers: rows.sort((a, b) => (b.critical + b.warning) - (a.critical + a.warning)) };
  }

  function stencilAnalysis(layers) {
    const objects = layers.flatMap(layer => (layer.objects || []).map(object => ({ object, layer })));
    const apertures = objects.filter(entry => ['rect', 'circle', 'oval', 'poly'].includes(entry.object.type));
    const shapes = {}, sizes = [], areas = [], releaseGroupMap = new Map(); let totalArea = 0;
    const profile = window.ArdenixStencilEngineeringProfile?.() || {};
    const thickness = Number(profile.thicknessUm) > 0 ? Number(profile.thicknessUm) / 1000 : 0;
    let areaRatioWarnings = 0, aspectWarnings = 0, minAreaRatio = Infinity, minAspect = Infinity;
    for (const { object } of apertures) {
      const shape = shapeOf(object); shapes[shape] = (shapes[shape] || 0) + 1;
      const size = sizeOf(object), area = areaOf(object), perimeter = perimeterOf(object);
      sizes.push(size.min); areas.push(area); totalArea += object.pol === 'clear' ? -area : area;
      if (thickness > 0 && area > 0 && perimeter > 0) {
        const ar = area / (perimeter * thickness), aspect = size.min / thickness;
        minAreaRatio = Math.min(minAreaRatio, ar); minAspect = Math.min(minAspect, aspect);
        if (ar < Number(profile.minAreaRatio || 0.66)) areaRatioWarnings += 1;
        if (aspect < 1.5) aspectWarnings += 1;
        if (object.pol !== 'clear') {
          const key = `${shape}|${size.w.toFixed(3)}|${size.h.toFixed(3)}`;
          const group = releaseGroupMap.get(key) || { shape, widthMm:size.w, heightMm:size.h, count:0, minAreaRatio:Infinity, minAspect:Infinity, maxThicknessUm:Infinity };
          group.count += 1; group.minAreaRatio = Math.min(group.minAreaRatio, ar); group.minAspect = Math.min(group.minAspect, aspect);
          group.maxThicknessUm = Math.min(group.maxThicknessUm, area / (perimeter * Number(profile.minAreaRatio || 0.66)) * 1000);
          releaseGroupMap.set(key, group);
        }
      }
    }
    sizes.sort((a, b) => a - b); areas.sort((a, b) => a - b);
    const median = values => values.length ? values[Math.floor(values.length / 2)] : 0;
    const modified = window.ArdenixStencilEditor?.modified?.() || [];
    const validation = window.ArdenixStencilReview?.state?.().validation || null;
    const reduction = modified.filter(item => String(item.action || '').toLowerCase().startsWith('reduction'));
    const windows = modified.filter(item => String(item.action || '').toLowerCase().startsWith('window'));
    const releaseGroups = [...releaseGroupMap.values()].map(group => ({ ...group, status:group.minAreaRatio < Number(profile.minAreaRatio || 0.66) || group.minAspect < 1.5 ? 'warning' : 'pass' })).sort((a,b) => (a.status === b.status ? b.count - a.count : a.status === 'warning' ? -1 : 1)).slice(0, 20);
    const manufacturability = [];
    if (!thickness) manufacturability.push({ level:'info', title:'Elek kalınlığı gerekli', text:'Aperture/D-Code tablosu CAM envanteridir. Pasta release için Area Ratio ve Aspect Ratio yorumu üretmek üzere elek kalınlığını girin.' });
    else {
      const limit = Number(profile.minAreaRatio || 0.66), risky = releaseGroups.filter(group => group.status === 'warning');
      manufacturability.push({ level:risky.length ? 'warning' : 'pass', title:`${fmt(thickness * 1000,0)} µm elek üretilebilirlik özeti`, text:risky.length ? `${risky.length} baskın aperture grubunda area/aspect ratio kontrolü gerekiyor.` : `Hesaplanabilen koyu aperture grupları seçilen ${fmt(limit,2)} area-ratio ve 1,50 aspect-ratio ön kontrol limitlerini karşılıyor.` });
      for (const group of releaseGroups.slice(0, 8)) {
        const sizeText = `${fmt(group.widthMm)} × ${fmt(group.heightMm)} mm`;
        if (group.status === 'pass') manufacturability.push({ level:'pass', title:`${group.count.toLocaleString('tr-TR')} × ${group.shape} ${sizeText}`, text:`Area Ratio ${fmt(group.minAreaRatio,2)}, Aspect Ratio ${fmt(group.minAspect,2)}. ${fmt(thickness * 1000,0)} µm elek için geometrik pasta release ön kontrolü uygundur.` });
        else manufacturability.push({ level:'warning', title:`${group.count.toLocaleString('tr-TR')} × ${group.shape} ${sizeText}`, text:`Area Ratio ${fmt(group.minAreaRatio,2)}, Aspect Ratio ${fmt(group.minAspect,2)}. Aynı geometri için teorik elek kalınlığı üst sınırı yaklaşık ${fmt(group.maxThicknessUm,0)} µm; açıklığı büyütme veya daha ince elek proses tarafından değerlendirilmelidir.` });
      }
      manufacturability.push({ level:'info', title:'PCB pad → elek ölçüsü önerisi', text:'Bu Viewer ekranı yalnız elek geometrisini doğrular. Örneğin 1,50 × 1,50 mm PCB paste padine karşı 1,40 × 1,40 mm elek açıklığının yeterliliğini; PCB Paste dosyasını Stencil Compare içinde eşleştirerek ölçü, alan küçültmesi, hizalama ve area ratio birlikte doğrulayın.' });
    }
    return {
      apertureCount: apertures.length, shapes, totalArea: Math.max(0, totalArea), minSize: sizes[0] || 0, medianSize: median(sizes), maxSize: sizes.at(-1) || 0,
      minArea: areas[0] || 0, medianArea: median(areas), maxArea: areas.at(-1) || 0,
      thickness, profile, areaRatioWarnings, aspectWarnings,
      minAreaRatio: Number.isFinite(minAreaRatio) ? minAreaRatio : null, minAspect: Number.isFinite(minAspect) ? minAspect : null,
      modified, validation, reductionCount: reduction.length, windowCount: windows.length,
      windowCells: windows.reduce((sum, item) => sum + (item.current?.length || 0), 0), releaseGroups, manufacturability
    };
  }

  function buildAnalysis(force = false) {
    if (!isProject()) return null;
    const key = signature(); if (!force && state.cache && state.cacheKey === key) return state.cache;
    const started = performance.now(), layers = project.layers || [], layerRows = layers.map(layerAnalysis);
    const summary = project.summary || {}, outline = outlineAnalysis(layers), boardBounds = outline.bounds || summary.boardBounds || null;
    const boardWidth = boardBounds ? Math.max(0, boardBounds.maxX - boardBounds.minX) : 0, boardHeight = boardBounds ? Math.max(0, boardBounds.maxY - boardBounds.minY) : 0;
    const boardArea = boardWidth * boardHeight;
    const analysis = {
      version: VERSION, generatedAt: new Date().toISOString(), project: projectName(), workspace: activeWorkspace || 'viewer',
      summary: { layers: layers.length, objects: Number(summary.objectCount) || layers.reduce((sum, layer) => sum + (layer.objects?.length || 0), 0), visibleLayers: layers.filter(layer => layer.visible).length, visibleObjects: layers.filter(layer => layer.visible).reduce((sum, layer) => sum + (layer.objects?.length || 0), 0), width: boardWidth, height: boardHeight, boardArea, boundsSource: boardBounds ? 'outline_gko' : 'none' },
      layers: layerRows,
      drills: drillAnalysis(layers), apertures: apertureAnalysis(layers), outline, duplicates: duplicateAnalysis(layers), smallFeatures: smallFeatureAnalysis(layers),
      stencil: isStencil() ? stencilAnalysis(layers) : null
    };
    analysis.elapsedMs = performance.now() - started;
    state.cacheKey = key; state.cache = analysis; return analysis;
  }

  function objectMapText(map) { return Object.entries(map || {}).sort((a, b) => b[1] - a[1]).map(([key, value]) => `${key}: ${Number(value).toLocaleString('tr-TR')}`).join(' · ') || '-'; }
  function statusBadge(status, text) { return `<span class="analyzeStatus ${status}">${escHtml(text)}</span>`; }
  function cards(items) { return `<div class="analyzeCards">${items.map(item => `<div class="analyzeCard"><b>${escHtml(item.value)}</b><span>${escHtml(item.label)}</span>${item.note ? `<small>${escHtml(item.note)}</small>` : ''}</div>`).join('')}</div>`; }
  function table(headers, rows, empty = 'Veri yok.') { return `<div class="analyzeTableWrap"><table class="analyzeTable"><thead><tr>${headers.map(header => `<th>${escHtml(header)}</th>`).join('')}</tr></thead><tbody>${rows.length ? rows.join('') : `<tr><td colspan="${headers.length}">${escHtml(empty)}</td></tr>`}</tbody></table></div>`; }

  function overviewHtml(a) {
    return `${cards([
      { label:'Board Size', value:a.summary.boundsSource==='outline_gko'?`${fmt(a.summary.width)} × ${fmt(a.summary.height)} mm`:'Belirlenemedi', note:a.summary.boundsSource==='outline_gko'?`${fmt(a.summary.boardArea, 1)} mm² · Outline/GKO`:'Outline/GKO katmanı gerekli' },
      { label:'Layers', value:String(a.summary.layers), note:`${a.summary.visibleLayers} görünür` },
      { label:'Objects', value:a.summary.objects.toLocaleString('tr-TR'), note:`${a.summary.visibleObjects.toLocaleString('tr-TR')} görünür` },
      { label:'Drill / Slot', value:a.drills.total.toLocaleString('tr-TR'), note:`${a.drills.holes} delik · ${a.drills.slots} slot` },
      { label:'Outline', value:a.outline.status === 'pass' ? 'OK' : 'CHECK', note:a.outline.message },
      { label:'Duplicate', value:a.duplicates.duplicateObjects.toLocaleString('tr-TR'), note:'Aynı layer içinde geometrik tekrar' },
      { label:'Min Feature', value:`${fmt(a.smallFeatures.minimum)} mm`, note:`${a.smallFeatures.critical} kritik · ${a.smallFeatures.warning} uyarı` },
      { label:'Analysis Time', value:`${fmt(a.elapsedMs, 1)} ms`, note:'Yerel tarayıcı hesabı' }
    ])}<div class="analyzeNotice"><b>Mühendislik ön kontrolü</b><span>Bu analizler Gerber/stencil verisindeki geometrik bilgileri özetler. Üretici CAM doğrulamasının ve proses onayının yerine geçmez.</span></div>`;
  }

  function layersHtml(a) {
    const rows = a.layers.map((layer, index) => `<tr><td>${index + 1}</td><td><b>${escHtml(layer.name)}</b><small>${escHtml(layer.kind || '-')}</small></td><td>${layer.visible ? 'Açık' : 'Gizli'}</td><td>${layer.count.toLocaleString('tr-TR')}</td><td>${escHtml(objectMapText(layer.types))}</td><td>${fmt(layer.minFeature)}</td><td>${fmt(layer.area, 2)}</td></tr>`);
    return `${cards([{label:'Layer Count',value:String(a.layers.length)},{label:'Visible',value:String(a.summary.visibleLayers)},{label:'Objects',value:a.summary.objects.toLocaleString('tr-TR')},{label:'Visible Objects',value:a.summary.visibleObjects.toLocaleString('tr-TR')}])}${table(['#','Layer','State','Objects','Object Types','Min Feature mm','Approx. Area mm²'], rows)}`;
  }

  function drillsHtml(a) {
    const rows = a.drills.distribution.map((row, index) => `<tr><td>${index + 1}</td><td>${escHtml(row.label)}</td><td>${row.slot ? 'Slot' : 'Hole'}</td><td>${row.count.toLocaleString('tr-TR')}</td><td>${escHtml(row.layers.join(', '))}</td></tr>`);
    return `${cards([{label:'Drill Layers',value:String(a.drills.layerCount)},{label:'Round Holes',value:a.drills.holes.toLocaleString('tr-TR')},{label:'Slots / Oblong',value:a.drills.slots.toLocaleString('tr-TR')},{label:'Total',value:a.drills.total.toLocaleString('tr-TR')}])}${table(['#','Size','Type','Count','Layers'], rows, 'Drill geometrisi bulunamadı.')}`;
  }

  function aperturesHtml(a) {
    const rows = a.apertures.slice(0, 1000).map((row, index) => `<tr data-analyze-dcode="${escHtml(row.dcode)}" data-analyze-layer="${escHtml(row.layerId)}"><td>${index + 1}</td><td>${escHtml(row.layerName)}</td><td><button class="analyzeLink" data-analyze-filter-layer="${escHtml(row.layerId)}" data-analyze-filter-dcode="${escHtml(row.dcode)}">${escHtml(row.dcode)}</button></td><td>${escHtml(row.shape)}</td><td>${fmt(row.w)} × ${fmt(row.h)}</td><td>${row.count.toLocaleString('tr-TR')}</td><td>${fmt(row.area, 2)}</td></tr>`);
    return `${cards([{label:'Aperture Groups',value:a.apertures.length.toLocaleString('tr-TR')},{label:'Shown',value:Math.min(1000,a.apertures.length).toLocaleString('tr-TR')},{label:'Total Objects',value:a.summary.objects.toLocaleString('tr-TR')}])}<div class="analyzeNotice"><b>Bu tablo ne işe yarar?</b><span>D-Code / Tool tablosu CAM denetimi, parser doğrulaması, kullanılan çizim araçlarını sayma ve seçilen D-code'u çalışma alanında filtreleme içindir. Trace/Slot satırları tekil pasta açıklığı değildir. Üretilebilirlik kararı gerçek rect/circle/oval/polygon açıklıklarından Stencil sekmesinde; PCB pad → elek ölçü kararı ise Stencil Compare içinde üretilir.</span></div>${table(['#','Layer','D-Code / Tool','Shape','Size mm','Count','Area mm²'], rows)}${a.apertures.length > 1000 ? '<div class="analyzeNotice">İlk 1000 aperture grubu gösteriliyor.</div>' : ''}`;
  }

  function validationHtml(a) {
    const duplicateRows = a.duplicates.layers.map(row => `<tr><td>${escHtml(row.layer)}</td><td>${row.duplicates.toLocaleString('tr-TR')}</td><td>${row.groups.toLocaleString('tr-TR')}</td></tr>`);
    const smallRows = a.smallFeatures.layers.map(row => `<tr><td>${escHtml(row.layer)}</td><td>${row.critical.toLocaleString('tr-TR')}</td><td>${row.warning.toLocaleString('tr-TR')}</td><td>${fmt(row.minimum)}</td></tr>`);
    return `<div class="analyzeValidationGrid"><section><h3>Outline Validation ${statusBadge(a.outline.status, a.outline.status === 'pass' ? 'PASS' : 'CHECK')}</h3><p>${escHtml(a.outline.message)}</p><dl><div><dt>Layers</dt><dd>${escHtml(a.outline.layers.join(', ') || '-')}</dd></div><div><dt>Segments</dt><dd>${a.outline.segments.toLocaleString('tr-TR')}</dd></div><div><dt>Open Endpoints</dt><dd>${a.outline.openEndpoints.toLocaleString('tr-TR')}</dd></div></dl></section><section><h3>Small Feature Detection</h3><p>&lt; 0,050 mm kritik; 0,050–0,100 mm uyarı olarak sınıflandırılır. Bu limitler kullanıcı ön kontrolüdür.</p>${cards([{label:'Critical',value:a.smallFeatures.critical.toLocaleString('tr-TR')},{label:'Warning',value:a.smallFeatures.warning.toLocaleString('tr-TR')},{label:'Minimum',value:`${fmt(a.smallFeatures.minimum)} mm`}])}</section></div><h3>Duplicate Geometry</h3>${table(['Layer','Duplicate Objects','Duplicate Groups'], duplicateRows, 'Aynı layer içinde birebir tekrar geometri bulunmadı.')}<h3>Small Feature Layers</h3>${table(['Layer','Critical','Warning','Minimum mm'], smallRows, '0,100 mm altında feature bulunmadı.')}`;
  }

  function stencilHtml(a) {
    const s = a.stencil;
    if (!s) return '<div class="analyzeEmpty"><b>Stencil analizi yalnız Stencil Viewer içinde kullanılabilir.</b><span>Stencil / Elek dosyasını Stencil Viewer komutuyla aç.</span></div>';
    const validation = s.validation;
    const modifiedRows = s.modified.slice(0, 500).map((item, index) => `<tr><td>${index + 1}</td><td>${escHtml(item.layer?.name || '-')}</td><td>${escHtml(item.action || 'Change')}</td><td>${escHtml(item.detail || '-')}</td><td>${item.current?.length || 0}</td></tr>`);
    const thicknessNote = s.thickness ? `${fmt(s.thickness * 1000,0)} µm` : 'Elek kalınlığı girilmedi';
    const advice = (s.manufacturability || []).map(item => `<div class="analyzeNotice ${escHtml(item.level)}"><b>${escHtml(item.title)}</b><span>${escHtml(item.text)}</span></div>`).join('');
    const releaseRows = (s.releaseGroups || []).map((group,index) => `<tr><td>${index + 1}</td><td>${escHtml(group.shape)}</td><td>${fmt(group.widthMm)} × ${fmt(group.heightMm)}</td><td>${group.count.toLocaleString('tr-TR')}</td><td>${fmt(group.minAreaRatio,2)}</td><td>${fmt(group.minAspect,2)}</td><td>${statusBadge(group.status,group.status === 'pass' ? 'UYGUN' : 'KONTROL')}</td></tr>`);
    return `${cards([
      {label:'Apertures',value:s.apertureCount.toLocaleString('tr-TR'),note:objectMapText(s.shapes)},
      {label:'Paste Open Area',value:`${fmt(s.totalArea,1)} mm²`,note:`Board bounds coverage ${a.summary.boardArea > 0 ? pct(s.totalArea / a.summary.boardArea * 100) : '-'}`},
      {label:'Min / Median Size',value:`${fmt(s.minSize)} / ${fmt(s.medianSize)} mm`,note:`Max ${fmt(s.maxSize)} mm`},
      {label:'Thickness',value:thicknessNote,note:s.profile?.verified ? 'Kullanıcı doğruladı' : 'Doğrulanmamış / varsayım yapılmaz'},
      {label:'Area Ratio Warnings',value:s.thickness ? s.areaRatioWarnings.toLocaleString('tr-TR') : '-',note:s.thickness ? `Min ${fmt(s.minAreaRatio,3)} · limit ${fmt(s.profile?.minAreaRatio || 0.66,2)}` : 'Kalınlık girilince hesaplanır'},
      {label:'Aspect Warnings',value:s.thickness ? s.aspectWarnings.toLocaleString('tr-TR') : '-',note:s.thickness ? `Min ${fmt(s.minAspect,3)} · ön kontrol 1,50` : 'Kalınlık girilince hesaplanır'},
      {label:'Reduction',value:s.reductionCount.toLocaleString('tr-TR')},{label:'Window-Pane',value:s.windowCount.toLocaleString('tr-TR'),note:`${s.windowCells.toLocaleString('tr-TR')} pencere`}
    ])}<h3>Üretilebilirlik ve Doğrudan Öneriler</h3>${advice}${s.thickness ? `<h3>Area / Aspect Ratio Grupları</h3>${table(['#','Shape','Açıklık mm','Adet','Min AR','Min Aspect','Sonuç'],releaseRows,'Hesaplanabilir koyu aperture grubu yok.')}` : ''}${validation ? `<div class="analyzeNotice ${validation.overall}"><b>Stencil Validation: ${validation.evaluated === false ? 'DEĞERLENDİRİLMEDİ' : escHtml(String(validation.overall).toUpperCase())}</b><span>${validation.evaluated === false ? escHtml(validation.message || 'Düzenlenmiş aperture bulunmadığı için PASS/FAIL sonucu verilmedi.') : `${validation.counts?.error || 0} kritik · ${validation.counts?.warning || 0} uyarı · ${validation.counts?.pass || 0} uygun`}</span></div>` : '<div class="analyzeNotice"><b>Stencil Validation: DEĞERLENDİRİLMEDİ</b><span>Henüz stencil edit değişikliği yok veya validation çalışmadı; PASS/FAIL sonucu verilmedi.</span></div>'}<h3>Modified Apertures</h3>${table(['#','Layer','Action','Detail','Current Objects'], modifiedRows, 'Stencil değişikliği yok.')}`;
  }

  function sectionHtml(a, section) {
    if (section === 'layers' || section === 'objects') return layersHtml(a);
    if (section === 'drills') return drillsHtml(a);
    if (section === 'apertures') return aperturesHtml(a);
    if (section === 'validation' || section === 'outline' || section === 'duplicates' || section === 'small') return validationHtml(a);
    if (section === 'stencil' || section === 'stencil-stats' || section === 'stencil-ratio' || section === 'stencil-modified' || section === 'stencil-validation') return stencilHtml(a);
    return overviewHtml(a);
  }

  function ensureModal() {
    if ($('#analyzeModal')) return;
    document.body.insertAdjacentHTML('beforeend', `<div class="modalBackdrop" id="analyzeModal" aria-modal="true" role="dialog"><div class="analyzeModalCard"><header class="analyzeModalHead"><div><small>DEKA CAM ANALYZE</small><h2>Engineering Analysis Center</h2><p id="analyzeMeta">Project analysis</p></div><div class="analyzeHeadActions"><button class="btn" id="analyzeRefresh">Refresh</button><button class="btn" id="analyzeExportJson">JSON</button><button class="primary" id="analyzePrint">Full Report</button><button class="modalCloseX" id="analyzeClose" title="Close">×</button></div></header><div class="analyzeModalBody"><nav class="analyzeTabs"><button data-analyze-tab="overview">Overview</button><button data-analyze-tab="layers">Layers & Objects</button><button data-analyze-tab="drills">Drill</button><button data-analyze-tab="apertures">Aperture / D-Code</button><button data-analyze-tab="validation">Validation</button><button data-analyze-tab="stencil">Stencil</button></nav><main id="analyzeContent"></main></div><footer class="analyzeModalFoot"><span id="analyzeFootStatus">Ready</span><button class="btn" id="analyzeDone">Close</button></footer></div></div>`);
    $('#analyzeClose').onclick = close;
    $('#analyzeDone').onclick = close;
    $('#analyzeRefresh').onclick = () => { state.cacheKey = ''; render(true); };
    $('#analyzeExportJson').onclick = exportJson;
    $('#analyzePrint').onclick = openReportDialog;
    $$('.analyzeTabs [data-analyze-tab]').forEach(button => button.onclick = () => { state.section = button.dataset.analyzeTab; render(); });
    $('#analyzeContent').addEventListener('click', event => {
      const filter = event.target.closest('[data-analyze-filter-layer]');
      if (!filter) return;
      const layerId = filter.dataset.analyzeFilterLayer, dcode = filter.dataset.analyzeFilterDcode;
      close();
      if (typeof setDCodeFilter === 'function') setDCodeFilter(layerId, dcode);
    });
  }

  function normalizeSection(action) {
    const map = {
      'analyze-dashboard':'overview','analyze-board-dimensions':'overview','analyze-layer-statistics':'layers','analyze-object-count':'objects',
      'analyze-drill-summary':'drills','analyze-hole-distribution':'drills','analyze-aperture-table':'apertures',
      'analyze-outline-validation':'outline','analyze-duplicate-geometry':'duplicates','analyze-small-features':'small',
      'analyze-stencil-stats':'stencil-stats','analyze-stencil-paste-area':'stencil','analyze-stencil-ratio':'stencil-ratio','analyze-stencil-reduction':'stencil-modified','analyze-stencil-window':'stencil-modified','analyze-stencil-modified':'stencil-modified','analyze-stencil-validation':'stencil-validation','analyze-report':'overview'
    };
    return map[action] || 'overview';
  }

  function render(force = false) {
    ensureModal();
    if (!isProject()) { msg?.('Analyze için önce Gerber veya Stencil projesi aç.'); return false; }
    state.busy = true;
    const content = $('#analyzeContent'); if (content) content.innerHTML = '<div class="analyzeLoading">Analiz hesaplanıyor…</div>';
    requestAnimationFrame(() => {
      const a = buildAnalysis(force); state.busy = false;
      if (!a) return;
      $('#analyzeMeta').textContent = `${a.project} · ${a.summary.layers} layer · ${a.summary.objects.toLocaleString('tr-TR')} obje · V${VERSION}`;
      $$('.analyzeTabs [data-analyze-tab]').forEach(button => { button.classList.toggle('active', button.dataset.analyzeTab === (['objects'].includes(state.section) ? 'layers' : ['outline','duplicates','small'].includes(state.section) ? 'validation' : state.section.startsWith('stencil') ? 'stencil' : state.section)); button.disabled = button.dataset.analyzeTab === 'stencil' && !isStencil(); });
      content.innerHTML = sectionHtml(a, state.section);
      $('#analyzeFootStatus').textContent = `${fmt(a.elapsedMs, 1)} ms · ${new Date(a.generatedAt).toLocaleTimeString('tr-TR')}`;
    });
    return true;
  }

  function open(action = 'analyze-dashboard') {
    state.section = normalizeSection(action); ensureModal(); $('#analyzeModal').classList.add('show'); render(false); return true;
  }
  function close() { $('#analyzeModal')?.classList.remove('show'); }

  function reportDefaults() {
    return { scope:'full', language:'tr', company:'', preparedBy:'', reportNote:'', includeScreenshot:true };
  }

  function loadReportPrefs() {
    try { return { ...reportDefaults(), ...JSON.parse(localStorage.getItem(REPORT_PREF_KEY) || '{}') }; }
    catch (_) { return reportDefaults(); }
  }

  function saveReportPrefs(prefs) {
    try { localStorage.setItem(REPORT_PREF_KEY, JSON.stringify(prefs)); } catch (_) {}
    state.report = { ...prefs };
    return state.report;
  }

  function currentReportPrefs() { return state.report ? { ...state.report } : loadReportPrefs(); }

  function captureWorkspaceImage() {
    try {
      const source = document.querySelector('#cam');
      if (!source || !source.width || !source.height) return '';
      return source.toDataURL('image/png');
    } catch (_) { return ''; }
  }

  function engineeringNotes() {
    return Array.isArray(project?.engineeringNotes) ? project.engineeringNotes.map((note, index) => ({
      index:index + 1, id:note.id || '', title:note.title || `Engineering Note ${index + 1}`, text:note.text || '', severity:note.severity || 'info',
      color:note.color || '#38bdf8', x:Number(note.x) || 0, y:Number(note.y) || 0, linkedPadCount:[...new Set(note.linkedOriginIds || [])].length
    })) : [];
  }

  function buildFindings(a) {
    const findings = [];
    const add = (severity, category, title, detail, extra={}) => findings.push({ id:`AN-${String(findings.length + 1).padStart(3,'0')}`, severity, category, title, detail, ...extra });
    if (a.outline.status !== 'pass') add('warning','Outline','Outline kontrolü gerekli',a.outline.message,{layers:a.outline.layers || []});
    for (const row of a.duplicates.layers || []) add('warning','Duplicate Geometry',`${row.layer}: ${row.duplicates} tekrar adayı`,`${row.groups} geometrik tekrar grubu bulundu.`,{layer:row.layer,count:row.duplicates});
    for (const row of a.smallFeatures.layers || []) {
      if (row.critical) add('critical','Small Feature',`${row.layer}: ${row.critical} kritik küçük feature`,`Minimum ${fmt(row.minimum)} mm; eşik ${fmt(a.smallFeatures.thresholds.critical)} mm.`,{layer:row.layer,count:row.critical});
      if (row.warning) add('warning','Small Feature',`${row.layer}: ${row.warning} küçük feature uyarısı`,`Minimum ${fmt(row.minimum)} mm; uyarı eşiği ${fmt(a.smallFeatures.thresholds.warning)} mm.`,{layer:row.layer,count:row.warning});
    }
    if (!a.drills.total) add('info','Drill','Drill verisi bulunamadı','Projede drill/slot geometrisi tespit edilmedi.');
    if (a.stencil) {
      if (!a.stencil.thickness) add('info','Stencil','Stencil kalınlığı girilmedi','Area Ratio ve Aspect Ratio üretim yorumu için kalınlık bilgisi gereklidir.');
      if (a.stencil.areaRatioWarnings) add('warning','Stencil Area Ratio',`${a.stencil.areaRatioWarnings} aperture area-ratio uyarısı`,`Minimum area ratio: ${a.stencil.minAreaRatio == null ? '-' : fmt(a.stencil.minAreaRatio,3)}.`);
      if (a.stencil.aspectWarnings) add('warning','Stencil Aspect Ratio',`${a.stencil.aspectWarnings} aperture aspect-ratio uyarısı`,`Minimum aspect ratio: ${a.stencil.minAspect == null ? '-' : fmt(a.stencil.minAspect,3)}.`);
      for (const item of (a.stencil.manufacturability || []).slice(0, 10)) add(item.level === 'pass' ? 'info' : item.level,'Stencil Üretilebilirlik',item.title,item.text);
      const validation = a.stencil.validation;
      if (validation?.overall === 'error') add('critical','Stencil Validation','Stencil validation kritik hata',validation.message || 'Kritik stencil doğrulama sonucu.');
      else if (validation?.overall === 'warning') add('warning','Stencil Validation','Stencil validation uyarısı',validation.message || 'Stencil doğrulama uyarısı.');
    }
    return findings;
  }

  function buildReportPayload(a, prefs=currentReportPrefs()) {
    const normalized = { ...reportDefaults(), ...prefs };
    const findings = buildFindings(a);
    const severity = findings.reduce((acc, f) => { acc[f.severity]=(acc[f.severity]||0)+1; return acc; }, {critical:0,warning:0,info:0});
    return {
      reportId:`AER-${Date.now().toString(36).toUpperCase()}`,
      version:VERSION, generatedAt:new Date().toISOString(), project:a.project, workspace:a.workspace,
      report:{ ...normalized, section:state.section }, analysis:a, findings, severity, notes:engineeringNotes(),
      workspaceImage:normalized.includeScreenshot ? captureWorkspaceImage() : ''
    };
  }

  function tr(locale, key) {
    const dict = {
      tr:{title:'Mühendislik Analiz Raporu',contents:'İçindekiler',summary:'Yönetici Özeti',project:'Proje',company:'Firma',prepared:'Hazırlayan',date:'Oluşturma',reportId:'Rapor ID',board:'Kart Ölçüsü',layers:'Katmanlar',objects:'Objeler',drill:'Drill / Slot',duplicates:'Tekrar Adayları',minimum:'Minimum Feature',outline:'Outline Doğrulama',layerStats:'Katman İstatistikleri',drillAnalysis:'Drill Analizi',aperture:'Aperture / D-Code Analizi',validation:'Geometri Doğrulama',stencil:'Stencil Analizi',findings:'Bulgular',notes:'Mühendislik Notları',screenshot:'Çalışma Alanı Görüntüsü',disclaimer:'Bu rapor Deka içi geometrik mühendislik ön kontrolüdür; üretici CAM/DFM ve proses onayının yerine geçmez.',none:'Veri yok.'},
      en:{title:'Engineering Analysis Report',contents:'Table of Contents',summary:'Executive Summary',project:'Project',company:'Company',prepared:'Prepared By',date:'Generated',reportId:'Report ID',board:'Board Size',layers:'Layers',objects:'Objects',drill:'Drill / Slot',duplicates:'Duplicate Candidates',minimum:'Minimum Feature',outline:'Outline Validation',layerStats:'Layer Statistics',drillAnalysis:'Drill Analysis',aperture:'Aperture / D-Code Analysis',validation:'Geometry Validation',stencil:'Stencil Analysis',findings:'Findings',notes:'Engineering Notes',screenshot:'Workspace Image',disclaimer:'This report is a Deka geometric engineering pre-check and does not replace manufacturer CAM/DFM or process approval.',none:'No data.'}
    };
    return (dict[locale] || dict.tr)[key] || key;
  }

  function reportStyles() {
    return `@page{size:A4 landscape;margin:10mm}*{box-sizing:border-box}body{font:11px Arial,sans-serif;color:#0f172a;margin:0;background:#fff}h1,h2,h3{margin:0 0 8px}h1{font-size:25px}h2{font-size:17px;border-bottom:2px solid #2563eb;padding-bottom:5px;margin-top:20px}h3{font-size:13px}.cover{min-height:170mm;display:flex;flex-direction:column;justify-content:center;padding:18mm;background:linear-gradient(145deg,#0f172a,#1e3a8a);color:#fff;page-break-after:always}.cover .brand{font-size:13px;letter-spacing:.18em;color:#93c5fd;font-weight:800}.cover h1{font-size:34px;margin:12px 0}.coverGrid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:22px}.coverGrid div{padding:10px;border:1px solid rgba(255,255,255,.28);border-radius:7px}.coverGrid span,.coverGrid b{display:block}.coverGrid span{font-size:9px;color:#bfdbfe;text-transform:uppercase}.page{page-break-before:always}.toc{columns:2;column-gap:24px}.toc div{break-inside:avoid;padding:5px 0;border-bottom:1px dotted #94a3b8}.cards{display:grid;grid-template-columns:repeat(6,1fr);gap:7px;margin:10px 0}.card{border:1px solid #cbd5e1;border-radius:7px;padding:8px;background:#f8fafc}.card b,.card span{display:block}.card b{font-size:16px;color:#1d4ed8}.card span{font-size:9px;color:#475569}.note{padding:9px;background:#eff6ff;border:1px solid #bfdbfe;border-radius:6px;margin:10px 0}.userNote{white-space:pre-wrap;padding:9px;border-left:4px solid #2563eb;background:#f8fafc;margin:8px 0}.photo{max-width:100%;max-height:145mm;object-fit:contain;background:#0b1118;border:1px solid #334155}.finding{display:grid;grid-template-columns:72px 120px 1fr;gap:8px;border-bottom:1px solid #e2e8f0;padding:7px 0}.sev{font-weight:800;text-transform:uppercase}.sev.critical{color:#b91c1c}.sev.warning{color:#b45309}.sev.info{color:#0369a1}table{width:100%;border-collapse:collapse;margin:8px 0 16px;font-size:9px}th,td{border:1px solid #cbd5e1;padding:4px 5px;text-align:left;vertical-align:top}th{background:#e2e8f0}.meta{color:#64748b}.pass{color:#15803d}.warning{color:#b45309}.critical{color:#b91c1c}.footer{margin-top:18px;color:#64748b;font-size:8px}@media print{.noPrint{display:none!important}.page{break-before:page}}`;
  }

  function tableHtml(headers, rows, empty) {
    return `<table><thead><tr>${headers.map(h=>`<th>${escHtml(h)}</th>`).join('')}</tr></thead><tbody>${rows.length?rows.join(''):`<tr><td colspan="${headers.length}">${escHtml(empty)}</td></tr>`}</tbody></table>`;
  }

  function reportHtml(payload) {
    const a=payload.analysis, p=payload.report, locale=p.language==='en'?'en':'tr', T=key=>tr(locale,key), scope=p.scope||'full';
    const currentSection = state.section==='overview' ? 'summary' : state.section==='objects' ? 'layers' : ['outline','duplicates','small'].includes(state.section) ? 'validation' : state.section.startsWith('stencil') ? 'stencil' : state.section;
    const include = name => scope==='full' || scope===name || (scope==='current' && name===currentSection) || (scope==='summary' && name==='summary') || (scope==='findings' && name==='findings');
    const cover = scope==='full' ? `<section class="cover"><div class="brand">DEKA CAM STUDIO · V${VERSION}</div><h1>${T('title')}</h1><p>${escHtml(a.project)}</p><div class="coverGrid"><div><span>${T('reportId')}</span><b>${escHtml(payload.reportId)}</b></div><div><span>${T('date')}</span><b>${new Date(payload.generatedAt).toLocaleString(locale==='tr'?'tr-TR':'en-US')}</b></div><div><span>${T('company')}</span><b>${escHtml(p.company||'-')}</b></div><div><span>${T('prepared')}</span><b>${escHtml(p.preparedBy||'-')}</b></div></div></section>` : '';
    const tocItems=[['summary',T('summary')],['layers',T('layerStats')],['drills',T('drillAnalysis')],['apertures',T('aperture')],['validation',T('validation')],['stencil',T('stencil')],['findings',T('findings')],['notes',T('notes')],['screenshot',T('screenshot')]].filter(([name])=>name!=='stencil'||a.stencil).map(([,label],i)=>`<div>${i+1}. ${escHtml(label)}</div>`).join('');
    const toc = scope==='full' ? `<section class="page"><h2>${T('contents')}</h2><div class="toc">${tocItems}</div></section>` : '';
    const summary = include('summary') ? `<section class="${scope==='full'?'page':''}"><h2>${T('summary')}</h2><div class="cards"><div class="card"><b>${fmt(a.summary.width)} × ${fmt(a.summary.height)}</b><span>${T('board')} mm</span></div><div class="card"><b>${a.summary.layers}</b><span>${T('layers')}</span></div><div class="card"><b>${a.summary.objects.toLocaleString(locale==='tr'?'tr-TR':'en-US')}</b><span>${T('objects')}</span></div><div class="card"><b>${a.drills.total}</b><span>${T('drill')}</span></div><div class="card"><b>${a.duplicates.duplicateObjects}</b><span>${T('duplicates')}</span></div><div class="card"><b>${fmt(a.smallFeatures.minimum)}</b><span>${T('minimum')} mm</span></div></div><div class="note">${T('disclaimer')}</div>${p.reportNote?`<div class="userNote"><b>${locale==='tr'?'Rapor Notu':'Report Note'}</b><br>${escHtml(p.reportNote)}</div>`:''}</section>`:'';
    const layerRows=a.layers.map((x,i)=>`<tr><td>${i+1}</td><td>${escHtml(x.name)}</td><td>${escHtml(x.kind||'-')}</td><td>${x.visible?'✓':'-'}</td><td>${x.count}</td><td>${fmt(x.minFeature)}</td><td>${fmt(x.area,2)}</td><td>${x.bounds?`${fmt(x.bounds.maxX-x.bounds.minX)} × ${fmt(x.bounds.maxY-x.bounds.minY)}`:'-'}</td></tr>`);
    const layers = include('layers') ? `<section class="${scope==='full'?'page':''}"><h2>${T('layerStats')}</h2>${tableHtml(['#','Layer','Kind','Visible','Objects','Min Feature mm','Approx. Area mm²','Bounds mm'],layerRows,T('none'))}</section>`:'';
    const drillRows=a.drills.distribution.map((x,i)=>`<tr><td>${i+1}</td><td>${escHtml(x.label)}</td><td>${x.slot?'Slot':'Hole'}</td><td>${x.count}</td><td>${escHtml(x.layers.join(', '))}</td></tr>`);
    const drills = include('drills') ? `<section class="${scope==='full'?'page':''}"><h2>${T('drillAnalysis')}</h2><p>Holes: <b>${a.drills.holes}</b> · Slots: <b>${a.drills.slots}</b> · Total: <b>${a.drills.total}</b></p>${tableHtml(['#','Size','Type','Count','Layers'],drillRows,T('none'))}</section>`:'';
    const apertureRows=a.apertures.map((x,i)=>`<tr><td>${i+1}</td><td>${escHtml(x.layerName)}</td><td>${escHtml(x.dcode)}</td><td>${escHtml(x.shape)}</td><td>${fmt(x.w)} × ${fmt(x.h)}</td><td>${x.count}</td><td>${fmt(x.area,2)}</td></tr>`);
    const apertures = include('apertures') ? `<section class="${scope==='full'?'page':''}"><h2>${T('aperture')}</h2><div class="note"><b>${locale==='tr'?'Aperture/D-Code kullanım amacı':'Purpose of Aperture/D-Code'}</b><br>${locale==='tr'?'Bu bölüm CAM tool envanteri ve parser denetimidir; Trace/Slot satırları tekil pasta açıklığı değildir. Üretilebilirlik yorumu Stencil Analizi, PCB pad → elek ölçü önerisi ise Stencil Compare eşleşmesi üzerinden üretilir.':'This section is a CAM tool inventory and parser audit; Trace/Slot rows are not individual paste openings. Manufacturability is evaluated in Stencil Analysis and PCB pad-to-stencil sizing in Stencil Compare.'}</div>${tableHtml(['#','Layer','D-Code','Shape','Size mm','Count','Area mm²'],apertureRows,T('none'))}</section>`:'';
    const duplicateRows=(a.duplicates.layers||[]).map((x,i)=>`<tr><td>${i+1}</td><td>${escHtml(x.layer)}</td><td>${x.duplicates}</td><td>${x.groups}</td></tr>`);
    const smallRows=(a.smallFeatures.layers||[]).map((x,i)=>`<tr><td>${i+1}</td><td>${escHtml(x.layer)}</td><td>${x.critical}</td><td>${x.warning}</td><td>${fmt(x.minimum)}</td></tr>`);
    const validation = include('validation') ? `<section class="${scope==='full'?'page':''}"><h2>${T('validation')}</h2><h3>${T('outline')}</h3><p class="${a.outline.status}">${escHtml(a.outline.message)}</p><h3>${T('duplicates')}</h3>${tableHtml(['#','Layer','Duplicate Objects','Groups'],duplicateRows,T('none'))}<h3>${T('minimum')}</h3>${tableHtml(['#','Layer','Critical','Warning','Minimum mm'],smallRows,T('none'))}</section>`:'';
    let stencil=''; if(a.stencil && include('stencil')){const shapeRows=Object.entries(a.stencil.shapes||{}).map(([k,v],i)=>`<tr><td>${i+1}</td><td>${escHtml(k)}</td><td>${v}</td></tr>`);const advice=(a.stencil.manufacturability||[]).map(item=>`<div class="finding"><span class="sev ${item.level==='pass'?'info':escHtml(item.level)}">${item.level==='pass'?'UYGUN':escHtml(item.level)}</span><b>${escHtml(item.title)}</b><div>${escHtml(item.text)}</div></div>`).join('');const releaseRows=(a.stencil.releaseGroups||[]).map((group,i)=>`<tr><td>${i+1}</td><td>${escHtml(group.shape)}</td><td>${fmt(group.widthMm)} × ${fmt(group.heightMm)}</td><td>${group.count}</td><td>${fmt(group.minAreaRatio,2)}</td><td>${fmt(group.minAspect,2)}</td><td>${group.status==='pass'?'UYGUN':'KONTROL'}</td></tr>`); stencil=`<section class="${scope==='full'?'page':''}"><h2>${T('stencil')}</h2><div class="cards"><div class="card"><b>${a.stencil.apertureCount}</b><span>Apertures</span></div><div class="card"><b>${fmt(a.stencil.totalArea,2)}</b><span>Open Area mm²</span></div><div class="card"><b>${a.stencil.reductionCount}</b><span>Reduction</span></div><div class="card"><b>${a.stencil.windowCount}</b><span>Window-Pane</span></div><div class="card"><b>${a.stencil.areaRatioWarnings}</b><span>Area Ratio Warning</span></div><div class="card"><b>${a.stencil.aspectWarnings}</b><span>Aspect Warning</span></div></div><h3>${locale==='tr'?'Üretilebilirlik Yorumu':'Manufacturability Assessment'}</h3>${advice}${a.stencil.thickness?tableHtml(['#','Shape','Açıklık mm','Adet','Min AR','Min Aspect','Sonuç'],releaseRows,T('none')):''}<h3>${locale==='tr'?'Şekil Dağılımı':'Shape Distribution'}</h3>${tableHtml(['#','Shape','Count'],shapeRows,T('none'))}</section>`;}
    const findingRows=payload.findings.map(f=>`<div class="finding"><span class="sev ${f.severity}">${escHtml(f.severity)}</span><b>${escHtml(f.category)}</b><div><b>${escHtml(f.title)}</b><br><span>${escHtml(f.detail)}</span></div></div>`).join('');
    const findings=include('findings')?`<section class="${scope==='full'?'page':''}"><h2>${T('findings')}</h2><div class="cards"><div class="card"><b>${payload.severity.critical||0}</b><span>Critical</span></div><div class="card"><b>${payload.severity.warning||0}</b><span>Warning</span></div><div class="card"><b>${payload.severity.info||0}</b><span>Info</span></div></div>${findingRows||`<p>${T('none')}</p>`}</section>`:'';
    const noteRows=payload.notes.map(n=>`<div class="userNote" style="border-left-color:${escHtml(n.color)}"><b>${n.index}. ${escHtml(n.title)}</b><br>${escHtml(n.text)}<br><span class="meta">${escHtml(n.severity)} · X ${fmt(n.x)} · Y ${fmt(n.y)} mm · ${n.linkedPadCount} linked pad</span></div>`).join('');
    const notes=include('notes')&&payload.notes.length?`<section class="${scope==='full'?'page':''}"><h2>${T('notes')}</h2>${noteRows}</section>`:'';
    const screenshot=include('screenshot')&&payload.workspaceImage?`<section class="${scope==='full'?'page':''}"><h2>${T('screenshot')}</h2><img class="photo" src="${payload.workspaceImage}" alt="Workspace"></section>`:'';
    return `<!doctype html><html lang="${locale}"><head><meta charset="utf-8"><title>Deka ${T('title')}</title><style>${reportStyles()}</style></head><body>${cover}${toc}${summary}${layers}${drills}${apertures}${validation}${stencil}${findings}${notes}${screenshot}<div class="footer">Deka CAM Studio V${VERSION} · ${escHtml(payload.reportId)} · ${new Date(payload.generatedAt).toLocaleString(locale==='tr'?'tr-TR':'en-US')}</div></body></html>`;
  }

  function ensureReportDialog() {
    if ($('#analyzeReportDialog')) return;
    document.body.insertAdjacentHTML('beforeend', `<div class="modalBackdrop" id="analyzeReportDialog" aria-modal="true" role="dialog"><div class="analyzeReportCard"><header><div><small>DEKA REPORT BUILDER</small><h2>Unified Engineering Report</h2><p>Tüm Analyze bölümlerini tek raporda birleştir.</p></div><button class="modalCloseX" id="analyzeReportClose">×</button></header><div class="analyzeReportForm"><label>Report Scope<select id="analyzeReportScope"><option value="full">Full Report — All Sections</option><option value="summary">Summary Only</option><option value="current">Current Section</option><option value="findings">Findings Only</option></select></label><label>Language<select id="analyzeReportLanguage"><option value="tr">Türkçe</option><option value="en">English</option></select></label><label>Company<input id="analyzeReportCompany" type="text" placeholder="Firma adı"></label><label>Prepared By<input id="analyzeReportPrepared" type="text" placeholder="Hazırlayan"></label><label class="wide">Report Note<textarea id="analyzeReportNote" rows="4" placeholder="Rapor kapağı ve özette görünecek not"></textarea></label><label class="check wide"><input id="analyzeReportScreenshot" type="checkbox"> Çalışma alanı ekran görüntüsünü ekle</label></div><footer><button class="btn" id="analyzeReportJson">JSON</button><button class="btn" id="analyzeReportHtml">HTML Kaydet</button><span></span><button class="primary" id="analyzeReportPrint">PDF / Yazdır</button><button class="btn" id="analyzeReportCancel">İptal</button></footer></div></div>`);
    $('#analyzeReportClose').onclick=closeReportDialog; $('#analyzeReportCancel').onclick=closeReportDialog;
    $('#analyzeReportJson').onclick=()=>exportUnifiedJson(readReportDialog());
    $('#analyzeReportHtml').onclick=()=>saveHtmlReport(readReportDialog());
    $('#analyzeReportPrint').onclick=()=>printReport(readReportDialog());
  }

  function fillReportDialog(prefs) {
    $('#analyzeReportScope').value=prefs.scope; $('#analyzeReportLanguage').value=prefs.language; $('#analyzeReportCompany').value=prefs.company||''; $('#analyzeReportPrepared').value=prefs.preparedBy||''; $('#analyzeReportNote').value=prefs.reportNote||''; $('#analyzeReportScreenshot').checked=!!prefs.includeScreenshot;
  }
  function readReportDialog(){return saveReportPrefs({scope:$('#analyzeReportScope').value,language:$('#analyzeReportLanguage').value,company:$('#analyzeReportCompany').value.trim(),preparedBy:$('#analyzeReportPrepared').value.trim(),reportNote:$('#analyzeReportNote').value.trim(),includeScreenshot:$('#analyzeReportScreenshot').checked});}
  function openReportDialog(){if(!window.ArdenixModules?.hasFeature?.('viewer.export')){window.ArdenixModules?.hasFeature?.('viewer.export','PDF analiz raporu');return}const a=buildAnalysis();if(!a)return;ensureReportDialog();fillReportDialog(currentReportPrefs());$('#analyzeReportDialog').classList.add('show');}
  function closeReportDialog(){$('#analyzeReportDialog')?.classList.remove('show');}

  function downloadBlob(name, content, type) { const blob=new Blob([content],{type}),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000); }
  function safeProjectFile(){return String(projectName()).replace(/[^a-z0-9_-]+/gi,'_');}

  function exportUnifiedJson(prefs=currentReportPrefs()) {
    const a=buildAnalysis(); if(!a)return; const payload=buildReportPayload(a,prefs);
    downloadBlob(`${safeProjectFile()}_engineering_analysis_v9820.json`,JSON.stringify(payload,null,2),'application/json'); msg?.('Birleşik Analyze JSON raporu oluşturuldu.');
  }
  function saveHtmlReport(prefs=currentReportPrefs()) {
    const a=buildAnalysis(); if(!a)return; const payload=buildReportPayload(a,prefs);
    downloadBlob(`${safeProjectFile()}_engineering_analysis_v9820.html`,reportHtml(payload),'text/html;charset=utf-8'); msg?.('Birleşik HTML analiz raporu oluşturuldu.');
  }
  function printReport(prefs=currentReportPrefs()) {
    if(!window.ArdenixModules?.hasFeature?.('viewer.export')){window.ArdenixModules?.hasFeature?.('viewer.export','PDF analiz raporu');return false}
    const a=buildAnalysis(); if(!a)return; const payload=buildReportPayload(a,prefs),popup=window.open('','_blank');
    if(!popup){msg?.('Rapor penceresi tarayıcı tarafından engellendi. Pop-up izni ver.');return;}
    popup.document.open();popup.document.write(reportHtml(payload));popup.document.close();popup.focus();setTimeout(()=>popup.print(),450);
  }

  function exportJson() { if(!window.ArdenixModules?.hasFeature?.('viewer.export')){window.ArdenixModules?.hasFeature?.('viewer.export','Analiz JSON dışa aktarma');return false}exportUnifiedJson(currentReportPrefs());return true }

  function handle(action) {
    if (!String(action || '').startsWith('analyze-')) return false;
    if (!isProject()) { msg?.('Analyze için önce Gerber veya Stencil projesi aç.'); return true; }
    if (String(action).startsWith('analyze-stencil-') && !isStencil()) { msg?.('Bu analiz yalnız Stencil Viewer içinde kullanılabilir.'); return true; }
    if (action === 'analyze-export-json') { exportJson(); return true; }
    if (action === 'analyze-report') { open(action); setTimeout(openReportDialog, 100); return true; }
    open(action); return true;
  }

  function updateUi() {
    const has = isProject(), stencil = isStencil();
    $$('#analyzeMenuRoot .menuItem[data-action]').forEach(item => {
      const needsStencil = item.dataset.analyzeScope === 'stencil';
      const disabled = !has || (needsStencil && !stencil);
      item.classList.toggle('contextDisabled', disabled); item.setAttribute('aria-disabled', disabled ? 'true' : 'false');
      item.title = disabled ? (!has ? 'Önce Gerber veya Stencil projesi aç.' : 'Yalnız Stencil Viewer içinde kullanılabilir.') : '';
    });
  }

  document.addEventListener('ardenix-stencil-modified', () => { state.cacheKey = ''; updateUi(); });
  document.addEventListener('ardenix-workspace-changed', () => { state.cacheKey = ''; updateUi(); });
  new MutationObserver(updateUi).observe(document.body, { attributes:true, attributeFilter:['data-workspace-context'] });
  setTimeout(updateUi, 0);

  window.ArdenixAnalyze = { handle, open, close, render, updateUi, build: force => buildAnalysis(!!force), buildReport: prefs => { const data=buildAnalysis(false); return data ? buildReportPayload(data,prefs||currentReportPrefs()) : null; }, reportHtml: prefs => { const data=buildAnalysis(false); return data ? reportHtml(buildReportPayload(data,prefs||currentReportPrefs())) : ''; }, openReport:openReportDialog, state: () => ({ section:state.section, cacheKey:state.cacheKey, busy:state.busy, report:currentReportPrefs() }) };
})();
