"""Regression: a root directory listed at the END without folder metadata.
Run: python tests/rar/test_rar_directory_v10627.py
"""
from __future__ import annotations
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import server

ROOT_NAME = 'DV_SAGMS_PROP_CONTROL_Gerber'

class RarDirectoryTests(unittest.TestCase):
    def test_unrar_root_folder_last_no_slash(self):
        for sep in ['/', '\\']:
            with self.subTest(separator=sep), tempfile.TemporaryDirectory() as td:
                base=Path(td)
                payload={f'{ROOT_NAME}{sep}top.gtl':b'G04 example*\nM02*',
                         f'{ROOT_NAME}{sep}sub{sep}bottom.gbl':b'G04 bottom*\nM02*'}
                entries=[{'name':name,'size':len(data),'dir':False,'link':False,'encrypted':False}
                         for name,data in payload.items()]
                # CLI incorrectly calls folders files AND lists them after their children
                entries.extend([{'name':ROOT_NAME,'size':0,'dir':False,'link':False,'encrypted':False},
                                {'name':f'{ROOT_NAME}{sep}sub','size':0,'dir':False,'link':False,'encrypted':False}])
                got=[]
                def fake_extract(backend,exe,rar_path,member,target,budget):
                    got.append(member['name'])
                    data=payload[member['name']]
                    target.write_bytes(data)
                    return len(data)
                with mock.patch.object(server,'_external_rar_members',return_value=entries), mock.patch.object(server,'_extract_rar_member_external',side_effect=fake_extract):
                    server._extract_rar_external('unrar','fake.exe',base/'original.rar',base/'project')
                self.assertEqual(got,list(payload))
                self.assertTrue((base/'project'/ROOT_NAME).is_dir())
                self.assertTrue((base/'project'/ROOT_NAME/'sub').is_dir())
                self.assertEqual((base/'project'/ROOT_NAME/'top.gtl').read_bytes(),b'G04 example*\nM02*')
                self.assertEqual((base/'project'/ROOT_NAME/'sub'/'bottom.gbl').read_bytes(),b'G04 bottom*\nM02*')
    def test_file_directory_collision_is_explicit_error(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td)
            out=base/'project'; out.mkdir()
            (out/'root').mkdir()
            entries=[{'name':'root','size':3,'dir':False,'link':False,'encrypted':False}]
            with mock.patch.object(server,'_external_rar_members',return_value=entries):
                with self.assertRaisesRegex(ValueError,'klasörle çakışıyor'):
                    server._extract_rar_external('unrar','fake.exe',base/'original.rar',out)
    def test_bad_archive_path_still_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td)
            entries=[{'name':'../escape.txt','size':4,'dir':False,'link':False,'encrypted':False}]
            with mock.patch.object(server,'_external_rar_members',return_value=entries):
                with self.assertRaisesRegex(ValueError,'güvensiz'):
                    server._extract_rar_external('unrar','fake.exe',base/'original.rar',base/'project')

if __name__=='__main__': unittest.main(verbosity=2)
