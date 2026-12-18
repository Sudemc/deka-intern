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
 data=json.loads((root/'tests/fixtures/transform_ui_alpha511.json').read_text());page.evaluate('j=>loadProject(j)',data);page.wait_for_timeout(300);page.evaluate('j=>appendImportedProject(j,{displayName:"B"})',data);page.wait_for_timeout(300)
 assert page.locator('#gpuLab523').is_hidden();assert page.evaluate('ArdenixRendererV2.experimentalEnabled()');assert page.locator('#gpuExperimental523').count()==0
 page.evaluate('window.savedDraw523=draw');page.locator('#gpuLabBtn523').click();assert page.locator('#gpuLab523').is_visible();assert page.evaluate('draw!==savedDraw523')
 before=page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))');page.evaluate('draw()');assert page.evaluate('ArdenixGpuLab523.snapshot().samples')>0;assert page.evaluate('ArdenixGpuLab523.snapshot().sources')==2;assert not page.evaluate('ArdenixRendererV2.snapshot().presenting')
 assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before;page.locator('#gpuLabClose523').click();assert page.evaluate('draw===savedDraw523');assert page.locator('#gpuLab523').is_hidden();assert not errs,errs;print('PASS default multi-source GPU, no experimental checkbox, compatibility rendering with explicit legacy preference, diagnostic wrapper closed');b.close()
