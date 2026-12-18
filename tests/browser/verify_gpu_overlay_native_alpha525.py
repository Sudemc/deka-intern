"""Optional native WebGL2 shader/pixel test. Exit 77 = WebGL2 unavailable, not pass.
Synthetic tessellated input via test worker; production GL renderer and shaders.
Does not benchmark GPU or test real production Gerber. Run from release root.
"""
from pathlib import Path
import os, shutil, sys
from playwright.sync_api import sync_playwright
root=Path(__file__).resolve().parents[2]
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=os.environ.get('ARDENIX_CHROMIUM') or shutil.which('chromium'),headless=True,args=['--no-sandbox','--disable-dev-shm-usage','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader'])
    page=browser.new_page(viewport={'width':800,'height':600},device_scale_factor=1)
    page.set_content('<div style="position:relative;width:400px;height:300px"><canvas id="cam" width="400" height="300"></canvas></div>')
    if not page.evaluate("()=>{const g=document.createElement('canvas').getContext('webgl2',{stencil:true});return !!(g&&g.getParameter(g.STENCIL_BITS)>=8)}"):
        print('SKIP: no native WebGL2/stencil context');browser.close();sys.exit(77)
    page.evaluate('''()=>{
        Object.defineProperty(window,'localStorage',{value:{getItem:()=>null,setItem:()=>{}}});
        window.draw=()=>{};window.ardenixRendererV2ModeEligible=()=>true;
        const batch=(x,y,r,polarity='dark')=>({polarity,objectCount:1,instances:new Float32Array([x,y,r,r,1,0,1]).buffer,polygons:new Float32Array().buffer,winding:new Float32Array().buffer,windingRegions:[]});
        const layers={aaaaaaaaaaaa:{id:'a0',objectCount:2,modeledCount:2,unsupportedCount:0,windingRegions:0,batches:[batch(3,2,1.5),batch(2.5,2,.3,'clear')]},bbbbbbbbbbbb:{id:'b0',objectCount:1,modeledCount:1,unsupportedCount:0,windingRegions:0,batches:[batch(5,2,1.5)]}};
        window.Worker=class{terminate(){this.dead=true}postMessage(m){queueMicrotask(()=>{if(!this.dead){const l=layers[m.expectedJob];this.onmessage({data:{type:'ready',token:m.token,project:{layers:[l],objectCount:l.objectCount,modeledCount:l.objectCount,unsupportedCount:0,windingRegions:0}}})}})}};
        // Browser has about:blank here; source renderer constructs relative API URLs.
        // Use an inert same-origin base through an overridden URL constructor.
        const U=URL;window.URL=class extends U{constructor(url,base){super(url,base==='about:blank'||base?.href==='about:blank'?'http://localhost/':base)}static createObjectURL(b){return U.createObjectURL(b)}static revokeObjectURL(b){return U.revokeObjectURL(b)}};
    }''')
    page.add_script_tag(content=(root/'static/js/renderer_v2.js').read_text())
    page.evaluate('''()=>{const a={id:'a0',sourceGroupId:'A',visible:true,opacity:.1,color:'#fff000',objects:[{type:'circle',x:3,y:2,r:1.5},{type:'circle',x:2.5,y:2,r:.3,polarity:'clear'}]},b={id:'b0',sourceGroupId:'B',visible:true,objects:[{type:'circle',x:5,y:2,r:1.5}]};const gpu=ArdenixRendererV2;gpu.registerImportedLayers({jobId:'aaaaaaaaaaaa',layers:[a]},[a]);gpu.registerImportedLayers({jobId:'bbbbbbbbbbbb',layers:[b]},[b]);window.testProject={layers:[a,b],sourceGroups:[{id:'A'},{id:'B'}],summary:{objectCount:3}};window.testView={scale:20,dpr:1,offX:80,offY:200,grid:false,sourceOverlay:{primaryId:'A',targetId:'B'}};gpu.setProject(testProject);}''')
    page.wait_for_function('ArdenixRendererV2.snapshot().ready',timeout=10000)
    sample='''()=>{const gpu=ArdenixRendererV2;if(!gpu.present(testProject,testProject.layers,testView))throw Error(JSON.stringify(gpu.snapshot()));const gl=document.getElementById('ardenixRendererV2Canvas').getContext('webgl2'),p=new Uint8Array(4);return [130,140,160,180,240].map(x=>{gl.readPixels(x,140,1,1,gl.RGBA,gl.UNSIGNED_BYTE,p);return Array.from(p)})}'''
    def near(actual, expected, tol=5):
        assert all(abs(a-b)<=tol for a,b in zip(actual[:3],expected)), (actual,expected)
    pix=page.evaluate(sample);near(pix[0],[6,10,16]);near(pix[1],[255,59,48]);near(pix[2],[255,152,0]);near(pix[3],[0,200,83]);
    page.evaluate("testView.sourceOverlay.showId='A'");pix=page.evaluate(sample);near(pix[2],[255,59,48]);near(pix[3],[6,10,16]);
    page.evaluate("testView.sourceOverlay.showId='B'");pix=page.evaluate(sample);near(pix[1],[6,10,16]);near(pix[2],[0,200,83]);
    page.evaluate("delete testView.sourceOverlay.showId;testProject.layers[1].objects[0].x+=3;testProject.layers[1].geometryRevision=1; if(!ArdenixRendererV2.retainAffineEdit(testProject,['b0'],[1,0,0,1,3,0]))throw Error('retain')");pix=page.evaluate(sample);near(pix[2],[255,59,48]);near(pix[3],[6,10,16]);near(pix[4],[0,200,83]);
    page.evaluate("testProject.layers[1].objects[0].x-=3;testProject.layers[1].geometryRevision=2;if(!ArdenixRendererV2.retainAffineEdit(testProject,['b0'],[1,0,0,1,-3,0]))throw Error('undo')");near(page.evaluate(sample)[2],[255,152,0]);
    print('PASS native WebGL2 source mask pixels, clear polarity, alignment visibility and retained translation/undo');browser.close()
