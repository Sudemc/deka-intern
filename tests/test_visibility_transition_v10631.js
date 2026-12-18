'use strict';
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const root=process.argv[2]||require('path').resolve(__dirname,'..'),src=fs.readFileSync(root+'/static/js/app.js','utf8');
const range=(a,b)=>{const start=src.indexOf(a),end=src.indexOf(b,start+a.length);assert(start>=0&&end>start,`missing ${a} to ${b}`);return src.slice(start,end)};
const line=(start)=>{const at=src.indexOf(start);assert(at>=0,'missing '+start);return src.slice(at,src.indexOf('\n',at))};
const scripts=[
 range('function beginResponsiveBoardTransition()','function cancelProgressiveRefine()'),
 line('function allLayersVisible()'),range('function hideAllLayers()','function toggleAllLayers()'),line('function toggleAllLayers()'),
 range('function showAll(){allLayersVisible()}function soloKind(k)','function msg(t)'),
 line('function toggleSourceGroupVisibility(id,visible)'),
 line('function setOnlyActive(on,targetId=active)')
];
const events=[],layers=[
 ...Array.from({length:4},(_,i)=>({id:'top'+i,kind:'top',visible:true,sourceGroupId:'a',objects:[{}]})),
 ...Array.from({length:4},(_,i)=>({id:'bottom'+i,kind:'bottom',visible:false,sourceGroupId:'b',objects:[{}]})),
 ...Array.from({length:15},(_,i)=>({id:'extra'+i,kind:'outline',visible:false,sourceGroupId:'a',objects:[{}]}))
];
const ctx={project:{layers},window:{ArdenixRendererV2:{canPresent:()=>false}},console,markViewerDocumentDirty(){},
 layerRoleId:l=>l.kind,cancelZoomPreview(){},projectHasClientGeometryEdits:()=>true,heavyBoardForDeferredRender:()=>layers.filter(l=>l.visible).length>8,
 copyBoardPreviewSource:()=>{events.push(['snapshot',layers.filter(l=>l.visible).length]);return {capturedVisible:layers.filter(l=>l.visible).length}},
 startDeferredBoardRender:(reason,snap,delay)=>{events.push(['deferred',reason,snap?.capturedVisible??null,layers.filter(l=>l.visible).length]);return true},
 armInitialBoardCompletion:()=>events.push(['completion']),draw:()=>events.push(['draw',layers.filter(l=>l.visible).length]),
 renderLayers(){},updateInspector(){},refreshVisibilityInteractionIndexes(){},
 cancelProgressiveRefine(){},invalidateRenderCache(){},
 layerStepIndex:-1,onlyActive:false,savedLayerVisibility:null,toolbarLayerFocus:null,active:'top0',
 layer(id){return layers.find(l=>l.id===id)}, msg(x){events.push(['msg',x])},
 compareOverlaySession:null,sourceGroupMoveState:null,blend:false,
};
vm.createContext(ctx);
for(const f of scripts)vm.runInContext(f,ctx);
// Simulates video state at 130s: top 0, bottom 4, after a Mirror geometry edit.
layers.forEach(l=>l.visible=l.kind==='bottom');events.length=0;
vm.runInContext('allLayersVisible()',ctx);
assert.strictEqual(layers.filter(l=>l.visible).length,23);
assert.deepEqual(events.filter(x=>x[0]==='snapshot').map(x=>x[1]),[4]);
assert.deepEqual(events.filter(x=>x[0]==='deferred').map(x=>x.slice(2)),[[4,23]]);
assert(events.some(x=>x[0]==='completion'));
assert(!events.some(x=>x[0]==='draw'),'must retain snapshot while new 23-layer render is pending');
// Solo top -> bottom -> all: verify no blank direct frame on transitions to heavy.
events.length=0;vm.runInContext("soloKind('top')",ctx);
assert.strictEqual(layers.filter(l=>l.visible).length,4);assert(events.some(x=>x[0]==='draw'));
events.length=0;vm.runInContext("soloKind('bottom')",ctx);
assert.strictEqual(layers.filter(l=>l.visible).length,4);assert(events.some(x=>x[0]==='draw'));
events.length=0;vm.runInContext('allLayersVisible()',ctx);
assert(events.some(x=>x[0]==='deferred'));
// Last visibility toggle preserves an old frame in transition.
events.length=0;vm.runInContext("toggleSourceGroupVisibility('a',false)",ctx);
assert.strictEqual(layers.filter(l=>l.visible).length,4);
assert(events.some(x=>x[0]==='draw'));
events.length=0;vm.runInContext("toggleSourceGroupVisibility('a',true)",ctx);
assert.strictEqual(layers.filter(l=>l.visible).length,23);
assert(events.some(x=>x[0]==='deferred'));
// Document/project scope and V2 original fast path unchanged.
assert(src.includes("if(window.ArdenixRendererV2?.canPresent?.(project)){draw();return}"));
assert(src.includes('window.ArdenixVisibilityDiagnostics={state:()=>'));
events.length=0;vm.runInContext('hideAllLayers()',ctx);assert.strictEqual(layers.filter(l=>l.visible).length,0);assert(events.some(x=>x[0]==='draw'));
vm.runInContext('allLayersVisible()',ctx);assert.strictEqual(layers.filter(l=>l.visible).length,23);
console.log('PASS visibility transition: 4 -> 23 shows prior snapshot until heavy frame ready');
console.log('PASS category Solo, source visibility and All Visible use consistent transition');
console.log('PASS untouched V2 project still draws directly');
