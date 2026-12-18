// Synthetic stress fixture: no customer Gerber or cache required.
const fs=require('fs'),vm=require('vm'),path=require('path'),assert=require('assert');
const root=path.resolve(__dirname,'../..'),source=fs.readFileSync(path.join(root,'static/js/app.js'),'utf8');
function extract(name){const a=source.indexOf('function '+name+'(');assert(a>=0,name);const b=source.indexOf('\nfunction ',a+1);return source.slice(a,b<0?undefined:b)}
const sample={layers:Array.from({length:6},(_,layer)=>({objects:Array.from({length:13000},(_,i)=>{const x=(i%130)*0.5,y=Math.floor(i/130)*0.5+layer*0.02;return i%3===0?{type:'line',x1:x,y1:y,x2:x+0.2,y2:y+0.1,w:0.1}:i%3===1?{type:'circle',x,y,r:0.15}:{type:'rect',x,y,w:0.3,h:0.2}})}))};
const layers=sample.layers;
const objs=layers.flatMap(l=>l.objects||[]),count=objs.length;
assert(count>70000,'Large sample missing');
const c={Math,Number,Array,Set,Map};vm.createContext(c);
vm.runInContext(['affineApply','packedPolyArray','polyVertexCount','polyBoundsObject','objBounds','invalidateObjectGeometryCache','transformSourceObjectAffine'].map(extract).join('\n'),c);
const getCentroid=o=>o.type==='line'?{x:o.x1,y:o.y1}:o.type==='poly'?{x:o.p?.[0]??o.pts?.[0]?.x,y:o.p?.[1]??o.pts?.[0]?.y}:{x:o.x,y:o.y};
const before=objs.slice(0,100).map(getCentroid);
const m=[1,0,0,1,13.25,-7.5];
const start=performance.now();for(const o of objs)c.transformSourceObjectAffine(o,m);
const ms=performance.now()-start;
for(let i=0;i<100;i++){
 const a=before[i],b=getCentroid(objs[i]);
 assert(Math.abs(b.x-a.x-13.25)<1e-6,`X did not move on object ${i}`);
 assert(Math.abs(b.y-a.y+7.5)<1e-6,`Y did not move on object ${i}`);
}
for(const l of layers)for(const o of (l.objects||[]).slice(0,10)){
 const b=c.objBounds(o);assert(b&&Object.values(b).every(Number.isFinite),'Invalid bounds after move');
}
console.log(`PASS ${count.toLocaleString()} synthetic geometry objects translated, centroids and bounds valid (${ms.toFixed(1)} ms geometry loop)`);
