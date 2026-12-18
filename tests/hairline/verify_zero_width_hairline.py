from pathlib import Path
import importlib.util,re
ROOT=Path(__file__).resolve().parents[2]
app=(ROOT/'static/js/app.js').read_text(encoding='utf-8')
renderer=(ROOT/'static/js/renderer_v2.js').read_text(encoding='utf-8')
# The assist must not turn off at an arbitrary camera scale. The shader itself
# discards primitives whose projected width is already >= 1.5 px.
m=re.search(r'function viewerThinAssistLayers\(drawLayers\)\{([^}]*)\}',app)
assert m, 'viewerThinAssistLayers missing'
body=m.group(1)
checks={
 'no_scale_cutoff':'scale*' not in body and '>=6' not in body,
 'profile_only':'viewerThinAssistCandidate' in body,
 'filled_only':"viewerDisplayMode!=='filled'" in body,
 'blend_off':'blend' in body,
 'readable_screen_width':'actual<1.5' in renderer and 'clamp(actual/1.5,.85,1.)' in renderer and 'h.x=.75/uZoom' in renderer,
}
# Parse a real zero-aperture fixture: Ardenix intentionally materializes it as a
# 0.02 mm display hairline, without changing the source Gerber file.
spec=importlib.util.spec_from_file_location('server',ROOT/'server.py')
server=importlib.util.module_from_spec(spec);spec.loader.exec_module(server)
r=server.parse_gerber(ROOT/'tests/hairline/zero_aperture_outline.gbr','outline')
lines=[o for o in r['objects'] if o.get('type')=='line']
checks['fixture_lines']=len(lines)==4
checks['parser_hairline']=bool(lines) and all(abs(float(o.get('w',0))-.02)<1e-9 for o in lines)
for k,v in checks.items(): print(('PASS' if v else 'FAIL'),k)
raise SystemExit(0 if all(checks.values()) else 1)
