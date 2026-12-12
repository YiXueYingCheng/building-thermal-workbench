"""Only verified immutable artifacts from published bundles may share storage."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from foundation import write_json
from input_file_sharing import file_hash, share_bundle_files


class InputSharingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.old = self.root / ('inputs_' + 'a' * 32)
        self.new = self.root / '.building_inputs_test'
        for folder in (self.old, self.new):
            folder.mkdir()
            for name in ('001.epJSON', 'audit-001.json', 'record.json', 'checkpoint.json'):
                (folder / name).write_bytes(name.encode())
        audit = 'audit-001.json'
        self.row = dict(model_file='001.epJSON', model_sha256=file_hash(self.old / '001.epJSON'),
                        audit=dict(file=audit, sha256=file_hash(self.old / audit)))
        self.record = file_hash(self.old / 'record.json')
        manifest = dict(id=self.old.name, cases=[self.row], identity=dict(record=self.record))
        for folder in (self.old, self.new):
            write_json(folder / 'manifest.json', manifest, self.root)

    def share(self):
        share_bundle_files(self.new, [self.row], self.record)

    def test_only_payloads_shared_and_either_name_survives(self):
        self.share()
        for name in ('001.epJSON', 'audit-001.json', 'record.json'):
            self.assertTrue((self.old / name).samefile(self.new / name))
        for name in ('manifest.json', 'checkpoint.json'):
            self.assertFalse((self.old / name).samefile(self.new / name))
        (self.old / '001.epJSON').unlink()
        (self.new / 'record.json').unlink()
        self.assertEqual(file_hash(self.new / '001.epJSON'), self.row['model_sha256'])
        self.assertEqual(file_hash(self.old / 'record.json'), self.record)

    def test_stale_manifest_equal_length_source_or_target_and_link_failure(self):
        model = self.new / '001.epJSON'
        (self.old / model.name).write_bytes(b'x' * model.stat().st_size)
        (self.new / 'record.json').write_bytes(b'y' * (self.old / 'record.json').stat().st_size)
        self.share()
        self.assertFalse(model.samefile(self.old / model.name))
        self.assertEqual(file_hash(model), self.row['model_sha256'])
        self.assertFalse((self.old / 'record.json').samefile(self.new / 'record.json'))
        with patch('input_file_sharing.os.link', side_effect=PermissionError):
            (self.old / model.name).write_bytes(model.read_bytes())
            self.share()
        self.assertFalse(model.samefile(self.old / model.name))
        self.assertEqual(file_hash(model), self.row['model_sha256'])
        self.assertFalse(list(self.new.glob('.share-*')))

    def test_interrupted_or_denied_replacement_keeps_the_independent_copy(self):
        stale = self.new / ('.share-' + 'b' * 32)
        os.link(self.old / '001.epJSON', stale)
        with patch('input_file_sharing.replace_with_retry', side_effect=PermissionError):
            self.share()
        self.assertFalse(list(self.new.glob('.share-*')))
        self.assertFalse((self.old / '001.epJSON').samefile(self.new / '001.epJSON'))
        self.assertEqual(file_hash(self.new / '001.epJSON'), self.row['model_sha256'])

    def test_space_view_counts_each_shared_entry_once_across_three_packages(self):
        from storage_management import inventory
        workspace = self.root / 'workspace'
        packages = workspace / 'data/model-inputs'
        for name in ('first','second','third'):
            folder = packages / name
            folder.mkdir(parents=True)
            os.link(self.old / '001.epJSON', folder / '001.epJSON')
        report = inventory(workspace)
        inputs = [g for g in report['groups'] if g['category']=='inputs']
        self.assertEqual(len(inputs), 3)
        self.assertEqual([g['shared_files'] for g in inputs], [1, 1, 1])
