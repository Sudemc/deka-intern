"""V10.6.24: safe ZIP path checks, RAR signature/path and extraction API."""
from pathlib import Path
from io import BytesIO
import importlib.util
import tempfile
import zipfile
import sys
ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('ardenix_server_v24',ROOT/'server.py')
server=importlib.util.module_from_spec(spec);sys.modules[spec.name]=server;spec.loader.exec_module(server)
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp); out=root/'project'; out.mkdir()
 for evil in ('../escape.gbr','/tmp/escape.gbr','C:\\windows\\x','ok/../../bad.gbr','\\\\server\\share\\x'):
  try: server.archive_member_target(out,evil)
  except ValueError: pass
  else: raise AssertionError(f'Archive escape accepted: {evil}')
 good=server.archive_member_target(out,'Gerber\\Board\\top.gtl')
 assert good==out/'Gerber'/'Board'/'top.gtl'
 zip_path=root/'a.zip'
 with zipfile.ZipFile(zip_path,'w') as z:
  z.writestr('panel/board.gtl','G04 CAM test*')
  z.writestr('panel/board.gko','G04 outline*')
 server.safe_extract_zip(zip_path,out)
 assert (out/'panel'/'board.gtl').read_text()=='G04 CAM test*'
 zip_slip=root/'bad.zip'
 with zipfile.ZipFile(zip_slip,'w') as z: z.writestr('../escaped.txt','bad')
 try: server.safe_extract_zip(zip_slip,out)
 except ValueError: pass
 else: raise AssertionError('ZIP path traversal accepted')
 for sig in (b'Rar!\x1a\x07\x00',b'Rar!\x1a\x07\x01\x00'):
  rar=root/'x.rar';rar.write_bytes(sig+b'abc');assert server.archive_looks_like_rar(rar)
 assert not server.archive_looks_like_rar(zip_path)
 print('PASS safe ZIP extraction / RAR4 & RAR5 recognition / path traversal protection')
