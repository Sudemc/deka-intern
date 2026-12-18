const uiText526=s=>window.ArdenixI18n?.translate(s)??s;
const APP_VERSION='1.0.0-alpha.5.2.6';
/* V9.6.85 baseline - Compare marker hover/pick uses the same CSS-to-backing-store transform as Move, measurement and dimension hit-testing. */
/* V9.6.85 baseline - canvas CSS/backing-store coordinate normalization for source Move, snap, hover and measurement picking. */
const BASE_PATH = String(window.__ARDENIX_BASE_PATH__ || '').replace(/\/+$/, '');
const API_BASE = location.protocol === 'file:' ? 'http://127.0.0.1:8090' : BASE_PATH;
const canvas=document.getElementById('cam'),ctx=canvas.getContext('2d');
const originCursorReticle=document.getElementById('originCursorReticle');
let project=null, active=null, scale=1, offX=0, offY=0, dragging=false, middlePanning=false, panToolActive=false, last=null, grid=true, blend=false, hoverInspect=false, onlyActive=false, unitMode='mm', mode='pan', measureKind='free', workspaceFileName=null, workspaceFileHandle=null, workspaceProjectName=null;
// Viewer user origin: workspace reference only, never a geometry edit.
let userOrigin=null,userOriginMarkerVisible=true,userOriginPickMode=null,userOriginLastPointer=null,userOriginHoverRaf=0,userOriginHoverEvent=null;
function validUserOrigin(p){return !!p&&typeof p.x==='number'&&typeof p.y==='number'&&Number.isFinite(p.x)&&Number.isFinite(p.y)}
function relativeUserPoint(p,origin=userOrigin){return {x:p.x-(origin?.x??0),y:p.y-(origin?.y??0)}}
function userOriginText(p){return `X ${formatUnitValue(p.x)}  Y ${formatUnitValue(p.y)} ${unitName()}`}
function updateUserOriginCoordinates(p){
  if(p&&validUserOrigin(p))userOriginLastPointer={x:p.x,y:p.y};
  const raw=userOriginLastPointer,rel=userOrigin&&raw?relativeUserPoint(raw):raw;
  const x=qs('#userOriginXLabel'),y=qs('#userOriginYLabel'),abs=qs('#userOriginAbsolute');
  if(x&&x.hidden===!!userOrigin)x.hidden=!userOrigin;if(y&&y.hidden===!!userOrigin)y.hidden=!userOrigin;
  for(const id of ['#gerberXLabel','#gerberYLabel']){const e=qs(id);if(e&&e.hidden!==!!userOrigin)e.hidden=!!userOrigin}
  qs('#sx').textContent=rel?formatUnitValue(rel.x):'0.000';qs('#sy').textContent=rel?formatUnitValue(rel.y):'0.000';
  if(abs){if(abs.hidden===!!userOrigin)abs.hidden=!userOrigin;if(userOrigin&&raw)abs.textContent=userOriginText(raw);}
}
function refreshUserOriginMarker(){
  const el=qs('#userOriginMarker');if(!el)return;
  if(!project||!userOrigin||!userOriginMarkerVisible){if(!el.hidden)el.hidden=true;return}
  const p=worldToCssPoint(userOrigin),visible=p.x>=0&&p.y>=0&&p.x<=canvas.clientWidth&&p.y<=canvas.clientHeight;
  if(el.hidden===visible)el.hidden=!visible;
  if(visible)el.style.transform=`translate3d(${p.x.toFixed(2)}px,${p.y.toFixed(2)}px,0)`;
}
function syncUserOriginUi(){
  const btn=qs('#userOriginBtn');if(btn){btn.classList.toggle('on',!!userOrigin||!!userOriginPickMode);btn.setAttribute('aria-pressed',String(!!userOrigin||!!userOriginPickMode))}
  const t=qs('#userOriginCurrent');if(t)t.textContent=userOrigin?userOriginText(userOrigin):'Gerber (0,0)';
  const toggle=qs('#userOriginToggle');if(toggle){toggle.disabled=!userOrigin;toggle.setAttribute('aria-pressed',String(userOriginMarkerVisible));}
  const reset=qs('#userOriginReset');if(reset)reset.disabled=!userOrigin;
  updateUserOriginCoordinates();refreshUserOriginMarker();
}
function cancelUserOriginPick(){
  if(userOriginHoverRaf)cancelAnimationFrame(userOriginHoverRaf);userOriginHoverRaf=0;userOriginHoverEvent=null;
  const wasPicking=!!userOriginPickMode;userOriginPickMode=null;const m=qs('#userOriginPreview');if(m)m.hidden=true;
  if(wasPicking){canvas.style.cursor=mode==='measure'?'crosshair':panToolActive?'grab':'default';syncUserOriginUi()}
  return wasPicking;
}
function setUserOrigin(p,{dirty=true,visible=true}={}){
  cancelUserOriginPick();userOrigin=validUserOrigin(p)?{x:p.x,y:p.y}:null;userOriginMarkerVisible=!!visible;
  syncUserOriginUi();if(dirty){if(hoverHit)updateObjectInspector(hoverHit);markViewerDocumentDirty('user origin changed');}
}
function resetUserOriginForProject(){cancelUserOriginPick();userOriginPopup(false);userOriginLastPointer=null;setUserOrigin(null,{dirty:false});}
function userOriginState(){return userOrigin?{x:userOrigin.x,y:userOrigin.y,markerVisible:userOriginMarkerVisible}:null}
function restoreUserOrigin(saved){setUserOrigin(saved,{dirty:false,visible:saved?.markerVisible!==false})}
function originPickPoint(raw,free=false){return free?{point:raw,snapped:false}:snapPoint(raw,{displayLimit:0,allCandidates:true})}
function userOriginPopup(open){const pop=qs('#userOriginPopup'),btn=qs('#userOriginBtn');if(pop){pop.hidden=!open;if(open&&btn){const r=btn.getBoundingClientRect();pop.style.top=`${r.bottom+7}px`;pop.style.left=`${Math.max(4,Math.min(r.left,window.innerWidth-pop.offsetWidth-4))}px`;}}if(btn)btn.setAttribute('aria-expanded',String(open));}
function beginUserOriginPick(kind='origin'){
  userOriginPopup(false);if(!project||activeWorkspace!=='gerber-viewer'){msg('Önce Gerber projesi aç.');return}
  if(sourceGroupMoveState||manualOverlayState||compareOriginMode||zoomWindowActive||dragging||labelDrag||selectBox?.active){msg('Önce aktif işlemi tamamla veya Esc ile iptal et.');return}
  cancelUserOriginPick();userOriginPickMode=kind;canvas.style.cursor='crosshair';syncUserOriginUi();msg(kind==='origin'?'Origin: nokta seç (Snap); Shift: serbest nokta, Esc: iptal.':'Koordinat kopyalamak için nokta seç (Snap); Shift: serbest, Esc: iptal.');
}
function queueUserOriginHover(e){
  userOriginHoverEvent={raw:canvasPoint(e,{deferSnap:true}).raw,free:e.shiftKey};if(userOriginHoverRaf)return;
  userOriginHoverRaf=requestAnimationFrame(()=>{userOriginHoverRaf=0;const ev=userOriginHoverEvent,m=qs('#userOriginPreview');if(!userOriginPickMode||!ev||!m)return;const pick=originPickPoint(ev.raw,ev.free),p=worldToCssPoint(pick.point);m.hidden=false;m.classList.toggle('snapped',pick.snapped);m.style.transform=`translate3d(${p.x.toFixed(2)}px,${p.y.toFixed(2)}px,0)`;});
}
function handleUserOriginPick(e){
  if(!userOriginPickMode)return false;if(e.button===2){cancelUserOriginPick();return true}if(e.button!==0)return false;
  const kind=userOriginPickMode,raw=canvasPoint(e,{deferSnap:true}).raw,pick=originPickPoint(raw,e.shiftKey),p=pick.point;
  cancelUserOriginPick();if(kind==='origin'){userOriginLastPointer={x:p.x,y:p.y};setUserOrigin(p);msg(`User Origin: ${userOriginText(p)}`)}else{const value=userOriginText(kind==='copy-user'?relativeUserPoint(p):p);if(navigator.clipboard?.writeText)navigator.clipboard.writeText(value).then(()=>msg(`Kopyalandı: ${value}`),()=>prompt('Koordinat:',value));else prompt('Koordinat:',value)}return true;
}
function manualUserOrigin(){
  userOriginPopup(false);if(!project){msg('Önce Gerber projesi aç.');return}
  cancelUserOriginPick();const old=userOrigin||{x:0,y:0};const read=(axis,v)=>{const s=prompt(`Origin ${axis} (mm)`,String(v));if(s===null)return null;const n=Number(s.trim().replace(',','.'));return s.trim()&&Number.isFinite(n)?n:NaN};const x=read('X',old.x);if(x===null)return;const y=read('Y',old.y);if(y===null)return;if(!validUserOrigin({x,y})){msg('Geçersiz origin koordinatı.');return}setUserOrigin({x,y});msg(`User Origin: ${userOriginText({x,y})}`);
}
function bindUserOrigin(){
  qs('#userOriginBtn')?.addEventListener('click',()=>{if(cancelUserOriginPick()){userOriginPopup(false);return}userOriginPopup(qs('#userOriginPopup').hidden)});
  qs('#userOriginPick')?.addEventListener('click',()=>beginUserOriginPick());qs('#userOriginManual')?.addEventListener('click',manualUserOrigin);
  qs('#userOriginCopyUser')?.addEventListener('click',()=>beginUserOriginPick('copy-user'));qs('#userOriginCopyGerber')?.addEventListener('click',()=>beginUserOriginPick('copy-gerber'));
  qs('#userOriginToggle')?.addEventListener('click',()=>{if(!userOrigin)return;userOriginMarkerVisible=!userOriginMarkerVisible;syncUserOriginUi();markViewerDocumentDirty('user origin marker visibility')});
  qs('#userOriginReset')?.addEventListener('click',()=>{setUserOrigin(null);userOriginPopup(false);msg('Gerber origin aktif.')});
  document.addEventListener('pointerdown',e=>{if(!e.target.closest('#userOriginTool')){userOriginPopup(false);if(e.target!==canvas)cancelUserOriginPick()}},true);
  window.addEventListener('resize',()=>userOriginPopup(false),{passive:true});
  syncUserOriginUi();
}

let dimensions=[], measureStart=null, measureHover=null, snapMarker=null, snapGuide=null, smartSnapUiKey='';
let measurementReportState={open:false,selectedId:null};
const VIEWER_DISPLAY_MODE_STORAGE='ardenix.viewer.alpha1.viewerDisplayMode';
function normalizeViewerDisplayMode(v){return ['filled','outline','centerline'].includes(String(v||''))?String(v):'filled'}
let viewerDisplayMode=normalizeViewerDisplayMode(localStorage.getItem(VIEWER_DISPLAY_MODE_STORAGE)||'filled');
let viewOrientation={rotation:0,mirrorX:false,mirrorY:false},viewHistoryBack=[],viewHistoryForward=[],viewGestureStart=null,zoomWindowActive=false,zoomWindowBox=null;
function hideOriginCursorReticle(){if(!originCursorReticle)return;originCursorReticle.classList.remove('is-visible','is-snapped','is-origin','is-source','is-target','is-measure','is-compare')}
function updateOriginCursorReticle(e,{snapped=false,kind='cursor',phase='measure'}={}){
  if(!originCursorReticle||!e)return;
  const r=canvas.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top;
  if(x<0||y<0||x>r.width||y>r.height){hideOriginCursorReticle();return}
  originCursorReticle.style.transform=`translate3d(${x.toFixed(2)}px,${y.toFixed(2)}px,0) translate(-50%,-50%)`;
  originCursorReticle.classList.toggle('is-snapped',!!snapped);
  originCursorReticle.classList.toggle('is-origin',kind==='origin');
  for(const name of ['source','target','measure','compare'])originCursorReticle.classList.toggle(`is-${name}`,phase===name);
  originCursorReticle.classList.add('is-visible');
}
let labelDrag=null, selectedAnnotation=null;
const DIM_STYLE_STORAGE='ardenix.viewer.alpha1.dimensionStyle';
function normalizeDimensionStyle(v={}){const color=/^#[0-9a-f]{6}$/i.test(String(v.color||''))?String(v.color):'#38bdf8',fontSizeMm=Math.max(.5,Math.min(10,Number(v.fontSizeMm)||1.778)),lineWidthMm=Math.max(.03,Math.min(2,Number(v.lineWidthMm)||.13)),labelMode=['compact','standard','detailed'].includes(String(v.labelMode||''))?String(v.labelMode):'detailed';return {color,fontSizeMm,lineWidthMm,labelMode}}
function loadDimensionStyle(){try{return normalizeDimensionStyle(JSON.parse(localStorage.getItem(DIM_STYLE_STORAGE)||'{}'))}catch(_){return normalizeDimensionStyle()}}
let currentDimStyle=loadDimensionStyle();
let layerStepIndex=-1, resizingLeft=false, resizingRight=false, drawQueued=false, drawRafId=0, snapGrid=null, nextDimId=0;
let selectedDims=new Set(), selectBox=null, hoverHit=null, savedLayerVisibility=null, toolbarLayerFocus=null;
let pendingWorkspace=null, lastWorkspaceReport=null;
let auditVisible=false, dcodeFilter=null;
let boardCache=null, lastStableBoardCache=null, asyncMosaicRefineQueued=false, boardCompositeMosaicDeferred=false, layerScratch=null, layerTileCache=new Map(), boardCompositeTileCache=new Map(), compositeTileScratch=null, boardTileMosaicScratch=null, glCompositeState=null, glTextureCache=new Map(), fastDrawUntil=0, settleDrawTimer=null;
let zoomPreviewTilePx=null, zoomPreviewTimer=null, zoomPreviewSnapshot=null, zoomCoverageSnapshot=null, zoomPreviewMode=null, lastRefineWorstMs=0, panPreviewActive=false, deferredBoardPreview=null, refineFocusWorld=null;
const ZOOM_FINALIZE_QUIET_MS=220;
// V10.4.29 — unified pan/zoom gesture arbiter. Rapid pan↔wheel overlap now has
// one camera transform, one presentation-rAF owner and one finalization owner.
// This prevents mousemove pan and smooth-wheel zoom from racing on offX/offY,
// prevents duplicate resident WebGL draws in the same interaction window, and
// blocks Worker final refine while a pan is physically still active.
const PAN_GESTURE_HANDOFF_GRACE_MS=90;
let gestureHandoffFinalizeTimer=0,zoomFinalizeBlockedByPan=false,panWheelOverlapActive=false;
let gestureHandoffStats={zoomToPan:0,panToZoom:0,residentReuses:0,avoidedAborts:0,finalizeArms:0,finalizeCancels:0,finalizeFires:0,activePanWheelStarts:0,anchorPanShifts:0,suppressedPanRafs:0,cancelledPendingPanRafs:0,panEndDelegatedToZoom:0,zoomFinalizeBlockedByPan:0,lastFrom:'',lastTo:'',lastAt:0};
let smoothWheelRaf=0,smoothWheelTargetScale=null,smoothWheelAnchor=null,smoothWheelLastFrame=0,smoothWheelStats={events:0,frames:0,worstGapMs:0,gestureWorstGapMs:0,lastGestureWorstGapMs:0,lastDurationMs:0,lastEventDelta:0,lastEventAt:0,lastFinalizeLagMs:0,settleBoosts:0,quietFinalizeDeferrals:0,quietFinalizes:0};
let interactionOverlay=null,interactionOverlayRaf=0,interactionCanvasRaf=0,interactionOverlayStats={frames:0,starts:0,canvasFrames:0,canvasWorstMs:0,canvasTotalMs:0};
const DOM_INTERACTION_COMPOSITOR_ENABLED=false; // legacy transient compositor stays disabled
// V10.4.18 — heavy zoom/pan keeps the visible CAM canvas immutable, but the
// resident presentation surface no longer receives a dynamic CSS transform.
// A CSS-resolution snapshot is uploaded once to a fixed-size WebGL texture and
// camera motion is rendered as a clipped GPU quad inside the same viewport canvas.
// V10.4.19 — wheel camera settle and final Gerber refine are deliberately decoupled.
// The WebGL snapshot may reach the target camera immediately, but worker refine /
// atomic final swap starts only after a real wheel quiet window. This prevents one
// physical wheel gesture from repeatedly entering refine/final-canvas presentation.
// V10.4.20 — resident WebGL texture storage is persistent. Repeated prewarm/commit
// updates use texSubImage2D instead of reallocating the texture with texImage2D.
// This targets asynchronous GPU resource churn that can surface as browser renderDelay.
// V10.4.22 — persistent WebGL final presentation for the heavy Worker Mosaic path.
// The main 2D canvas still renders the exact final Gerber + overlays at full DPR, but
// while the resident WebGL surface is available it stays fully occluded and is never
// revealed back to Chromium's compositor. The completed full-DPR canvas is copied into
// the fixed WebGL surface, which remains the visible presentation surface between gestures.
// This removes the V10.4.21 final-canvas reveal/barrier path that correlated with LoAF stalls.
// V10.4.24 — defer ImageBitmap.close() until after two compositor frames / idle.
// The V10.4.23 final-sync timer showed hundreds of ms not explained by upload/draw;
// immediate bitmap.close() was the remaining synchronous operation inside that interval.
const PRESENTATION_BARRIER_FRAMES=0;
const PRESENTATION_BARRIER_BLEND_OPACITY='1';
// V10.4.27 — A/B the browser presentation path itself. Chromium's
// desynchronized canvas hint can bypass the normal renderer compositor queue
// and use a low-latency/client-presented swap-chain path on Windows. V10.4.26
// proved that Ardenix's JS submit and GPU draw are sub-millisecond while rAF
// can still miss many VSyncs. V10.4.29 repeated A/B runs then favored the
// low-latency path on the target RTX 4060/Edge machine.
// V10.4.38 keeps the V10.4.37 compositor-aligned resident surface and adds a
// gesture epoch arbiter around the Worker-final-to-interaction handoff. The
// V10.4.36 trace removed input over-submission but still measured 127-259 ms
// delayed rAF callbacks on the desynchronized DirectComposition path.
// Keep the low-latency path available only as an explicit A/B override.
const PRESENTATION_PATH_REQUEST=(new URLSearchParams(location.search).get('ardenixPresent')||'composited').toLowerCase();
const PRESENTATION_DESYNCHRONIZED=PRESENTATION_PATH_REQUEST==='desync';
const PRESENTATION_PATH_LABEL=PRESENTATION_DESYNCHRONIZED?'desynchronized-low-latency':'composited';
// V10.4.28 — seamless gesture handoff. The V10.4.27 A/B proved normal composited
// presentation is the better default, while the remaining hitch is most visible
// when a user chains gestures. Zoom→pan no longer aborts/restarts the resident
// WebGL surface; pan end gets a 90 ms grace so a following zoom can reuse the same
// immutable snapshot instead of start→cancel Worker refine churn.
// V10.4.29 — active pan+wheel overlap is serialized at the camera-controller level.
// While smooth wheel owns presentation, pan deltas shift the wheel anchor instead of
// launching a second resident rAF. Pan mouse-up delegates finalization to the wheel
// quiet timer when it is still pending; worker refine never starts while dragging.
// V10.4.31 — persistent final presentation remains double-buffered. The completed full-DPR
// ImageBitmap is uploaded into an invisible staging texture, then atomically swapped on
// a requestAnimationFrame boundary. This avoids texSubImage2D writes into the texture
// currently sampled by the visible DirectComposition/WebGL surface. FPS now runs a
// deterministic 25–30 s torture profile through the real wheel + middle-pan handlers.
// V10.4.26 — keep the resident WebGL presentation drawing buffer at one stable
// full-DPR size for its entire viewport lifetime. V10.4.22-24 alternated the same
// visible WebGL canvas between CSS resolution for preview and full DPR for final
// presentation. Chromium's WebGL Reshape() resizes the drawing buffer when canvas
// width/height change; that resource churn can surface later as compositor renderDelay.
// V10.4.26 also adds a low-overhead stall-correlation profiler; it changes no worker,
// geometry, tile-cache, zoom-anchor or atomic-mosaic behavior.
// V10.4.38 keeps the accurate, completed static frame on the main Canvas2D
// surface. Resident WebGL is transient and is visible only while pan/zoom is
// active; this removes the repeated final ImageBitmap upload/texture-swap chain.
const PERSISTENT_WEBGL_FINAL_ENABLED=false;
const RESIDENT_PRESENTATION_ENABLED=true;
const RESIDENT_PRESENTATION_WEBGL=true;
let residentPresentation={guard:null,canvas:null,ctx:null,staging:null,stagingCtx:null,mode:'',gl:null,program:null,buffer:null,texture:null,textureWidth:0,textureHeight:0,stagingTexture:null,stagingTextureWidth:0,stagingTextureHeight:0,coverageTexture:null,backgroundTexture:null,frameTexture:null,framebuffer:null,frameTextureWidth:0,frameTextureHeight:0,frameTargetReady:false,framebufferComposites:0,inputDrivenWheelFrames:0,inputDrivenPanFrames:0,coalescedWheelEvents:0,coalescedPanEvents:0,coverageTextureWidth:0,coverageTextureHeight:0,coverageReady:false,coverageKey:'',coverageVisualSig:'',coverageScale:1,coverageOffX:0,coverageOffY:0,coverageUploads:0,coverageDraws:0,finalTextureStageUploads:0,finalTextureSwapRequests:0,finalTextureSwaps:0,finalTextureSwapDrops:0,finalTextureSwapPending:false,finalTextureSwapWorstMs:0,pos:-1,uv:-1,res:null,sampler:null,flipY:null,vertexData:null,ready:false,active:false,key:'',visualSig:'',baseScale:1,baseOffX:0,baseOffY:0,raf:0,prewarmTimer:0,prewarms:0,starts:0,reuses:0,fallbacks:0,frames:0,updateTotalMs:0,updateWorstMs:0,commits:0,lastCommitMs:0,worstCommitMs:0,width:0,height:0,emergencyCaptures:0,staleViewReuses:0,suppressedCanvasFallbacks:0,staleFinalDrawSuppressions:0,revealSuppressions:0,guardActivations:0,ghostGuards:0,gpuUploads:0,gpuUploadWorstMs:0,gpuTextureAllocations:0,gpuSubUploads:0,gpuDrawTotalMs:0,gpuDrawWorstMs:0,contextLosses:0,barrierRaf:0,barrierPending:false,barrierFrame:0,barrierStarts:0,barrierReveals:0,barrierCancels:0,barrierLastMs:0,barrierWorstMs:0,barrierForcedCompositeFrames:0,persistentFinal:false,mainCanvasHidden:false,finalSyncs:0,finalSyncWorstMs:0,finalSyncTotalMs:0,asyncFinalRequestSeq:0,asyncFinalCancelToken:0,asyncFinalInFlight:false,asyncFinalMeta:null,asyncFinalRequests:0,asyncFinalCoalesced:0,asyncFinalDrops:0,asyncFinalCommits:0,asyncFinalCreateTotalMs:0,asyncFinalCreateWorstMs:0,retainedBitmap:null,bitmapReleaseRaf1:0,bitmapReleaseRaf2:0,bitmapDeferredReleases:0,bitmapReleaseTotalMs:0,bitmapReleaseWorstMs:0,backingResizes:0,backingResizeSkips:0,backingWidth:0,backingHeight:0,rect:null,gpuTimerExt:null,gpuTimerWebGL2:false,gpuTimerPending:[],gpuTimerSeq:0,frameSeq:0,gpuTimerSamples:0,gpuTimerWorstMs:0,gpuRenderer:'',gpuVendor:'',contextDesynchronized:false,contextRequestedDesynchronized:PRESENTATION_DESYNCHRONIZED,contextPresentPath:PRESENTATION_PATH_LABEL,contextPowerPreference:'',contextType:''};
let progressiveRefineJob=null, progressiveRefineTimer=null;

// V10.4.38 — one display-synchronised presentation clock owns every continuous
// pan/zoom frame. Input handlers only update camera state and coalesce into the
// already pending rAF. This prevents 120–140 Hz input bursts from over-submitting
// WebGL frames to a 60 Hz DirectComposition surface and creating later render stalls.
const INTERACTION_RAF_STARVATION_ESCAPE_MS=0;
const INTERACTION_RAF_ESCAPE_OWNERS=new Set();
let trackedPresentationRafs=new Map(),presentationLatencyGeneration=0,presentationLatencyTelemetry=null;
function resetPresentationLatencyTelemetry(){
  presentationLatencyTelemetry={generation:++presentationLatencyGeneration,inputSeq:0,rafSeq:0,wheel:[],pointer:[],raf:[],slowRafs:[],fallbacks:[],lastInput:null,maxSamples:20000,cancelledRafs:0};
}
resetPresentationLatencyTelemetry();
function boundedLatencyPush(list,value){list.push(value);if(list.length>presentationLatencyTelemetry.maxSamples)list.splice(0,list.length-presentationLatencyTelemetry.maxSamples)}
function normalizeInputEventTimestamp(value,handlerEntry){
  const raw=Number(value);if(!Number.isFinite(raw)||raw<=0)return handlerEntry;
  const epochAdjusted=raw-(Number(performance.timeOrigin)||0);
  let normalized=Math.abs(epochAdjusted-handlerEntry)<Math.abs(raw-handlerEntry)?epochAdjusted:raw;
  if(!Number.isFinite(normalized)||normalized<0||normalized>handlerEntry+1000)normalized=handlerEntry;
  return normalized;
}
function presentationPendingSnapshot(){
  const pendingOwners=[...trackedPresentationRafs.values()].filter(x=>!x.settled).map(x=>x.owner);
  return {presentationRafPending:pendingOwners.length>0,presentationRafPendingCount:pendingOwners.length,presentationRafPendingOwners:pendingOwners,smoothWheelRafPending:!!smoothWheelRaf,residentPresentationRafPending:!!residentPresentation.raf,interactionOverlayRafPending:!!interactionOverlayRaf,interactionCanvasRafPending:!!interactionCanvasRaf,drawRafPending:!!drawRafId,gestureFinalizeTimerActive:!!gestureHandoffFinalizeTimer,gestureState:dragging?(panWheelOverlapActive?'pan+wheel':'pan'):(smoothWheelRaf||smoothWheelAnchor?'wheel':'idle'),dragging:!!dragging,panPreviewActive:!!panPreviewActive,zoomPreviewTimerActive:!!zoomPreviewTimer,workerRefineActive:!!progressiveRefineJob,workerRefineMode:progressiveRefineJob?.mode||'',finalTextureSwapArmed:!!residentPresentation.finalTextureSwapPending};
}
function recordInputHandlerEntry(kind,e){
  const handlerEntry=performance.now(),eventAt=normalizeInputEventTimestamp(e?.timeStamp,handlerEntry),dispatchMs=Math.max(0,handlerEntry-eventAt),entry={seq:++presentationLatencyTelemetry.inputSeq,kind,eventType:e?.type||kind,trusted:!!e?.isTrusted,eventAt,handlerEntry,dispatchMs};
  boundedLatencyPush(kind==='wheel'?presentationLatencyTelemetry.wheel:presentationLatencyTelemetry.pointer,entry);presentationLatencyTelemetry.lastInput=entry;
  stallMark('input-handler-entry',{inputSeq:entry.seq,kind,eventType:entry.eventType,trusted:entry.trusted,eventAt:stallRound(eventAt,3),handlerEntry:stallRound(handlerEntry,3),dispatchMs:stallRound(dispatchMs,3),...presentationPendingSnapshot()});return entry;
}
function recordInputHandlerExit(entry){if(!entry)return;entry.handlerExit=performance.now();entry.handlerWorkMs=Math.max(0,entry.handlerExit-entry.handlerEntry);stallMark('input-handler-exit',{inputSeq:entry.seq,kind:entry.kind,handlerWorkMs:stallRound(entry.handlerWorkMs,3),rafRequestedDuringHandler:!!entry.rafRequestedDuringHandler,firstRafRequestDelayMs:stallRound(entry.firstRafRequestDelayMs||0,3)})}
function deliverTrackedPresentationRafFallback(entry,trigger='watchdog'){
  if(!entry||entry.settled||!INTERACTION_RAF_ESCAPE_OWNERS.has(entry.owner))return false;
  cancelAnimationFrame(entry.id);entry.finish(performance.now(),'timeout-fallback',trigger);return true;
}
function requestTrackedPresentationRaf(owner,callback){
  const requestedAt=performance.now(),generation=presentationLatencyTelemetry.generation,lastInput=presentationLatencyTelemetry.lastInput,inputAge=lastInput?requestedAt-lastInput.handlerEntry:Infinity,linkedInput=inputAge>=0&&inputAge<=100?lastInput:null,seq=++presentationLatencyTelemetry.rafSeq,entry={seq,owner,requestedAt,generation,inputSeq:linkedInput?.seq||0,inputKind:linkedInput?.kind||'',inputToRequestMs:linkedInput?Math.max(0,requestedAt-linkedInput.handlerEntry):null,id:0,settled:false,fallbackTimer:0,finish:null};let id=0;
  const finish=(now,delivery='raf',trigger='')=>{if(entry.settled)return;entry.settled=true;if(entry.fallbackTimer)clearTimeout(entry.fallbackTimer);entry.fallbackTimer=0;trackedPresentationRafs.delete(id);const callbackAt=performance.now(),latencyMs=Math.max(0,callbackAt-requestedAt),recordable=entry.generation===presentationLatencyTelemetry.generation,sample={seq,owner,requestedAt,inputSeq:entry.inputSeq,inputKind:entry.inputKind,inputToRequestMs:entry.inputToRequestMs,id,callbackAt,rafTimestamp:now,latencyMs,delivery};if(recordable){if(delivery==='raf'){boundedLatencyPush(presentationLatencyTelemetry.raf,sample);if(latencyMs>=33)boundedLatencyPush(presentationLatencyTelemetry.slowRafs,{...sample,pendingAtRequest:entry.pendingAtRequest,pendingAtCallback:presentationPendingSnapshot()});stallMark('presentation-raf-callback',{rafSeq:seq,owner,requestedAt:stallRound(requestedAt,3),callbackAt:stallRound(callbackAt,3),requestToCallbackMs:stallRound(latencyMs,3),inputSeq:entry.inputSeq,inputKind:entry.inputKind,inputToRequestMs:entry.inputToRequestMs==null?null:stallRound(entry.inputToRequestMs,3),slow:latencyMs>=33,pendingAtRequest:entry.pendingAtRequest,pendingAtCallback:presentationPendingSnapshot()})}else{const fallback={...sample,trigger,ageMs:latencyMs,pendingAtRequest:entry.pendingAtRequest,pendingAtFallback:presentationPendingSnapshot()};boundedLatencyPush(presentationLatencyTelemetry.fallbacks,fallback);stallMark('interaction-raf-starvation-escape',{rafSeq:seq,owner,trigger,ageMs:stallRound(latencyMs,3),inputSeq:entry.inputSeq,inputKind:entry.inputKind,pendingAtRequest:entry.pendingAtRequest,pendingAtFallback:fallback.pendingAtFallback})}}callback(now)};
  id=requestAnimationFrame(now=>finish(now,'raf'));entry.id=id;entry.finish=finish;trackedPresentationRafs.set(id,entry);entry.pendingAtRequest=presentationPendingSnapshot();if(INTERACTION_RAF_ESCAPE_OWNERS.has(owner))entry.fallbackTimer=setTimeout(()=>{entry.fallbackTimer=0;if(document.visibilityState==='hidden'||entry.settled)return;deliverTrackedPresentationRafFallback(entry,'watchdog')},INTERACTION_RAF_STARVATION_ESCAPE_MS);
  if(linkedInput&&requestedAt<=Number(linkedInput.handlerExit||Infinity)){linkedInput.rafRequestedDuringHandler=true;if(linkedInput.firstRafRequestDelayMs==null)linkedInput.firstRafRequestDelayMs=requestedAt-linkedInput.handlerEntry}
  stallMark('presentation-raf-request',{rafSeq:seq,owner,requestedAt:stallRound(requestedAt,3),inputSeq:entry.inputSeq,inputKind:entry.inputKind,inputToRequestMs:entry.inputToRequestMs==null?null:stallRound(entry.inputToRequestMs,3),pending:entry.pendingAtRequest});return id;
}
function cancelTrackedPresentationRaf(id,owner='',reason=''){
  if(!id)return false;cancelAnimationFrame(id);const entry=trackedPresentationRafs.get(id);if(entry){entry.settled=true;if(entry.fallbackTimer)clearTimeout(entry.fallbackTimer);entry.fallbackTimer=0;trackedPresentationRafs.delete(id);if(entry.generation===presentationLatencyTelemetry.generation){presentationLatencyTelemetry.cancelledRafs++;stallMark('presentation-raf-cancel',{rafSeq:entry.seq,owner:owner||entry.owner,reason,ageMs:stallRound(performance.now()-entry.requestedAt,3)})}}return true;
}
function latencySummary(samples,valueKey){
  const values=samples.map(x=>x?.[valueKey]).filter(v=>v!=null&&Number.isFinite(Number(v))).map(Number).sort((a,b)=>a-b),pct=p=>values.length?values[Math.min(values.length-1,Math.floor((values.length-1)*p))]:0,worst=values.length?values[values.length-1]:0;
  return {samples:values.length,p95Ms:stallRound(pct(.95),3),p99Ms:stallRound(pct(.99),3),worstMs:stallRound(worst,3),over33:values.filter(x=>x>33).length,over50:values.filter(x=>x>50).length,over100:values.filter(x=>x>100).length};
}
function buildPresentationLatencyReport(){
  const byOwner={},fallbackByOwner={},fallbackByTrigger={};for(const owner of new Set(presentationLatencyTelemetry.raf.map(x=>x.owner)))byOwner[owner]=latencySummary(presentationLatencyTelemetry.raf.filter(x=>x.owner===owner),'latencyMs');for(const owner of new Set(presentationLatencyTelemetry.fallbacks.map(x=>x.owner)))fallbackByOwner[owner]=latencySummary(presentationLatencyTelemetry.fallbacks.filter(x=>x.owner===owner),'ageMs');for(const trigger of new Set(presentationLatencyTelemetry.fallbacks.map(x=>x.trigger)))fallbackByTrigger[trigger||'unknown']=latencySummary(presentationLatencyTelemetry.fallbacks.filter(x=>(x.trigger||'unknown')===(trigger||'unknown')),'ageMs');
  return {interactionRafStarvationEscapeMs:INTERACTION_RAF_STARVATION_ESCAPE_MS,inputDrivenPresentation:false,vsyncCoalescedPresentation:true,wheelHardwareToHandlerMs:latencySummary(presentationLatencyTelemetry.wheel,'dispatchMs'),pointerHardwareToHandlerMs:latencySummary(presentationLatencyTelemetry.pointer,'dispatchMs'),wheelHandlerWorkMs:latencySummary(presentationLatencyTelemetry.wheel,'handlerWorkMs'),wheelHandlerToFirstRafRequestMs:latencySummary(presentationLatencyTelemetry.wheel,'firstRafRequestDelayMs'),inputHandlerToRafRequestMs:latencySummary(presentationLatencyTelemetry.raf,'inputToRequestMs'),rafRequestToCallbackMs:latencySummary(presentationLatencyTelemetry.raf,'latencyMs'),rafByOwner:byOwner,interactionRafFallbacks:latencySummary(presentationLatencyTelemetry.fallbacks,'ageMs'),interactionRafFallbackByOwner:fallbackByOwner,interactionRafFallbackByTrigger:fallbackByTrigger,cancelledRafs:presentationLatencyTelemetry.cancelledRafs,pendingAtReport:presentationPendingSnapshot(),slowRafs:presentationLatencyTelemetry.slowRafs.slice().sort((a,b)=>b.latencyMs-a.latencyMs).slice(0,100),fallbacks:presentationLatencyTelemetry.fallbacks.slice().sort((a,b)=>b.ageMs-a.ageMs).slice(0,100)};
}

// V10.4.26 — stall correlation profiler. It is idle unless explicitly started.
// All timestamps use the same performance timeline as Long Animation Frame entries.
let stallProfiler={active:false,startedAt:0,events:[],loafs:[],rafGaps:[],raf:0,lastRaf:0,timer:0,observer:null,maxEvents:25000};
function stallRound(v,d=2){const n=Number(v)||0,p=10**d;return Math.round(n*p)/p}
function stallMark(type,data={}){
  if(!stallProfiler.active)return;
  const e={t:stallRound(performance.now(),3),type,...data};stallProfiler.events.push(e);
  if(stallProfiler.events.length>stallProfiler.maxEvents)stallProfiler.events.splice(0,stallProfiler.events.length-stallProfiler.maxEvents);
}
function stallProfilerRaf(now){
  if(!stallProfiler.active)return;
  if(stallProfiler.lastRaf){const gap=now-stallProfiler.lastRaf;stallProfiler.rafGaps.push(gap);if(gap>=25)stallMark('raf-gap',{gapMs:stallRound(gap),...presentationPendingSnapshot()});}
  stallProfiler.lastRaf=now;stallProfiler.raf=requestAnimationFrame(stallProfilerRaf);
}
function stallProfilerReset(){
  if(stallProfiler.raf)cancelAnimationFrame(stallProfiler.raf);if(stallProfiler.timer)clearTimeout(stallProfiler.timer);try{stallProfiler.observer?.disconnect?.()}catch(_){}
  stallProfiler={active:false,startedAt:0,events:[],loafs:[],rafGaps:[],raf:0,lastRaf:0,timer:0,observer:null,maxEvents:25000};resetPresentationLatencyTelemetry();return true;
}
function stallProfilerStart(ms=0){
  stallProfilerReset();stallProfiler.active=true;stallProfiler.startedAt=performance.now();stallMark('profiler-start',{version:APP_VERSION,viewport:`${canvas.clientWidth}x${canvas.clientHeight}`,backing:`${canvas.width}x${canvas.height}`,dpr:devicePixelRatio});
  try{stallProfiler.observer=new PerformanceObserver(list=>{for(const e of list.getEntries()){if(e.startTime+e.duration<stallProfiler.startedAt)continue;let scriptMs=0;for(const sc of e.scripts||[])scriptMs+=Number(sc.duration)||0;stallProfiler.loafs.push({startTime:stallRound(e.startTime,3),duration:stallRound(e.duration),renderStart:stallRound(e.renderStart||0,3),renderDelayMs:stallRound(e.renderStart>0?e.renderStart-e.startTime:0),styleAndLayoutStart:stallRound(e.styleAndLayoutStart||0,3),scriptMs:stallRound(scriptMs),blockingMs:stallRound(e.blockingDuration||0),firstUIEventTimestamp:stallRound(e.firstUIEventTimestamp||0,3)});}});stallProfiler.observer.observe({type:'long-animation-frame',buffered:true})}catch(_){}
  stallProfiler.raf=requestAnimationFrame(stallProfilerRaf);if(Number(ms)>0)stallProfiler.timer=setTimeout(()=>stallProfilerStop(),Number(ms));return window.ArdenixStallProfiler.state();
}
function stallProfilerBuildReport(){
  const gaps=stallProfiler.rafGaps.slice(),sorted=gaps.slice().sort((a,b)=>a-b),pct=p=>sorted.length?sorted[Math.min(sorted.length-1,Math.floor((sorted.length-1)*p))]:0;
  const loafs=stallProfiler.loafs.slice().sort((a,b)=>b.duration-a.duration).map(l=>{const end=l.startTime+l.duration,baseNear=stallProfiler.events.filter(e=>e.t>=l.startTime-300&&e.t<=end+120),seqs=new Set(baseNear.map(e=>e.seq).filter(v=>v!=null)),gpuNear=seqs.size?stallProfiler.events.filter(e=>e.type==='gpu-frame-time'&&seqs.has(e.seq)):[],near=[...baseNear,...gpuNear.filter(g=>!baseNear.includes(g))].sort((a,b)=>a.t-b.t).slice(-80);return {...l,nearby:near}});
  return {version:APP_VERSION,elapsedMs:stallRound(performance.now()-stallProfiler.startedAt),viewport:`${canvas.clientWidth}x${canvas.clientHeight}`,backing:`${canvas.width}x${canvas.height}`,dpr:devicePixelRatio,gpuRenderer:residentPresentation.gpuRenderer||'',gpuContext:residentPresentation.contextType||'',gpuPresentPath:residentPresentation.contextPresentPath||PRESENTATION_PATH_LABEL,gpuRequestedDesynchronized:!!residentPresentation.contextRequestedDesynchronized,gpuDesynchronized:residentPresentation.contextDesynchronized,gpuTimerSamples:residentPresentation.gpuTimerSamples,gpuTimerWorstMs:stallRound(residentPresentation.gpuTimerWorstMs,3),finalTextureStageUploads:residentPresentation.finalTextureStageUploads,finalTextureSwapRequests:residentPresentation.finalTextureSwapRequests,finalTextureSwaps:residentPresentation.finalTextureSwaps,finalTextureSwapDrops:residentPresentation.finalTextureSwapDrops,finalTextureSwapWorstMs:stallRound(residentPresentation.finalTextureSwapWorstMs,3),raf:{samples:gaps.length,p95Ms:stallRound(pct(.95)),p99Ms:stallRound(pct(.99)),worstMs:stallRound(gaps.length?Math.max(...gaps):0),over33:gaps.filter(x=>x>33).length,over100:gaps.filter(x=>x>100).length},latency:buildPresentationLatencyReport(),loafCount:loafs.length,worstLoafMs:loafs[0]?.duration||0,worstRenderDelayMs:Math.max(0,...loafs.map(x=>x.renderDelayMs||0)),events:stallProfiler.events.slice(),loafs};
}
function stallProfilerPrint(report=stallProfilerBuildReport()){
  console.log(`ARDENIX V${APP_VERSION} STALL CORRELATION REPORT`);const lat=report.latency||buildPresentationLatencyReport();console.table({version:report.version,elapsedMs:report.elapsedMs,viewport:report.viewport,backing:report.backing,dpr:report.dpr,gpuContext:report.gpuContext,gpuDesynchronized:report.gpuDesynchronized,gpuRenderer:report.gpuRenderer,gpuTimerSamples:report.gpuTimerSamples,gpuTimerWorstMs:report.gpuTimerWorstMs,finalTextureStageUploads:report.finalTextureStageUploads,finalTextureSwaps:report.finalTextureSwaps,finalTextureSwapDrops:report.finalTextureSwapDrops,finalTextureSwapWorstMs:report.finalTextureSwapWorstMs,rafP95:report.raf.p95Ms,rafP99:report.raf.p99Ms,rafWorst:report.raf.worstMs,framesOver33:report.raf.over33,framesOver100:report.raf.over100,wheelHardwareToHandlerP95:lat.wheelHardwareToHandlerMs.p95Ms,wheelHardwareToHandlerP99:lat.wheelHardwareToHandlerMs.p99Ms,wheelHardwareToHandlerWorst:lat.wheelHardwareToHandlerMs.worstMs,pointerHardwareToHandlerP95:lat.pointerHardwareToHandlerMs.p95Ms,pointerHardwareToHandlerP99:lat.pointerHardwareToHandlerMs.p99Ms,pointerHardwareToHandlerWorst:lat.pointerHardwareToHandlerMs.worstMs,wheelHandlerWorkWorst:lat.wheelHandlerWorkMs.worstMs,wheelHandlerToFirstRafWorst:lat.wheelHandlerToFirstRafRequestMs.worstMs,inputHandlerToRafRequestWorst:lat.inputHandlerToRafRequestMs.worstMs,rafRequestToCallbackP95:lat.rafRequestToCallbackMs.p95Ms,rafRequestToCallbackP99:lat.rafRequestToCallbackMs.p99Ms,rafRequestToCallbackWorst:lat.rafRequestToCallbackMs.worstMs,rafRequestToCallbackOver33:lat.rafRequestToCallbackMs.over33,rafRequestToCallbackOver50:lat.rafRequestToCallbackMs.over50,rafRequestToCallbackOver100:lat.rafRequestToCallbackMs.over100,inputDrivenPresentation:lat.inputDrivenPresentation,vsyncCoalescedPresentation:lat.vsyncCoalescedPresentation,coalescedWheelEvents:residentPresentation.coalescedWheelEvents,coalescedPanEvents:residentPresentation.coalescedPanEvents,interactionRafWatchdogMs:lat.interactionRafStarvationEscapeMs,interactionRafFallbacks:lat.interactionRafFallbacks.samples,interactionRafFallbackWorst:lat.interactionRafFallbacks.worstMs,framebufferComposites:residentPresentation.framebufferComposites,zoomCoverageUploads:residentPresentation.coverageUploads,zoomCoverageDraws:residentPresentation.coverageDraws,pendingPresentationRafs:lat.pendingAtReport.presentationRafPendingCount,cancelledPresentationRafs:lat.cancelledRafs,longAnimationFrames:report.loafCount,worstLoafMs:report.worstLoafMs,worstRenderDelayMs:report.worstRenderDelayMs});
  if(Object.keys(lat.rafByOwner).length){console.group('PRESENTATION RAF BY OWNER');console.table(lat.rafByOwner);console.groupEnd()}if(Object.keys(lat.interactionRafFallbackByOwner).length){console.group('INTERACTION RAF STARVATION ESCAPES BY OWNER');console.table(lat.interactionRafFallbackByOwner);console.groupEnd()}if(Object.keys(lat.interactionRafFallbackByTrigger).length){console.group('INTERACTION RAF STARVATION ESCAPES BY TRIGGER');console.table(lat.interactionRafFallbackByTrigger);console.groupEnd()}if(lat.fallbacks.length){console.group('INTERACTION RAF STARVATION ESCAPES');console.table(lat.fallbacks);console.groupEnd()}if(lat.slowRafs.length){console.group('SLOW PRESENTATION RAF CALLBACKS (>=33 ms)');console.table(lat.slowRafs);console.groupEnd()}
  for(const [i,l] of report.loafs.slice(0,10).entries()){console.group(`STALL #${i+1} ${l.duration}ms · renderDelay ${l.renderDelayMs}ms · start ${l.startTime}ms`);console.table(l.nearby);console.groupEnd();}
  return report;
}
function stallProfilerStop(){if(!stallProfiler.active)return stallProfilerPrint();stallMark('profiler-stop');stallProfiler.active=false;if(stallProfiler.raf)cancelAnimationFrame(stallProfiler.raf);stallProfiler.raf=0;if(stallProfiler.timer)clearTimeout(stallProfiler.timer);stallProfiler.timer=0;try{stallProfiler.observer?.disconnect?.()}catch(_){}return stallProfilerPrint();}
window.ArdenixStallProfiler={start:stallProfilerStart,stop:stallProfilerStop,report:()=>stallProfilerPrint(),reset:stallProfilerReset,state:()=>({version:APP_VERSION,active:stallProfiler.active,elapsedMs:stallProfiler.startedAt?stallRound(performance.now()-stallProfiler.startedAt):0,events:stallProfiler.events.length,loafs:stallProfiler.loafs.length,rafSamples:stallProfiler.rafGaps.length,inputSamples:presentationLatencyTelemetry.wheel.length+presentationLatencyTelemetry.pointer.length,presentationRafSamples:presentationLatencyTelemetry.raf.length,presentationRafFallbacks:presentationLatencyTelemetry.fallbacks.length,presentationRafPending:trackedPresentationRafs.size}),latency:()=>buildPresentationLatencyReport()};
window.ArdenixPresentationPath={current:()=>({version:APP_VERSION,path:PRESENTATION_PATH_LABEL,requestedDesynchronized:PRESENTATION_DESYNCHRONIZED,actualDesynchronized:residentPresentation.contextDesynchronized}),useComposited:()=>{const u=new URL(location.href);u.searchParams.set('ardenixPresent','composited');location.href=u.toString()},useDesynchronized:()=>{const u=new URL(location.href);u.searchParams.set('ardenixPresent','desync');location.href=u.toString()}};

// V10 Render Worker Prototype: Gerber tile raster runs off the UI thread when supported.
const RENDER_WORKER_PROTOTYPE=true;
let renderWorkerState={worker:null,supported:false,enabled:true,token:0,ready:false,syncing:false,signature:'',targetSignature:'',queue:[],queueIndex:0,syncObjectOffset:0,syncChunkSize:2500,syncStarted:0,syncPostMaxMs:0,syncPackMaxMs:0,syncBytes:0,syncBinaryChunks:0,syncFallbackChunks:0,syncLayerStats:[],directSync:false,directBytes:0,directMs:0,directFallback:false,prewarmJobId:'',pendingRefine:null,pendingFallbackTimer:null,jobSeq:0,activeJobId:null,lastJob:null,lastError:null,workerVersion:null};
let lastMosaicWorkerTiles=0,lastMosaicTileCount=0;

let compareMapping={}, comparePanelMapping={}, compareReferenceProject=null, comparePanelProject=null, pendingCompareSlot=null;
let stencilPcbProject=null, stencilStencilProject=null, pendingStencilSlot=null, stencilPcbMapping={}, stencilStencilMapping={}, stencilPasteRole='top_paste', stencilOrientation={mirrorX:false,mirrorY:false,rotate:0}, stencilStep='pcb', stencilShowAll=false, stencilOrigins={pcb:null,stencil:null};
let stencilEngineeringProfile={thicknessUm:null,thicknessSource:'not-entered',frameWidthMm:null,frameHeightMm:null,frameSource:'not-entered',detectedFrameWidthMm:null,detectedFrameHeightMm:null,detectedFrameSource:'GBX dış geometrisi',minAreaRatio:0.66,maxAcceptedReductionPct:25,verified:false};
window.ArdenixStencilEngineeringProfile=()=>{
  const standalone=activeWorkspace==='stencil-viewer'&&viewerDocumentKind?.()==='stencil'&&!compareOverlaySession?.active;
  if(!standalone)return stencilEngineeringProfile;
  const names=[activeDocument?.sourceName,workspaceProjectName,project?.displayName,project?.projectId,...(project?.layers||[]).map(l=>l.name)].filter(Boolean).join(' ');
  const guessed=stencilDetectThicknessFromName(names),b=project?.summary?.bounds,w=b?Math.max(0,b.maxX-b.minX):null,h=b?Math.max(0,b.maxY-b.minY):null;
  return {...stencilEngineeringProfile,thicknessUm:guessed||null,thicknessSource:guessed?'filename':'not-entered',frameWidthMm:w||null,frameHeightMm:h||null,frameSource:w&&h?'gbx':'not-entered',detectedFrameWidthMm:w||null,detectedFrameHeightMm:h||null,verified:false};
};
let compareStep='single', compareOriginMode=null, compareOrigins={reference:null,panel:null}, compareOverlaySession=null, compareOriginHover=null, compareOrientation={rotation:0,mirrorX:false,mirrorY:false,matrix:[1,0,0,1,0,0],center:null};
let compareDiffItems=[], compareSelectedDiffId=null, compareMarkedRole=null, compareMarkerHover=null, compareDiffDirty=true, compareDiffBusy=false;
let webglEnabled=true, glState=null, glCanvas=null;
// V10.3 Hardware-adaptive persistent GPU vector prototype. Complex Gerber stays on the Worker Mosaic path.
let gpuVectorState={ok:null,canvas:null,gl:null,programs:null,quad:null,layers:new Map(),projectKey:'',buildMs:0,bytes:0,drawMs:0,draws:0,lastError:null};
const hardwareProfile=detectHardwareProfile();
let benchMetrics=null, benchRunning=false;
const COMPARE_KINDS=['top','bottom','top_mask','bottom_mask','top_paste','bottom_paste','top_silk','bottom_silk','drill','outline','ignore','review'];
const COMPARE_SINGLE_COLOR='#ff0000', COMPARE_PANEL_COLOR='#007f00';
const COMPARE_VIEW_MODES=['overlay','diff','single','panel'];
const COMPARE_DIFF_TOL_PX=2;
const COMPARE_COSMETIC_ROLES=new Set(['top_silk','bottom_silk']);
const COMPARE_WARN_ROLES=new Set(['top_mask','bottom_mask','top_paste','bottom_paste']);

// V10.6.21: single open workspace. No user account, license, plan or upgrade gates.
// Module identifiers remain stable because Compare and legacy tools call these entry points.
const ARDENIX_MODULES={viewer:{label:'Gerber Viewer',startupMode:'gerber'}};
// Legacy feature-check function remains as a no-op compatibility bridge.
// It is not connected to a profile, token or server endpoint.
function ardenixHasFeature(_feature){return true;}
function ardenixRequireFeature(_feature,_label=''){return true;}
function ardenixModuleAccess(moduleId){const module=ARDENIX_MODULES[moduleId];return {module,allowed:!!module};}
function ardenixSyncModuleUi(){
  qsa('[data-module-id],[data-workspace-mode]').forEach(el=>{
    if(!ardenixModuleAccess(el.dataset.moduleId||el.dataset.workspaceMode).allowed)return;
    el.hidden=false;
    delete el.dataset.accessState;
    delete el.dataset.accessPlan;
    el.removeAttribute('aria-disabled');
  });
  const tabs=qs('.workspaceModuleTabs');if(tabs)tabs.hidden=false;
  // Engineering diagnostics are optional and do not depend on any package.
  const diagnostics=new URLSearchParams(location.search).get('diagnostics')==='1';
  document.body.classList.toggle('developerDiagnostics',diagnostics);
  qsa('[data-diagnostic]').forEach(el=>el.hidden=!diagnostics);
  updateWorkspaceModeLabel?.();updateWorkspaceCapabilities?.();
}
function ardenixEnterModule(moduleId){
  const info=ardenixModuleAccess(moduleId);
  if(!info.allowed)return false;
  setStartupMode(info.module.startupMode||'gerber');return true;
}
function openRepairAssistPlaceholder(){openRepairSetup();}
window.ArdenixModules={modules:ARDENIX_MODULES,hasFeature:ardenixHasFeature,enter:ardenixEnterModule};

function qs(s){return document.querySelector(s)}function qsa(s){return [...document.querySelectorAll(s)]}
function syncBlendButton(){const legend=qs('#sourceOverlayLegend52');if(legend){legend.hidden=!manualOverlayState;if(manualOverlayState){const gs=project?.sourceGroups||[],label=id=>{const i=gs.findIndex(g=>g.id===id);return i<0?'Kaynak':sourceLabel52(i)+' · '+gs[i].name;};qs('#overlayNameA52').textContent=label(manualOverlayState.primaryId);qs('#overlayNameB52').textContent=label(manualOverlayState.targetId);const btns=legend.querySelectorAll('button');if(btns[1]){const i=gs.findIndex(g=>g.id===manualOverlayState.targetId);btns[1].textContent='Taşı '+(i<0?'B':sourceLabel52(i));}}}const btn=qs('#blendBtn');if(!btn)return;const active=!!blend;btn.classList.toggle('on',active);btn.setAttribute('aria-pressed',String(active));btn.title=manualOverlayState?'Kaynak çakışma görünümü açık (B)':active?'Çakışma görünümü açık (B)':'Çakışma görünümü (B)'}
let startupMode='gerber';
let repairSession={active:false,netlist:null,selectedNet:'',leftProbe:null,rightProbe:null,bom:null,pnp:null,photo:null,search:''};
let repairPendingAux={bom:null,pnp:null,photo:null};
/* V9.6.85 baseline - document/workspace context, startup stencil role, save safety, source-group alignment and context-aware 3D.
   Document kind answers "what is loaded"; workspace answers "what the user is doing".
   Compare/3D commands must never infer either from filename, bounds or the last active layer. */
const ARDENIX_WORKSPACES=new Set(['gerber-viewer','stencil-viewer','gerber-compare','stencil-compare','assembly-placement','repair-probe']);
let activeWorkspace='gerber-viewer';
let activeDocument={id:null,kind:'gerber',sourceRole:'viewer-gerber',renderProfile:'pcb',project:null};
let pendingStandaloneImportKind='gerber';
let pendingStartupModeAfterSelection=null;
let pendingProjectImportMode='replace', pendingImportDisplayName=null, pendingImportTarget52=null;
const collapsedSourceGroups=new Set();
const collapsedLayerRoleGroups=new Set();
let layerPanelQuery='',layerPanelFilter='all';
let sourceGroupMoveState=null;
let manualOverlayState=null, manualOverlayCanvases=null;
const sourceOverlayTiles52=new Map();let sourceOverlayOwner52=null,sourceOverlayScratch52=null;
const sourceOverlayStats52={hits:0,misses:0,draws:0,lastMs:0};
let viewerStateSnapshot=null;
let viewerDocumentDirty=false;
function markViewerDocumentDirty(reason=''){if(!project)return;viewerDocumentDirty=true;document.body.dataset.viewerDirty='true';if(reason)console.debug(`[Viewer Dirty] ${reason}`);}
function markViewerDocumentSaved(){viewerDocumentDirty=false;document.body.dataset.viewerDirty='false';}
function viewerDocumentNeedsSave(){return !!project&&(viewerDocumentDirty||!workspaceFileName);}
window.ArdenixViewerDocumentSafety={needsSave:viewerDocumentNeedsSave,markDirty:markViewerDocumentDirty,markSaved:markViewerDocumentSaved,state:()=>({dirty:viewerDocumentDirty,hasProject:!!project,workspaceFileName})};
function workspaceIsCompare(){return activeWorkspace==='gerber-compare'||activeWorkspace==='stencil-compare'}
function workspaceIsRepair(){return activeWorkspace==='repair-probe'}
function workspaceIsAssembly(){return activeWorkspace==='assembly-placement'}
function viewerDocumentKind(){return activeDocument?.kind||'gerber'}
function viewerWorkspaceForKind(kind){return kind==='stencil'?'stencil-viewer':'gerber-viewer'}
function createDocumentContext(kind,p,sourceRole){
  const safeKind=kind==='stencil'?'stencil':'gerber';
  return {id:`${safeKind}:${p?.jobId||p?.projectId||Date.now()}`,kind:safeKind,sourceRole:sourceRole||(safeKind==='stencil'?'standalone-stencil':'viewer-gerber'),renderProfile:safeKind==='stencil'?'metal-stencil':'pcb',project:p||null};
}
function setWorkspaceContext(next,{documentKind=null,reason=''}={}){
  if(next!=='gerber-viewer'&&next!=='stencil-viewer')return false;
  activeWorkspace=next;
  if(next!=='gerber-viewer'&&viewOrientationActive())forceResetViewOrientation();
  if(documentKind&&['gerber','stencil'].includes(documentKind))activeDocument={...activeDocument,kind:documentKind,renderProfile:documentKind==='stencil'?'metal-stencil':'pcb'};
  document.body.dataset.workspaceContext=activeWorkspace;
  document.body.dataset.documentKind=viewerDocumentKind();
  updateWorkspaceModeLabel?.();
  updateWorkspaceCapabilities?.();
  if(reason)console.debug(`[Workspace] ${next}: ${reason}`);
  return true;
}
function setStandaloneViewerDocument(kind,p,sourceRole){
  activeDocument=createDocumentContext(kind,p,sourceRole);
  if(p){p.__ardenixDocumentKind=activeDocument.kind;p.__ardenixSourceRole=activeDocument.sourceRole;p.__ardenixRenderProfile=activeDocument.renderProfile;}
  activeWorkspace=viewerWorkspaceForKind(activeDocument.kind);
  document.body.dataset.workspaceContext=activeWorkspace;
  document.body.dataset.documentKind=activeDocument.kind;
  captureViewerState();
  updateWorkspaceModeLabel?.();updateWorkspaceCapabilities?.();
}
function captureViewerState(){
  if(!project||workspaceIsCompare())return viewerStateSnapshot;
  viewerStateSnapshot={project,active,scale,offX,offY,orientation:normalizeViewOrientation(),dimensions:dimensions.map(d=>({...d})),selectedDims:[...selectedDims],document:{...activeDocument,project}};
  return viewerStateSnapshot;
}
function restoreViewerState(){
  const s=viewerStateSnapshot;if(!s?.project)return false;
  project=s.project;active=s.active||project.layers?.[0]?.id||null;scale=Number(s.scale)||1;offX=Number(s.offX)||0;offY=Number(s.offY)||0;viewOrientation=normalizeViewOrientation(s.orientation||{});resetViewHistory();syncViewOrientationUi();
  dimensions=Array.isArray(s.dimensions)?s.dimensions.map(d=>({...d})):[];selectedDims=new Set(s.selectedDims||[]);activeDocument={...s.document,project};
  compareOverlaySession=null;compareOriginMode=null;compareOriginHover=null;window.stencilOrientationPreviewActive=false;canvas.style.cursor='default';
  qs('#compareModal')?.classList.remove('show');updateCompareOriginGuide?.();invalidateAllRenderCaches();buildSnapGrid();cacheObjectBounds();buildSpatialIndex();
  renderLayers();updateSummary();syncRightPanelMode();draw();setWorkspaceContext(viewerWorkspaceForKind(activeDocument.kind),{reason:'viewer state restored'});return true;
}
function workspaceActionAllowed(action){
  if(/^(compare-|stencil-|assembly-|repair-|edit-compare-|edit-stencil-)/.test(action)||['phone-share','pcb-3d','import-step','import-stencil','system-test','analyze-dashboard','analyze-report','analyze-outline-validation','analyze-duplicate-geometry','analyze-small-features'].includes(action))return {ok:false,reason:'Bu özellik Viewer Alpha 4.0 kapsamı dışında.'};
  const centralizedGuard=window.ArdenixCompareSessions?.actionAllowed?.(action);
  if(centralizedGuard&&centralizedGuard.ok===false)return centralizedGuard;
  const compare=workspaceIsCompare(),kind=viewerDocumentKind();
  if(['phone-share','pcb-3d','import-step'].includes(action)&&compare)return {ok:false,reason:'3D ve Phone Preview yalnızca Gerber/Stencil Viewer çalışma alanında açılabilir.'};
  if(action==='phone-share'&&kind!=='gerber')return {ok:false,reason:'Phone QR Preview şu anda yalnızca Gerber Viewer dokümanında kullanılabilir.'};
  if(action==='import-step'&&kind!=='gerber')return {ok:false,reason:'STEP / GLB import yalnızca Gerber Viewer içindeki PCB modeli için kullanılabilir.'};
  if((action==='compare-setup'||action==='compare-new'||action==='compare-resume'||action==='compare-open'||action==='compare-layer-map')&&kind==='stencil'&&!compare)return {ok:false,reason:'Stencil Viewer dokümanı Gerber Compare kaynağı olarak kullanılamaz. Stencil Compare kullan.'};
  return {ok:true,reason:''};
}
function updateWorkspaceCapabilities(){
  const compare=workspaceIsCompare(),repair=workspaceIsRepair(),kind=viewerDocumentKind();
  document.body.dataset.workspaceContext=activeWorkspace;document.body.classList.toggle('viewerMenuShell',activeWorkspace.endsWith('-viewer'));
  const setDisabled=(sel,disabled,tip='')=>qsa(sel).forEach(el=>{el.classList.toggle('contextDisabled',!!disabled);el.setAttribute('aria-disabled',disabled?'true':'false');if(tip)el.title=disabled?tip:'';});
  setDisabled('[data-action="phone-share"]',compare||repair||kind!=='gerber','Phone QR Preview yalnızca Gerber Viewer içinde kullanılabilir.');
  setDisabled('[data-action="pcb-3d"]',compare||repair,(compare||repair)?'3D Compare veya Repair çalışma alanında kullanılamaz.':'');
  const previewLabel=qs('#menu3dPreviewLabel');if(previewLabel)previewLabel.textContent=kind==='stencil'?'3D Stencil Preview...':'3D PCB Preview...';
  setDisabled('[data-action="import-step"]',compare||repair||kind!=='gerber','Model import yalnızca Gerber Viewer içinde kullanılabilir.');
  /* Compare menus are rendered centrally by ArdenixCompareSessions.
     Do not gray individual commands here; unavailable commands are hidden. */
  window.ArdenixCompareSessions?.refreshMenus?.();

  const badge=qs('#workspaceContextBadge');if(badge){badge.textContent=activeWorkspace.replaceAll('-',' ').toUpperCase();badge.dataset.kind=kind;}
  const viewBtn=qs('[data-workspace-mode="viewer"]');if(viewBtn)viewBtn.textContent=kind==='stencil'?'Stencil Viewer':'Gerber Viewer';
  window.ArdenixAnalyze?.updateUi?.();
}

window.ArdenixWorkspaceContext={state:()=>({activeWorkspace,activeDocument:{...activeDocument,project:undefined},hasViewerSnapshot:!!viewerStateSnapshot}),setWorkspaceContext,setStandaloneViewerDocument,captureViewerState,restoreViewerState,allowed:workspaceActionAllowed};
function applyStartupActionLayout(mode){
  const files=qs('#startFiles'),stencil=qs('#startStencilFiles'),folder=qs('#startFolder'),formats=qs('#startFormats');
  const cfg={
    gerber:{files:'Gerber / ZIP / RAR Seç',showStencil:false,folder:'Gerber Klasörü Seç',showFolder:true,formats:'Gerber · GBR, GBX, GER, ZIP, RAR, DRL, XLN'},
    '3d':{files:'Gerber / ZIP Seç',showStencil:false,folder:'Gerber Klasörü Seç',showFolder:true,formats:'3D PCB Rendering yalnızca Gerber/PCB dokümanından açılır. Stencil kaynağı bu modda gösterilmez.'},
    compare:{files:'Single Gerber / ZIP Seç',showStencil:false,folder:'Single Gerber Klasörü Seç',showFolder:true,formats:'Önce golden/reference Single Gerber yüklenir; Panel/Revision kaynağı Compare wizard içinde seçilir.'},
    stencil:{files:'PCB Gerber / ZIP Seç',showStencil:false,folder:'PCB Gerber Klasörü Seç',showFolder:true,formats:'Önce PCB Gerber içindeki Top/Bottom Paste yüklenir; Stencil / Elek dosyası bir sonraki wizard adımında seçilir.'},
    'stencil-viewer':{files:'Stencil / Elek Seç',showStencil:false,folder:'',showFolder:false,formats:'Dosya Standalone Stencil rolüyle açılır; normal Gerber otomatik olarak stencil kabul edilmez.'},
    assembly:{files:'Gerber / ZIP Seç',showStencil:false,folder:'Gerber Klasörü Seç',showFolder:true,formats:'Assembly / Placement için PCB Gerber yüklenir. Paste katmanları önerilir; mevcut Pick & Place daha sonra içe aktarılabilir.'},
    ar:{files:'Gerber / ZIP Seç',showStencil:false,folder:'Gerber Klasörü Seç',showFolder:true,formats:'AR Vision yalnızca Gerber/PCB kaynağından hazırlanır.'},
    repair:{files:'Gerber / ZIP Seç',showStencil:false,folder:'Gerber Klasörü Seç',showFolder:true,formats:'Repair / Probe için PCB Gerber ile birlikte güvenilir netlist gerekir: Gerber X2 .Net, IPC-D-356 veya CAD netlist.'}
  }[mode]||null;
  const c=cfg||{};
  if(files){files.textContent=c.files||'Gerber / ZIP Seç';files.dataset.importKind=mode==='stencil-viewer'?'stencil':'gerber';}
  if(stencil){stencil.textContent=c.stencil||'Stencil / Elek Seç';stencil.hidden=!c.showStencil;}
  if(folder){folder.textContent=c.folder||'Gerber Klasörü Seç';folder.hidden=!c.showFolder;}
  if(formats)formats.textContent=c.formats||'';
}
function setStartupMode(mode){
  startupMode='gerber';
  qsa('[data-start-mode]').forEach(b=>b.classList.toggle('active',b.dataset.startMode===startupMode));
  const title=qs('#startDropTitle'),hint=qs('#startDropHint'),modeBar=qs('#uploadModeBar'),modeName=qs('#uploadModeName');
  const copy={
    gerber:['Gerber dosyanızı açın','ZIP/RAR, klasör veya çoklu Gerber/Drill dosyası seçin.','Gerber Viewer'],
    '3d':['3D PCB için Gerber yükle','Gerber yükle; ardından WebGL 3D preview, GLB ve Altium-benzeri kamera kontrolü açılır.','3D PCB Rendering'],
    compare:['Gerber Compare için Single Gerber yükle','Önce golden/reference tekli kartı yükle; wizard panel Gerber adımına geçirecek.','Gerber Compare'],
    stencil:['Stencil Compare için PCB paste datasını yükle','Önce PCB Gerber içindeki Top/Bottom Paste yüklenir; bir sonraki adımda stencil/elek seçilir.','Stencil Compare'],
    'stencil-viewer':['Standalone stencil / elek dosyanı yükle','Bu seçim dosyayı açıkça Stencil Viewer rolüyle açar; normal Gerber hiçbir zaman otomatik metal stencil yapılmaz.','Standalone Stencil Viewer'],
    assembly:['Assembly / Placement için Gerber yükle','Paste veya copper padlerinden komponent oluşturun, paket atayın ve Pick & Place hazırlayın.','Assembly / Placement'],
    ar:['AR Vision için Gerber yükle','Gerber yükle; ardından 3D model hazırlanır ve WebXR / mobil AR akışı açılır.','AR Vision'],
    repair:['Repair / Probe datasını yükle','Bu mod netlist destekli çalışır. Gerber X2 .Net, IPC-D-356 veya CAD netlist gerekecek.','Repair / Probe']
  };
  const c=copy[startupMode]||copy.gerber;
  if(title)title.textContent=c[0];
  if(hint)hint.textContent=c[1];
  if(modeBar)modeBar.hidden=startupMode==='gerber';
  if(modeName)modeName.textContent=c[2]||c[0];
  applyStartupActionLayout(startupMode);
}
function hideStartScreen(){const s=qs('#startScreen');s?.classList.add('hidden');document.body.classList.remove('portalOpen')}
function showStartScreen(){const s=qs('#startScreen');s?.classList.remove('hidden');document.body.classList.add('portalOpen')}

function landingJumpTarget(name){
  return {hero:'#landingHero',modules:'#startModulesSection',upload:'#startUploadSection'}[name]||name;
}
function bindLandingEnhancements(){
  const shell=qs('#startScreen .startShell');
  qsa('[data-start-jump]').forEach(button=>{
    button.onclick=()=>{
      const target=qs(landingJumpTarget(button.dataset.startJump));
      target?.scrollIntoView({behavior:'smooth',block:'start'});
    };
  });
  qsa('[data-landing-action="upload"]').forEach(button=>button.addEventListener('click',()=>{
    const target=qs('#startUploadSection');
    target?.scrollIntoView({behavior:'smooth',block:'center'});
    target?.classList.remove('landingAttention');
    requestAnimationFrame(()=>target?.classList.add('landingAttention'));
    setTimeout(()=>qs('#startFiles')?.focus({preventScroll:true}),650);
  }));
  const reveal=qsa('[data-reveal]');
  if('IntersectionObserver' in window){
    const observer=new IntersectionObserver(entries=>entries.forEach(entry=>{
      if(!entry.isIntersecting)return;
      const delay=Math.max(0,Number(entry.target.dataset.revealDelay)||0);
      setTimeout(()=>entry.target.classList.add('is-visible'),delay);
      observer.unobserve(entry.target);
    }),{root:shell,threshold:.12,rootMargin:'0px 0px -5% 0px'});
    reveal.forEach(item=>observer.observe(item));
  }else reveal.forEach(item=>item.classList.add('is-visible'));
  const updateProgress=()=>{
    if(!shell)return;
    const max=Math.max(1,shell.scrollHeight-shell.clientHeight),ratio=Math.min(1,Math.max(0,shell.scrollTop/max));
    const bar=qs('#landingScrollProgressBar');if(bar)bar.style.width=`${(ratio*100).toFixed(2)}%`;
  };
  shell?.addEventListener('scroll',updateProgress,{passive:true});updateProgress();
}

function resetPendingNativePicker({notify=false}={}){
  pendingCompareSlot=null;
  pendingStencilSlot=null;
  pendingStandaloneImportKind='gerber';
  pendingProjectImportMode='replace';
  pendingImportDisplayName=null;pendingImportTarget52=null;
  pendingStartupModeAfterSelection=null;
  if(notify)msg('Dosya seçimi iptal edildi; mevcut başlangıç ekranı korundu.');
}
function handleNativePickerCancel(){resetPendingNativePicker({notify:true})}
function returnToGeneralStartup(){
  resetPendingNativePicker();
  setStartupMode('gerber');
  const target=qs('#startUploadSection');
  target?.classList.remove('landingAttention');
  requestAnimationFrame(()=>target?.classList.add('landingAttention'));
  setTimeout(()=>qs('#startFiles')?.focus({preventScroll:true}),80);
}
function focusStartupUpload(){
  const target=qs('#startUploadSection');
  target?.scrollIntoView({behavior:'smooth',block:'center'});
  target?.classList.remove('landingAttention');
  requestAnimationFrame(()=>target?.classList.add('landingAttention'));
}
function bindStartScreen(){
  qsa('[data-start-mode]').forEach(b=>b.onclick=()=>{
    const opened=ardenixEnterModule(b.dataset.moduleId||({gerber:'viewer','3d':'pcb3d',compare:'compare',stencil:'stencil',assembly:'assembly',ar:'ar',repair:'repair'}[b.dataset.startMode]||'viewer'));
    if(opened!==false)focusStartupUpload();
  });
  qs('#startFiles')?.addEventListener('click',()=>{
    pendingStandaloneImportKind=qs('#startFiles')?.dataset.importKind==='stencil'?'stencil':'gerber';
    pendingStartupModeAfterSelection=null;
    qs('#fileInput').click();
  });
  qs('#startStencilFiles')?.addEventListener('click',()=>{
    pendingStandaloneImportKind='stencil';
    pendingStartupModeAfterSelection='stencil-viewer';
    qs('#fileInput').click();
  });
  qs('#startFolder')?.addEventListener('click',()=>{pendingStandaloneImportKind='gerber';pendingStartupModeAfterSelection=null;qs('#folderInput').click()});
  qs('#startModeReset')?.addEventListener('click',returnToGeneralStartup);
  qsa('[data-start-open="workspace"]').forEach(button=>button.addEventListener('click',()=>qs('#workspaceInput').click()));
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape'&&document.body.classList.contains('portalOpen')&&startupMode!=='gerber'){
      e.preventDefault();e.stopImmediatePropagation();returnToGeneralStartup();
    }
  },true);
  ardenixSyncModuleUi();
  bindLandingEnhancements();
}
function handleStartupModeAfterLoad(){
  const mode=startupMode;
  startupMode='gerber';
  setStartupMode('gerber');
  if(mode==='compare')setTimeout(()=>openGerberCompareFresh(),120);
  if(mode==='stencil')setTimeout(()=>openStencilComparePanel(),120);
  if(mode==='stencil-viewer')setWorkspaceContext('stencil-viewer',{documentKind:'stencil',reason:'startup standalone stencil'});
  if(mode==='assembly')setTimeout(()=>window.ArdenixAssembly?.open?.(),140);
  if(mode==='3d')setTimeout(()=>window.openPcb3DPanel?.(),140);
  if(mode==='ar')setTimeout(()=>window.openPcb3DPanel?.(),140);
  if(mode==='repair')setTimeout(()=>openRepairAssistPlaceholder(),140);
}

function workspaceModeKey(){
  return {'gerber-viewer':'viewer','stencil-viewer':'viewer','gerber-compare':'compare','stencil-compare':'stencil','assembly-placement':'assembly','repair-probe':'repair'}[activeWorkspace]||'viewer';
}

function projectCamDateName(date=new Date()){
  const d=String(date.getDate()).padStart(2,'0'),m=String(date.getMonth()+1).padStart(2,'0'),y=date.getFullYear();
  return `ProjectCam${d}${m}${y}`;
}
function projectNameFromFile(name){
  const raw=String(name||'').split(/[\/]/).pop().replace(/\.(arxcam|zip|json|gbr|ger|gbx)$/i,'').trim();
  return raw||'';
}
function workspaceProjectLabel(){
  if(workspaceProjectName)return workspaceProjectName;
  if(workspaceFileName)return projectNameFromFile(workspaceFileName)||'Aktif proje yok';
  if(project)return projectCamDateName();
  return 'Aktif proje yok';
}
function updateWorkspaceModeLabel(){
  const label=workspaceModeLabel(),el=qs('#workspaceModeLabel');
  if(el)el.textContent='CAM Workspace';
  const projectEl=qs('#workspaceProjectChip');if(projectEl){const value=workspaceProjectLabel();projectEl.toggleAttribute('data-i18n-raw',value!=='Aktif proje yok');projectEl.textContent=value;}
  const key=workspaceModeKey();qsa('[data-workspace-mode]').forEach(b=>b.classList.toggle('active',b.dataset.workspaceMode===key));
  updateWorkspaceCapabilities?.();
}

function showOverlay(title,text){qs('#loadTitle').textContent=title;qs('#loadText').textContent=text||'';qs('#overlay').classList.add('show')}
function hideOverlay(){qs('#overlay').classList.remove('show')}

let fileProcessState={xhr:null,jobId:null,pollTimer:null,cancelled:false,startedAt:0,context:null};
const FILE_STAGE_ORDER=['upload','extract','scan','parse','finalize','ready'];
function importContext(){
  if(pendingCompareSlot==='reference')return {title:'Single Gerber yükleniyor',label:'Single / Golden Gerber'};
  if(pendingCompareSlot==='panel')return {title:'Panel Gerber yükleniyor',label:'Panel / Revision Gerber'};
  if(pendingStencilSlot==='pcb')return {title:'PCB Paste yükleniyor',label:'PCB Paste / Gerber'};
  if(pendingStencilSlot==='stencil')return {title:'Stencil / GBX yükleniyor',label:'Stencil / Elek Gerber'};
  if(pendingStandaloneImportKind==='stencil')return {title:'Stencil Viewer datası yükleniyor',label:'Standalone Stencil / Elek'};
  if(pendingProjectImportMode==='merge-source')return {title:'Mevcut kaynağa katman ekleniyor',label:'Katman ekleme'};
  if(pendingProjectImportMode==='append-stencil')return {title:'Stencil kaynağı yükleniyor',label:'Bağımsız stencil'};
  if(pendingProjectImportMode==='append-drill')return {title:'Drill / Rout katmanları ekleniyor',label:'Mevcut projeye ek kaynak'};
  if(pendingProjectImportMode==='append-gerber')return {title:'Gerber katmanları ekleniyor',label:'Mevcut projeye ek kaynak'};
  return {title:'Gerber projesi yükleniyor',label:'Gerber / Drill Project'};
}
function compactFileNames(files){if(!files?.length)return '-';const first=files[0].webkitRelativePath||files[0].name||'Dosya';return files.length>1?`${first} + ${files.length-1} dosya`:first}
function importGroupDisplayName(files){
  if(!files?.length)return null;
  const rel=String(files[0].webkitRelativePath||'');
  if(rel.includes('/'))return rel.split('/')[0]||null;
  const clean=n=>String(n||'').replace(/\.(zip|rar|7z|gbr|gbx|ger|pho|art|gtl|gbl|gto|gbo|gts|gbs|gtp|gbp|gko|gm\d+|drl|xln|exc|rou|route)$/i,'');
  if(files.length===1)return clean(files[0].name)||files[0].name;
  const bases=files.map(f=>clean(f.name)).filter(Boolean);
  if(bases.length&&bases.every(x=>x===bases[0]))return bases[0];
  let prefix=bases[0]||'';
  for(const b of bases.slice(1)){while(prefix&&!b.startsWith(prefix))prefix=prefix.slice(0,-1)}
  prefix=prefix.replace(/[._\-\s]+$/,'');
  return prefix.length>=4?prefix:`Ek Kaynak ${Date.now().toString().slice(-6)}`;
}
function sourceGroupSafeId(name,index=1){const slug=String(name||'source').toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-+|-+$/g,'').slice(0,38)||'source';return `src-${index}-${slug}`}
function ensureProjectSourceGroups(p=project){
  if(!p||!Array.isArray(p.layers))return [];
  if(!Array.isArray(p.sourceGroups)||!p.sourceGroups.length){
    const name=String(p.__ardenixImportDisplayName||p.displayName||p.projectId||'Ana Gerber Projesi');
    const id=sourceGroupSafeId(name,1);
    p.sourceGroups=[{id,name,sourceProjectId:p.projectId||name,importKind:p.__ardenixDocumentKind==='stencil'?'stencil':'gerber',layerIds:[],transform:{offsetX:0,offsetY:0,rotation:0,mirrorX:false,mirrorY:false,matrix:[1,0,0,1,0,0]}}];
  }
  const known=new Map(p.sourceGroups.map(g=>[g.id,g]));
  const fallback=p.sourceGroups[0];
  for(const g of p.sourceGroups){
    g.layerIds=[];
    if(!g.transform||typeof g.transform!=='object')g.transform={offsetX:0,offsetY:0,rotation:0,mirrorX:false,mirrorY:false,matrix:[1,0,0,1,0,0]};
    g.transform.offsetX=Number(g.transform.offsetX)||0;g.transform.offsetY=Number(g.transform.offsetY)||0;
    if(!Array.isArray(g.transform.matrix)||g.transform.matrix.length!==6||g.transform.matrix.some(v=>!Number.isFinite(Number(v))))g.transform.matrix=[1,0,0,1,g.transform.offsetX,g.transform.offsetY];
    else g.transform.matrix=g.transform.matrix.map(Number);
  }
  for(const l of p.layers){
    if(!l.sourceGroupId||!known.has(l.sourceGroupId)){l.sourceGroupId=fallback.id;l.sourceGroupName=fallback.name;l.sourceProjectId=fallback.sourceProjectId}
    const g=known.get(l.sourceGroupId)||fallback;g.layerIds.push(l.id);l.sourceGroupName=g.name;l.sourceProjectId=g.sourceProjectId;
  }
  return p.sourceGroups;
}
function isOutlineLayer(l){
  const n=String(l?.name||'').toLowerCase();
  return l?.kind==='outline'||/(^|[._\-\s])(gko|outline|profile|edge|rout|route|mill|cevre|çevre|contour|board[_ -]?(?:edge|outline|cut))([._\-\s]|$)/i.test(n);
}
function mergeLayerBounds(layers){
  let b=null;
  for(const l of layers||[]){const lb=layerBounds(l);if(!lb)continue;b=b?{minX:Math.min(b.minX,lb.minX),minY:Math.min(b.minY,lb.minY),maxX:Math.max(b.maxX,lb.maxX),maxY:Math.max(b.maxY,lb.maxY)}:{...lb};}
  return b;
}
function recomputeProjectSummary(p=project){
  if(!p||!Array.isArray(p.layers))return;
  let objectCount=0;
  for(const l of p.layers)objectCount+=Number(l.objectCount??l.objects?.length??0)||0;
  const dataBounds=mergeLayerBounds(p.layers)||{minX:0,minY:0,maxX:1,maxY:1};
  const outlines=p.layers.filter(isOutlineLayer).map(l=>({l,b:layerBounds(l)})).filter(x=>x.b);
  const outer=outlines.sort((a,b)=>((b.b.maxX-b.b.minX)*(b.b.maxY-b.b.minY))-((a.b.maxX-a.b.minX)*(a.b.maxY-a.b.minY)))[0]||null;
  const boardBounds=outer?{...outer.b}:null;
  p.summary={...(p.summary||{}),layerCount:p.layers.length,objectCount,bounds:dataBounds,dataBounds,boardBounds,fitBounds:boardBounds||dataBounds,boardOutlineLayer:outer?.l?.name||null,
    widthMm:boardBounds?Math.max(0,boardBounds.maxX-boardBounds.minX):0,
    heightMm:boardBounds?Math.max(0,boardBounds.maxY-boardBounds.minY):0,
    dataWidthMm:Math.max(0,dataBounds.maxX-dataBounds.minX),dataHeightMm:Math.max(0,dataBounds.maxY-dataBounds.minY),
    boundsSource:boardBounds?'outline_outer':'none'};
}
function appendImportedProject(incoming,{kind='gerber',displayName=null,targetId=null}={}){
  if(!project||!incoming?.layers?.length)return false;
  ensureProjectSourceGroups(project);
  const target=targetId?project.sourceGroups.find(g=>g.id===targetId):null;
  if(targetId&&(!target||target.locked||!affineIsIdentity(sourceGroupMatrix(target)))){msg('Katman eklenemedi: kaynak bulunamadı, kilitli veya dönüşümü var. Yeni kaynak olarak ekle.');return false;}
  const name=String(target?.name||displayName||incoming.projectId||`Ek Kaynak ${project.sourceGroups.length+1}`);
  let id=target?.id||sourceGroupSafeId(name,project.sourceGroups.length+1),n=2;if(!target)while(project.sourceGroups.some(g=>g.id===id))id=`${sourceGroupSafeId(name,project.sourceGroups.length+1)}-${n++}`;
  const existingIds=new Set(project.layers.map(l=>l.id));
  const layers=incoming.layers.map((src,index)=>{const l=JSON.parse(JSON.stringify(src,projectJsonReplacer));preparePackedProject({layers:[l]});const originalId=l.id||`layer-${index+1}`;let next=`${id}::${originalId}`,i=2;while(existingIds.has(next))next=`${id}::${originalId}-${i++}`;existingIds.add(next);l.id=next;l.sourceLayerId=originalId;l.sourceGroupId=id;l.sourceGroupName=name;l.sourceProjectId=target?.sourceProjectId||incoming.projectId||name;l.visible=true;if(target)l.geometryRevision=Math.max(1,Number(l.geometryRevision)||0);l.opacity=Number.isFinite(Number(l.opacity))?Number(l.opacity):1;return l});
  const group={id,name,sourceProjectId:incoming.projectId||name,importKind:kind,layerIds:layers.map(l=>l.id),importedAt:new Date().toISOString(),sourceSummary:incoming.summary||null,transform:{offsetX:0,offsetY:0,rotation:0,mirrorX:false,mirrorY:false,matrix:[1,0,0,1,0,0]}};
  window.ArdenixRendererV2?.registerImportedLayers?.(incoming,layers);
  project.layers.push(...layers);if(target)target.layerIds.push(...layers.map(l=>l.id));else project.sourceGroups.push(group);project.geometryRevision=(Number(project.geometryRevision)||0)+1;recomputeProjectSummary(project);active=layers[0]?.id||active;toolbarLayerFocus=active;layerStepIndex=-1;onlyActive=false;savedLayerVisibility=null;dcodeFilter=null;auditVisible=false;collapsedSourceGroups.delete(id);
  // Single-source Renderer V2 has GPU buffers for the *previous* project only.
  // Its binary job cannot contain appended sources; retire that presentation
  // before showing the merged two-source preview.
  window.ArdenixRendererV2?.setProject?.(null);
  invalidateAllRenderCaches();
  // A V10.6.23 regression left the merged project blank while a full Worker
  // resync was pending.  Preserve visual feedback: fit BOTH source geometries
  // without modifying their coordinates, draw a cheap outline preview first,
  // then progressively replace it with the completed composite.  The single
  // Gerber direct-GPU fast path remains unchanged.
  buildSnapGrid();cacheObjectBounds();buildSpatialIndex();
  fitData();renderLayers();updateSummary();updateInspector();updateWorkspacePanel();
  // A merged project must not reuse the immutable direct binary of job #1.
  renderWorkerStartProjectSync(project);
  const previewActive=startDeferredBoardRender('source-append');
  if(previewActive)armInitialBoardCompletion(project);
  else draw();
  if(window.ArdenixRendererV2?.experimentalEnabled?.())window.ArdenixRendererV2.setProject(project);
  markViewerDocumentDirty(`${kind} source appended`);captureViewerState();
  window.ArdenixTransformUI511?.selectIds?.(target?project.layers.filter(l=>l.sourceGroupId===id).map(l=>l.id):layers.map(l=>l.id));
  msg(`${name}: ${layers.length} katman eklendi. Tüm kaynaklar görünümde; önizlemeden tam çizime geçiliyor.`);return true;
}
function sourceGroupsForRender(){return ensureProjectSourceGroups(project).map(g=>({...g,layers:project.layers.filter(l=>l.sourceGroupId===g.id)})).filter(g=>g.layers.length)}
function toggleSourceGroupCollapsed(id){collapsedSourceGroups.has(id)?collapsedSourceGroups.delete(id):collapsedSourceGroups.add(id);renderLayers()}
function toggleSourceGroupVisibility(id,visible){if(!project)return;const snap=beginResponsiveBoardTransition();markViewerDocumentDirty('source group visibility');const changed=project.layers.filter(x=>x.sourceGroupId===id);for(const l of changed)l.visible=!!visible;refreshVisibilityInteractionIndexes(changed);renderLayers();updateInspector();finishResponsiveBoardTransition(snap)}
function sourceGroupById(id){return ensureProjectSourceGroups(project).find(g=>g.id===id)||null}
function sourceGroupLayers(id){return project?.layers?.filter(l=>l.sourceGroupId===id)||[]}
function sourceGroupCanMove(id){const g=sourceGroupById(id);return !!g&&g.importKind!=='drill'}
function invalidateObjectGeometryCache(o){
  if(!o)return;
  delete o._bounds;delete o._bb;delete o._sid;
}
function invalidateLayerGeometryCache(l){
  if(!l)return;
  delete l.bounds;delete l._boundsAtGeometryRevision;delete l._spatial;delete l._webglSafeCached;delete l._webglSafeRevision;
  l.geometryRevision=(Number(l.geometryRevision)||0)+1;
}
function affineIdentity(){return [1,0,0,1,0,0]}
// Only axis-aligned rigid transforms preserve all supported primitive types.
// Validate once per committed edit; never in pointer/render loops.
function validCamAffine(m){
  if(!Array.isArray(m)||m.length!==6||!m.every(Number.isFinite))return false;
  const [a,b,c,d]=m;
  return [a,b,c,d].every(v=>v===-1||v===0||v===1)&&a*a+b*b===1&&c*c+d*d===1&&a*c+b*d===0;
}
function affineApply(m,p){return {x:m[0]*p.x+m[2]*p.y+m[4],y:m[1]*p.x+m[3]*p.y+m[5]}}
function affineMultiply(after,before){return [after[0]*before[0]+after[2]*before[1],after[1]*before[0]+after[3]*before[1],after[0]*before[2]+after[2]*before[3],after[1]*before[2]+after[3]*before[3],after[0]*before[4]+after[2]*before[5]+after[4],after[1]*before[4]+after[3]*before[5]+after[5]]}
function affineInverse(m){const det=m[0]*m[3]-m[1]*m[2];if(Math.abs(det)<1e-12)return affineIdentity();const a=m[3]/det,b=-m[1]/det,c=-m[2]/det,d=m[0]/det;return [a,b,c,d,-a*m[4]-c*m[5],-b*m[4]-d*m[5]]}
function affineIsIdentity(m){const i=affineIdentity();return m.every((v,n)=>Math.abs(v-i[n])<1e-9)}
function sourceGroupMatrix(g){const m=g?.transform?.matrix;return Array.isArray(m)&&m.length===6&&m.every(v=>Number.isFinite(Number(v)))?m.map(Number):[1,0,0,1,Number(g?.transform?.offsetX)||0,Number(g?.transform?.offsetY)||0]}
function affineTransformState(m,preferred={}){
  const a=Number(m?.[0])||0,b=Number(m?.[1])||0,c0=Number(m?.[2])||0,d=Number(m?.[3])||0;let best=null;
  for(let q=0;q<4;q++){const angle=q*Math.PI/2,co=Math.round(Math.cos(angle)),sn=Math.round(Math.sin(angle));for(const mx of [false,true])for(const my of [false,true]){const sx=mx?-1:1,sy=my?-1:1,cand=[co*sx,sn*sx,-sn*sy,co*sy],err=(cand[0]-a)**2+(cand[1]-b)**2+(cand[2]-c0)**2+(cand[3]-d)**2;let pref=0;if('mirrorX'in preferred&&mx!==!!preferred.mirrorX)pref+=.0001;if('mirrorY'in preferred&&my!==!!preferred.mirrorY)pref+=.0001;if(Number.isFinite(Number(preferred.rotation))&&q*90!==((Number(preferred.rotation)%360)+360)%360)pref+=.00005;const score=err+pref;if(!best||score<best.score)best={score,rotation:q*90,mirrorX:mx,mirrorY:my};}}
  return best||{rotation:0,mirrorX:false,mirrorY:false};
}
function affineQuarterRotation(m){return affineTransformState(m).rotation/90}
function affineMirrorX(m){return affineTransformState(m).mirrorX}
function affineMirrorY(m){return affineTransformState(m).mirrorY}
function transformSourceObjectAffine(o,m){
  if(!o)return;
  const pt=(x,y)=>affineApply(m,{x,y});
  if(o.type==='line'){
    const a=pt(o.x1,o.y1),b=pt(o.x2,o.y2);o.x1=a.x;o.y1=a.y;o.x2=b.x;o.y2=b.y;
  }else if(o.type==='poly'&&packedPolyArray(o)){
    const packed=packedPolyArray(o);for(let i=0;i+1<packed.length;i+=2){const q=pt(Number(packed[i]),Number(packed[i+1]));packed[i]=q.x;packed[i+1]=q.y;}
  }else if(o.type==='poly'&&Array.isArray(o.pts)){
    o.pts=o.pts.map(p=>({...p,...pt(p.x,p.y)}));
  }else if(o.type==='rect'){
    const pts=[pt(o.x,o.y),pt(o.x+o.w,o.y),pt(o.x+o.w,o.y+o.h),pt(o.x,o.y+o.h)];
    const xs=pts.map(p=>p.x),ys=pts.map(p=>p.y);o.x=Math.min(...xs);o.y=Math.min(...ys);o.w=Math.max(...xs)-o.x;o.h=Math.max(...ys)-o.y;
  }else if(o.type==='oval'){
    const c=pt(o.x,o.y),quarter=Math.abs(m[0])<.5;o.x=c.x;o.y=c.y;if(quarter){const w=o.w;o.w=o.h;o.h=w}
  }else if(Number.isFinite(o.x)&&Number.isFinite(o.y)){
    const c=pt(o.x,o.y);o.x=c.x;o.y=c.y;
  }
  if(Array.isArray(o.points))o.points=o.points.map(p=>({...p,...pt(p.x,p.y)}));
  invalidateObjectGeometryCache(o);
}
function sourceMoveOperationMatrix(st,target){
  const q=((Number(st?.rotationQuarter)||0)%4+4)%4,angle=q*Math.PI/2,c=Math.round(Math.cos(angle)),sn=Math.round(Math.sin(angle)),sx=st?.mirrorX?-1:1,sy=st?.mirrorY?-1:1,s=st.sourcePoint;
  const a=c*sx,b=sn*sx,cc=-sn*sy,d=c*sy;
  return [a,b,cc,d,target.x-a*s.x-cc*s.y,target.y-b*s.x-d*s.y];
}
function translateSourceObject(o,dx,dy){transformSourceObjectAffine(o,[1,0,0,1,dx,dy])}
const transformPerfHistory=[];
window.ArdenixTransformDiagnostics={
  record(item){transformPerfHistory.push({...item,at:new Date().toISOString()});if(transformPerfHistory.length>24)transformPerfHistory.shift()},
  last(){return transformPerfHistory.at(-1)||null},history(){return transformPerfHistory.slice()}
};
// Keep measurement anchors in the same world coordinate system as their layer.
function transformMeasurementsForLayers(ids,m){
  const changed=new Set(ids),quarter=Math.abs(m[0])<.5;
  const point=p=>{if(p&&Number.isFinite(p.x)&&Number.isFinite(p.y))Object.assign(p,affineApply(m,p));};
  const sides={top:[0,1],bottom:[0,-1],left:[-1,0],right:[1,0]};
  const transformSide=side=>{const v=sides[side];if(!v)return side;const x=m[0]*v[0]+m[2]*v[1],y=m[1]*v[0]+m[3]*v[1];return Math.abs(x)>Math.abs(y)?(x>0?'right':'left'):(y>0?'top':'bottom');};
  for(const d of dimensions){
    const source=d.sourceLayerId||d.target?.layerId||d.referenceLayerIds?.[0];
    const refs=d.referenceLayerIds||[];
    const fallback=source||(refs.length===1?refs[0]:null);
    let touched=false;
    if(d.target&&changed.has(d.target.layerId||fallback)){
      const t=d.target;point(t);
      if([t.minX,t.minY,t.maxX,t.maxY].every(Number.isFinite)){
        const corners=[affineApply(m,{x:t.minX,y:t.minY}),affineApply(m,{x:t.maxX,y:t.maxY}),affineApply(m,{x:t.minX,y:t.maxY}),affineApply(m,{x:t.maxX,y:t.minY})];
        t.minX=Math.min(...corners.map(p=>p.x));t.maxX=Math.max(...corners.map(p=>p.x));t.minY=Math.min(...corners.map(p=>p.y));t.maxY=Math.max(...corners.map(p=>p.y));
        if(quarter&&Number.isFinite(t.w)&&Number.isFinite(t.h))[t.w,t.h]=[t.h,t.w];
      }
      if(quarter&&Number.isFinite(t.rx)&&Number.isFinite(t.ry)){
        if(Math.abs(t.rx-t.ry)>1e-12){if(d.radialAxis==='y')delete d.radialAxis;else d.radialAxis='y';}
        [t.rx,t.ry]=[t.ry,t.rx];
      }
      if(d.labels){for(const part of ['width','height','radial'])if(d.labels[part]?.side)d.labels[part].side=transformSide(d.labels[part].side);if(quarter){const w=d.labels.width,h=d.labels.height;if(h)d.labels.width=h;else delete d.labels.width;if(w)d.labels.height=w;else delete d.labels.height;}}
      touched=true;
    }
    if(d.a&&d.b){
      const moveA=changed.has(d.a.layerId||fallback),moveB=changed.has(d.b.layerId||fallback);
      if(moveA)point(d.a);if(moveB)point(d.b);
      if(moveA&&moveB&&quarter){if(d.kind==='horizontal')d.kind='vertical';else if(d.kind==='vertical')d.kind='horizontal';}
      touched||=moveA||moveB;
    }
    if(touched)delete d._labelHits;
  }
  // An unfinished measurement must not reuse a pre-transform snap point.
  measureStart=null;measureHover=null;snapMarker=null;snapGuide=null;
}
function refreshAfterSourceTransform(reason='source group transform',affineEdit=null){
  if(!project)return;
  const perf0=typeof performance!=='undefined'?performance.now():0;
  project.geometryRevision=(Number(project.geometryRevision)||0)+1;
  recomputeProjectSummary(project);
  // A rigid edit can reuse verified original GPU buffers with a layer-local camera.
  // Other changes, incomplete builds and incompatible workspaces keep the legacy path.
  if(affineEdit&&window.ArdenixRendererV2?.retainAffineEdit?.(project,affineEdit.ids,affineEdit.matrix)){
    invalidateAllRenderCaches();deferredBoardPreview=null;
    buildSpatialIndex();buildSnapGrid();renderLayers();updateSummary();updateInspector();draw();
    window.ArdenixTransformDiagnostics?.record?.({kind:'render-sync',reason,gpuRetained:true,refreshMs:+((typeof performance!=='undefined'?performance.now():0)-perf0).toFixed(2)});
    captureViewerState();markViewerDocumentDirty(reason);return;
  }
  // Preserve the most recent detailed frame while the live Worker builds new geometry.
  // On the first immutable V2 transform no CPU frame may exist; the bounded
  // pad-centre silhouette below is used instead of an empty board rectangle.
  const previousPreview=copyBoardPreviewSource();
  // V10.6.29: the immutable binary V2 geometry describes the original upload.
  // A layer-only Rotate/Mirror changes the live coordinates while leaving the
  // source job id unchanged. Retire that OLD GPU presentation before any draw
  // or subsequent visibility toggle; do not rebuild V2 from the stale binary.
  window.ArdenixRendererV2?.setProject?.(null);
  invalidateAllRenderCaches();
  deferredBoardPreview=null;
  // Ensure an earlier resident frame cannot mask the newly drawn geometry.
  residentPresentation.active=false;
  residentPresentation.persistentFinal=false;
  setMainCanvasPresentationHidden(false);
  if(residentPresentation.canvas)residentPresentation.canvas.style.opacity='0.001';
  if(residentPresentation.guard)residentPresentation.guard.style.visibility='hidden';
  // Re-sync all layers with CURRENT client coordinates (not job #1 binary).
  renderWorkerStartProjectSync(project);
  // Rebuild only the transformed layer(s). buildLayerSpatialIndex computes any
  // missing object bounds itself; a redundant all-layer bounds walk is not needed.
  buildSpatialIndex();buildSnapGrid();
  renderLayers();updateSummary();updateInspector();
  // Heavy panels must show a visible preview while their new tiles are built.
  const deferred=startDeferredBoardRender('layer-geometry-transform',previousPreview);
  if(deferred)armInitialBoardCompletion(project);
  else draw();
  const refreshMs=(typeof performance!=='undefined'?performance.now():0)-perf0;
  window.ArdenixTransformDiagnostics?.record?.({kind:'render-sync',reason,refreshMs:+refreshMs.toFixed(2),deferred});
  captureViewerState();markViewerDocumentDirty(reason);
}
function applySourceGroupAffine(id,m,{quiet=false,reason='source group transformed',stateHint=null}={}){
  const g=sourceGroupById(id);if(!g||!validCamAffine(m))return false;
  cancelZoomPreview();cancelProgressiveRefine();
  const movedLayers=sourceGroupLayers(id);if(!movedLayers.length)return false;
  for(const l of movedLayers){
    for(const o of l.objects||[])transformSourceObjectAffine(o,m);
    invalidateLayerGeometryCache(l);
  }
  g.transform=g.transform||{offsetX:0,offsetY:0,rotation:0,mirrorX:false,mirrorY:false,matrix:affineIdentity()};
  const cumulative=affineMultiply(m,sourceGroupMatrix(g));
  const state=affineTransformState(cumulative,stateHint||g.transform||{});g.transform.matrix=cumulative;g.transform.offsetX=cumulative[4];g.transform.offsetY=cumulative[5];g.transform.rotation=state.rotation;g.transform.mirrorX=state.mirrorX;g.transform.mirrorY=state.mirrorY;
  g.geometryRevision=(Number(g.geometryRevision)||0)+1;
  const ids=movedLayers.map(l=>l.id);
  if(typeof transformMeasurementsForLayers==='function')transformMeasurementsForLayers(ids,m);
  refreshAfterSourceTransform(reason,{ids,matrix:m});
  if(!quiet)msg(`${g.name} dönüşümü uygulandı. X ${g.transform.offsetX.toFixed(3)} mm · Y ${g.transform.offsetY.toFixed(3)} mm · R ${g.transform.rotation}°${g.transform.mirrorX?' · Mirror X':''}${g.transform.mirrorY?' · Mirror Y':''}.`);
  return true;
}
function applySourceGroupTranslation(id,dx,dy,{quiet=false}={}){
  if(!Number.isFinite(dx)||!Number.isFinite(dy))return false;
  return applySourceGroupAffine(id,[1,0,0,1,dx,dy],{quiet,reason:'source group moved'});
}
function resetSourceGroupTransform(id){
  const g=sourceGroupById(id);if(!g)return;const current=sourceGroupMatrix(g);
  if(!validCamAffine(current)){msg(`${g.name}: geçersiz dönüşüm; kaynak korunuyor.`);return;}
  if(affineIsIdentity(current)){msg(`${g.name}: kaynak zaten orijinal koordinatlarında.`);return}
  cancelSourceGroupMove(false);if(!applySourceGroupAffine(id,affineInverse(current),{quiet:true,reason:'source group transform reset'}))return;
  g.transform={...(g.transform||{}),offsetX:0,offsetY:0,rotation:0,mirrorX:false,mirrorY:false,matrix:affineIdentity()};renderLayers();msg(`${g.name}: taşıma, döndürme, Mirror X ve Mirror Y sıfırlandı.`);
}
// Source aligner: a single closest pad/drill centre per cursor position.
// Do not use the 200+ poly corners/midpoints/line endpoints of SmartMeasure:
// those belong to measuring, not whole-source registration.
function snapPointForSourceGroup(p,groupId=null,excludeGroupId=null){
  if(!project)return {point:p,snapped:false};
  const px=p.x*scale+offX,py=-p.y*scale+offY,limit=12,limit2=limit*limit;
  let best=null,bestD=limit2;
  for(const {l,o} of nearbySnapObjects(p,limit/Math.max(scale,1e-6))){
    if(!l.visible)continue;
    if(groupId&&l.sourceGroupId!==groupId)continue;
    if(excludeGroupId&&l.sourceGroupId===excludeGroupId)continue;
    if(o.type!=='circle'&&o.type!=='oval'&&o.type!=='rect')continue;
    if(!objectNearScreenPoint(o,px,py,limit))continue;
    const c=o.type==='rect'?{x:o.x+o.w/2,y:o.y+o.h/2,kind:'center'}:{x:o.x,y:o.y,kind:'center'};
    const sx=c.x*scale+offX,sy=-c.y*scale+offY,d=(sx-px)*(sx-px)+(sy-py)*(sy-py);
    if(d<bestD){bestD=d;best=c;}
  }
  return best?{point:best,snapped:true}:{point:p,snapped:false};
}
// A click outside a Gerber source must never silently translate the whole
// panel hundreds of millimetres. Validate within the visible source outline;
// allow a small screen-space border tolerance for outline clicks.
function sourceMoveClickInGroup(p,groupId=null,excludeGroupId=null){
  if(!project||!Number.isFinite(p?.x)||!Number.isFinite(p?.y))return false;
  const margin=8/Math.max(scale,1e-6);
  return project.layers.some(l=>{
    if(!l.visible)return false;
    if(groupId&&l.sourceGroupId!==groupId)return false;
    if(excludeGroupId&&l.sourceGroupId===excludeGroupId)return false;
    const b=layerBounds(l);if(!b)return false;
    return p.x>=b.minX-margin&&p.x<=b.maxX+margin&&p.y>=b.minY-margin&&p.y<=b.maxY+margin;
  });
}
function captureSourceGroupMoveVisibility(){
  return (project?.layers||[]).map(l=>({id:l.id,visible:!!l.visible}));
}
function sourceMoveSavedVisible(st,layer){
  const saved=st?.visibilityBefore?.find(x=>x.id===layer.id);
  return saved?!!saved.visible:!!layer.visible;
}
function sourceMoveEffectiveVisible(st,layer){
  if(layer?.sourceGroupId===st?.groupId&&Array.isArray(st?.effectiveSourceLayerIds))return st.effectiveSourceLayerIds.includes(layer.id);
  return sourceMoveSavedVisible(st,layer);
}
// V10.6.22: Source Move is a non-destructive, visual-only two-point workflow.
// Never hide a source or target group when choosing the origin / destination:
// doing so caused a blank canvas, invalidated costly render caches and made
// large panels appear to disappear during a move.
function setSourceGroupMoveStageVisibility(st,stage){
  if(!st)return;
  st.stage=stage;
  updateSourceGroupMoveGuide();
  // Visibility, object buffers and the board cache intentionally stay intact.
}
function restoreSourceGroupMoveVisibility(st){
  // Nothing to restore: starting/picking a move no longer changes layer.visible.
  updateSourceGroupMoveGuide();
}
function updateSourceGroupMoveGuide(){
  const guide=document.getElementById('sourceMoveGuide');if(!guide)return;
  const st=sourceGroupMoveState;
  if(!st){guide.hidden=true;return}
  const name=sourceGroupById(st.groupId)?.name||'Kaynak';
  const title=guide.querySelector('strong'),instructions=guide.querySelector('span');
  if(title)title.textContent=st.stage==='source'?'1 / 2 · Kaynak origin seç':'2 / 2 · Hedef noktasını seç';
  if(instructions)instructions.textContent=st.stage==='source'
    ?`${name}: kaynak üzerindeki pad/delik merkezini seç (tek snap). Diğer noktalara serbest tıklayabilirsin.`
    :'HEDEF: Diğer görünür Gerber üzerinde bir noktaya tıkla. Kaynak dışında tıklama işlemi gerçekleştirmez. Space: 90° · X/Y: Mirror · Esc: İptal.';
  guide.hidden=false;
}
function sourceGroupMoveBounds(st){
  let b=null;for(const l of sourceGroupLayers(st.groupId)){if(!sourceMoveEffectiveVisible(st,l))continue;const lb=layerBounds(l);if(!lb)continue;b=b?{minX:Math.min(b.minX,lb.minX),minY:Math.min(b.minY,lb.minY),maxX:Math.max(b.maxX,lb.maxX),maxY:Math.max(b.maxY,lb.maxY)}:{...lb}}
  return b;
}
// The former 4096px / all-objects Canvas ghost was removed. It synchronously
// repainted thousands of polygons on the input thread, freezing Source Move.
// Target previews now draw only a transformed lightweight bounds outline.
function updateSourceGroupMoveTransform(kind){
  const st=sourceGroupMoveState;if(!st||st.stage!=='target')return false;
  if(kind==='rotate')st.rotationQuarter=((Number(st.rotationQuarter)||0)+1)%4;
  else if(kind==='mirrorX')st.mirrorX=!st.mirrorX;else if(kind==='mirrorY')st.mirrorY=!st.mirrorY;else return false;
  const r=st.rotationQuarter*90;msg(`Taşıma önizleme: R ${r}°${st.mirrorX?' · Mirror X açık':''}${st.mirrorY?' · Mirror Y açık':''}. Space: +90° · X: Mirror X (Sol ↔ Sağ) · Y: Mirror Y (Üst ↔ Alt) · Esc: iptal.`);requestDraw();return true;
}
function startSourceGroupMove(id){
  if(sourceGroupMoveState){
    const same=sourceGroupMoveState.groupId===id;
    cancelSourceGroupMove(false);
    if(same){msg('Kaynak taşıma iptal edildi.');return}
  }
  if(!sourceGroupCanMove(id)){msg('Drill/Rout kaynağı ayrı kart gibi taşınmaz; ana kaynakla birlikte kullanılır.');return}
  const g=sourceGroupById(id);if(!g)return;
  const overlayBefore=manualOverlayState?.targetId?{targetId:manualOverlayState.targetId}:null;
  if(manualOverlayState)stopManualOverlay(false);
  const sourceLayers=sourceGroupLayers(id),visibleSource=sourceLayers.filter(l=>l.visible);
  if(!visibleSource.length){
    msg(`${g.name}: origin seçimi için önce bu kaynağın en az bir katmanını görünür yap.`);
    restoreSourceMoveOverlay({overlayBefore});return;
  }
  if(!project.layers.some(l=>l.sourceGroupId!==id&&l.visible&&layerBounds(l))){
    msg('Hedef Gerber görünür değil. Önce ANA / diğer kaynak grubunun en az bir katmanını aç.');
    restoreSourceMoveOverlay({overlayBefore});return;
  }
  const visibilityBefore=captureSourceGroupMoveVisibility();
  const effectiveSourceLayerIds=visibleSource.map(l=>l.id);
  const st={groupId:id,stage:'source',sourcePoint:null,hoverPoint:null,snapped:false,rotationQuarter:0,mirrorX:false,mirrorY:false,visibilityBefore,effectiveSourceLayerIds,overlayBefore,previewBounds:null};
  st.previewBounds=sourceGroupMoveBounds(st);
  if(!st.previewBounds){msg(`${g.name}: taşınacak kaynak geometrisi bulunamadı.`);restoreSourceMoveOverlay(st);return}
  sourceGroupMoveState=st;
  setSourceGroupMoveStageVisibility(st,'source');canvas.style.cursor='crosshair';renderLayers();requestDraw();
  msg(`${g.name}: iki Gerber görünür kalacak. 1/2: taşınacak kaynak üzerindeki origin/referans noktasını seç. Esc ile iptal.`);
}
function restoreSourceMoveOverlay(st){
  const targetId=st?.overlayBefore?.targetId;if(!targetId||!project)return;
  startManualOverlay(targetId,{preserveVisibility:true,quick:true,silent:true});
}
function cancelSourceGroupMove(notify=true){
  if(!sourceGroupMoveState)return;
  const st=sourceGroupMoveState;sourceGroupMoveState=null;hideOriginCursorReticle();updateSourceGroupMoveGuide();
  canvas.style.cursor=mode==='measure'?'crosshair':'default';restoreSourceMoveOverlay(st);renderLayers();requestDraw();
  if(notify)msg('Kaynak taşıma iptal edildi. Her iki Gerber ve katman görünürlükleri korundu.');
}
function handleSourceGroupMovePick(e){
  if(!sourceGroupMoveState||e.button!==0)return false;
  const raw=canvasPoint(e).raw,st=sourceGroupMoveState;
  if(st.stage==='source'){
    if(!sourceMoveClickInGroup(raw,st.groupId)){
      msg('Kaynak origin, taşınacak Gerber sınırları içinde olmalı. Yakınlaş ve bir pad/delik merkezi seç.');
      return true;
    }
    const pick=snapPointForSourceGroup(raw,st.groupId);
    st.sourcePoint=pick.point;st.hoverPoint=pick.point;st.snapped=pick.snapped;
    st.rotationQuarter=0;st.mirrorX=false;st.mirrorY=false;
    setSourceGroupMoveStageVisibility(st,'target');requestDraw();
    msg('Kaynak origin seçildi. 2/2: diğer Gerber üzerindeki hedef noktaya tıkla. Mavi çerçeve taşınacak konumu gösterir. Space / X / Y: döndür / aynala · Esc: iptal.');
    return true;
  }
  if(!sourceMoveClickInGroup(raw,null,st.groupId)){
    msg('Hedef geçersiz: diğer görünür Gerber üzerindeki noktayı seç. Taşıma yapılmadı; origin korunuyor.');
    return true;
  }
  const pick=snapPointForSourceGroup(raw,null,st.groupId),target=pick.point,id=st.groupId,
    m=sourceMoveOperationMatrix(st,target),group=sourceGroupById(id),prev=group?.transform||{};
  if(!m.every(Number.isFinite)){
    msg('Taşıma koordinatları geçersiz. Geometri korunuyor.');return true;
  }
  const stateHint={rotation:((Number(prev.rotation)||0)+(Number(st.rotationQuarter)||0)*90)%360,mirrorX:!!prev.mirrorX!==!!st.mirrorX,mirrorY:!!prev.mirrorY!==!!st.mirrorY};
  sourceGroupMoveState=null;hideOriginCursorReticle();updateSourceGroupMoveGuide();
  canvas.style.cursor=mode==='measure'?'crosshair':'default';
  if(!applySourceGroupAffine(id,m,{reason:'source group move/rotate/mirror',stateHint})){
    msg('Taşıma uygulanamadı; kaynak geometrisini kontrol et.');
  }
  restoreSourceMoveOverlay(st);
  return true;
}
function updateSourceGroupMoveHover(raw){
  if(!sourceGroupMoveState)return null;
  const st=sourceGroupMoveState,pick=snapPointForSourceGroup(raw,st.stage==='source'?st.groupId:null,st.stage==='target'?st.groupId:null);
  st.targetValid=st.stage!=='target'||sourceMoveClickInGroup(raw,null,st.groupId);
  st.hoverPoint=pick.point;st.snapped=pick.snapped;canvas.style.cursor=st.targetValid?'crosshair':'not-allowed';requestDraw();return pick;
}
function drawSourceGroupMoveGhost(){
  const st=sourceGroupMoveState,b=st?.previewBounds;
  if(!st||st.stage!=='target'||!st.sourcePoint||!st.hoverPoint||!b||st.targetValid===false)return;
  const m=sourceMoveOperationMatrix(st,st.hoverPoint),corners=[
    {x:b.minX,y:b.minY},{x:b.maxX,y:b.minY},{x:b.maxX,y:b.maxY},{x:b.minX,y:b.maxY}
  ].map(p=>affineApply(m,p)).map(p=>({x:tx(p.x),y:ty(p.y)}));
  ctx.save();ctx.globalCompositeOperation='source-over';ctx.globalAlpha=1;
  ctx.setLineDash([8*devicePixelRatio,5*devicePixelRatio]);
  ctx.lineWidth=2*devicePixelRatio;ctx.strokeStyle='#38bdf8';ctx.fillStyle='rgba(56,189,248,0.075)';
  ctx.beginPath();ctx.moveTo(corners[0].x,corners[0].y);
  for(let i=1;i<corners.length;i++)ctx.lineTo(corners[i].x,corners[i].y);
  ctx.closePath();ctx.fill();ctx.stroke();ctx.setLineDash([]);
  ctx.restore();
}
function drawSourceGroupMoveOverlay(){
  const st=sourceGroupMoveState;if(!st)return;const p=st.hoverPoint||st.sourcePoint;if(!p)return;
  ctx.save();ctx.globalAlpha=1;ctx.lineWidth=1.5*devicePixelRatio;ctx.strokeStyle=st.stage==='source'?'#38bdf8':'#facc15';ctx.fillStyle='rgba(15,23,42,.90)';
  const drawMarker=(pt,color)=>{const x=tx(pt.x),y=ty(pt.y),r=8*devicePixelRatio;ctx.strokeStyle=color;ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.stroke();ctx.beginPath();ctx.moveTo(x-r*1.5,y);ctx.lineTo(x+r*1.5,y);ctx.moveTo(x,y-r*1.5);ctx.lineTo(x,y+r*1.5);ctx.stroke()};
  if(st.sourcePoint){drawMarker(st.sourcePoint,'#38bdf8');if(st.stage==='target'&&p){const x1=tx(st.sourcePoint.x),y1=ty(st.sourcePoint.y),x2=tx(p.x),y2=ty(p.y);ctx.strokeStyle='#facc15';ctx.setLineDash([6*devicePixelRatio,4*devicePixelRatio]);ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();ctx.setLineDash([]);drawMarker(p,'#facc15');const dx=p.x-st.sourcePoint.x,dy=p.y-st.sourcePoint.y,r=(Number(st.rotationQuarter)||0)*90,text=`ΔX ${dx.toFixed(3)} mm  ΔY ${dy.toFixed(3)} mm  ·  R ${r}°${st.mirrorX?'  ·  MX':''}${st.mirrorY?'  ·  MY':''}`;ctx.font=`700 ${12*devicePixelRatio}px Segoe UI,Arial`;const w=ctx.measureText(text).width+18*devicePixelRatio,h=28*devicePixelRatio,mx=(x1+x2)/2,my=(y1+y2)/2;ctx.fillRect(mx-w/2,my-h-10*devicePixelRatio,w,h);ctx.fillStyle='#f8fafc';ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillText(text,mx,my+4*devicePixelRatio)}}else drawMarker(p,'#38bdf8');
  ctx.restore();
}
function overlayLayerMatchKey(l){
  const raw=String(l?.kind||l?.role||l?.name||'').toLowerCase().replace(/[^a-z0-9]+/g,'_');
  if(raw.includes('top_paste')||raw.includes('toppaste'))return 'top_paste';
  if(raw.includes('bottom_paste')||raw.includes('botpaste'))return 'bottom_paste';
  if(raw.includes('top_mask')||raw.includes('topmask'))return 'top_mask';
  if(raw.includes('bottom_mask')||raw.includes('botmask'))return 'bottom_mask';
  if(raw.includes('top_silk')||raw.includes('topsilk'))return 'top_silk';
  if(raw.includes('bottom_silk')||raw.includes('botsilk'))return 'bottom_silk';
  if(raw.includes('outline')||raw.includes('gko')||raw.includes('route'))return 'outline';
  if(raw.includes('drill')||raw.includes('hole'))return 'drill';
  if(raw==='top'||raw.includes('top_copper'))return 'top';
  if(raw==='bottom'||raw.includes('bottom_copper')||raw==='bot')return 'bottom';
  return raw;
}
function enableOverlayCounterparts(primaryId,targetId){
  const a=sourceGroupLayers(primaryId),b=sourceGroupLayers(targetId),av=a.filter(l=>l.visible),bv=b.filter(l=>l.visible);
  if(av.length&&bv.length)return;
  if(!av.length&&bv.length){const keys=new Set(bv.map(overlayLayerMatchKey));let hits=0;for(const l of a){l.visible=keys.has(overlayLayerMatchKey(l));if(l.visible)hits++}if(!hits)for(const l of a)l.visible=true;return}
  if(av.length&&!bv.length){const keys=new Set(av.map(overlayLayerMatchKey));let hits=0;for(const l of b){l.visible=keys.has(overlayLayerMatchKey(l));if(l.visible)hits++}if(!hits)for(const l of b)l.visible=true;return}
  for(const l of [...a,...b])l.visible=true;
}
function startManualOverlay(id,opt={}){
  const groups=ensureProjectSourceGroups(project);if(groups.length<2){msg('Kaynak Overlay için en az iki Gerber kaynağı gerekir.');return}
  const primary=groups[0],target=sourceGroupById(id);if(!target||target.id===primary.id){msg('ANA kaynak ile karşılaştırılacak EK kaynağı seç.');return}
  if(manualOverlayState?.targetId===id){stopManualOverlay();return}
  window.ArdenixTransformUI511?.cancel?.(false);stopManualOverlay(false);cancelSourceGroupMove(false);
  const preserveVisibility=opt.preserveVisibility!==false;
  manualOverlayState={targetId:id,primaryId:primary.id,blend,layerStates:project.layers.map(l=>({id:l.id,visible:l.visible}))};
  for(const l of project.layers){
    const isPrimary=l.sourceGroupId===primary.id,isTarget=l.sourceGroupId===id,saved=manualOverlayState.layerStates.find(x=>x.id===l.id);
    l.visible=(isPrimary||isTarget)&&(preserveVisibility?!!saved?.visible:true);
  }
  enableOverlayCounterparts(primary.id,id);
  blend=true;syncBlendButton();refreshVisibilityInteractionIndexes(project.layers);invalidateSourceOverlayPresentation52();renderLayers();draw();if(!opt.silent)msg('Kaynak Overlay açık: ANA otomatik kırmızı, EK otomatik yeşil, gerçek kesişim turuncu. Bir kaynakta layer kapalıysa diğer kaynaktaki açık layer türlerinin karşılığı geçici olarak eşleştirilir.')
}
function stopManualOverlay(notify=true){
  if(!manualOverlayState)return;window.ArdenixTransformUI511?.cancel?.(false);const st=manualOverlayState;manualOverlayCanvases=null;for(const saved of st.layerStates){const l=project?.layers?.find(x=>x.id===saved.id);if(l)l.visible=saved.visible}blend=st.blend;manualOverlayState=null;syncBlendButton();refreshVisibilityInteractionIndexes(project.layers);invalidateSourceOverlayPresentation52();renderLayers();draw();if(notify)msg('Kaynak Overlay kapatıldı; özgün layer renkleri ve önceki görünürlükler geri geldi.')
}
function alignOverlaySource52(role){const id=role==='A'?manualOverlayState?.primaryId:manualOverlayState?.targetId;if(id)startSourceGroupMove(id);}
function toggleManualOverlay(id){manualOverlayState?.targetId===id?stopManualOverlay():startManualOverlay(id)}
function sourceGroupTransformText(g){const m=sourceGroupMatrix(g);if(affineIsIdentity(m))return '';const x=m[4],y=m[5],r=Number(g?.transform?.rotation)||affineQuarterRotation(m)*90,mx=!!g?.transform?.mirrorX,my=!!g?.transform?.mirrorY;return ` · X ${x.toFixed(2)} · Y ${y.toFixed(2)} mm${r?` · R ${r}°`:''}${mx?' · MX':''}${my?' · MY':''}`}
function resetFileProcessStages(){qsa('#fileProcessStages [data-stage]').forEach(x=>x.classList.remove('active','done'))}
function setFileProcessStage(stage){if(stage==='prepare')stage='extract';const idx=FILE_STAGE_ORDER.indexOf(stage);qsa('#fileProcessStages [data-stage]').forEach(x=>{const i=FILE_STAGE_ORDER.indexOf(x.dataset.stage);x.classList.toggle('done',idx>i||stage==='ready');x.classList.toggle('active',i===idx&&stage!=='ready')})}
function showFileProcess(context,name,totalFiles=0){
  const ov=qs('#fileProcessOverlay'),card=ov?.querySelector('.fileProcessCard');if(!ov||!card)return;
  fileProcessState={xhr:null,jobId:null,pollTimer:null,cancelled:false,startedAt:performance.now(),context};
  card.classList.remove('success','error');qs('#fileProcessEyebrow').textContent='FILE PROCESSING';qs('#fileProcessTitle').textContent=context?.title||'Dosya hazırlanıyor';qs('#fileProcessName').textContent=name||'-';qs('#fileProcessPercent').textContent='0%';qs('#fileProcessStatus').textContent='Dosyalar hazırlanıyor...';qs('#fileProcessBar').style.width='0%';qs('#fileProcessCurrent').textContent='Backend parser hazırlanıyor.';qs('#fileProcessFiles').textContent=`0 / ${totalFiles||0}`;qs('#fileProcessLayers').textContent='0';qs('#fileProcessObjects').textContent='0';qs('#fileProcessElapsed').textContent='0.0 sn';qs('#fileProcessCancel').disabled=false;qs('#fileProcessCancel').textContent='İptal';resetFileProcessStages();setFileProcessStage('upload');ov.hidden=false;
}
function updateFileProcess(data={}){
  const percent=Math.max(0,Math.min(100,Number(data.percent)||0)),stage=data.stage||'upload';
  qs('#fileProcessPercent').textContent=`${Math.round(percent)}%`;qs('#fileProcessBar').style.width=`${percent}%`;qs('#fileProcessStatus').textContent=data.statusText||data.message||'İşlem sürüyor...';qs('#fileProcessCurrent').textContent=data.currentFile?`${data.message||'İşleniyor'} · ${data.currentFile}`:(data.message||'İşlem sürüyor...');
  if(data.totalFiles!=null)qs('#fileProcessFiles').textContent=`${Number(data.fileIndex)||0} / ${Number(data.totalFiles)||0}`;
  if(data.layerCount!=null)qs('#fileProcessLayers').textContent=Number(data.layerCount).toLocaleString('tr-TR');
  if(data.objectCount!=null)qs('#fileProcessObjects').textContent=Number(data.objectCount).toLocaleString('tr-TR');
  const elapsed=data.elapsed!=null?Number(data.elapsed):((performance.now()-fileProcessState.startedAt)/1000);qs('#fileProcessElapsed').textContent=`${elapsed.toFixed(1)} sn`;setFileProcessStage(stage);
}
function finishFileProcess(data={}){const card=qs('#fileProcessOverlay .fileProcessCard');card?.classList.add('success');updateFileProcess({...data,stage:'ready',percent:100});qs('#fileProcessEyebrow').textContent='COMPLETED';qs('#fileProcessTitle').textContent=data.title||'Proje hazır';qs('#fileProcessStatus').textContent=data.message||'Dosya başarıyla işlendi.';qs('#fileProcessCurrent').textContent=data.detail||data.message||'Katman eşleştirmesine geçiliyor.';qs('#fileProcessCancel').disabled=true;qs('#fileProcessCancel').textContent='Hazır'}
function failFileProcess(message){const card=qs('#fileProcessOverlay .fileProcessCard');card?.classList.add('error');qs('#fileProcessEyebrow').textContent='PROCESSING ERROR';qs('#fileProcessTitle').textContent='Dosya yüklenemedi';qs('#fileProcessStatus').textContent='İşlem tamamlanamadı';qs('#fileProcessCurrent').textContent=message||'Bilinmeyen hata.';qs('#fileProcessCancel').disabled=false;qs('#fileProcessCancel').textContent='Kapat'}
function hideFileProcess(){const ov=qs('#fileProcessOverlay');if(ov)ov.hidden=true;if(fileProcessState.pollTimer)clearTimeout(fileProcessState.pollTimer);fileProcessState.pollTimer=null;fileProcessState.xhr=null}
async function cancelFileProcess(){
  if(qs('#fileProcessOverlay .fileProcessCard')?.classList.contains('error')){resetPendingNativePicker();hideFileProcess();return}
  fileProcessState.cancelled=true;if(fileProcessState.xhr){try{fileProcessState.xhr.abort()}catch(_){}}
  if(fileProcessState.jobId){try{await fetch(`${API_BASE}/api/open-cancel?job=${encodeURIComponent(fileProcessState.jobId)}`,{method:'POST'})}catch(_){}}
  pendingCompareSlot=null;pendingStencilSlot=null;pendingStandaloneImportKind='gerber';pendingProjectImportMode='replace';pendingImportDisplayName=null;pendingImportTarget52=null;pendingStartupModeAfterSelection=null;hideFileProcess();msg('Dosya yükleme iptal edildi.');
}
qs('#fileProcessCancel')?.addEventListener('click',cancelFileProcess);
async function pollOpenJob(jobId){
  if(fileProcessState.cancelled)return;
  try{
    const r=await fetch(`${API_BASE}/api/open-progress?job=${encodeURIComponent(jobId)}`,{cache:'no-store'}),j=await r.json();
    if(!r.ok||j.error)throw Error(j.error||`HTTP ${r.status}`);
    updateFileProcess(j);
    if(j.status==='ready'){
      // V10.4.2: explicitly route prewarm through LocalCompute when available.
      // Do not rely only on late global function rebinding between script files.
      // V10.6.1: Renderer V2 owns normal Gerber Viewer geometry. Do not wake the
      // legacy CPU tile pool during upload when V2 will consume the same parser
      // binary directly. Legacy remains available as an on-demand fallback.
      const v2OwnsPrewarm=window.ArdenixRendererV2?.wantsV2?.()===true;
      if(!v2OwnsPrewarm){
        const localPrewarm=window.ArdenixLocalCompute?.prewarm?.(jobId);
        if(localPrewarm!==true)renderWorkerPrewarmJob(jobId);
      }
      let readyResult=j.result||null;
      if(!readyResult){const rr=await fetch(`${API_BASE}/api/job?job=${encodeURIComponent(jobId)}`,{cache:'no-store'}),rj=await rr.json();if(!rr.ok||rj.error)throw Error(rj.error||`HTTP ${rr.status}`);readyResult=rj}
      finishFileProcess({title:'Proje başarıyla hazırlandı',message:`${j.layerCount||readyResult.summary?.layerCount||0} katman · ${(j.objectCount||readyResult.summary?.objectCount||0).toLocaleString('tr-TR')} obje`,detail:'Mapping ekranı hazırlanıyor.',layerCount:j.layerCount||readyResult.summary?.layerCount||0,objectCount:j.objectCount||readyResult.summary?.objectCount||0,totalFiles:j.totalFiles,fileIndex:j.totalFiles,elapsed:j.elapsed});setTimeout(()=>{if(fileProcessState.cancelled)return;hideFileProcess();loadProject(readyResult)},550);return}
    if(j.status==='error')throw Error(j.error||j.message||'Backend parser hatası.');
    if(j.status==='cancelled'){hideFileProcess();msg('Dosya yükleme iptal edildi.');return}
    fileProcessState.pollTimer=setTimeout(()=>pollOpenJob(jobId),220);
  }catch(e){failFileProcess(e.message)}
}
function showError(msg){qs('#overlay').innerHTML=`<div class="err"><b>Yükleme hatası</b><br><br>${esc(msg)}<br><br><span class="small">Doğru kullanım: PowerShell'de <b>py server.py</b> çalışsın, sonra tarayıcıda <b>http://127.0.0.1:8090</b> açılsın. index.html dosyasını çift tıklayarak açma.</span><br><br><button class="primary" onclick="location.reload()">Tekrar Dene</button></div>`;qs('#overlay').classList.add('show')}
qs('#pickBtn').onclick=()=>{pendingStandaloneImportKind='gerber';qs('#fileInput').click()};qs('#openBtn').onclick=()=>{pendingStandaloneImportKind='gerber';qs('#fileInput').click()};qs('#saveBtn').onclick=()=>saveWorkspace(false);
qs('#fileInput').onchange=async e=>{
  const files=[...e.target.files];
  if(!files.length){handleNativePickerCancel();e.target.value='';return}
  const modeAfterSelection=pendingStartupModeAfterSelection;
  pendingStartupModeAfterSelection=null;
  if(modeAfterSelection)setStartupMode(modeAfterSelection);
  await openFiles(files);e.target.value=''
};
qs('#folderInput').onchange=async e=>{const files=[...e.target.files];if(!files.length){handleNativePickerCancel();e.target.value='';return}await openFiles(files);e.target.value=''};
qs('#workspaceInput').onchange=async e=>{const file=e.target.files?.[0];if(file)await openWorkspaceFile(file);e.target.value=''};
qs('#fileInput')?.addEventListener('cancel',handleNativePickerCancel);
qs('#folderInput')?.addEventListener('cancel',handleNativePickerCancel);
qs('.menubar')?.addEventListener('click',e=>{const item=e.target.closest('[data-action]');if(!item||item.classList.contains('disabled')||item.classList.contains('contextDisabled'))return;e.preventDefault();e.stopPropagation();runMenuAction(item.dataset.action)});
bindStartScreen();
bindRepairUi();
function bindWorkspaceChrome(){
  qsa('[data-workspace-mode]').forEach(b=>b.addEventListener('click',()=>switchWorkspaceModule(b.dataset.workspaceMode)));
  ardenixSyncModuleUi();
}
function switchWorkspaceModule(mode){
  if(mode!=='viewer')return false;
  if(workspaceIsAssembly()&&mode!=='assembly')window.ArdenixAssembly?.deactivate?.();
  if(mode==='viewer'){restoreViewerState()||exitCompareToViewer();return;}
  if(mode==='compare'){
    if(viewerDocumentKind()==='stencil'&&!workspaceIsCompare()){msg('Stencil Viewer dokümanı Gerber Compare ile kullanılamaz. Stencil Compare kullan.');return;}
    captureViewerState();setWorkspaceContext('gerber-compare',{reason:'workspace tab'});openGerberCompareFresh();return;
  }
  if(mode==='stencil'){captureViewerState();setWorkspaceContext('stencil-compare',{reason:'workspace tab'});openStencilComparePanel();return;}
  if(mode==='assembly'){if(viewerDocumentKind()!=='gerber'||!project){msg('Assembly / Placement için önce PCB Gerber yükle.');showStartScreen();setStartupMode('assembly');return;}captureViewerState();window.ArdenixAssembly?.open?.();return;}
  if(mode==='pcb3d'){const a=workspaceActionAllowed('pcb-3d');if(!a.ok){msg(a.reason);return;}window.openPcb3DPanel?.();return;}
  if(mode==='ar'){if(workspaceIsCompare()||workspaceIsRepair()||viewerDocumentKind()!=='gerber'){msg('AR yalnızca Gerber Viewer içinde açılabilir.');return;}window.openPcb3DPanel?.();msg('AR Vision, 3D/AR paneli üzerinden açılır.');return;}
  if(mode==='repair'){if(viewerDocumentKind()!=='gerber'||!project){msg('Repair / Probe için önce PCB Gerber yükle.');showStartScreen();setStartupMode('repair');return;}openRepairSetup();}
}
bindWorkspaceChrome();
async function openSample(name){showOverlay('Sample yükleniyor...',name);try{await assertBackend();const r=await fetch(`${API_BASE}/api/sample?name=${encodeURIComponent(name)}`);const j=await r.json();if(j.error)throw Error(j.error);loadProject(j)}catch(e){showError(e.message)}}
// Alpha 5.2: decide import ownership before uploading; never mutate the current project here.
function sourceLabel52(index){let x=index+1,label='';while(x){x--;label=String.fromCharCode(65+x%26)+label;x=Math.floor(x/26);}return label;}
function chooseImport52(files){
  const dialog=qs('#importChoice52'),select=qs('#importTarget52'),kind=qs('#importKind52'),merge=qs('#importMerge52'),replace=qs('#importReplace52'),note=qs('#importNote52'),go=qs('#importGo52');
  const groups=ensureProjectSourceGroups(project),defaultKind=pendingStandaloneImportKind==='stencil'?'stencil':pendingProjectImportMode==='append-drill'?'drill':'gerber';
  qs('#importFile52').textContent=compactFileNames(files);qs('#importCurrent52').textContent=`${groups.length} kaynak · ${project.layers.length} katman mevcut`;
  select.replaceChildren();for(const [i,g] of groups.entries()){const o=document.createElement('option');o.value=g.id;o.textContent=`${sourceLabel52(i)} · ${g.name}${g.locked?' (kilitli)':!affineIsIdentity(sourceGroupMatrix(g))?' (dönüştürülmüş)':''}`;o.disabled=!!g.locked||!affineIsIdentity(sourceGroupMatrix(g));select.append(o);}
  const current=layer(active)?.sourceGroupId;const eligible=[...select.options].filter(o=>!o.disabled);select.value=eligible.find(o=>o.value===current)?.value||eligible[0]?.value||'';
  merge.disabled=!eligible.length;qs('#importNew52').checked=true;kind.value=defaultKind;
  const refresh=()=>{select.hidden=!merge.checked;note.textContent=replace.checked?(viewerDocumentNeedsSave()?'Dikkat: kaydedilmemiş değişiklikler kaybolabilir.':'Mevcut çalışma alanı yeni dosyayla değiştirilir.'):merge.checked?'Katmanlar seçilen kaynağa, mevcut koordinatlarıyla eklenir. Aynı isimli katmanlar silinmez.':'Yeni kaynak bağımsız seçilebilir, taşınabilir ve karşılaştırılabilir.';go.disabled=merge.checked&&!select.value;};
  dialog.onchange=refresh;refresh();
  return new Promise(resolve=>{dialog.onclose=()=>{dialog.onclose=null;resolve(dialog.returnValue==='load'?{mode:replace.checked?'replace':merge.checked?'merge-source':kind.value==='stencil'?'append-stencil':kind.value==='drill'?'append-drill':'append-gerber',target:merge.checked?select.value:null,kind:kind.value}:null);};dialog.returnValue='';dialog.showModal();});
}
async function openFiles(files){
  if(!files.length)return;
  if(!qs('#fileProcessOverlay').hidden||qs('#importChoice52').open){msg('Önce mevcut yüklemeyi tamamla veya iptal et.');return;}
  pendingImportDisplayName=importGroupDisplayName(files);
  const workspaceFiles=files.filter(f=>/\.arxcam$|\.json$/i.test(f.name));
  if(workspaceFiles.length===files.length&&workspaceFiles.length===1)return openWorkspaceFile(workspaceFiles[0]);
  if(workspaceFiles.length){msg('.arxcam dosyasını Gerber dosyalarıyla birlikte açma. Project .arxcam tek başına açılır; eski workspace için önce Gerber açılır.');return}
  if(project&&activeWorkspace==='gerber-viewer'&&!pendingCompareSlot&&!pendingStencilSlot){
    if(sourceGroupMoveState||window.ArdenixTransformUI511?.state?.().active){msg('Önce aktif taşıma/dönüşümü tamamla veya iptal et.');resetPendingNativePicker();return;}
    const choice=await chooseImport52(files);if(!choice){resetPendingNativePicker();msg('Yükleme iptal edildi; mevcut çalışma alanı korundu.');return;}
    pendingProjectImportMode=choice.mode;pendingImportTarget52=choice.target;pendingStandaloneImportKind=choice.kind==='stencil'?'stencil':'gerber';
  }
  const context=importContext();hideStartScreen();showFileProcess(context,compactFileNames(files),files.length);
  try{await assertBackend()}catch(e){failFileProcess(e.message);return}
  const fd=new FormData();files.forEach(f=>fd.append('files',f,f.webkitRelativePath||f.name));
  const xhr=new XMLHttpRequest();fileProcessState.xhr=xhr;xhr.open('POST',`${API_BASE}/api/open-start`);xhr.timeout=600000;
  xhr.upload.onprogress=e=>{if(e.lengthComputable){const ratio=e.loaded/e.total,percent=Math.max(1,Math.round(ratio*22));updateFileProcess({stage:'upload',percent,message:`Dosyalar sunucuya gönderiliyor: ${Math.round(ratio*100)}%`,fileIndex:Math.round(files.length*ratio),totalFiles:files.length,layerCount:0,objectCount:0})}};
  xhr.onload=()=>{try{const j=JSON.parse(xhr.responseText||'{}');if(xhr.status>=300||j.error||!j.jobId)throw Error(j.error||`HTTP ${xhr.status}`);fileProcessState.xhr=null;fileProcessState.jobId=j.jobId;updateFileProcess({stage:'upload',percent:24,message:'Yükleme tamamlandı; backend parser başlatıldı.',fileIndex:files.length,totalFiles:files.length});pollOpenJob(j.jobId)}catch(e){failFileProcess(e.message)}};
  xhr.onerror=()=>failFileProcess('Backend bağlantısı yok. PowerShell içinde py server.py çalışıyor mu?');
  xhr.onabort=()=>{if(!fileProcessState.cancelled)failFileProcess('Dosya gönderimi kesildi.')};
  xhr.ontimeout=()=>failFileProcess('Zaman aşımı. Çok büyük klasör yerine ZIP ile dene.');
  xhr.send(fd);
}
async function assertBackend(){try{const r=await fetch(`${API_BASE}/api/health`,{cache:'no-store'});const j=await r.json();if(!j.ok)throw Error('Backend health check başarısız.');if(String(j.version||'')!==APP_VERSION)throw Error(`Sürüm uyuşmazlığı: UI ${APP_VERSION}, backend ${j.version||'bilinmiyor'}. Sunucuyu kapatıp bu paketten yeniden başlat.`);return j}catch(e){if(String(e?.message||'').includes('Sürüm uyuşmazlığı'))throw e;throw Error('Backend bağlantısı yok. PowerShell içinde py server.py çalıştır ve sayfayı http://127.0.0.1:8090 adresinden aç.')}}
async function verifyRuntimeVersion(){const htmlVersion=document.querySelector('meta[name="ardenix-app-version"]')?.content||'';if(htmlVersion&&htmlVersion!==APP_VERSION){const text=`Sürüm uyuşmazlığı: HTML ${htmlVersion}, JavaScript ${APP_VERSION}.`;console.error(text);msg(text);return false}try{await assertBackend();document.documentElement.dataset.ardenixVersion=APP_VERSION;return true}catch(e){console.error(e);msg(e.message);return false}}
function packedPolyArray(o){return o&&o.type==='poly'&&o.p&&(Array.isArray(o.p)||ArrayBuffer.isView(o.p))?o.p:null}
function polyVertexCount(o){const p=packedPolyArray(o);return p?Math.floor(p.length/2):(Array.isArray(o?.pts)?o.pts.length:0)}
function materializePolyPoints(o){if(!o||o.type!=='poly')return [];const packed=packedPolyArray(o);if(!packed)return Array.isArray(o.pts)?o.pts:[];const pts=new Array(Math.floor(packed.length/2));for(let i=0;i<pts.length;i++)pts[i]={x:Number(packed[i*2]),y:Number(packed[i*2+1])};delete o.p;Object.defineProperty(o,'pts',{value:pts,writable:true,configurable:true,enumerable:true});return pts}
function installPackedPolyAccessor(o){if(!o||o.type!=='poly'||!Array.isArray(o.p))return;o.p=Float64Array.from(o.p);if(Object.prototype.hasOwnProperty.call(o,'pts'))return;Object.defineProperty(o,'pts',{configurable:true,enumerable:false,get(){return materializePolyPoints(this)},set(value){delete this.p;Object.defineProperty(this,'pts',{value,writable:true,configurable:true,enumerable:true})}})}
function preparePackedProject(j){if(!j?.layers)return j;for(const l of j.layers||[])for(const o of l.objects||[])installPackedPolyAccessor(o);return j}
function polyBoundsObject(o){const p=packedPolyArray(o);if(p&&p.length>=2){let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;for(let i=0;i+1<p.length;i+=2){const x=Number(p[i]),y=Number(p[i+1]);if(x<minX)minX=x;if(x>maxX)maxX=x;if(y<minY)minY=y;if(y>maxY)maxY=y}return Number.isFinite(minX)?{minX,minY,maxX,maxY}:null}const pts=Array.isArray(o?.pts)?o.pts:null;if(!pts?.length)return null;let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;for(const q of pts){const x=Number(q.x),y=Number(q.y);if(x<minX)minX=x;if(x>maxX)maxX=x;if(y<minY)minY=y;if(y>maxY)maxY=y}return {minX,minY,maxX,maxY}}
function pointInPolyObject(point,o){const p=packedPolyArray(o);if(p&&p.length>=6){let inside=false,n=Math.floor(p.length/2);for(let i=0,j=n-1;i<n;j=i++){const xi=p[i*2],yi=p[i*2+1],xj=p[j*2],yj=p[j*2+1];const hit=((yi>point.y)!=(yj>point.y))&&(point.x<(xj-xi)*(point.y-yi)/(yj-yi+1e-12)+xi);if(hit)inside=!inside}return inside}return Array.isArray(o?.pts)&&o.pts.length>=3?pointInPoly(point,o.pts):false}
function pointNearPolyObjectEdge(point,o,tol){const p=packedPolyArray(o);if(p&&p.length>=4){const n=Math.floor(p.length/2);for(let i=0;i<n;i++){const j=(i+1)%n,seg={x1:p[i*2],y1:p[i*2+1],x2:p[j*2],y2:p[j*2+1],w:tol*2};if(pointToSegmentDistance(point,seg)<=tol)return true}return false}return Array.isArray(o?.pts)?pointNearPolyEdge(point,o.pts,tol):false}
function projectJsonReplacer(key,value){if(typeof key==='string'&&key.startsWith('_'))return undefined;if(typeof value==='function')return undefined;if(ArrayBuffer.isView(value))return Array.from(value);return value}

function loadProject(j,opt={}){
  clearLayerOpacitySettle();
  preparePackedProject(j);
  const compareSlot=pendingCompareSlot,stencilSlot=pendingStencilSlot,standaloneKind=pendingStandaloneImportKind==='stencil'?'stencil':'gerber';
  const appendMode=!compareSlot&&!stencilSlot&&project&&viewerDocumentKind()==='gerber'&&activeWorkspace==='gerber-viewer'&&['append-gerber','append-drill','append-stencil','merge-source'].includes(pendingProjectImportMode);
  if(appendMode){
    const kind=pendingProjectImportMode==='append-drill'?'drill':pendingProjectImportMode==='append-stencil'?'stencil':'gerber',name=pendingImportDisplayName||j.projectId||null,targetId=pendingProjectImportMode==='merge-source'?pendingImportTarget52:null;
    if(manualOverlayState)stopManualOverlay(false);
    pendingCompareSlot=null;pendingStencilSlot=null;pendingStandaloneImportKind='gerber';pendingProjectImportMode='replace';pendingImportDisplayName=null;hideStartScreen();hideOverlay();
    pendingImportTarget52=null;appendImportedProject(j,{kind,displayName:name,targetId});return;
  }
  pendingImportTarget52=null;if(manualOverlayState)stopManualOverlay(false);
  if(pendingImportDisplayName&&!j.__ardenixImportDisplayName)j.__ardenixImportDisplayName=pendingImportDisplayName;
  const v2Wanted=window.ArdenixRendererV2?.wantsV2?.()===true;
  const adoptPrewarm=!v2Wanted&&renderWorkerCanAdoptPrewarm(j);resetTransientRenderState({preserveWorker:adoptPrewarm});
  project=j;resetUserOriginForProject();ensureProjectSourceGroups(project);recomputeProjectSummary(project);hideStartScreen();invalidateAllRenderCaches();dcodeFilter=null;auditVisible=false;if(!pendingCompareSlot)compareMapping={};
  if(opt.fromSavedPackage)markViewerDocumentSaved();else markViewerDocumentDirty('project imported');
  if(!opt.preserveWorkspace){workspaceFileName=null;workspaceFileHandle=null;workspaceProjectName=projectCamDateName();lastWorkspaceReport=null;hoverInspect=false;blend=false;onlyActive=false;unitMode='mm'}
  active=j.layers[0]?.id;layerStepIndex=-1;dimensions=[];selectedDims.clear();nextDimId=0;selectBox=null;hoverHit=null;savedLayerVisibility=null;toolbarLayerFocus=null;forceResetViewOrientation();resetViewHistory();
  // V10.6.1: one heavy renderer at a time. V2 receives the already-validated
  // parser job first. The legacy worker/pool is started only when V2 declines
  // ownership (saved package without binary, unsupported GPU or special mode).
  if(!opt.fromSavedPackage)window.ArdenixRendererV2?.registerImportedLayers?.(project,project.layers);
  const v2OwnsLoad=window.ArdenixRendererV2?.setProject?.(project)===true;
  let adoptedRenderPrewarm=false,localComputeStarted=false;
  if(!v2OwnsLoad){
    adoptedRenderPrewarm=renderWorkerAdoptPrewarm(project);
    // A V2 fallback may already have started the compatibility worker (notably
    // for an embedded .arxcam project). Reuse it instead of terminating and
    // starting the same geometry sync a second time.
    localComputeStarted=renderWorkerState.ready||renderWorkerState.syncing||window.ArdenixLocalCompute?.ensureProject?.(project)===true;
    if(!adoptedRenderPrewarm&&!localComputeStarted)renderWorkerStartProjectSync(project);
  }
  buildSnapGrid();cacheObjectBounds();buildSpatialIndex();cancelMeasure(false);hideOverlay();fit();renderLayers();updateHoverButton();syncBlendButton();updateWebGLButton();updateUnitUi(false);updateSummary();const initialDeferred=v2OwnsLoad?false:startDeferredBoardRender('initial');if(!initialDeferred)draw();else armInitialBoardCompletion(project);rememberRecent('projects',project.projectId);updateWorkspacePanel();
  pendingCompareSlot=null;pendingStencilSlot=null;pendingStandaloneImportKind='gerber';pendingProjectImportMode='replace';pendingImportDisplayName=null;pendingStartupModeAfterSelection=null;
  if(compareSlot){compareCaptureSlot(compareSlot,false);setTimeout(()=>openComparePanel(),100);msg(`${compareSlot==='reference'?'Reference':'Panel'} Gerber slotuna yüklendi: ${project.projectId}`)}
  else if(stencilSlot){stencilCaptureSlot(stencilSlot,false);setTimeout(()=>openStencilComparePanel(),100);msg(`${stencilSlot==='pcb'?'PCB Paste':'Stencil'} slotuna yüklendi: ${project.projectId}`)}
  else{
    setStandaloneViewerDocument(standaloneKind,project,standaloneKind==='stencil'?'standalone-stencil':'viewer-gerber');
    if(qs('#compareModal')?.classList.contains('show'))qs('#compareModal').classList.remove('show');
    syncRightPanelMode();renderLayers();draw();msg(opt.message||(standaloneKind==='stencil'?'Stencil Viewer datası yüklendi. Tüm katman fiziksel geometri olarak gösteriliyor.':'Project loaded'));handleStartupModeAfterLoad();
  }
  if(!opt.skipPending&&pendingWorkspace){const p=pendingWorkspace;pendingWorkspace=null;applyWorkspace(p.ws,p.fileName,p.handle,true)}
}
const SOURCE_MOVE_ICON='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2v20M2 12h20M12 2l-3 3m3-3 3 3M22 12l-3-3m3 3-3 3M12 22l-3-3m3 3 3-3M2 12l3-3m-3 3 3 3"/></svg>';
function openSourceGroupMenu(e,id){
  e.preventDefault();e.stopPropagation();
  const g=sourceGroupById(id),menu=qs('#layerContext');if(!g||!menu)return;
  const canMove=sourceGroupCanMove(id),isExtra=ensureProjectSourceGroups(project).findIndex(x=>x.id===id)>0,overlayOn=manualOverlayState?.targetId===id;
  menu.innerHTML=`${canMove?`<div class="ctxItem" onclick="runSourceGroupAction('move','${escJs(id)}')"><span class="ctxIcon">${SOURCE_MOVE_ICON}</span><span>Kaynak grubunu taşı / hizala</span><span class="ctxHint">Space: 90° · X: Mirror</span></div>`:''}${isExtra&&g.importKind!=='drill'?`<div class="ctxItem" onclick="runSourceGroupAction('overlay','${escJs(id)}')">${overlayOn?'<span class="ctxCheck">✓</span>':''}<span>Kaynak Overlay ${overlayOn?'Kapat':'Aç'}</span></div>`:''}<div class="ctxSep"></div>${canMove?`<div class="ctxItem" onclick="runSourceGroupAction('reset','${escJs(id)}')"><span>Dönüşümü sıfırla</span><span class="ctxHint">Move / R / MX</span></div>`:''}<div class="ctxItem" onclick="runSourceGroupAction('visibility','${escJs(id)}')"><span>Kaynağı görünür / gizli yap</span></div>`;
  positionContextMenu(menu,e.clientX,e.clientY);menu.classList.add('show');
}
function runSourceGroupAction(action,id){
  hideLayerContext();const g=sourceGroupById(id);if(!g)return;
  if(action==='move'){startSourceGroupMove(id);return}
  if(action==='overlay'){toggleManualOverlay(id);return}
  if(action==='reset'){resetSourceGroupTransform(id);return}
  if(action==='visibility'){const layers=sourceGroupLayers(id),next=!layers.every(l=>l.visible);toggleSourceGroupVisibility(id,next)}
}
const LAYER_ROLE_GROUPS=[
  {id:'top',label:'Üst Yüzey',short:'Üst'},
  {id:'bottom',label:'Alt Yüzey',short:'Alt'},
  {id:'drill',label:'Delik & Rout',short:'Delik'},
  {id:'mechanical',label:'Mekanik',short:'Mekanik'},
  {id:'other',label:'Diğer Katmanlar',short:'Diğer'}
];
function layerRoleId(l){const k=String(l?.kind||'').toLowerCase(),n=String(l?.name||'').toLowerCase();if(k==='top'||k.startsWith('top_'))return 'top';if(k==='bottom'||k.startsWith('bottom_'))return 'bottom';if(k.includes('drill')||k.includes('pth')||k.includes('npth'))return 'drill';if(k.includes('outline')||k.includes('route')||k.includes('rout')||k.includes('mechanical')||n.includes('outline')||n.includes('route'))return 'mechanical';return 'other'}
function layerRoleMeta(l){const id=layerRoleId(l);return LAYER_ROLE_GROUPS.find(x=>x.id===id)||LAYER_ROLE_GROUPS.at(-1)}
function layerKindDisplay(l){const k=String(l?.kind||'').toLowerCase(),labels={top:'Üst Bakır',bottom:'Alt Bakır',top_mask:'Üst Maske',bottom_mask:'Alt Maske',top_paste:'Üst Pasta',bottom_paste:'Alt Pasta',top_silk:'Üst Baskı',bottom_silk:'Alt Baskı',drill:'Delik',outline:'Kart Sınırı'};const m=l?.meta||{},d=m.layerDetection||m.classification||{};if(!labels[k]){if(d.semanticRole==='inner_copper'){const n=/^Copper,L(\d+),/i.exec(m.x2FileFunction||'');return 'İç bakır'+(n?' · L'+n[1]:'')}if(d.semanticRole==='auxiliary'||d.auxiliary)return /drill|\.gdd$/i.test(`${m.x2FileFunction||''} ${l?.name||''}`)?'Yardımcı delik çizimi':'Yardımcı çizim';if(d.semanticRole==='non_surface_drill')return /buried/i.test(m.x2FileFunction||'')?'Gömülü delik · 2D':/blind/i.test(m.x2FileFunction||'')?'Kör delik · 2D':'Non-through delik · 2D';if(d.needsReview)return 'Kontrol gerekli'}return labels[k]||String(l?.kind||'Katman').replaceAll('_',' ')}
// Viewer layer aliases: display metadata only, never a Gerber identity or geometry change.
function layerDisplayName(l){return (typeof l?.displayAlias==='string'&&l.displayAlias.trim())||l?.name||''}
function normalizeLayerAlias(value,original){if(typeof value!=='string')return '';const text=value.replace(/[\x00-\x1f\x7f]/g,' ').trim().slice(0,120).trim();return text===original?'':text}
function layerAliasRecord(l){return {id:l.id,name:l.name,displayAlias:normalizeLayerAlias(l.displayAlias,l.name),visible:l.visible,color:l.color,opacity:l.opacity}}
function restoreLayerAlias(l,s){if(!l||!s)return;const alias=normalizeLayerAlias(s.displayAlias,l.name);if(alias)l.displayAlias=alias;else delete l.displayAlias}
function layerNameTitle(l){const name=layerDisplayName(l);return name===l.name?name:`${name} — ${l.name}`}
function setLayerAlias(id,value){const l=project&&layer(id);if(!l||typeof value!=='string')return false;const alias=normalizeLayerAlias(value,l.name);if(alias===normalizeLayerAlias(l.displayAlias,l.name))return false;restoreLayerAlias(l,{displayAlias:alias});markViewerDocumentDirty('layer display name');renderLayers();updateInspector();if(measurementReportState.open)renderMeasurementReportSelection();const status=qs('#slayer');if(status&&id===active){status.textContent=layerDisplayName(l);status.title=layerNameTitle(l)}msg(`${l.name} → ${layerDisplayName(l)}`);return true}
function renameLayer(id){const l=project&&layer(id);if(!l)return;const value=prompt(uiText526(`Katman adı / Layer name\nOrijinal / Original: ${l.name}`),layerDisplayName(l));if(value===null)return;if(!value.trim()){msg('Katman adı boş olamaz. / Layer name cannot be empty.');return}setLayerAlias(id,value)}
let layerNameLastClick=null;
function handleLayerNameClick(e,id){e.stopPropagation();const now=performance.now(),prior=layerNameLastClick;layerNameLastClick=null;if(prior&&prior.project===project&&prior.id===id&&now-prior.time<=500&&Math.hypot(e.clientX-prior.x,e.clientY-prior.y)<=8){renameLayer(id);return}layerNameLastClick={project,id,time:now,x:e.clientX,y:e.clientY};setActive(id)}
function layerPanelMatches(l){if(layerPanelFilter!=='all'&&layerRoleId(l)!==layerPanelFilter)return false;const q=layerPanelQuery.trim().toLocaleLowerCase('tr-TR');if(!q)return true;const hay=`${layerDisplayName(l)} ${l?.name||''} ${l?.kind||''} ${layerRoleMeta(l).label}`.toLocaleLowerCase('tr-TR');return hay.includes(q)}
function setLayerPanelQuery(value){layerPanelQuery=String(value||'');const clear=qs('#layerSearchClear');if(clear)clear.hidden=!layerPanelQuery;if(project)renderLayers()}
function clearLayerPanelQuery(){layerPanelQuery='';const input=qs('#layerSearchInput'),clear=qs('#layerSearchClear');if(input)input.value='';if(clear)clear.hidden=true;if(project)renderLayers();input?.focus()}
function setLayerPanelFilter(filter){layerPanelFilter=LAYER_ROLE_GROUPS.some(x=>x.id===filter)?filter:'all';qsa('[data-layer-filter]').forEach(b=>b.classList.toggle('active',b.dataset.layerFilter===layerPanelFilter));if(project)renderLayers()}
function toggleLayerRoleGroup(role){collapsedLayerRoleGroups.has(role)?collapsedLayerRoleGroups.delete(role):collapsedLayerRoleGroups.add(role);renderLayers()}
function layerRowHtml(l,lockLayerColors=false){const id=escJs(l.id),opacity=Math.round((Number(l.opacity)||1)*100);return `<div class="layerRow ${l.id===active?'active':''}" data-layer-id="${esc(l.id)}" onclick="setActive('${id}')" oncontextmenu="openLayerContext(event,'${id}')"><input type="checkbox" ${l.visible?'checked':''} title="Katman görünürlüğü" aria-label="${esc(layerDisplayName(l))} görünürlüğü" onclick="event.stopPropagation();toggleLayer('${id}',this.checked)"><input type="color" value="${l.color}" title="${lockLayerColors?'Overlay açık: özgün renk korunuyor.':'Katman rengi'}" ${lockLayerColors?'disabled':''} onclick="event.stopPropagation()" onchange="setColor('${id}',this.value)"><div class="layerText"><div class="layerName" data-i18n-raw title="${esc(layerNameTitle(l))}" onclick="handleLayerNameClick(event,'${id}')">${esc(layerDisplayName(l))}</div><div class="kind">${esc(layerKindDisplay(l))} · ${Number(l.objectCount||0).toLocaleString('tr-TR')}</div></div><span class="layerOpacityControl" title="Opacity ${opacity}%" onclick="event.stopPropagation()"><input type="range" min="10" max="100" value="${opacity}" aria-label="${esc(layerDisplayName(l))} opacity" oninput="setOpacity('${id}',this.value);this.nextElementSibling.value=this.value+'%'" onchange="commitLayerOpacity()"><output>${opacity}%</output></span></div>`}
function layerRoleGroupsHtml(layers,lockLayerColors=false){const filtered=layers.filter(layerPanelMatches),querying=!!layerPanelQuery.trim();if(!filtered.length)return '<div class="layerPanelEmpty"><b>Katman bulunamadı</b><span>Arama veya rol filtresini değiştir.</span></div>';return LAYER_ROLE_GROUPS.map(meta=>{const items=filtered.filter(l=>layerRoleId(l)===meta.id);if(!items.length)return '';const collapsed=!querying&&collapsedLayerRoleGroups.has(meta.id),visible=items.filter(l=>l.visible).length,objects=items.reduce((n,l)=>n+Number(l.objectCount||0),0);return `<section class="layerRoleGroup ${collapsed?'collapsed':''}" data-layer-role="${meta.id}"><button type="button" class="layerRoleHeader" onclick="toggleLayerRoleGroup('${meta.id}')"><span class="layerRoleChevron">${collapsed?'›':'⌄'}</span><b>${meta.label}</b><small>${items.length} katman · ${objects.toLocaleString('tr-TR')} obje</small><em>${visible}/${items.length}</em></button><div class="layerRoleBody">${items.map(l=>layerRowHtml(l,lockLayerColors)).join('')}</div></section>`}).join('')}
function renderLayers(){
  if(!project)return;
  const panelControls=qs('#layerPanelControls');if(panelControls)panelControls.hidden=!!compareOverlaySession?.active;
  if(compareOverlaySession?.active){renderCompareLayerGroups();return}
  ensureProjectSourceGroups(project);const el=qs('#layers'),groups=sourceGroupsForRender(),filteredCount=project.layers.filter(layerPanelMatches).length,count=qs('#layerCount');if(count){count.textContent=filteredCount===project.layers.length?String(project.layers.length):`${filteredCount}/${project.layers.length}`;count.title=`${filteredCount} gösteriliyor · ${project.layers.length} toplam`;}
  if(groups.length<=1){el.innerHTML=layerRoleGroupsHtml(project.layers);syncToolbarControls();updateLayerButtons();return}
  el.innerHTML=groups.map((g,gi)=>{
    const shownLayers=g.layers.filter(layerPanelMatches);if(!shownLayers.length)return '';const collapsed=collapsedSourceGroups.has(g.id),allVisible=g.layers.every(l=>l.visible),visibleCount=g.layers.filter(l=>l.visible).length,objects=g.layers.reduce((n,l)=>n+(Number(l.objectCount)||0),0),moving=sourceGroupMoveState?.groupId===g.id,overlay=manualOverlayState?.targetId===g.id,canMove=g.importKind!=='drill';
    const overlayRole=manualOverlayState?(g.id===manualOverlayState.primaryId?'overlayPrimary':g.id===manualOverlayState.targetId?'overlayTarget':''):'';
    const overlayRoleHtml=overlayRole?`<i class="sourceColor521 ${overlayRole==='overlayPrimary'?'primary':'target'}" title="${overlayRole==='overlayPrimary'?'Kırmızı':'Yeşil'}" aria-hidden="true"></i>`:'';
    const lockLayerColors=!!manualOverlayState&&(g.id===manualOverlayState.primaryId||g.id===manualOverlayState.targetId);
    return `<section class="layerSourceGroup ${collapsed?'collapsed':''} ${moving?'moving':''} ${overlay?'manualOverlay':''} ${overlayRole}" data-source-group="${esc(g.id)}"><div class="layerSourceHeader"><button type="button" class="layerSourceToggle" onclick="toggleSourceGroupCollapsed('${escJs(g.id)}')" title="Grubu aç/kapat">${collapsed?'▶':'▼'}</button><input type="checkbox" ${allVisible?'checked':''} onclick="event.stopPropagation();toggleSourceGroupVisibility('${escJs(g.id)}',this.checked)" title="Kaynak grubunu görünür/gizli yap"><div class="layerSourceText" onclick="toggleSourceGroupCollapsed('${escJs(g.id)}')"><b data-i18n-raw title="${esc(g.name)}">${overlayRoleHtml}${sourceLabel52(gi)} · ${esc(g.name)}</b><span>${g.layers.length} katman · ${objects.toLocaleString('tr-TR')} obje · ${visibleCount} açık${sourceGroupTransformText(g)}</span></div><div class="layerSourceActions">${gi>0&&g.importKind!=='drill'?`<button type="button" class="sourceAction overlay ${overlay?'on':''}" onclick="event.stopPropagation();toggleManualOverlay('${escJs(g.id)}')" title="Kaynak Overlay: ANA kırmızı, EK yeşil, kesişim turuncu"><span class="overlayCircles" aria-hidden="true"></span></button>`:''}${canMove?`<button type="button" class="sourceAction move ${moving?'on':''}" onclick="event.stopPropagation();startSourceGroupMove('${escJs(g.id)}')" title="Kaynak grubunu taşı / hizala">${SOURCE_MOVE_ICON}</button><button type="button" class="sourceAction reset" onclick="event.stopPropagation();resetSourceGroupTransform('${escJs(g.id)}')" title="Kaynak dönüşümünü sıfırla">⟲</button>`:''}<button type="button" class="sourceAction more" onclick="openSourceGroupMenu(event,'${escJs(g.id)}')" title="Kaynak grubu işlemleri">⋮</button></div><span class="layerSourceType">${g.importKind==='stencil'?'STENCIL':g.importKind==='drill'?'DRILL':gi===0?'ANA':'EK'}</span></div><div class="layerSourceBody">${shownLayers.map(l=>layerRowHtml(l,lockLayerColors)).join('')}</div></section>`;
  }).join('');
  syncToolbarControls();updateLayerButtons();
}
function setActive(id){if(dcodeFilter?.layerId!==id)dcodeFilter=null;active=id;toolbarLayerFocus=id;const l=layer(id),changed=!!(l&&!l.visible),snap=changed?beginResponsiveBoardTransition():null;if(changed)l.visible=true;if(changed)refreshVisibilityInteractionIndexes([l]);renderLayers();updateInspector();if(changed)finishResponsiveBoardTransition(snap);else draw()}
function toggleLayer(id,v){markViewerDocumentDirty('layer visibility');layerStepIndex=-1;onlyActive=false;savedLayerVisibility=null;if(dcodeFilter?.layerId!==id)dcodeFilter=null;const l=layer(id),snap=beginResponsiveBoardTransition();l.visible=v;active=id;toolbarLayerFocus=id;refreshVisibilityInteractionIndexes([l]);renderLayers();updateInspector();finishResponsiveBoardTransition(snap)}
function setColor(id,v){const l=layer(id);if(!l)return;markViewerDocumentDirty('layer color');l.color=v;if(id===active)syncInspectorLayerCard(l);invalidateAllRenderCaches();draw()}
const LAYER_OPACITY_SETTLE_MS=90;
let layerOpacitySettle={timer:0,project:null,layerId:'',value:1,snapshot:null,events:0,commits:0};
let layerOpacityPresentRaf=0,layerOpacityPresentFrames=0;
function scheduleLayerOpacityPresent(){if(layerOpacityPresentRaf)return;layerOpacityPresentRaf=requestAnimationFrame(()=>{layerOpacityPresentRaf=0;layerOpacityPresentFrames++;if(project)draw()})}
function clearLayerOpacitySettle(){if(layerOpacitySettle.timer)clearTimeout(layerOpacitySettle.timer);layerOpacitySettle.timer=0;layerOpacitySettle.project=null;layerOpacitySettle.layerId='';layerOpacitySettle.snapshot=null;}
function commitLayerOpacity(){
  if(layerOpacitySettle.timer)clearTimeout(layerOpacitySettle.timer);layerOpacitySettle.timer=0;
  const targetProject=layerOpacitySettle.project,id=layerOpacitySettle.layerId,value=layerOpacitySettle.value,snapshot=layerOpacitySettle.snapshot;
  layerOpacitySettle.project=null;layerOpacitySettle.layerId='';layerOpacitySettle.snapshot=null;
  if(!targetProject||targetProject!==project)return false;
  const l=layer(id);if(!l)return false;l.opacity=value;layerOpacitySettle.commits++;
  invalidateRenderCache();finishResponsiveBoardTransition(snapshot);return true;
}
function setOpacity(id,v){
  const l=layer(id),value=Math.max(.1,Math.min(1,(Number(v)||10)/100));if(!l)return;
  markViewerDocumentDirty('layer opacity');layerOpacitySettle.events++;
  if(window.ArdenixRendererV2?.canPresent?.(project)||window.ArdenixRendererV2?.isPreparing?.(project)){
    clearLayerOpacitySettle();l.opacity=value;if(id===active){const out=qs('#activeOpacity');if(out)out.textContent=`${Math.round(value*100)}%`;}if(window.ArdenixRendererV2?.canPresent?.(project))scheduleLayerOpacityPresent();return;
  }
  if(!heavyBoardForDeferredRender()){
    clearLayerOpacitySettle();l.opacity=value;invalidateRenderCache();draw();return;
  }
  if(layerOpacitySettle.project&&layerOpacitySettle.project!==project)clearLayerOpacitySettle();
  if(layerOpacitySettle.project===project&&layerOpacitySettle.layerId&&layerOpacitySettle.layerId!==id)commitLayerOpacity();
  if(!layerOpacitySettle.project){layerOpacitySettle.project=project;layerOpacitySettle.layerId=id;layerOpacitySettle.snapshot=beginResponsiveBoardTransition();}
  layerOpacitySettle.value=value;
  if(layerOpacitySettle.timer)clearTimeout(layerOpacitySettle.timer);
  layerOpacitySettle.timer=setTimeout(commitLayerOpacity,LAYER_OPACITY_SETTLE_MS);
}
function layer(id){return project.layers.find(l=>l.id===id)}
window.ArdenixOpacityStability={state:()=>({pending:!!layerOpacitySettle.timer||!!layerOpacityPresentRaf,layerId:layerOpacitySettle.layerId,value:layerOpacitySettle.value,events:layerOpacitySettle.events,commits:layerOpacitySettle.commits,presentationFrames:layerOpacityPresentFrames,coalescedV2:true,settleMs:LAYER_OPACITY_SETTLE_MS}),flush:commitLayerOpacity};
function updateSummary(){qs('#projectId').setAttribute('data-i18n-raw','');qs('#projectId').textContent=project.projectId;qs('#sumLayers').textContent=project.summary.layerCount;qs('#sumObjects').textContent=project.summary.objectCount.toLocaleString('tr-TR');const size=qs('#sumSize'),hasOutline=String(project.summary.boundsSource||'').startsWith('outline')&&project.summary.boardBounds,b=project.summary.bounds||project.summary.dataBounds,w=Number(project.summary.widthMm)||Math.max(0,(b?.maxX||0)-(b?.minX||0)),h=Number(project.summary.heightMm)||Math.max(0,(b?.maxY||0)-(b?.minY||0));if(size){size.textContent=hasOutline?`${formatUnit(w)} × ${formatUnit(h)}`:`Veri sınırı ${formatUnit(w)} × ${formatUnit(h)}`;size.title=hasOutline?'Fiziksel ölçü Outline/GKO katmanından hesaplandı.':'Outline/GKO yok; Viewer fit ve ölçü bilgisi görünür geometri sınırından hesaplandı.';}updateInspector()}
function syncInspectorLayerCard(l){const set=(id,value)=>{const el=qs(id);if(el)el.textContent=value};set('#activeName',layerDisplayName(l)||'-');const nameEl=qs('#activeName');if(nameEl)nameEl.title=l?layerNameTitle(l):'';set('#activeKind',l?layerKindDisplay(l):'-');set('#activeObjects',(l?.objectCount||0).toLocaleString('tr-TR'));set('#activeOpacity',l?`${Math.round((Number(l.opacity)||1)*100)}%`:'-');set('#activeVisibility',l?(l.visible?'Açık':'Kapalı'):'-');const dot=qs('#activeColorDot');if(dot)dot.style.background=l?.color||'#64748b';const btn=qs('#inspectorVisibilityBtn');if(btn){btn.classList.toggle('off',!l?.visible);btn.setAttribute('aria-pressed',l?.visible?'true':'false');btn.title=l?.visible?'Katmanı gizle':'Katmanı göster';}}
function toggleInspectorLayerVisibility(){const l=layer(active);if(l)toggleLayer(l.id,!l.visible)}
function radialMeasurementRadius(d){return Number(d?.radialAxis==='y'?d?.target?.ry:d?.target?.rx)||0}
function dimensionInspectorSummary(d){const kind=d.kind||'free';if(kind==='wl'&&d.target)return `${formatCompactMm(d.target.w)} × ${formatCompactMm(d.target.h)}`;if((kind==='diameter'||kind==='radius')&&d.target)return kind==='diameter'?`Ø ${formatMm(radialMeasurementRadius(d)*2)}`:`R ${formatMm(radialMeasurementRadius(d))}`;if(d.a&&d.b){const m=measureValues(d.a,d.b,kind);return kind==='angle'?`${m.angle.toFixed(3)}°`:formatMm(m.dist)}return '-'}
function viewerDisplayModeLabel(mode=viewerDisplayMode){return mode==='outline'?'Outline':mode==='centerline'?'Centerline':'Filled'}
function syncViewerDisplayModeUi(){
  qsa('[data-viewer-display-mode]').forEach(el=>{const on=el.dataset.viewerDisplayMode===viewerDisplayMode;el.classList.toggle('on',on);el.setAttribute('aria-checked',on?'true':'false')});
  const status=qs('#viewerDisplayModeStatus');if(status)status.textContent=viewerDisplayModeLabel();
}
function setViewerDisplayMode(mode,{notify=true,persist=true}={}){
  const next=normalizeViewerDisplayMode(mode);if(next===viewerDisplayMode){syncViewerDisplayModeUi();return true}
  if(next!=='filled'&&(!project||!window.ArdenixRendererV2?.canPresent?.(project))){if(notify)msg('Outline / Centerline görünümü Renderer V2 hazır olduğunda kullanılabilir.');return false}
  viewerDisplayMode=next;if(persist)try{localStorage.setItem(VIEWER_DISPLAY_MODE_STORAGE,next)}catch(_){}
  syncViewerDisplayModeUi();draw();if(notify)msg(`Gerber görünüm modu: ${viewerDisplayModeLabel()}. Kaynak Gerber geometrisi ve ölçüler değişmedi.`);return true
}
window.ArdenixViewerDisplay=Object.freeze({mode:()=>viewerDisplayMode,set:setViewerDisplayMode,label:viewerDisplayModeLabel});
function viewerThinAssistCandidate(l){const name=String(l?.name||'').toLowerCase(),kind=String(l?.kind||'').toLowerCase();return kind==='outline'||/(^|[_.\-])(q|profile|outline|gko|gm1|edge|route|rout)([_.\-]|$)/i.test(name)}
function viewerThinAssistLayers(drawLayers){if(viewerDisplayMode!=='filled'||blend||!project)return [];return (drawLayers||[]).filter(viewerThinAssistCandidate)}
function measurementSourceLayer(d){ensureMeasurementMeta(d,dimensions.indexOf(d));return d?.sourceLayerId?layer(d.sourceLayerId):null}
function measurementVisibleInViewer(d){if(!project||!d)return true;ensureMeasurementMeta(d,dimensions.indexOf(d));if(d.followSourceLayer===false)return true;const src=measurementSourceLayer(d);if(src)return src.visible!==false;const ids=measurementLayerIds(d);return !ids.length||ids.some(id=>layer(id)?.visible!==false)}
function measurementDefaultName(d,index=0){const n=String(Math.max(1,index+1)).padStart(2,'0'),kind=d?.kind||'free',base=kind==='horizontal'?'Yatay Ölçü':kind==='vertical'?'Dikey Ölçü':kind==='wl'?'En / Boy':kind==='diameter'?'Çap':kind==='radius'?'Yarıçap':kind==='angle'?'Açı':kind==='center'?'Merkez Mesafesi':kind==='edge'?'Kenar Mesafesi':'Ölçü';return `${base} ${n}`}
function measurementLayerIds(d){if(!project)return [];const out=[],add=id=>{if(id&&project.layers.some(l=>l.id===id)&&!out.includes(id))out.push(id)};for(const id of d?.referenceLayerIds||[])add(id);add(d?.sourceLayerId);add(d?.target?.layerId);add(d?.a?.layerId);add(d?.b?.layerId);if(!out.length)add(active);return out}
function measurementLayerNames(d){const ids=measurementLayerIds(d),names=ids.map(id=>layerDisplayName(layer(id))).filter(Boolean);if(!names.length&&d?.sourceLayerName)names.push(d.sourceLayerName);return names}
function ensureMeasurementMeta(d,index=dimensions.indexOf(d)){if(!d)return d;const ids=[];const add=id=>{if(id&&!ids.includes(id))ids.push(id)};for(const id of d.referenceLayerIds||[])add(id);add(d.target?.layerId);add(d.a?.layerId);add(d.b?.layerId);add(d.sourceLayerId);if(!ids.length&&active)add(active);d.referenceLayerIds=ids;if(!d.sourceLayerId)d.sourceLayerId=ids[0]||active||null;if(!d.sourceLayerName)d.sourceLayerName=layer(d.sourceLayerId)?.name||d.target?.layer||d.a?.layer||d.b?.layer||'';if(!String(d.name||'').trim())d.name=measurementDefaultName(d,index<0?0:index);if(d.reportInclude==null)d.reportInclude=true;if(d.followSourceLayer==null)d.followSourceLayer=true;if(!['auto','detail','layer'].includes(d.reportViewMode))d.reportViewMode='auto';if(!Number.isFinite(Number(d.reportMargin)))d.reportMargin=.20;return d}
function selectedMeasurement(){if(selectedDims.size!==1)return null;const id=[...selectedDims][0];return dimensions.find(d=>ensureDimId(d)===id)||null}
function measurementInspectorEditor(d){if(!d)return '';const id=ensureDimId(d),idx=Math.max(0,dimensions.indexOf(d));ensureMeasurementMeta(d,idx);return `<div class="dimensionInspectorNameEditor"><label><span>Ölçü Adı</span><input type="text" maxlength="80" data-dimension-name="${id}" value="${esc(d.name)}" placeholder="Örn. Kart En, J3 Pitch"></label><div class="dimensionInspectorMeta"><span>ID</span><span>M${String(idx+1).padStart(2,'0')}</span><span>Kaynak Layer</span><span>${esc(measurementLayerNames(d).join(' + ')||'-')}</span><span>Tip</span><span>${esc(measureKindLabels[d.kind||'free']||d.kind||'Ölçü')}</span></div></div>`}
function measurementWorldBounds(d){if(!d)return null;if(d.kind==='wl'&&d.target)return {minX:d.target.minX,maxX:d.target.maxX,minY:d.target.minY,maxY:d.target.maxY};if((d.kind==='diameter'||d.kind==='radius')&&d.target){const rx=Math.max(0,Number(d.target.rx)||0),ry=Math.max(0,Number(d.target.ry)||rx);return {minX:d.target.x-rx,maxX:d.target.x+rx,minY:d.target.y-ry,maxY:d.target.y+ry}}if(d.a&&d.b){const end=effectiveMeasureEnd(d.a,d.b,d.kind||'free');return {minX:Math.min(d.a.x,end.x),maxX:Math.max(d.a.x,end.x),minY:Math.min(d.a.y,end.y),maxY:Math.max(d.a.y,end.y)}}return null}
function boundsUnion(list){const b=list.filter(Boolean);if(!b.length)return null;return {minX:Math.min(...b.map(x=>x.minX)),maxX:Math.max(...b.map(x=>x.maxX)),minY:Math.min(...b.map(x=>x.minY)),maxY:Math.max(...b.map(x=>x.maxY))}}
function expandBounds(b,marginMm){if(!b)return null;const m=Math.max(.2,Number(marginMm)||0);return {minX:b.minX-m,maxX:b.maxX+m,minY:b.minY-m,maxY:b.maxY+m}}
function measurementReportLayerBounds(d){return boundsUnion(measurementLayerIds(d).map(id=>layerBounds(layer(id))))}
function measurementReportViewBounds(d){ensureMeasurementMeta(d,dimensions.indexOf(d));const mb=measurementWorldBounds(d),lb=measurementReportLayerBounds(d)||project?.summary?.fitBounds||project?.summary?.bounds;if(!lb)return mb;const mode=d.reportViewMode||'auto';if(mode==='layer')return lb;if(!mb)return lb;const lw=Math.max(.001,lb.maxX-lb.minX),lh=Math.max(.001,lb.maxY-lb.minY),mw=Math.max(.001,mb.maxX-mb.minX),mh=Math.max(.001,mb.maxY-mb.minY),ratio=Math.max(mw/lw,mh/lh),kind=d.kind||'free',boardLike=kind==='wl'?ratio>.30:((kind==='horizontal'||kind==='vertical'||kind==='free'||kind==='center'||kind==='edge')&&ratio>.52);if(mode==='auto'&&boardLike)return lb;let factor;if(mode==='detail')factor=Math.max(.10,Number(d.reportMargin)||.20);else if(kind==='diameter'||kind==='radius')factor=.30;else if(kind==='wl')factor=.20;else factor=.24;const basis=Math.max(mw,mh,.35),minMargin=(kind==='diameter'||kind==='radius')?.28:.34,margin=Math.max(minMargin,basis*factor);return expandBounds(mb,margin)}
function reportSafeColor(hex){const m=String(hex||'').match(/^#?([0-9a-f]{6})$/i);if(!m)return '#31536f';const n=parseInt(m[1],16),r=(n>>16)&255,g=(n>>8)&255,b=n&255,lum=.2126*r+.7152*g+.0722*b;return lum>205?'#31536f':`#${m[1]}`}
function drawReportLayer(rc,l,view,tfx,tfy,s){if(!l?.objects?.length)return;const tmp=document.createElement('canvas');tmp.width=rc.canvas.width;tmp.height=rc.canvas.height;const lc=tmp.getContext('2d');lc.clearRect(0,0,tmp.width,tmp.height);lc.strokeStyle=reportSafeColor(l.color);lc.fillStyle=reportSafeColor(l.color);lc.globalAlpha=1;const objs=objectsInView(l,view);for(const o of objs)drawObjTo(lc,o,tfx,tfy,s,1,'erase');rc.save();rc.globalAlpha=.88;rc.drawImage(tmp,0,0);rc.restore()}
function reportArrowHead(c,x,y,ux,uy,color){const len=13,w=5.5,n=Math.hypot(ux,uy)||1,dx=ux/n,dy=uy/n,px=-dy,py=dx;c.beginPath();c.moveTo(x,y);c.lineTo(x+dx*len+px*w,y+dy*len+py*w);c.lineTo(x+dx*len-px*w,y+dy*len-py*w);c.closePath();c.fillStyle=color;c.fill()}
function reportLabel(c,x,y,text,sub=''){c.save();c.font='700 22px Segoe UI,Arial';const w=Math.max(c.measureText(text).width,sub?(c.font='600 14px Segoe UI,Arial',c.measureText(sub).width):0)+24;c.fillStyle='rgba(255,255,255,.94)';c.strokeStyle='rgba(155,170,184,.55)';c.lineWidth=1;c.fillRect(x-w/2,y-34,w,48+(sub?14:0));c.strokeRect(x-w/2,y-34,w,48+(sub?14:0));c.textAlign='center';c.fillStyle='#174f79';c.font='700 22px Segoe UI,Arial';c.fillText(text,x,y-7);if(sub){c.fillStyle='#65778a';c.font='600 14px Segoe UI,Arial';c.fillText(sub,x,y+13)}c.restore()}
function drawReportLinearDimension(c,d,tfx,tfy){const end=effectiveMeasureEnd(d.a,d.b,d.kind||'free'),a={x:tfx(d.a.x),y:tfy(d.a.y)},b={x:tfx(end.x),y:tfy(end.y)},dx=b.x-a.x,dy=b.y-a.y,color='#175e8d',horizontal=Math.abs(dx)>Math.abs(dy)*2.4,vertical=Math.abs(dy)>Math.abs(dx)*2.4;c.save();c.strokeStyle=color;c.fillStyle=color;c.lineWidth=3;c.setLineDash([]);let p1=a,p2=b,labelX=(a.x+b.x)/2,labelY=(a.y+b.y)/2;if(horizontal){const y=Math.max(a.y,b.y)+58;c.lineWidth=1.5;c.beginPath();c.moveTo(a.x,a.y);c.lineTo(a.x,y+10);c.moveTo(b.x,b.y);c.lineTo(b.x,y+10);c.stroke();c.lineWidth=3;c.beginPath();c.moveTo(a.x,y);c.lineTo(b.x,y);c.stroke();reportArrowHead(c,a.x,y,Math.sign(dx)||1,0,color);reportArrowHead(c,b.x,y,-(Math.sign(dx)||1),0,color);labelX=(a.x+b.x)/2;labelY=y-2}else if(vertical){const x=Math.max(a.x,b.x)+70;c.lineWidth=1.5;c.beginPath();c.moveTo(a.x,a.y);c.lineTo(x+10,a.y);c.moveTo(b.x,b.y);c.lineTo(x+10,b.y);c.stroke();c.lineWidth=3;c.beginPath();c.moveTo(x,a.y);c.lineTo(x,b.y);c.stroke();reportArrowHead(c,x,a.y,0,Math.sign(dy)||1,color);reportArrowHead(c,x,b.y,0,-(Math.sign(dy)||1),color);labelX=x;labelY=(a.y+b.y)/2}else{c.beginPath();c.moveTo(a.x,a.y);c.lineTo(b.x,b.y);c.stroke();reportArrowHead(c,a.x,a.y,dx,dy,color);reportArrowHead(c,b.x,b.y,-dx,-dy,color)}reportLabel(c,labelX,labelY,dimensionInspectorSummary(d),d.name||'');c.restore()}
function drawReportSizeDimension(c,d,tfx,tfy){const t=d.target,color='#175e8d',x1=tfx(t.minX),x2=tfx(t.maxX),yTop=tfy(t.maxY),yBottom=tfy(t.minY),y=Math.max(yTop,yBottom)+58,x=Math.max(x1,x2)+70;c.save();c.strokeStyle=color;c.fillStyle=color;c.lineWidth=1.5;c.beginPath();c.moveTo(x1,yBottom);c.lineTo(x1,y+10);c.moveTo(x2,yBottom);c.lineTo(x2,y+10);c.moveTo(x2,yTop);c.lineTo(x+10,yTop);c.moveTo(x2,yBottom);c.lineTo(x+10,yBottom);c.stroke();c.lineWidth=3;c.beginPath();c.moveTo(x1,y);c.lineTo(x2,y);c.moveTo(x,yTop);c.lineTo(x,yBottom);c.stroke();reportArrowHead(c,x1,y,1,0,color);reportArrowHead(c,x2,y,-1,0,color);reportArrowHead(c,x,yTop,0,Math.sign(yBottom-yTop)||1,color);reportArrowHead(c,x,yBottom,0,-(Math.sign(yBottom-yTop)||1),color);reportLabel(c,(x1+x2)/2,y,formatCompactMm(t.w),`${d.name||''} · En`);reportLabel(c,x,(yTop+yBottom)/2,formatCompactMm(t.h),`${d.name||''} · Boy`);c.restore()}
function drawReportRadialDimension(c,d,tfx,tfy){const t=d.target,color='#175e8d',cx=tfx(t.x),cy=tfy(t.y),vertical=d.radialAxis==='y',r=radialMeasurementRadius(d),rx=vertical?0:Math.abs(tfx(t.x+r)-cx),ry=vertical?Math.abs(tfy(t.y+r)-cy):0;let a,b;if(d.kind==='diameter'){a={x:cx-rx,y:cy-ry};b={x:cx+rx,y:cy+ry}}else{a={x:cx,y:cy};b={x:cx+rx,y:cy+ry}}c.save();c.strokeStyle=color;c.fillStyle=color;c.lineWidth=3;c.beginPath();c.moveTo(a.x,a.y);c.lineTo(b.x,b.y);c.stroke();if(d.kind==='diameter')reportArrowHead(c,a.x,a.y,vertical?0:1,vertical?1:0,color);reportArrowHead(c,b.x,b.y,vertical?0:-1,vertical?-1:0,color);c.beginPath();c.arc(cx,cy,5,0,Math.PI*2);c.fill();reportLabel(c,(a.x+b.x)/2,Math.min(a.y,b.y)-25,dimensionInspectorSummary(d),d.name||'');c.restore()}
function renderMeasurementReportCanvas(d,targetCanvas=qs('#measurementReportCanvas')){if(!d||!targetCanvas||!project)return null;ensureMeasurementMeta(d,dimensions.indexOf(d));const c=targetCanvas.getContext('2d'),w=targetCanvas.width,h=targetCanvas.height;c.setTransform(1,0,0,1,0,0);c.clearRect(0,0,w,h);c.fillStyle='#fbfcfd';c.fillRect(0,0,w,h);const view=measurementReportViewBounds(d);if(!view)return null;const bw=Math.max(.001,view.maxX-view.minX),bh=Math.max(.001,view.maxY-view.minY),pad=58,s=Math.min((w-pad*2)/bw,(h-pad*2)/bh),ox=(w-bw*s)/2-view.minX*s,oy=(h-bh*s)/2+view.maxY*s,tfx=x=>x*s+ox,tfy=y=>-y*s+oy;c.strokeStyle='rgba(130,145,160,.18)';c.lineWidth=1;c.strokeRect(tfx(view.minX),tfy(view.maxY),bw*s,bh*s);for(const id of measurementLayerIds(d)){const l=layer(id);if(l)drawReportLayer(c,l,view,tfx,tfy,s)}if(d.kind==='wl'&&d.target)drawReportSizeDimension(c,d,tfx,tfy);else if((d.kind==='diameter'||d.kind==='radius')&&d.target)drawReportRadialDimension(c,d,tfx,tfy);else if(d.a&&d.b)drawReportLinearDimension(c,d,tfx,tfy);return {view,scale:s,layers:measurementLayerNames(d)}}
function measurementReportIndex(d){return Math.max(0,dimensions.indexOf(d))}
function measurementReportItemId(d){return `M${String(measurementReportIndex(d)+1).padStart(2,'0')}`}
function renderMeasurementReportList(){const el=qs('#measurementReportList'),count=qs('#measurementReportCount');if(!el)return;for(let i=0;i<dimensions.length;i++)ensureMeasurementMeta(dimensions[i],i);const included=dimensions.filter(d=>d.reportInclude!==false).length;if(count)count.textContent=`${included}/${dimensions.length}`;if(!dimensions.length){el.innerHTML='<div class="reportEmpty"><b>Henüz ölçü yok</b><span>Viewer içinde ölçü oluşturup sağ Inspector’dan isim ver.</span></div>';return}el.innerHTML=dimensions.map((d,i)=>{const id=ensureDimId(d),selected=id===measurementReportState.selectedId,excluded=d.reportInclude===false,names=measurementLayerNames(d),layerName=names.join(' + ')||'Kaynak layer yok';return `<button type="button" class="measurementReportItem${selected?' selected':''}${excluded?' excluded':''}" data-report-dim-id="${id}"><span class="reportItemIndex">M${String(i+1).padStart(2,'0')}</span><span class="reportItemMain"><strong data-i18n-raw>${esc(d.name)}</strong><small>${esc(layerName)}</small></span><span class="reportItemValue">${esc(dimensionInspectorSummary(d))}</span><span class="reportItemStatus" title="${excluded?'Toplu rapora dahil değil':'Toplu rapora dahil'}">${excluded?'RAPOR DIŞI':'RAPORDA'}</span></button>`}).join('')}
function selectedReportMeasurement(){return dimensions.find(d=>ensureDimId(d)===measurementReportState.selectedId)||null}
function syncMeasurementReportSettings(d){
  const set=(id,v)=>{const e=qs(id);if(e)e.textContent=v};
  const empty=!d;set('#measurementReportNameReadOnly',empty?'-':d.name||'-');set('#measurementReportLayersReadOnly',empty?'-':measurementLayerNames(d).join(' + ')||'-');set('#measurementReportTypeReadOnly',empty?'-':measureKindLabels[d.kind||'free']||d.kind||'Ölçü');set('#measurementReportMetaId',empty?'-':measurementReportItemId(d));
  const inc=qs('#measurementReportInclude');if(inc){inc.checked=!empty&&d.reportInclude!==false;inc.disabled=empty}
  qsa('[data-report-view]').forEach(b=>{b.disabled=empty;b.classList.toggle('selected',!empty&&b.dataset.reportView===(d.reportViewMode||'auto'))});
  const margin=empty?.20:(Number(d.reportMargin)||.20);qsa('[data-report-margin]').forEach(b=>{b.disabled=empty;b.classList.toggle('selected',!empty&&Math.abs(Number(b.dataset.reportMargin)-margin)<.001)});
  const marginGroup=qs('#measurementReportMarginGroup');if(marginGroup)marginGroup.hidden=empty||(d.reportViewMode||'auto')!=='detail';
  ['#measurementReportOpenViewer','#measurementReportPrintOne','#measurementReportPrintSelected'].forEach(id=>{const b=qs(id);if(b)b.disabled=empty});
  const settings=qs('#measurementReportSettings');if(settings)settings.classList.toggle('is-empty',empty);
}
function renderMeasurementReportSelection(){const d=selectedReportMeasurement(),empty=qs('#measurementReportCanvasEmpty'),canvasEl=qs('#measurementReportCanvas');renderMeasurementReportList();const set=(id,v)=>{const e=qs(id);if(e)e.textContent=v};const projectLabel=workspaceProjectLabel()||project?.projectId||'Aktif proje';if(!d){if(empty)empty.hidden=false;set('#measurementReportId','-');set('#measurementReportName','Ölçü seç');set('#measurementReportValue','-');set('#measurementReportLayer','Layer: -');set('#measurementReportProjectFoot',`Project: ${projectLabel}`);set('#measurementReportReference','Reference: -');syncMeasurementReportSettings(null);return}ensureMeasurementMeta(d,measurementReportIndex(d));if(empty)empty.hidden=true;set('#measurementReportId',measurementReportItemId(d));set('#measurementReportName',d.name);set('#measurementReportValue',dimensionInspectorSummary(d));set('#measurementReportLayer',`Layer: ${measurementLayerNames(d).join(' + ')||'-'}`);set('#measurementReportProjectFoot',`Project: ${projectLabel}`);set('#measurementReportReference',`${measureKindLabels[d.kind||'free']||d.kind||'Ölçü'} · ${measurementReportIndex(d)+1}/${Math.max(1,dimensions.length)}`);syncMeasurementReportSettings(d);requestAnimationFrame(()=>renderMeasurementReportCanvas(d,canvasEl))}
function selectMeasurementReport(id){const n=Number(id);if(!Number.isFinite(n))return;measurementReportState.selectedId=n;renderMeasurementReportSelection()}
function openMeasurementReport(){if(!project){msg('Measurement Report için önce Gerber/ZIP aç.');return}for(let i=0;i<dimensions.length;i++)ensureMeasurementMeta(dimensions[i],i);measurementReportState.open=true;const current=selectedMeasurement();if(current)measurementReportState.selectedId=ensureDimId(current);else if(!dimensions.some(d=>ensureDimId(d)===measurementReportState.selectedId))measurementReportState.selectedId=dimensions[0]?ensureDimId(dimensions[0]):null;const ws=qs('#measurementReportWorkspace');if(ws)ws.hidden=false;document.body.classList.add('measurementReportOpen');const p=qs('#measurementReportProject');if(p)p.textContent=workspaceProjectLabel()||project.projectId||'Aktif proje';renderMeasurementReportSelection();msg(dimensions.length?'Measurement Report açıldı. Her ölçü ayrı Gerber görünümü olarak raporlanır.':'Measurement Report açıldı; henüz ölçü yok.')}
function closeMeasurementReport(){measurementReportState.open=false;const ws=qs('#measurementReportWorkspace');if(ws)ws.hidden=true;document.body.classList.remove('measurementReportOpen');msg('Gerber Viewer çalışma alanına dönüldü.')}
function zoomToMeasurementViewer(d){if(!d||!project)return;if(measurementReportState.open)closeMeasurementReport();const ids=measurementLayerIds(d),changed=[];for(const id of ids){const l=layer(id);if(l&&l.visible===false){l.visible=true;changed.push(l)}}if(ids[0])active=ids[0];if(changed.length)refreshVisibilityInteractionIndexes(changed);selectedDims.clear();selectedDims.add(ensureDimId(d));selectedAnnotation=null;const b=measurementWorldBounds(d);if(b){rememberViewBeforeAction();const bw=Math.max(.01,b.maxX-b.minX),bh=Math.max(.01,b.maxY-b.minY),m=Math.max(2,Math.max(bw,bh)*.35);fitToBounds(expandBounds(b,m),.78)}renderLayers();updateInspector();draw();msg(`${d.name} Viewer içinde gösteriliyor.`)}
function printMeasurementReport(selectedOnly=false){if(!project){msg('Yazdırmak için proje aç.');return}let items=selectedOnly?[selectedReportMeasurement()].filter(Boolean):dimensions.filter(d=>{ensureMeasurementMeta(d,dimensions.indexOf(d));return d.reportInclude!==false});if(!items.length){msg('Yazdırılacak ölçü yok.');return}const win=window.open('','_blank');if(!win){msg('Yazdırma penceresi tarayıcı tarafından engellendi. Pop-up izni ver.');return}const pages=items.map(d=>{const c=document.createElement('canvas');c.width=1440;c.height=900;renderMeasurementReportCanvas(d,c);return {d,img:c.toDataURL('image/png')}}),projectLabel=workspaceProjectLabel()||project.projectId||'Aktif proje',reportDate=new Intl.DateTimeFormat(window.ArdenixI18n?.getLocale()||'tr',{year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());const title=esc(projectLabel||'Deka Measurement Report');win.document.open();win.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>${title} - Measurement Report</title><style>@page{size:A4 landscape;margin:10mm}*{box-sizing:border-box}body{margin:0;font-family:Segoe UI,Arial;color:#172231;background:#fff}.page{height:185mm;display:flex;flex-direction:column;page-break-after:always}.page:last-child{page-break-after:auto}.head{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:1px solid #ccd6df;padding:0 0 5mm}.head small{font:700 9.5px Consolas;color:#657789;letter-spacing:.08em}.head h1{font-size:20px;margin:2mm 0 0}.value{text-align:right}.value b{display:block;font:800 19px Consolas;color:#174f79}.drawing{flex:1;display:grid;place-items:center;padding:6mm 0}.drawing img{max-width:100%;max-height:132mm;border:1px solid #d9e0e6}.meta{display:grid;grid-template-columns:1.2fr 1fr 1fr;gap:5mm;border-top:1px solid #d9e0e6;padding-top:3.5mm;color:#657789;font-size:9.5px}.meta span:nth-child(2){text-align:center}.meta span:last-child{text-align:right}.docfoot{display:flex;justify-content:space-between;padding-top:2mm;color:#81909f;font-size:8.5px}@media print{body{-webkit-print-color-adjust:exact;print-color-adjust:exact}}</style></head><body>${pages.map(({d,img},i)=>`<section class="page"><div class="head"><div><small>${measurementReportItemId(d)} · DEKA MEASUREMENT REPORT</small><h1 data-i18n-raw>${esc(d.name)}</h1></div><div class="value"><small>MEASUREMENT</small><b>${esc(dimensionInspectorSummary(d))}</b></div></div><div class="drawing"><img src="${img}"></div><div class="meta"><span><span>Layer:</span> <span data-i18n-raw>${esc(measurementLayerNames(d).join(' + ')||'-')}</span></span><span>${esc(measureKindLabels[d.kind||'free']||d.kind||'Ölçü')}</span><span>Page ${i+1} / ${pages.length}</span></div><div class="docfoot"><span><span>Project:</span> <span data-i18n-raw>${esc(projectLabel)}</span></span><span>${esc(reportDate)} · Deka Gerber Viewer V${APP_VERSION}</span></div></section>`).join('')}</body></html>`);win.document.close();window.ArdenixI18n?.localizeDocument(win.document);setTimeout(()=>{win.focus();win.print()},250)}
function bindMeasurementReportWorkspace(){qs('#measurementReportBack')?.addEventListener('click',closeMeasurementReport);qs('#measurementReportList')?.addEventListener('click',e=>{const item=e.target.closest('[data-report-dim-id]');if(item)selectMeasurementReport(item.dataset.reportDimId)});qs('#measurementReportInclude')?.addEventListener('change',e=>{const d=selectedReportMeasurement();if(!d)return;d.reportInclude=!!e.target.checked;markViewerDocumentDirty('measurement report include');renderMeasurementReportList()});qs('#measurementReportSettings')?.addEventListener('click',e=>{const d=selectedReportMeasurement();if(!d)return;const view=e.target.closest('[data-report-view]');if(view){d.reportViewMode=view.dataset.reportView;markViewerDocumentDirty('measurement report view');renderMeasurementReportSelection();return}const margin=e.target.closest('[data-report-margin]');if(margin){d.reportMargin=Number(margin.dataset.reportMargin)||.20;markViewerDocumentDirty('measurement report margin');renderMeasurementReportSelection();return}});qs('#measurementReportOpenViewer')?.addEventListener('click',()=>zoomToMeasurementViewer(selectedReportMeasurement()));qs('#measurementReportPrintOne')?.addEventListener('click',()=>printMeasurementReport(true));qs('#measurementReportPrintSelected')?.addEventListener('click',()=>printMeasurementReport(true));qs('#measurementReportPrintAll')?.addEventListener('click',()=>printMeasurementReport(false));window.addEventListener('keydown',e=>{if(measurementReportState.open&&e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();closeMeasurementReport()}},true)}
window.ArdenixMeasurementReports={open:openMeasurementReport,close:closeMeasurementReport,print:printMeasurementReport,state:()=>({version:APP_VERSION,open:measurementReportState.open,selectedId:measurementReportState.selectedId,count:dimensions.length,included:dimensions.filter(d=>d.reportInclude!==false).length}),renderSelected:()=>renderMeasurementReportSelection(),measurementMeta:()=>dimensions.map((d,i)=>{ensureMeasurementMeta(d,i);return {id:ensureDimId(d),name:d.name,layers:measurementLayerNames(d),value:dimensionInspectorSummary(d),include:d.reportInclude!==false,viewMode:d.reportViewMode,sourceVisible:measurementVisibleInViewer(d)}})};

function renderViewerContextInspector(l){const info=qs('#toolInfo'),title=qs('#viewerContextTitle'),count=qs('#viewerContextCount');if(!info)return;if(mode==='measure'||selectedDims.size){if(title)title.textContent='Ölçümler';if(count)count.textContent=`${dimensions.length}`;const rows=dimensions.map((d,i)=>{ensureMeasurementMeta(d,i);const id=ensureDimId(d),selected=selectedDims.has(id),layers=measurementLayerNames(d).join(' + '),visible=measurementVisibleInViewer(d);return `<button type="button" class="dimensionInspectorRow${selected?' selected':''}${visible?'':' layerHidden'}" data-dimension-id="${id}" title="${esc(layers||'Kaynak layer yok')}${visible?'':' · kaynak katman kapalı'}"><b>${String(i+1).padStart(2,'0')}</b><span data-i18n-raw>${esc(d.name)}</span><em>${esc(dimensionInspectorSummary(d))}</em><i title="${visible?'Kaynak katman açık':'Kaynak katman kapalı · ölçü Viewer’da gizli'}">${visible?'':'◌'}</i></button>`}).join(''),chosen=selectedMeasurement();info.innerHTML=`<div class="small">${measureStart?'Bitiş noktasını seç.':'Ölçüyü seç; adını burada ver. İsim ve kaynak layer .arxcam içinde saklanır.'}</div><div class="dimensionInspectorList">${rows||'<div class="small">Henüz ölçü yok.</div>'}</div>${measurementInspectorEditor(chosen)}<div class="inspectorActionRow"><button type="button" data-context-action="delete-dim">Seçileni Sil</button><button type="button" data-context-action="clear-dim">Tümünü Temizle</button></div>`;return}if(viewOrientationActive()){if(title)title.textContent='Görünüm Yönü';if(count)count.textContent='VIEW';const o=normalizeViewOrientation();info.innerHTML=`<div class="kv"><span>Yön</span><span>${esc(viewOrientationLabel())}</span></div><div class="kv"><span>Dönüş</span><span>${o.rotation}°</span></div><div class="kv"><span>Yatay ayna</span><span>${o.mirrorX?'Açık':'Kapalı'}</span></div><div class="kv"><span>Dikey ayna</span><span>${o.mirrorY?'Açık':'Kapalı'}</span></div><div class="small">Bu dönüşüm yalnızca kamera/görünüm katmanındadır. Gerber koordinatları değişmez.</div><div class="inspectorActionRow"><button type="button" data-context-action="reset-orientation">Yönü Sıfırla</button></div>`;return}if(title)title.textContent='Katman / Proje';if(count)count.textContent='';info.innerHTML=l?layerInspectorHtml(l):'Katman seç.'}
function updateInspector(){if(!project)return;const l=layer(active)||project.layers[0];syncInspectorLayerCard(l);renderViewerContextInspector(l);updateAuditButton();updateToolbarObjectFields(null,l);qs('#sv').textContent=project.layers.filter(x=>x.visible).length;qs('#so').textContent=project.layers.filter(x=>x.visible).reduce((s,x)=>s+x.objectCount,0).toLocaleString('tr-TR')}
function projectSignature(){if(!project)return null;const s=project.summary||{};return {id:project.projectId||'',layerCount:project.layers?.length||0,objectCount:s.objectCount||0,widthMm:s.widthMm||0,heightMm:s.heightMm||0,layerNames:(project.layers||[]).map(l=>l.name)}}
function savedWorkspaceProjectLabel(ws){return ws?.displayName||ws?.project?.displayName||ws?.project?.signature?.id||ws?.project?.id||ws?.embeddedProject?.projectId||''}
function browserSaveMode(){return window.showSaveFilePicker?'Chrome/Edge native picker':'Download fallback'}
function rememberRecent(type,name){if(!name)return;try{const key=`ardenix.viewer.alpha1.recent.${type}`,list=JSON.parse(localStorage.getItem(key)||'[]').filter(x=>x&&x!==name);list.unshift(name);localStorage.setItem(key,JSON.stringify(list.slice(0,5)))}catch(e){}updateRecentList()}
function readRecent(type){try{return JSON.parse(localStorage.getItem(`ardenix.viewer.alpha1.recent.${type}`)||'[]')}catch(e){return []}}
function updateRecentList(){const el=qs('#recentMenuPanel');if(!el)return;const projects=readRecent('projects'),workspaces=readRecent('workspaces'),items=[...projects.map(x=>`<div class="menuItem disabled recentMenuItem"><span>Gerber · ${esc(x)}</span></div>`),...workspaces.map(x=>`<div class="menuItem disabled recentMenuItem"><span>.arxcam · ${esc(x)}</span></div>`)];el.innerHTML=items.length?items.join(''):'<div class="menuItem disabled"><span>Henüz kayıt yok.</span></div>'}
function updateWorkspacePanel(ws=null,report=null,pending=false){const notice=qs('#workspaceNotice');if(!notice)return;qs('#workspaceName').textContent=workspaceFileName||'-';qs('#workspaceProject').textContent=savedWorkspaceProjectLabel(ws)||workspaceProjectLabel()||'-';qs('#workspaceMatch').textContent=report?`${report.matched}/${report.savedLayerCount} layer, ${report.dimensions} dim`:'-';qs('#workspaceSaveMode').textContent=browserSaveMode();notice.classList.remove('warn','ok');if(pending){notice.classList.add('warn');notice.textContent='Eski state-only workspace okundu. Uygulamak için ilgili Gerber/projeyi aç.'}else if(report){notice.classList.add(report.warnings.length?'warn':'ok');notice.textContent=report.warnings.length?report.warnings.join(' | '):'Proje/workspace uyumlu görünüyor.'}else{notice.textContent=project?'Save Project As ile kartı ve çalışma durumunu tek .arxcam dosyasına kaydedebilirsin.':'Project .arxcam veya Gerber/ZIP aç.'}updateRecentList()}
function compareWorkspace(ws){const savedLayers=Array.isArray(ws.layers)?ws.layers:[],savedProject=ws.project||{},sig=savedProject.signature||{},byId=new Map(savedLayers.map(l=>[l.id,l])),byName=new Map(savedLayers.map(l=>[l.name,l]));let matched=0;for(const l of project.layers){if(byId.has(l.id)||byName.has(l.name))matched++}const warnings=[],savedLayerCount=savedLayers.length||savedProject.layers?.length||0;if(sig.id&&project.projectId&&sig.id!==project.projectId)warnings.push(`Project adı farklı: ${sig.id} / ${project.projectId}`);if(savedLayerCount&&savedLayerCount!==project.layers.length)warnings.push(`Layer sayısı farklı: workspace ${savedLayerCount}, açık proje ${project.layers.length}`);if(savedLayerCount&&matched===0)warnings.push('Hiç layer eşleşmedi; workspace uygulanmadı.');else if(savedLayerCount&&matched<Math.ceil(Math.min(savedLayerCount,project.layers.length)/2))warnings.push(`Düşük layer eşleşmesi: ${matched}/${savedLayerCount}`);const dimensionsCount=Array.isArray(ws.dimensions)?ws.dimensions.length:0;return {matched,savedLayerCount,warnings,dimensions:dimensionsCount,severe:savedLayerCount&&matched===0}}
function openLayerContext(e,id){e.preventDefault();e.stopPropagation();if(!project)return;const l=layer(id);if(!l)return;const menu=qs('#layerContext'),idx=project.layers.findIndex(x=>x.id===id)+1,safeId=escJs(id);menu.innerHTML=`<div class="ctxItem" onclick="runLayerContextAction('toggle-visible','${safeId}')">${l.visible?'<span class="ctxCheck">✓</span>':''}<span>Visible ${l.visible?'(ON)':'(OFF)'}</span><span class="ctxHint">V</span></div><div class="ctxItem" onclick="runLayerContextAction('only','${safeId}')"><span>Only This Layer Visible</span></div><div class="ctxItem" onclick="runLayerContextAction('show-all','${safeId}')"><span>Show All Layers</span></div><div class="ctxSep"></div><div class="ctxItem" onclick="runLayerContextAction('set-active','${safeId}')"><span>Set Active Layer</span><span class="ctxHint">#${idx}</span></div><div class="ctxItem" onclick="runLayerContextAction('rename','${safeId}')"><span>Yeniden Adlandır / Rename</span></div>${l.displayAlias?`<div class="ctxItem" onclick="runLayerContextAction('reset-name','${safeId}')"><span>Orijinal İsme Dön / Reset name</span></div>`:''}<div class="ctxItem" onclick="runLayerContextAction('color','${safeId}')"><span>Color...</span><span class="ctxHint">${esc(l.color)}</span></div><div class="ctxItem" onclick="runLayerContextAction('opacity','${safeId}')"><span>Opacity...</span><span class="ctxHint">${Math.round(l.opacity*100)}%</span></div><div class="ctxSep"></div><div class="ctxItem" onclick="runLayerContextAction('rotate-90','${safeId}')"><span>Döndür 90° ↻</span><span class="ctxHint">Bu katman</span></div><div class="ctxItem" onclick="runLayerContextAction('rotate-180','${safeId}')"><span>Döndür 180°</span></div><div class="ctxItem" onclick="runLayerContextAction('rotate-270','${safeId}')"><span>Döndür 270° ↺</span></div><div class="ctxItem" onclick="runLayerContextAction('mirror-x','${safeId}')"><span>Mirror X (sol ↔ sağ)</span></div><div class="ctxItem" onclick="runLayerContextAction('mirror-y','${safeId}')"><span>Mirror Y (üst ↔ alt)</span></div><div class="ctxItem" onclick="runLayerContextAction('undo-transform','${safeId}')"><span>Son işlemi geri al</span><span class="ctxHint">Undo</span></div><div class="ctxSep"></div><div class="ctxItem" onclick="runLayerContextAction('zoom','${safeId}')"><span>Zoom To Layer</span></div><div class="ctxItem" onclick="runLayerContextAction('properties','${safeId}')"><span>Layer Properties...</span></div><div class="ctxItem" onclick="runLayerContextAction('copy','${safeId}')"><span>Copy Layer Info</span></div><div class="ctxSep"></div><div class="ctxItem disabled"><span>Compare Layer...</span><span class="ctxHint">Roadmap</span></div>`;positionContextMenu(menu,e.clientX,e.clientY);menu.classList.add('show')}
function positionContextMenu(menu,x,y){
  // Measure actual menu after populating, instead of fixed 315px: extra
  // Rotate/Mirror actions must remain visible on small laptop screens.
  const wasShown=menu.classList.contains('show');
  menu.style.left='0px';menu.style.top='0px';menu.classList.add('show');
  const w=Math.max(235,menu.offsetWidth||235),h=Math.max(315,menu.offsetHeight||315);
  menu.style.left=`${Math.max(8,Math.min(x,innerWidth-w-8))}px`;
  menu.style.top=`${Math.max(8,Math.min(y,innerHeight-h-8))}px`;
  if(!wasShown)menu.classList.remove('show');
}
function hideLayerContext(){const m=qs('#layerContext');if(m)m.classList.remove('show')}
function runLayerContextAction(action,id){hideLayerContext();const l=layer(id);if(!l)return;
  if(action==='rename'){renameLayer(id);return}if(action==='reset-name'){setLayerAlias(id,'');return}
  // Use the right-clicked row ID explicitly. Do not call setActive(): that
  // helper can make hidden layers visible as a side effect.
  if(action==='rotate-90'||action==='rotate-180'||action==='rotate-270'){
    window.ArdenixLayerTransform?.rotate?.(id,Number(action.split('-')[1]));return;
  }
  if(action==='mirror-x'||action==='mirror-y'){
    window.ArdenixLayerTransform?.mirror?.(id,action.slice(-1));return;
  }
  if(action==='undo-transform'){window.ArdenixLayerTransform?.undo?.(id);return;}
  if(action==='toggle-visible'){toggleLayer(id,!l.visible);msg(`${l.name}: ${l.visible?'visible':'hidden'}.`);return}if(action==='only'){setOnlyActive(true,id);return}if(action==='show-all'){allLayersVisible();return}if(action==='set-active'){setActive(id);msg(`Active layer: ${l.name}`);return}if(action==='color'){pickLayerColor(id);return}if(action==='opacity'){promptLayerOpacity(id);return}if(action==='zoom'){zoomToLayer(id);return}if(action==='properties'){showLayerProperties(id);return}if(action==='copy'){copyLayerInfo(id);return}}
function pickLayerColor(id){const l=layer(id);if(!l)return;const input=document.createElement('input');input.type='color';input.value=l.color||'#ffffff';input.style.position='fixed';input.style.left='-1000px';document.body.appendChild(input);input.onchange=()=>{setColor(id,input.value);renderLayers();msg(`Layer color updated: ${l.name}`);input.remove()};input.onblur=()=>setTimeout(()=>input.remove(),250);input.click()}
function promptLayerOpacity(id){const l=layer(id);if(!l)return;const value=prompt(uiText526('Opacity 10-100 (%)'),String(Math.round(l.opacity*100)));if(value==null)return;const n=Math.max(10,Math.min(100,Number(value)));if(!Number.isFinite(n)){msg('Opacity değeri geçersiz.');return}setOpacity(id,n);commitLayerOpacity();renderLayers();msg(`Layer opacity updated: ${l.name} ${n}%`)}
function zoomToLayer(id){
  const l=layer(id);if(!l){msg('Katman bulunamadı.');return;}
  const b=layerBounds(l);if(!b){msg('Bu layer için zoom yapılacak obje/bounds yok.');return;}
  cancelSmoothWheelZoom(false);commitViewGesture();rememberViewBeforeAction();
  if(!fitToBounds(b,.78)){msg('Katman sınırları görünüm için geçersiz.');return;}
  active=id;renderLayers();updateInspector();
  // On transformed heavy projects, keep the preview alive rather than forcing
  // a synchronous full-board tile rebuild on the UI thread.
  if(heavyBoardForDeferredRender()){const preview=startDeferredBoardRender('fit-active-layer');if(preview)armInitialBoardCompletion(project);}
  else draw();
  msg(`Zoom to layer: ${l.name}`);
}
function showLayerProperties(id){const l=layer(id);if(!l)return;const s=layerStats(l);qs('#toolInfo').innerHTML=`<div class="kv"><span>Layer</span><span>#${s.index} ${esc(layerDisplayName(l))}</span></div><div class="kv"><span>Original file</span><span>${esc(l.name)}</span></div><div class="kv"><span>Objects</span><span>${s.total.toLocaleString('tr-TR')}</span></div><div class="kv"><span>Traces</span><span>${s.traces} (${s.arcs} arcs)</span></div><div class="kv"><span>Polygons</span><span>${s.polygons}</span></div><div class="kv"><span>Pads</span><span>${s.pads}</span></div><div class="kv"><span>Size</span><span>${s.size}</span></div><div class="kv"><span>Extents</span><span>${esc(s.extents)}</span></div><div class="kv"><span>Polarity</span><span>${esc(s.paint)}</span></div><div class="kv"><span>Polarity Changes</span><span>${s.polarityChanges}</span></div>${layerAuditHtml(l,true)}`;updateToolbarObjectFields(null,l);alert(layerInfoText(l));msg(`Layer properties: ${l.name}`)}
function copyLayerInfo(id){const l=layer(id),b=layerBounds(l);if(!l)return;const text=layerInfoText(l,b);if(navigator.clipboard?.writeText){navigator.clipboard.writeText(text).then(()=>msg(`Layer info copied: ${l.name}`)).catch(()=>msg('Clipboard izni alınamadı.'))}else{msg('Clipboard desteklenmiyor. Layer Properties üzerinden bilgiyi görebilirsin.')}}
function layerInfoText(l){const s=layerStats(l),a=l.meta?.audit||{},cmd=a.commands||{},modal=a.modalCommands||{};return `Deka CAM Layer Properties\nLayer ${s.index}: ${layerDisplayName(l)}\nOriginal file: ${l.name}\n${s.traces} traces (${s.arcs} arcs), ${s.polygons} polygons, ${s.pads} pads\nsize: ${s.size}\nextents: ${s.extents}\n${s.paint}\npolarity changes: ${s.polarityChanges}\n\nKind: ${l.kind}\nVisible: ${l.visible?'ON':'OFF'}\nColor: ${l.color}\nOpacity: ${Math.round((l.opacity||1)*100)}%\nSource: ${l.meta?.source||'Gerber/Drill'}\nApertures/Tools: ${l.meta?.apertures||l.meta?.tools||'-'}\n\nRender Audit\ncommands D01/D02/D03: ${cmd.draw||0}/${cmd.move||0}/${cmd.flash||0}\nmodal D01/D02/D03: ${modal.draw||0}/${modal.move||0}/${modal.flash||0}\nobject types: ${mapText(a.objectTypes)}\naperture shapes: ${mapText(a.apertureShapes)}\nconverted strokes: ${mapText(a.convertedStrokes)}\nline caps: ${mapText(a.lineCaps)}\ndcodes: ${mapText(a.dcodes)}\napertures: ${mapText(a.apertures)}\nscanline/fillLine: ${a.scanlineFillLines||0}/${a.fillLineObjects||0}\nsolidified fills: ${a.solidifiedFills||0}`}
function layerStats(l){const b=layerBounds(l),objs=Array.isArray(l.objects)?l.objects:[];let traces=0,arcs=0,polygons=0,pads=0,polarityChanges=0,lastPol=null,clearCount=0;for(const o of objs){if(o.type==='line')traces++;else if(o.type==='arc')arcs++;else if(o.type==='poly')polygons++;else if(['rect','oval','circle'].includes(o.type))pads++;else pads++;const pol=o.pol||'dark';if(pol==='clear')clearCount++;if(lastPol&&lastPol!==pol)polarityChanges++;lastPol=pol}const w=b?Math.max(0,b.maxX-b.minX):0,h=b?Math.max(0,b.maxY-b.minY):0;const ext=b?`(${formatUnitValue(b.minX)}, ${formatUnitValue(b.minY)}) (${formatUnitValue(b.maxX)}, ${formatUnitValue(b.maxY)}) ${unitName()}`:'-';const paint=clearCount?`Mixed polarity, Paint (${clearCount} clear objects)`:'Positive, Paint';return {index:(project?.layers?.findIndex(x=>x.id===l.id)??-1)+1,total:objs.length,traces,arcs,polygons,pads,polarityChanges,size:`${formatUnit(w)} by ${formatUnit(h)}`,extents:ext,paint}}
function layerBounds(l){
  if(!l)return null;
  const revision=Number(l.geometryRevision)||0;
  const valid=b=>b&&['minX','minY','maxX','maxY'].every(k=>Number.isFinite(Number(b[k])));
  // A large layer must not rewalk every polygon/flash on each 'Fit Layer'.
  // invalidateLayerGeometryCache deletes bounds when affine geometry changes.
  if(valid(l.bounds)&&(l._boundsAtGeometryRevision==null||l._boundsAtGeometryRevision===revision)){
    l._boundsAtGeometryRevision=revision;return l.bounds;
  }
  if(!Array.isArray(l.objects)||!l.objects.length)return null;
  let b=null;
  for(const o of l.objects){const ob=objBounds(o);if(!valid(ob))continue;
    if(!b)b={...ob};else{b.minX=Math.min(b.minX,ob.minX);b.minY=Math.min(b.minY,ob.minY);b.maxX=Math.max(b.maxX,ob.maxX);b.maxY=Math.max(b.maxY,ob.maxY);}
  }
  l.bounds=b;l._boundsAtGeometryRevision=revision;return b;
}
function objBounds(o){if(!o)return null;if(o._bounds)return o._bounds;let b=null;if(o.type==='line'){const pad=(o.w||0)/2;b={minX:Math.min(o.x1,o.x2)-pad,minY:Math.min(o.y1,o.y2)-pad,maxX:Math.max(o.x1,o.x2)+pad,maxY:Math.max(o.y1,o.y2)+pad}}else if(o.type==='poly'){b=polyBoundsObject(o)}else if(o.type==='rect')b={minX:o.x,minY:o.y,maxX:o.x+o.w,maxY:o.y+o.h};else if(o.type==='oval')b={minX:o.x-o.w/2,minY:o.y-o.h/2,maxX:o.x+o.w/2,maxY:o.y+o.h/2};else if(Number.isFinite(o.r))b={minX:o.x-o.r,minY:o.y-o.r,maxX:o.x+o.r,maxY:o.y+o.r};if(b)Object.defineProperty(o,'_bounds',{value:b,writable:true,configurable:true});return b}
function interactionLayers(){return project?.layers?.filter(l=>l.visible!==false)||[]}
function interactionStats(){const loaded=Number(project?.summary?.objectCount)||0,visible=interactionLayers().reduce((n,l)=>n+(Number(l.objectCount??l.objects?.length)||0),0),indexed=Number(snapGrid?.objectCount)||0;return {loaded,visible,indexed,layers:interactionLayers().length}}
function cacheObjectBounds(){if(!project)return;for(const l of interactionLayers())for(const o of l.objects||[])objBounds(o)}
function spatialCellSize(){const b=project?.summary?.bounds||{minX:0,minY:0,maxX:100,maxY:100},w=Math.max(1,b.maxX-b.minX),h=Math.max(1,b.maxY-b.minY);return Math.max(2,Math.min(12,Math.max(w,h)/90))}
// A rotated/mirrored layer invalidates only its own spatial index. Keep all
// unchanged layer indexes when their shared cell origin/size still matches;
// rebuilding every Gerber layer on each GTP Mirror caused unnecessary stalls.
function spatialIndexCurrent(l,cell){
  const g=l?._spatial,b=project?.summary?.bounds;
  return !!(g&&Math.abs(Number(g.cell)-cell)<1e-9
    &&g.minX===(b?.minX||0)&&g.minY===(b?.minY||0)
    &&g.marks?.length===(l.objects?.length||0)&&g.padMap instanceof Map
    &&g.revision===(Number(l.geometryRevision)||0));
}
function buildSpatialIndex(){if(!project)return;const cell=spatialCellSize(),visible=new Set(interactionLayers());for(const l of project.layers||[]){if(visible.has(l)){if(!spatialIndexCurrent(l,cell))buildLayerSpatialIndex(l,cell)}else delete l._spatial}}
function refreshInteractionIndexes(){if(!project){snapGrid=null;return}buildSpatialIndex();buildSnapGrid()}
function refreshVisibilityInteractionIndexes(layers){if(!project){snapGrid=null;return}const cell=spatialCellSize();for(const l of layers||[]){if(!l||l.visible===false)continue;if(spatialIndexCurrent(l,cell))continue;buildLayerSpatialIndex(l,cell)}buildSnapGrid()}
function buildLayerSpatialIndex(l,cell){
  const map=new Map(),padMap=new Map(),minX=project?.summary?.bounds?.minX||0,minY=project?.summary?.bounds?.minY||0,objs=l.objects||[];
  let orderSensitive=false,lastPol=null;
  for(let oi=0;oi<objs.length;oi++){
    const o=objs[oi],pol=o?.pol==='clear'?'clear':'dark';
    if(lastPol!==null&&pol!==lastPol)orderSensitive=true;lastPol=pol;
    // Centre-only index is independent of the full raster/snap boxes: an
    // oversized GTP polygon or silkscreen line can cover thousands of cells,
    // but can never be a Pick & Place pad centre. One flash -> one pad cell.
    if(pol==='dark'&&(o?.type==='circle'||o?.type==='oval'||o?.type==='rect')){
      const px=Number(o.x)+(o.type==='rect'?Number(o.w||0)/2:0),py=Number(o.y)+(o.type==='rect'?Number(o.h||0)/2:0);
      if(Number.isFinite(px)&&Number.isFinite(py)){
        const key=Math.floor((px-minX)/cell)+','+Math.floor((py-minY)/cell);
        let pads=padMap.get(key);if(!pads){pads=[];padMap.set(key,pads)}pads.push(oi);
      }
    }
    const b=objBounds(o);if(!b)continue;
    const x0=Math.floor((b.minX-minX)/cell),x1=Math.floor((b.maxX-minX)/cell),y0=Math.floor((b.minY-minY)/cell),y1=Math.floor((b.maxY-minY)/cell);
    for(let x=x0;x<=x1;x++)for(let y=y0;y<=y1;y++){
      const k=x+','+y;let arr=map.get(k);if(!arr){arr=[];map.set(k,arr)}arr.push(oi);
    }
  }
  Object.defineProperty(l,'_spatial',{value:{cell,minX,minY,map,padMap,orderSensitive,marks:new Uint32Array(objs.length),generation:0,revision:Number(l.geometryRevision)||0},writable:true,configurable:true});
}
function objectsInView(l,view){if(l?.bounds&&view&&!boundsIntersect(l.bounds,view))return [];const s=l?._spatial,objs=l?.objects||[];if(!s)return objs.filter(o=>boundsIntersect(objBounds(o),view));const x0=Math.floor((view.minX-s.minX)/s.cell),x1=Math.floor((view.maxX-s.minX)/s.cell),y0=Math.floor((view.minY-s.minY)/s.cell),y1=Math.floor((view.maxY-s.minY)/s.cell),hits=[];let gen=(s.generation+1)>>>0;if(gen===0){s.marks.fill(0);gen=1}s.generation=gen;for(let x=x0;x<=x1;x++){for(let y=y0;y<=y1;y++){const arr=s.map.get(x+','+y);if(!arr)continue;for(const oi of arr){if(s.marks[oi]===gen)continue;s.marks[oi]=gen;const o=objs[oi];if(boundsIntersect(objBounds(o),view))hits.push(oi)}}}if(s.orderSensitive&&hits.length>1)hits.sort((a,b)=>a-b);const out=new Array(hits.length);for(let i=0;i<hits.length;i++)out[i]=objs[hits[i]];return out}
function fmt(v){return Number(v||0).toFixed(3)}
function unitName(){return unitMode==='inch'?'inch':'mm'}
function unitShortName(){return unitMode==='inch'?'in':'mm'}
function displayValue(v){return unitMode==='inch'?Number(v||0)/25.4:Number(v||0)}
function formatUnitValue(v,d=3){return displayValue(v).toFixed(d)}
function formatUnit(v,d=3){return `${formatUnitValue(v,d)} ${unitName()}`}
function updateUnitUi(redraw=true){syncUserOriginUi();const name=unitName();const b=qs('#unitsBtn');if(b){b.textContent=name;b.title=`Toggle display units (${name})`}const s=qs('#unitStatus');if(s)s.textContent=name;if(project)updateSummaryLabelsOnly();if(hoverHit)updateObjectInspector(hoverHit);else if(project)updateInspector();if(measureStart&&measureHover)updateMeasureStatus(measureStart,measureHover);else updateMeasureStatus(null,null);if(redraw)draw()}
function updateSummaryLabelsOnly(){if(!project)return;const size=qs('#sumSize'),hasOutline=String(project.summary.boundsSource||'').startsWith('outline')&&project.summary.boardBounds,b=project.summary.bounds||project.summary.dataBounds,w=Number(project.summary.widthMm)||Math.max(0,(b?.maxX||0)-(b?.minX||0)),h=Number(project.summary.heightMm)||Math.max(0,(b?.maxY||0)-(b?.minY||0));if(size)size.textContent=hasOutline?`${formatUnit(w)} × ${formatUnit(h)}`:`Veri sınırı ${formatUnit(w)} × ${formatUnit(h)}`}
function toggleUnits(){unitMode=unitMode==='mm'?'inch':'mm';updateUnitUi(true);msg(`Display units: ${unitName()}. Internal CAM geometry remains mm.`)}
function compareCurrentSoloRole(){if(!compareOverlaySession?.active)return '';const roles=compareVisibleRoles(),shown=roles.filter(r=>compareOverlaySession.roleVisibility[r]!==false);return shown.length===1?shown[0]:''}
function syncLayerAliasOptions(){const sel=qs('#layerSelect');if(!sel||!project||compareOverlaySession?.active)return;const options=[['','All Visible Layers'],...project.layers.map(l=>[String(l.id),layerDisplayName(l)])];if(sel.options.length===options.length&&options.every(([id,name],i)=>sel.options[i].value===id&&sel.options[i].textContent===(id?name:uiText526(name))))return;const frag=document.createDocumentFragment();for(const [id,name] of options){const opt=document.createElement('option');opt.value=id;if(id)opt.setAttribute('data-i18n-raw','');opt.textContent=id?name:uiText526(name);frag.appendChild(opt)}sel.replaceChildren(frag)}
function syncToolbarControls(){syncLayerAliasOptions();const only=qs('#onlyActive'),sel=qs('#layerSelect');if(only)only.checked=!!onlyActive;if(sel)sel.value=compareOverlaySession?.active?compareCurrentSoloRole():(toolbarLayerFocus||'');updateToolbarObjectFields(hoverHit,layer(active))}
function hasNetData(){return !!project?.netlist||project?.layers?.some(l=>l.objects?.some(o=>o.net))}
function netDataStatusLabel(){return hasNetData()?'Available':'Not loaded (Gerber)'}
function layerToolSummary(l){return l?.meta?.tools?`Tools: ${l.meta.tools}`:l?.meta?.apertures?`Apertures: ${l.meta.apertures}`:'-'}
function mapText(map,limit=6){const entries=Object.entries(map||{}).filter(([k,v])=>k&&v!=null);if(!entries.length)return '-';return entries.slice(0,limit).map(([k,v])=>`${k}:${v}`).join(', ')}
function layerBasicHtml(l){const d=l?.meta?.layerDetection;const mapping=d?`<div class="kv"><span>Katman tanıma</span><span title="${esc(d.reason||'')}">${esc(d.needsReview?'Kontrol gerekli':d.auxiliary?'Yardımcı çizim':d.semanticRole==='inner_copper'?'İç bakır (2D)':'Tanındı')}</span></div><div class="kv"><span>Tanıma kaynağı</span><span title="${esc(d.reason||'')}">${esc(({x2:'X2 FileFunction',excellon_x2:'Excellon FileFunction',comment:'CAM yorum',ln:'Gerber LN',filename:'Dosya adı / uzantı',excellon:'Excellon formatı',generic:'Belirsiz'})[d.basis]||d.fileFunction||'Eski kayıt')}</span></div>`:'';return `${mapping}<div class="kv"><span>Source</span><span>${esc(l.meta?.source||'Gerber/Drill')}</span></div><div class="kv"><span>Apertures/Tools</span><span>${layerToolSummary(l)}</span></div><div class="kv"><span>Net Data</span><span>${netDataStatusLabel()}</span></div>${dcodeFilter?.layerId===l.id?`<div class="kv"><span>D-Code Filter</span><span>${esc(dcodeFilter.dcode)} <button class="auditChip" onclick="clearDCodeFilter()">Clear</button></span></div>`:''}`}
function layerInspectorHtml(l){return layerBasicHtml(l)+(auditVisible?layerAuditHtml(l,true):'')}
function escJs(s){return String(s??'').replace(/\\/g,'\\\\').replace(/'/g,"\\'").replace(/"/g,'\\u0022').replace(/</g,'\\u003c').replace(/>/g,'\\u003e').replace(/\r/g,' ').replace(/\n/g,' ')}
function dcodeExplorerHtml(l){const entries=Object.entries(l?.meta?.audit?.dcodes||{});if(!entries.length)return '<div class="kv"><span>D-Code Explorer</span><span>-</span></div>';const chips=entries.map(([k,v])=>`<button class="auditChip ${dcodeFilter?.layerId===l.id&&dcodeFilter?.dcode===k?'on':''}" onclick="setDCodeFilter('${escJs(l.id)}','${escJs(k)}')">${esc(k)} · ${v}</button>`).join('');return `<div class="auditHead">D-Code Explorer</div><div class="dcodeChips">${chips}<button class="auditChip" onclick="clearDCodeFilter()">Clear</button></div>`}
function layerAuditHtml(l,compact=false){const a=l?.meta?.audit||{},cmd=a.commands||{},modal=a.modalCommands||{};return `${compact?'<div class="auditHead">Render Audit</div>':''}<div class="kv"><span>Object Types</span><span>${esc(mapText(a.objectTypes))}</span></div><div class="kv"><span>D01/D02/D03</span><span>${Number(cmd.draw||0).toLocaleString('tr-TR')}/${Number(cmd.move||0).toLocaleString('tr-TR')}/${Number(cmd.flash||0).toLocaleString('tr-TR')}</span></div><div class="kv"><span>Modal D01/D02/D03</span><span>${Number(modal.draw||0).toLocaleString('tr-TR')}/${Number(modal.move||0).toLocaleString('tr-TR')}/${Number(modal.flash||0).toLocaleString('tr-TR')}</span></div><div class="kv"><span>Aperture Shapes</span><span>${esc(mapText(a.apertureShapes))}</span></div><div class="kv"><span>Converted Strokes</span><span>${esc(mapText(a.convertedStrokes))}</span></div><div class="kv"><span>Line Caps</span><span>${esc(mapText(a.lineCaps))}</span></div><div class="kv"><span>Polarity</span><span>${esc(mapText(a.polarity))}</span></div><div class="kv"><span>Fill Diagnostics</span><span>S:${a.scanlineFillLines||0} F:${a.fillLineObjects||0} Solid:${a.solidifiedFills||0}</span></div><div class="kv"><span>Top Apertures</span><span>${esc(mapText(a.apertures,4))}</span></div>${dcodeExplorerHtml(l)}`}
function updateAuditButton(){const b=qs('#auditToggleBtn'),pkg=qs('#projectPackagePanel'),tool=qs('#toolInspectorPanel');if(b){b.classList.toggle('on',auditVisible);b.textContent='A';b.title=auditVisible?'Audit ON / D-Code Explorer':'Audit / D-Code Explorer'}if(pkg)pkg.style.display=auditVisible?'none':'';if(tool)tool.style.display=''}
function toggleAuditPanel(){auditVisible=!auditVisible;if(!auditVisible)dcodeFilter=null;updateAuditButton();if(project)updateInspector();draw()}
function setDCodeFilter(layerId,dcode){if(!project)return;const l=layer(layerId);if(!l)return;active=layerId;toolbarLayerFocus=layerId;l.visible=true;dcodeFilter={layerId,dcode};auditVisible=true;refreshVisibilityInteractionIndexes([l]);renderLayers();updateInspector();draw();msg(`D-Code highlight: ${l.name} ${dcode}`)}
function clearDCodeFilter(){dcodeFilter=null;if(project)updateInspector();draw();msg('D-Code highlight cleared.')}
function objectDCodeLabel(o,l){if(!o)return layerToolSummary(l)==='-'?'D ?':layerToolSummary(l);const mapped=o?.dcode?l?.meta?.dcodeApertures?.[o.dcode]:null;if(o.dcode&&(o.aperture||mapped))return `${o.dcode} ${o.aperture||mapped}`;if(o.dcode)return String(o.dcode);if(o.tool)return String(o.tool);if(o.aperture)return String(o.aperture);if(Number.isFinite(Number(o.diameter)))return `Drill ${formatUnit(o.diameter)}`;return objectTypeLabel(o)}
function objectNetLabel(o){return o?.net?String(o.net):(hasNetData()?'Net ?':'No net data')}
function updateToolbarObjectFields(hit=null,l=null){const d=qs('#dcode'),n=qs('#net');if(!d||!n)return;const o=hit?.o||null,ly=hit?.l||l||layer(active);d.value=objectDCodeLabel(o,ly);n.value=objectNetLabel(o)}
function setOnlyActive(on,targetId=active){if(!project)return;const snap=beginResponsiveBoardTransition(),target=layer(targetId)||project.layers[0];if(on){if(!onlyActive)savedLayerVisibility=project.layers.map(l=>({id:l.id,visible:l.visible}));onlyActive=true;active=target.id;toolbarLayerFocus=target.id;layerStepIndex=project.layers.findIndex(l=>l.id===target.id);project.layers.forEach(l=>l.visible=l.id===target.id);msg(`Only active layer: ${target.name}`)}else{onlyActive=false;layerStepIndex=-1;if(savedLayerVisibility){const byId=new Map(savedLayerVisibility.map(x=>[x.id,x.visible]));project.layers.forEach(l=>{if(byId.has(l.id))l.visible=byId.get(l.id)})}else{project.layers.forEach(l=>l.visible=true)}savedLayerVisibility=null;msg('Only mode kapalı. Önceki layer görünürlüğü geri yüklendi.')}refreshVisibilityInteractionIndexes(project.layers);renderLayers();updateInspector();finishResponsiveBoardTransition(snap)}
function resize(){const w=Math.max(1,Math.floor(canvas.clientWidth*devicePixelRatio)),h=Math.max(1,Math.floor(canvas.clientHeight*devicePixelRatio));if(canvas.width===w&&canvas.height===h){window.ArdenixRendererV2?.resize?.();stallMark('main-canvas-resize-skip',{w,h});return}const ow=canvas.width,oh=canvas.height;canvas.width=w;canvas.height=h;window.ArdenixRendererV2?.resize?.();stallMark('main-canvas-resize',{from:`${ow}x${oh}`,to:`${w}x${h}`,css:`${canvas.clientWidth}x${canvas.clientHeight}`,dpr:devicePixelRatio});if(residentPresentation.canvas)ensureResidentPresentationBackingStore('main-resize');invalidateRenderCache();draw()}addEventListener('resize',resize);setTimeout(resize,50);
function normalizeViewOrientation(v=viewOrientation){const r=((Math.round((Number(v?.rotation)||0)/90)*90)%360+360)%360;return {rotation:r,mirrorX:!!v?.mirrorX,mirrorY:!!v?.mirrorY}}
function viewOrientationMatrix(v=viewOrientation){const o=normalizeViewOrientation(v),rad=o.rotation*Math.PI/180,c=Math.round(Math.cos(rad)*1e9)/1e9,s=Math.round(Math.sin(rad)*1e9)/1e9,sx=o.mirrorX?-1:1,sy=o.mirrorY?-1:1;return {a:sx*c,b:sx*s,c:-sy*s,d:sy*c}}
function viewOrientationActive(){const o=normalizeViewOrientation();return !!(o.rotation||o.mirrorX||o.mirrorY)}
function forceResetViewOrientation(){viewOrientation={rotation:0,mirrorX:false,mirrorY:false};zoomWindowActive=false;zoomWindowBox=null;canvas?.classList?.remove('zoomWindowCursor');if(canvas?.style)canvas.style.cursor=mode==='measure'?'crosshair':panToolActive?'grab':'default';syncViewOrientationUi?.();return viewOrientation}
function viewCenterWorld(){const w=canvas.clientWidth,h=canvas.clientHeight;return {x:(w*.5-offX)/Math.max(scale,1e-9),y:(offY-h*.5)/Math.max(scale,1e-9)}}
function worldToCssPoint(p){const m=viewOrientationMatrix(),c=viewCenterWorld(),dx=(Number(p?.x)||0)-c.x,dy=(Number(p?.y)||0)-c.y,qx=m.a*dx+m.b*dy,qy=m.c*dx+m.d*dy;return {x:canvas.clientWidth*.5+qx*scale,y:canvas.clientHeight*.5-qy*scale}}
function worldToDevicePoint(p){const q=worldToCssPoint(p);return {x:q.x*devicePixelRatio,y:q.y*devicePixelRatio}}
function worldBoundsToCssRect(b){if(!b)return null;const pts=[worldToCssPoint({x:b.minX,y:b.minY}),worldToCssPoint({x:b.maxX,y:b.minY}),worldToCssPoint({x:b.maxX,y:b.maxY}),worldToCssPoint({x:b.minX,y:b.maxY})],xs=pts.map(p=>p.x),ys=pts.map(p=>p.y);return {x:Math.min(...xs),y:Math.min(...ys),x2:Math.max(...xs),y2:Math.max(...ys),w:Math.max(...xs)-Math.min(...xs),h:Math.max(...ys)-Math.min(...ys)}}
function worldBoundsToDeviceRect(b){const r=worldBoundsToCssRect(b);return r?{x:r.x*devicePixelRatio,y:r.y*devicePixelRatio,x2:r.x2*devicePixelRatio,y2:r.y2*devicePixelRatio,w:r.w*devicePixelRatio,h:r.h*devicePixelRatio}:null}
function cssToWorldPoint(px,py){const m=viewOrientationMatrix(),c=viewCenterWorld(),qx=(px-canvas.clientWidth*.5)/Math.max(scale,1e-9),qy=-(py-canvas.clientHeight*.5)/Math.max(scale,1e-9);return {x:c.x+m.a*qx+m.c*qy,y:c.y+m.b*qx+m.d*qy}}
function setScaleAnchored(nextScale,px,py,world){const ns=Math.max(1e-7,Number(nextScale)||scale),m=viewOrientationMatrix(),qx=(px-canvas.clientWidth*.5)/ns,qy=-(py-canvas.clientHeight*.5)/ns,cx=world.x-(m.a*qx+m.c*qy),cy=world.y-(m.b*qx+m.d*qy);scale=ns;offX=canvas.clientWidth*.5-cx*scale;offY=canvas.clientHeight*.5+cy*scale}
function panViewByScreen(dx,dy){const m=viewOrientationMatrix();offX+=m.a*dx-m.c*dy;offY+=-m.b*dx+m.d*dy}
function cameraSnapshot(){return {scale,offX,offY,orientation:normalizeViewOrientation()}}
function cameraStateEqual(a,b){if(!a||!b)return false;const ao=normalizeViewOrientation(a.orientation||{}),bo=normalizeViewOrientation(b.orientation||{});return Math.abs((a.scale||0)-(b.scale||0))<1e-9&&Math.abs((a.offX||0)-(b.offX||0))<.01&&Math.abs((a.offY||0)-(b.offY||0))<.01&&ao.rotation===bo.rotation&&ao.mirrorX===bo.mirrorX&&ao.mirrorY===bo.mirrorY}
function updateViewHistoryButtons(){const back=qs('#viewBackBtn'),forward=qs('#viewForwardBtn');if(back)back.disabled=!viewHistoryBack.length;if(forward)forward.disabled=!viewHistoryForward.length}
function resetViewHistory(){viewHistoryBack=[];viewHistoryForward=[];viewGestureStart=null;updateViewHistoryButtons()}
function rememberViewBeforeAction(){if(!project)return;const cur=cameraSnapshot(),last=viewHistoryBack[viewHistoryBack.length-1];if(!last||!cameraStateEqual(last,cur))viewHistoryBack.push(cur);if(viewHistoryBack.length>80)viewHistoryBack.shift();viewHistoryForward=[];updateViewHistoryButtons()}
function beginViewGesture(){if(!viewGestureStart&&project)viewGestureStart=cameraSnapshot()}
function commitViewGesture(){if(!viewGestureStart)return;const start=viewGestureStart;viewGestureStart=null;if(cameraStateEqual(start,cameraSnapshot()))return;const last=viewHistoryBack[viewHistoryBack.length-1];if(!last||!cameraStateEqual(last,start))viewHistoryBack.push(start);if(viewHistoryBack.length>80)viewHistoryBack.shift();viewHistoryForward=[];updateViewHistoryButtons()}
function applyCameraSnapshot(s){if(!s)return;scale=Math.max(1e-7,Number(s.scale)||1);offX=Number(s.offX)||0;offY=Number(s.offY)||0;viewOrientation=normalizeViewOrientation(s.orientation||{});syncViewOrientationUi();invalidateRenderCache();draw();updateInspector()}
function viewerViewBack(){if(!viewHistoryBack.length)return;viewHistoryForward.push(cameraSnapshot());applyCameraSnapshot(viewHistoryBack.pop());updateViewHistoryButtons();msg('Önceki görünüm.')}
function viewerViewForward(){if(!viewHistoryForward.length)return;viewHistoryBack.push(cameraSnapshot());applyCameraSnapshot(viewHistoryForward.pop());updateViewHistoryButtons();msg('Sonraki görünüm.')}
function boundsScreenSize(b){if(!b)return null;const m=viewOrientationMatrix(),pts=[[b.minX,b.minY],[b.maxX,b.minY],[b.maxX,b.maxY],[b.minX,b.maxY]].map(([x,y])=>({x:m.a*x+m.b*y,y:m.c*x+m.d*y})),xs=pts.map(p=>p.x),ys=pts.map(p=>p.y);return {w:Math.max(1e-9,Math.max(...xs)-Math.min(...xs)),h:Math.max(1e-9,Math.max(...ys)-Math.min(...ys))}}
function fitToBounds(b,pad=.82){
  if(!project||!b||![b.minX,b.minY,b.maxX,b.maxY].every(Number.isFinite))return false;
  const w=canvas.clientWidth,h=canvas.clientHeight,sz=boundsScreenSize(b);
  if(!sz||!(w>0&&h>0))return false;
  // Guard microscopic/degenerate layer bounds from yielding near-infinite zoom
  // and an unbounded tile range. Same 4500 px/mm maximum as zoom controls.
  const next=Math.max(.01,Math.min(4500,Math.min(w/sz.w,h/sz.h)*pad));
  if(!Number.isFinite(next))return false;
  scale=next;const cx=(b.minX+b.maxX)/2,cy=(b.minY+b.maxY)/2;
  offX=w/2-cx*scale;offY=h/2+cy*scale;return true;
}
function fit(){if(!project)return;const b=project.summary.fitBounds||project.summary.boardBounds||project.summary.bounds||project.summary.dataBounds;if(b)fitToBounds(b)}
function fitBoard(){if(!project)return;const b=project.summary.boardBounds||project.summary.fitBounds||project.summary.bounds||project.summary.dataBounds;if(b)fitToBounds(b)}
function fitData(){if(!project)return;const b=project.summary.dataBounds||project.summary.bounds||project.summary.fitBounds||project.summary.boardBounds;if(b)fitToBounds(b)}
function fitActiveLayer(){if(active)zoomToLayer(active)}
function tx(x){return (x*scale+offX)*devicePixelRatio}function ty(y){return (-y*scale+offY)*devicePixelRatio}function mmx(px){return cssToWorldPoint(px,canvas.clientHeight*.5).x}function mmy(py){return cssToWorldPoint(canvas.clientWidth*.5,py).y}
function setViewOrientation(next,{remember=true,fitAfter=false,notify=true}={}){if(!project)return false;if(activeWorkspace!=='gerber-viewer'||manualOverlayState||compareOverlaySession?.active||sourceGroupMoveState){if(notify)msg('Yön görünümü normal Gerber Viewer çalışma alanında kullanılabilir.');return false}if(!window.ArdenixRendererV2?.canPresent?.(project)){if(notify)msg('Yön görünümü Renderer V2 hazır olduğunda kullanılabilir; veri/geometri değiştirilmedi.');return false}if(remember)rememberViewBeforeAction();viewOrientation=normalizeViewOrientation(next);if(fitAfter)fit();syncViewOrientationUi();draw();updateInspector();if(notify)msg(`Görünüm yönü: ${viewOrientationLabel()}. Gerber koordinatları değişmedi.`);return true}
function rotateView(delta){const o=normalizeViewOrientation();return setViewOrientation({...o,rotation:o.rotation+delta})}
function mirrorView(axis){const o=normalizeViewOrientation();return setViewOrientation({...o,[axis]:!o[axis]})}
function resetViewOrientation(remember=true){return setViewOrientation({rotation:0,mirrorX:false,mirrorY:false},{remember,notify:true})}
function viewOrientationLabel(){const o=normalizeViewOrientation(),bits=[];if(o.rotation)bits.push(`${o.rotation}° sağa`);if(o.mirrorX)bits.push('Yatay ayna');if(o.mirrorY)bits.push('Dikey ayna');return bits.join(' · ')||'Normal'}
function syncViewOrientationUi(){const o=normalizeViewOrientation();qsa('[data-view-orientation]').forEach(b=>{const k=b.dataset.viewOrientation,on=k==='mirrorX'?o.mirrorX:k==='mirrorY'?o.mirrorY:k==='reset'?!viewOrientationActive():k===`rotate-${o.rotation}`;b.classList.toggle('active',!!on);b.setAttribute('aria-pressed',String(!!on))});const btn=qs('#orientationBtn');if(btn){btn.classList.toggle('on',viewOrientationActive());btn.setAttribute('aria-pressed',String(viewOrientationActive()));btn.title=`Yön · ${viewOrientationLabel()}`;}const badge=qs('#viewOrientationStatus');if(badge)badge.textContent=viewOrientationLabel()}
function toggleZoomWindow(){zoomWindowActive=!zoomWindowActive;zoomWindowBox=null;canvas.classList.toggle('zoomWindowCursor',zoomWindowActive);canvas.style.cursor=zoomWindowActive?'crosshair':mode==='measure'?'crosshair':panToolActive?'grab':'default';msg(zoomWindowActive?'Pencereyle zoom: alanı sürükleyerek seç. Esc iptal.':'Pencereyle zoom kapalı.');draw()}
function applyZoomWindow(box){const r=normalRect(box.start,box.end);if(r.w<6||r.h<6)return false;const pts=[cssToWorldPoint(r.x,r.y),cssToWorldPoint(r.x2,r.y),cssToWorldPoint(r.x2,r.y2),cssToWorldPoint(r.x,r.y2)],xs=pts.map(p=>p.x),ys=pts.map(p=>p.y),b={minX:Math.min(...xs),minY:Math.min(...ys),maxX:Math.max(...xs),maxY:Math.max(...ys)};rememberViewBeforeAction();fitToBounds(b,.96);zoomWindowActive=false;zoomWindowBox=null;canvas.classList.remove('zoomWindowCursor');canvas.style.cursor=mode==='measure'?'crosshair':panToolActive?'grab':'default';draw();msg('Seçilen pencereye sığdırıldı.');return true}
window.ArdenixCamHost={
  version:()=>APP_VERSION,canvas,ctx,project:()=>project,activeLayer:()=>layer(active),workspace:()=>activeWorkspace,documentKind:()=>viewerDocumentKind(),
  setWorkspace:(name,reason='external module')=>setWorkspaceContext(name,{reason}),syncRightPanel:()=>syncRightPanelMode(),
  state:()=>({scale,offX,offY,active,unitMode,workspace:activeWorkspace,documentKind:viewerDocumentKind()}),
  canvasPointFromEvent:e=>canvasPoint(e),worldToDevice:p=>worldToDevicePoint(p),worldToCss:p=>worldToCssPoint(p),
  objectBounds:o=>objectBoundsMm(o),layerById:id=>layer(id),requestDraw,draw,resize,fit,msg,
  markDirty:reason=>markViewerDocumentDirty(reason||'Assembly / Placement değişikliği'),
  setToolLabel:text=>{const el=qs('#stool');if(el)el.textContent=text||'Seçim'},
  allLayers:()=>project?.layers||[],boardBounds:()=>project?.summary?.boardBounds||project?.summary?.bounds||null,loadProjectData:data=>loadProject(data),
  refreshLayers:()=>{if(!project)return;refreshInteractionIndexes();invalidateAllRenderCaches();renderLayers();updateInspector();draw()},
  devicePixelRatio:()=>devicePixelRatio
};
window.ArdenixCanvasOverlay=window.ArdenixCanvasOverlay||(()=>{const items=new Map();return{register(id,fn,priority=0){if(!id||typeof fn!=='function')return;items.set(id,{fn,priority:Number(priority)||0})},remove(id){items.delete(id)},drawAll(){for(const item of [...items.values()].sort((a,b)=>a.priority-b.priority)){try{item.fn()}catch(error){console.error('[Canvas Overlay]',error)}}},ids(){return [...items.keys()]}}})();
function drawArdenixCanvasOverlays(){window.ArdenixCanvasOverlay?.drawAll?.()}
function requestDraw(){if(drawQueued)return;drawQueued=true;drawRafId=requestTrackedPresentationRaf('canvas-draw',()=>{drawRafId=0;drawQueued=false;draw()})}
function suppressPendingFinalDrawForGesture(reason){
  if(!drawQueued||!drawRafId)return false;
  cancelTrackedPresentationRaf(drawRafId,'canvas-draw',reason);drawRafId=0;drawQueued=false;residentPresentation.staleFinalDrawSuppressions++;
  stallMark('stale-final-draw-suppressed',{reason,count:residentPresentation.staleFinalDrawSuppressions,scale:stallRound(scale,5)});return true;
}
function drawInteractionFrame(){if(drawQueued&&drawRafId){cancelTrackedPresentationRaf(drawRafId,'canvas-draw','interaction-frame-takes-ownership');drawRafId=0;drawQueued=false}const t0=performance.now();draw();const dt=performance.now()-t0;interactionOverlayStats.canvasFrames++;interactionOverlayStats.canvasTotalMs+=dt;interactionOverlayStats.canvasWorstMs=Math.max(interactionOverlayStats.canvasWorstMs,dt)}
function scheduleCanvasInteractionFrame(){if(interactionCanvasRaf)return true;interactionCanvasRaf=requestTrackedPresentationRaf('interaction-canvas',()=>{interactionCanvasRaf=0;drawInteractionFrame()});return true}

function residentPresentationBackingTarget(){return {w:Math.max(1,canvas.width),h:Math.max(1,canvas.height)}}
function ensureResidentPresentationBackingStore(reason='ensure'){
  const c=residentPresentation.canvas;if(!c)return false;const {w,h}=residentPresentationBackingTarget();
  if(c.width===w&&c.height===h){residentPresentation.backingResizeSkips++;residentPresentation.backingWidth=w;residentPresentation.backingHeight=h;return true}
  const ow=c.width,oh=c.height;c.width=w;c.height=h;residentPresentation.backingResizes++;residentPresentation.backingWidth=w;residentPresentation.backingHeight=h;stallMark('presentation-backing-resize',{reason,from:`${ow}x${oh}`,to:`${w}x${h}`});return true;
}
function initResidentPresentationWebGL(c){
  if(!RESIDENT_PRESENTATION_WEBGL||!c)return false;
  // V10.4.38 keeps non-preserved buffers but submits through the normal
  // compositor-aligned path by default.
  // A complete frame is composed offscreen, then copied to the visible buffer in
  // one draw so DirectComposition never observes our intermediate layer assembly.
  let gl=null,contextType='';const opt={alpha:false,antialias:false,depth:false,stencil:false,preserveDrawingBuffer:false,premultipliedAlpha:false,powerPreference:'high-performance',desynchronized:PRESENTATION_DESYNCHRONIZED};
  try{gl=c.getContext('webgl2',opt);if(gl)contextType='webgl2';else{gl=c.getContext('webgl',opt);if(gl)contextType='webgl'}}catch(_){}
  if(!gl)return false;
  // V10.4.26 — the quad geometry is immutable. Camera motion is now supplied via
  // one u_rect uniform instead of re-specifying/orphaning an ARRAY_BUFFER every RAF.
  // This removes per-frame bufferData() from the active gesture presentation path.
  const vs=compileShader(gl,gl.VERTEX_SHADER,'attribute vec2 a_unit;attribute vec2 a_texcoord;uniform vec2 u_resolution;uniform vec4 u_rect;uniform float u_flip_y;varying vec2 v_texcoord;void main(){vec2 p=mix(u_rect.xy,u_rect.zw,a_unit);vec2 z=p/u_resolution;gl_Position=vec4(z.x*2.0-1.0,1.0-z.y*2.0,0.0,1.0);v_texcoord=vec2(a_texcoord.x,mix(a_texcoord.y,1.0-a_texcoord.y,u_flip_y));}'),fs=compileShader(gl,gl.FRAGMENT_SHADER,'precision mediump float;uniform sampler2D u_image;varying vec2 v_texcoord;void main(){gl_FragColor=texture2D(u_image,v_texcoord);}');
  if(!vs||!fs)return false;
  const program=gl.createProgram();gl.attachShader(program,vs);gl.attachShader(program,fs);gl.linkProgram(program);if(!gl.getProgramParameter(program,gl.LINK_STATUS)){console.warn('[Ardenix V10.4.38] resident WebGL link failed',gl.getProgramInfoLog(program));return false}
  const texture=gl.createTexture(),stagingTexture=gl.createTexture(),coverageTexture=gl.createTexture(),backgroundTexture=gl.createTexture(),frameTexture=gl.createTexture(),framebuffer=gl.createFramebuffer(),buffer=gl.createBuffer();if(!texture||!stagingTexture||!coverageTexture||!backgroundTexture||!frameTexture||!framebuffer||!buffer)return false;
  const configureTexture=t=>{gl.bindTexture(gl.TEXTURE_2D,t);gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL,false);gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL,false);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.LINEAR)};configureTexture(texture);configureTexture(stagingTexture);configureTexture(coverageTexture);configureTexture(backgroundTexture);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,1,1,0,gl.RGBA,gl.UNSIGNED_BYTE,new Uint8Array([11,15,20,255]));configureTexture(frameTexture);
  // x/y unit coordinates + texture coordinates for two triangles. Uploaded once.
  const quad=new Float32Array([0,0,0,0, 1,0,1,0, 0,1,0,1, 0,1,0,1, 1,0,1,0, 1,1,1,1]);
  gl.bindBuffer(gl.ARRAY_BUFFER,buffer);gl.bufferData(gl.ARRAY_BUFFER,quad,gl.STATIC_DRAW);
  const pos=gl.getAttribLocation(program,'a_unit'),uv=gl.getAttribLocation(program,'a_texcoord');
  gl.enableVertexAttribArray(pos);gl.vertexAttribPointer(pos,2,gl.FLOAT,false,16,0);gl.enableVertexAttribArray(uv);gl.vertexAttribPointer(uv,2,gl.FLOAT,false,16,8);
  let renderer='',vendor='';try{const dbg=gl.getExtension('WEBGL_debug_renderer_info');if(dbg){renderer=String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL)||'');vendor=String(gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL)||'')}}catch(_){}
  let timerExt=null,timerWebGL2=false;try{if(contextType==='webgl2'){timerExt=gl.getExtension('EXT_disjoint_timer_query_webgl2');timerWebGL2=!!timerExt}else timerExt=gl.getExtension('EXT_disjoint_timer_query')}catch(_){}
  const attrs=gl.getContextAttributes?.()||{};
  residentPresentation.mode='webgl';residentPresentation.gl=gl;residentPresentation.program=program;residentPresentation.buffer=buffer;residentPresentation.texture=texture;residentPresentation.stagingTexture=stagingTexture;residentPresentation.coverageTexture=coverageTexture;residentPresentation.backgroundTexture=backgroundTexture;residentPresentation.frameTexture=frameTexture;residentPresentation.framebuffer=framebuffer;residentPresentation.pos=pos;residentPresentation.uv=uv;residentPresentation.res=gl.getUniformLocation(program,'u_resolution');residentPresentation.rect=gl.getUniformLocation(program,'u_rect');residentPresentation.sampler=gl.getUniformLocation(program,'u_image');residentPresentation.flipY=gl.getUniformLocation(program,'u_flip_y');residentPresentation.vertexData=null;residentPresentation.contextType=contextType;residentPresentation.contextDesynchronized=!!attrs.desynchronized;residentPresentation.contextPowerPreference=String(attrs.powerPreference||opt.powerPreference||'');residentPresentation.gpuRenderer=renderer;residentPresentation.gpuVendor=vendor;residentPresentation.gpuTimerExt=timerExt;residentPresentation.gpuTimerWebGL2=timerWebGL2;
  residentPresentation.frameTextureWidth=0;residentPresentation.frameTextureHeight=0;residentPresentation.frameTargetReady=false;
  c.addEventListener('webglcontextlost',e=>{e.preventDefault();residentPresentation.contextLosses++;residentPresentation.ready=false;residentPresentation.coverageReady=false;residentPresentation.frameTargetReady=false;residentPresentation.active=false;residentPresentation.persistentFinal=false;setMainCanvasPresentationHidden(false);if(residentPresentation.guard)residentPresentation.guard.style.visibility='hidden';c.style.opacity='0.001'},false);
  return true;
}
function pollResidentGpuTimers(){
  const gl=residentPresentation.gl,ext=residentPresentation.gpuTimerExt,q=residentPresentation.gpuTimerPending;if(!gl||!ext||!q.length)return;
  let disjoint=false;try{disjoint=!!gl.getParameter(ext.GPU_DISJOINT_EXT)}catch(_){}
  for(let i=0;i<q.length;){const e=q[i];let available=false,ns=0;try{if(residentPresentation.gpuTimerWebGL2){available=!!gl.getQueryParameter(e.query,gl.QUERY_RESULT_AVAILABLE);if(available)ns=Number(gl.getQueryParameter(e.query,gl.QUERY_RESULT))||0}else{available=!!ext.getQueryObjectEXT(e.query,ext.QUERY_RESULT_AVAILABLE_EXT);if(available)ns=Number(ext.getQueryObjectEXT(e.query,ext.QUERY_RESULT_EXT))||0}}catch(_){available=true}
    if(!available){i++;continue}q.splice(i,1);try{if(residentPresentation.gpuTimerWebGL2)gl.deleteQuery(e.query);else ext.deleteQueryEXT(e.query)}catch(_){}if(disjoint||!ns)continue;const ms=ns/1e6;residentPresentation.gpuTimerSamples++;residentPresentation.gpuTimerWorstMs=Math.max(residentPresentation.gpuTimerWorstMs,ms);stallMark('gpu-frame-time',{seq:e.seq,gpuMs:stallRound(ms,3),scale:e.scale});
  }
}
function beginResidentGpuTimer(frameSeq,scaleValue){
  if(!stallProfiler.active)return null;const gl=residentPresentation.gl,ext=residentPresentation.gpuTimerExt;if(!gl||!ext)return null;pollResidentGpuTimers();try{const query=residentPresentation.gpuTimerWebGL2?gl.createQuery():ext.createQueryEXT();if(!query)return null;if(residentPresentation.gpuTimerWebGL2)gl.beginQuery(ext.TIME_ELAPSED_EXT,query);else ext.beginQueryEXT(ext.TIME_ELAPSED_EXT,query);residentPresentation.gpuTimerSeq=Math.max(residentPresentation.gpuTimerSeq,frameSeq);return {query,seq:frameSeq,scale:stallRound(scaleValue,5)}}catch(_){return null}
}
function endResidentGpuTimer(entry){if(!entry)return;const gl=residentPresentation.gl,ext=residentPresentation.gpuTimerExt;try{if(residentPresentation.gpuTimerWebGL2)gl.endQuery(ext.TIME_ELAPSED_EXT);else ext.endQueryEXT(ext.TIME_ELAPSED_EXT);residentPresentation.gpuTimerPending.push(entry);if(residentPresentation.gpuTimerPending.length>64){const old=residentPresentation.gpuTimerPending.shift();try{if(residentPresentation.gpuTimerWebGL2)gl.deleteQuery(old.query);else ext.deleteQueryEXT(old.query)}catch(_){} }}catch(_){} }

function ensureResidentPresentationSurface(){
  if(!RESIDENT_PRESENTATION_ENABLED)return null;
  if(residentPresentation.canvas?.isConnected&&residentPresentation.guard?.isConnected)return residentPresentation.canvas;
  const wrap=canvas.parentElement;if(!wrap)return null;wrap.style.overflow='hidden';
  // V10.4.18 keeps the proven V10.4.17 sibling guard, but the moving snapshot is
  // now a fixed viewport WebGL canvas. No parent host and no per-frame CSS scale.
  const guard=document.createElement('div');guard.className='ardenixResidentPresentationGuard';guard.setAttribute('aria-hidden','true');
  guard.style.position='absolute';guard.style.inset='0';guard.style.pointerEvents='none';guard.style.zIndex='2';guard.style.background='#0b0f14';guard.style.visibility='hidden';
  const c=document.createElement('canvas');c.className='ardenixResidentPresentation';c.setAttribute('aria-hidden','true');
  c.style.position='absolute';c.style.left='0';c.style.top='0';c.style.width='100%';c.style.height='100%';c.style.margin='0';c.style.pointerEvents='none';c.style.zIndex='3';c.style.opacity='0.001';c.style.transform='none';c.style.transformOrigin='0 0';c.style.willChange='opacity';c.style.backfaceVisibility='hidden';c.style.background='#0b0f14';
  const loading=qs('#overlay');
  if(loading&&loading.parentElement===wrap){wrap.insertBefore(guard,loading);wrap.insertBefore(c,loading)}else{wrap.appendChild(guard);wrap.appendChild(c)}
  residentPresentation.guard=guard;residentPresentation.canvas=c;
  if(!initResidentPresentationWebGL(c)){residentPresentation.mode='css2d';residentPresentation.ctx=c.getContext('2d',{alpha:false,desynchronized:true})||c.getContext('2d');c.style.transform='translate3d(0,0,0) scale(1)';c.style.willChange='transform, opacity'}
  ensureResidentPresentationBackingStore('surface-create');return c;
}
function residentPresentationSourceKey(src=boardCache){
  if(!src?.canvas||src.deferredWorkerPreview)return '';
  const v=src.view||{scale,offX,offY},vs=src.visualSig||zoomVisualSignature();
  return `${src.signature||''}|${vs}|${Number(v.scale).toFixed(7)}|${Number(v.offX).toFixed(3)}|${Number(v.offY).toFixed(3)}|${Math.round(canvas.clientWidth)}x${Math.round(canvas.clientHeight)}`;
}
function stageResidentPresentationSource(src,w,h,quality='high'){
  if(!src)return null;let c=residentPresentation.staging;if(!c)c=residentPresentation.staging=document.createElement('canvas');if(c.width!==w)c.width=w;if(c.height!==h)c.height=h;
  let pc=residentPresentation.stagingCtx;if(!pc)pc=residentPresentation.stagingCtx=c.getContext('2d',{alpha:false,desynchronized:true})||c.getContext('2d');if(!pc)return null;
  pc.setTransform(1,0,0,1,0,0);pc.globalCompositeOperation='source-over';pc.globalAlpha=1;pc.fillStyle='#0b0f14';pc.fillRect(0,0,w,h);pc.imageSmoothingEnabled=true;pc.imageSmoothingQuality=quality;pc.drawImage(src,0,0,src.width,src.height,0,0,w,h);return c;
}
function uploadResidentPresentationSource(src,w,h,quality='high'){
  const c=residentPresentation.canvas;if(!c||!src)return false;ensureResidentPresentationBackingStore('preview-upload');
  if(residentPresentation.mode==='webgl'){
    const staged=stageResidentPresentationSource(src,w,h,quality),gl=residentPresentation.gl;if(!staged||!gl||gl.isContextLost?.())return false;const t0=performance.now();
    try{
      gl.bindTexture(gl.TEXTURE_2D,residentPresentation.texture);gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL,false);gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL,false);
      // V10.4.20: allocate storage only when the viewport size changes. Reusing the
      // same texture avoids repeated GPU resource retirement/reallocation at every
      // atomic commit/prewarm, while keeping the exact same pixels and filtering.
      if(residentPresentation.textureWidth!==w||residentPresentation.textureHeight!==h){
        gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,w,h,0,gl.RGBA,gl.UNSIGNED_BYTE,null);
        residentPresentation.textureWidth=w;residentPresentation.textureHeight=h;residentPresentation.gpuTextureAllocations++;stallMark('presentation-texture-alloc',{kind:'preview',w,h,allocations:residentPresentation.gpuTextureAllocations});
      }
      gl.texSubImage2D(gl.TEXTURE_2D,0,0,0,gl.RGBA,gl.UNSIGNED_BYTE,staged);residentPresentation.gpuSubUploads++;
    }catch(error){console.warn('[Ardenix V10.4.38] resident texture upload failed',error);return false}
    const dt=performance.now()-t0;residentPresentation.gpuUploads++;residentPresentation.gpuUploadWorstMs=Math.max(residentPresentation.gpuUploadWorstMs,dt);return true;
  }
  const pc=residentPresentation.ctx;if(!pc)return false;pc.setTransform(1,0,0,1,0,0);pc.globalCompositeOperation='source-over';pc.globalAlpha=1;pc.fillStyle='#0b0f14';pc.fillRect(0,0,w,h);pc.imageSmoothingEnabled=true;pc.imageSmoothingQuality=quality;pc.drawImage(src,0,0,src.width,src.height,0,0,w,h);return true;
}
function uploadResidentPresentationCoverage(snap,w,h){
  const gl=residentPresentation.gl,tex=residentPresentation.coverageTexture;if(!snap?.canvas||!gl||!tex||gl.isContextLost?.())return false;
  const key=`${snap.visualSig}|${Number(snap.scale).toFixed(7)}|${Number(snap.offX).toFixed(3)}|${Number(snap.offY).toFixed(3)}|${w}x${h}`;
  if(residentPresentation.coverageReady&&residentPresentation.coverageKey===key)return true;
  const staged=stageResidentPresentationSource(snap.canvas,w,h,'medium');if(!staged)return false;const t0=performance.now();
  try{
    gl.bindTexture(gl.TEXTURE_2D,tex);gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL,false);gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL,false);
    if(residentPresentation.coverageTextureWidth!==w||residentPresentation.coverageTextureHeight!==h){gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,w,h,0,gl.RGBA,gl.UNSIGNED_BYTE,null);residentPresentation.coverageTextureWidth=w;residentPresentation.coverageTextureHeight=h;residentPresentation.gpuTextureAllocations++;stallMark('presentation-texture-alloc',{kind:'zoom-coverage',w,h,allocations:residentPresentation.gpuTextureAllocations})}
    gl.texSubImage2D(gl.TEXTURE_2D,0,0,0,gl.RGBA,gl.UNSIGNED_BYTE,staged);residentPresentation.gpuSubUploads++;
  }catch(error){residentPresentation.coverageReady=false;console.warn('[Ardenix V10.4.38] zoom coverage upload failed',error);return false}
  residentPresentation.coverageReady=true;residentPresentation.coverageKey=key;residentPresentation.coverageVisualSig=snap.visualSig;residentPresentation.coverageScale=Number(snap.scale)||scale;residentPresentation.coverageOffX=Number(snap.offX)||0;residentPresentation.coverageOffY=Number(snap.offY)||0;residentPresentation.coverageUploads++;residentPresentation.gpuUploads++;residentPresentation.gpuUploadWorstMs=Math.max(residentPresentation.gpuUploadWorstMs,performance.now()-t0);return true;
}
function ensureResidentPresentationFrameTarget(w,h){
  const gl=residentPresentation.gl,tex=residentPresentation.frameTexture,fb=residentPresentation.framebuffer;if(!gl||!tex||!fb)return false;
  try{
    const resize=residentPresentation.frameTextureWidth!==w||residentPresentation.frameTextureHeight!==h;gl.bindFramebuffer(gl.FRAMEBUFFER,fb);
    if(resize||!residentPresentation.frameTargetReady){gl.bindTexture(gl.TEXTURE_2D,tex);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,w,h,0,gl.RGBA,gl.UNSIGNED_BYTE,null);residentPresentation.frameTextureWidth=w;residentPresentation.frameTextureHeight=h;gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.COLOR_ATTACHMENT0,gl.TEXTURE_2D,tex,0);residentPresentation.frameTargetReady=gl.checkFramebufferStatus(gl.FRAMEBUFFER)===gl.FRAMEBUFFER_COMPLETE;residentPresentation.gpuTextureAllocations++;stallMark('presentation-texture-alloc',{kind:'frame-composite',w,h,allocations:residentPresentation.gpuTextureAllocations})}
    return residentPresentation.frameTargetReady;
  }catch(error){console.warn('[Ardenix V10.4.38] frame target setup failed',error);return false}
}
function drawResidentPresentationWebGL(s,dx,dy){
  const gl=residentPresentation.gl,c=residentPresentation.canvas;if(!gl||!c||gl.isContextLost?.())return false;const t0=performance.now(),frameSeq=++residentPresentation.frameSeq,w=residentPresentation.width||c.width,h=residentPresentation.height||c.height,cssW=Math.max(1,canvas.clientWidth),cssH=Math.max(1,canvas.clientHeight),prX=c.width/cssW,prY=c.height/cssH,x0=dx*prX,y0=dy*prY,x1=x0+w*s,y1=y0+h*s;
  if(stallProfiler.active)stallMark('presentation-frame-start',{seq:frameSeq,scale:stallRound(scale,5),surfaceScale:stallRound(s,5),x0:stallRound(x0,1),y0:stallRound(y0,1),x1:stallRound(x1,1),y1:stallRound(y1,1)});
  const gpuTimer=beginResidentGpuTimer(frameSeq,scale);
  // Compose background + coverage + sharp viewport offscreen, then submit one
  // complete texture to the non-preserved visible low-latency swap chain.
  if(!ensureResidentPresentationFrameTarget(c.width,c.height)){gl.bindFramebuffer(gl.FRAMEBUFFER,null);endResidentGpuTimer(gpuTimer);return false}
  gl.viewport(0,0,c.width,c.height);gl.disable(gl.DEPTH_TEST);gl.disable(gl.BLEND);gl.useProgram(residentPresentation.program);gl.bindBuffer(gl.ARRAY_BUFFER,residentPresentation.buffer);gl.enableVertexAttribArray(residentPresentation.pos);gl.vertexAttribPointer(residentPresentation.pos,2,gl.FLOAT,false,16,0);gl.enableVertexAttribArray(residentPresentation.uv);gl.vertexAttribPointer(residentPresentation.uv,2,gl.FLOAT,false,16,8);gl.uniform2f(residentPresentation.res,c.width,c.height);gl.uniform1f(residentPresentation.flipY,0);gl.activeTexture(gl.TEXTURE0);gl.uniform1i(residentPresentation.sampler,0);
  const drawTexture=(texture,rx0,ry0,rx1,ry1)=>{gl.uniform4f(residentPresentation.rect,rx0,ry0,rx1,ry1);gl.bindTexture(gl.TEXTURE_2D,texture);gl.drawArrays(gl.TRIANGLES,0,6)};
  drawTexture(residentPresentation.backgroundTexture,0,0,c.width,c.height);
  if(residentPresentation.active&&residentPresentation.coverageReady&&residentPresentation.coverageVisualSig===residentPresentation.visualSig&&scale<residentPresentation.baseScale*0.999&&residentPresentation.coverageScale<residentPresentation.baseScale*0.999){const cs=scale/Math.max(1e-9,residentPresentation.coverageScale),cx0=(offX-residentPresentation.coverageOffX*cs)*prX,cy0=(offY-residentPresentation.coverageOffY*cs)*prY;drawTexture(residentPresentation.coverageTexture,cx0,cy0,cx0+w*cs,cy0+h*cs);residentPresentation.coverageDraws++}
  drawTexture(residentPresentation.texture,x0,y0,x1,y1);gl.bindFramebuffer(gl.FRAMEBUFFER,null);gl.viewport(0,0,c.width,c.height);gl.uniform1f(residentPresentation.flipY,1);drawTexture(residentPresentation.frameTexture,0,0,c.width,c.height);gl.uniform1f(residentPresentation.flipY,0);residentPresentation.framebufferComposites++;endResidentGpuTimer(gpuTimer);
  const dt=performance.now()-t0;residentPresentation.gpuDrawTotalMs+=dt;residentPresentation.gpuDrawWorstMs=Math.max(residentPresentation.gpuDrawWorstMs,dt);if(stallProfiler.active)stallMark('presentation-frame-end',{seq:frameSeq,cpuMs:stallRound(dt,3),scale:stallRound(scale,5)});return true;
}

function prewarmResidentPresentationSurface(src=boardCache){
  if(!RESIDENT_PRESENTATION_ENABLED||residentPresentation.active||!src?.canvas||src.deferredWorkerPreview)return false;
  const key=residentPresentationSourceKey(src);if(!key)return false;
  if(residentPresentation.ready&&residentPresentation.key===key)return true;
  const c=ensureResidentPresentationSurface();if(!c)return false;
  const {w,h}=residentPresentationBackingTarget();ensureResidentPresentationBackingStore('prewarm');if(!uploadResidentPresentationSource(src.canvas,w,h,'high'))return false;
  const v=src.view||{scale,offX,offY};residentPresentation.ready=true;residentPresentation.key=key;residentPresentation.visualSig=src.visualSig||zoomVisualSignature();residentPresentation.baseScale=Number(v.scale)||scale;residentPresentation.baseOffX=Number(v.offX)||0;residentPresentation.baseOffY=Number(v.offY)||0;residentPresentation.width=w;residentPresentation.height=h;residentPresentation.prewarms++;if(residentPresentation.mode==='css2d')c.style.transform='translate3d(0,0,0) scale(1)';c.style.opacity='0.001';return true;
}
function scheduleResidentPresentationPrewarm(src=boardCache){
  if(!RESIDENT_PRESENTATION_ENABLED||residentPresentation.active||!src?.canvas||src.deferredWorkerPreview)return false;
  const key=residentPresentationSourceKey(src);if(!key||(residentPresentation.ready&&residentPresentation.key===key))return true;
  if(residentPresentation.prewarmTimer)clearTimeout(residentPresentation.prewarmTimer);
  residentPresentation.prewarmTimer=setTimeout(()=>{residentPresentation.prewarmTimer=0;if(!residentPresentation.active)prewarmResidentPresentationSurface(src)},0);return true;
}
function beginResidentPresentation(scheduleInitial=true){
  if(!RESIDENT_PRESENTATION_ENABLED||!zoomPreviewSnapshot?.canvas)return false;
  if(residentPresentation.active){if(residentPresentation.barrierPending)cancelResidentPresentationBarrier(true);residentPresentation.reuses++;return true}
  if(residentPresentation.asyncFinalInFlight)residentPresentation.asyncFinalCancelToken++;
  const c=ensureResidentPresentationSurface(),sp=zoomPreviewSnapshot;if(!c){residentPresentation.fallbacks++;return false}
  const scaleMatch=Math.abs(residentPresentation.baseScale-sp.scale)<=Math.max(1e-7,Math.abs(sp.scale)*1e-6),xMatch=Math.abs(residentPresentation.baseOffX-sp.offX)<0.05,yMatch=Math.abs(residentPresentation.baseOffY-sp.offY)<0.05,sigMatch=residentPresentation.ready&&residentPresentation.visualSig===sp.visualSig;
  if(sigMatch){if(!scaleMatch||!xMatch||!yMatch)residentPresentation.staleViewReuses++}
  else{
    const {w,h}=residentPresentationBackingTarget();ensureResidentPresentationBackingStore('gesture-emergency');if(!uploadResidentPresentationSource(sp.canvas,w,h,'medium')){residentPresentation.fallbacks++;return false}
    residentPresentation.ready=true;residentPresentation.key='gesture-emergency';residentPresentation.visualSig=sp.visualSig;residentPresentation.baseScale=Number(sp.scale)||scale;residentPresentation.baseOffX=Number(sp.offX)||0;residentPresentation.baseOffY=Number(sp.offY)||0;residentPresentation.width=w;residentPresentation.height=h;residentPresentation.emergencyCaptures++;
  }
  const coverage=zoomCoverageSnapshot,coverageValid=residentPresentation.mode==='webgl'&&coverage?.canvas&&coverage.visualSig===residentPresentation.visualSig&&coverage.scale<residentPresentation.baseScale*0.999;
  if(coverageValid){const {w,h}=residentPresentationBackingTarget();uploadResidentPresentationCoverage(coverage,w,h)}else residentPresentation.coverageReady=false;
  residentPresentation.active=true;residentPresentation.starts++;if(residentPresentation.guard){residentPresentation.guard.style.visibility='visible';residentPresentation.guardActivations++;residentPresentation.ghostGuards++;}c.style.opacity='1';if(scheduleInitial)scheduleResidentPresentationUpdate();return true;
}
function updateResidentPresentationNow(){
  refreshUserOriginMarker();
  if(!residentPresentation.active||!residentPresentation.canvas)return false;const t0=performance.now(),s=scale/Math.max(1e-9,residentPresentation.baseScale),dx=offX-residentPresentation.baseOffX*s,dy=offY-residentPresentation.baseOffY*s;
  let ok=false;if(residentPresentation.mode==='webgl')ok=drawResidentPresentationWebGL(s,dx,dy);else{residentPresentation.canvas.style.transform=`translate3d(${dx.toFixed(3)}px,${dy.toFixed(3)}px,0) scale(${s.toFixed(7)})`;ok=true}
  if(!ok)return false;const z=qs('#sz');if(z)z.textContent=Math.round(scale*100)+'%';const dt=performance.now()-t0;residentPresentation.frames++;residentPresentation.updateTotalMs+=dt;residentPresentation.updateWorstMs=Math.max(residentPresentation.updateWorstMs,dt);return true;
}
function scheduleResidentPresentationUpdate(){
  if(!residentPresentation.active)return false;if(residentPresentation.raf)return true;residentPresentation.raf=requestTrackedPresentationRaf('resident-presentation',()=>{residentPresentation.raf=0;updateResidentPresentationNow()});return true;
}
function resetResidentPresentationVisual(){const c=residentPresentation.canvas;if(!c)return;if(residentPresentation.mode==='css2d')c.style.transform='translate3d(0,0,0) scale(1)';c.style.opacity=residentPresentation.persistentFinal?'1':'0.001'}

function persistentResidentPresentationEligible(){
  return !!(PERSISTENT_WEBGL_FINAL_ENABLED&&RESIDENT_PRESENTATION_ENABLED&&RESIDENT_PRESENTATION_WEBGL&&project&&!manualOverlayState&&!compareOverlaySession?.active&&residentPresentation.mode==='webgl'&&renderWorkerState.poolActive&&heavyBoardForDeferredRender());
}
function setMainCanvasPresentationHidden(hidden){
  const next=!!hidden;if(residentPresentation.mainCanvasHidden===next)return;residentPresentation.mainCanvasHidden=next;canvas.style.opacity=next?'0':'1';
}
function disablePersistentResidentFinal(){
  residentPresentation.persistentFinal=false;setMainCanvasPresentationHidden(false);
  if(!residentPresentation.active){if(residentPresentation.canvas)residentPresentation.canvas.style.opacity='0.001';if(residentPresentation.guard)residentPresentation.guard.style.visibility='hidden'}
}
function uploadResidentPresentationDirect(src,w,h){
  const c=residentPresentation.canvas,gl=residentPresentation.gl;if(!c||!src||residentPresentation.mode!=='webgl'||!gl||gl.isContextLost?.())return false;ensureResidentPresentationBackingStore('final-upload');const t0=performance.now();
  try{
    gl.bindTexture(gl.TEXTURE_2D,residentPresentation.texture);gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL,false);gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL,false);
    if(residentPresentation.textureWidth!==w||residentPresentation.textureHeight!==h){gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,w,h,0,gl.RGBA,gl.UNSIGNED_BYTE,null);residentPresentation.textureWidth=w;residentPresentation.textureHeight=h;residentPresentation.gpuTextureAllocations++;stallMark('presentation-texture-alloc',{kind:'final',w,h,allocations:residentPresentation.gpuTextureAllocations})}
    gl.texSubImage2D(gl.TEXTURE_2D,0,0,0,gl.RGBA,gl.UNSIGNED_BYTE,src);residentPresentation.gpuSubUploads++;
  }catch(error){console.warn('[Ardenix V10.4.26] persistent final upload failed',error);return false}
  const dt=performance.now()-t0;residentPresentation.gpuUploads++;residentPresentation.gpuUploadWorstMs=Math.max(residentPresentation.gpuUploadWorstMs,dt);return true;
}
function uploadResidentPresentationFinalStaging(src,w,h){
  const gl=residentPresentation.gl,tex=residentPresentation.stagingTexture;if(!gl||!tex||!src||gl.isContextLost?.())return false;const t0=performance.now();
  try{
    gl.bindTexture(gl.TEXTURE_2D,tex);gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL,false);gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL,false);
    if(residentPresentation.stagingTextureWidth!==w||residentPresentation.stagingTextureHeight!==h){gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,w,h,0,gl.RGBA,gl.UNSIGNED_BYTE,null);residentPresentation.stagingTextureWidth=w;residentPresentation.stagingTextureHeight=h;residentPresentation.gpuTextureAllocations++;stallMark('presentation-texture-alloc',{kind:'final-staging',w,h,allocations:residentPresentation.gpuTextureAllocations})}
    gl.texSubImage2D(gl.TEXTURE_2D,0,0,0,gl.RGBA,gl.UNSIGNED_BYTE,src);residentPresentation.gpuSubUploads++;residentPresentation.finalTextureStageUploads++;
  }catch(error){console.warn('[Ardenix V10.4.38] staging final upload failed',error);return false}
  const dt=performance.now()-t0;residentPresentation.gpuUploads++;residentPresentation.gpuUploadWorstMs=Math.max(residentPresentation.gpuUploadWorstMs,dt);return true;
}
function swapResidentPresentationStagingTexture(){
  const staged=residentPresentation.stagingTexture;if(!staged)return false;const old=residentPresentation.texture,oldW=residentPresentation.textureWidth,oldH=residentPresentation.textureHeight;
  residentPresentation.texture=staged;residentPresentation.textureWidth=residentPresentation.stagingTextureWidth;residentPresentation.textureHeight=residentPresentation.stagingTextureHeight;
  residentPresentation.stagingTexture=old;residentPresentation.stagingTextureWidth=oldW;residentPresentation.stagingTextureHeight=oldH;return true;
}
function commitStagedPersistentResidentFinal(meta,bitmap,requestSeq,cancelToken){
  residentPresentation.finalTextureSwapRequests++;residentPresentation.finalTextureSwapPending=true;stallMark('final-texture-swap-arm',{seq:requestSeq,scale:stallRound(meta.scale,5)});
  return new Promise(resolve=>requestTrackedPresentationRaf('final-texture-swap',()=>{
    const stale=requestSeq!==residentPresentation.asyncFinalRequestSeq||cancelToken!==residentPresentation.asyncFinalCancelToken||!persistentResidentPresentationEligible();
    if(stale){residentPresentation.finalTextureSwapPending=false;residentPresentation.finalTextureSwapDrops++;stallMark('final-texture-swap-drop',{seq:requestSeq});releaseResidentBitmapDeferred(bitmap);resolve(false);return}
    const c=ensureResidentPresentationSurface();if(!c||residentPresentation.mode!=='webgl'){residentPresentation.finalTextureSwapPending=false;residentPresentation.finalTextureSwapDrops++;releaseResidentBitmapDeferred(bitmap);resolve(false);return}
    const t0=performance.now();if(!swapResidentPresentationStagingTexture()){residentPresentation.finalTextureSwapPending=false;residentPresentation.finalTextureSwapDrops++;releaseResidentBitmapDeferred(bitmap);resolve(false);return}
    const previousBitmap=residentPresentation.retainedBitmap;residentPresentation.retainedBitmap=bitmap;if(previousBitmap&&previousBitmap!==bitmap)releaseResidentBitmapDeferred(previousBitmap);
    residentPresentation.width=meta.w;residentPresentation.height=meta.h;residentPresentation.baseScale=meta.scale;residentPresentation.baseOffX=meta.offX;residentPresentation.baseOffY=meta.offY;residentPresentation.visualSig=meta.visualSig;residentPresentation.key=meta.key;residentPresentation.ready=true;residentPresentation.persistentFinal=true;residentPresentation.active=false;
    if(residentPresentation.barrierPending)cancelResidentPresentationBarrier(false);if(residentPresentation.raf){cancelTrackedPresentationRaf(residentPresentation.raf,'resident-presentation','final-texture-swap');residentPresentation.raf=0}
    const draw0=performance.now();drawResidentPresentationWebGL(1,0,0);const drawPhaseMs=performance.now()-draw0;stallMark('final-webgl-draw-end',{seq:requestSeq,ms:stallRound(drawPhaseMs)});const style0=performance.now();c.style.opacity='1';if(residentPresentation.guard)residentPresentation.guard.style.visibility='hidden';const stylePhaseMs=performance.now()-style0;stallMark('final-style-end',{seq:requestSeq,ms:stallRound(stylePhaseMs)});
    const dt=performance.now()-t0;residentPresentation.finalTextureSwapPending=false;residentPresentation.finalTextureSwaps++;residentPresentation.finalTextureSwapWorstMs=Math.max(residentPresentation.finalTextureSwapWorstMs,dt);stallMark('final-texture-swap-commit',{seq:requestSeq,ms:stallRound(dt)});stallMark('final-commit-end',{seq:requestSeq,totalMs:stallRound(dt),scale:stallRound(meta.scale,5),doubleBuffered:true});residentPresentation.commits++;residentPresentation.lastCommitMs=dt;residentPresentation.worstCommitMs=Math.max(residentPresentation.worstCommitMs,dt);residentPresentation.finalSyncs++;residentPresentation.finalSyncTotalMs+=dt;residentPresentation.finalSyncWorstMs=Math.max(residentPresentation.finalSyncWorstMs,dt);residentPresentation.asyncFinalCommits++;resolve(true);
  }));
}
function releaseResidentBitmapDeferred(bitmap){
  if(!bitmap)return;
  const doClose=()=>{
    const t0=performance.now();
    try{bitmap.close?.()}catch(_){}
    const dt=performance.now()-t0;
    residentPresentation.bitmapDeferredReleases++;
    residentPresentation.bitmapReleaseTotalMs+=dt;
    residentPresentation.bitmapReleaseWorstMs=Math.max(residentPresentation.bitmapReleaseWorstMs,dt);stallMark('bitmap-release',{ms:stallRound(dt)});
  };
  // V10.4.24: never close the ImageBitmap in the same task that submitted
  // texSubImage2D. Chromium may lazily consume the bitmap; closing it immediately
  // can force an implicit GPU synchronization. Give the compositor two real frames,
  // then release during idle time when possible.
  requestAnimationFrame(()=>requestAnimationFrame(()=>{
    if(typeof requestIdleCallback==='function')requestIdleCallback(doClose,{timeout:1000});
    else setTimeout(doClose,0);
  }));
}
function startAsyncPersistentResidentFinalSync(){
  if(residentPresentation.asyncFinalInFlight||!residentPresentation.asyncFinalMeta)return true;
  if(typeof createImageBitmap!=='function')return false;
  const requestSeq=residentPresentation.asyncFinalRequestSeq,cancelToken=residentPresentation.asyncFinalCancelToken,meta={...residentPresentation.asyncFinalMeta};
  residentPresentation.asyncFinalInFlight=true;const createStarted=performance.now();stallMark('bitmap-create-start',{seq:requestSeq,w:meta.w,h:meta.h,scale:stallRound(meta.scale,5)});
  createImageBitmap(canvas).then(async bitmap=>{
    const createMs=performance.now()-createStarted;residentPresentation.asyncFinalCreateTotalMs+=createMs;residentPresentation.asyncFinalCreateWorstMs=Math.max(residentPresentation.asyncFinalCreateWorstMs,createMs);stallMark('bitmap-create-ready',{seq:requestSeq,createMs:stallRound(createMs),w:bitmap.width,h:bitmap.height});
    const stale=requestSeq!==residentPresentation.asyncFinalRequestSeq||cancelToken!==residentPresentation.asyncFinalCancelToken||!persistentResidentPresentationEligible();
    if(stale){residentPresentation.asyncFinalDrops++;releaseResidentBitmapDeferred(bitmap);return}
    const c=ensureResidentPresentationSurface();if(!c||residentPresentation.mode!=='webgl'){releaseResidentBitmapDeferred(bitmap);return}
    const upload0=performance.now();stallMark('final-staging-upload-start',{seq:requestSeq,w:meta.w,h:meta.h});const ok=uploadResidentPresentationFinalStaging(bitmap,meta.w,meta.h);const uploadPhaseMs=performance.now()-upload0;stallMark('final-staging-upload-end',{seq:requestSeq,ms:stallRound(uploadPhaseMs)});
    if(!ok){releaseResidentBitmapDeferred(bitmap);disablePersistentResidentFinal();return}
    await commitStagedPersistentResidentFinal(meta,bitmap,requestSeq,cancelToken);
  }).catch(error=>{console.warn('[Ardenix V10.4.38] async final bitmap sync failed',error);residentPresentation.asyncFinalDrops++;residentPresentation.finalTextureSwapPending=false}).finally(()=>{
    residentPresentation.asyncFinalInFlight=false;
    if(residentPresentation.asyncFinalRequestSeq!==requestSeq&&residentPresentation.asyncFinalMeta)startAsyncPersistentResidentFinalSync();
  });
  return true;
}
function syncPersistentResidentFinalAfterDraw(){
  if(!persistentResidentPresentationEligible())return false;const c=ensureResidentPresentationSurface();if(!c||residentPresentation.mode!=='webgl')return false;
  const w=Math.max(1,canvas.width),h=Math.max(1,canvas.height),visualSig=zoomVisualSignature();setMainCanvasPresentationHidden(true);
  // V10.4.24: do not synchronously feed the just-drawn Canvas2D surface into WebGL.
  // Keep the current WebGL preview visible while createImageBitmap snapshots the full-DPR
  // final frame asynchronously. Multiple final draws coalesce to the newest request.
  residentPresentation.asyncFinalRequestSeq++;residentPresentation.asyncFinalRequests++;stallMark('final-sync-request',{seq:residentPresentation.asyncFinalRequestSeq,w,h,scale:stallRound(scale,5)});
  residentPresentation.asyncFinalMeta={w,h,scale,offX,offY,visualSig,key:`persistent-final|${visualSig}|${scale.toFixed(7)}|${offX.toFixed(3)}|${offY.toFixed(3)}|${w}x${h}`};
  if(residentPresentation.asyncFinalInFlight){residentPresentation.asyncFinalCoalesced++;return true}
  if(startAsyncPersistentResidentFinalSync())return true;
  // Compatibility fallback only when createImageBitmap is unavailable.
  const t0=performance.now();if(!uploadResidentPresentationDirect(canvas,w,h)){disablePersistentResidentFinal();return false}
  residentPresentation.width=w;residentPresentation.height=h;residentPresentation.baseScale=scale;residentPresentation.baseOffX=offX;residentPresentation.baseOffY=offY;residentPresentation.visualSig=visualSig;residentPresentation.key=residentPresentation.asyncFinalMeta.key;residentPresentation.ready=true;residentPresentation.persistentFinal=true;residentPresentation.active=false;drawResidentPresentationWebGL(1,0,0);c.style.opacity='1';if(residentPresentation.guard)residentPresentation.guard.style.visibility='hidden';const dt=performance.now()-t0;residentPresentation.commits++;residentPresentation.lastCommitMs=dt;residentPresentation.worstCommitMs=Math.max(residentPresentation.worstCommitMs,dt);residentPresentation.finalSyncs++;residentPresentation.finalSyncTotalMs+=dt;residentPresentation.finalSyncWorstMs=Math.max(residentPresentation.finalSyncWorstMs,dt);return true;
}
function cancelResidentPresentationBarrier(keepVisible=true){
  if(residentPresentation.barrierRaf)cancelTrackedPresentationRaf(residentPresentation.barrierRaf,'presentation-reveal-barrier','barrier-cancel');residentPresentation.barrierRaf=0;
  if(!residentPresentation.barrierPending)return false;
  residentPresentation.barrierPending=false;residentPresentation.barrierFrame=0;residentPresentation.barrierCancels++;
  if(keepVisible&&residentPresentation.canvas)residentPresentation.canvas.style.opacity='1';
  return true;
}
function interactionGestureActive(){return !!(smoothWheelRaf||smoothWheelAnchor||Number.isFinite(smoothWheelTargetScale)||dragging||panPreviewActive||zoomPreviewMode==='snapshot')}
function finishResidentPresentationReveal(started){
  residentPresentation.barrierRaf=0;residentPresentation.barrierPending=false;residentPresentation.barrierFrame=0;
  if(interactionGestureActive()){residentPresentation.revealSuppressions++;if(residentPresentation.canvas)residentPresentation.canvas.style.opacity='1';stallMark('presentation-reveal-suppressed',{phase:'finish',count:residentPresentation.revealSuppressions});return false}
  residentPresentation.active=false;resetResidentPresentationVisual();if(residentPresentation.guard)residentPresentation.guard.style.visibility='hidden';
  const dt=Math.max(0,performance.now()-started);residentPresentation.barrierReveals++;residentPresentation.barrierLastMs=dt;residentPresentation.barrierWorstMs=Math.max(residentPresentation.barrierWorstMs,dt);
  scheduleResidentPresentationPrewarm(boardCache);
}
function scheduleResidentPresentationRevealBarrier(){
  if(!residentPresentation.active||!residentPresentation.canvas)return false;
  if(interactionGestureActive()){residentPresentation.revealSuppressions++;stallMark('presentation-reveal-suppressed',{phase:'schedule',count:residentPresentation.revealSuppressions});return false}
  if(residentPresentation.barrierPending)return true;
  const started=performance.now();residentPresentation.barrierPending=true;residentPresentation.barrierFrame=0;residentPresentation.barrierStarts++;
  // A nearly-opaque overlay looks identical to the user, but because it is not fully
  // opaque Chromium must composite the newly-drawn final canvas underneath it. This
  // gives the browser real presentation frames before we remove the preview surface.
  residentPresentation.canvas.style.opacity=PRESENTATION_BARRIER_BLEND_OPACITY;
  const step=()=>{
    residentPresentation.barrierRaf=0;
    if(!residentPresentation.barrierPending||!residentPresentation.active)return;
    if(interactionGestureActive()){cancelResidentPresentationBarrier(true);residentPresentation.revealSuppressions++;stallMark('presentation-reveal-suppressed',{phase:'barrier',count:residentPresentation.revealSuppressions});return}
    residentPresentation.barrierFrame++;residentPresentation.barrierForcedCompositeFrames++;
    if(residentPresentation.barrierFrame<PRESENTATION_BARRIER_FRAMES){residentPresentation.barrierRaf=requestTrackedPresentationRaf('presentation-reveal-barrier',step);return}
    finishResidentPresentationReveal(started);
  };
  residentPresentation.barrierRaf=requestTrackedPresentationRaf('presentation-reveal-barrier',step);return true;
}
function abortResidentPresentation(){
  if(residentPresentation.raf)cancelTrackedPresentationRaf(residentPresentation.raf,'resident-presentation','abort');residentPresentation.raf=0;cancelResidentPresentationBarrier(false);residentPresentation.active=false;resetResidentPresentationVisual();if(residentPresentation.guard)residentPresentation.guard.style.visibility='hidden';if(residentPresentation.persistentFinal)setMainCanvasPresentationHidden(true)
}
function commitResidentPresentationAfterDraw(){
  if(!residentPresentation.active)return false;if(interactionGestureActive()){residentPresentation.revealSuppressions++;stallMark('presentation-reveal-suppressed',{phase:'commit',count:residentPresentation.revealSuppressions});return false}if(residentPresentation.barrierPending)return true;const t0=performance.now();if(residentPresentation.raf)cancelTrackedPresentationRaf(residentPresentation.raf,'resident-presentation','commit-after-draw');residentPresentation.raf=0;
  const dt=performance.now()-t0;residentPresentation.commits++;residentPresentation.lastCommitMs=dt;residentPresentation.worstCommitMs=Math.max(residentPresentation.worstCommitMs,dt);
  return scheduleResidentPresentationRevealBarrier();
}

function renderWorkerSupported(){return RENDER_WORKER_PROTOTYPE&&typeof Worker!=='undefined'&&typeof OffscreenCanvas!=='undefined'&&typeof ImageBitmap!=='undefined'}
// The server binary describes the initial upload only. Edited layers and
// appended sources must render against the current in-memory geometry.
function projectHasClientGeometryEdits(p=project){return !!(p?.layers?.some(l=>(Number(l.geometryRevision)||0)>0)||(p?.sourceGroups?.length||0)>1)}
function renderWorkerGeometrySignature(p=project){if(!p?.layers)return '';const b=p.summary?.bounds||{};return `${p.projectId||''}|${Number(b.minX)||0},${Number(b.minY)||0},${Number(b.maxX)||0},${Number(b.maxY)||0}|`+p.layers.map(l=>`${l.id}:r${Number(l.geometryRevision)||0}:n${l.objects?.length||0}`).join('|')}
function renderWorkerUrl(){const p=`${BASE_PATH}/static/js/render_worker.js?v=100alpha521`;try{const base=location.protocol==='file:'?API_BASE:(location.origin||location.href);return new URL(p,base).href}catch(_){return p}}
function renderWorkerApiUrl(path,jobId){const full=`${BASE_PATH}${path}`;try{const base=location.protocol==='file:'?API_BASE:(location.origin||location.href),u=new URL(full,base);u.searchParams.set('job',jobId);return u.href}catch(_){return `${API_BASE||''}${path}?job=${encodeURIComponent(jobId)}`}}
async function renderWorkerCreate(){const url=renderWorkerUrl(),r=await fetch(url,{cache:'no-store'});if(!r.ok)throw Error(`Render Worker script HTTP ${r.status}`);return new Worker(url,{name:'ArdenixRenderWorker'})}
function closeTileSurface(tile){try{tile?.canvas?.close?.()}catch(_){}}
function clearBoardCompositeTileCache(){for(const tile of boardCompositeTileCache.values())closeTileSurface(tile);boardCompositeTileCache.clear();releaseBoardCompositeViewportPins(false)}
function renderWorkerTerminate(reason='reset'){
  if(renderWorkerState.pendingFallbackTimer)clearTimeout(renderWorkerState.pendingFallbackTimer);
  renderWorkerState.pendingFallbackTimer=null;
  if(renderWorkerState.worker){try{renderWorkerState.worker.postMessage({type:'cancel-job',jobId:renderWorkerState.activeJobId})}catch(_){}try{renderWorkerState.worker.terminate()}catch(_){}}
  renderWorkerState={...renderWorkerState,worker:null,supported:renderWorkerSupported(),ready:false,syncing:false,signature:'',targetSignature:'',queue:[],queueIndex:0,syncObjectOffset:0,syncPackMaxMs:0,syncBytes:0,syncBinaryChunks:0,syncFallbackChunks:0,syncLayerStats:[],directSync:false,directBytes:0,directMs:0,directFallback:false,prewarmJobId:'',pendingRefine:null,activeJobId:null,lastError:reason==='reset'?null:renderWorkerState.lastError};
}
function packRenderWorkerChunk(objs){
  const n=objs?.length||0;if(!n)return {count:0,types:new Uint8Array(0),flags:new Uint8Array(0),geom:new Float64Array(0),polyOffset:new Uint32Array(0),polyCount:new Uint32Array(0),polyCoords:new Float64Array(0),bytes:0};
  let polyPairs=0;
  for(let i=0;i<n;i++){const o=objs[i];if(o?.type==='poly')polyPairs+=polyVertexCount(o)}
  const types=new Uint8Array(n),flags=new Uint8Array(n),geom=new Float64Array(n*6),polyOffset=new Uint32Array(n),polyCount=new Uint32Array(n),polyCoords=new Float64Array(polyPairs*2);let pairPos=0;
  for(let i=0;i<n;i++){
    const o=objs[i]||{},base=i*6;let tc=0;
    if(o.type==='line')tc=1;else if(o.type==='poly')tc=2;else if(o.type==='rect')tc=3;else if(o.type==='oval')tc=4;else if(o.type==='circle'||Number.isFinite(o.r))tc=5;else return null;
    types[i]=tc;let fl=o.pol==='clear'?1:0;const cap=o.cap||'round';if(cap==='butt')fl|=2;else if(cap==='square')fl|=4;if(o.fillLine)fl|=8;flags[i]=fl;
    if(tc===1){geom[base]=Number(o.x1)||0;geom[base+1]=Number(o.y1)||0;geom[base+2]=Number(o.x2)||0;geom[base+3]=Number(o.y2)||0;geom[base+4]=Number(o.w)||0}
    else if(tc===2){const packed=packedPolyArray(o),count=polyVertexCount(o);polyOffset[i]=pairPos;polyCount[i]=count;if(packed){polyCoords.set(packed,pairPos*2)}else if(Array.isArray(o.pts)){for(let k=0;k<count;k++){const q=o.pts[k]||{};polyCoords[(pairPos+k)*2]=Number(q.x)||0;polyCoords[(pairPos+k)*2+1]=Number(q.y)||0}}pairPos+=count}
    else if(tc===3||tc===4){geom[base]=Number(o.x)||0;geom[base+1]=Number(o.y)||0;geom[base+2]=Number(o.w)||0;geom[base+3]=Number(o.h)||0}
    else if(tc===5){geom[base]=Number(o.x)||0;geom[base+1]=Number(o.y)||0;geom[base+2]=Number(o.r)||0}
  }
  const bytes=types.byteLength+flags.byteLength+geom.byteLength+polyOffset.byteLength+polyCount.byteLength+polyCoords.byteLength;
  return {count:n,types,flags,geom,polyOffset,polyCount,polyCoords,bytes};
}
function renderWorkerSendNextLayer(){
  const st=renderWorkerState,w=st.worker;if(!w||!st.syncing)return;
  if(st.queueIndex>=st.queue.length){w.postMessage({type:'finish-project',token:st.token});return}
  const l=st.queue[st.queueIndex],objs=l.objects||[],start=st.syncObjectOffset||0,chunkSize=Math.max(1000,Number(st.syncChunkSize)||2500),end=Math.min(objs.length,start+chunkSize),chunk=objs.slice(start,end),packStarted=performance.now();
  try{
    const packed=packRenderWorkerChunk(chunk),packMs=performance.now()-packStarted;st.syncPackMaxMs=Math.max(st.syncPackMaxMs||0,packMs);
    if(packed){
      const msg={type:'sync-layer-binary-chunk',token:st.token,layer:{id:l.id,revision:Number(l.geometryRevision)||0,total:objs.length,start,chunkSize,final:end>=objs.length,count:packed.count,types:packed.types,flags:packed.flags,geom:packed.geom,polyOffset:packed.polyOffset,polyCount:packed.polyCount,polyCoords:packed.polyCoords}},transfers=[packed.types.buffer,packed.flags.buffer,packed.geom.buffer,packed.polyOffset.buffer,packed.polyCount.buffer,packed.polyCoords.buffer],t0=performance.now();
      w.postMessage(msg,transfers);st.syncPostMaxMs=Math.max(st.syncPostMaxMs,performance.now()-t0);st.syncBytes=(st.syncBytes||0)+packed.bytes;st.syncBinaryChunks=(st.syncBinaryChunks||0)+1;
    }else{
      const t0=performance.now();w.postMessage({type:'sync-layer-chunk',token:st.token,layer:{id:l.id,revision:Number(l.geometryRevision)||0,total:objs.length,start,objects:chunk,final:end>=objs.length}});st.syncPostMaxMs=Math.max(st.syncPostMaxMs,performance.now()-t0);st.syncFallbackChunks=(st.syncFallbackChunks||0)+1;
    }
  }catch(e){st.lastError=`layer sync: ${e.message}`;console.warn('Render Worker layer sync failed',e);renderWorkerTerminate('sync-failed')}
}
function renderWorkerHandleMessage(ev){
  const m=ev.data||{},st=renderWorkerState;if(m.token!=null&&m.token!==st.token){for(const t of m.tiles||[])try{t.bitmap?.close?.()}catch(_){}return}
  if(m.type==='project-begin'){if(!m.direct)renderWorkerSendNextLayer();return}
  if(m.type==='layer-chunk-ready'){st.syncObjectOffset=Number(m.next)||0;setTimeout(renderWorkerSendNextLayer,0);return}
  if(m.type==='layer-ready'){st.syncLayerStats.push({id:m.id,objects:m.objects,buildMs:m.buildMs,fetchBuildMs:m.fetchBuildMs||0,cells:m.cells,refs:m.refs,orderSensitive:m.orderSensitive,direct:!!m.direct});if(!m.direct){st.queueIndex++;st.syncObjectOffset=0;setTimeout(renderWorkerSendNextLayer,0)}return}
  if(m.type==='project-ready'){
    st.ready=true;st.syncing=false;st.signature=st.targetSignature;st.workerVersion=m.version||null;st.syncMs=performance.now()-st.syncStarted;st.workerObjects=m.objects||0;st.workerCells=m.cells||0;st.directSync=!!m.direct;st.directBytes=Number(m.directBytes)||0;st.directMs=Number(m.directMs)||0;
    if(st.pendingFallbackTimer)clearTimeout(st.pendingFallbackTimer);st.pendingFallbackTimer=null;
    const pending=st.pendingRefine;st.pendingRefine=null;if(pending)setTimeout(()=>scheduleProgressiveRefine(pending.redrawWhenDone,pending.delayMs),0);
    console.info('Ardenix Render Worker ready',{version:st.workerVersion,syncMs:st.syncMs,direct:st.directSync,directMs:st.directMs,directBytes:st.directBytes,objects:st.workerObjects,cells:st.workerCells,postMaxMs:st.syncPostMaxMs,packMaxMs:st.syncPackMaxMs,binaryBytes:st.syncBytes,binaryChunks:st.syncBinaryChunks,fallbackChunks:st.syncFallbackChunks});return;
  }
  if(m.type==='direct-sync-error'){
    if(st.directFallback)return;st.directFallback=true;st.directSync=false;st.lastError=`direct binary fallback: ${m.error||'unknown'}`;console.warn('Direct binary Worker sync failed; legacy binary pack fallback active',m.error);
    if(st.prewarmJobId&&String(project?.jobId||'')!==st.prewarmJobId){st.syncing=false;return}
    st.queue=project?.layers?.slice?.()||[];st.queueIndex=0;st.syncObjectOffset=0;st.syncStarted=performance.now();const b=project?.summary?.bounds||{minX:0,minY:0,maxX:100,maxY:100};st.worker?.postMessage({type:'begin-project',token:st.token,bounds:b,cell:spatialCellSize()});return;
  }
  if(m.type==='tiles'){
    if(!progressiveRefineJob||progressiveRefineJob.mode!=='worker'||progressiveRefineJob.jobId!==m.jobId){for(const t of m.tiles||[])try{t.bitmap?.close?.()}catch(_){}return}
    const job=progressiveRefineJob,pc=job.previewMosaic?.getContext?.('2d');job.workerBatches=(job.workerBatches||0)+1;
    for(const t of m.tiles||[]){
      const old=boardCompositeTileCache.get(t.key);if(old)closeTileSurface(old);const entry={key:t.key,canvas:t.bitmap,minX:t.minX,minY:t.minY,maxX:t.maxX,maxY:t.maxY,count:t.count,gutterPx:t.gutterPx,fromWorker:true};boardCompositeTileCache.set(t.key,entry);
      if(pc&&job.tr){const g=t.gutterPx||0,ov=Math.min(2,g),dx=(t.ix-job.tr.x0)*TILE_PX,dy=(job.tr.y1-t.iy)*TILE_PX;pc.globalCompositeOperation='source-over';pc.globalAlpha=1;pc.drawImage(t.bitmap,g-ov,g-ov,TILE_PX+ov*2,TILE_PX+ov*2,dx-ov,dy-ov,TILE_PX+ov*2,TILE_PX+ov*2);job.previewCount++;}
    }
    trimBoardCompositeTileCache();
    job.index=m.index||job.index;job.workerWorstMs=Math.max(job.workerWorstMs||0,Number(m.batchWorstMs)||0);
    if(benchMetrics){benchMetrics.workerTiles=(benchMetrics.workerTiles||0)+(m.tiles?.length||0);benchMetrics.workerBatches=(benchMetrics.workerBatches||0)+1;}
    // V10.4.6: during wheel/middle-pan settle keep the already transformed
    // snapshot perfectly stable. Worker tiles are accepted into the cache in the
    // background and become visible atomically when every pool worker finishes.
    // This removes 16 ms batch redraw pressure and the sharp/blur checkerboard
    // effect that was especially visible on MixerControl.
    if(job.atomicSwap){job.suppressedBatchDraws=(job.suppressedBatchDraws||0)+1;return}
    const now=performance.now();if(now-(job.previewLastDraw||0)>16){job.previewLastDraw=now;job.previewDraws=(job.previewDraws||0)+1;requestDraw()}
    return;
  }
  if(m.type==='job-done'){
    const job=progressiveRefineJob;if(!job||job.mode!=='worker'||job.jobId!==m.jobId)return;
    lastRefineWorstMs=Number(m.worstMs)||0;boardCompositePinReleasePending=true;stallMark('worker-refine-done',{jobId:m.jobId,tiles:Number(m.tiles)||0,totalMs:stallRound(m.totalMs||0),rasterMs:stallRound(m.rasterMs||0),worstMs:stallRound(m.worstMs||0)});st.lastJob={jobId:m.jobId,tiles:m.tiles,worstMs:m.worstMs,rasterMs:m.rasterMs,totalMs:m.totalMs,finished:performance.now(),atomicSwap:!!job.atomicSwap,workerBatches:job.workerBatches||0,previewDraws:job.previewDraws||0,suppressedBatchDraws:job.suppressedBatchDraws||0,pinnedTiles:job.pinnedTileCount||0,cacheSizeAtDone:boardCompositeTileCache.size};st.activeJobId=null;
    if(benchMetrics){benchMetrics.refineChunks+=(m.tiles||0);benchMetrics.refineTiles+=(m.tiles||0);benchMetrics.refineMaxChunkMs=Math.max(benchMetrics.refineMaxChunkMs,Number(m.worstMs)||0);benchMetrics.refineTotalMs+=Number(m.rasterMs)||0;benchMetrics.workerJobs=(benchMetrics.workerJobs||0)+1;}
    const redraw=job.redrawWhenDone;progressiveRefineJob=null;progressiveRefineTimer=null;zoomPreviewSnapshot=null;deferredBoardPreview=null;if(redraw){invalidateRenderCache();requestDraw()}return;
  }
  if(m.type==='job-error'){st.lastError=m.error||'worker job error';console.warn('Render Worker job error',m);const job=progressiveRefineJob;if(job?.mode==='worker'&&job.jobId===m.jobId){progressiveRefineJob=null;st.activeJobId=null;releaseBoardCompositeViewportPins(true);scheduleProgressiveRefine(true,0)}return}
  if(m.type==='pong')st.workerVersion=m.version||st.workerVersion;
}
function renderWorkerPrewarmJob(jobId){
  jobId=String(jobId||'');if(!/^[0-9a-f]{12}$/i.test(jobId)||!renderWorkerSupported()||!renderWorkerState.enabled)return false;
  renderWorkerTerminate('reset');const token=(renderWorkerState.token||0)+1,target=`prewarm:${jobId}`;
  renderWorkerState={...renderWorkerState,worker:null,supported:true,token,ready:false,syncing:true,signature:'',targetSignature:target,queue:[],queueIndex:0,syncObjectOffset:0,syncStarted:performance.now(),syncPostMaxMs:0,syncPackMaxMs:0,syncBytes:0,syncBinaryChunks:0,syncFallbackChunks:0,syncLayerStats:[],directSync:false,directBytes:0,directMs:0,directFallback:false,prewarmJobId:jobId,pendingRefine:null,activeJobId:null,lastError:null};
  renderWorkerCreate().then(w=>{if(renderWorkerState.token!==token||renderWorkerState.prewarmJobId!==jobId){try{w.terminate()}catch(_){}return}renderWorkerState.worker=w;w.onmessage=renderWorkerHandleMessage;w.onerror=e=>{renderWorkerState.lastError=e.message||'worker error'};w.postMessage({type:'begin-project-direct',token,bounds:{minX:0,minY:0,maxX:100,maxY:100},cell:4,autoCell:true,manifestUrl:renderWorkerApiUrl('/api/job-render-manifest',jobId),binaryUrl:renderWorkerApiUrl('/api/job-render-binary',jobId)});}).catch(e=>{if(renderWorkerState.token===token){renderWorkerState.lastError=e.message;renderWorkerState.syncing=false}});return true;
}
function renderWorkerCanAdoptPrewarm(p){return !!(p&&String(p.jobId||'')===renderWorkerState.prewarmJobId&&renderWorkerState.worker&&(renderWorkerState.ready||renderWorkerState.syncing))}
function renderWorkerAdoptPrewarm(p){if(!renderWorkerCanAdoptPrewarm(p))return false;const sig=renderWorkerGeometrySignature(p);renderWorkerState.targetSignature=sig;if(renderWorkerState.ready)renderWorkerState.signature=sig;renderWorkerState.prewarmJobId='';return true}
function renderWorkerStartProjectSync(p=project){
  renderWorkerTerminate('reset');renderWorkerState.supported=renderWorkerSupported();if(!renderWorkerState.supported||!p?.layers?.length||!renderWorkerState.enabled)return false;
  const token=(renderWorkerState.token||0)+1,signature=renderWorkerGeometrySignature(p);
  renderWorkerState={...renderWorkerState,worker:null,supported:true,token,ready:false,syncing:true,signature:'',targetSignature:signature,queue:p.layers.slice(),queueIndex:0,syncObjectOffset:0,syncChunkSize:2500,syncStarted:performance.now(),syncPostMaxMs:0,syncPackMaxMs:0,syncBytes:0,syncBinaryChunks:0,syncFallbackChunks:0,syncLayerStats:[],directSync:false,directBytes:0,directMs:0,directFallback:false,prewarmJobId:'',pendingRefine:null,activeJobId:null,lastError:null};
  renderWorkerCreate().then(w=>{
    if(renderWorkerState.token!==token||!renderWorkerState.syncing){try{w.terminate()}catch(_){}return}
    renderWorkerState.worker=w;w.onmessage=renderWorkerHandleMessage;w.onerror=e=>{renderWorkerState.lastError=e.message||'worker error';console.warn('Render Worker error',e)};
    const b=p.summary?.bounds||{minX:0,minY:0,maxX:100,maxY:100},jobId=/^[0-9a-f]{12}$/i.test(String(p.jobId||''))?String(p.jobId):'';
    // The backend binary is immutable: it describes ONLY the initial upload.
    // Once a source is appended or transformed it is stale. Direct loading it
    // silently drops the second Gerber and restores old coordinates on zoom.
    const changedGeometry=(p.layers||[]).some(l=>(Number(l.geometryRevision)||0)>0);
    const mergedSources=Array.isArray(p.sourceGroups)&&p.sourceGroups.length>1;
    if(jobId&&!changedGeometry&&!mergedSources){
      w.postMessage({type:'begin-project-direct',token,bounds:b,cell:spatialCellSize(),manifestUrl:renderWorkerApiUrl('/api/job-render-manifest',jobId),binaryUrl:renderWorkerApiUrl('/api/job-render-binary',jobId)});
    }else{
      w.postMessage({type:'begin-project',token,bounds:b,cell:spatialCellSize()});
    }
  }).catch(e=>{
    if(renderWorkerState.token!==token)return;renderWorkerState.lastError=e.message;renderWorkerState.syncing=false;console.warn('Render Worker unavailable',e);
    const pending=renderWorkerState.pendingRefine;renderWorkerState.pendingRefine=null;if(pending)scheduleProgressiveRefineMain(pending.redrawWhenDone,pending.delayMs);
  });
  return true;
}
function renderWorkerEnsureProject(){const sig=renderWorkerGeometrySignature();if(!project||!renderWorkerState.enabled||!renderWorkerSupported())return false;if(renderWorkerState.ready&&renderWorkerState.signature===sig)return true;if(!renderWorkerState.syncing||renderWorkerState.targetSignature!==sig)renderWorkerStartProjectSync(project);return false}
function renderWorkerCanRefine(layers){return !!(renderWorkerState.ready&&renderWorkerState.worker&&renderWorkerState.signature===renderWorkerGeometrySignature()&&!manualOverlayState&&!compareOverlaySession?.active&&layers?.length)}
function scheduleRenderWorkerRefine(layers,px,tr,redrawWhenDone=true,delayMs=0){
  const st=renderWorkerState,w=st.worker;if(!w||!renderWorkerCanRefine(layers))return false;
  const pinnedTileCount=pinBoardCompositeViewport(layers,px,tr),tasks=[];for(let ix=tr.x0;ix<=tr.x1;ix++)for(let iy=tr.y0;iy<=tr.y1;iy++){const key=boardCompositeTileKey(layers,px,ix,iy);if(!boardCompositeTileCache.has(key))tasks.push({ix,iy,key})}
  if(!tasks.length){lastRefineWorstMs=0;zoomPreviewSnapshot=null;deferredBoardPreview=null;boardCompositePinReleasePending=true;if(redrawWhenDone){invalidateRenderCache();requestDraw()}else releaseBoardCompositeViewportPins(true);return true}
  // Render what the user is looking at first. This does not change the final
  // image; it only changes tile scheduling order.
  const focus=refineFocusWorld,fx=focus?((focus.x-tr.baseX)/tr.world):(tr.x0+tr.x1+1)/2,fy=focus?((focus.y-tr.baseY)/tr.world):(tr.y0+tr.y1+1)/2;
  tasks.sort((a,b)=>((a.ix+.5-fx)**2+(a.iy+.5-fy)**2)-((b.ix+.5-fx)**2+(b.iy+.5-fy)**2));
  const cols=Math.max(0,tr.x1-tr.x0+1),rows=Math.max(0,tr.y1-tr.y0+1),atomicSwap=!!zoomPreviewSnapshot;
  let previewMosaic=null;if(!atomicSwap){previewMosaic=document.createElement('canvas');previewMosaic.width=cols*TILE_PX;previewMosaic.height=rows*TILE_PX;const pc=previewMosaic.getContext('2d');pc.clearRect(0,0,previewMosaic.width,previewMosaic.height);pc.imageSmoothingEnabled=false}
  const jobId=`rw-${st.token}-${++st.jobSeq}`;st.activeJobId=jobId;stallMark('worker-refine-start',{jobId,tasks:tasks.length,px:stallRound(px,4),atomicSwap,tilesX:cols,tilesY:rows});progressiveRefineJob={mode:'worker',jobId,px,tasks,index:0,redrawWhenDone,started:performance.now(),workerWorstMs:0,tr,previewMosaic,previewCount:0,previewLastDraw:0,previewDraws:0,workerBatches:0,suppressedBatchDraws:0,atomicSwap,pinnedTileCount};
  const hwBatch=hardwareProfile.tier==='high'?6:hardwareProfile.tier==='medium'?4:2;w.postMessage({type:'render-job',token:st.token,jobId,px,tilePx:TILE_PX,gutterPx:TILE_GUTTER_PX,blend,layerStates:layers.map(l=>({id:l.id,revision:Number(l.geometryRevision)||0,color:l.color,opacity:l.opacity??1})),tasks,delayMs,batchLimit:hwBatch});return true;
}
function renderWorkerWaitOrFallback(redrawWhenDone,delayMs){
  renderWorkerState.pendingRefine={redrawWhenDone,delayMs};if(renderWorkerState.pendingFallbackTimer)clearTimeout(renderWorkerState.pendingFallbackTimer);
  renderWorkerState.pendingFallbackTimer=setTimeout(()=>{renderWorkerState.pendingFallbackTimer=null;if(renderWorkerState.ready)return;const pending=renderWorkerState.pendingRefine;renderWorkerState.pendingRefine=null;if(pending){console.info('Render Worker sync timeout; main-thread refine fallback');scheduleProgressiveRefineMain(pending.redrawWhenDone,pending.delayMs)}},projectHasClientGeometryEdits()?12000:3500);
}
window.ArdenixRenderWorker={state:()=>({supported:renderWorkerState.supported,enabled:renderWorkerState.enabled,ready:renderWorkerState.ready,syncing:renderWorkerState.syncing,syncMs:renderWorkerState.syncMs||0,direct:!!renderWorkerState.directSync,directBytes:renderWorkerState.directBytes||0,directMs:renderWorkerState.directMs||0,directFallback:!!renderWorkerState.directFallback,prewarmJobId:renderWorkerState.prewarmJobId||'',syncPostMaxMs:renderWorkerState.syncPostMaxMs,syncPackMaxMs:renderWorkerState.syncPackMaxMs||0,syncBytes:renderWorkerState.syncBytes||0,syncBinaryChunks:renderWorkerState.syncBinaryChunks||0,syncFallbackChunks:renderWorkerState.syncFallbackChunks||0,workerVersion:renderWorkerState.workerVersion,objects:renderWorkerState.workerObjects||0,cells:renderWorkerState.workerCells||0,lastJob:renderWorkerState.lastJob,lastError:renderWorkerState.lastError,signature:renderWorkerState.signature}),resync:()=>renderWorkerStartProjectSync(project),enable:(v=true)=>{renderWorkerState.enabled=!!v;if(v&&project)renderWorkerStartProjectSync(project);else if(!v)renderWorkerTerminate('disabled');return renderWorkerState.enabled},ping:()=>renderWorkerState.worker?.postMessage({type:'ping'})};
window.ArdenixVisibilityDiagnostics={state:()=>({visibleLayers:project?.layers?.filter(l=>l.visible).length||0,visibleObjects:project?.layers?.filter(l=>l.visible).reduce((n,l)=>n+(l.objects?.length||0),0)||0,changedGeometry:projectHasClientGeometryEdits(),workerReady:renderWorkerState.ready,workerSyncing:renderWorkerState.syncing,workerLastError:renderWorkerState.lastError,workerLastJob:renderWorkerState.lastJob,previewActive:!!deferredBoardPreview,progressiveJob:progressiveRefineJob?.mode||null,missingMosaicTiles:boardCompositeCacheDiag.lastDeferredMissing,mainCanvasHidden:residentPresentation.mainCanvasHidden,rendererV2:window.ArdenixRendererV2?.state?.()||null})};
window.ArdenixTileCache={state:()=>({version:APP_VERSION,size:boardCompositeTileCache.size,baseLimit:MAX_BOARD_TILE_CACHE,adaptiveLimit:boardCompositeCacheLimit(),pinnedTiles:boardCompositePinnedKeys.size,pinReleasePending:!!boardCompositePinReleasePending,pinSets:boardCompositeCacheDiag.pinSets,pinReleases:boardCompositeCacheDiag.pinReleases,peakCache:boardCompositeCacheDiag.peakCache,evictions:boardCompositeCacheDiag.evictions,pinnedEvictionSkips:boardCompositeCacheDiag.pinnedEvictionSkips,mainThreadBuilds:boardCompositeCacheDiag.mainThreadBuilds,asyncDeferrals:boardCompositeCacheDiag.asyncDeferrals,preventedMainThreadBuilds:boardCompositeCacheDiag.preventedMainThreadBuilds,lastDeferredMissing:boardCompositeCacheDiag.lastDeferredMissing,worstDeferredMissing:boardCompositeCacheDiag.worstDeferredMissing,lastMosaicTiles:boardCompositeCacheDiag.lastMosaicTiles,lastMosaicWorkerTiles:boardCompositeCacheDiag.lastMosaicWorkerTiles,lastMosaicFallbackTiles:boardCompositeCacheDiag.lastMosaicFallbackTiles,lastMosaicMs:+boardCompositeCacheDiag.lastMosaicMs.toFixed(2),worstMosaicMs:+boardCompositeCacheDiag.worstMosaicMs.toFixed(2)})};

function invalidateRenderCache(){if(boardCache?.canvas&&boardCache?.visualSig&&!boardCache?.deferredWorkerPreview)lastStableBoardCache=boardCache;boardCache=null}
function invalidateTextureCache(){const state=glCompositeState;if(state?.gl){for(const entry of glTextureCache.values())state.gl.deleteTexture(entry.texture)}glTextureCache.clear()}
function invalidateAllRenderCaches(){sourceOverlayTiles52.clear();cancelZoomPreview();cancelProgressiveRefine();disablePersistentResidentFinal();boardCache=null;lastStableBoardCache=null;asyncMosaicRefineQueued=false;boardCompositeMosaicDeferred=false;layerTileCache.clear();clearBoardCompositeTileCache();invalidateTextureCache();residentPresentation.ready=false;residentPresentation.coverageReady=false;residentPresentation.key='';residentPresentation.visualSig=''}
function resetTransientRenderState(opt={}){
  sourceOverlayTiles52.clear();sourceOverlayOwner52=null;manualOverlayCanvases=null;
  cancelGestureHandoffFinalize('reset');cancelSmoothWheelZoom(false);cancelZoomPreview();cancelProgressiveRefine();releaseInteractionOverlay();disablePersistentResidentFinal();
  if(settleDrawTimer)clearTimeout(settleDrawTimer);settleDrawTimer=null;
  boardCache=null;lastStableBoardCache=null;asyncMosaicRefineQueued=false;boardCompositeMosaicDeferred=false;layerScratch=null;compositeTileScratch=null;boardTileMosaicScratch=null;layerTileCache.clear();clearBoardCompositeTileCache();invalidateTextureCache();if(!opt.preserveWorker)renderWorkerTerminate('reset');
  zoomPreviewTilePx=null;zoomPreviewSnapshot=null;zoomCoverageSnapshot=null;zoomPreviewMode=null;lastRefineWorstMs=0;panPreviewActive=false;deferredBoardPreview=null;
  fastDrawUntil=0;drawQueued=false;snapGrid=null;snapMarker=null;snapGuide=null;smartSnapUiKey='';hoverHit=null;
}
function markInteractiveDraw(){cancelProgressiveRefine();fastDrawUntil=0;if(settleDrawTimer)clearTimeout(settleDrawTimer);settleDrawTimer=null;invalidateRenderCache()}
function visibleLayersForDraw(){if(compareOverlaySession?.active)return [];const layers=project.layers.filter(l=>l.visible);if(!toolbarLayerFocus||onlyActive)return layers;const idx=layers.findIndex(l=>l.id===toolbarLayerFocus);if(idx<0)return layers;const focused=layers.splice(idx,1)[0];layers.push(focused);return layers}
function ardenixRendererV2ModeEligible(){
  if(!project||activeWorkspace!=='gerber-viewer'||compareOverlaySession?.active||sourceGroupMoveState)return false;
  if(manualOverlayState)return !!(window.ArdenixRendererV2?.experimentalEnabled?.()&&window.ArdenixRendererV2?.experimentalProject?.()&&viewerDisplayMode==='filled'&&!viewOrientationActive()&&!dcodeFilter&&!auditVisible);
  const groups=ensureProjectSourceGroups(project);if(groups.length<=1&&!window.ArdenixRendererV2?.experimentalProject?.())return true;
  return !!(window.ArdenixRendererV2?.experimentalEnabled?.()&&!blend&&viewerDisplayMode==='filled'&&!dcodeFilter&&!auditVisible);
}
window.ardenixRendererV2ModeEligible=ardenixRendererV2ModeEligible;
let rendererV2LegacyRequestKey='';
window.ardenixRendererV2RequestLegacy=reason=>{
  if(!project)return false;
  const key=`${project.projectId||''}|${project.jobId||''}|${reason||'compatibility'}`;
  if(rendererV2LegacyRequestKey===key&&(renderWorkerState.ready||renderWorkerState.syncing))return true;
  rendererV2LegacyRequestKey=key;
  const started=renderWorkerState.ready||renderWorkerState.syncing||renderWorkerStartProjectSync(project);
  invalidateRenderCache();requestDraw();if(reason&&started)msg(`Uyumluluk motoru açıldı: ${reason}`);return !!started;
};
window.ardenixRendererV2Activated=()=>{
  rendererV2LegacyRequestKey='';
  if(window.ArdenixRendererV2?.experimentalProject?.())deferredBoardPreview=null;
  if(renderWorkerState.worker||renderWorkerState.ready||renderWorkerState.syncing||renderWorkerState.poolActive)renderWorkerTerminate('renderer-v2-active');
  invalidateAllRenderCaches();
};
function viewportBoundsMm(padPx=80){const pts=[cssToWorldPoint(-padPx,-padPx),cssToWorldPoint(canvas.clientWidth+padPx,-padPx),cssToWorldPoint(canvas.clientWidth+padPx,canvas.clientHeight+padPx),cssToWorldPoint(-padPx,canvas.clientHeight+padPx)],xs=pts.map(p=>p.x),ys=pts.map(p=>p.y);return {minX:Math.min(...xs),minY:Math.min(...ys),maxX:Math.max(...xs),maxY:Math.max(...ys)}}
function boundsIntersect(a,b){return !a||!b||!(a.maxX<b.minX||a.minX>b.maxX||a.maxY<b.minY||a.minY>b.maxY)}
function drawViewerDisplayPolygonOverlay(){
  if(viewerDisplayMode==='filled'||!project||!window.ArdenixRendererV2?.canPresent?.(project))return;
  const vb=viewportBoundsMm(30),layers=visibleLayersForDraw();ctx.save();ctx.globalCompositeOperation='source-over';ctx.lineWidth=Math.max(1,devicePixelRatio);ctx.setLineDash(viewerDisplayMode==='centerline'?[4*devicePixelRatio,3*devicePixelRatio]:[]);
  const move=(x,y,first)=>{const p=worldToDevicePoint({x,y});first?ctx.moveTo(p.x,p.y):ctx.lineTo(p.x,p.y)};
  for(const l of layers){ctx.strokeStyle=l.color||'#60a5fa';ctx.globalAlpha=Math.min(1,Math.max(.35,Number(l.opacity)||1));for(const o of l.objects||[]){if(o.type!=='poly'||!boundsIntersect(objBounds(o),vb))continue;const packed=packedPolyArray(o),count=polyVertexCount(o);if(count<3)continue;ctx.beginPath();if(packed){move(packed[0],packed[1],true);for(let i=2;i+1<packed.length;i+=2)move(packed[i],packed[i+1],false)}else{move(o.pts[0].x,o.pts[0].y,true);for(let i=1;i<o.pts.length;i++)move(o.pts[i].x,o.pts[i].y,false)}ctx.closePath();ctx.stroke()}}
  ctx.restore();
}
function drawCanvasOverlays(){
  // Inspection modes are GPU-only. Never traverse polygon objects on the CPU
  // during pan/zoom; Renderer V2 owns Outline/Centerline presentation.
  drawCompareOverlayLayers();drawCompareOriginMarkers();drawCompareDiffMarkers();drawRepairOverlay();drawSourceGroupMoveGhost();drawSourceGroupMoveOverlay();drawDimensions();drawDCodeHighlight();drawHoverObject();drawSnapMarker();drawSelectionBox();drawZoomWindowBox();drawArdenixCanvasOverlays();
}
// V10.6.14 — measurement/selection overlays live on the transparent 2D canvas
// above Renderer V2. When the camera and Gerber presentation have not changed,
// repainting a snap marker or live dimension must never redraw the GPU board.
// This is especially important in Outline/Centerline, where an inspection frame
// is intentionally more expensive than Filled. The board stays untouched; only
// the transparent overlay is cleared and repainted.
function redrawV2OverlaysOnly(){
  if(!project||!window.ArdenixRendererV2?.canPresent?.(project)||!window.ArdenixRendererV2?.isActive?.())return false;
  if(activeWorkspace!=='gerber-viewer'||manualOverlayState||compareOverlaySession?.active||sourceGroupMoveState)return false;
  ctx.setTransform(1,0,0,1,0,0);ctx.globalCompositeOperation='source-over';ctx.globalAlpha=1;ctx.clearRect(0,0,canvas.width,canvas.height);drawCanvasOverlays();return true;
}
function requestMeasurementOverlayDraw(){if(!redrawV2OverlaysOnly())requestDraw()}
function draw(){
  refreshUserOriginMarker();
  window.ArdenixPnpAnchor?.refreshMarker?.();
  const drawLayers=project?visibleLayersForDraw():[],view={scale,offX,offY,grid,blend,dpr:devicePixelRatio,orientation:normalizeViewOrientation()};
  if(manualOverlayState&&window.ArdenixRendererV2?.experimentalEnabled?.()){
    const align=sourceAlignment521();view.sourceOverlay={primaryId:manualOverlayState.primaryId,targetId:manualOverlayState.targetId,showId:align?.showId||null,selectedIds:align?.stage==='source'?window.ArdenixTransformUI511.alignmentIds():null};
  }
  let v2stats=false;
  if(viewerDisplayMode==='filled'){
    // Performance baseline: this is the exact V10.6.8 Renderer V2 present() path.
    v2stats=window.ArdenixRendererV2?.present?.(project,drawLayers,view);
    if(v2stats&&!view.sourceOverlay){const assist=viewerThinAssistLayers(drawLayers);if(assist.length)window.ArdenixRendererV2?.presentThinAssist?.(project,assist,view)}
  }else if(!blend){
    v2stats=window.ArdenixRendererV2?.presentInspection?.(project,drawLayers,view,viewerDisplayMode);
  }else{
    v2stats=window.ArdenixRendererV2?.present?.(project,drawLayers,view);
  }
  if(v2stats){
    if(interactionOverlay)releaseInteractionOverlay();if(residentPresentation.mainCanvasHidden)disablePersistentResidentFinal();
    ctx.setTransform(1,0,0,1,0,0);ctx.globalCompositeOperation='source-over';ctx.globalAlpha=1;ctx.clearRect(0,0,canvas.width,canvas.height);drawCanvasOverlays();
    qs('#sz').textContent=Math.round(scale*100)+'%';const sd=qs('#sdraw');if(sd)sd.textContent=`${v2stats.drawn.toLocaleString('tr-TR')}/${v2stats.total.toLocaleString('tr-TR')} ${v2stats.renderer}`;return;
  }
  // V2 owns this project while its GPU buffers are being prepared. Showing a
  // light background/grid here prevents a synchronous legacy full-board build,
  // which was the hidden source of duplicate startup work and avoidable RAM use.
  if(window.ArdenixRendererV2?.isPreparing?.(project)){
    if(interactionOverlay)releaseInteractionOverlay();if(residentPresentation.mainCanvasHidden)disablePersistentResidentFinal();
    ctx.setTransform(1,0,0,1,0,0);ctx.globalCompositeOperation='source-over';ctx.globalAlpha=1;ctx.fillStyle='#07101d';ctx.fillRect(0,0,canvas.width,canvas.height);if(grid)drawGrid();drawCanvasOverlays();
    qs('#sz').textContent=Math.round(scale*100)+'%';const sd=qs('#sdraw');if(sd)sd.textContent='Renderer V2 hazırlanıyor · Legacy uyuyor';return;
  }
  if(viewOrientationActive())forceResetViewOrientation();
  if(window.ArdenixRendererV2?.needsLegacy?.(project))window.ardenixRendererV2RequestLegacy?.('Bu çalışma modu uyumluluk çizimi gerektiriyor');
  if(!zoomPreviewSnapshot&&interactionOverlay)releaseInteractionOverlay();const persistentFinal=persistentResidentPresentationEligible();if(persistentFinal&&(residentPresentation.active||residentPresentation.persistentFinal))setMainCanvasPresentationHidden(true);else if(!persistentFinal&&residentPresentation.mainCanvasHidden)disablePersistentResidentFinal();ctx.setTransform(1,0,0,1,0,0);ctx.globalCompositeOperation='source-over';ctx.globalAlpha=1;const quality=performance.now()<fastDrawUntil?'fast':'full',sig=boardSignature(drawLayers,quality);let stats={drawn:0,total:0,renderer:'Canvas'};if(zoomPreviewSnapshot){stats=drawZoomPreviewSnapshot()}else if(deferredBoardPreview){ctx.fillStyle='#0b0f14';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.drawImage(deferredBoardPreview.canvas,0,0);stats=deferredBoardPreview.stats}else if(boardCache&&boardCache.signature===sig){ctx.drawImage(boardCache.canvas,0,0);stats=boardCache.stats}else{stats=renderBoardCache(drawLayers,quality,sig);ctx.drawImage(boardCache.canvas,0,0)}if(!zoomPreviewSnapshot&&quality==='full')maybeCaptureZoomCoverageSnapshot(drawLayers,sig);drawCanvasOverlays();qs('#sz').textContent=Math.round(scale*100)+'%';const sd=qs('#sdraw');if(sd)sd.textContent=`${stats.drawn.toLocaleString('tr-TR')}/${stats.total.toLocaleString('tr-TR')} ${stats.renderer||'Canvas'}${quality==='fast'?' fast':''}`;if(!zoomPreviewSnapshot&&!progressiveRefineJob&&quality==='full'&&boardCache&&!boardCache.deferredWorkerPreview){if(persistentFinal){syncPersistentResidentFinalAfterDraw()}else if(residentPresentation.active)commitResidentPresentationAfterDraw();else scheduleResidentPresentationPrewarm(boardCache)}
}
// Transient alignment presentation; no visibility or geometry writes.
function sourceAlignment521(){return window.ArdenixTransformUI511?.alignment?.()||null;}
function boardSignature(drawLayers,quality){if(!project)return `empty|${canvas.width}x${canvas.height}|${grid}|${quality}|${webglEnabled?1:0}`;const layerSig=drawLayers.map(l=>`${l.id}:${l.visible?1:0}:${l.color}:${Math.round((l.opacity??1)*1000)}:${l.objects?.length||0}:r${Number(l.geometryRevision)||0}`).join('|');return [canvas.width,canvas.height,scale.toFixed(5),offX.toFixed(2),offY.toFixed(2),grid?1:0,blend?1:0,manualOverlayState?`${manualOverlayState.primaryId}>${manualOverlayState.targetId}:${sourceAlignment521()?.showId||'both'}`:'-',quality,toolbarLayerFocus||'',onlyActive?1:0,webglEnabled?1:0,layerSig].join(';')}

function ensureManualOverlayCanvases(){
  const names=['primary','target','tint','intersection'];
  if(!manualOverlayCanvases)manualOverlayCanvases={};
  for(const name of names){let c=manualOverlayCanvases[name];if(!c)c=manualOverlayCanvases[name]=document.createElement('canvas');if(c.width!==canvas.width)c.width=canvas.width;if(c.height!==canvas.height)c.height=canvas.height}
  return manualOverlayCanvases;
}
function invalidateSourceOverlayPresentation52(){
  cancelSmoothWheelZoom(false);cancelZoomPreview();cancelProgressiveRefine();disablePersistentResidentFinal();
  deferredBoardPreview=null;boardCache=null;lastStableBoardCache=null;zoomCoverageSnapshot=null;
  residentPresentation.ready=false;residentPresentation.coverageReady=false;residentPresentation.key='';residentPresentation.visualSig='';
}
const SOURCE_OVERLAY_TILE52=256,SOURCE_OVERLAY_GUTTER52=4,SOURCE_OVERLAY_LIMIT52=160;
function sourceOverlayTile52(layers,signature,px,ix,iy){
  if(sourceOverlayOwner52!==project){sourceOverlayTiles52.clear();sourceOverlayOwner52=project;}
  const key=`${signature}|${px}|${ix}|${iy}`,cached=sourceOverlayTiles52.get(key);
  if(cached){sourceOverlayStats52.hits++;sourceOverlayTiles52.delete(key);sourceOverlayTiles52.set(key,cached);return cached;}
  sourceOverlayStats52.misses++;
  const size=SOURCE_OVERLAY_TILE52,g=SOURCE_OVERLAY_GUTTER52,world=size/px,minX=ix*world,maxY=(iy+1)*world,gm=g/px;
  const q={minX:minX-gm,minY:maxY-world-gm,maxX:minX+world+gm,maxY:maxY+gm};
  let c=null,out=null,count=0;
  for(const l of layers){
    const lb=layerBounds(l);if(!lb||!boundsIntersect(lb,q))continue;
    const v={minX:Math.max(lb.minX,q.minX),minY:Math.max(lb.minY,q.minY),maxX:Math.min(lb.maxX,q.maxX),maxY:Math.min(lb.maxY,q.maxY)},sp=l._spatial;
    const cells=sp?((v.maxX-v.minX)/sp.cell+2)*((v.maxY-v.minY)/sp.cell+2):Infinity;
    const objs=cells>Math.max(3000,l.objects.length*2)?l.objects.filter(o=>boundsIntersect(objBounds(o),v)):objectsInView(l,v);
    if(!objs.length)continue;count+=objs.length;
    if(!c){c=document.createElement('canvas');c.width=c.height=size+2*g;out=c.getContext('2d');}
    if(!sourceOverlayScratch52){sourceOverlayScratch52=document.createElement('canvas');sourceOverlayScratch52.width=sourceOverlayScratch52.height=size+2*g;}
    const sc=sourceOverlayScratch52.getContext('2d');sc.setTransform(1,0,0,1,0,0);sc.globalAlpha=1;sc.globalCompositeOperation='source-over';sc.clearRect(0,0,size+2*g,size+2*g);sc.fillStyle=sc.strokeStyle='#fff';
    drawObjectsTo(sc,objs,x=>(x-minX)*px+g,y=>(maxY-y)*px+g,px,1,'erase');
    out.drawImage(sourceOverlayScratch52,0,0);
  }
  const tile={canvas:c,count,minX,maxY,world};sourceOverlayTiles52.set(key,tile);
  while(sourceOverlayTiles52.size>SOURCE_OVERLAY_LIMIT52)sourceOverlayTiles52.delete(sourceOverlayTiles52.keys().next().value);
  return tile;
}
function buildSourceGroupMask(target,groupId,selectedIds=null){
  const mc=target.getContext('2d');mc.setTransform(1,0,0,1,0,0);mc.globalCompositeOperation='source-over';mc.globalAlpha=1;mc.clearRect(0,0,target.width,target.height);
  const layers=(project?.layers||[]).filter(l=>l.visible&&l.sourceGroupId===groupId&&(!selectedIds||selectedIds.has(l.id))),px=tileScaleKey(),world=SOURCE_OVERLAY_TILE52/px,v=viewportBoundsMm(0),signature=JSON.stringify([groupId,...layers.map(l=>[l.id,Number(l.geometryRevision)||0,l.objects?.length||0])]);let drawn=0,total=layers.reduce((n,l)=>n+(l.objects?.length||0),0);
  for(let ix=Math.floor(v.minX/world);ix<=Math.floor(v.maxX/world);ix++)for(let iy=Math.floor(v.minY/world);iy<=Math.floor(v.maxY/world);iy++){
    const tile=sourceOverlayTile52(layers,signature,px,ix,iy);drawn+=tile.count;if(tile.canvas)mc.drawImage(tile.canvas,SOURCE_OVERLAY_GUTTER52,SOURCE_OVERLAY_GUTTER52,SOURCE_OVERLAY_TILE52,SOURCE_OVERLAY_TILE52,tx(tile.minX),ty(tile.maxY),tile.world*scale*devicePixelRatio,tile.world*scale*devicePixelRatio);
  }
  return {drawn:Math.min(drawn,total),total};
}
window.ArdenixSourceOverlay52={state:()=>({...sourceOverlayStats52,tiles:sourceOverlayTiles52.size,limit:SOURCE_OVERLAY_LIMIT52,active:!!manualOverlayState})};

function tintMaskCanvas(mask,tint,color){
  const tc=tint.getContext('2d');tc.setTransform(1,0,0,1,0,0);tc.globalCompositeOperation='source-over';tc.globalAlpha=1;tc.clearRect(0,0,tint.width,tint.height);tc.drawImage(mask,0,0);tc.globalCompositeOperation='source-in';tc.fillStyle=color;tc.fillRect(0,0,tint.width,tint.height);tc.globalCompositeOperation='source-over';
}
function renderManualSourceOverlayCache(sig){
  const started=performance.now(),st=manualOverlayState,cv=ensureManualOverlayCanvases(),align=sourceAlignment521(),showA=!align||align.showId===st.primaryId,showB=!align||align.showId===st.targetId,empty={drawn:0,total:0},filter=align?.stage==='source'?window.ArdenixTransformUI511.alignmentIds():null,a=showA?buildSourceGroupMask(cv.primary,st.primaryId,filter):empty,b=showB?buildSourceGroupMask(cv.target,st.targetId,filter):empty;
  const c=boardCache?.canvas||document.createElement('canvas');if(c.width!==canvas.width)c.width=canvas.width;if(c.height!==canvas.height)c.height=canvas.height;const bc=c.getContext('2d');bc.setTransform(1,0,0,1,0,0);bc.globalCompositeOperation='source-over';bc.globalAlpha=1;bc.clearRect(0,0,c.width,c.height);bc.fillStyle='#0b0f14';bc.fillRect(0,0,c.width,c.height);if(grid)drawGridTo(bc);
  if(showA){tintMaskCanvas(cv.primary,cv.tint,'#ff3b30');bc.drawImage(cv.tint,0,0);}
  if(showB){tintMaskCanvas(cv.target,cv.tint,'#00c853');bc.drawImage(cv.tint,0,0);}
  if(showA&&showB){const ic=cv.intersection.getContext('2d');ic.setTransform(1,0,0,1,0,0);ic.globalCompositeOperation='source-over';ic.globalAlpha=1;ic.clearRect(0,0,cv.intersection.width,cv.intersection.height);ic.drawImage(cv.primary,0,0);ic.globalCompositeOperation='destination-in';ic.drawImage(cv.target,0,0);ic.globalCompositeOperation='source-in';ic.fillStyle='#ff9800';ic.fillRect(0,0,cv.intersection.width,cv.intersection.height);ic.globalCompositeOperation='source-over';bc.drawImage(cv.intersection,0,0);}
  boardCache={signature:sig,canvas:c,stats:{drawn:a.drawn+b.drawn,total:a.total+b.total,renderer:align?'Kaynak hizalama · '+align.stage:'Source Overlay · Cached'}};sourceOverlayStats52.draws++;sourceOverlayStats52.lastMs=performance.now()-started;return boardCache.stats;
}

function detectHardwareProfile(){
  const logical=Math.max(1,Number(navigator.hardwareConcurrency)||4),memory=Number(navigator.deviceMemory)||0,c=document.createElement('canvas');let gl=null,maxTexture=0,renderer='';
  try{gl=c.getContext('webgl2',{alpha:true,antialias:true,preserveDrawingBuffer:true,powerPreference:'high-performance'});if(gl){maxTexture=Number(gl.getParameter(gl.MAX_TEXTURE_SIZE))||0;const ext=gl.getExtension('WEBGL_debug_renderer_info');if(ext)renderer=String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)||'')}}catch(_){}
  const webgl2=!!gl,strongDiscrete=/RTX|RX\s*[5-9]\d{2,3}|Radeon\s+RX|Arc\s+A/i.test(renderer);
  const tier=webgl2&&logical>=10&&(strongDiscrete||memory>=8||!memory)?'high':webgl2&&logical>=6?'medium':'compat';
  // Browser deviceMemory is intentionally coarse/capped on some systems; a
  // detected discrete RTX/RX/Arc GPU plus 10+ logical cores is a stronger
  // signal than the coarse memory hint for local CAM scheduling.
  const suggestedWorkers=Math.max(1,Math.min(tier==='high'?8:tier==='medium'?6:3,Math.max(1,logical-3)));
  return {logicalCores:logical,deviceMemoryGB:memory||null,webgl2,maxTextureSize:maxTexture,gpuRenderer:renderer||null,tier,suggestedWorkers};
}
window.ArdenixHardware={state:()=>({...hardwareProfile,gpuVector:window.ArdenixGpuVector?.state?.()||null})};
function gpuVectorProjectKey(){return project?`${project.projectId||''}|${project.summary?.objectCount||0}|`+(project.layers||[]).map(l=>`${l.id}:r${Number(l.geometryRevision)||0}:n${l.objects?.length||0}`).join('|'):''}
function gpuVectorDispose(){const st=gpuVectorState;if(st.gl){for(const e of st.layers.values()){for(const b of [e.lineBuffer,e.shapeBuffer])try{if(b)st.gl.deleteBuffer(b)}catch(_){}}}st.layers.clear();st.projectKey='';st.bytes=0;st.buildMs=0;st.drawMs=0}
function gpuVectorStatePublic(){return {supported:!!hardwareProfile.webgl2,initialized:gpuVectorState.ok===true,activeProject:gpuVectorState.projectKey,layerBuffers:gpuVectorState.layers.size,bytes:gpuVectorState.bytes,buildMs:gpuVectorState.buildMs,drawMs:gpuVectorState.drawMs,draws:gpuVectorState.draws,lastError:gpuVectorState.lastError,hardware:hardwareProfile}}
window.ArdenixGpuVector={state:gpuVectorStatePublic,clear:()=>{gpuVectorDispose();return gpuVectorStatePublic()}};
function gpuCompileProgram(gl,vsSrc,fsSrc){const vs=compileShader(gl,gl.VERTEX_SHADER,vsSrc),fs=compileShader(gl,gl.FRAGMENT_SHADER,fsSrc);if(!vs||!fs)return null;const p=gl.createProgram();gl.attachShader(p,vs);gl.attachShader(p,fs);gl.linkProgram(p);if(!gl.getProgramParameter(p,gl.LINK_STATUS)){gpuVectorState.lastError=gl.getProgramInfoLog(p)||'gpu-vector-link';return null}return p}
function getGpuVectorState(){
  if(gpuVectorState.ok)return gpuVectorState;if(gpuVectorState.ok===false)return null;
  const c=document.createElement('canvas');let gl=null;try{gl=c.getContext('webgl2',{alpha:true,antialias:true,preserveDrawingBuffer:true,premultipliedAlpha:true,powerPreference:'high-performance'})}catch(_){}if(!gl){gpuVectorState.ok=false;gpuVectorState.lastError='webgl2-unavailable';return null}
  const lineVs=`#version 300 es\nprecision highp float;in vec2 a_corner;in vec4 i_p;in vec2 i_wc;uniform vec2 u_resolution;uniform vec2 u_offset;uniform float u_scale;out vec2 v_local;flat out float v_halfLen;flat out float v_halfW;flat out float v_cap;void main(){vec2 d=i_p.zw-i_p.xy;float len=max(length(d),1e-8);vec2 dir=d/len;vec2 n=vec2(-dir.y,dir.x);float hw=max(i_wc.x*.5,1e-7);float ext=i_wc.y>.5?hw:0.0;float lx=a_corner.x*(len*.5+ext);float ly=a_corner.y*hw;vec2 world=(i_p.xy+i_p.zw)*.5+dir*lx+n*ly;vec2 px=vec2(world.x*u_scale+u_offset.x,-world.y*u_scale+u_offset.y);vec2 clip=vec2(px.x/u_resolution.x*2.0-1.0,1.0-px.y/u_resolution.y*2.0);gl_Position=vec4(clip,0,1);v_local=vec2(lx,ly);v_halfLen=len*.5;v_halfW=hw;v_cap=i_wc.y;}`;
  const lineFs=`#version 300 es\nprecision highp float;uniform vec4 u_color;in vec2 v_local;flat in float v_halfLen;flat in float v_halfW;flat in float v_cap;out vec4 outColor;void main(){float dist;if(v_cap>.5){vec2 q=vec2(max(abs(v_local.x)-v_halfLen,0.0),abs(v_local.y));dist=length(q)-v_halfW;}else{dist=max(abs(v_local.x)-v_halfLen,abs(v_local.y)-v_halfW);}float aa=max(fwidth(dist),1e-6);float a=1.0-smoothstep(-aa,aa,dist);if(a<=0.0)discard;outColor=vec4(u_color.rgb,u_color.a*a);}`;
  const shapeVs=`#version 300 es\nprecision highp float;in vec2 a_corner;in vec4 i_box;in float i_type;uniform vec2 u_resolution;uniform vec2 u_offset;uniform float u_scale;out vec2 v_uv;flat out float v_type;void main(){vec2 world=i_box.xy+a_corner*i_box.zw;vec2 px=vec2(world.x*u_scale+u_offset.x,-world.y*u_scale+u_offset.y);vec2 clip=vec2(px.x/u_resolution.x*2.0-1.0,1.0-px.y/u_resolution.y*2.0);gl_Position=vec4(clip,0,1);v_uv=a_corner;v_type=i_type;}`;
  const shapeFs=`#version 300 es\nprecision highp float;uniform vec4 u_color;in vec2 v_uv;flat in float v_type;out vec4 outColor;void main(){float a=1.0;if(v_type>.5){float d=length(v_uv)-1.0;float aa=max(fwidth(d),1e-5);a=1.0-smoothstep(-aa,aa,d);if(a<=0.0)discard;}outColor=vec4(u_color.rgb,u_color.a*a);}`;
  const lp=gpuCompileProgram(gl,lineVs,lineFs),sp=gpuCompileProgram(gl,shapeVs,shapeFs);if(!lp||!sp){gpuVectorState.ok=false;return null}
  const quad=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,quad);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,1,-1,1,1,-1,-1,1,1,-1,1]),gl.STATIC_DRAW);
  const setup=(p)=>({program:p,corner:gl.getAttribLocation(p,'a_corner'),resolution:gl.getUniformLocation(p,'u_resolution'),offset:gl.getUniformLocation(p,'u_offset'),scale:gl.getUniformLocation(p,'u_scale'),color:gl.getUniformLocation(p,'u_color')});
  gpuVectorState={...gpuVectorState,ok:true,canvas:c,gl,programs:{line:{...setup(lp),p:gl.getAttribLocation(lp,'i_p'),wc:gl.getAttribLocation(lp,'i_wc')},shape:{...setup(sp),box:gl.getAttribLocation(sp,'i_box'),type:gl.getAttribLocation(sp,'i_type')}},quad};return gpuVectorState;
}
function gpuVectorSafeObject(o){if(!o||o.pol==='clear'||o.fillLine||o.type==='poly')return false;return o.type==='line'||o.type==='rect'||o.type==='oval'||o.type==='circle'||Number.isFinite(o.r)}
function gpuVectorSafeLayer(l){const audit=l?.meta?.audit||{};if(Number(audit.scanlineFillLines||0)||Number(audit.fillLineObjects||0)||Number(audit.solidifiedFills||0))return false;return (l.objects||[]).every(gpuVectorSafeObject)}
function canUseGpuVectorBoard(drawLayers){if(projectHasClientGeometryEdits()&&heavyBoardForDeferredRender())return false;if(!webglEnabled||blend||manualOverlayState||compareOverlaySession?.active||!drawLayers?.length||!hardwareProfile.webgl2)return false;let n=0;for(const l of drawLayers){if(!gpuVectorSafeLayer(l))return false;n+=l.objects?.length||0}return n>=1500&&!!getGpuVectorState()}
function gpuVectorBuildLayer(l){const st=getGpuVectorState();if(!st)return null;const key=`${l.id}:r${Number(l.geometryRevision)||0}:n${l.objects?.length||0}`;const old=st.layers.get(l.id);if(old?.key===key)return old;if(old){for(const b of [old.lineBuffer,old.shapeBuffer])try{if(b)st.gl.deleteBuffer(b)}catch(_){}}
  const t0=performance.now(),objs=l.objects||[];let nl=0,ns=0;for(const o of objs){if(o.type==='line')nl++;else ns++}const lineData=new Float32Array(nl*6),shapeData=new Float32Array(ns*5);let li=0,si=0;
  for(const o of objs){if(o.type==='line'){lineData[li++]=Number(o.x1)||0;lineData[li++]=Number(o.y1)||0;lineData[li++]=Number(o.x2)||0;lineData[li++]=Number(o.y2)||0;lineData[li++]=Math.max(1e-7,Number(o.w)||0.001);lineData[li++]=(o.cap||'round')==='butt'?0:1;continue}let cx=0,cy=0,hx=0,hy=0,type=1;if(o.type==='rect'){cx=(Number(o.x)||0)+(Number(o.w)||0)/2;cy=(Number(o.y)||0)+(Number(o.h)||0)/2;hx=Math.abs(Number(o.w)||0)/2;hy=Math.abs(Number(o.h)||0)/2;type=0}else if(o.type==='oval'){cx=Number(o.x)||0;cy=Number(o.y)||0;hx=Math.abs(Number(o.w)||0)/2;hy=Math.abs(Number(o.h)||0)/2}else{cx=Number(o.x)||0;cy=Number(o.y)||0;const r=Math.abs(Number(o.r)||0.05);hx=r;hy=r}shapeData[si++]=cx;shapeData[si++]=cy;shapeData[si++]=Math.max(1e-7,hx);shapeData[si++]=Math.max(1e-7,hy);shapeData[si++]=type}
  const gl=st.gl,lineBuffer=nl?gl.createBuffer():null,shapeBuffer=ns?gl.createBuffer():null;if(lineBuffer){gl.bindBuffer(gl.ARRAY_BUFFER,lineBuffer);gl.bufferData(gl.ARRAY_BUFFER,lineData,gl.STATIC_DRAW)}if(shapeBuffer){gl.bindBuffer(gl.ARRAY_BUFFER,shapeBuffer);gl.bufferData(gl.ARRAY_BUFFER,shapeData,gl.STATIC_DRAW)}const e={key,lineBuffer,shapeBuffer,lineCount:nl,shapeCount:ns,bytes:lineData.byteLength+shapeData.byteLength,objects:objs.length};st.layers.set(l.id,e);st.bytes=[...st.layers.values()].reduce((n,x)=>n+(x.bytes||0),0);st.buildMs+=performance.now()-t0;return e;
}
function gpuVectorBindCommon(st,p){const gl=st.gl;gl.useProgram(p.program);gl.bindBuffer(gl.ARRAY_BUFFER,st.quad);gl.enableVertexAttribArray(p.corner);gl.vertexAttribPointer(p.corner,2,gl.FLOAT,false,0,0);gl.vertexAttribDivisor(p.corner,0);gl.uniform2f(p.resolution,st.canvas.width,st.canvas.height);gl.uniform2f(p.offset,offX*devicePixelRatio,offY*devicePixelRatio);gl.uniform1f(p.scale,scale*devicePixelRatio)}
function gpuVectorDrawLayer(st,l,e){const gl=st.gl,rgba=hexToRgba(l.color,l.opacity??1);if(e.lineCount&&e.lineBuffer){const p=st.programs.line;gpuVectorBindCommon(st,p);gl.uniform4f(p.color,rgba[0],rgba[1],rgba[2],rgba[3]);gl.bindBuffer(gl.ARRAY_BUFFER,e.lineBuffer);gl.enableVertexAttribArray(p.p);gl.vertexAttribPointer(p.p,4,gl.FLOAT,false,24,0);gl.vertexAttribDivisor(p.p,1);gl.enableVertexAttribArray(p.wc);gl.vertexAttribPointer(p.wc,2,gl.FLOAT,false,24,16);gl.vertexAttribDivisor(p.wc,1);gl.drawArraysInstanced(gl.TRIANGLES,0,6,e.lineCount);gl.vertexAttribDivisor(p.p,0);gl.vertexAttribDivisor(p.wc,0)}if(e.shapeCount&&e.shapeBuffer){const p=st.programs.shape;gpuVectorBindCommon(st,p);gl.uniform4f(p.color,rgba[0],rgba[1],rgba[2],rgba[3]);gl.bindBuffer(gl.ARRAY_BUFFER,e.shapeBuffer);gl.enableVertexAttribArray(p.box);gl.vertexAttribPointer(p.box,4,gl.FLOAT,false,20,0);gl.vertexAttribDivisor(p.box,1);gl.enableVertexAttribArray(p.type);gl.vertexAttribPointer(p.type,1,gl.FLOAT,false,20,16);gl.vertexAttribDivisor(p.type,1);gl.drawArraysInstanced(gl.TRIANGLES,0,6,e.shapeCount);gl.vertexAttribDivisor(p.box,0);gl.vertexAttribDivisor(p.type,0)}}
function renderBoardCacheGpuVector(drawLayers,sig){const st=getGpuVectorState();if(!st)return renderBoardCacheCanvas(drawLayers,'full',sig);const pk=gpuVectorProjectKey();if(st.projectKey&&st.projectKey!==pk)gpuVectorDispose();st.projectKey=pk;if(st.canvas.width!==canvas.width)st.canvas.width=canvas.width;if(st.canvas.height!==canvas.height)st.canvas.height=canvas.height;const gl=st.gl,t0=performance.now();gl.viewport(0,0,st.canvas.width,st.canvas.height);gl.disable(gl.DEPTH_TEST);gl.enable(gl.BLEND);gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);gl.clearColor(0,0,0,0);gl.clear(gl.COLOR_BUFFER_BIT);let total=0;for(const l of drawLayers){const e=gpuVectorBuildLayer(l);if(!e)return renderBoardCacheCanvas(drawLayers,'full',sig);total+=e.objects;gpuVectorDrawLayer(st,l,e)}gl.bindVertexArray(null);const c=boardCache?.canvas||document.createElement('canvas');if(c.width!==canvas.width)c.width=canvas.width;if(c.height!==canvas.height)c.height=canvas.height;const bc=c.getContext('2d');bc.setTransform(1,0,0,1,0,0);bc.globalCompositeOperation='source-over';bc.globalAlpha=1;bc.clearRect(0,0,c.width,c.height);bc.fillStyle='#0b0f14';bc.fillRect(0,0,c.width,c.height);if(grid)drawGridTo(bc);bc.drawImage(st.canvas,0,0);st.drawMs=performance.now()-t0;st.draws++;boardCache={signature:sig,canvas:c,stats:{drawn:total,total,renderer:'GPU Vector · Persistent'}};if(benchMetrics){benchMetrics.renderers['GPU Vector · Persistent']=(benchMetrics.renderers['GPU Vector · Persistent']||0)+1}return boardCache.stats}
function renderBoardCache(drawLayers,quality,sig){if(manualOverlayState?.targetId)return renderManualSourceOverlayCache(sig);if(canUseGpuVectorBoard(drawLayers))return renderBoardCacheGpuVector(drawLayers,sig);return webglEnabled&&canUseWebGLBoard(drawLayers)?renderBoardCacheWebGL(drawLayers,quality,sig):renderBoardCacheCanvas(drawLayers,quality,sig)}
function renderBoardCacheCanvas(drawLayers,quality,sig){return renderBoardCacheCanvasTiles(drawLayers,sig)}
const TILE_PX=64,TILE_GUTTER_PX=4,MAX_TILE_CACHE=384,MAX_BOARD_TILE_CACHE=960,MAX_GL_TEXTURE_CACHE=384;
// V10.4.11 — MixerControl main-thread cache-thrash fix.
// A HiDPI viewport can need ~1800+ board tiles while the idle LRU limit is 960.
// Keep the exact viewport set resident until the worker-produced atomic frame has
// been composed. This preserves visual quality and avoids synchronous tile rebuilds.
let boardCompositePinnedKeys=new Set(),boardCompositePinReleasePending=false,boardCompositeAdaptiveLimit=MAX_BOARD_TILE_CACHE;
const boardCompositeCacheDiag={pinSets:0,pinReleases:0,pinnedTiles:0,adaptiveLimit:MAX_BOARD_TILE_CACHE,peakCache:0,evictions:0,pinnedEvictionSkips:0,mainThreadBuilds:0,asyncDeferrals:0,preventedMainThreadBuilds:0,lastDeferredMissing:0,worstDeferredMissing:0,lastMosaicTiles:0,lastMosaicWorkerTiles:0,lastMosaicFallbackTiles:0,lastMosaicMs:0,worstMosaicMs:0};
function boardCompositeCacheLimit(){return Math.max(MAX_BOARD_TILE_CACHE,boardCompositeAdaptiveLimit||0,boardCompositePinnedKeys.size+96)}
function pinBoardCompositeViewport(drawLayers,px,tr){
  const pins=new Set();
  for(let ix=tr.x0;ix<=tr.x1;ix++)for(let iy=tr.y0;iy<=tr.y1;iy++)pins.add(boardCompositeTileKey(drawLayers,px,ix,iy));
  boardCompositePinnedKeys=pins;boardCompositeAdaptiveLimit=Math.max(MAX_BOARD_TILE_CACHE,pins.size+96);boardCompositePinReleasePending=false;
  boardCompositeCacheDiag.pinSets++;boardCompositeCacheDiag.pinnedTiles=pins.size;boardCompositeCacheDiag.adaptiveLimit=boardCompositeAdaptiveLimit;boardCompositeCacheDiag.peakCache=Math.max(boardCompositeCacheDiag.peakCache,boardCompositeTileCache.size);
  return pins.size;
}
function releaseBoardCompositeViewportPins(trim=true){
  if(boardCompositePinnedKeys.size||boardCompositePinReleasePending)boardCompositeCacheDiag.pinReleases++;
  boardCompositePinnedKeys=new Set();boardCompositePinReleasePending=false;boardCompositeAdaptiveLimit=MAX_BOARD_TILE_CACHE;boardCompositeCacheDiag.pinnedTiles=0;boardCompositeCacheDiag.adaptiveLimit=MAX_BOARD_TILE_CACHE;
  if(trim)trimBoardCompositeTileCache();
}

function computedTileScaleKey(){const target=Math.max(.02,scale*devicePixelRatio),step=1.35;return Math.max(.02,Math.pow(step,Math.round(Math.log(target)/Math.log(step))))}
function tileScaleKey(){return zoomPreviewTilePx||computedTileScaleKey()}
function zoomVisualSignature(drawLayers=project?visibleLayersForDraw():[]){if(!project)return '';return `${project.projectId||''}|${grid?1:0}|${blend?1:0}|${manualOverlayState?'overlay':'normal'}|${toolbarLayerFocus||''}|${onlyActive?1:0}|`+drawLayers.map(l=>`${l.id}:${l.visible?1:0}:${l.color}:${Math.round((l.opacity??1)*1000)}:r${Number(l.geometryRevision)||0}`).join('|')}
function boardFullyInsideViewport(){const b=project?.summary?.fitBounds||project?.summary?.boardBounds||project?.summary?.bounds||project?.summary?.dataBounds;if(!b)return false;const x0=Math.min(tx(b.minX),tx(b.maxX)),x1=Math.max(tx(b.minX),tx(b.maxX)),y0=Math.min(ty(b.minY),ty(b.maxY)),y1=Math.max(ty(b.minY),ty(b.maxY)),pad=Math.max(2,12*devicePixelRatio);return x0>=-pad&&y0>=-pad&&x1<=canvas.width+pad&&y1<=canvas.height+pad}
function maybeCaptureZoomCoverageSnapshot(drawLayers,sig){if(!project||zoomPreviewSnapshot||progressiveRefineJob||deferredBoardPreview||!boardCache||boardCache.deferredWorkerPreview||boardCache.signature!==sig||!boardFullyInsideViewport())return;const visualSig=zoomVisualSignature(drawLayers);if(zoomCoverageSnapshot&&zoomCoverageSnapshot.visualSig===visualSig&&zoomCoverageSnapshot.scale<=scale*1.001)return;const src=boardCache.canvas;if(!src)return;const zeroCopy=RESIDENT_PRESENTATION_ENABLED&&heavyBoardForDeferredRender();let c=src;if(!zeroCopy){c=document.createElement('canvas');c.width=src.width;c.height=src.height;c.getContext('2d').drawImage(src,0,0)}zoomCoverageSnapshot={canvas:c,scale,offX,offY,visualSig,stats:boardCache.stats||{drawn:0,total:0,renderer:'Composite Mosaic'},zeroCopy}}
function drawWorldSnapshot(snap){if(!snap?.canvas)return;const s=scale/Math.max(1e-9,snap.scale),dx=(offX-snap.offX*s)*devicePixelRatio,dy=(offY-snap.offY*s)*devicePixelRatio;ctx.setTransform(s,0,0,s,dx,dy);ctx.drawImage(snap.canvas,0,0);ctx.setTransform(1,0,0,1,0,0)}
function interactionOverlayEligible(){return DOM_INTERACTION_COMPOSITOR_ENABLED&&!!(zoomPreviewSnapshot?.canvas&&zoomPreviewMode==='snapshot'&&!manualOverlayState&&!compareOverlaySession?.active)}
function styleInteractionCanvas(node,z){if(!node)return;node.style.position='absolute';node.style.left='0';node.style.top='0';node.style.width='100%';node.style.height='100%';node.style.margin='0';node.style.pointerEvents='none';node.style.transformOrigin='0 0';node.style.willChange='transform';node.style.zIndex=String(z);node.style.background='#0b0f14'}
function ensureInteractionOverlay(){
  if(interactionOverlay||!interactionOverlayEligible())return !!interactionOverlay;
  const wrap=canvas.parentElement,snap=zoomPreviewSnapshot;if(!wrap||!snap?.canvas||snap.canvas===canvas)return false;
  const host=document.createElement('div');host.className='ardenixInteractionSurface';host.style.position='absolute';host.style.inset='0';host.style.overflow='hidden';host.style.pointerEvents='none';host.style.zIndex='2';host.style.background='#0b0f14';host.style.contain='strict';
  const nodes=[];const coverage=zoomCoverageSnapshot;if(coverage?.canvas&&coverage.canvas!==snap.canvas&&coverage.visualSig===snap.visualSig){styleInteractionCanvas(coverage.canvas,1);host.appendChild(coverage.canvas);nodes.push({node:coverage.canvas,snap:coverage})}
  styleInteractionCanvas(snap.canvas,2);host.appendChild(snap.canvas);nodes.push({node:snap.canvas,snap});wrap.appendChild(host);interactionOverlay={host,nodes};interactionOverlayStats.starts++;updateInteractionOverlayNow();return true
}
function updateInteractionOverlayNow(){
  refreshUserOriginMarker();
  if(!interactionOverlay)return false;for(const item of interactionOverlay.nodes){const sp=item.snap,s=scale/Math.max(1e-9,sp.scale),dx=offX-sp.offX*s,dy=offY-sp.offY*s;item.node.style.transform=`translate3d(${dx.toFixed(3)}px,${dy.toFixed(3)}px,0) scale(${s.toFixed(7)})`}
  const z=qs('#sz');if(z)z.textContent=Math.round(scale*100)+'%';interactionOverlayStats.frames++;return true
}
function scheduleInteractionOverlayUpdate(){if(!interactionOverlay)return false;if(interactionOverlayRaf)return true;interactionOverlayRaf=requestTrackedPresentationRaf('interaction-overlay',()=>{interactionOverlayRaf=0;updateInteractionOverlayNow()});return true}
function releaseInteractionOverlay(){
  if(interactionOverlayRaf)cancelTrackedPresentationRaf(interactionOverlayRaf,'interaction-overlay','release');interactionOverlayRaf=0;const ov=interactionOverlay;interactionOverlay=null;if(!ov)return;
  for(const item of ov.nodes||[]){try{item.node.remove()}catch(_){}item.node.style.cssText=''}try{ov.host.remove()}catch(_){}
}

function cancelGestureHandoffFinalize(reason=''){
  if(!gestureHandoffFinalizeTimer)return false;
  clearTimeout(gestureHandoffFinalizeTimer);gestureHandoffFinalizeTimer=0;gestureHandoffStats.finalizeCancels++;
  stallMark('gesture-finalize-cancel',{reason,scale:stallRound(scale,5)});return true;
}
function armGestureHandoffFinalize(){
  cancelGestureHandoffFinalize('rearm');gestureHandoffStats.finalizeArms++;
  stallMark('gesture-finalize-arm',{delayMs:PAN_GESTURE_HANDOFF_GRACE_MS,scale:stallRound(scale,5)});
  gestureHandoffFinalizeTimer=setTimeout(()=>{
    gestureHandoffFinalizeTimer=0;
    if(dragging||panPreviewActive||smoothWheelRaf||smoothWheelAnchor){armGestureHandoffFinalize();return}
    gestureHandoffStats.finalizeFires++;stallMark('gesture-finalize-fire',{scale:stallRound(scale,5)});
    zoomPreviewTilePx=null;
    if(zoomPreviewSnapshot)scheduleProgressiveRefine(true,0);
    zoomPreviewMode=null;
  },PAN_GESTURE_HANDOFF_GRACE_MS);
}
function captureZoomPreviewSnapshot(){if(zoomPreviewSnapshot)return;const cached=deferredBoardPreview||boardCache||lastStableBoardCache,src=cached?.canvas||canvas;if(!src?.width||!src?.height)return;const view=cached?.view||{scale,offX,offY};
  // V10.4.38: Worker completion can invalidate boardCache and queue its final draw
  // immediately before the next gesture. The visible main canvas is the authoritative
  // fallback in that narrow window. The pending final draw is suppressed first, so this
  // zero-copy surface stays immutable until WebGL has staged it for the gesture.
  zoomPreviewSnapshot={canvas:src,scale:Number(view.scale)||scale,offX:Number.isFinite(view.offX)?view.offX:offX,offY:Number.isFinite(view.offY)?view.offY:offY,visualSig:zoomVisualSignature(),stats:cached?.stats||{drawn:0,total:0,renderer:'Visible Canvas Snapshot'},zeroCopy:true}}
function drawZoomPreviewSnapshot(){
  const snap=zoomPreviewSnapshot,s=scale/Math.max(1e-9,snap.scale);
  ctx.setTransform(1,0,0,1,0,0);ctx.fillStyle='#0b0f14';ctx.fillRect(0,0,canvas.width,canvas.height);
  // Zooming out reveals world-space area that did not exist in the current viewport snapshot.
  // Keep the last full-board/fit snapshot behind it so newly revealed board areas never flash black.
  const coverage=zoomCoverageSnapshot;if(s<0.999&&coverage?.visualSig===snap.visualSig&&coverage.scale<snap.scale*0.999)drawWorldSnapshot(coverage);
  drawWorldSnapshot(snap);
  // Worker refine batches progressively replace the scaled snapshot. The worker
  // mosaic is drawn once (not tile-by-tile) so the seamless-tile fix remains intact.
  const job=progressiveRefineJob;
  if(job?.mode==='worker'&&job.previewMosaic&&job.previewCount>0&&job.tr){
    const tr=job.tr,minX=tr.baseX+tr.x0*tr.world,maxY=tr.baseY+(tr.y1+1)*tr.world,dw=(tr.x1-tr.x0+1)*tr.world*scale*devicePixelRatio,dh=(tr.y1-tr.y0+1)*tr.world*scale*devicePixelRatio;
    ctx.save();ctx.globalCompositeOperation='source-over';ctx.globalAlpha=1;ctx.imageSmoothingEnabled=true;ctx.imageSmoothingQuality='high';ctx.drawImage(job.previewMosaic,0,0,job.previewMosaic.width,job.previewMosaic.height,tx(minX),ty(maxY),dw,dh);ctx.restore();
    return {...snap.stats,renderer:`Preview · Worker ${job.previewCount}/${job.tasks.length}`};
  }
  return {...snap.stats,renderer:'Preview'};
}
function visibleObjectCountForWheel(){return project?visibleLayersForDraw().reduce((s,l)=>s+(l.objectCount||l.objects?.length||0),0):0}
function visibleTileCountForWheel(){if(!project)return 0;const tr=tileRangeForView(computedTileScaleKey()),cols=Math.max(0,tr.x1-tr.x0+1),rows=Math.max(0,tr.y1-tr.y0+1);return cols*rows*visibleLayersForDraw().length}
function shouldUseSnapshotZoomPreview(){const objects=visibleObjectCountForWheel(),tiles=visibleTileCountForWheel();return !blend&&(objects>30000||tiles>120||(lastRefineWorstMs>20&&(objects>8000||tiles>40)))}
function cancelZoomPreview(){cancelGestureHandoffFinalize('cancel-zoom-preview');if(zoomPreviewTimer)clearTimeout(zoomPreviewTimer);zoomPreviewTimer=null;zoomFinalizeBlockedByPan=false;panWheelOverlapActive=false;if(interactionCanvasRaf)cancelTrackedPresentationRaf(interactionCanvasRaf,'interaction-canvas','cancel-zoom-preview');interactionCanvasRaf=0;zoomPreviewTilePx=null;zoomPreviewSnapshot=null;zoomPreviewMode=null;releaseInteractionOverlay();abortResidentPresentation()}
function finalizeZoomPreviewAfterQuiet(delayMs=ZOOM_FINALIZE_QUIET_MS){
  if(zoomPreviewTimer)clearTimeout(zoomPreviewTimer);
  const armAt=Math.max(0,Number(delayMs)||0);
  zoomPreviewTimer=setTimeout(()=>{
    zoomPreviewTimer=null;
    const idleMs=smoothWheelStats.lastEventAt?Math.max(0,performance.now()-smoothWheelStats.lastEventAt):armAt;
    // Never begin worker refine / final canvas presentation while the wheel camera
    // is still moving or before the requested quiet window has actually elapsed.
    if(smoothWheelRaf||smoothWheelAnchor||idleMs+1<armAt){
      smoothWheelStats.quietFinalizeDeferrals++;
      finalizeZoomPreviewAfterQuiet(Math.max(16,armAt-idleMs));
      return;
    }
    // V10.4.29: a wheel gesture can begin before middle-button pan is released.
    // Never launch worker refine while pointer pan still owns live camera motion.
    if(dragging||panPreviewActive){
      zoomFinalizeBlockedByPan=true;gestureHandoffStats.zoomFinalizeBlockedByPan++;
      stallMark('zoom-finalize-blocked-by-pan',{idleMs:stallRound(idleMs),scale:stallRound(scale,5)});
      return;
    }
    zoomFinalizeBlockedByPan=false;smoothWheelStats.quietFinalizes++;stallMark('quiet-finalize',{idleMs:stallRound(idleMs),scale:stallRound(scale,5)});
    endZoomPreview(true);
  },armAt);
}
function beginZoomPreview(delay=null){
  if(window.ArdenixRendererV2?.canPresent?.(project)){zoomPreviewMode=null;return}
  const graceHandoff=!!gestureHandoffFinalizeTimer&&!!zoomPreviewSnapshot&&!!residentPresentation.active;
  const activePanHandoff=!!(dragging&&panPreviewActive&&zoomPreviewSnapshot&&residentPresentation.active);
  const firstActiveOverlap=activePanHandoff&&!panWheelOverlapActive;
  if(graceHandoff||firstActiveOverlap){gestureHandoffStats.panToZoom++;gestureHandoffStats.residentReuses++;gestureHandoffStats.lastFrom='pan';gestureHandoffStats.lastTo='zoom';gestureHandoffStats.lastAt=performance.now();if(firstActiveOverlap){panWheelOverlapActive=true;gestureHandoffStats.activePanWheelStarts++;}stallMark('gesture-handoff',{from:'pan',to:'zoom',preservedResident:true,activePan:activePanHandoff,scale:stallRound(scale,5)})}
  cancelGestureHandoffFinalize('zoom-start');zoomFinalizeBlockedByPan=false;
  const starting=!zoomPreviewMode;if(starting){suppressPendingFinalDrawForGesture('zoom-start');cancelProgressiveRefine();zoomPreviewMode=shouldUseSnapshotZoomPreview()?'snapshot':'live'}if(zoomPreviewMode==='snapshot'){captureZoomPreviewSnapshot();if(!beginResidentPresentation(false)&&DOM_INTERACTION_COMPOSITOR_ENABLED)ensureInteractionOverlay()}if(!zoomPreviewTilePx)zoomPreviewTilePx=computedTileScaleKey();finalizeZoomPreviewAfterQuiet(delay??(zoomPreviewMode==='snapshot'?ZOOM_FINALIZE_QUIET_MS:90))
}
function endZoomPreview(redraw=true){if(zoomPreviewTimer)clearTimeout(zoomPreviewTimer);zoomPreviewTimer=null;if(zoomPreviewTilePx||zoomPreviewSnapshot){zoomPreviewTilePx=null;scheduleProgressiveRefine(redraw)}zoomPreviewMode=null}
function cancelSmoothWheelZoom(finalize=false){
  if(smoothWheelRaf)cancelTrackedPresentationRaf(smoothWheelRaf,'smooth-wheel','cancel-smooth-wheel');smoothWheelRaf=0;smoothWheelTargetScale=null;smoothWheelAnchor=null;smoothWheelLastFrame=0;
  if(finalize&&zoomPreviewSnapshot)endZoomPreview(true);
}
function smoothWheelTick(now){
  smoothWheelRaf=0;
  if(!smoothWheelAnchor||!Number.isFinite(smoothWheelTargetScale))return;
  const gap=smoothWheelLastFrame?Math.max(0,now-smoothWheelLastFrame):16.67;smoothWheelLastFrame=now;smoothWheelStats.frames++;smoothWheelStats.worstGapMs=Math.max(smoothWheelStats.worstGapMs,gap);smoothWheelStats.gestureWorstGapMs=Math.max(smoothWheelStats.gestureWorstGapMs,gap);
  // V10.4.9: keep the soft 30 ms camera response while wheel input is still arriving,
  // then accelerate only after a short quiet window. V10.4.8 waited for the same
  // asymptotic curve to converge all the way to the target, which produced the
  // measured ~150-185 ms finalize lag on MixerControl. The settle boost preserves
  // continuous-wheel smoothness but collapses the tail to roughly 70-90 ms.
  const idleMs=smoothWheelStats.lastEventAt?Math.max(0,now-smoothWheelStats.lastEventAt):0,settling=idleMs>=40,tauMs=settling?11:30,finishEpsilon=settling?0.0025:0.0012;
  if(settling)smoothWheelStats.settleBoosts++;
  const target=Math.max(1e-7,smoothWheelTargetScale),cur=Math.max(1e-7,scale),alpha=1-Math.exp(-Math.min(40,gap)/tauMs),next=Math.exp(Math.log(cur)+(Math.log(target)-Math.log(cur))*alpha),a=smoothWheelAnchor;
  const presentFrame=()=>window.ArdenixRendererV2?.canPresent?.(project)?(requestDraw(),true):updateResidentPresentationNow()||updateInteractionOverlayNow();
  setScaleAnchored(next,a.x,a.y,{x:a.worldX,y:a.worldY});if(!presentFrame()){if(RESIDENT_PRESENTATION_ENABLED&&zoomPreviewMode==='snapshot')residentPresentation.suppressedCanvasFallbacks++;else drawInteractionFrame();}
  const remaining=Math.abs(Math.log(target/Math.max(1e-7,scale)));
  if(remaining>finishEpsilon){smoothWheelRaf=requestTrackedPresentationRaf('smooth-wheel',smoothWheelTick);return}
  setScaleAnchored(target,a.x,a.y,{x:a.worldX,y:a.worldY});if(!presentFrame()){if(RESIDENT_PRESENTATION_ENABLED&&zoomPreviewMode==='snapshot')residentPresentation.suppressedCanvasFallbacks++;else drawInteractionFrame();}const doneAt=performance.now();smoothWheelStats.lastDurationMs=doneAt-a.startedAt;smoothWheelStats.lastFinalizeLagMs=smoothWheelStats.lastEventAt?Math.max(0,doneAt-smoothWheelStats.lastEventAt):0;smoothWheelStats.lastGestureWorstGapMs=smoothWheelStats.gestureWorstGapMs;smoothWheelTargetScale=null;smoothWheelAnchor=null;smoothWheelLastFrame=0;commitViewGesture();/* V10.4.19: camera settle is presentation-only. The quiet-window timer owns final refine. */
}
function scheduleSmoothWheelPresentation(){
  if(smoothWheelRaf){residentPresentation.coalescedWheelEvents++;return true}
  smoothWheelRaf=requestTrackedPresentationRaf('smooth-wheel',smoothWheelTick);return true;
}
function queueSmoothWheelZoom(e){
  const r=canvas.getBoundingClientRect(),mx=e.clientX-r.left,my=e.clientY-r.top,world=cssToWorldPoint(mx,my),worldX=world.x,worldY=world.y,dy=Math.max(-240,Math.min(240,Number(e.deltaY)||0)),base=Number.isFinite(smoothWheelTargetScale)?smoothWheelTargetScale:scale,factor=Math.exp(-dy*0.00132);
  const eventNow=performance.now(),newGesture=!smoothWheelRaf&&!smoothWheelAnchor,activePanOverlap=!!(dragging&&panPreviewActive);if(newGesture){smoothWheelStats.gestureWorstGapMs=0;beginViewGesture()}stallMark('wheel',{direction:dy<0?'IN':dy>0?'OUT':'NONE',delta:dy,scale:stallRound(scale,5),base:stallRound(base,5),target:stallRound(base*factor,5),activePan:activePanOverlap});smoothWheelStats.events++;smoothWheelStats.lastEventDelta=dy;smoothWheelStats.lastEventAt=eventNow;refineFocusWorld={x:worldX,y:worldY};
  // A pan mousemove may already have queued a resident rAF. Once wheel zoom begins,
  // smoothWheelTick becomes the sole presentation owner for this overlap window.
  if(activePanOverlap&&residentPresentation.raf){cancelTrackedPresentationRaf(residentPresentation.raf,'resident-presentation','wheel-takes-ownership');residentPresentation.raf=0;gestureHandoffStats.cancelledPendingPanRafs++;stallMark('gesture-pan-raf-cancelled',{scale:stallRound(scale,5)})}
  beginZoomPreview(ZOOM_FINALIZE_QUIET_MS);if(newGesture)markInteractiveDraw();smoothWheelTargetScale=Math.max(1e-7,base*factor);smoothWheelAnchor={x:mx,y:my,worldX,worldY,startedAt:smoothWheelAnchor?.startedAt||eventNow};
  scheduleSmoothWheelPresentation()
}
window.ArdenixInteraction={state:()=>({version:APP_VERSION,vsyncCoalescedPresentation:true,coalescedWheelEvents:residentPresentation.coalescedWheelEvents,coalescedPanEvents:residentPresentation.coalescedPanEvents,smoothWheelActive:!!smoothWheelRaf,targetScale:smoothWheelTargetScale,currentScale:scale,events:smoothWheelStats.events,frames:smoothWheelStats.frames,worstGapMs:+smoothWheelStats.worstGapMs.toFixed(2),lastGestureWorstGapMs:+smoothWheelStats.lastGestureWorstGapMs.toFixed(2),lastDurationMs:+smoothWheelStats.lastDurationMs.toFixed(2),lastEventDelta:smoothWheelStats.lastEventDelta,lastFinalizeLagMs:+smoothWheelStats.lastFinalizeLagMs.toFixed(2),settleBoosts:smoothWheelStats.settleBoosts,quietFinalizeDeferrals:smoothWheelStats.quietFinalizeDeferrals,quietFinalizes:smoothWheelStats.quietFinalizes,zoomFinalizeQuietMs:ZOOM_FINALIZE_QUIET_MS,panGestureHandoffGraceMs:PAN_GESTURE_HANDOFF_GRACE_MS,gestureHandoffPendingFinalize:!!gestureHandoffFinalizeTimer,gestureHandoffZoomToPan:gestureHandoffStats.zoomToPan,gestureHandoffPanToZoom:gestureHandoffStats.panToZoom,gestureHandoffResidentReuses:gestureHandoffStats.residentReuses,gestureHandoffAvoidedAborts:gestureHandoffStats.avoidedAborts,gestureHandoffFinalizeArms:gestureHandoffStats.finalizeArms,gestureHandoffFinalizeCancels:gestureHandoffStats.finalizeCancels,gestureHandoffFinalizeFires:gestureHandoffStats.finalizeFires,gestureHandoffActivePanWheelStarts:gestureHandoffStats.activePanWheelStarts,gestureHandoffAnchorPanShifts:gestureHandoffStats.anchorPanShifts,gestureHandoffSuppressedPanRafs:gestureHandoffStats.suppressedPanRafs,gestureHandoffCancelledPendingPanRafs:gestureHandoffStats.cancelledPendingPanRafs,gestureHandoffPanEndDelegatedToZoom:gestureHandoffStats.panEndDelegatedToZoom,gestureHandoffZoomFinalizeBlockedByPan:gestureHandoffStats.zoomFinalizeBlockedByPan,gestureHandoffPanWheelOverlapActive:panWheelOverlapActive,gestureHandoffZoomFinalizeBlocked:zoomFinalizeBlockedByPan,gestureHandoffLast:`${gestureHandoffStats.lastFrom||'-'}>${gestureHandoffStats.lastTo||'-'}`,previewMode:zoomPreviewMode||'',snapshot:!!zoomPreviewSnapshot,poolActive:!!renderWorkerState.poolActive,compositorOverlay:!!interactionOverlay,compositorStarts:interactionOverlayStats.starts,compositorFrames:interactionOverlayStats.frames,presentationMode:residentPresentation.persistentFinal?'persistent-webgl-final':residentPresentation.active||residentPresentation.ready?(residentPresentation.mode==='webgl'?'resident-webgl-surface':'resident-css-surface'):'canvas-raf-fallback',presentationReady:!!residentPresentation.ready,presentationActive:!!residentPresentation.active,presentationPrewarms:residentPresentation.prewarms,presentationStarts:residentPresentation.starts,presentationReuses:residentPresentation.reuses,presentationFallbacks:residentPresentation.fallbacks,presentationFrames:residentPresentation.frames,presentationWidth:residentPresentation.width,presentationHeight:residentPresentation.height,presentationUpdateWorstMs:+residentPresentation.updateWorstMs.toFixed(3),presentationUpdateAvgMs:+(residentPresentation.frames?residentPresentation.updateTotalMs/residentPresentation.frames:0).toFixed(3),presentationCommits:residentPresentation.commits,presentationLastCommitMs:+residentPresentation.lastCommitMs.toFixed(3),presentationWorstCommitMs:+residentPresentation.worstCommitMs.toFixed(3),presentationEmergencyCaptures:residentPresentation.emergencyCaptures,presentationStaleViewReuses:residentPresentation.staleViewReuses,presentationSuppressedCanvasFallbacks:residentPresentation.suppressedCanvasFallbacks,presentationStaleFinalDrawSuppressions:residentPresentation.staleFinalDrawSuppressions,presentationRevealSuppressions:residentPresentation.revealSuppressions,presentationGuardActive:!!(residentPresentation.active&&residentPresentation.guard),presentationGuardActivations:residentPresentation.guardActivations,presentationGhostGuards:residentPresentation.ghostGuards,presentationGpuUploads:residentPresentation.gpuUploads,presentationGpuUploadWorstMs:+residentPresentation.gpuUploadWorstMs.toFixed(3),presentationGpuTextureAllocations:residentPresentation.gpuTextureAllocations,presentationGpuSubUploads:residentPresentation.gpuSubUploads,presentationGpuDrawWorstMs:+residentPresentation.gpuDrawWorstMs.toFixed(3),presentationGpuDrawAvgMs:+(residentPresentation.frames?residentPresentation.gpuDrawTotalMs/residentPresentation.frames:0).toFixed(3),presentationContextLosses:residentPresentation.contextLosses,presentationBarrierFrames:PRESENTATION_BARRIER_FRAMES,presentationBarrierPending:residentPresentation.barrierPending,presentationBarrierStarts:residentPresentation.barrierStarts,presentationBarrierReveals:residentPresentation.barrierReveals,presentationBarrierCancels:residentPresentation.barrierCancels,presentationBarrierForcedCompositeFrames:residentPresentation.barrierForcedCompositeFrames,presentationBarrierLastMs:+residentPresentation.barrierLastMs.toFixed(2),presentationBarrierWorstMs:+residentPresentation.barrierWorstMs.toFixed(2),presentationPersistentFinal:residentPresentation.persistentFinal,presentationMainCanvasHidden:residentPresentation.mainCanvasHidden,presentationFinalSyncs:residentPresentation.finalSyncs,presentationFinalSyncWorstMs:+residentPresentation.finalSyncWorstMs.toFixed(3),presentationFinalSyncAvgMs:+(residentPresentation.finalSyncs?residentPresentation.finalSyncTotalMs/residentPresentation.finalSyncs:0).toFixed(3),presentationAsyncFinalPending:!!residentPresentation.asyncFinalInFlight,presentationFinalTextureSwapPending:!!residentPresentation.finalTextureSwapPending,presentationFinalTextureStageUploads:residentPresentation.finalTextureStageUploads,presentationFinalTextureSwapRequests:residentPresentation.finalTextureSwapRequests,presentationFinalTextureSwaps:residentPresentation.finalTextureSwaps,presentationFinalTextureSwapDrops:residentPresentation.finalTextureSwapDrops,presentationFinalTextureSwapWorstMs:+residentPresentation.finalTextureSwapWorstMs.toFixed(3),presentationAsyncFinalRequests:residentPresentation.asyncFinalRequests,presentationAsyncFinalCoalesced:residentPresentation.asyncFinalCoalesced,presentationAsyncFinalDrops:residentPresentation.asyncFinalDrops,presentationAsyncFinalCommits:residentPresentation.asyncFinalCommits,presentationAsyncFinalCreateWorstMs:+residentPresentation.asyncFinalCreateWorstMs.toFixed(3),presentationAsyncFinalCreateAvgMs:+(residentPresentation.asyncFinalRequests?residentPresentation.asyncFinalCreateTotalMs/Math.max(1,residentPresentation.asyncFinalCommits+residentPresentation.asyncFinalDrops):0).toFixed(3),presentationBitmapRetained:!!residentPresentation.retainedBitmap,presentationBitmapDeferredReleases:residentPresentation.bitmapDeferredReleases,presentationBitmapReleaseWorstMs:+residentPresentation.bitmapReleaseWorstMs.toFixed(3),presentationBitmapReleaseAvgMs:+(residentPresentation.bitmapDeferredReleases?residentPresentation.bitmapReleaseTotalMs/residentPresentation.bitmapDeferredReleases:0).toFixed(3),presentationBackingResizes:residentPresentation.backingResizes,presentationBackingResizeSkips:residentPresentation.backingResizeSkips,presentationBackingWidth:residentPresentation.canvas?.width||0,presentationBackingHeight:residentPresentation.canvas?.height||0,presentationDrawingBufferWidth:residentPresentation.gl?.drawingBufferWidth||0,presentationDrawingBufferHeight:residentPresentation.gl?.drawingBufferHeight||0,presentationContextType:residentPresentation.contextType||'',presentationPresentPath:residentPresentation.contextPresentPath||PRESENTATION_PATH_LABEL,presentationContextRequestedDesynchronized:!!residentPresentation.contextRequestedDesynchronized,presentationContextDesynchronized:residentPresentation.contextDesynchronized,presentationContextPowerPreference:residentPresentation.contextPowerPreference||'',presentationGpuRenderer:residentPresentation.gpuRenderer||'',presentationGpuVendor:residentPresentation.gpuVendor||'',presentationGpuTimerAvailable:!!residentPresentation.gpuTimerExt,presentationGpuTimerSamples:residentPresentation.gpuTimerSamples,presentationGpuTimerWorstMs:+residentPresentation.gpuTimerWorstMs.toFixed(3),presentationFrameSeq:residentPresentation.frameSeq,devicePixelRatio:+devicePixelRatio.toFixed(3),canvasClientWidth:canvas.clientWidth,canvasClientHeight:canvas.clientHeight,canvasBackingWidth:canvas.width,canvasBackingHeight:canvas.height,canvasInteractionFrames:interactionOverlayStats.canvasFrames,canvasInteractionWorstMs:+interactionOverlayStats.canvasWorstMs.toFixed(2),canvasInteractionAvgMs:+(interactionOverlayStats.canvasFrames?interactionOverlayStats.canvasTotalMs/interactionOverlayStats.canvasFrames:0).toFixed(2)})};

function beginPanPreview(){
  if(window.ArdenixRendererV2?.canPresent?.(project)){panPreviewActive=false;cancelSmoothWheelZoom(false);return}
  suppressPendingFinalDrawForGesture('pan-start');refineFocusWorld=null;panWheelOverlapActive=false;zoomFinalizeBlockedByPan=false;cancelGestureHandoffFinalize('pan-start');
  const snapshotEligible=!!project&&shouldUseSnapshotZoomPreview();
  const zoomHandoff=snapshotEligible&&!!zoomPreviewSnapshot&&(!!smoothWheelRaf||!!smoothWheelAnchor||zoomPreviewMode==='snapshot'||residentPresentation.active);
  const residentWasActive=!!residentPresentation.active;
  cancelSmoothWheelZoom(false);
  if(zoomHandoff){
    if(zoomPreviewTimer)clearTimeout(zoomPreviewTimer);zoomPreviewTimer=null;
    cancelProgressiveRefine();panPreviewActive=true;zoomPreviewMode='snapshot';
    if(!residentPresentation.active)beginResidentPresentation();
    const preserved=residentWasActive&&residentPresentation.active;gestureHandoffStats.zoomToPan++;gestureHandoffStats.lastFrom='zoom';gestureHandoffStats.lastTo='pan';gestureHandoffStats.lastAt=performance.now();
    if(preserved){gestureHandoffStats.residentReuses++;gestureHandoffStats.avoidedAborts++;}
    stallMark('gesture-handoff',{from:'zoom',to:'pan',preservedResident:preserved,scale:stallRound(scale,5)});
    return;
  }
  cancelZoomPreview();cancelProgressiveRefine();panPreviewActive=snapshotEligible;
  if(panPreviewActive){zoomPreviewMode='snapshot';captureZoomPreviewSnapshot();if(!beginResidentPresentation()&&DOM_INTERACTION_COMPOSITOR_ENABLED)ensureInteractionOverlay()}
}
function endPanPreview(){
  if(!panPreviewActive)return;panPreviewActive=false;
  // If wheel zoom is still animating or its quiet timer is armed, it owns finalization.
  // Do not start a competing 90 ms pan-finalize timer for the same camera chain.
  const zoomOwnsFinalize=!!(smoothWheelRaf||smoothWheelAnchor||Number.isFinite(smoothWheelTargetScale)||zoomPreviewTimer);
  if(!zoomOwnsFinalize){if(residentPresentation.active)scheduleResidentPresentationUpdate();else if(interactionOverlay)scheduleInteractionOverlayUpdate();else if(panPreviewActive&&zoomPreviewSnapshot)scheduleCanvasInteractionFrame()}
  if(zoomOwnsFinalize){gestureHandoffStats.panEndDelegatedToZoom++;stallMark('gesture-finalize-delegate',{from:'pan',to:'zoom',scale:stallRound(scale,5)});panWheelOverlapActive=false;return}
  panWheelOverlapActive=false;
  if(zoomPreviewSnapshot){zoomPreviewMode='snapshot';zoomFinalizeBlockedByPan=false;armGestureHandoffFinalize()}else{zoomFinalizeBlockedByPan=false;zoomPreviewMode=null}
}
function layerTileKey(l,px,ix,iy){return `${l.id}|r${Number(l.geometryRevision)||0}|${l.color}|${px}|${ix}|${iy}|${TILE_PX}|g${TILE_GUTTER_PX}`}

function trimTileCache(){while(layerTileCache.size>MAX_TILE_CACHE){const k=layerTileCache.keys().next().value;layerTileCache.delete(k);const entry=glTextureCache.get(k);if(entry&&glCompositeState?.gl)glCompositeState.gl.deleteTexture(entry.texture);glTextureCache.delete(k)}}
function trimTextureCache(){while(glTextureCache.size>MAX_GL_TEXTURE_CACHE){const k=glTextureCache.keys().next().value,entry=glTextureCache.get(k);if(entry&&glCompositeState?.gl)glCompositeState.gl.deleteTexture(entry.texture);glTextureCache.delete(k)}}
function boardCompositeTileKey(drawLayers,px,ix,iy){const layerSig=drawLayers.map(l=>`${l.id}:r${Number(l.geometryRevision)||0}:${l.color}:${Math.round((l.opacity??1)*1000)}`).join('|');return `${blend?1:0}|${px}|${ix}|${iy}|${TILE_PX}|g${TILE_GUTTER_PX}|${layerSig}`}
function trimBoardCompositeTileCache(){
  const limit=boardCompositeCacheLimit();boardCompositeCacheDiag.adaptiveLimit=limit;boardCompositeCacheDiag.peakCache=Math.max(boardCompositeCacheDiag.peakCache,boardCompositeTileCache.size);
  while(boardCompositeTileCache.size>limit){
    let victim=null;for(const k of boardCompositeTileCache.keys()){if(boardCompositePinnedKeys.has(k)){boardCompositeCacheDiag.pinnedEvictionSkips++;continue}victim=k;break}
    if(victim==null)break;const tile=boardCompositeTileCache.get(victim);boardCompositeTileCache.delete(victim);closeTileSurface(tile);boardCompositeCacheDiag.evictions++;
  }
}
function makeTileGeometry(px,ix,iy){
  const world=TILE_PX/px,gutterMm=TILE_GUTTER_PX/px,minX=(project.summary.bounds?.minX||0)+ix*world,maxX=minX+world,minY=(project.summary.bounds?.minY||0)+iy*world,maxY=minY+world;
  return {world,gutterMm,minX,maxX,minY,maxY,query:{minX:minX-gutterMm,minY:minY-gutterMm,maxX:maxX+gutterMm,maxY:maxY+gutterMm}};
}
function drawTileCanvas(dc,tile,dx,dy,dw,dh){
  const g=tile.gutterPx||0,sw=TILE_PX,sh=TILE_PX;
  dc.drawImage(tile.canvas,g,g,sw,sh,dx,dy,dw,dh);
}
function getBoardCompositeTile(drawLayers,px,ix,iy){
  const geo=makeTileGeometry(px,ix,iy),{minX,minY,maxX,maxY,query}=geo,key=boardCompositeTileKey(drawLayers,px,ix,iy),g=TILE_GUTTER_PX,size=TILE_PX+g*2;
  let tile=boardCompositeTileCache.get(key);if(tile){if(benchMetrics)benchMetrics.tileHits++;boardCompositeTileCache.delete(key);boardCompositeTileCache.set(key,tile);return tile}
  if(benchMetrics)benchMetrics.tileMisses++;boardCompositeCacheDiag.mainThreadBuilds++;
  const out=document.createElement('canvas');out.width=size;out.height=size;const oc=out.getContext('2d');oc.clearRect(0,0,size,size);
  if(!compositeTileScratch)compositeTileScratch=document.createElement('canvas');
  if(compositeTileScratch.width!==size)compositeTileScratch.width=size;if(compositeTileScratch.height!==size)compositeTileScratch.height=size;
  const scratch=compositeTileScratch,sc=scratch.getContext('2d'),tfx=x=>(x-minX)*px+g,tfy=y=>(maxY-y)*px+g,comp=blend&&drawLayers.length>1?'screen':'source-over';let count=0;
  for(const l of drawLayers){
    const objs=objectsInView(l,query);if(!objs.length)continue;count+=objs.length;
    sc.setTransform(1,0,0,1,0,0);sc.globalCompositeOperation='source-over';sc.globalAlpha=1;sc.clearRect(0,0,size,size);sc.strokeStyle=l.color;sc.fillStyle=l.color;
    drawObjectsTo(sc,objs,tfx,tfy,px,1,'erase');
    oc.globalCompositeOperation=comp;oc.globalAlpha=l.opacity??1;oc.drawImage(scratch,0,0);
  }
  oc.globalCompositeOperation='source-over';oc.globalAlpha=1;tile={key,canvas:out,minX,minY,maxX,maxY,count,gutterPx:g};boardCompositeTileCache.set(key,tile);trimBoardCompositeTileCache();return tile;
}
function getLayerTile(l,px,ix,iy){const geo=makeTileGeometry(px,ix,iy),{minX,minY,maxX,maxY,query}=geo,key=layerTileKey(l,px,ix,iy);let tile=layerTileCache.get(key);if(tile){if(benchMetrics)benchMetrics.tileHits++;layerTileCache.delete(key);layerTileCache.set(key,tile);return tile}if(benchMetrics)benchMetrics.tileMisses++;const g=TILE_GUTTER_PX,size=TILE_PX+g*2,c=document.createElement('canvas');c.width=size;c.height=size;const tc=c.getContext('2d');tc.setTransform(1,0,0,1,0,0);tc.globalCompositeOperation='source-over';tc.globalAlpha=1;tc.clearRect(0,0,c.width,c.height);tc.strokeStyle=l.color;tc.fillStyle=l.color;const objs=objectsInView(l,query);const tfx=x=>(x-minX)*px+g,tfy=y=>(maxY-y)*px+g;drawObjectsTo(tc,objs,tfx,tfy,px,1,'erase');tile={key,canvas:c,minX,minY,maxX,maxY,count:objs.length,gutterPx:g};layerTileCache.set(key,tile);trimTileCache();return tile}
function heavyBoardForDeferredRender(){
  if(!project||manualOverlayState||compareOverlaySession?.active)return false;
  const objects=visibleObjectCountForWheel();
  return objects>30000||visibleTileCountForWheel()>120;
}
function copyBoardPreviewSource(){
  const src=deferredBoardPreview?.canvas||boardCache?.canvas;if(!src)return null;
  const c=document.createElement('canvas');c.width=src.width;c.height=src.height;c.getContext('2d').drawImage(src,0,0);return c;
}
function buildOutlineDeferredPreview(){
  const c=document.createElement('canvas');c.width=canvas.width;c.height=canvas.height;const dc=c.getContext('2d');dc.setTransform(1,0,0,1,0,0);dc.fillStyle='#0b0f14';dc.fillRect(0,0,c.width,c.height);if(grid)drawGridTo(dc);
  let drawn=0;const outlines=(project?.layers||[]).filter(l=>l.visible&&l.kind==='outline');
  for(const l of outlines){const objs=l.objects||[];if(drawn+objs.length>12000)break;dc.strokeStyle=l.color;dc.fillStyle=l.color;dc.globalAlpha=l.opacity??1;drawObjectsTo(dc,objs,tx,ty,scale,devicePixelRatio,'background');drawn+=objs.length}
  dc.globalAlpha=1;
  // A frame with ONLY a board rectangle looked like all pads vanished after Mirror.
  // Lightweight center-point silhouettes preserve board context without rasterizing
  // tens of thousands of Gerber objects on the UI thread.
  let marks=0;const vis=(project?.layers||[]).filter(l=>l.visible&&l.kind!=='outline');
  for(const l of vis){const objs=l.objects||[],step=Math.max(1,Math.ceil(objs.length/750));dc.fillStyle=l.color||'#38bdf8';dc.globalAlpha=Math.max(.4,Number(l.opacity)||1);
    for(let i=0;i<objs.length&&marks<3000;i+=step){const o=objs[i];let x=Number(o.x),y=Number(o.y);
      if(o.type==='line'){x=(Number(o.x1)+Number(o.x2))/2;y=(Number(o.y1)+Number(o.y2))/2}
      else if(o.type==='poly'&&o.pts?.length){const p=o.pts[Math.floor(o.pts.length/2)];x=Number(p.x);y=Number(p.y)}
      if(!Number.isFinite(x)||!Number.isFinite(y))continue;const xx=tx(x),yy=ty(y);if(xx>=0&&yy>=0&&xx<c.width&&yy<c.height){dc.fillRect(xx-1,yy-1,2,2);marks++}
    }
  }
  dc.globalAlpha=1;
  if(!marks&&!drawn){const b=project?.summary?.boardBounds||project?.summary?.fitBounds;if(b){dc.strokeStyle='rgba(148,163,184,.65)';dc.lineWidth=Math.max(1,devicePixelRatio);dc.strokeRect(tx(b.minX),ty(b.maxY),(b.maxX-b.minX)*scale*devicePixelRatio,(b.maxY-b.minY)*scale*devicePixelRatio)}}
  return {canvas:c,stats:{drawn,total:visibleObjectCountForWheel(),renderer:'Progressive Preview'}};
}
function startDeferredBoardRender(reason='render',snapshotCanvas=null,delayMs=0){
  if(!heavyBoardForDeferredRender()){deferredBoardPreview=null;draw();return false}
  cancelZoomPreview();cancelProgressiveRefine();
  deferredBoardPreview=snapshotCanvas?{canvas:snapshotCanvas,stats:{drawn:0,total:visibleObjectCountForWheel(),renderer:'Progressive Preview'}}:buildOutlineDeferredPreview();
  requestDraw();scheduleProgressiveRefine(true,delayMs);return true;
}
function armInitialBoardCompletion(projectRef){
  // V10.4.3: the initial heavy-board preview must converge without requiring a
  // wheel/pan gesture. A pool/prewarm race used to be able to lose the first
  // pending refine, leaving flash/pad interiors visually incomplete until zoom.
  const started=performance.now();let tries=0;
  const tick=()=>{
    if(project!==projectRef||!deferredBoardPreview)return;
    if(!progressiveRefineJob&&!zoomPreviewSnapshot){
      try{scheduleProgressiveRefine(true,0)}catch(e){console.warn('Initial board refine retry failed',e)}
    }
    tries++;
    if(deferredBoardPreview&&tries<40&&performance.now()-started<6000)setTimeout(tick,120);
  };
  setTimeout(tick,40);
}
// V10.6.31: a visibility change may turn a formerly light scene into a heavy
// one. Snapshot BEFORE changing visibility, not only when the OLD scene was
// already heavy. In edited projects the immutable V2 GPU representation has
// been retired, so a new worker mosaic can take several frames to appear.
function beginResponsiveBoardTransition(){
  if(!project||window.ArdenixRendererV2?.canPresent?.(project))return null;
  return (projectHasClientGeometryEdits()||heavyBoardForDeferredRender())?copyBoardPreviewSource():null;
}
function finishResponsiveBoardTransition(snapshotCanvas){
  if(!project)return;
  if(window.ArdenixRendererV2?.canPresent?.(project)){draw();return}
  if(heavyBoardForDeferredRender()){
    if(startDeferredBoardRender('visibility-transition',snapshotCanvas,0))armInitialBoardCompletion(project);
  }else{
    // Do not retain an obsolete deferred frame when the new layer selection
    // is small enough to draw directly.
    cancelProgressiveRefine();deferredBoardPreview=null;invalidateRenderCache();draw();
  }
}
function cancelProgressiveRefine(){if(progressiveRefineTimer)clearTimeout(progressiveRefineTimer);progressiveRefineTimer=null;if(progressiveRefineJob?.mode==='worker'&&renderWorkerState.worker){try{renderWorkerState.worker.postMessage({type:'cancel-job',jobId:progressiveRefineJob.jobId})}catch(_){}if(renderWorkerState.activeJobId===progressiveRefineJob.jobId)renderWorkerState.activeJobId=null}progressiveRefineJob=null;releaseBoardCompositeViewportPins(true)}
function scheduleProgressiveRefine(redrawWhenDone=true,delayMs=0){
  if(!project)return;cancelProgressiveRefine();if(manualOverlayState){zoomPreviewSnapshot=null;deferredBoardPreview=null;if(redrawWhenDone){invalidateRenderCache();requestDraw()}return;}const px=computedTileScaleKey(),layers=visibleLayersForDraw();
  if(!manualOverlayState&&webglEnabled&&canUseWebGLBoard(layers)){lastRefineWorstMs=0;zoomPreviewSnapshot=null;deferredBoardPreview=null;if(redrawWhenDone){invalidateRenderCache();requestDraw()}return}
  const tr=tileRangeForView(px);if(renderWorkerEnsureProject()){if(scheduleRenderWorkerRefine(layers,px,tr,redrawWhenDone,delayMs))return}else if(renderWorkerState.syncing&&heavyBoardForDeferredRender()){renderWorkerWaitOrFallback(redrawWhenDone,delayMs);return}
  scheduleProgressiveRefineMain(redrawWhenDone,delayMs,px,layers,tr);
}
function scheduleProgressiveRefineMain(redrawWhenDone=true,delayMs=0,pxArg=null,layersArg=null,trArg=null){
  if(!project)return;cancelProgressiveRefine();const px=pxArg||computedTileScaleKey(),layers=layersArg||visibleLayersForDraw();
  // Main-thread fallback keeps V9.9.12 behavior intact when Worker is unavailable.
  if(!manualOverlayState&&webglEnabled&&canUseWebGLBoard(layers)){lastRefineWorstMs=0;zoomPreviewSnapshot=null;deferredBoardPreview=null;if(redrawWhenDone){invalidateRenderCache();requestDraw()}return}
  const tr=trArg||tileRangeForView(px),tasks=[];
  if(manualOverlayState){for(const l of layers){for(let ix=tr.x0;ix<=tr.x1;ix++){for(let iy=tr.y0;iy<=tr.y1;iy++)tasks.push({l,ix,iy})}}progressiveRefineJob={mode:'layer',px,tasks,index:0,redrawWhenDone,started:performance.now(),maxChunkMs:0};}
  else{for(let ix=tr.x0;ix<=tr.x1;ix++){for(let iy=tr.y0;iy<=tr.y1;iy++)tasks.push({ix,iy})}progressiveRefineJob={mode:'board',px,drawLayers:layers.slice(),tasks,index:0,redrawWhenDone,started:performance.now(),maxChunkMs:0};}
  progressiveRefineTimer=setTimeout(processProgressiveRefine,Math.max(0,Number(delayMs)||0));
}
function processProgressiveRefine(){const job=progressiveRefineJob;if(!job||!project)return;const start=performance.now();let warmed=0;while(job.index<job.tasks.length&&(performance.now()-start)<8){const t=job.tasks[job.index++];if(job.mode==='board')getBoardCompositeTile(job.drawLayers,job.px,t.ix,t.iy);else getLayerTile(t.l,job.px,t.ix,t.iy);warmed++}const dt=performance.now()-start;job.maxChunkMs=Math.max(job.maxChunkMs||0,dt);if(benchMetrics){benchMetrics.refineChunks++;benchMetrics.refineTiles+=warmed;benchMetrics.refineMaxChunkMs=Math.max(benchMetrics.refineMaxChunkMs,dt);benchMetrics.refineTotalMs+=dt}if(job.index<job.tasks.length){progressiveRefineTimer=setTimeout(processProgressiveRefine,0);return}lastRefineWorstMs=job.maxChunkMs||0;progressiveRefineTimer=null;progressiveRefineJob=null;zoomPreviewSnapshot=null;deferredBoardPreview=null;if(job.redrawWhenDone){invalidateRenderCache();requestDraw()}}
async function waitProgressiveRefineDone(maxMs=1000){const start=performance.now();while(progressiveRefineJob&&performance.now()-start<maxMs)await sleep(16)}
function renderBoardCacheCanvasTiles(drawLayers,sig){return renderBoardCacheCanvasTiles2D(drawLayers,sig)}
function tileRangeForView(px){const world=TILE_PX/px,view=viewportBoundsMm(32),baseX=project.summary.bounds?.minX||0,baseY=project.summary.bounds?.minY||0;return {px,world,view,baseX,baseY,x0:Math.floor((view.minX-baseX)/world),x1:Math.floor((view.maxX-baseX)/world),y0:Math.floor((view.minY-baseY)/world),y1:Math.floor((view.maxY-baseY)/world)}}
// V10.4.13 — Heavy/pool path is worker-only. A cache miss during a full mosaic
// must never synchronously raster Gerber geometry on the UI thread. Keep the last
// completed surface visible, queue the missing viewport through the 4-worker pool,
// and atomic-swap only after the cache is complete.
function workerOnlyMosaicEligible(){
  if(!project||manualOverlayState||compareOverlaySession?.active||!heavyBoardForDeferredRender())return false;
  // Original projects use the immutable shared pool, transformed/merged ones
  // use the single worker which holds the UPDATED client geometry. Neither
  // should force thousands of tile objects to raster on the UI thread.
  return !!((renderWorkerState.poolActive&&renderWorkerState.ready)||
    (projectHasClientGeometryEdits()&&renderWorkerState.enabled&&renderWorkerSupported()));
}
function countMissingBoardCompositeTiles(drawLayers,tr){let missing=0;for(let ix=tr.x0;ix<=tr.x1;ix++)for(let iy=tr.y0;iy<=tr.y1;iy++)if(!boardCompositeTileCache.has(boardCompositeTileKey(drawLayers,tr.px,ix,iy)))missing++;return missing}
function queueWorkerOnlyMosaicRefine(){
  if(asyncMosaicRefineQueued||progressiveRefineJob?.mode==='worker'||!workerOnlyMosaicEligible())return;
  asyncMosaicRefineQueued=true;
  setTimeout(()=>{asyncMosaicRefineQueued=false;if(!project||progressiveRefineJob?.mode==='worker'||!workerOnlyMosaicEligible())return;try{scheduleProgressiveRefine(true,0)}catch(e){console.warn('Worker-only mosaic refine queue failed',e)}},0);
}
function drawStableBoardFallback(dc,drawLayers){
  const prev=lastStableBoardCache;if(!prev?.canvas||!prev.view||prev.visualSig!==zoomVisualSignature(drawLayers))return false;
  const ps=Math.max(1e-9,Number(prev.view.scale)||1),s=scale/ps,dx=(offX-(Number(prev.view.offX)||0)*s)*devicePixelRatio,dy=(offY-(Number(prev.view.offY)||0)*s)*devicePixelRatio;
  dc.save();dc.setTransform(s,0,0,s,dx,dy);dc.globalCompositeOperation='source-over';dc.globalAlpha=1;dc.imageSmoothingEnabled=true;dc.imageSmoothingQuality='high';dc.drawImage(prev.canvas,0,0);dc.restore();return true;
}
function drawBoardCompositeTileMosaic(dc,drawLayers,tr){
  const mosaicStarted=performance.now(),fallbackBefore=boardCompositeCacheDiag.mainThreadBuilds,cols=Math.max(0,tr.x1-tr.x0+1),rows=Math.max(0,tr.y1-tr.y0+1);lastMosaicWorkerTiles=0;lastMosaicTileCount=cols*rows;boardCompositeMosaicDeferred=false;
  if(!cols||!rows){if(boardCompositePinReleasePending)releaseBoardCompositeViewportPins(true);return 0}
  if(workerOnlyMosaicEligible()){
    const missing=countMissingBoardCompositeTiles(drawLayers,tr);
    if(missing>0){
      boardCompositeMosaicDeferred=true;boardCompositeCacheDiag.asyncDeferrals++;boardCompositeCacheDiag.preventedMainThreadBuilds+=missing;boardCompositeCacheDiag.lastDeferredMissing=missing;boardCompositeCacheDiag.worstDeferredMissing=Math.max(boardCompositeCacheDiag.worstDeferredMissing,missing);boardCompositeCacheDiag.lastMosaicTiles=lastMosaicTileCount;boardCompositeCacheDiag.lastMosaicWorkerTiles=lastMosaicTileCount-missing;boardCompositeCacheDiag.lastMosaicFallbackTiles=0;boardCompositeCacheDiag.lastMosaicMs=performance.now()-mosaicStarted;queueWorkerOnlyMosaicRefine();return 0;
    }
  }
  boardCompositeCacheDiag.lastDeferredMissing=0;
  const mw=cols*TILE_PX,mh=rows*TILE_PX;if(!boardTileMosaicScratch)boardTileMosaicScratch=document.createElement('canvas');const mosaic=boardTileMosaicScratch;
  if(mosaic.width!==mw)mosaic.width=mw;if(mosaic.height!==mh)mosaic.height=mh;
  const mc=mosaic.getContext('2d');mc.setTransform(1,0,0,1,0,0);mc.globalCompositeOperation='source-over';mc.globalAlpha=1;mc.clearRect(0,0,mw,mh);mc.imageSmoothingEnabled=false;
  let drawn=0;
  for(let ix=tr.x0;ix<=tr.x1;ix++)for(let iy=tr.y0;iy<=tr.y1;iy++){
    const tile=getBoardCompositeTile(drawLayers,tr.px,ix,iy),g=tile.gutterPx||0,dx=(ix-tr.x0)*TILE_PX,dy=(tr.y1-iy)*TILE_PX;drawn+=tile.count;if(tile.fromWorker)lastMosaicWorkerTiles++;
    mc.drawImage(tile.canvas,g,g,TILE_PX,TILE_PX,dx,dy,TILE_PX,TILE_PX);
  }
  mc.globalCompositeOperation='source-over';
  const minX=tr.baseX+tr.x0*tr.world,maxY=tr.baseY+(tr.y1+1)*tr.world,dw=cols*tr.world*scale*devicePixelRatio,dh=rows*tr.world*scale*devicePixelRatio;
  dc.save();dc.globalAlpha=1;dc.globalCompositeOperation='source-over';dc.imageSmoothingEnabled=true;dc.imageSmoothingQuality='high';dc.drawImage(mosaic,0,0,mw,mh,tx(minX),ty(maxY),dw,dh);dc.restore();
  const mosaicMs=performance.now()-mosaicStarted,fallbacks=boardCompositeCacheDiag.mainThreadBuilds-fallbackBefore;
  boardCompositeCacheDiag.lastMosaicTiles=lastMosaicTileCount;boardCompositeCacheDiag.lastMosaicWorkerTiles=lastMosaicWorkerTiles;boardCompositeCacheDiag.lastMosaicFallbackTiles=fallbacks;boardCompositeCacheDiag.lastMosaicMs=mosaicMs;boardCompositeCacheDiag.worstMosaicMs=Math.max(boardCompositeCacheDiag.worstMosaicMs,mosaicMs);boardCompositeCacheDiag.peakCache=Math.max(boardCompositeCacheDiag.peakCache,boardCompositeTileCache.size);
  if(boardCompositePinReleasePending)releaseBoardCompositeViewportPins(true);return drawn;
}
function renderBoardCacheCanvasTiles2D(drawLayers,sig){const c=document.createElement('canvas');c.width=canvas.width;c.height=canvas.height;const bc=c.getContext('2d');bc.setTransform(1,0,0,1,0,0);bc.globalCompositeOperation='source-over';bc.globalAlpha=1;bc.clearRect(0,0,c.width,c.height);bc.fillStyle='#0b0f14';bc.fillRect(0,0,c.width,c.height);if(grid)drawGridTo(bc);let drawn=0,total=drawLayers.reduce((n,l)=>n+(l.objects?.length||0),0);if(project){const tr=tileRangeForView(tileScaleKey());drawn=drawBoardCompositeTileMosaic(bc,drawLayers,tr)}bc.globalCompositeOperation='source-over';bc.globalAlpha=1;drawn=Math.min(drawn,total);const workerFrame=lastMosaicTileCount>0&&lastMosaicWorkerTiles===lastMosaicTileCount&&!boardCompositeMosaicDeferred,visualSig=zoomVisualSignature(drawLayers),view={scale,offX,offY};if(boardCompositeMosaicDeferred){const restored=drawStableBoardFallback(bc,drawLayers);if(!restored&&total>0){const b=project?.summary?.boardBounds||project?.summary?.fitBounds||project?.summary?.bounds;if(b&&[b.minX,b.minY,b.maxX,b.maxY].every(Number.isFinite)){bc.save();bc.strokeStyle='rgba(148,163,184,.6)';bc.lineWidth=Math.max(1,devicePixelRatio);bc.setLineDash([7*devicePixelRatio,5*devicePixelRatio]);bc.strokeRect(tx(b.minX),ty(b.maxY),Math.max(0,(b.maxX-b.minX)*scale*devicePixelRatio),Math.max(0,(b.maxY-b.minY)*scale*devicePixelRatio));bc.restore()}}boardCache={signature:sig,canvas:c,visualSig,view,deferredWorkerPreview:true,stats:{drawn:0,total,renderer:'Worker-only Preview'}}}else{boardCache={signature:sig,canvas:c,visualSig,view,deferredWorkerPreview:false,stats:{drawn,total,renderer:workerFrame?'Composite Mosaic · Worker':'Composite Mosaic'}}}return boardCache.stats}
function getCompositeGLState(){if(glCompositeState?.ok)return glCompositeState;if(glCompositeState?.ok===false)return null;const gc=document.createElement('canvas'),gl=gc.getContext('webgl',{alpha:true,antialias:false,preserveDrawingBuffer:true,premultipliedAlpha:true});if(!gl){glCompositeState={ok:false};return null}const vs=compileShader(gl,gl.VERTEX_SHADER,'attribute vec2 a_position;attribute vec2 a_texcoord;uniform vec2 u_resolution;varying vec2 v_texcoord;void main(){vec2 z=a_position/u_resolution;vec2 c=z*2.0-1.0;gl_Position=vec4(c.x,-c.y,0.0,1.0);v_texcoord=a_texcoord;}'),fs=compileShader(gl,gl.FRAGMENT_SHADER,'precision mediump float;uniform sampler2D u_image;uniform float u_alpha;varying vec2 v_texcoord;void main(){vec4 c=texture2D(u_image,v_texcoord);gl_FragColor=vec4(c.rgb,c.a*u_alpha);}');if(!vs||!fs){glCompositeState={ok:false};return null}const program=gl.createProgram();gl.attachShader(program,vs);gl.attachShader(program,fs);gl.linkProgram(program);if(!gl.getProgramParameter(program,gl.LINK_STATUS)){console.warn('WebGL compositor link failed',gl.getProgramInfoLog(program));glCompositeState={ok:false};return null}glCompositeState={ok:true,canvas:gc,gl,program,pos:gl.getAttribLocation(program,'a_position'),uv:gl.getAttribLocation(program,'a_texcoord'),res:gl.getUniformLocation(program,'u_resolution'),alpha:gl.getUniformLocation(program,'u_alpha'),sampler:gl.getUniformLocation(program,'u_image'),buffer:gl.createBuffer()};return glCompositeState}
function getTileTexture(state,tile){let entry=glTextureCache.get(tile.key);if(entry){if(benchMetrics)benchMetrics.textureHits++;glTextureCache.delete(tile.key);glTextureCache.set(tile.key,entry);return entry.texture}if(benchMetrics)benchMetrics.textureUploads++;const gl=state.gl,texture=gl.createTexture();gl.bindTexture(gl.TEXTURE_2D,texture);gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL,false);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.LINEAR);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,tile.canvas);glTextureCache.set(tile.key,{texture});trimTextureCache();return texture}
function addTexturedQuad(v,x,y,w,h,u0=0,v0=0,u1=1,v1=1){const x2=x+w,y2=y+h;v.push(x,y,u0,v0,x2,y,u1,v0,x,y2,u0,v1,x,y2,u0,v1,x2,y,u1,v0,x2,y2,u1,v1)}
function addTileTexturedQuad(v,tile,x,y,w,h){const g=tile.gutterPx||0,tw=tile.canvas.width||TILE_PX,th=tile.canvas.height||TILE_PX,u0=g/tw,v0=g/th,u1=(g+TILE_PX)/tw,v1=(g+TILE_PX)/th;addTexturedQuad(v,x,y,w,h,u0,v0,u1,v1)}
function renderBoardCacheGpuTiles(drawLayers,sig){const state=getCompositeGLState();if(!state)return renderBoardCacheCanvasTiles2D(drawLayers,sig);if(state.canvas.width!==canvas.width)state.canvas.width=canvas.width;if(state.canvas.height!==canvas.height)state.canvas.height=canvas.height;const gl=state.gl;gl.viewport(0,0,state.canvas.width,state.canvas.height);gl.disable(gl.DEPTH_TEST);gl.enable(gl.BLEND);gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);gl.clearColor(0,0,0,0);gl.clear(gl.COLOR_BUFFER_BIT);gl.useProgram(state.program);gl.bindBuffer(gl.ARRAY_BUFFER,state.buffer);gl.enableVertexAttribArray(state.pos);gl.vertexAttribPointer(state.pos,2,gl.FLOAT,false,16,0);gl.enableVertexAttribArray(state.uv);gl.vertexAttribPointer(state.uv,2,gl.FLOAT,false,16,8);gl.uniform2f(state.res,state.canvas.width,state.canvas.height);gl.uniform1i(state.sampler,0);let drawn=0,total=0;if(project){const tr=tileRangeForView(tileScaleKey());for(const l of drawLayers){total+=l.objects?.length||0;gl.uniform1f(state.alpha,l.opacity??1);for(let ix=tr.x0;ix<=tr.x1;ix++){for(let iy=tr.y0;iy<=tr.y1;iy++){const tile=getLayerTile(l,tr.px,ix,iy),texture=getTileTexture(state,tile),verts=[];drawn+=tile.count;addTileTexturedQuad(verts,tile,tx(tile.minX),ty(tile.maxY),(tile.maxX-tile.minX)*scale*devicePixelRatio,(tile.maxY-tile.minY)*scale*devicePixelRatio);gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,texture);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(verts),gl.STREAM_DRAW);gl.drawArrays(gl.TRIANGLES,0,6)}}}}const c=boardCache?.canvas||document.createElement('canvas');if(c.width!==canvas.width)c.width=canvas.width;if(c.height!==canvas.height)c.height=canvas.height;const bc=c.getContext('2d');bc.setTransform(1,0,0,1,0,0);bc.globalCompositeOperation='source-over';bc.globalAlpha=1;bc.clearRect(0,0,c.width,c.height);bc.fillStyle='#0b0f14';bc.fillRect(0,0,c.width,c.height);if(grid)drawGridTo(bc);bc.drawImage(state.canvas,0,0);drawn=Math.min(drawn,total);boardCache={signature:sig,canvas:c,stats:{drawn,total,renderer:'GPU Tiles'}};return boardCache.stats}
function canUseWebGLBoard(drawLayers){if(projectHasClientGeometryEdits()&&heavyBoardForDeferredRender())return false;if(blend)return false;if(!drawLayers.every(isWebGLSafeLayer))return false;return !!getWebGLState()}
function isWebGLSafeLayer(l){const rev=Number(l?.geometryRevision)||0;if(l?._webglSafeRevision===rev&&typeof l._webglSafeCached==='boolean')return l._webglSafeCached;const audit=l?.meta?.audit||{};const safe=!(Number(audit.scanlineFillLines||0)||Number(audit.fillLineObjects||0)||Number(audit.solidifiedFills||0))&&(l.objects||[]).every(isWebGLSafeObject);if(l){l._webglSafeRevision=rev;l._webglSafeCached=!!safe}return !!safe}
function isWebGLSafeObject(o){if(!o||o.pol==='clear'||o.fillLine)return false;if(o.type==='poly')return false;return o.type==='line'||o.type==='rect'||o.type==='oval'||o.type==='circle'||Number.isFinite(o.r)}
function getWebGLState(){if(glState?.ok)return glState;if(glState?.ok===false)return null;if(!glCanvas)glCanvas=document.createElement('canvas');const gl=glCanvas.getContext('webgl',{alpha:false,antialias:true,preserveDrawingBuffer:true});if(!gl){glState={ok:false};return null}const vs=compileShader(gl,gl.VERTEX_SHADER,'attribute vec2 a_position;uniform vec2 u_resolution;void main(){vec2 z=a_position/u_resolution;vec2 c=z*2.0-1.0;gl_Position=vec4(c.x,-c.y,0.0,1.0);}'),fs=compileShader(gl,gl.FRAGMENT_SHADER,'precision mediump float;uniform vec4 u_color;void main(){gl_FragColor=u_color;}');if(!vs||!fs){glState={ok:false};return null}const program=gl.createProgram();gl.attachShader(program,vs);gl.attachShader(program,fs);gl.linkProgram(program);if(!gl.getProgramParameter(program,gl.LINK_STATUS)){console.warn('WebGL link failed',gl.getProgramInfoLog(program));glState={ok:false};return null}glState={ok:true,gl,program,pos:gl.getAttribLocation(program,'a_position'),res:gl.getUniformLocation(program,'u_resolution'),color:gl.getUniformLocation(program,'u_color'),buffer:gl.createBuffer()};return glState}
function compileShader(gl,type,src){const s=gl.createShader(type);gl.shaderSource(s,src);gl.compileShader(s);if(!gl.getShaderParameter(s,gl.COMPILE_STATUS)){console.warn('WebGL shader failed',gl.getShaderInfoLog(s));return null}return s}
function renderBoardCacheWebGL(drawLayers,quality,sig){const state=getWebGLState();if(!state)return renderBoardCacheCanvas(drawLayers,quality,sig);const view=viewportBoundsMm(),batches=[];let drawn=0,total=0;for(const l of drawLayers){total+=l.objects?.length||0;let objs=objectsInView(l,view);if(quality==='fast')objs=objs.filter(o=>!skipTinyObject(o));if(!objs.every(isWebGLSafeObject))return renderBoardCacheCanvas(drawLayers,quality,sig);drawn+=objs.length;batches.push({l,objs})}if(glCanvas.width!==canvas.width)glCanvas.width=canvas.width;if(glCanvas.height!==canvas.height)glCanvas.height=canvas.height;const gl=state.gl;gl.viewport(0,0,glCanvas.width,glCanvas.height);gl.disable(gl.DEPTH_TEST);gl.enable(gl.BLEND);gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);gl.clearColor(0.043,0.059,0.078,1);gl.clear(gl.COLOR_BUFFER_BIT);gl.useProgram(state.program);gl.bindBuffer(gl.ARRAY_BUFFER,state.buffer);gl.enableVertexAttribArray(state.pos);gl.vertexAttribPointer(state.pos,2,gl.FLOAT,false,0,0);gl.uniform2f(state.res,glCanvas.width,glCanvas.height);if(grid)drawWebGLGrid(state);for(const {l,objs} of batches){const verts=[];for(const o of objs)addWebGLObject(verts,o);if(!verts.length)continue;const rgba=hexToRgba(l.color,l.opacity??1);gl.uniform4f(state.color,rgba[0],rgba[1],rgba[2],rgba[3]);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(verts),gl.STREAM_DRAW);gl.drawArrays(gl.TRIANGLES,0,verts.length/2)}const c=boardCache?.canvas||document.createElement('canvas');if(c.width!==canvas.width)c.width=canvas.width;if(c.height!==canvas.height)c.height=canvas.height;const bc=c.getContext('2d');bc.setTransform(1,0,0,1,0,0);bc.globalCompositeOperation='source-over';bc.globalAlpha=1;bc.clearRect(0,0,c.width,c.height);bc.drawImage(glCanvas,0,0);boardCache={signature:sig,canvas:c,stats:{drawn,total,renderer:'WebGL'}};return boardCache.stats}
function drawWebGLGrid(state){const step=10*scale*devicePixelRatio;if(step<4)return;const verts=[];const w=Math.max(1,devicePixelRatio);for(let x=(offX*devicePixelRatio)%step;x<canvas.width;x+=step)addRectPx(verts,x-w/2,0,w,canvas.height);for(let y=(offY*devicePixelRatio)%step;y<canvas.height;y+=step)addRectPx(verts,0,y-w/2,canvas.width,w);if(!verts.length)return;const gl=state.gl;gl.uniform4f(state.color,1,1,1,.06);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(verts),gl.STREAM_DRAW);gl.drawArrays(gl.TRIANGLES,0,verts.length/2)}
function addWebGLObject(v,o){if(o.type==='line'){addLinePx(v,tx(o.x1),ty(o.y1),tx(o.x2),ty(o.y2),lineWidthForScale(o,scale,devicePixelRatio),o.cap||'round');return}if(o.type==='rect'){addRectPx(v,tx(o.x),ty(o.y+o.h),o.w*scale*devicePixelRatio,o.h*scale*devicePixelRatio);return}if(o.type==='oval'){addEllipsePx(v,tx(o.x),ty(o.y),Math.max(1,o.w*scale*devicePixelRatio/2),Math.max(1,o.h*scale*devicePixelRatio/2));return}if(o.type==='poly'&&polyVertexCount(o)>=3){const p=packedPolyArray(o);if(p)addPackedPolyFanPx(v,p);else addPolyFanPx(v,o.pts);return}const r=Math.max(1,(o.r||0.05)*scale*devicePixelRatio);addEllipsePx(v,tx(o.x),ty(o.y),r,r)}
function addRectPx(v,x,y,w,h){if(!Number.isFinite(x+y+w+h)||w===0||h===0)return;const x2=x+w,y2=y+h;v.push(x,y,x2,y,x2,y2,x,y,x2,y2,x,y2)}
function addLinePx(v,x1,y1,x2,y2,w,cap='round'){const dx=x2-x1,dy=y2-y1,len=Math.hypot(dx,dy);if(len<1e-6){addEllipsePx(v,x1,y1,w/2,w/2);return}const nx=-dy/len*w/2,ny=dx/len*w/2;v.push(x1+nx,y1+ny,x2+nx,y2+ny,x2-nx,y2-ny,x1+nx,y1+ny,x2-nx,y2-ny,x1-nx,y1-ny);if(cap!=='butt'&&w>2.5){addEllipsePx(v,x1,y1,w/2,w/2,8);addEllipsePx(v,x2,y2,w/2,w/2,8)}}
function addEllipsePx(v,cx,cy,rx,ry,segs=null){if(!Number.isFinite(cx+cy+rx+ry)||rx<=0||ry<=0)return;const n=segs||Math.max(10,Math.min(32,Math.ceil(Math.max(rx,ry)/2)));for(let i=0;i<n;i++){const a=i/n*Math.PI*2,b=(i+1)/n*Math.PI*2;v.push(cx,cy,cx+Math.cos(a)*rx,cy+Math.sin(a)*ry,cx+Math.cos(b)*rx,cy+Math.sin(b)*ry)}}
function addPolyFanPx(v,pts){const p0=pts[0];const x0=tx(p0.x),y0=ty(p0.y);for(let i=1;i<pts.length-1;i++){v.push(x0,y0,tx(pts[i].x),ty(pts[i].y),tx(pts[i+1].x),ty(pts[i+1].y))}}
function addPackedPolyFanPx(v,p){if(!p||p.length<6)return;const x0=tx(p[0]),y0=ty(p[1]);for(let i=2;i+3<p.length;i+=2)v.push(x0,y0,tx(p[i]),ty(p[i+1]),tx(p[i+2]),ty(p[i+3]))}
function hexToRgba(hex,alpha=1){const h=String(hex||'#7aa7ff').replace('#','');const n=parseInt(h.length===3?h.split('').map(c=>c+c).join(''):h,16);return [((n>>16)&255)/255,((n>>8)&255)/255,(n&255)/255,Math.max(0,Math.min(1,alpha))]}
function renderLayerToBoard(bc,l,objs,comp){if(!objs.length)return;if(!layerScratch)layerScratch=document.createElement('canvas');const lc=layerScratch;if(lc.width!==canvas.width)lc.width=canvas.width;if(lc.height!==canvas.height)lc.height=canvas.height;const oc=lc.getContext('2d');oc.setTransform(1,0,0,1,0,0);oc.globalCompositeOperation='source-over';oc.globalAlpha=1;oc.clearRect(0,0,lc.width,lc.height);oc.strokeStyle=l.color;oc.fillStyle=l.color;for(const o of objs)drawObjTo(oc,o,tx,ty,scale,devicePixelRatio,'erase');bc.globalCompositeOperation=comp;bc.globalAlpha=l.opacity;bc.drawImage(lc,0,0);bc.globalAlpha=1}
function skipTinyObject(o){const b=objBounds(o);if(!b)return false;return (b.maxX-b.minX)*scale*devicePixelRatio<.65&&(b.maxY-b.minY)*scale*devicePixelRatio<.65}
function drawGrid(){drawGridTo(ctx)}
function drawGridTo(c){c.strokeStyle='rgba(255,255,255,.06)';c.lineWidth=1;const step=10*scale*devicePixelRatio;if(step<4)return;for(let x=(offX*devicePixelRatio)%step;x<canvas.width;x+=step){c.beginPath();c.moveTo(x,0);c.lineTo(x,canvas.height);c.stroke()}for(let y=(offY*devicePixelRatio)%step;y<canvas.height;y+=step){c.beginPath();c.moveTo(0,y);c.lineTo(canvas.width,y);c.stroke()}}
function lineWidthForScale(o,s,dpr=devicePixelRatio){const base=(o.w||0)*s*dpr;if(!o.fillLine)return Math.max(1,base);return Math.max(1,base+Math.min(1.25*dpr,Math.max(.45*dpr,base*.035)))}
function lineWidthPx(o){return lineWidthForScale(o,scale,devicePixelRatio)}
function drawObj(o){drawObjTo(ctx,o,tx,ty,scale,devicePixelRatio,'background')}
function drawObjectsTo(c,objs,tfx,tfy,s,dpr=1,clearMode='background'){
  for(let i=0;i<objs.length;){
    const o=objs[i];
    if(o?.type!=='line'){drawObjTo(c,o,tfx,tfy,s,dpr,clearMode);i++;continue}
    const clear=o.pol==='clear',width=lineWidthForScale(o,s,dpr),cap=o.cap||'round',join=cap==='butt'?'miter':'round';
    const oldStroke=c.strokeStyle,oldFill=c.fillStyle,oldAlpha=c.globalAlpha,oldComp=c.globalCompositeOperation;
    if(clear){c.globalCompositeOperation=clearMode==='erase'?'destination-out':'source-over';c.globalAlpha=1;c.strokeStyle=clearMode==='erase'?'#000':'#0b0f14';c.fillStyle=clearMode==='erase'?'#000':'#0b0f14'}
    c.lineWidth=width;c.lineCap=cap;c.lineJoin=join;c.beginPath();
    let j=i;
    for(;j<objs.length;j++){
      const q=objs[j];if(q?.type!=='line'||(q.pol==='clear')!==clear||(q.cap||'round')!==cap||Math.abs(lineWidthForScale(q,s,dpr)-width)>1e-9)break;
      c.moveTo(tfx(q.x1),tfy(q.y1));c.lineTo(tfx(q.x2),tfy(q.y2));
    }
    c.stroke();
    if(clear){c.strokeStyle=oldStroke;c.fillStyle=oldFill;c.globalAlpha=oldAlpha;c.globalCompositeOperation=oldComp}
    i=j;
  }
}
function drawObjTo(c,o,tfx,tfy,s,dpr=1,clearMode='background'){const clear=o.pol==='clear';const oldStroke=c.strokeStyle,oldFill=c.fillStyle,oldAlpha=c.globalAlpha,oldComp=c.globalCompositeOperation,restore=()=>{if(clear){c.strokeStyle=oldStroke;c.fillStyle=oldFill;c.globalAlpha=oldAlpha;c.globalCompositeOperation=oldComp}};if(clear){c.globalCompositeOperation=clearMode==='erase'?'destination-out':'source-over';c.globalAlpha=1;c.strokeStyle=clearMode==='erase'?'#000':'#0b0f14';c.fillStyle=clearMode==='erase'?'#000':'#0b0f14'}if(o.type==='line'){c.lineWidth=lineWidthForScale(o,s,dpr);c.lineCap=o.cap||'round';c.lineJoin=o.cap==='butt'?'miter':'round';c.beginPath();c.moveTo(tfx(o.x1),tfy(o.y1));c.lineTo(tfx(o.x2),tfy(o.y2));c.stroke()}else if(o.type==='poly'){const packed=packedPolyArray(o),count=polyVertexCount(o);if(count<3){restore();return}c.beginPath();if(packed){c.moveTo(tfx(packed[0]),tfy(packed[1]));for(let i=2;i+1<packed.length;i+=2)c.lineTo(tfx(packed[i]),tfy(packed[i+1]))}else{c.moveTo(tfx(o.pts[0].x),tfy(o.pts[0].y));for(let i=1;i<o.pts.length;i++)c.lineTo(tfx(o.pts[i].x),tfy(o.pts[i].y))}c.closePath();c.fill()}else if(o.type==='rect'){c.fillRect(tfx(o.x),tfy(o.y+o.h),(o.w*s)*dpr,(o.h*s)*dpr)}else if(o.type==='oval'){c.beginPath();c.ellipse(tfx(o.x),tfy(o.y),Math.max(1,o.w*s/2*dpr),Math.max(1,o.h*s/2*dpr),0,0,Math.PI*2);c.fill()}else{c.beginPath();c.arc(tfx(o.x),tfy(o.y),Math.max(1,o.r*s*dpr),0,Math.PI*2);c.fill()}restore()}
function drawDCodeHighlight(){if(!auditVisible||!dcodeFilter||!project)return;const l=layer(dcodeFilter.layerId);if(!l)return;const objs=objectsInView(l,viewportBoundsMm()).filter(o=>o.dcode===dcodeFilter.dcode);if(!objs.length)return;ctx.save();ctx.globalAlpha=1;ctx.strokeStyle='#facc15';ctx.fillStyle='rgba(250,204,21,.14)';ctx.lineWidth=2*devicePixelRatio;ctx.setLineDash([6*devicePixelRatio,3*devicePixelRatio]);for(const o of objs){const b=objBounds(o)||objectBoundsMm(o),r=worldBoundsToDeviceRect(b);if(!r)continue;const pad=3*devicePixelRatio;ctx.fillRect(r.x-pad,r.y-pad,r.w+pad*2,r.h+pad*2);ctx.strokeRect(r.x-pad,r.y-pad,r.w+pad*2,r.h+pad*2)}ctx.setLineDash([]);ctx.restore()}
function drawHoverObject(){if(!hoverHit?.o)return;const b=objBounds(hoverHit.o)||objectBoundsMm(hoverHit.o),r=worldBoundsToDeviceRect(b);if(!r)return;const pad=3*devicePixelRatio;ctx.save();ctx.globalAlpha=1;ctx.strokeStyle='#fde047';ctx.lineWidth=2*devicePixelRatio;ctx.setLineDash([5*devicePixelRatio,3*devicePixelRatio]);ctx.strokeRect(r.x-pad,r.y-pad,r.w+pad*2,r.h+pad*2);ctx.setLineDash([]);ctx.fillStyle='rgba(253,224,71,.12)';ctx.fillRect(r.x-pad,r.y-pad,r.w+pad*2,r.h+pad*2);ctx.restore()}
function renderObjectsToCanvas(layers,opt={}){const b=project.summary.bounds,pad=opt.padMm??4,pxPerMm=opt.pxPerMm??8,wMm=Math.max(1,b.maxX-b.minX+pad*2),hMm=Math.max(1,b.maxY-b.minY+pad*2),c=document.createElement('canvas');c.width=Math.min(8192,Math.max(600,Math.round(wMm*pxPerMm)));c.height=Math.min(8192,Math.max(400,Math.round(hMm*pxPerMm)));const oc=c.getContext('2d'),s=Math.min(c.width/wMm,c.height/hMm),ox=(-b.minX+pad)*s,oy=(b.maxY+pad)*s,bg=opt.bg||'#0b0f14';oc.fillStyle=bg;oc.fillRect(0,0,c.width,c.height);if(opt.grid!==false){oc.strokeStyle=bg==='#fff'?'rgba(0,0,0,.035)':'rgba(255,255,255,.06)';oc.lineWidth=1;const step=10*s;for(let x=(ox)%step;x<c.width;x+=step){oc.beginPath();oc.moveTo(x,0);oc.lineTo(x,c.height);oc.stroke()}for(let y=(oy)%step;y<c.height;y+=step){oc.beginPath();oc.moveTo(0,y);oc.lineTo(c.width,y);oc.stroke()}}const txo=x=>x*s+ox,tyo=y=>-y*s+oy,offLineWidth=o=>{const base=o.w*s;if(!o.fillLine)return Math.max(1,base);return Math.max(1,base+Math.min(1.25,Math.max(.45,base*.035)))};const drawOne=o=>{const clear=o.pol==='clear';if(clear){oc.globalCompositeOperation='source-over';oc.globalAlpha=1;oc.strokeStyle=bg;oc.fillStyle=bg}if(o.type==='line'){oc.lineWidth=offLineWidth(o);oc.lineCap=o.cap||'round';oc.lineJoin=o.cap==='butt'?'miter':'round';oc.beginPath();oc.moveTo(txo(o.x1),tyo(o.y1));oc.lineTo(txo(o.x2),tyo(o.y2));oc.stroke()}else if(o.type==='poly'){if(!o.pts||o.pts.length<3)return;oc.beginPath();oc.moveTo(txo(o.pts[0].x),tyo(o.pts[0].y));for(let i=1;i<o.pts.length;i++)oc.lineTo(txo(o.pts[i].x),tyo(o.pts[i].y));oc.closePath();oc.fill()}else if(o.type==='rect'){oc.fillRect(txo(o.x),tyo(o.y+o.h),o.w*s,o.h*s)}else if(o.type==='oval'){oc.beginPath();oc.ellipse(txo(o.x),tyo(o.y),Math.max(1,o.w*s/2),Math.max(1,o.h*s/2),0,0,Math.PI*2);oc.fill()}else{oc.beginPath();oc.arc(txo(o.x),tyo(o.y),Math.max(1,o.r*s),0,Math.PI*2);oc.fill()}};const visible=layers.length;oc.globalCompositeOperation=opt.forceNormal?'source-over':blend&&visible>1?'screen':'source-over';for(const l of layers){oc.globalAlpha=opt.mono?1:l.opacity;const col=opt.monoColor||l.color;oc.strokeStyle=col;oc.fillStyle=col;for(const o of l.objects)drawOne(o)}oc.globalAlpha=1;oc.globalCompositeOperation='source-over';return {canvas:c,data:c.toDataURL('image/png'),widthMm:wMm,heightMm:hMm,widthPx:c.width,heightPx:c.height}}
function dimensionStyleFor(d=null){return normalizeDimensionStyle(d?.style||currentDimStyle)}
// Dimension annotations are UI, not Gerber copper. Keep their visual size in
// CSS pixels so zooming never turns labels into unreadable dots or huge cards.
function dimensionFontPx(d=null){const st=dimensionStyleFor(d);return Math.max(10,Math.min(20,Math.round(9+st.fontSizeMm*2.35)))}
function dimensionLineWidthPx(d=null){const st=dimensionStyleFor(d);return Math.max(1,Math.min(3,st.lineWidthMm*10))*devicePixelRatio}
function snapshotDimensionStyle(){return {...currentDimStyle}}
function applyDimensionStyleToSelection(){if(!selectedDims.size)return 0;let n=0;for(const d of dimensions){if(selectedDims.has(ensureDimId(d))){d.style=snapshotDimensionStyle();n++}}return n}
function saveDimensionStyle(){try{localStorage.setItem(DIM_STYLE_STORAGE,JSON.stringify(currentDimStyle))}catch(_){}}
function syncDimensionStyleUi(){const c=qs('#dimColor'),f=qs('#dimFontSize'),w=qs('#dimLineWidth'),m=qs('#dimLabelMode');if(c)c.value=currentDimStyle.color;if(f)f.value=String(currentDimStyle.fontSizeMm);if(w)w.value=String(currentDimStyle.lineWidthMm);if(m)m.value=String(currentDimStyle.labelMode||'detailed')}
function onDimensionStyleChange(){currentDimStyle=normalizeDimensionStyle({color:qs('#dimColor')?.value,fontSizeMm:qs('#dimFontSize')?.value,lineWidthMm:qs('#dimLineWidth')?.value,labelMode:qs('#dimLabelMode')?.value});saveDimensionStyle();const changed=applyDimensionStyleToSelection();if(changed)markViewerDocumentDirty('dimension style');draw();updateInspector();msg(changed?`Dimension stili ${changed} seçili ölçüye uygulandı.`:'Dimension stili güncellendi; yeni ölçülerde kullanılacak.')}
function clearAllDimensions(){if(!dimensions.length){msg('Silinecek dimension yok.');return}const count=dimensions.length;dimensions=[];selectedDims.clear();measureStart=null;measureHover=null;markViewerDocumentDirty('dimensions cleared');draw();updateInspector();msg(`${count} dimension temizlendi.`)}
function bindDimensionStyleControls(){syncDimensionStyleUi();qs('#dimColor')?.addEventListener('input',onDimensionStyleChange);qs('#dimFontSize')?.addEventListener('change',onDimensionStyleChange);qs('#dimLineWidth')?.addEventListener('change',onDimensionStyleChange);qs('#dimLabelMode')?.addEventListener('change',onDimensionStyleChange);qs('#dimDeleteBtn')?.addEventListener('click',()=>{if(!deleteSelectedDimensions())msg('Önce seçim kutusuyla bir dimension seç.');});qs('#dimClearBtn')?.addEventListener('click',clearAllDimensions);qs('#measurementTrayClose')?.addEventListener('click',()=>{if(mode==='measure')toggleMeasure()})}
bindDimensionStyleControls();
function dimensionLabelLines(m,d,kind='free'){const mode=dimensionStyleFor(d).labelMode||'detailed',name=uiText526(measureKindLabels[kind]||'Free'),dist=formatUnit(m.dist,5);if(mode==='compact')return [dist];if(mode==='standard')return [name,dist];return [`${name}  ${m.angle.toFixed(3)}°`,dist]}
function viewportRectPx(){return {x:0,y:0,w:canvas.width,h:canvas.height}}
function clamp(v,a,b){return Math.max(a,Math.min(b,v))}
function candidateLabelTopLeft(anchor,w,h,key){const gap=10*devicePixelRatio;const map={tr:[anchor.x+gap,anchor.y-h-gap],br:[anchor.x+gap,anchor.y+gap],tl:[anchor.x-w-gap,anchor.y-h-gap],bl:[anchor.x-w-gap,anchor.y+gap],rt:[anchor.x+gap,anchor.y-h*.5],lt:[anchor.x-w-gap,anchor.y-h*.5]};const p=map[key]||map.tr;return {x:p[0],y:p[1],key}}
function scoreLabelPlacement(rect,anchor){const view=viewportRectPx();let bad=0;if(rect.x<0)bad+=Math.abs(rect.x)*4;if(rect.y<0)bad+=Math.abs(rect.y)*4;if(rect.x+rect.w>view.w)bad+=Math.abs(rect.x+rect.w-view.w)*4;if(rect.y+rect.h>view.h)bad+=Math.abs(rect.y+rect.h-view.h)*4;const cx=rect.x+rect.w/2,cy=rect.y+rect.h/2;bad+=Math.hypot(cx-anchor.x,cy-anchor.y)*0.03;return bad}
function annotationStore(d,part='readout',create=false){if(part==='readout'){if(create&&!d.label)d.label={};return d.label||null}if(create&&!d.labels)d.labels={};if(create&&!d.labels[part])d.labels[part]={};return d.labels?.[part]||null}
function annotationOffsetPx(d,part='readout'){const s=annotationStore(d,part,false);if(!s?.manual)return {x:0,y:0,manual:false};if(Number.isFinite(Number(s.dxMm))&&Number.isFinite(Number(s.dyMm)))return {x:Number(s.dxMm)*scale*devicePixelRatio,y:Number(s.dyMm)*scale*devicePixelRatio,manual:true};const dx=Number(s.dx)||0,dy=Number(s.dy)||0;s.dxMm=dx/Math.max(scale*devicePixelRatio,1e-9);s.dyMm=dy/Math.max(scale*devicePixelRatio,1e-9);delete s.dx;delete s.dy;return {x:dx,y:dy,manual:true}}
function setAnnotationOffsetFromPx(d,part,dx,dy){const s=annotationStore(d,part,true);s.manual=true;s.dxMm=dx/Math.max(scale*devicePixelRatio,1e-9);s.dyMm=dy/Math.max(scale*devicePixelRatio,1e-9);delete s.dx;delete s.dy}
function registerLabelHit(d,part,rect,baseRect,anchor=null){if(!d._labelHits)d._labelHits=[];d._labelHits.push({part,rect:{...rect},baseRect:{...baseRect},anchor:anchor?{...anchor}:null})}
function getLabelLayoutForDimension(d,anchor,lines){const size=dimLabelSize(d),st=dimensionStyleFor(d);ctx.save();ctx.font=`${size*devicePixelRatio}px Consolas, monospace`;const pad=Math.max(3,size*.28)*devicePixelRatio,lineH=(size+2)*devicePixelRatio,w=Math.max(...lines.map(t=>ctx.measureText(t).width))+pad*2,h=lineH*lines.length+pad*2;ctx.restore();const keys=['tr','br','tl','bl','rt','lt'];let best=null;for(const key of keys){const pos=candidateLabelTopLeft(anchor,w,h,key),cand={x:pos.x,y:pos.y,w,h,key};const s=scoreLabelPlacement(cand,anchor);if(!best||s<best.s)best={rect:cand,s}}const baseRect={...best.rect},off=annotationOffsetPx(d,'readout'),manual=off.manual;let rect={x:baseRect.x+off.x,y:baseRect.y+off.y,w,h,key:manual?'manual':baseRect.key};const view=viewportRectPx();rect.x=clamp(rect.x,2*devicePixelRatio,Math.max(2*devicePixelRatio,view.w-rect.w-2*devicePixelRatio));rect.y=clamp(rect.y,2*devicePixelRatio,Math.max(2*devicePixelRatio,view.h-rect.h-2*devicePixelRatio));const center={x:rect.x+rect.w/2,y:rect.y+rect.h/2};return {rect,baseRect,center,w,h,pad,lineH,size,color:st.color,manual,anchor,lines}}
function leaderPointOnRect(anchor,rect){return {x:clamp(anchor.x,rect.x,rect.x+rect.w),y:clamp(anchor.y,rect.y,rect.y+rect.h)}}
function findDimensionById(id){return dimensions.find(d=>ensureDimId(d)===id)||null}
function canvasCoordinateMetrics(){
  const r=canvas.getBoundingClientRect();
  const dpr=Math.max(1e-9,Number(devicePixelRatio)||1);
  const logicalW=Math.max(1,canvas.width/dpr),logicalH=Math.max(1,canvas.height/dpr);
  const cssW=Math.max(1e-9,r.width),cssH=Math.max(1e-9,r.height);
  return {r,dpr,logicalW,logicalH,cssW,cssH,sx:logicalW/cssW,sy:logicalH/cssH};
}
function canvasLogicalPoint(e){
  const m=canvasCoordinateMetrics();
  return {x:(e.clientX-m.r.left)*m.sx,y:(e.clientY-m.r.top)*m.sy,metrics:m};
}
function canvasDevicePoint(e){
  const m=canvasCoordinateMetrics();
  return {x:(e.clientX-m.r.left)*(canvas.width/m.cssW),y:(e.clientY-m.r.top)*(canvas.height/m.cssH)};
}
function findDimensionLabelHit(point){const x=point.x,y=point.y;for(let i=dimensions.length-1;i>=0;i--){const d=dimensions[i];if(!measurementVisibleInViewer(d))continue;const hits=d._labelHits||[];for(let j=hits.length-1;j>=0;j--){const h=hits[j],r=h.rect;if(x>=r.x&&x<=r.x+r.w&&y>=r.y&&y<=r.y+r.h)return {d,part:h.part,rect:r,baseRect:h.baseRect,anchor:h.anchor,grab:{x:x-r.x,y:y-r.y}}}}return null}
function drawLabelBox(layout,d){const {rect,baseRect,pad,lineH,size,color,manual,anchor,lines}=layout;ctx.save();if(manual){const lead=leaderPointOnRect(anchor,rect);ctx.strokeStyle='rgba(255,255,255,.25)';ctx.lineWidth=Math.max(1*devicePixelRatio,dimensionLineWidthPx(d)*.9);ctx.setLineDash([4*devicePixelRatio,3*devicePixelRatio]);ctx.beginPath();ctx.moveTo(anchor.x,anchor.y);ctx.lineTo(lead.x,lead.y);ctx.stroke();ctx.setLineDash([])}ctx.fillStyle='rgba(0,0,0,.80)';ctx.fillRect(rect.x,rect.y,rect.w,rect.h);ctx.strokeStyle=color;ctx.lineWidth=Math.max(1*devicePixelRatio,dimensionLineWidthPx(d));ctx.strokeRect(rect.x,rect.y,rect.w,rect.h);ctx.fillStyle=color;ctx.font=`${size*devicePixelRatio}px Consolas, monospace`;for(let i=0;i<lines.length;i++)ctx.fillText(lines[i],rect.x+pad,rect.y+pad+size*devicePixelRatio+i*lineH);ctx.restore();registerLabelHit(d,'readout',rect,baseRect,anchor)}
function textMetricsBox(text,size,rotated=false){ctx.save();ctx.font=`${size*devicePixelRatio}px Consolas, monospace`;const tw=ctx.measureText(text).width,th=(size+4)*devicePixelRatio;ctx.restore();return rotated?{w:th,h:tw}:{w:tw,h:th}}


function arrowDefaultSide(part){if(part==='radial'||part==='width')return 'top';if(part==='height')return 'left';return 'top'}
function radialOutwardSide(d){const t=d?.target,b=project?.summary?.bounds;if(!t||!b||!Number.isFinite(Number(t.x)))return 'left';const dl=Math.abs(Number(t.x)-Number(b.minX)),dr=Math.abs(Number(b.maxX)-Number(t.x));return dl<=dr?'left':'right'}
function arrowAllowedSides(d,part){if(part==='radial')return ['top','right','bottom','left'];if(part==='width')return ['top','bottom'];if(part==='height')return ['left','right'];return []}
function arrowPlacement(d,part){const s=annotationStore(d,part,true),allowed=arrowAllowedSides(d,part),fallback=arrowDefaultSide(part);if(!allowed.includes(s.side))s.side=fallback;const offsetMm=Math.max(0,Number(s.offsetMm)||0);s.offsetMm=offsetMm;return {side:s.side,offsetMm,offsetPx:offsetMm*scale*devicePixelRatio}}
function setArrowPlacementOffset(d,part,offsetPx){const s=annotationStore(d,part,true);s.manual=true;s.offsetMm=Math.max(0,Number(offsetPx)||0)/Math.max(scale*devicePixelRatio,1e-9);delete s.dx;delete s.dy;delete s.dxMm;delete s.dyMm}
function cycleArrowPlacement(d,part){const allowed=arrowAllowedSides(d,part);if(!allowed.length)return false;const s=annotationStore(d,part,true),cur=allowed.includes(s.side)?s.side:arrowDefaultSide(part),i=allowed.indexOf(cur);s.side=allowed[(i+1)%allowed.length];s.offsetMm=0;s.manual=true;return true}
function cycleSelectedArrowDimension(){if(!selectedAnnotation)return false;const d=findDimensionById(selectedAnnotation.id);if(!d||!['radial','width','height'].includes(selectedAnnotation.part))return false;if(!cycleArrowPlacement(d,selectedAnnotation.part))return false;markViewerDocumentDirty('dimension arrow placement');draw();updateInspector();msg(`Oklu ölçü yönü: ${arrowPlacement(d,selectedAnnotation.part).side}. Space ile dışarı bakan yönler arasında değiştir.`);return true}
function updateArrowDrag(d,part,pt,grab,hit){const desiredX=pt.x-grab.x,desiredY=pt.y-grab.y,dx=desiredX-hit.baseRect.x,dy=desiredY-hit.baseRect.y,side=arrowPlacement(d,part).side;let outward=0;if(viewOrientationActive()&&d?.kind==='wl'&&d?.target&&['width','height'].includes(part)&&hit?.anchor){const t=d.target,c=worldToDevicePoint({x:(t.minX+t.maxX)/2,y:(t.minY+t.maxY)/2}),vx=hit.anchor.x-c.x,vy=hit.anchor.y-c.y,len=Math.hypot(vx,vy)||1;outward=dx*(vx/len)+dy*(vy/len)}else if(side==='top')outward=-dy;else if(side==='bottom')outward=dy;else if(side==='left')outward=-dx;else if(side==='right')outward=dx;setArrowPlacementOffset(d,part,outward)}

function drawDimensions(){const all=dimensions.filter(measurementVisibleInViewer);if(measureStart&&measureHover)all.push({a:measureStart,b:measureHover,temp:true,kind:measureKind,style:snapshotDimensionStyle()});for(const d of all){ensureDimId(d);d._labelHits=[];const kind=d.kind||'free',selected=!d.temp&&selectedDims.has(d._did);if(kind==='wl'&&d.target){(viewOrientationActive()?drawOrientedSizeDimension:drawSizeDimension)(d,selected);continue}if((kind==='diameter'||kind==='radius')&&d.target){drawRadialDimension(d,selected);continue}const st=dimensionStyleFor(d),color=st.color,end=effectiveMeasureEnd(d.a,d.b,kind),p1=worldToDevicePoint(d.a),p2=worldToDevicePoint(end),x1=p1.x,y1=p1.y,x2=p2.x,y2=p2.y,m=measureValues(d.a,d.b,kind);ctx.save();ctx.globalAlpha=1;if(selected){ctx.strokeStyle='#facc15';ctx.lineWidth=Math.max(5*devicePixelRatio,dimensionLineWidthPx(d)+3*devicePixelRatio);ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke()}ctx.strokeStyle=color;ctx.fillStyle=color;ctx.lineWidth=dimensionLineWidthPx(d);ctx.setLineDash(d.temp?[6*devicePixelRatio,4*devicePixelRatio]:[]);ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();ctx.setLineDash([]);drawCross(x1,y1,selected?'#facc15':color);drawCross(x2,y2,selected?'#facc15':color);drawMeasureReadout({x:x2,y:y2},m,d,kind);ctx.restore()}}
function drawMeasureReadout(anchor,m,d,kind='free'){const lines=dimensionLabelLines(m,d,kind),layout=getLabelLayoutForDimension(d,anchor,lines);drawLabelBox(layout,d)}
function drawVerticalDimensionLabel(x,y,text,color,size,side='left'){ctx.save();ctx.translate(x,y);ctx.rotate(-Math.PI/2);ctx.font=`${size*devicePixelRatio}px Consolas, monospace`;ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillStyle=color;ctx.fillText(text,0,0);ctx.restore()}
function drawRadialDimension(d,selected=false){
  const t=d.target,kind=d.kind,cp=worldToDevicePoint({x:t.x,y:t.y}),cx=cp.x,cy=cp.y,o=normalizeViewOrientation(),swap=o.rotation===90||o.rotation===270,rx=(swap?(t.ry||t.r||0):(t.rx||t.r||0))*scale*devicePixelRatio,ry=(swap?(t.rx||t.r||0):(t.ry||t.r||0))*scale*devicePixelRatio;
  const size=dimLabelSize(d),gap=(size+12)*devicePixelRatio,color=dimensionStyleFor(d).color,label=kind==='diameter'?`Ø ${formatMm(radialMeasurementRadius(d)*2)}`:`R ${formatMm(radialMeasurementRadius(d))}`;
  const place=arrowPlacement(d,'radial'),vertical=(d.radialAxis==='y')!==swap,side=Math.abs((t.rx||0)-(t.ry||0))>1e-12?(vertical?(['left','right'].includes(place.side)?place.side:'left'):(['top','bottom'].includes(place.side)?place.side:'top')):place.side,extra=place.offsetPx;
  ctx.save();ctx.globalAlpha=1;
  if(selected){ctx.strokeStyle='#facc15';ctx.lineWidth=Math.max(5*devicePixelRatio,dimensionLineWidthPx(d)+3*devicePixelRatio);ctx.beginPath();ctx.ellipse(cx,cy,Math.max(1,rx+3*devicePixelRatio),Math.max(1,ry+3*devicePixelRatio),0,0,Math.PI*2);ctx.stroke()}
  ctx.strokeStyle=color;ctx.fillStyle=color;ctx.lineWidth=dimensionLineWidthPx(d);ctx.beginPath();ctx.ellipse(cx,cy,Math.max(1,rx),Math.max(1,ry),0,0,Math.PI*2);ctx.stroke();drawCross(cx,cy,selected?'#facc15':color);
  const boxH=textMetricsBox(label,size,false),boxV=textMetricsBox(label,size,true);let rect,baseRect;
  if(side==='top'||side==='bottom'){
    const dir=side==='top'?-1:1,lineY=cy+dir*(ry+gap+extra),x1=cx-rx,x2=cx+rx,edgeY=cy+dir*(ry+5*devicePixelRatio);
    ctx.beginPath();ctx.moveTo(x1,edgeY);ctx.lineTo(x1,lineY);ctx.moveTo(x2,edgeY);ctx.lineTo(x2,lineY);ctx.moveTo(x1,lineY);ctx.lineTo(x2,lineY);ctx.stroke();
    drawArrow(x1,lineY,1,color,size);drawArrow(x2,lineY,-1,color,size);
    const textY=side==='top'?lineY-4*devicePixelRatio:lineY+boxH.h+4*devicePixelRatio;drawDimLabel((x1+x2)/2,textY,label,color,size);
    const baseLineY=cy+dir*(ry+gap),baseTextY=side==='top'?baseLineY-4*devicePixelRatio:baseLineY+boxH.h+4*devicePixelRatio;
    baseRect={x:cx-boxH.w/2,y:baseTextY-boxH.h,w:boxH.w,h:boxH.h};rect={x:cx-boxH.w/2,y:textY-boxH.h,w:boxH.w,h:boxH.h};
  }else{
    const dir=side==='left'?-1:1,lineX=cx+dir*(rx+gap+extra),y1=cy-ry,y2=cy+ry,edgeX=cx+dir*(rx+5*devicePixelRatio);
    ctx.beginPath();ctx.moveTo(edgeX,y1);ctx.lineTo(lineX,y1);ctx.moveTo(edgeX,y2);ctx.lineTo(lineX,y2);ctx.moveTo(lineX,y1);ctx.lineTo(lineX,y2);ctx.stroke();
    drawArrowVector(lineX,y1,0,1,color,size);drawArrowVector(lineX,y2,0,-1,color,size);
    const textGap=4*devicePixelRatio,textCx=lineX+dir*(boxV.w/2+textGap);drawVerticalDimensionLabel(textCx,cy,label,color,size,side);
    const baseLineX=cx+dir*(rx+gap),baseTextCx=baseLineX+dir*(boxV.w/2+textGap);
    baseRect={x:baseTextCx-boxV.w/2,y:cy-boxV.h/2,w:boxV.w,h:boxV.h};rect={x:textCx-boxV.w/2,y:cy-boxV.h/2,w:boxV.w,h:boxV.h};
  }
  registerLabelHit(d,'radial',rect,baseRect,{x:cx,y:cy});ctx.restore();
}
function drawOrientedSizeDimension(d,selected=false){
  const t=d.target,color=dimensionStyleFor(d).color,sel='#facc15',size=dimLabelSize(d),pad=(size+6)*devicePixelRatio,tick=Math.max(3,Math.min(6,size*.4))*devicePixelRatio;
  const p=(x,y)=>worldToDevicePoint({x,y}),corners=[p(t.minX,t.minY),p(t.maxX,t.minY),p(t.maxX,t.maxY),p(t.minX,t.maxY)],center=p((t.minX+t.maxX)/2,(t.minY+t.maxY)/2);
  const segmentDimension=(part,a,b,text,place)=>{const mx=(a.x+b.x)/2,my=(a.y+b.y)/2,odx=mx-center.x,ody=my-center.y,olen=Math.hypot(odx,ody)||1,nx=odx/olen,ny=ody/olen,dx=b.x-a.x,dy=b.y-a.y,len=Math.hypot(dx,dy)||1,ux=dx/len,uy=dy/len,extra=Number(place?.offsetPx)||0,lineOff=pad+extra,ax=a.x+nx*lineOff,ay=a.y+ny*lineOff,bx=b.x+nx*lineOff,by=b.y+ny*lineOff,aeX=a.x+nx*tick,aeY=a.y+ny*tick,beX=b.x+nx*tick,beY=b.y+ny*tick;
    ctx.beginPath();ctx.moveTo(aeX,aeY);ctx.lineTo(ax,ay);ctx.moveTo(beX,beY);ctx.lineTo(bx,by);ctx.moveTo(ax,ay);ctx.lineTo(bx,by);ctx.stroke();drawArrowVector(ax,ay,ux,uy,color,size);drawArrowVector(bx,by,-ux,-uy,color,size);
    const box=textMetricsBox(text,size,false),textCx=(ax+bx)/2+nx*(box.h*.55+3*devicePixelRatio),textCy=(ay+by)/2+ny*(box.h*.55+3*devicePixelRatio);drawDimLabel(textCx,textCy+box.h*.45,text,color,size);const rect={x:textCx-box.w/2,y:textCy-box.h/2,w:box.w,h:box.h};
    const baseOff=pad,baseCx=(a.x+b.x)/2+nx*(baseOff+box.h*.55+3*devicePixelRatio),baseCy=(a.y+b.y)/2+ny*(baseOff+box.h*.55+3*devicePixelRatio),baseRect={x:baseCx-box.w/2,y:baseCy-box.h/2,w:box.w,h:box.h};registerLabelHit(d,part,rect,baseRect,{x:mx,y:my});
  };
  const wPlace=arrowPlacement(d,'width'),hPlace=arrowPlacement(d,'height'),wTop=wPlace.side!=='bottom',hLeft=hPlace.side!=='right';
  const wa=wTop?corners[3]:corners[0],wb=wTop?corners[2]:corners[1],ha=hLeft?corners[0]:corners[1],hb=hLeft?corners[3]:corners[2];
  ctx.save();ctx.globalAlpha=1;if(selected){ctx.strokeStyle=sel;ctx.lineWidth=Math.max(4*devicePixelRatio,dimensionLineWidthPx(d)+3*devicePixelRatio);ctx.beginPath();ctx.moveTo(corners[0].x,corners[0].y);for(let i=1;i<4;i++)ctx.lineTo(corners[i].x,corners[i].y);ctx.closePath();ctx.stroke()}ctx.strokeStyle=color;ctx.fillStyle=color;ctx.lineWidth=dimensionLineWidthPx(d);segmentDimension('width',wa,wb,formatCompactMm(t.w),wPlace);segmentDimension('height',ha,hb,formatCompactMm(t.h),hPlace);drawCross(center.x,center.y,selected?sel:color);ctx.restore();
}
function drawSizeDimension(d,selected=false){
  const t=d.target,x1=tx(t.minX),x2=tx(t.maxX),yTop=ty(t.maxY),yBot=ty(t.minY),cx=(x1+x2)/2,cy=(yTop+yBot)/2;
  const color=dimensionStyleFor(d).color,sel='#facc15',size=dimLabelSize(d),pad=(size+6)*devicePixelRatio,tick=Math.max(3,Math.min(6,size*.4))*devicePixelRatio;
  const wText=`${formatCompactMm(t.w)}`,hText=`${formatCompactMm(t.h)}`,wPlace=arrowPlacement(d,'width'),hPlace=arrowPlacement(d,'height');
  ctx.save();ctx.globalAlpha=1;
  if(selected){ctx.strokeStyle=sel;ctx.lineWidth=Math.max(4*devicePixelRatio,dimensionLineWidthPx(d)+3*devicePixelRatio);ctx.strokeRect(Math.min(x1,x2)-3*devicePixelRatio,Math.min(yTop,yBot)-3*devicePixelRatio,Math.abs(x2-x1)+6*devicePixelRatio,Math.abs(yBot-yTop)+6*devicePixelRatio)}
  ctx.strokeStyle=color;ctx.fillStyle=color;ctx.lineWidth=dimensionLineWidthPx(d);
  const wDir=wPlace.side==='bottom'?1:-1,wEdge=wPlace.side==='bottom'?yBot:yTop,wLine=wEdge+wDir*(pad+wPlace.offsetPx),wExt=wEdge+wDir*tick;
  ctx.beginPath();ctx.moveTo(x1,wExt);ctx.lineTo(x1,wLine);ctx.moveTo(x2,wExt);ctx.lineTo(x2,wLine);ctx.moveTo(x1,wLine);ctx.lineTo(x2,wLine);ctx.stroke();
  drawArrow(x1,wLine,1,color,size);drawArrow(x2,wLine,-1,color,size);
  const wBox=textMetricsBox(wText,size,false),wTextY=wPlace.side==='top'?wLine-2*devicePixelRatio:wLine+wBox.h+2*devicePixelRatio;drawDimLabel(cx,wTextY,wText,color,size);
  const wBaseLine=(wPlace.side==='bottom'?yBot:yTop)+wDir*pad,wBaseTextY=wPlace.side==='top'?wBaseLine-2*devicePixelRatio:wBaseLine+wBox.h+2*devicePixelRatio;
  const wBase={x:cx-wBox.w/2,y:wBaseTextY-wBox.h,w:wBox.w,h:wBox.h},wRect={x:cx-wBox.w/2,y:wTextY-wBox.h,w:wBox.w,h:wBox.h};registerLabelHit(d,'width',wRect,wBase,{x:cx,y:wEdge});
  const hDir=hPlace.side==='right'?1:-1,hEdge=hPlace.side==='right'?x2:x1,hLine=hEdge+hDir*(pad+hPlace.offsetPx),hExt=hEdge+hDir*tick;
  ctx.beginPath();ctx.moveTo(hExt,yTop);ctx.lineTo(hLine,yTop);ctx.moveTo(hExt,yBot);ctx.lineTo(hLine,yBot);ctx.moveTo(hLine,yTop);ctx.lineTo(hLine,yBot);ctx.stroke();
  drawArrowVector(hLine,yTop,0,1,color,size);drawArrowVector(hLine,yBot,0,-1,color,size);
  const hBox=textMetricsBox(hText,size,true),textGap=4*devicePixelRatio,hTextCx=hLine+hDir*(hBox.w/2+textGap);drawVerticalDimensionLabel(hTextCx,cy,hText,color,size,hPlace.side);
  const hBaseLine=(hPlace.side==='right'?x2:x1)+hDir*pad,hBaseCx=hBaseLine+hDir*(hBox.w/2+textGap);
  const hBase={x:hBaseCx-hBox.w/2,y:cy-hBox.h/2,w:hBox.w,h:hBox.h},hRect={x:hTextCx-hBox.w/2,y:cy-hBox.h/2,w:hBox.w,h:hBox.h};registerLabelHit(d,'height',hRect,hBase,{x:hEdge,y:cy});
  drawCross(cx,cy,selected?sel:color);ctx.restore();
}
function drawArrowVector(x,y,dx,dy,color,sizePx=null){const len=Math.hypot(dx,dy)||1,ux=dx/len,uy=dy/len,nx=-uy,ny=ux,s=Math.max(4,Math.min(9,(sizePx||dimLabelSize())*.42))*devicePixelRatio,bx=x+ux*s,by=y+uy*s;ctx.save();ctx.fillStyle=color;ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(bx+nx*s*.45,by+ny*s*.45);ctx.lineTo(bx-nx*s*.45,by-ny*s*.45);ctx.closePath();ctx.fill();ctx.restore()}
function drawArrow(x,y,dir,color,sizePx=null){drawArrowVector(x,y,dir,0,color,sizePx)}
function dimLabelSize(d=null){return dimensionFontPx(d)}
function drawDimLabel(x,y,text,color,sizePx=null){const size=sizePx||dimLabelSize();ctx.save();ctx.font=`${size*devicePixelRatio}px Consolas, monospace`;ctx.textAlign='center';ctx.textBaseline='bottom';ctx.fillStyle=color;ctx.fillText(text,x,y);ctx.restore()}
function formatCompactMm(v){const d=unitMode==='inch'?4:3;return `${formatUnitValue(v,d)} ${unitShortName()}`}
function formatMm(v){return formatUnit(v)}
function drawCross(x,y,color){ctx.save();ctx.strokeStyle=color;ctx.lineWidth=1.3*devicePixelRatio;const s=6*devicePixelRatio;ctx.beginPath();ctx.moveTo(x-s,y);ctx.lineTo(x+s,y);ctx.moveTo(x,y-s);ctx.lineTo(x,y+s);ctx.stroke();ctx.restore()}
function snapKindLabel(kind){return kind==='center'||kind==='origin'?'Merkez':kind==='corner'?'Köşe':kind==='midpoint'||kind==='edge'?'Kenar ortası':'Referans'}
function drawSnapCandidate(c,active=false){
  const p=worldToDevicePoint(c),x=p.x,y=p.y,kind=c.kind||'corner',s=(active?13:(kind==='center'||kind==='origin'?10:7))*devicePixelRatio,color=active?'#facc15':'#22d3ee';
  if(x<-s||y<-s||x>canvas.width+s||y>canvas.height+s)return;
  ctx.save();ctx.globalAlpha=active?1:.92;ctx.strokeStyle=color;ctx.fillStyle=active?'rgba(250,204,21,.22)':'rgba(34,211,238,.12)';ctx.lineWidth=(active?2:1.35)*devicePixelRatio;
  ctx.beginPath();
  if(kind==='center'||kind==='origin')ctx.arc(x,y,s*.43,0,Math.PI*2);
  else if(kind==='midpoint'||kind==='edge'){ctx.moveTo(x,y-s*.5);ctx.lineTo(x+s*.5,y);ctx.lineTo(x,y+s*.5);ctx.lineTo(x-s*.5,y);ctx.closePath()}
  else ctx.rect(x-s*.5,y-s*.5,s,s);
  ctx.fill();ctx.stroke();
  if(kind==='center'||kind==='origin'||active){const arm=s*.82;ctx.beginPath();ctx.moveTo(x-arm,y);ctx.lineTo(x+arm,y);ctx.moveTo(x,y-arm);ctx.lineTo(x,y+arm);ctx.stroke()}
  ctx.restore();
}
function drawSnapMarker(){if(mode!=='measure'||measureCameraMotion)return;const candidates=(snapGuide?.candidates||[]).slice(0,4);for(const c of candidates){if(snapMarker&&Math.abs(c.x-snapMarker.x)<1e-8&&Math.abs(c.y-snapMarker.y)<1e-8)continue;drawSnapCandidate(c,false)}if(snapMarker)drawSnapCandidate(snapMarker,true)}
function drawSelectionBox(){if(!selectBox?.active)return;const r=normalRect(selectBox.start,selectBox.end),x=r.x*devicePixelRatio,y=r.y*devicePixelRatio,w=r.w*devicePixelRatio,h=r.h*devicePixelRatio;ctx.save();ctx.fillStyle='rgba(96,165,250,.12)';ctx.strokeStyle='rgba(96,165,250,.95)';ctx.lineWidth=1.2*devicePixelRatio;ctx.setLineDash([5*devicePixelRatio,4*devicePixelRatio]);ctx.fillRect(x,y,w,h);ctx.strokeRect(x,y,w,h);ctx.restore()}
function drawZoomWindowBox(){if(!zoomWindowBox?.active)return;const r=normalRect(zoomWindowBox.start,zoomWindowBox.end),x=r.x*devicePixelRatio,y=r.y*devicePixelRatio,w=r.w*devicePixelRatio,h=r.h*devicePixelRatio;ctx.save();ctx.fillStyle='rgba(34,211,238,.10)';ctx.strokeStyle='#22d3ee';ctx.lineWidth=1.4*devicePixelRatio;ctx.setLineDash([7*devicePixelRatio,4*devicePixelRatio]);ctx.fillRect(x,y,w,h);ctx.strokeRect(x,y,w,h);ctx.restore()}
function ensureDimId(d){if(!d._did)d._did=++nextDimId;return d._did}
function normalRect(a,b){const x=Math.min(a.x,b.x),y=Math.min(a.y,b.y),w=Math.abs(a.x-b.x),h=Math.abs(a.y-b.y);return {x,y,w,h,x2:x+w,y2:y+h}}
function rectIntersects(a,b){return a.x<=b.x2&&a.x2>=b.x&&a.y<=b.y2&&a.y2>=b.y}
function dimScreenBounds(d){const pad=10;let base;if(d.kind==='wl'&&d.target){const r=worldBoundsToCssRect(d.target),pad2=(dimLabelSize(d)+20);base={x:r.x-pad2,y:r.y-pad2,x2:r.x2+pad2,y2:r.y2+pad2}}else if((d.kind==='diameter'||d.kind==='radius')&&d.target){const t=d.target,cp=worldToCssPoint({x:t.x,y:t.y}),o=normalizeViewOrientation(),swap=o.rotation===90||o.rotation===270,rx=(swap?(t.ry||t.r||0):(t.rx||t.r||0))*scale,ry=(swap?(t.rx||t.r||0):(t.ry||t.r||0))*scale,top=cp.y-ry-(dimLabelSize(d)+16);base={x:cp.x-rx-pad,y:top-pad,x2:cp.x+rx+pad,y2:cp.y+ry+pad}}else{const kind=d.kind||'free',end=effectiveMeasureEnd(d.a,d.b,kind),p1=worldToCssPoint(d.a),p2=worldToCssPoint(end);base={x:Math.min(p1.x,p2.x)-pad,y:Math.min(p1.y,p2.y)-pad,x2:Math.max(p1.x,p2.x)+pad,y2:Math.max(p1.y,p2.y)+pad}}if(d._labelRect){base.x=Math.min(base.x,d._labelRect.x/devicePixelRatio);base.y=Math.min(base.y,d._labelRect.y/devicePixelRatio);base.x2=Math.max(base.x2,(d._labelRect.x+d._labelRect.w)/devicePixelRatio);base.y2=Math.max(base.y2,(d._labelRect.y+d._labelRect.h)/devicePixelRatio)}return base}
function selectDimensionsInBox(box,add=false){if(!add)selectedDims.clear();const r=normalRect(box.start,box.end);let count=0;for(const d of dimensions){ensureDimId(d);if(!measurementVisibleInViewer(d))continue;if(rectIntersects(r,dimScreenBounds(d))){selectedDims.add(d._did);count++}}msg(count?`${count} dimension seçildi. Delete ile sil.`:'Seçim alanında dimension yok.');draw();updateInspector()}
function deleteSelectedDimensions(){if(selectedDims.size){const before=dimensions.length;dimensions=dimensions.filter(d=>!selectedDims.has(ensureDimId(d)));const removed=before-dimensions.length;selectedDims.clear();if(removed)markViewerDocumentDirty('dimension deleted');draw();updateInspector();msg(`${removed} dimension silindi.`);return true}return false}
const measureKindLabels={free:'Free',horizontal:'Horizontal',vertical:'Vertical',parallel:'Parallel',radius:'Radius',diameter:'Diameter',wl:'Width/Length',angle:'Angle',center:'Center',edge:'Edge'};
function setMeasureKind(kind){measureKind=kind;qs('#sdim').textContent=measureKindLabels[kind]||kind;updateDimensionButtons();if(mode==='measure')msg(`Dimension mode: ${measureKindLabels[kind]||kind}`);draw()}
function effectiveMeasureEnd(a,b,kind=measureKind){if(kind==='horizontal')return {x:b.x,y:a.y};if(kind==='vertical')return {x:a.x,y:b.y};return b}
function measureValues(a,b,kind=measureKind){const end=effectiveMeasureEnd(a,b,kind),dx=end.x-a.x,dy=end.y-a.y,dist=Math.hypot(dx,dy),angle=Math.atan2(dy,dx)*180/Math.PI;return {dx,dy,dist,angle}}
function updateMeasureStatus(a,b,kind=measureKind){qs('#sdim').textContent=measureKindLabels[kind]||kind;const m=a&&b?measureValues(a,b,kind):{dx:0,dy:0,dist:0,angle:0};qs('#sdist').textContent=formatUnitValue(m.dist);qs('#sdx').textContent=formatUnitValue(m.dx);qs('#sdy').textContent=formatUnitValue(m.dy);qs('#sang').textContent=`${m.angle.toFixed(3)}°`}
function updateRadialStatus(t,kind){qs('#sdim').textContent=measureKindLabels[kind]||kind;const v=kind==='diameter'?t.rx*2:t.rx;qs('#sdist').textContent=formatUnitValue(v);qs('#sdx').textContent=formatUnitValue(0);qs('#sdy').textContent=formatUnitValue(0);qs('#sang').textContent='0.000°'}
function updateSizeStatus(t){qs('#sdim').textContent='Width/Length';qs('#sdist').textContent=formatUnitValue(Math.hypot(t.w,t.h));qs('#sdx').textContent=formatUnitValue(t.w);qs('#sdy').textContent=formatUnitValue(t.h);qs('#sang').textContent='0.000°'}
function syncMeasurementTrayPosition(){const tray=qs('#measurementTray'),toolbar=qs('.toolbar'),canvasArea=qs('.canvasWrap');if(!tray||tray.hidden||!toolbar)return;const r=toolbar.getBoundingClientRect(),c=canvasArea?.getBoundingClientRect();const left=Math.max(8,Math.round((c?.left??r.left)+8)),width=Math.max(280,Math.round((c?.width??(innerWidth-left))-16));tray.style.setProperty('--measurement-tray-top',`${Math.round(r.bottom+5)}px`);tray.style.setProperty('--measurement-tray-left',`${left}px`);tray.style.setProperty('--measurement-tray-max-width',`${width}px`)}
function updateDimensionButtons(){const activeMeasure=mode==='measure';document.body.classList.toggle('measurementToolsOpen',activeMeasure);const tray=qs('#measurementTray'),tools=qs('#dimTools'),styles=qs('#dimStyleTools');if(tray)tray.hidden=!activeMeasure;if(tools)tools.hidden=!activeMeasure;if(styles)styles.hidden=!activeMeasure;qsa('.dimBtn').forEach(b=>{b.disabled=!activeMeasure;b.classList.toggle('on',activeMeasure&&b.dataset.dim===measureKind)});if(activeMeasure)requestAnimationFrame(syncMeasurementTrayPosition)}
function updateSmartSnapState(result=null){
  const el=qs('#smartSnapState');if(!el)return;
  const c=result?.snapped?result.point:null,key=c?`${c.kind}|${c.x.toFixed(6)}|${c.y.toFixed(6)}`:(result?.guideObject?'guide':'idle');if(key===smartSnapUiKey)return;smartSnapUiKey=key;
  el.classList.toggle('active',!!c);el.classList.toggle('guide',!c&&!!result?.guideObject);
  el.textContent=c?`${snapKindLabel(c.kind)} · X ${formatUnitValue(c.x)}  Y ${formatUnitValue(c.y)}`:result?.guideObject?'Referans seçmek için camgöbeği işarete yaklaş':'Objenin merkez, köşe veya kenarına yaklaş';
}
function canvasPoint(e,opt={}){
  const p=canvasLogicalPoint(e),x=p.x,y=p.y;
  const raw=cssToWorldPoint(x,y);
  if(mode!=='measure'||opt.deferSnap)return {px:x,py:y,raw,mm:raw,snapped:false};
  const snap=snapPoint(raw);snapMarker=snap.snapped?snap.point:null;snapGuide=snap.guideObject?{object:snap.guideObject,candidates:snap.candidates||[]}:null;updateSmartSnapState(snap);
  const src=snap.layer||layer(active),point={...snap.point,layerId:src?.id||active||null,layer:src?.name||'',referenceKind:snap.point?.kind||(snap.snapped?'reference':'free')};
  return {px:x,py:y,raw,mm:point,snapped:snap.snapped,layer:src||null};
}
function screenCandidateDistance(c,px,py){const q=worldToCssPoint(c);return Math.hypot(q.x-px,q.y-py)}
function screenBoundsDistance(o,px,py){const b=objBounds(o);if(!b)return Infinity;const pts=[worldToCssPoint({x:b.minX,y:b.minY}),worldToCssPoint({x:b.maxX,y:b.minY}),worldToCssPoint({x:b.maxX,y:b.maxY}),worldToCssPoint({x:b.minX,y:b.maxY})],xs=pts.map(p=>p.x),ys=pts.map(p=>p.y),dx=Math.max(Math.min(...xs)-px,0,px-Math.max(...xs)),dy=Math.max(Math.min(...ys)-py,0,py-Math.max(...ys));return Math.hypot(dx,dy)}
function preferredSnapCandidates(candidates){if(measureKind==='center'){const centers=candidates.filter(c=>c.kind==='center'||c.kind==='origin');if(centers.length)return centers}if(measureKind==='edge'){const edges=candidates.filter(c=>c.kind!=='center'&&c.kind!=='origin');if(edges.length)return edges}return candidates}
function nearestSnapCandidate(candidates,px,py){let best=null,bestD=Infinity;for(const c of candidates){const d=screenCandidateDistance(c,px,py);if(d<bestD){bestD=d;best=c}}return {candidate:best,distance:bestD}}
function nearestDisplayCandidates(candidates,px,py,maxCount=4){
  const out=[];for(const c of candidates){const d=screenCandidateDistance(c,px,py);let at=out.length;while(at>0&&d<out[at-1].d)at--;out.splice(at,0,{c,d});if(out.length>maxCount)out.pop()}return out.map(x=>x.c)
}
function snapPoint(p,opt={}){
  if(!project)return {point:p,snapped:false,candidates:[],guideObject:null};
  const sp=worldToCssPoint(p),px=sp.x,py=sp.y,limit=18,displayLimit=Math.max(0,Number(opt.displayLimit??4));let chosen=null;
  for(const item of nearbySnapObjects(p,limit/Math.max(scale,1e-6))){
    const o=item.o,boundsD=screenBoundsDistance(o,px,py);if(boundsD>limit)continue;
    // Generate snap geometry only after the cheap screen-bounds rejection. Dense
    // zoomed-in areas used to allocate hundreds of polygon points for objects
    // that could never win the snap.
    const candidates=snapCandidates(o);if(!candidates.length)continue;
    const preferred=opt.allCandidates?candidates:preferredSnapCandidates(candidates),near=nearestSnapCandidate(preferred,px,py),b=objBounds(o),area=b?Math.max(0,(b.maxX-b.minX)*(b.maxY-b.minY)*scale*scale):0,score=near.distance+boundsD*.2+Math.sqrt(area)*.001;
    if(!chosen||score<chosen.score)chosen={...item,candidates,preferred,nearest:near.distance,score};
  }
  if(!chosen)return {point:p,snapped:false,candidates:[],guideObject:null};
  const near=nearestSnapCandidate(chosen.preferred,px,py),active=near.distance<=limit+.0001?near.candidate:null,displayCandidates=displayLimit?nearestDisplayCandidates(chosen.candidates,px,py,displayLimit):[];
  return active?{point:{...active,kind:active.kind||'corner'},snapped:true,candidates:displayCandidates,guideObject:chosen.o,layer:chosen.l}:{point:p,snapped:false,candidates:displayCandidates,guideObject:chosen.o,layer:chosen.l};
}
let measureSnapHoverRaf=0,measureSnapHoverPending=null,measureSnapVisualKey='';
// Measurement snap is intentionally suspended while the camera is moving.
// Wheel/pan must stay a pure V2 camera operation; after the gesture settles we
// perform one fresh snap lookup at the current cursor position.
let measureCameraMotion=false,measureCameraMotionTimer=0,measureLastPointerRaw=null;
const MEASURE_CAMERA_SNAP_QUIET_MS=110;
function snapVisualKey(snap){const a=snap?.snapped?snap.point:null,c=(snap?.candidates||[]).slice(0,4);return `${a?`${a.kind||''}:${a.x.toFixed(5)}:${a.y.toFixed(5)}`:'-'}|${c.map(x=>`${x.kind||''}:${x.x.toFixed(5)}:${x.y.toFixed(5)}`).join(';')}`}
function clearMeasureSnapHover(opt={}){
  if(measureSnapHoverRaf)cancelAnimationFrame(measureSnapHoverRaf);measureSnapHoverRaf=0;measureSnapHoverPending=null;
  if(opt.preserveVisual)return;
  snapMarker=null;snapGuide=null;measureSnapVisualKey='';if(opt.updateUi!==false)updateSmartSnapState(null);
}
function beginMeasureCameraMotion(){
  if(mode!=='measure')return;
  if(measureCameraMotionTimer)clearTimeout(measureCameraMotionTimer);measureCameraMotionTimer=0;
  if(!measureCameraMotion){measureCameraMotion=true;clearMeasureSnapHover({updateUi:false})}
  else if(measureSnapHoverRaf||measureSnapHoverPending)clearMeasureSnapHover({updateUi:false});
}
function finishMeasureCameraMotion(delay=MEASURE_CAMERA_SNAP_QUIET_MS){
  if(mode!=='measure'){measureCameraMotion=false;if(measureCameraMotionTimer)clearTimeout(measureCameraMotionTimer);measureCameraMotionTimer=0;return}
  if(measureCameraMotionTimer)clearTimeout(measureCameraMotionTimer);
  measureCameraMotionTimer=setTimeout(()=>{
    measureCameraMotionTimer=0;
    if(mode!=='measure'||dragging||middlePanning||smoothWheelRaf||smoothWheelAnchor){finishMeasureCameraMotion(36);return}
    measureCameraMotion=false;
    if(measureLastPointerRaw)queueMeasureSnapHover(measureLastPointerRaw);
    else updateSmartSnapState(null);
  },Math.max(0,Number(delay)||0));
}
function cancelMeasureCameraMotion(){if(measureCameraMotionTimer)clearTimeout(measureCameraMotionTimer);measureCameraMotionTimer=0;measureCameraMotion=false}
function queueMeasureSnapHover(raw){
  if(raw)measureLastPointerRaw=raw;
  if(measureCameraMotion||smoothWheelRaf||smoothWheelAnchor||dragging||middlePanning)return;
  measureSnapHoverPending=raw;if(measureSnapHoverRaf)return;
  measureSnapHoverRaf=requestAnimationFrame(()=>{
    measureSnapHoverRaf=0;const p=measureSnapHoverPending;measureSnapHoverPending=null;if(!p||mode!=='measure'||measureCameraMotion||smoothWheelRaf||smoothWheelAnchor||dragging||middlePanning)return;
    const snap=snapPoint(p,{displayLimit:4}),visualKey=snapVisualKey(snap),visualChanged=visualKey!==measureSnapVisualKey;measureSnapVisualKey=visualKey;
    snapMarker=snap.snapped?snap.point:null;snapGuide=snap.guideObject?{object:snap.guideObject,candidates:snap.candidates||[]}:null;updateSmartSnapState(snap);
    const src=snap.layer||layer(active),point={...snap.point,layerId:src?.id||active||null,layer:src?.name||'',referenceKind:snap.point?.kind||(snap.snapped?'reference':'free')};
    if(measureStart){measureHover=point;updateMeasureStatus(measureStart,measureHover);requestMeasurementOverlayDraw();return}
    // Before the first click the cursor itself is not part of the drawing. Repaint
    // only when the visible snap marker/guide actually changes; this removes the
    // subtle high-zoom "cursor drags the board" feeling without changing snap accuracy.
    if(visualChanged)requestMeasurementOverlayDraw();
  });
}
function objectNearScreenPoint(o,px,py,limit){const b=objBounds(o);if(!b)return false;const pts=[worldToCssPoint({x:b.minX,y:b.minY}),worldToCssPoint({x:b.maxX,y:b.minY}),worldToCssPoint({x:b.maxX,y:b.maxY}),worldToCssPoint({x:b.minX,y:b.maxY})],xs=pts.map(p=>p.x),ys=pts.map(p=>p.y);return px>=Math.min(...xs)-limit&&px<=Math.max(...xs)+limit&&py>=Math.min(...ys)-limit&&py<=Math.max(...ys)+limit}
function objectBoundsMm(o){return objBounds(o)||{minX:0,minY:0,maxX:0,maxY:0}}
function buildSnapGrid(){
  snapGrid=null;if(!project?.layers?.length)return;
  // Reuse the per-layer spatial index used by tiled rendering instead of
  // building a second global object->cell map. Large panels previously kept
  // the same 100k+ objects indexed twice, increasing open time and JS memory.
  const layers=interactionLayers(),objectCount=layers.reduce((n,l)=>n+(l.objects?.length||0),0);
  snapGrid={objectCount,layerCount:layers.length};
}
// PnP selection has a much smaller search domain than Smart Measure: only
// flashes/pad and drill centres, never lines/polygons/text. Scan the existing
// per-layer spatial cells directly instead of allocating a Set and an array of
// EVERY nearby Gerber object. A bounded world search prevents excessive cell
// visits if the user is very far zoomed out (precise PnP requires zooming in).
function nearestPnpPadCenter(p,limitPx=15,sourceId=null){
  if(!project||!snapGrid||!Number.isFinite(p?.x)||!Number.isFinite(p?.y))return null;
  const pxPerMm=Math.max(Number(scale)||0,1e-6);
  const radiusMm=Math.min(4,Math.max(0,limitPx)/pxPerMm),radius2=limitPx*limitPx;
  let best=null,bestD2=radius2;
  for(const l of interactionLayers()){
    if(sourceId&&l.sourceGroupId&&l.sourceGroupId!==sourceId)continue;
    const g=l._spatial;if(!g)continue;
    const cx=Math.floor((p.x-g.minX)/g.cell),cy=Math.floor((p.y-g.minY)/g.cell);
    const n=Math.max(1,Math.ceil(radiusMm/g.cell));
    for(let gx=cx-n;gx<=cx+n;gx++)for(let gy=cy-n;gy<=cy+n;gy++){
      const arr=g.padMap?.get(gx+','+gy);if(!arr)continue;
      for(const oi of arr){
        const o=l.objects?.[oi];
        if(!o||o.pol==='clear'||(o.type!=='circle'&&o.type!=='oval'&&o.type!=='rect'))continue;
        const x=Number(o.x)+(o.type==='rect'?Number(o.w||0)/2:0);
        const y=Number(o.y)+(o.type==='rect'?Number(o.h||0)/2:0);
        if(!Number.isFinite(x)||!Number.isFinite(y))continue;
        const d2=((p.x-x)*pxPerMm)**2+((p.y-y)*pxPerMm)**2;
        if(d2<bestD2){bestD2=d2;best={x,y,layerId:l.id,layerName:l.name,sourceId:l.sourceGroupId||null,kind:o.type}}
      }
    }
  }
  return best;
}
// V10.6.38 — footprint box selection uses existing per-layer padMap only.
// Never search traces/polygons. Reject oversized selections before walking cells.
function pnpPadCentersInRect(b,maxPads=128,sourceId=null){
  if(!project||!snapGrid||![b?.minX,b?.minY,b?.maxX,b?.maxY].every(Number.isFinite)||b.maxX<=b.minX||b.maxY<=b.minY)
    return {points:[],error:'Geçersiz pad seçim alanı.'};
  const buckets=[];
  for(const l of interactionLayers()){
    if(sourceId&&l.sourceGroupId&&l.sourceGroupId!==sourceId)continue;
    const g=l._spatial;if(!g?.padMap||!(g.cell>0))continue;
    const x0=Math.floor((b.minX-g.minX)/g.cell),x1=Math.floor((b.maxX-g.minX)/g.cell);
    const y0=Math.floor((b.minY-g.minY)/g.cell),y1=Math.floor((b.maxY-g.minY)/g.cell);
    if((x1-x0+1)*(y1-y0+1)>2500)return {points:[],error:'Alan çok geniş. Komponentin etrafına daha küçük bir çerçeve çiz.'};
    const seen=new Set(),points=[];
    for(let x=x0;x<=x1;x++)for(let y=y0;y<=y1;y++){
      const indexes=g.padMap.get(x+','+y);if(!indexes)continue;
      for(const index of indexes){if(seen.has(index))continue;seen.add(index);
        const o=l.objects?.[index];if(!o||o.pol==='clear'||!['circle','oval','rect'].includes(o.type))continue;
        const px=Number(o.x)+(o.type==='rect'?Number(o.w||0)/2:0),py=Number(o.y)+(o.type==='rect'?Number(o.h||0)/2:0);
        if(!Number.isFinite(px)||!Number.isFinite(py)||px<b.minX||px>b.maxX||py<b.minY||py>b.maxY)continue;
        points.push({x:px,y:py});if(points.length>maxPads)return {points:[],error:'Çok fazla pad var. Daha küçük alan seç.'};
      }
    }
    if(points.length)buckets.push({points,layerId:l.id,layerName:l.name,sourceId:l.sourceGroupId||null});
  }
  // Choose one pad layer only: overlapping paste/copper/mask duplicate the
  // same footprint; merging these would bias a centroid and mix sources.
  buckets.sort((a,b)=>b.points.length-a.points.length);
  return buckets[0]||{points:[],error:'Seçilen alanda pad merkezi bulunamadı.'};
}
function nearbySnapObjects(p,extraMm=0){
  if(!snapGrid||!project)return [];
  const r=Math.max(extraMm,20/Math.max(scale,1e-6)),seen=new Set(),out=[];
  for(const l of interactionLayers()){
    const g=l?._spatial;if(!g)continue;
    const cx=Math.floor((p.x-g.minX)/g.cell),cy=Math.floor((p.y-g.minY)/g.cell),n=Math.max(1,Math.ceil(r/g.cell));
    for(let gx=cx-n;gx<=cx+n;gx++){for(let gy=cy-n;gy<=cy+n;gy++){
      const arr=g.map.get(gx+','+gy);if(!arr)continue;
      // Spatial cells store object indexes, not object references. Treating an
      // index as an object made every snap candidate list empty in V10.6.2.
      for(const oi of arr){const o=l.objects?.[oi];if(!o||seen.has(o))continue;seen.add(o);out.push({l,o})}
    }}
  }
  return out;
}
function snapCandidates(o){
  if(o.type==='line')return [{x:o.x1,y:o.y1,kind:'corner'},{x:o.x2,y:o.y2,kind:'corner'},{x:(o.x1+o.x2)/2,y:(o.y1+o.y2)/2,kind:'midpoint'}];
  if(o.type==='rect'){const x=o.x,y=o.y,w=o.w,h=o.h,cx=x+w/2,cy=y+h/2;return [{x,y,kind:'corner'},{x:x+w,y,kind:'corner'},{x,y:y+h,kind:'corner'},{x:x+w,y:y+h,kind:'corner'},{x:cx,y,kind:'midpoint'},{x:cx,y:y+h,kind:'midpoint'},{x,y:cy,kind:'midpoint'},{x:x+w,y:cy,kind:'midpoint'},{x:cx,y:cy,kind:'center'}]}
  if(o.type==='circle'){const r=o.r||0;return [{x:o.x,y:o.y,kind:'center'},{x:o.x-r,y:o.y,kind:'edge'},{x:o.x+r,y:o.y,kind:'edge'},{x:o.x,y:o.y-r,kind:'edge'},{x:o.x,y:o.y+r,kind:'edge'}]}
  if(o.type==='oval'){const rx=o.w/2,ry=o.h/2;return [{x:o.x,y:o.y,kind:'center'},{x:o.x-rx,y:o.y,kind:'edge'},{x:o.x+rx,y:o.y,kind:'edge'},{x:o.x,y:o.y-ry,kind:'edge'},{x:o.x,y:o.y+ry,kind:'edge'}]}
  if(o.type==='poly'){
    const packed=packedPolyArray(o),count=polyVertexCount(o),n=Math.min(128,count),pts=[];if(packed){for(let i=0;i<n;i++)pts.push({x:packed[i*2],y:packed[i*2+1]})}else if(Array.isArray(o.pts))for(const p of o.pts.slice(0,n))pts.push({x:p.x,y:p.y});if(!pts.length)return [];
    const out=[];for(let i=0;i<pts.length;i++){const a=pts[i],b=pts[(i+1)%pts.length];out.push({...a,kind:'corner'});out.push({x:(a.x+b.x)/2,y:(a.y+b.y)/2,kind:'midpoint'})}const b=objBounds(o);if(b)out.push({x:(b.minX+b.maxX)/2,y:(b.minY+b.maxY)/2,kind:'center'});return out;
  }
  return [];
}
function objectSnapOrigin(o,p){if(o.type==='rect'){if(p.x>=o.x&&p.x<=o.x+o.w&&p.y>=o.y&&p.y<=o.y+o.h)return {x:o.x+o.w/2,y:o.y+o.h/2}}else if(o.type==='circle'){const r=o.r||0;if(Math.hypot(p.x-o.x,p.y-o.y)<=r)return {x:o.x,y:o.y}}else if(o.type==='oval'){const rx=Math.max(o.w/2,1e-9),ry=Math.max(o.h/2,1e-9);if(((p.x-o.x)/rx)**2+((p.y-o.y)/ry)**2<=1)return {x:o.x,y:o.y}}else if(o.type==='poly'&&polyVertexCount(o)&&pointInPolyObject(p,o)){const b=objBounds(o);return b?{x:(b.minX+b.maxX)/2,y:(b.minY+b.maxY)/2}:null}else if(o.type==='line'){const d=pointToSegmentDistance(p,o);if(d<=Math.max(o.w/2,0.06))return projectPointToSegment(p,o)}return null}
window.ArdenixSmartMeasure=Object.freeze({
  version:()=>APP_VERSION,
  tolerancePx:18,
  candidatesForObject:o=>snapCandidates(o).map(c=>({...c})),
  state:()=>({mode,measureKind,guideCount:snapGuide?.candidates?.length||0,activeSnap:snapMarker?{...snapMarker}:null,dimensions:dimensions.length,fontPx:dimensionFontPx(),lineWidthPx:dimensionLineWidthPx()/Math.max(devicePixelRatio,1e-9)})
});
function compareMeasurementItems(){
  if(!compareOverlaySession?.active)return null;
  const out=[];
  for(const role of compareVisibleRoles()){
    if(compareOverlaySession.roleVisibility[role]===false)continue;
    if(compareOverlaySession.panelChild[role]!==false){const l=compareLayerForRole(role,'panel');if(l)out.push({l,dx:0,dy:0,side:'panel',role});}
    if(compareOverlaySession.refChild[role]!==false){const l=compareLayerForRole(role,'reference');if(l)out.push({l,dx:compareOverlaySession.dx,dy:compareOverlaySession.dy,side:'reference',role});}
  }
  return out;
}
function compareObjectBoundsShifted(o,dx,dy){const b=o._bb||(o._bb=objectBoundsMm(o));return {minX:b.minX+dx,maxX:b.maxX+dx,minY:b.minY+dy,maxY:b.maxY+dy}}
function comparePointLocal(p,dx,dy){return {x:p.x-dx,y:p.y-dy}}
function findRadialTarget(p){
  const tol=Math.max(0.08,12/scale);
  let best=null,bestScore=Infinity;
  const scan=(l,o,dx=0,dy=0,side='active')=>{
    const lp=comparePointLocal(p,dx,dy);
    let hit=false,rx=0,ry=0,cx=0,cy=0;
    if(o.type==='circle'){cx=o.x;cy=o.y;rx=ry=o.r||0;hit=Math.hypot(lp.x-cx,lp.y-cy)<=rx+tol}
    else if(o.type==='oval'){cx=o.x;cy=o.y;rx=Math.max(o.w/2,1e-9);ry=Math.max(o.h/2,1e-9);hit=((lp.x-cx)/(rx+tol))**2+((lp.y-cy)/(ry+tol))**2<=1}
    else{return}
    if(!hit)return;
    const sx=cx+dx,sy=cy+dy,centerDist=Math.hypot(p.x-sx,p.y-sy),sizeScore=Math.max(rx,ry),score=centerDist+sizeScore*.08;
    if(score<bestScore){bestScore=score;best={x:sx,y:sy,rx,ry,layer:l.name,layerId:l.id,type:o.type,side,__stencilOriginId:o.__stencilOriginId||null,__stencilEditUid:o.__stencilEditUid||null}}
  };
  const cmp=compareMeasurementItems();
  if(cmp){for(const item of cmp){for(const o of item.l.objects||[])scan(item.l,o,item.dx,item.dy,item.side)}return best}
  if(!project)return null;
  for(const {l,o} of nearbySnapObjects(p,tol))scan(l,o,0,0,'active');
  return best;
}

function findSizeTarget(p){
  const tol=Math.max(0.05,8/scale);
  let best=null,bestScore=Infinity;
  const scan=(l,o,dx=0,dy=0,side='active')=>{
    const lp=comparePointLocal(p,dx,dy),b=o._bb||(o._bb=objectBoundsMm(o));
    let hit=false;
    if(o.type==='rect')hit=lp.x>=b.minX-tol&&lp.x<=b.maxX+tol&&lp.y>=b.minY-tol&&lp.y<=b.maxY+tol;
    else if(o.type==='circle'){const r=o.r||0;hit=Math.hypot(lp.x-o.x,lp.y-o.y)<=r+tol}
    else if(o.type==='oval'){const rx=Math.max(o.w/2,1e-9),ry=Math.max(o.h/2,1e-9);hit=((lp.x-o.x)/(rx+tol))**2+((lp.y-o.y)/(ry+tol))**2<=1}
    else if(o.type==='poly'&&polyVertexCount(o))hit=lp.x>=b.minX-tol&&lp.x<=b.maxX+tol&&lp.y>=b.minY-tol&&lp.y<=b.maxY+tol&&pointInPolyObject(lp,o);
    else return;
    if(!hit)return;
    const sb=compareObjectBoundsShifted(o,dx,dy),w=Math.abs(sb.maxX-sb.minX),h=Math.abs(sb.maxY-sb.minY);
    if(w<=0||h<=0)return;
    const cx=(sb.minX+sb.maxX)/2,cy=(sb.minY+sb.maxY)/2,score=w*h+Math.hypot(p.x-cx,p.y-cy)*0.02;
    if(score<bestScore){bestScore=score;best={minX:sb.minX,maxX:sb.maxX,minY:sb.minY,maxY:sb.maxY,w,h,x:cx,y:cy,layer:l.name,layerId:l.id,type:o.type,side,__stencilOriginId:o.__stencilOriginId||null,__stencilEditUid:o.__stencilEditUid||null}}
  };
  const cmp=compareMeasurementItems();
  if(cmp){for(const item of cmp){for(const o of item.l.objects||[])scan(item.l,o,item.dx,item.dy,item.side)}return best}
  if(!project)return null;
  for(const {l,o} of nearbySnapObjects(p,tol))scan(l,o,0,0,'active');
  return best;
}

function findHoverObject(p){if(!project||mode==='measure')return null;const tol=Math.max(0.03,6/Math.max(scale,1e-6));let best=null,bestScore=Infinity;for(const item of nearbySnapObjects(p,tol)){const {l,o}=item;if(!objectHitTest(o,p,tol))continue;const b=o._bb||(o._bb=objectBoundsMm(o)),cx=(b.minX+b.maxX)/2,cy=(b.minY+b.maxY)/2,area=Math.max(0.0001,(b.maxX-b.minX)*(b.maxY-b.minY));const score=area+Math.hypot(p.x-cx,p.y-cy)*0.01;if(score<bestScore){bestScore=score;best={l,o,b}}}return best}
function objectHitTest(o,p,tol){const b=o._bb||(o._bb=objectBoundsMm(o));if(p.x<b.minX-tol||p.x>b.maxX+tol||p.y<b.minY-tol||p.y>b.maxY+tol)return false;if(o.type==='line')return pointToSegmentDistance(p,o)<=Math.max((o.w||0)/2+tol,tol);if(o.type==='rect')return true;if(o.type==='circle')return Math.hypot(p.x-o.x,p.y-o.y)<=Math.max(0,o.r||0)+tol;if(o.type==='oval'){const rx=Math.max((o.w||0)/2+tol,1e-9),ry=Math.max((o.h||0)/2+tol,1e-9);return ((p.x-o.x)/rx)**2+((p.y-o.y)/ry)**2<=1}if(o.type==='poly'&&polyVertexCount(o))return pointInPolyObject(p,o)||pointNearPolyObjectEdge(p,o,tol);return true}
function pointNearPolyEdge(p,pts,tol){for(let i=0;i<pts.length;i++){const a=pts[i],b=pts[(i+1)%pts.length],seg={x1:a.x,y1:a.y,x2:b.x,y2:b.y,w:tol*2};if(pointToSegmentDistance(p,seg)<=tol)return true}return false}
function setHoverHit(hit){const prev=hoverHit?.o?._sid,cur=hit?.o?._sid;if(prev===cur)return;hoverHit=hit;if(hit)updateObjectInspector(hit);else updateInspector();requestDraw()}
function updateObjectInspector(hit){const {l,o,b}=hit,bb=b||objectBoundsMm(o),type=objectTypeLabel(o),dim=objectDimensionText(o,bb),center=objectCenter(bb);syncInspectorLayerCard(l);const ct=qs('#viewerContextTitle'),cc=qs('#viewerContextCount');if(ct)ct.textContent='Nesne / D-Code';if(cc)cc.textContent=esc(objectDCodeLabel(o,l));qs('#toolInfo').innerHTML=`<div class="kv"><span>Obje</span><span>${esc(type)}</span></div><div class="kv"><span>D-Code / Tool</span><span>${esc(objectDCodeLabel(o,l))}</span></div><div class="kv"><span>Net</span><span>${esc(objectNetLabel(o))}</span></div><div class="kv"><span>Katman</span><span>${esc(layerDisplayName(l))}</span></div><div class="kv"><span>Polarity</span><span>${esc(o.pol||'dark')}</span></div><div class="kv"><span>Merkez</span><span>${formatUnitValue(center.x)}, ${formatUnitValue(center.y)} ${unitName()}</span></div>${userOrigin?`<div class="kv"><span>User XY</span><span>${userOriginText(relativeUserPoint(center))}</span></div>`:""}<div class="kv"><span>Boyut</span><span>${esc(dim)}</span></div><div class="kv"><span>Sınırlar</span><span>${formatUnitValue(bb.minX)}, ${formatUnitValue(bb.minY)} → ${formatUnitValue(bb.maxX)}, ${formatUnitValue(bb.maxY)} ${unitName()}</span></div><div class="kv"><span>Kaynak</span><span>${esc(l.meta?.source||'Gerber/Drill')}</span></div>`;updateToolbarObjectFields(hit,l);qs('#sv').textContent=project.layers.filter(x=>x.visible).length;qs('#so').textContent=project.layers.filter(x=>x.visible).reduce((s,x)=>s+x.objectCount,0).toLocaleString('tr-TR')}
function objectTypeLabel(o){if(o.type==='line')return 'Trace / line';if(o.type==='poly')return 'Polygon';if(o.type==='rect')return 'Pad / rectangle';if(o.type==='oval')return 'Pad / oval';if(o.type==='circle')return 'Pad / drill / circle';return o.type||'Object'}
function objectDimensionText(o,b){if(o.type==='line')return `W ${formatUnit(o.w||0)}, L ${formatUnit(Math.hypot(o.x2-o.x1,o.y2-o.y1))}`;if(o.type==='circle')return `Ø ${formatUnit((o.r||0)*2)}`;if(o.type==='oval'||o.type==='rect')return `${formatUnit(b.maxX-b.minX)} x ${formatUnit(b.maxY-b.minY)}`;if(o.type==='poly')return `${formatUnit(b.maxX-b.minX)} x ${formatUnit(b.maxY-b.minY)}`;return '-'}
function objectCenter(b){return {x:(b.minX+b.maxX)/2,y:(b.minY+b.maxY)/2}}
function polyBounds(pts){return {minX:Math.min(...pts.map(p=>p.x)),maxX:Math.max(...pts.map(p=>p.x)),minY:Math.min(...pts.map(p=>p.y)),maxY:Math.max(...pts.map(p=>p.y))}}
function pointInPoly(p,pts){let inside=false;for(let i=0,j=pts.length-1;i<pts.length;j=i++){const xi=pts[i].x,yi=pts[i].y,xj=pts[j].x,yj=pts[j].y;const hit=((yi>p.y)!=(yj>p.y))&&(p.x<(xj-xi)*(p.y-yi)/(yj-yi+1e-12)+xi);if(hit)inside=!inside}return inside}
function projectPointToSegment(p,o){const vx=o.x2-o.x1,vy=o.y2-o.y1,len2=vx*vx+vy*vy;if(len2<=1e-12)return {x:o.x1,y:o.y1};const t=Math.max(0,Math.min(1,((p.x-o.x1)*vx+(p.y-o.y1)*vy)/len2));return {x:o.x1+t*vx,y:o.y1+t*vy}}
function pointToSegmentDistance(p,o){const q=projectPointToSegment(p,o);return Math.hypot(p.x-q.x,p.y-q.y)}
qs('#toolInfo')?.addEventListener('click',e=>{if(e.target.closest('[data-dimension-name]'))return;const row=e.target.closest('[data-dimension-id]');if(row){const id=Number(row.dataset.dimensionId);selectedDims.clear();if(Number.isFinite(id))selectedDims.add(id);selectedAnnotation=null;draw();updateInspector();return}const action=e.target.closest('[data-context-action]')?.dataset.contextAction;if(action==='delete-dim'){deleteSelectedDimensions();return}if(action==='clear-dim'){clearAllDimensions();return}if(action==='reset-orientation'){resetViewOrientation();return}});
qs('#toolInfo')?.addEventListener('input',e=>{const input=e.target.closest('[data-dimension-name]');if(!input)return;const id=Number(input.dataset.dimensionName),d=dimensions.find(x=>ensureDimId(x)===id);if(!d)return;d.name=String(input.value||'').slice(0,80);markViewerDocumentDirty('dimension renamed');const row=qs(`[data-dimension-id="${id}"] span`);if(row)row.textContent=d.name||measurementDefaultName(d,dimensions.indexOf(d));});
qs('#toolInfo')?.addEventListener('change',e=>{const input=e.target.closest('[data-dimension-name]');if(!input)return;const id=Number(input.dataset.dimensionName),d=dimensions.find(x=>ensureDimId(x)===id);if(!d)return;if(!String(d.name||'').trim())d.name=measurementDefaultName(d,dimensions.indexOf(d));updateInspector();});
qs('#toolInfo')?.addEventListener('dblclick',e=>{const row=e.target.closest('[data-dimension-id]');if(!row)return;const id=Number(row.dataset.dimensionId),d=dimensions.find(x=>ensureDimId(x)===id);if(d)zoomToMeasurementViewer(d);});
canvas.onmousedown=e=>{recordInputHandlerEntry('pointer',e);if(zoomWindowActive&&e.button===0){e.preventDefault();const r=canvas.getBoundingClientRect();zoomWindowBox={active:true,start:{x:e.clientX-r.left,y:e.clientY-r.top},end:{x:e.clientX-r.left,y:e.clientY-r.top}};canvas.style.cursor='crosshair';draw();return}if(handleUserOriginPick(e)){e.preventDefault();return}if(handleSourceGroupMovePick(e)){e.preventDefault();return}if(e.button===1||(panToolActive&&e.button===0)){e.preventDefault();beginMeasureCameraMotion();beginViewGesture();middlePanning=e.button===1;dragging=true;last=[e.clientX,e.clientY];beginPanPreview();canvas.style.cursor='grabbing';return}if(compareCanvasPick(e)){e.preventDefault();return}if(compareMarkerPick(e)){e.preventDefault();return}const hitLabel=findDimensionLabelHit(canvasDevicePoint(e));if(hitLabel&&e.button===0){e.preventDefault();selectedDims.clear();selectedDims.add(ensureDimId(hitLabel.d));selectedAnnotation={id:ensureDimId(hitLabel.d),part:hitLabel.part};labelDrag={id:ensureDimId(hitLabel.d),part:hitLabel.part,grab:hitLabel.grab};canvas.classList.remove('label-draggable');canvas.classList.add('label-dragging');draw();updateInspector();return}if(mode==='measure'){const cp=canvasPoint(e),p=cp.mm;if(measureKind==='wl'){const target=findSizeTarget(cp.raw);if(!target){msg('WL: imleç altında ölçülebilir pad/obje bulunamadı.');draw();return}const d={kind:'wl',target,style:snapshotDimensionStyle(),sourceLayerId:target.layerId||active,sourceLayerName:target.layer||layer(active)?.name||''};ensureMeasurementMeta(d,dimensions.length);ensureDimId(d);dimensions.push(d);selectedDims.clear();selectedDims.add(d._did);markViewerDocumentDirty('dimension added');measureStart=null;measureHover=null;updateSizeStatus(target);updateInspector();msg(`WL eklendi: ${formatUnit(target.w)} x ${formatUnit(target.h)}`);draw();return}if(measureKind==='diameter'||measureKind==='radius'){const target=findRadialTarget(cp.raw);if(!target){msg(`${measureKindLabels[measureKind]}: imleç altında circle/oval pad veya drill deliği bulunamadı.`);draw();return}const d={kind:measureKind,target,style:snapshotDimensionStyle(),sourceLayerId:target.layerId||active,sourceLayerName:target.layer||layer(active)?.name||''};ensureMeasurementMeta(d,dimensions.length);ensureDimId(d);dimensions.push(d);selectedDims.clear();selectedDims.add(d._did);markViewerDocumentDirty('dimension added');measureStart=null;measureHover=null;updateRadialStatus(target,measureKind);updateInspector();msg(`${measureKindLabels[measureKind]} eklendi: ${measureKind==='diameter'?formatMm(target.rx*2):formatMm(target.rx)}`);draw();return}if(!measureStart){measureStart=p;measureHover=p;updateMeasureStatus(measureStart,measureHover);msg('Dimension: bitiş noktasını seç. Esc iptal.')}else{const d={a:measureStart,b:p,kind:measureKind,style:snapshotDimensionStyle(),sourceLayerId:measureStart?.layerId||p?.layerId||active,sourceLayerName:measureStart?.layer||p?.layer||layer(active)?.name||''};ensureMeasurementMeta(d,dimensions.length);ensureDimId(d);dimensions.push(d);selectedDims.clear();selectedDims.add(d._did);markViewerDocumentDirty('dimension added');updateMeasureStatus(measureStart,p);measureStart=null;measureHover=null;updateInspector();msg(`Dimension eklendi. Toplam: ${dimensions.length}`)}draw();return}if(e.button===0){const r=canvas.getBoundingClientRect();selectBox={active:true,start:{x:e.clientX-r.left,y:e.clientY-r.top},end:{x:e.clientX-r.left,y:e.clientY-r.top},add:e.shiftKey};canvas.style.cursor='crosshair';return}dragging=true;last=[e.clientX,e.clientY]};
canvas.onmouseup=e=>{recordInputHandlerEntry('pointer',e);if(zoomWindowBox?.active&&e.button===0){const box=zoomWindowBox;zoomWindowBox=null;applyZoomWindow(box);return}if(e.button===1||middlePanning||(panToolActive&&dragging)){middlePanning=false;dragging=false;canvas.style.cursor=mode==='measure'?'crosshair':panToolActive?'grab':'default';endPanPreview();if(!(smoothWheelRaf||smoothWheelAnchor))commitViewGesture();finishMeasureCameraMotion(40);return}if(labelDrag){labelDrag=null;canvas.classList.remove('label-dragging');canvas.style.cursor=mode==='measure'?'crosshair':panToolActive?'grab':'default';markViewerDocumentDirty('dimension annotation moved');draw();updateInspector();msg('Dimension etiketi/oklu ölçü konumu taşındı.');return}if(selectBox?.active){const box=selectBox;selectBox=null;canvas.style.cursor=mode==='measure'?'crosshair':panToolActive?'grab':'default';const r=normalRect(box.start,box.end);if(r.w>4&&r.h>4)selectDimensionsInBox(box,box.add);else{if(!box.add){selectedDims.clear();selectedAnnotation=null}draw();msg('Selection temizlendi.')}return}dragging=false};
canvas.onmouseleave=e=>{const originPreview=qs('#userOriginPreview');if(originPreview)originPreview.hidden=true;if(userOriginHoverRaf)cancelAnimationFrame(userOriginHoverRaf);userOriginHoverRaf=0;userOriginHoverEvent=null;recordInputHandlerEntry('pointer',e);const wasPan=dragging||middlePanning;if(zoomWindowBox?.active){zoomWindowBox=null;requestDraw()}dragging=false;middlePanning=false;labelDrag=null;canvas.classList.remove('label-draggable','label-dragging');selectBox=null;cancelMeasureCameraMotion();clearMeasureSnapHover();measureLastPointerRaw=null;hoverHit=null;compareOriginHover=null;hideOriginCursorReticle();if(sourceGroupMoveState)sourceGroupMoveState.hoverPoint=null;hideCompareMarkerTooltip();updateInspector();canvas.style.cursor=(compareOriginMode||sourceGroupMoveState)?'crosshair':mode==='measure'?'crosshair':panToolActive?'grab':'default';if(wasPan){endPanPreview();if(!(smoothWheelRaf||smoothWheelAnchor))commitViewGesture()}requestDraw()};
canvas.onmousemove=e=>{if(dragging||middlePanning)recordInputHandlerEntry('pointer',e);if(zoomWindowBox?.active){const r=canvas.getBoundingClientRect();zoomWindowBox.end={x:e.clientX-r.left,y:e.clientY-r.top};requestDraw();return}const p=canvasPoint(e,{deferSnap:mode==='measure'});if(mode==='measure')measureLastPointerRaw=p.raw;userOriginLastPointer=p.raw;if(userOrigin)updateUserOriginCoordinates(p.raw);else{qs('#sx').textContent=formatUnitValue(p.mm.x);qs('#sy').textContent=formatUnitValue(p.mm.y);}if(userOriginPickMode&&!dragging&&!middlePanning){canvas.style.cursor='crosshair';queueUserOriginHover(e);return}window.ArdenixPnpAnchor?.onCanvasMove?.(p.raw);if(sourceGroupMoveState){const pick=updateSourceGroupMoveHover(p.raw);updateOriginCursorReticle(e,{snapped:pick?.snapped,kind:pick?.point?.kind||'cursor',phase:sourceGroupMoveState.stage==='target'?'target':'source'});return}if(mode==='measure')hideOriginCursorReticle();else if(!compareOriginMode)hideOriginCursorReticle();if(labelDrag){const d=findDimensionById(labelDrag.id),pt=canvasDevicePoint(e),hit=(d?._labelHits||[]).find(h=>h.part===labelDrag.part);if(d&&hit){if(['radial','width','height'].includes(labelDrag.part))updateArrowDrag(d,labelDrag.part,pt,labelDrag.grab,hit);else{const desiredX=pt.x-labelDrag.grab.x,desiredY=pt.y-labelDrag.grab.y;setAnnotationOffsetFromPx(d,labelDrag.part,desiredX-hit.baseRect.x,desiredY-hit.baseRect.y)}requestDraw()}return}const hoverLabel=findDimensionLabelHit(canvasDevicePoint(e));canvas.classList.toggle('label-draggable',!!hoverLabel);if(hoverLabel&&!dragging&&!selectBox?.active){canvas.style.cursor='grab'}else if(!dragging&&!compareOriginMode){canvas.style.cursor=window.ArdenixPnpAnchor?.isSelecting?.()?'crosshair':mode==='measure'?'crosshair':panToolActive?'grab':'default'}if(selectBox?.active){const r=canvas.getBoundingClientRect();selectBox.end={x:e.clientX-r.left,y:e.clientY-r.top};requestDraw();return}if(dragging){const panDx=e.clientX-last[0],panDy=e.clientY-last[1];panViewByScreen(panDx,panDy);last=[e.clientX,e.clientY];setHoverHit(null);compareOriginHover=null;
  // V10.4.29: when wheel zoom overlaps an active pan, translate the wheel's
  // screen anchor by the same pan delta. The next smoothWheelTick therefore
  // preserves both inputs instead of overwriting the pan-adjusted offX/offY.
  const wheelOwnsFrame=!!(smoothWheelRaf||smoothWheelAnchor);
  if(wheelOwnsFrame&&smoothWheelAnchor){smoothWheelAnchor.x+=panDx;smoothWheelAnchor.y+=panDy;gestureHandoffStats.anchorPanShifts++}
  if(window.ArdenixRendererV2?.canPresent?.(project)){markInteractiveDraw();requestDraw();return}
  if(residentPresentation.active){if(wheelOwnsFrame){gestureHandoffStats.suppressedPanRafs++;residentPresentation.coalescedPanEvents++}else{if(residentPresentation.raf)residentPresentation.coalescedPanEvents++;scheduleResidentPresentationUpdate()}}else if(interactionOverlay){if(wheelOwnsFrame)residentPresentation.coalescedPanEvents++;else{if(interactionOverlayRaf)residentPresentation.coalescedPanEvents++;scheduleInteractionOverlayUpdate()}}else if(panPreviewActive&&zoomPreviewSnapshot){if(RESIDENT_PRESENTATION_ENABLED)residentPresentation.suppressedCanvasFallbacks++;else if(!wheelOwnsFrame)scheduleCanvasInteractionFrame()}else{markInteractiveDraw();requestDraw()}return}if(hoverLabel){setHoverHit(null);requestDraw();return}if(compareOriginMode){setHoverHit(null);const hover=updateCompareOriginHover(p.raw);updateOriginCursorReticle(e,{snapped:hover?.snap,kind:hover?.snap?'origin':'cursor',phase:'compare'});return}if(mode==='measure'){setHoverHit(null);queueMeasureSnapHover(p.raw);return}if(updateCompareMarkerHover(e)){setHoverHit(null);canvas.style.cursor='pointer';return}else if(compareOverlaySession?.active){canvas.style.cursor='default'}if(!hoverInspect){if(hoverHit)setHoverHit(null);return}setHoverHit(findHoverObject(p.raw));};
canvas.oncontextmenu=e=>e.preventDefault();
canvas.addEventListener('auxclick',e=>e.preventDefault());
canvas.onwheel=e=>{const input=recordInputHandlerEntry('wheel',e);try{e.preventDefault();hideCompareMarkerTooltip();if(mode==='measure'){beginMeasureCameraMotion();finishMeasureCameraMotion(MEASURE_CAMERA_SNAP_QUIET_MS)}queueSmoothWheelZoom(e)}finally{recordInputHandlerExit(input)}};
qs('#fitBtn').onclick=()=>{cancelSmoothWheelZoom(false);commitViewGesture();cancelZoomPreview();rememberViewBeforeAction();fitBoard();draw()};qs('#panBtn').onclick=()=>togglePanTool();const toolbarZoom=factor=>{if(!project)return;cancelSmoothWheelZoom(false);commitViewGesture();rememberViewBeforeAction();beginZoomPreview();const x=canvas.clientWidth*.5,y=canvas.clientHeight*.5,w=cssToWorldPoint(x,y);setScaleAnchored(scale*factor,x,y,w);if(window.ArdenixRendererV2?.canPresent?.(project))draw();else if(!updateResidentPresentationNow())draw()};qs('#zoomIn').onclick=()=>toolbarZoom(1.2);qs('#zoomOut').onclick=()=>toolbarZoom(1/1.2);qs('#viewBackBtn').onclick=()=>viewerViewBack();qs('#viewForwardBtn').onclick=()=>viewerViewForward();qs('#gridBtn').onclick=()=>{grid=!grid;draw()};qs('#webglBtn').onclick=()=>toggleWebGL();qs('#benchBtn').onclick=()=>runBenchmark();qs('#blendBtn').onclick=()=>{if(manualOverlayState){stopManualOverlay();return}const groups=ensureProjectSourceGroups(project).filter(g=>g.importKind!=='drill');if(groups.length>=2){const primary=groups[0],activeGroupId=layer(active)?.sourceGroupId,extra=groups.find(g=>g.id!==primary.id&&g.id===activeGroupId)||groups.find(g=>g.id!==primary.id);if(extra){startManualOverlay(extra.id,{preserveVisibility:true,quick:true});return}}blend=!blend;if(blend&&viewerDisplayMode!=='filled')setViewerDisplayMode('filled',{notify:false});syncBlendButton();invalidateAllRenderCaches();draw();msg(blend?'Çakışma görünümü açık: farklı katmanların örtüşmesi ortak renkte, Renderer V2 GPU yolunda gösterilir.':'Çakışma görünümü kapalı: özgün katman renkleri gösterilir.')};qs('#measureBtn').onclick=()=>toggleMeasure();
addEventListener('keydown',e=>{if(e.defaultPrevented||e.ctrlKey||e.altKey||e.metaKey||typingTarget()||mode==='measure'||activeWorkspace!=='gerber-viewer'||String(e.key).toLowerCase()!=='b')return;e.preventDefault();qs('#blendBtn')?.click()});
qs('#hoverBtn').onclick=()=>toggleHoverInspect();
qs('#shotBtn').onclick=()=>{if(ardenixRequireFeature('viewer.export','Viewport ekran görüntüsü'))exportViewportPng()};
qs('#printBtn').onclick=()=>{if(ardenixRequireFeature('viewer.export','Yazdırma'))openPrintDialog()};
qs('#unitsBtn').onclick=()=>toggleUnits();
qs('#auditToggleBtn').onclick=()=>toggleAuditPanel();
const orientationBtn=qs('#orientationBtn'),orientationPopup=qs('#orientationPopup');function setOrientationPopup(open){if(!orientationBtn||!orientationPopup)return;orientationPopup.hidden=!open;orientationBtn.setAttribute('aria-expanded',String(open))}orientationBtn?.addEventListener('click',e=>{e.preventDefault();e.stopPropagation();setOrientationPopup(orientationPopup.hidden)});orientationPopup?.addEventListener('click',e=>{e.stopPropagation();const action=e.target.closest('[data-view-orientation-action]')?.dataset.viewOrientationAction;if(!action)return;if(action==='left')rotateView(-90);else if(action==='right')rotateView(90);else if(action==='mirrorX')mirrorView('mirrorX');else if(action==='mirrorY')mirrorView('mirrorY');else if(action==='top')setViewOrientation({rotation:0,mirrorX:false,mirrorY:false});else if(action==='bottom')setViewOrientation({rotation:0,mirrorX:true,mirrorY:false});else if(action==='reset')resetViewOrientation();setOrientationPopup(false)});document.addEventListener('click',e=>{if(!e.target.closest('#orientationTool'))setOrientationPopup(false)});
qs('#onlyActive')?.addEventListener('change',e=>setOnlyActive(e.target.checked,toolbarLayerFocus||active));
qs('#layerSelect').onchange=e=>{if(!project)return;const id=e.target.value;if(compareOverlaySession?.active){if(!id){compareSetAll(true);msg('Compare: tüm role grupları açıldı.')}else{compareSoloRole(id);msg(`Compare: sadece ${kindLabel(id)} role grubu gösteriliyor.`)}return}if(!id){toolbarLayerFocus=null;dcodeFilter=null;if(onlyActive)setOnlyActive(false);else{allLayersVisible();msg('All visible layers mode.')}return}const l=layer(id);if(!l)return;if(dcodeFilter?.layerId!==id)dcodeFilter=null;active=id;toolbarLayerFocus=id;if(onlyActive)setOnlyActive(true,id);else{const wasHidden=!l.visible;l.visible=true;if(wasHidden)refreshVisibilityInteractionIndexes([l]);renderLayers();updateInspector();draw();msg(wasHidden?`Layer visible and focused: ${l.name}`:`Layer focused on top: ${l.name}`)}};
qs('#printCancel').onclick=()=>closePrintDialog();
qs('#printOk').onclick=()=>printViewport();
qs('#printSetup').onclick=()=>msg('Setup: tarayıcı baskı ayarları OK sonrası açılır.');
qs('#printFont').onclick=()=>msg('Font ayarı sonraki sürümde dimension/report yazıları için bağlanacak.');
qs('#compareClose').onclick=()=>closeComparePanel();
qs('#phoneClose').onclick=()=>closePhoneSharePanel();
qs('#phoneCopy').onclick=()=>copyPhoneLink();
qs('#phoneShare').onclick=()=>sharePhoneLink();
function setPanTool(on,announce=true){panToolActive=!!on;mode=panToolActive?'pan':(mode==='measure'?'measure':'select');measureStart=null;measureHover=null;snapMarker=null;snapGuide=null;updateSmartSnapState(null);selectBox=null;const p=qs('#panBtn'),m=qs('#measureBtn');if(p){p.classList.toggle('on',panToolActive);p.setAttribute('aria-pressed',String(panToolActive))}if(panToolActive&&m)m.classList.remove('on');if(canvas)canvas.style.cursor=mode==='measure'?'crosshair':panToolActive?'grab':'default';updateDimensionButtons();if(announce)msg(panToolActive?'Pan aktif: sol fareyle çalışma alanını sürükleyin. Orta fare her zaman pan yapar. P ile kapatabilirsiniz.':'Pan kapalı: sol fare seçim için kullanılabilir.');draw()}
function togglePanTool(){setPanTool(!panToolActive)}
function toggleMeasure(){const entering=mode!=='measure';cancelMeasureCameraMotion();panToolActive=false;mode=entering?'measure':'select';measureStart=null;measureHover=null;measureLastPointerRaw=null;clearMeasureSnapHover();hideOriginCursorReticle();qs('#measureBtn').classList.toggle('on',entering);qs('#panBtn')?.classList.remove('on');canvas.style.cursor=entering?'crosshair':'default';if(entering)updateMeasureStatus(null,null);updateDimensionButtons();updateInspector();msg(entering?'Akıllı Ölçüm açık: objeye yaklaş; merkez, köşe ve kenar referansları otomatik görünür. D ile kapat.':'Akıllı Ölçüm kapalı.');draw()}
function cancelMeasure(redraw=true){cancelMeasureCameraMotion();measureStart=null;measureHover=null;measureLastPointerRaw=null;clearMeasureSnapHover();selectBox=null;mode='select';panToolActive=false;hideOriginCursorReticle();const b=qs('#measureBtn'),p=qs('#panBtn');if(b)b.classList.remove('on');if(p)p.classList.remove('on');if(canvas)canvas.style.cursor='default';updateDimensionButtons();if(project)updateInspector();if(redraw){msg('Dimension iptal edildi.');draw()}}
window.ArdenixPanToolActive=()=>panToolActive;
function toggleHoverInspect(){hoverInspect=!hoverInspect;updateHoverButton();if(!hoverInspect)setHoverHit(null);msg(hoverInspect?'Inspect açık: mouse altındaki obje bilgisi sağ panelde gösterilir.':'Inspect kapalı: hover taraması durdu, pan/zoom daha akıcı.');draw()}
function updateHoverButton(){const b=qs('#hoverBtn');if(b)b.classList.toggle('on',hoverInspect);updateAuditButton()}
function toggleWebGL(){webglEnabled=!webglEnabled;invalidateRenderCache();updateWebGLButton();draw();msg(webglEnabled?'GPU compositor açık. Karmaşık Gerber tile görüntüleri GPU ile kompoze edilir.':'GPU compositor kapalı. Canvas tile compositor kullanılıyor.')}
function updateWebGLButton(){const b=qs('#webglBtn');if(b){b.classList.toggle('on',webglEnabled);b.title=webglEnabled?'GPU compositor: Canvas-correct tiles are composed by WebGL':'GPU compositor off'}}
function nextFrame(){return new Promise(r=>requestAnimationFrame(r))}
function sleep(ms){return new Promise(r=>setTimeout(r,ms))}
function percentile(values,p){if(!values.length)return 0;const a=values.slice().sort((x,y)=>x-y),i=Math.min(a.length-1,Math.max(0,Math.floor((a.length-1)*p)));return a[i]}
function avg(values){return values.length?values.reduce((s,v)=>s+v,0)/values.length:0}
function beginBenchMetrics(){benchMetrics={tileHits:0,tileMisses:0,textureHits:0,textureUploads:0,frames:0,renderers:{},refineChunks:0,refineTiles:0,refineMaxChunkMs:0,refineTotalMs:0,workerTiles:0,workerBatches:0,workerJobs:0};return benchMetrics}
function captureRenderer(){const r=zoomPreviewSnapshot?'Preview':boardCache?.stats?.renderer||'Unknown';if(benchMetrics)benchMetrics.renderers[r]=(benchMetrics.renderers[r]||0)+1;return r}
function summarizeBenchSamples(samples){const draws=samples.map(s=>s.draw),frames=samples.map(s=>s.frame);return {count:samples.length,avgDraw:avg(draws),p95Draw:percentile(draws,.95),maxDraw:draws.length?Math.max(...draws):0,avgFrame:avg(frames),p95Frame:percentile(frames,.95),estFps:Math.min(60,1000/Math.max(16.67,avg(frames)||16.67))}}
function filterBench(samples,group=null,phase=null){return samples.filter(s=>(!group||s.group===group)&&(!phase||s.phase===phase))}
function easeBench(t){return t<.5?2*t*t:1-Math.pow(-2*t+2,2)/2}
async function benchDrawFrame(label,group,phase){await nextFrame();const frameStart=performance.now();invalidateRenderCache();const t0=performance.now();draw();const t1=performance.now(),renderer=captureRenderer();if(benchMetrics)benchMetrics.frames++;return {label,group,phase,draw:t1-t0,frame:performance.now()-frameStart,renderer,scale}}
async function benchAnimate(label,group,frames,step,opt={}){const samples=[];for(let i=0;i<frames;i++){if(opt.zoomPreview)beginZoomPreview(260);step(easeBench((i+1)/frames),i);samples.push(await benchDrawFrame(label,group,'move'))}return samples}
async function benchSettle(label,group,waitMs=260){endZoomPreview(false);await waitProgressiveRefineDone(Math.max(900,waitMs));await sleep(Math.min(80,waitMs));return [await benchDrawFrame(`${label} settle`,group,'settle')]}
function benchStageRow(s){return `<div class="kv"><span>${esc(s.name)}</span><span>move ${s.move.avgDraw.toFixed(1)} ms / settle ${s.settle.avgDraw.toFixed(1)} ms</span></div>`}
function benchHtml(result){const m=result.metrics,hitTotal=m.tileHits+m.tileMisses,hitRate=hitTotal?Math.round(m.tileHits/hitTotal*100):0,texTotal=m.textureHits+m.textureUploads,texHitRate=texTotal?Math.round(m.textureHits/texTotal*100):0,renderers=Object.entries(m.renderers).map(([k,v])=>`${esc(k)}: ${v}`).join(', ')||'-';return `<div class="auditHead">Real Interaction Benchmark</div><div class="kv"><span>Renderer</span><span>${renderers}</span></div><div class="kv"><span>Loaded Objects</span><span>${result.interaction.loaded.toLocaleString('tr-TR')}</span></div><div class="kv"><span>Visible Objects</span><span>${result.interaction.visible.toLocaleString('tr-TR')} / ${result.interaction.layers} layer</span></div><div class="kv"><span>Interaction Index</span><span>${result.interaction.indexed.toLocaleString('tr-TR')}</span></div><div class="kv"><span>Profile</span><span>Zoom in -> wait, zoom out -> wait, pan -> wait, repeat</span></div><div class="kv"><span>Move Avg / P95</span><span>${result.move.avgDraw.toFixed(2)} ms / ${result.move.p95Draw.toFixed(2)} ms</span></div><div class="kv"><span>Settle Avg / Worst</span><span>${result.settle.avgDraw.toFixed(2)} ms / ${result.settle.maxDraw.toFixed(2)} ms</span></div><div class="kv"><span>Pan Move Avg</span><span>${result.pan.avgDraw.toFixed(2)} ms</span></div><div class="kv"><span>Zoom Move Avg</span><span>${result.zoom.avgDraw.toFixed(2)} ms</span></div><div class="kv"><span>Refine Chunks</span><span>${m.refineChunks} chunks, worst ${m.refineMaxChunkMs.toFixed(2)} ms</span></div><div class="kv"><span>Refine Tiles</span><span>${m.refineTiles} warmed, ${m.refineTotalMs.toFixed(1)} ms total</span></div><div class="kv"><span>Elapsed</span><span>${(result.elapsedMs/1000).toFixed(1)} s, ${result.samples.length} measured frames</span></div><div class="kv"><span>Tile Cache</span><span>${hitRate}% hit (${m.tileHits}/${hitTotal})</span></div><div class="kv"><span>Texture Cache</span><span>${texHitRate}% hit, uploads ${m.textureUploads}</span></div><div class="kv"><span>GL</span><span>${webglEnabled?'ON':'OFF'} / ${blend?'Blend fallback':'Normal'}</span></div><div class="kv"><span>Hardware</span><span>${esc(hardwareProfile.tier)} · ${hardwareProfile.logicalCores} threads · WebGL2 ${hardwareProfile.webgl2?'yes':'no'}</span></div><div class="kv"><span>GPU Vector</span><span>${(gpuVectorState.bytes/1048576).toFixed(1)} MB · build ${gpuVectorState.buildMs.toFixed(1)} ms · draw ${gpuVectorState.drawMs.toFixed(2)} ms</span></div>${result.stages.map(benchStageRow).join('')}`}
const ARDENIX_TORTURE_PROFILE='load-settle-gesture-torture-v2';
const ARDENIX_TORTURE_CYCLES=14;
function tortureClientPoint(fx=.5,fy=.5){const r=canvas.getBoundingClientRect();return {x:r.left+Math.max(4,Math.min(r.width-4,r.width*fx)),y:r.top+Math.max(4,Math.min(r.height-4,r.height*fy))}}
function tortureMouse(type,x,y,button=1,buttons=4){const e=new MouseEvent(type,{bubbles:true,cancelable:true,clientX:x,clientY:y,button,buttons});canvas.dispatchEvent(e)}
function tortureWheel(x,y,deltaY){const e=new WheelEvent('wheel',{bubbles:true,cancelable:true,clientX:x,clientY:y,deltaY,deltaMode:0});canvas.dispatchEvent(e)}
async function tortureWheelBurst(stats,fx,fy,delta,count=12,interval=8){const p=tortureClientPoint(fx,fy);for(let i=0;i<count;i++){tortureWheel(p.x,p.y,delta);stats.wheelEvents++;await sleep(interval)}}
// Closed pan path: begins and ends at viewport center, so pan stress does not drift the board off-screen.
async function torturePanOscillation(stats,cycle,steps=30,interval=8,withWheel=true){
  const start=tortureClientPoint(.5,.5);tortureMouse('mousedown',start.x,start.y,1,4);stats.panStarts++;
  for(let i=0;i<steps;i++){
    const t=(i+1)/steps,envelope=Math.sin(Math.PI*t),phase=cycle*.73+t*Math.PI*4;
    const fx=.5+Math.sin(phase)*.31*envelope,fy=.5+Math.cos(phase*.87)*.25*envelope,p=tortureClientPoint(fx,fy);
    tortureMouse('mousemove',p.x,p.y,1,4);stats.panMoves++;
    if(withWheel&&i%3===1){const dir=((i/3|0)+cycle)%2===0?-100:100;tortureWheel(p.x,p.y,dir);stats.wheelEvents++;stats.overlapWheelEvents++}
    await sleep(interval)
  }
  const end=tortureClientPoint(.5,.5);tortureMouse('mousemove',end.x,end.y,1,4);stats.panMoves++;tortureMouse('mouseup',end.x,end.y,1,0);stats.panEnds++
}
function tortureNeedsRecenter(base){const r=canvas.getBoundingClientRect(),dx=Math.abs(offX-base.offX),dy=Math.abs(offY-base.offY),ratio=base.scale>0?scale/base.scale:1;return dx>r.width*.75||dy>r.height*.75||ratio<.16||ratio>7}
async function tortureRecenterIfNeeded(stats,base){if(!tortureNeedsRecenter(base))return false;stallMark('torture-recenter',{scale,baseScale:base.scale});cancelSmoothWheelZoom(false);cancelGestureHandoffFinalize('torture-recenter');scale=base.scale;offX=base.offX;offY=base.offY;invalidateRenderCache();draw();await nextFrame();await sleep(80);stats.recenters++;return true}
async function tortureQuietStartRefine(stats,ms=265){stats.refineStartWindows++;stallMark('torture-refine-start-window',{ms});await sleep(ms)}
async function tortureFullSettle(stats,maxWorkerMs=950){stats.fullSettleWindows++;stallMark('torture-full-settle-start',{maxWorkerMs});await sleep(265);await waitProgressiveRefineDone(maxWorkerMs);await sleep(110);await nextFrame();stallMark('torture-full-settle-end',{});}
function tortureResultHtml(result){const r=result.stall,delta=result.handoffDelta,tex=result.textureDelta,s=result.stats;return `<div class="auditHead">Ardenix Load/Settle Torture Test</div><div class="kv"><span>Profile</span><span>${ARDENIX_TORTURE_PROFILE} · ${ARDENIX_TORTURE_CYCLES} cycles</span></div><div class="kv"><span>Duration</span><span>${(result.elapsedMs/1000).toFixed(1)} s</span></div><div class="kv"><span>Input load</span><span>${s.wheelEvents} wheel · ${s.panMoves} pan moves · ${s.overlapWheelEvents} overlap wheels</span></div><div class="kv"><span>Load windows</span><span>${s.refineStartWindows} refine-start attacks · ${s.fullSettleWindows} full settles · ${s.recenters} safety recenters</span></div><div class="kv"><span>RAF P95 / P99</span><span>${r.raf.p95Ms.toFixed(2)} / ${r.raf.p99Ms.toFixed(2)} ms</span></div><div class="kv"><span>RAF Worst</span><span>${r.raf.worstMs.toFixed(2)} ms</span></div><div class="kv"><span>&gt;33 / &gt;100 ms</span><span>${r.raf.over33} / ${r.raf.over100}</span></div><div class="kv"><span>Worst LoAF / Render Delay</span><span>${r.worstLoafMs.toFixed(2)} / ${r.worstRenderDelayMs.toFixed(2)} ms</span></div><div class="kv"><span>GPU Worst</span><span>${r.gpuTimerWorstMs.toFixed(3)} ms</span></div><div class="kv"><span>Pan↔Zoom handoffs</span><span>${delta.zoomToPan+delta.panToZoom} (${delta.zoomToPan} Z→P / ${delta.panToZoom} P→Z)</span></div><div class="kv"><span>Final texture staging/swaps</span><span>${tex.stageUploads} / ${tex.swaps} · drops ${tex.drops}</span></div><div class="kv"><span>Present path</span><span>${esc(r.gpuPresentPath||'-')}</span></div><div class="small">V2 deliberately alternates violent interaction, 220 ms+ refine-start windows, full worker/final-settle windows, and immediate post-final attacks. Pan paths close back to center so the board stays loaded.</div>`}
async function runBenchmark(){
  if(!project){msg('FPS stres testi için önce Gerber/proje aç.');return}if(benchRunning){msg('FPS stres testi zaten çalışıyor.');return}
  benchRunning=true;const btn=qs('#benchBtn'),oldText=btn?.textContent,saved={scale,offX,offY,hoverInspect,auditVisible,dcodeFilter,panToolActive,mode,pointerEvents:canvas.style.pointerEvents};if(btn){btn.textContent='STRESS';btn.disabled=true}
  const before=window.ArdenixInteraction.state(),stats={wheelEvents:0,panStarts:0,panMoves:0,panEnds:0,overlapWheelEvents:0,refineStartWindows:0,fullSettleWindows:0,recenters:0,cycles:ARDENIX_TORTURE_CYCLES};
  try{
    hoverInspect=false;dcodeFilter=null;cancelSmoothWheelZoom(false);cancelGestureHandoffFinalize('torture-start');if(dragging||middlePanning){dragging=false;middlePanning=false;endPanPreview()}fit();draw();await nextFrame();await waitProgressiveRefineDone(1800);await sleep(120);await nextFrame();const base={scale,offX,offY};canvas.style.pointerEvents='none';await sleep(100);window.ArdenixStallProfiler.start(0);stallMark('torture-start',{profile:ARDENIX_TORTURE_PROFILE,cycles:ARDENIX_TORTURE_CYCLES});const started=performance.now();
    msg('FPS TORTURE V2: yükle → refine başlat → iptal et → tam settle → tekrar saldır…');
    for(let cycle=0;cycle<ARDENIX_TORTURE_CYCLES;cycle++){
      if(btn)btn.textContent=`${cycle+1}/${ARDENIX_TORTURE_CYCLES}`;stallMark('torture-cycle-start',{cycle:cycle+1});
      await tortureRecenterIfNeeded(stats,base);
      const dir=cycle%2===0?-120:120,fx=cycle%2===0?.38:.62,fy=cycle%3===0?.40:.60;

      // A) Heavy visible interaction + real pan/wheel overlap, but closed pan path prevents drift.
      stallMark('torture-phase',{cycle:cycle+1,phase:'overlap-load'});
      await tortureWheelBurst(stats,fx,fy,dir,14,8);await sleep(16);
      await torturePanOscillation(stats,cycle,30,8,true);await sleep(18);
      await tortureWheelBurst(stats,1-fx,1-fy,-dir,14,8);await sleep(40);

      // B) Let 220 ms quiet-finalize expire so worker refine actually starts, then attack it mid-flight.
      stallMark('torture-phase',{cycle:cycle+1,phase:'refine-start-then-cancel'});
      await tortureWheelBurst(stats,.47,.53,dir,8,8);
      await tortureQuietStartRefine(stats,270);
      stats.refineCancelAttacks=(stats.refineCancelAttacks||0)+1;stallMark('torture-refine-cancel-attack',{cycle:cycle+1});
      await tortureWheelBurst(stats,.53,.47,-dir,8,8);
      await torturePanOscillation(stats,cycle+41,16,8,cycle%2===0);await sleep(45);

      // C) Now intentionally allow worker refine + final bitmap + staging texture + swap to complete.
      stallMark('torture-phase',{cycle:cycle+1,phase:'full-settle'});
      await tortureWheelBurst(stats,.5,.5,dir,10,8);
      await torturePanOscillation(stats,cycle+83,20,8,false);
      await tortureFullSettle(stats,950);

      // D) Immediately hit the freshly settled/final-swapped surface again.
      stallMark('torture-phase',{cycle:cycle+1,phase:'post-final-attack'});
      stats.postFinalAttacks=(stats.postFinalAttacks||0)+1;
      await tortureWheelBurst(stats,.5,.5,-dir,12,8);
      await torturePanOscillation(stats,cycle+127,18,8,true);await sleep(55);
      stallMark('torture-cycle-end',{cycle:cycle+1});
    }
    // Final full settle is part of the measured profile on purpose.
    await tortureFullSettle(stats,1200);stallMark('torture-end',{profile:ARDENIX_TORTURE_PROFILE});const stall=window.ArdenixStallProfiler.stop(),after=window.ArdenixInteraction.state(),elapsedMs=performance.now()-started;
    const handoffDelta={zoomToPan:after.gestureHandoffZoomToPan-before.gestureHandoffZoomToPan,panToZoom:after.gestureHandoffPanToZoom-before.gestureHandoffPanToZoom,activePanWheel:after.gestureHandoffActivePanWheelStarts-before.gestureHandoffActivePanWheelStarts,suppressedPanRafs:after.gestureHandoffSuppressedPanRafs-before.gestureHandoffSuppressedPanRafs};
    const textureDelta={stageUploads:after.presentationFinalTextureStageUploads-before.presentationFinalTextureStageUploads,swaps:after.presentationFinalTextureSwaps-before.presentationFinalTextureSwaps,drops:after.presentationFinalTextureSwapDrops-before.presentationFinalTextureSwapDrops,worstSwapMs:after.presentationFinalTextureSwapWorstMs};
    const result={version:APP_VERSION,profile:ARDENIX_TORTURE_PROFILE,elapsedMs,stats,stall,handoffDelta,textureDelta,interaction:after};window.__ardenixLastBenchmark=result;window.__ardenixLastTorture=result;console.log('ARDENIX DETERMINISTIC TORTURE RESULT',result);console.table({version:APP_VERSION,profile:ARDENIX_TORTURE_PROFILE,elapsedMs:stallRound(elapsedMs),wheelEvents:stats.wheelEvents,panMoves:stats.panMoves,overlapWheels:stats.overlapWheelEvents,refineStartWindows:stats.refineStartWindows,refineCancelAttacks:stats.refineCancelAttacks||0,fullSettleWindows:stats.fullSettleWindows,postFinalAttacks:stats.postFinalAttacks||0,recenters:stats.recenters,rafP95:stall.raf.p95Ms,rafP99:stall.raf.p99Ms,rafWorst:stall.raf.worstMs,framesOver33:stall.raf.over33,framesOver100:stall.raf.over100,worstLoaf:stall.worstLoafMs,worstRenderDelay:stall.worstRenderDelayMs,gpuWorst:stall.gpuTimerWorstMs,finalStageUploads:textureDelta.stageUploads,finalTextureSwaps:textureDelta.swaps,finalSwapDrops:textureDelta.drops});qs('#toolInfo').innerHTML=tortureResultHtml(result);msg(`FPS TORTURE V2 tamam: P99 ${stall.raf.p99Ms.toFixed(1)} ms · Worst ${stall.raf.worstMs.toFixed(1)} ms · >100 ms ${stall.raf.over100} · full settle ${stats.fullSettleWindows}.`)
  }catch(e){console.error(e);try{if(stallProfiler.active)window.ArdenixStallProfiler.stop()}catch(_){}msg(`FPS stres testi hata: ${e.message}`)}finally{
    try{if(dragging||middlePanning){dragging=false;middlePanning=false;endPanPreview()}cancelSmoothWheelZoom(false);cancelGestureHandoffFinalize('torture-end');cancelZoomPreview();cancelProgressiveRefine()}catch(_){}
    scale=saved.scale;offX=saved.offX;offY=saved.offY;hoverInspect=saved.hoverInspect;auditVisible=saved.auditVisible;dcodeFilter=saved.dcodeFilter;panToolActive=saved.panToolActive;mode=saved.mode;canvas.style.pointerEvents=saved.pointerEvents;benchMetrics=null;benchRunning=false;if(btn){btn.textContent=oldText||'FPS';btn.disabled=false}updateHoverButton();invalidateRenderCache();draw();
  }
}
window.ArdenixTorture={run:()=>runBenchmark(),last:()=>window.__ardenixLastTorture||null,profile:()=>({version:APP_VERSION,name:ARDENIX_TORTURE_PROFILE,cycles:ARDENIX_TORTURE_CYCLES})};

function typingTarget(){const el=document.activeElement;return el&&['INPUT','SELECT','TEXTAREA'].includes(el.tagName)}
let phoneShareUrl='';
async function openPhoneSharePanel(){
  if(!project?.jobId){msg('Phone QR Preview için backend üzerinden yüklenmiş bir Gerber projesi aç.');return;}
  const access=workspaceActionAllowed('phone-share');if(!access.ok){msg(access.reason);return;}
  const modal=qs('#phoneModal'),qr=qs('#phoneQr');if(!modal||!qr)return;
  qs('#phoneProject').textContent=project.projectId||workspaceProjectLabel();qs('#phoneUrl').textContent='Bağlantı hazırlanıyor...';qr.innerHTML='';modal.classList.add('show');
  try{
    const r=await fetch(`${API_BASE}/api/share?job=${encodeURIComponent(project.jobId)}`,{cache:'no-store'}),j=await r.json();if(!r.ok||j.error)throw Error(j.error||`HTTP ${r.status}`);
    phoneShareUrl=j.url||'';qs('#phoneUrl').textContent=phoneShareUrl||'-';
    if(window.qrcode&&phoneShareUrl){const q=qrcode(0,'M');q.addData(phoneShareUrl);q.make();qr.innerHTML=q.createImgTag(6,12,'Phone Preview QR');}
    else qr.textContent=phoneShareUrl||'QR oluşturulamadı.';
    msg('Phone QR Preview hazır. Telefon ve PC aynı Wi-Fi ağında olmalı.');
  }catch(e){qs('#phoneUrl').textContent='-';qr.textContent='QR hazırlanamadı';msg(`Phone QR Preview açılamadı: ${e.message}`);}
}
function closePhoneSharePanel(){qs('#phoneModal')?.classList.remove('show')}
async function copyPhoneLink(){if(!phoneShareUrl){msg('Önce QR bağlantısını oluştur.');return}try{await navigator.clipboard.writeText(phoneShareUrl);msg('Phone Preview bağlantısı kopyalandı.')}catch(_){prompt('Bağlantıyı kopyala:',phoneShareUrl)}}
async function sharePhoneLink(){if(!phoneShareUrl){msg('Önce QR bağlantısını oluştur.');return}if(navigator.share){try{await navigator.share({title:'Deka CAM Phone Preview',text:project?.projectId||'Gerber Preview',url:phoneShareUrl});return}catch(e){if(e?.name==='AbortError')return}}await copyPhoneLink()}
addEventListener('keydown',e=>{if(e.key==='Escape'){if(cancelUserOriginPick()||!qs('#userOriginPopup').hidden){userOriginPopup(false);e.preventDefault();msg('Origin seçimi iptal edildi.');return}if(zoomWindowActive){zoomWindowActive=false;zoomWindowBox=null;canvas.classList.remove('zoomWindowCursor');canvas.style.cursor=mode==='measure'?'crosshair':panToolActive?'grab':'default';draw();msg('Pencereyle zoom iptal edildi.');return}if(sourceGroupMoveState){cancelSourceGroupMove();return}if(manualOverlayState){stopManualOverlay();return}if(qs('#layerContext')?.classList.contains('show')){hideLayerContext();return}if(qs('#printModal').classList.contains('show')){closePrintDialog();return}if(qs('#compareModal').classList.contains('show')){closeComparePanel();return}if(qs('#phoneModal').classList.contains('show')){closePhoneSharePanel();return}if(qs('#analyzeModal')?.classList.contains('show')){window.ArdenixAnalyze?.close?.();return}if(selectedDims.size||selectBox){selectedDims.clear();selectedAnnotation=null;selectBox=null;draw();msg('Selection temizlendi.');return}if(panToolActive){setPanTool(false);return}cancelMeasure();return}if(typingTarget())return;if(activeWorkspace==='gerber-viewer'&&e.altKey&&e.key==='ArrowLeft'){e.preventDefault();viewerViewBack();return}if(activeWorkspace==='gerber-viewer'&&e.altKey&&e.key==='ArrowRight'){e.preventDefault();viewerViewForward();return}if(activeWorkspace==='gerber-viewer'&&!e.ctrlKey&&!e.altKey&&!e.metaKey&&e.key.toLowerCase()==='z'&&mode!=='measure'){e.preventDefault();toggleZoomWindow();return}if(e.key==='F2'){e.preventDefault();runMenuAction(e.shiftKey?'import-drill':'import-gerber');return}if(e.key==='F4'&&!e.ctrlKey&&!e.altKey&&!e.metaKey){e.preventDefault();runMenuAction('import-gerber');return}if(e.key==='F8'&&!e.ctrlKey&&!e.altKey&&!e.metaKey){e.preventDefault();runMenuAction('analyze-dashboard');return}if(sourceGroupMoveState?.stage==='target'&&(e.code==='Space'||e.key===' ')){e.preventDefault();updateSourceGroupMoveTransform('rotate');return}if(sourceGroupMoveState?.stage==='target'&&e.key.toLowerCase()==='x'&&!e.ctrlKey&&!e.altKey&&!e.metaKey){e.preventDefault();updateSourceGroupMoveTransform('mirrorX');return}if(sourceGroupMoveState?.stage==='target'&&e.key.toLowerCase()==='y'&&!e.ctrlKey&&!e.altKey&&!e.metaKey){e.preventDefault();updateSourceGroupMoveTransform('mirrorY');return}if((e.code==='Space'||e.key===' ')&&cycleSelectedArrowDimension()){e.preventDefault();return}if((e.code==='Space'||e.key===' ')&&compareOverlaySession?.active){e.preventDefault();compareCycleViewMode();return}const k=e.key.toLowerCase();if(mode==='measure'&&!e.ctrlKey&&!e.altKey&&!e.metaKey){if(e.shiftKey&&k==='d'){e.preventDefault();setMeasureKind('diameter');return}if(k==='w'){e.preventDefault();setMeasureKind('wl');return}if(k==='h'){e.preventDefault();setMeasureKind('horizontal');return}if(k==='v'){e.preventDefault();setMeasureKind('vertical');return}if(k==='p'){e.preventDefault();setMeasureKind('parallel');return}if(k==='r'){e.preventDefault();setMeasureKind('radius');return}if(k==='c'){e.preventDefault();setMeasureKind('center');return}if(k==='e'){e.preventDefault();setMeasureKind('edge');return}if(k==='a'){e.preventDefault();setMeasureKind('angle');return}if(k==='f'){e.preventDefault();setMeasureKind('free');return}}if(k==='p'&&!e.ctrlKey&&!e.altKey&&!e.metaKey&&mode!=='measure'){e.preventDefault();togglePanTool();return}if(k==='d'&&!e.ctrlKey&&!e.altKey&&!e.metaKey){e.preventDefault();toggleMeasure();return}if(e.ctrlKey&&(e.key==='0'||e.code==='Digit0')){e.preventDefault();allLayersVisible();return}if(e.shiftKey&&(e.key===')'||e.key==='0'||e.code==='Digit0')){e.preventDefault();toggleAllLayers();return}if(e.shiftKey&&(e.key==='+'||e.key==='='||e.code==='Equal')){e.preventDefault();nextLayer();return}if(e.shiftKey&&e.key==='Backspace'){e.preventDefault();previousLayer();return}if(e.key==='ArrowDown'){e.preventDefault();nextLayer();return}if(e.key==='ArrowUp'){e.preventDefault();previousLayer();return}if(e.key==='Delete'&&dimensions.length){if(deleteSelectedDimensions())return;dimensions.pop();markViewerDocumentDirty('dimension deleted');draw();updateInspector();msg('Son dimension silindi.')}if(e.ctrlKey&&e.shiftKey&&k==='s'){e.preventDefault();saveWorkspace(true);return}if(e.ctrlKey&&k==='s'){e.preventDefault();saveWorkspace();return}if(e.ctrlKey&&e.shiftKey&&k==='o'){e.preventDefault();chooseWorkspaceFile();return}if(e.ctrlKey&&k==='o'){e.preventDefault();qs('#fileInput').click();return}if(e.ctrlKey&&k==='p'){e.preventDefault();openPrintDialog();return}});
function runMenuAction(action){const access=workspaceActionAllowed(action);if(!access.ok){msg(access.reason);return;}if(action==='report-measurements'){openMeasurementReport();return}if(action==='report-print-all'){printMeasurementReport(false);return}if(action==='report-return-viewer'){closeMeasurementReport();return}if(action.startsWith('analyze-')&&!ardenixRequireFeature('viewer.analysis','Viewer Analyze araçları'))return;if((action==='export-png'||action==='export-json')&&!ardenixRequireFeature('viewer.export','Viewer dışa aktarma'))return;if(action==='viewer-fit'||action==='viewer-fit-board'){qs('#fitBtn')?.click();return}if(action==='viewer-fit-data'){if(project){cancelSmoothWheelZoom(false);commitViewGesture();rememberViewBeforeAction();fitData();draw()}return}if(action==='viewer-fit-layer'){fitActiveLayer();return}if(action==='viewer-zoom-window'){toggleZoomWindow();return}if(action==='viewer-view-back'){viewerViewBack();return}if(action==='viewer-view-forward'){viewerViewForward();return}if(action==='viewer-rotate-left'){rotateView(-90);return}if(action==='viewer-rotate-right'){rotateView(90);return}if(action==='viewer-mirror-horizontal'){mirrorView('mirrorX');return}if(action==='viewer-mirror-vertical'){mirrorView('mirrorY');return}if(action==='viewer-side-top'){setViewOrientation({rotation:0,mirrorX:false,mirrorY:false});return}if(action==='viewer-side-bottom'){setViewOrientation({rotation:0,mirrorX:true,mirrorY:false});return}if(action==='viewer-orientation-reset'){resetViewOrientation();return}if(action==='viewer-display-filled'){setViewerDisplayMode('filled');return}if(action==='viewer-display-outline'){setViewerDisplayMode('outline');return}if(action==='viewer-display-centerline'){setViewerDisplayMode('centerline');return}if(action==='viewer-zoom-in'){qs('#zoomIn')?.click();return}if(action==='viewer-zoom-out'){qs('#zoomOut')?.click();return}if(action==='viewer-grid'){qs('#gridBtn')?.click();return}if(action==='viewer-units'){qs('#unitsBtn')?.click();return}if(action==='viewer-left-panel'){qs('#leftPanelToggleBtn')?.click();return}if(action==='viewer-right-panel'){qs('#rightPanelToggleBtn')?.click();return}if(action==='viewer-focus'){qs('#canvasFocusBtn')?.click();return}if(action==='viewer-select'){setPanTool(false);cancelMeasure();mode='pan';canvas.style.cursor='default';msg('Select / inceleme modu.');return}if(action==='viewer-pan'){qs('#panBtn')?.click();return}if(action==='viewer-inspect'){if(!ardenixRequireFeature('viewer.inspect','Inspect aracı'))return;qs('#hoverBtn')?.click();return}if(action==='viewer-measure'){if(!ardenixRequireFeature('viewer.measure.basic','Ölçüm araçları'))return;qs('#measureBtn')?.click();return}if(action==='viewer-note'){return runMenuAction('edit-note-add')}if(action==='viewer-screenshot'){exportViewportPng();return}if(action==='viewer-diagnostics-renderer'){qs('#webglBtn')?.click();return}if(action==='viewer-diagnostics-benchmark'){qs('#benchBtn')?.click();return}if(action==='viewer-diagnostics-audit'){qs('#auditToggleBtn')?.click();return}if(window.ArdenixAnalyze?.handle?.(action))return;if((action==='compare-open'||action==='compare-layer-map'||action==='compare-overlay'||action==='compare-diff'||action==='compare-blink')&&!ardenixRequireFeature('compare','Gerber Compare modu'))return;if(action.startsWith('stencil-')&&!action.startsWith('stencil-edit-')&&!action.startsWith('stencil-review-')&&!ardenixRequireFeature('stencil_compare','Stencil Compare modu'))return;if((action==='pcb-3d'||action==='import-step'||action==='phone-share')&&!ardenixRequireFeature('pcb3d','3D View modu'))return;if(action==='new'){resetTransientRenderState();window.ArdenixAssembly?.reset?.({restoreVisibility:false,reason:'new'});mode='pan';panToolActive=false;measureStart=null;measureHover=null;updateDimensionButtons();markViewerDocumentSaved();activeDocument=createDocumentContext('gerber',null,'viewer-gerber');setWorkspaceContext('gerber-viewer',{documentKind:'gerber',reason:'new job'});viewerStateSnapshot=null;pendingStandaloneImportKind='gerber';pendingProjectImportMode='replace';pendingImportDisplayName=null;collapsedSourceGroups.clear();sourceGroupMoveState=null;manualOverlayState=null;syncBlendButton();project=null;resetUserOriginForProject();active=null;forceResetViewOrientation();resetViewHistory();workspaceFileName=null;workspaceFileHandle=null;workspaceProjectName=null;pendingWorkspace=null;lastWorkspaceReport=null;dimensions=[];selectedDims.clear();selectBox=null;hoverInspect=false;blend=false;onlyActive=false;unitMode='mm';hoverHit=null;savedLayerVisibility=null;toolbarLayerFocus=null;snapGrid=null;dcodeFilter=null;auditVisible=false;compareMapping={};comparePanelMapping={};compareOrientation={rotation:0,mirrorX:false,mirrorY:false,matrix:affineIdentity(),center:null};compareReferenceProject=null;comparePanelProject=null;pendingCompareSlot=null;compareStep='single';compareOriginMode=null;compareOrigins={reference:null,panel:null};compareOverlaySession=null;compareDiffItems=[];compareSelectedDiffId=null;compareMarkedRole=null;compareMarkerHover=null;compareDiffDirty=true;stencilPcbProject=null;stencilStencilProject=null;pendingStencilSlot=null;stencilPcbMapping={};stencilStencilMapping={};stencilPasteRole='top_paste';stencilOrientation={mirrorX:false,mirrorY:false,rotate:0};stencilStep='pcb';stencilShowAll=false;stencilOrigins={pcb:null,stencil:null};repairSession={active:false,netlist:null,selectedNet:'',leftProbe:null,rightProbe:null,bom:null,pnp:null,photo:null,search:''};window.ArdenixStencilEditor?.reset?.();window.ArdenixStencilReview?.reset?.();invalidateAllRenderCaches();qs('#blendBtn').classList.toggle('on',blend);updateWebGLButton();renderEmpty();updateUnitUi(false);hideStartScreen();updateWorkspaceCapabilities();draw();setStartupMode('gerber');msg('New job hazır. Portal açılmadı; sol panelden veya File > Open ile proje açabilirsin.')}else if(action==='open'||action==='open-files'){pendingProjectImportMode='replace';pendingImportDisplayName=null;pendingStandaloneImportKind='gerber';qs('#fileInput').click()}else if(action==='import-gerber'||action==='import-drill'||action==='import-directory'){
  if(project&&(activeWorkspace!=='gerber-viewer'||viewerDocumentKind()!=='gerber')){msg('Ek Gerber/Drill katmanı yalnızca Gerber Viewer içindeki açık PCB projesine eklenebilir.');return}
  pendingStandaloneImportKind='gerber';pendingProjectImportMode=project?(action==='import-drill'?'append-drill':'append-gerber'):'replace';pendingImportDisplayName=null;
  if(action==='import-directory')qs('#folderInput').click();else qs('#fileInput').click();
  msg(project?(action==='import-drill'?'Mevcut projeye eklenecek Drill / Rout dosyasını seç.':'Mevcut projeye eklenecek Gerber / ZIP dosyasını seç.'):'İlk Gerber projesini seç.');
}else if(action==='import-stencil'){pendingProjectImportMode='replace';pendingImportDisplayName=null;pendingStandaloneImportKind='stencil';qs('#fileInput').click();msg('Stencil Viewer için elek/GBX dosyasını seç. Bu import yalnızca stencil rolüyle açılır.')}else if(action==='open-folder'){pendingProjectImportMode='replace';pendingImportDisplayName=null;pendingStandaloneImportKind='gerber';qs('#folderInput').click()}else if(action==='open-workspace'){chooseWorkspaceFile()}else if(action==='save-workspace'){saveWorkspace(false)}else if(action==='save-workspace-as'){saveWorkspace(true)}else if(action==='export-png'){exportPng()}else if(action==='export-json'){exportJson()}else if(action==='properties'){showProperties()}else if(action==='print'){openPrintDialog()}else if(action==='compare-open'||action==='compare-layer-map'){openGerberCompareFresh()}else if(action==='stencil-open'){openStencilComparePanel()}else if(action==='stencil-top'){stencilPasteRole='top_paste';openStencilComparePanel()}else if(action==='stencil-bottom'){stencilPasteRole='bottom_paste';openStencilComparePanel()}else if(action==='stencil-auto-fit'){openStencilComparePanel();stencilAutoFit()}else if(action==='stencil-mirror-x'){openStencilComparePanel();stencilSetOrientation('mirrorX')}else if(action==='stencil-mirror-y'){openStencilComparePanel();stencilSetOrientation('mirrorY')}else if(action==='stencil-rotate-180'){openStencilComparePanel();stencilSetRotation(180)}else if(action==='compare-overlay'){compareSetViewMode('overlay')}else if(action==='compare-diff'){compareSetViewMode('diff')}else if(action==='compare-blink'){compareCycleViewMode()}else if(action==='phone-share'){if(workspaceIsAssembly())window.ArdenixAssembly?.deactivate?.();openPhoneSharePanel()}else if(action==='pcb-3d'){if(workspaceIsAssembly())window.ArdenixAssembly?.deactivate?.();window.openPcb3DPanel?.()}else if(action==='import-step'){window.importPcb3DModelAsset?.()}else if(action==='system-test'){window.open('/test-setup','ardenix-system-test')}else if(action==='exit'){msg('Browser güvenliği nedeniyle pencere otomatik kapatılamayabilir. Sekmeyi kapatabilirsin.')}}
function renderEmpty(){syncBlendButton();syncViewerDisplayModeUi();hoverHit=null;toolbarLayerFocus=null;dcodeFilter=null;updateAuditButton();updateHoverButton();qs('#layerCount').textContent='0';qs('#layerSelect').innerHTML='<option value="">All Visible Layers</option>';if(qs('#onlyActive'))qs('#onlyActive').checked=false;const d=qs('#dcode'),n=qs('#net');if(d)d.value='D ?';if(n)n.value='Net ?';qs('#layers').innerHTML='<div class="panel small">Proje yüklendiğinde katman tablosu burada görünür.</div>';qs('#projectId').removeAttribute('data-i18n-raw');qs('#projectId').textContent='Yok';qs('#sumLayers').textContent='-';qs('#sumObjects').textContent='-';qs('#sumSize').textContent='-';qs('#activeName').textContent='-';qs('#activeKind').textContent='-';qs('#activeObjects').textContent='-';qs('#toolInfo').textContent='Layer seç.';updateWorkspacePanel();updateLayerButtons();syncRightPanelMode()}
function exportPng(){if(!ardenixRequireFeature('viewer.export','PNG dışa aktarma'))return false;if(!project){msg('Export için önce proje aç.');return false}const layers=project.layers.filter(l=>l.visible);if(!layers.length){msg('Export için görünür layer yok.');return false}const rendered=renderObjectsToCanvas(layers,{pxPerMm:10,bg:'#0b0f14'});const a=document.createElement('a');a.download=`${project.projectId||'ardenix_cam'}_visible_layers.png`;a.href=rendered.data;a.click();msg('Visible layers full-board PNG export hazırlandı.');return true}
function exportViewportPng(){if(!ardenixRequireFeature('viewer.export','Viewport ekran görüntüsü'))return false;if(!project){msg('Screenshot için önce proje aç.');return false}const a=document.createElement('a');a.download=`${project.projectId||'ardenix_cam'}_viewport.png`;a.href=canvas.toDataURL('image/png');a.click();msg('Viewport screenshot PNG alındı.');return true}
function exportJson(){if(!ardenixRequireFeature('viewer.export','JSON dışa aktarma'))return false;if(!project){msg('Export için önce proje aç.');return false}const blob=new Blob([JSON.stringify(project,projectJsonReplacer,2)],{type:'application/json'});const a=document.createElement('a');a.download=`${project.projectId||'ardenix_cam'}.json`;a.href=URL.createObjectURL(blob);a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);msg('JSON snapshot export hazırlandı.');return true}
function selectedRadio(name){return qs(`input[name="${name}"]:checked`)?.value||''}
function cloneProjectForPackage(){return JSON.parse(JSON.stringify(project,projectJsonReplacer))}
function workspaceState(){if(!project)return null;return {format:'ardenix.cam.workspace',packageKind:'project',version:APP_VERSION,savedAt:new Date().toISOString(),displayName:workspaceProjectLabel(),project:{id:project.projectId,displayName:workspaceProjectLabel(),signature:projectSignature(),summary:project.summary,layers:project.layers.map(l=>({id:l.id,name:l.name,kind:l.kind,objectCount:l.objectCount}))},embeddedProject:cloneProjectForPackage(),userOrigin:userOriginState(),active,view:{scale,offX,offY,orientation:normalizeViewOrientation(),displayMode:viewerDisplayMode,grid,blend,hoverInspect,onlyActive,unitMode,toolbarLayerFocus,savedLayerVisibility,leftW:getComputedStyle(document.documentElement).getPropertyValue('--leftW').trim()},bareBoardViews:window.ArdenixBareBoardViews?.serialize?.()||null,compare:{mapping:compareMapping},layerStepIndex,layers:project.layers.map(layerAliasRecord),dimensionStyle:snapshotDimensionStyle(),dimensions:dimensions.map(d=>JSON.parse(JSON.stringify({...d,_did:undefined}))),context:{activeWorkspace,documentKind:viewerDocumentKind(),sourceRole:activeDocument?.sourceRole||'viewer-gerber'},repair:{netlist:repairSession.netlist,selectedNet:repairSession.selectedNet,leftProbe:repairSession.leftProbe,rightProbe:repairSession.rightProbe,bomName:repairSession.bom?.name||null,pnpName:repairSession.pnp?.name||null,photoName:repairSession.photo?.name||null},assembly:window.ArdenixAssembly?.serialize?.()||null,pnp:window.ArdenixPnpAnchor?.serialize?.()||null,print:{content:selectedRadio('printContent'),colors:selectedRadio('printColors'),scale:selectedRadio('printScale'),factor:qs('#printFactor').value,header:qs('#printHeader').checked,layerInfo:qs('#printLayerInfo').checked,fullPath:qs('#printFullPath').checked,frame:qs('#printFrame').checked}}}
let workspaceSaveBusy=false;
function suggestedWorkspaceName(forceDefault=false){
  const base=forceDefault?projectCamDateName():(workspaceProjectName||projectNameFromFile(workspaceFileName)||projectCamDateName());
  return `${String(base).replace(/[\/:*?"<>|]+/g,'_')}.arxcam`;
}
function workspaceSavePayload(name=suggestedWorkspaceName()){
  try{
    if(layerOpacitySettle.timer)commitLayerOpacity();
    const ws=workspaceState();
    if(!ws){msg('Project kaydı için önce Gerber/proje aç.');return null}
    const targetDisplayName=projectNameFromFile(name)||workspaceProjectLabel();
    ws.displayName=targetDisplayName;if(ws.project)ws.project.displayName=targetDisplayName;
    const text=JSON.stringify(ws);if(!text||text.length<32)throw Error('ARXCAM paketi boş üretildi.');return {ws,text,name};
  }catch(e){
    console.error('ARXCAM package creation failed',e);
    msg(`Project paketi hazırlanamadı: ${e.message}`);
    return null;
  }
}
function completeWorkspaceSave(ws,name,handle=null,mode='Save As'){
  workspaceFileHandle=handle||null;
  workspaceFileName=handle?.name||name;
  workspaceProjectName=projectNameFromFile(workspaceFileName)||projectCamDateName();
  if(ws){ws.displayName=workspaceProjectName;if(ws.project)ws.project.displayName=workspaceProjectName}
  rememberRecent('workspaces',workspaceFileName);markViewerDocumentSaved();updateWorkspacePanel(ws,lastWorkspaceReport);updateWorkspaceModeLabel();
  msg(`Project .arxcam kaydedildi: ${workspaceFileName}. ${mode}`)
}
async function saveWorkspace(forceAs=false){
  if(workspaceSaveBusy){msg('Project kaydı zaten hazırlanıyor.');return false}
  if(!project){msg('Project kaydı için önce Gerber/proje aç.');return false}
  if(forceAs)return saveWorkspaceAs(false);if(!workspaceFileHandle){msg('Save Project için ProjectCam tarihli dosya yolu açılıyor.');return saveWorkspaceAs(true)}
  workspaceSaveBusy=true;
  try{
    msg('Project paketi hazırlanıyor...');
    const pack=workspaceSavePayload(workspaceFileName||workspaceFileHandle.name||suggestedWorkspaceName());if(!pack)return false;
    await writeWorkspaceHandle(workspaceFileHandle,pack.text);
    completeWorkspaceSave(pack.ws,workspaceFileName||workspaceFileHandle.name,workspaceFileHandle,'Mevcut dosya güncellendi.');
    return true;
  }catch(e){
    console.warn('Existing project save failed',e);
    msg(`Mevcut dosyaya yazılamadı: ${e.message}. Save Project As kullan.`);
    return false;
  }finally{workspaceSaveBusy=false}
}
async function saveWorkspaceAs(useDefaultName=false){
  if(workspaceSaveBusy){msg('Project kaydı zaten hazırlanıyor.');return false}
  if(!project){msg('Project kaydı için önce Gerber/proje aç.');return false}
  const name=suggestedWorkspaceName(useDefaultName);
  workspaceSaveBusy=true;
  let handle=null;
  try{
    /* Picker must be opened BEFORE the large Gerber project is serialized.
       Otherwise Chromium transient user activation can expire and the dialog never appears. */
    if(typeof window.showSaveFilePicker==='function'&&window.isSecureContext){
      msg('Save Project As dosya yolu açılıyor...');
      handle=await window.showSaveFilePicker({
        suggestedName:name,
        excludeAcceptAllOption:false,
        types:[{description:'Deka CAM Project (*.arxcam)',accept:{'application/json':['.arxcam']}}]
      });
      msg('Dosya yolu seçildi; project paketi hazırlanıyor...');
      const payload=workspaceSavePayload(handle?.name||name);if(!payload)return false;
      await writeWorkspaceHandle(handle,payload.text);
      completeWorkspaceSave(payload.ws,payload.name,handle,'Dosya yolu seçilerek kaydedildi.');
      return true;
    }
    const payload=workspaceSavePayload(name);if(!payload)return false;
    downloadWorkspaceFallback(payload,new Error('Native Save File Picker bu tarayıcıda kullanılamıyor.'));
    return true;
  }catch(e){
    if(e?.name==='AbortError'){msg('Save Project As iptal edildi.');return false}
    console.warn('Native Save As failed',e);
    const payload=workspaceSavePayload(name);if(!payload)return false;
    downloadWorkspaceFallback(payload,e);
    return true;
  }finally{workspaceSaveBusy=false}
}
function downloadWorkspaceFallback(payload,error=null){const {ws,text,name}=payload;downloadWorkspace(text,name);workspaceFileHandle=null;workspaceProjectName=projectNameFromFile(name)||projectCamDateName();markViewerDocumentSaved();if(ws){ws.displayName=workspaceProjectName;if(ws.project)ws.project.displayName=workspaceProjectName}rememberRecent('workspaces',name);updateWorkspacePanel(ws,lastWorkspaceReport);updateWorkspaceModeLabel();msg(`Dosya yolu penceresi açılamadı${error?`: ${String(error.message||error).replace(/[.]+$/,'')}`:''}. Project .arxcam olarak tarayıcının indirme klasörüne kaydedildi: ${name}`)}
async function writeWorkspaceHandle(handle,text){const writable=await handle.createWritable();await writable.write(text);await writable.close()}
function downloadWorkspace(text,name){const blob=new Blob([text],{type:'application/json'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.download=name.endsWith('.arxcam')?name:`${name}.arxcam`;a.href=url;a.style.display='none';document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1500);workspaceFileName=a.download}
async function chooseWorkspaceFile(){hideOverlay();if(window.showOpenFilePicker){try{const [handle]=await window.showOpenFilePicker({multiple:false,types:[{description:'Deka CAM Workspace',accept:{'application/json':['.arxcam','.json']}}]});const file=await handle.getFile();return await openWorkspaceFile(file,handle)}catch(e){if(e.name!=='AbortError')msg(`Workspace seçilemedi: ${e.message}`);return}}qs('#workspaceInput').click()}
async function openWorkspaceFile(file,handle=null){
  hideOverlay();if(!file)return;
  showFileProcess({title:'ARXCAM projesi açılıyor',label:'Project Package'},file.name||'ARXCAM project',1);
  try{
    if(Number(file.size)===0)throw Error('Seçilen .arxcam dosyası boş (0 byte). Dosyayı yeniden kaydet.');
    updateFileProcess({stage:'upload',percent:18,message:'Proje paketi okunuyor.',fileIndex:1,totalFiles:1});
    const text=await file.text();
    if(!String(text||'').trim())throw Error('Seçilen .arxcam dosyası boş.');
    updateFileProcess({stage:'scan',percent:48,message:'ARXCAM yapısı doğrulanıyor.',fileIndex:1,totalFiles:1});
    const ws=JSON.parse(text);
    if(ws.format!=='ardenix.cam.workspace')throw Error('Geçersiz .arxcam formatı.');
    if((ws.context?.activeWorkspace && ws.context.activeWorkspace!=='gerber-viewer') || ws.compareSessions?.gerber || ws.compareSessions?.stencil || ws.assembly || ws.pnp)throw Error('Bu eski CAM Studio projesi ertelenen modül verisi içeriyor. Orijinal CAM Studio sürümünde açın veya Gerber kaynaklarını Viewer’a yükleyin.');
    workspaceFileHandle=handle;workspaceFileName=file.name;workspaceProjectName=ws.displayName||ws.project?.displayName||projectNameFromFile(file.name)||projectCamDateName();rememberRecent('workspaces',file.name);
    updateFileProcess({stage:'finalize',percent:86,message:'Katmanlar ve çalışma durumu geri yükleniyor.',fileIndex:1,totalFiles:1,layerCount:ws.embeddedProject?.layers?.length||ws.project?.layers?.length||0,objectCount:ws.embeddedProject?.summary?.objectCount||0});
    if(ws.embeddedProject){openProjectPackage(ws,file.name,handle);finishFileProcess({title:'ARXCAM projesi hazır',message:`${workspaceProjectName} açıldı.`,detail:'Katmanlar ve ölçümler geri yüklendi.',fileIndex:1,totalFiles:1,layerCount:ws.embeddedProject?.layers?.length||0,objectCount:ws.embeddedProject?.summary?.objectCount||0});setTimeout(hideFileProcess,500);return}
    if(!project){pendingWorkspace={ws,fileName:file.name,handle};updateWorkspacePanel(ws,null,true);finishFileProcess({title:'Workspace okundu',message:'Gerber projesi bekleniyor.',detail:'Eski state-only workspace için aynı Gerber/projeyi aç.',fileIndex:1,totalFiles:1});setTimeout(hideFileProcess,650);msg('Eski state-only workspace okundu; uygulamak için önce aynı Gerber/projeyi aç.');return}
    applyWorkspace(ws,file.name,handle);finishFileProcess({title:'Workspace uygulandı',message:`${workspaceProjectName} hazır.`,detail:'Katman görünürlükleri ve ölçüler geri yüklendi.',fileIndex:1,totalFiles:1});setTimeout(hideFileProcess,500);
  }catch(e){workspaceFileHandle=null;console.error('ARXCAM open failed',e);failFileProcess(e.message);msg(`.arxcam okunamadı: ${e.message}`)}
}
function setRadio(name,value){const el=qs(`input[name="${name}"][value="${value}"]`);if(el)el.checked=true}
function openProjectPackage(ws,fileName='project.arxcam',handle=null){const embedded=ws.embeddedProject;if(!embedded||!Array.isArray(embedded.layers)||!embedded.layers.length)throw Error('Project package içinde geçerli kart geometrisi yok.');if(!embedded.summary)embedded.summary={layerCount:embedded.layers.length,objectCount:embedded.layers.reduce((n,l)=>n+(l.objects?.length||0),0),widthMm:0,heightMm:0,bounds:{minX:0,minY:0,maxX:1,maxY:1}};workspaceFileName=fileName;workspaceFileHandle=handle;workspaceProjectName=ws.displayName||ws.project?.displayName||projectNameFromFile(fileName)||projectCamDateName();pendingWorkspace=null;loadProject(JSON.parse(JSON.stringify(embedded)),{preserveWorkspace:true,skipPending:true,fromSavedPackage:true,message:`Project package açıldı: ${fileName}`});applyWorkspace(ws,fileName,handle);msg(`Project .arxcam açıldı: ${fileName}. Gerber dosyası gerekmeden kart yüklendi.`)}
function applyWorkspace(ws,fileName='workspace.arxcam',handle=null,fromPending=false){hideOverlay();if(!project){pendingWorkspace={ws,fileName,handle};workspaceFileName=fileName;workspaceFileHandle=handle;workspaceProjectName=ws.displayName||ws.project?.displayName||projectNameFromFile(fileName)||projectCamDateName();updateWorkspacePanel(ws,null,true);msg('Workspace okundu; uygulamak için önce bu workspace ile aynı Gerber/projeyi aç.');return}if(ws.format!=='ardenix.cam.workspace')throw Error('Geçersiz workspace formatı.');const report=compareWorkspace(ws);lastWorkspaceReport=report;workspaceFileName=fileName;workspaceFileHandle=handle;workspaceProjectName=ws.displayName||ws.project?.displayName||projectNameFromFile(fileName)||workspaceProjectName||projectCamDateName();if(report.severe){updateWorkspacePanel(ws,report);msg(`Workspace uygulanmadı: ${fileName}. Katman eşleşmesi bulunamadı.`);return}restoreUserOrigin(ws.userOrigin);const savedLayers=ws.layers||[],byId=new Map(savedLayers.map(l=>[l.id,l])),byName=new Map(savedLayers.map(l=>[l.name,l]));window.ArdenixBareBoardViews?.restore?.(ws.bareBoardViews);for(const l of project.layers){const s=byId.get(l.id)||byName.get(l.name);if(!s)continue;restoreLayerAlias(l,s);if(typeof s.visible==='boolean')l.visible=s.visible;if(s.color)l.color=s.color;if(Number.isFinite(Number(s.opacity)))l.opacity=Number(s.opacity)}invalidateAllRenderCaches();const activeSaved=project.layers.find(l=>l.id===ws.active)||project.layers.find(l=>l.name===ws.active);if(activeSaved)active=activeSaved.id;if(ws.view){if(Number.isFinite(Number(ws.view.scale)))scale=Number(ws.view.scale);if(Number.isFinite(Number(ws.view.offX)))offX=Number(ws.view.offX);if(Number.isFinite(Number(ws.view.offY)))offY=Number(ws.view.offY);viewOrientation=normalizeViewOrientation(ws.view.orientation||{});viewerDisplayMode=normalizeViewerDisplayMode(ws.view.displayMode||viewerDisplayMode);resetViewHistory();syncViewOrientationUi();syncViewerDisplayModeUi();if(typeof ws.view.grid==='boolean')grid=ws.view.grid;if(typeof ws.view.blend==='boolean')blend=ws.view.blend;if(typeof ws.view.hoverInspect==='boolean')hoverInspect=ws.view.hoverInspect;if(typeof ws.view.onlyActive==='boolean')onlyActive=ws.view.onlyActive;if(ws.view.unitMode==='inch'||ws.view.unitMode==='mm')unitMode=ws.view.unitMode;if(ws.view.toolbarLayerFocus)toolbarLayerFocus=ws.view.toolbarLayerFocus;if(Array.isArray(ws.view.savedLayerVisibility))savedLayerVisibility=ws.view.savedLayerVisibility;if(ws.view.leftW)document.documentElement.style.setProperty('--leftW',ws.view.leftW)}compareMapping=ws.compare?.mapping&&typeof ws.compare.mapping==='object'?ws.compare.mapping:{};if(ws.dimensionStyle){currentDimStyle=normalizeDimensionStyle(ws.dimensionStyle);saveDimensionStyle();syncDimensionStyleUi()}dimensions=Array.isArray(ws.dimensions)?ws.dimensions.map(d=>JSON.parse(JSON.stringify(d))):[];selectedDims.clear();nextDimId=0;for(let i=0;i<dimensions.length;i++){const d=dimensions[i];delete d._did;ensureMeasurementMeta(d,i);ensureDimId(d)}layerStepIndex=Number.isFinite(Number(ws.layerStepIndex))?Number(ws.layerStepIndex):-1;if(onlyActive){toolbarLayerFocus=toolbarLayerFocus||active;layerStepIndex=project.layers.findIndex(l=>l.id===active)}if(ws.print){setRadio('printContent',ws.print.content);setRadio('printColors',ws.print.colors);setRadio('printScale',ws.print.scale);if(ws.print.factor!=null)qs('#printFactor').value=ws.print.factor;qs('#printHeader').checked=!!ws.print.header;qs('#printLayerInfo').checked=!!ws.print.layerInfo;qs('#printFullPath').checked=!!ws.print.fullPath;qs('#printFrame').checked=!!ws.print.frame}if(ws.repair?.netlist){repairSession.netlist=ws.repair.netlist;project.netlist=ws.repair.netlist;repairSession.selectedNet=ws.repair.selectedNet||ws.repair.netlist.nets?.[0]?.name||'';repairSession.leftProbe=ws.repair.leftProbe||null;repairSession.rightProbe=ws.repair.rightProbe||null}if(ws.context?.documentKind){activeDocument={...activeDocument,kind:ws.context.documentKind,sourceRole:ws.context.sourceRole||activeDocument.sourceRole,renderProfile:ws.context.documentKind==='stencil'?'metal-stencil':'pcb'}}if(ws.context?.activeWorkspace==='repair-probe'&&repairSession.netlist){repairSession.active=true;activeWorkspace='repair-probe'}if(ws.assembly)window.ArdenixAssembly?.restore?.(ws.assembly);if(ws.context?.activeWorkspace==='assembly-placement'){activeWorkspace='assembly-placement';setTimeout(()=>window.ArdenixAssembly?.open?.(),0)}if(activeWorkspace!=='gerber-viewer'&&viewOrientationActive())forceResetViewOrientation();refreshInteractionIndexes();syncBlendButton();updateHoverButton();updateUnitUi(false);renderLayers();updateInspector();updateWorkspacePanel(ws,report);if(qs('#compareModal')?.classList.contains('show'))renderComparePanel();resize();draw();const pnpRestoreResult=window.ArdenixPnpAnchor?.restore?.(ws.pnp||null);markViewerDocumentSaved();const warn=report.warnings.length?' Uyarı: '+report.warnings.join(' | '):'';
  const pnpNotice=ws.pnp?(pnpRestoreResult?.restored?` PnP origin ve ${pnpRestoreResult.count} komponent geri yüklendi.`:` Uyarı: PnP verisi güvenlik kontrolünden geçmedi (${pnpRestoreResult?.reason||'uyumsuz'}).`):'';
  msg(`Workspace yüklendi: ${fileName}. ${report.matched}/${report.savedLayerCount} layer eşleşti, ${report.dimensions} ölçü yüklendi.${pnpNotice}${warn}`)}
function kindLabel(k){return {top:'Top Copper',bottom:'Bottom Copper',top_mask:'Top Mask',bottom_mask:'Bottom Mask',top_paste:'Top Paste',bottom_paste:'Bottom Paste',top_silk:'Top Silk',bottom_silk:'Bottom Silk',drill:'Drill',outline:'Outline',ignore:'Ignore',review:'Review'}[k]||k||'-'}


function stencilSlotLabel(slot){return slot==='pcb'?'PCB Paste Source':'Stencil / Elek Gerber'}
function stencilMapForSlot(slot){return slot==='stencil'?stencilStencilMapping:stencilPcbMapping}
function stencilProjectForSlot(slot){return slot==='stencil'?stencilStencilProject:stencilPcbProject}
function stencilStepIndex(){return {pcb:0,stencil:1,orientation:2}[stencilStep]??0}
function stencilDefaultMap(l,slot='pcb'){const d=compareLayerDetection(l),name=(l?.name||'').toLowerCase(),kind=d.kind||l?.kind||'review',ln=(l?.meta?.lnLayerName||l?.meta?.x2FileFunction||'').toLowerCase();const txt=`${name} ${ln}`;if(/(bottom|bot|gbp|bsmd|bottomsmd|solderpastebottom|pastebottom|botpast|bottom_paste)/.test(txt)&&/(paste|past|smd|cream|stencil|elek|solderpaste|gbp|bsmd)/.test(txt))return 'bottom_paste';if(/(top|gtp|tsmd|topsmd|solderpastetop|pastetop|toppast|top_paste)/.test(txt)&&/(paste|past|smd|cream|stencil|elek|solderpaste|gtp|tsmd)/.test(txt))return 'top_paste';if(kind==='top_paste'||kind==='bottom_paste')return kind;if(slot==='stencil'&&/(paste|past|smd|cream|stencil|elek|solderpaste)/.test(txt))return /bot|bottom|gbp|bsmd/.test(txt)?'bottom_paste':'top_paste';return 'ignore'}

function stencilUseCurrent(slot){stencilCaptureSlot(slot,true);msg(`${stencilSlotLabel(slot)} aktif projeden alındı.`)}
function stencilLoadSlot(slot){pendingStencilSlot=slot;qs('#fileInput').click();msg(`${stencilSlotLabel(slot)} için dosya seç. GBX stencil Gerber olarak desteklenir.`)}
function stencilSetMapping(id,value,slot='pcb'){const map=stencilMapForSlot(slot);map[id]=value;if(value==='top_paste'||value==='bottom_paste')stencilPasteRole=value;renderStencilComparePanelToModal();msg(`${stencilSlotLabel(slot)} mapping: ${id} -> ${kindLabel(value)}`)}
function stencilIgnoreLayer(id,slot='pcb'){stencilSetMapping(id,'ignore',slot)}
function stencilToggleShowAll(){stencilShowAll=!stencilShowAll;renderStencilComparePanelToModal();msg(stencilShowAll?'Stencil mapping: tüm katmanlar gösteriliyor.':'Stencil mapping: sadece paste/SMD adayları gösteriliyor.')}
function stencilFindRoleLayer(p,role,slot){if(!p)return null;const map=slot==='stencil'?stencilStencilMapping:stencilPcbMapping;return (p.layers||[]).find(l=>(map[l.id]||stencilDefaultMap(l,slot))===role)||null}
function stencilSlotState(slot){const p=stencilProjectForSlot(slot);return p?`<div class="stencilSlotState"><b>${esc(p.projectId||'-')}</b><br><span>${p.layers?.length||0} layer · ${Number(p.summary?.objectCount||0).toLocaleString('tr-TR')} object</span></div>`:`<div class="stencilSlotState empty">Henüz yüklenmedi</div>`}
function stencilIsPasteCandidate(l,slot){const map=stencilMapForSlot(slot),mapped=map[l.id]||stencilDefaultMap(l,slot),d=compareLayerDetection(l),name=(l.name||'').toLowerCase(),ln=(l.meta?.lnLayerName||l.meta?.x2FileFunction||'').toLowerCase();if(mapped==='top_paste'||mapped==='bottom_paste')return true;if(d.kind==='top_paste'||d.kind==='bottom_paste'||l.kind==='top_paste'||l.kind==='bottom_paste')return true;return /(paste|past|smd|cream|solderpaste|stencil|elek)/.test(`${name} ${ln}`)}
function stencilFallbackCandidate(l,slot){const mapped=(stencilMapForSlot(slot)[l.id]||stencilDefaultMap(l,slot));if(mapped==='ignore')return false;if(stencilIsPasteCandidate(l,slot))return true;const n=(l.name||'').toLowerCase();return /(^|[^a-z])(top|bot|bottom)([^a-z]|$)|\.gtp$|\.gbp$/.test(n)}
function stencilCandidateLayers(slot){const p=stencilProjectForSlot(slot);if(!p)return {shown:[],hidden:0,total:0,strictCount:0};const layers=p.layers||[],strict=layers.filter(l=>stencilIsPasteCandidate(l,slot)&&((stencilMapForSlot(slot)[l.id]||stencilDefaultMap(l,slot))!=='ignore')),fallback=layers.filter(l=>stencilFallbackCandidate(l,slot));const base=strict.length?strict:fallback.length?fallback:layers.filter(l=>(stencilMapForSlot(slot)[l.id]||stencilDefaultMap(l,slot))!=='ignore');const shown=stencilShowAll?layers:base;return {shown,hidden:Math.max(0,layers.length-shown.length),total:layers.length,strictCount:strict.length}}
function stencilOptions(selected){const opts=['top_paste','bottom_paste','ignore','review'];return opts.map(k=>`<option value="${k}" ${k===selected?'selected':''}>${kindLabel(k)}</option>`).join('')}
function stencilSideLabel(slot){return slot==='pcb'?'PCB / Paste kaynağı':'Stencil / Elek datası'}
function stencilSlotCard(slot){const p=stencilProjectForSlot(slot),title=slot==='pcb'?'PCB Gerber / Paste Kaynağı':'Stencil / Elek Gerber',desc=slot==='pcb'?'Bu adımda sadece Top Paste veya Bottom Paste adayını seç. Paste yoksa Top/Bottom katmanı geçici aday olarak gösterilir.':'GBX dahil stencil Gerber dosyasını yükle. Sadece paste/SMD apertür adayları listelenir.';return `<div class="stencilCard stencilWizardCard"><div class="stencilCardHead"><div><h3>${esc(title)}</h3><p>${esc(desc)}</p></div>${p?'<span class="stencilOk">OK</span>':'<span class="stencilWait">Bekliyor</span>'}</div>${stencilSlotState(slot)}<div class="stencilActions"><button type="button" onclick="stencilLoadSlot('${slot}')">Import</button><button type="button" onclick="stencilUseCurrent('${slot}')">Aktif projeyi kullan</button>${p?`<button type="button" onclick="stencilClearSlot('${slot}')">Clear</button>`:''}</div>${p?`${slot==='stencil'?stencilEngineeringCard():''}${renderStencilMiniMapping(slot)}`:'<div class="stencilEmptyGuide">Dosyayı buraya yükledikten sonra paste/SMD adayları sade listede görünecek.</div>'}</div>`}
function stencilSetPasteRole(role){stencilPasteRole=role;renderStencilComparePanelToModal();msg(`${kindLabel(role)} stencil compare rolü seçildi.`)}
function stencilAutoFit(){msg('Stencil Auto Fit shell hazır: sonraki fazda 0/90/180/270 + mirror kombinasyonları overlap score ile denenecek.')} 
function stencilOrientationLabel(){const bits=[];if(stencilOrientation.mirrorX)bits.push('Mirror X');if(stencilOrientation.mirrorY)bits.push('Mirror Y');bits.push(`${stencilOrientation.rotate||0}°`);return bits.join(' + ')}
function stencilRoleSummary(){const pcbTop=!!stencilFindRoleLayer(stencilPcbProject,'top_paste','pcb'),pcbBot=!!stencilFindRoleLayer(stencilPcbProject,'bottom_paste','pcb'),stTop=!!stencilFindRoleLayer(stencilStencilProject,'top_paste','stencil'),stBot=!!stencilFindRoleLayer(stencilStencilProject,'bottom_paste','stencil');return `<div class="stencilRoleSummary"><div><b>PCB</b><span>Top Paste: ${pcbTop?'OK':'-'}</span><span>Bottom Paste: ${pcbBot?'OK':'-'}</span></div><div><b>Stencil</b><span>Top Paste: ${stTop?'OK':'-'}</span><span>Bottom Paste: ${stBot?'OK':'-'}</span></div></div>`}
function stencilApplyShell(){const pcb=stencilFindRoleLayer(stencilPcbProject,stencilPasteRole,'pcb'),st=stencilFindRoleLayer(stencilStencilProject,stencilPasteRole,'stencil')||stencilFindRoleLayer(stencilStencilProject,'top_paste','stencil')||stencilFindRoleLayer(stencilStencilProject,'bottom_paste','stencil');if(!(stencilPcbProject&&stencilStencilProject)){msg('Stencil Compare için PCB Gerber ve Stencil Gerber slotlarını yükle.');return}if(!pcb||!st){msg('Seçilen paste rolü için iki tarafta da layer mapping gerekli. Top/Bottom Paste olarak işaretle.');return}msg(`Stencil Compare hazır: ${kindLabel(stencilPasteRole)} · ${stencilOrientationLabel()}. Bir sonraki fazda center/origin align, mirror/rotate transform ve aperture diff bu workflow üzerinden çalışacak.`)}
function renderStencilComparePanelToModal(){const el=qs('#compareContent');if(!el)return;el.innerHTML=renderStencilComparePanel();requestAnimationFrame(renderComparePreviews)}

function compareLayerDetection(l){return l?.meta?.layerDetection||{kind:l?.kind||'review',confidence:50,needsReview:true,reason:'No detection metadata',fileFunction:''}}
function compareConfidenceClass(v){return v>=90?'ok':v>=75?'warn':'bad'}
function compareDefaultMap(l){const d=compareLayerDetection(l),k=d.kind||l?.kind;return COMPARE_KINDS.includes(k)?k:'review'}
function compareProjectLayer(p,id){return p?.layers?.find(l=>l.id===id)}
function cloneCompareProject(p=project){if(!p)return null;const cloned=JSON.parse(JSON.stringify(p,projectJsonReplacer));preparePackedProject(cloned);return cloned}
function compareRoleList(){return COMPARE_KINDS.filter(k=>!['ignore','review'].includes(k))}
function compareMapForSide(side){return side==='panel'?comparePanelMapping:compareMapping}
function compareSlotLabel(slot){return slot==='reference'?'Single / Reference':'Panel'}
function compareCaptureSlot(slot,render=true){if(!project){msg('Compare slotu için önce Gerber yükle.');return}const cloned=cloneCompareProject(project);if(slot==='reference'){compareReferenceProject=cloned;compareMapping={};for(const l of cloned.layers||[])compareMapping[l.id]=compareDefaultMap(l);compareOrientation={rotation:0,mirrorX:false,mirrorY:false,matrix:affineIdentity(),center:null};compareStep='single';compareOrigins.reference=null;compareOverlaySession=null}else{comparePanelProject=cloned;comparePanelMapping={};for(const l of cloned.layers||[])comparePanelMapping[l.id]=compareDefaultMap(l);compareStep='panel';compareOrigins.panel=null;compareOverlaySession=null}if(render)renderComparePanel()}
function compareUseCurrent(slot){compareCaptureSlot(slot,true);msg(`${compareSlotLabel(slot)} slotu aktif projeden alındı.`)}
function compareLoadSlot(slot){pendingCompareSlot=slot;qs('#fileInput').click();msg(`${slot==='reference'?'Single Gerber':'Panel Gerber'} dosyalarını seç.`)}
function compareDrop(e,slot){e.preventDefault();const files=[...(e.dataTransfer?.files||[])];if(!files.length)return;pendingCompareSlot=slot;openFiles(files)}
function compareClearSlot(slot){if(slot==='reference'){compareReferenceProject=null;compareMapping={};compareOrigins.reference=null;compareStep='single'}else{comparePanelProject=null;comparePanelMapping={};compareOrigins.panel=null;compareStep='panel'}compareOverlaySession=null;renderComparePanel();msg(`${compareSlotLabel(slot)} slotu temizlendi.`)}
function compareSetMapping(id,value,side='reference'){const map=compareMapForSide(side);map[id]=value;renderComparePanel();const p=side==='panel'?comparePanelProject:compareReferenceProject,l=compareProjectLayer(p,id);msg(`${side==='panel'?'Panel':'Single'} mapping: ${l?.name||id} -> ${kindLabel(value)}`)}
function compareOptions(selected){return COMPARE_KINDS.map(k=>`<option value="${k}" ${k===selected?'selected':''}>${kindLabel(k)}</option>`).join('')}
function resetGerberCompareWorkflow(){
  const wasStencil=compareOverlaySession?.kind==='stencil'||qs('#compareModal')?.dataset.mode==='stencil'||window.stencilOrientationPreviewActive||compareOriginMode==='stencil-pcb'||compareOriginMode==='stencil-stencil';
  const restore=wasStencil?(stencilPcbProject||null):(compareOverlaySession?.active?(compareReferenceProject||project):project);
  compareOverlaySession=null;compareReferenceProject=null;comparePanelProject=null;pendingCompareSlot=null;
  compareMapping={};comparePanelMapping={};compareOrientation={rotation:0,mirrorX:false,mirrorY:false,matrix:affineIdentity(),center:null};compareStep='single';compareOriginMode=null;compareOriginHover=null;compareOrigins={reference:null,panel:null};
  compareDiffItems=[];compareSelectedDiffId=null;compareMarkedRole=null;compareMarkerHover=null;compareDiffDirty=true;compareDiffBusy=false;
  window.stencilOrientationPreviewActive=false;canvas.style.cursor='default';updateCompareOriginGuide();
  if(restore){project=restore;active=restore.layers?.[0]?.id||null;invalidateAllRenderCaches();buildSnapGrid();cacheObjectBounds();buildSpatialIndex();fit();renderLayers();updateSummary();draw();}
  syncRightPanelMode();updateWorkspaceModeLabel();
}
function openGerberCompareFresh(){
  resetGerberCompareWorkflow();
  openComparePanel();
  msg('Gerber Compare yeni ve temiz bir oturumla açıldı. Stencil Compare verileri Gerber Compare slotlarına taşınmadı.');
}
function exitCompareToViewer(){
  if(restoreViewerState()){msg('Viewer görünümüne dönüldü; Compare oturumları bellekte korundu.');return;}
  const restore=compareOverlaySession?.kind==='stencil'?(stencilPcbProject||project):(compareReferenceProject||project);
  compareOverlaySession=null;compareOriginMode=null;compareOriginHover=null;window.stencilOrientationPreviewActive=false;canvas.style.cursor='default';
  qs('#compareModal')?.classList.remove('show');updateCompareOriginGuide();
  if(restore){project=restore;active=restore.layers?.[0]?.id||null;invalidateAllRenderCaches();buildSnapGrid();cacheObjectBounds();buildSpatialIndex();fit();renderLayers();updateSummary();draw();}
  setWorkspaceContext(viewerWorkspaceForKind(viewerDocumentKind()),{reason:'exit compare fallback'});syncRightPanelMode();updateWorkspaceModeLabel();msg('CAM Workspace görünümüne dönüldü.');
}
function openComparePanel(){if(!compareStep)compareStep='single';const t=qs('#compareModalTitle'),i=qs('#compareIntro'),m=qs('#compareModal');if(m)m.dataset.mode='gerber';if(t)t.textContent='Gerber Karşılaştırma Kurulumu';if(i)i.innerHTML='<b>V9.8.17 Gerber karşılaştırma sihirbazı</b><br>Tekli Kart → Üretici Paneli → Yön Ayarı → Referans Noktaları → Üst Üste görünüm.';renderComparePanel();qs('#compareModal').classList.add('show');updateWorkspaceModeLabel();msg('Gerber Compare setup açıldı.')}
function closeComparePanel(){qs('#compareModal').classList.remove('show');if(!compareOverlaySession?.active){compareOriginMode=null;compareOriginHover=null;window.stencilOrientationPreviewActive=false;canvas.style.cursor='default';updateCompareOriginGuide?.();if(viewerStateSnapshot?.project)restoreViewerState();else setWorkspaceContext(viewerWorkspaceForKind(viewerDocumentKind()),{reason:'Compare setup cancelled before overlay'});}updateWorkspaceModeLabel();window.ArdenixEditTools?.updateMenu?.()}
function compareLayerSize(l){const b=layerBounds(l);if(!b)return 'No geometry';return `${formatUnit(Math.max(0,b.maxX-b.minX))} x ${formatUnit(Math.max(0,b.maxY-b.minY))}`}
function comparePreviewHtml(l,side='active'){if(!l)return '<div class="comparePreviewEmpty">Bekliyor</div>';return `<div class="comparePreviewCell"><canvas class="comparePreviewCanvas" width="520" height="300" data-layer-id="${esc(l.id)}" data-side="${esc(side)}" aria-label="${esc(l.name||'Layer preview')}"></canvas><div class="comparePreviewMeta"><span>${esc(l.kind||'-')}</span><span>${esc(compareLayerSize(l))}</span></div></div>`}
function drawComparePreviewCanvas(c,l){const ctx=c.getContext('2d'),w=c.width,h=c.height;ctx.setTransform(1,0,0,1,0,0);ctx.clearRect(0,0,w,h);ctx.fillStyle='#08111f';ctx.fillRect(0,0,w,h);ctx.strokeStyle='rgba(148,163,184,.13)';ctx.lineWidth=1;for(let x=0;x<w;x+=24){ctx.beginPath();ctx.moveTo(x,0);ctx.lineTo(x,h);ctx.stroke()}for(let y=0;y<h;y+=24){ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(w,y);ctx.stroke()}if(!l||!l.objects?.length){ctx.fillStyle='rgba(226,232,240,.75)';ctx.font='700 11px Segoe UI,Arial';ctx.textAlign='center';ctx.fillText('No layer data',w/2,h/2+4);return}const b=layerBounds(l);if(!b){ctx.fillStyle='rgba(226,232,240,.75)';ctx.font='700 11px Segoe UI,Arial';ctx.textAlign='center';ctx.fillText('No bounds',w/2,h/2+4);return}const bw=Math.max(.001,b.maxX-b.minX),bh=Math.max(.001,b.maxY-b.minY),pad=9,s=Math.min((w-pad*2)/bw,(h-pad*2)/bh),ox=(w-bw*s)/2-b.minX*s,oy=(h-bh*s)/2+b.maxY*s,tfx=x=>x*s+ox,tfy=y=>-y*s+oy,previewColor=l.color||'#60a5fa';ctx.strokeStyle=previewColor;ctx.fillStyle=previewColor;ctx.globalAlpha=.92;for(const o of l.objects||[])drawObjTo(ctx,o,tfx,tfy,s,1,'background');ctx.globalAlpha=1;ctx.strokeStyle='rgba(255,255,255,.28)';ctx.strokeRect(tfx(b.minX),tfy(b.maxY),bw*s,bh*s)}
let comparePreviewZoomPinned=false,comparePreviewZoomSource=null;
function ensureComparePreviewZoom(){let z=qs('#comparePreviewZoom');if(z)return z;z=document.createElement('div');z.id='comparePreviewZoom';z.className='comparePreviewZoom';z.innerHTML='<canvas width="720" height="420"></canvas><div></div>';document.body.appendChild(z);return z}
function showComparePreviewZoom(c,e,pin=false){
  const z=ensureComparePreviewZoom();
  if(pin&&comparePreviewZoomPinned&&comparePreviewZoomSource===c){hideComparePreviewZoom(true);return}
  if(pin){comparePreviewZoomPinned=true;comparePreviewZoomSource=c;z.classList.add('pinned')}
  if(comparePreviewZoomPinned&&comparePreviewZoomSource!==c&&!pin)return;
  const zc=z.querySelector('canvas'),zctx=zc.getContext('2d');zctx.clearRect(0,0,zc.width,zc.height);zctx.imageSmoothingEnabled=true;zctx.drawImage(c,0,0,zc.width,zc.height);
  z.querySelector('div').textContent=`${c.getAttribute('aria-label')||'Layer preview'}${comparePreviewZoomPinned?' · Sabit önizleme — tekrar tıkla veya Esc ile kapat':' · Tıkla ve sabitle'}`;
  const pad=18,w=560,h=350;let x=e.clientX+20,y=e.clientY-h/2;if(x+w>innerWidth-pad)x=e.clientX-w-20;if(y<pad)y=pad;if(y+h>innerHeight-pad)y=innerHeight-h-pad;z.style.left=`${x}px`;z.style.top=`${y}px`;z.classList.add('show')
}
function hideComparePreviewZoom(force=false){if(comparePreviewZoomPinned&&!force)return;const z=qs('#comparePreviewZoom');z?.classList.remove('show','pinned');if(force){comparePreviewZoomPinned=false;comparePreviewZoomSource=null}}
function bindComparePreviewZoom(c){if(c.dataset.zoomBound)return;c.dataset.zoomBound='1';c.addEventListener('pointerenter',e=>showComparePreviewZoom(c,e));c.addEventListener('pointermove',e=>showComparePreviewZoom(c,e));c.addEventListener('pointerleave',()=>hideComparePreviewZoom(false));c.addEventListener('click',e=>{e.preventDefault();e.stopPropagation();showComparePreviewZoom(c,e,true)})}
addEventListener('keydown',e=>{if(e.key==='Escape'&&comparePreviewZoomPinned)hideComparePreviewZoom(true)},true);
function compareSlotCard(slot,p,enabled=true,compact=false){const title=slot==='reference'?'Load Single Gerber':'Load Panel Gerber',done=!!p;return `<div class="compareSlotCard ${done?'done':''} ${enabled?'':'locked'} ${compact?'compact':''}" ondragover="event.preventDefault()" ondrop="${enabled?`compareDrop(event,'${slot}')`:'event.preventDefault()'}"><div class="compareSlotTop"><b>${title}</b><span>${done?'OK':enabled?'Bekliyor':'Önce single adımı'}</span></div><p>${slot==='reference'?'Orijinal tekli kartı / golden source dosyalarını yükle.':'Üretici panel Gerber dosyalarını yükle.'}</p>${done?`<div class="compareSlotProject"><b>${esc(p.projectId||'-')}</b><span>${p.layers?.length||0} layer · ${Number(p.summary?.objectCount||0).toLocaleString('tr-TR')} object</span></div>`:'<div class="compareDropHint">Sürükle bırak veya Import</div>'}<div class="compareSlotActions"><button class="btn" ${enabled?'':'disabled'} onclick="compareLoadSlot('${slot}')">Import</button>${project&&enabled?`<button class="btn" onclick="compareUseCurrent('${slot}')">Aktif projeyi kullan</button>`:''}${done?`<button class="btn" onclick="compareClearSlot('${slot}')">Clear</button>`:''}</div></div>`}
function compareFindRoleLayer(p,role,side){
  if(!p)return null;
  const map=side==='panel'?comparePanelMapping:compareMapping;
  return (p.layers||[]).find(l=>(map[l.id]||compareDefaultMap(l))===role)||null;
}
function compareLayerInfo(l,side){
  if(!l)return `<div class="compareMissing">${side==='reference'?'Tekli Kart':'Üretici Paneli'} layer yok</div>`;
  const d=compareLayerDetection(l),cls=compareConfidenceClass(Number(d.confidence||0));
  return `<b>${esc(l.name)}</b><br><span class="small">${Number(l.objectCount||0).toLocaleString('tr-TR')} object · ${esc(kindLabel((side==='panel'?comparePanelMapping:compareMapping)[l.id]||d.kind||l.kind))}</span><br><span class="confidence ${cls}">${Number(d.confidence||0)}%</span>`;
}
function renderCompareMappingTable(){
  const roles=compareRoleList();let rows='',mapped=0,missing=0;
  for(const role of roles){
    const ref=compareFindRoleLayer(compareReferenceProject,role,'reference'),panel=compareFindRoleLayer(comparePanelProject,role,'panel');
    if(ref&&panel)mapped++;if(!ref||!panel)missing++;
    rows+=`<tr><td><span class="compareRole">${esc(kindLabel(role))}</span></td><td>${compareLayerInfo(ref,'reference')}</td><td>${comparePreviewHtml(ref,'reference')}</td><td>${compareLayerInfo(panel,'panel')}</td><td>${comparePreviewHtml(panel,'panel')}</td><td>${ref&&panel?'<span class="confidence ok">Hazır</span>':'<span class="confidence warn">Eksik</span>'}</td></tr>`;
  }
  return `<div class="compareSummary"><div class="compareStat"><b>${compareReferenceProject.layers.length}</b>Tekli Kart layer</div><div class="compareStat"><b>${comparePanelProject.layers.length}</b>Üretici Paneli layer</div><div class="compareStat"><b>${mapped}</b>Eşleşen rol</div><div class="compareStat"><b>${missing}</b>Kontrol gerekli</div></div><table class="compareTable compareMapTable"><thead><tr><th>Rol</th><th>Tekli Kart</th><th>Tekli Önizleme</th><th>Üretici Paneli</th><th>Panel Önizleme</th><th>Durum</th></tr></thead><tbody>${rows}</tbody></table>`;
}
function compareOriginText(p){
  if(!p)return 'Henüz seçilmedi';
  const src=p.snap?` · ${objectTypeLabel({type:p.type})}${p.layer?` · ${p.layer}`:''}`:'';
  return `${formatUnitValue(p.x)}, ${formatUnitValue(p.y)} ${unitName()}${src}`;
}
function compareProgressValue(){if(compareOverlaySession?.active)return 100;if(compareStep==='review')return 94;if(compareOrigins.panel)return 90;if(compareStep==='panel-origin')return 82;if(compareOrigins.reference)return 74;if(compareStep==='single-origin')return 68;if(compareStep==='orientation')return 58;if(compareStep==='panel')return comparePanelProject?48:36;return compareReferenceProject?22:0}

const COMPARE_SIDE_SWAP={top:'bottom',bottom:'top',top_silk:'bottom_silk',bottom_silk:'top_silk',top_mask:'bottom_mask',bottom_mask:'top_mask',top_paste:'bottom_paste',bottom_paste:'top_paste'};
function compareOrientationLabel(){const p=[];if(compareOrientation.mirrorX)p.push('Mirror X');if(compareOrientation.mirrorY)p.push('Mirror Y');if(compareOrientation.rotation)p.push(`${compareOrientation.rotation}°`);return p.join(' + ')||'Normal'}
function compareOrientationMatrixFor(state,center){const q=((Number(state.rotation)||0)/90)%4,rad=q*Math.PI/2,c=Math.round(Math.cos(rad)),sn=Math.round(Math.sin(rad)),sx=state.mirrorX?-1:1,sy=state.mirrorY?-1:1,a=c*sx,b=sn*sx,cc=-sn*sy,d=c*sy,cx=center.x,cy=center.y;return [a,b,cc,d,cx-a*cx-cc*cy,cy-b*cx-d*cy]}
function compareApplyReferenceOrientation(next,notify=true){
  if(!compareReferenceProject)return false;
  const b=compareReferenceProject.summary?.bounds||compareReferenceProject.summary?.boardBounds;if(!b)return false;
  const center=compareOrientation.center||{x:(b.minX+b.maxX)/2,y:(b.minY+b.maxY)/2};
  const oldM=Array.isArray(compareOrientation.matrix)?compareOrientation.matrix:affineIdentity(),newState={rotation:((Number(next.rotation)||0)%360+360)%360,mirrorX:!!next.mirrorX,mirrorY:!!next.mirrorY},newM=compareOrientationMatrixFor(newState,center),delta=affineMultiply(newM,affineInverse(oldM));
  if(!affineIsIdentity(delta)){const sb=compareReferenceProject.summary?.bounds?{...compareReferenceProject.summary.bounds}:null;for(const l of compareReferenceProject.layers||[]){for(const o of l.objects||[])transformSourceObjectAffine(o,delta);invalidateLayerGeometryCache(l)}if(sb){const pts=[affineApply(delta,{x:sb.minX,y:sb.minY}),affineApply(delta,{x:sb.maxX,y:sb.minY}),affineApply(delta,{x:sb.maxX,y:sb.maxY}),affineApply(delta,{x:sb.minX,y:sb.maxY})],xs=pts.map(p=>p.x),ys=pts.map(p=>p.y),nb={minX:Math.min(...xs),minY:Math.min(...ys),maxX:Math.max(...xs),maxY:Math.max(...ys)};compareReferenceProject.summary.bounds=nb;compareReferenceProject.summary.widthMm=Number((nb.maxX-nb.minX).toFixed(6));compareReferenceProject.summary.heightMm=Number((nb.maxY-nb.minY).toFixed(6));}compareReferenceProject.geometryRevision=(Number(compareReferenceProject.geometryRevision)||0)+1;}
  compareOrientation={...newState,matrix:newM,center};compareOrigins.reference=null;compareOrigins.panel=null;compareOverlaySession=null;compareDiffItems=[];compareSelectedDiffId=null;compareDiffDirty=true;
  if(notify)msg(`Single yönü: ${compareOrientationLabel()}. Origin noktaları yeniden seçilecek.`);renderComparePanel();return true;
}
function compareSetOrientation(kind,value=null){const n={rotation:compareOrientation.rotation,mirrorX:compareOrientation.mirrorX,mirrorY:compareOrientation.mirrorY};if(kind==='mirrorX')n.mirrorX=!n.mirrorX;else if(kind==='mirrorY')n.mirrorY=!n.mirrorY;else if(kind==='rotate')n.rotation=Number(value)||0;else if(kind==='reset')Object.assign(n,{rotation:0,mirrorX:false,mirrorY:false});compareApplyReferenceOrientation(n)}
function comparePanelSideSwapApplied(){
  if(!comparePanelProject?.layers?.length)return false;
  let comparable=0,swapped=0;
  for(const l of comparePanelProject.layers){
    const base=compareDefaultMap(l),target=COMPARE_SIDE_SWAP[base]||base,current=comparePanelMapping[l.id]||base;
    if(target===base)continue;
    comparable++;
    if(current===target)swapped++;
  }
  return comparable>0&&swapped===comparable;
}
function compareOppositeSidePresetApplied(){return comparePanelSideSwapApplied()&&compareOrientation.rotation===0&&compareOrientation.mirrorX===true&&compareOrientation.mirrorY===false}
function compareSwapSideMapping(side='panel',fromDetected=false){const p=side==='panel'?comparePanelProject:compareReferenceProject,map=compareMapForSide(side);if(!p)return;for(const l of p.layers||[]){const base=fromDetected?compareDefaultMap(l):(map[l.id]||compareDefaultMap(l));map[l.id]=COMPARE_SIDE_SWAP[base]||base}compareOrigins.reference=null;compareOrigins.panel=null;compareOverlaySession=null;renderComparePanel();msg(`${side==='panel'?'Panel':'Single'} Top / Bottom layer rolleri değiştirildi.`)}
function compareApplyOppositeSidePreset(){
  if(!comparePanelProject||!compareReferenceProject){msg('Hazır ayar için Single ve Panel yüklenmeli.');return}
  if(compareOppositeSidePresetApplied()){msg('Supplier Opposite-Side Preset zaten uygulanmış durumda.');renderComparePanel();return}
  for(const l of comparePanelProject.layers||[]){const base=compareDefaultMap(l);comparePanelMapping[l.id]=COMPARE_SIDE_SWAP[base]||base}
  compareApplyReferenceOrientation({rotation:0,mirrorX:true,mirrorY:false},false);
  msg('Supplier Opposite-Side Preset uygulandı: Single Mirror X + Panel Top ↔ Bottom. Origin seçimine geçebilirsin.');
  renderComparePanel();
}
function compareOrientationStatusHtml(){
  const panelSwap=comparePanelSideSwapApplied(),preset=compareOppositeSidePresetApplied();
  return `<div class="compareOrientationStatus"><span class="${compareOrientation.mirrorX?'ok':''}">${compareOrientation.mirrorX?'✓':'○'} Tekli kart X yönünde aynalandı</span><span class="${panelSwap?'ok':''}">${panelSwap?'✓':'○'} Panel Üst / Alt katmanları değiştirildi</span>${preset?'<strong>Karşı yüz ayarı uygulandı</strong>':''}</div>`;
}
function renderCompareOrientationStep(){
  if(!compareReferenceProject)return '<div class="compareWaitBox">Önce tekli kart Gerber verisini yükle.</div>';
  const panelSwap=comparePanelSideSwapApplied(),preset=compareOppositeSidePresetApplied();
  return `<div class="compareReview compareOrientationReview"><h3>Yön ve Karşı Yüz Ayarı</h3><p>Bu ayarlar yalnız karşılaştırma kopyasına uygulanır; Viewer içindeki gerçek Gerber verisi değişmez.</p><div class="compareSummary"><div class="compareStat"><b>${compareOrientationLabel()}</b>Aktif yön</div><div class="compareStat"><b>${compareReferenceProject.summary?.widthMm||'-'} × ${compareReferenceProject.summary?.heightMm||'-'} mm</b>Tekli kart ölçüsü</div></div><div class="compareOrientationSections"><section class="compareOrientationSection"><div class="compareOrientationSectionHead"><b>1. Tekli Kart Yönü</b><span>Tekli kartı panel yönüne göre döndür veya aynala.</span></div><div class="compareOrientationButtons"><button class="btn ${compareOrientation.mirrorX?'active':''}" onclick="compareSetOrientation('mirrorX')">Aynala X</button><button class="btn ${compareOrientation.mirrorY?'active':''}" onclick="compareSetOrientation('mirrorY')">Aynala Y</button><button class="btn ${compareOrientation.rotation===90?'active':''}" onclick="compareSetOrientation('rotate',90)">90°</button><button class="btn ${compareOrientation.rotation===180?'active':''}" onclick="compareSetOrientation('rotate',180)">180°</button><button class="btn ${compareOrientation.rotation===270?'active':''}" onclick="compareSetOrientation('rotate',270)">270°</button><button class="btn" onclick="compareSetOrientation('reset')">Sıfırla</button></div></section><section class="compareOrientationSection compareSideSection"><div class="compareOrientationSectionHead"><b>2. Panel Yüz Eşleştirmesi</b><span>Yalnız üretici panelinin Üst / Alt katman rollerini değiştirir; tekli kart yönüne dokunmaz.</span></div><div class="compareOrientationButtons"><button class="btn compareWideButton ${panelSwap?'active':''}" onclick="compareSwapSideMapping('panel')">${panelSwap?'Panel Yüzünü Geri Al':'Panel Üst ↔ Alt Değiştir'}</button></div></section><section class="compareOrientationSection comparePresetSection"><div class="compareOrientationSectionHead"><b>3. Üretici Karşı Yüz Ayarı</b><span>Karşı yüzden gelen üretici/onay Gerber’i için gerekli iki işlemi birlikte uygular.</span></div><div class="comparePresetActions"><button class="primary compareWideButton ${preset?'applied':''}" onclick="compareApplyOppositeSidePreset()">${preset?'✓ Ayar Uygulandı':'Karşı Yüz Ayarını Uygula'}</button><div><small>Birlikte uygulanır</small><b>Tekli Kart Aynala X + Panel Üst ↔ Alt</b></div></div>${compareOrientationStatusHtml()}</section></div></div>`;
}
function compareStepRail(){const steps=[['single','1 Tekli Kart'],['panel','2 Üretici Paneli'],['orientation','3 Yön Ayarı'],['single-origin','4 Tekli Referans'],['panel-origin','5 Panel Referans'],['review','6 Üst Üste']];const pct=compareProgressValue();return `<div class="compareWizard"><div class="compareProgress"><div style="width:${pct}%"></div></div><div class="compareProgressText"><b>${pct}%</b><span>${compareStepText()}</span></div><div class="compareStepRail">${steps.map(([id,t])=>`<button class="${compareStep===id?'active':''} ${compareStepDone(id)?'done':''}" onclick="compareJumpStep('${id}')">${t}</button>`).join('')}</div></div>`}
function compareStepText(){return {single:'Tekli kart Gerber verisini yükle ve katman rollerini doğrula',panel:'Üretici panelini yükle ve katman rollerini doğrula',orientation:'Aynalama, döndürme ve karşı yüz ayarını kontrol et','single-origin':'Tekli kart üzerinde referans noktasını seç','panel-origin':'Üretici panelinde aynı referans noktasını seç',review:'Üst üste görünümü kontrol et ve karşılaştırmayı aç'}[compareStep]||'Karşılaştırma ayarı'}
function compareStepDone(id){if(id==='single')return !!compareReferenceProject;if(id==='panel')return !!comparePanelProject;if(id==='orientation')return !!compareReferenceProject&&!!comparePanelProject;if(id==='single-origin')return !!compareOrigins.reference;if(id==='panel-origin')return !!compareOrigins.panel;if(id==='review')return !!compareOverlaySession?.active;return false}
function compareJumpStep(id){if(id==='panel'&&!compareReferenceProject){msg('Önce Single Gerber yükle.');return}if(id==='orientation'&&!(compareReferenceProject&&comparePanelProject)){msg('Önce Single ve Panel adımlarını tamamla.');return}if(id==='single-origin'&&!(compareReferenceProject&&comparePanelProject)){msg('Önce Orientation adımını tamamla.');return}if(id==='panel-origin'&&!compareOrigins.reference){msg('Önce Single origin seç.');return}if(id==='review'&&!(compareOrigins.reference&&compareOrigins.panel)){msg('Önce iki origin noktasını da seç.');return}compareStep=id;renderComparePanel()}
function compareBack(){const order=['single','panel','orientation','single-origin','panel-origin','review'];const i=order.indexOf(compareStep);compareStep=order[Math.max(0,i-1)];renderComparePanel()}
function compareSideLayerInfo(l,side){if(!l)return `<div class="compareMissing">${side==='reference'?'Single':'Panel'} layer yok</div>`;const d=compareLayerDetection(l),cls=compareConfidenceClass(Number(d.confidence||0));return `<div class="compareLayerCard"><b>${esc(l.name)}</b><span>${Number(l.objectCount||0).toLocaleString('tr-TR')} object</span><span>${esc(compareLayerSize(l))}</span><em class="confidence ${cls}">${Number(d.confidence||0)}%</em></div>`}
function renderCompareSideMapping(side){const p=side==='panel'?comparePanelProject:compareReferenceProject,map=compareMapForSide(side);if(!p)return '<div class="compareWaitBox">Bu adım için Gerber yüklenmedi.</div>';const rows=(p.layers||[]).map(l=>{const mapped=map[l.id]||compareDefaultMap(l),d=compareLayerDetection(l),cls=compareConfidenceClass(Number(d.confidence||0));return `<tr><td>${compareSideLayerInfo(l,side)}</td><td>${comparePreviewHtml(l,side)}</td><td>${esc(kindLabel(d.kind||l.kind))}</td><td><span class="confidence ${cls}">${Number(d.confidence||0)}%</span></td><td class="reasonCell">${esc(d.reason||'-')}</td><td><select onchange="compareSetMapping('${escJs(l.id)}',this.value,'${side}')">${compareOptions(mapped)}</select></td></tr>`}).join('');return `<div class="compareSectionHead compareSectionHeadSimple"><div><h3>${side==='reference'?'Tekli Kart Katmanları':'Üretici Paneli Katmanları'}</h3><p>${side==='reference'?'Tekli kartın layer rollerini doğrula.':'Panel layer rollerini doğrula. Karşı yüz ve aynalama ayarını bir sonraki “Yön Ayarı” adımında yapabilirsin.'}</p></div></div><table class="compareTable compareSideTable"><thead><tr><th>Katman</th><th>Önizleme</th><th>Algılanan</th><th>Güven</th><th>Açıklama</th><th>Eşleştir</th></tr></thead><tbody>${rows}</tbody></table>`}
function compareProjectArea(p){const b=p?.summary?.bounds||p?.summary?.boardBounds;if(!b)return Math.max(0,Number(p?.summary?.widthMm)||0)*Math.max(0,Number(p?.summary?.heightMm)||0);return Math.max(0,b.maxX-b.minX)*Math.max(0,b.maxY-b.minY)}
function compareRoleOrderWarning(){
  if(!(compareReferenceProject&&comparePanelProject))return null;
  const refObjects=Number(compareReferenceProject.summary?.objectCount)||0,panObjects=Number(comparePanelProject.summary?.objectCount)||0,refArea=compareProjectArea(compareReferenceProject),panArea=compareProjectArea(comparePanelProject);
  const objectRatio=panObjects>0?refObjects/panObjects:0,areaRatio=panArea>0?refArea/panArea:0;
  if(objectRatio>=2.2&&(areaRatio>=1.35||refObjects>=panObjects*4))return {refObjects,panObjects,refArea,panArea};
  return null;
}
function compareSwapSlots(){
  [compareReferenceProject,comparePanelProject]=[comparePanelProject,compareReferenceProject];
  [compareMapping,comparePanelMapping]=[comparePanelMapping,compareMapping];
  [compareOrigins.reference,compareOrigins.panel]=[compareOrigins.panel,compareOrigins.reference];
  compareOverlaySession=null;compareDiffItems=[];compareSelectedDiffId=null;compareMarkedRole=null;compareMarkerHover=null;compareDiffDirty=true;
  renderComparePanel();msg('Single ve Panel slotlarının yeri değiştirildi. Origin noktalarını kontrol edip overlayi yeniden aç.');
}
function renderCompareReview(){if(!(compareOrigins.reference&&compareOrigins.panel))return '<div class="compareWaitBox">Overlay için iki origin noktasını da seç.</div>';const dx=compareOrigins.panel.x-compareOrigins.reference.x,dy=compareOrigins.panel.y-compareOrigins.reference.y,warn=compareRoleOrderWarning(),warnHtml=warn?`<div class="compareWaitBox compareRoleWarning"><b>Single / Panel sırası ters görünüyor.</b><br>Single tarafı ${warn.refObjects.toLocaleString('tr-TR')} obje, Panel tarafı ${warn.panObjects.toLocaleString('tr-TR')} obje içeriyor. Panel datası genellikle daha büyük olmalıdır.<br><button class="btn" onclick="compareSwapSlots()">Single ↔ Panel Değiştir</button></div>`:'';return `<div class="compareReview"><h3>Bindirme ayarı hazır</h3>${warnHtml}<div class="compareSummary"><div class="compareStat"><b>${formatUnitValue(dx)}</b>X farkı (${unitName()})</div><div class="compareStat"><b>${formatUnitValue(dy)}</b>Y farkı (${unitName()})</div><div class="compareStat"><b>${compareOriginText(compareOrigins.reference)}</b>Tekli kart referansı</div><div class="compareStat"><b>${compareOriginText(compareOrigins.panel)}</b>Panel referansı</div><div class="compareStat"><b>${compareOrientationLabel()}</b>Tekli kart yönü</div></div><p>“Üst Üste Görünümü Aç” ile ana ekrana dönersin. Sol katman panelinde her rol altında Tekli Kart ve Üretici Paneli ayrı ayrı kontrol edilebilir.</p>${renderCompareMappingTable()}</div>`}
function renderComparePanel(){const el=qs('#compareContent');if(!el)return;let body='';if(compareStep==='single'){body=compareSlotCard('reference',compareReferenceProject,true,true)+(compareReferenceProject?renderCompareSideMapping('reference'):'<div class="compareWaitBox">Single/orijinal Gerber yükle. Bu dosya golden reference olacak.</div>')}else if(compareStep==='panel'){body=compareSlotCard('panel',comparePanelProject,!!compareReferenceProject,true)+(comparePanelProject?renderCompareSideMapping('panel'):'<div class="compareWaitBox">Panel Gerber yükle. Single mapping tamamlandıktan sonra panel layer rollerini doğrula.</div>')}else if(compareStep==='orientation'){body=renderCompareOrientationStep()}else if(compareStep==='single-origin'){body=renderCompareOriginStep('reference')}else if(compareStep==='panel-origin'){body=renderCompareOriginStep('panel')}else if(compareStep==='review'){body=renderCompareReview()}el.innerHTML=`${compareStepRail()}<div class="compareFlowNote"><b>Akış:</b> Tekli Kart katmanları → Üretici Paneli katmanları → Yön Ayarı → Tekli Referans → Panel Referans → Üst Üste görünüm.</div>${body}<div class="compareNav"><button class="btn" onclick="compareBack()" ${compareStep==='single'?'disabled':''}>Back</button><button class="primary" onclick="compareNext()">${compareStep==='review'?'Overlay Ana Ekranda Aç':'Next'}</button></div>`;requestAnimationFrame(renderComparePreviews)}
function compareDisplayProject(p,label){if(!p)return;compareOverlaySession=null;project=p;active=p.layers?.[0]?.id||null;layerStepIndex=-1;toolbarLayerFocus=null;onlyActive=false;savedLayerVisibility=null;invalidateAllRenderCaches();buildSnapGrid();cacheObjectBounds();buildSpatialIndex();fit();renderLayers();updateSummary();draw();msg(label||'Compare project görüntüleniyor.')}
function ensureCompareOriginGuide(){let g=qs('#compareOriginGuide');if(g)return g;g=document.createElement('div');g.id='compareOriginGuide';g.className='compareOriginGuide';document.querySelector('.canvasWrap')?.appendChild(g);return g}

function compareFindOriginSnap(raw){
  if(!project)return null;
  const tol=Math.max(0.08,14/Math.max(scale,1e-6));
  let best=null,bestScore=Infinity;
  for(const {l,o} of nearbySnapObjects(raw,tol)){
    const b=o._bb||(o._bb=objectBoundsMm(o));
    let hit=false,cx=0,cy=0,rank=3;
    if(o.type==='circle'){
      cx=o.x;cy=o.y;rank=0;hit=Math.hypot(raw.x-cx,raw.y-cy)<=Math.max(0,o.r||0)+tol;
    }else if(o.type==='oval'){
      const rx=Math.max((o.w||0)/2,1e-9),ry=Math.max((o.h||0)/2,1e-9);
      cx=o.x;cy=o.y;rank=1;hit=((raw.x-cx)/(rx+tol))**2+((raw.y-cy)/(ry+tol))**2<=1;
    }else if(o.type==='rect'){
      cx=(b.minX+b.maxX)/2;cy=(b.minY+b.maxY)/2;rank=1;hit=raw.x>=b.minX-tol&&raw.x<=b.maxX+tol&&raw.y>=b.minY-tol&&raw.y<=b.maxY+tol;
    }else if(o.type==='poly'&&polyVertexCount(o)){
      cx=(b.minX+b.maxX)/2;cy=(b.minY+b.maxY)/2;rank=2;hit=raw.x>=b.minX-tol&&raw.x<=b.maxX+tol&&raw.y>=b.minY-tol&&raw.y<=b.maxY+tol&&(pointInPolyObject(raw,o)||pointNearPolyObjectEdge(raw,o,tol));
    }else continue;
    if(!hit)continue;
    const area=Math.max(.0001,(b.maxX-b.minX)*(b.maxY-b.minY));
    const score=rank*100000+Math.hypot(raw.x-cx,raw.y-cy)+Math.sqrt(area)*.015;
    if(score<bestScore){bestScore=score;best={x:cx,y:cy,rawX:raw.x,rawY:raw.y,snap:true,type:o.type,layer:l.name,layerId:l.id};}
  }
  return best;
}
function updateCompareOriginHover(raw){compareOriginHover=compareFindOriginSnap(raw)||{x:raw.x,y:raw.y,rawX:raw.x,rawY:raw.y,snap:false,type:'free'};requestDraw();return compareOriginHover}
function compareOriginPickPoint(e){const raw=canvasPoint(e).raw;return compareFindOriginSnap(raw)||{x:raw.x,y:raw.y,rawX:raw.x,rawY:raw.y,snap:false,type:'free'}}
function compareApplyOverlay(options={}){
  if(!(compareReferenceProject&&comparePanelProject&&compareOrigins.reference&&compareOrigins.panel)){msg('Overlay için Single, Panel ve iki origin noktası gerekli.');return}
  const kind=options.kind||'gerber',autoAnalyze=options.autoAnalyze!==false,deferIndexes=!!options.deferIndexes;
  if(kind==='gerber'&&!options.skipRoleOrderCheck&&compareRoleOrderWarning()){
    compareStep='review';openComparePanel();msg('Single ve Panel sırası ters görünüyor. Overlayden önce slotları değiştir veya mappingi kontrol et.');return;
  }
  const dx=compareOrigins.panel.x-compareOrigins.reference.x,dy=compareOrigins.panel.y-compareOrigins.reference.y,roles=compareRoleList(),roiInfo=compareBuildRoiInfo(dx,dy);
  const roleVisibility={},refChild={},panelChild={},refColor={},panelColor={};
  for(const role of roles){const ref=compareFindRoleLayer(compareReferenceProject,role,'reference'),pan=compareFindRoleLayer(comparePanelProject,role,'panel');if(ref||pan){roleVisibility[role]=!!(ref&&pan);refChild[role]=!!ref;panelChild[role]=!!pan;refColor[role]=COMPARE_SINGLE_COLOR;panelColor[role]=COMPARE_PANEL_COLOR}}
  compareOverlaySession={active:true,kind,dx,dy,orientation:{rotation:compareOrientation.rotation,mirrorX:compareOrientation.mirrorX,mirrorY:compareOrientation.mirrorY},roleVisibility,refChild,panelChild,refColor,panelColor,viewMode:'overlay',roi:roiInfo.bounds,roiSource:roiInfo.source,roiPolygon:roiInfo.polygon||null,roiClipMode:roiInfo.clipMode||'bounds',showCosmeticDiffs:false,autoAnalyze,diffAnalyzed:false,indexesReady:!deferIndexes};
  compareDiffItems=[];compareSelectedDiffId=null;compareMarkedRole=null;compareMarkerHover=null;compareDiffDirty=autoAnalyze;
  project=comparePanelProject;active=project.layers?.[0]?.id||null;compareSyncPanelLayerVisibility();compareOriginMode=null;compareOriginHover=null;
  closeComparePanel();updateCompareOriginGuide();invalidateAllRenderCaches();
  if(deferIndexes){snapGrid=null;}else{buildSnapGrid();cacheObjectBounds();buildSpatialIndex();}
  if(compareOverlaySession.roi)compareFitBounds(compareOverlaySession.roi);else fit();
  renderLayers();updateSummary();syncRightPanelMode();draw();updateWorkspaceModeLabel();
  if(deferIndexes){
    const session=compareOverlaySession;
    const warm=()=>{if(compareOverlaySession!==session||!project)return;const t=performance.now();buildSnapGrid();cacheObjectBounds();buildSpatialIndex();session.indexesReady=true;console.debug(`Compare interaction indexes: ${Math.round(performance.now()-t)} ms`);};
    if('requestIdleCallback' in window)requestIdleCallback(warm,{timeout:1600});else setTimeout(warm,500);
  }
  msg(`${kind==='stencil'?'Stencil':'Gerber'} overlay açıldı. dx=${formatUnitValue(dx)}, dy=${formatUnitValue(dy)} ${unitName()}. ${autoAnalyze?'Fark taraması hazırlanıyor.':'Ağır fark taraması açılıştan ayrıldı; sağdaki Tara ile başlat.'}`);
}
function compareLayerForRole(role,side){return side==='reference'?compareFindRoleLayer(compareReferenceProject,role,'reference'):compareFindRoleLayer(comparePanelProject,role,'panel')}
function compareVisibleRoles(){return compareRoleList().filter(r=>compareLayerForRole(r,'reference')||compareLayerForRole(r,'panel'))}
function compareRoleHas(role,side){return !!compareLayerForRole(role,side)}
function compareChildColor(role,side){const l=compareLayerForRole(role,side);if(!l)return '#94a3b8';if(compareOverlaySession){const m=side==='reference'?compareOverlaySession.refColor:compareOverlaySession.panelColor;if(m?.[role])return m[role]}return side==='reference'?COMPARE_SINGLE_COLOR:COMPARE_PANEL_COLOR}
function compareSyncPanelLayerVisibility(){if(!compareOverlaySession||!comparePanelProject)return;const allowed=new Set(compareRoleList());for(const l of comparePanelProject.layers||[]){const role=comparePanelMapping[l.id]||compareDefaultMap(l);l.visible=!!(allowed.has(role)&&compareOverlaySession.roleVisibility[role]!==false&&compareOverlaySession.panelChild[role]!==false&&compareRoleHas(role,'panel'))}}
function inflateBounds(b,pad=0){return b?{minX:b.minX-pad,minY:b.minY-pad,maxX:b.maxX+pad,maxY:b.maxY+pad}:null}
function intersectBounds(a,b){if(!a)return b?{...b}:null;if(!b)return {...a};const r={minX:Math.max(a.minX,b.minX),minY:Math.max(a.minY,b.minY),maxX:Math.min(a.maxX,b.maxX),maxY:Math.min(a.maxY,b.maxY)};return r.maxX>r.minX&&r.maxY>r.minY?r:null}
function compareUnionReferenceBounds(){let b=null;for(const role of compareRoleList()){if(role==='ignore'||role==='review')continue;const l=compareLayerForRole(role,'reference');if(l)b=mergeBounds(b,layerBounds(l));}return b}
function compareBuildRoiInfo(dx,dy){
  const outline=compareFindRoleLayer(compareReferenceProject,'outline','reference');
  const outlineClip=compareBuildSingleGkoClip(dx,dy);
  let b=outlineClip?.bounds||(outline?layerBounds(outline):null),source=outlineClip?.source||'Strict Single kart bounds ROI';
  if(!b)b=compareUnionReferenceBounds();
  if(!b)return {bounds:null,source:'Tüm panel',polygon:null,clipMode:'none'};
  const shifted=outlineClip?.bounds?outlineClip.bounds:shiftedBounds(b,dx,dy);
  // V9.6.8: ROI artık yalnızca dikdörtgen bounds değildir. Single GKO'dan kapalı bir polygon/loop
  // çıkarılabiliyorsa, overlay ve diff raster taraması o polygon maskesiyle kırpılır.
  const strictPad=compareStrictRoiPadMm(shifted);
  let roi=inflateBounds(shifted,strictPad);
  const cell=comparePanelCellRoiFromOutline(shifted);
  if(cell){
    const merged=intersectBounds(roi,inflateBounds(cell,0.02));
    if(merged){roi=merged;source='Panel GKO cell + True Single GKO polygon clip';}
  }
  const polygon=outlineClip?.polygon||null;
  const clipMode=polygon?'polygon+bounds':'bounds';
  return {bounds:roi,source:polygon?source.replace('Strict Single Outline / GKO ROI','True Single GKO polygon clip'):source,polygon,clipMode};
}
function compareStrictRoiPadMm(b){
  const w=Math.max(0,b.maxX-b.minX),h=Math.max(0,b.maxY-b.minY);
  // Büyük pay yerine sadece raster/çizgi ucu için küçük güvenlik payı.
  return Math.max(0.02,Math.min(0.08,Math.min(w,h)*0.003));
}
function comparePanelCellRoiFromOutline(singleWorldBounds){
  const outline=compareFindRoleLayer(comparePanelProject,'outline','panel');
  const target=compareOrigins?.panel;
  if(!outline?.objects?.length||!target||!singleWorldBounds)return null;
  const refW=Math.max(.001,singleWorldBounds.maxX-singleWorldBounds.minX),refH=Math.max(.001,singleWorldBounds.maxY-singleWorldBounds.minY);
  let best=null,bestScore=Infinity;
  for(const o of outline.objects||[]){
    const b=objBounds(o);if(!b)continue;
    const w=b.maxX-b.minX,h=b.maxY-b.minY;if(w<=0||h<=0)continue;
    const contains=target.x>=b.minX-.12&&target.x<=b.maxX+.12&&target.y>=b.minY-.12&&target.y<=b.maxY+.12;
    const near=intersectBounds(inflateBounds(b,.20),singleWorldBounds);
    if(!contains&&!near)continue;
    const wr=Math.abs(Math.log(Math.max(w,.001)/refW)),hr=Math.abs(Math.log(Math.max(h,.001)/refH));
    // Tek line segmentleri veya tüm panel çerçevesi değil, kart hücresi boyutuna yakın outline adayını seç.
    if(w<refW*.40||h<refH*.40||w>refW*1.55||h>refH*1.55)continue;
    const cx=(b.minX+b.maxX)/2,cy=(b.minY+b.maxY)/2;
    const d=Math.hypot(cx-target.x,cy-target.y)/Math.max(refW,refH);
    const score=wr+hr+d*.22+(contains?0:.55);
    if(score<bestScore){bestScore=score;best=b;}
  }
  return best;
}
function compareBuildSingleGkoClip(dx,dy){
  const outline=compareFindRoleLayer(compareReferenceProject,'outline','reference');
  if(!outline?.objects?.length)return null;
  const raw=compareExtractOutlinePolygon(outline);
  if(!raw?.polygon?.length)return null;
  const polygon=raw.polygon.map(p=>({x:p.x+dx,y:p.y+dy}));
  const bounds=polygonBounds(polygon);
  return {polygon,bounds,source:raw.source||'True Single GKO polygon clip'};
}
function compareExtractOutlinePolygon(outline){
  const candidates=[];
  for(const o of outline.objects||[]){
    if(o.pol==='clear')continue;
    if(o.type==='poly'&&Array.isArray(o.pts)&&o.pts.length>=3){
      const pts=o.pts.map(p=>({x:p.x,y:p.y}));
      const b=polygonBounds(pts),area=Math.abs(polygonArea(pts));
      if(area>.05)candidates.push({polygon:pts,bounds:b,area,source:'True Single GKO polygon clip'});
    }else if(o.type==='rect'){
      const pts=[{x:o.x,y:o.y},{x:o.x+o.w,y:o.y},{x:o.x+o.w,y:o.y+o.h},{x:o.x,y:o.y+o.h}];
      const area=Math.abs(polygonArea(pts));
      if(area>.05)candidates.push({polygon:pts,bounds:polygonBounds(pts),area,source:'True Single GKO rect clip'});
    }
  }
  candidates.push(...compareClosedLoopsFromOutlineLines(outline));
  if(!candidates.length){
    const b=layerBounds(outline);
    if(!b)return null;
    const pts=[{x:b.minX,y:b.minY},{x:b.maxX,y:b.minY},{x:b.maxX,y:b.maxY},{x:b.minX,y:b.maxY}];
    return {polygon:pts,bounds:b,area:Math.abs(polygonArea(pts)),source:'GKO bounds fallback clip'};
  }
  candidates.sort((a,b)=>b.area-a.area);
  return candidates[0];
}
function compareClosedLoopsFromOutlineLines(outline){
  const segs=[];
  for(const o of outline.objects||[]){
    if(o.pol==='clear'||o.type!=='line')continue;
    const len=Math.hypot((o.x2||0)-(o.x1||0),(o.y2||0)-(o.y1||0));
    if(len<.08)continue;
    segs.push({a:{x:o.x1,y:o.y1},b:{x:o.x2,y:o.y2},len});
  }
  if(segs.length<3)return [];
  const tol=Math.max(.015,Math.min(.06,(layerBounds(outline)?.maxX-layerBounds(outline)?.minX||50)*0.0008));
  const key=p=>`${Math.round(p.x/tol)},${Math.round(p.y/tol)}`;
  const adj=new Map();
  segs.forEach((seg,i)=>{for(const k of [key(seg.a),key(seg.b)]){if(!adj.has(k))adj.set(k,[]);adj.get(k).push(i);}});
  const loops=[];
  for(let si=0;si<segs.length;si++){
    for(const dir of [0,1]){
      const start=dir?segs[si].b:segs[si].a,first=dir?segs[si].a:segs[si].b;
      const path=[{...start},{...first}],used=new Set([si]);
      let cur=first,closed=false;
      for(let step=0;step<Math.min(segs.length+2,400);step++){
        if(path.length>3&&distPts(cur,start)<=tol*1.8){closed=true;break;}
        const arr=adj.get(key(cur))||[];
        let best=-1,bestScore=Infinity,bestNext=null;
        for(const idx of arr){
          if(used.has(idx))continue;
          const sg=segs[idx];
          const da=distPts(cur,sg.a),db=distPts(cur,sg.b);
          let next=null,d=Infinity;
          if(da<=tol*1.8){next=sg.b;d=da}else if(db<=tol*1.8){next=sg.a;d=db}else continue;
          const score=d-sg.len*0.0001;
          if(score<bestScore){bestScore=score;best=idx;bestNext=next;}
        }
        if(best<0)break;
        used.add(best);cur={...bestNext};path.push(cur);
      }
      if(closed&&path.length>=4){
        const pts=path.slice(0,-1);
        const area=Math.abs(polygonArea(pts));
        const b=polygonBounds(pts);
        if(area>.08&&(b.maxX-b.minX)>.5&&(b.maxY-b.minY)>.5)loops.push({polygon:pts,bounds:b,area,source:'True Single GKO line-loop clip'});
      }
    }
  }
  const uniq=[];
  for(const l of loops){
    const sig=`${Math.round(l.bounds.minX*100)},${Math.round(l.bounds.minY*100)},${Math.round(l.bounds.maxX*100)},${Math.round(l.bounds.maxY*100)}`;
    if(!uniq.some(x=>x.sig===sig))uniq.push({...l,sig});
  }
  return uniq;
}
function distPts(a,b){return Math.hypot(a.x-b.x,a.y-b.y)}
function polygonArea(pts){let a=0;for(let i=0,j=pts.length-1;i<pts.length;j=i++)a+=(pts[j].x*pts[i].y-pts[i].x*pts[j].y);return a/2}
function polygonBounds(pts){return pts.reduce((b,p)=>b?{minX:Math.min(b.minX,p.x),minY:Math.min(b.minY,p.y),maxX:Math.max(b.maxX,p.x),maxY:Math.max(b.maxY,p.y)}:{minX:p.x,minY:p.y,maxX:p.x,maxY:p.y},null)}
function compareRoiInfoHtml(){const r=compareOverlaySession?.roi;if(!r)return '<div class="compareRoiInfo warn"><b>ROI:</b> Tüm panel taranıyor</div>';const src=compareOverlaySession.roiSource||'Single kart ROI',mode=compareOverlaySession.roiClipMode==='polygon+bounds'?' · polygon clip':'';return `<div class="compareRoiInfo"><b>ROI:</b> ${esc(src)}${mode}<span>${formatCompactMm(r.maxX-r.minX)} × ${formatCompactMm(r.maxY-r.minY)}</span></div>`}
function compareViewRoiBounds(view){const r=compareOverlaySession?.roi;return r?intersectBounds(view,r):view}
function clipCtxToWorldBounds(b){if(!b)return;const x1=tx(b.minX),x2=tx(b.maxX),y1=ty(b.maxY),y2=ty(b.minY);ctx.beginPath();ctx.rect(Math.min(x1,x2),Math.min(y1,y2),Math.abs(x2-x1),Math.abs(y2-y1));ctx.clip()}
function clipCtxToWorldPolygon(pts){if(!pts?.length)return;ctx.beginPath();ctx.moveTo(tx(pts[0].x),ty(pts[0].y));for(let i=1;i<pts.length;i++)ctx.lineTo(tx(pts[i].x),ty(pts[i].y));ctx.closePath();ctx.clip()}
function clipCtxToCompareRoi(){const s=compareOverlaySession;if(!s?.active)return;if(s.roi)clipCtxToWorldBounds(s.roi);if(s.roiPolygon?.length>=3)clipCtxToWorldPolygon(s.roiPolygon)}
function clipMaskContextToComparePolygon(mc,bounds,pxPerMm,pad=3){const pts=compareOverlaySession?.roiPolygon;if(!pts?.length||!bounds)return;mc.beginPath();mc.moveTo((pts[0].x-bounds.minX)*pxPerMm+pad,(bounds.maxY-pts[0].y)*pxPerMm+pad);for(let i=1;i<pts.length;i++)mc.lineTo((pts[i].x-bounds.minX)*pxPerMm+pad,(bounds.maxY-pts[i].y)*pxPerMm+pad);mc.closePath();mc.clip()}



function repairNetByName(name){return repairSession.netlist?.nets?.find(n=>n.name===name)||null}
function repairSelectedNet(){return repairNetByName(repairSession.selectedNet)}
function repairProjectSummary(){if(!project)return 'Gerber bekleniyor';return `${project.projectId||'PCB'} · ${Number(project.summary?.widthMm||0).toFixed(3)} × ${Number(project.summary?.heightMm||0).toFixed(3)} mm · ${(project.summary?.layerCount||0)} layer`}
function openRepairSetup(){
  if(!project||viewerDocumentKind()!=='gerber'){showStartScreen();setStartupMode('repair');msg('Repair / Probe için önce PCB Gerber / ZIP seç.');return}
  const m=qs('#repairSetupModal');if(!m)return;
  qs('#repairGerberStatus').textContent=repairProjectSummary();
  updateRepairSetupUi();m.classList.add('show');
}
function closeRepairSetup(){qs('#repairSetupModal')?.classList.remove('show')}
function updateRepairSetupUi(){
  const nl=repairSession.netlist,status=qs('#repairNetlistStatus'),card=qs('#repairNetlistCard'),start=qs('#repairSetupStart'),val=qs('#repairValidation'),step=qs('#repairSetupStep');
  if(nl){status.textContent=`${nl.fileName} · ${nl.summary.netCount} net · ${nl.summary.testPointCount} test point`;card?.classList.remove('required');card?.classList.add('ready');start.disabled=false;val.className='repairValidation ok';val.innerHTML=`<b>Netlist doğrulandı</b><span>${esc(nl.format)} · ${esc(nl.units)} · ${nl.summary.componentCount} component · ${nl.summary.viaCount} via. Gerber ile koordinat hizası Repair Workspace içinde kontrol edilecek.</span>`;if(step)step.textContent='2 / 2'}
  else{status.textContent='Netlist yüklenmedi';card?.classList.add('required');card?.classList.remove('ready');if(start)start.disabled=true;if(val){val.className='repairValidation warn';val.innerHTML='<b>Başlangıç koşulu</b><span>Aynı kart revizyonuna ait IPC-D-356 netlist seç. Netlist olmadan elektriksel net üretilmez.</span>'}if(step)step.textContent='1 / 2'}
  const set=(id,file)=>{const e=qs(id);if(e)e.textContent=file?.name||'Seçilmedi'};set('#repairBomStatus',repairSession.bom);set('#repairPnpStatus',repairSession.pnp);set('#repairPhotoStatus',repairSession.photo);
}
async function uploadRepairNetlist(file){
  if(!file)return;const status=qs('#repairNetlistStatus');if(status)status.textContent='Netlist okunuyor...';
  try{await assertBackend();const fd=new FormData();fd.append('file',file,file.name);const r=await fetch(`${API_BASE}/api/netlist-parse`,{method:'POST',body:fd});const j=await r.json();if(!r.ok||j.error)throw Error(j.error||`HTTP ${r.status}`);repairSession.netlist=j;repairSession.selectedNet=j.nets?.[0]?.name||'';project.netlist=j;updateRepairSetupUi();msg(`IPC-D-356 yüklendi: ${j.summary.netCount} net, ${j.summary.testPointCount} test point.`)}catch(e){repairSession.netlist=null;if(status)status.textContent='Netlist okunamadı';updateRepairSetupUi();msg(`Netlist hatası: ${e.message}`)}
}
function beginRepairWorkspace(){
  if(!project||!repairSession.netlist){msg('Repair Workspace için Gerber ve IPC-D-356 netlist zorunlu.');return}
  closeRepairSetup();captureViewerState();repairSession.active=true;setWorkspaceContext('repair-probe',{documentKind:'gerber',reason:'IPC-D-356 loaded'});syncRightPanelMode();draw();msg(`Repair / Probe açıldı: ${repairSession.netlist.summary.netCount} net hazır.`)
}
function exitRepairWorkspace(){repairSession.active=false;setWorkspaceContext('gerber-viewer',{documentKind:'gerber',reason:'repair exit'});syncRightPanelMode();draw();msg('Gerber Viewer geri yüklendi; Repair oturumu korunuyor.')}
function repairFilteredNets(){const q=String(repairSession.search||'').trim().toLowerCase();const nets=repairSession.netlist?.nets||[];return q?nets.filter(n=>String(n.name).toLowerCase().includes(q)||n.points?.some(p=>`${p.component||''} ${p.pin||''}`.toLowerCase().includes(q))):nets}
function renderRepairRightPanel(){
  const el=qs('#repairRightPanel');if(!el)return;const nl=repairSession.netlist;if(!nl){el.innerHTML='<div class="repairPanelHead"><h3>Repair / Probe</h3><p>Netlist yüklenmedi.</p><button class="primary" onclick="openRepairSetup()">Netlist Seç</button></div>';return}
  const nets=repairFilteredNets(),sel=repairSelectedNet(),points=(sel?.points||[]).slice(0,80);
  el.innerHTML=`<div class="repairPanelHead"><h3>Repair / Probe</h3><p>${esc(nl.fileName)} · ${esc(nl.format)} · ${esc(nl.units)}</p></div><div class="repairStats"><div><b>${nl.summary.netCount}</b><span>Net</span></div><div><b>${nl.summary.testPointCount}</b><span>Point</span></div><div><b>${nl.summary.viaCount}</b><span>Via</span></div></div><div class="repairSearch"><input id="repairNetSearch" placeholder="Net / component / pin ara" value="${esc(repairSession.search||'')}"><button class="btn" onclick="fitRepairNet()">Fit</button></div><div class="repairNetList">${nets.slice(0,180).map(n=>`<button class="repairNetBtn ${n.name===repairSession.selectedNet?'active':''}" onclick="selectRepairNet('${escJs(n.name||'')}')"><b>${esc(n.name||'(unnamed)')}</b><span>${n.points.length} point</span></button>`).join('')||'<div class="panel small">Eşleşen net yok.</div>'}</div>${sel?`<div class="repairPanelHead" style="margin-top:8px"><h3>${esc(sel.name)}</h3><p>${sel.points.length} test point · Sol ve sağ prob hedefi seçilebilir.</p></div><div class="repairPointList">${points.map((p,i)=>`<div class="repairPoint"><div><b>${esc(p.component||p.featureType||'POINT')} ${esc(p.pin||'')}</b><small>${Number(p.x).toFixed(3)}, ${Number(p.y).toFixed(3)} mm · ${esc(p.access||'both')}</small></div><button class="repairProbeBtn left" onclick="setRepairProbe('left',${i})">SOL</button><button class="repairProbeBtn right" onclick="setRepairProbe('right',${i})">SAĞ</button></div>`).join('')}</div>`:''}<div class="repairActions"><button class="btn" onclick="openRepairSetup()">Dosyalar</button><button class="btn" onclick="swapRepairProbes()">Probları Değiştir</button><button class="btn" onclick="exitRepairWorkspace()">Viewer</button></div>`;
  qs('#repairNetSearch')?.addEventListener('input',e=>{repairSession.search=e.target.value;renderRepairRightPanel()});
}
function selectRepairNet(name){repairSession.selectedNet=name;repairSession.leftProbe=null;repairSession.rightProbe=null;renderRepairRightPanel();draw();msg(`Net seçildi: ${name}`)}
function setRepairProbe(side,index){const net=repairSelectedNet(),p=net?.points?.[index];if(!p)return;repairSession[side==='left'?'leftProbe':'rightProbe']={...p,net:net.name};renderRepairRightPanel();draw();msg(`${side==='left'?'Sol':'Sağ'} prob: ${net.name} · ${p.component||'POINT'} ${p.pin||''}`)}
function swapRepairProbes(){const x=repairSession.leftProbe;repairSession.leftProbe=repairSession.rightProbe;repairSession.rightProbe=x;renderRepairRightPanel();draw();msg('Sol ve sağ prob hedefleri değiştirildi.')}
function fitRepairNet(){const n=repairSelectedNet();if(!n?.points?.length){msg('Önce net seç.');return}const b=n.points.reduce((a,p)=>a?{minX:Math.min(a.minX,p.x),minY:Math.min(a.minY,p.y),maxX:Math.max(a.maxX,p.x),maxY:Math.max(a.maxY,p.y)}:{minX:p.x,minY:p.y,maxX:p.x,maxY:p.y},null),pad=8,w=canvas.clientWidth,h=canvas.clientHeight,bw=Math.max(1,b.maxX-b.minX+pad*2),bh=Math.max(1,b.maxY-b.minY+pad*2);scale=Math.min(w/bw,h/bh)*.82;offX=w/2-(b.minX+b.maxX)/2*scale;offY=h/2+(b.minY+b.maxY)/2*scale;invalidateRenderCache();draw()}
function drawRepairOverlay(){
  if(!workspaceIsRepair()||!repairSession.active)return;const n=repairSelectedNet();if(!n?.points?.length)return;ctx.save();ctx.globalCompositeOperation='source-over';ctx.globalAlpha=1;for(const p of n.points){const x=tx(p.x),y=ty(p.y),r=Math.max(4,Math.min(10,3+scale*.05))*devicePixelRatio;ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.fillStyle=p.component==='VIA'?'rgba(250,204,21,.28)':'rgba(34,211,238,.22)';ctx.fill();ctx.strokeStyle=p.component==='VIA'?'#facc15':'#22d3ee';ctx.lineWidth=2*devicePixelRatio;ctx.stroke()}const probe=(p,color,label)=>{if(!p)return;const x=tx(p.x),y=ty(p.y),r=12*devicePixelRatio;ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.strokeStyle=color;ctx.lineWidth=3*devicePixelRatio;ctx.stroke();ctx.fillStyle='rgba(2,6,23,.88)';ctx.fillRect(x+10*devicePixelRatio,y-16*devicePixelRatio,72*devicePixelRatio,22*devicePixelRatio);ctx.fillStyle=color;ctx.font=`bold ${11*devicePixelRatio}px Arial`;ctx.fillText(label,x+16*devicePixelRatio,y)};probe(repairSession.leftProbe,'#60a5fa','SOL PROB');probe(repairSession.rightProbe,'#fb7185','SAĞ PROB');ctx.restore()
}
window.openRepairSetup=openRepairSetup;window.selectRepairNet=selectRepairNet;window.setRepairProbe=setRepairProbe;window.swapRepairProbes=swapRepairProbes;window.fitRepairNet=fitRepairNet;window.exitRepairWorkspace=exitRepairWorkspace;
function bindRepairUi(){
  qs('#repairSetupClose')?.addEventListener('click',closeRepairSetup);qs('#repairSetupCancel')?.addEventListener('click',()=>{closeRepairSetup();setWorkspaceContext('gerber-viewer',{documentKind:'gerber',reason:'repair setup cancelled'});syncRightPanelMode()});qs('#repairSetupStart')?.addEventListener('click',beginRepairWorkspace);qs('#repairPickNetlist')?.addEventListener('click',()=>qs('#repairNetlistInput')?.click());qs('#repairNetlistInput')?.addEventListener('change',e=>{uploadRepairNetlist(e.target.files?.[0]);e.target.value=''});const aux=(btn,input,key)=>{qs(btn)?.addEventListener('click',()=>qs(input)?.click());qs(input)?.addEventListener('change',e=>{const f=e.target.files?.[0];if(f)repairSession[key]=f;updateRepairSetupUi();e.target.value=''})};aux('#repairPickBom','#repairBomInput','bom');aux('#repairPickPnp','#repairPnpInput','pnp');aux('#repairPickPhoto','#repairPhotoInput','photo');
}

function syncRightPanelMode(){updateWorkspaceModeLabel();
  const normal=qs('#normalRightPanel'),cmp=qs('#compareRightPanel'),repair=qs('#repairRightPanel'),assembly=qs('#assemblyRightPanel');
  if(!normal||!cmp||!repair||!assembly)return;
  const assemblyOn=workspaceIsAssembly(),compareOn=!!compareOverlaySession?.active&&!workspaceIsRepair()&&!assemblyOn,repairOn=workspaceIsRepair();
  normal.hidden=compareOn||repairOn||assemblyOn;
  cmp.hidden=!compareOn;
  repair.hidden=!repairOn;
  assembly.hidden=!assemblyOn;
  if(compareOn)renderCompareRightPanel();
  if(repairOn)renderRepairRightPanel();
  if(assemblyOn)window.ArdenixAssembly?.render?.();
}
function markCompareDiffDirty(clearSelection=false){
  compareDiffDirty=true;
  if(clearSelection)compareSelectedDiffId=null;
  const cmp=qs('#compareRightPanel');
  if(cmp&&!cmp.hidden)renderCompareRightPanel();
}
function compareDiffSideLabel(side){return side==='mixed'?'Değişim':side==='reference'?'Single farkı':'Panel farkı'}
function compareDiffSideClass(side){return side==='mixed'?'changed':side==='reference'?'singleOnly':'panelOnly'}
function compareRightRoleSummary(items){
  const map=new Map();
  for(const it of items)map.set(it.role,(map.get(it.role)||0)+1);
  return [...map.entries()].sort((a,b)=>b[1]-a[1]).map(([role,count])=>`<button class="${compareMarkedRole===role?'active':''}" title="${esc(kindLabel(role))} farklarını kanvasta numaralandır" onclick="compareMarkRoleDiffs('${role}')"><b>${esc(kindLabel(role))}</b><span>${count}</span></button>`).join('')||'<em>Henüz fark yok.</em>';
}

function compareSelectedMarkerInfoHtml(items){
  if(!compareSelectedDiffId)return '';
  const it=(compareDiffItems||[]).find(x=>x.id===compareSelectedDiffId);
  if(!it)return '';
  const markerNo=compareMarkedRole&&it.role===compareMarkedRole?compareRoleDiffItems(it.role).findIndex(x=>x.id===it.id)+1:null;
  const title=markerNo&&markerNo>0?`Seçili #${markerNo} · ${kindLabel(it.role)}`:`Seçili konu · ${kindLabel(it.role)}`;
  return `<div class="compareSelectedHint ${compareDiffSideClass(it.side)}"><b>${esc(title)}</b><span>${esc(compareDiffSideLabel(it.side))}</span><small>${esc(compareDiffNarrative(it))}</small><em>${formatCompactMm(it.widthMm)} × ${formatCompactMm(it.heightMm)} · ${formatAreaMm2(it.areaMm2)} · ${compareSeverityLabel(it.severity)}</em></div>`;
}
function compareDiffNarrative(it){
  if(!it)return '';
  if(it.side==='reference')return `Bu alan Single/tekli Gerber'de var, panel kartında yok.`;
  if(it.side==='panel')return it.severity==='minor'?`Bu küçük fark bakır kenarında/aperture ucunda oluşmuş görünüyor; elektriksel fark olarak değerlendirilmedi.`:`Bu alan panel kartında var, tekli/orijinal Gerber'de yok.`;
  if(it.severity==='minor')return `Bu küçük fark panel ve single geometri kenarında oluşmuş görünüyor; muhtemel aperture/stroke/yuvarlama farkıdır.`;
  if(COMPARE_COSMETIC_ROLES.has(it.role))return `Bu bölgede silk/metin geometri değişimi var; kozmetik olarak değerlendirilebilir.`;
  return `Bu bölgede Single ve Panel geometrisi birbirinden farklı; ölçü/geometri değişimi olarak gruplanmış.`;
}
function compareDiffTooltipHtml(it,idx){
  const num=Number.isFinite(idx)?idx+1:'?';
  const raw=it.rawItems&&it.rawItems>1?`<em>${it.rawItems} küçük parça tek konu olarak gruplandı.</em>`:'';
  return `<b>#${num} ${esc(kindLabel(it.role))}</b><span class="${compareDiffSideClass(it.side)}">${esc(compareDiffSideLabel(it.side))}</span><p>${esc(compareDiffNarrative(it))}</p><small>Boyut: ${formatCompactMm(it.widthMm)} × ${formatCompactMm(it.heightMm)}<br>Alan: ${formatAreaMm2(it.areaMm2)}<br>Önem: ${compareSeverityLabel(it.severity)}</small>${raw}`;
}
function ensureCompareMarkerTooltip(){
  let el=qs('#compareMarkerTooltip');
  if(el)return el;
  el=document.createElement('div');
  el.id='compareMarkerTooltip';
  el.className='compareMarkerTooltip';
  document.body.appendChild(el);
  return el;
}
function hideCompareMarkerTooltip(){
  compareMarkerHover=null;
  const el=qs('#compareMarkerTooltip');
  if(el)el.classList.remove('show');
}
function compareMarkerItemsForDisplay(){
  if(!compareOverlaySession?.active)return [];
  if(compareMarkedRole)return compareRoleDiffItems(compareMarkedRole).slice(0,80);
  if(compareSelectedDiffId){const it=(compareDiffItems||[]).find(x=>x.id===compareSelectedDiffId);return it?[it]:[];}
  return [];
}
function compareMarkerGeometry(it,idx){
  const b=it.bounds,x1=tx(b.minX),x2=tx(b.maxX),y1=ty(b.maxY),y2=ty(b.minY),cx=(x1+x2)/2,cy=(y1+y2)/2;
  const rw=Math.abs(x2-x1),rh=Math.abs(y2-y1),rX=Math.max(15*devicePixelRatio,rw/2+10*devicePixelRatio),rY=Math.max(15*devicePixelRatio,rh/2+10*devicePixelRatio);
  const badgeR=10*devicePixelRatio,bx=cx-rX+badgeR*.9,by=cy-rY+badgeR*.9;
  return {idx,cx,cy,rX,rY,bx,by,badgeR};
}
function compareMarkerHitAtDevice(deviceX,deviceY){
  const items=compareMarkerItemsForDisplay();
  if(!items.length)return null;
  const x=Number(deviceX),y=Number(deviceY);
  if(!Number.isFinite(x)||!Number.isFinite(y))return null;
  let best=null,bestScore=Infinity;
  items.forEach((it,idx)=>{
    const g=compareMarkerGeometry(it,idx);
    const dBadge=Math.hypot(x-g.bx,y-g.by);
    if(dBadge<=g.badgeR+9*devicePixelRatio&&dBadge<bestScore){bestScore=dBadge;best={it,idx,g,zone:'badge'};}
    const nx=(x-g.cx)/Math.max(1,g.rX),ny=(y-g.cy)/Math.max(1,g.rY),dEllipse=nx*nx+ny*ny;
    if(dEllipse<=1.18){const score=40*devicePixelRatio+dEllipse*10;if(score<bestScore){bestScore=score;best={it,idx,g,zone:'ellipse'};}}
  });
  return best;
}
function compareMarkerHitFromEvent(e){
  const p=canvasDevicePoint(e);
  return compareMarkerHitAtDevice(p.x,p.y);
}
function positionCompareMarkerTooltip(hit,e){
  const el=ensureCompareMarkerTooltip();
  el.innerHTML=compareDiffTooltipHtml(hit.it,hit.idx);
  const pad=12;
  let left=e.clientX+14,top=e.clientY+14;
  el.style.left='0px';el.style.top='0px';el.classList.add('show');
  const r=el.getBoundingClientRect();
  if(left+r.width>window.innerWidth-pad)left=e.clientX-r.width-14;
  if(top+r.height>window.innerHeight-pad)top=e.clientY-r.height-14;
  el.style.left=`${Math.max(pad,left)}px`;
  el.style.top=`${Math.max(pad,top)}px`;
}
function updateCompareMarkerHover(e){
  if(!compareOverlaySession?.active){hideCompareMarkerTooltip();return false;}
  const hit=compareMarkerHitFromEvent(e);
  if(!hit){if(compareMarkerHover){hideCompareMarkerTooltip();requestDraw();}return false;}
  const prev=compareMarkerHover?.id;
  compareMarkerHover={id:hit.it.id,idx:hit.idx};
  positionCompareMarkerTooltip(hit,e);
  if(prev!==hit.it.id)requestDraw();
  return true;
}
function compareMarkerPick(e){
  if(!compareOverlaySession?.active||e.button!==0)return false;
  const hit=compareMarkerHitFromEvent(e);
  if(!hit)return false;
  compareSelectedDiffId=hit.it.id;
  compareMarkerHover={id:hit.it.id,idx:hit.idx};
  positionCompareMarkerTooltip(hit,e);
  renderCompareRightPanel();
  draw();
  msg(`#${hit.idx+1} ${kindLabel(hit.it.role)} seçildi: ${compareDiffSideLabel(hit.it.side)}.`);
  return true;
}
function compareMissingLayerWarnings(){
  if(!compareOverlaySession?.active)return [];
  const out=[];
  for(const role of compareRoleList()){
    const ref=compareLayerForRole(role,'reference'),pan=compareLayerForRole(role,'panel');
    if(ref&&!pan)out.push({role,missing:'panel',text:`Panel tarafında ${kindLabel(role)} katmanı bulunamadı.`});
    else if(!ref&&pan)out.push({role,missing:'reference',text:`Single tarafında ${kindLabel(role)} katmanı bulunamadı.`});
  }
  return out;
}
function compareMissingLayerHtml(items){
  if(!items?.length)return '';
  const shown=items.slice(0,8).map(w=>`<button title="Bu role grubuna git" onclick="compareShowMissingRole('${w.role}')">${esc(w.text)}</button>`).join('');
  const more=items.length>8?`<small>+${items.length-8} ek katman uyarısı</small>`:'';
  return `<div class="compareMissingLayerBox"><b>Katman uyarıları</b>${shown}${more}</div>`;
}
function compareShowMissingRole(role){
  compareSoloRole(role);
  compareOverlaySession.viewMode='overlay';
  renderLayers();renderCompareRightPanel();draw();
  msg(`${kindLabel(role)} için karşı tarafta katman bulunamadı. Bu fark değil, mapping/veri uyarısıdır.`);
}
function compareSeverityLabel(level){return {critical:'Kritik',warning:'Uyarı',minor:'Minör kenar',cosmetic:'Kozmetik'}[level||'warning']||'Uyarı'}
function compareSeverityClass(level){return {critical:'sevCritical',warning:'sevWarning',minor:'sevMinor',cosmetic:'sevCosmetic'}[level||'warning']||'sevWarning'}
function compareSignificantDiffItems(items=compareDiffItems){return (items||[]).filter(it=>it.severity!=='cosmetic'&&it.severity!=='minor')}
function compareShownDiffItems(items=compareDiffItems){return compareOverlaySession?.showCosmeticDiffs?(items||[]):compareSignificantDiffItems(items)}
function compareToggleCosmeticDiffs(){if(!compareOverlaySession)return;compareOverlaySession.showCosmeticDiffs=!compareOverlaySession.showCosmeticDiffs;renderCompareRightPanel();draw();msg(compareOverlaySession.showCosmeticDiffs?'Kozmetik/silk tolerans farkları gösteriliyor.':'Kozmetik/silk tolerans farkları gizlendi.')}
function renderCompareRightPanel(){
  const el=qs('#compareRightPanel');
  if(!el)return;
  if(!compareOverlaySession?.active){el.hidden=true;return;}
  el.hidden=false;
  if(compareDiffDirty&&!compareDiffBusy&&compareOverlaySession.autoAnalyze!==false)scheduleCompareDiffBuild();
  const allItems=compareDiffItems||[],items=compareShownDiffItems(allItems);
  const missing=compareMissingLayerWarnings();
  const softCount=allItems.filter(it=>it.severity==='cosmetic'||it.severity==='minor').length;
  const majorCount=allItems.length-softCount;
  const rawCount=allItems.reduce((sum,it)=>sum+(it.primitiveCount||1),0);
  const roleItems=compareMarkedRole?items.filter(it=>it.role===compareMarkedRole):[];
  const selectedInfo=(compareMarkedRole
    ? `<div class="compareMarkedRoleBox"><b>${esc(kindLabel(compareMarkedRole))}</b><span>${roleItems.length} konu kanvasta numaralandırıldı. Numaraların üstüne gelince DRC ipucu çıkar; tıklayınca konu seçili kalır.</span><button onclick="compareClearRoleMarkers()">İşaretleri temizle</button></div>`
    : `<div class="compareMarkedRoleBox muted"><b>Role seç</b><span>Mavi role satırına tıklayınca ilgili farklar kanvasta 1, 2, 3... olarak işaretlenir.</span></div>`)+compareSelectedMarkerInfoHtml(items);
  const pending=!compareOverlaySession.diffAnalyzed&&compareOverlaySession.autoAnalyze===false?'<div class="compareDiffPending"><b>Overlay hazır</b><span>Performans için ağır aperture fark analizi henüz çalıştırılmadı. Tara butonuyla başlat.</span></div>':'';const busy=compareDiffBusy?'<div class="compareDiffBusy compact">Farklar taranıyor ve akıllı gruplar oluşturuluyor...</div>':'';
  el.innerHTML=`<div class="compareDiffPanelHead"><div class="diffPanelTitle"><h3>Compare Farkları</h3><span>${compareViewModeLabel(compareOverlaySession.viewMode)}</span></div>${compareRoiInfoHtml()}<div class="compareDiffActions compactActions"><button title="Fark listesini yeniden hesaplar" onclick="compareRebuildDiffList()">Tara</button><button title="Seçili kart ROI alanına yakınlaşır" onclick="compareFitToRoi()">ROI Fit</button><button title="Silk/metin ve minör kenar farklarını aç/kapat" class="${compareOverlaySession.showCosmeticDiffs?'on':''}" onclick="compareToggleCosmeticDiffs()">Minör</button></div></div><div class="compareDiffTotals compact"><div><b>${majorCount}</b><span>Konu</span></div><div><b>${rawCount}</b><span>Ham parça</span></div><div><b>${missing.length}</b><span>Katman uyarısı</span></div></div>${compareMissingLayerHtml(missing)}<div class="compareDiffRoleSummary markerMode">${compareRightRoleSummary(items)}</div>${pending}${selectedInfo}${busy}`;
}

function compareFitToRoi(){if(compareOverlaySession?.roi){compareFitBounds(compareOverlaySession.roi);draw();msg('Compare ROI alanına gidildi.')}else msg('ROI bulunamadı; tüm panel görüntüleniyor.')}
function scheduleCompareDiffBuild(){
  if(compareDiffBusy||!compareOverlaySession?.active)return;
  compareDiffBusy=true;
  setTimeout(()=>{
    try{compareDiffItems=buildCompareDiffItems();compareDiffDirty=false;if(compareOverlaySession)compareOverlaySession.diffAnalyzed=true;}
    catch(e){console.error(e);msg(`Fark tarama hata: ${e.message}`);compareDiffItems=[];compareDiffDirty=false;}
    finally{compareDiffBusy=false;renderCompareRightPanel();draw();}
  },30);
}
function compareRebuildDiffList(){
  if(!compareOverlaySession?.active){msg('Fark taramak için compare overlay açık olmalı.');return;}
  compareDiffDirty=true;compareSelectedDiffId=null;compareMarkedRole=null;hideCompareMarkerTooltip();if(compareOverlaySession){compareOverlaySession.autoAnalyze=true;compareOverlaySession.diffAnalyzed=false;}scheduleCompareDiffBuild();renderCompareRightPanel();
}
function compareFilterDiffRole(role){
  compareMarkRoleDiffs(role);
}
function compareRoleDiffItems(role){
  return compareShownDiffItems(compareDiffItems||[]).filter(it=>it.role===role);
}
function compareMarkRoleDiffs(role){
  if(!compareOverlaySession)return;
  const items=compareRoleDiffItems(role);
  compareMarkedRole=role;
  compareSelectedDiffId=null;
  hideCompareMarkerTooltip();
  for(const r of compareVisibleRoles()){
    const on=r===role;
    compareOverlaySession.roleVisibility[r]=on;
    compareOverlaySession.refChild[r]=on&&compareRoleHas(r,'reference');
    compareOverlaySession.panelChild[r]=on&&compareRoleHas(r,'panel');
  }
  compareOverlaySession.viewMode='overlay';
  compareSyncPanelLayerVisibility();
  let b=null;
  for(const it of items)b=mergeBounds(b,it.bounds);
  if(b)compareFitBounds(b);else{const rb=compareRoleWorldBounds(role);if(rb)compareFitBounds(rb);}
  invalidateAllRenderCaches();
  renderLayers();renderCompareRightPanel();draw();
  msg(`${kindLabel(role)} için ${items.length} konu overlay üzerinde numaralandırıldı.`);
}
function compareClearRoleMarkers(){
  compareMarkedRole=null;compareSelectedDiffId=null;hideCompareMarkerTooltip();renderCompareRightPanel();draw();msg('Compare işaretleri temizlendi.');
}
function compareSelectDiff(id){
  const it=(compareDiffItems||[]).find(x=>x.id===id);
  if(!it||!compareOverlaySession)return;
  compareSelectedDiffId=id;compareMarkedRole=null;
  for(const role of compareVisibleRoles()){
    const on=role===it.role;
    compareOverlaySession.roleVisibility[role]=on;
    compareOverlaySession.refChild[role]=on&&compareRoleHas(role,'reference');
    compareOverlaySession.panelChild[role]=on&&compareRoleHas(role,'panel');
  }
  compareOverlaySession.viewMode='diff';
  compareSyncPanelLayerVisibility();
  compareFitBounds(it.bounds);
  invalidateAllRenderCaches();
  renderLayers();
  draw();
  msg(`${kindLabel(it.role)} ${compareDiffSideLabel(it.side)} seçildi. Space ile mod değiştirebilirsin.`);
}
function compareFitBounds(b){
  if(!b)return;
  const w=canvas.clientWidth,h=canvas.clientHeight,bw=Math.max(0.02,b.maxX-b.minX),bh=Math.max(0.02,b.maxY-b.minY);
  const pad=Math.max(1.2,Math.min(10,Math.max(bw,bh)*1.2));
  const minX=b.minX-pad,maxX=b.maxX+pad,minY=b.minY-pad,maxY=b.maxY+pad;
  const s=Math.min(w/Math.max(.001,maxX-minX),h/Math.max(.001,maxY-minY))*0.88;
  scale=Math.max(0.01,Math.min(s,4500));
  offX=w/2-(minX+maxX)/2*scale;
  offY=h/2+(minY+maxY)/2*scale;
}
function shiftedBounds(b,dx=0,dy=0){return b?{minX:b.minX+dx,minY:b.minY+dy,maxX:b.maxX+dx,maxY:b.maxY+dy}:null}
function mergeBounds(a,b){if(!b)return a;if(!a)return {...b};return {minX:Math.min(a.minX,b.minX),minY:Math.min(a.minY,b.minY),maxX:Math.max(a.maxX,b.maxX),maxY:Math.max(a.maxY,b.maxY)}}
function compareRoleWorldBounds(role){
  const s=compareOverlaySession,ref=compareLayerForRole(role,'reference'),pan=compareLayerForRole(role,'panel');
  let b=null;
  if(ref)b=mergeBounds(b,shiftedBounds(layerBounds(ref),s.dx,s.dy));
  if(pan)b=mergeBounds(b,layerBounds(pan));
  if(!b)return null;
  b=inflateBounds(b,.2);
  if(s?.roi)b=intersectBounds(b,s.roi);
  return b;
}
function compareFullMaskCanvas(key,w,h){
  const store=buildCompareDiffItems._canvases||(buildCompareDiffItems._canvases={});
  let c=store[key];
  if(!c){c=document.createElement('canvas');store[key]=c;}
  if(c.width!==w)c.width=w;
  if(c.height!==h)c.height=h;
  return c;
}
function drawCompareBinaryFull(target,l,dx,dy,bounds,pxPerMm){
  const mc=target.getContext('2d'),pad=3;
  mc.setTransform(1,0,0,1,0,0);mc.clearRect(0,0,target.width,target.height);
  mc.globalCompositeOperation='source-over';mc.globalAlpha=1;mc.fillStyle='#fff';mc.strokeStyle='#fff';
  if(!l?.objects?.length)return;
  mc.save();
  clipMaskContextToComparePolygon(mc,bounds,pxPerMm,pad);
  const tfx=x=>(x+dx-bounds.minX)*pxPerMm+pad;
  const tfy=y=>(bounds.maxY-(y+dy))*pxPerMm+pad;
  for(const o of l.objects||[]){mc.fillStyle='#fff';mc.strokeStyle='#fff';drawObjTo(mc,o,tfx,tfy,pxPerMm,1,'erase');}
  mc.restore();
}
function buildCompareDiffItems(){
  const s=compareOverlaySession;if(!s?.active)return [];
  const raw=[];
  for(const role of compareRoleList()){
    const ref=compareLayerForRole(role,'reference'),pan=compareLayerForRole(role,'panel');
    if(!ref||!pan)continue; // Missing side is a mapping/data warning, not a geometry difference.
    const b=compareRoleWorldBounds(role);if(!b)continue;
    const bw=Math.max(.001,b.maxX-b.minX),bh=Math.max(.001,b.maxY-b.minY),maxSide=1050;
    const pxPerMm=Math.max(1.2,Math.min(7,maxSide/Math.max(bw,bh)));
    const w=Math.max(8,Math.ceil(bw*pxPerMm)+6),h=Math.max(8,Math.ceil(bh*pxPerMm)+6);
    const refMask=compareFullMaskCanvas('fullRef',w,h),panMask=compareFullMaskCanvas('fullPan',w,h);
    drawCompareBinaryFull(refMask,ref,s.dx,s.dy,b,pxPerMm);
    drawCompareBinaryFull(panMask,pan,0,0,b,pxPerMm);
    const rd=refMask.getContext('2d').getImageData(0,0,w,h).data,pd=panMask.getContext('2d').getImageData(0,0,w,h).data;
    raw.push(...compareComponentsFromMasks(role,'reference',rd,pd,w,h,b,pxPerMm));
    raw.push(...compareComponentsFromMasks(role,'panel',pd,rd,w,h,b,pxPerMm));
  }
  const out=compareClusterDiffItems(raw);
  out.sort((a,b)=>compareSeverityRank(b.severity)-compareSeverityRank(a.severity)||b.areaMm2-a.areaMm2);
  out.forEach((it,i)=>it.id=`diff-${i}-${it.role}-${it.side}`);
  return out.slice(0,500);
}
function compareComponentsFromMasks(role,side,aData,bData,w,h,bounds,pxPerMm){
  const total=w*h,vis=new Uint8Array(total),items=[],stack=[];
  const tolPx=compareDiffTolerancePx(role,pxPerMm),rule=compareDiffMinRule(role);
  const isDiff=idx=>{const x=idx%w,y=(idx/w)|0;return aData[idx*4+3]>8&&!maskHasAlphaNear(bData,w,h,x,y,tolPx);};
  const minPx=rule.minPx,minArea=rule.minArea;
  for(let y=0;y<h;y++)for(let x=0;x<w;x++){
    const start=y*w+x;if(vis[start]||!isDiff(start))continue;
    let count=0,minX=x,maxX=x,minY=y,maxY=y;vis[start]=1;stack.length=0;stack.push(start);
    while(stack.length){const q=stack.pop(),qx=q%w,qy=(q/w)|0;count++;if(qx<minX)minX=qx;if(qx>maxX)maxX=qx;if(qy<minY)minY=qy;if(qy>maxY)maxY=qy;for(let yy=qy-1;yy<=qy+1;yy++){if(yy<0||yy>=h)continue;for(let xx=qx-1;xx<=qx+1;xx++){if(xx<0||xx>=w||(xx===qx&&yy===qy))continue;const ni=yy*w+xx;if(vis[ni]||!isDiff(ni))continue;vis[ni]=1;stack.push(ni);}}}
    const area=count/(pxPerMm*pxPerMm);if(count<minPx||area<minArea)continue;
    const pad=3;
    const x1=bounds.minX+(minX-pad)/pxPerMm,x2=bounds.minX+(maxX+1-pad)/pxPerMm;
    const yTop=bounds.maxY-(minY-pad)/pxPerMm,yBot=bounds.maxY-(maxY+1-pad)/pxPerMm;
    const bb={minX:Math.max(bounds.minX,Math.min(x1,x2)),maxX:Math.min(bounds.maxX,Math.max(x1,x2)),minY:Math.max(bounds.minY,Math.min(yTop,yBot)),maxY:Math.min(bounds.maxY,Math.max(yTop,yBot))};
    const width=Math.max(0,bb.maxX-bb.minX),height=Math.max(0,bb.maxY-bb.minY);
    const cls=classifyCompareDiff(role,width,height,area);
    items.push({role,side,bounds:bb,cx:(bb.minX+bb.maxX)/2,cy:(bb.minY+bb.maxY)/2,widthMm:width,heightMm:height,areaMm2:area,pixels:count,severity:cls.severity,note:cls.note,tolPx,primitiveCount:1});
  }
  return items;
}
function compareSeverityRank(level){return {cosmetic:1,minor:1.5,warning:2,critical:3}[level||'warning']||2}
function compareClusterGapMm(role){
  if(COMPARE_COSMETIC_ROLES.has(role))return 3.2;
  if(COMPARE_WARN_ROLES.has(role))return 1.35;
  if(role==='outline')return .65;
  if(role==='drill')return .42;
  return .85;
}
function compareBoundsDistanceMm(a,b){
  const dx=Math.max(0,Math.max(a.minX,b.minX)-Math.min(a.maxX,b.maxX));
  const dy=Math.max(0,Math.max(a.minY,b.minY)-Math.min(a.maxY,b.maxY));
  return Math.hypot(dx,dy);
}
function compareClusterCanMerge(a,b){
  if(a.role!==b.role)return false;
  const gap=compareClusterGapMm(a.role);
  const ia=inflateBounds(a.bounds,gap),ib=inflateBounds(b.bounds,gap);
  if(intersectBounds(ia,ib))return true;
  return compareBoundsDistanceMm(a.bounds,b.bounds)<=gap;
}
function compareClusterDiffItems(raw){
  if(!raw?.length)return [];
  const groups=[];
  const sorted=[...raw].sort((a,b)=>a.role.localeCompare(b.role)||a.bounds.minX-b.bounds.minX||a.bounds.minY-b.bounds.minY);
  for(const it of sorted){
    let best=-1,bestDist=Infinity;
    for(let i=0;i<groups.length;i++){
      const g=groups[i];
      if(g.role!==it.role)continue;
      const proto={role:g.role,bounds:g.bounds};
      if(!compareClusterCanMerge(proto,it))continue;
      const d=compareBoundsDistanceMm(g.bounds,it.bounds);
      if(d<bestDist){bestDist=d;best=i;}
    }
    if(best<0)groups.push({role:it.role,bounds:{...it.bounds},items:[it]});
    else{const g=groups[best];g.items.push(it);g.bounds=mergeBounds(g.bounds,it.bounds);}
  }
  let changed=true;
  while(changed){
    changed=false;
    outer:for(let i=0;i<groups.length;i++)for(let j=i+1;j<groups.length;j++){
      if(groups[i].role!==groups[j].role)continue;
      if(!compareClusterCanMerge(groups[i],groups[j]))continue;
      groups[i].items.push(...groups[j].items);
      groups[i].bounds=mergeBounds(groups[i].bounds,groups[j].bounds);
      groups.splice(j,1);changed=true;break outer;
    }
  }
  return groups.map(g=>compareMakeClusterItem(g));
}
function compareMakeClusterItem(g){
  const sides=new Set(g.items.map(it=>it.side));
  const severity=g.items.reduce((m,it)=>compareSeverityRank(it.severity)>compareSeverityRank(m)?it.severity:m,'cosmetic');
  const b=g.bounds,width=Math.max(0,b.maxX-b.minX),height=Math.max(0,b.maxY-b.minY),area=g.items.reduce((sum,it)=>sum+(it.areaMm2||0),0),pixels=g.items.reduce((sum,it)=>sum+(it.pixels||0),0);
  const primitiveCount=g.items.reduce((sum,it)=>sum+(it.primitiveCount||1),0),side=sides.size>1?'mixed':g.items[0]?.side;
  const notes=[...new Set(g.items.map(it=>it.note).filter(Boolean))];
  let note=notes[0]||'';
  if(side==='mixed')note=COMPARE_COSMETIC_ROLES.has(g.role)?'Silk/metin geometri değişimi':'Geometri/ölçü değişimi';
  else if(primitiveCount>1)note=COMPARE_COSMETIC_ROLES.has(g.role)?'Yakın silk/metin farkları gruplandı':'Yakın farklar gruplandı';
  return {role:g.role,side,bounds:b,cx:(b.minX+b.maxX)/2,cy:(b.minY+b.maxY)/2,widthMm:width,heightMm:height,areaMm2:area,pixels,severity,note,tolPx:Math.max(...g.items.map(it=>it.tolPx||0)),primitiveCount,rawItems:g.items.length};
}
function drawCompareDiffMarkers(){
  if(!compareOverlaySession?.active)return;
  const items=compareMarkerItemsForDisplay();
  if(!items.length)return;
  ctx.save();ctx.setTransform(1,0,0,1,0,0);ctx.font=`${12*devicePixelRatio}px Segoe UI,Arial`;ctx.textAlign='center';ctx.textBaseline='middle';
  items.forEach((it,idx)=>{
    const g=compareMarkerGeometry(it,idx),isHover=compareMarkerHover?.id===it.id,isSelected=compareSelectedDiffId===it.id;
    const boost=isSelected?1.18:isHover?1.10:1;
    const rX=g.rX*boost,rY=g.rY*boost;
    ctx.strokeStyle=isSelected?'#22d3ee':isHover?'#fde047':'#facc15';
    ctx.fillStyle=isSelected?'rgba(34,211,238,.13)':isHover?'rgba(253,224,71,.16)':'rgba(250,204,21,.10)';
    ctx.lineWidth=(isSelected?3.2:2.2)*devicePixelRatio;ctx.setLineDash([7*devicePixelRatio,5*devicePixelRatio]);
    ctx.beginPath();ctx.ellipse(g.cx,g.cy,rX,rY,0,0,Math.PI*2);ctx.fill();ctx.stroke();ctx.setLineDash([]);
    const n=String(idx+1),badgeR=g.badgeR*(isSelected?1.18:isHover?1.10:1),bx=g.cx-rX+badgeR*.9,by=g.cy-rY+badgeR*.9;
    ctx.fillStyle=isSelected?'#22d3ee':isHover?'#fde047':'#facc15';ctx.strokeStyle='rgba(15,23,42,.95)';ctx.lineWidth=2*devicePixelRatio;ctx.beginPath();ctx.arc(bx,by,badgeR,0,Math.PI*2);ctx.fill();ctx.stroke();
    ctx.fillStyle='#0f172a';ctx.font=`${11*devicePixelRatio}px Segoe UI,Arial`;ctx.fillText(n,bx,by+0.5*devicePixelRatio);
  });
  if(compareMarkedRole){
    const b=items.reduce((m,it)=>mergeBounds(m,it.bounds),null);
    if(b){
      const cx=(tx(b.minX)+tx(b.maxX))/2,cy=ty(b.maxY)-22*devicePixelRatio;
      const label=`${kindLabel(compareMarkedRole)} · ${items.length} konu`;
      ctx.font=`${12*devicePixelRatio}px Segoe UI,Arial`;const tw=ctx.measureText(label).width,pad=6*devicePixelRatio;
      ctx.fillStyle='rgba(15,23,42,.92)';ctx.fillRect(cx-tw/2-pad,cy-10*devicePixelRatio,tw+pad*2,20*devicePixelRatio);
      ctx.fillStyle='#fde68a';ctx.fillText(label,cx,cy+1*devicePixelRatio);
    }
  }
  ctx.restore();
}

function formatAreaMm2(v){return `${Number(v||0).toFixed(v>10?1:v>.5?2:3)} mm²`}
function compareRoleToleranceMm(role){
  if(COMPARE_COSMETIC_ROLES.has(role))return .20;
  if(COMPARE_WARN_ROLES.has(role))return .08;
  if(role==='outline')return .04;
  if(role==='drill')return .04;
  return .035;
}
function compareDiffTolerancePx(role,pxPerMm){
  const byMm=Math.ceil(compareRoleToleranceMm(role)*Math.max(1,pxPerMm||1));
  const base=role==='outline'||role==='drill'?1:COMPARE_DIFF_TOL_PX;
  return Math.max(base,Math.min(COMPARE_COSMETIC_ROLES.has(role)?14:8,byMm));
}
function compareDiffMinRule(role){
  if(role==='drill')return {minPx:5,minArea:.0015};
  if(COMPARE_COSMETIC_ROLES.has(role))return {minPx:30,minArea:.08};
  if(COMPARE_WARN_ROLES.has(role))return {minPx:18,minArea:.035};
  return {minPx:14,minArea:.014};
}
function classifyCompareDiff(role,width,height,area){
  const thin=Math.min(width||0,height||0),long=Math.max(width||0,height||0);
  if(COMPARE_COSMETIC_ROLES.has(role)){
    if(thin<=.35||area<=.75)return {severity:'cosmetic',note:'Silk kalınlık/kenar toleransı'};
    return {severity:'warning',note:'Silk/metin geometrisi farklı'};
  }
  if(COMPARE_WARN_ROLES.has(role)){
    if(thin<=.10||area<=.08)return {severity:'cosmetic',note:'Mask/paste küçük kenar toleransı'};
    return {severity:'warning',note:'Mask/paste farkı'};
  }
  if(role==='outline')return {severity:area>.08||long>.3?'critical':'warning',note:'Outline farkı'};
  if(role==='drill')return {severity:'critical',note:'Drill farkı'};
  if(thin<=.055||area<=.025||long<=.18)return {severity:'minor',note:'Bakır minör kenar/aperture toleransı'};
  if(thin<=.10||area<=.08)return {severity:'warning',note:'Bakır küçük kenar farkı'};
  return {severity:'critical',note:'Bakır geometri farkı'};
}


function compareViewModeLabel(mode){return {overlay:'Üst Üste',diff:'Farklar',single:'Tekli Kart',panel:'Üretici Paneli'}[mode||'overlay']||'Üst Üste'}
function compareFitFullStencil(){
  if(compareOverlaySession?.kind!=='stencil'||!comparePanelProject){msg('Tüm Elek görünümü yalnızca Stencil Compare overlay içinde kullanılabilir.');return;}
  const layers=(comparePanelProject.layers||[]).filter(l=>l.visible!==false),bounds=layers.reduce((b,l)=>{const x=layerBounds(l);if(!x)return b;return b?{minX:Math.min(b.minX,x.minX),minY:Math.min(b.minY,x.minY),maxX:Math.max(b.maxX,x.maxX),maxY:Math.max(b.maxY,x.maxY)}:x},null);
  if(!bounds){msg('Stencil dış ölçüsü bulunamadı.');return;}compareFitBounds(bounds);draw();msg(`Tüm Elek görünümü: ${formatCompactMm(bounds.maxX-bounds.minX)} × ${formatCompactMm(bounds.maxY-bounds.minY)}.`);
}
function compareFitAnalysisRoi(){if(!compareOverlaySession?.roi){msg('Analiz ROI bulunamadı.');return;}compareFitBounds(compareOverlaySession.roi);draw();msg('PCB Paste analiz ROI görünümüne dönüldü.');}
function toggleCompareRole(role,v){if(!compareOverlaySession)return;compareOverlaySession.roleVisibility[role]=v;if(v){if(compareRoleHas(role,'reference'))compareOverlaySession.refChild[role]=true;if(compareRoleHas(role,'panel'))compareOverlaySession.panelChild[role]=true}compareSyncPanelLayerVisibility();invalidateAllRenderCaches();renderLayers();renderCompareRightPanel();draw()}
function toggleCompareChild(role,side,v){if(!compareOverlaySession)return;if(side==='reference')compareOverlaySession.refChild[role]=v;else compareOverlaySession.panelChild[role]=v;if(v)compareOverlaySession.roleVisibility[role]=true;compareSyncPanelLayerVisibility();invalidateAllRenderCaches();renderLayers();renderCompareRightPanel();draw()}
function setCompareChildColor(role,side,color){if(!compareOverlaySession)return;const l=compareLayerForRole(role,side);if(l)l.color=color;if(side==='reference'){compareOverlaySession.refColor=compareOverlaySession.refColor||{};compareOverlaySession.refColor[role]=color}else{compareOverlaySession.panelColor=compareOverlaySession.panelColor||{};compareOverlaySession.panelColor[role]=color}invalidateAllRenderCaches();renderLayers();draw();msg(`${kindLabel(role)} ${side==='reference'?'Single':'Panel'} rengi güncellendi.`)}
function compareSetViewMode(mode){if(!compareOverlaySession)return;if(!COMPARE_VIEW_MODES.includes(mode))mode='overlay';compareOverlaySession.viewMode=mode;renderLayers();renderCompareRightPanel();draw();msg(`Karşılaştırma görünümü: ${compareViewModeLabel(mode)}. Space ile mod değiştir.`)}
function compareCycleViewMode(){if(!compareOverlaySession?.active)return false;const cur=compareOverlaySession.viewMode||'overlay';const i=COMPARE_VIEW_MODES.indexOf(cur);compareSetViewMode(COMPARE_VIEW_MODES[(i+1+COMPARE_VIEW_MODES.length)%COMPARE_VIEW_MODES.length]);return true}

function compareSetAll(on){if(!compareOverlaySession)return;for(const role of compareVisibleRoles()){compareOverlaySession.roleVisibility[role]=!!on;compareOverlaySession.refChild[role]=!!(on&&compareRoleHas(role,'reference'));compareOverlaySession.panelChild[role]=!!(on&&compareRoleHas(role,'panel'))}compareSyncPanelLayerVisibility();invalidateAllRenderCaches();renderLayers();renderCompareRightPanel();draw()}
function compareOnlySide(side){if(!compareOverlaySession)return;for(const role of compareVisibleRoles()){const has=compareRoleHas(role,side);compareOverlaySession.roleVisibility[role]=has;compareOverlaySession.refChild[role]=side==='reference'&&has;compareOverlaySession.panelChild[role]=side==='panel'&&has}compareSyncPanelLayerVisibility();invalidateAllRenderCaches();renderLayers();renderCompareRightPanel();draw();msg(`Karşılaştırma: yalnız ${side==='reference'?'Tekli Kart':'Üretici Paneli'} katmanları açık.`)}
function compareSoloRole(role){if(!compareOverlaySession)return;for(const r of compareVisibleRoles()){const on=r===role;compareOverlaySession.roleVisibility[r]=on;if(on){compareOverlaySession.refChild[r]=compareRoleHas(r,'reference');compareOverlaySession.panelChild[r]=compareRoleHas(r,'panel')}}compareSyncPanelLayerVisibility();invalidateAllRenderCaches();renderLayers();const sel=qs('#layerSelect');if(sel)sel.value=role;renderCompareRightPanel();draw()}
function compareSoloKind(k){if(!compareOverlaySession)return;for(const role of compareVisibleRoles()){let on=false;if(k==='top')on=role.startsWith('top');else if(k==='bottom')on=role.startsWith('bottom');else if(k==='drill')on=role==='drill';else if(k==='outline')on=role==='outline';else on=true;compareOverlaySession.roleVisibility[role]=on;if(on){compareOverlaySession.refChild[role]=compareRoleHas(role,'reference');compareOverlaySession.panelChild[role]=compareRoleHas(role,'panel')}}compareSyncPanelLayerVisibility();invalidateAllRenderCaches();renderLayers();renderCompareRightPanel();draw();msg(`Compare: ${k==='top'?'Top':k==='bottom'?'Bottom':k==='drill'?'Drill':'All'} grupları gösteriliyor.`)}
function drawCompareOverlayLayers(){
  const s=compareOverlaySession;
  if(!s?.active||!compareReferenceProject)return;
  const mode=s.viewMode||'overlay',roles=compareRoleList(),rawView=viewportBoundsMm(120),view=(s.kind==='stencil'&&mode!=='diff')?rawView:compareViewRoiBounds(rawView);
  if(!view)return;
  if(mode==='diff'){
    ctx.save();
    clipCtxToCompareRoi();
    ctx.globalCompositeOperation='source-over';
    ctx.globalAlpha=1;
    for(const role of roles){
      if(s.roleVisibility[role]===false)continue;
      if(COMPARE_COSMETIC_ROLES.has(role)&&!s.showCosmeticDiffs)continue;
      const ref=s.refChild[role]!==false?compareLayerForRole(role,'reference'):null;
      const pan=s.panelChild[role]!==false?compareLayerForRole(role,'panel'):null;
      if(ref?.objects?.length&&pan?.objects?.length)drawCompareDiffLayer(ref,pan,role,view);
    }
    ctx.restore();
    return;
  }
  ctx.save();
  if(s.kind!=='stencil')clipCtxToCompareRoi();
  ctx.globalCompositeOperation='lighter';
  ctx.globalAlpha=1;
  for(const role of roles){
    if(s.roleVisibility[role]===false)continue;
    const drawPanel=(mode==='overlay'||mode==='panel')&&s.panelChild[role]!==false;
    const drawRef=(mode==='overlay'||mode==='single')&&s.refChild[role]!==false;
    if(drawPanel){
      const pan=compareLayerForRole(role,'panel');
      if(pan?.objects?.length)drawCompareMaskLayer(pan,s.panelColor?.[role]||COMPARE_PANEL_COLOR,0,0,view);
    }
    if(drawRef){
      const ref=compareLayerForRole(role,'reference');
      if(ref?.objects?.length){
        const refView={minX:view.minX-s.dx,minY:view.minY-s.dy,maxX:view.maxX-s.dx,maxY:view.maxY-s.dy};
        drawCompareMaskLayer(ref,s.refColor?.[role]||COMPARE_SINGLE_COLOR,s.dx,s.dy,refView);
      }
    }
  }
  ctx.restore();
}
function compareMaskCanvas(which){const key='_'+which;let c=drawCompareMaskLayer[key];if(!c){c=document.createElement('canvas');drawCompareMaskLayer[key]=c}if(c.width!==canvas.width)c.width=canvas.width;if(c.height!==canvas.height)c.height=canvas.height;return c}
function drawCompareBinaryMaskTo(target,l,dx=0,dy=0,view=null){
  const mc=target.getContext('2d');
  mc.setTransform(1,0,0,1,0,0);
  mc.globalCompositeOperation='source-over';
  mc.globalAlpha=1;
  mc.clearRect(0,0,target.width,target.height);
  if(!l?.objects?.length)return;
  mc.strokeStyle='#fff';
  mc.fillStyle='#fff';
  const tfx=x=>tx(x+dx),tfy=y=>ty(y+dy),objs=view?objectsInView(l,view):(l.objects||[]);
  for(const o of objs){
    mc.strokeStyle='#fff';
    mc.fillStyle='#fff';
    drawObjTo(mc,o,tfx,tfy,scale,devicePixelRatio,'erase');
  }
}
function drawCompareMaskLayer(l,color,dx=0,dy=0,view=null){
  const c=compareMaskCanvas('singleColor');
  drawCompareBinaryMaskTo(c,l,dx,dy,view);
  const mc=c.getContext('2d');
  mc.globalCompositeOperation='source-in';
  mc.globalAlpha=1;
  mc.fillStyle=color;
  mc.fillRect(0,0,c.width,c.height);
  mc.globalCompositeOperation='source-over';
  ctx.drawImage(c,0,0);
}
function drawCompareDiffLayer(ref,pan,role,view){
  const s=compareOverlaySession,refMask=compareMaskCanvas('refMask'),panMask=compareMaskCanvas('panMask'),out=compareMaskCanvas('diffOut');
  const refView=ref?{minX:view.minX-s.dx,minY:view.minY-s.dy,maxX:view.maxX-s.dx,maxY:view.maxY-s.dy}:view;
  drawCompareBinaryMaskTo(refMask,ref,s.dx,s.dy,refView);
  drawCompareBinaryMaskTo(panMask,pan,0,0,view);
  const rc=refMask.getContext('2d'),pc=panMask.getContext('2d'),oc=out.getContext('2d'),w=out.width,h=out.height;
  const rData=rc.getImageData(0,0,w,h),pData=pc.getImageData(0,0,w,h),oData=oc.createImageData(w,h),rd=rData.data,pd=pData.data,od=oData.data;
  const rcCol=hexToByteColor(s.refColor?.[role]||COMPARE_SINGLE_COLOR),pcCol=hexToByteColor(s.panelColor?.[role]||COMPARE_PANEL_COLOR),tolPx=compareDiffTolerancePx(role,scale*devicePixelRatio);
  for(let i=0,pix=0;i<od.length;i+=4,pix++){
    const x=pix%w,y=(pix/w)|0,ra=rd[i+3]>8,pa=pd[i+3]>8;
    if(ra&&!maskHasAlphaNear(pd,w,h,x,y,tolPx)){od[i]=rcCol[0];od[i+1]=rcCol[1];od[i+2]=rcCol[2];od[i+3]=255;}
    else if(pa&&!maskHasAlphaNear(rd,w,h,x,y,tolPx)){od[i]=pcCol[0];od[i+1]=pcCol[1];od[i+2]=pcCol[2];od[i+3]=255;}
  }
  oc.setTransform(1,0,0,1,0,0);oc.clearRect(0,0,w,h);oc.putImageData(oData,0,0);ctx.drawImage(out,0,0);
}
function maskHasAlphaNear(data,w,h,x,y,r=0){
  for(let yy=Math.max(0,y-r);yy<=Math.min(h-1,y+r);yy++)for(let xx=Math.max(0,x-r);xx<=Math.min(w-1,x+r);xx++)if(data[(yy*w+xx)*4+3]>8)return true;
  return false;
}
function hexToByteColor(hex){const h=String(hex||'#ff0000').replace('#','');const n=parseInt(h.length===3?h.split('').map(c=>c+c).join(''):h,16);return [(n>>16)&255,(n>>8)&255,n&255]}

function printColorStyle(colors){if(colors==='wb')return {pageBg:'#000',pageFg:'#fff',canvasBg:'#000',mono:true,monoColor:'#fff'};if(colors==='screen-white')return {pageBg:'#fff',pageFg:'#000',canvasBg:'#fff',mono:false};if(colors==='screen-black')return {pageBg:'#000',pageFg:'#fff',canvasBg:'#000',mono:false};return {pageBg:'#fff',pageFg:'#000',canvasBg:'#fff',mono:true,monoColor:'#444'}}
function buildPrintImages(content,style){if(content==='screen')return [{title:`${project.projectId||'Deka Gerber Viewer'} - Screen`,data:canvas.toDataURL('image/png'),widthPx:canvas.width/devicePixelRatio,info:`Viewport, zoom ${Math.round(scale*100)}%`}];if(content==='current'){const l=layer(active)||project.layers[0];const r=renderObjectsToCanvas([l],{pxPerMm:10,bg:style.canvasBg,mono:style.mono,monoColor:style.monoColor,forceNormal:style.mono});return [{title:`${project.projectId} - ${l.name}`,data:r.data,widthMm:r.widthMm,heightMm:r.heightMm,info:`Current layer: ${l.name}`}]}if(content==='visible'){const layers=project.layers.filter(l=>l.visible);const r=renderObjectsToCanvas(layers,{pxPerMm:10,bg:style.canvasBg,mono:style.mono,monoColor:style.monoColor,forceNormal:style.mono});return [{title:`${project.projectId} - Visible Layers`,data:r.data,widthMm:r.widthMm,heightMm:r.heightMm,info:`Visible layers: ${layers.length}`}]}if(content==='all'){return project.layers.map(l=>{const r=renderObjectsToCanvas([l],{pxPerMm:10,bg:style.canvasBg,mono:style.mono,monoColor:style.monoColor,forceNormal:style.mono});return {title:`${project.projectId} - ${l.name}`,data:r.data,widthMm:r.widthMm,heightMm:r.heightMm,info:`Layer: ${l.name} (${l.kind})`}})}return buildPrintImages('screen',style)}
function openPrintDialog(){if(!ardenixRequireFeature('viewer.export','Yazdırma'))return false;if(!project){msg('Print için önce proje aç.');return false}qs('#printModal')?.classList.add('show');msg('Print seçenekleri açıldı.');return true}
function closePrintDialog(){qs('#printModal')?.classList.remove('show')}
function printViewport(){
  if(!ardenixRequireFeature('viewer.export','Yazdırma')){closePrintDialog();return false}
  if(!project){closePrintDialog();msg('Print için önce proje aç.');return false}
  const content=selectedRadio('printContent')||'screen',colors=selectedRadio('printColors')||'bw',scaleMode=selectedRadio('printScale')||'fit',factor=Math.max(.05,Math.min(20,Number(qs('#printFactor')?.value)||1)),style=printColorStyle(colors),images=buildPrintImages(content,style);
  const addHeader=!!qs('#printHeader')?.checked,addLayerInfo=!!qs('#printLayerInfo')?.checked,addFullPath=!!qs('#printFullPath')?.checked,addFrame=!!qs('#printFrame')?.checked;
  const printImageStyle=image=>{if(scaleMode!=='factor')return 'max-width:100%;max-height:calc(100vh - 34mm);width:auto;height:auto';const naturalMm=Number(image.widthMm)>0?Number(image.widthMm):Number(image.widthPx)>0?Number(image.widthPx)/96*25.4:180;return `max-width:none;width:${Math.max(1,naturalMm*factor).toFixed(2)}mm;height:auto`};
  const pages=images.map((image,index)=>`<section class="page ${addFrame?'framed':''}">${addHeader?`<header><b>${esc(image.title)}</b><span>${index+1} / ${images.length}</span></header>`:''}<div class="imageWrap"><img style="${printImageStyle(image)}" src="${image.data}" alt="${esc(image.title)}"></div>${addLayerInfo?`<footer>${esc(image.info||'')}</footer>`:''}${addFullPath?`<small>${esc(workspaceFileName||project.projectId||'Deka CAM Project')}</small>`:''}</section>`).join('');
  const html=`<!doctype html><html><head><meta charset="utf-8"><title>${esc(project.projectId||'Deka CAM Print')}</title><style>@page{size:auto;margin:12mm}*{box-sizing:border-box}body{margin:0;background:${style.pageBg};color:${style.pageFg};font:11pt Segoe UI,Arial,sans-serif}.page{min-height:calc(100vh - 24mm);page-break-after:always;break-after:page;display:flex;flex-direction:column;gap:4mm;padding:2mm}.page:last-child{page-break-after:auto}.page.framed{border:1px solid currentColor}.page header,.page footer{display:flex;justify-content:space-between;gap:8mm}.imageWrap{flex:1;display:flex;align-items:center;justify-content:center;overflow:hidden}.imageWrap img{object-fit:contain}small{opacity:.72;word-break:break-all}@media print{body{-webkit-print-color-adjust:exact;print-color-adjust:exact}}</style></head><body>${pages}</body></html>`;
  closePrintDialog();printHtmlInFrame(html,images.length);return true
}
function printHtmlInFrame(html,pageCount){let frame=qs('#hiddenPrintFrame');if(frame)frame.remove();frame=document.createElement('iframe');frame.id='hiddenPrintFrame';frame.style.position='fixed';frame.style.right='0';frame.style.bottom='0';frame.style.width='1px';frame.style.height='1px';frame.style.border='0';frame.style.opacity='0';let printed=false;const cleanup=()=>setTimeout(()=>{const f=qs('#hiddenPrintFrame');if(f)f.remove()},800);frame.onload=()=>{if(printed)return;printed=true;setTimeout(()=>{frame.contentWindow.onafterprint=cleanup;frame.contentWindow.focus();frame.contentWindow.print();msg(`Print dialog açıldı: ${pageCount} sayfa.`);setTimeout(cleanup,2500)},250)};document.body.appendChild(frame);const doc=frame.contentDocument||frame.contentWindow.document;doc.open();doc.write(html);doc.close()}
function showProperties(){if(!project){msg('Properties için önce proje aç.');return}alert(`Project: ${project.projectId}\nLayers: ${project.summary.layerCount}\nObjects: ${project.summary.objectCount}\nSize: ${project.summary.widthMm} x ${project.summary.heightMm} mm\nBounds source: ${project.summary.boundsSource||'-'}`)}
function allLayersVisible(){if(compareOverlaySession?.active){compareSetAll(true);msg('Compare: tüm role grupları ve alt katmanlar açıldı.');return}if(!project||project.layers.every(l=>l.visible))return;const snap=beginResponsiveBoardTransition();project.layers.forEach(l=>l.visible=true);layerStepIndex=-1;onlyActive=false;savedLayerVisibility=null;toolbarLayerFocus=null;active=project.layers[0]?.id;refreshVisibilityInteractionIndexes(project.layers);renderLayers();updateInspector();finishResponsiveBoardTransition(snap);msg('All layers visible.')}
function hideAllLayers(){
  if(compareOverlaySession?.active){compareSetAll(false);msg('Compare: bütün katmanlar kapatıldı.');return}
  if(!project||!project.layers.some(l=>l.visible))return;
  markViewerDocumentDirty('all layers hidden');
  project.layers.forEach(l=>{l.visible=false});
  onlyActive=false;savedLayerVisibility=null;layerStepIndex=-1;toolbarLayerFocus=null;
  refreshVisibilityInteractionIndexes(project.layers);renderLayers();updateInspector();
  // No pending/old board preview may be shown when the user explicitly hides everything.
  cancelProgressiveRefine();deferredBoardPreview=null;cancelZoomPreview();invalidateRenderCache();draw();
  msg('Tüm katmanlar kapatıldı.');
}
function toggleAllLayers(){if(!project)return;const anyHidden=project.layers.some(l=>!l.visible);if(anyHidden)allLayersVisible();else hideAllLayers()}
function showLayerOnly(index){if(!project||!project.layers.length)return;layerStepIndex=(index+project.layers.length)%project.layers.length;setOnlyActive(true,project.layers[layerStepIndex].id);msg(`Layer ${layerStepIndex+1}/${project.layers.length}: ${project.layers[layerStepIndex].name}`)}
function currentLayerIndex(){if(!project||!project.layers.length)return 0;if(layerStepIndex>=0)return layerStepIndex;const idx=project.layers.findIndex(l=>l.id===active);return idx>=0?idx:0}
function nextLayer(){if(!project)return;showLayerOnly(layerStepIndex<0?0:currentLayerIndex()+1)}
function previousLayer(){if(!project)return;showLayerOnly(layerStepIndex<0?project.layers.length-1:currentLayerIndex()-1)}
function updateLayerButtons(){const has=!!project&&!!project.layers?.length;const compare=!!compareOverlaySession?.active;const allVisible=compare?false:has&&project.layers.every(l=>l.visible);const allBtn=qs('#allLayersBtn'),toggleBtn=qs('#toggleLayersBtn'),nextBtn=qs('#nextLayerBtn'),prevBtn=qs('#prevLayerBtn');if(allBtn)allBtn.disabled=!has||(!compare&&allVisible);if(toggleBtn)toggleBtn.disabled=!has;if(nextBtn)nextBtn.disabled=!has;if(prevBtn)prevBtn.disabled=!has}
qs('#allLayersBtn').onclick=allLayersVisible;qs('#toggleLayersBtn').onclick=toggleAllLayers;qs('#nextLayerBtn').onclick=nextLayer;qs('#prevLayerBtn').onclick=previousLayer;
qsa('.dimBtn').forEach(b=>b.onclick=()=>{if(mode!=='measure')return;setMeasureKind(b.dataset.dim)});
addEventListener('click',e=>{if(!e.target.closest?.('#layerContext'))hideLayerContext()});
addEventListener('resize',hideLayerContext);
qs('#leftResize').onmousedown=e=>{resizingLeft=true;document.body.style.cursor='col-resize';e.preventDefault()};
qs('#rightResize').onmousedown=e=>{resizingRight=true;document.body.style.cursor='col-resize';e.preventDefault()};
addEventListener('mousemove',e=>{
  if(resizingLeft){const w=Math.max(230,Math.min(520,e.clientX));document.documentElement.style.setProperty('--leftW',`${w}px`);resize();return}
  if(resizingRight){const w=Math.max(270,Math.min(720,window.innerWidth-e.clientX));document.documentElement.style.setProperty('--rightW',`${w}px`);resize();return}
});
addEventListener('mouseup',()=>{if(resizingLeft||resizingRight){resizingLeft=false;resizingRight=false;document.body.style.cursor=''}});
function showAll(){allLayersVisible()}function soloKind(k){if(compareOverlaySession?.active){compareSoloKind(k);return}if(!project)return;const desired=project.layers.map(l=>layerRoleId(l)===k);if(project.layers.every((l,i)=>l.visible===desired[i]))return;const snap=beginResponsiveBoardTransition();project.layers.forEach((l,i)=>l.visible=desired[i]);const first=project.layers.find(l=>l.visible);if(first)active=first.id;layerStepIndex=-1;refreshVisibilityInteractionIndexes(project.layers);renderLayers();updateInspector();finishResponsiveBoardTransition(snap)}function msg(t){qs('#msg').textContent=t}function esc(s){return String(s??'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[m]))}
window.Ardenix2D={version:()=>APP_VERSION,userOrigin:userOriginState,setUserOrigin:p=>{if(project)setUserOrigin(p);},project:()=>project,documentKind:()=>viewerDocumentKind(),workspace:()=>activeWorkspace,renderProfile:()=>activeDocument?.renderProfile||'pcb',visibleLayers:()=>project?visibleLayersForDraw():[],drawObjTo,objBounds,hexToRgba,msg,esc,markDirty:markViewerDocumentDirty};
updateLayerButtons();
updateDimensionButtons();
updateWorkspacePanel();
updateHoverButton();
updateWebGLButton();
assertBackend().then(()=>msg('Backend connected')).catch(()=>msg('Backend offline - py server.py çalıştır'));


/* V9.6.85 baseline - Stencil true workflow, GBX preview routing and origin alignment */
function stencilSideName(slot){return slot==='stencil'?'stencil':'stencil-pcb'}
function renderComparePreviews(){
  qsa('.comparePreviewCanvas').forEach(c=>{
    let p=null;
    const side=c.dataset.side;
    if(side==='reference')p=compareReferenceProject;
    else if(side==='panel')p=comparePanelProject;
    else if(side==='stencil-pcb')p=stencilPcbProject;
    else if(side==='stencil')p=stencilStencilProject;
    else p=project;
    drawComparePreviewCanvas(c,compareProjectLayer(p,c.dataset.layerId));
    bindComparePreviewZoom(c)
  });
}
function renderStencilMiniMapping(slot){
  const p=stencilProjectForSlot(slot),map=stencilMapForSlot(slot);if(!p)return '';
  const cand=stencilCandidateLayers(slot);
  const side=stencilSideName(slot);
  const rows=(cand.shown||[]).map(l=>{
    const mapped=map[l.id]||stencilDefaultMap(l,slot),isIgnored=mapped==='ignore',candidate=stencilIsPasteCandidate(l,slot);
    return `<tr class="${isIgnored?'mutedRow':''}"><td>${compareSideLayerInfo(l,slot==='stencil'?'panel':'reference')}<div class="stencilLayerTags">${candidate?'<span>Paste/SMD adayı</span>':''}${isIgnored?'<span>Yok sayıldı</span>':''}</div></td><td>${comparePreviewHtml(l,side)}</td><td><select onchange="stencilSetMapping('${escJs(l.id)}',this.value,'${slot}')">${stencilOptions(mapped)}</select><button type="button" class="miniIgnore" onclick="stencilIgnoreLayer('${escJs(l.id)}','${slot}')">Yok say</button></td></tr>`;
  }).join('');
  const note=!stencilShowAll&&cand.hidden>0?`<div class="stencilFilterNote"><b>${cand.shown.length}</b> aday gösteriliyor, ${cand.hidden} katman gizlendi. <button type="button" onclick="stencilToggleShowAll()">Tüm katmanları göster</button></div>`:`<div class="stencilFilterNote"><b>${cand.total}</b> katman listeleniyor. <button type="button" onclick="stencilToggleShowAll()">Sadece paste/SMD adayları</button></div>`;
  const warn=cand.strictCount?'' : '<div class="stencilWarn">Paste/SMD isimli net katman bulunamadı. Geçici olarak Top/Bottom adaylar gösteriliyor; doğru paste katmanını elle Top Paste veya Bottom Paste yapabilirsin.</div>';
  return `${note}${warn}<table class="compareTable stencilMapTable compact"><thead><tr><th>Layer</th><th>Preview</th><th>Map As</th></tr></thead><tbody>${rows||'<tr><td colspan="3">Gösterilecek katman yok.</td></tr>'}</tbody></table>`;
}

function stencilProfileNumber(v){const x=Number(v);return Number.isFinite(x)&&x>0?x:null}
function stencilProfileSourceLabel(src){return {'user':'Kullanıcı girişi','filename':'Dosya adından tahmin','gbx':'GBX dış geometrisi','not-entered':'Girilmedi'}[src]||src||'Girilmedi'}
function stencilSelectedRawLayer(slot='stencil'){const p=stencilProjectForSlot(slot);if(!p)return null;return stencilFindRoleLayer(p,stencilPasteRole,slot)||stencilFindRoleLayer(p,'top_paste',slot)||stencilFindRoleLayer(p,'bottom_paste',slot)||p.layers?.[0]||null}
function stencilDetectThicknessFromName(name=''){const m=String(name).match(/(?:^|[_\-])(50|60|70|80|90|100|110|120|125|130|140|150|160|180|200|250)(?:\s*(?:um|µm|micron))?(?=\D|$)/i);return m?Number(m[1]):null}
function stencilOuterGeometryBounds(layer){const pts=[];for(const o of layer?.objects||[]){if(o?.type==='line'&&Number.isFinite(Number(o.x1))&&Number.isFinite(Number(o.y1))&&Number.isFinite(Number(o.x2))&&Number.isFinite(Number(o.y2))){pts.push({x:Number(o.x1),y:Number(o.y1)},{x:Number(o.x2),y:Number(o.y2)})}else if(o?.type==='poly'&&Array.isArray(o.pts))for(const q of o.pts)if(Number.isFinite(Number(q.x))&&Number.isFinite(Number(q.y)))pts.push({x:Number(q.x),y:Number(q.y)})}if(pts.length>=4){const xs=pts.map(q=>q.x),ys=pts.map(q=>q.y),b={minX:Math.min(...xs),minY:Math.min(...ys),maxX:Math.max(...xs),maxY:Math.max(...ys)},lb=layerBounds(layer),bw=b.maxX-b.minX,bh=b.maxY-b.minY,lw=lb?lb.maxX-lb.minX:0,lh=lb?lb.maxY-lb.minY:0;if(bw>0&&bh>0&&(!lb||(bw>=lw*.65&&bh>=lh*.65)))return b}return layerBounds(layer)}
function stencilDetectEngineeringProfile(force=false){const l=stencilSelectedRawLayer('stencil');if(!l)return stencilEngineeringProfile;const b=stencilOuterGeometryBounds(l);if(b){const w=Math.max(0,b.maxX-b.minX),h=Math.max(0,b.maxY-b.minY);stencilEngineeringProfile.detectedFrameWidthMm=Number(w.toFixed(3));stencilEngineeringProfile.detectedFrameHeightMm=Number(h.toFixed(3));if(force||!stencilProfileNumber(stencilEngineeringProfile.frameWidthMm)){stencilEngineeringProfile.frameWidthMm=stencilEngineeringProfile.detectedFrameWidthMm;stencilEngineeringProfile.frameSource='gbx'}if(force||!stencilProfileNumber(stencilEngineeringProfile.frameHeightMm)){stencilEngineeringProfile.frameHeightMm=stencilEngineeringProfile.detectedFrameHeightMm;stencilEngineeringProfile.frameSource='gbx'}}const guessed=stencilDetectThicknessFromName(l.name||stencilStencilProject?.projectId||'');if(guessed&&(force||!stencilProfileNumber(stencilEngineeringProfile.thicknessUm))){stencilEngineeringProfile.thicknessUm=guessed;stencilEngineeringProfile.thicknessSource='filename'}return stencilEngineeringProfile}
function stencilUpdateEngineeringField(field,value){if(field==='thicknessUm'){stencilEngineeringProfile.thicknessUm=stencilProfileNumber(value);stencilEngineeringProfile.thicknessSource=stencilEngineeringProfile.thicknessUm?'user':'not-entered'}else if(field==='frameWidthMm'||field==='frameHeightMm'){stencilEngineeringProfile[field]=stencilProfileNumber(value);stencilEngineeringProfile.frameSource=(stencilEngineeringProfile.frameWidthMm||stencilEngineeringProfile.frameHeightMm)?'user':'not-entered'}else if(field==='verified'){stencilEngineeringProfile.verified=!!value}if(compareOverlaySession?.kind==='stencil'){compareDiffDirty=true;compareOverlaySession.diffAnalyzed=false;compareOverlaySession.stencilApertureMetrics=null}window.ArdenixCompareSessions?.invalidateAnalysis?.('stencil','Elek teknik bilgileri değişti; aperture analizi yeniden çalıştırılmalı.');if(window.ArdenixCompareSessions?.mark)window.ArdenixCompareSessions.mark('stencil');renderStencilComparePanelToModal();msg('Elek teknik bilgileri güncellendi. Analiz yeniden çalıştırıldığında yorumlar bu verilere göre üretilecek.')}
function stencilUseDetectedFrame(){stencilDetectEngineeringProfile(true);stencilEngineeringProfile.frameSource='gbx';renderStencilComparePanelToModal();msg('GBX dış geometrisi elek çerçeve ölçüsü olarak uygulandı.')}
function stencilEngineeringCard(){if(!stencilStencilProject)return '';stencilDetectEngineeringProfile(false);const p=stencilEngineeringProfile,detW=stencilProfileNumber(p.detectedFrameWidthMm),detH=stencilProfileNumber(p.detectedFrameHeightMm);return `<section class="stencilEngineeringCard"><div class="stencilEngineeringHead"><div><small>STENCIL ENGINEERING PROFILE</small><h3>Elek Teknik Bilgileri</h3></div><span>${p.verified?'Doğrulandı':'Veri kadar yorum'}</span></div><p>Yalnızca girilen veya GBX'ten algılanan değerler mühendislik yorumuna dahil edilir. Boş alanlar varsayılmaz.</p><div class="stencilEngineeringGrid"><label>Elek kalınlığı <span>µm</span><input type="number" min="20" max="1000" step="5" value="${p.thicknessUm??''}" placeholder="Örn. 120" onchange="stencilUpdateEngineeringField('thicknessUm',this.value)"><em>${stencilProfileSourceLabel(p.thicknessSource)}</em></label><label>Çerçeve genişliği <span>mm</span><input type="number" min="1" step="0.001" value="${p.frameWidthMm??''}" placeholder="GBX'ten algılanır" onchange="stencilUpdateEngineeringField('frameWidthMm',this.value)"><em>${stencilProfileSourceLabel(p.frameSource)}</em></label><label>Çerçeve yüksekliği <span>mm</span><input type="number" min="1" step="0.001" value="${p.frameHeightMm??''}" placeholder="GBX'ten algılanır" onchange="stencilUpdateEngineeringField('frameHeightMm',this.value)"><em>${stencilProfileSourceLabel(p.frameSource)}</em></label></div><div class="stencilDetectedFrame"><div><b>GBX algılanan dış geometri</b><span>${detW&&detH?`${detW.toFixed(3)} × ${detH.toFixed(3)} mm`:'Algılanamadı'}</span></div><button type="button" onclick="stencilUseDetectedFrame()">GBX değerini kullan</button></div><label class="stencilVerify"><input type="checkbox" ${p.verified?'checked':''} onchange="stencilUpdateEngineeringField('verified',this.checked)"> Bu teknik bilgiler kullanıcı tarafından doğrulandı</label></section>`}
function stencilCaptureSlot(slot,render=true){
  if(!project){msg('Stencil slotu için önce Gerber yükle.');return}
  const cloned=cloneCompareProject(project);const map={};for(const l of cloned.layers||[])map[l.id]=stencilDefaultMap(l,slot);
  if(slot==='stencil'){
    stencilStencilProject=cloned;stencilStencilMapping=map;stencilOrigins.stencil=null;stencilStep='stencil';
    stencilEngineeringProfile={thicknessUm:null,thicknessSource:'not-entered',frameWidthMm:null,frameHeightMm:null,frameSource:'not-entered',detectedFrameWidthMm:null,detectedFrameHeightMm:null,detectedFrameSource:'GBX dış geometrisi',minAreaRatio:0.66,maxAcceptedReductionPct:25,verified:false};
    stencilDetectEngineeringProfile(false);
  }else{stencilPcbProject=cloned;stencilPcbMapping=map;stencilOrigins.pcb=null;stencilStep='pcb'}
  if(render)openStencilComparePanel();
}
function stencilClearSlot(slot){
  if(slot==='stencil'){
    stencilStencilProject=null;stencilStencilMapping={};stencilOrigins.stencil=null;stencilStep='stencil';
    stencilEngineeringProfile={thicknessUm:null,thicknessSource:'not-entered',frameWidthMm:null,frameHeightMm:null,frameSource:'not-entered',detectedFrameWidthMm:null,detectedFrameHeightMm:null,detectedFrameSource:'GBX dış geometrisi',minAreaRatio:0.66,maxAcceptedReductionPct:25,verified:false};
  }else{stencilPcbProject=null;stencilPcbMapping={};stencilOrigins.pcb=null;stencilStep='pcb'}
  renderStencilComparePanelToModal();msg(`${stencilSlotLabel(slot)} temizlendi.`)
}
function stencilSelectedLayer(slot){
  const p=stencilProjectForSlot(slot);if(!p)return null;
  return stencilFindRoleLayer(p,stencilPasteRole,slot)||stencilFindRoleLayer(p,'top_paste',slot)||stencilFindRoleLayer(p,'bottom_paste',slot);
}
function compareCancelOriginPick(){
  const wasStencil=compareOriginMode==='stencil-pcb'||compareOriginMode==='stencil-stencil';
  compareOriginMode=null;compareOriginHover=null;hideOriginCursorReticle();canvas.style.cursor='default';updateCompareOriginGuide();wasStencil?openStencilComparePanel():openComparePanel();
}
function drawCompareOriginMarkers(){
  const pts=[];
  if(compareOriginMode==='reference'&&compareOrigins.reference)pts.push({p:compareOrigins.reference,label:'Single Origin',c:'#38bdf8'});
  if(compareOriginMode==='panel'&&compareOrigins.panel)pts.push({p:compareOrigins.panel,label:'Panel Target',c:'#f97316'});
  if(compareOriginMode==='stencil-pcb'&&stencilOrigins.pcb)pts.push({p:stencilOrigins.pcb,label:'PCB Origin',c:'#38bdf8'});
  if(compareOriginMode==='stencil-stencil'&&stencilOrigins.stencil)pts.push({p:stencilOrigins.stencil,label:'Stencil Origin',c:'#a78bfa'});
  if(compareOverlaySession?.active){if(compareOrigins.reference)pts.push({p:{x:compareOrigins.reference.x+compareOverlaySession.dx,y:compareOrigins.reference.y+compareOverlaySession.dy},label:compareOverlaySession.kind==='stencil'?'PCB paste':'Single moved',c:'#38bdf8'});if(compareOrigins.panel)pts.push({p:compareOrigins.panel,label:compareOverlaySession.kind==='stencil'?'Stencil target':'Panel target',c:'#f97316'})}
  ctx.save();ctx.setTransform(1,0,0,1,0,0);ctx.font=`${12*devicePixelRatio}px Segoe UI,Arial`;ctx.lineWidth=2*devicePixelRatio;
  if(compareOriginMode&&compareOriginHover){const x=tx(compareOriginHover.x),y=ty(compareOriginHover.y),r=(compareOriginHover.snap?10:7)*devicePixelRatio;ctx.strokeStyle=compareOriginHover.snap?'#facc15':'rgba(250,204,21,.55)';ctx.fillStyle='rgba(250,204,21,.18)';ctx.setLineDash([5*devicePixelRatio,4*devicePixelRatio]);ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.stroke();ctx.setLineDash([]);ctx.beginPath();ctx.moveTo(x-r*1.7,y);ctx.lineTo(x+r*1.7,y);ctx.moveTo(x,y-r*1.7);ctx.lineTo(x,y+r*1.7);ctx.stroke();ctx.fillText(compareOriginHover.snap?'Snap center':'Free point',x+12*devicePixelRatio,y-12*devicePixelRatio)}
  for(const it of pts){const x=tx(it.p.x),y=ty(it.p.y),r=7*devicePixelRatio;ctx.strokeStyle=it.c;ctx.fillStyle=it.c;ctx.setLineDash([]);ctx.beginPath();ctx.moveTo(x-r*1.6,y);ctx.lineTo(x+r*1.6,y);ctx.moveTo(x,y-r*1.6);ctx.lineTo(x,y+r*1.6);ctx.stroke();ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.stroke();ctx.globalAlpha=.92;ctx.fillText(it.label,x+10*devicePixelRatio,y-10*devicePixelRatio);ctx.globalAlpha=1}
  ctx.restore();
}
function ellipseAsPoly(o,n=32){const pts=[];for(let i=0;i<n;i++){const a=i/n*Math.PI*2;pts.push({x:o.x+Math.cos(a)*(o.w||0)/2,y:o.y+Math.sin(a)*(o.h||0)/2});}return pts;}


/* V9.6.85 baseline - Stencil orientation moved after large-canvas origin checks + live preview */
function stencilRefreshLiveOverlayIfNeeded(){
  if(compareOverlaySession?.active&&compareOverlaySession.kind==='stencil'&&stencilOrigins.pcb&&stencilOrigins.stencil){
    stencilApplyOverlay();
  }
}

/* V9.6.85 baseline - Stencil orientation BEFORE stencil origin.
   Flow: PCB paste -> Stencil/GBX -> PCB origin -> orient stencil on big canvas -> stencil origin -> overlay. */
function stencilStepOrderV9612(){return ['pcb','stencil','pcb-origin','stencil-orient','stencil-origin','overlay']}
function stencilStepPct(){
  if(stencilStep==='overlay')return 98;
  if(stencilStep==='stencil-origin')return stencilOrigins.stencil?90:82;
  if(stencilStep==='stencil-orient')return 72;
  if(stencilStep==='pcb-origin')return stencilOrigins.pcb?60:50;
  if(stencilStep==='stencil')return stencilStencilProject?40:30;
  return stencilPcbProject?22:10;
}
function stencilStepDone(id){
  if(id==='pcb')return !!stencilPcbProject;
  if(id==='stencil')return !!stencilStencilProject;
  if(id==='pcb-origin')return !!stencilOrigins.pcb;
  if(id==='stencil-orient')return !!(stencilPcbProject&&stencilStencilProject);
  if(id==='stencil-origin')return !!stencilOrigins.stencil;
  if(id==='overlay')return !!(stencilOrigins.pcb&&stencilOrigins.stencil);
  return false;
}
function stencilSetStep(step){
  if(step==='stencil'&&!stencilPcbProject){msg('Önce PCB Gerber / paste kaynağını yükle.');return}
  if(['pcb-origin','stencil-orient','stencil-origin','overlay'].includes(step)&&!(stencilPcbProject&&stencilStencilProject)){msg('Önce PCB ve Stencil slotlarını yükle.');return}
  if(['stencil-orient','stencil-origin','overlay'].includes(step)&&!stencilOrigins.pcb){msg('Önce PCB paste origin noktasını büyük ekranda seç.');return}
  if(step==='overlay'&&!stencilOrigins.stencil){msg('Overlay öncesi stencil datasını mirror/rotate sonrası büyük ekranda seç.');return}
  stencilStep=step;renderStencilComparePanelToModal();
}
function stencilNext(){
  if(stencilStep==='pcb'){
    if(!stencilPcbProject){msg('Önce PCB Gerber / paste kaynağı yükle.');return}
    stencilStep='stencil';
  }else if(stencilStep==='stencil'){
    if(!stencilStencilProject){msg('Stencil / elek Gerber dosyasını yükle. GBX uzantısı Gerber olarak kabul edilir.');return}
    stencilStep='pcb-origin';
  }else if(stencilStep==='pcb-origin'){
    if(!stencilOrigins.pcb){stencilBeginOriginPick('pcb');return}
    stencilStep='stencil-orient';
  }else if(stencilStep==='stencil-orient'){
    stencilStep='stencil-origin';
  }else if(stencilStep==='stencil-origin'){
    if(!stencilOrigins.stencil){stencilBeginOriginPick('stencil');return}
    stencilStep='overlay';
  }else{
    stencilApplyOverlay();return;
  }
  renderStencilComparePanelToModal();
}
function stencilBack(){
  const order=stencilStepOrderV9612();
  const i=order.indexOf(stencilStep);
  stencilStep=order[Math.max(0,i-1)];
  renderStencilComparePanelToModal();
}
function stencilStepRail(){
  const pct=stencilStepPct();
  const steps=[['pcb','1 PCB Paste'],['stencil','2 Stencil / Elek'],['pcb-origin','3 PCB Origin'],['stencil-orient','4 Elek Yön'],['stencil-origin','5 Elek Origin'],['overlay','6 Overlay']];
  const text={pcb:'PCB üzerindeki Top/Bottom Paste katmanını seç',stencil:'Stencil/elek Gerber veya GBX dosyasını yükle','pcb-origin':'Ana PCB paste datasında referans origin seç','stencil-orient':'Stencil datasını büyük ekranda mirror/rotate ederek doğru yöne getir','stencil-origin':'Yön verilmiş stencil üzerinde aynı origin noktasını seç',overlay:'Overlay ve fark motorunu aç'}[stencilStep]||'Stencil Compare';
  return `<div class="stencilWizard"><div class="compareProgress"><div style="width:${pct}%"></div></div><div class="compareProgressText"><b>${pct}%</b><span>${text}</span></div><div class="compareStepRail stencilStepRail">${steps.map(([id,t])=>`<button class="${stencilStep===id?'active':''} ${stencilStepDone(id)?'done':''}" onclick="stencilSetStep('${id}')">${t}</button>`).join('')}</div></div>`;
}
function stencilOrientationCenter(layer){
  const b=layerBounds(layer)||layer?.bounds;
  if(!b)return {x:0,y:0};
  return {x:(b.minX+b.maxX)/2,y:(b.minY+b.maxY)/2};
}
function stencilOrientPoint(p,center=stencilOrientationCenter(stencilSelectedLayer('stencil'))){
  let x=p.x-center.x,y=p.y-center.y;
  if(stencilOrientation.mirrorX)x=-x;
  if(stencilOrientation.mirrorY)y=-y;
  const r=(Number(stencilOrientation.rotate)||0)*Math.PI/180,c=Math.cos(r),s=Math.sin(r);
  return {x:center.x+x*c-y*s,y:center.y+x*s+y*c};
}
function stencilDisplayProjectForOrigin(slot){
  const p=stencilProjectForSlot(slot),l=stencilSelectedLayer(slot);if(!p)return;
  if(slot==='stencil'){
    const oriented=stencilOrientedLayerForPreview();
    if(oriented){
      project=cloneSingleLayerProject(stencilStencilProject,oriented,'STENCIL_ORIENTED_PREVIEW');
      active=project.layers?.[0]?.id||null;
    }else{project=p;active=l?.id||p.layers?.[0]?.id||null;}
  }else{
    project=p;active=l?.id||p.layers?.[0]?.id||null;for(const layer of p.layers||[])layer.visible=!l||layer.id===l.id;
  }
  compareOverlaySession=null;layerStepIndex=-1;toolbarLayerFocus=null;onlyActive=false;savedLayerVisibility=null;invalidateAllRenderCaches();buildSnapGrid();cacheObjectBounds();buildSpatialIndex();fit();renderLayers();updateSummary();draw();
}
function renderStencilOriginStep(slot){
  const isPcb=slot==='pcb',p=stencilProjectForSlot(slot),pt=isPcb?stencilOrigins.pcb:stencilOrigins.stencil,l=stencilSelectedLayer(slot);
  return `<div class="compareOriginStep"><div class="compareOriginCopy"><h3>${isPcb?'PCB Paste origin seçimi':'Stencil / Elek origin seçimi'}</h3><p>${isPcb?'Ana PCB Gerber paste datası büyük canvas üzerinde açılacak. Referans alınacak paste apertür/pad merkezine tıkla.':'Stencil origin artık mirror/rotate sonrası seçilir. Bu yüzden ekranda gördüğün yön, overlay sırasında kullanılacak gerçek yöndür.'}</p><div class="compareOriginPickRow"><div class="compareOriginCoord"><b>${isPcb?'PCB Origin':'Stencil Origin'}</b><span>${compareOriginText(pt)}</span><em>${l?esc(l.name):'Paste layer seçilmedi'}${!isPcb?' · '+stencilOrientationLabel():''}</em></div><button class="primary originPickBtn" ${p?'':'disabled'} onclick="stencilBeginOriginPick('${slot}')">Origin Seç</button></div></div></div>`;
}
function stencilOrientationBody(){
  const topActive=stencilPasteRole==='top_paste',bottomActive=stencilPasteRole==='bottom_paste';
  return `<div class="stencilOrientation v9612"><h3>Stencil yönünü origin'den önce ayarla</h3>${stencilRoleSummary()}<div class="stencilOriginChecklist"><div><b>PCB Origin</b><span>${compareOriginText(stencilOrigins.pcb)}</span></div><div><b>Stencil Origin</b><span>${stencilOrigins.stencil?'Yön değiştiyse tekrar seçilmeli':'Henüz seçilmedi'}</span></div></div><p class="stencilExplain">Önce elek datasını büyük ekranda mirror/rotate ile doğru yöne getir. Sonra origin seç. Böylece mirror veya rotate sonrası origin kayması yaşanmaz.</p><div class="stencilPasteSelector"><button class="${topActive?'active':''}" onclick="stencilSetPasteRole('top_paste')">Top Paste</button><button class="${bottomActive?'active':''}" onclick="stencilSetPasteRole('bottom_paste')">Bottom Paste</button></div><div class="oriBtns"><button class="btn" onclick="stencilResetOrientation()">No Mirror / 0°</button><button class="btn ${stencilOrientation.mirrorX?'active':''}" title="Mirror X: Sol ↔ Sağ" onclick="stencilSetOrientation('mirrorX')">Mirror X</button><button class="btn ${stencilOrientation.mirrorY?'active':''}" title="Mirror Y: Üst ↔ Alt" onclick="stencilSetOrientation('mirrorY')">Mirror Y</button><button class="btn ${stencilOrientation.rotate===90?'active':''}" onclick="stencilSetRotation(90)">Rotate 90°</button><button class="btn ${stencilOrientation.rotate===180?'active':''}" onclick="stencilSetRotation(180)">Rotate 180°</button><button class="btn ${stencilOrientation.rotate===270?'active':''}" onclick="stencilSetRotation(270)">Rotate 270°</button><button class="btn" onclick="stencilAutoFit()">Auto Fit</button></div><div class="stencilHint"><b>Seçili:</b> ${kindLabel(stencilPasteRole)} · ${stencilOrientationLabel()}<br>Bottom elek datasında mirror veya 180° rotate gerekebilir. Büyük ekranda stencil tek başına doğru yönde görünüyorsa Next ile origin seç.</div><div class="stencilPreviewActions"><button class="btn" onclick="stencilShowOrientedStencilOnCanvas()">Yönü Büyük Ekranda Göster</button><button class="primary" onclick="stencilSetStep('stencil-origin')">Origin Seçimine Geç</button></div></div>`;
}
function renderStencilReview(){
  const pcb=stencilSelectedLayer('pcb'),st=stencilSelectedLayer('stencil');
  return `<div class="compareReview"><h3>Stencil overlay hazırlığı</h3><div class="compareSummary"><div class="compareStat"><b>${pcb?esc(pcb.name):'-'}</b>PCB paste</div><div class="compareStat"><b>${st?esc(st.name):'-'}</b>Stencil</div><div class="compareStat"><b>${kindLabel(stencilPasteRole)}</b>Rol</div><div class="compareStat"><b>${stencilOrientationLabel()}</b>Yön</div></div><p>Stencil origin, mirror/rotate uygulanmış görüntü üzerinden seçildi. Ana ekranda PCB paste kırmızı, stencil/elek yeşil, ortak açıklık turuncu olarak açılacak.</p></div>`;
}
function renderStencilComparePanel(){
  const step=stencilStep||'pcb';
  let body='';
  if(step==='pcb')body=stencilSlotCard('pcb');
  else if(step==='stencil')body=stencilSlotCard('stencil');
  else if(step==='pcb-origin')body=renderStencilOriginStep('pcb');
  else if(step==='stencil-orient')body=stencilOrientationBody();
  else if(step==='stencil-origin')body=renderStencilOriginStep('stencil');
  else body=renderStencilReview();
  const nextText=step==='overlay'?'Karşılaştırmayı Aç':step==='stencil-orient'?'Origin Seçimine Geç':'Next';
  return `<div class="stencilShell wizardMode"><div class="compareFlowNote"><b>Akış:</b> PCB paste → Stencil/GBX → PCB origin → <b>Stencil yönünü ayarla</b> → yön verilmiş stencil üzerinde origin seç → overlay/fark motoru.</div>${stencilStepRail()}<div class="stencilWizardBody">${body}</div><div class="compareNav stencilNav"><button class="btn" onclick="closeComparePanel()">Close</button>${step!=='pcb'?'<button class="btn" onclick="stencilBack()">Back</button>':''}<button class="primary" onclick="stencilNext()">${nextText}</button></div></div>`;
}
function compareFinishOriginPick(){
  if(compareOriginMode==='reference'){
    if(!compareOrigins.reference){msg('Single origin için önce canvas üzerinde nokta seç.');return}
    compareOriginMode=null;compareOriginHover=null;canvas.style.cursor='default';updateCompareOriginGuide();compareStep='panel-origin';openComparePanel();
  }else if(compareOriginMode==='panel'){
    if(!compareOrigins.panel){msg('Panel target için önce canvas üzerinde nokta seç.');return}
    compareOriginMode=null;compareOriginHover=null;canvas.style.cursor='default';updateCompareOriginGuide();compareStep='review';openComparePanel();
  }else if(compareOriginMode==='stencil-pcb'){
    if(!stencilOrigins.pcb){msg('PCB paste origin için önce canvas üzerinde nokta seç.');return}
    compareOriginMode=null;compareOriginHover=null;canvas.style.cursor='default';updateCompareOriginGuide();stencilStep='stencil-orient';openStencilComparePanel();
  }else if(compareOriginMode==='stencil-stencil'){
    if(!stencilOrigins.stencil){msg('Stencil origin için önce canvas üzerinde nokta seç.');return}
    compareOriginMode=null;compareOriginHover=null;canvas.style.cursor='default';updateCompareOriginGuide();stencilStep='overlay';openStencilComparePanel();
  }
  draw();
}
function transformPointByStencil(p,origin,target){
  // origin is selected on the already oriented stencil preview. Transform original geometry to that oriented space, then align origin to target.
  const q=stencilOrientPoint(p,stencilOrientationCenter(stencilSelectedLayer('stencil')));
  return {x:target.x+(q.x-origin.x),y:target.y+(q.y-origin.y)};
}
function stencilOrientationChangedV9612(){
  if(stencilOrigins.stencil){stencilOrigins.stencil=null;msg('Stencil orientation değişti. Stencil origin yeni yöne göre tekrar seçilmeli.');}
  if(compareOriginMode==='stencil-stencil')stencilDisplayProjectForOrigin('stencil');
  if(compareOverlaySession?.active&&compareOverlaySession.kind==='stencil'){
    compareOverlaySession=null;compareDiffItems=[];compareMarkedRole=null;syncRightPanelMode();renderLayers();draw();
  }
}

/* V9.6.85 baseline - Large canvas orientation toolbar for stencil data */
window.stencilOrientationPreviewActive=false;
function stencilShowOrientedStencilOnCanvas(){
  if(!(stencilStencilProject&&stencilSelectedLayer('stencil'))){msg('Önce stencil/elek layer seç.');return}
  closeComparePanel();compareOriginMode=null;compareOriginHover=null;canvas.style.cursor='default';window.stencilOrientationPreviewActive=true;stencilDisplayProjectForOrigin('stencil');stencilShowOrientationGuide();msg(`Stencil büyük ekranda gösterildi: ${stencilOrientationLabel()}. Yönü düzeltip Origin Seç ile devam et.`);
}
function stencilBeginOriginPick(slot){
  const p=stencilProjectForSlot(slot);if(!p){msg(`${stencilSlotLabel(slot)} yüklü değil.`);return}
  window.stencilOrientationPreviewActive=false;
  if(slot==='stencil'&&stencilStep!=='stencil-origin')stencilStep='stencil-origin';
  closeComparePanel();compareOriginHover=null;compareOriginMode=slot==='pcb'?'stencil-pcb':'stencil-stencil';stencilDisplayProjectForOrigin(slot);canvas.style.cursor='crosshair';updateCompareOriginGuide();draw();msg(slot==='pcb'?'PCB paste origin seç: büyük ekranda referans pad/apertür merkezine tıkla.':`Elek/stencil origin seç: ${stencilOrientationLabel()} uygulanmış görüntü üzerinde aynı apertür/pad merkezine tıkla.`);
}
function openStencilComparePanel(){
  window.stencilOrientationPreviewActive=false;
  const m=qs('#compareModal'),t=qs('#compareModalTitle'),i=qs('#compareIntro');
  if(m)m.dataset.mode='stencil';
  if(!stencilStep)stencilStep=stencilPcbProject?(stencilStencilProject?(stencilOrigins.pcb?(stencilOrigins.stencil?'overlay':'stencil-orient'):'pcb-origin'):'stencil'):'pcb';
  if(t)t.textContent='Stencil Compare Setup / Paste Mapping';
  if(i)i.innerHTML='<b>V9.8.17 Stencil fast-overlay workflow</b><br>PCB paste → Stencil/GBX → PCB origin → stencil mirror/rotate → stencil origin → overlay/diff.';
  renderStencilComparePanelToModal();m?.classList.add('show');updateCompareOriginGuide();updateWorkspaceModeLabel();msg('Stencil Compare workflow açıldı. Mirror/rotate artık stencil origin seçmeden önce yapılıyor.');
}
function stencilSetOrientation(kind){
  if(kind==='mirrorX')stencilOrientation.mirrorX=!stencilOrientation.mirrorX;
  if(kind==='mirrorY')stencilOrientation.mirrorY=!stencilOrientation.mirrorY;
  stencilOrientationChangedV9612();
  if(window.stencilOrientationPreviewActive){stencilDisplayProjectForOrigin('stencil');stencilShowOrientationGuide();}
  else renderStencilComparePanelToModal();
  msg(`Stencil orientation: ${stencilOrientationLabel()}`);
}
function stencilSetRotation(deg){
  stencilOrientation.rotate=Number(deg)||0;
  stencilOrientationChangedV9612();
  if(window.stencilOrientationPreviewActive){stencilDisplayProjectForOrigin('stencil');stencilShowOrientationGuide();}
  else renderStencilComparePanelToModal();
  msg(`Stencil rotation: ${stencilOrientation.rotate}°`);
}
function stencilResetOrientation(){
  stencilOrientation={mirrorX:false,mirrorY:false,rotate:0};
  stencilOrientationChangedV9612();
  if(window.stencilOrientationPreviewActive){stencilDisplayProjectForOrigin('stencil');stencilShowOrientationGuide();}
  else renderStencilComparePanelToModal();
  msg('Stencil orientation resetlendi. Stencil origin tekrar seçilmeli.');
}


/* V9.6.85 baseline - Stencil UI polish, correct workspace label and faster overlay opening */
function workspaceModeLabel(){
  if(compareOverlaySession?.active)return compareOverlaySession.kind==='stencil'?'Stencil Compare':'Gerber Compare';
  const m=qs('#compareModal');
  if(m?.classList.contains('show')&&m.dataset.mode==='stencil')return 'Stencil Compare';
  if(m?.classList.contains('show')&&m.dataset.mode==='gerber')return 'Gerber Compare';
  if(window.stencilOrientationPreviewActive||compareOriginMode==='stencil-pcb'||compareOriginMode==='stencil-stencil')return 'Stencil Compare';
  return 'CAM Workspace';
}
function stencilShowOrientationGuide(){
  const g=ensureCompareOriginGuide();
  g.innerHTML=`<div class="stencilGuideCopy"><b>Stencil Yön Kontrolü</b><span>Büyük ekranda yalnızca stencil/elek datası gösteriliyor. Yönü düzelt, sonra origin seç.</span><em>${kindLabel(stencilPasteRole)} · ${stencilOrientationLabel()}</em></div><div class="stencilGuideButtons"><button class="btn ${stencilOrientation.mirrorX?'active':''}" title="Mirror X: Sol ↔ Sağ" onclick="stencilSetOrientation('mirrorX')">Mirror X</button><button class="btn ${stencilOrientation.mirrorY?'active':''}" title="Mirror Y: Üst ↔ Alt" onclick="stencilSetOrientation('mirrorY')">Mirror Y</button><button class="btn ${stencilOrientation.rotate===90?'active':''}" onclick="stencilSetRotation(90)">90°</button><button class="btn ${stencilOrientation.rotate===180?'active':''}" onclick="stencilSetRotation(180)">180°</button><button class="btn ${stencilOrientation.rotate===270?'active':''}" onclick="stencilSetRotation(270)">270°</button><button class="btn" onclick="stencilResetOrientation()">Reset</button><button class="primary" onclick="window.stencilOrientationPreviewActive=false;stencilStep='stencil-origin';stencilBeginOriginPick('stencil')">Origin Seç</button></div>`;
  g.classList.add('show','stencilOrientationGuide');
  updateWorkspaceModeLabel();
}
function cloneSingleLayerProject(base,layer,projectId){
  const l={...layer,objects:Array.isArray(layer?.objects)?layer.objects:[],visible:true,opacity:1};
  const b=layerBounds(l)||base?.summary?.bounds||null;
  l.bounds=b;
  return {projectId,summary:{...(base?.summary||{}),layerCount:1,objectCount:l.objects.length,bounds:b,widthMm:b?Number((b.maxX-b.minX).toFixed(3)):0,heightMm:b?Number((b.maxY-b.minY).toFixed(3)):0,boundsSource:'stencil_selected_layer'},layers:[l]};
}
function stencilSwapAxes(){return Math.abs((Number(stencilOrientation.rotate)||0)%180)===90}
function stencilOrientObject(o,center){
  if(o.type==='line'){
    const a=stencilOrientPoint({x:o.x1,y:o.y1},center),b=stencilOrientPoint({x:o.x2,y:o.y2},center);
    return {...o,x1:a.x,y1:a.y,x2:b.x,y2:b.y,oriented:true};
  }
  if(o.type==='poly'&&o.pts?.length)return {...o,pts:o.pts.map(p=>stencilOrientPoint(p,center)),oriented:true};
  if(o.type==='rect'||o.type==='oval'){
    const c=stencilOrientPoint({x:o.x+(o.w||0)/2,y:o.y+(o.h||0)/2},center),swap=stencilSwapAxes(),w=swap?(o.h||0):(o.w||0),h=swap?(o.w||0):(o.h||0);
    return {...o,x:c.x-w/2,y:c.y-h/2,w,h,oriented:true};
  }
  if(o.type==='circle'||Number.isFinite(o.r)){
    const c=stencilOrientPoint({x:o.x,y:o.y},center);
    return {...o,x:c.x,y:c.y,oriented:true};
  }
  return {...o};
}
function stencilOrientedLayerForPreview(){
  const src=stencilSelectedLayer('stencil');
  if(!src)return null;
  const center=stencilOrientationCenter(src);
  const out={...src,objects:(src.objects||[]).map(o=>stencilOrientObject(o,center)),name:`${src.name} · ${stencilOrientationLabel()}`,color:COMPARE_PANEL_COLOR,visible:true,opacity:1};
  delete out.bounds;out.bounds=layerBounds(out);out.userData={...(src.userData||{}),orientationCenter:center,orientationLabel:stencilOrientationLabel()};
  return out;
}
function stencilTransformContext(layer,origin,target){
  const center=stencilOrientationCenter(layer),rad=(Number(stencilOrientation.rotate)||0)*Math.PI/180;
  return {center,origin,target,cos:Math.cos(rad),sin:Math.sin(rad),mirrorX:!!stencilOrientation.mirrorX,mirrorY:!!stencilOrientation.mirrorY,swap:stencilSwapAxes()};
}
function transformStencilPointFast(p,t){
  let x=p.x-t.center.x,y=p.y-t.center.y;if(t.mirrorX)x=-x;if(t.mirrorY)y=-y;
  const qx=t.center.x+x*t.cos-y*t.sin,qy=t.center.y+x*t.sin+y*t.cos;
  return {x:t.target.x+(qx-t.origin.x),y:t.target.y+(qy-t.origin.y)};
}
function transformStencilObject(o,t){
  if(o.type==='line'){const a=transformStencilPointFast({x:o.x1,y:o.y1},t),b=transformStencilPointFast({x:o.x2,y:o.y2},t);return {...o,x1:a.x,y1:a.y,x2:b.x,y2:b.y,transformed:true};}
  if(o.type==='poly'&&o.pts?.length)return {...o,pts:o.pts.map(p=>transformStencilPointFast(p,t)),transformed:true};
  if(o.type==='rect'||o.type==='oval'){const c=transformStencilPointFast({x:o.x+(o.w||0)/2,y:o.y+(o.h||0)/2},t),w=t.swap?(o.h||0):(o.w||0),h=t.swap?(o.w||0):(o.h||0);return {...o,x:c.x-w/2,y:c.y-h/2,w,h,transformed:true};}
  if(o.type==='circle'||Number.isFinite(o.r)){const c=transformStencilPointFast({x:o.x,y:o.y},t);return {...o,x:c.x,y:c.y,transformed:true};}
  return {...o};
}
function transformStencilLayer(layer,origin,target){
  const t=stencilTransformContext(layer,origin,target),objects=new Array((layer.objects||[]).length);
  for(let i=0;i<objects.length;i++)objects[i]=transformStencilObject(layer.objects[i],t);
  const l={...layer,objects,name:`${layer.name} · ${stencilOrientationLabel()} · transformed`,color:COMPARE_PANEL_COLOR,visible:true,opacity:1};
  delete l.bounds;l.bounds=layerBounds(l);l.userData={...(layer.userData||{}),transformCenter:t.center,orientationLabel:stencilOrientationLabel()};return l;
}
function renderCompareLayerGroups(){
  const el=qs('#layers'),roles=compareVisibleRoles(),mode=compareOverlaySession?.viewMode||'overlay',isStencil=compareOverlaySession?.kind==='stencil';
  const leftLabel=isStencil?'PCB Paste':'Tekli Kart',rightLabel=isStencil?'Stencil / Elek':'Üretici Paneli',title=isStencil?'Stencil Karşılaştırma':'Karşılaştırma Görünümü';
  qs('#layerCount').textContent=roles.length;
  qs('#layerSelect').innerHTML='<option value="">Karşılaştırma Katman Grupları</option>'+roles.map(r=>`<option value="${r}">${kindLabel(r)}</option>`).join('');
  const modeBtns=COMPARE_VIEW_MODES.map(m=>`<button class="${mode===m?'on':''}" onclick="compareSetViewMode('${m}')">${compareViewModeLabel(m)}</button>`).join('');
  const quick=isStencil
    ?`<div class="compareQuickActions compareQuickActionsStencil"><button onclick="compareSetAll(true)">Tümünü Aç</button><button onclick="compareSetAll(false)">Tümünü Kapat</button><button onclick="compareOnlySide('reference')">PCB Paste</button><button onclick="compareOnlySide('panel')">Stencil / Elek</button><button onclick="compareFitAnalysisRoi()">PCB ROI</button><button onclick="compareFitFullStencil()">Tüm Elek</button></div>`
    :`<div class="compareQuickActions compareQuickActionsCompact"><button onclick="compareSetAll(true)">Tümünü Aç</button><button onclick="compareSetAll(false)">Tümünü Kapat</button></div>`;
  const header=`<div class="compareLayerMode"><b>${title}</b><span>Aktif görünüm: <b>${compareViewModeLabel(mode)}</b>. Space ile görünüm değiştirebilirsin.</span><div class="compareViewActions">${modeBtns}</div>${quick}</div>`;
  el.innerHTML=header+roles.map(role=>{
    const ref=compareLayerForRole(role,'reference'),pan=compareLayerForRole(role,'panel'),rv=compareOverlaySession.roleVisibility[role]!==false,
      refOn=rv&&compareOverlaySession.refChild[role]!==false&&!!ref,panOn=rv&&compareOverlaySession.panelChild[role]!==false&&!!pan,
      refColor=compareChildColor(role,'reference'),panColor=compareChildColor(role,'panel');
    const countText=ref&&pan?'2 katman':ref||pan?'1 katman':'Eksik';
    return `<div class="compareLayerGroup ${rv?'on':''}"><div class="compareGroupHead" onclick="toggleCompareRole('${role}',${!rv})"><input type="checkbox" ${rv?'checked':''} onclick="event.stopPropagation();toggleCompareRole('${role}',this.checked)"><b>${esc(kindLabel(role))}</b><span>${countText}</span></div><div class="compareGroupChildren"><label class="compareChild ${refOn?'on':''}"><input type="checkbox" ${refOn?'checked':''} ${ref?'':'disabled'} onchange="toggleCompareChild('${role}','reference',this.checked)"><span class="sideDot ref" style="background:${esc(refColor)}"></span><div><b>${leftLabel}</b><em>${esc(ref?.name||'Katman yok')}</em></div><input class="compareColor" type="color" value="${esc(refColor)}" ${ref?'':'disabled'} onclick="event.stopPropagation()" onchange="setCompareChildColor('${role}','reference',this.value)"></label><label class="compareChild ${panOn?'on':''}"><input type="checkbox" ${panOn?'checked':''} ${pan?'':'disabled'} onchange="toggleCompareChild('${role}','panel',this.checked)"><span class="sideDot panel" style="background:${esc(panColor)}"></span><div><b>${rightLabel}</b><em>${esc(pan?.name||'Katman yok')}</em></div><input class="compareColor" type="color" value="${esc(panColor)}" ${pan?'':'disabled'} onclick="event.stopPropagation()" onchange="setCompareChildColor('${role}','panel',this.value)"></label></div></div>`;
  }).join('');
  syncToolbarControls();updateLayerButtons();updateWorkspaceModeLabel();
}
window.__stencilOverlayBusy=false;
function stencilApplyOverlay(){
  const pcb=stencilSelectedLayer('pcb'),st=stencilSelectedLayer('stencil');
  if(!(stencilPcbProject&&stencilStencilProject)){msg('Stencil Compare için PCB Gerber ve Stencil Gerber slotlarını yükle.');return}
  if(!pcb||!st){msg('Seçilen paste rolü için iki tarafta da layer mapping gerekli. Top/Bottom Paste olarak işaretle.');return}
  if(!stencilOrigins.pcb){stencilStep='pcb-origin';renderStencilComparePanelToModal();msg('Overlay için önce PCB origin gerekli.');return}
  if(!stencilOrigins.stencil){stencilStep='stencil-origin';renderStencilComparePanelToModal();msg('Overlay için stencil origin gerekli. Origin, mirror/rotate sonrası görüntü üzerinden seçilmeli.');return}
  if(window.__stencilOverlayBusy)return;window.__stencilOverlayBusy=true;closeComparePanel();
  showOverlay('Stencil overlay hazırlanıyor...',`${(pcb.objects?.length||0).toLocaleString('tr-TR')} PCB paste + ${(st.objects?.length||0).toLocaleString('tr-TR')} stencil objesi. Fark analizi daha sonra Tara ile çalışacak.`);
  requestAnimationFrame(()=>setTimeout(()=>{
    const totalStart=performance.now(),perf={};
    try{
      const role=stencilPasteRole,t0=performance.now();
      const pcbProj=cloneSingleLayerProject(stencilPcbProject,pcb,'PCB_PASTE');perf.projectPreparation=performance.now()-t0;
      const t1=performance.now(),stLayer=transformStencilLayer(st,stencilOrigins.stencil,stencilOrigins.pcb);perf.transform=performance.now()-t1;
      const t2=performance.now(),stProj=cloneSingleLayerProject(stencilStencilProject,stLayer,'STENCIL_TRANSFORMED');perf.layerModel=performance.now()-t2;
      compareReferenceProject=pcbProj;comparePanelProject=stProj;compareMapping={};comparePanelMapping={};compareMapping[pcbProj.layers[0].id]=role;comparePanelMapping[stProj.layers[0].id]=role;
      compareOrigins={reference:{...stencilOrigins.pcb},panel:{...stencilOrigins.pcb}};compareStep='review';
      const t3=performance.now();compareApplyOverlay({kind:'stencil',autoAnalyze:false,deferIndexes:true});perf.overlayPreparation=performance.now()-t3;
      if(compareOverlaySession){compareOverlaySession.roiSource=`Stencil Compare ROI · ${kindLabel(role)} · ${stencilOrientationLabel()} · orientation-before-origin`;compareOverlaySession.roiClipMode='bounds';}
      setStartupMode('stencil');updateWorkspaceModeLabel();perf.total=performance.now()-totalStart;window.__stencilPerf=perf;
      console.table({projectPreparationMs:Math.round(perf.projectPreparation),transformMs:Math.round(perf.transform),layerModelMs:Math.round(perf.layerModel),overlayPreparationMs:Math.round(perf.overlayPreparation),totalMs:Math.round(perf.total)});
      msg(`Stencil overlay hazır: ${Math.round(perf.total)} ms · transform ${Math.round(perf.transform)} ms. Ağır fark analizi sağdaki Tara butonuna ayrıldı.`);
    }catch(e){console.error(e);msg(`Stencil karşılaştırması açılamadı: ${e.message}`);openStencilComparePanel();}
    finally{window.__stencilOverlayBusy=false;hideOverlay();}
  },20));
}


/* V9.6.85 baseline — deterministic Gerber Compare reference-point workflow.
   The origin pages must be visible before the large-canvas picker opens.
   A canvas click confirms the point and returns to the next wizard page automatically. */
function renderCompareOriginStep(side){
  const isRef=side==='reference',p=isRef?compareReferenceProject:comparePanelProject,pt=isRef?compareOrigins.reference:compareOrigins.panel;
  const title=isRef?'Tekli Kart Referansı':'Panel Referansı';
  const copy=isRef
    ?'Önce bu adımı görüp aşağıdaki butona bas. Tekli kart büyük ekranda açılacak; aynı kartta kolay tanıyacağın bir pad veya delik merkezine bir kez tıkla.'
    :'Aşağıdaki butona bas. Üretici paneli büyük ekranda açılacak; tekli kartta seçtiğin noktanın panel üzerindeki karşılığına bir kez tıkla.';
  const button=isRef?'Tekli Referansı Büyük Ekranda Seç':'Panel Referansını Büyük Ekranda Seç';
  return `<div class="compareOriginStep compareOriginStepV9669"><div class="compareOriginCopy"><h3>${title}</h3><p>${copy}</p><div class="compareOriginInstruction"><b>Nasıl seçilir?</b><span>1. Butona bas.</span><span>2. Büyük ekranda pad/delik merkezine bir kez tıkla.</span><span>3. Sistem otomatik olarak sonraki adıma döner.</span></div><div class="compareOriginPickRow"><div class="compareOriginCoord"><b>${title}</b><span>${compareOriginText(pt)}</span></div><button class="primary originPickBtn" ${p?'':'disabled'} onclick="compareBeginOriginPick('${side}')">${button}</button></div></div></div>`;
}
function compareNext(){
  if(compareStep==='single'){
    if(!compareReferenceProject){msg('Önce Tekli Kart Gerber verisini yükle.');return}
    compareStep='panel';
  }else if(compareStep==='panel'){
    if(!comparePanelProject){msg('Önce Üretici Paneli Gerber verisini yükle.');return}
    compareStep='orientation';
  }else if(compareStep==='orientation'){
    compareStep='single-origin';
  }else if(compareStep==='single-origin'){
    if(!compareOrigins.reference){msg('Önce bu ekrandaki “Tekli Referansı Büyük Ekranda Seç” butonuna bas.');return}
    compareStep='panel-origin';
  }else if(compareStep==='panel-origin'){
    if(!compareOrigins.panel){msg('Önce bu ekrandaki “Panel Referansını Büyük Ekranda Seç” butonuna bas.');return}
    compareStep='review';
  }else if(compareStep==='review'){
    compareApplyOverlay();return;
  }
  renderComparePanel();
}
function compareBeginOriginPick(side){
  const p=side==='reference'?compareReferenceProject:comparePanelProject;
  if(!p){msg(`${compareSlotLabel(side)} yüklü değil.`);return}
  compareStep=side==='reference'?'single-origin':'panel-origin';
  closeComparePanel();compareOriginHover=null;compareOriginMode=side;
  compareDisplayProject(p,side==='reference'?'Tekli kart referansını seç: belirgin bir pad veya delik merkezine bir kez tıkla.':'Panel referansını seç: tekli kartta seçtiğin noktanın paneldeki karşılığına bir kez tıkla.');
  compareOriginMode=side;canvas.style.cursor='crosshair';updateCompareOriginGuide();draw();
}
function updateCompareOriginGuide(){
  const g=ensureCompareOriginGuide();
  if(!compareOriginMode){
    if(window.stencilOrientationPreviewActive){stencilShowOrientationGuide();return}
    g.classList.remove('show','stencilOrientationGuide');return;
  }
  const isStencilPcb=compareOriginMode==='stencil-pcb',isStencil=compareOriginMode==='stencil-stencil';
  let title='Panel Referansını Seç',copy='Tekli kartta seçtiğin noktanın panel üzerindeki karşılığına bir kez tıkla.',pt=compareOrigins.panel;
  if(compareOriginMode==='reference'){title='Tekli Kart Referansını Seç';copy='Belirgin bir pad veya delik merkezine bir kez tıkla. Seçimden sonra sihirbaza otomatik döneceksin.';pt=compareOrigins.reference;}
  else if(isStencilPcb){title='PCB Paste Origin Seç';copy='Ana PCB paste datasında referans aperture/pad merkezine tıkla.';pt=stencilOrigins.pcb;}
  else if(isStencil){title='Stencil Origin Seç';copy=`${stencilOrientationLabel()} uygulanmış stencil görüntüsünde aynı aperture/pad merkezine tıkla.`;pt=stencilOrigins.stencil;}
  const gerberPick=compareOriginMode==='reference'||compareOriginMode==='panel';
  g.innerHTML=`<div><b>${title}</b><span>${copy}</span><em>${compareOriginText(pt)}</em></div><button class="btn" onclick="compareCancelOriginPick()">Vazgeç</button>${gerberPick?'':`<button class="primary" ${pt?'':'disabled'} onclick="compareFinishOriginPick()">Next</button>`}`;
  g.classList.remove('stencilOrientationGuide');g.classList.add('show');
}
function compareCanvasPick(e){
  if(!compareOriginMode||e.button!==0)return false;
  const mode=compareOriginMode,p=compareOriginPickPoint(e);
  if(mode==='reference')compareOrigins.reference=p;
  else if(mode==='panel')compareOrigins.panel=p;
  else if(mode==='stencil-pcb')stencilOrigins.pcb=p;
  else if(mode==='stencil-stencil')stencilOrigins.stencil=p;
  compareOriginHover=p;updateCompareOriginGuide();draw();
  const label=mode==='reference'?'Tekli kart referansı':mode==='panel'?'Panel referansı':mode==='stencil-pcb'?'PCB paste origin':'Stencil origin';
  msg(`${label} seçildi: ${compareOriginText(p)}`);
  if(mode==='reference'||mode==='panel'){
    canvas.style.cursor='default';
    setTimeout(()=>{if(compareOriginMode===mode)compareFinishOriginPick()},180);
  }
  return true;
}

bindMeasurementReportWorkspace();
window.addEventListener('load',()=>setTimeout(verifyRuntimeVersion,0),{once:true});

/* V9.6.85 baseline — unified Gerber Compare wizard navigation.
   One transition function owns the state, rail, body and footer rendering. */
(() => {
  const ORDER=['single','panel','orientation','single-origin','panel-origin','review'];
  const LABELS={
    single:'1 Tekli Kart',panel:'2 Üretici Paneli',orientation:'3 Yön Ayarı',
    'single-origin':'4 Tekli Referans','panel-origin':'5 Panel Referans',review:'6 Üst Üste'
  };
  function canEnter(step){
    if(step==='single')return {ok:true};
    if(step==='panel')return compareReferenceProject?{ok:true}:{ok:false,message:'Önce Tekli Kart Gerber verisini yükle.'};
    if(step==='orientation'||step==='single-origin')return compareReferenceProject&&comparePanelProject?{ok:true}:{ok:false,message:'Önce Tekli Kart ve Üretici Paneli adımlarını tamamla.'};
    if(step==='panel-origin')return compareOrigins.reference?{ok:true}:{ok:false,message:'Önce Tekli Kart referansını seç.'};
    if(step==='review')return compareOrigins.reference&&compareOrigins.panel?{ok:true}:{ok:false,message:'Önce iki referans noktasını da seç.'};
    return {ok:false,message:'Bilinmeyen Compare adımı.'};
  }
  function bodyFor(step){
    if(step==='single')return compareSlotCard('reference',compareReferenceProject,true,true)+(compareReferenceProject?renderCompareSideMapping('reference'):'<div class="compareWaitBox">Tekli kart / orijinal Gerber verisini yükle.</div>');
    if(step==='panel')return compareSlotCard('panel',comparePanelProject,!!compareReferenceProject,true)+(comparePanelProject?renderCompareSideMapping('panel'):'<div class="compareWaitBox">Üretici panel Gerber verisini yükle.</div>');
    if(step==='orientation')return renderCompareOrientationStep();
    if(step==='single-origin')return renderCompareOriginStep('reference');
    if(step==='panel-origin')return renderCompareOriginStep('panel');
    if(step==='review')return renderCompareReview();
    return '<div class="compareWaitBox">Compare adımı bulunamadı.</div>';
  }
  function railFor(step){
    const pct=compareProgressValue();
    return `<div class="compareWizard" data-current-step="${step}"><div class="compareProgress"><div style="width:${pct}%"></div></div><div class="compareProgressText"><b>${pct}%</b><span>${compareStepText()}</span></div><div class="compareStepRail">${ORDER.map(id=>`<button type="button" data-compare-goto="${id}" class="${step===id?'active':''} ${compareStepDone(id)?'done':''}">${LABELS[id]}</button>`).join('')}</div></div>`;
  }
  function bindNavigation(el){
    el.querySelectorAll('[data-compare-goto]').forEach(btn=>btn.addEventListener('click',e=>{e.preventDefault();compareGoToStep(btn.dataset.compareGoto,'rail');}));
    el.querySelector('[data-compare-nav="back"]')?.addEventListener('click',e=>{e.preventDefault();compareBack();});
    el.querySelector('[data-compare-nav="next"]')?.addEventListener('click',e=>{e.preventDefault();compareNext();});
  }
  window.compareGoToStep=compareGoToStep=function(target,source='api'){
    const guard=canEnter(target);
    if(!guard.ok){msg(guard.message);return false;}
    compareStep=target;
    renderComparePanel(target);
    const el=qs('#compareContent');
    if(el?.dataset.compareStep!==target){console.error('Compare wizard render mismatch',{target,actual:el?.dataset.compareStep,source});msg('Compare adımı yenilenemedi; panel tekrar çiziliyor.');renderComparePanel(target);}
    return true;
  };
  window.renderComparePanel=renderComparePanel=function(forcedStep=null){
    const el=qs('#compareContent');if(!el)return;
    const step=forcedStep&&ORDER.includes(forcedStep)?forcedStep:(ORDER.includes(compareStep)?compareStep:'single');
    compareStep=step;
    const body=bodyFor(step);
    const nextLabel=step==='review'?'Üst Üste Görünümü Aç':'Sonraki';
    el.dataset.compareStep=step;
    el.innerHTML=`${railFor(step)}<div class="compareFlowNote"><b>Akış:</b> Tekli Kart katmanları → Üretici Paneli katmanları → Yön Ayarı → Tekli Referans → Panel Referans → Üst Üste görünüm.</div><div class="compareStepBody" data-rendered-step="${step}">${body}</div><div class="compareNav"><button type="button" class="btn" data-compare-nav="back" ${step==='single'?'disabled':''}>Geri</button><button type="button" class="primary" data-compare-nav="next">${nextLabel}</button></div>`;
    bindNavigation(el);
    requestAnimationFrame(renderComparePreviews);
  };
  window.compareJumpStep=compareJumpStep=function(id){return compareGoToStep(id,'rail-fallback');};
  window.compareNext=compareNext=function(){
    const step=compareStep;
    if(step==='single')return compareGoToStep('panel','next');
    if(step==='panel')return compareGoToStep('orientation','next');
    if(step==='orientation')return compareGoToStep('single-origin','next');
    if(step==='single-origin'){
      if(!compareOrigins.reference){msg('Önce “Tekli Referansı Büyük Ekranda Seç” butonuna bas.');return false;}
      return compareGoToStep('panel-origin','next');
    }
    if(step==='panel-origin'){
      if(!compareOrigins.panel){msg('Önce “Panel Referansını Büyük Ekranda Seç” butonuna bas.');return false;}
      return compareGoToStep('review','next');
    }
    if(step==='review'){compareApplyOverlay();return true;}
    return false;
  };
  window.compareBack=compareBack=function(){
    const i=ORDER.indexOf(compareStep);return compareGoToStep(ORDER[Math.max(0,i-1)],'back');
  };
})();

window.addEventListener('resize',()=>{if(document.body.classList.contains('measurementToolsOpen'))requestAnimationFrame(syncMeasurementTrayPosition)},{passive:true});

// User origin UI is independent from the renderer.
bindUserOrigin();

// Refresh only presentation text after language change; never mutate geometry.
window.addEventListener('ardenix:languagechange',()=>{if(project){if(measurementReportState.open)renderMeasurementReportSelection();requestDraw();}});
