const fs=require('fs'),vm=require('vm'),assert=require('assert'),path=require('path');
const root=path.resolve(__dirname,'../..');
const app=fs.readFileSync(path.join(root,'static/js/app.js'),'utf8');
const edit=fs.readFileSync(path.join(root,'static/js/edit_tools.js'),'utf8');
const begin=edit.indexOf('  // V10.6.27: Layer transforms target ONLY');
const end=edit.indexOf('  function rotateActiveSource(',begin);
assert(begin>=0&&end>begin);
const b=app.indexOf('function affineIdentity()');
const e=app.indexOf('function sourceMoveOperationMatrix(',b);
assert(b>0&&e>b);
const code=app.slice(b,e)+'\n'+edit.slice(begin,end)+'\n' +
  'globalThis.target={rotateActiveLayer,mirrorActiveLayer,applySingleLayerAffine};';
const p={layers:[
 {id:'l1',name:'first copper',sourceGroupId:'g1',visible:true,objects:[{type:'line',x1:0,y1:0,x2:4,y2:2}]},
 {id:'l2',name:'first mask',sourceGroupId:'g1',visible:false,objects:[{type:'circle',x:5,y:7,r:1}]},
 {id:'l3',name:'second copper',sourceGroupId:'g2',visible:true,objects:[{type:'circle',x:100,y:110,r:2}]}
]};
const orig=JSON.stringify(p.layers);
const messages=[],actions=[],sync=[];
const ctx={window:{},project:p,active:'l1',editApplyingHistory:false,
  msg:(msg)=>messages.push(msg),
  matrixAroundPoint:(a,b,c,d,x,y)=>[a,b,c,d,x-a*x-c*y,y-b*x-d*y],
  layer:id=>p.layers.find(l=>l.id===id),
  sourceGroupById:id=>({id,name:id,locked:id==='g2locked'}),
  layerBounds:l=>{const coords=[];for(const o of l.objects){if(o.type==='line')coords.push([o.x1,o.y1],[o.x2,o.y2]);else coords.push([o.x,o.y]);}return {minX:Math.min(...coords.map(v=>v[0])),maxX:Math.max(...coords.map(v=>v[0])),minY:Math.min(...coords.map(v=>v[1])),maxY:Math.max(...coords.map(v=>v[1]))};},
  cancelZoomPreview:()=>{},cancelProgressiveRefine:()=>{},
  invalidateObjectGeometryCache:()=>{},
  invalidateLayerGeometryCache:l=>{l.geometryRevision=(l.geometryRevision||0)+1;},
  refreshAfterSourceTransform:label=>sync.push(label),
  pushAction:a=>actions.push(a),
  packedPolyArray:()=>null,
};
vm.createContext(ctx);vm.runInContext(code,ctx);
const target=ctx.target;
target.rotateActiveLayer(1);
assert.deepEqual([p.layers[0].objects[0].x1,p.layers[0].objects[0].y1,p.layers[0].objects[0].x2,p.layers[0].objects[0].y2],[3,-1,1,3]);
assert.strictEqual(JSON.stringify(p.layers[1]),JSON.parse(orig)[1]&&JSON.stringify(JSON.parse(orig)[1]));
assert.strictEqual(JSON.stringify(p.layers[2]),JSON.stringify(JSON.parse(orig)[2]));
assert.strictEqual(actions.length,1);
actions[0].undo();
assert.deepEqual([p.layers[0].objects[0].x1,p.layers[0].objects[0].y1,p.layers[0].objects[0].x2,p.layers[0].objects[0].y2],[0,0,4,2]);
actions[0].redo();
assert.deepEqual([p.layers[0].objects[0].x1,p.layers[0].objects[0].y1,p.layers[0].objects[0].x2,p.layers[0].objects[0].y2],[3,-1,1,3]);
ctx.active='l2';target.mirrorActiveLayer('x');assert.deepEqual([p.layers[1].objects[0].x,p.layers[1].objects[0].y],[5,7]);
ctx.active='l3';target.mirrorActiveLayer('y');assert.deepEqual([p.layers[2].objects[0].x,p.layers[2].objects[0].y],[100,110]);
ctx.active=null;const before=actions.length;target.rotateActiveLayer(-1);assert.strictEqual(actions.length,before);
assert(sync.length>=4);
const html=fs.readFileSync(path.join(root,'static/index.html'),'utf8');
for(const action of ['edit-layer-rotate-cw','edit-layer-rotate-ccw','edit-layer-mirror-x','edit-layer-mirror-y'])assert(html.includes(`data-action="${action}"`));
for(const action of ['edit-source-rotate-cw','edit-source-mirror-x'])assert(html.includes(`data-action="${action}"`));
console.log('PASS active layer rotate/mirror scope, untouched other/hidden/group layers, undo/redo, no active and menu actions');
