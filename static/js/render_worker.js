'use strict';

/* Ardenix CAM Studio V10 Render Worker Prototype
   Heavy Gerber tile rasterization lives here. The main/UI thread keeps DOM,
   input, overlays, hover, measurement and final compositing. */

const WORKER_VERSION='10.4.12-worker-only-atomic-mosaic';
let projectToken=0;
let projectBounds={minX:0,minY:0,maxX:100,maxY:100};
let spatialCell=4;
const layers=new Map();
let activeJob=null;
let projectReady=false;

function boundsIntersect(a,b){return !!a&&!!b&&!(a.maxX<b.minX||a.minX>b.maxX||a.maxY<b.minY||a.minY>b.maxY)}
function packedPolyArray(o){return o&&o.type==='poly'&&o.p&&(Array.isArray(o.p)||ArrayBuffer.isView(o.p))?o.p:null}
function polyBoundsObject(o){
  const p=packedPolyArray(o);
  if(p&&p.length>=2){let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;for(let i=0;i+1<p.length;i+=2){const x=Number(p[i]),y=Number(p[i+1]);if(x<minX)minX=x;if(x>maxX)maxX=x;if(y<minY)minY=y;if(y>maxY)maxY=y}return Number.isFinite(minX)?{minX,minY,maxX,maxY}:null}
  const pts=Array.isArray(o?.pts)?o.pts:null;if(!pts?.length)return null;let minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;for(const q of pts){const x=Number(q.x),y=Number(q.y);if(x<minX)minX=x;if(x>maxX)maxX=x;if(y<minY)minY=y;if(y>maxY)maxY=y}return {minX,minY,maxX,maxY};
}
function objBounds(o){
  if(!o)return null;if(o.__wb)return o.__wb;let b=null;
  if(o.type==='line'){const pad=(o.w||0)/2;b={minX:Math.min(o.x1,o.x2)-pad,minY:Math.min(o.y1,o.y2)-pad,maxX:Math.max(o.x1,o.x2)+pad,maxY:Math.max(o.y1,o.y2)+pad}}
  else if(o.type==='poly')b=polyBoundsObject(o);
  else if(o.type==='rect')b={minX:o.x,minY:o.y,maxX:o.x+o.w,maxY:o.y+o.h};
  else if(o.type==='oval')b={minX:o.x-o.w/2,minY:o.y-o.h/2,maxX:o.x+o.w/2,maxY:o.y+o.h/2};
  else if(Number.isFinite(o.r))b={minX:o.x-o.r,minY:o.y-o.r,maxX:o.x+o.r,maxY:o.y+o.r};
  if(b)Object.defineProperty(o,'__wb',{value:b,writable:true,configurable:true});return b;
}
function buildLayerSpatial(layer){
  const t0=performance.now(),objs=layer.objects||[],map=new Map(),minX=Number(projectBounds.minX)||0,minY=Number(projectBounds.minY)||0,cell=spatialCell;let orderSensitive=false,lastPol=null,refs=0;
  for(let oi=0;oi<objs.length;oi++){
    const o=objs[oi],pol=o?.pol==='clear'?'clear':'dark';if(lastPol!==null&&pol!==lastPol)orderSensitive=true;lastPol=pol;const b=objBounds(o);if(!b)continue;
    const x0=Math.floor((b.minX-minX)/cell),x1=Math.floor((b.maxX-minX)/cell),y0=Math.floor((b.minY-minY)/cell),y1=Math.floor((b.maxY-minY)/cell);
    for(let x=x0;x<=x1;x++)for(let y=y0;y<=y1;y++){const k=x+','+y;let arr=map.get(k);if(!arr){arr=[];map.set(k,arr)}arr.push(oi);refs++}
  }
  layer.spatial={cell,minX,minY,map,orderSensitive,marks:new Uint32Array(objs.length),generation:0};
  return {buildMs:performance.now()-t0,cells:map.size,refs,orderSensitive};
}
function objectsInView(layer,view){
  const s=layer?.spatial,objs=layer?.objects||[];if(!s)return objs.filter(o=>boundsIntersect(objBounds(o),view));
  const x0=Math.floor((view.minX-s.minX)/s.cell),x1=Math.floor((view.maxX-s.minX)/s.cell),y0=Math.floor((view.minY-s.minY)/s.cell),y1=Math.floor((view.maxY-s.minY)/s.cell),hits=[];
  let gen=(s.generation+1)>>>0;if(gen===0){s.marks.fill(0);gen=1}s.generation=gen;
  for(let x=x0;x<=x1;x++)for(let y=y0;y<=y1;y++){const arr=s.map.get(x+','+y);if(!arr)continue;for(const oi of arr){if(s.marks[oi]===gen)continue;s.marks[oi]=gen;const o=objs[oi];if(boundsIntersect(objBounds(o),view))hits.push(oi)}}
  if(s.orderSensitive&&hits.length>1)hits.sort((a,b)=>a-b);
  const out=new Array(hits.length);for(let i=0;i<hits.length;i++)out[i]=objs[hits[i]];return out;
}
function binaryChunkAt(layer,oi){const size=layer.chunkSize||2500,ci=Math.floor(oi/size);return layer.chunks[ci]||null}
function binaryLocalIndex(ch,oi){return oi-ch.start}
function binaryBoundsIntersects(layer,oi,view){const ch=binaryChunkAt(layer,oi);if(!ch||!ch.bounds)return false;const li=binaryLocalIndex(ch,oi),b=li*4,a=ch.bounds;return !(a[b+2]<view.minX||a[b]>view.maxX||a[b+3]<view.minY||a[b+1]>view.maxY)}
function buildLayerSpatialBinary(layer){
  const t0=performance.now(),map=new Map(),minX=Number(projectBounds.minX)||0,minY=Number(projectBounds.minY)||0,cell=spatialCell,total=layer.total||0;let orderSensitive=false,lastPol=null,refs=0;
  for(const ch of layer.chunks){if(!ch)continue;const n=ch.count||ch.types.length;ch.bounds=new Float64Array(n*4);for(let li=0;li<n;li++){
    const tc=ch.types[li],fl=ch.flags[li]||0,pol=(fl&1)?'clear':'dark';if(lastPol!==null&&pol!==lastPol)orderSensitive=true;lastPol=pol;const g=li*6,bp=li*4;let x0=0,y0=0,x1=0,y1=0;
    if(tc===1){const pad=(ch.geom[g+4]||0)/2;x0=Math.min(ch.geom[g],ch.geom[g+2])-pad;y0=Math.min(ch.geom[g+1],ch.geom[g+3])-pad;x1=Math.max(ch.geom[g],ch.geom[g+2])+pad;y1=Math.max(ch.geom[g+1],ch.geom[g+3])+pad}
    else if(tc===2){const off=(ch.polyOffset[li]||0)*2,cnt=(ch.polyCount[li]||0)*2;let mnx=Infinity,mny=Infinity,mxx=-Infinity,mxy=-Infinity;for(let k=0;k<cnt;k+=2){const x=ch.polyCoords[off+k],y=ch.polyCoords[off+k+1];if(x<mnx)mnx=x;if(x>mxx)mxx=x;if(y<mny)mny=y;if(y>mxy)mxy=y}if(!Number.isFinite(mnx))continue;x0=mnx;y0=mny;x1=mxx;y1=mxy}
    else if(tc===3){x0=ch.geom[g];y0=ch.geom[g+1];x1=x0+ch.geom[g+2];y1=y0+ch.geom[g+3]}
    else if(tc===4){const x=ch.geom[g],y=ch.geom[g+1],w=ch.geom[g+2],h=ch.geom[g+3];x0=x-w/2;y0=y-h/2;x1=x+w/2;y1=y+h/2}
    else if(tc===5){const x=ch.geom[g],y=ch.geom[g+1],r=ch.geom[g+2];x0=x-r;y0=y-r;x1=x+r;y1=y+r}else continue;
    ch.bounds[bp]=x0;ch.bounds[bp+1]=y0;ch.bounds[bp+2]=x1;ch.bounds[bp+3]=y1;const oi=ch.start+li,cx0=Math.floor((x0-minX)/cell),cx1=Math.floor((x1-minX)/cell),cy0=Math.floor((y0-minY)/cell),cy1=Math.floor((y1-minY)/cell);for(let x=cx0;x<=cx1;x++)for(let y=cy0;y<=cy1;y++){const k=x+','+y;let arr=map.get(k);if(!arr){arr=[];map.set(k,arr)}arr.push(oi);refs++}
  }}
  layer.spatial={cell,minX,minY,map,orderSensitive,marks:new Uint32Array(total),generation:0};return {buildMs:performance.now()-t0,cells:map.size,refs,orderSensitive};
}
function binaryIndicesInView(layer,view){const s=layer.spatial;if(!s)return [];const x0=Math.floor((view.minX-s.minX)/s.cell),x1=Math.floor((view.maxX-s.minX)/s.cell),y0=Math.floor((view.minY-s.minY)/s.cell),y1=Math.floor((view.maxY-s.minY)/s.cell),hits=[];let gen=(s.generation+1)>>>0;if(gen===0){s.marks.fill(0);gen=1}s.generation=gen;for(let x=x0;x<=x1;x++)for(let y=y0;y<=y1;y++){const arr=s.map.get(x+','+y);if(!arr)continue;for(const oi of arr){if(s.marks[oi]===gen)continue;s.marks[oi]=gen;if(binaryBoundsIntersects(layer,oi,view))hits.push(oi)}}if(s.orderSensitive&&hits.length>1)hits.sort((a,b)=>a-b);return hits}
function binaryLineWidth(ch,li,s,dpr=1){const base=(ch.geom[li*6+4]||0)*s*dpr;if(!(ch.flags[li]&8))return Math.max(1,base);return Math.max(1,base+Math.min(1.25*dpr,Math.max(.45*dpr,base*.035)))}
function drawBinaryObject(c,layer,oi,tfx,tfy,s,dpr=1,clearMode='erase'){
  const ch=binaryChunkAt(layer,oi);if(!ch)return;const li=binaryLocalIndex(ch,oi),tc=ch.types[li],fl=ch.flags[li]||0,g=li*6,clear=!!(fl&1),oldStroke=c.strokeStyle,oldFill=c.fillStyle,oldAlpha=c.globalAlpha,oldComp=c.globalCompositeOperation,restore=()=>{if(clear){c.strokeStyle=oldStroke;c.fillStyle=oldFill;c.globalAlpha=oldAlpha;c.globalCompositeOperation=oldComp}};if(clear){c.globalCompositeOperation=clearMode==='erase'?'destination-out':'source-over';c.globalAlpha=1;c.strokeStyle=clearMode==='erase'?'#000':'#0b0f14';c.fillStyle=clearMode==='erase'?'#000':'#0b0f14'}
  if(tc===1){c.lineWidth=binaryLineWidth(ch,li,s,dpr);c.lineCap=(fl&2)?'butt':((fl&4)?'square':'round');c.lineJoin=(fl&2)?'miter':'round';c.beginPath();c.moveTo(tfx(ch.geom[g]),tfy(ch.geom[g+1]));c.lineTo(tfx(ch.geom[g+2]),tfy(ch.geom[g+3]));c.stroke()}
  else if(tc===2){const off=(ch.polyOffset[li]||0)*2,cnt=(ch.polyCount[li]||0)*2;if(cnt<6){restore();return}c.beginPath();c.moveTo(tfx(ch.polyCoords[off]),tfy(ch.polyCoords[off+1]));for(let k=2;k<cnt;k+=2)c.lineTo(tfx(ch.polyCoords[off+k]),tfy(ch.polyCoords[off+k+1]));c.closePath();c.fill()}
  else if(tc===3)c.fillRect(tfx(ch.geom[g]),tfy(ch.geom[g+1]+ch.geom[g+3]),(ch.geom[g+2]*s)*dpr,(ch.geom[g+3]*s)*dpr);
  else if(tc===4){c.beginPath();c.ellipse(tfx(ch.geom[g]),tfy(ch.geom[g+1]),Math.max(1,ch.geom[g+2]*s/2*dpr),Math.max(1,ch.geom[g+3]*s/2*dpr),0,0,Math.PI*2);c.fill()}
  else if(tc===5){c.beginPath();c.arc(tfx(ch.geom[g]),tfy(ch.geom[g+1]),Math.max(1,ch.geom[g+2]*s*dpr),0,Math.PI*2);c.fill()}restore();
}
function drawBinaryObjectsTo(c,layer,refs,tfx,tfy,s,dpr=1,clearMode='erase'){
  for(let i=0;i<refs.length;){const oi=refs[i],ch=binaryChunkAt(layer,oi);if(!ch){i++;continue}const li=binaryLocalIndex(ch,oi),tc=ch.types[li];if(tc!==1){drawBinaryObject(c,layer,oi,tfx,tfy,s,dpr,clearMode);i++;continue}const fl=ch.flags[li]||0,clear=!!(fl&1),cap=(fl&2)?'butt':((fl&4)?'square':'round'),width=binaryLineWidth(ch,li,s,dpr),oldStroke=c.strokeStyle,oldFill=c.fillStyle,oldAlpha=c.globalAlpha,oldComp=c.globalCompositeOperation;if(clear){c.globalCompositeOperation=clearMode==='erase'?'destination-out':'source-over';c.globalAlpha=1;c.strokeStyle=clearMode==='erase'?'#000':'#0b0f14';c.fillStyle=clearMode==='erase'?'#000':'#0b0f14'}c.lineWidth=width;c.lineCap=cap;c.lineJoin=cap==='butt'?'miter':'round';c.beginPath();let j=i;for(;j<refs.length;j++){const qoi=refs[j],qch=binaryChunkAt(layer,qoi);if(!qch)break;const qli=binaryLocalIndex(qch,qoi),qfl=qch.flags[qli]||0;if(qch.types[qli]!==1||!!(qfl&1)!==clear||((qfl&2)?'butt':((qfl&4)?'square':'round'))!==cap||Math.abs(binaryLineWidth(qch,qli,s,dpr)-width)>1e-9)break;const qg=qli*6;c.moveTo(tfx(qch.geom[qg]),tfy(qch.geom[qg+1]));c.lineTo(tfx(qch.geom[qg+2]),tfy(qch.geom[qg+3]))}c.stroke();if(clear){c.strokeStyle=oldStroke;c.fillStyle=oldFill;c.globalAlpha=oldAlpha;c.globalCompositeOperation=oldComp}i=j}
}
function lineWidthForScale(o,s,dpr=1){const base=(o.w||0)*s*dpr;if(!o.fillLine)return Math.max(1,base);return Math.max(1,base+Math.min(1.25*dpr,Math.max(.45*dpr,base*.035)))}
function polyVertexCount(o){const p=packedPolyArray(o);return p?Math.floor(p.length/2):(Array.isArray(o?.pts)?o.pts.length:0)}
function drawObjTo(c,o,tfx,tfy,s,dpr=1,clearMode='erase'){
  const clear=o.pol==='clear',oldStroke=c.strokeStyle,oldFill=c.fillStyle,oldAlpha=c.globalAlpha,oldComp=c.globalCompositeOperation,restore=()=>{if(clear){c.strokeStyle=oldStroke;c.fillStyle=oldFill;c.globalAlpha=oldAlpha;c.globalCompositeOperation=oldComp}};
  if(clear){c.globalCompositeOperation=clearMode==='erase'?'destination-out':'source-over';c.globalAlpha=1;c.strokeStyle=clearMode==='erase'?'#000':'#0b0f14';c.fillStyle=clearMode==='erase'?'#000':'#0b0f14'}
  if(o.type==='line'){c.lineWidth=lineWidthForScale(o,s,dpr);c.lineCap=o.cap||'round';c.lineJoin=o.cap==='butt'?'miter':'round';c.beginPath();c.moveTo(tfx(o.x1),tfy(o.y1));c.lineTo(tfx(o.x2),tfy(o.y2));c.stroke()}
  else if(o.type==='poly'){const packed=packedPolyArray(o),count=polyVertexCount(o);if(count<3){restore();return}c.beginPath();if(packed){c.moveTo(tfx(packed[0]),tfy(packed[1]));for(let i=2;i+1<packed.length;i+=2)c.lineTo(tfx(packed[i]),tfy(packed[i+1]))}else{c.moveTo(tfx(o.pts[0].x),tfy(o.pts[0].y));for(let i=1;i<o.pts.length;i++)c.lineTo(tfx(o.pts[i].x),tfy(o.pts[i].y))}c.closePath();c.fill()}
  else if(o.type==='rect')c.fillRect(tfx(o.x),tfy(o.y+o.h),(o.w*s)*dpr,(o.h*s)*dpr);
  else if(o.type==='oval'){c.beginPath();c.ellipse(tfx(o.x),tfy(o.y),Math.max(1,o.w*s/2*dpr),Math.max(1,o.h*s/2*dpr),0,0,Math.PI*2);c.fill()}
  else{c.beginPath();c.arc(tfx(o.x),tfy(o.y),Math.max(1,o.r*s*dpr),0,Math.PI*2);c.fill()}
  restore();
}
function drawObjectsTo(c,objs,tfx,tfy,s,dpr=1,clearMode='erase'){
  for(let i=0;i<objs.length;){
    const o=objs[i];
    if(o?.type!=='line'){drawObjTo(c,o,tfx,tfy,s,dpr,clearMode);i++;continue}
    const clear=o.pol==='clear',width=lineWidthForScale(o,s,dpr),cap=o.cap||'round',join=cap==='butt'?'miter':'round',oldStroke=c.strokeStyle,oldFill=c.fillStyle,oldAlpha=c.globalAlpha,oldComp=c.globalCompositeOperation;
    if(clear){c.globalCompositeOperation=clearMode==='erase'?'destination-out':'source-over';c.globalAlpha=1;c.strokeStyle=clearMode==='erase'?'#000':'#0b0f14';c.fillStyle=clearMode==='erase'?'#000':'#0b0f14'}
    c.lineWidth=width;c.lineCap=cap;c.lineJoin=join;c.beginPath();let j=i;
    for(;j<objs.length;j++){const q=objs[j];if(q?.type!=='line'||(q.pol==='clear')!==clear||(q.cap||'round')!==cap||Math.abs(lineWidthForScale(q,s,dpr)-width)>1e-9)break;c.moveTo(tfx(q.x1),tfy(q.y1));c.lineTo(tfx(q.x2),tfy(q.y2))}
    c.stroke();if(clear){c.strokeStyle=oldStroke;c.fillStyle=oldFill;c.globalAlpha=oldAlpha;c.globalCompositeOperation=oldComp}i=j;
  }
}
function makeTileGeometry(px,ix,iy,tilePx,gutterPx){
  const world=tilePx/px,gutterMm=gutterPx/px,minX=(Number(projectBounds.minX)||0)+ix*world,maxX=minX+world,minY=(Number(projectBounds.minY)||0)+iy*world,maxY=minY+world;
  return {world,gutterMm,minX,maxX,minY,maxY,query:{minX:minX-gutterMm,minY:minY-gutterMm,maxX:maxX+gutterMm,maxY:maxY+gutterMm}};
}
function renderBoardTile(job,task){
  const t0=performance.now(),tilePx=job.tilePx,g=job.gutterPx,size=tilePx+g*2,geo=makeTileGeometry(job.px,task.ix,task.iy,tilePx,g),{minX,minY,maxX,maxY,query}=geo;
  const out=new OffscreenCanvas(size,size),oc=out.getContext('2d',{alpha:true}),scratch=new OffscreenCanvas(size,size),sc=scratch.getContext('2d',{alpha:true}),tfx=x=>(x-minX)*job.px+g,tfy=y=>(maxY-y)*job.px+g,comp=job.blend&&job.layerStates.length>1?'screen':'source-over';let count=0;
  oc.setTransform(1,0,0,1,0,0);oc.globalCompositeOperation='source-over';oc.globalAlpha=1;oc.clearRect(0,0,size,size);
  for(const st of job.layerStates){
    const l=layers.get(st.id);if(!l||Number(l.revision)!==Number(st.revision))continue;const refs=l.binary?binaryIndicesInView(l,query):objectsInView(l,query);if(!refs.length)continue;count+=refs.length;
    sc.setTransform(1,0,0,1,0,0);sc.globalCompositeOperation='source-over';sc.globalAlpha=1;sc.clearRect(0,0,size,size);sc.strokeStyle=st.color;sc.fillStyle=st.color;if(l.binary)drawBinaryObjectsTo(sc,l,refs,tfx,tfy,job.px,1,'erase');else drawObjectsTo(sc,refs,tfx,tfy,job.px,1,'erase');
    oc.globalCompositeOperation=comp;oc.globalAlpha=Number.isFinite(st.opacity)?st.opacity:1;oc.drawImage(scratch,0,0);
  }
  oc.globalCompositeOperation='source-over';oc.globalAlpha=1;const bitmap=out.transferToImageBitmap();return {bitmap,count,minX,minY,maxX,maxY,ms:performance.now()-t0};
}
function runJobStep(){
  const job=activeJob;if(!job||job.cancelled||job.token!==projectToken)return;
  const batch=[],transfers=[],started=performance.now();let batchWorst=0;
  const batchLimit=job.tiles===0?1:Math.max(1,Math.min(8,Number(job.batchLimit)||3));
  while(job.index<job.tasks.length&&batch.length<batchLimit){
    const task=job.tasks[job.index++],r=renderBoardTile(job,task);job.tiles++;job.worstMs=Math.max(job.worstMs,r.ms);job.rasterMs+=r.ms;batchWorst=Math.max(batchWorst,r.ms);batch.push({key:task.key,ix:task.ix,iy:task.iy,count:r.count,minX:r.minX,minY:r.minY,maxX:r.maxX,maxY:r.maxY,gutterPx:job.gutterPx,bitmap:r.bitmap,ms:r.ms});transfers.push(r.bitmap);
    // Keep cancellation responsive even on easy tiles.
    if(performance.now()-started>14)break;
  }
  if(batch.length)self.postMessage({type:'tiles',token:projectToken,jobId:job.id,tiles:batch,index:job.index,total:job.tasks.length,batchWorstMs:batchWorst},transfers);
  if(job.index<job.tasks.length&&!job.cancelled){setTimeout(runJobStep,0);return}
  if(!job.cancelled)self.postMessage({type:'job-done',token:projectToken,jobId:job.id,tiles:job.tiles,worstMs:job.worstMs,rasterMs:job.rasterMs,totalMs:performance.now()-job.started});
  if(activeJob===job)activeJob=null;
}
function resetProject(token){if(activeJob)activeJob.cancelled=true;activeJob=null;layers.clear();projectToken=token||projectToken+1;projectReady=false}

