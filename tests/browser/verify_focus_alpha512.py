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
 rows=page.evaluate("[...document.querySelectorAll('#layers .layerRow')].filter(r=>r.getClientRects().length).map(r=>r.dataset.layerId)");print('visual order',rows)
 def sel(id,mods=[]):page.locator(f'#layers .layerRow[data-layer-id="{id}"] .layerName').click(modifiers=mods)
 def state():return page.evaluate('ArdenixTransformUI511.state()')
 def visible():return page.evaluate('project.layers.map(l=>[l.id,l.visible,l.opacity])')
 init=visible();before=page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))');rev=page.evaluate('project.geometryRevision');hist=page.evaluate('ArdenixEditTools.history().undo.length')
 # exact displayed range, both directions, excludes text selection
 sel(rows[0]);sel(rows[3],['Shift']);assert state()['selected']==rows[:4],state();assert page.evaluate('getSelection().toString()')=='';assert visible()==init
 sel(rows[-1]);sel(rows[-3],['Shift']);assert state()['selected']==rows[-3:],state();assert page.evaluate('getSelection().toString()')==''
 # double-click rename remains; no accidental prompt from modifier click
 dialogs=[]
 def dialog(d):dialogs.append(d.message);d.dismiss()
 page.on('dialog',dialog);page.wait_for_timeout(500);page.locator(f'#layers .layerRow[data-layer-id="{rows[0]}"] .layerName').dblclick();assert len(dialogs)==1,dialogs
 # Native opacity focus: layer objects and saved styles untouched, no raster canvas.
 sel(rows[0]);sel(rows[1],['Control']);assert state()['selected']==rows[:2]
 page.locator('[data-transform511=move]').click();page.wait_for_function('ArdenixTransformUI511.state().ghostReady');assert state()['focusEffective'];assert page.locator('#transformFocus512').get_attribute('aria-pressed')=='true'
 def render_styles():return dict(page.evaluate('visibleLayersForDraw().map(l=>[l.id,l.opacity])'))
 expected={id:opacity if id in rows[:2] else opacity*.2 for id,v,opacity in init if v}
 assert render_styles()==expected,(render_styles(),expected)
 assert page.locator('#transformFocusCanvas512').is_hidden()
 if os.environ.get('ARDENIX_FOCUS_SCREENSHOT'):page.screenshot(path=os.environ['ARDENIX_FOCUS_SCREENSHOT'])
 page.locator('#transformFocus512').click();page.wait_for_function('!ArdenixTransformUI511.state().focus');assert render_styles()=={id:o for id,v,o in init if v};page.locator('#transformFocus512').click();assert render_styles()==expected
 # Pointer motion does not repaint board; native redraw only on actual view/focus changes.
 page.wait_for_timeout(500);page.evaluate("""()=>{window.focusDrawCount513=0;const old=draw;draw=function(...args){window.focusDrawCount513++;return old.apply(this,args)}}""")
 rect=page.locator('#cam').bounding_box();page.mouse.move(rect['x']+rect['width']*.6,rect['y']+rect['height']*.6);page.mouse.move(rect['x']+rect['width']*.65,rect['y']+rect['height']*.65);page.wait_for_timeout(80);assert page.evaluate('focusDrawCount513')==0
 assert visible()==init;assert page.evaluate('project.geometryRevision')==rev;assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before
 page.keyboard.press('Escape');assert not state()['active'];assert visible()==init;assert render_styles()=={id:o for id,v,o in init if v};assert page.evaluate('ArdenixEditTools.history().undo.length')==hist;assert page.locator('#transformGhost511').is_hidden() and page.locator('#transformFocusCanvas512').is_hidden()
 # all selected => no unnecessary dim
 page.locator('#transformAll511').click();page.locator('[data-transform511=move]').click();page.wait_for_function('ArdenixTransformUI511.state().ghostReady');assert not state()['focusEffective'];page.keyboard.press('Escape')
 # source and target snaps use correct layers; fixture has circles with known positions.
 if len(sys.argv)==1:
  ids=page.evaluate('Object.fromEntries(project.layers.map(l=>[l.name,l.id]))');a=ids['test-F_Cu.gbr'];d=ids['drill_map.gbr'];mask=ids['test-F_Mask.gbr'];page.evaluate('(ids)=>ArdenixTransformUI511.selectIds(ids)',[a,mask]);page.locator('[data-transform511=move]').click()
  def pos(id):return page.evaluate('''id=>{let o=project.layers.find(l=>l.id===id).objects[0],p=worldToCssPoint({x:o.x,y:o.y}),r=canvas.getBoundingClientRect();return [r.left+p.x,r.top+p.y]}''',id)
  p0=pos(a);page.mouse.move(*p0);page.wait_for_function('ArdenixTransformUI511.state().hover?.snapped',timeout=4000);hover=state()['hover'];assert hover['layerId'] in [a,mask],hover;assert 'SNAP:' in page.locator('#transformHint511').inner_text();page.mouse.click(*p0);page.mouse.move(*pos(d));page.wait_for_function(f'ArdenixTransformUI511.state().hover?.layerId==="{d}"',timeout=4000);assert state()['hover']['layerName']=='drill_map.gbr';page.keyboard.down('Shift');page.mouse.move(pos(d)[0]+1,pos(d)[1]);page.wait_for_function('ArdenixTransformUI511.state().hover?.snapped===false');page.keyboard.up('Shift');page.keyboard.press('Escape')
 assert not errs,errs;assert visible()==init;assert page.evaluate('JSON.stringify(project.layers.map(l=>l.objects))')==before;print('PASS visual Shift range, text selection, rename, focus toggle, all-select no dim, visibility/opacity/geometry/history unchanged', 'and snap source/target/label/free' if len(sys.argv)==1 else '(real Gerber)');b.close()
