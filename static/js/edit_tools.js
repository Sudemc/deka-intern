/* Ardenix CAM Studio V9.8.16 — Edit Command Center
 * Viewer-safe project operations only. No Gerber primitive editing.
 */
(() => {
  'use strict';

  const EDIT_VERSION = '10.6.32';
  const MAX_HISTORY = 40;
  const editUndoStack = [];
  const editRedoStack = [];
  const editLayerDefaults = new Map();
  let editApplyingHistory = false;
  let editLastRepeat = null;
  let editLastRepeatLabel = '';
  let editLastCursor = null;
  let editCopyCursor = null;
  let editCopyToastTimer = null;
  let editNotePlacementMode = false;
  let editNoteDraftPoint = null;
  let editNoteEditingId = null;
  let editHoveredNoteId = null;
  let editFocusedNoteId = null;
  let editNoteDraftLinkedOrigins = [];
  let editNotePulseUntil = 0;
  let editNotePulseRaf = 0;
  let editOriginBoundsCache = { signature: '', map: new Map() };
  let editNoteHitRegions = [];
  let editSourcePropertiesGroupId = null;
  let editMeasurementId = null;
  let editCanvasDimensionBefore = null;

  const clone = value => value == null ? value : JSON.parse(JSON.stringify(value));
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const currentNotes = () => {
    if (!project) return [];
    if (!Array.isArray(project.engineeringNotes)) project.engineeringNotes = [];
    return project.engineeringNotes;
  };
  const sourceForActiveLayer = () => {
    if (!project) return null;
    ensureProjectSourceGroups(project);
    const activeLayer = layer(active) || project.layers?.[0];
    return sourceGroupById(activeLayer?.sourceGroupId) || project.sourceGroups?.[0] || null;
  };
  const sourceObjectCount = id => sourceGroupLayers(id).reduce((n, l) => n + (Number(l.objectCount) || l.objects?.length || 0), 0);

  function ensureLayerDefaults() {
    if (!project?.layers) return;
    for (const l of project.layers) {
      if (!editLayerDefaults.has(l.id)) {
        editLayerDefaults.set(l.id, { color: l.color, opacity: Number.isFinite(Number(l.opacity)) ? Number(l.opacity) : 1 });
      }
    }
  }

  function captureEditSnapshot() {
    if (!project) return null;
    ensureProjectSourceGroups(project);
    return {
      layerOrder: project.layers.map(l => l.id),
      layers: project.layers.map(l => ({ id: l.id, visible: !!l.visible, color: l.color, opacity: Number(l.opacity) })),
      sourceLocks: project.sourceGroups.map(g => ({ id: g.id, locked: !!g.locked })),
      dimensions: clone(dimensions.map(d => ({ ...d, _did: undefined }))),
      notes: clone(currentNotes()),
      compareOrigins: clone(compareOrigins),
      stencilOrigins: clone(stencilOrigins),
      stencilOrientation: clone(stencilOrientation),
      compareStep: compareStep || null,
      compareOverlaySession: clone(compareOverlaySession),
      compareSelectedDiffId: compareSelectedDiffId || null,
      compareMarkedRole: compareMarkedRole || null,
      compareDiffItems: clone(compareDiffItems || [])
    };
  }

  function applyEditSnapshot(snapshot, reason = 'edit history') {
    if (!snapshot || !project) return false;
    editApplyingHistory = true;
    try {
      const byId = new Map(project.layers.map(l => [l.id, l]));
      if (Array.isArray(snapshot.layerOrder)) {
        const ordered = snapshot.layerOrder.map(id => byId.get(id)).filter(Boolean);
        const known = new Set(ordered.map(l => l.id));
        project.layers = ordered.concat(project.layers.filter(l => !known.has(l.id)));
      }
      const layerState = new Map((snapshot.layers || []).map(x => [x.id, x]));
      for (const l of project.layers) {
        const s = layerState.get(l.id);
        if (!s) continue;
        l.visible = !!s.visible;
        if (s.color) l.color = s.color;
        if (Number.isFinite(Number(s.opacity))) l.opacity = Number(s.opacity);
      }
      ensureProjectSourceGroups(project);
      const lockState = new Map((snapshot.sourceLocks || []).map(x => [x.id, !!x.locked]));
      for (const g of project.sourceGroups) if (lockState.has(g.id)) g.locked = lockState.get(g.id);
      dimensions = Array.isArray(snapshot.dimensions) ? clone(snapshot.dimensions) : [];
      selectedDims.clear();
      nextDimId = 0;
      for (const d of dimensions) { delete d._did; ensureDimId(d); }
      project.engineeringNotes = Array.isArray(snapshot.notes) ? clone(snapshot.notes) : [];
      syncEngineeringNoteDrawHook();
      if (snapshot.compareOrigins) compareOrigins = clone(snapshot.compareOrigins);
      if (snapshot.stencilOrigins) stencilOrigins = clone(snapshot.stencilOrigins);
      if (snapshot.stencilOrientation) stencilOrientation = clone(snapshot.stencilOrientation);
      if ('compareStep' in snapshot && snapshot.compareStep) compareStep = snapshot.compareStep;
      if ('compareOverlaySession' in snapshot) compareOverlaySession = clone(snapshot.compareOverlaySession);
      if ('compareSelectedDiffId' in snapshot) compareSelectedDiffId = snapshot.compareSelectedDiffId || null;
      if ('compareMarkedRole' in snapshot) compareMarkedRole = snapshot.compareMarkedRole || null;
      if (Array.isArray(snapshot.compareDiffItems)) compareDiffItems = clone(snapshot.compareDiffItems);
      refreshInteractionIndexes();
      invalidateAllRenderCaches();
      renderLayers();
      updateSummary();
      updateInspector();
      updateCompareOriginGuide?.();
      if (qs('#compareModal')?.classList.contains('show')) {
        if (qs('#compareModal')?.dataset.mode === 'stencil') renderStencilComparePanelToModal?.();
        else renderComparePanel?.();
      }
      draw();
      markViewerDocumentDirty(reason);
      updateEditMenuCapabilities();
      return true;
    } finally {
      editApplyingHistory = false;
    }
  }

  function pushAction(action, coalesceKey = '') {
    if (editApplyingHistory || !action) return;
    action.timestamp = performance.now();
    action.coalesceKey = coalesceKey || '';
    const last = editUndoStack[editUndoStack.length - 1];
    if (coalesceKey && last?.type === 'snapshot' && last.coalesceKey === coalesceKey && action.timestamp - last.timestamp < 650) {
      last.after = action.after;
      last.timestamp = action.timestamp;
      last.label = action.label;
    } else {
      editUndoStack.push(action);
      if (editUndoStack.length > MAX_HISTORY) editUndoStack.shift();
    }
    editRedoStack.length = 0;
    if (typeof action.repeat === 'function') {
      editLastRepeat = action.repeat;
      editLastRepeatLabel = action.label;
    }
    if (project) markViewerDocumentDirty(action.label || 'edit action');
    updateEditMenuCapabilities();
  }

  function pushSnapshotAction(label, before, after, coalesceKey = '', repeat = null) {
    if (!before || !after || same(before, after)) return false;
    pushAction({
      type: 'snapshot', label, before, after, repeat,
      undo() { applyEditSnapshot(this.before, `undo ${this.label}`); },
      redo() { applyEditSnapshot(this.after, `redo ${this.label}`); }
    }, coalesceKey);
    return true;
  }

  function performSnapshotAction(label, fn, { coalesceKey = '', repeat = null } = {}) {
    if (!project) { msg('Bu işlem için önce proje aç.'); return false; }
    const before = captureEditSnapshot();
    fn();
    const after = captureEditSnapshot();
    const changed = pushSnapshotAction(label, before, after, coalesceKey, repeat);
    if (changed) markViewerDocumentDirty(label);
    return changed;
  }

  function undoEditAction() {
    const action = editUndoStack.pop();
    if (!action) { msg('Geri alınacak Edit işlemi yok.'); return; }
    try {
      editApplyingHistory = true;
      action.undo();
      editRedoStack.push(action);
      msg(`Undo: ${action.label}`);
    } catch (e) {
      console.error(e);
      editUndoStack.push(action);
      msg(`Undo tamamlanamadı: ${e.message}`);
    } finally {
      editApplyingHistory = false;
      updateEditMenuCapabilities();
    }
  }

  function redoEditAction() {
    const action = editRedoStack.pop();
    if (!action) { msg('Yinelenecek Edit işlemi yok.'); return; }
    try {
      editApplyingHistory = true;
      action.redo();
      editUndoStack.push(action);
      msg(`Redo: ${action.label}`);
    } catch (e) {
      console.error(e);
      editRedoStack.push(action);
      msg(`Redo tamamlanamadı: ${e.message}`);
    } finally {
      editApplyingHistory = false;
      updateEditMenuCapabilities();
    }
  }

  function repeatEditAction() {
    if (!editLastRepeat) { msg('Tekrarlanabilecek son Edit işlemi yok.'); return; }
    try { editLastRepeat(); msg(`Repeat: ${editLastRepeatLabel}`); }
    catch (e) { console.error(e); msg(`Repeat tamamlanamadı: ${e.message}`); }
  }

  function clearEditHistory() {
    editUndoStack.length = 0;
    editRedoStack.length = 0;
    editLastRepeat = null;
    editLastRepeatLabel = '';
    updateEditMenuCapabilities();
  }

  function activeSourceBounds(id) {
    let b = null;
    for (const l of sourceGroupLayers(id)) {
      const lb = layerBounds(l);
      if (!lb) continue;
      b = b ? { minX: Math.min(b.minX, lb.minX), minY: Math.min(b.minY, lb.minY), maxX: Math.max(b.maxX, lb.maxX), maxY: Math.max(b.maxY, lb.maxY) } : { ...lb };
    }
    return b;
  }

  function matrixAroundPoint(a, b, c, d, x, y) {
    return [a, b, c, d, x - a * x - c * y, y - b * x - d * y];
  }

  // V10.6.27: Layer transforms target ONLY the explicitly active layer.
  // Do not silently transform its sourceGroup: visibility and group selection
  // are independent from the geometry-editing target.
  function activeLayerTransformTarget() {
    const l = project && active ? layer(active) : null;
    if (!l) { msg('Önce soldan dönüştürülecek katmanı seç.'); return null; }
    if (!Array.isArray(l.objects) || !l.objects.length) { msg(`${l.name}: dönüştürülecek geometri bulunamadı.`); return null; }
    const g = sourceGroupById(l.sourceGroupId);
    if (g?.locked) { msg(`${l.name}: kaynak kilitli. Önce kilidi aç.`); return null; }
    return l;
  }

  function applySingleLayerAffine(layerId, matrix, { label, record = true } = {}) {
    const l = project?.layers?.find(item => item.id === layerId);
    if (!l || !validCamAffine(matrix)) return false;
    const group = sourceGroupById(l.sourceGroupId);
    if (group?.locked) { msg(`${l.name}: kaynak kilitli.`); return false; }
    if (!Array.isArray(l.objects) || !l.objects.length) return false;
    cancelZoomPreview(); cancelProgressiveRefine();
    const transformStart=typeof performance!=='undefined'?performance.now():0;
    for (const o of l.objects) transformSourceObjectAffine(o, matrix);
    window.ArdenixTransformDiagnostics?.record?.({kind:'geometry',layer:l.name,objects:l.objects.length,transformMs:+((typeof performance!=='undefined'?performance.now():0)-transformStart).toFixed(2)});
    invalidateLayerGeometryCache(l);
    if(typeof transformMeasurementsForLayers==='function')transformMeasurementsForLayers([l.id],matrix);
    refreshAfterSourceTransform(label || `layer transformed: ${l.name}`,{ids:[l.id],matrix});
    if (record && !editApplyingHistory) {
      const inverse = affineInverse(matrix);
      pushAction({
        type: 'layer-affine', layerId, label: label || `Layer transform: ${l.name}`,
        undo() { if (!applySingleLayerAffine(layerId, inverse, {label:`undo ${this.label}`,record:false})) throw Error('Layer undo failed'); },
        redo() { if (!applySingleLayerAffine(layerId, matrix, {label:`redo ${this.label}`,record:false})) throw Error('Layer redo failed'); }
      });
    }
    msg(`${l.name}: yalnız seçili katman dönüştürüldü; diğer katmanlara dokunulmadı.`);
    return true;
  }

  function layerTransformTargetById(layerId) {
    const l=project?.layers?.find(item=>item.id===layerId);
    if(!l){msg('Dönüştürülecek katman bulunamadı.');return null;}
    if(!Array.isArray(l.objects)||!l.objects.length){msg(`${l.name}: geometri bulunamadı.`);return null;}
    if(sourceGroupById(l.sourceGroupId)?.locked){msg(`${l.name}: kaynak kilitli.`);return null;}
    return l;
  }
  function rotateLayerById(layerId,degrees) {
    const l=layerTransformTargetById(layerId);if(!l)return false;
    const angle=Number(degrees);if(!Number.isFinite(angle)||angle%90!==0)return false;
    const turns=((angle/90%4)+4)%4;
    if(!turns)return false;
    const b=layerBounds(l);if(!b){msg(`${l.name}: katman sınırı bulunamadı.`);return false;}
    const x=(b.minX+b.maxX)/2,y=(b.minY+b.maxY)/2;
    const a=turns*Math.PI/2,c=Math.round(Math.cos(a)),sn=Math.round(Math.sin(a));
    return applySingleLayerAffine(l.id,matrixAroundPoint(c,sn,-sn,c,x,y),{label:`Rotate layer ${l.name} ${turns*90}°`});
  }
  function mirrorLayerById(layerId,axis){
    const l=layerTransformTargetById(layerId);if(!l)return false;
    if(axis!=='x'&&axis!=='y')return false;
    const b=layerBounds(l);if(!b){msg(`${l.name}: katman sınırı bulunamadı.`);return false;}
    const cx=(b.minX+b.maxX)/2,cy=(b.minY+b.maxY)/2;
    const matrix=axis==='x'?[-1,0,0,1,2*cx,0]:[1,0,0,-1,0,2*cy];
    return applySingleLayerAffine(l.id,matrix,{label:`Mirror layer ${l.name} ${axis.toUpperCase()}`});
  }
  function rotateActiveLayer(quarter){const l=activeLayerTransformTarget();return l?rotateLayerById(l.id,quarter>0?90:270):false;}
  function mirrorActiveLayer(axis){const l=activeLayerTransformTarget();return l?mirrorLayerById(l.id,axis):false;}
  // Context Undo must not undo an unrelated layer's last operation.
  function undoLastTransformForLayer(layerId){
    const last=editUndoStack[editUndoStack.length-1];
    if(!last||last.type!=='layer-affine'||last.layerId!==layerId){
      msg('Bu katman için en son işlem Mirror/Döndür değil. Genel Undo menüsünü kullanabilirsin.');
      return false;
    }
    undoEditAction();return true;
  }
  // UI-only target dispatch: the right-clicked layer, not global 'active'.
  window.ArdenixLayerTransform=Object.freeze({rotate:rotateLayerById,mirror:mirrorLayerById,undo:undoLastTransformForLayer});

  function rotateActiveSource(quarter) {
    const g = sourceForActiveLayer();
    if (!g) { msg('Aktif kaynak bulunamadı.'); return; }
    if (g.locked) { msg(`${g.name}: kaynak kilitli. Önce kilidi aç.`); return; }
    const bounds = activeSourceBounds(g.id);
    if (!bounds) { msg('Kaynak sınırı bulunamadı.'); return; }
    const cx = (bounds.minX + bounds.maxX) / 2, cy = (bounds.minY + bounds.maxY) / 2;
    const q = quarter > 0 ? 1 : -1;
    const angle = q * Math.PI / 2, c = Math.round(Math.cos(angle)), s = Math.round(Math.sin(angle));
    applySourceGroupAffine(g.id, matrixAroundPoint(c, s, -s, c, cx, cy), { reason: `source rotate ${q > 0 ? '90' : '-90'}` });
  }

  function mirrorActiveSourceX() {
    const g = sourceForActiveLayer();
    if (!g) { msg('Aktif kaynak bulunamadı.'); return; }
    if (g.locked) { msg(`${g.name}: kaynak kilitli. Önce kilidi aç.`); return; }
    const bounds = activeSourceBounds(g.id);
    if (!bounds) { msg('Kaynak sınırı bulunamadı.'); return; }
    const cx = (bounds.minX + bounds.maxX) / 2;
    const prev = { rotation: Number(g.transform?.rotation)||0, mirrorX: !!g.transform?.mirrorX, mirrorY: !!g.transform?.mirrorY };
    applySourceGroupAffine(g.id, [-1, 0, 0, 1, 2 * cx, 0], { reason: 'source mirror X (left-right)', stateHint: { ...prev, mirrorX: !prev.mirrorX } });
  }


  function mirrorActiveSourceY() {
    const g = sourceForActiveLayer();
    if (!g) { msg('Aktif kaynak bulunamadı.'); return; }
    if (g.locked) { msg(`${g.name}: kaynak kilitli. Önce kilidi aç.`); return; }
    const bounds = activeSourceBounds(g.id);
    if (!bounds) { msg('Kaynak sınırı bulunamadı.'); return; }
    const cy = (bounds.minY + bounds.maxY) / 2;
    const prev = { rotation: Number(g.transform?.rotation)||0, mirrorX: !!g.transform?.mirrorX, mirrorY: !!g.transform?.mirrorY };
    applySourceGroupAffine(g.id, [1, 0, 0, -1, 0, 2 * cy], { reason: 'source mirror Y (top-bottom)', stateHint: { ...prev, mirrorY: !prev.mirrorY } });
  }

  function setSourceLock(id, locked) {
    const g = sourceGroupById(id);
    if (!g) return;
    performSnapshotAction(`${locked ? 'Lock' : 'Unlock'} ${g.name}`, () => {
      g.locked = !!locked;
      renderLayers();
      draw();
      msg(`${g.name}: kaynak ${g.locked ? 'kilitlendi' : 'kilidi açıldı'}.`);
    }, { repeat: () => setSourceLock(id, locked) });
  }

  function openSourceProperties(id = null) {
    const g = id ? sourceGroupById(id) : sourceForActiveLayer();
    if (!g) { msg('Source Properties için aktif kaynak bulunamadı.'); return; }
    editSourcePropertiesGroupId = g.id;
    const m = sourceGroupMatrix(g);
    qs('#sourcePropName').value = g.name || g.id;
    qs('#sourcePropObjects').value = sourceObjectCount(g.id).toLocaleString('tr-TR');
    qs('#sourcePropX').value = Number(m[4]).toFixed(3);
    qs('#sourcePropY').value = Number(m[5]).toFixed(3);
    qs('#sourcePropRotation').value = String(Number(g.transform?.rotation)||0);
    qs('#sourcePropMirrorX').checked = !!g.transform?.mirrorX;
    qs('#sourcePropMirrorY').checked = !!g.transform?.mirrorY;
    qs('#sourcePropLocked').checked = !!g.locked;
    qs('#sourcePropertiesLead').textContent = `${g.importKind === 'drill' ? 'Drill / Rout' : 'Gerber'} kaynak grubu · ${sourceGroupLayers(g.id).length} layer`;
    qs('#sourcePropertiesModal').classList.add('show');
  }

  function desiredSourceMatrix(x, y, rotation, mirrorX, mirrorY) {
    const angle = ((Number(rotation) || 0) % 360) * Math.PI / 180;
    const c = Math.round(Math.cos(angle)), s = Math.round(Math.sin(angle)), sx = mirrorX ? -1 : 1, sy = mirrorY ? -1 : 1;
    return [c * sx, s * sx, -s * sy, c * sy, Number(x) || 0, Number(y) || 0];
  }

  function applySourceProperties() {
    const g = sourceGroupById(editSourcePropertiesGroupId);
    if (!g) return;
    const targetLocked = !!qs('#sourcePropLocked').checked;
    const xField=qs('#sourcePropX'),yField=qs('#sourcePropY'),rot=Number(qs('#sourcePropRotation').value);
    if(!xField.value.trim()||!yField.value.trim()||!Number.isFinite(Number(xField.value))||!Number.isFinite(Number(yField.value))||![0,90,180,270].includes(rot)){msg('Geçersiz koordinat veya dönüş açısı; kaynak değiştirilmedi.');return;}
    const requestedState = { rotation: rot, mirrorX: !!qs('#sourcePropMirrorX').checked, mirrorY: !!qs('#sourcePropMirrorY').checked };
    const current = sourceGroupMatrix(g);
    if(!validCamAffine(current)){msg('Mevcut kaynak dönüşümü geçersiz; geometri korunuyor.');return;}
    // An unchanged three-decimal display must not round off an existing offset.
    const exactOrEdited=(field,index)=>Number(field.value)===Number(current[index].toFixed(3))?current[index]:Number(field.value);
    const desired = desiredSourceMatrix(exactOrEdited(xField,4), exactOrEdited(yField,5), rot, requestedState.mirrorX, requestedState.mirrorY);
    const transformChanged = !same(current.map(v => Number(v.toFixed(9))), desired.map(v => Number(v.toFixed(9))));
    const stateChanged = (Number(g.transform?.rotation)||0)!==rot || !!g.transform?.mirrorX!==requestedState.mirrorX || !!g.transform?.mirrorY!==requestedState.mirrorY;
    const wasLocked = !!g.locked;
    if (!transformChanged && !stateChanged && wasLocked===targetLocked) { closeEditModal('sourcePropertiesModal'); return; }
    if (wasLocked && (transformChanged || stateChanged) && targetLocked) { msg(`${g.name}: kaynak kilitli. Dönüşüm için Lock Source seçimini kaldır.`); return; }
    const id=g.id, before=clone(g.transform), operation=affineMultiply(desired,affineInverse(current));
    if(transformChanged&&!validCamAffine(operation)){msg('Geçersiz rijit dönüşüm; kaynak değiştirilmedi.');return;}
    // The geometry edit and the lock state form ONE undo action. A lock-only
    // snapshot would restore pre-transform measurements over transformed geometry.
    if(transformChanged&&!originalApplySourceGroupAffine(id,operation,{reason:'source numeric properties',stateHint:requestedState})){msg('Dönüşüm uygulanamadı; kaynak korunuyor.');return;}
    if(!transformChanged&&stateChanged)g.transform={...g.transform,...requestedState};
    g.locked=targetLocked;
    const after=clone(g.transform), inverse=affineInverse(operation);
    const replay=(matrix,transform,locked,reason)=>{
      const live=sourceGroupById(id);if(!live)throw Error('Kaynak bulunamadı.');
      if(transformChanged&&!originalApplySourceGroupAffine(id,matrix,{quiet:true,reason}))throw Error('Kaynak dönüşümü uygulanamadı.');
      live.transform=clone(transform);live.locked=locked;renderLayers();draw();markViewerDocumentDirty(reason);
    };
    pushAction({type:'source-properties',label:`${g.name} Source Properties`,undo(){replay(inverse,before,wasLocked,'undo source properties')},redo(){replay(operation,after,targetLocked,'redo source properties')}});
    renderLayers(); draw();
    closeEditModal('sourcePropertiesModal');
    msg(`${g.name}: Source Properties uygulandı.`);
  }

  function closeEditModal(id) {
    qs(`#${id}`)?.classList.remove('show');
    if (id === 'engineeringNoteModal') {
      editNoteDraftPoint = null;
      editNoteEditingId = null;
      editNoteDraftLinkedOrigins = [];
    }
    if (id === 'measurementPropertiesModal') editMeasurementId = null;
  }

  function noteColorForSeverity(severity) {
    return { info: '#38bdf8', warning: '#facc15', critical: '#fb7185', approved: '#34d399' }[severity] || '#38bdf8';
  }

  function beginAddNote() {
    if (!project) { msg('Not eklemek için önce proje aç.'); return; }
    editNoteDraftLinkedOrigins = window.ArdenixStencilEditor?.selectedOriginIds?.() || [];
    editOriginBoundsCache = { signature:'', map:new Map() };
    editNotePlacementMode = true;
    canvas.style.cursor = 'crosshair';
    msg(editNoteDraftLinkedOrigins.length ? `Engineering Note: konumu seç. ${editNoteDraftLinkedOrigins.length} seçili pad nota bağlanacak.` : 'Engineering Note: canvas üzerinde not konumuna tıkla. Esc ile iptal.');
  }

  function openNoteEditor(point, note = null) {
    editNotePlacementMode = false;
    canvas.style.cursor = mode === 'measure' ? 'crosshair' : 'default';
    editNoteDraftPoint = note ? { x: note.x, y: note.y } : { x: point.x, y: point.y };
    editNoteEditingId = note?.id || null;
    const selectedLinks = window.ArdenixStencilEditor?.selectedOriginIds?.() || [];
    editNoteDraftLinkedOrigins = note ? [...new Set(note.linkedOriginIds || [])] : [...new Set(editNoteDraftLinkedOrigins.length ? editNoteDraftLinkedOrigins : selectedLinks)];
    qs('#engineeringNotePosition').textContent = `X ${editNoteDraftPoint.x.toFixed(3)} · Y ${editNoteDraftPoint.y.toFixed(3)} mm`;
    qs('#engineeringNoteTitle').value = note?.title || '';
    qs('#engineeringNoteSeverity').value = note?.severity || 'info';
    qs('#engineeringNoteColor').value = note?.color || noteColorForSeverity(note?.severity || 'info');
    qs('#engineeringNoteText').value = note?.text || '';
    const linkCheck = qs('#engineeringNoteLinkSelection'), linkInfo = qs('#engineeringNoteLinkInfo');
    if (linkCheck) linkCheck.checked = !!editNoteDraftLinkedOrigins.length;
    if (linkInfo) linkInfo.textContent = editNoteDraftLinkedOrigins.length ? `${editNoteDraftLinkedOrigins.length} stencil padi bu nota bağlanacak.` : 'Bağlı stencil padi yok. Padleri seçip Add Note kullanırsan otomatik bağlanır.';
    qs('#engineeringNoteDelete').hidden = !note;
    qs('#engineeringNoteModal').classList.add('show');
    setTimeout(() => qs('#engineeringNoteTitle')?.focus(), 0);
  }

  function saveEngineeringNote() {
    if (!project || !editNoteDraftPoint) return;
    const title = qs('#engineeringNoteTitle').value.trim();
    const text = qs('#engineeringNoteText').value.trim();
    if (!title && !text) { msg('Not başlığı veya açıklaması boş olamaz.'); return; }
    const before = captureEditSnapshot();
    const notes = currentNotes();
    const severity = qs('#engineeringNoteSeverity').value || 'info';
    const currentSelectionLinks = window.ArdenixStencilEditor?.selectedOriginIds?.() || [];
    const linkEnabled = !!qs('#engineeringNoteLinkSelection')?.checked;
    const linkedOriginIds = linkEnabled ? [...new Set(currentSelectionLinks.length ? currentSelectionLinks : editNoteDraftLinkedOrigins)] : [];
    editOriginBoundsCache = { signature:'', map:new Map() };
    const payload = {
      id: editNoteEditingId || `note-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      x: editNoteDraftPoint.x, y: editNoteDraftPoint.y,
      title: title || 'Engineering Note', text,
      severity, color: qs('#engineeringNoteColor').value || noteColorForSeverity(severity),
      linkedOriginIds,
      updatedAt: new Date().toISOString()
    };
    const index = notes.findIndex(n => n.id === payload.id);
    if (index >= 0) notes[index] = { ...notes[index], ...payload };
    else notes.push({ ...payload, createdAt: payload.updatedAt });
    const after = captureEditSnapshot();
    pushSnapshotAction(index >= 0 ? 'Edit Engineering Note' : 'Add Engineering Note', before, after, '', () => beginAddNote());
    closeEditModal('engineeringNoteModal');
    syncEngineeringNoteDrawHook();
    draw();
    markViewerDocumentDirty('engineering note');
    document.dispatchEvent(new CustomEvent('ardenix-notes-changed'));
    const linkText = linkedOriginIds.length ? ` ${linkedOriginIds.length} stencil padi bağlı.` : ' Bağlı stencil padi yok.';
    msg(`${index >= 0 ? 'Engineering Note güncellendi.' : 'Engineering Note eklendi.'}${linkText}`);
  }

  function deleteEngineeringNote(id = editNoteEditingId) {
    if (!project || !id) return;
    const before = captureEditSnapshot();
    project.engineeringNotes = currentNotes().filter(n => n.id !== id);
    const after = captureEditSnapshot();
    pushSnapshotAction('Delete Engineering Note', before, after);
    closeEditModal('engineeringNoteModal');
    syncEngineeringNoteDrawHook();
    draw();
    markViewerDocumentDirty('engineering note deleted');
    document.dispatchEvent(new CustomEvent('ardenix-notes-changed'));
    msg('Engineering Note silindi.');
  }

  function registerNoteHitRegion(note, x, y, w, h, priority = 1) {
    if (!note || !Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(w) || !Number.isFinite(h)) return;
    editNoteHitRegions.push({ note, x, y, x2: x + Math.max(0, w), y2: y + Math.max(0, h), priority });
  }

  function nearestNote(point = editLastCursor, maxPx = 32) {
    if (!project || !point) return null;
    const dpr = Math.max(1, Number(devicePixelRatio) || 1);
    const px = Number.isFinite(point.deviceX) ? point.deviceX : (Number(point.screenX) || 0) * (canvas.width / Math.max(1, canvas.clientWidth));
    const py = Number.isFinite(point.deviceY) ? point.deviceY : (Number(point.screenY) || 0) * (canvas.height / Math.max(1, canvas.clientHeight));
    let regionBest = null;
    for (const region of editNoteHitRegions) {
      if (px < region.x || px > region.x2 || py < region.y || py > region.y2) continue;
      const cx = (region.x + region.x2) / 2, cy = (region.y + region.y2) / 2;
      const distance = (cx - px) ** 2 + (cy - py) ** 2;
      if (!regionBest || region.priority > regionBest.priority || (region.priority === regionBest.priority && distance < regionBest.distance)) {
        regionBest = { note: region.note, priority: region.priority, distance };
      }
    }
    if (regionBest) return regionBest.note;
    const radiusDevice = Math.max(1, Number(maxPx) || 0) * dpr;
    let best = null, bestD = radiusDevice * radiusDevice;
    for (const note of currentNotes()) {
      const dx = tx(note.x) - px, dy = ty(note.y) - py;
      const distance = dx * dx + dy * dy;
      if (distance < bestD) { bestD = distance; best = note; }
    }
    return best;
  }

  function editNearestNote() {
    const note = nearestNote(editLastCursor, 80);
    if (!note) { msg('İmlece yakın Engineering Note bulunamadı.'); return; }
    openNoteEditor(note, note);
  }

  function clearEngineeringNotes() {
    if (!currentNotes().length) { msg('Temizlenecek Engineering Note yok.'); return; }
    performSnapshotAction('Clear Engineering Notes', () => { project.engineeringNotes = []; syncEngineeringNoteDrawHook(); draw(); });
    document.dispatchEvent(new CustomEvent('ardenix-notes-changed'));
    msg('Tüm Engineering Note işaretleri temizlendi.');
  }

  function noteGeometrySignature() {
    if (!project) return '';
    return (project.layers || []).map(layerObject => `${layerObject.id}:${Number(layerObject.geometryRevision)||0}:${layerObject.objects?.length||0}:${(layerObject.objects||[]).reduce((n,o)=>n+(o.__stencilOriginId?1:0),0)}`).join('|');
  }

  function originBoundsMap() {
    const signature = noteGeometrySignature();
    if (editOriginBoundsCache.signature === signature) return editOriginBoundsCache.map;
    const map = new Map();
    for (const layerObject of project?.layers || []) {
      for (const object of layerObject.objects || []) {
        const id = object.__stencilOriginId; if (!id) continue;
        const b = typeof objectBoundsMm === 'function' ? objectBoundsMm(object) : null; if (!b) continue;
        const current = map.get(id);
        map.set(id, current ? { minX:Math.min(current.minX,b.minX), minY:Math.min(current.minY,b.minY), maxX:Math.max(current.maxX,b.maxX), maxY:Math.max(current.maxY,b.maxY) } : { ...b });
      }
    }
    editOriginBoundsCache = { signature, map };
    return map;
  }

  function scheduleNotePulse() {
    if (editNotePulseRaf) return;
    const tick = () => {
      editNotePulseRaf = 0;
      const active = !!editHoveredNoteId || performance.now() < editNotePulseUntil;
      if (!active) return;
      draw();
      editNotePulseRaf = requestAnimationFrame(tick);
    };
    editNotePulseRaf = requestAnimationFrame(tick);
  }

  function drawLinkedNotePads(note) {
    const ids = Array.isArray(note?.linkedOriginIds) ? note.linkedOriginIds : [];
    if (!ids.length) return;
    const map = originBoundsMap(), now = performance.now();
    const pulse = .5 + .5 * Math.sin(now / 170), color = note.color || noteColorForSeverity(note.severity);
    ctx.save(); ctx.setTransform(1,0,0,1,0,0); ctx.globalCompositeOperation='source-over';
    ctx.strokeStyle=color; ctx.fillStyle=`${color}24`; ctx.lineWidth=(2.5+pulse*2.5)*devicePixelRatio; ctx.setLineDash([]);
    for (const id of ids) {
      const b=map.get(id); if(!b) continue;
      const x1=tx(b.minX),x2=tx(b.maxX),y1=ty(b.maxY),y2=ty(b.minY),pad=(7+pulse*5)*devicePixelRatio;
      const left=Math.min(x1,x2)-pad,top=Math.min(y1,y2)-pad,w=Math.abs(x2-x1)+pad*2,h=Math.abs(y2-y1)+pad*2;
      ctx.beginPath(); ctx.roundRect(left,top,w,h,Math.min(12*devicePixelRatio,Math.max(3*devicePixelRatio,Math.min(w,h)/3))); ctx.fill(); ctx.stroke();
    }
    ctx.restore();
  }

  function drawEngineeringNotes() {
    if (!project || !currentNotes().length) return;
    editNoteHitRegions = [];
    const activeId = editHoveredNoteId || (performance.now() < editNotePulseUntil ? editFocusedNoteId : null);
    if (activeId) drawLinkedNotePads(currentNotes().find(note => note.id === activeId));
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalCompositeOperation = 'source-over';
    ctx.globalAlpha = 1;
    const dpr = devicePixelRatio;
    const wrapLines = (text, maxWidth, maxLines = 4) => {
      const words = String(text || '').split(/\s+/).filter(Boolean), lines = [];
      let line = '';
      for (const word of words) {
        const candidate = line ? `${line} ${word}` : word;
        if (ctx.measureText(candidate).width <= maxWidth || !line) line = candidate;
        else { lines.push(line); line = word; if (lines.length >= maxLines - 1) break; }
      }
      if (line && lines.length < maxLines) lines.push(line);
      if (words.length && lines.join(' ').length < String(text || '').length && lines.length) lines[lines.length - 1] = `${lines[lines.length - 1].replace(/…$/, '')}…`;
      return lines;
    };
    currentNotes().forEach((note, index) => {
      const x = tx(note.x), y = ty(note.y), color = note.color || noteColorForSeverity(note.severity), r = 8 * dpr;
      const hovered = note.id === editHoveredNoteId;
      registerNoteHitRegion(note, x - 13 * dpr, y - 13 * dpr, 26 * dpr, 26 * dpr, 4);
      const linkedBounds = originBoundsMap();
      for (const originId of Array.isArray(note.linkedOriginIds) ? note.linkedOriginIds : []) {
        const b = linkedBounds.get(originId); if (!b) continue;
        const x1 = tx(b.minX), x2 = tx(b.maxX), y1 = ty(b.maxY), y2 = ty(b.minY), hitPad = 8 * dpr;
        registerNoteHitRegion(note, Math.min(x1, x2) - hitPad, Math.min(y1, y2) - hitPad, Math.abs(x2 - x1) + hitPad * 2, Math.abs(y2 - y1) + hitPad * 2, 1);
      }
      ctx.fillStyle = 'rgba(15,23,42,.94)'; ctx.strokeStyle = color; ctx.lineWidth = (hovered ? 3 : 2) * dpr;
      ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      ctx.fillStyle = color; ctx.font = `700 ${10 * dpr}px Segoe UI,Arial`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(String(index + 1), x, y + .5 * dpr);
      const title = String(note.title || note.text || 'Note');
      if (!hovered) {
        const linkCount = Array.isArray(note.linkedOriginIds) ? note.linkedOriginIds.length : 0;
        const rawCompact = linkCount ? `${title} · ${linkCount} pad` : title;
        const compact = rawCompact.length > 32 ? `${rawCompact.slice(0, 31)}…` : rawCompact;
        ctx.font = `600 ${10.5 * dpr}px Segoe UI,Arial`; ctx.textAlign = 'left';
        const tw = ctx.measureText(compact).width, pad = 5 * dpr, h = 19 * dpr;
        let left = x + 11 * dpr; if (left + tw + pad * 2 > canvas.width - 5 * dpr) left = x - 11 * dpr - tw - pad * 2;
        ctx.fillStyle = 'rgba(15,23,42,.88)'; ctx.fillRect(left, y - h / 2, tw + pad * 2, h);
        ctx.strokeStyle = color; ctx.lineWidth = 1 * dpr; ctx.strokeRect(left, y - h / 2, tw + pad * 2, h);
        ctx.fillStyle = '#f8fafc'; ctx.fillText(compact, left + pad, y + .5 * dpr);
        registerNoteHitRegion(note, left - 4 * dpr, y - h / 2 - 4 * dpr, tw + pad * 2 + 8 * dpr, h + 8 * dpr, 3);
        return;
      }
      const cardW = Math.min(300 * dpr, Math.max(190 * dpr, canvas.width * .34));
      const pad = 10 * dpr, titleH = 18 * dpr, textLineH = 15 * dpr;
      ctx.font = `700 ${12 * dpr}px Segoe UI,Arial`;
      const titleLines = wrapLines(title, cardW - pad * 2, 2);
      ctx.font = `400 ${11 * dpr}px Segoe UI,Arial`;
      const textLines = wrapLines(note.text || '', cardW - pad * 2, 4);
      const cardH = pad * 2 + titleLines.length * titleH + (textLines.length ? 5 * dpr + textLines.length * textLineH : 0) + 14 * dpr;
      let left = x + 14 * dpr, top = y - cardH / 2;
      if (left + cardW > canvas.width - 6 * dpr) left = x - 14 * dpr - cardW;
      top = Math.max(6 * dpr, Math.min(canvas.height - cardH - 6 * dpr, top));
      ctx.fillStyle = 'rgba(15,23,42,.97)'; ctx.strokeStyle = color; ctx.lineWidth = 1.5 * dpr;
      ctx.beginPath(); ctx.roundRect(left, top, cardW, cardH, 8 * dpr); ctx.fill(); ctx.stroke();
      registerNoteHitRegion(note, left - 5 * dpr, top - 5 * dpr, cardW + 10 * dpr, cardH + 10 * dpr, 3);
      let cy = top + pad;
      ctx.textAlign = 'left'; ctx.textBaseline = 'top'; ctx.fillStyle = '#f8fafc'; ctx.font = `700 ${12 * dpr}px Segoe UI,Arial`;
      titleLines.forEach(line => { ctx.fillText(line, left + pad, cy); cy += titleH; });
      if (textLines.length) { cy += 4 * dpr; ctx.fillStyle = '#cbd5e1'; ctx.font = `400 ${11 * dpr}px Segoe UI,Arial`; textLines.forEach(line => { ctx.fillText(line, left + pad, cy); cy += textLineH; }); }
      ctx.fillStyle = color; ctx.font = `700 ${9 * dpr}px Segoe UI,Arial`; ctx.fillText(`X ${Number(note.x).toFixed(3)} · Y ${Number(note.y).toFixed(3)} mm`, left + pad, top + cardH - 16 * dpr);
    });
    ctx.restore();
  }

  function showCopyFeedback(text, ok = true) {
    let toast = qs('#editCopyToast');
    if (!toast) {
      toast = document.createElement('div');
      toast.id = 'editCopyToast';
      toast.className = 'editCopyToast';
      toast.setAttribute('role', 'status');
      toast.setAttribute('aria-live', 'polite');
      document.body.appendChild(toast);
    }
    toast.textContent = `${ok ? '✓' : '⚠'} ${text}`;
    toast.classList.toggle('error', !ok);
    toast.classList.remove('show');
    void toast.offsetWidth;
    toast.classList.add('show');
    clearTimeout(editCopyToastTimer);
    editCopyToastTimer = setTimeout(() => toast.classList.remove('show'), 1900);
    msg(text);
  }

  async function copyText(text, success) {
    const confirmation = success || 'Bilgi panoya kopyalandı.';
    try {
      await navigator.clipboard.writeText(text);
      showCopyFeedback(confirmation, true);
    } catch (_) {
      try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        const copied = document.execCommand('copy');
        ta.remove();
        if (!copied) throw new Error('copy command failed');
        showCopyFeedback(confirmation, true);
      } catch (error) {
        console.error(error);
        showCopyFeedback('Panoya kopyalama başarısız.', false);
      }
    }
  }

  function selectedMeasurementText() {
    const selected = dimensions.find(d => selectedDims.has(ensureDimId(d))) || dimensions[dimensions.length - 1];
    if (!selected) return null;
    const kind = selected.kind || 'free';
    if (selected.a && selected.b) {
      const m = measureValues(selected.a, selected.b, kind);
      return `Measurement ${kind}\nDistance: ${m.dist.toFixed(3)} mm\nΔX: ${m.dx.toFixed(3)} mm\nΔY: ${m.dy.toFixed(3)} mm\nAngle: ${m.angle.toFixed(3)}°`;
    }
    if (selected.target) return `Measurement ${kind}\nX: ${Number(selected.target.x).toFixed(3)} mm\nY: ${Number(selected.target.y).toFixed(3)} mm`;
    return JSON.stringify(selected, null, 2);
  }

  function moveActiveLayer(direction) {
    if (!project || !active) return;
    ensureProjectSourceGroups(project);
    const index = project.layers.findIndex(l => l.id === active);
    if (index < 0) return;
    const groupId = project.layers[index].sourceGroupId;
    let target = index + direction;
    while (target >= 0 && target < project.layers.length && project.layers[target].sourceGroupId !== groupId) target += direction;
    if (target < 0 || target >= project.layers.length) { msg('Layer kaynak grubu içinde daha fazla taşınamaz.'); return; }
    performSnapshotAction(`Move Layer ${direction < 0 ? 'Up' : 'Down'}`, () => {
      const [item] = project.layers.splice(index, 1); project.layers.splice(target, 0, item); renderLayers(); draw();
    }, { repeat: () => moveActiveLayer(direction) });
  }

  function applyLayerVisibility(modeName) {
    const repeat = () => applyLayerVisibility(modeName);
    performSnapshotAction(`Layer Visibility: ${modeName}`, () => {
      if (!project) return;
      if (modeName === 'show-all' || modeName === 'reset') project.layers.forEach(l => l.visible = true);
      else if (modeName === 'invert') project.layers.forEach(l => l.visible = !l.visible);
      else if (modeName === 'solo' || modeName === 'hide-others') project.layers.forEach(l => l.visible = l.id === active);
      refreshInteractionIndexes(); renderLayers(); updateInspector(); draw();
    }, { repeat });
  }

  function resetLayerVisual(kind) {
    ensureLayerDefaults();
    performSnapshotAction(`Reset Layer ${kind}`, () => {
      for (const l of project.layers) {
        const d = editLayerDefaults.get(l.id);
        if (!d) continue;
        if (kind === 'Colors') l.color = d.color;
        if (kind === 'Opacity') l.opacity = d.opacity;
      }
      invalidateAllRenderCaches(); renderLayers(); draw();
    }, { repeat: () => resetLayerVisual(kind) });
  }

  function selectedMeasurement() {
    return dimensions.find(d => selectedDims.has(ensureDimId(d))) || dimensions[dimensions.length - 1] || null;
  }

  function openMeasurementProperties() {
    const d = selectedMeasurement();
    if (!d) { msg('Düzenlenecek ölçüm bulunamadı.'); return; }
    editMeasurementId = ensureDimId(d);
    const style = dimensionStyleFor(d);
    qs('#measurePropKind').value = measureKindLabels[d.kind || 'free'] || d.kind || 'Free';
    qs('#measurePropLabel').value = d.customLabel || '';
    qs('#measurePropColor').value = style.color || '#22d3ee';
    qs('#measurePropFontSize').value = Number(style.fontSizeMm || 1.778);
    qs('#measurePropLineWidth').value = Number(style.lineWidthMm || 0.13);
    qs('#measurePropLabelMode').value = style.labelMode || 'detailed';
    qs('#measurePropLocked').checked = !!d.locked;
    qs('#measurementPropertiesLead').textContent = `${measureKindLabels[d.kind || 'free'] || d.kind || 'Free'} · ${d.locked ? 'Locked' : 'Editable'}`;
    qs('#measurementPropertiesModal').classList.add('show');
  }

  function applyMeasurementProperties() {
    const d = dimensions.find(x => ensureDimId(x) === editMeasurementId);
    if (!d) { closeEditModal('measurementPropertiesModal'); return; }
    performSnapshotAction('Edit Selected Measurement', () => {
      const current = dimensionStyleFor(d);
      d.customLabel = qs('#measurePropLabel').value.trim();
      d.style = normalizeDimensionStyle({
        ...current,
        color: qs('#measurePropColor').value,
        fontSizeMm: Number(qs('#measurePropFontSize').value) || current.fontSizeMm || 1.778,
        lineWidthMm: Number(qs('#measurePropLineWidth').value) || current.lineWidthMm || 0.13,
        labelMode: qs('#measurePropLabelMode').value || current.labelMode || 'detailed'
      });
      d.locked = !!qs('#measurePropLocked').checked;
      draw();
    });
    closeEditModal('measurementPropertiesModal');
    msg('Measurement Properties uygulandı.');
  }

  function setMeasurementLock(locked) {
    if (!dimensions.length) { msg('Ölçüm bulunamadı.'); return; }
    performSnapshotAction(`${locked ? 'Lock' : 'Unlock'} Measurements`, () => {
      const targets = selectedDims.size ? dimensions.filter(d => selectedDims.has(ensureDimId(d))) : dimensions;
      targets.forEach(d => d.locked = !!locked);
      draw();
      msg(`${targets.length} ölçüm ${locked ? 'kilitlendi' : 'kilidi açıldı'}.`);
    }, { repeat: () => setMeasurementLock(locked) });
  }

  function applySelectedMeasurementStyle() {
    if (!selectedDims.size) { msg('Stil uygulamak için önce ölçüm seç.'); return; }
    performSnapshotAction('Apply Measurement Style', () => { const count = applyDimensionStyleToSelection(); draw(); msg(`${count} ölçüme mevcut stil uygulandı.`); });
  }

  function compareSwapSlots(record = true) {
    if (!(compareReferenceProject && comparePanelProject)) { msg('Swap için Single ve Panel slotları dolu olmalı.'); return; }
    const doSwap = () => {
      [compareReferenceProject, comparePanelProject] = [comparePanelProject, compareReferenceProject];
      [compareMapping, comparePanelMapping] = [comparePanelMapping, compareMapping];
      [compareOrigins.reference, compareOrigins.panel] = [compareOrigins.panel, compareOrigins.reference];
      const kind = compareOverlaySession?.kind || 'gerber';
      compareOverlaySession = null;
      if (compareOrigins.reference && compareOrigins.panel) compareApplyOverlay({ kind, autoAnalyze: false, deferIndexes: true, skipRoleOrderCheck: true });
      else { compareStep = 'review'; openComparePanel(); }
      msg('Single ve Panel slotları değiştirildi.');
    };
    doSwap();
    if (record && !editApplyingHistory) {
      pushAction({ label: 'Swap Single ↔ Panel', repeat: () => compareSwapSlots(true), undo: () => compareSwapSlots(false), redo: () => compareSwapSlots(false) });
    }
  }

  function compareOriginAction(label, fn) {
    performSnapshotAction(label, () => {
      fn();
      updateCompareOriginGuide();
      if (compareOverlaySession?.active && compareOrigins.reference && compareOrigins.panel) compareApplyOverlay({ kind: compareOverlaySession.kind || 'gerber', autoAnalyze: false, deferIndexes: true, skipRoleOrderCheck: true });
      else { renderLayers(); draw(); }
    });
  }

  function clearGerberCompareSession() {
    resetGerberCompareWorkflow();
    setWorkspaceContext(viewerWorkspaceForKind(viewerDocumentKind()), { reason: 'Edit menu clear compare' });
    updateEditMenuCapabilities();
    msg('Gerber Compare session temizlendi.');
  }

  function clearStencilCompareSession() {
    resetGerberCompareWorkflow();
    stencilPcbProject = null; stencilStencilProject = null; pendingStencilSlot = null;
    stencilPcbMapping = {}; stencilStencilMapping = {}; stencilStep = 'pcb'; stencilOrigins = { pcb: null, stencil: null };
    stencilOrientation = { mirrorX: false, mirrorY: false, rotate: 0 };
    setWorkspaceContext(viewerWorkspaceForKind(viewerDocumentKind()), { reason: 'Edit menu clear stencil compare' });
    updateEditMenuCapabilities();
    msg('Stencil Compare session temizlendi.');
  }

  function runEditMenuAction(action) {
    const g = sourceForActiveLayer();
    switch (action) {
      case 'edit-undo': undoEditAction(); break;
      case 'edit-redo': redoEditAction(); break;
      case 'edit-repeat': repeatEditAction(); break;
      case 'edit-source-properties': openSourceProperties(); break;
      case 'edit-source-move': if (g) startSourceGroupMove(g.id); else msg('Aktif kaynak bulunamadı.'); break;
      case 'edit-layer-rotate-cw': rotateActiveLayer(1); break;
      case 'edit-layer-rotate-ccw': rotateActiveLayer(-1); break;
      case 'edit-layer-mirror-x': mirrorActiveLayer('x'); break;
      case 'edit-layer-mirror-y': mirrorActiveLayer('y'); break;
      case 'edit-source-rotate-cw': rotateActiveSource(1); break;
      case 'edit-source-rotate-ccw': rotateActiveSource(-1); break;
      case 'edit-source-mirror-x': mirrorActiveSourceX(); break;
      case 'edit-source-mirror-y': mirrorActiveSourceY(); break;
      case 'edit-source-reset': if (g) resetSourceGroupTransform(g.id); break;
      case 'edit-source-lock': if (g) setSourceLock(g.id, true); break;
      case 'edit-source-unlock': if (g) setSourceLock(g.id, false); break;
      case 'edit-layer-solo': case 'edit-layer-hide-others': applyLayerVisibility('solo'); break;
      case 'edit-layer-show-all': applyLayerVisibility('show-all'); break;
      case 'edit-layer-invert': applyLayerVisibility('invert'); break;
      case 'edit-layer-reset-visibility': applyLayerVisibility('reset'); break;
      case 'edit-layer-reset-colors': resetLayerVisual('Colors'); break;
      case 'edit-layer-reset-opacity': resetLayerVisual('Opacity'); break;
      case 'edit-layer-up': moveActiveLayer(-1); break;
      case 'edit-layer-down': moveActiveLayer(1); break;
      case 'edit-measure-properties': openMeasurementProperties(); break;
      case 'edit-measure-style': applySelectedMeasurementStyle(); break;
      case 'edit-measure-delete': deleteSelectedDimensions(); break;
      case 'edit-measure-clear': clearAllDimensions(); break;
      case 'edit-measure-lock': setMeasurementLock(true); break;
      case 'edit-measure-unlock': setMeasurementLock(false); break;
      case 'edit-note-add': beginAddNote(); break;
      case 'edit-note-manage': editNearestNote(); break;
      case 'edit-note-clear': clearEngineeringNotes(); break;
      case 'edit-copy-cursor': { const p = editCopyCursor || editLastCursor; if (p) copyText(`X: ${p.x.toFixed(3)} mm\nY: ${p.y.toFixed(3)} mm`, `Cursor koordinatları kopyalandı: X ${p.x.toFixed(3)} · Y ${p.y.toFixed(3)} mm`); else msg('Önce imleci canvas üzerine getir.'); break; }
      case 'edit-copy-measure': { const text = selectedMeasurementText(); if (text) copyText(text, 'Ölçüm bilgisi kopyalandı.'); else msg('Kopyalanacak ölçüm yok.'); break; }
      case 'edit-copy-layer': { const l = layer(active); if (l) copyText(`Layer: ${l.name}\nKind: ${l.kind}\nObjects: ${Number(l.objectCount || 0).toLocaleString('tr-TR')}\nVisible: ${l.visible ? 'Yes' : 'No'}\nOpacity: ${Math.round((l.opacity || 0) * 100)}%`, 'Layer bilgisi kopyalandı.'); break; }
      case 'edit-copy-source': if (g) { const m = sourceGroupMatrix(g); copyText(`Source: ${g.name}
Offset X: ${m[4].toFixed(3)} mm
Offset Y: ${m[5].toFixed(3)} mm
Rotation: ${Number(g.transform?.rotation)||0}°
Mirror X: ${g.transform?.mirrorX ? 'Yes' : 'No'}
Mirror Y: ${g.transform?.mirrorY ? 'Yes' : 'No'}
Locked: ${g.locked ? 'Yes' : 'No'}`, 'Source transform kopyalandı.'); } break;
      case 'edit-compare-swap': compareSwapSlots(true); break;
      case 'edit-compare-reset-alignment': compareOriginAction('Reset Compare Alignment', () => { if (compareOrigins.reference) compareOrigins.panel = clone(compareOrigins.reference); }); break;
      case 'edit-compare-clear-origins': compareOriginAction('Clear Compare Origins', () => { compareOrigins = { reference: null, panel: null }; compareOverlaySession = null; compareStep = 'single-origin'; }); break;
      case 'edit-compare-overlay': compareSetViewMode('overlay'); break;
      case 'edit-compare-diff': compareSetViewMode('diff'); break;
      case 'edit-compare-hide-diffs': performSnapshotAction('Hide Difference Highlights', () => { compareDiffItems = []; compareSelectedDiffId = null; compareMarkedRole = null; compareMarkerHover = null; if (compareOverlaySession) compareOverlaySession.viewMode = 'overlay'; draw(); }); break;
      case 'edit-compare-clear': clearGerberCompareSession(); break;
      case 'edit-stencil-reset-pcb-origin': performSnapshotAction('Reset PCB Origin', () => { stencilOrigins.pcb = null; renderStencilComparePanelToModal?.(); draw(); }); break;
      case 'edit-stencil-reset-origin': performSnapshotAction('Reset Stencil Origin', () => { stencilOrigins.stencil = null; renderStencilComparePanelToModal?.(); draw(); }); break;
      case 'edit-stencil-reset-orientation': performSnapshotAction('Reset Stencil Orientation', () => stencilResetOrientation()); break;
      case 'edit-stencil-rotate-90': performSnapshotAction('Rotate Stencil 90°', () => stencilSetRotation(((Number(stencilOrientation.rotate) || 0) + 90) % 360), { repeat: () => runEditMenuAction('edit-stencil-rotate-90') }); break;
      case 'edit-stencil-mirror-x': performSnapshotAction('Mirror Stencil X', () => stencilSetOrientation('mirrorX'), { repeat: () => runEditMenuAction('edit-stencil-mirror-x') }); break;
      case 'edit-stencil-mirror-y': performSnapshotAction('Mirror Stencil Y', () => stencilSetOrientation('mirrorY'), { repeat: () => runEditMenuAction('edit-stencil-mirror-y') }); break;
      case 'edit-stencil-overlay': if (compareOverlaySession?.kind === 'stencil') compareSetViewMode('overlay'); else stencilApplyOverlay(); break;
      case 'edit-stencil-diff': if (compareOverlaySession?.kind === 'stencil') compareSetViewMode('diff'); else msg('Önce Stencil Overlay oluştur.'); break;
      case 'edit-stencil-clear': clearStencilCompareSession(); break;
      default: return false;
    }
    updateEditMenuCapabilities();
    return true;
  }

  function setEditDisabled(action, disabled, title = '') {
    qsa(`[data-action="${action}"]`).forEach(el => {
      el.classList.toggle('disabled', !!disabled);
      el.classList.toggle('contextDisabled', !!disabled);
      el.setAttribute('aria-disabled', disabled ? 'true' : 'false');
      if (title) el.title = disabled ? title : '';
    });
  }


  function setEditSectionDisabled(section, disabled, title = '') {
    const el = qs(`[data-edit-section="${section}"]`);
    if (!el) return;
    el.classList.toggle('disabled', !!disabled);
    el.classList.toggle('contextDisabled', !!disabled);
    el.setAttribute('aria-disabled', disabled ? 'true' : 'false');
    el.title = disabled ? title : '';
  }

  function updateEditMenuCapabilities() {
    const hasProject = !!project;
    const compareKind = compareOverlaySession?.active ? compareOverlaySession.kind : null;
    const viewer = hasProject && !workspaceIsCompare() && !workspaceIsRepair();
    const g = sourceForActiveLayer();
    const sourceUsable = viewer && !!g && g.importKind !== 'drill';
    const sourceLocked = !!g?.locked;
    const layerUsable = viewer && hasProject && !!active;
    const stencilContext = compareKind === 'stencil' || activeWorkspace === 'stencil-compare';
    const gerberContext = compareKind === 'gerber' || activeWorkspace === 'gerber-compare';
    const gerberCompare = !!compareOverlaySession?.active && gerberContext && !!ardenixHasFeature?.('compare');
    const stencilCompare = !!compareOverlaySession?.active && stencilContext && !!ardenixHasFeature?.('stencil_compare');
    const hasDims = dimensions.length > 0;
    const hasNotes = hasProject && currentNotes().length > 0;

    const editMenuRoot = qs('#editMenuRoot');
    if (editMenuRoot) editMenuRoot.hidden = !(hasProject || gerberCompare || stencilCompare);
    const sourceSection = qs('[data-edit-section="source"]');
    const layerTransformSection = qs('[data-edit-section="layer-transform"]');
    const layerSection = qs('[data-edit-section="layers"]');
    const measurementSection = qs('[data-edit-section="measurement"]');
    const copySection = qs('[data-edit-section="copy"]');
    const compareDivider = qs('[data-edit-section="compare-divider"]');
    if (sourceSection) sourceSection.hidden = !sourceUsable;
    if (layerTransformSection) layerTransformSection.hidden = !layerUsable;
    if (layerSection) layerSection.hidden = !layerUsable;
    if (measurementSection) measurementSection.hidden = !hasProject;
    if (copySection) copySection.hidden = !hasProject;
    if (compareDivider) compareDivider.hidden = !(gerberCompare || stencilCompare);

    setEditSectionDisabled('source', !sourceUsable, 'Source işlemleri yalnız Viewer içinde kullanılabilir.');
    setEditSectionDisabled('layer-transform', !layerUsable, 'Önce Viewer içinde aktif katmanı seç.');
    setEditSectionDisabled('layers', !layerUsable, 'Layer view işlemleri yalnız Viewer içinde kullanılabilir.');
    setEditSectionDisabled('measurement', !hasProject, 'Ölçüm ve markup için proje aç.');
    setEditSectionDisabled('copy', !hasProject, 'Kopyalama için proje aç.');
    const gerberEditSection=qs('[data-edit-section="gerber-compare"]'),stencilEditSection=qs('[data-edit-section="stencil-compare"]');
    if(gerberEditSection)gerberEditSection.hidden=!gerberCompare;
    if(stencilEditSection)stencilEditSection.hidden=!stencilCompare;
    setEditSectionDisabled('gerber-compare', !gerberCompare, 'Gerber Compare session açık değil.');
    setEditSectionDisabled('stencil-compare', !stencilCompare, 'Stencil Compare session açık değil.');

    setEditDisabled('edit-undo', editUndoStack.length === 0);
    setEditDisabled('edit-redo', editRedoStack.length === 0);
    setEditDisabled('edit-repeat', !editLastRepeat);
    qs('#editUndoLabel').textContent = editUndoStack.length ? `Undo: ${editUndoStack[editUndoStack.length - 1].label}` : 'Undo';
    qs('#editRedoLabel').textContent = editRedoStack.length ? `Redo: ${editRedoStack[editRedoStack.length - 1].label}` : 'Redo';
    qs('#editRepeatLabel').textContent = editLastRepeat ? `Repeat: ${editLastRepeatLabel}` : 'Repeat Last Action';

    ['edit-source-properties','edit-source-move','edit-source-rotate-cw','edit-source-rotate-ccw','edit-source-mirror-x','edit-source-mirror-y','edit-source-reset','edit-source-lock','edit-source-unlock'].forEach(a => setEditDisabled(a, !sourceUsable));
    if (sourceLocked) ['edit-source-move','edit-source-rotate-cw','edit-source-rotate-ccw','edit-source-mirror-x','edit-source-mirror-y','edit-source-reset','edit-source-lock'].forEach(a => setEditDisabled(a, true, 'Kaynak kilitli.'));
    if (!sourceLocked) setEditDisabled('edit-source-unlock', true);
    qs('#editSourceLockLabel').textContent = sourceLocked ? 'Source Locked' : 'Lock Source';

    ['edit-layer-rotate-cw','edit-layer-rotate-ccw','edit-layer-mirror-x','edit-layer-mirror-y'].forEach(a => setEditDisabled(a, !layerUsable || sourceLocked || !layer(active)?.objects?.length));
    ['edit-layer-solo','edit-layer-show-all','edit-layer-hide-others','edit-layer-invert','edit-layer-reset-visibility','edit-layer-reset-colors','edit-layer-reset-opacity','edit-layer-up','edit-layer-down'].forEach(a => setEditDisabled(a, !layerUsable));
    ['edit-measure-properties','edit-measure-style','edit-measure-delete','edit-measure-lock','edit-measure-unlock'].forEach(a => setEditDisabled(a, !hasDims));
    setEditDisabled('edit-measure-clear', !hasDims);
    setEditDisabled('edit-note-add', !hasProject);
    setEditDisabled('edit-note-manage', !hasNotes);
    setEditDisabled('edit-note-clear', !hasNotes);
    setEditDisabled('edit-copy-cursor', !(editCopyCursor || editLastCursor));
    setEditDisabled('edit-copy-measure', !hasDims);
    setEditDisabled('edit-copy-layer', !hasProject || !active);
    setEditDisabled('edit-copy-source', !hasProject || !g);
    ['edit-compare-swap','edit-compare-reset-alignment','edit-compare-clear-origins','edit-compare-overlay','edit-compare-diff','edit-compare-hide-diffs','edit-compare-clear'].forEach(a => setEditDisabled(a, !gerberCompare));
    ['edit-stencil-reset-pcb-origin','edit-stencil-reset-origin','edit-stencil-reset-orientation','edit-stencil-rotate-90','edit-stencil-mirror-x','edit-stencil-mirror-y','edit-stencil-overlay','edit-stencil-diff','edit-stencil-clear'].forEach(a => setEditDisabled(a, !stencilCompare));
  }

  // ---- Safe wrappers around existing V9.6.51 functions ----
  const originalApplySourceGroupAffine = applySourceGroupAffine;
  applySourceGroupAffine = function(id, matrix, options = {}) {
    const g = sourceGroupById(id);
    if (g?.locked && !editApplyingHistory) { msg(`${g.name}: kaynak kilitli. Önce kilidi aç.`); return false; }
    const beforeTransform = g ? clone(g.transform) : null;
    const operation = Array.isArray(matrix) ? matrix.slice() : matrix;
    if(!validCamAffine(operation))return false;
    const ok = originalApplySourceGroupAffine(id, operation, options);
    if (!ok || editApplyingHistory || !g) return ok;
    const afterTransform = clone(g.transform);
    const inverse = affineInverse(operation);
    const label = options.reason === 'source group transform reset' ? `Reset ${g.name} Transform` : `${g.name} Transform`;
    pushAction({
      label,
      repeat: () => applySourceGroupAffine(id, operation, { ...options, reason: `repeat ${options.reason || 'source transform'}` }),
      undo() {
        editApplyingHistory = true;
        try { if(!originalApplySourceGroupAffine(id, inverse, { quiet: true, reason: `undo ${label}` }))throw Error('Source undo failed'); const gg = sourceGroupById(id); if (gg) gg.transform = clone(beforeTransform); renderLayers(); draw(); }
        finally { editApplyingHistory = false; }
      },
      redo() {
        editApplyingHistory = true;
        try { if(!originalApplySourceGroupAffine(id, operation, { quiet: true, reason: `redo ${label}` }))throw Error('Source redo failed'); const gg = sourceGroupById(id); if (gg) gg.transform = clone(afterTransform); renderLayers(); draw(); }
        finally { editApplyingHistory = false; }
      }
    });
    return ok;
  };

  const originalStartSourceGroupMove = startSourceGroupMove;
  startSourceGroupMove = function(id) {
    const g = sourceGroupById(id);
    if (g?.locked) { msg(`${g.name}: kaynak kilitli. Move için önce kilidi aç.`); return; }
    return originalStartSourceGroupMove(id);
  };

  const originalResetSourceGroupTransform = resetSourceGroupTransform;
  resetSourceGroupTransform = function(id) {
    const g = sourceGroupById(id);
    if (g?.locked) { msg(`${g.name}: kaynak kilitli. Reset için önce kilidi aç.`); return; }
    return originalResetSourceGroupTransform(id);
  };

  const originalSourceGroupTransformText = sourceGroupTransformText;
  sourceGroupTransformText = function(g) {
    return `${originalSourceGroupTransformText(g)}${g?.locked ? ' · 🔒 LOCK' : ''}`;
  };

  openSourceGroupMenu = function(e, id) {
    e.preventDefault(); e.stopPropagation();
    const g = sourceGroupById(id), menu = qs('#layerContext'); if (!g || !menu) return;
    const canMove = sourceGroupCanMove(id), isExtra = ensureProjectSourceGroups(project).findIndex(x => x.id === id) > 0, overlayOn = manualOverlayState?.targetId === id;
    menu.innerHTML = `<div class="ctxItem" onclick="openSourceProperties('${escJs(id)}')"><span>Source Properties...</span><span class="ctxHint">X/Y · R · MX/MY</span></div>${canMove ? `<div class="ctxItem ${g.locked ? 'ctxDisabled' : ''}" onclick="runSourceGroupAction('move','${escJs(id)}')"><span class="ctxIcon">${SOURCE_MOVE_ICON}</span><span>Kaynak grubunu taşı / hizala</span><span class="ctxHint">Space: 90° · X/Y: Mirror</span></div>` : ''}${isExtra && g.importKind !== 'drill' ? `<div class="ctxItem" onclick="runSourceGroupAction('overlay','${escJs(id)}')">${overlayOn ? '<span class="ctxCheck">✓</span>' : ''}<span>Manual Overlay ${overlayOn ? 'Kapat' : 'Aç'}</span></div>` : ''}<div class="ctxSep"></div>${canMove ? `<div class="ctxItem ${g.locked ? 'ctxDisabled' : ''}" onclick="runSourceGroupAction('reset','${escJs(id)}')"><span>Dönüşümü sıfırla</span><span class="ctxHint">Move / R / MX/MY</span></div>` : ''}<div class="ctxItem" onclick="toggleSourceGroupLock('${escJs(id)}')"><span>${g.locked ? 'Kaynak kilidini aç' : 'Kaynağı kilitle'}</span><span class="ctxHint">${g.locked ? '🔒' : '🔓'}</span></div><div class="ctxItem" onclick="runSourceGroupAction('visibility','${escJs(id)}')"><span>Kaynağı görünür / gizli yap</span></div>`;
    positionContextMenu(menu, e.clientX, e.clientY); menu.classList.add('show');
  };

  window.openSourceProperties = openSourceProperties;
  window.toggleSourceGroupLock = id => { const g = sourceGroupById(id); if (g) setSourceLock(id, !g.locked); hideLayerContext(); };

  const originalToggleLayer = toggleLayer;
  toggleLayer = function(id, value) {
    if (editApplyingHistory) return originalToggleLayer(id, value);
    const before = captureEditSnapshot(); originalToggleLayer(id, value); const after = captureEditSnapshot();
    pushSnapshotAction(`Layer Visibility: ${layer(id)?.name || id}`, before, after, `layer-visible:${id}`);
  };

  const originalToggleSourceGroupVisibility = toggleSourceGroupVisibility;
  toggleSourceGroupVisibility = function(id, value) {
    if (editApplyingHistory) return originalToggleSourceGroupVisibility(id, value);
    const before = captureEditSnapshot(); originalToggleSourceGroupVisibility(id, value); const after = captureEditSnapshot();
    pushSnapshotAction(`Source Visibility: ${sourceGroupById(id)?.name || id}`, before, after, `source-visible:${id}`);
  };

  const originalSetColor = setColor;
  setColor = function(id, value) {
    if (editApplyingHistory) return originalSetColor(id, value);
    const before = captureEditSnapshot(); originalSetColor(id, value); const after = captureEditSnapshot();
    pushSnapshotAction(`Layer Color: ${layer(id)?.name || id}`, before, after, `layer-color:${id}`);
  };

  const originalSetOpacity = setOpacity;
  setOpacity = function(id, value) {
    if (editApplyingHistory) return originalSetOpacity(id, value);
    const before = captureEditSnapshot(); originalSetOpacity(id, value); const after = captureEditSnapshot();
    pushSnapshotAction(`Layer Opacity: ${layer(id)?.name || id}`, before, after, `layer-opacity:${id}`);
  };

  const originalClearAllDimensions = clearAllDimensions;
  clearAllDimensions = function() {
    if (editApplyingHistory) return originalClearAllDimensions();
    const locked = dimensions.filter(d => d.locked);
    const before = captureEditSnapshot();
    let result;
    if (locked.length) {
      const removable = dimensions.length - locked.length;
      if (!removable) { msg('Tüm ölçümler kilitli. Önce kilidi aç.'); return false; }
      dimensions = dimensions.filter(d => d.locked);
      selectedDims.clear(); measureStart = null; measureHover = null; draw();
      msg(`${removable} ölçüm temizlendi; ${locked.length} kilitli ölçüm korundu.`);
      result = true;
    } else result = originalClearAllDimensions();
    const after = captureEditSnapshot();
    pushSnapshotAction('Delete All Measurements', before, after); return result;
  };

  const originalDeleteSelectedDimensions = deleteSelectedDimensions;
  deleteSelectedDimensions = function() {
    if (editApplyingHistory) return originalDeleteSelectedDimensions();
    const lockedSelected = dimensions.filter(d => selectedDims.has(ensureDimId(d)) && d.locked);
    if (lockedSelected.length) { msg(`${lockedSelected.length} kilitli ölçüm silinmedi. Önce kilidi aç.`); selectedDims = new Set([...selectedDims].filter(id => !lockedSelected.some(d => ensureDimId(d) === id))); }
    const before = captureEditSnapshot(); const result = originalDeleteSelectedDimensions(); const after = captureEditSnapshot();
    pushSnapshotAction('Delete Selected Measurement', before, after); return result;
  };

  const originalFindDimensionLabelHit = findDimensionLabelHit;
  findDimensionLabelHit = function(point) {
    const hit = originalFindDimensionLabelHit(point);
    if (hit?.d?.locked) return null;
    return hit;
  };

  const originalDimensionLabelLines = dimensionLabelLines;
  dimensionLabelLines = function(m, d, kind = 'free') {
    const lines = originalDimensionLabelLines(m, d, kind);
    return d?.customLabel ? [String(d.customLabel), ...lines] : lines;
  };

  function syncEngineeringNoteDrawHook() {
    window.ArdenixCanvasOverlay?.register?.('engineering-notes', drawEngineeringNotes, 30);
  }

  const originalWorkspaceState = workspaceState;
  workspaceState = function() {
    const ws = originalWorkspaceState();
    if (ws) ws.engineeringNotes = clone(currentNotes());
    return ws;
  };

  const originalApplyWorkspace = applyWorkspace;
  applyWorkspace = function(ws, ...args) {
    const result = originalApplyWorkspace(ws, ...args);
    if (project && Array.isArray(ws?.engineeringNotes)) project.engineeringNotes = clone(ws.engineeringNotes);
    syncEngineeringNoteDrawHook(); draw(); updateEditMenuCapabilities(); return result;
  };

  const originalLoadProject = loadProject;
  loadProject = function(data, options = {}) {
    if (!options?.fromSavedPackage) clearEditHistory();
    editLayerDefaults.clear();
    const result = originalLoadProject(data, options);
    if (project && !Array.isArray(project.engineeringNotes)) project.engineeringNotes = [];
    syncEngineeringNoteDrawHook(); ensureLayerDefaults(); updateEditMenuCapabilities(); return result;
  };

  const originalRunMenuAction = runMenuAction;
  runMenuAction = function(action) {
    if (String(action).startsWith('edit-')) return runEditMenuAction(action);
    const result = originalRunMenuAction(action);
    if (action === 'new') { clearEditHistory(); editLayerDefaults.clear(); editNotePlacementMode = false; editHoveredNoteId = null; editFocusedNoteId = null; editNotePulseUntil = 0; editNoteDraftLinkedOrigins = []; editOriginBoundsCache = { signature:'', map:new Map() }; editNoteHitRegions = []; document.dispatchEvent(new CustomEvent('ardenix-notes-changed')); }
    setTimeout(updateEditMenuCapabilities, 0);
    return result;
  };

  const originalUpdateWorkspaceCapabilities = updateWorkspaceCapabilities;
  updateWorkspaceCapabilities = function(...args) { const result = originalUpdateWorkspaceCapabilities(...args); updateEditMenuCapabilities(); return result; };

  // Canvas interaction for note placement, note edit and measurement history.
  canvas.addEventListener('mousemove', e => {
    const r = canvas.getBoundingClientRect(); const raw = canvasPoint(e).raw;
    const dp=canvasDevicePoint(e);editLastCursor = { x: raw.x, y: raw.y, screenX: e.clientX - r.left, screenY: e.clientY - r.top, deviceX:dp.x, deviceY:dp.y };
    const hovered = nearestNote(editLastCursor, 18)?.id || null;
    if (hovered !== editHoveredNoteId) { editHoveredNoteId = hovered; if (hovered) scheduleNotePulse(); draw(); }
  }, { passive: true });
  canvas.addEventListener('mouseleave', () => { if (editHoveredNoteId) { editHoveredNoteId = null; draw(); } }, { passive: true });
  canvas.addEventListener('click', e => {
    if (mode === 'measure' || editNotePlacementMode) return;
    const r = canvas.getBoundingClientRect(), dp=canvasDevicePoint(e), point = { screenX: e.clientX - r.left, screenY: e.clientY - r.top, deviceX:dp.x, deviceY:dp.y };
    const note = nearestNote(point, 22); if (!note) return;
    e.preventDefault(); e.stopImmediatePropagation();
    editFocusedNoteId = note.id; editNotePulseUntil = performance.now() + 2800; scheduleNotePulse(); draw();
    const count = Array.isArray(note.linkedOriginIds) ? note.linkedOriginIds.length : 0;
    msg(count ? `${note.title || 'Not'}: bağlı ${count} pad highlight ediliyor.` : `${note.title || 'Not'}: bağlı pad yok.`);
  }, true);

  canvas.addEventListener('mousedown', e => {
    if (e.button===0&&window.ArdenixTransformUI511?.state().active) return;
    if (editNotePlacementMode && e.button === 0) {
      e.preventDefault(); e.stopImmediatePropagation();
      openNoteEditor(canvasPoint(e).raw, null);
      return;
    }
    if (mode === 'measure' || selectedAnnotation) editCanvasDimensionBefore = clone(dimensions.map(d => ({ ...d, _did: undefined })));
  }, true);

  window.addEventListener('mouseup', () => {
    if (!editCanvasDimensionBefore) return;
    const beforeDims = editCanvasDimensionBefore; editCanvasDimensionBefore = null;
    setTimeout(() => {
      const afterDims = clone(dimensions.map(d => ({ ...d, _did: undefined })));
      if (same(beforeDims, afterDims)) return;
      const before = captureEditSnapshot(); before.dimensions = beforeDims;
      const after = captureEditSnapshot(); after.dimensions = afterDims;
      pushSnapshotAction('Add / Edit Measurement', before, after, 'measurement-canvas');
    }, 0);
  }, true);

  canvas.addEventListener('dblclick', e => {
    const r = canvas.getBoundingClientRect(), dp=canvasDevicePoint(e), point = { screenX: e.clientX - r.left, screenY: e.clientY - r.top, deviceX:dp.x, deviceY:dp.y };
    const note = nearestNote(point, 28);
    if (!note) return;
    e.preventDefault(); e.stopImmediatePropagation(); openNoteEditor(note, note);
  }, true);

  document.addEventListener('keydown', e => {
    const key = e.key.toLowerCase();
    if (e.key === 'Escape' && editNotePlacementMode) { e.preventDefault(); editNotePlacementMode = false; canvas.style.cursor = mode === 'measure' ? 'crosshair' : 'default'; msg('Engineering Note yerleştirme iptal edildi.'); return; }
    if (typingTarget()) return;
    if (e.altKey && e.key === 'Enter' && !workspaceIsCompare()) { e.preventDefault(); e.stopImmediatePropagation(); openSourceProperties(); return; }
    if (e.key === 'Delete' && dimensions.length) {
      if (selectedDims.size) {
        const lockedIds = new Set(dimensions.filter(d => d.locked && selectedDims.has(ensureDimId(d))).map(d => ensureDimId(d)));
        if (lockedIds.size) {
          selectedDims = new Set([...selectedDims].filter(id => !lockedIds.has(id)));
          if (!selectedDims.size) { e.preventDefault(); e.stopImmediatePropagation(); msg(`${lockedIds.size} kilitli ölçüm silinmedi.`); return; }
        }
      } else if (dimensions[dimensions.length - 1]?.locked) {
        e.preventDefault(); e.stopImmediatePropagation(); msg('Son ölçüm kilitli. Önce kilidi aç.'); return;
      }
    }
    if (e.ctrlKey && !e.shiftKey && key === 'z') { e.preventDefault(); e.stopImmediatePropagation(); undoEditAction(); return; }
    if ((e.ctrlKey && key === 'y') || (e.ctrlKey && e.shiftKey && key === 'z')) { e.preventDefault(); e.stopImmediatePropagation(); redoEditAction(); return; }
    if (e.ctrlKey && key === 'r') { e.preventDefault(); e.stopImmediatePropagation(); repeatEditAction(); return; }
    if (e.ctrlKey && e.shiftKey && key === 'c') { e.preventDefault(); e.stopImmediatePropagation(); const p = editLastCursor; if (p) copyText(`X: ${p.x.toFixed(3)} mm\nY: ${p.y.toFixed(3)} mm`, `Cursor koordinatları kopyalandı: X ${p.x.toFixed(3)} · Y ${p.y.toFixed(3)} mm`); else msg('Önce imleci canvas üzerine getir.'); return; }
    if (!e.ctrlKey && !e.altKey && !e.metaKey && key === 'n' && !workspaceIsCompare()) { e.preventDefault(); beginAddNote(); }
  }, true);

  // Modal events.
  qsa('[data-edit-close]').forEach(btn => btn.addEventListener('click', () => closeEditModal(btn.dataset.editClose)));
  qs('#sourcePropertiesApply')?.addEventListener('click', applySourceProperties);
  qs('#measurementPropertiesApply')?.addEventListener('click', applyMeasurementProperties);
  qs('#engineeringNoteSave')?.addEventListener('click', saveEngineeringNote);
  qs('#engineeringNoteDelete')?.addEventListener('click', () => deleteEngineeringNote());
  qs('#engineeringNoteSeverity')?.addEventListener('change', e => { qs('#engineeringNoteColor').value = noteColorForSeverity(e.target.value); });
  qsa('#sourcePropertiesModal,#measurementPropertiesModal,#engineeringNoteModal').forEach(modal => modal.addEventListener('mousedown', e => { if (e.target === modal) closeEditModal(modal.id); }));

  // Keep menu context synchronized without touching render/compare performance paths.
  const contextObserver = new MutationObserver(updateEditMenuCapabilities);
  contextObserver.observe(document.body, { attributes: true, attributeFilter: ['data-workspace-context', 'data-document-kind'] });
  const editMenuRoot = qs('#editMenuRoot');
  const freezeCopyCursor = () => { if (editLastCursor) editCopyCursor = { ...editLastCursor }; updateEditMenuCapabilities(); };
  editMenuRoot?.addEventListener('pointerenter', freezeCopyCursor);
  editMenuRoot?.addEventListener('pointerdown', freezeCopyCursor, true);
  editMenuRoot?.addEventListener('mouseenter', updateEditMenuCapabilities);

  syncEngineeringNoteDrawHook();
  ensureLayerDefaults();
  updateEditMenuCapabilities();
  window.ArdenixEditTools = {
    version: EDIT_VERSION,
    history: () => ({ undo: editUndoStack.map(a => a.label), redo: editRedoStack.map(a => a.label) }),
    notes: () => clone(currentNotes()),
    undo: undoEditAction,
    redo: redoEditAction,
    sourceProperties: openSourceProperties,
    updateMenu: updateEditMenuCapabilities,
    registerAction(action) {
      if (!action || typeof action.undo !== 'function' || typeof action.redo !== 'function') return false;
      pushAction(action);
      return true;
    },
    clearHistory: clearEditHistory
  };
  console.info(`Ardenix Edit Command Center ${EDIT_VERSION} ready.`);
})();
