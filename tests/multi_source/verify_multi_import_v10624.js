const fs=require('fs'),path=require('path'),vm=require('vm'),assert=require('assert');
const ROOT=path.resolve(__dirname,'../..');
const code=fs.readFileSync(path.join(ROOT,'static/js/app.js'),'utf8');
function extract(name){let a=code.indexOf('function '+name+'(');assert(a>=0,name);let b=code.indexOf('\nfunction ',a+1);return code.slice(a,b>=0?b:undefined)}
let events=[];
const original={projectId:'A',jobId:'111111111111',layers:[{id:'top1',objects:[{type:'circle',x:10,y:10,r:1}],bounds:{minX:0,minY:0,maxX:20,maxY:20},visible:true,opacity:1}],sourceGroups:[{id:'source1',name:'first',importKind:'gerber',layerIds:['top1'],transform:{matrix:[1,0,0,1,0,0]}}],summary:{bounds:{minX:0,minY:0,maxX:20,maxY:20}}};
const second={projectId:'B',layers:[{id:'top2',objects:[{type:'circle',x:110,y:110,r:1}],bounds:{minX:100,minY:100,maxX:120,maxY:120},visible:true,opacity:1}]};
let c={project:original,active:'top1',toolbarLayerFocus:null,layerStepIndex:0,onlyActive:false,savedLayerVisibility:null,dcodeFilter:null,auditVisible:false,collapsedSourceGroups:new Set(),window:{ArdenixRendererV2:{setProject:p=>events.push(p===null?'retire-v2':'set-v2')}},
 sourceGroupSafeId:()=> 'source2',ensureProjectSourceGroups:()=>original.sourceGroups,projectJsonReplacer:(k,v)=>v,preparePackedProject:j=>j,
 recomputeProjectSummary:()=>events.push('summary'),invalidateAllRenderCaches:()=>events.push('invalidate'),
 buildSnapGrid:()=>{},cacheObjectBounds:()=>{},buildSpatialIndex:()=>{},fitData:()=>events.push('fit-both'),
 renderLayers:()=>{},updateSummary:()=>{},updateInspector:()=>{},updateWorkspacePanel:()=>{},
 renderWorkerStartProjectSync:()=>events.push('resync'),startDeferredBoardRender:()=>{events.push('outline-preview');return true},
 armInitialBoardCompletion:()=>events.push('finish-refine'),draw:()=>events.push('draw'),
 markViewerDocumentDirty:()=>{},captureViewerState:()=>{},msg:()=>{},Date,JSON,Number,Array,Set,Map,String};
vm.createContext(c);vm.runInContext(extract('appendImportedProject'),c);
assert(c.appendImportedProject(second,{displayName:'second'}));
assert(c.project.layers.length===2 && c.project.sourceGroups.length===2);
assert(c.project.layers[1].visible===true && c.project.layers[1].objects[0].x===110);
assert(events.indexOf('retire-v2')<events.indexOf('outline-preview'));
assert(events.indexOf('fit-both')>=0 && events.indexOf('outline-preview')>=0 && events.indexOf('finish-refine')>=0 && events.indexOf('resync')>=0);
assert(c.project.layers[0].objects[0].x===10,'First source was altered');
console.log('PASS append 2 sources, retire stale GPU presentation, auto-fit both, preview & worker refine, immutable coordinates');
