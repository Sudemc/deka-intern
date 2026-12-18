// V10.6.22 Source Move regression harness: executes actual app.js functions
// in a minimal, isolated DOM/geometry environment without GPU or backend.
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync(require('path').join(__dirname,'../../static/js/app.js'),'utf8');
function extract(name){
  const at=source.indexOf(`function ${name}(`);assert(at>=0,`Missing ${name}`);
  const end=source.indexOf('\nfunction ',at+1);
  return source.slice(at,end<0?undefined:end);
}
const defs=[
  'captureSourceGroupMoveVisibility','sourceMoveOperationMatrix','sourceMoveClickInGroup',
  'setSourceGroupMoveStageVisibility','restoreSourceGroupMoveVisibility','updateSourceGroupMoveGuide',
  'sourceGroupMoveBounds','startSourceGroupMove','restoreSourceMoveOverlay',
  'cancelSourceGroupMove','handleSourceGroupMovePick',
  'updateSourceGroupMoveHover','drawSourceGroupMoveGhost'
];
const actions=[],guide={hidden:true,children:{strong:{textContent:''},span:{textContent:''}},querySelector(q){return this.children[q]}},
 layers=[
  {id:'a1',sourceGroupId:'a',visible:true,bounds:{minX:0,minY:0,maxX:20,maxY:10}},
  {id:'a2',sourceGroupId:'a',visible:false,bounds:{minX:0,minY:0,maxX:20,maxY:10}},
  {id:'b1',sourceGroupId:'b',visible:true,bounds:{minX:8,minY:0,maxX:30,maxY:12}},
  {id:'b2',sourceGroupId:'b',visible:true,bounds:{minX:8,minY:0,maxX:30,maxY:12}}
 ];
const groups=[{id:'a',name:'ANA',importKind:'gerber'},{id:'b',name:'EK',importKind:'gerber'}];
const ctx={
  project:{layers},sourceGroupMoveState:null,manualOverlayState:null,mode:'pan',
  canvas:{style:{cursor:'default'}},
  document:{getElementById:(id)=>id==='sourceMoveGuide'?guide:null},
  sourceGroupById:(id)=>groups.find(g=>g.id===id),
  sourceGroupCanMove:()=>true,
  sourceGroupLayers:(id)=>layers.filter(l=>l.sourceGroupId===id),
  layerBounds:l=>l.bounds,
  sourceMoveEffectiveVisible:(st,l)=>l.visible,
  captureSourceGroupMoveVisibility:undefined,
  msg:text=>actions.push(['msg',text]),
  renderLayers:()=>actions.push(['renderLayers']),
  requestDraw:()=>actions.push(['requestDraw']),
  draw:()=>actions.push(['draw']),
  hideOriginCursorReticle:()=>{},
  canvasPoint:e=>({raw:{x:e.clientX,y:e.clientY}}),
  snapPointForSourceGroup:(raw)=>({point:raw,snapped:false}),
  affineApply:(m,p)=>({x:m[0]*p.x+m[2]*p.y+m[4],y:m[1]*p.x+m[3]*p.y+m[5]}),
  tx:v=>v*2,ty:v=>v*2,scale:2,devicePixelRatio:1,
  restoreSourceMoveOverlay:undefined,
  stopManualOverlay:()=>{},
  applySourceGroupAffine:(id,m)=>{actions.push(['apply',id,m]);return true;},
  drawSourceGroupMoveOverlay:()=>{},
  updateSourceGroupMoveGuide:undefined,
  ctx:{
    save(){},restore(){},setLineDash(){},beginPath(){},moveTo(){},lineTo(){},closePath(){},fill(){},stroke(){},
    set globalCompositeOperation(v){},set globalAlpha(v){},set lineWidth(v){},set strokeStyle(v){},set fillStyle(v){}
  },
  Math,Number,Set,Map,Array,performance:{now:()=>0}
};
vm.createContext(ctx);
// Run source definitions together (the tested implementations themselves).
vm.runInContext(defs.map(extract).join('\n'),ctx);
const before=layers.map(l=>l.visible);
ctx.startSourceGroupMove('b');
assert.strictEqual(ctx.sourceGroupMoveState.stage,'source');
assert.strictEqual(guide.hidden,false);
assert.deepStrictEqual(layers.map(l=>l.visible),before,'Start must never hide any Gerber layer');
assert(ctx.sourceGroupMoveState.previewBounds,'Preview rectangle missing');
assert(!actions.some(a=>a[0]==='draw'),'Start must reuse cached board; only rAF draw');
ctx.handleSourceGroupMovePick({button:0,clientX:12,clientY:6});
assert.strictEqual(ctx.sourceGroupMoveState.stage,'target');
assert.deepStrictEqual(layers.map(l=>l.visible),before,'Origin selection must preserve all layer visibility');
assert(guide.children.strong.textContent.includes('Hedef'),'Stage guide did not progress');
const drawBefore=actions.length;
ctx.updateSourceGroupMoveHover({x:19,y:9});
ctx.drawSourceGroupMoveGhost();
assert(actions.length>drawBefore,'Preview should request redraw');
assert.deepStrictEqual(layers.map(l=>l.visible),before,'Hover must not alter visibility');
const callsBefore=actions.filter(a=>a[0]==='apply').length;
ctx.handleSourceGroupMovePick({button:0,clientX:900,clientY:900});
assert.strictEqual(ctx.sourceGroupMoveState.stage,'target','Invalid destination should not commit');
assert.strictEqual(actions.filter(a=>a[0]==='apply').length,callsBefore,'Invalid target must not move anything');
ctx.handleSourceGroupMovePick({button:0,clientX:18,clientY:10});
assert.strictEqual(ctx.sourceGroupMoveState,null,'Successful move must terminate workflow');
assert.strictEqual(guide.hidden,true,'Guide should disappear');
assert.deepStrictEqual(layers.map(l=>l.visible),before,'Commit must preserve visibility');
const applied=actions.find(a=>a[0]==='apply');
assert(applied,'No affine transform on target pick');
assert.strictEqual(applied[1],'b');
assert.strictEqual(applied[2][4],6);
assert.strictEqual(applied[2][5],4);
// Repeated activation toggles a move off. Esc cancellation is non-destructive.
ctx.startSourceGroupMove('b');ctx.startSourceGroupMove('b');
assert.strictEqual(ctx.sourceGroupMoveState,null,'Repeated click should cancel');
assert.deepStrictEqual(layers.map(l=>l.visible),before);
ctx.startSourceGroupMove('b');ctx.cancelSourceGroupMove();
assert.deepStrictEqual(layers.map(l=>l.visible),before);
// Slider cursor must not be the horizontal resizing icon.
const css=fs.readFileSync(require('path').join(__dirname,'../../static/css/source-move-v10622.css'),'utf8');
assert(css.includes('cursor:default!important'));
assert(!source.includes('captureSourceGroupMoveGhost('),'Synchronous full-board preview must stay removed');
console.log('PASS source move: visibility unchanged at every stage');
console.log('PASS source move: origin → target, affine delta, lightweight preview and cancel');
console.log('PASS opacity cursor: default; expensive ghost creation removed');
