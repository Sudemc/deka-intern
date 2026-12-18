const fs=require('fs'),vm=require('vm'),path=require('path'),assert=require('assert');
const root=path.resolve(__dirname,'../..');
const code=fs.readFileSync(path.join(root,'static/js/app.js'),'utf8');
const pool=fs.readFileSync(path.join(root,'static/js/render_pool_v104.js'),'utf8');
const v2=fs.readFileSync(path.join(root,'static/js/renderer_v2.js'),'utf8');
function def(s,name){const begin=s.indexOf('function '+name+'(');assert(begin>=0,name);let i=s.indexOf('{',begin),depth=0;for(let j=i;j<s.length;j++){if(s[j]==='{')depth++;if(s[j]==='}'&&--depth===0)return s.slice(begin,j+1)}throw Error('unterminated '+name)}
// Test that the monkey-patched multi-core module never adopts the stale binary.
const records=[];const p={jobId:'123456abcdef',projectId:'pcb',layers:[{id:'GTL',objects:[{type:'circle',x:1,y:2,r:1}],geometryRevision:0}],sourceGroups:[{id:'source'}],summary:{bounds:{minX:0,minY:0,maxX:10,maxY:10}}};
const st={token:1,enabled:true,ready:false,syncing:false,poolActive:false,signature:'',targetSignature:'',poolJobId:'',poolWorkers:[]};
const c={project:p,renderWorkerState:st,window:{ArdenixHardware:{state:()=>({})},ArdenixRenderWorker:{state:()=>({})}},
 hardwareProfile:{logicalCores:8,suggestedWorkers:4,tier:'high',deviceMemoryGB:8},self:{crossOriginIsolated:true},SharedArrayBuffer,performance:{now:()=>200},console,MB:1024*1024,
 renderWorkerSupported:()=>true,renderWorkerCreate:()=>Promise.resolve({onmessage:null,postMessage:m=>records.push(m),terminate:()=>{}}),renderWorkerApiUrl:(x,id)=>x+'?job='+id,spatialCellSize:()=>5,
 renderWorkerTerminate:()=>records.push('original-terminate'),renderWorkerStartProjectSync:()=>{records.push('LIVE-START');return true},
 renderWorkerPrewarmJob:()=>false,renderWorkerEnsureProject:()=>{records.push('LIVE-ENSURE');return true},
 scheduleRenderWorkerRefine:()=>false,cancelProgressiveRefine:()=>{},renderWorkerHandleMessage:()=>{},renderWorkerCanAdoptPrewarm:()=>false,renderWorkerAdoptPrewarm:()=>false,
 renderWorkerGeometrySignature:pro=>(pro||p).layers.map(x=>x.id+':'+x.geometryRevision).join(','),
 TILE_PX:512,TILE_GUTTER_PX:3,
};
vm.createContext(c);vm.runInContext(pool,c);
assert.strictEqual(c.renderWorkerStartProjectSync(p),true);assert(records.some(r=>r==='LIVE-START')===false,'original unedited may take multi-core path');
records.length=0;
p.layers[0].geometryRevision=1;
assert.strictEqual(c.renderWorkerStartProjectSync(p),true);
assert(records.includes('LIVE-START'),'edited layer must use client live geometry');
assert(!records.some(r=>typeof r==='object'&&r.type==='prepare-project-shared'),'must never load old shared binary');
records.length=0;
assert.strictEqual(c.renderWorkerEnsureProject(),true);
assert(records.includes('LIVE-ENSURE'),'pool must not return ready with stale transformed geometry');
assert.strictEqual(c.window.ArdenixLocalCompute.ensureProject(p),false,'local shared pool unavailable for edited geometry');
records.length=0;p.layers[0].geometryRevision=0;p.sourceGroups.push({id:'other'});
assert.strictEqual(c.renderWorkerStartProjectSync(p),true);
assert(records.includes('LIVE-START'),'merged sources must use live geometry');
records.length=0;
assert.strictEqual(c.renderWorkerEnsureProject(),true);
assert(records.includes('LIVE-ENSURE'));
// Test layer-bounds memoization: repeatedly fitting a transformed large layer
// should never traverse its objects after recomputeProjectSummary already did.
let scans=0;const line={type:'line',x1:0,y1:0,x2:100,y2:50,w:0.3};
const layer={id:'top',objects:Array.from({length:90000},()=>line),geometryRevision:2};
const v={Number,Math,layerBounds:null,objBounds:o=>{scans++;return {minX:0,minY:0,maxX:100,maxY:50}},
 canvas:{clientWidth:1040,clientHeight:755},project:{layers:[layer]},scale:1,offX:0,offY:0,
 boundsScreenSize:b=>({w:b.maxX-b.minX,h:b.maxY-b.minY}),};
vm.createContext(v);vm.runInContext(def(code,'layerBounds')+'\n'+def(code,'fitToBounds'),v);
const b=v.layerBounds(layer);assert(b);assert.strictEqual(scans,90000);v.layerBounds(layer);v.layerBounds(layer);
assert.strictEqual(scans,90000,'cache must make repeated fit requests O(1)');
assert.strictEqual(v.fitToBounds(b,.78),true);assert(Number.isFinite(v.scale)&&v.scale>0);
assert.strictEqual(v.fitToBounds({minX:1,minY:1,maxX:1,maxY:1},.78),true);
assert(v.scale<=4500,'degenerate fit must clamp zoom, avoid runaway tiles');
layer.geometryRevision++;delete layer.bounds;delete layer._boundsAtGeometryRevision;
v.layerBounds(layer);assert.strictEqual(scans,180000,'updated geometry is recalculated once');

// Pending live worker on large transformed boards must retain deferred preview
// and must not synchronously choose GPU Vector / WebGL main-thread rebuild.
const g={project:p,renderWorkerState:{enabled:true,poolActive:false,ready:false},manualOverlayState:null,
 compareOverlaySession:null,heavyBoardForDeferredRender:()=>true,renderWorkerSupported:()=>true,
 webglEnabled:true,blend:false,hardwareProfile:{webgl2:true},getWebGLState:()=>({}),getGpuVectorState:()=>({})};
vm.createContext(g);
for(const fn of ['projectHasClientGeometryEdits','workerOnlyMosaicEligible','canUseGpuVectorBoard','canUseWebGLBoard'])vm.runInContext(def(code,fn),g);
assert.strictEqual(g.projectHasClientGeometryEdits(),true);
assert.strictEqual(g.workerOnlyMosaicEligible(),true,'modified heavy must stay worker-only while syncing');
assert.strictEqual(g.canUseGpuVectorBoard(p.layers),false);
assert.strictEqual(g.canUseWebGLBoard(p.layers),false);

assert(v2.includes('Doğrulanmamış canlı/yerel geometri')&&v2.includes('provenance.get(ui)'));
console.log('PASS V10.6.30: edited/merged uses live-geometry not shared binary, O(1) post-cache layer fit, max zoom safe, V2 guard');
