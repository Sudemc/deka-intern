const assert=require('assert'),a=require('../static/js/pcb-manufacturing-alpha4.js');
const line=(x1,y1,x2,y2)=>({type:'line',x1,y1,x2,y2,w:.2}),rect=(x,y,w,h)=>[line(x,y,x+w,y),line(x+w,y,x+w,y+h),line(x+w,y+h,x,y+h),line(x,y+h,x,y)];
const outer={kind:'outline',name:'panel.gko',objects:rect(0,0,40,30)},p=a.validatedProfile(outer,false);
for(const semanticRole of ['inner_copper','auxiliary','non_surface_drill']){
 const layer={kind:'gerber',name:'unrecognized.gbr',meta:{classification:{semanticRole}},objects:rect(5,5,5,5)};
 assert.equal(a.role(layer),'excluded');assert(!a.profileCandidate(layer));assert(!a.profileAvailability(layer).outer.ok);assert(!a.routeAvailability(p,layer,2,outer,[]).closed.ok);
 assert.equal(a.holes([layer],p).result.length,0);
}
const route={kind:'gerber',name:'route.gm2',objects:rect(5,5,5,5)};
assert(a.routeAvailability(p,route,2,outer,[]).closed.ok);
const hole={kind:'drill',name:'hole.dat',meta:{x2FileFunction:'NonPlated,1,2,NPTH,Drill'},objects:[{type:'circle',x:10,y:10,r:.4,diameter:.8}]};
assert.equal(a.holes([hole],p).result[0].plating,'npth');
console.log('PASS 3D load-time preflight: inner/auxiliary/non-through excluded, genuine manual route and X2 NPTH retained');
