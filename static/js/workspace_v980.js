/* Ardenix CAM Studio V9.8.16 — workspace usability layer */
(() => {
  'use strict';
  const PREF_KEY='ardenix.viewer.alpha1.workspaceLayout';
  const body=document.body;
  const root=document.documentElement;
  const clamp=(n,min,max)=>Math.max(min,Math.min(max,n));
  const readPrefs=()=>{try{return JSON.parse(localStorage.getItem(PREF_KEY)||'{}')||{}}catch(_){return {}}};
  let prefs=readPrefs();
  let focusRestore=null;
  let lastDrawAt=0;
  let fpsSamples=[];

  function cssWidth(name,fallback){
    const raw=getComputedStyle(root).getPropertyValue(name).trim();
    const n=parseFloat(raw);return Number.isFinite(n)?n:fallback;
  }
  function savePrefs(){
    const inFocus=body.classList.contains('ui-focus-mode');
    prefs={
      leftWidth:Math.round(cssWidth('--leftW',296)),rightWidth:Math.round(cssWidth('--rightW',320)),
      leftCollapsed:inFocus?!!focusRestore?.left:body.classList.contains('ui-left-collapsed'),
      rightCollapsed:inFocus?!!focusRestore?.right:body.classList.contains('ui-right-collapsed')
    };
    try{localStorage.setItem(PREF_KEY,JSON.stringify(prefs))}catch(_){ }
  }
  function activeLayerLabel(){
    if(!project||!active)return '-';
    const item=project.layers?.find(l=>l.id===active);
    return layerDisplayName(item)||'-';
  }
  function toolLabel(){
    if(mode==='measure'){
      const names={free:'Serbest Ölçüm',horizontal:'Yatay Ölçüm',vertical:'Dikey Ölçüm',wl:'W/L Ölçüm',diameter:'Çap',radius:'Yarıçap',center:'Merkez-Merkez',edge:'Kenar-Kenar',angle:'Açı'};
      return names[measureKind]||'Ölçüm';
    }
    if(typeof panToolActive!=='undefined'&&panToolActive)return 'Pan';
    if(mode==='pan'||mode==='select')return 'Seçim';
    if(mode==='inspect')return 'Inspect';
    if(mode==='select')return 'Seçim';
    return String(mode||'Hazır').replace(/(^|[-_])(\w)/g,(_,s,c)=>`${s?' ':''}${c.toUpperCase()}`);
  }
  function layoutLabel(){
    if(body.classList.contains('ui-focus-mode'))return 'Canvas odak modu';
    const l=body.classList.contains('ui-left-collapsed'),r=body.classList.contains('ui-right-collapsed');
    if(l&&r)return 'Paneller kapalı';if(l)return 'Sol panel kapalı';if(r)return 'Sağ panel kapalı';return 'Paneller açık';
  }
  function updateStatus(){
    const set=(id,value,title='')=>{const el=document.getElementById(id);if(!el)return;el.textContent=value;if(title)el.title=title};
    set('sunitValue',unitMode||'mm');
    set('stool',toolLabel());
    const layerName=activeLayerLabel();set('slayer',layerName,layerName);
    set('slayout',layoutLabel());
    set('sselected',String(typeof selectedDims!=='undefined'&&selectedDims?.size?selectedDims.size:0));
    document.getElementById('leftPanelToggleBtn')?.classList.toggle('on',body.classList.contains('ui-left-collapsed'));
    document.getElementById('rightPanelToggleBtn')?.classList.toggle('on',body.classList.contains('ui-right-collapsed'));
    document.getElementById('canvasFocusBtn')?.classList.toggle('on',body.classList.contains('ui-focus-mode'));
    document.getElementById('leftPanelToggleBtn')?.setAttribute('aria-pressed',String(body.classList.contains('ui-left-collapsed')));
    document.getElementById('rightPanelToggleBtn')?.setAttribute('aria-pressed',String(body.classList.contains('ui-right-collapsed')));
    document.getElementById('canvasFocusBtn')?.setAttribute('aria-pressed',String(body.classList.contains('ui-focus-mode')));
  }
  function captureCanvasCenter(){
    const c=document.getElementById('cam');
    if(!c||!project||!Number.isFinite(scale)||scale<=0||c.clientWidth<=0||c.clientHeight<=0)return null;
    try{return {x:mmx(c.clientWidth/2),y:mmy(c.clientHeight/2)}}catch(_){return null}
  }
  function resizeWorkspace(center=null){
    const c=document.getElementById('cam');
    if(!c)return;
    /* Do not call the global resize() here: resize() draws immediately using the old
       offsets, which causes a visible wrong-position frame before recentering. Resize
       the backing store, apply the final offsets, then render exactly once. */
    const dpr=Math.max(1,Number(window.devicePixelRatio)||1);
    const w=Math.max(1,Math.round(c.clientWidth*dpr));
    const h=Math.max(1,Math.round(c.clientHeight*dpr));
    if(c.width!==w)c.width=w;
    if(c.height!==h)c.height=h;
    if(center&&Number.isFinite(center.x)&&Number.isFinite(center.y)&&Number.isFinite(scale)&&scale>0){
      offX=c.clientWidth/2-center.x*scale;
      offY=c.clientHeight/2+center.y*scale;
    }
    try{invalidateRenderCache()}catch(_){ }
    try{draw()}catch(_){try{requestDraw()}catch(__){}}
    updateStatus();
  }
  function scheduleCenteredResize(center){
    requestAnimationFrame(()=>{
      /* Workspace layout is intentionally instant, but force layout once so the new
         canvas client size is final before the single render. */
      document.querySelector('.workspace')?.getBoundingClientRect();
      resizeWorkspace(center);
    });
  }
  function restoreFocusClasses(){
    if(!body.classList.contains('ui-focus-mode'))return;
    body.classList.remove('ui-focus-mode');
    body.classList.toggle('ui-left-collapsed',!!focusRestore?.left);
    body.classList.toggle('ui-right-collapsed',!!focusRestore?.right);
    focusRestore=null;
  }
  function setCollapsed(side,on,{persist=true}={}){
    const center=captureCanvasCenter();
    restoreFocusClasses();
    body.classList.toggle(side==='left'?'ui-left-collapsed':'ui-right-collapsed',!!on);
    if(persist)savePrefs();scheduleCenteredResize(center);
  }
  function togglePanel(side){
    const cls=side==='left'?'ui-left-collapsed':'ui-right-collapsed';
    setCollapsed(side,!body.classList.contains(cls));
  }
  function enterFocusMode(){
    if(body.classList.contains('ui-focus-mode'))return;
    /* Preserve exactly what the user is looking at. With an instant grid change this
       world point can be placed at the final canvas center without repeated corrections. */
    const center=captureCanvasCenter();
    focusRestore={left:body.classList.contains('ui-left-collapsed'),right:body.classList.contains('ui-right-collapsed')};
    body.classList.add('ui-focus-mode','ui-left-collapsed','ui-right-collapsed');
    scheduleCenteredResize(center);
    try{msg('Canvas odak modu açıldı. Mevcut görünüm tek seferde yeni çalışma alanının merkezine taşındı.')}catch(_){ }
  }
  function exitFocusMode(announce=true){
    if(!body.classList.contains('ui-focus-mode'))return;
    /* Keep any zoom or pan performed while focused. */
    const center=captureCanvasCenter();
    restoreFocusClasses();
    scheduleCenteredResize(center);
    if(announce)try{msg('Canvas odak modu kapatıldı; mevcut zoom ve pan merkezi korundu.')}catch(_){ }
  }
  function toggleFocusMode(){body.classList.contains('ui-focus-mode')?exitFocusMode():enterFocusMode()}
  function modalIsOpen(){return !!document.querySelector('.modalBackdrop.show,.pcb3dModal.show,.arModal.show')}
  function editableTarget(target){return !!target?.closest?.('input,textarea,select,[contenteditable="true"]')}

  function applyPrefs(){
    if(Number.isFinite(Number(prefs.leftWidth)))root.style.setProperty('--leftW',`${clamp(Number(prefs.leftWidth),230,520)}px`);
    if(Number.isFinite(Number(prefs.rightWidth)))root.style.setProperty('--rightW',`${clamp(Number(prefs.rightWidth),270,720)}px`);
    body.classList.toggle('ui-left-collapsed',!!prefs.leftCollapsed);
    body.classList.toggle('ui-right-collapsed',!!prefs.rightCollapsed);
    resizeWorkspace();
  }

  document.getElementById('leftPanelToggleBtn')?.addEventListener('click',()=>togglePanel('left'));
  document.getElementById('rightPanelToggleBtn')?.addEventListener('click',()=>togglePanel('right'));
  document.getElementById('canvasFocusBtn')?.addEventListener('click',toggleFocusMode);
  document.getElementById('leftPanelRail')?.addEventListener('click',()=>setCollapsed('left',false));
  document.getElementById('rightPanelRail')?.addEventListener('click',()=>setCollapsed('right',false));
  document.getElementById('leftResize')?.addEventListener('dblclick',()=>togglePanel('left'));
  document.getElementById('rightResize')?.addEventListener('dblclick',()=>togglePanel('right'));
  document.addEventListener('mouseup',()=>setTimeout(savePrefs,0),true);
  window.addEventListener('beforeunload',savePrefs);
  window.addEventListener('keydown',event=>{
    if(editableTarget(event.target))return;
    if(event.ctrlKey&&event.shiftKey&&event.code==='KeyL'){event.preventDefault();event.stopImmediatePropagation();togglePanel('left');return}
    if(event.ctrlKey&&event.shiftKey&&event.code==='KeyR'){event.preventDefault();event.stopImmediatePropagation();togglePanel('right');return}
    if(event.ctrlKey&&!event.shiftKey&&!event.altKey&&event.code==='Space'){event.preventDefault();event.stopImmediatePropagation();toggleFocusMode();return}
    if(event.key==='Escape'&&body.classList.contains('ui-focus-mode')&&!modalIsOpen()){event.preventDefault();event.stopImmediatePropagation();exitFocusMode();}
  },true);

  /* Custom shortcut tooltip: native titles are moved to data attributes so the
     application has one consistent tooltip style and keyboard shortcut badge. */
  const tooltip=document.createElement('div');tooltip.className='ardenixTooltip';tooltip.setAttribute('role','tooltip');document.body.appendChild(tooltip);
  let tipTimer=null,tipTarget=null;
  function splitTooltip(value){
    const raw=String(value||'').trim();
    const match=raw.match(/^(.*?)\s*\(([^()]*)\)\s*$/);
    if(match&&/(Ctrl|Shift|Alt|Space|F\d|Del|Enter|Esc|^[A-Z]$)/i.test(match[2]))return {label:match[1].trim(),shortcut:match[2].trim()};
    return {label:raw,shortcut:''};
  }
  function hideTip(){clearTimeout(tipTimer);tipTarget=null;tooltip.classList.remove('show')}
  function placeTip(target){
    const r=target.getBoundingClientRect(),pad=8;tooltip.style.left='0px';tooltip.style.top='0px';
    const tr=tooltip.getBoundingClientRect();let left=r.left+r.width/2-tr.width/2,top=r.bottom+9;
    left=clamp(left,pad,innerWidth-tr.width-pad);if(top+tr.height>innerHeight-pad)top=r.top-tr.height-9;
    tooltip.style.left=`${left}px`;tooltip.style.top=`${Math.max(pad,top)}px`;
  }
  function bindTooltipTarget(target){
    if(!target||target.dataset.ardenixTooltipBound==='1')return;
    const raw=target.getAttribute('title')||target.getAttribute('aria-label');if(!raw)return;
    target.dataset.ardenixTooltipBound='1';target.dataset.ardenixTooltip=raw;
    if(target.hasAttribute('title'))target.removeAttribute('title');
    const show=()=>{const p=splitTooltip(raw);tooltip.textContent='';const lbl=document.createElement('span');lbl.textContent=p.label;tooltip.appendChild(lbl);if(p.shortcut){const k=document.createElement('kbd');k.textContent=p.shortcut;tooltip.appendChild(k)}tooltip.classList.add('show');placeTip(target)};
    target.addEventListener('mouseenter',()=>{clearTimeout(tipTimer);tipTarget=target;tipTimer=setTimeout(()=>{if(tipTarget===target)show()},360)});
    target.addEventListener('mouseleave',hideTip);target.addEventListener('mousedown',hideTip);
    target.addEventListener('focus',show);target.addEventListener('blur',hideTip);
  }
  function bindTooltipTree(rootNode=document){
    if(rootNode.matches?.('.toolbar [title],.layerButtons [title],.collapsedPanelRail[aria-label]'))bindTooltipTarget(rootNode);
    rootNode.querySelectorAll?.('.toolbar [title],.layerButtons [title],.collapsedPanelRail[aria-label]').forEach(bindTooltipTarget);
  }
  bindTooltipTree(document);
  new MutationObserver(records=>records.forEach(record=>record.addedNodes.forEach(node=>{if(node.nodeType===1)bindTooltipTree(node)})))
    .observe(document.body,{childList:true,subtree:true});
  window.addEventListener('scroll',hideTip,true);window.addEventListener('resize',hideTip);

  /* FPS is measured only from actual canvas redraws; idle time does not create a
     fake 60 FPS value. The last interaction rate remains visible until redraw. */
  let statusTimer=0;
  try{
    const originalDraw=draw;
    draw=function(...args){
      const now=performance.now();
      if(lastDrawAt){const delta=now-lastDrawAt;if(delta>0&&delta<350){fpsSamples.push(1000/delta);if(fpsSamples.length>12)fpsSamples.shift();const avg=fpsSamples.reduce((a,b)=>a+b,0)/fpsSamples.length;const el=document.getElementById('sfps');if(el)el.textContent=String(Math.max(1,Math.min(240,Math.round(avg))))}}
      lastDrawAt=now;
      const out=originalDraw.apply(this,args);updateStatus();return out;
    };
  }catch(_){statusTimer=setInterval(updateStatus,500)}

  /* Canvas backing-store updates are already owned by three explicit paths:
     window resize (app.js), panel drag (app.js), and atomic panel/focus toggles
     above. A ResizeObserver here caused an early draw with stale offsets and was
     the source of focus-mode jumping and repeated redraws. */

  const activeObserver=new MutationObserver(updateStatus);
  const layerSelect=document.getElementById('layerSelect');if(layerSelect)activeObserver.observe(layerSelect,{attributes:true,childList:true,subtree:true});
  if(!statusTimer)statusTimer=setInterval(updateStatus,1000);
  applyPrefs();
  window.ArdenixWorkspaceLayout={togglePanel,toggleFocusMode,enterFocusMode,exitFocusMode,state:()=>({prefs:{...prefs},focus:body.classList.contains('ui-focus-mode')})};
})();
