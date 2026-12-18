const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const root=path.resolve(__dirname,'../..');
const app=fs.readFileSync(path.join(root,'static/js/app.js'),'utf8');
const edit=fs.readFileSync(path.join(root,'static/js/edit_tools.js'),'utf8');
function def(src,name){const i=src.indexOf(`function ${name}(`);assert(i>=0,`missing ${name}`);let b=src.indexOf('{',i),d=0;for(let j=b;j<src.length;j++){if(src[j]==='{')d++;if(src[j]==='}'&&--d===0) return src.slice(i,j+1); }throw Error(name)}
// EXPLICIT right-click layer dispatch, not accidental global active layer.
const start=edit.indexOf('  // V10.6.27: Layer transforms');
const end=edit.indexOf('  function rotateActiveSource(',start);
const begin=app.indexOf('function affineIdentity()');
const affineEnd=app.indexOf('function sourceMoveOperationMatrix(',begin);
assert(start>=0&&end>start&&begin>=0&&affineEnd>begin);
const p={layers:[
  {id:'GTL',name:'GTL',sourceGroupId:'g1',visible:true,objects:[{type:'line',x1:10,y1:10,x2:20,y2:14}]},
  {id:'GTO',name:'GTO',sourceGroupId:'g1',visible:false,objects:[{type:'line',x1:0,y1:0,x2:2,y2:1}]},
  {id:'GKO',name:'GKO',sourceGroupId:'g2',visible:true,objects:[{type:'rect',x:50,y:60,w:4,h:5}]}]};
const snapshots=p.layers.map(l=>JSON.stringify(l));let refreshCount=0;const actions=[];
const ctx={project:p,active:'GTL',window:{},editApplyingHistory:false,
 msg:()=>{},
 matrixAroundPoint:(a,b,c,d,x,y)=>[a,b,c,d,x-a*x-c*y,y-b*x-d*y],
 layer:id=>p.layers.find(l=>l.id===id),
 sourceGroupById:id=>({id,name:id,locked:false}),
 layerBounds:l=>{const x=[],y=[];for(const o of l.objects){if(o.type==='line'){x.push(o.x1,o.x2);y.push(o.y1,o.y2)}else{x.push(o.x,o.x+o.w);y.push(o.y,o.y+o.h)}}return {minX:Math.min(...x),maxX:Math.max(...x),minY:Math.min(...y),maxY:Math.max(...y)}},
 cancelZoomPreview:()=>{},cancelProgressiveRefine:()=>{},invalidateObjectGeometryCache:()=>{},
 invalidateLayerGeometryCache:l=>{l.geometryRevision=(l.geometryRevision||0)+1},refreshAfterSourceTransform:()=>{refreshCount++},pushAction:a=>actions.push(a),packedPolyArray:()=>null,
 hideLayerContext:()=>{},setActive:()=>{throw Error('must not call setActive for hidden layer')},
};
vm.createContext(ctx);
vm.runInContext(app.slice(begin,affineEnd)+'\n'+edit.slice(start,end)+'\n'+def(app,'runLayerContextAction'),ctx);
for(const action of ['rotate-90','rotate-180','rotate-270','mirror-x','mirror-y'])assert(app.includes(`runLayerContextAction('${action}'`),`missing menu ${action}`);
ctx.runLayerContextAction('mirror-x','GTO');
assert.strictEqual(ctx.active,'GTL','right-click must not change active selection');
assert.strictEqual(p.layers[1].visible,false,'hidden GTO stays hidden');
assert.strictEqual(JSON.stringify(p.layers[0]),snapshots[0],'GTL untouched');
assert.strictEqual(JSON.stringify(p.layers[2]),snapshots[2],'GKO untouched');
assert.strictEqual(actions.length,1);actions[0].undo();
assert(Math.abs(p.layers[1].objects[0].x1)<1e-9);assert(Math.abs(p.layers[1].objects[0].x2-2)<1e-9);
actions[0].redo();
// Open previously hidden GTO (toggle visibility only): existing transformed data retained.
p.layers[1].visible=true;assert.strictEqual(p.layers[0].visible,true);
ctx.runLayerContextAction('rotate-90','GTO');assert.strictEqual(p.layers[0].visible,true);assert.strictEqual(JSON.stringify(p.layers[0]),snapshots[0]);
assert.strictEqual(refreshCount,4);
// The actual post-edit refresh must retire immutable V2, invalidate presentation,
// rebuild current worker geometry and keep a visible progressive preview.
const calls=[];const resident={active:true,persistentFinal:true,canvas:{style:{opacity:'1'}},guard:{style:{visibility:'visible'}}};
const z={project:{layers:[],geometryRevision:0},window:{ArdenixRendererV2:{setProject:p=>calls.push(['v2',p])}},
 residentPresentation:resident,deferredBoardPreview:{stale:true},
 copyBoardPreviewSource:()=>{calls.push('capture');return {canvas:{},stats:{drawn:4}}},
 recomputeProjectSummary:()=>calls.push('summary'),
 invalidateAllRenderCaches:()=>calls.push('invalidate'),setMainCanvasPresentationHidden:v=>calls.push(['mainHidden',v]),
 renderWorkerStartProjectSync:()=>calls.push('sync'),buildSnapGrid:()=>{},cacheObjectBounds:()=>{},buildSpatialIndex:()=>{},
 renderLayers:()=>{},updateSummary:()=>{},updateInspector:()=>{},startDeferredBoardRender:()=>{calls.push('preview');return true},
 armInitialBoardCompletion:()=>calls.push('completion'),draw:()=>calls.push('draw'),captureViewerState:()=>{},markViewerDocumentDirty:()=>{}};
vm.createContext(z);vm.runInContext(def(app,'refreshAfterSourceTransform'),z);z.refreshAfterSourceTransform('layer mirror');
assert(calls.some(x=>Array.isArray(x)&&x[0]==='v2'&&x[1]===null));assert.deepStrictEqual(calls.filter(x=>x==='sync'),['sync']);
assert(!z.deferredBoardPreview&&resident.active===false&&resident.persistentFinal===false&&resident.canvas.style.opacity==='0.001');
assert(calls.includes('preview')&&calls.includes('completion'));
assert(!calls.includes('draw'),'heavy preview must not synchronously full redraw');
console.log('PASS V10.6.29 right click: targeted hidden layer only, active unchanged, Undo/Redo, visibility toggles, V2 retirement & progressive refreshed geometry');
