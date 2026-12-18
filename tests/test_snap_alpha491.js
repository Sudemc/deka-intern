const assert=require('assert'),a=require('../static/js/pcb-manufacturing-alpha4.js');
const b={minX:0,maxX:40,minY:0,maxY:30},profile={bounds:b,rings:[[[0,0],[40,0],[40,30],[0,30]]],contains:([x,y])=>x>=0&&x<=40&&y>=0&&y<=30};
const holes=[{x:10,y:10,r:1},{x:14,y:10,r:.5,a:[13,10],b:[15,10]}];
const layers=[{name:'top.gtl',kind:'top',objects:[{type:'rect',x:4,y:4,w:2,h:2},{type:'circle',x:20,y:12,r:1},{type:'oval',x:24,y:12,w:3,h:1},{type:'poly',p:[26,14,28,14,28,16,26,16,26,14]},{type:'poly',p:[29,10,31,10,30,13,29,10]},{type:'line',x1:17,y1:20,x2:19,y2:20},{type:'line',x1:16,y1:18,x2:18,y2:18,fillLine:true},{type:'circle',x:30,y:20,r:1,pol:'clear'}]},{name:'bottom.gbl',kind:'bottom',objects:[{type:'circle',x:12,y:22,r:1}]}];
const model={profile,holes,thickness:1.6,cuts:[],sp:{}};model.snap=a.snapIndex491(model,layers);
const cam={eye:[0,100,0],dir:[0,1,0],right:[1,0,0],up:[0,0,-1],aspect:4/3,ortho:true,s:15,z:1};
const project=p=>[200+p[0]*10,150+p[2]*10];
const pick=(x,y,mode='surface',allow=()=>true,plane=null)=>a.snapFind491(model,cam,x*10,300-y*10,400,300,mode,allow,plane,project);
let q=pick(4.4,4.4);assert.equal(q.kind,'pad');assert.deepEqual([q.x,q.y],[5,5]);assert.equal(q.p[1],.8);
q=pick(10.7,10,'centers');assert.equal(q.kind,'hole');assert.deepEqual([q.x,q.y],[10,10]);q=pick(14.8,10,'hole');assert.equal(q.kind,'slot');assert.equal(q.x,14);
assert.equal(pick(26.4,14.4).kind,'pad');assert(!pick(30,12,'surface',k=>k==='pad'));assert(!pick(30,20));assert(!pick(17,18));assert(!pick(12,22,'surface',k=>k==='pad'));
assert.equal(pick(18,20).kind,'midpoint');assert(!pick(5,5,'surface',()=>false));assert(!pick(5,5,'surface',()=>true,a.inspectionPlane(b,1.6,'z',50)));
for(const reverse of [false,true])for(const pct of [0,100]){const p=a.inspectionPlane(b,1.6,'z',pct,reverse),full=reverse?pct===0:pct===100;assert.equal(p.at,pct===0?-.8:.8);assert.deepEqual(p.normal,[0,0,0]);for(const z of [-.8,0,.8])assert.equal(a.planeKeeps([0,z,0],p),full);}
const mech={...model,snap:a.snapIndex491(model,layers,'mechanical')};assert(![...mech.snap.grid.values()].flat().some(q=>q.kind==='pad'));console.log('PASS indexed pad/slot/hole centers, symmetric region, side filtering, fill/clear filtering, snap filters, Z endpoints, mechanical mode');
