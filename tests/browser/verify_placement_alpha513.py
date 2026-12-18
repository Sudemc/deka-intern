"""Real DOM selection/preview checks. Optional parser JSON for onay235, not distributed."""
from playwright.sync_api import sync_playwright
from pathlib import Path
import json,re,os,shutil,sys
root=Path(__file__).resolve().parents[2]
h=(root/'static/index.html').read_text();styles=[(root/'static/css'/f).read_text() for f in re.findall(r'<link rel="stylesheet" href="/static/css/([^?]+)\?',h)];scripts=re.findall(r'<script src="/static/js/([^?]+)\?',h);h=re.sub(r'<script\b[^>]*>.*?</script>','',h,flags=re.S|re.I);h=re.sub(r'<link\b[^>]+>','',h);h=h.replace('</head>','<style>'+'\n'.join(styles)+'</style></head>')
with sync_playwright() as p:
 b=p.chromium.launch(executable_path=os.environ.get('ARDENIX_CHROMIUM') or shutil.which('chromium') or shutil.which('chromium-browser'),headless=True,args=['--no-sandbox','--disable-dev-shm-usage']);page=b.new_page(viewport={'width':1500,'height':900});errs=[];page.on('pageerror',lambda e:errs.append(str(e)));page.set_content(h,wait_until='domcontentloaded');page.evaluate("Object.defineProperty(window,'localStorage',{value:{getItem:key=>key==='ardenix.renderer.v2'?'legacy':null,setItem:()=>{},removeItem:()=>{}}});")
 for f in scripts:page.add_script_tag(content=(root/'static/js'/f).read_text())
 data=json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv)>1 else json.loads((root/'tests/fixtures/transform_ui_alpha511.json').read_text());data.pop('jobId',None);page.evaluate('j=>loadProject(j)',data);page.wait_for_timeout(700)

 ids=page.evaluate('Object.fromEntries(project.layers.map(l=>[l.name,l.id]))');a=ids['test-F_Cu.gbr'];d=ids['drill_map.gbr'];mask=ids['test-F_Mask.gbr']
 page.evaluate('(ids)=>ArdenixTransformUI511.selectIds(ids)',[a,mask]);before=page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))');styles0=page.evaluate('project.layers.map(l=>[l.id,l.visible,l.opacity])');rev=page.evaluate('project.geometryRevision');hist=page.evaluate('ArdenixEditTools.history().undo.length')
 def state():return page.evaluate('ArdenixTransformUI511.state()')
 def pos(id):return page.evaluate('''id=>{let o=project.layers.find(l=>l.id===id).objects[0],p=worldToCssPoint({x:o.x,y:o.y}),r=canvas.getBoundingClientRect();return [r.left+p.x,r.top+p.y]}''',id)
 p0=pos(a);pt=pos(d)
 # right-click on actual selected snap opens quick commands without modifying geometry.
 page.mouse.click(*p0,button='right');page.locator('#transformQuickMove513').wait_for(state='visible');assert 'test-F_' in page.locator('#transformQuickCaption513').inner_text();page.locator('#transformQuickMove513').click();assert state()['source'] is not None;assert page.locator('#transformLive513').is_visible();page.mouse.move(*pt);page.wait_for_function('ArdenixTransformUI511.state().hover?.snapped');
 def pivot_invariant():
  s=state();m=s['matrix'];src=s['source'];t=s['hover']['point'];assert abs(m[0]*src['x']+m[2]*src['y']+m[4]-t['x'])<1e-8 and abs(m[1]*src['x']+m[3]*src['y']+m[5]-t['y'])<1e-8,(m,src,t)
 pivot_invariant();page.keyboard.press('r');assert state()['matrix'][:4]==[0,-1,1,0];assert page.locator('#transformAngle513').input_value()=='90';pivot_invariant()
 page.keyboard.press('Space');assert state()['matrix'][:4]==[1,0,0,1];pivot_invariant();page.mouse.click(*pt,button='right');assert state()['matrix'][:4]==[0,-1,1,0];pivot_invariant()
 page.locator('#transformAngle513').select_option('180');assert state()['matrix'][:4]==[-1,0,0,-1];pivot_invariant();page.locator('#transformMirrorX513').click();assert state()['matrix'][:4]==[1,0,0,-1];pivot_invariant();page.keyboard.press('v');assert state()['matrix'][:4]==[1,0,0,1];pivot_invariant();page.keyboard.press('Space');pivot_invariant()
 assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before and page.evaluate('project.geometryRevision')==rev
 assert page.evaluate('project.layers.map(l=>[l.id,l.visible,l.opacity])')==styles0
 # commit one combined move+rotation. Non-selected layers untouched. Undo restores all.
 m=state()['matrix'];page.mouse.click(*pt);assert not state()['active'];assert page.evaluate('ArdenixEditTools.history().undo.length')==hist+1;after=page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))');assert after!=before;assert page.evaluate('''args=>{const [old,ids]=args;let a=JSON.parse(old);return project.layers.every((l,i)=>ids.includes(l.id)||JSON.stringify(l.objects)===JSON.stringify(a[i]))}''',[before,[a,mask]])
 page.evaluate('ArdenixEditTools.undo()');assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before;page.evaluate('ArdenixEditTools.redo()');assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==after;page.evaluate('ArdenixEditTools.undo()')
 # direct rotate pivot via right click; escape cancels; right drag must not rotate.
 page.mouse.click(*p0,button='right');page.locator('#transformQuickRotate513').click();assert state()['kind']=='rotate';assert page.locator('#transformPivot511').input_value()=='point';page.keyboard.press('Escape');assert not state()['active']
 page.locator('[data-transform511=move]').click();page.mouse.click(*p0);page.mouse.move(*pt);page.wait_for_function('ArdenixTransformUI511.state().hover?.snapped');page.mouse.down(button='right');page.mouse.move(pt[0]+35,pt[1]+20,steps=5);page.mouse.up(button='right');assert state()['rotationQuarter']==0;page.keyboard.press('Escape');assert not state()['active'];assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before
 assert not errs,errs;print('PASS direct snap Move/Rotate, R/Space/right click, angle, X/Y mirror, anchor fixed, right drag no rotation, atomic commit/undo/redo/Esc');b.close()