function binaryMagicAt(buffer,base=0){
  // TextDecoder.decode() rejects ArrayBufferView values backed by SharedArrayBuffer
  // in Chromium. The file magic is fixed 7-byte ASCII, so validate it directly
  // without copying the shared geometry store.
  const u8=new Uint8Array(buffer,base,8),want=[65,82,88,71,69,79,51];
  for(let i=0;i<want.length;i++)if(u8[i]!==want[i])return false;
  return true;
}
function binaryMagicLabel(buffer,base=0){
  const u8=new Uint8Array(buffer,base,Math.min(8,Math.max(0,buffer.byteLength-base)));let out='';
  for(let i=0;i<u8.length&&u8[i]!==0;i++)out+=String.fromCharCode(u8[i]);
  return out;
}
function decodeDirectBinaryLayer(buffer,meta){
  const base=Math.max(0,Number(meta?.offset)||0),available=Math.max(0,Number(meta?.bytes)||0);const tag=buffer?Object.prototype.toString.call(buffer):'',isBuffer=tag==='[object ArrayBuffer]'||tag==='[object SharedArrayBuffer]'||(buffer&&typeof buffer.byteLength==='number');if(!isBuffer||buffer.byteLength<base+64)throw Error(`direct-binary-short-layer:${tag||typeof buffer}`);
  if(!binaryMagicAt(buffer,base))throw Error(`direct-binary-magic:${binaryMagicLabel(buffer,base)}`);
  const dv=new DataView(buffer,base,64),version=dv.getUint32(8,true),headerSize=dv.getUint32(12,true),count=dv.getUint32(16,true),polyVertices=dv.getUint32(20,true),revision=dv.getUint32(24,true);if(version!==1||headerSize!==64)throw Error(`direct-binary-version:${version}/${headerSize}`);
  const typesOffset=dv.getUint32(32,true),flagsOffset=dv.getUint32(36,true),geomOffset=dv.getUint32(40,true),polyOffsetOffset=dv.getUint32(44,true),polyCountOffset=dv.getUint32(48,true),polyCoordsOffset=dv.getUint32(52,true),byteLength=dv.getUint32(56,true);if(available&&byteLength!==available)throw Error(`direct-binary-layer-length:${byteLength}/${available}`);if(base+byteLength>buffer.byteLength)throw Error(`direct-binary-container-length:${base+byteLength}/${buffer.byteLength}`);
  const types=new Uint8Array(buffer,base+typesOffset,count),flags=new Uint8Array(buffer,base+flagsOffset,count),geom=new Float64Array(buffer,base+geomOffset,count*6),polyOffset=new Uint32Array(buffer,base+polyOffsetOffset,count),polyCount=new Uint32Array(buffer,base+polyCountOffset,count),polyCoords=new Float64Array(buffer,base+polyCoordsOffset,polyVertices*2);
  const id=String(meta?.id||''),layer={id,revision:Number(meta?.revision??revision)||0,binary:true,total:count,chunkSize:Math.max(1,count),chunks:[],spatial:null,directBuffer:buffer,direct:true};layer.chunks[0]={start:0,count,types,flags,geom,polyOffset,polyCount,polyCoords,bounds:null};return layer;
}
async function loadSharedBinaryProject(m){
  const token=m.token;resetProject(token);projectBounds=m.bounds||m.manifest?.bounds||projectBounds;spatialCell=Math.max(0.25,Number(m.cell)||4);self.postMessage({type:'project-begin',token:projectToken,version:WORKER_VERSION,direct:true,shared:true});
  const started=performance.now();let totalBytes=0,objects=0,cells=0;
  try{
    const manifest=m.manifest,buffer=m.buffer;if(token!==projectToken)return;
    const sharedTag=buffer?Object.prototype.toString.call(buffer):'';if(!buffer||typeof buffer.byteLength!=='number'||sharedTag==='[object ArrayBuffer]')throw Error(`shared-buffer-unavailable:${sharedTag||typeof buffer}`);
    if(manifest?.format!=='ardenix.render-geometry'||Number(manifest?.version)!==1)throw Error('shared-binary-manifest-format');if(Number(manifest.totalBytes)!==buffer.byteLength)throw Error(`shared-binary-total:${buffer.byteLength}/${manifest.totalBytes}`);if(manifest.bounds)projectBounds=manifest.bounds;
    if(m.autoCell){const w=Math.max(1,Number(projectBounds.maxX)-Number(projectBounds.minX)),h=Math.max(1,Number(projectBounds.maxY)-Number(projectBounds.minY));spatialCell=Math.max(2,Math.min(12,Math.max(w,h)/90))}
    const metas=manifest.layers||[];for(let i=0;i<metas.length;i++){if(token!==projectToken)return;const t0=performance.now(),meta=metas[i],layer=decodeDirectBinaryLayer(buffer,meta);layers.set(layer.id,layer);const stats=buildLayerSpatialBinary(layer);objects+=layer.total;cells+=stats.cells;totalBytes+=Number(meta.bytes)||0;self.postMessage({type:'layer-ready',token:projectToken,id:layer.id,objects:layer.total,binary:true,direct:true,shared:true,fetchBuildMs:performance.now()-t0,...stats});}
    if(token!==projectToken)return;projectReady=true;self.postMessage({type:'project-ready',token:projectToken,layers:layers.size,objects,cells,version:WORKER_VERSION,direct:true,shared:true,directBytes:totalBytes,directMs:performance.now()-started,manifestBytes:Number(manifest.totalBytes)||0});
  }catch(error){if(token!==projectToken)return;layers.clear();projectReady=false;self.postMessage({type:'direct-sync-error',token:projectToken,error:String(error?.message||error),version:WORKER_VERSION,shared:true});}
}
async function prepareSharedBinaryProject(m){
  const token=m.token;resetProject(token);projectBounds=m.bounds||projectBounds;spatialCell=Math.max(0.25,Number(m.cell)||4);self.postMessage({type:'project-begin',token:projectToken,version:WORKER_VERSION,direct:true,shared:true,preparing:true});
  const started=performance.now();
  try{
    if(typeof SharedArrayBuffer==='undefined')throw Error('SharedArrayBuffer unavailable');
    const [mr,br]=await Promise.all([fetch(m.manifestUrl,{cache:'no-store'}),fetch(m.binaryUrl,{cache:'no-store'})]);if(!mr.ok)throw Error(`manifest-http-${mr.status}`);if(!br.ok)throw Error(`binary-http-${br.status}`);const [manifest,ab]=await Promise.all([mr.json(),br.arrayBuffer()]);if(token!==projectToken)return;if(Number(manifest.totalBytes)!==ab.byteLength)throw Error(`shared-prepare-total:${ab.byteLength}/${manifest.totalBytes}`);
    const sab=new SharedArrayBuffer(ab.byteLength);new Uint8Array(sab).set(new Uint8Array(ab));
    // V10.4.2: preparation worker only creates the shared store. The main thread
    // then sends begin-project-shared to worker 0 and all peers uniformly. This
    // removes the previous double reset/decode race on worker 0.
    self.postMessage({type:'shared-project-prepared',token:projectToken,version:WORKER_VERSION,manifest,buffer:sab,bytes:sab.byteLength,prepareMs:performance.now()-started});
  }catch(error){if(token!==projectToken)return;self.postMessage({type:'direct-sync-error',token:projectToken,error:String(error?.message||error),version:WORKER_VERSION,shared:true});}
}

