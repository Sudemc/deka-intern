from playwright.sync_api import sync_playwright
from pathlib import Path
import json,re,os,shutil
with sync_playwright() as p:
 b=p.chromium.launch(executable_path=os.environ.get('ARDENIX_CHROMIUM') or shutil.which('chromium') or shutil.which('chromium-browser'),headless=True,args=['--no-sandbox','--disable-dev-shm-usage','--use-angle=swiftshader','--enable-unsafe-swiftshader'])
 page=b.new_page(viewport={'width':1500,'height':900}); errs=[]; page.on('pageerror',lambda e: (errs.append(str(e)),print('PAGEERROR',e)))
 root=Path(__file__).resolve().parents[2];h=(root/'static/index.html').read_text();styles=[(root/'static/css'/f).read_text() for f in re.findall(r'<link rel="stylesheet" href="/static/css/([^?]+)\?',h)];scripts=re.findall(r'<script src="/static/js/([^?]+)\?',h);h=re.sub(r'<script\b[^>]*>.*?</script>','',h,flags=re.S|re.I);h=re.sub(r'<link\b[^>]+>','',h);h=h.replace('</head>','<style>'+'\n'.join(styles)+'</style></head>');page.set_content(h,wait_until='domcontentloaded');page.evaluate("Object.defineProperty(window,'localStorage',{value:{getItem:()=>null,setItem:()=>{},removeItem:()=>{}}});")
 for f in scripts:
  page.add_script_tag(content=(root/'static/js'/f).read_text())
 print('init',page.evaluate('typeof ArdenixTransformUI511'),errs)
 page.evaluate("j=>{delete j.jobId;loadProject(j)}",json.loads((root/'tests/fixtures/transform_ui_alpha511.json').read_text()));page.wait_for_function('typeof project!=="undefined" && project?.layers?.length===9',timeout=10000);page.wait_for_timeout(700)
 print('loaded',page.evaluate('ArdenixTransformUI511.state()'),page.evaluate('ArdenixRendererV2.snapshot()'))
 ids=page.evaluate('project.layers.map(l=>({id:l.id,name:l.name,visible:l.visible}))'); print(ids)
 def select(name,mod=None):
  id=next(x['id'] for x in ids if x['name']==name);page.locator(f'[data-layer-id="{id}"] .layerText').click(modifiers=mod or []);return id
 a=select('test-F_Cu.gbr');d=select('holes.data',['Control']);print('sel',page.evaluate('ArdenixTransformUI511.state()'));assert set(page.evaluate('ArdenixTransformUI511.state().selected'))=={a,d}
 before=page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))');hist=page.evaluate('ArdenixEditTools.history().undo.length')
 page.locator('[data-transform511=move]').click();page.locator('#transformMoveMode511').select_option('xy');page.locator('#transformDx511').fill('3.5');page.locator('#transformDy511').fill('-2.25');page.wait_for_function('ArdenixTransformUI511.state().ghostReady');assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before;print('ghost',page.evaluate('ArdenixTransformUI511.state()'));page.locator('#transformApply511').click();page.wait_for_timeout(200);after=page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))');assert before!=after;assert page.evaluate('ArdenixEditTools.history().undo.length')==hist+1;beforeJ=json.loads(before);afterJ=json.loads(after)
 for i,l in enumerate(ids):
  if l['id'] not in {a,d}:assert beforeJ[i]==afterJ[i],l
 page.evaluate('ArdenixEditTools.undo()');assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before;page.evaluate('ArdenixEditTools.redo()');assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==after;page.evaluate('ArdenixEditTools.undo()')
 # point-to-point with real pointer events, from selected circle centre to free target
 page.locator('[data-transform511=move]').click();p0=page.evaluate('''id=>{let o=project.layers.find(l=>l.id===id).objects[0],p=worldToCssPoint({x:o.x,y:o.y}),r=canvas.getBoundingClientRect();return [r.left+p.x,r.top+p.y]}''',a);print('point',p0);page.mouse.click(*p0);page.mouse.move(p0[0]+50,p0[1]+25);page.wait_for_function('ArdenixTransformUI511.state().ghostReady && ArdenixTransformUI511.state().matrix!==undefined && ArdenixTransformUI511.state().matrix!==null');assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before;page.keyboard.press('Escape');assert not page.evaluate('ArdenixTransformUI511.state().active');assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before
 page.locator('[data-transform511=move]').click();page.mouse.click(*p0);page.mouse.click(p0[0]+50,p0[1]+25);assert not page.evaluate('ArdenixTransformUI511.state().active');assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')!=before;page.evaluate('ArdenixEditTools.undo()')
 # full group rotate common center / metadata / inverse; preview then commit
 page.locator('#transformAll511').click();assert len(page.evaluate('ArdenixTransformUI511.state().selected'))==9;page.locator('[data-transform511=rotate]').click();page.wait_for_function('ArdenixTransformUI511.state().ghostReady');assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before;assert page.locator('#transformApply511').is_disabled();page.locator('#transformAngle513').select_option('90');page.locator('#transformApply511').click();assert page.evaluate('sourceGroupMatrix(project.sourceGroups[0]).slice(0,4)')==[0,-1,1,0];page.evaluate('ArdenixEditTools.undo()');assert page.evaluate('sourceGroupMatrix(project.sourceGroups[0])')==[1,0,0,1,0,0];
 # mirror preview and apply, shared center, one history operation; locked group must not mutate
 page.locator('[data-transform511=mirror]').click();page.wait_for_function('ArdenixTransformUI511.state().ghostReady');page.locator('#transformMirrorY513').click();page.locator('#transformApply511').click();assert page.evaluate('sourceGroupMatrix(project.sourceGroups[0]).slice(0,4)')==[1,0,0,-1];page.evaluate('ArdenixEditTools.undo()');assert page.evaluate('sourceGroupMatrix(project.sourceGroups[0])')==[1,0,0,1,0,0]
 page.evaluate('project.sourceGroups[0].locked=true');page.locator('[data-transform511=move]').click();assert not page.evaluate('ArdenixTransformUI511.state().active');page.evaluate('project.sourceGroups[0].locked=false')
 # use tolerance for real affine roundtrip; hidden layer selection not reveal
 assert page.evaluate('''old=>{let orig=JSON.parse(old);return project.layers.every((l,i)=>l.objects.every((o,j)=>Object.keys(orig[i][j]).every(k=>typeof o[k]==='number'?Math.abs(o[k]-orig[i][j][k])<1e-7:JSON.stringify(o[k])===JSON.stringify(orig[i][j][k]))))}''',before)
 row=page.locator(f'[data-layer-id="{a}"]');row.locator('input[type=checkbox]').uncheck();row.locator('.layerText').click();assert not page.evaluate('id=>layer(id).visible',a);page.locator('[data-transform511=move]').click();assert page.locator('#transformMoveMode511').input_value()=='xy';page.keyboard.press('Escape');
 print('errors',errs);assert not errs,errs;print('PASS selection, visibility, numeric Ghost, point Ghost cancel, atomic undo/redo, group rotate and metadata')
 b.close()
