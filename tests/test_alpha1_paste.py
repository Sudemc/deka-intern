from pathlib import Path
import sys,tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server
with tempfile.TemporaryDirectory() as d:
    f=Path(d)/'outline.gtp'
    f.write_text('%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.100*%\nD10*\nX0Y0D02*\nX17000000Y0D01*\nX17000000Y62000000D01*\nX0Y62000000D01*\nX0Y0D01*\nM02*\n')
    for kind in ('top_paste','bottom_paste'):
        result=server.parse_gerber(f,kind)
        assert result and len(result['objects'])==4,result
        assert all(o['type']=='line' for o in result['objects']),result
        assert all(abs(o['w']-0.1)<1e-9 for o in result['objects']),result
print('PASS top/bottom paste: all four original strokes, no fabricated solid rectangle')