async function loadDirectBinaryProject(m){
  const token=m.token;resetProject(token);projectBounds=m.bounds||projectBounds;spatialCell=Math.max(0.25,Number(m.cell)||4);self.postMessage({type:'project-begin',token:projectToken,version:WORKER_VERSION,direct:true});
  const started=performance.now();let totalBytes=0,objects=0,cells=0;
  try{
    const [mr,br]=await Promise.all([fetch(m.manifestUrl,{cache:'no-store'}),fetch(m.binaryUrl,{cache:'no-store'})]);if(!mr.ok)throw Error(`manifest-http-${mr.status}`);if(!br.ok)throw Error(`binary-http-${br.status}`);const [manifest,buffer]=await Promise.all([mr.json(),br.arrayBuffer()]);if(token!==projectToken)return;if(manifest?.format!=='ardenix.render-geometry'||Number(manifest?.version)!==1)throw Error('direct-binary-manifest-format');if(Number(manifest.totalBytes)!==buffer.byteLength)throw Error(`direct-binary-total:${buffer.byteLength}/${manifest.totalBytes}`);if(manifest.bounds)projectBounds=manifest.bounds;if(m.autoCell){const w=Math.max(1,Number(projectBounds.maxX)-Number(projectBounds.minX)),h=Math.max(1,Number(projectBounds.maxY)-Number(projectBounds.minY));spatialCell=Math.max(2,Math.min(12,Math.max(w,h)/90))}
    const metas=manifest.layers||[];for(let i=0;i<metas.length;i++){if(token!==projectToken)return;const t0=performance.now(),meta=metas[i],layer=decodeDirectBinaryLayer(buffer,meta);layers.set(layer.id,layer);const stats=buildLayerSpatialBinary(layer);objects+=layer.total;cells+=stats.cells;totalBytes+=Number(meta.bytes)||0;self.postMessage({type:'layer-ready',token:projectToken,id:layer.id,objects:layer.total,binary:true,direct:true,fetchBuildMs:performance.now()-t0,...stats});}
    if(token!==projectToken)return;projectReady=true;self.postMessage({type:'project-ready',token:projectToken,layers:layers.size,objects,cells,version:WORKER_VERSION,direct:true,directBytes:totalBytes,directMs:performance.now()-started,manifestBytes:Number(manifest.totalBytes)||0});
  }catch(error){if(token!==projectToken)return;layers.clear();projectReady=false;self.postMessage({type:'direct-sync-error',token:projectToken,error:String(error?.message||error),version:WORKER_VERSION});}
}

