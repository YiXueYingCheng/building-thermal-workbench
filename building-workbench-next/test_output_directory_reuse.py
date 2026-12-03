"""Exercise result directory continuity through an installation move and fresh setup."""
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
import uuid
from unittest.mock import patch

from foundation import canonical, digest, read_json, sha, write_json
import output_storage as storage


class OutputDirectoryReuseTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name).resolve()
        self.old=self.base/'old'
        self.new=self.base/'new'
        self.folder=self.base/'external'
        self.item=storage.register(str(self.folder),'以前的保存位置',self.old)
        self.snap=storage.select(self.item['id'],self.old)
        self.marker=(self.folder/storage.MARKER).read_bytes()

    def attempt(self,root,batch,snap):
        dbpath=root/'data/execution/queue.sqlite'
        dbpath.parent.mkdir(parents=True,exist_ok=True)
        attempt='attempt_'+uuid.uuid4().hex
        with closing(sqlite3.connect(dbpath)) as db:
            storage.schema(db)
            db.execute('INSERT INTO batch_storage VALUES (?,?,?)',(batch,canonical(snap),digest(snap)))
            storage.bind_attempt(db,batch,attempt,root)
            db.commit()
        folder=storage.attempt_folder(root,attempt)
        folder.mkdir(exist_ok=False)
        model=folder/'model.epJSON'
        model.write_bytes(b'{}')
        record=dict(attempt=attempt,identity='a'*64,artifacts={str(model):sha(model)})
        storage.write_run(folder/'result.json',record,root)
        return record

    def test_move_with_history_and_new_batch(self):
        old_result=self.attempt(self.old,'batch_old',self.snap)
        shutil.copytree(self.old,self.new)
        with self.assertRaisesRegex(ValueError,'续用'):
            storage.capture(root=self.new)
        rebound=storage.register(str(self.folder),'续用',self.new,reuse=True)
        self.assertTrue(rebound['is_default'])
        self.assertEqual(rebound['sampled'],1)
        self.assertEqual(self.snap,storage.capture(root=self.new))
        self.assertEqual(self.snap,storage.batch_destination(self.new,'batch_old'))
        folder=storage.result_folder(old_result,self.new)
        self.assertEqual(read_json(folder/'result.json'),old_result)
        new_result=self.attempt(self.new,'batch_new',storage.capture(root=self.new))
        self.assertNotEqual(new_result['attempt'],old_result['attempt'])
        self.assertEqual(storage.result_folder(new_result,self.new).parent,self.folder)
        self.assertEqual(read_json(storage.result_folder(old_result,self.old)/'result.json'),old_result)
        self.assertEqual((self.folder/storage.MARKER).read_bytes(),self.marker)
        self.assertEqual(storage.register(str(self.folder),'重复',self.new,reuse=True)['id'],self.item['id'])
        self.assertEqual(len(storage.config(self.new)['roots']),1)

    def test_queue_can_restore_original_location_id_without_settings(self):
        record=self.attempt(self.old,'batch_old',self.snap)
        shutil.copytree(self.old/'data/execution',self.new/'data/execution')
        r=storage.register(str(self.folder),'续用',self.new,reuse=True)
        self.assertEqual(r['id'],self.item['id'])
        self.assertEqual('local',storage.config(self.new)['default'])
        self.assertEqual(storage.result_folder(record,self.new).name,record['attempt'][8:])

    def test_markerless_requires_matching_files_and_no_mixed_content(self):
        record=self.attempt(self.old,'batch_old',self.snap)
        (self.folder/storage.MARKER).unlink()
        path=self.folder/record['attempt'][8:]/'model.epJSON'
        path.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'抽查的模型'):storage.register(str(self.folder),'位置',self.new,reuse=True)
        path.write_bytes(b'{}')
        note=self.folder/'personal.txt'
        note.write_text('keep')
        with self.assertRaisesRegex(ValueError,'personal.txt'):storage.register(str(self.folder),'位置',self.new,reuse=True)
        self.assertFalse((self.folder/storage.MARKER).exists())
        self.assertEqual(note.read_text(),'keep')
        note.unlink()
        r=storage.register(str(self.folder),'位置',self.new,reuse=True)
        self.assertEqual(r['sampled'],1)
        with self.assertRaises(ValueError):storage.checked_path(path,self.new)

    def test_valid_empty_marker_and_sample_cap(self):
        with self.assertRaisesRegex(ValueError,'已有内容'):storage.register(str(self.folder),'位置',self.new)
        self.assertEqual(storage.register(str(self.folder),'位置',self.new,reuse=True)['sampled'],0)
        for i in range(5):self.attempt(self.old,'batch_'+str(i),self.snap)
        self.assertEqual(storage.register(str(self.folder),'位置',self.new,reuse=True)['sampled'],3)

    def test_previous_release_budget_opens_only_at_its_normal_workspace_path(self):
        from execution_inputs import ROOT,execution_revision
        baseline=read_json(ROOT.parent/'EXECUTOR_COMPATIBILITY.json')['output_storage_update']['from']
        original={str(ROOT/name):checksum for name,checksum in baseline.items()}
        self.assertEqual(execution_revision(original,self.new)['id'],'reuse-verified-result-directory')
        moved={str(self.old/name):checksum for name,checksum in baseline.items()}
        with self.assertRaises(ValueError):execution_revision(moved,self.new)

    def test_registered_volume_and_marker_must_match(self):
        shutil.copytree(self.old,self.new)
        with patch.object(storage,'volume',return_value={**storage.volume(self.folder),'serial':'different'}):
            with self.assertRaisesRegex(ValueError,'磁盘'):storage.register(str(self.folder),'位置',self.new,reuse=True)
        marker=read_json(self.folder/storage.MARKER)
        marker['id']='b'*32
        write_json(self.folder/storage.MARKER,marker,self.folder)
        with self.assertRaisesRegex(ValueError,'标识'):storage.register(str(self.folder),'位置',self.new,reuse=True)
        self.assertNotIn('confirmed_workspace',storage.config(self.new)['roots'][0])

    def test_ordinary_empty_and_recovery_folders(self):
        blank=self.base/'blank'
        blank.mkdir()
        with self.assertRaisesRegex(ValueError,'没有找到'):storage.register(str(blank),'位置',self.new,reuse=True)
        self.new.mkdir(exist_ok=True)
        (self.new/'.recovery-copy.json').touch()
        with self.assertRaisesRegex(ValueError,'恢复副本'):storage.register(str(self.folder),'位置',self.new,reuse=True)
        self.assertEqual(storage.config(self.new)['roots'],[])
