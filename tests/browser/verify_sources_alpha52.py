from pathlib import Path
import json,re,os,shutil,copy
from playwright.sync_api import sync_playwright
root=Path(__file__).resolve().parents[2]
h=(root/'static/index.html').read_text();styles=[(root/'static/css'/f).read_text() for f in re.findall(r'<link rel="stylesheet" href="/static/css/([^?]+)\?',h)];scripts=re.findall(r'<script src="/static/js/([^?]+)\?',h);h=re.sub(r'<script\b[^>]*>.*?</script>','',h,flags=re.S|re.I);h=re.sub(r'<link\b[^>]+>','',h);h=h.replace('</head>','<style>'+'\n'.join(styles)+'</style></head>')
with sync_playwright() as p:
 b=p.chromium.launch(executable_path=os.environ.get('ARDENIX_CHROMIUM') or shutil.which('chromium'),headless=True,args=['--no-sandbox','--disable-dev-shm-usage']);page=b.new_page(viewport={'width':1500,'height':900});errs=[];page.on('pageerror',lambda e:errs.append(str(e)));page.set_content(h,wait_until='domcontentloaded');page.evaluate("Object.defineProperty(window,'localStorage',{value:{getItem:key=>key==='ardenix.renderer.v2'?'legacy':null,setItem:()=>{},removeItem:()=>{}}});")
 for f in scripts:page.add_script_tag(content=(root/'static/js'/f).read_text())
 data=json.loads((root/'tests/fixtures/transform_ui_alpha511.json').read_text());page.evaluate('j=>loadProject(j)',data);page.wait_for_timeout(500)
 page.evaluate("()=>{window.choice52=null;chooseImport52([new File(['x'],'revB.zip')]).then(x=>window.choice52=x)}")
 assert page.locator('#importChoice52').is_visible() and page.locator('#importNew52').is_checked();page.locator('#importGo52').click();page.wait_for_timeout(50);assert page.evaluate('choice52.mode')=='append-gerber'
 page.evaluate("()=>{window.choice52=null;chooseImport52([new File(['x'],'missing.gtp')]).then(x=>window.choice52=x)}")
 page.locator('#importMerge52').check();assert page.locator('#importTarget52').is_visible();page.locator('#importGo52').click();page.wait_for_timeout(50);assert page.evaluate('choice52.mode')=='merge-source'
 page.evaluate("()=>{window.choice52='pending';chooseImport52([new File(['x'],'cancel.zip')]).then(x=>window.choice52=x)}");page.keyboard.press('Escape');page.wait_for_timeout(50);assert page.evaluate('choice52') is None
 original=page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))');page.evaluate('j=>appendImportedProject(j,{kind:"stencil",displayName:"Stencil B"})',data);page.wait_for_timeout(600)
 assert page.evaluate('project.sourceGroups.length')==2 and page.evaluate('project.sourceGroups[1].importKind')=='stencil';assert page.evaluate('new Set(project.layers.map(l=>l.id)).size===project.layers.length');assert page.evaluate('JSON.stringify(project.layers.slice(0,9).map(l=>l.objects))')==original
 page.evaluate('()=>{const g=project.sourceGroups[0];startManualOverlay(project.sourceGroups[1].id);}')
 page.wait_for_timeout(100);assert page.locator('#sourceOverlayLegend52').is_visible();cold=page.evaluate('ArdenixSourceOverlay52.state()');assert cold['misses']>0,cold
 page.evaluate('()=>{invalidateRenderCache();draw()}');warm=page.evaluate('ArdenixSourceOverlay52.state()');assert warm['hits']>cold['hits'] and warm['misses']==cold['misses'],(cold,warm)
 # identical layer geometries must yield orange at a known solid pad center; normal style restored on stop
 pix=page.evaluate('()=>{const l=project.layers.find(l=>l.kind==="top"),o=l.objects[0],p=worldToDevicePoint(o),a=boardCache.canvas.getContext("2d").getImageData(Math.round(p.x),Math.round(p.y),1,1).data;return [...a]}');assert pix[0]>220 and 80<pix[1]<190 and pix[2]<70,pix
 page.locator('#sourceOverlayLegend52 button').nth(0).click();page.wait_for_timeout(100);assert page.evaluate('ArdenixTransformUI511.state().active');assert page.evaluate('ArdenixTransformUI511.state().selected.length')==9
 # Numeric move, still in overlay; selected source changes only, Undo restores.
 page.locator('#transformMoveMode511').select_option('xy');page.locator('#transformDx511').fill('1');page.locator('#transformApply511').click();page.wait_for_timeout(120);assert page.evaluate('!!manualOverlayState');assert page.evaluate('project.sourceGroups[0].transform.offsetX')==1 and page.evaluate('project.sourceGroups[1].transform.offsetX')==0
 page.keyboard.press('Control+z');page.wait_for_timeout(100);assert page.evaluate('project.sourceGroups[0].transform.offsetX')==0
 page.locator('#sourceOverlayLegend52 button').nth(2).click();assert page.locator('#sourceOverlayLegend52').is_hidden()
 # Merge into the original group (same IDs in input are kept unique).
 page.evaluate('j=>appendImportedProject({projectId:j.projectId,layers:[j.layers[0]]},{targetId:project.sourceGroups[0].id})',data);assert page.evaluate('project.sourceGroups.length')==2 and page.evaluate('project.sourceGroups[0].layerIds.length')==10;assert page.evaluate('new Set(project.layers.map(l=>l.id)).size===project.layers.length')
 assert not errs,errs;print('PASS import choices/cancel, separate stencil, unique IDs, source merge, orange pixel, cached repeat, source move/undo in overlay',cold,warm);b.close()
