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
 # Test the real app route/payload and existing interactive alignment with a
 # presentation spy. GPU pixels are tested separately by optional native test.
 page.evaluate("""()=>{window.gpuPayload525=null;window.exp525=true;const old=ArdenixRendererV2;window.ArdenixRendererV2={...old,experimentalEnabled:()=>exp525,experimentalProject:()=>exp525,canPresent:()=>false,present:(p,l,v)=>{gpuPayload525={eligible:ardenixRendererV2ModeEligible(),overlay:v.sourceOverlay?{...v.sourceOverlay,selectedIds:v.sourceOverlay.selectedIds?[...v.sourceOverlay.selectedIds]:null}:null};return false;}}}""")
 page.evaluate('()=>startManualOverlay(project.sourceGroups[1].id)');page.wait_for_timeout(160)
 groups=page.evaluate('project.sourceGroups.map(g=>g.id)');payload=lambda:page.evaluate('gpuPayload525')
 assert payload()['eligible'] and payload()['overlay']=={'primaryId':groups[0],'targetId':groups[1],'showId':None,'selectedIds':None},payload()
 page.locator('#sourceOverlayLegend52 button').nth(0).click();page.wait_for_timeout(100);assert payload()['eligible'] and payload()['overlay']['showId']==groups[0] and len(payload()['overlay']['selectedIds'])==9,payload()
 q=page.evaluate('()=>{const p=worldToCssPoint({x:5,y:5}),r=canvas.getBoundingClientRect();return [r.left+p.x,r.top+p.y]}');page.mouse.move(*q);page.wait_for_timeout(80);page.mouse.click(*q);page.wait_for_timeout(150)
 assert payload()['overlay']['showId']==groups[1] and payload()['overlay']['selectedIds'] is None,payload();assert page.evaluate('ArdenixTransformUI511.state().ghostReady')
 page.keyboard.press('Escape');page.wait_for_timeout(100);assert payload()['overlay']['showId'] is None
 page.evaluate('exp525=false;draw()');assert not payload()['eligible'] and payload()['overlay'] is None
 page.evaluate('exp525=true;stopManualOverlay()');assert payload()['eligible'] and payload()['overlay'] is None
 assert not errs,errs;print('PASS app GPU eligibility, source overlay pair, alignment source/target payload, ghost, Esc, opt-out and normal display routing (presentation spy)');b.close()
