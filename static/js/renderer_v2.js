(() => {
  'use strict';
  const VERSION='2.4.7', $=id=>document.getElementById(id);
  const main=$('cam'), wrap=main?.parentElement, button=$('rendererV2Btn'), badge=$('rendererV2Status');
  if(!main||!wrap)return;
  const glCanvas=document.createElement('canvas');glCanvas.id='ardenixRendererV2Canvas';glCanvas.setAttribute('aria-hidden','true');wrap.insertBefore(glCanvas,main);
  let gl=null,programs=null,inspectionPrograms=null,thinAssistProgram=null,target=null,worker=null,loadToken=0,currentProject=null;
  const state={wanted:localStorage.getItem('ardenix.renderer.v2')!=='legacy',ready:false,presenting:false,busy:false,error:'',projectKey:'',layers:new Map(),objectCount:0,modeledCount:0,unsupported:0,windingRegions:0,gpuBytes:0,drawCalls:0,directLayers:0,compositeLayers:0,overlapMode:false,contextLosses:0,buildMs:0,lastFrameMs:0};
  const MASK=new Float32Array([1,1,1,1]);
  // Alpha 5.2.6: multi-source GPU enabled by default. WeakMap provenance cannot be forged by an
  // embedded workspace. Verified rigid edits retain the original binary + matrix.
  const experimental=true;
  let multiProject=false,multiReason='',multiGeneration=0;
  const provenance=new WeakMap();
  // Multi-source mask FBOs only. The stable renderer never allocates these.
  let sourceMasks=null,sourceMaskProgram=null,sourceMaskHits=0,sourceMaskBuilds=0,sourceOverlayActive=false;
  function registerImportedLayers(incoming,live){
    if(!validJob(incoming?.jobId)||!Array.isArray(live)||incoming.layers?.length!==live.length)return;
    for(let i=0;i<live.length;i++){const src=incoming.layers[i],ui=live[i];if(!src||!ui||Number(src.geometryRevision||0)!==0||Number(ui.geometryRevision||0)!==0||!src.id||!Array.isArray(ui.objects))continue;provenance.set(ui,{job:String(incoming.jobId),id:String(src.id),objects:ui.objects,count:ui.objects.length,revision:0,matrix:null});}
  }
  function multiPlan(p){
    if(!p?.layers?.length)return null;
    const jobs=new Map(),ids=new Set();let total=0;
    if((p.sourceGroups||[]).length>4)throw Error('GPU sınırı: 4 kaynak');
    for(const ui of p.layers){const o=provenance.get(ui);if(!o||o.objects!==ui.objects||o.count!==ui.objects?.length||Number(ui.geometryRevision||0)!==o.revision)throw Error('Doğrulanmamış canlı/yerel geometri; mevcut motor kullanılacak');
      if(ids.has(String(ui.id)))throw Error('Tekrarlanan katman kimliği');ids.add(String(ui.id));total+=o.count;
      if(!jobs.has(o.job))jobs.set(o.job,[]);jobs.get(o.job).push({sourceId:o.id,id:String(ui.id),count:o.count});}
    if(total>500000||jobs.size>4)throw Error('GPU sınırı: 500.000 obje / 4 binary iş');
    return [...jobs].map(([job,layers])=>({job,layers}));
  }
  const basePrefix=()=>String(window.__ARDENIX_BASE_PATH__||'').replace(/\/+$/,'');
  function startMulti(p){
    let plan;try{plan=multiPlan(p);if(!plan?.length)throw Error('Kaynak binary bilgisi yok');}catch(e){multiReason=e.message;setUi('fallback','Live Geometry',multiReason);return false;}
    const key=projectKey(p),token=++loadToken,generation=++multiGeneration;currentProject=p;
    if(worker)try{worker.terminate()}catch(_){}worker=null;dispose();multiProject=true;state.projectKey=key;state.busy=true;state.error='';multiReason='Kaynak binary verileri hazırlanıyor';setUi('busy','Multi GPU hazırlanıyor',multiReason);
    if(!ensureGl()||gl.isContextLost()){fallback('WebGL2 context kullanılamıyor');return false;}
    let index=0,started=performance.now(),all={layers:[],objectCount:0,modeledCount:0,unsupportedCount:0,windingRegions:0,buildMs:0},idleTimer=0;
    const clearIdle=()=>{if(idleTimer){if(typeof clearTimeout==='function')clearTimeout(idleTimer);idleTimer=0;}};
    const fail=e=>{clearIdle();if(token!==loadToken||generation!==multiGeneration)return;multiReason=String(e);fallback(multiReason);dispose();};
    const armIdle=()=>{clearIdle();idleTimer=setTimeout(()=>{if(token===loadToken&&generation===multiGeneration&&state.busy&&multiProject)fail('GPU hazırlığı zaman aşımı');},90000);};
    const next=()=>{if(token!==loadToken||generation!==multiGeneration)return;if(index===plan.length){clearIdle();if(key!==projectKey(p)){fail('Geometri hazırlık sırasında değişti');return;}all.buildMs=performance.now()-started;try{worker?.terminate()}catch(_){}worker=null;multiReason='Çoklu kaynak GPU hazır';install(p,all);return;}
      armIdle();
      const entry=plan[index],bp=basePrefix(),base=new URL(location.href),url=(path)=>new URL(bp+path+'?job='+encodeURIComponent(entry.job),base).href;
      worker.postMessage({type:'binary',token,expectedJob:entry.job,manifestUrl:url('/api/job-render-manifest'),binaryUrl:url('/api/job-render-binary'),tessellatorUrl:new URL(bp+'/static/js/renderer_v2_tessellator.js?v=100alpha492',base).href});};
    armIdle();
    try{worker=createWorker();}catch(e){fail(e.message);return false;}worker.onerror=e=>fail(e.message||'GPU Worker hatası');worker.onmessage=e=>{const m=e.data||{};if(m.token!==token||token!==loadToken||generation!==multiGeneration)return;
      if(m.type==='progress'){armIdle();setUi('busy',`Multi GPU ${index+1}/${plan.length}`,m.text);return;}if(m.type==='error'){fail(m.error);return;}if(m.type!=='ready')return;
      try{const entry=plan[index],data=m.project,byId=new Map(data.layers.map(l=>[String(l.id),l]));if(byId.size!==data.layers.length)throw Error('Binary katman kimliği tekrarı');
        for(const item of entry.layers){const l=byId.get(item.sourceId);if(!l||l.objectCount!==item.count||l.modeledCount!==item.count||l.unsupportedCount)throw Error('Kaynak geometri bütünlüğü reddedildi: '+item.id);
          all.layers.push({...l,id:item.id});all.objectCount+=l.objectCount;all.modeledCount+=l.modeledCount;all.windingRegions+=l.windingRegions||0;}
        index++;next();}catch(err){fail(err.message);}};try{next();}catch(e){fail(e.message);return false;}return true;
  }

  function setUi(mode,text,title=''){
    if(button){button.classList.toggle('on',mode==='ready');button.classList.toggle('busy',mode==='busy');button.classList.toggle('fallback',mode==='fallback');button.setAttribute('aria-pressed',String(state.wanted));button.title=title||text;}
    if(badge){badge.className=`rendererV2Status ${mode}`;badge.textContent=text;badge.title=title||text;}
  }
  function projectKey(p){return p?`${p.projectId||''}|${p.jobId||''}|${p.summary?.objectCount||0}|${(p.layers||[]).map(l=>`${l.id}:${l.objectCount||l.objects?.length||0}:r${Number(l.geometryRevision)||0}`).join('|')}`:''}
  function validJob(job){return /^[0-9a-f]{12}$/i.test(String(job||''))}
  function ensureGl(){
    if(gl)return true;
    try{gl=glCanvas.getContext('webgl2',{alpha:false,antialias:false,depth:false,stencil:true,desynchronized:true,powerPreference:'high-performance',preserveDrawingBuffer:false});}catch(_){}
    if(!gl){fallback('WebGL2 kullanılamıyor');return false}if((gl.getParameter(gl.STENCIL_BITS)||0)<8){fallback('GPU stencil buffer kullanılamıyor');return false}
    try{programs=makePrograms(gl);target=makeTarget(gl);}catch(e){fallback(`Shader kurulamadı: ${e.message}`);return false}
    glCanvas.addEventListener('webglcontextlost',e=>{e.preventDefault();state.contextLosses++;fallback('GPU context kaybedildi')});
    glCanvas.addEventListener('webglcontextrestored',()=>{try{inspectionPrograms=null;thinAssistProgram=null;sourceMaskProgram=null;sourceMasks=null;sourceOverlayActive=false;state.layers.clear();programs=makePrograms(gl);target=makeTarget(gl);state.error='';const nextProject=currentProject||window.project;if(state.wanted&&nextProject){setProject(nextProject,true)}}catch(e){fallback(`GPU context geri yüklenemedi: ${e.message}`)}});
    return true;
  }
  function canPresent(p=window.project){
    if(!state.wanted||!state.ready||!p||state.projectKey!==projectKey(p))return false;
    try{if(typeof window.ardenixRendererV2ModeEligible==='function'&&!window.ardenixRendererV2ModeEligible())return false;}catch(_){return false}
    return true;
  }
  function modeEligible(){try{return typeof window.ardenixRendererV2ModeEligible!=='function'||window.ardenixRendererV2ModeEligible()}catch(_){return false}}
  function ownsProject(p=currentProject){return !!(state.wanted&&p&&state.projectKey===projectKey(p))}
  function isPreparing(p=currentProject){return !!(!multiProject&&ownsProject(p)&&state.busy&&modeEligible())}
  function needsLegacy(p=currentProject){return !!(ownsProject(p)&&(!modeEligible()||(!state.ready&&(multiProject||!state.busy))))}
  function setPresenting(value){const was=state.presenting;state.presenting=!!value;wrap.classList.toggle('rendererV2Presenting',state.presenting);if(!state.presenting){glCanvas.style.display='';sourceOverlayActive=false;}if(state.presenting&&!was)try{window.ardenixRendererV2Activated?.()}catch(_){} }
  function dispose(){
    if(gl)for(const layer of state.layers.values())for(const batch of layer.batches||[]){if(batch.primitiveBuffer)gl.deleteBuffer(batch.primitiveBuffer);if(batch.polygonBuffer)gl.deleteBuffer(batch.polygonBuffer);if(batch.windingBuffer)gl.deleteBuffer(batch.windingBuffer);if(batch.primitiveVao)gl.deleteVertexArray(batch.primitiveVao);if(batch.polygonVao)gl.deleteVertexArray(batch.polygonVao);if(batch.windingVao)gl.deleteVertexArray(batch.windingVao)}
    releaseSourceMasks();state.layers.clear();state.ready=false;state.objectCount=state.modeledCount=state.unsupported=state.windingRegions=state.gpuBytes=0;setPresenting(false);
  }
  function fallback(reason){if(multiProject){multiReason=String(reason||'GPU fallback');try{if(gl){gl.bindFramebuffer(gl.FRAMEBUFFER,null);gl.disable(gl.STENCIL_TEST);gl.disable(gl.SCISSOR_TEST);gl.colorMask(true,true,true,true);gl.activeTexture(gl.TEXTURE1);gl.bindTexture(gl.TEXTURE_2D,null);gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,null);}}catch(_){}}if(worker)try{worker.terminate()}catch(_){}worker=null;state.error=String(reason||'Renderer V2 fallback');state.busy=false;state.ready=false;setPresenting(false);setUi('fallback','Legacy',`Renderer V2 güvenli dönüş: ${state.error}`);console.warn('[Ardenix Renderer V2]',state.error);if(multiProject)dispose();try{window.ardenixRendererV2RequestLegacy?.(state.error)}catch(_){} }
  function disable(remember=true){state.wanted=false;if(remember)localStorage.setItem('ardenix.renderer.v2','legacy');setPresenting(false);setUi('fallback','Legacy','Uyumluluk render motoru etkin');try{window.ardenixRendererV2RequestLegacy?.('V2 kullanıcı tarafından kapatıldı')}catch(_){}try{window.draw?.()}catch(_){}return snapshot()}
  function enable(remember=true){state.wanted=true;if(remember)localStorage.setItem('ardenix.renderer.v2','v2');setUi(state.busy?'busy':state.ready?'ready':'busy',state.ready?'V2 doğrulandı':'V2 hazırlanıyor');if(currentProject)setProject(currentProject,true);return snapshot()}
  function toggle(){return state.wanted?disable():enable()}
  button?.addEventListener('click',toggle);

  function setProject(p,force=false){
    if(multiProject&&!p)multiReason='Güncel geometri için mevcut motor; GPU verisi emekli edildi';
    currentProject=p||null;multiProject=false;
    // A source append invalidates the original server-side GPU binary. Retire
    // its V2 canvas immediately, before showing the multi-source preview.
    // Only this hand-off changes; the single-project present() hot path stays
    // byte-for-byte unchanged.
    if(!p){++loadToken;if(worker)try{worker.terminate()}catch(_){}worker=null;dispose();state.projectKey='';state.busy=false;setUi('fallback','Legacy','Çoklu kaynak görüntüleme');return false;}
    // Geometry Worker V2 can only tessellate the immutable upload binary.
    // Multi-source GPU can reuse original binary only for provenance-verified rigid edits.
    if(experimental&&state.wanted&&(p.sourceGroups||[]).length>1){
      ++loadToken;if(worker)try{worker.terminate()}catch(_){}worker=null;dispose();state.projectKey='';state.busy=false;return startMulti(p);
    }
    if((p.layers||[]).some(l=>(Number(l.geometryRevision)||0)>0)||(p.sourceGroups||[]).length>1){
      if(experimental&&(p.sourceGroups||[]).length>1)multiReason='Dönüştürülmüş geometri: mevcut motor';
      ++loadToken;if(worker)try{worker.terminate()}catch(_){}worker=null;
      dispose();state.projectKey='';state.busy=false;setUi('fallback','Live Geometry','Dönüştürülmüş katman için güncel geometri çizimi');return false;
    }
    const key=projectKey(p);if(!state.wanted)return false;if(!force&&state.ready&&state.projectKey===key)return true;
    const token=++loadToken;if(worker)try{worker.terminate()}catch(_){}worker=null;
    dispose();state.projectKey=key;state.busy=true;state.error='';setUi('busy','V2 hazırlanıyor','Parser çıktısı GPU geometrisine çevriliyor');
    if(!ensureGl())return false;
    if(!validJob(p.jobId)){fallback('.arxcam yerel paketinde GPU binary işi yok; uyumluluk için Legacy kullanılıyor');return false}
    worker=createWorker();
    worker.onmessage=e=>{const m=e.data||{};if(m.token!==token)return;if(m.type==='progress'){setUi('busy',`V2 %${Math.round(m.percent||0)}`,m.text||'GPU geometrisi hazırlanıyor');return}if(m.type==='error'){fallback(m.error);return}if(m.type==='ready')install(p,m.project)};
    worker.onerror=e=>fallback(e.message||'Geometry Worker hatası');
    const bp=basePrefix(),manifestUrl=new URL(`${bp}/api/job-render-manifest?job=${encodeURIComponent(p.jobId)}`,location.href).href,binaryUrl=new URL(`${bp}/api/job-render-binary?job=${encodeURIComponent(p.jobId)}`,location.href).href;
    const tessellatorUrl=new URL(`${bp}/static/js/renderer_v2_tessellator.js?v=100alpha492`,location.href).href;
    worker.postMessage({type:'binary',token,manifestUrl,binaryUrl,tessellatorUrl});return true;
  }
  function composeAffine(a,b){return [a[0]*b[0]+a[2]*b[1],a[1]*b[0]+a[3]*b[1],a[0]*b[2]+a[2]*b[3],a[1]*b[2]+a[3]*b[3],a[0]*b[4]+a[2]*b[5]+a[4],a[1]*b[4]+a[3]*b[5]+a[5]]}
  function layerCamera(cam,layer){
    const m=layer.matrix;if(!m)return cam;
    // M is orthogonal: M^-1 = M transpose. Camera orientation uses row order.
    const [a,b,c,d,tx,ty]=m,[u,v,w,z]=cam.orientation,x=cam.centerX-tx,y=cam.centerY-ty;
    return {...cam,centerX:a*x+b*y,centerY:c*x+d*y,orientation:[u*a+v*b,u*c+v*d,w*a+z*b,w*c+z*d]};
  }
  function retainAffineEdit(p,ids,m){
    if((multiProject&&!experimental)||!state.wanted||!state.ready||state.busy||p!==currentProject||(!multiProject&&!modeEligible())||!Array.isArray(ids)||!ids.length||!Array.isArray(m)||m.length!==6||!m.every(Number.isFinite))return false;
    const [a,b,c,d]=m;if(![a,b,c,d].every(v=>v===0||v===1||v===-1)||a*a+b*b!==1||c*c+d*d!==1||a*c+b*d!==0)return false;
    const changed=new Set(ids);if(p.layers.length!==state.layers.size)return false;
    for(const ui of p.layers){const l=state.layers.get(String(ui.id));if(!l||l.ui!==ui||l.objects!==ui.objects||l.objectCount!==ui.objects?.length||Number(ui.geometryRevision||0)!==l.revision+(changed.has(ui.id)?1:0))return false;}
    for(const id of changed)if(!state.layers.has(String(id)))return false;
    for(const id of changed){const l=state.layers.get(String(id));l.matrix=composeAffine(m,l.matrix||[1,0,0,1,0,0]);l.revision++;const o=provenance.get(l.ui);if(o&&o.objects===l.objects&&o.revision===l.revision-1){o.revision=l.revision;o.matrix=l.matrix.slice();}}
    state.projectKey=projectKey(p);setUi('ready','V2 · GPU', 'GPU katman dönüşümü · mevcut buffer korundu');return true;
  }
  function install(p,data){
    if(!state.wanted||state.projectKey!==projectKey(p))return;
    dispose();state.projectKey=projectKey(p);state.objectCount=Number(data.objectCount)||0;state.modeledCount=Number(data.modeledCount)||0;state.unsupported=Number(data.unsupportedCount)||0;state.windingRegions=Number(data.windingRegions)||0;state.buildMs=Number(data.buildMs)||0;
    const sourceById=new Map((p.layers||[]).map(x=>[String(x.id),x]));
    try{
      if(multiProject&&gl.isContextLost())throw Error('GPU context kayıp');
      for(const src of data.layers||[]){const ui=sourceById.get(String(src.id));if(!ui)throw Error(`Katman eşleşmedi: ${src.id}`);const layer={id:String(src.id),objectCount:src.objectCount||0,hasClear:false,batches:[],ui,objects:ui.objects,revision:Number(ui.geometryRevision)||0,matrix:multiProject?provenance.get(ui)?.matrix?.slice()||null:null};
        for(const item of src.batches||[]){const instances=new Float32Array(item.instances||0),polygons=new Float32Array(item.polygons||0),winding=new Float32Array(item.winding||0),batch={polarity:item.polarity==='clear'?'clear':'dark',objectCount:item.objectCount||0,instanceCount:instances.length/7,polygonVertexCount:polygons.length/2,windingRegions:item.windingRegions||[],primitiveVao:null,primitiveBuffer:null,polygonVao:null,polygonBuffer:null,windingVao:null,windingBuffer:null};
          if(batch.instanceCount){batch.primitiveVao=gl.createVertexArray();batch.primitiveBuffer=gl.createBuffer();gl.bindVertexArray(batch.primitiveVao);gl.bindBuffer(gl.ARRAY_BUFFER,programs.quad);gl.enableVertexAttribArray(0);gl.vertexAttribPointer(0,2,gl.FLOAT,false,0,0);gl.bindBuffer(gl.ARRAY_BUFFER,batch.primitiveBuffer);gl.bufferData(gl.ARRAY_BUFFER,instances,gl.STATIC_DRAW);const stride=28;gl.enableVertexAttribArray(1);gl.vertexAttribPointer(1,2,gl.FLOAT,false,stride,0);gl.vertexAttribDivisor(1,1);gl.enableVertexAttribArray(2);gl.vertexAttribPointer(2,2,gl.FLOAT,false,stride,8);gl.vertexAttribDivisor(2,1);gl.enableVertexAttribArray(3);gl.vertexAttribPointer(3,2,gl.FLOAT,false,stride,16);gl.vertexAttribDivisor(3,1);gl.enableVertexAttribArray(4);gl.vertexAttribPointer(4,1,gl.FLOAT,false,stride,24);gl.vertexAttribDivisor(4,1);state.gpuBytes+=instances.byteLength;}
          if(batch.polygonVertexCount){batch.polygonVao=gl.createVertexArray();batch.polygonBuffer=gl.createBuffer();gl.bindVertexArray(batch.polygonVao);gl.bindBuffer(gl.ARRAY_BUFFER,batch.polygonBuffer);gl.bufferData(gl.ARRAY_BUFFER,polygons,gl.STATIC_DRAW);gl.enableVertexAttribArray(0);gl.vertexAttribPointer(0,2,gl.FLOAT,false,0,0);state.gpuBytes+=polygons.byteLength;}
          if(batch.windingRegions.length){batch.windingVao=gl.createVertexArray();batch.windingBuffer=gl.createBuffer();gl.bindVertexArray(batch.windingVao);gl.bindBuffer(gl.ARRAY_BUFFER,batch.windingBuffer);gl.bufferData(gl.ARRAY_BUFFER,winding,gl.STATIC_DRAW);gl.enableVertexAttribArray(0);gl.vertexAttribPointer(0,2,gl.FLOAT,false,0,0);state.gpuBytes+=winding.byteLength;}
          layer.hasClear||=batch.polarity==='clear';layer.batches.push(batch);
        }state.layers.set(layer.id,layer);
      }
      gl.bindVertexArray(null);gl.bindBuffer(gl.ARRAY_BUFFER,null);
      const expected=Number(p.summary?.objectCount)||[...(p.layers||[])].reduce((n,l)=>n+(Number(l.objectCount)||l.objects?.length||0),0),layerExpected=p.layers?.length||0;
      if(state.unsupported||state.objectCount!==expected||state.modeledCount!==expected||state.layers.size!==layerExpected)throw Error(`Bütünlük reddi: ${state.modeledCount}/${expected} obje, ${state.layers.size}/${layerExpected} katman, ${state.unsupported} desteklenmeyen`);
      if(multiProject&&(gl.isContextLost()||gl.getError()!==gl.NO_ERROR))throw Error('GPU tampon yükleme hatası');
      state.ready=true;state.busy=false;state.error='';setUi('ready',`V2 ${state.modeledCount.toLocaleString('tr-TR')}/${expected.toLocaleString('tr-TR')}`,`${state.layers.size} katman · ${state.windingRegions} winding region · ${(state.gpuBytes/1048576).toFixed(1)} MB GPU buffer · ${state.buildMs.toFixed(0)} ms build`);try{window.draw?.()}catch(_){}
    }catch(e){fallback(e.message);if(multiProject){multiReason=e.message;dispose();}}
  }
  function resize(){
    // Keep the V2 surface on the exact CSS rectangle occupied by the legacy
    // canvas. `inset:0` can differ by a fractional layout pixel on Windows at
    // 125% scaling, which becomes visible as a tiny jump during A/B switching.
    const mr=main.getBoundingClientRect(),wr=wrap.getBoundingClientRect(),left=mr.left-wr.left,top=mr.top-wr.top;
    glCanvas.style.left=`${left}px`;glCanvas.style.top=`${top}px`;glCanvas.style.right='auto';glCanvas.style.bottom='auto';glCanvas.style.width=`${mr.width}px`;glCanvas.style.height=`${mr.height}px`;
    const w=Math.max(1,main.width),h=Math.max(1,main.height);if(glCanvas.width===w&&glCanvas.height===h)return;glCanvas.width=w;glCanvas.height=h;if(gl){ensureTarget(w,h);gl.viewport(0,0,w,h)}
  }
  function present(p,drawLayers,view){
    if(!canPresent(p)){setPresenting(false);return false}const t0=performance.now();
    try{resize();sourceOverlayActive=!!(multiProject&&experimental&&view?.sourceOverlay);if(sourceOverlayActive){drawSourceOverlay(p,view);}else drawScene(drawLayers||[],view||{});if(multiProject&&(gl.isContextLost()||gl.getError()!==gl.NO_ERROR))throw Error('GPU çizim hatası');state.lastFrameMs=performance.now()-t0;setPresenting(true);return {drawn:state.modeledCount,total:state.objectCount,renderer:sourceOverlayActive?'Source Overlay · GPU':`Renderer V2${state.overlapMode?' Çakışma GPU':''} · ${state.directLayers}D/${state.compositeLayers}C${state.windingRegions?` · W${state.windingRegions}`:''}`}}catch(e){fallback(e.message);return false}
  }
  // Inspection is an opt-in presentation path. The normal `present()` above
  // remains the V10.6.8 hot path byte-for-byte (apart from the version constant).
  // No parser, worker, GPU upload, project key or instance buffer is rebuilt.
  function presentInspection(p,drawLayers,view,mode='outline'){
    if(!canPresent(p)){setPresenting(false);return false}resize();const normalized=mode==='centerline'?'centerline':'outline',t0=performance.now();
    try{drawInspectionScene(drawLayers||[],view||{},normalized);state.lastFrameMs=performance.now()-t0;setPresenting(true);return {drawn:state.modeledCount,total:state.objectCount,renderer:`Renderer V2 · ${normalized==='outline'?'Outline':'Centerline'} · ${state.directLayers}D/${state.compositeLayers}C${state.windingRegions?` · W${state.windingRegions}`:''}`}}catch(e){fallback(e.message);return false}
  }
  // Low-zoom profile helper. This is a separate optional pass over only the
  // caller-selected outline/profile layers; it never changes Gerber geometry.
  // Thick primitives discard themselves in the shader, so only <1.5px strokes
  // receive a readable display-only minimum width. The main Filled pass is untouched.
  function presentThinAssist(p,drawLayers,view){
    if(!canPresent(p)||view?.blend)return 0;resize();ensureThinAssistProgram();const cam=camera(view),colorCache=new Map();let calls=0;
    gl.bindFramebuffer(gl.FRAMEBUFFER,null);gl.viewport(0,0,glCanvas.width,glCanvas.height);gl.disable(gl.DEPTH_TEST);gl.disable(gl.CULL_FACE);gl.enable(gl.BLEND);gl.blendFuncSeparate(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);
    for(const ui of drawLayers||[]){const layer=state.layers.get(String(ui.id));if(!layer||ui.visible===false||(ui.opacity??1)<=0)continue;let color=colorCache.get(ui.color);if(!color){color=rgba(ui.color,ui.opacity??1);colorCache.set(ui.color,color)}for(const b of layer.batches||[]){if(b.polarity==='clear'||!b.instanceCount)continue;const pr=thinAssistProgram;gl.useProgram(pr.program);uniformCamera(pr,layerCamera(cam,layer));gl.uniform4fv(pr.color,color);gl.bindVertexArray(b.primitiveVao);gl.drawArraysInstanced(gl.TRIANGLES,0,6,b.instanceCount);calls++}}
    gl.bindVertexArray(null);return calls;
  }
  function camera(view){const dpr=Number(view.dpr)||window.devicePixelRatio||1,zoom=Math.max(1e-9,(Number(view.scale)||1)*dpr),w=glCanvas.width,h=glCanvas.height,o=view.orientation||{},rotation=((Number(o.rotation)||0)%360+360)%360,rad=rotation*Math.PI/180,c=Math.round(Math.cos(rad)*1e9)/1e9,s=Math.round(Math.sin(rad)*1e9)/1e9,sx=o.mirrorX?-1:1,sy=o.mirrorY?-1:1;/* Screen-clockwise rotation in a Y-up camera, followed by screen-axis mirrors. */const a=sx*c,b=sx*s,cc=-sy*s,d=sy*c;return {zoom,centerX:(w*.5-(Number(view.offX)||0)*dpr)/zoom,centerY:(((Number(view.offY)||0)*dpr)-h*.5)/zoom,dpr,grid:!!view.grid,orientation:[a,b,cc,d],rotation,mirrorX:!!o.mirrorX,mirrorY:!!o.mirrorY}}
  function drawScene(drawLayers,view){
    if(gl.isContextLost())throw Error('GPU context kayıp');const cam=camera(view),overlap=!!view.blend;gl.bindFramebuffer(gl.FRAMEBUFFER,null);gl.viewport(0,0,glCanvas.width,glCanvas.height);gl.disable(gl.DEPTH_TEST);gl.disable(gl.CULL_FACE);drawBackground(cam);let calls=1,direct=0,composite=0;
    // In overlap mode each complete Gerber layer is first resolved into a mask.
    // Screen blending is then applied once per layer, never once per primitive.
    // This keeps same-layer strokes/pads solid and only colors cross-layer overlap.
    for(const ui of drawLayers){const layer=state.layers.get(String(ui.id));if(!layer||ui.visible===false||(ui.opacity??1)<=0)continue;if(overlap||layer.hasClear||(ui.opacity??1)<.999){calls+=drawComposite(layer,ui,layerCamera(cam,layer),overlap);composite++}else{calls+=drawDirect(layer,ui,layerCamera(cam,layer));direct++}}
    gl.bindVertexArray(null);state.drawCalls=calls;state.directLayers=direct;state.compositeLayers=composite;state.overlapMode=overlap;
  }
  // Alpha 5.2.5: same coverage semantics as Canvas source Overlay: ignore
  // individual layer color/opacity, union resolved visible layers per source,
  // then red A / green B / orange intersection. No per-object JS per frame.
  function releaseSourceMasks(){
    if(sourceMasks&&gl)for(const t of sourceMasks){gl.deleteFramebuffer(t.framebuffer);gl.deleteTexture(t.texture);gl.deleteRenderbuffer(t.stencil);}
    sourceMasks=null;sourceOverlayActive=false;
  }
  function ensureSourceMaskProgram(){
    if(sourceMaskProgram)return sourceMaskProgram;
    const vs=`#version 300 es
const vec2 P[3]=vec2[3](vec2(-1,-1),vec2(3,-1),vec2(-1,3));void main(){gl_Position=vec4(P[gl_VertexID],0,1);}`;
    const fs=`#version 300 es
precision highp float;uniform sampler2D uA,uB;uniform vec2 uResolution;uniform vec2 uShow;out vec4 outColor;
void main(){vec2 uv=gl_FragCoord.xy/uResolution;float a=texture(uA,uv).a*uShow.x,b=texture(uB,uv).a*uShow.y,i=a*b;
vec3 red=vec3(255.,59.,48.)/255.,green=vec3(0.,200.,83.)/255.,orange=vec3(255.,152.,0.)/255.;
vec3 c=(red*a*(1.-b)+green*b)*(1.-i)+orange*i;float alpha=1.-(1.-a)*(1.-b)*(1.-i);outColor=vec4(c,alpha);}`;
    const pr=program(vs,fs);sourceMaskProgram={program:pr,a:gl.getUniformLocation(pr,'uA'),b:gl.getUniformLocation(pr,'uB'),resolution:gl.getUniformLocation(pr,'uResolution'),show:gl.getUniformLocation(pr,'uShow'),vao:gl.createVertexArray()};return sourceMaskProgram;
  }
  function bindMask(t,clear=false){
    gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,null);gl.activeTexture(gl.TEXTURE1);gl.bindTexture(gl.TEXTURE_2D,null);gl.activeTexture(gl.TEXTURE0);
    gl.bindFramebuffer(gl.FRAMEBUFFER,t.framebuffer);gl.viewport(0,0,glCanvas.width,glCanvas.height);gl.disable(gl.DEPTH_TEST);gl.disable(gl.CULL_FACE);gl.disable(gl.SCISSOR_TEST);gl.disable(gl.STENCIL_TEST);gl.colorMask(true,true,true,true);
    if(clear){gl.clearColor(0,0,0,0);gl.clear(gl.COLOR_BUFFER_BIT);}gl.enable(gl.BLEND);gl.blendFuncSeparate(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);
  }
  function sourceMask(t,layers,cam){
    const key=JSON.stringify([glCanvas.width,glCanvas.height,cam.zoom,cam.centerX,cam.centerY,cam.orientation,layers.map(l=>[l.id,l.revision])]);
    if(t.key===key){sourceMaskHits++;return 0;}
    t.key=null;bindMask(t,true);let calls=0;
    for(const l of layers){const c=layerCamera(cam,l);
      if(!l.hasClear){for(const batch of l.batches)calls+=drawBatch(batch,MASK,c);continue;}
      // Resolve clear only inside its own layer, never erase another layer.
      ensureTarget(glCanvas.width,glCanvas.height);bindMask(target,true);
      for(const batch of l.batches){if(batch.polarity==='clear')gl.blendFuncSeparate(gl.ZERO,gl.ONE_MINUS_SRC_ALPHA,gl.ZERO,gl.ONE_MINUS_SRC_ALPHA);else gl.blendFuncSeparate(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);calls+=drawBatch(batch,MASK,c);}
      bindMask(t);const cp=programs.composite;gl.useProgram(cp.program);gl.uniform2f(cp.resolution,glCanvas.width,glCanvas.height);gl.uniform4fv(cp.color,MASK);gl.uniform1i(cp.screenBlend,0);gl.bindTexture(gl.TEXTURE_2D,target.texture);gl.uniform1i(cp.texture,0);gl.bindVertexArray(cp.vao);gl.drawArrays(gl.TRIANGLES,0,3);calls++;gl.bindTexture(gl.TEXTURE_2D,null);
    }
    t.key=key;sourceMaskBuilds++;return calls;
  }
  function drawSourceOverlay(p,view){
    if(gl.isContextLost())throw Error('GPU context kayıp');const o=view.sourceOverlay,w=glCanvas.width,h=glCanvas.height;
    if(w*h>12000000)throw Error('Deneysel Overlay: ekran maske bellek sınırı');
    if(!o.primaryId||!o.targetId||o.primaryId===o.targetId||!p.sourceGroups?.some(g=>g.id===o.primaryId)||!p.sourceGroups?.some(g=>g.id===o.targetId))throw Error('Overlay kaynak kimliği geçersiz');
    if(o.showId&&o.showId!==o.primaryId&&o.showId!==o.targetId)throw Error('Overlay hizalama kaynağı geçersiz');
    const cam=camera(view),pr=ensureSourceMaskProgram();if(!sourceMasks)sourceMasks=[makeTarget(),makeTarget()];
    const show=[!o.showId||o.showId===o.primaryId,!o.showId||o.showId===o.targetId];let calls=0,count=0;
    for(let i=0;i<2;i++){
      const t=sourceMasks[i];if(t.width!==w||t.height!==h){ensureTarget(w,h,t);t.key=null;}
      // Allocate even a hidden target, but do not draw it; shader gates its coverage.
      if(!show[i])continue;
      const id=i===0?o.primaryId:o.targetId,ls=p.layers.filter(l=>l.visible&&l.sourceGroupId===id&&(!o.selectedIds||o.selectedIds.has(l.id))).map(l=>{const g=state.layers.get(String(l.id));if(!g||g.revision!==Number(l.geometryRevision||0))throw Error('Overlay katman revizyonu uyuşmuyor');return g;});
      calls+=sourceMask(t,ls,cam);count+=ls.length;
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER,null);gl.viewport(0,0,w,h);drawBackground(cam);gl.enable(gl.BLEND);gl.blendFuncSeparate(gl.ONE,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);gl.useProgram(pr.program);gl.uniform2f(pr.resolution,w,h);gl.uniform2f(pr.show,show[0]?1:0,show[1]?1:0);gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,sourceMasks[0].texture);gl.uniform1i(pr.a,0);gl.activeTexture(gl.TEXTURE1);gl.bindTexture(gl.TEXTURE_2D,sourceMasks[1].texture);gl.uniform1i(pr.b,1);gl.bindVertexArray(pr.vao);gl.drawArrays(gl.TRIANGLES,0,3);gl.bindTexture(gl.TEXTURE_2D,null);gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,null);gl.bindVertexArray(null);state.drawCalls=calls+2;state.directLayers=0;state.compositeLayers=count;state.overlapMode=true;
  }
  function drawInspectionScene(drawLayers,view,mode){
    if(gl.isContextLost())throw Error('GPU context kayıp');ensureInspectionPrograms();const cam=camera(view);gl.bindFramebuffer(gl.FRAMEBUFFER,null);gl.viewport(0,0,glCanvas.width,glCanvas.height);gl.disable(gl.DEPTH_TEST);gl.disable(gl.CULL_FACE);drawBackground(cam);let calls=1,direct=0,composite=0;
    for(const ui of drawLayers){const layer=state.layers.get(String(ui.id));if(!layer||ui.visible===false||(ui.opacity??1)<=0)continue;
      if(mode==='outline'){calls+=drawOutlineResolved(layer,ui,layerCamera(cam,layer));composite++;continue}
      if(layer.hasClear||(ui.opacity??1)<.999){calls+=drawCompositeInspection(layer,ui,layerCamera(cam,layer),'centerline');composite++}else{calls+=drawDirectInspection(layer,ui,layerCamera(cam,layer),'centerline');direct++}
    }
    gl.bindVertexArray(null);state.drawCalls=calls;state.directLayers=direct;state.compositeLayers=composite;state.overlapMode=false;
  }
  function drawOutlineResolved(layer,ui,cam){
    // GPU-only outline: resolve the exact Filled layer (including polygons,
    // regions and clear polarity) into the existing FBO, then edge-extract it
    // in one fullscreen pass. No JS object traversal occurs during pan/zoom.
    ensureTarget(glCanvas.width,glCanvas.height);gl.bindTexture(gl.TEXTURE_2D,null);gl.bindFramebuffer(gl.FRAMEBUFFER,target.framebuffer);gl.viewport(0,0,glCanvas.width,glCanvas.height);gl.clearColor(0,0,0,0);gl.clear(gl.COLOR_BUFFER_BIT);gl.enable(gl.BLEND);let calls=0;
    for(const b of layer.batches){if(b.polarity==='clear')gl.blendFuncSeparate(gl.ZERO,gl.ONE_MINUS_SRC_ALPHA,gl.ZERO,gl.ONE_MINUS_SRC_ALPHA);else gl.blendFuncSeparate(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);calls+=drawBatch(b,MASK,cam)}
    gl.bindFramebuffer(gl.FRAMEBUFFER,null);gl.viewport(0,0,glCanvas.width,glCanvas.height);gl.enable(gl.BLEND);gl.blendFuncSeparate(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);const color=rgba(ui.color,ui.opacity??1),p=inspectionPrograms.edge;
    gl.useProgram(p.program);gl.uniform2f(p.resolution,glCanvas.width,glCanvas.height);gl.uniform4fv(p.color,color);gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,target.texture);gl.uniform1i(p.texture,0);gl.bindVertexArray(p.vao);gl.drawArrays(gl.TRIANGLES,0,3);return calls+1;
  }
  function inspectionProgram(mode){return mode==='centerline'?inspectionPrograms.centerline:inspectionPrograms.outline}
  function drawDirectInspection(layer,ui,cam,mode){gl.bindFramebuffer(gl.FRAMEBUFFER,null);gl.enable(gl.BLEND);gl.blendFuncSeparate(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);const color=rgba(ui.color,ui.opacity??1),p=inspectionProgram(mode);let calls=0;for(const b of layer.batches){if(!b.instanceCount)continue;gl.useProgram(p.program);uniformCamera(p,cam);gl.uniform4fv(p.color,color);gl.bindVertexArray(b.primitiveVao);gl.drawArraysInstanced(gl.TRIANGLES,0,6,b.instanceCount);calls++}return calls}
  function drawCompositeInspection(layer,ui,cam,mode){ensureTarget(glCanvas.width,glCanvas.height);gl.bindTexture(gl.TEXTURE_2D,null);gl.bindFramebuffer(gl.FRAMEBUFFER,target.framebuffer);gl.viewport(0,0,glCanvas.width,glCanvas.height);gl.clearColor(0,0,0,0);gl.clear(gl.COLOR_BUFFER_BIT);gl.enable(gl.BLEND);const p=inspectionProgram(mode);let calls=0;for(const b of layer.batches){if(!b.instanceCount)continue;if(b.polarity==='clear')gl.blendFuncSeparate(gl.ZERO,gl.ONE_MINUS_SRC_ALPHA,gl.ZERO,gl.ONE_MINUS_SRC_ALPHA);else gl.blendFuncSeparate(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);gl.useProgram(p.program);uniformCamera(p,cam);gl.uniform4fv(p.color,MASK);gl.bindVertexArray(b.primitiveVao);gl.drawArraysInstanced(gl.TRIANGLES,0,6,b.instanceCount);calls++}gl.bindFramebuffer(gl.FRAMEBUFFER,null);gl.viewport(0,0,glCanvas.width,glCanvas.height);gl.enable(gl.BLEND);gl.blendFuncSeparate(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);const color=rgba(ui.color,ui.opacity??1),cp=programs.composite;gl.useProgram(cp.program);gl.uniform2f(cp.resolution,glCanvas.width,glCanvas.height);gl.uniform4fv(cp.color,color);gl.uniform1i(cp.screenBlend,0);gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,target.texture);gl.uniform1i(cp.texture,0);gl.bindVertexArray(cp.vao);gl.drawArrays(gl.TRIANGLES,0,3);return calls+1}
  function drawDirect(layer,ui,cam){gl.bindFramebuffer(gl.FRAMEBUFFER,null);gl.enable(gl.BLEND);gl.blendFuncSeparate(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);const color=rgba(ui.color,ui.opacity??1);let calls=0;for(const b of layer.batches)calls+=drawBatch(b,color,cam);return calls}
  function drawComposite(layer,ui,cam,overlap=false){ensureTarget(glCanvas.width,glCanvas.height);gl.bindTexture(gl.TEXTURE_2D,null);gl.bindFramebuffer(gl.FRAMEBUFFER,target.framebuffer);gl.viewport(0,0,glCanvas.width,glCanvas.height);gl.clearColor(0,0,0,0);gl.clear(gl.COLOR_BUFFER_BIT);gl.enable(gl.BLEND);let calls=0;for(const b of layer.batches){if(b.polarity==='clear')gl.blendFuncSeparate(gl.ZERO,gl.ONE_MINUS_SRC_ALPHA,gl.ZERO,gl.ONE_MINUS_SRC_ALPHA);else gl.blendFuncSeparate(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);calls+=drawBatch(b,MASK,cam)}gl.bindFramebuffer(gl.FRAMEBUFFER,null);gl.viewport(0,0,glCanvas.width,glCanvas.height);gl.enable(gl.BLEND);if(overlap)gl.blendFuncSeparate(gl.ONE,gl.ONE_MINUS_SRC_COLOR,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);else gl.blendFuncSeparate(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA,gl.ONE,gl.ONE_MINUS_SRC_ALPHA);const color=rgba(ui.color,ui.opacity??1),p=programs.composite;gl.useProgram(p.program);gl.uniform2f(p.resolution,glCanvas.width,glCanvas.height);gl.uniform4fv(p.color,color);gl.uniform1i(p.screenBlend,overlap?1:0);gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,target.texture);gl.uniform1i(p.texture,0);gl.bindVertexArray(p.vao);gl.drawArrays(gl.TRIANGLES,0,3);return calls+1}
  function drawBatch(b,color,cam){let calls=0;if(b.instanceCount){const p=programs.primitive;gl.useProgram(p.program);uniformCamera(p,cam);gl.uniform4fv(p.color,color);gl.bindVertexArray(b.primitiveVao);gl.drawArraysInstanced(gl.TRIANGLES,0,6,b.instanceCount);calls++}if(b.polygonVertexCount){const p=programs.polygon;gl.useProgram(p.program);uniformCamera(p,cam);gl.uniform4fv(p.color,color);gl.bindVertexArray(b.polygonVao);gl.drawArrays(gl.TRIANGLES,0,b.polygonVertexCount);calls++}if(b.windingRegions?.length)calls+=drawWindingRegions(b,color,cam);return calls}
  function drawWindingRegions(batch,color,cam){const p=programs.polygon,w=glCanvas.width,h=glCanvas.height;gl.useProgram(p.program);uniformCamera(p,cam);gl.uniform4fv(p.color,color);gl.bindVertexArray(batch.windingVao);gl.enable(gl.STENCIL_TEST);let calls=0;for(const r of batch.windingRegions){const corners=[cameraPixel(cam,r.minX,r.minY),cameraPixel(cam,r.maxX,r.minY),cameraPixel(cam,r.maxX,r.maxY),cameraPixel(cam,r.minX,r.maxY)],xs=corners.map(q=>q.x),ys=corners.map(q=>q.y),x0=Math.max(0,Math.floor(Math.min(...xs))-2),x1=Math.min(w,Math.ceil(Math.max(...xs))+2),y0=Math.max(0,Math.floor(Math.min(...ys))-2),y1=Math.min(h,Math.ceil(Math.max(...ys))+2);if(x1<=x0||y1<=y0)continue;gl.enable(gl.SCISSOR_TEST);gl.scissor(x0,y0,x1-x0,y1-y0);gl.stencilMask(0xff);gl.clearStencil(0);gl.clear(gl.STENCIL_BUFFER_BIT);gl.disable(gl.SCISSOR_TEST);gl.colorMask(false,false,false,false);gl.stencilFunc(gl.ALWAYS,0,0xff);gl.stencilOpSeparate(gl.FRONT,gl.KEEP,gl.KEEP,gl.INCR_WRAP);gl.stencilOpSeparate(gl.BACK,gl.KEEP,gl.KEEP,gl.DECR_WRAP);gl.drawArrays(gl.TRIANGLES,r.fanOffset,r.fanCount);gl.colorMask(true,true,true,true);gl.stencilMask(0);gl.stencilFunc(gl.NOTEQUAL,0,0xff);gl.stencilOp(gl.KEEP,gl.KEEP,gl.KEEP);gl.drawArrays(gl.TRIANGLES,r.boxOffset,6);calls+=2}gl.stencilMask(0xff);gl.disable(gl.STENCIL_TEST);return calls}
  function cameraPixel(c,x,y){const m=c.orientation||[1,0,0,1],dx=x-c.centerX,dy=y-c.centerY;return {x:(m[0]*dx+m[1]*dy)*c.zoom+glCanvas.width*.5,y:(m[2]*dx+m[3]*dy)*c.zoom+glCanvas.height*.5}}
  function uniformCamera(p,c){gl.uniform2f(p.resolution,glCanvas.width,glCanvas.height);gl.uniform2f(p.center,c.centerX,c.centerY);gl.uniform1f(p.zoom,c.zoom);if(p.orientation)gl.uniform4fv(p.orientation,c.orientation||[1,0,0,1])}
  function drawBackground(cam){const p=programs.background;gl.disable(gl.BLEND);gl.useProgram(p.program);uniformCamera(p,cam);const cssZoom=cam.zoom/cam.dpr,targetMm=55/Math.max(cssZoom,1e-9),base=Math.pow(10,Math.floor(Math.log10(Math.max(targetMm,1e-9)))),m=targetMm/base,step=(m>5?10:m>2?5:m>1?2:1)*base;gl.uniform1f(p.gridStep,step);gl.uniform1i(p.showGrid,cam.grid?1:0);gl.bindVertexArray(p.vao);gl.drawArrays(gl.TRIANGLES,0,3)}
  function rgba(hex,alpha){const v=/^#[0-9a-f]{6}$/i.test(hex||'')?hex.slice(1):'4b82ff';return new Float32Array([parseInt(v.slice(0,2),16)/255,parseInt(v.slice(2,4),16)/255,parseInt(v.slice(4,6),16)/255,Math.max(0,Math.min(1,Number(alpha)||0))])}
  function shader(type,src){const s=gl.createShader(type);gl.shaderSource(s,src);gl.compileShader(s);if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(s)||'shader compile');return s}
  function program(vs,fs){const p=gl.createProgram(),v=shader(gl.VERTEX_SHADER,vs),f=shader(gl.FRAGMENT_SHADER,fs);gl.attachShader(p,v);gl.attachShader(p,f);gl.linkProgram(p);gl.deleteShader(v);gl.deleteShader(f);if(!gl.getProgramParameter(p,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(p)||'program link');return p}
  function cameraUniforms(p){return {program:p,resolution:gl.getUniformLocation(p,'uResolution'),center:gl.getUniformLocation(p,'uCenter'),zoom:gl.getUniformLocation(p,'uZoom'),orientation:gl.getUniformLocation(p,'uOrientation'),color:gl.getUniformLocation(p,'uColor')}}
  function makePrograms(){
    const pv=`#version 300 es\nprecision highp float;layout(location=0)in vec2 aCorner;layout(location=1)in vec2 iCenter;layout(location=2)in vec2 iHalf;layout(location=3)in vec2 iRotation;layout(location=4)in float iType;uniform vec2 uResolution,uCenter;uniform float uZoom;uniform vec4 uOrientation;out vec2 vLocal;flat out vec2 vHalf;flat out float vType;void main(){vec2 local=aCorner*iHalf;mat2 r=mat2(iRotation.x,iRotation.y,-iRotation.y,iRotation.x);vec2 rel=iCenter+r*local-uCenter;vec2 pixel=vec2(uOrientation.x*rel.x+uOrientation.y*rel.y,uOrientation.z*rel.x+uOrientation.w*rel.y)*uZoom;gl_Position=vec4(pixel.x/(uResolution.x*.5),pixel.y/(uResolution.y*.5),0,1);vLocal=local;vHalf=iHalf;vType=iType;}`;
    // Gerber may construct one solid aperture from touching circular strokes.
    // A symmetric SDF edge leaves two half-covered edges at every join and
    // exposes hairline seams. Rounded strokes use a slightly inside-biased AA
    // ramp: the exterior remains antialiased while touching strokes become a
    // coverage union, matching Canvas/Gerber non-seamed appearance.
    const pf=`#version 300 es\nprecision highp float;in vec2 vLocal;flat in vec2 vHalf;flat in float vType;uniform vec4 uColor;out vec4 outColor;void main(){float d=-1.;if(vType>.5&&vType<1.5)d=length(vLocal/max(vHalf,vec2(1e-7)))-1.;else if(vType>1.5){float r=max(min(vHalf.x,vHalf.y),1e-7);vec2 q=abs(vLocal)-vec2(max(vHalf.x-r,0.),max(vHalf.y-r,0.));d=(length(max(q,0.))+min(max(q.x,q.y),0.)-r)/r;}float a=uColor.a;if(d>-.999){float aa=max(fwidth(d),.002),lo=vType>1.5?0.:-aa,hi=aa;a*=1.-smoothstep(lo,hi,d);if(a<.003)discard;}outColor=vec4(uColor.rgb,a);}`;
    const gv=`#version 300 es\nprecision highp float;layout(location=0)in vec2 aPosition;uniform vec2 uResolution,uCenter;uniform float uZoom;uniform vec4 uOrientation;void main(){vec2 rel=aPosition-uCenter;vec2 p=vec2(uOrientation.x*rel.x+uOrientation.y*rel.y,uOrientation.z*rel.x+uOrientation.w*rel.y)*uZoom;gl_Position=vec4(p.x/(uResolution.x*.5),p.y/(uResolution.y*.5),0,1);}`;
    const gf=`#version 300 es\nprecision highp float;uniform vec4 uColor;out vec4 outColor;void main(){outColor=uColor;}`;
    const sv=`#version 300 es\nconst vec2 P[3]=vec2[3](vec2(-1,-1),vec2(3,-1),vec2(-1,3));void main(){gl_Position=vec4(P[gl_VertexID],0,1);}`;
    const bf=`#version 300 es\nprecision highp float;uniform vec2 uResolution,uCenter;uniform float uZoom,uGridStep;uniform vec4 uOrientation;uniform bool uShowGrid;out vec4 outColor;void main(){vec3 base=vec3(.025,.040,.064);if(!uShowGrid){outColor=vec4(base,1);return;}vec2 cam=(gl_FragCoord.xy-uResolution*.5)/uZoom;vec2 world=uCenter+vec2(uOrientation.x*cam.x+uOrientation.z*cam.y,uOrientation.y*cam.x+uOrientation.w*cam.y);vec2 cell=abs(fract(world/uGridStep-.5)-.5)/max(fwidth(world/uGridStep),vec2(1e-6));float line=1.-min(min(cell.x,cell.y),1.);vec2 mc=abs(fract(world/(uGridStep*5.)-.5)-.5)/max(fwidth(world/(uGridStep*5.)),vec2(1e-6));float major=1.-min(min(mc.x,mc.y),1.);vec3 c=mix(base,vec3(.075,.115,.172),line*.42);c=mix(c,vec3(.10,.15,.22),major*.40);outColor=vec4(c,1);}`;
    const cf=`#version 300 es\nprecision highp float;uniform sampler2D uTexture;uniform vec2 uResolution;uniform vec4 uColor;uniform bool uScreenBlend;out vec4 outColor;void main(){float m=texture(uTexture,gl_FragCoord.xy/uResolution).a,a=m*uColor.a;if(a<.002)discard;outColor=vec4(uScreenBlend?uColor.rgb*a:uColor.rgb,a);}`;
    const primitive=cameraUniforms(program(pv,pf)),polygon=cameraUniforms(program(gv,gf)),bp=program(sv,bf),cp=program(sv,cf),quad=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,quad);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,1,-1,-1,1,-1,1,1,-1,1,1]),gl.STATIC_DRAW);
    return {primitive,polygon,quad,background:{...cameraUniforms(bp),gridStep:gl.getUniformLocation(bp,'uGridStep'),showGrid:gl.getUniformLocation(bp,'uShowGrid'),vao:gl.createVertexArray()},composite:{program:cp,texture:gl.getUniformLocation(cp,'uTexture'),resolution:gl.getUniformLocation(cp,'uResolution'),color:gl.getUniformLocation(cp,'uColor'),screenBlend:gl.getUniformLocation(cp,'uScreenBlend'),vao:gl.createVertexArray()}};
  }
  function ensureInspectionPrograms(){
    if(inspectionPrograms)return inspectionPrograms;
    // Separate programs: Normal/Filled keeps the untouched V10.6.8 shader.
    // Inspection is opt-in and reuses the existing GPU buffers.
    const iv=`#version 300 es
precision highp float;layout(location=0)in vec2 aCorner;layout(location=1)in vec2 iCenter;layout(location=2)in vec2 iHalf;layout(location=3)in vec2 iRotation;layout(location=4)in float iType;uniform vec2 uResolution,uCenter;uniform float uZoom;uniform vec4 uOrientation;out vec2 vLocal;flat out vec2 vHalf;flat out float vType;void main(){vec2 h=iHalf;float minor=2.*min(h.x,h.y)*uZoom;if(minor<1.25){if(h.x<h.y)h.x=.625/uZoom;else h.y=.625/uZoom;}vec2 local=aCorner*h;mat2 r=mat2(iRotation.x,iRotation.y,-iRotation.y,iRotation.x);vec2 rel=iCenter+r*local-uCenter;vec2 pixel=vec2(uOrientation.x*rel.x+uOrientation.y*rel.y,uOrientation.z*rel.x+uOrientation.w*rel.y)*uZoom;gl_Position=vec4(pixel.x/(uResolution.x*.5),pixel.y/(uResolution.y*.5),0,1);vLocal=local;vHalf=h;vType=iType;}`;
    const of=`#version 300 es
precision highp float;in vec2 vLocal;flat in vec2 vHalf;flat in float vType;uniform vec4 uColor;uniform float uZoom;out vec4 outColor;void main(){float edge=max(0.,min(vHalf.x-abs(vLocal.x),vHalf.y-abs(vLocal.y)))*uZoom;float a=(1.-smoothstep(.15,1.10,edge))*uColor.a;if(a<.003)discard;outColor=vec4(uColor.rgb,a);}`;
    const cf=`#version 300 es
precision highp float;in vec2 vLocal;flat in vec2 vHalf;flat in float vType;uniform vec4 uColor;uniform float uZoom;out vec4 outColor;void main(){bool wide=vHalf.x>vHalf.y*1.5,tall=vHalf.y>vHalf.x*1.5;float px=(vType>1.5||wide)?abs(vLocal.y)*uZoom:tall?abs(vLocal.x)*uZoom:min(abs(vLocal.x),abs(vLocal.y))*uZoom;float a=(1.-smoothstep(.12,1.0,px))*uColor.a;if(a<.003)discard;outColor=vec4(uColor.rgb,a);}`;
    const sv=`#version 300 es
const vec2 P[3]=vec2[3](vec2(-1,-1),vec2(3,-1),vec2(-1,3));void main(){gl_Position=vec4(P[gl_VertexID],0,1);}`;
    const ef=`#version 300 es
precision highp float;uniform sampler2D uTexture;uniform vec2 uResolution;uniform vec4 uColor;out vec4 outColor;float A(vec2 uv){return texture(uTexture,clamp(uv,vec2(0.),vec2(1.))).a;}void main(){vec2 uv=gl_FragCoord.xy/uResolution,px=vec2(1.0)/uResolution;float c=A(uv),l=A(uv-vec2(px.x,0)),r=A(uv+vec2(px.x,0)),d=A(uv-vec2(0,px.y)),u=A(uv+vec2(0,px.y));float hi=max(c,max(max(l,r),max(d,u))),lo=min(c,min(min(l,r),min(d,u)));float edge=clamp(hi-lo,0.,1.);float a=edge*uColor.a;if(a<.02)discard;outColor=vec4(uColor.rgb,a);}`;
    const ep=program(sv,ef);
    inspectionPrograms={outline:cameraUniforms(program(iv,of)),centerline:cameraUniforms(program(iv,cf)),edge:{program:ep,texture:gl.getUniformLocation(ep,'uTexture'),resolution:gl.getUniformLocation(ep,'uResolution'),color:gl.getUniformLocation(ep,'uColor'),vao:gl.createVertexArray()}};return inspectionPrograms;
  }
  function ensureThinAssistProgram(){
    if(thinAssistProgram)return thinAssistProgram;
    const tv=`#version 300 es\nprecision highp float;layout(location=0)in vec2 aCorner;layout(location=1)in vec2 iCenter;layout(location=2)in vec2 iHalf;layout(location=3)in vec2 iRotation;layout(location=4)in float iType;uniform vec2 uResolution,uCenter;uniform float uZoom;uniform vec4 uOrientation;out vec2 vLocal;flat out vec2 vHalf;flat out float vType;flat out float vCoverage;void main(){vec2 h=iHalf;float mn=max(min(h.x,h.y),1e-7),mx=max(h.x,h.y);bool lineLike=iType>1.5||(iType<.5&&mx>mn*3.);float actual=2.*mn*uZoom;vCoverage=(lineLike&&actual<1.5)?clamp(actual/1.5,.85,1.):0.;if(vCoverage>0.){if(h.x<h.y)h.x=.75/uZoom;else h.y=.75/uZoom;}vec2 local=aCorner*h;mat2 r=mat2(iRotation.x,iRotation.y,-iRotation.y,iRotation.x);vec2 rel=iCenter+r*local-uCenter;vec2 pixel=vec2(uOrientation.x*rel.x+uOrientation.y*rel.y,uOrientation.z*rel.x+uOrientation.w*rel.y)*uZoom;gl_Position=vec4(pixel.x/(uResolution.x*.5),pixel.y/(uResolution.y*.5),0,1);vLocal=local;vHalf=h;vType=iType;}`;
    const tf=`#version 300 es\nprecision highp float;in vec2 vLocal;flat in vec2 vHalf;flat in float vType;flat in float vCoverage;uniform vec4 uColor;out vec4 outColor;void main(){if(vCoverage<=0.)discard;float d=-1.;if(vType>1.5){float r=max(min(vHalf.x,vHalf.y),1e-7);vec2 q=abs(vLocal)-vec2(max(vHalf.x-r,0.),max(vHalf.y-r,0.));d=(length(max(q,0.))+min(max(q.x,q.y),0.)-r)/r;}float edge=1.;if(d>-.999){float aa=max(fwidth(d),.002);edge=1.-smoothstep(-aa,aa,d);}float a=uColor.a*vCoverage*edge;if(a<.01)discard;outColor=vec4(uColor.rgb,a);}`;
    thinAssistProgram=cameraUniforms(program(tv,tf));return thinAssistProgram;
  }
  function makeTarget(){const framebuffer=gl.createFramebuffer(),texture=gl.createTexture(),stencil=gl.createRenderbuffer();gl.bindTexture(gl.TEXTURE_2D,texture);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.NEAREST);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.NEAREST);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);return {framebuffer,texture,stencil,width:0,height:0}}
  function ensureTarget(w,h,targetOverride=target){const target=targetOverride;if(target.width===w&&target.height===h)return;target.width=w;target.height=h;gl.bindTexture(gl.TEXTURE_2D,target.texture);gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA8,w,h,0,gl.RGBA,gl.UNSIGNED_BYTE,null);gl.bindRenderbuffer(gl.RENDERBUFFER,target.stencil);gl.renderbufferStorage(gl.RENDERBUFFER,gl.STENCIL_INDEX8,w,h);gl.bindFramebuffer(gl.FRAMEBUFFER,target.framebuffer);gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.COLOR_ATTACHMENT0,gl.TEXTURE_2D,target.texture,0);gl.framebufferRenderbuffer(gl.FRAMEBUFFER,gl.STENCIL_ATTACHMENT,gl.RENDERBUFFER,target.stencil);const status=gl.checkFramebufferStatus(gl.FRAMEBUFFER);gl.bindFramebuffer(gl.FRAMEBUFFER,null);if(status!==gl.FRAMEBUFFER_COMPLETE)throw Error(`FBO 0x${status.toString(16)}`)}
  function createWorker(){
    function workerMain(){
      self.onmessage=async e=>{const m=e.data||{};try{if(m.type!=='binary')return;const started=performance.now();if(!self.ArdenixEarcut){if(!m.tessellatorUrl)throw Error('Tessellator URL eksik');importScripts(m.tessellatorUrl)}if(!self.ArdenixEarcut)throw Error('Tessellator yüklenemedi');post('progress',{token:m.token,percent:2,text:'Parser binary çıktısı okunuyor'});const [mr,br]=await Promise.all([fetch(m.manifestUrl,{cache:'no-store'}),fetch(m.binaryUrl,{cache:'no-store'})]);if(!mr.ok)throw Error(`manifest HTTP ${mr.status}`);if(!br.ok)throw Error(`geometry HTTP ${br.status}`);const [manifest,buffer]=await Promise.all([mr.json(),br.arrayBuffer()]);if(manifest.format!=='ardenix.render-geometry'||Number(manifest.version)!==1)throw Error('Geometri formatı uyumsuz');if(Number(manifest.totalBytes)!==buffer.byteLength)throw Error('Binary byte bütünlüğü bozuk');if(m.expectedJob&&(manifest.jobId!==m.expectedJob||manifest.layers.some(l=>Number(l.revision||0)!==0)))throw Error('Kaynak binary kimliği/revizyonu uyumsuz');const layers=[],transfers=[];let objectCount=0,modeledCount=0,unsupportedCount=0,maxDeviation=0,windingRegions=0;for(let li=0;li<manifest.layers.length;li++){const meta=manifest.layers[li],layer=buildLayer(buffer,meta);layers.push(layer);objectCount+=layer.objectCount;modeledCount+=layer.modeledCount;unsupportedCount+=layer.unsupportedCount;maxDeviation=Math.max(maxDeviation,layer.maxDeviation||0);windingRegions+=layer.windingRegions||0;for(const b of layer.batches)transfers.push(b.instances,b.polygons,b.winding);post('progress',{token:m.token,percent:8+Math.round((li+1)/manifest.layers.length*88),text:`${li+1}/${manifest.layers.length} katman · ${modeledCount.toLocaleString()} obje`});}self.postMessage({type:'ready',token:m.token,project:{layers,objectCount,modeledCount,unsupportedCount,maxDeviation,windingRegions,buildMs:performance.now()-started}},transfers);}catch(error){post('error',{token:m.token,error:error?.message||String(error)})}};
      function post(type,data){self.postMessage({type,...data})}
      function buildLayer(buffer,meta){const base=Number(meta.offset)||0,dv=new DataView(buffer,base,64),magic=String.fromCharCode(...new Uint8Array(buffer,base,7));if(magic!=='ARXGEO3')throw Error(`Binary magic: ${magic}`);const count=dv.getUint32(16,true),polyVertices=dv.getUint32(20,true),typesOff=dv.getUint32(32,true),flagsOff=dv.getUint32(36,true),geomOff=dv.getUint32(40,true),poOff=dv.getUint32(44,true),pcOff=dv.getUint32(48,true),coordsOff=dv.getUint32(52,true),types=new Uint8Array(buffer,base+typesOff,count),flags=new Uint8Array(buffer,base+flagsOff,count),geom=new Float64Array(buffer,base+geomOff,count*6),polyOffset=new Uint32Array(buffer,base+poOff,count),polyCount=new Uint32Array(buffer,base+pcOff,count),coords=new Float64Array(buffer,base+coordsOff,polyVertices*2);const builders=[];let cur=null,modeled=0,unsupported=0,maxDeviation=0,windingRegions=0;const builder=clear=>{const polarity=clear?'clear':'dark';if(!cur||cur.polarity!==polarity){cur={polarity,objectCount:0,instances:[],polygons:[],winding:[],windingRegions:[]};builders.push(cur)}return cur};for(let i=0;i<count;i++){const tc=types[i],fl=flags[i]||0,g=i*6,b=builder(!!(fl&1));let ok=true;if(tc===1){const x1=geom[g],y1=geom[g+1],x2=geom[g+2],y2=geom[g+3],w=Math.max(1e-7,Math.abs(geom[g+4])),dx=x2-x1,dy=y2-y1,len=Math.hypot(dx,dy),cap=(fl&2)?'butt':(fl&4)?'square':'round',ext=cap==='butt'?0:w/2;pack(b.instances,(x1+x2)/2,(y1+y2)/2,len/2+ext,w/2,len?dx/len:1,len?dy/len:0,cap==='round'?2:0)}else if(tc===3){const x=geom[g],y=geom[g+1],w=Math.abs(geom[g+2]),h=Math.abs(geom[g+3]);pack(b.instances,x+w/2,y+h/2,w/2,h/2,1,0,0)}else if(tc===4){pack(b.instances,geom[g],geom[g+1],Math.abs(geom[g+2])/2,Math.abs(geom[g+3])/2,1,0,1)}else if(tc===5){const r=Math.abs(geom[g+2]);pack(b.instances,geom[g],geom[g+1],r,r,1,0,1)}else if(tc===2){const flat=[],off=polyOffset[i]*2,n=polyCount[i];for(let k=0;k<n;k++)flat.push(coords[off+k*2],coords[off+k*2+1]);if(flat.length>6&&sameXY(flat,0,flat.length-2))flat.length-=2;if(flat.length<6)ok=false;else if(flat.length/2>128){appendWinding(b,flat);windingRegions++}else{const indices=self.ArdenixEarcut.triangulate(flat,null,2),deviation=self.ArdenixEarcut.deviation(flat,null,2,indices);maxDeviation=Math.max(maxDeviation,deviation);if(indices.length<3||!Number.isFinite(deviation)||deviation>1e-5){appendWinding(b,flat);windingRegions++}else for(const index of indices)b.polygons.push(flat[index*2],flat[index*2+1])}}else ok=false;if(ok){b.objectCount++;modeled++}else unsupported++;}const batches=builders.filter(x=>x.objectCount).map(x=>{const instances=new Float32Array(x.instances),polygons=new Float32Array(x.polygons),winding=new Float32Array(x.winding);return {polarity:x.polarity,objectCount:x.objectCount,instances:instances.buffer,polygons:polygons.buffer,winding:winding.buffer,windingRegions:x.windingRegions}});return {id:String(meta.id),objectCount:count,modeledCount:modeled,unsupportedCount:unsupported,maxDeviation,windingRegions,batches}}
      function appendWinding(b,flat){const fanOffset=b.winding.length/2,x0=flat[0],y0=flat[1];let minX=x0,minY=y0,maxX=x0,maxY=y0;for(let i=2;i<flat.length;i+=2){minX=Math.min(minX,flat[i]);minY=Math.min(minY,flat[i+1]);maxX=Math.max(maxX,flat[i]);maxY=Math.max(maxY,flat[i+1])}for(let i=2;i+3<flat.length;i+=2)b.winding.push(x0,y0,flat[i],flat[i+1],flat[i+2],flat[i+3]);const fanCount=b.winding.length/2-fanOffset,boxOffset=b.winding.length/2;b.winding.push(minX,minY,maxX,minY,minX,maxY,minX,maxY,maxX,minY,maxX,maxY);b.windingRegions.push({fanOffset,fanCount,boxOffset,minX,minY,maxX,maxY})}function pack(a,...v){a.push(...v)}function sameXY(a,i,j){return Math.abs(a[i]-a[j])<1e-10&&Math.abs(a[i+1]-a[j+1])<1e-10}
    }
    const url=URL.createObjectURL(new Blob([`(${workerMain.toString()})()`],{type:'text/javascript'})),w=new Worker(url,{name:'ArdenixRendererV2Geometry'});setTimeout(()=>URL.revokeObjectURL(url),1000);return w;
  }
  function snapshot(){return {version:VERSION,wanted:state.wanted,ready:state.ready,presenting:state.presenting,busy:state.busy,error:state.error,objects:state.objectCount,modeled:state.modeledCount,unsupported:state.unsupported,windingRegions:state.windingRegions,layers:state.layers.size,gpuBytes:state.gpuBytes,drawCalls:state.drawCalls,directLayers:state.directLayers,compositeLayers:state.compositeLayers,overlapMode:state.overlapMode,contextLosses:state.contextLosses,buildMs:state.buildMs,lastFrameMs:state.lastFrameMs,experimental,multiProject,multiReason,sourceOverlayActive,sourceMaskHits,sourceMaskBuilds,sourceMaskBytes:sourceMasks?sourceMasks.reduce((n,t)=>n+t.width*t.height*5,0):0}}
  window.ArdenixRendererV2=Object.freeze({version:VERSION,setProject,registerImportedLayers,experimentalEnabled:()=>experimental,experimentalProject:()=>multiProject,retainAffineEdit,present,presentInspection,presentThinAssist,canPresent,wantsV2:()=>state.wanted,ownsProject,isPreparing,needsLegacy,isActive:()=>state.presenting,enable,disable,toggle,resize,snapshot});
  setUi(state.wanted?'busy':'fallback',state.wanted?'V2 bekliyor':'Legacy');
})();