self.onmessage=(ev)=>{
  const m=ev.data||{};
  if(m.type==='reset'){resetProject(m.token);self.postMessage({type:'reset-done',token:projectToken,version:WORKER_VERSION});return}
  if(m.type==='prepare-project-shared'){prepareSharedBinaryProject(m);return;}
  if(m.type==='begin-project-shared'){loadSharedBinaryProject(m);return;}
  if(m.type==='begin-project-direct'){loadDirectBinaryProject(m);return;}
  if(m.type==='begin-project'){
    resetProject(m.token);projectBounds=m.bounds||projectBounds;spatialCell=Math.max(0.25,Number(m.cell)||4);self.postMessage({type:'project-begin',token:projectToken,version:WORKER_VERSION,direct:false});return;
  }
  if(m.type==='sync-layer-binary-chunk'){
    if(m.token!==projectToken)return;const src=m.layer||{},id=src.id,total=Math.max(0,Number(src.total)||0),start=Math.max(0,Number(src.start)||0),count=Math.max(0,Number(src.count)||0),chunkSize=Math.max(1,Number(src.chunkSize)||2500);let layer=layers.get(id);
    if(!layer||start===0){layer={id,revision:Number(src.revision)||0,binary:true,total,chunkSize,chunks:[],spatial:null};layers.set(id,layer)}
    const ci=Math.floor(start/chunkSize);layer.chunks[ci]={start,count,types:src.types,flags:src.flags,geom:src.geom,polyOffset:src.polyOffset,polyCount:src.polyCount,polyCoords:src.polyCoords,bounds:null};const next=start+count;
    if(src.final||next>=total){const stats=buildLayerSpatialBinary(layer);self.postMessage({type:'layer-ready',token:projectToken,id:layer.id,objects:layer.total,binary:true,...stats})}
    else self.postMessage({type:'layer-chunk-ready',token:projectToken,id,next,total,binary:true});return;
  }
  if(m.type==='sync-layer-chunk'){
    if(m.token!==projectToken)return;const src=m.layer||{},id=src.id,total=Math.max(0,Number(src.total)||0),start=Math.max(0,Number(src.start)||0),part=src.objects||[];let layer=layers.get(id);
    if(!layer||start===0){layer={id,revision:Number(src.revision)||0,objects:new Array(total),spatial:null};layers.set(id,layer)}
    for(let i=0;i<part.length;i++)layer.objects[start+i]=part[i];const next=start+part.length;
    if(src.final||next>=total){const stats=buildLayerSpatial(layer);self.postMessage({type:'layer-ready',token:projectToken,id:layer.id,objects:layer.objects.length,...stats})}
    else self.postMessage({type:'layer-chunk-ready',token:projectToken,id,next,total});
    return;
  }
  if(m.type==='finish-project'){
    if(m.token!==projectToken)return;projectReady=true;let objects=0,cells=0;for(const l of layers.values()){objects+=l.binary?(l.total||0):(l.objects?.length||0);cells+=l.spatial?.map?.size||0}self.postMessage({type:'project-ready',token:projectToken,layers:layers.size,objects,cells,version:WORKER_VERSION});return;
  }
  if(m.type==='cancel-job'){
    if(activeJob&&(!m.jobId||activeJob.id===m.jobId))activeJob.cancelled=true;return;
  }
  if(m.type==='render-job'){
    if(m.token!==projectToken||!projectReady){self.postMessage({type:'job-error',token:m.token,jobId:m.jobId,error:'worker-project-not-ready'});return}
    if(activeJob)activeJob.cancelled=true;
    activeJob={id:m.jobId,token:m.token,px:Number(m.px)||1,tilePx:Number(m.tilePx)||64,gutterPx:Number(m.gutterPx)||4,blend:!!m.blend,layerStates:m.layerStates||[],tasks:m.tasks||[],index:0,started:performance.now(),tiles:0,worstMs:0,rasterMs:0,cancelled:false,batchLimit:Math.max(1,Math.min(8,Number(m.batchLimit)||3))};
    setTimeout(runJobStep,Math.max(0,Number(m.delayMs)||0));return;
  }
  if(m.type==='ping')self.postMessage({type:'pong',version:WORKER_VERSION,token:projectToken,ready:projectReady,layers:layers.size});
};
