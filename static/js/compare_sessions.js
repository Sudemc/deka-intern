/* Ardenix CAM Studio V9.8.16
   Compare Session Stabilization:
   - independent Gerber/Stencil sessions
   - explicit dirty/saved/stale status
   - non-destructive mapping edits
   - project New/Open safety prompt
   - validated .arxcam session restore */
(() => {
  const stores={gerber:null,stencil:null};
  const dirty={gerber:false,stencil:false};
  const analysis={
    gerber:{status:'not-analyzed',reason:'',updatedAt:null},
    stencil:{status:'not-analyzed',reason:'',updatedAt:null}
  };
  let activeKind=null;
  let viewerProjectBeforeCompare=null;

  const clonePoint=p=>p?{...p}:null;
  const cloneOrigins=o=>({reference:clonePoint(o?.reference),panel:clonePoint(o?.panel)});
  const cloneStencilOrigins=o=>({pcb:clonePoint(o?.pcb),stencil:clonePoint(o?.stencil)});
  const kindTitle=k=>k==='stencil'?'Stencil Compare':'Gerber Compare';
  const kindShort=k=>k==='stencil'?'Stencil':'Gerber';
  const nowIso=()=>new Date().toISOString();
  const isPlainObject=v=>!!v&&typeof v==='object'&&!Array.isArray(v);
  const cloneAnalysis=k=>({...analysis[k]});
  const analysisLabel=k=>{
    const a=analysis[k]||{};
    if(a.status==='stale')return 'Recheck';
    if(a.status==='analyzing')return 'Analyzing';
    if(a.status==='ready')return 'Ready';
    if(a.status==='overlay-ready')return 'Overlay Ready';
    return 'Not Analyzed';
  };
  const sessionStateLabel=k=>dirty[k]?'Modified':'Saved';

  function currentKind(){
    if(activeKind)return activeKind;
    if(compareOverlaySession?.active)return compareOverlaySession.kind==='stencil'?'stencil':'gerber';
    const modal=qs('#compareModal');
    if(modal?.classList.contains('show'))return modal.dataset.mode==='stencil'?'stencil':'gerber';
    if(window.stencilOrientationPreviewActive||String(compareOriginMode||'').startsWith('stencil-'))return 'stencil';
    return null;
  }
  function hasLiveData(kind){
    if(kind==='stencil')return !!(stencilPcbProject||stencilStencilProject||stencilOrigins?.pcb||stencilOrigins?.stencil||(compareOverlaySession?.kind==='stencil'));
    return !!(compareReferenceProject||comparePanelProject||compareOrigins?.reference||compareOrigins?.panel||(compareOverlaySession?.active&&compareOverlaySession.kind!=='stencil'));
  }
  function sessionExists(kind){return !!stores[kind]||(currentKind()===kind&&hasLiveData(kind));}
  function currentView(kind){
    if(compareOverlaySession?.active)return 'overlay';
    if(qs('#compareModal')?.classList.contains('show'))return 'setup';
    if(compareOriginMode)return 'origin';
    return 'setup';
  }
  function capture(kind=currentKind()){
    if(!kind)return null;
    const baseProject=stores[kind]?.baseProject||viewerProjectBeforeCompare||(kind==='stencil'?stencilPcbProject:compareReferenceProject)||project||null;
    const snap={
      kind,dirty:!!dirty[kind],analysis:cloneAnalysis(kind),lastView:currentView(kind),baseProject,
      project,active,view:{scale,offX,offY},
      shared:{
        referenceProject:compareReferenceProject,panelProject:comparePanelProject,
        mapping:compareMapping,panelMapping:comparePanelMapping,orientation:{...compareOrientation},step:compareStep,
        origins:cloneOrigins(compareOrigins),overlay:compareOverlaySession,
        diffItems:compareDiffItems,selectedDiffId:compareSelectedDiffId,markedRole:compareMarkedRole,
        diffDirty:compareDiffDirty,diffBusy:compareDiffBusy
      }
    };
    if(kind==='stencil')snap.stencil={
      pcbProject:stencilPcbProject,stencilProject:stencilStencilProject,
      pcbMapping:stencilPcbMapping,stencilMapping:stencilStencilMapping,pasteRole:stencilPasteRole,
      orientation:{...stencilOrientation},step:stencilStep,showAll:stencilShowAll,
      origins:cloneStencilOrigins(stencilOrigins),engineeringProfile:{...(window.ArdenixStencilEngineeringProfile?.()||{})},orientationPreview:!!window.stencilOrientationPreviewActive
    };
    stores[kind]=snap;updateMenuState();return snap;
  }
  function clearTransientUi(){
    qs('#compareModal')?.classList.remove('show');
    compareOriginMode=null;compareOriginHover=null;window.stencilOrientationPreviewActive=false;
    canvas.style.cursor='default';updateCompareOriginGuide?.();
  }
  function clearSharedCompare(){
    compareReferenceProject=null;comparePanelProject=null;compareMapping={};comparePanelMapping={};compareOrientation={rotation:0,mirrorX:false,mirrorY:false,matrix:affineIdentity(),center:null};pendingCompareSlot=null;
    compareStep='single';compareOriginMode=null;compareOriginHover=null;compareOrigins={reference:null,panel:null};
    compareOverlaySession=null;compareDiffItems=[];compareSelectedDiffId=null;compareMarkedRole=null;compareMarkerHover=null;
    compareDiffDirty=true;compareDiffBusy=false;
  }
  function clearStencilCompare(){
    stencilPcbProject=null;stencilStencilProject=null;pendingStencilSlot=null;stencilPcbMapping={};stencilStencilMapping={};
    stencilPasteRole='top_paste';stencilOrientation={mirrorX:false,mirrorY:false,rotate:0};stencilStep='pcb';stencilShowAll=false;
    stencilOrigins={pcb:null,stencil:null};stencilEngineeringProfile={thicknessUm:null,thicknessSource:'not-entered',frameWidthMm:null,frameHeightMm:null,frameSource:'not-entered',detectedFrameWidthMm:null,detectedFrameHeightMm:null,detectedFrameSource:'GBX dış geometrisi',minAreaRatio:0.66,maxAcceptedReductionPct:25,verified:false};window.stencilOrientationPreviewActive=false;
  }
  function rebuildCanvasForSession(s){
    if(!project)return;
    active=s?.active||project.layers?.[0]?.id||null;
    if(s?.view){scale=Number(s.view.scale)||scale;offX=Number(s.view.offX)||0;offY=Number(s.view.offY)||0;}
    invalidateAllRenderCaches();buildSnapGrid();cacheObjectBounds();buildSpatialIndex();
    renderLayers();updateSummary();syncRightPanelMode();draw();
  }
  function restore(kind){
    const s=stores[kind];if(!s)return false;
    clearTransientUi();
    const sh=s.shared||{};
    compareReferenceProject=sh.referenceProject||null;comparePanelProject=sh.panelProject||null;
    compareMapping=sh.mapping||{};comparePanelMapping=sh.panelMapping||{};compareOrientation={rotation:Number(sh.orientation?.rotation)||0,mirrorX:!!sh.orientation?.mirrorX,mirrorY:!!sh.orientation?.mirrorY,matrix:Array.isArray(sh.orientation?.matrix)?sh.orientation.matrix:affineIdentity(),center:sh.orientation?.center||null,target:sh.orientation?.target||'candidate',sourceMode:sh.orientation?.sourceMode||'original',autoScore:sh.orientation?.autoScore==null?null:Number(sh.orientation.autoScore)};compareStep=sh.step||'single';
    compareOrigins=cloneOrigins(sh.origins);compareOverlaySession=sh.overlay||null;
    compareDiffItems=Array.isArray(sh.diffItems)?sh.diffItems:[];compareSelectedDiffId=sh.selectedDiffId??null;
    compareMarkedRole=sh.markedRole??null;compareMarkerHover=null;compareDiffDirty=sh.diffDirty!==false;compareDiffBusy=false;
    if(kind==='stencil'){
      const st=s.stencil||{};stencilPcbProject=st.pcbProject||null;stencilStencilProject=st.stencilProject||null;
      stencilPcbMapping=st.pcbMapping||{};stencilStencilMapping=st.stencilMapping||{};stencilPasteRole=st.pasteRole||'top_paste';
      stencilOrientation={mirrorX:!!st.orientation?.mirrorX,mirrorY:!!st.orientation?.mirrorY,rotate:Number(st.orientation?.rotate)||0};
      stencilStep=st.step||'pcb';stencilShowAll=!!st.showAll;stencilOrigins=cloneStencilOrigins(st.origins);if(st.engineeringProfile&&typeof st.engineeringProfile==='object')stencilEngineeringProfile={...stencilEngineeringProfile,...st.engineeringProfile};
    }
    project=s.project||s.baseProject||project;activeKind=kind;dirty[kind]=!!s.dirty;
    analysis[kind]={status:s.analysis?.status||'not-analyzed',reason:s.analysis?.reason||'',updatedAt:s.analysis?.updatedAt||null};
    rebuildCanvasForSession(s);updateWorkspaceModeLabel();updateMenuState();return true;
  }
  function activate(kind){
    const previous=currentKind();
    if(previous&&previous!==kind)capture(previous);
    if(!viewerProjectBeforeCompare&&project)viewerProjectBeforeCompare=project;
    clearTransientUi();
    if(!restore(kind)){
      clearSharedCompare();
      if(kind==='stencil')clearStencilCompare();
      activeKind=kind;dirty[kind]=false;
      analysis[kind]={status:'not-analyzed',reason:'',updatedAt:null};
      stores[kind]={kind,dirty:false,analysis:cloneAnalysis(kind),lastView:'setup',baseProject:viewerProjectBeforeCompare||project,project,active,view:{scale,offX,offY},shared:{referenceProject:null,panelProject:null,mapping:{},panelMapping:{},orientation:{rotation:0,mirrorX:false,mirrorY:false,matrix:affineIdentity(),center:null},step:'single',origins:{reference:null,panel:null},overlay:null,diffItems:[],selectedDiffId:null,markedRole:null,diffDirty:true,diffBusy:false}};
      if(kind==='stencil')stores[kind].stencil={pcbProject:null,stencilProject:null,pcbMapping:{},stencilMapping:{},pasteRole:'top_paste',orientation:{mirrorX:false,mirrorY:false,rotate:0},step:'pcb',showAll:false,origins:{pcb:null,stencil:null}};
    }
    activeKind=kind;updateMenuState();return true;
  }
  function mark(kind=currentKind()){
    if(!kind)return;dirty[kind]=true;if(stores[kind])stores[kind].dirty=true;updateMenuState();
  }
  function markSaved(){
    dirty.gerber=false;dirty.stencil=false;
    if(stores.gerber)stores.gerber.dirty=false;
    if(stores.stencil)stores.stencil.dirty=false;
    updateMenuState();
  }
  function invalidateAnalysis(kind,reason,{dropOverlay=true}={}){
    analysis[kind]={status:'stale',reason:String(reason||'Compare inputs changed'),updatedAt:nowIso()};
    compareDiffItems=[];compareSelectedDiffId=null;compareMarkedRole=null;compareMarkerHover=null;
    compareDiffDirty=true;compareDiffBusy=false;
    if(dropOverlay)compareOverlaySession=null;
    mark(kind);updateMenuState();
  }
  function setAnalysisState(kind,status,reason=''){
    analysis[kind]={status,reason,updatedAt:nowIso()};
    if(stores[kind])stores[kind].analysis=cloneAnalysis(kind);
    updateMenuState();
  }
  function sessionSummary(kind){
    const s=(currentKind()===kind?capture(kind):stores[kind]);
    if(!s)return 'No active session.';
    if(kind==='stencil')return `${s.stencil?.pcbProject?.projectId||'PCB Paste: -'} · ${s.stencil?.stencilProject?.projectId||'Stencil: -'} · ${s.stencil?.step||'pcb'} · ${sessionStateLabel(kind)} · ${analysisLabel(kind)}`;
    return `${s.shared?.referenceProject?.projectId||'Single: -'} · ${s.shared?.panelProject?.projectId||'Panel: -'} · ${s.shared?.step||'single'} · ${sessionStateLabel(kind)} · ${analysisLabel(kind)}`;
  }
  function updateSessionIndicators(){
    const host=qs('#compareSessionStatus');if(!host)return;
    const entries=['gerber','stencil'].filter(sessionExists);
    host.hidden=!entries.length;
    host.innerHTML=entries.map(k=>{
      const active=currentKind()===k?' active':'',modified=dirty[k]?' modified':' saved',stale=analysis[k]?.status==='stale'?' stale':'';
      const reason=analysis[k]?.reason?` · ${analysis[k].reason}`:'';
      return `<button type="button" class="compareSessionChip${active}${modified}${stale}" data-session-kind="${k}" title="${esc(kindTitle(k)+' · '+sessionStateLabel(k)+' · '+analysisLabel(k)+reason)}"><span></span>${kindShort(k)} <b>${dirty[k]?'Modified':'Saved'}</b>${analysis[k]?.status==='stale'?'<em>Recheck</em>':''}</button>`;
    }).join('');
    host.querySelectorAll('[data-session-kind]').forEach(btn=>btn.onclick=()=>resume(btn.dataset.sessionKind));
  }
  function compareMenuPhase(kind){
    const overlay=!!compareOverlaySession?.active&&((kind==='stencil')===(compareOverlaySession.kind==='stencil'));
    if(overlay)return 'active';
    const modal=qs('#compareModal');
    const modalOpen=!!(modal?.classList.contains('show')&&modal.dataset.mode===(kind==='stencil'?'stencil':'gerber'));
    const originOpen=kind==='stencil'?String(compareOriginMode||'').startsWith('stencil-'):['reference','panel'].includes(compareOriginMode);
    const orientationOpen=kind==='stencil'&&!!window.stencilOrientationPreviewActive;
    if(modalOpen||originOpen||orientationOpen)return 'setup';
    if(sessionExists(kind))return 'resume';
    return 'idle';
  }
  function compareMenuRootVisible(kind,phase){
    const feature=kind==='stencil'?'stencil_compare':'compare';
    if(!ardenixHasFeature?.(feature))return false;
    if(kind==='gerber'&&(activeWorkspace==='stencil-viewer'||activeWorkspace==='stencil-compare'))return false;
    if(kind==='stencil'&&activeWorkspace==='gerber-compare')return false;
    if(phase!=='idle')return true;
    if(kind==='gerber')return activeWorkspace==='gerber-viewer'&&viewerDocumentKind?.()==='gerber';
    return activeWorkspace==='gerber-viewer'||activeWorkspace==='stencil-viewer';
  }
  function menuItem(action,label,hint=''){return `<div class="menuItem" data-action="${action}"><span>${label}</span>${hint?`<span>${hint}</span>`:''}</div>`;}
  function menuSep(){return '<div class="menuSep"></div>';}
  function renderCompareContextMenu(kind){
    const prefix=kind==='stencil'?'stencil':'compare',phase=compareMenuPhase(kind);
    const root=qs(`[data-compare-menu="${kind}"]`),panel=qs(`#${kind==='stencil'?'stencil':'gerber'}CompareMenuPanel`);
    if(!root||!panel)return;
    const visible=compareMenuRootVisible(kind,phase);root.hidden=!visible;root.setAttribute('aria-hidden',visible?'false':'true');
    if(!visible)return;
    let html='';
    if(phase==='idle'){
      html=menuItem(`${prefix}-setup`,kind==='stencil'?'Stencil Compare Başlat...':'Gerber Compare Başlat...');
    }else if(phase==='resume'){
      html=menuItem(`${prefix}-resume`,kind==='stencil'?'Son Stencil Karşılaştırmasına Devam Et':'Son Gerber Karşılaştırmasına Devam Et')+
        menuItem(`${prefix}-new`,kind==='stencil'?'Yeni Stencil Karşılaştırması...':'Yeni Gerber Karşılaştırması...');
    }else if(phase==='setup'){
      html=menuItem(`${prefix}-resume`,'Kuruluma Devam Et')+
        menuItem(`${prefix}-cancel-draft`,'Karşılaştırmayı İptal Et');
    }else if(kind==='gerber'){
      html=menuItem('compare-overlay','Üst Üste Görünüm','Space')+
        menuItem('compare-diff','Farklar')+
        menuItem('compare-blink','Görünümü Değiştir','Space')+menuSep()+
        menuItem('compare-edit-mapping','Katman Eşleştirmesini Düzenle...')+
        menuItem('compare-reset-alignment','Hizalamayı Sıfırla')+
        menuItem('compare-report','Rapor Oluştur...','PDF')+menuSep()+
        menuItem('compare-new','Yeni Gerber Karşılaştırması...')+
        menuItem('compare-close-session','Karşılaştırmayı Kapat...');
    }else{
      html=menuItem('stencil-top','Top Paste Karşılaştır')+
        menuItem('stencil-bottom','Bottom Paste Karşılaştır')+
        menuItem('stencil-auto-fit','Otomatik Yön / En İyi Eşleşme')+menuSep()+
        menuItem('stencil-edit-mapping','Paste Eşleştirmesini Düzenle...')+
        menuItem('stencil-reset-orientation','Yönü Sıfırla')+
        menuItem('stencil-reset-alignment','Hizalamayı Sıfırla')+
        menuItem('stencil-mirror-x','Mirror X','Sol ↔ Sağ')+
        menuItem('stencil-mirror-y','Mirror Y','Üst ↔ Alt')+
        menuItem('stencil-rotate-180','180° Döndür')+
        menuItem('stencil-report','Rapor Oluştur...','PDF')+menuSep()+
        menuItem('stencil-new','Yeni Stencil Karşılaştırması...')+
        menuItem('stencil-close-session','Karşılaştırmayı Kapat...');
    }
    panel.innerHTML=html;
    root.dataset.menuPhase=phase;
  }
  function actionAllowed(action){
    const actionText=String(action||'');
    if(actionText.startsWith('stencil-edit-')||actionText.startsWith('stencil-review-'))return {ok:true,reason:''};
    const isStencil=actionText.startsWith('stencil-');
    const isGerber=actionText.startsWith('compare-');
    if(!isStencil&&!isGerber)return {ok:true,reason:''};
    const kind=isStencil?'stencil':'gerber',prefix=isStencil?'stencil':'compare',phase=compareMenuPhase(kind);
    const feature=isStencil?'stencil_compare':'compare';
    if(!ardenixHasFeature?.(feature))return {ok:false,reason:`${kindTitle(kind)} için lisans yetkisi bulunmuyor.`};
    if(kind==='gerber'&&(activeWorkspace==='stencil-viewer'||activeWorkspace==='stencil-compare'))return {ok:false,reason:'Gerber Compare yalnız Gerber Viewer veya Gerber Compare çalışma alanında kullanılabilir.'};
    if(kind==='stencil'&&activeWorkspace==='gerber-compare')return {ok:false,reason:'Önce Gerber Compare oturumunu kapatıp Viewer alanına dön.'};
    const allowed={
      idle:new Set([`${prefix}-setup`,isGerber?'compare-open':'stencil-open',isGerber?'compare-layer-map':'stencil-setup']),
      resume:new Set([`${prefix}-resume`,`${prefix}-new`,`${prefix}-setup`]),
      setup:new Set([`${prefix}-resume`,`${prefix}-cancel-draft`]),
      active:new Set(isStencil?
        ['stencil-top','stencil-bottom','stencil-auto-fit','stencil-edit-mapping','stencil-reset-orientation','stencil-reset-alignment','stencil-mirror-x','stencil-mirror-y','stencil-rotate-180','stencil-report','stencil-new','stencil-close-session']:
        ['compare-overlay','compare-diff','compare-blink','compare-edit-mapping','compare-reset-alignment','compare-report','compare-new','compare-close-session'])
    };
    if(allowed[phase]?.has(actionText))return {ok:true,reason:''};
    const reason=phase==='idle'?`Önce ${kindTitle(kind)} Başlat komutuyla oturum aç.`:phase==='resume'?`Önce son ${kindShort(kind)} karşılaştırmasına devam et veya yeni oturum başlat.`:phase==='setup'?'Karşılaştırma kurulumu tamamlanmadan bu komut kullanılamaz.':'Bu komut aktif karşılaştırma bağlamında kullanılamaz.';
    return {ok:false,reason};
  }
  function updateMenuState(){
    const gerberLicensed=!!ardenixHasFeature?.('compare'),stencilLicensed=!!ardenixHasFeature?.('stencil_compare');
    qsa('[data-workspace-mode="compare"],[data-start-mode="compare"]').forEach(el=>el.hidden=!gerberLicensed);
    qsa('[data-workspace-mode="stencil"],[data-start-mode="stencil"]').forEach(el=>el.hidden=!stencilLicensed);
    renderCompareContextMenu('gerber');renderCompareContextMenu('stencil');
    updateSessionIndicators();
    window.ArdenixEditTools?.updateMenu?.();
  }
  function injectBanner(kind){
    const content=qs('#compareContent');if(!content)return;
    content.querySelector('.compareSessionBanner')?.remove();
    const banner=document.createElement('div');banner.className='compareSessionBanner';
    const a=analysis[kind];
    banner.innerHTML=`<div><b>${kindTitle(kind)} Session</b><br><span>${esc(sessionSummary(kind))}</span>${a?.reason?`<small>${esc(a.reason)}</small>`:''}</div><div class="compareSessionBannerState ${dirty[kind]?'modified':'saved'} ${a?.status==='stale'?'stale':''}"><b>${dirty[kind]?'Modified':'Saved'}</b><em>${analysisLabel(kind)}</em></div>`;
    content.prepend(banner);
  }

  const originalCloseComparePanel=closeComparePanel;
  closeComparePanel=function(){hideComparePreviewZoom?.(true);const kind=currentKind();if(kind)capture(kind);const r=originalCloseComparePanel();updateMenuState();return r;};

  const originalOpenComparePanel=openComparePanel;
  openComparePanel=function(){activeKind='gerber';setWorkspaceContext?.('gerber-compare',{documentKind:'gerber',reason:'Gerber Compare setup opened'});originalOpenComparePanel();const t=qs('#compareModalTitle'),i=qs('#compareIntro');if(t)t.textContent='Gerber Compare Setup';if(i)i.innerHTML='<b>Compare Wizard · Single Gerber to Panel / Revision</b><br>Single mapping → Panel mapping → Orientation → Single origin → Panel target → overlay → fark listesi.';injectBanner('gerber');syncRightPanelMode?.();updateWorkspaceModeLabel?.();updateMenuState();};
  const originalOpenStencilComparePanel=openStencilComparePanel;
  openStencilComparePanel=function(){activeKind='stencil';originalOpenStencilComparePanel();const t=qs('#compareModalTitle'),i=qs('#compareIntro');if(t)t.textContent='Stencil Compare Setup';if(i)i.innerHTML='<b>Compare Wizard · PCB Paste to Stencil / GBX</b><br>PCB paste → stencil mapping → PCB origin → orientation → stencil origin → overlay.';injectBanner('stencil');updateMenuState();};

  function resume(kind){
    if(!sessionExists(kind)){msg(`${kindTitle(kind)} için devam edilecek bir oturum yok. Compare Setup veya New Compare kullan.`);return false;}
    activate(kind);const s=stores[kind];
    if(s?.lastView==='overlay'&&compareOverlaySession?.active){clearTransientUi();rebuildCanvasForSession(s);msg(`${kindTitle(kind)} oturumuna dönüldü.`);return true;}
    kind==='stencil'?openStencilComparePanel():openComparePanel();msg(`${kindTitle(kind)} oturumuna dönüldü.`);return true;
  }
  function compareProjectFromViewerSource(base,g,index){
    if(!base||!g)return null;
    const out=cloneCompareProject?.(base)||JSON.parse(JSON.stringify(base));
    const gid=g.id,ids=new Set(Array.isArray(g.layerIds)?g.layerIds:[]);
    out.layers=(out.layers||[]).filter(l=>l.sourceGroupId===gid||ids.has(l.id));
    if(!out.layers.length)return null;
    const cg=JSON.parse(JSON.stringify(g));cg.layerIds=out.layers.map(l=>l.id);cg.index=index;
    out.sourceGroups=[cg];out.projectId=g.sourceProjectId||g.name||out.projectId||`Compare Source ${index+1}`;out.displayName=g.name||out.projectId;
    out.__ardenixDocumentKind='gerber';out.__ardenixCompareSourceGroupId=gid;
    recomputeProjectSummary?.(out);ensureProjectSourceGroups?.(out);
    return out;
  }
  function viewerGerberSourcePair(base=project){
    if(!base||!Array.isArray(base.layers))return null;
    const groups=(ensureProjectSourceGroups?.(base)||base.sourceGroups||[]).filter(g=>g.importKind!=='drill'&&(base.layers||[]).some(l=>l.sourceGroupId===g.id));
    if(groups.length<2)return null;
    const reference=compareProjectFromViewerSource(base,groups[0],0),panel=compareProjectFromViewerSource(base,groups[1],1);
    return reference&&panel?{reference,panel,groups:groups.slice(0,2)}:null;
  }
  function seedGerberCompareFromViewerSources(base=project){
    const pair=viewerGerberSourcePair(base);if(!pair)return false;
    if(sourceGroupMoveState)cancelSourceGroupMove?.(false);if(manualOverlayState)stopManualOverlay?.(false);
    clearSharedCompare();compareReferenceProject=pair.reference;comparePanelProject=pair.panel;
    compareMapping={};for(const l of compareReferenceProject.layers||[])compareMapping[l.id]=compareDefaultMap(l);
    comparePanelMapping={};for(const l of comparePanelProject.layers||[])comparePanelMapping[l.id]=compareDefaultMap(l);
    compareOrientation={rotation:0,mirrorX:false,mirrorY:false,matrix:affineIdentity(),center:null};compareOrigins={reference:null,panel:null};compareStep='single';compareOverlaySession=null;
    analysis.gerber={status:'not-analyzed',reason:'Viewer içindeki ANA ve EK kaynaklar ayrı Compare slotlarına bağlandı.',updatedAt:nowIso()};dirty.gerber=false;
    capture('gerber');openComparePanel();msg(`İki Viewer kaynağı otomatik bağlandı: ANA → Tekli Kart (${pair.reference.layers.length} layer), EK → Üretici Paneli (${pair.panel.layers.length} layer).`);return true;
  }

  function setup(kind){
    captureViewerState?.();viewerProjectBeforeCompare=viewerStateSnapshot?.project||viewerProjectBeforeCompare||project;
    const exists=sessionExists(kind);activate(kind);
    if(!exists&&project){
      if(kind==='gerber'&&viewerDocumentKind?.()==='gerber'){
        if(seedGerberCompareFromViewerSources(viewerProjectBeforeCompare||project))return;
        compareCaptureSlot('reference',false);compareStep='panel';capture('gerber');openComparePanel();
        msg('Açık Gerber, Tekli Kart referansı olarak alındı. Üretici Paneli verisini yükle.');return;
      }
      if(kind==='stencil'){
        const slot=viewerDocumentKind?.()==='stencil'?'stencil':'pcb';stencilCaptureSlot(slot,false);stencilStep=slot==='stencil'?'pcb':'stencil';capture('stencil');openStencilComparePanel();
        msg(slot==='stencil'?'Açık Stencil, Elek kaynağı olarak alındı. PCB Paste verisini yükle.':'Açık Gerber, PCB Paste referansı olarak alındı. Stencil/Elek verisini yükle.');return;
      }
    }
    kind==='stencil'?openStencilComparePanel():openComparePanel();
  }
  function editMapping(kind){
    activate(kind);
    if(kind==='stencil'){stencilStep='pcb';openStencilComparePanel();msg('Mevcut Stencil Compare korunarak Paste Mapping düzenleme açıldı. Origin ve orientation silinmedi.');}
    else{compareStep='single';openComparePanel();msg('Mevcut Gerber Compare korunarak Layer Mapping düzenleme açıldı. Origin ve projeler silinmedi.');}
    capture(kind);
  }
  function resetAlignment(kind){
    if(!sessionExists(kind)){msg(`${kindTitle(kind)} oturumu bulunamadı.`);return;}
    activate(kind);compareOverlaySession=null;compareDiffItems=[];compareSelectedDiffId=null;compareMarkedRole=null;compareDiffDirty=true;
    if(kind==='stencil'){stencilOrigins={pcb:null,stencil:null};compareOrigins={reference:null,panel:null};stencilStep=stencilPcbProject?(stencilStencilProject?'pcb-origin':'stencil'):'pcb';openStencilComparePanel();}
    else{compareOrigins={reference:null,panel:null};compareStep=compareReferenceProject?(comparePanelProject?'single-origin':'panel'):'single';openComparePanel();}
    invalidateAnalysis(kind,'Alignment reset; overlay and difference results must be rebuilt.');capture(kind);syncRightPanelMode();msg(`${kindTitle(kind)} alignment sıfırlandı; dosyalar ve mapping korundu.`);
  }
  function resetOrientationOnly(){
    if(!sessionExists('stencil')){msg('Stencil Compare oturumu bulunamadı.');return;}
    activate('stencil');stencilOrientation={mirrorX:false,mirrorY:false,rotate:0};stencilOrigins.stencil=null;
    compareOverlaySession=null;compareDiffItems=[];compareDiffDirty=true;stencilStep=stencilPcbProject&&stencilStencilProject?'stencil-orient':'pcb';
    invalidateAnalysis('stencil','Orientation reset; stencil origin and analysis must be rebuilt.');capture('stencil');openStencilComparePanel();msg('Stencil orientation sıfırlandı; stencil origin yeniden seçilmeli.');
  }
  function actuallyNew(kind){
    activate(kind);clearSharedCompare();if(kind==='stencil')clearStencilCompare();
    stores[kind]=null;dirty[kind]=false;analysis[kind]={status:'not-analyzed',reason:'',updatedAt:null};activeKind=kind;
    if(viewerProjectBeforeCompare){project=viewerProjectBeforeCompare;active=project.layers?.[0]?.id||null;rebuildCanvasForSession({project,active});}
    kind==='stencil'?openStencilComparePanel():openComparePanel();capture(kind);msg(`${kindTitle(kind)} yeni ve temiz oturumla başlatıldı.`);
  }
  function actuallyClose(kind){
    if(currentKind()===kind){clearTransientUi();clearSharedCompare();if(kind==='stencil')clearStencilCompare();activeKind=null;
      const restore=stores[kind]?.baseProject||viewerProjectBeforeCompare||project;stores[kind]=null;dirty[kind]=false;analysis[kind]={status:'not-analyzed',reason:'',updatedAt:null};
      if(restore){project=restore;active=restore.layers?.[0]?.id||null;rebuildCanvasForSession({project,active});}
      setWorkspaceContext?.(viewerWorkspaceForKind?.(viewerDocumentKind?.()||'gerber')||'gerber-viewer',{reason:`${kindTitle(kind)} session closed`});
      syncRightPanelMode();updateWorkspaceModeLabel();
    }else{stores[kind]=null;dirty[kind]=false;analysis[kind]={status:'not-analyzed',reason:'',updatedAt:null};}
    updateMenuState();msg(`${kindTitle(kind)} oturumu kapatıldı.`);
  }

  function cancelDraft(kind){
    if(compareMenuPhase(kind)!=='setup'){msg(`${kindTitle(kind)} kurulumu açık değil.`);return;}
    promptAction(kind,'close');
  }

  function promptAction(kind,action){
    const exists=sessionExists(kind),isDirty=(currentKind()===kind?dirty[kind]:!!stores[kind]?.dirty);
    const run=action==='new'?()=>actuallyNew(kind):()=>actuallyClose(kind);
    if(!exists){if(action==='new')actuallyNew(kind);else msg(`${kindTitle(kind)} oturumu bulunamadı.`);return;}
    if(!isDirty){run();return;}
    showPrompt(kind,action,run);
  }
  function hidePrompt(){const p=qs('#compareSessionPrompt');if(p)p.hidden=true;}
  function showPrompt(kind,action,run){
    const p=qs('#compareSessionPrompt');if(!p)return;
    qs('#compareSessionPromptEyebrow').textContent=kindTitle(kind).toUpperCase();
    qs('#compareSessionPromptTitle').textContent=action==='new'?'Yeni Karşılaştırma':'Oturumu Kapat';
    qs('#compareSessionPromptText').textContent=action==='new'?'Mevcut karşılaştırma oturumu sıfırlanacak. Yeni karşılaştırmaya başlamadan önce projeyi kaydetmek ister misiniz?':'Mevcut karşılaştırma oturumu kapatılacak. Kapatmadan önce projeyi kaydetmek ister misiniz?';
    qs('#compareSessionPromptMeta').textContent=sessionSummary(kind);p.hidden=false;
    const cancel=()=>hidePrompt();qs('#compareSessionPromptCancel').onclick=cancel;qs('#compareSessionPromptClose').onclick=cancel;
    qs('#compareSessionPromptDiscard').onclick=()=>{hidePrompt();run();};
    qs('#compareSessionPromptSave').onclick=async()=>{
      const btn=qs('#compareSessionPromptSave');btn.disabled=true;btn.textContent='Kaydediliyor...';
      try{const ok=await saveWorkspace(false);if(ok){markSaved();hidePrompt();run();}}
      finally{btn.disabled=false;btn.textContent='Projeyi Kaydet ve Devam Et';}
    };
  }

  function clearAllSessionStores(){
    stores.gerber=null;stores.stencil=null;dirty.gerber=false;dirty.stencil=false;
    analysis.gerber={status:'not-analyzed',reason:'',updatedAt:null};analysis.stencil={status:'not-analyzed',reason:'',updatedAt:null};
    activeKind=null;viewerProjectBeforeCompare=null;updateMenuState();
  }
  function dirtyKinds(){return ['gerber','stencil'].filter(k=>sessionExists(k)&&dirty[k]);}
  function projectActionTitle(action){return action==='new'?'Yeni Proje':action==='open-workspace'?'Proje Aç':action==='open-folder'?'Klasör Aç':action==='import-stencil'?'Stencil / Elek İçe Aktar':'Dosya Aç';}
  function viewerNeedsSave(){return !!window.ArdenixViewerDocumentSafety?.needsSave?.();}
  function showProjectActionPrompt(action,run){
    const kinds=dirtyKinds(),viewerDirty=viewerNeedsSave();if(!kinds.length&&!viewerDirty){run();return;}
    const p=qs('#compareSessionPrompt');if(!p)return;
    qs('#compareSessionPromptEyebrow').textContent='PROJE GÜVENLİĞİ';
    qs('#compareSessionPromptTitle').textContent=projectActionTitle(action);
    qs('#compareSessionPromptText').textContent='Açık projede kaydedilmemiş çalışma var. Devam etmeden önce projeyi kaydetmek ister misiniz?';
    const meta=[];if(viewerDirty)meta.push(`Viewer: ${workspaceProjectLabel?.()||project?.projectId||'Açık proje'} · Kaydedilmedi`);meta.push(...kinds.map(k=>sessionSummary(k)));
    qs('#compareSessionPromptMeta').textContent=meta.join(' | ');p.hidden=false;
    const cancel=()=>hidePrompt();qs('#compareSessionPromptCancel').onclick=cancel;qs('#compareSessionPromptClose').onclick=cancel;
    qs('#compareSessionPromptDiscard').onclick=()=>{hidePrompt();window.ArdenixViewerDocumentSafety?.markSaved?.();run();};
    qs('#compareSessionPromptSave').onclick=async()=>{
      const btn=qs('#compareSessionPromptSave');btn.disabled=true;btn.textContent='Kaydediliyor...';
      try{const ok=await saveWorkspace(false);if(ok){markSaved();window.ArdenixViewerDocumentSafety?.markSaved?.();hidePrompt();run();}}
      finally{btn.disabled=false;btn.textContent='Projeyi Kaydet ve Devam Et';}
    };
  }
  window.addEventListener('beforeunload',e=>{if(!dirtyKinds().length&&!viewerNeedsSave())return;e.preventDefault();e.returnValue='';});

  const baseRunMenuAction=runMenuAction;
  runMenuAction=function(action){
    if(String(action).startsWith('compare-')&&!ardenixRequireFeature('compare.gerber','Gerber Compare modu'))return;
    if(String(action).startsWith('stencil-')&&!ardenixRequireFeature('compare.stencil','Stencil Compare modu'))return;
    const gate=actionAllowed(action);if(gate&&gate.ok===false){msg(gate.reason);return;}
    if(['new','open','open-files','open-folder','open-workspace','import-stencil'].includes(action)&&(dirtyKinds().length||viewerNeedsSave())){
      showProjectActionPrompt(action,()=>{if(action==='new')clearAllSessionStores();baseRunMenuAction(action);});return;
    }
    if(action==='new'){clearAllSessionStores();baseRunMenuAction(action);return;}
    const handled={
      'compare-resume':()=>resume('gerber'),'compare-setup':()=>setup('gerber'),'compare-cancel-draft':()=>cancelDraft('gerber'),'compare-edit-mapping':()=>editMapping('gerber'),'compare-new':()=>promptAction('gerber','new'),'compare-reset-alignment':()=>resetAlignment('gerber'),'compare-close-session':()=>promptAction('gerber','close'),
      'stencil-resume':()=>resume('stencil'),'stencil-setup':()=>setup('stencil'),'stencil-cancel-draft':()=>cancelDraft('stencil'),'stencil-edit-mapping':()=>editMapping('stencil'),'stencil-new':()=>promptAction('stencil','new'),'stencil-reset-orientation':()=>resetOrientationOnly(),'stencil-reset-alignment':()=>resetAlignment('stencil'),'stencil-close-session':()=>promptAction('stencil','close')
    };
    if(handled[action]){handled[action]();return;}
    if(action==='compare-open'||action==='compare-layer-map'){setup('gerber');return;}
    if(action==='stencil-open'){setup('stencil');return;}
    if(action.startsWith('compare-')&&['compare-overlay','compare-diff','compare-blink'].includes(action))activate('gerber');
    if(action.startsWith('stencil-')&&!action.startsWith('stencil-edit-')&&!action.startsWith('stencil-review-'))activate('stencil');
    return baseRunMenuAction(action);
  };
  const baseSwitchWorkspaceModule=switchWorkspaceModule;
  switchWorkspaceModule=function(mode){
    if(mode==='viewer'){
      const k=currentKind();if(k)capture(k);clearTransientUi();compareOverlaySession=null;activeKind=null;
      if(restoreViewerState?.()){syncRightPanelMode();updateWorkspaceModeLabel();msg('Viewer görünümüne dönüldü; Compare oturumları bellekte korundu.');return;}
      const restore=stores[k]?.baseProject||viewerProjectBeforeCompare||project;if(restore){project=restore;active=restore.layers?.[0]?.id||null;rebuildCanvasForSession({project,active});}
      setWorkspaceContext?.(viewerWorkspaceForKind?.(viewerDocumentKind?.()||'gerber')||'gerber-viewer',{reason:'Compare session viewer fallback'});syncRightPanelMode();updateWorkspaceModeLabel();msg('Viewer görünümüne dönüldü; Compare oturumları bellekte korundu.');return;
    }
    if(mode==='compare'){
      if(!workspaceIsCompare?.()&&viewerDocumentKind?.()==='stencil'){msg('Stencil Viewer dokümanı Gerber Compare ile kullanılamaz. Stencil Compare kullan.');return;}
      captureViewerState?.();viewerProjectBeforeCompare=viewerStateSnapshot?.project||project;
      if(!sessionExists('gerber')&&project&&viewerDocumentKind?.()==='gerber'){
        activate('gerber');
        if(seedGerberCompareFromViewerSources(viewerProjectBeforeCompare||project))return;
        compareCaptureSlot('reference',false);compareStep='panel';capture('gerber');openComparePanel();msg('Aktif Gerber, Single / Golden Source olarak Gerber Compare oturumuna bağlandı.');return;
      }
      resume('gerber')||setup('gerber');return;
    }
    if(mode==='stencil'){
      captureViewerState?.();viewerProjectBeforeCompare=viewerStateSnapshot?.project||project;
      if(!sessionExists('stencil')&&project){
        activate('stencil');const slot=viewerDocumentKind?.()==='stencil'?'stencil':'pcb';stencilCaptureSlot(slot,false);stencilStep=slot==='stencil'?'pcb':'stencil';capture('stencil');openStencilComparePanel();
        msg(slot==='stencil'?'Aktif Stencil Viewer datası Elek slotuna bağlandı. PCB Paste kaynağını yükle.':'Aktif Gerber, PCB Paste referansı olarak Stencil Compare oturumuna bağlandı.');return;
      }
      resume('stencil')||setup('stencil');return;
    }
    if(mode==='pcb3d'){const a=workspaceActionAllowed?.('pcb-3d')||{ok:true};if(!a.ok){msg(a.reason);return;}window.openPcb3DPanel?.();return;}
    if(mode==='ar'){if(workspaceIsCompare?.()||viewerDocumentKind?.()!=='gerber'){msg('AR yalnızca Gerber Viewer içinde açılabilir.');return;}window.openPcb3DPanel?.();msg('AR Vision, 3D/AR paneli üzerinden açılır.');return;}
    return baseSwitchWorkspaceModule(mode);
  };

  // Mark mutations without changing the established workflow.
  const baseCompareCaptureSlot=compareCaptureSlot;compareCaptureSlot=function(...a){activeKind='gerber';const r=baseCompareCaptureSlot(...a);mark('gerber');capture('gerber');return r;};
  const baseCompareSetMapping=compareSetMapping;compareSetMapping=function(...a){
    activeKind='gerber';const before=JSON.stringify({a:compareMapping,b:comparePanelMapping});const r=baseCompareSetMapping(...a);const after=JSON.stringify({a:compareMapping,b:comparePanelMapping});
    if(before!==after)invalidateAnalysis('gerber','Layer mapping changed; origins were preserved, overlay/difference must be rebuilt.');
    capture('gerber');return r;
  };
  const baseCompareClearSlot=compareClearSlot;compareClearSlot=function(...a){activeKind='gerber';const r=baseCompareClearSlot(...a);mark('gerber');capture('gerber');return r;};
  const baseCompareCanvasPick=compareCanvasPick;compareCanvasPick=function(...a){const r=baseCompareCanvasPick(...a);if(r){mark(currentKind()||'gerber');capture(currentKind()||'gerber');}return r;};
  const baseCompareApplyOverlay=compareApplyOverlay;compareApplyOverlay=function(options={}){const kind=options.kind==='stencil'?'stencil':'gerber';activeKind=kind;const r=baseCompareApplyOverlay(options);if(compareOverlaySession?.active){setWorkspaceContext?.(kind==='stencil'?'stencil-compare':'gerber-compare',{reason:'Compare overlay activated'});setAnalysisState(kind,'overlay-ready','Overlay is current; difference analysis may still be pending.');mark(kind);capture(kind);}return r;};
  const baseCompareSetViewMode=compareSetViewMode;compareSetViewMode=function(...a){const r=baseCompareSetViewMode(...a);mark(currentKind()||'gerber');capture(currentKind()||'gerber');return r;};
  const baseStencilCaptureSlot=stencilCaptureSlot;stencilCaptureSlot=function(...a){activeKind='stencil';const r=baseStencilCaptureSlot(...a);mark('stencil');capture('stencil');return r;};
  const baseStencilSetMapping=stencilSetMapping;stencilSetMapping=function(...a){
    activeKind='stencil';const before=JSON.stringify({a:stencilPcbMapping,b:stencilStencilMapping,role:stencilPasteRole});const r=baseStencilSetMapping(...a);const after=JSON.stringify({a:stencilPcbMapping,b:stencilStencilMapping,role:stencilPasteRole});
    if(before!==after)invalidateAnalysis('stencil','Paste mapping changed; origins/orientation were preserved, overlay/difference must be rebuilt.');
    capture('stencil');return r;
  };
  const baseStencilClearSlot=stencilClearSlot;stencilClearSlot=function(...a){activeKind='stencil';const r=baseStencilClearSlot(...a);mark('stencil');capture('stencil');return r;};
  const baseStencilSetOrientation=stencilSetOrientation;stencilSetOrientation=function(...a){activeKind='stencil';const before=JSON.stringify(stencilOrientation);const r=baseStencilSetOrientation(...a);if(before!==JSON.stringify(stencilOrientation))invalidateAnalysis('stencil','Stencil orientation changed; stencil origin and analysis must be refreshed.',{dropOverlay:true});mark('stencil');capture('stencil');return r;};
  const baseStencilSetRotation=stencilSetRotation;stencilSetRotation=function(...a){activeKind='stencil';const before=Number(stencilOrientation?.rotate)||0;const r=baseStencilSetRotation(...a);if(before!==(Number(stencilOrientation?.rotate)||0))invalidateAnalysis('stencil','Stencil rotation changed; stencil origin and analysis must be refreshed.',{dropOverlay:true});mark('stencil');capture('stencil');return r;};
  const baseStencilResetOrientation=stencilResetOrientation;stencilResetOrientation=function(...a){activeKind='stencil';const r=baseStencilResetOrientation(...a);mark('stencil');capture('stencil');return r;};

  function wrapCompareViewMutation(name){
    const base=window[name];if(typeof base!=='function')return;
    window[name]=function(...args){const r=base(...args);const k=currentKind()||'gerber';mark(k);capture(k);return r;};
  }
  ['toggleCompareRole','toggleCompareChild','setCompareChildColor','compareSetAll','compareOnlySide','compareSoloRole','compareSoloKind'].forEach(wrapCompareViewMutation);
  if(typeof compareRebuildDiffList==='function'){
    const baseCompareRebuildDiffList=compareRebuildDiffList;
    compareRebuildDiffList=function(...a){const k=currentKind()||'gerber';setAnalysisState(k,'analyzing','Difference analysis is running.');const r=baseCompareRebuildDiffList(...a);const settle=()=>{if(compareDiffBusy){setTimeout(settle,40);return;}setAnalysisState(k,'ready',`${compareDiffItems?.length||0} grouped difference item(s) available.`);mark(k);capture(k);};setTimeout(settle,50);return r;};
  }

  const baseOpenProjectPackage=openProjectPackage;
  openProjectPackage=function(ws,...rest){
    if(ws?.embeddedProject&&Array.isArray(ws.embeddedProject.layers)&&ws.embeddedProject.layers.length)clearAllSessionStores();
    return baseOpenProjectPackage(ws,...rest);
  };

  const baseLoadProject=loadProject;
  loadProject=function(j,opt={}){
    const isCompareSlot=!!pendingCompareSlot||!!pendingStencilSlot;
    const replacingMainProject=!isCompareSlot&&!opt?.preserveWorkspace;
    if(replacingMainProject&&project&&j!==project)clearAllSessionStores();
    const r=baseLoadProject(j,opt);if(!isCompareSlot)captureViewerState?.();return r;
  };

  // Persist both compare sessions in .arxcam.
  function serializableSession(s){
    if(!s)return null;
    return JSON.parse(JSON.stringify(s,(key,value)=>{
      if(typeof key==='string'&&key.startsWith('_'))return undefined;
      if(typeof value==='function')return undefined;
      return value;
    }));
  }
  const baseWorkspaceState=workspaceState;
  workspaceState=function(){const k=currentKind();if(k)capture(k);const ws=baseWorkspaceState();if(ws){ws.compareSessions={gerber:serializableSession(stores.gerber),stencil:serializableSession(stores.stencil),activeKind:k,version:2,savedAt:nowIso()};ws.workspaceContext={version:1,activeWorkspace,document:{kind:viewerDocumentKind?.()||'gerber',sourceRole:activeDocument?.sourceRole||'viewer-gerber',renderProfile:activeDocument?.renderProfile||'pcb'}};}return ws;};
  function safePoint(p){return p&&Number.isFinite(Number(p.x))&&Number.isFinite(Number(p.y))?{...p,x:Number(p.x),y:Number(p.y)}:null;}
  function validateSession(kind,input){
    const warnings=[];if(!isPlainObject(input))return {session:null,warnings:[`${kindTitle(kind)} session is not an object.`]};
    const s=input;if(s.kind&&s.kind!==kind)warnings.push(`Session kind corrected from ${s.kind} to ${kind}.`);s.kind=kind;s.dirty=false;
    if(!isPlainObject(s.shared)){s.shared={};warnings.push('Shared compare state was missing.');}
    s.shared.mapping=isPlainObject(s.shared.mapping)?s.shared.mapping:{};s.shared.panelMapping=isPlainObject(s.shared.panelMapping)?s.shared.panelMapping:{};
    s.shared.origins={reference:safePoint(s.shared.origins?.reference),panel:safePoint(s.shared.origins?.panel)};
    s.shared.diffItems=Array.isArray(s.shared.diffItems)?s.shared.diffItems:[];s.shared.diffBusy=false;
    if(s.shared.overlay&&(!s.shared.referenceProject||!s.shared.panelProject)){
      s.shared.overlay=null;s.shared.diffItems=[];s.shared.diffDirty=true;warnings.push('Incomplete overlay was removed because source projects were missing.');
    }
    if(kind==='stencil'){
      if(!isPlainObject(s.stencil)){s.stencil={};warnings.push('Stencil state was missing.');}
      s.stencil.pcbMapping=isPlainObject(s.stencil.pcbMapping)?s.stencil.pcbMapping:{};s.stencil.stencilMapping=isPlainObject(s.stencil.stencilMapping)?s.stencil.stencilMapping:{};
      s.stencil.orientation={mirrorX:!!s.stencil.orientation?.mirrorX,mirrorY:!!s.stencil.orientation?.mirrorY,rotate:[0,90,180,270].includes(Number(s.stencil.orientation?.rotate))?Number(s.stencil.orientation.rotate):0};
      s.stencil.origins={pcb:safePoint(s.stencil.origins?.pcb),stencil:safePoint(s.stencil.origins?.stencil)};s.stencil.engineeringProfile=isPlainObject(s.stencil.engineeringProfile)?s.stencil.engineeringProfile:{};
    }
    const a=isPlainObject(s.analysis)?s.analysis:{status:'not-analyzed',reason:'',updatedAt:null};
    const allowed=['not-analyzed','stale','analyzing','overlay-ready','ready'];
    s.analysis={status:allowed.includes(a.status)?a.status:'not-analyzed',reason:String(a.reason||''),updatedAt:a.updatedAt||null};
    if(!s.baseProject&&!s.project&&!s.shared.referenceProject&&kind==='gerber')warnings.push('Gerber session has no base/reference project.');
    if(!s.baseProject&&!s.project&&!s.stencil?.pcbProject&&kind==='stencil')warnings.push('Stencil session has no base/PCB project.');
    return {session:s,warnings};
  }
  const baseApplyWorkspace=applyWorkspace;
  applyWorkspace=function(ws,...rest){
    const r=baseApplyWorkspace(ws,...rest);
    if(ws?.workspaceContext?.document){const d=ws.workspaceContext.document,kind=d.kind==='stencil'?'stencil':'gerber';activeDocument=createDocumentContext(kind,project,d.sourceRole);activeDocument.renderProfile=d.renderProfile||(kind==='stencil'?'metal-stencil':'pcb');if(project){project.__ardenixDocumentKind=kind;project.__ardenixSourceRole=activeDocument.sourceRole;project.__ardenixRenderProfile=activeDocument.renderProfile;}setWorkspaceContext?.(viewerWorkspaceForKind(kind),{reason:'workspace document context restored'});captureViewerState?.();}
    if(ws?.compareSessions && (ws.compareSessions.gerber || ws.compareSessions.stencil)){
      const allWarnings=[];
      const sessionVersion=Number(ws.compareSessions.version||1);
      if(sessionVersion>2)allWarnings.push(`Compare session version ${sessionVersion} is newer than supported version 2; compatible fields were normalized.`);
      for(const kind of ['gerber','stencil']){
        const raw=ws.compareSessions[kind];
        if(raw){const checked=validateSession(kind,raw);stores[kind]=checked.session;allWarnings.push(...checked.warnings.map(x=>`${kindShort(kind)}: ${x}`));}
        else stores[kind]=null;
        dirty[kind]=false;if(stores[kind]){stores[kind].dirty=false;analysis[kind]={...stores[kind].analysis};}else analysis[kind]={status:'not-analyzed',reason:'',updatedAt:null};
      }
      clearTransientUi();activeKind=null;updateMenuState();
      msg(allWarnings.length?`Compare sessions restored with ${allWarnings.length} validation warning(s): ${allWarnings.join(' | ')}`:'Gerber and Stencil Compare sessions restored and validated. Resume Compare ile devam edebilirsin.');
    }return r;
  };
  const baseCompleteWorkspaceSave=completeWorkspaceSave;completeWorkspaceSave=function(...a){const r=baseCompleteWorkspaceSave(...a);markSaved();return r;};
  const baseDownloadWorkspaceFallback=downloadWorkspaceFallback;downloadWorkspaceFallback=function(...a){const r=baseDownloadWorkspaceFallback(...a);markSaved();return r;};

  // Test/read-only API used by the packaged browser regression tests.
  window.ArdenixCompareSessions={
    state:()=>({activeKind,dirty:{...dirty},analysis:{gerber:cloneAnalysis('gerber'),stencil:cloneAnalysis('stencil')},gerber:stores.gerber?sessionSummary('gerber'):null,stencil:stores.stencil?sessionSummary('stencil'):null,gerberExists:sessionExists('gerber'),stencilExists:sessionExists('stencil'),gerberPhase:compareMenuPhase('gerber'),stencilPhase:compareMenuPhase('stencil')}),
    capture:()=>capture(),resume,setup,editMapping,newSession:k=>actuallyNew(k),resetAlignment,markSaved,invalidateAnalysis,dirtyKinds,validateSession,mark,actionAllowed,refreshMenus:updateMenuState,cancelDraft,
    seed(kind,data={}){
      activate(kind);
      if(kind==='gerber'){
        compareReferenceProject=data.referenceProject||compareReferenceProject;comparePanelProject=data.panelProject||comparePanelProject;
        compareMapping=data.mapping||compareMapping;comparePanelMapping=data.panelMapping||comparePanelMapping;compareOrigins=data.origins||compareOrigins;compareStep=data.step||compareStep;
      }else{
        stencilPcbProject=data.pcbProject||stencilPcbProject;stencilStencilProject=data.stencilProject||stencilStencilProject;
        stencilPcbMapping=data.pcbMapping||stencilPcbMapping;stencilStencilMapping=data.stencilMapping||stencilStencilMapping;stencilOrigins=data.origins||stencilOrigins;stencilStep=data.step||stencilStep;
      }
      mark(kind);return capture(kind);
    }
  };
  updateMenuState();
})();
