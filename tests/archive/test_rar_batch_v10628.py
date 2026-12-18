"""Batch RAR extraction: one child process, path/size validation and failure cleanup."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import server

def _make_mock_exe(path: Path, py_body: str) -> Path:
    if os.name == "nt":
        py_file = path.with_suffix(".py")
        py_file.write_text(py_body, encoding="utf-8")
        cmd_file = path.with_suffix(".cmd")
        cmd_file.write_text(f'@"{sys.executable}" "%~dp0{py_file.name}" %*\r\n', encoding="utf-8")
        return cmd_file
    path.write_text("#!/usr/bin/env python3\n" + py_body, encoding="utf-8")
    path.chmod(0o755)
    return path


class BatchExtractTests(unittest.TestCase):
    def test_valid_batch_runs_once_and_stages(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); archive=root/'sample.rar';archive.write_bytes(b'rar')
            output=root/'project';output.mkdir()
            manifest=[{'name':'top/one.gtl','size':4,'dir':False,'link':False,'encrypted':False},
                      {'name':'top/two.gbl','size':3,'dir':False,'link':False,'encrypted':False},
                      {'name':'top','size':0,'dir':False,'link':False,'encrypted':False}]
            exe=_make_mock_exe(root/'fake7zip', '''from pathlib import Path
import sys
args=sys.argv
if args[1]!='x':sys.exit(19)
root=Path(next(x[2:] for x in args if x.startswith('-o')))
(root/'top').mkdir(parents=True,exist_ok=True)
(root/'top/one.gtl').write_bytes(b'ABCD')
(root/'top/two.gbl').write_bytes(b'XYZ')
''')
            with mock.patch.object(server,'_external_rar_members',return_value=manifest):
                server._extract_rar_external('7zip',str(exe),archive,output)
            self.assertEqual((output/'top/one.gtl').read_bytes(),b'ABCD')
            self.assertEqual((output/'top/two.gbl').read_bytes(),b'XYZ')
            self.assertEqual([x.name for x in root.glob('ardrar_stage_*')],[])

    def test_extra_output_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); rar=root/'t.rar';rar.write_bytes(b'rar')
            output=root/'project';output.mkdir()
            m=[{'name':'board.gbr','size':4,'dir':False,'link':False,'encrypted':False}]
            exe=_make_mock_exe(root/'fake7zip', '''from pathlib import Path
import sys
r=Path(next(x[2:] for x in sys.argv if x.startswith('-o')))
(r/'board.gbr').write_bytes(b'ABCD')
(r/'unexpected.txt').write_text('malicious')
''')
            with mock.patch.object(server,'_external_rar_members',return_value=m):
                with self.assertRaisesRegex(ValueError,'eşleşmiyor'):
                    server._extract_rar_external('7zip',str(exe),rar,output)
            self.assertFalse((output/'unexpected.txt').exists())

    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); rar=root/'t.rar';rar.write_bytes(b'rar'); out=root/'project';out.mkdir()
            # Probe symlink privilege on Windows before running symlink staging test
            probe_link = root / '_sym_probe'
            try:
                probe_link.symlink_to(rar)
                probe_link.unlink()
            except OSError:
                self.skipTest('OS symlink privilege unavailable in this environment')
            m=[{'name':'board.gbr','size':4,'dir':False,'link':False,'encrypted':False}]
            exe=_make_mock_exe(root/'fake7zip', '''from pathlib import Path
import sys
r=Path(next(x[2:] for x in sys.argv if x.startswith('-o')))
(r/'board.gbr').symlink_to('/etc/passwd')
''')
            with mock.patch.object(server,'_external_rar_members',return_value=m):
                with self.assertRaisesRegex(ValueError,'bağlantı'):
                    server._extract_rar_external('7zip',str(exe),rar,out)
            self.assertFalse((out/'board.gbr').exists())

if __name__=='__main__':unittest.main(verbosity=2)
