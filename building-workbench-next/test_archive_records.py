from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import hashlib
import unittest

import archive_records as archives
from foundation import digest, write_json


class ArchiveRecordTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'live'
        self.base = Path(tmp.name) / 'archive'
        self.base.mkdir()
        self.file = self.base / 'run' / 'result.json'
        self.file.parent.mkdir()
        self.file.write_bytes(b'abc')
        self.ident = hashlib.sha256(b'abc').hexdigest()
        self.data = dict(schema=1, archive_root=str(self.base), batches={}, files=[
            dict(sha256=self.ident, source='run/result.json', bytes=3)])
        self.rev = digest(self.data)
        write_json(archives.location(self.root, 'archive-register.json'),
                   dict(sha256=self.rev, data=self.data), self.root)

    def check(self):
        return archives.verify(self.root, self.rev, self.ident)

    def test_listing_reads_only_local_receipts(self):
        with patch.object(archives, '_inspect', side_effect=AssertionError('unexpected disk read')):
            self.assertEqual(archives.listing(self.root)['checks'], {})
        self.assertEqual(archives.listing(self.root/'new')['files'], [])
        self.assertEqual(self.check()['status'], 'match')
        self.file.write_bytes(b'xyz')
        self.assertEqual(archives.listing(self.root)['checks'][self.ident]['status'], 'match')
        mismatch = self.check()
        self.assertEqual(mismatch['status'], 'mismatch')
        self.assertEqual(mismatch['actual_sha256'], hashlib.sha256(b'xyz').hexdigest())
        self.assertTrue(mismatch['last_match'])
        self.assertEqual(self.file.read_bytes(), b'xyz')
        self.file.write_bytes(b'ab')
        self.assertEqual(self.check()['actual_bytes'], 2)
        self.file.unlink()
        self.assertEqual(self.check()['status'], 'missing')
        self.base.rename(self.base.with_name('offline'))
        self.assertEqual(self.check()['status'], 'unavailable')

    def test_verify_requires_current_registered_identity(self):
        for revision, ident in [('old', self.ident), (self.rev, 'a'*64), (self.rev, '../x')]:
            with self.assertRaises(ValueError):
                archives.verify(self.root, revision, ident)
        for relative in ('../other.txt', r'C:\other.txt', r'\\host\share\other', '.. /other', 'run/a:b'):
            with self.assertRaises(ValueError):
                archives.original(self.base, relative)
        with patch.object(archives, '_inspect', side_effect=PermissionError):
            self.assertEqual(self.check()['status'], 'denied')
        self.assertEqual(self.check()['status'], 'match')


if __name__ == '__main__':
    unittest.main()
