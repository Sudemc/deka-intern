# Inline Chromium test: local navigation is not available in all test environments.
# Uses the existing compatibility renderer, not a real GPU or hardware FPS test.
from pathlib import Path
import json,re,os,shutil
from playwright.sync_api import sync_playwright
root=Path(__file__).resolve().parents[2]
h=(root/'static/index.html').read_text();styles=[(root/'static/css'/f).read_text() for f in re.findall(r'<link rel="stylesheet" href="/static/css/([^?]+)\?',h)];scripts=re.findall(r'<script src="/static/js/([^?]+)\?',h);h=re.sub(r'<script\b[^>]*>.*?</script>','',h,flags=re.S|re.I);h=re.sub(r'<link\b[^>]+>','',h);h=h.replace('</head>','<style>'+'\n'.join(styles)+'</style></head>')
with sync_playwright() as p:
 b=p.chromium.launch(executable_path=os.environ.get('ARDENIX_CHROMIUM') or shutil.which('chromium'),headless=True,args=['--no-sandbox','--disable-dev-shm-usage']);page=b.new_page(viewport={'width':1500,'height':900});errs=[];page.on('pageerror',lambda e:errs.append(str(e)));page.set_content(h,wait_until='domcontentloaded');page.evaluate("Object.defineProperty(window,'localStorage',{value:{getItem:key=>key==='ardenix.renderer.v2'?'legacy':null,setItem:()=>{},removeItem:()=>{}}});")
 for f in scripts:page.add_script_tag(content=(root/'static/js'/f).read_text())
 # Check startup + dynamic viewer language changes without altering model.
 assert page.locator('#gpuExperimental523').count()==0
 assert page.evaluate('ArdenixRendererV2.experimentalEnabled()')
 page.locator('#startLanguage526').select_option('en');assert page.locator('#landingHeroTitle').inner_text().startswith('Open your projects,')
 page.locator('#startLanguage526').select_option('de');assert page.locator('#landingHeroTitle').inner_text().startswith('Öffnen Sie Ihre Projekte,')
 data=json.loads((root/'tests/fixtures/transform_ui_alpha511.json').read_text())
 page.evaluate('j=>loadProject(j)',data);page.wait_for_timeout(300)
 page.evaluate('j=>appendImportedProject(j,{displayName:"Source B"})',data);page.wait_for_timeout(300)
 page.evaluate("setLayerAlias(project.layers[0].id,'Katman')")
 before=page.evaluate('JSON.stringify(project.layers.map(l=>[l.displayAlias,l.objects,l.geometryRevision]))')
 page.locator('#gpuLabBtn523').click()
 for lang,heading,label in [('en','Renderer diagnostics','Reset statistics'),('de','Renderdiagnose','Statistik zurücksetzen'),('tr','Motor teşhisi','Ölçümü sıfırla')]:
  page.evaluate('l=>ArdenixUX.setLanguage(l)',lang);page.wait_for_timeout(600)
  assert page.locator('#gpuLab523 header span').inner_text()==heading
  assert page.locator('#gpuClear523').inner_text()==label
  assert page.locator('.layerName').first.inner_text()=='Katman'
  assert page.evaluate('document.documentElement.lang')==lang
  assert page.evaluate('JSON.stringify(project.layers.map(l=>[l.displayAlias,l.objects,l.geometryRevision]))')==before
 assert not errs,errs
 print('PASS startup and runtime locale roundtrip, dynamic labels, geometry/name invariance, automatic GPU default')
 b.close()
