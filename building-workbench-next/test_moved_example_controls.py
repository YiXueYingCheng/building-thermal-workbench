"""A moved Drawing26 example may use its pinned copy, never a loose file."""
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import example_controls as controls
from foundation import canonical, digest, read_json, write_json
from model_adapter import VerifiedReader
from source_locations import attach
from verification import _moved_source, verify_standalone


class MovedControls(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root, self.old = base/'current', base/'previous'
        self.folder = self.root/'data/examples'
        self.folder.mkdir(parents=True)
        self.payload = dict(kind='drawing26_controls_v1', policy=dict(low=16), walls=[])
        self.raw = canonical(self.payload).encode()
        self.checksum = sha256(self.raw).hexdigest()
        self.relative = Path('data/examples')/('controls_' + self.checksum[:16] + '.json')
        self.local = self.root/self.relative
        self.local.write_bytes(self.raw)
        self.previous = self.old/self.relative
        self.registry = self.root/controls.REGISTRY
        self.index = self.root/'data/history-locations/index.json'
        self.register(self.previous)

    def register(self, path, **changes):
        source = dict(path=str(path), sha256=self.checksum, status='verified')
        source.update(changes)
        doc = dict(source=source)
        write_json(self.registry, dict(data=doc, sha256=digest(doc)), self.root)
        return source

    def relocate(self, **changes):
        table = dict(schema=1, origins=[str(self.old)], inputs={})
        table.update(changes)
        write_json(self.index, dict(data=table, sha256=digest(table)), self.root)

    def load(self):
        return controls.merge(dict(example_bundle=True), self.root)

    def test_workspace_alias_recognizes_both_local_spellings(self):
        # Simulate a short Windows path even on machines without 8.3 names.
        alias = self.root.parent/'WORKSP~1'
        source = alias / self.relative
        resolve = Path.resolve

        def resolve_alias(path, *args, **kwargs):
            if path.is_relative_to(alias):
                path = self.root / path.relative_to(alias)
            return resolve(path, *args, **kwargs)

        with patch.object(Path, 'resolve', resolve_alias):
            self.assertEqual(controls._control_file(alias, self.register(source)), self.local)
            self.assertEqual(controls._control_file(alias, self.register(self.local)), self.local)
            # A different, unregistered origin is still not probed.
            with self.assertRaisesRegex(ValueError, '未经迁移登记'):
                controls._control_file(alias, self.register(self.previous))

    def test_alias_cannot_send_local_lookup_outside_the_workspace(self):
        alias = self.root.parent/'WORKSP~1'
        source = alias / self.relative
        resolve = Path.resolve

        def escaping(path, *args, **kwargs):
            if path == alias:
                return self.root
            if path == source:
                return self.previous
            return resolve(path, *args, **kwargs)

        with patch.object(Path, 'resolve', escaping), self.assertRaises(ValueError):
            controls._control_file(alias, self.register(source))

    def test_missing_old_root_is_never_needed_and_identity_is_unchanged(self):
        self.relocate()
        before = self.registry.read_bytes(), self.index.read_bytes()
        self.assertFalse(self.old.exists())
        catalog = attach(self.load(), self.root)
        ref = read_json(self.registry)['data']['source']
        self.assertEqual(catalog['example_controls']['settings'], self.payload)
        self.assertEqual(catalog['example_controls']['source'], ref)
        self.assertEqual(catalog['dynamic_registry']['source_refs'], [ref])
        reader = VerifiedReader(catalog)
        self.assertEqual(reader.check(ref), self.local)
        reader.unchanged()
        self.assertEqual(before, (self.registry.read_bytes(), self.index.read_bytes()))

    def test_matching_local_bytes_without_a_declared_origin_are_insufficient(self):
        with self.assertRaises(ValueError):
            self.load()
        self.relocate(origins=[str(self.old.parent/'wrong')])
        with self.assertRaises(ValueError):
            self.load()

    def test_no_fallback_to_a_matching_live_source(self):
        self.relocate()
        self.previous.parent.mkdir(parents=True)
        self.previous.write_bytes(self.raw)
        self.local.write_bytes(self.raw.replace(b'16', b'17'))
        with self.assertRaisesRegex(ValueError, '已变化'):
            self.load()
        self.register(self.previous, sha256=self.checksum[:16]+'0'*48)
        self.local.write_bytes(self.raw)
        with self.assertRaisesRegex(ValueError, '已变化'):
            self.load()
        self.register(self.previous)
        self.local.rename(self.folder/'unregistered.json')
        with self.assertRaises(ValueError):
            self.load()

    def test_redirect_to_a_different_in_workspace_file_is_refused(self):
        other = self.folder/'other.json'
        other.write_bytes(self.raw)
        key = os.path.normcase(os.path.normpath(self.previous))
        self.relocate(external_paths={key: str(other.relative_to(self.root))})
        with self.assertRaises(ValueError):
            self.load()

    def test_wrong_name_or_relative_traversal_is_not_a_declared_control(self):
        self.relocate()
        for wrong in (self.previous.with_name('other.json'),
                      self.old/'unused'/'..'/self.relative, self.relative):
            with self.subTest(location=wrong):
                self.register(wrong)
                with self.assertRaises(ValueError):
                    self.load()

    def test_changed_registry_or_index_never_enables_a_match(self):
        self.relocate()
        doc = read_json(self.index)
        doc['sha256'] = '0'*64
        write_json(self.index, doc, self.root)
        with self.assertRaises(ValueError):
            self.load()
        saved = read_json(self.registry)
        saved['sha256'] = '0'*64
        write_json(self.registry, saved, self.root)
        with self.assertRaisesRegex(ValueError, '示例登记'):
            self.load()

    def test_change_during_read_is_detected_before_return(self):
        self.relocate()
        def changing(path):
            value = read_json(path)
            if path == self.local:
                self.local.write_bytes(self.raw.replace(b'16', b'17'))
            return value
        with patch.object(controls, 'read_json', changing):
            with self.assertRaisesRegex(ValueError, '读取期间'):
                self.load()


    def test_independent_check_never_resolves_an_offline_origin(self):
        from inspection_io import resolve_path
        self.relocate()
        record = attach(self.load(), self.root)
        model = self.folder/'example.epJSON'
        model.write_bytes(b'{}')
        model_ref = dict(path=str(self.old/'data/examples'/model.name),
                         sha256=sha256(model.read_bytes()).hexdigest())
        record.update(records={}, sites={}, example_bundle={'model': model_ref})
        before = digest(record)
        def offline(path):
            self.assertFalse(Path(path).is_relative_to(self.old))
            return resolve_path(path)
        with patch('inspection_io.resolve_path', offline):
            result = verify_standalone(record)
            self.assertTrue(result['passed'], result['failures'])
            self.assertEqual(result['protected_sources'], 2)
            model.write_bytes(b'[]')
            self.assertFalse(verify_standalone(record)['passed'])
        self.assertEqual(digest(record), before)

    def test_explicit_source_and_import_locations_keep_precedence(self):
        self.relocate()
        record = attach(self.load(), self.root)
        ref = record['example_controls']['source']
        self.assertEqual(_moved_source(ref, record)['path'], str(self.local))
        for field in ('_source_locations', '_import_copies'):
            overrides = {**record, field: {'registered': 'override'}}
            self.assertIsNone(_moved_source(ref, overrides))
        self.assertIsNone(_moved_source(dict(ref, path=str(self.local)), record))

    def test_offline_lookup_keeps_checksum_specific_mapping_with_normal_reader(self):
        self.relocate(reference_keys={'registered': True})
        record = attach(self.load(), self.root)
        self.assertIsNone(_moved_source(record['example_controls']['source'], record))


if __name__ == '__main__':
    unittest.main()
