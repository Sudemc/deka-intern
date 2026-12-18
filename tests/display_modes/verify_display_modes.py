#!/usr/bin/env python3
from pathlib import Path
from collections import Counter
import hashlib, importlib.util, re, sys

ROOT=Path(__file__).resolve().parents[2]
RENDERER=ROOT/'static/js/renderer_v2.js'
APP=ROOT/'static/js/app.js'
FIXTURE=Path(__file__).with_name('display_mode_fixture.gbr')
EXPECTED_FILLED_HASHES={
 'projectKey':'2823240bb01c34549a18f49b7d63dca489436f2c66afef516c9c49a0a40ef79f',
 'present':'3cac9a280e50ad2d6b17d92ebe9f99efd5851779086b044436ae3601a62cd1e2',
 'camera':'f7dd8f2642ed59b5999a7eff8e9ffc1cbbcb03908d3794b3abb99fc23ebd6ae5',
 'drawScene':'2b43ad12fbab92a6cc2ea7e61bbb59e2de25f4d87fddd0fced97b37d994e7c81',
 'drawDirect':'80bb93f2c897d12471c2ae87b7c828586b2c2e475e48e627e073cdafeb8ca79c',
 'drawComposite':'a8f782c7c41ac1d19b646828b213af0abb0818ca472127e05f913659fade2681',
 'drawBatch':'60328728d2507c4e5806af751ef3dedaaed93af26742639e4538fe366e43e5f5',
 'drawWindingRegions':'de8dcf851ae7852eecd6f485c7b2267ff862d1fcce7622b0af72279811d1f112',
 'drawBackground':'da795d97cc0792f83dd9c76369ae627e6e38908c506080552f95034d70ca60b6',
 'makePrograms':'71622dfcb1561bc9a1e44a6cd89a24f6216c06be1bc67f232ea60ee3aed06835',
 'createWorker':'0222fd61a91043535d12d568e702bc4fd352dfd04ffc1bc2d22232382bd5784d',
}

def extract_function(text,name):
    m=re.search(r'function\s+'+re.escape(name)+r'\s*\(',text)
    if not m: raise AssertionError(f'function missing: {name}')
    start=m.start(); brace=text.find('{',m.end()); depth=0; quote=None; esc=False
    for i in range(brace,len(text)):
        c=text[i]
        if quote:
            if esc: esc=False
            elif c=='\\': esc=True
            elif c==quote: quote=None
            continue
        if c in "'\"`": quote=c
        elif c=='{': depth+=1
        elif c=='}':
            depth-=1
            if depth==0:return text[start:i+1]
    raise AssertionError(f'unclosed function: {name}')

def check_filled_hot_path():
    text=RENDERER.read_text(encoding='utf-8')
    for name,expected in EXPECTED_FILLED_HASHES.items():
        code=extract_function(text,name)
        if name=='drawScene':
            # Alpha 2: allow only the two explicit per-layer camera call-site changes.
            assert 'drawComposite(layer,ui,layerCamera(cam,layer),overlap)' in code
            assert 'drawDirect(layer,ui,layerCamera(cam,layer))' in code
            code=code.replace('drawComposite(layer,ui,layerCamera(cam,layer),overlap)','drawComposite(layer,ui,cam,overlap)').replace('drawDirect(layer,ui,layerCamera(cam,layer))','drawDirect(layer,ui,cam)')
        if name=='createWorker': code=code.replace('100alpha36','100alpha2')
        got=hashlib.sha256(code.encode()).hexdigest()
        assert got==expected, f'Filled hot-path changed: {name}\n{got}\n!= {expected}'

def check_gpu_inspection_contract():
    r=RENDERER.read_text(encoding='utf-8')
    a=APP.read_text(encoding='utf-8')
    outline=extract_function(r,'drawOutlineResolved')
    center_direct=extract_function(r,'drawDirectInspection')
    assert 'target.framebuffer' in outline and 'drawBatch(b,MASK,cam)' in outline, 'Outline must resolve Filled geometry into GPU mask'
    assert 'inspectionPrograms.edge' in outline and 'gl.drawArrays(gl.TRIANGLES,0,3)' in outline, 'Outline must edge-extract the resolved mask on GPU'
    assert 'primitiveVao' in center_direct and 'drawArraysInstanced' in center_direct, 'Centerline must reuse GPU primitive buffers'
    draw_overlays=extract_function(a,'drawCanvasOverlays')
    assert 'drawViewerDisplayPolygonOverlay' not in draw_overlays, 'CPU polygon inspection overlay re-entered frame loop'

def check_fixture_parser():
    spec=importlib.util.spec_from_file_location('ardenix_server',ROOT/'server.py')
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    result=mod.parse_gerber(FIXTURE,'gerber')
    assert result and result['objectCount']==7, f"Unexpected fixture object count: {result and result.get('objectCount')}"
    types=Counter(o['type'] for o in result['objects']); pol=Counter(o.get('pol') for o in result['objects'])
    assert types==Counter({'line':3,'circle':2,'rect':1,'poly':1}), types
    assert pol['clear']==1 and pol['dark']==6, pol
    widths=sorted(round(float(o['w']),3) for o in result['objects'] if o['type']=='line')
    assert widths==[0.5,0.5,1.0], widths

def check_measurement_camera_suspend():
    a=APP.read_text(encoding='utf-8')
    for token in ('beginMeasureCameraMotion','finishMeasureCameraMotion','MEASURE_CAMERA_SNAP_QUIET_MS','measureCameraMotion'):
        assert token in a, f'measurement camera suspend missing: {token}'
    wheel=re.search(r"canvas\.onwheel=e=>\{.*?\};",a,re.S)
    assert wheel and 'beginMeasureCameraMotion()' in wheel.group(0) and 'finishMeasureCameraMotion' in wheel.group(0), 'Wheel does not suspend/resume measurement snap'
    q=extract_function(a,'queueMeasureSnapHover')
    assert 'measureCameraMotion' in q and 'smoothWheelRaf' in q, 'Snap hover can run during camera motion'

def check_measurement_overlay_decoupling():
    a=APP.read_text(encoding='utf-8')
    overlay=extract_function(a,'redrawV2OverlaysOnly')
    assert 'drawCanvasOverlays()' in overlay and 'ArdenixRendererV2?.isActive?.()' in overlay, 'V2 overlay-only repaint contract missing'
    q=extract_function(a,'queueMeasureSnapHover')
    assert q.count('requestMeasurementOverlayDraw()')>=2, 'Measurement hover/live dimension still requests full V2 draw'
    assert 'requestDraw();return' not in q, 'Full Gerber redraw re-entered measurement hover hot path'

if __name__=='__main__':
    checks=[check_filled_hot_path,check_gpu_inspection_contract,check_fixture_parser,check_measurement_camera_suspend,check_measurement_overlay_decoupling]
    for c in checks:
        c(); print('PASS',c.__name__)
    print('PASS display mode regression contract')
