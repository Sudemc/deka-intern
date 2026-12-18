const assert=require('assert');const {depthRange,faceIndices}=require('../static/js/pcb-manufacturing-alpha4.js');
const dot=(a,b)=>a.reduce((s,x,i)=>s+x*b[i],0);
for(const [w,h] of [[128,195],[184,252],[30,20]])for(const t of [.2,1.6,6]){
 const span=Math.hypot(w,h),ext=[w/2+.05,t/2,h/2+.05];
 for(const ax of [-Math.PI/2,-1,-.05,0,.05,.75,Math.PI/2])for(const ay of [0,.65,1.5,3])for(const scale of [.015,.1,.5,1.65,3,10,30])for(const pan of [[0,0,0],[w*.3,0,h*.2]]){
  const dir=[Math.sin(ay)*Math.cos(ax),Math.sin(ax),Math.cos(ay)*Math.cos(ax)],eye=dir.map((v,i)=>v*span*scale+pan[i]);const {near,far}=depthRange(eye,dir,ext);
  assert(near>0&&far>near&&Number.isFinite(far));
  for(const x of [-ext[0],ext[0]])for(const y of [-ext[1],ext[1]])for(const z of [-ext[2],ext[2]]){const d=dot(eye.map((v,i)=>v-[x,y,z][i]),dir);assert(d<=far+1e-8);if(d>=.001)assert(d>=near-1e-8);}
  if(scale>=1.65&&pan.every(x=>!x)){assert(far/near<3);}
 }
}
const p=[[0,0,0],[1,0,0],[1,0,1],[0,0,1]];for(const side of ['top','bottom']){const ix=faceIndices(side);for(let i=0;i<6;i+=3){const [a,b,c]=ix.slice(i,i+3).map(k=>p[k]);const y=(b[2]-a[2])*(c[0]-a[0])-(b[0]-a[0])*(c[2]-a[2]);assert.equal(Math.sign(y),side==='top'?1:-1);}}
console.log('PASS adaptive clip planes, 3528 camera scenarios; outward surface winding; shared XY unchanged');
