// V10.6.23 regression for real source snap/target validation & worker sync routing.
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const s=fs.readFileSync(require('path').join(__dirname,'../../static/js/app.js'),'utf8');
function def(name){const at=s.indexOf('function '+name+'(');assert(at>=0,name);const end=s.indexOf('\nfunction ',at+1);return s.slice(at,end<0?undefined:end)}
const objectsA=[{type:'circle',x:10,y:10,r:1},{type:'line',x1:0,y1:0,x2:30,y2:0,w:0.2},{type:'poly',p:[0,0,30,0,30,30,0,30]}];
const objectsB=[{type:'circle',x:103,y:101,r:1},{type:'rect',x:110,y:111,w:2,h:2},{type:'poly',p:[100,100,130,100,130,130,100,130]}];
const layers=[{id:'a1',sourceGroupId:'a',visible:true,bounds:{minX:0,minY:0,maxX:30,maxY:30},objects:objectsA},{id:'b1',sourceGroupId:'b',visible:true,bounds:{minX:100,minY:100,maxX:130,maxY:130},objects:objectsB}];
let p={projectId:'test',jobId:'123456abcdef',summary:{bounds:{minX:0,minY:0,maxX:130,maxY:130}},sourceGroups:[{id:'a'},{id:'b'}],layers};
let messages=[];
const c={project:p,scale:1,offX:0,offY:0,Math,Array,Number,Set,Map,Promise,performance:{now:()=>1},console,
  nearbySnapObjects:point=>layers.flatMap(l=>l.objects.map(o=>({l,o}))),
  objectNearScreenPoint:(o,x,y,t)=>true,
  layerBounds:l=>l.bounds,
  renderWorkerState:{token:0,enabled:true},
  renderWorkerSupported:()=>true,
  renderWorkerTerminate:()=>{},
  renderWorkerCreate:async()=>({postMessage:m=>messages.push(m),terminate(){}}),
  renderWorkerHandleMessage:()=>{},
  renderWorkerApiUrl:p=>p,
  spatialCellSize:()=>4
};
vm.createContext(c);
vm.runInContext(def('snapPointForSourceGroup')+'\n'+def('sourceMoveClickInGroup')+'\n'+def('renderWorkerGeometrySignature')+'\n'+def('renderWorkerStartProjectSync'),c);
// Snap to the ONE circle center, not poly corners, line endpoints or midpoints.
assert.strictEqual(c.snapPointForSourceGroup({x:10.2,y:9.8},'a').point.kind,'center');
assert.strictEqual(c.snapPointForSourceGroup({x:11.2,y:11.1},'b').snapped,false);
// Source / target must be within the correct source's visible bounds.
assert.strictEqual(c.sourceMoveClickInGroup({x:105,y:110},'b'),true);
assert.strictEqual(c.sourceMoveClickInGroup({x:105,y:110},null,'b'),false);
assert.strictEqual(c.sourceMoveClickInGroup({x:10,y:15},null,'b'),true);
assert.strictEqual(c.sourceMoveClickInGroup({x:1000,y:1000},null,'b'),false);
(async()=>{
 c.renderWorkerStartProjectSync(p);await new Promise(r=>setTimeout(r,0));
 assert(messages.some(m=>m.type==='begin-project'),'Merged project must sync from current client geometry');
 assert(!messages.some(m=>m.type==='begin-project-direct'),'Merged project must never fetch stale original job binary');
 messages=[];
 p.sourceGroups=[{id:'a'}];p.layers=[layers[0]];p.layers[0].geometryRevision=1;
 c.renderWorkerStartProjectSync(p);await new Promise(r=>setTimeout(r,0));
 assert(messages.some(m=>m.type==='begin-project'),'Transformed single-source must use current geometry');
 messages=[];
 p.layers[0].geometryRevision=0;
 c.renderWorkerStartProjectSync(p);await new Promise(r=>setTimeout(r,0));
 assert(messages.some(m=>m.type==='begin-project-direct'),'Original unedited project must keep existing fast binary path');
 console.log('PASS center-only snapping, target-source validation');
 console.log('PASS worker sync: appended/transformed use live geometry; untouched single job retains fast direct binary');
})().catch(e=>{console.error(e);process.exitCode=1});
