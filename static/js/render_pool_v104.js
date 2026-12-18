'use strict';
/* Ardenix CAM Studio V10.4 local multi-core render pool.
   - One binary geometry download is copied once into SharedArrayBuffer by Worker 0.
   - 2..6 render workers share the same read-only geometry store.
   - Tile tasks are distributed across local CPU cores.
   - If cross-origin isolation / SharedArrayBuffer is unavailable, V10.3 single-worker path remains active.
*/
(()=>{
  const orig={
    terminate:renderWorkerTerminate,
    start:renderWorkerStartProjectSync,
    prewarm:renderWorkerPrewarmJob,
    ensure:renderWorkerEnsureProject,
    schedule:scheduleRenderWorkerRefine,
    cancel:cancelProgressiveRefine,
    handle:renderWorkerHandleMessage,
    canAdopt:renderWorkerCanAdoptPrewarm,
    adopt:renderWorkerAdoptPrewarm,
  };
  const MB=1024*1024;
  const poolDiag={starts:0,fallbacks:0,lastError:null,lastPhase:'',lastJobId:'',lastAt:0,workerErrors:0};
  function recordPoolError(error,phase='pool-error',jobId=''){const text=String(error?.message||error||'unknown');poolDiag.lastError=text;poolDiag.lastPhase=phase;poolDiag.lastJobId=String(jobId||renderWorkerState.poolJobId||project?.jobId||'');poolDiag.lastAt=Date.now();return text}
  function poolCap(bytes=0){
    const cores=Math.max(1,Number(hardwareProfile.logicalCores)||4),suggested=Math.max(1,Number(hardwareProfile.suggestedWorkers)||2),mem=Number(hardwareProfile.deviceMemoryGB)||0;
    let n=Math.min(6,suggested,Math.max(1,cores-3));
    if(bytes>90*MB)n=Math.min(n,3);else if(bytes>45*MB)n=Math.min(n,4);else if(bytes>20*MB)n=Math.min(n,5);
    if(mem&&mem<=4)n=Math.min(n,4);
    return Math.max(2,n);
  }
  function poolSupported(){return renderWorkerSupported()&&self.crossOriginIsolated===true&&typeof SharedArrayBuffer!=='undefined'}
  // V10.6.31: shared pool is backed by an IMMUTABLE server-side binary.
  // Revisions/added sources exist only in client geometry and must use the
  // v10.6.23+ live-geometry single-worker sync, never binary adoption.
  function poolProjectBinaryEligible(p){
    if(!p?.layers?.length||!localJobId(p))return false;
    if(Array.isArray(p.sourceGroups)&&p.sourceGroups.length>1)return false;
    return p.layers.every(l=>(Number(l.geometryRevision)||0)===0);
  }

  function poolWorkers(){return (renderWorkerState.poolWorkers||[]).filter(Boolean)}
  function poolStopExtra(){
    const arr=poolWorkers();for(let i=1;i<arr.length;i++){try{arr[i].postMessage({type:'cancel-job'})}catch(_){}try{arr[i].terminate()}catch(_){}}
    renderWorkerState.poolWorkers=[];renderWorkerState.poolActive=false;renderWorkerState.poolPhase='idle';renderWorkerState.poolExpected=0;renderWorkerState.poolReadyCount=0;renderWorkerState.poolReadySet=null;renderWorkerState.poolJob=null;renderWorkerState.poolJobId='';renderWorkerState.sharedBytes=0;renderWorkerState.sharedPrepareMs=0;
  }
  renderWorkerTerminate=function(reason='reset'){
    poolStopExtra();orig.terminate(reason);renderWorkerState.poolWorkers=[];renderWorkerState.poolActive=false;renderWorkerState.poolPhase='idle';renderWorkerState.poolExpected=0;renderWorkerState.poolReadyCount=0;renderWorkerState.poolReadySet=null;renderWorkerState.poolJob=null;renderWorkerState.poolJobId='';renderWorkerState.sharedBytes=0;renderWorkerState.sharedPrepareMs=0;
  };
  async function makePoolWorker(index,token){
    const w=await renderWorkerCreate();if(renderWorkerState.token!==token){try{w.terminate()}catch(_){}throw Error('stale-pool-worker')}
    w.onmessage=e=>poolHandle(e,index);w.onerror=e=>{const text=e.message||`pool worker ${index} error`;renderWorkerState.lastError=text;poolDiag.workerErrors++;recordPoolError(text,`worker-${index}-error`);console.warn('Ardenix Worker Pool error',index,e)};return w;
  }
  function finalizePoolReady(m){
    const st=renderWorkerState;st.poolPhase='ready';st.ready=true;st.syncing=false;st.signature=st.targetSignature;st.workerVersion=m.version||st.workerVersion;st.syncMs=performance.now()-st.syncStarted;st.workerObjects=m.objects||st.workerObjects||0;st.workerCells=m.cells||st.workerCells||0;st.directSync=true;st.directBytes=Number(st.sharedBytes)||Number(m.directBytes)||0;st.directMs=Number(m.directMs)||0;
    if(st.pendingFallbackTimer)clearTimeout(st.pendingFallbackTimer);st.pendingFallbackTimer=null;
    const pending=st.pendingRefine;st.pendingRefine=null;if(pending)setTimeout(()=>scheduleProgressiveRefine(pending.redrawWhenDone,pending.delayMs),0);
    console.info('Ardenix Local Multi-Core Pool ready',{workers:st.poolExpected,sharedMB:(st.sharedBytes/MB).toFixed(1),prepareMs:st.sharedPrepareMs,syncMs:st.syncMs,objects:st.workerObjects,cells:st.workerCells,version:st.workerVersion});
  }
  async function spawnPoolFromShared(m){
    const st=renderWorkerState;if(m.token!==st.token||!st.poolActive)return;st.poolPhase='shared-prepared';st.sharedBytes=Number(m.bytes)||0;st.sharedPrepareMs=Number(m.prepareMs)||0;st.sharedManifest=m.manifest;st.sharedBuffer=m.buffer;
    const wanted=poolCap(st.sharedBytes);st.poolPhase=`spawning-${wanted}`;st.poolExpected=wanted;st.poolReadySet=new Set();st.poolReadyCount=0;
    // V10.4.1: Worker 0 prepared the SharedArrayBuffer but still has to decode/index
    // that same shared store. V10.4.0 only started workers 1..N-1, so 0 could never
    // emit project-ready and the pool could never reach N/N readiness.
    const beginShared={type:'begin-project-shared',token:st.token,manifest:m.manifest,buffer:m.buffer,bounds:m.manifest?.bounds||st.poolBounds,cell:st.poolCell,autoCell:!!st.poolAutoCell};
    if(st.worker){st.poolWorkers[0]=st.worker;st.worker.postMessage(beginShared)}
    const jobs=[];for(let i=1;i<wanted;i++)jobs.push(makePoolWorker(i,st.token).then(w=>{if(st.token!==m.token){try{w.terminate()}catch(_){}return}st.poolWorkers[i]=w;w.postMessage(beginShared)}).catch(e=>{
      // A worker finishing after another worker already forced fallback is expected
      // cancellation, not the root pool failure. Preserve the original diagnostic.
      if(String(e?.message||e)!=='stale-pool-worker')recordPoolError(e,`worker-${i}-create`,st.poolJobId);
      else console.info('Ardenix Pool worker creation cancelled after token change',i);
      st.poolExpected=Math.max(1,st.poolExpected-1);
    }));
    Promise.allSettled(jobs).then(()=>{if(st.poolExpected<=1){st.poolActive=false;st.poolWorkers=[st.worker]}else if(st.poolReadyCount>=st.poolExpected){finalizePoolReady({version:st.workerVersion,objects:st.workerObjects,cells:st.workerCells,directMs:st.directMs})}});
  }
  function fallbackToSingle(reason,{p=project,jobId='',prewarm=false,phase='shared-pool-fallback'}={}){
    const text=recordPoolError(reason,phase,jobId);poolDiag.fallbacks++;const fallbackJob=String(jobId||renderWorkerState.poolJobId||p?.jobId||'');
    console.warn('Ardenix Local Multi-Core fallback -> single worker',{phase,jobId:fallbackJob,error:text});
    poolStopExtra();let ok=false;try{ok=prewarm?orig.prewarm(fallbackJob):orig.start(p)}catch(e){recordPoolError(e,'single-fallback-start',fallbackJob);throw e}
    renderWorkerState.poolPhase='fallback-single';renderWorkerState.lastError=`multi-core fallback: ${text}`;return ok;
  }
  function poolHandle(ev,index=0){
    const m=ev.data||{},st=renderWorkerState;if(m.token!=null&&m.token!==st.token){for(const t of m.tiles||[])try{t.bitmap?.close?.()}catch(_){}return}
    if(!st.poolActive){orig.handle(ev);return}
    if(m.type==='shared-project-prepared'){spawnPoolFromShared(m);return}
    if(m.type==='project-begin')return;
    if(m.type==='layer-ready'){if(index===0)st.syncLayerStats.push({id:m.id,objects:m.objects,buildMs:m.buildMs,fetchBuildMs:m.fetchBuildMs||0,cells:m.cells,refs:m.refs,orderSensitive:m.orderSensitive,direct:true,shared:true});return}
    if(m.type==='project-ready'){
      st.poolReadySet=st.poolReadySet||new Set();st.poolReadySet.add(index);st.poolReadyCount=st.poolReadySet.size;if(index===0){st.workerObjects=m.objects||0;st.workerCells=m.cells||0;st.directMs=Number(m.directMs)||0;st.workerVersion=m.version||st.workerVersion}
      if(st.poolReadyCount>=Math.max(1,st.poolExpected||1))finalizePoolReady(m);return;
    }
    if(m.type==='direct-sync-error'){
      st.lastError=`shared pool fallback: ${m.error||'unknown'}`;st.poolPhase='sync-error';fallbackToSingle(m.error||'unknown',{p:project,jobId:st.poolJobId,prewarm:!!st.prewarmJobId,phase:`worker-${index}-shared-sync`});return;
    }
    const sub=String(m.jobId||''),at=sub.lastIndexOf('@p'),parent=at>0?sub.slice(0,at):sub;
    if(m.type==='tiles'&&at>0){orig.handle({data:{...m,jobId:parent}});return}
    if(m.type==='job-error'&&at>0){for(const w of poolWorkers())try{w.postMessage({type:'cancel-job'})}catch(_){}orig.handle({data:{...m,jobId:parent}});return}
    if(m.type==='job-done'&&at>0){
      const pj=st.poolJob;if(!pj||pj.parent!==parent)return;pj.done++;pj.tiles+=Number(m.tiles)||0;pj.worst=Math.max(pj.worst,Number(m.worstMs)||0);pj.raster+=Number(m.rasterMs)||0;pj.maxWorkerTotal=Math.max(pj.maxWorkerTotal,Number(m.totalMs)||0);
      if(pj.done>=pj.expected){const total=performance.now()-pj.started;st.poolJob=null;orig.handle({data:{type:'job-done',token:st.token,jobId:parent,tiles:pj.tiles,worstMs:pj.worst,rasterMs:pj.raster,totalMs:total,poolWorkers:pj.expected,maxWorkerTotalMs:pj.maxWorkerTotal}})}return;
    }
    if(index===0)orig.handle(ev);
  }
  function samePoolJob(jobId){return !!(jobId&&renderWorkerState.poolActive&&renderWorkerState.poolJobId===String(jobId))}
  function adoptSamePoolJob(p,jobId,target){
    const st=renderWorkerState;if(!samePoolJob(jobId)||!(st.syncing||st.ready))return false;
    if(target&&target!==st.targetSignature){st.targetSignature=target;if(st.ready)st.signature=target}
    if(p){st.prewarmJobId='';st.poolBounds=p?.summary?.bounds||st.poolBounds;st.poolAutoCell=false}
    return true;
  }
  function startSharedPool(p,jobId,target,prewarm=false){
    jobId=String(jobId||'');if(adoptSamePoolJob(p,jobId,target))return true;poolDiag.starts++;poolDiag.lastJobId=jobId;
    renderWorkerTerminate('reset');const st=renderWorkerState,token=(st.token||0)+1;st.token=token;st.supported=true;st.ready=false;st.syncing=true;st.signature='';st.targetSignature=target;st.syncStarted=performance.now();st.directSync=true;st.directFallback=false;st.prewarmJobId=prewarm?jobId:'';st.pendingRefine=null;st.activeJobId=null;st.lastError=null;st.poolActive=true;st.poolPhase='starting-primary';st.poolWorkers=[];st.poolExpected=1;st.poolReadyCount=0;st.poolReadySet=new Set();st.poolJob=null;st.poolJobId=jobId;st.sharedBytes=0;st.sharedPrepareMs=0;
    st.poolBounds=prewarm?{minX:0,minY:0,maxX:100,maxY:100}:(p?.summary?.bounds||{minX:0,minY:0,maxX:100,maxY:100});st.poolCell=prewarm?4:spatialCellSize();st.poolAutoCell=prewarm;
    makePoolWorker(0,token).then(w=>{if(st.token!==token){try{w.terminate()}catch(_){}return}st.worker=w;st.poolWorkers[0]=w;w.postMessage({type:'prepare-project-shared',token,bounds:st.poolBounds,cell:st.poolCell,autoCell:st.poolAutoCell,manifestUrl:renderWorkerApiUrl('/api/job-render-manifest',jobId),binaryUrl:renderWorkerApiUrl('/api/job-render-binary',jobId)})}).catch(e=>{if(st.token!==token)return;st.lastError=e.message;st.poolPhase='primary-error';fallbackToSingle(e,{p,jobId,prewarm,phase:'primary-worker-create'})});
    return true;
  }
  // V10.4.4: loadProject's first preserve decision must understand a pool that
  // has started but whose primary Worker promise has not resolved yet. Otherwise
  // resetTransientRenderState can kill a valid same-job prewarm before adoption.
  renderWorkerCanAdoptPrewarm=function(p){const jobId=localJobId(p),st=renderWorkerState;if(poolProjectBinaryEligible(p)&&jobId&&samePoolJob(jobId)&&(st.poolActive||st.syncing||st.ready))return true;return orig.canAdopt(p)};
  renderWorkerAdoptPrewarm=function(p){const jobId=localJobId(p);if(poolProjectBinaryEligible(p)&&jobId&&samePoolJob(jobId)){const sig=renderWorkerGeometrySignature(p);return adoptSamePoolJob(p,jobId,sig)}return orig.adopt(p)};
  renderWorkerPrewarmJob=function(jobId){jobId=String(jobId||'');if(!/^[0-9a-f]{12}$/i.test(jobId)||!renderWorkerState.enabled)return false;if(poolSupported())return startSharedPool(null,jobId,`prewarm:${jobId}`,true);return orig.prewarm(jobId)};
  renderWorkerStartProjectSync=function(p=project){
    const jobId=/^[0-9a-f]{12}$/i.test(String(p?.jobId||''))?String(p.jobId):'',sig=p?renderWorkerGeometrySignature(p):'';
    if(jobId&&poolSupported()&&poolProjectBinaryEligible(p)&&renderWorkerState.enabled){if(adoptSamePoolJob(p,jobId,sig))return true;return startSharedPool(p,jobId,sig,false)}return orig.start(p)
  };
  renderWorkerEnsureProject=function(){
    const sig=renderWorkerGeometrySignature(),st=renderWorkerState;if(!project||!st.enabled||!renderWorkerSupported())return false;
    const jobId=/^[0-9a-f]{12}$/i.test(String(project?.jobId||''))?String(project.jobId):'';
    if(poolProjectBinaryEligible(project)&&jobId&&samePoolJob(jobId)){
      if(st.targetSignature!==sig){st.targetSignature=sig;st.prewarmJobId='';if(st.ready)st.signature=sig}
      return !!(st.ready&&st.signature===sig);
    }
    return orig.ensure();
  };
  scheduleRenderWorkerRefine=function(layers,px,tr,redrawWhenDone=true,delayMs=0){
    const st=renderWorkerState,workers=poolWorkers();if(!st.poolActive||workers.length<2||!st.ready)return orig.schedule(layers,px,tr,redrawWhenDone,delayMs);
    const pinnedTileCount=pinBoardCompositeViewport(layers,px,tr),tasks=[];for(let ix=tr.x0;ix<=tr.x1;ix++)for(let iy=tr.y0;iy<=tr.y1;iy++){const key=boardCompositeTileKey(layers,px,ix,iy);if(!boardCompositeTileCache.has(key))tasks.push({ix,iy,key})}
    if(!tasks.length){lastRefineWorstMs=0;zoomPreviewSnapshot=null;deferredBoardPreview=null;boardCompositePinReleasePending=true;if(redrawWhenDone){invalidateRenderCache();requestDraw()}else releaseBoardCompositeViewportPins(true);return true}
    const focus=refineFocusWorld,fx=focus?((focus.x-tr.baseX)/tr.world):(tr.x0+tr.x1+1)/2,fy=focus?((focus.y-tr.baseY)/tr.world):(tr.y0+tr.y1+1)/2;tasks.sort((a,b)=>((a.ix+.5-fx)**2+(a.iy+.5-fy)**2)-((b.ix+.5-fx)**2+(b.iy+.5-fy)**2));
    const cols=Math.max(0,tr.x1-tr.x0+1),rows=Math.max(0,tr.y1-tr.y0+1),atomicSwap=!!zoomPreviewSnapshot;
    let previewMosaic=null;if(!atomicSwap){previewMosaic=document.createElement('canvas');previewMosaic.width=cols*TILE_PX;previewMosaic.height=rows*TILE_PX;const pc=previewMosaic.getContext('2d');pc.clearRect(0,0,previewMosaic.width,previewMosaic.height);pc.imageSmoothingEnabled=false}
    const jobId=`rw-${st.token}-${++st.jobSeq}`;st.activeJobId=jobId;progressiveRefineJob={mode:'worker',jobId,px,tasks,index:0,redrawWhenDone,started:performance.now(),workerWorstMs:0,tr,previewMosaic,previewCount:0,previewLastDraw:0,previewDraws:0,workerBatches:0,suppressedBatchDraws:0,atomicSwap,pinnedTileCount};
    const buckets=workers.map(()=>[]);for(let i=0;i<tasks.length;i++)buckets[i%workers.length].push(tasks[i]);const active=[];for(let i=0;i<workers.length;i++)if(buckets[i].length)active.push(i);st.poolJob={parent:jobId,expected:active.length,done:0,tiles:0,worst:0,raster:0,maxWorkerTotal:0,started:performance.now()};
    const layerStates=layers.map(l=>({id:l.id,revision:Number(l.geometryRevision)||0,color:l.color,opacity:l.opacity??1})),hwBatch=hardwareProfile.tier==='high'?5:3;for(const i of active)workers[i].postMessage({type:'render-job',token:st.token,jobId:`${jobId}@p${i}`,px,tilePx:TILE_PX,gutterPx:TILE_GUTTER_PX,blend,layerStates,tasks:buckets[i],delayMs,batchLimit:hwBatch});return true;
  };
  cancelProgressiveRefine=function(){
    if(renderWorkerState.poolActive&&progressiveRefineJob?.mode==='worker'){if(progressiveRefineTimer)clearTimeout(progressiveRefineTimer);progressiveRefineTimer=null;for(const w of poolWorkers())try{w.postMessage({type:'cancel-job'})}catch(_){}renderWorkerState.poolJob=null;renderWorkerState.activeJobId=null;progressiveRefineJob=null;releaseBoardCompositeViewportPins(true);return}orig.cancel();
  };
  const oldWorkerState=window.ArdenixRenderWorker.state.bind(window.ArdenixRenderWorker);window.ArdenixRenderWorker.state=()=>({...oldWorkerState(),poolActive:!!renderWorkerState.poolActive,poolWorkers:poolWorkers().length,poolExpected:renderWorkerState.poolExpected||0,poolReady:renderWorkerState.poolReadyCount||0,sharedBytes:renderWorkerState.sharedBytes||0,sharedPrepareMs:renderWorkerState.sharedPrepareMs||0,crossOriginIsolated:self.crossOriginIsolated===true,poolJob:renderWorkerState.poolJob?{expected:renderWorkerState.poolJob.expected,done:renderWorkerState.poolJob.done}:null});
  function localJobId(p){return /^[0-9a-f]{12}$/i.test(String(p?.jobId||''))?String(p.jobId):''}
  function localEnsureProject(p=project){
    if(!p||!poolProjectBinaryEligible(p)||!poolSupported()||!renderWorkerState.enabled)return false;
    const jobId=localJobId(p);if(!jobId)return false;
    const sig=renderWorkerGeometrySignature(p);
    if(adoptSamePoolJob(p,jobId,sig))return true;
    if(renderWorkerState.poolActive&&(renderWorkerState.ready||renderWorkerState.syncing)&&(renderWorkerState.targetSignature===sig||renderWorkerState.signature===sig||renderWorkerState.prewarmJobId===jobId))return true;
    return startSharedPool(p,jobId,sig,false);
  }
  window.ArdenixLocalCompute={
    state:()=>({version:'10.4.12',crossOriginIsolated:self.crossOriginIsolated===true,sharedArrayBuffer:typeof SharedArrayBuffer!=='undefined',logicalCores:hardwareProfile.logicalCores,suggestedWorkers:hardwareProfile.suggestedWorkers,poolSupported:poolSupported(),poolActive:!!renderWorkerState.poolActive,poolPhase:renderWorkerState.poolPhase||'idle',poolJobId:renderWorkerState.poolJobId||'',workers:poolWorkers().length,sharedGeometryMB:+((renderWorkerState.sharedBytes||0)/MB).toFixed(1),workerReady:`${renderWorkerState.poolReadyCount||0}/${renderWorkerState.poolExpected||0}`,syncing:!!renderWorkerState.syncing,lastError:renderWorkerState.lastError||null,poolStarts:poolDiag.starts,poolFallbacks:poolDiag.fallbacks,poolLastError:poolDiag.lastError,poolLastPhase:poolDiag.lastPhase,poolLastJobId:poolDiag.lastJobId,poolWorkerErrors:poolDiag.workerErrors,gpu:window.ArdenixGpuVector?.state?.()||null}),
    prewarm:(jobId)=>{jobId=String(jobId||'');if(!/^[0-9a-f]{12}$/i.test(jobId)||!poolSupported()||!renderWorkerState.enabled)return false;return startSharedPool(null,jobId,`prewarm:${jobId}`,true)},
    ensureProject:localEnsureProject,
    activate:()=>localEnsureProject(project),
    supported:poolSupported
  };
  const oldHw=window.ArdenixHardware.state.bind(window.ArdenixHardware);window.ArdenixHardware.state=()=>({...oldHw(),localCompute:window.ArdenixLocalCompute.state()});
  console.info('Ardenix V10.4.12 Worker-Only Atomic Mosaic pool patch loaded',{crossOriginIsolated:self.crossOriginIsolated,logicalCores:hardwareProfile.logicalCores,suggestedWorkers:hardwareProfile.suggestedWorkers});
})();
