"""Shared direction keys/buttons; viewport-resolution standalone preview pixel checks."""
from playwright.sync_api import sync_playwright
from pathlib import Path
import json,re,os,shutil
root=Path(__file__).resolve().parents[2]
h=(root/'static/index.html').read_text();styles=[(root/'static/css'/f).read_text() for f in re.findall(r'<link rel="stylesheet" href="/static/css/([^?]+)\?',h)];scripts=re.findall(r'<script src="/static/js/([^?]+)\?',h);h=re.sub(r'<script\b[^>]*>.*?</script>','',h,flags=re.S|re.I);h=re.sub(r'<link\b[^>]+>','',h);h=h.replace('</head>','<style>'+'\n'.join(styles)+'</style></head>')
with sync_playwright() as p:
 b=p.chromium.launch(executable_path=os.environ.get('ARDENIX_CHROMIUM') or shutil.which('chromium') or shutil.which('chromium-browser'),headless=True,args=['--no-sandbox','--disable-dev-shm-usage']);page=b.new_page(viewport={'width':1500,'height':900},device_scale_factor=2);errs=[];page.on('pageerror',lambda e:errs.append(str(e)));page.set_content(h,wait_until='domcontentloaded');page.evaluate("Object.defineProperty(window,'localStorage',{value:{getItem:key=>key==='ardenix.renderer.v2'?'legacy':null,setItem:()=>{},removeItem:()=>{}}});")
 for f in scripts:page.add_script_tag(content=(root/'static/js'/f).read_text())
 data=json.loads((root/'tests/fixtures/transform_ui_alpha511.json').read_text());page.evaluate('j=>loadProject(j)',data);page.wait_for_timeout(500)
 id=page.evaluate('project.layers.find(l=>l.kind==="top").id');page.evaluate('id=>ArdenixTransformUI511.selectIds([id])',id)
 def state():return page.evaluate('ArdenixTransformUI511.state()')
 def m4():return state()['matrix'][:4]
 I=[1,0,0,1];CW=[0,-1,1,0];CCW=[0,1,-1,0];X=[-1,0,0,1];Y=[1,0,0,-1];BOTH=[-1,0,0,-1]
 before=page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))');rev=page.evaluate('project.geometryRevision');hist=page.evaluate('ArdenixEditTools.history().undo.length')
 for kind in ['rotate','mirror','move']:
  page.locator('[data-transform511='+kind+']').click()
  if kind=='move':page.locator('#transformMoveMode511').select_option('xy')
  assert m4()==I and page.locator('#transformApply511').is_disabled()
  for mat in [CW,BOTH,CCW,I]:page.keyboard.press('r');assert m4()==mat,(kind,state())
  for mat in [CCW,BOTH,CW,I]:page.keyboard.press('Space');assert m4()==mat,(kind,state())
  for key,mat in [('x',X),('x',I),('y',Y),('y',I),('x',X),('y',BOTH),('x',Y),('y',I)]:page.keyboard.press(key);assert m4()==mat,(kind,state())
  page.locator('#transformCW515').click();assert m4()==CW;page.locator('#transformCCW515').click();assert m4()==I
  page.locator('#transformMirrorX513').click();assert m4()==X;page.locator('#transformMirrorX513').click();assert m4()==I
  page.locator('#transformMirrorY513').click();assert m4()==Y;page.locator('#transformMirrorY513').click();assert m4()==I
  page.keyboard.press('r');page.keyboard.press('x');assert m4()==[0,-1,-1,0];page.keyboard.press('x');assert m4()==CW
  page.locator('#transformReset515').click();assert m4()==I and page.locator('#transformApply511').is_disabled()
  page.keyboard.press('Escape');assert not state()['active']
 # Pixel check of native preview at two zoom levels, including high DPR and focus off.
 page.locator('[data-transform511=rotate]').click();page.keyboard.press('r')
 for zoom in (70,400):
  page.evaluate('''([id,z])=>{const o=project.layers.find(l=>l.id===id).objects[0],m=ArdenixTransformUI511.state().matrix,p=affineApply(m,o);setScaleAnchored(z,canvas.clientWidth/2,canvas.clientHeight/2,p);requestDraw()}''',[id,zoom])
  page.wait_for_timeout(180)
  check=page.evaluate('''id=>{const o=project.layers.find(l=>l.id===id).objects[0],c=document.querySelector('#transformFocusCanvas512'),ct=c.getContext('2d'),p=worldToDevicePoint(affineApply(ArdenixTransformUI511.state().matrix,o)),r=o.r*scale*devicePixelRatio;const alpha=(x,y)=>ct.getImageData(Math.round(x),Math.round(y),1,1).data[3];return {dims:[c.width,c.height,canvas.width,canvas.height],inside:alpha(p.x+r-3,p.y),outside:alpha(p.x+r+3,p.y),center:alpha(p.x,p.y),visible:!c.hidden}}''',id)
  assert check['dims'][:2]==check['dims'][2:] and check['visible'] and check['center']>240 and check['inside']>240 and check['outside']<10,check
  frames=state()['nativeFrames'];page.mouse.move(700,400);page.mouse.move(750,430);page.wait_for_timeout(80);assert state()['nativeFrames']==frames
  page.locator('#transformFocus512').click();page.wait_for_timeout(100);assert page.locator('#transformFocusCanvas512').is_visible()
 page.keyboard.press('Escape');assert page.locator('#transformFocusCanvas512').is_hidden();assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before and page.evaluate('project.geometryRevision')==rev and page.evaluate('ArdenixEditTools.history().undo.length')==hist
 assert not errs,errs;print('PASS R/Space four turns, independent X/Y both axes, repeated buttons/reset, mixed direction, all three tools, 70/400 px/mm DPR2 native edge pixels, no pointer redraw, no geometry/history writes');b.close()
