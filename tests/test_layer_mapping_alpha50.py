"""Alpha 5.0 load-time mapping fixtures; no private CAM files."""
from pathlib import Path
import tempfile, sys, json
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server as s

G = '%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.8*%\nD10*\nX01000000Y02000000D03*\nM02*\n'
NC = 'M48\nMETRIC,TZ\nT01C0.800\n%\nT01\nX010000Y020000\nM30\n'
with tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp); src=p/'src'; src.mkdir()
    cases=[]
    def case(name,text,expected,basis,review=None):
        f=src/name; f.write_text(text,encoding='ascii')
        initial=s.layer_kind(f); result=s.parse_layer(f,initial)
        assert result and result['kind']==expected, (name,initial,result)
        d=s.layer_detection(f,result,initial)
        assert d['basis']==basis,(name,d)
        if review is not None: assert d['needsReview']==review,(name,d)
        cases.append((name,expected,d))
        return result,d
    def x2(name,func,expected,review=None):
        return case(name,'%TF.FileFunction,'+func+'*%\n'+G,expected,'x2',review)
    x2('top.unknown','Copper,L1,Top','top',False)
    x2('bottom.unknown','Copper,L10,Bot','bottom',False)
    _,d=x2('internal.unknown','Copper,L10,Inr','gerber',False); assert d['semanticRole']=='inner_copper'
    _,d=x2('wrong.gtl','Copper,L2,Bot','bottom',True); assert d['conflict']
    _,d=x2('internal_wrong.gtl','Copper,L10,Inr','gerber',True); assert d['conflict']
    x2('no_side.gbr','Copper,L1','gerber',True)
    x2('mask_unknown.gbr','Soldermask','gerber',True)
    x2('solder.gbr','Soldermask,Bot','bottom_mask',False)
    x2('legend.gbr','Legend,Top','top_silk',False)
    x2('paste.gbr','Paste,Bot','bottom_paste',False)
    x2('profile.gbr','Profile,NP','outline',False)
    _,d=x2('map.gbr','Other,DrillDrawing','gerber',False); assert d['auxiliary']
    _,d=x2('map_wrong.gtl','Other,DrillDrawing','gerber',True); assert d['conflict']
    x2('holes.gbr','Plated,1,2,PTH,Drill','drill',False)
    x2('npth.gbr','NonPlated,1,2,NPTH,Drill','drill',False)
    x2('blind.gbr','Plated,1,2,Blind,Drill','gerber',True)
    x2('buried.gbr','Plated,2,3,Buried,Drill','gerber',True)
    x2('drill_map.gbr','Plated,1,2,PTH,Drill','gerber',True)
    case('comment_x2.gbr','G04 #@! TF.FileFunction,Copper,L12,Bot*\n'+G,'bottom','x2',False)
    _,d=case('conflicting.gtl','%TF.FileFunction,Copper,L1,Top*%\n%TF.FileFunction,Copper,L2,Bot*%\n'+G,'gerber','x2',True); assert d['conflict']
    case('pcb-F_Cu.gbr',G,'top','filename',False)
    case('pcb-B_Cu.gbr',G,'bottom','filename',False)
    case('pcb-F_Mask.gbr',G,'top_mask','filename',False)
    case('pcb-B_Mask.gbr',G,'bottom_mask','filename',False)
    case('pcb-F_Paste.gbr',G,'top_paste','filename',False)
    case('pcb-B_Silkscreen.gbr',G,'bottom_silk','filename',False)
    case('pcb-Edge_Cuts.gbr',G,'outline','filename',False)
    _,d=case('pcb-In10_Cu.gbr',G,'gerber','generic',False); assert d['semanticRole']=='inner_copper'
    case('board-Top Overlay.gbr',G,'top_silk','filename',False)
    case('board-Bottom Solder Mask.gbr',G,'bottom_mask','filename',False)
    case('board-generic.gbr',G,'gerber','generic',True)
    case('mechanical.gm1',G,'outline','filename',True)
    case('board.gdd',G,'gerber','filename',False)
    case('jlc.gbr','G04 -- layer:tl*\n'+G,'top','comment',False)
    case('ln.gbx','%LNSolderPasteTop_Ready*%\n'+G,'top_paste','ln',False)
    case('legacy_ln.gbr','%LNtopmask*%\n'+G,'top_mask','ln',False)
    result,d=case('nc.dat','; #@! TF.FileFunction,NonPlated,1,2,NPTH,Drill\n'+NC,'drill','excellon_x2',False); assert result['meta']['x2FileFunction'].startswith('NonPlated') and abs(result['objects'][0]['diameter']-.8)<1e-10
    case('blind.drl','; #@! TF.FileFunction,Plated,1,2,Blind,Drill\n'+NC,'gerber','excellon_x2',True)
    _,d=case('nc_misnamed.gtl',NC,'drill','excellon',True);assert d['conflict']
    case('drill_map.drl',NC,'gerber','excellon',True)
    case('legacy.drl',NC,'drill','excellon',False)
    # Verify both production import paths emit identical resolved roles and evidence.
    normal=s.discover_project(src)
    out=p/'output'/'view.json'; out.parent.mkdir()
    s.discover_project_to_json(src,out,'fixture')
    streamed=json.loads(out.read_text())
    def roles(project):return {l['name']:(l['kind'],l['objectCount'],l['bounds'],l['meta']['layerDetection']) for l in project['layers']}
    assert roles(normal)==roles(streamed)
    assert len(normal['layers'])==len(cases)
    print(f'PASS {len(cases)} mapping fixtures; normal/streamed role, object count, bounds and evidence identical')
