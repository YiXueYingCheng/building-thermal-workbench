import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import calendar_evidence as ce
from foundation import digest, write_json
from model_adapter import VerifiedReader
from source_locations import key, resolve


class CalendarProofTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        parent = Path(temp.name).resolve()
        self.root, self.origin = parent / 'current', parent / 'previous'
        (self.root / 'data').mkdir(parents=True)
        self.origin.mkdir()
        files = [self.origin / 'rule.py', self.origin / 'old.py']
        payload = b'raise RuntimeError("must not execute")'
        for path in files:
            path.write_bytes(payload)
        self.h = hashlib.sha256(payload).hexdigest()
        self.refs = [dict(path=str(path), sha256=self.h) for path in files]
        self.data = dict(schema=1, catalog='c' * 64, origin=str(self.origin),
                         versions=['a' * 64], records={r['path']: self.h for r in self.refs})
        self.folder = self.root / 'data/calendar-evidence'

    def install(self):
        with patch.object(ce, '_collect', return_value=self.data):
            return ce.install(self.root, self.origin)

    def view(self):
        return ce.attach({}, self.root, self.data['catalog'])

    def test_archive_read_only_pairs(self):
        self.assertEqual(self.install()['unique'], 1)
        self.origin.rename(self.origin.with_name('offline'))
        view = self.view()
        reader = VerifiedReader(view)
        for ref in self.refs:
            self.assertEqual(reader.check(ref), self.folder / (self.h + '.bin'))
        self.assertEqual(len(reader.checked), 1)
        self.assertNotIn('candidate', self.refs[0])
        self.assertIsNone(resolve(dict(self.refs[0], sha256='f' * 64), view)[1])
        self.assertIsNone(resolve(dict(self.refs[0], path=str(self.origin / 'other')), view)[1])
        with self.assertRaises(ValueError):
            self.install()

    def test_explicit_precedence(self):
        self.install()
        ref = self.refs[0]
        ident = key(ref)
        alternate = dict(key=ident, candidate=self.refs[1], action='register')
        view = ce.attach({'_source_locations': {ident: alternate}}, self.root, self.data['catalog'])
        self.assertEqual(resolve(ref, view)[1], alternate)

    def test_modified_bytes(self):
        self.install()
        p = self.folder / (self.h + '.bin')
        p.write_bytes(b'x' * p.stat().st_size)
        with self.assertRaises(ValueError):
            VerifiedReader(self.view()).check(self.refs[0])

    def test_no_partial_install_if_duplicate_changed(self):
        Path(self.refs[1]['path']).write_bytes(b'different')
        with self.assertRaises(ValueError):
            self.install()
        self.assertFalse(self.folder.exists())

    def test_index_and_catalog_scope(self):
        self.install()
        with self.assertRaises(ValueError):
            ce.attach({}, self.root, '0' * 64)
        write_json(self.folder / 'index.json', dict(data=self.data, sha256='f' * 64), self.root)
        with self.assertRaises(ValueError):
            self.view()

    def test_missing_or_redirected_item(self):
        self.install()
        (self.folder / (self.h + '.bin')).rename(self.folder / 'other.bin')
        with self.assertRaises(ValueError):
            self.view()

    def test_new_decision_does_not_use_archive(self):
        self.install()
        with patch.object(ce, '_mapping', return_value=self.view()):
            old = list(ce.reviewed_sources(self.root, self.refs, True))
            new = list(ce.reviewed_sources(self.root, self.refs, False))
        self.assertEqual(old[0][0], self.folder / (self.h + '.bin'))
        self.assertEqual(new[0][0], Path(self.refs[0]['path']))

    def test_only_bound_evidence_in_frozen_sources(self):
        self.install()
        ref = self.refs[0]
        site = dict(daily=ref, result=ref, evidence=[ref])
        content = dict(schema_version=2, sites=[site])
        with patch.object(ce, '_mapping', return_value=self.view()), \
             patch('calendar_library.active_references', return_value=[dict(snapshot=dict(content=content))]), \
             patch('calendar_library.verify_reference', return_value=dict(content=content)):
            reader = VerifiedReader()
            changed = ce.check_manifest(reader, self.root, {}, self.refs)
        self.assertEqual(changed, {ref['path']})
        self.assertIn((self.refs[1]['path'], self.h), reader.checked)

    def test_no_store_no_redirect(self):
        self.assertEqual(self.view(), {})
        self.assertFalse(ce.check_manifest(VerifiedReader(), self.root, {}, self.refs))

    def extra(self, origin=None, catalog=None):
        origin = origin or self.origin.with_name('external')
        origin.mkdir(exist_ok=True)
        p = origin / 'model.epJSON'
        p.write_bytes(b'case')
        ref = dict(path=str(p), sha256=hashlib.sha256(p.read_bytes()).hexdigest())
        data = dict(self.data, origin=str(origin), records={str(p): ref['sha256']},
                    catalog=catalog or self.data['catalog'])
        with patch.object(ce, '_collect', return_value=data):
            ce.install(self.root, origin, additional=True)
        return ref

    def test_two_independent_roots_and_previous_acceptance(self):
        self.install()
        original = (self.folder / 'index.json').read_bytes()
        ref = self.extra()
        self.origin.rename(self.origin.with_name('retired'))
        Path(ref['path']).unlink()
        view = self.view()
        new = self.folder / 'additional' / (ref['sha256'] + '.bin')
        self.assertEqual(VerifiedReader(view).check(ref), new)
        self.assertEqual(VerifiedReader(view).check(self.refs[0]), self.folder / (self.h + '.bin'))
        self.assertEqual((self.folder / 'index.json').read_bytes(), original)
        self.assertIsNone(resolve(dict(ref, sha256=self.h), view)[1])
        with patch.object(ce, '_mapping', return_value=view):
            self.assertEqual(list(ce.reviewed_sources(self.root, [ref], True))[0][0], new)
            self.assertEqual(list(ce.reviewed_sources(self.root, [ref], False))[0][0], Path(ref['path']))
        with self.assertRaises(ValueError):
            self.extra()

    def test_additional_requires_primary_and_matching_catalog(self):
        with self.assertRaises(ValueError):
            self.extra()
        self.install()
        with self.assertRaises(ValueError):
            self.extra(catalog='0' * 64)
        with self.assertRaises(ValueError):
            self.extra(self.origin / 'overlap')
        self.assertFalse((self.folder / 'additional').exists())

    def test_tampered_additional_rejected(self):
        self.install()
        ref = self.extra()
        dest = self.folder / 'additional' / (ref['sha256'] + '.bin')
        dest.write_bytes(b'fail')
        with self.assertRaises(ValueError):
            VerifiedReader(self.view()).check(ref)
        dest.unlink()
        with self.assertRaises(ValueError):
            self.view()
