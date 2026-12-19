"""A sealed legacy catalogue reads its original bytes without an old installation."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile

from foundation import digest, read_json, write_json
from legacy_evidence import attach, install
from model_adapter import VerifiedReader
from source_locations import key


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.old = self.root.parent / ('absent-' + self.root.name)
        self.raw = b'original evidence'
        self.h = hashlib.sha256(self.raw).hexdigest()
        self.refs = {str(self.old / n): dict(status='verified', path=str(self.old / n),
                     bytes=len(self.raw), sha256=self.h) for n in ('old.py', 'data/record.json')}
        self.catalog = dict(protection=self.refs, legacy_root=str(self.old))
        self.fp = digest(self.catalog)
        self.ref = next(iter(self.refs.values()))
        self.store = self.root / 'data/legacy-evidence'
        self.write('data/snapshot.json', self.catalog)
        self.write('data/current.json', dict(catalog='data/snapshot.json', sha256=self.fp))
        self.zip = self.root / 'sample.zip'
        self.package()

    def write(self, name, data):
        write_json(self.root / name, data, self.root)

    def package(self, extra=False, corrupt=False, incomplete=False):
        refs = dict(self.refs)
        if incomplete:
            refs.popitem()
        with zipfile.ZipFile(self.zip, 'w') as z:
            z.writestr('evidence.json', json.dumps(dict(schema=1, root=str(self.old), records=refs)))
            z.writestr('sha256/' + self.h + '.bin', self.raw if not corrupt else b'x' * len(self.raw))
            if extra:
                z.writestr('../unknown', b'x')

    def open(self, **kw):
        return attach(dict(self.catalog, **kw), self.root, self.fp)

    def local(self, raw):
        name = 'data/history-locations/files/ab/' + self.h + '.txt'
        location = self.root / name
        location.parent.mkdir(parents=True)
        location.write_bytes(raw)
        entries = dict(schema=1, inputs={self.h:dict(kind='local', path=name)})
        self.write('data/history-locations/index.json', dict(data=entries, sha256=digest(entries)))

    def test_explicit_opt_in_deduplicates_and_preserves_original(self):
        self.assertNotIn('_archived_sources', self.open())
        self.assertEqual(install(self.root, self.zip), dict(records=2, unique=1, reused=0, stored=1))
        reader = VerifiedReader(self.open())
        for ref in self.refs.values():
            self.assertEqual(reader.check(ref), self.store / (self.h + '.bin'))
        reader.unchanged()
        self.assertFalse(self.old.exists())
        self.assertFalse(list(self.store.glob('*.py')))
        self.assertEqual(read_json(self.root / 'data/snapshot.json'), self.catalog)
        with self.assertRaises(ValueError):
            install(self.root, self.zip)

    def test_wrong_bytes_and_unexpected_or_missing_members_leave_no_store(self):
        for field in ('corrupt', 'extra', 'incomplete'):
            with self.subTest(field=field):
                self.package(**{field:True})
                with self.assertRaises(ValueError):
                    install(self.root, self.zip)
                self.assertFalse(self.store.exists())

    def test_existing_copy_verified_and_reused(self):
        self.local(self.raw)
        self.assertEqual(install(self.root, self.zip)['stored'], 0)
        self.assertEqual(VerifiedReader(self.open()).check(self.ref).read_bytes(), self.raw)

    def test_bad_existing_copy_cannot_be_masked(self):
        self.local(b'y' * len(self.raw))
        with self.assertRaises(ValueError):
            install(self.root, self.zip)
        self.assertFalse(self.store.exists())

    def test_changed_bytes_same_size_and_modification_time(self):
        install(self.root, self.zip)
        reader = VerifiedReader(self.open())
        p = reader.check(self.ref)
        st = p.stat()
        p.write_bytes(b'y' * len(self.raw))
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        with self.assertRaises(ValueError):
            reader.unchanged()
        with self.assertRaises(ValueError):
            VerifiedReader(self.open()).check(self.ref)

    def test_wrong_catalog_and_missing_file_fail(self):
        install(self.root, self.zip)
        with self.assertRaises(ValueError):
            attach(self.catalog, self.root, 'f'*64)
        (self.store / (self.h + '.bin')).rename(self.store / 'missing')
        with self.assertRaises(ValueError):
            self.open()

    def test_preserve_explicit_source_and_no_unregistered_substitution(self):
        install(self.root, self.zip)
        dest = self.root / 'explicit.txt'
        dest.write_bytes(self.raw)
        ident = key(self.ref)
        reader = VerifiedReader(self.open(_source_locations={
            ident:dict(key=ident, candidate=dict(path=str(dest), sha256=self.h))}))
        self.assertEqual(reader.check(self.ref), dest)
        with self.assertRaises(FileNotFoundError):
            reader.check(dict(path=str(self.old / 'other.txt'), sha256=self.h))
        with self.assertRaises(FileNotFoundError):
            reader.check(dict(self.ref, sha256='f'*64))

    def test_corrupt_index_does_not_fall_back(self):
        install(self.root, self.zip)
        box = read_json(self.store / 'index.json')
        box['data']['local'] = [self.h]
        self.write('data/legacy-evidence/index.json', box)
        with self.assertRaises(ValueError):
            self.open()

