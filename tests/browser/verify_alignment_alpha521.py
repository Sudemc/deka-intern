from pathlib import Path
import json,re,os,shutil,copy
from playwright.sync_api import sync_playwright
root=Path(__file__).resolve().parents[2]
h=(root/'static/index.html').read_text();styles=[(root/'static/css'/f).read_text() for f in re.findall(r'<link rel="stylesheet" href="/static/css/([^?]+)\?',h)];scripts=re.findall(r'<script src="/static/js/([^?]+)\?',h);h=re.sub(r'<script\b[^>]*>.*?</script>','',h,flags=re.S|re.I);h=re.sub(r'<link\b[^>]+>','',h);h=h.replace('</head>','<style>'+'\n'.join(styles)+'</style></head>')
with sync_playwright() as p:
 b=p.chromium.launch(executable_path=os.environ.get('ARDENIX_CHROMIUM') or shutil.which('chromium'),headless=True,args=['--no-sandbox','--disable-dev-shm-usage']);page=b.new_page(viewport={'width':1500,'height':900});errs=[];page.on('pageerror',lambda e:errs.append(str(e)));page.set_content(h,wait_until='domcontentloaded');page.evaluate("Object.defineProperty(window,'localStorage',{value:{getItem:key=>key==='ardenix.renderer.v2'?'legacy':null,setItem:()=>{},removeItem:()=>{}}});")
 for f in scripts:page.add_script_tag(content=(root/'static/js'/f).read_text())
 data=json.loads((root/'tests/fixtures/transform_ui_alpha511.json').read_text());page.evaluate('j=>loadProject(j)',data);page.wait_for_timeout(500)

 page.evaluate('j=>appendImportedProject(j,{kind:"stencil",displayName:"Stencil B"})',data);page.wait_for_timeout(400)
 page.evaluate('()=>startManualOverlay(project.sourceGroups[1].id)');page.wait_for_timeout(200)
 def state():return page.evaluate('ArdenixTransformUI511.state()')
 def alignment():return page.evaluate('ArdenixTransformUI511.alignment()')
 def point(x,y):return page.evaluate('([x,y])=>{const p=worldToCssPoint({x,y}),r=canvas.getBoundingClientRect();return [r.left+p.x,r.top+p.y]}',[x,y])
 def pix(x,y):return page.evaluate('([x,y])=>{const p=worldToDevicePoint({x,y});return [...boardCache.canvas.getContext("2d").getImageData(Math.round(p.x),Math.round(p.y),1,1).data]}',[x,y])
 def visible():return page.evaluate('JSON.stringify(project.layers.map(l=>[l.id,l.visible,l.color,l.opacity]))')
 def objects():return page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')
 groups=page.evaluate('project.sourceGroups.map(g=>g.id)');original=objects();vis=visible();rev=page.evaluate('project.geometryRevision')
 original_pix=pix(5,5);assert original_pix[:3]==[255,152,0],original_pix
 for i in [0,1]:
  page.locator('#sourceOverlayLegend52 button').nth(i).click();page.wait_for_timeout(160)
  assert alignment()=={'showId':groups[i],'stage':'source'},alignment()
  assert pix(5,5)[:3]==([255,59,48] if i==0 else [0,200,83]),pix(5,5)
  q=point(5,5);page.mouse.move(*q);page.wait_for_timeout(80);hover=state()['hover'];assert hover['snapped'] and page.evaluate('id=>project.layers.find(l=>l.id===id).sourceGroupId',hover['layerId'])==groups[i],hover
  page.mouse.click(*q);page.wait_for_timeout(180);assert alignment()=={'showId':groups[1-i],'stage':'target'},alignment()
  assert pix(5,5)[:3]==([0,200,83] if i==0 else [255,59,48]),pix(5,5)
  assert state()['ghostReady'];page.mouse.move(*point(35,20));page.wait_for_timeout(100);hover=state()['hover'];assert hover['snapped'] and page.evaluate('id=>project.layers.find(l=>l.id===id).sourceGroupId',hover['layerId'])==groups[1-i],hover
  page.keyboard.press('r');page.keyboard.press('Space');page.keyboard.press('x');page.keyboard.press('x');assert state()['matrix'][:4]==[1,0,0,1]
  assert objects()==original and visible()==vis and page.evaluate('project.geometryRevision')==rev
  if i==0:page.keyboard.press('Escape');page.wait_for_timeout(100);assert objects()==original and visible()==vis and pix(5,5)[:3]==original_pix[:3]
  else:
   page.mouse.click(*point(35,20));page.wait_for_timeout(180);assert alignment() is None and not state()['active']
   assert page.evaluate('project.sourceGroups[0].transform.offsetX')==0 and abs(page.evaluate('project.sourceGroups[1].transform.offsetX')-30)<1e-7
   page.keyboard.press('Control+z');page.wait_for_timeout(150);assert objects()==original and visible()==vis and pix(5,5)[:3]==original_pix[:3]
 # Header elements must not overlap and must fit their parent.
 assert page.evaluate("""()=>[...document.querySelectorAll('.layerSourceHeader')].every(h=>{const p=h.getBoundingClientRect(),a=[...h.children].map(e=>e.getBoundingClientRect());return a.every(r=>r.left>=p.left-1&&r.right<=p.right+1)&&a.every((r,i)=>a.slice(i+1).every(t=>r.right<=t.left+1||t.right<=r.left+1||r.bottom<=t.top+1||t.bottom<=r.top+1))})""")
 assert not errs,errs;print('PASS A/B isolation, red/green pixels, source-specific Snap, ghost and R/Space/X, no visibility or geometry writes during preview, Esc, commit and Undo, source header');b.close()
