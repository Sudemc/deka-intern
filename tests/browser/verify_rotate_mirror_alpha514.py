"""Standalone neutral start, exclusive preview, pivot and atomic undo; optional real parser JSON."""
from playwright.sync_api import sync_playwright
from pathlib import Path
import json,re,os,shutil,sys
root=Path(__file__).resolve().parents[2]
h=(root/'static/index.html').read_text();styles=[(root/'static/css'/f).read_text() for f in re.findall(r'<link rel="stylesheet" href="/static/css/([^?]+)\?',h)];scripts=re.findall(r'<script src="/static/js/([^?]+)\?',h);h=re.sub(r'<script\b[^>]*>.*?</script>','',h,flags=re.S|re.I);h=re.sub(r'<link\b[^>]+>','',h);h=h.replace('</head>','<style>'+'\n'.join(styles)+'</style></head>')
with sync_playwright() as p:
 b=p.chromium.launch(executable_path=os.environ.get('ARDENIX_CHROMIUM') or shutil.which('chromium') or shutil.which('chromium-browser'),headless=True,args=['--no-sandbox','--disable-dev-shm-usage']);page=b.new_page(viewport={'width':1500,'height':900});errs=[];page.on('pageerror',lambda e:errs.append(str(e)));page.set_content(h,wait_until='domcontentloaded');page.evaluate("Object.defineProperty(window,'localStorage',{value:{getItem:key=>key==='ardenix.renderer.v2'?'legacy':null,setItem:()=>{},removeItem:()=>{}}});")
 for f in scripts:page.add_script_tag(content=(root/'static/js'/f).read_text())
 data=json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv)>1 else json.loads((root/'tests/fixtures/transform_ui_alpha511.json').read_text());data.pop('jobId',None);page.evaluate('j=>loadProject(j)',data);page.wait_for_timeout(700)
 ids=page.evaluate('project.layers.filter(l=>l.visible).map(l=>l.id)');chosen=page.evaluate('project.layers.filter(l=>["top","top_mask","top_silk","top_paste"].includes(l.kind)).map(l=>l.id)');assert chosen and set(chosen)<set(ids)
 page.evaluate('ids=>ArdenixTransformUI511.selectIds(ids)',chosen)
 before=page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))');styles0=page.evaluate('project.layers.map(l=>[l.id,l.visible,l.opacity])');rev=page.evaluate('project.geometryRevision');hist=page.evaluate('ArdenixEditTools.history().undo.length')
 def state():return page.evaluate('ArdenixTransformUI511.state()')
 def render_ids():return set(page.evaluate('visibleLayersForDraw().map(l=>l.id)'))
 def unchanged():
  assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before
  assert page.evaluate('project.layers.map(l=>[l.id,l.visible,l.opacity])')==styles0
  assert page.evaluate('project.geometryRevision')==rev
  assert page.evaluate('ArdenixEditTools.history().undo.length')==hist
 def start(kind):
  page.locator('[data-transform511='+kind+']').click();page.wait_for_function('ArdenixTransformUI511.state().ghostReady',timeout=15000);assert state()['matrix']==[1,0,0,1,0,0];assert page.locator('#transformApply511').is_disabled();assert render_ids()==set(ids);unchanged()
 def exclusive(m):
  assert state()['matrix'][:4]==m,state();assert render_ids()==set(ids)-set(chosen);assert page.locator('#transformApply511').is_enabled();unchanged()
 start('rotate');page.keyboard.press('r');exclusive([0,-1,1,0]);page.keyboard.press('Space');assert state()['matrix']==[1,0,0,1,0,0];assert render_ids()==set(ids)
 page.locator('#transformAngle513').select_option('180');exclusive([-1,0,0,-1]);page.locator('#transformFocus512').click();assert render_ids()==set(ids)-set(chosen);unchanged()
 if os.environ.get('ARDENIX_ROTATE_SCREENSHOT'):page.wait_for_timeout(300);page.screenshot(path=os.environ['ARDENIX_ROTATE_SCREENSHOT'])
 if len(sys.argv)>1:
  # On a real PCB, zoom into a transformed rectangular copper pad using native preview.
  cam0=page.evaluate('cameraSnapshot()');page.evaluate('''()=>{const l=project.layers.find(l=>l.kind==='top'),o=l.objects.find(o=>o.type==='rect'&&o.pol!=='clear'),p=affineApply(ArdenixTransformUI511.state().matrix,{x:o.x+o.w/2,y:o.y+o.h/2});setScaleAnchored(70,canvas.clientWidth/2,canvas.clientHeight/2,p);requestDraw()}''');page.wait_for_timeout(350)
  assert page.evaluate('''()=>{const c=document.querySelector('#transformFocusCanvas512');return !c.hidden&&c.width===canvas.width&&c.height===canvas.height&&c.getContext('2d').getImageData(c.width/2,c.height/2,1,1).data[3]>0}''')
  if os.environ.get('ARDENIX_ROTATE_ZOOM'):page.screenshot(path=os.environ['ARDENIX_ROTATE_ZOOM'])
  page.evaluate('s=>applyCameraSnapshot(s)',cam0);page.wait_for_timeout(200);unchanged()
 page.locator('#transformPivot511').select_option('point');assert state()['matrix'] is None;assert render_ids()==set(ids);assert page.locator('#transformApply511').is_disabled()
 rect=page.locator('#cam').bounding_box();p0=(rect['x']+rect['width']*.55,rect['y']+rect['height']*.5);page.mouse.click(*p0);exclusive([-1,0,0,-1]);page.mouse.click(*p0,button='right');exclusive([0,1,-1,0]);page.keyboard.press('Escape');assert render_ids()==set(ids);unchanged()
 start('mirror');page.keyboard.press('x');exclusive([-1,0,0,1]);page.keyboard.press('x');assert render_ids()==set(ids);assert page.locator('#transformApply511').is_disabled();page.keyboard.press('y');exclusive([1,0,0,-1]);page.keyboard.press('Escape');assert render_ids()==set(ids);unchanged()
 # all-selected special case (no focus dim): restore list even on cancellation
 page.evaluate('ids=>ArdenixTransformUI511.selectIds(ids)',ids);page.locator('[data-transform511=rotate]').click();page.keyboard.press('Space');assert render_ids()==set();page.keyboard.press('Escape');assert render_ids()==set(ids);unchanged()
 # commit and undo restores geometry (float tolerance); render styles always preserved.
 page.evaluate('ids=>ArdenixTransformUI511.selectIds(ids)',chosen);start('mirror');page.keyboard.press('x');page.keyboard.press('Enter');assert not state()['active'];assert render_ids()==set(ids);assert page.evaluate('ArdenixEditTools.history().undo.length')==hist+1
 assert page.evaluate('''args=>{const [old,ids]=args;let a=JSON.parse(old);return project.layers.every((l,i)=>ids.includes(l.id)||JSON.stringify(l.objects)===JSON.stringify(a[i]))}''',[before,chosen])
 page.evaluate('ArdenixEditTools.undo()');assert page.evaluate('''old=>{const equal=(a,b)=>typeof a==='number'?typeof b==='number'&&Math.abs(a-b)<1e-7:Array.isArray(a)?Array.isArray(b)&&a.length===b.length&&a.every((v,i)=>equal(v,b[i])):a&&typeof a==='object'?!!b&&Object.keys(a).every(k=>equal(a[k],b[k])):a===b;let orig=JSON.parse(old);return project.layers.every((l,i)=>l.objects.length===orig[i].length&&l.objects.every((o,j)=>equal(orig[i][j],o)))}''',before);assert page.evaluate('project.layers.map(l=>[l.id,l.visible,l.opacity])')==styles0
 assert not errs,errs;print('PASS neutral Rotate/Mirror, single transformed preview, focus off, pivot, R/Space/right click, X/Y toggle, Esc/all-selected restore, Enter/Undo; '+str(sum(len(l['objects']) for l in data['layers']))+' objects');b.close()
