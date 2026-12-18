"""Test external archive paths even if rarfile header parser fails entirely."""
from pathlib import Path
import tempfile, os, sys, io, importlib.util
BASE=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(BASE))
import server

def _make_mock_exe(path: Path, py_body: str) -> Path:
    if os.name == 'nt':
        py_file = path.with_suffix('.py')
        py_file.write_text(py_body, encoding='utf-8')
        cmd_file = path.with_suffix('.cmd')
        cmd_file.write_text(f'@"{sys.executable}" "%~dp0{py_file.name}" %*\r\n', encoding='utf-8')
        return cmd_file
    path.write_text('#!/usr/bin/env python3\n' + py_body, encoding='utf-8')
    path.chmod(0o755)
    return path

with tempfile.TemporaryDirectory(prefix='ardrar26_') as td:
    base=Path(td)
    fake=_make_mock_exe(base/'fake_7zz', '''import sys
op=sys.argv[1]
if op == 'l':
  sys.stdout.write("Path = Gerber/top.gtl\\nSize = 10\\nFolder = -\\nEncrypted = -\\n\\nPath = Gerber/bot.gbl\\nSize = 0\\nFolder = -\\nEncrypted = -\\n")
elif op == 'x':
  from pathlib import Path
  opts=[a for a in sys.argv[2:] if a.startswith('-o')]
  if opts:
    root=Path(opts[0][2:]); (root/'Gerber').mkdir(parents=True,exist_ok=True)
    (root/'Gerber/top.gtl').write_bytes(b'01234567\\r\\n')
    (root/'Gerber/bot.gbl').write_bytes(b'')
  elif sys.argv[-1] == 'Gerber/top.gtl': sys.stdout.buffer.write(b'01234567\\r\\n')
else: sys.exit(1)
''')
    rar=base/'test.rar'
    rar.write_bytes(b'Rar!\x1a\x07\x01\x00broken-python-header-but-external-exe-ok')
    os.environ['ARDENIX_7ZIP_EXE']=str(fake)
    # Even if rarfile metadata can't parse, external engine gets priority.
    out=base/'out'; out.mkdir()
    server.safe_extract_rar(rar,out)
    assert (out/'Gerber/top.gtl').read_bytes()==b'01234567\r\n'
    assert (out/'Gerber/bot.gbl').read_bytes()==b''
    assert server.rar_backend_status()['preferred']=='7zip'

    unrar=_make_mock_exe(base/'fake_unrar', '''import sys
op=sys.argv[1]
if op == 'lb':
 print('Gerber/top.gtl')
elif op == 'p':
 sys.stdout.buffer.write(b'UNRAR\\r\\ncontent')
else: sys.exit(1)
''')
    os.environ['ARDENIX_7ZIP_EXE']=''
    os.environ['ARDENIX_UNRAR_EXE']=str(unrar)
    # The host may have a 7zz installed; explicit discovery assert only if not.
    if not server.find_7zip_tool():
      out2=base/'out_unrar'; out2.mkdir()
      server.safe_extract_rar(rar,out2)
      assert (out2/'Gerber/top.gtl').read_bytes()==b'UNRAR\r\ncontent'

    # 7-Zip list path traversal rejected before any file is written.
    bad=_make_mock_exe(base/'bad_7zz', '''import sys
if sys.argv[1] == 'l':
 print('Path = ../evil.gbr\\nSize = 5\\nFolder = -\\n')
else:
 sys.stdout.buffer.write(b'XXXXX')
''')
    os.environ['ARDENIX_7ZIP_EXE']=str(bad)
    out3=base/'out_traversal'; out3.mkdir()
    try:
      server.safe_extract_rar(rar,out3)
      assert False,'Unsafe archive unexpectedly accepted'
    except ValueError as exc:
      assert 'güvensiz' in str(exc).lower() or 'dışına' in str(exc).lower()
    assert not (base/'evil.gbr').exists()

    # Broken 7-Zip extraction surfaces backend error rather than rarfile error.
    broken=_make_mock_exe(base/'broken_7zz', '''import sys
if sys.argv[1] == 'l':
 print('Path = board.gbr\\nSize = 100\\n')
else:
 sys.stdout.buffer.write(b'AB')
 sys.exit(2)
''')
    os.environ['ARDENIX_7ZIP_EXE']=str(broken)
    out4=base/'out_bad'; out4.mkdir()
    try:
      server.safe_extract_rar(rar,out4)
      assert False,'broken extraction unexpectedly accepted'
    except ValueError as exc:
      assert ('7zip' in str(exc).lower() or '7-zip' in str(exc).lower())
    assert not (out4/'board.gbr').exists()
print('PASS independent 7z list/extract, optional WinRAR tool, traversal checks, stream errors')
